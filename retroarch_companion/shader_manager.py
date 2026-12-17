"""RetroArch global and per-core shader preset management helpers."""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .libretro_client import write_bytes_atomic
from .overlay_manager import INTERNAL_CONFIG_DIRS, list_config_core_dirs

_KV_LINE_RE = re.compile(
    r'^\s*([A-Za-z0-9_.\-]+)\s*=\s*(?:"([^"\r\n]*)"|([^#\r\n]*?))\s*(?:#.*)?$'
)
_REF_LINE_RE = re.compile(
    r'^\s*(#reference)\s+(?:"([^"\r\n]+)"|\'([^\'\r\n]+)\'|([^#\s\r\n]+))\s*(?:#.*)?$',
    re.IGNORECASE,
)
_SHADER_KEY_RE = re.compile(r"^shader\d+$", re.IGNORECASE)
_DEVICE_URI_RE = re.compile(r"^[A-Za-z0-9]+:[/\\]")

_PRESET_EXTS: tuple[str, ...] = (".glslp", ".slangp", ".cgp")
_SLANG_DRIVERS = frozenset({"vulkan", "d3d11", "d3d12", "glcore", "metal"})
_CG_DRIVERS = frozenset({"d3d9", "vita2d"})

SHADER_CATEGORIES: tuple[str, ...] = (
    "crt",
    "handheld",
    "sharp",
    "smoothing",
    "scanlines",
    "other",
)

LIGHTWEIGHT_PLATFORMS = frozenset({"ps_classic", "switch", "ps_vita", "wii", "3ds"})

_STRUCTURAL_PASS_KEY_RE = re.compile(
    r"^(?:shader|filter_linear|scale_type|scale_type_x|scale_type_y|"
    r"scale|scale_x|scale_y|wrap_mode|mipmap_input|float_framebuffer|"
    r"srgb_framebuffer|frame_count_mod|alias)\d+$",
    re.IGNORECASE,
)
_STRUCTURAL_TOP_KEYS = frozenset({"shaders", "textures", "parameters"})

_HANDHELD_CORE_TOKENS = (
    "gambatte",
    "sameboy",
    "tgb",
    "mgba",
    "vbam",
    "vba-m",
    "vba_next",
    "gpsp",
    "gearboy",
    "gearsystem",
    "handy",
    "lynx",
    "ngp",
    "wswan",
    "melonds",
    "desmume",
    "pokemini",
    "virtual_boy",
    "mednafen_vb",
    "beetle_vb",
)

_3D_CORE_TOKENS = (
    "mupen64",
    "parallel_n64",
    "glupen64",
    "flycast",
    "reicast",
    "redream",
    "dolphin",
    "ppsspp",
    "citra",
    "pcsx2",
    "swanstation",
    "duckstation",
    "beetle_psx_hw",
    "kronos",
    "yabause",
)


@dataclass(slots=True)
class GlobalShaderState:
    """Current global shader configuration from retroarch.cfg and config/global.*."""

    video_driver: str
    shader_enable: bool
    auto_shaders_enable: bool
    global_preset_path: Path
    global_preset_exists: bool
    global_shader0: str


@dataclass(slots=True)
class CoreShaderRow:
    """Per-core shader override and preset status inside config/<Core>/."""

    core_dir: str
    cfg_path: Path
    shader_enable_override: bool | None
    preset_path: Path
    preset_exists: bool
    preset_shader0: str
    opt_files_count: int = 0
    broken_refs_count: int = 0


@dataclass(slots=True)
class ShaderPassStatus:
    """Resolved status of a shader pass, #reference, or LUT texture in a preset."""

    key: str
    raw_path: str
    resolved_path: Path | None
    exists: bool
    is_external: bool = False


@dataclass(slots=True)
class ShaderPresetInspection:
    """Detailed analysis of a shader preset file."""

    preset_path: Path
    category: str
    perf_tier: str
    pass_count: int
    references: list[ShaderPassStatus] = field(default_factory=list)
    missing_count: int = 0
    parameters: list[tuple[str, str]] = field(default_factory=list)


@dataclass(slots=True)
class ShaderStaticMetrics:
    """Static complexity metrics parsed from a preset and its shader source files."""

    pass_count: int = 0
    viewport_passes: int = 0
    float_fb_passes: int = 0
    mipmap_passes: int = 0
    texture_fetches: int = 0
    loop_count: int = 0
    math_ops: int = 0
    lut_count: int = 0
    analyzed_files: int = 0


@dataclass(slots=True)
class ShaderHardwareEstimate:
    """Estimated performance verdict for a specific console/hardware target."""

    target_id: str
    verdict: str  # 'ok' | 'warn' | 'heavy' | 'incompatible'
    score: int
    reasons: list[str] = field(default_factory=list)


def _read_text_safe(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


def _parse_kv_map(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        m = _KV_LINE_RE.match(line)
        if m:
            val = m.group(2) if m.group(2) is not None else (m.group(3) or "")
            result[m.group(1)] = val.strip()
    return result


def _upsert_ini_key(existing: str, key: str, value: str) -> str:
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*=.*$", re.MULTILINE)
    new_line = f'{key} = "{value}"'
    matches = list(pattern.finditer(existing))
    if matches:
        last = matches[-1]
        return existing[: last.start()] + new_line + existing[last.end() :]
    sep = "" if (not existing or existing.endswith("\n")) else "\n"
    return f"{existing}{sep}{new_line}\n"


def _remove_ini_key(existing: str, key: str) -> str:
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*=.*(?:\r?\n|$)", re.MULTILINE)
    return pattern.sub("", existing)


def preferred_preset_ext_for_driver(video_driver: str) -> str:
    """Return preferred RetroArch shader preset extension for video_driver."""
    drv = (video_driver or "").strip().lower()
    if drv in _SLANG_DRIVERS:
        return ".slangp"
    if drv in _CG_DRIVERS:
        return ".cgp"
    return ".glslp"


def _read_video_driver(retroarch_dir: Path) -> str:
    ra_cfg = Path(retroarch_dir) / "retroarch.cfg"
    if not ra_cfg.is_file():
        return "gl"
    return _parse_kv_map(_read_text_safe(ra_cfg)).get("video_driver", "gl")


def _find_existing_preset(folder: Path, stem: str, preferred_ext: str) -> Path:
    ordered_exts = [preferred_ext] + [e for e in _PRESET_EXTS if e != preferred_ext]
    for ext in ordered_exts:
        cand = folder / f"{stem}{ext}"
        if cand.is_file():
            return cand
    return folder / f"{stem}{preferred_ext}"


def _preset_ext_for_source(source_preset: Path, retroarch_dir: Path) -> str:
    suffix = Path(source_preset).suffix.lower()
    if suffix in _PRESET_EXTS:
        return suffix
    return preferred_preset_ext_for_driver(_read_video_driver(retroarch_dir))


def parse_shader0(preset_path: Path) -> str:
    """Return shader0 or #reference target from a shader preset, or '' if missing."""
    if not preset_path.is_file():
        return ""
    text = _read_text_safe(preset_path)
    kv = _parse_kv_map(text)
    if kv.get("shader0"):
        return kv["shader0"]
    for line in text.splitlines():
        ref_m = _REF_LINE_RE.match(line)
        if ref_m:
            return next((g for g in ref_m.groups()[1:] if g), "").strip()
    return ""


def _is_non_relative_preset_path(val: str) -> bool:
    return (
        val.startswith(":/")
        or val.startswith(":\\")
        or val.startswith("/")
        or val.startswith("\\\\")
        or bool(_DEVICE_URI_RE.match(val))
        or Path(val).is_absolute()
    )


def _rewrite_rel_target(val: str, src_dir: Path, dst_dir: Path) -> str:
    if not val or _is_non_relative_preset_path(val):
        return val
    resolved = (src_dir / Path(val.replace("\\", "/"))).resolve()
    try:
        return os.path.relpath(resolved, dst_dir).replace("\\", "/")
    except ValueError:
        # Cross-drive Windows paths cannot form a relative path.
        return resolved.as_posix()


def rewrite_preset_relative_paths(
    preset_text: str, from_dir: Path, to_dir: Path
) -> str:
    """Rewrite relative shaderN, texture, and #reference paths when copying a preset."""
    src_dir = Path(from_dir).resolve()
    dst_dir = Path(to_dir).resolve()
    kv = _parse_kv_map(preset_text)
    texture_keys = {
        tok.strip()
        for tok in kv.get("textures", "").split(";")
        if tok.strip()
    }

    out_lines: list[str] = []
    for raw_line in preset_text.splitlines(keepends=True):
        ending = ""
        if raw_line.endswith("\r\n"):
            line = raw_line[:-2]
            ending = "\r\n"
        elif raw_line.endswith("\n"):
            line = raw_line[:-1]
            ending = "\n"
        else:
            line = raw_line

        ref_m = _REF_LINE_RE.match(line)
        if ref_m:
            raw_ref = next((g for g in ref_m.groups()[1:] if g), "").strip()
            new_ref = _rewrite_rel_target(raw_ref, src_dir, dst_dir)
            line = f'#reference "{new_ref}"'
            out_lines.append(line + ending)
            continue

        m = _KV_LINE_RE.match(line)
        if m:
            key = m.group(1)
            raw_val = m.group(2) if m.group(2) is not None else (m.group(3) or "")
            val = raw_val.strip()
            if val and (_SHADER_KEY_RE.match(key) or key in texture_keys):
                new_val = _rewrite_rel_target(val, src_dir, dst_dir)
                line = f'{key} = "{new_val}"'
        out_lines.append(line + ending)
    return "".join(out_lines)


def inspect_global_shader(retroarch_dir: Path) -> GlobalShaderState:
    """Read global video/shader settings from retroarch.cfg and config/global.* preset."""
    ra_dir = Path(retroarch_dir)
    ra_cfg = ra_dir / "retroarch.cfg"
    kv = _parse_kv_map(_read_text_safe(ra_cfg)) if ra_cfg.is_file() else {}
    driver = kv.get("video_driver", "gl")
    pref_ext = preferred_preset_ext_for_driver(driver)
    global_preset = _find_existing_preset(ra_dir / "config", "global", pref_ext)
    return GlobalShaderState(
        video_driver=driver,
        shader_enable=kv.get("video_shader_enable", "false").lower() == "true",
        auto_shaders_enable=kv.get("auto_shaders_enable", "true").lower() == "true",
        global_preset_path=global_preset,
        global_preset_exists=global_preset.is_file(),
        global_shader0=parse_shader0(global_preset),
    )


def inspect_core_shaders(retroarch_dir: Path) -> list[CoreShaderRow]:
    """List all core config folders with their shader overrides, presets, and .opt counts."""
    ra_dir = Path(retroarch_dir)
    pref_ext = preferred_preset_ext_for_driver(_read_video_driver(ra_dir))
    core_dirs = list_config_core_dirs(ra_dir)
    rows: list[CoreShaderRow] = []

    for core_dir in core_dirs:
        if core_dir.casefold() in INTERNAL_CONFIG_DIRS:
            continue
        folder = ra_dir / "config" / core_dir
        cfg_path = folder / f"{core_dir}.cfg"
        override_val: bool | None = None
        if cfg_path.is_file():
            kv = _parse_kv_map(_read_text_safe(cfg_path))
            raw_en = kv.get("video_shader_enable")
            if raw_en is not None:
                override_val = raw_en.lower() == "true"

        preset_path = _find_existing_preset(folder, core_dir, pref_ext)
        preset_exists = preset_path.is_file()
        preset_shader0 = parse_shader0(preset_path) if preset_exists else ""
        broken_refs = (
            inspect_shader_preset(preset_path, ra_dir).missing_count
            if preset_exists
            else 0
        )

        opt_count = 0
        try:
            with os.scandir(folder) as it:
                for entry in it:
                    if entry.is_file() and entry.name.lower().endswith(".opt"):
                        opt_count += 1
        except OSError:
            pass

        rows.append(
            CoreShaderRow(
                core_dir=core_dir,
                cfg_path=cfg_path,
                shader_enable_override=override_val,
                preset_path=preset_path,
                preset_exists=preset_exists,
                preset_shader0=preset_shader0,
                opt_files_count=opt_count,
                broken_refs_count=broken_refs,
            )
        )
    return rows


def list_available_shader_presets(retroarch_dir: Path) -> list[tuple[str, Path]]:
    """Return sorted (relative_label, path) pairs for .glslp/.slangp/.cgp presets."""
    ra_dir = Path(retroarch_dir)
    shaders_dir = ra_dir / "shaders"
    items: list[tuple[str, Path]] = []
    seen_paths: set[Path] = set()

    if shaders_dir.is_dir():
        shaders_root_resolved = shaders_dir.resolve()
        visited_dirs: set[Path] = set()
        for root, dirs, files in os.walk(shaders_dir):
            root_path = Path(root)
            try:
                root_res = root_path.resolve()
            except OSError:
                dirs[:] = []
                continue
            if root_res in visited_dirs:
                dirs[:] = []
                continue
            visited_dirs.add(root_res)
            # Exclude internal shader source directories like shaders/shaders/
            dirs[:] = [d for d in dirs if d.lower() != "shaders"]
            for fname in files:
                if not fname.lower().endswith(_PRESET_EXTS):
                    continue
                try:
                    full = (root_path / fname).resolve()
                except OSError:
                    continue
                if full not in seen_paths:
                    seen_paths.add(full)
                    try:
                        rel_lbl = f"shaders/{full.relative_to(shaders_root_resolved).as_posix()}"
                    except ValueError:
                        rel_lbl = f"shaders/{root_path.name}/{fname}"
                    items.append((rel_lbl, full))

    config_dir = ra_dir / "config"
    if config_dir.is_dir():
        try:
            with os.scandir(config_dir) as it:
                for entry in it:
                    if not entry.is_dir() or entry.name.casefold() in INTERNAL_CONFIG_DIRS:
                        continue
                    for ext in _PRESET_EXTS:
                        preset = Path(entry.path) / f"{entry.name}{ext}"
                        if not preset.is_file():
                            continue
                        full = preset.resolve()
                        if full not in seen_paths:
                            seen_paths.add(full)
                            items.append((f"config/{entry.name}/{preset.name}", full))
        except OSError:
            pass

    items.sort(key=lambda it: it[0].casefold())
    return items


def set_global_shader_enabled(retroarch_dir: Path, enabled: bool) -> None:
    """Enable or disable global shaders and ensure auto_shaders_enable is true in retroarch.cfg."""
    ra_cfg = Path(retroarch_dir) / "retroarch.cfg"
    text = _read_text_safe(ra_cfg) if ra_cfg.is_file() else ""
    text = _upsert_ini_key(text, "video_shader_enable", "true" if enabled else "false")
    text = _upsert_ini_key(text, "auto_shaders_enable", "true")
    write_bytes_atomic(ra_cfg, text.encode("utf-8"))


def apply_global_shader_preset(
    retroarch_dir: Path,
    source_preset: Path,
    enable_global: bool = True,
) -> Path:
    """Copy source_preset to config/global.<ext> with rewritten paths and optionally enable."""
    ra_dir = Path(retroarch_dir)
    ext = _preset_ext_for_source(source_preset, ra_dir)
    dest = ra_dir / "config" / f"global{ext}"
    raw = Path(source_preset).read_text(encoding="utf-8-sig", errors="replace")
    rewritten = rewrite_preset_relative_paths(raw, Path(source_preset).parent, dest.parent)
    write_bytes_atomic(dest, rewritten.encode("utf-8"))
    for other_ext in _PRESET_EXTS:
        if other_ext != ext:
            (ra_dir / "config" / f"global{other_ext}").unlink(missing_ok=True)
    if enable_global:
        set_global_shader_enabled(ra_dir, True)
    return dest


def _resolve_core_config_dir(retroarch_dir: Path, core_dir: str) -> tuple[str, Path]:
    cleaned = str(core_dir or "").strip()
    if (
        not cleaned
        or cleaned in (".", "..")
        or "/" in cleaned
        or "\\" in cleaned
        or ".." in cleaned
        or "\x00" in cleaned
    ):
        raise ValueError(f"Unsafe core config directory name: {core_dir!r}")
    config_root = (Path(retroarch_dir) / "config").resolve()
    folder = (config_root / cleaned).resolve()
    if not folder.is_relative_to(config_root) or folder == config_root:
        raise ValueError(f"Core config directory escapes config root: {core_dir!r}")
    return cleaned, folder


def set_core_shader_override(
    retroarch_dir: Path,
    core_dir: str,
    enabled: bool | None,
) -> Path:
    """Set, clear, or unset video_shader_enable in config/<Core>/<Core>.cfg."""
    cleaned, folder = _resolve_core_config_dir(retroarch_dir, core_dir)
    cfg_path = folder / f"{cleaned}.cfg"
    text = _read_text_safe(cfg_path) if cfg_path.is_file() else ""
    if enabled is None:
        updated = _remove_ini_key(text, "video_shader_enable")
        if cfg_path.is_file() or updated.strip():
            write_bytes_atomic(cfg_path, updated.encode("utf-8"))
    else:
        updated = _upsert_ini_key(text, "video_shader_enable", "true" if enabled else "false")
        write_bytes_atomic(cfg_path, updated.encode("utf-8"))
    return cfg_path


def apply_core_shader_preset(
    retroarch_dir: Path,
    core_dir: str,
    source_preset: Path,
    enable_for_core: bool = True,
) -> Path:
    """Write config/<Core>/<Core>.<ext> with rewritten relative paths."""
    ra_dir = Path(retroarch_dir)
    cleaned, folder = _resolve_core_config_dir(ra_dir, core_dir)
    ext = _preset_ext_for_source(source_preset, ra_dir)
    dest = folder / f"{cleaned}{ext}"
    raw = Path(source_preset).read_text(encoding="utf-8-sig", errors="replace")
    rewritten = rewrite_preset_relative_paths(raw, Path(source_preset).parent, dest.parent)
    write_bytes_atomic(dest, rewritten.encode("utf-8"))
    for other_ext in _PRESET_EXTS:
        if other_ext != ext:
            (folder / f"{cleaned}{other_ext}").unlink(missing_ok=True)
    if enable_for_core:
        set_core_shader_override(ra_dir, cleaned, True)
    return dest


def remove_core_shader_preset(retroarch_dir: Path, core_dir: str) -> None:
    """Remove config/<Core>/<Core>.glslp/.slangp/.cgp if present."""
    cleaned, folder = _resolve_core_config_dir(retroarch_dir, core_dir)
    for ext in _PRESET_EXTS:
        (folder / f"{cleaned}{ext}").unlink(missing_ok=True)


def classify_shader_preset(
    label_or_path: str,
    pass_count: int | None = None,
) -> tuple[str, str]:
    """Classify a shader preset into (category_key, perf_tier).

    category_key: 'crt' | 'handheld' | 'sharp' | 'smoothing' | 'scanlines' | 'other'
    perf_tier: 'light' | 'medium' | 'heavy'
    """
    text = (label_or_path or "").replace("\\", "/").lower()

    # Category detection (most specific first)
    if any(
        tok in text
        for tok in (
            "handheld",
            "lcd",
            "gameboy",
            "gba",
            "gbc",
            "dmg",
            "dot.",
            "/dot",
            "_dot",
            "-dot",
            "nds",
            "vba",
            "sameboy",
        )
    ):
        category = "handheld"
    elif any(
        tok in text
        for tok in (
            "crt",
            "lottes",
            "fakelottes",
            "easymode",
            "royale",
            "hyllian",
            "caligari",
            "mattias",
            "newpixie",
            "yeetron",
            "aperture",
            "gtu",
            "ntsc",
            "guest",
            "geom",
        )
    ):
        category = "crt"
    elif any(tok in text for tok in ("scanline", "interlac")):
        category = "scanlines"
    elif any(
        tok in text
        for tok in (
            "sharp",
            "pixellate",
            "quilez",
            "aann",
            "nearest",
            "stock",
            "bilinear",
            "bicubic",
            "lanczos",
            "jinc",
            "cubic",
        )
    ):
        category = "sharp"
    elif any(
        tok in text
        for tok in (
            "xbr",
            "hq2x",
            "hq3x",
            "hq4x",
            "scale2x",
            "scale3x",
            "scalefx",
            "eagle",
            "sai",
            "sabr",
            "omniscale",
            "ddt",
            "fxaa",
            "smaa",
            "anti-aliasing",
            "xsoft",
        )
    ):
        category = "smoothing"
    else:
        category = "other"

    # Performance tier detection
    if any(
        tok in text
        for tok in (
            "royale",
            "mega_bezel",
            "megabezel",
            "kurozumi",
            "guest-advanced",
            "guest-dr-venom",
            "newpixie",
            "scalefx",
            "6xbrz",
            "5xbrz",
            "4xbrz",
            "geom-deluxe",
            "cyberlab",
            "ntsc-adaptive",
        )
    ) or (pass_count is not None and pass_count >= 5):
        perf = "heavy"
    elif any(
        tok in text
        for tok in (
            "zfast",
            "fakelottes",
            "crt-pi",
            "crt_pi",
            "caligari",
            "easymode",
            "potato",
            "lcd1x",
            "lcd3x",
            "dot",
            "sharp-bilinear",
            "sharp_bilinear",
            "pixellate",
            "scanline",
            "stock",
            "quilez",
            "aann",
            "nearest",
            "hq2x",
            "2xsai",
        )
    ) or (pass_count is not None and pass_count <= 1):
        perf = "light"
    else:
        perf = "medium"

    return category, perf


def _resolve_preset_ref(
    raw_val: str, preset_dir: Path, retroarch_dir: Path | None
) -> tuple[Path | None, bool, bool]:
    """Return (resolved_path, exists, is_external) for a shader/texture reference."""
    val = (raw_val or "").strip()
    if not val:
        return None, False, False

    if val.startswith(":/") or val.startswith(":\\"):
        rel = val[2:].replace("\\", "/").lstrip("/")
        if retroarch_dir is not None:
            cand = (Path(retroarch_dir) / rel).resolve()
            return cand, cand.is_file(), False
        return None, True, True

    if not _is_non_relative_preset_path(val):
        cand = (preset_dir / Path(val.replace("\\", "/"))).resolve()
        return cand, cand.is_file(), False

    # Absolute or device-prefixed path: check local filesystem first
    local_cand = Path(val)
    if local_cand.is_file():
        return local_cand, True, False

    # Map common console root prefixes like /retroarch/... into retroarch_dir
    if retroarch_dir is not None:
        norm = val.replace("\\", "/")
        for prefix in ("/retroarch/", "ux0:data/retroarch/"):
            if norm.lower().startswith(prefix):
                rel = norm[len(prefix) :].lstrip("/")
                cand = (Path(retroarch_dir) / rel).resolve()
                return cand, cand.is_file(), False

    # Foreign absolute path we cannot verify on this host
    return None, True, True


def inspect_shader_preset(
    preset_path: Path,
    retroarch_dir: Path | None = None,
) -> ShaderPresetInspection:
    """Inspect a shader preset for category, passes, broken references, and editable parameters."""
    path = Path(preset_path)
    text = _read_text_safe(path) if path.is_file() else ""
    kv = _parse_kv_map(text)
    preset_dir = path.parent.resolve() if path.parent.exists() else path.parent

    texture_keys = {
        tok.strip()
        for tok in kv.get("textures", "").split(";")
        if tok.strip()
    }
    texture_attr_keys = {
        f"{t}_{suffix}".lower()
        for t in texture_keys
        for suffix in ("linear", "wrap_mode", "mipmap")
    }

    references: list[ShaderPassStatus] = []
    parameters: list[tuple[str, str]] = []
    seen_param_keys: set[str] = set()
    pass_entries = 0

    for line in text.splitlines():
        ref_m = _REF_LINE_RE.match(line)
        if ref_m:
            raw_ref = next((g for g in ref_m.groups()[1:] if g), "").strip()
            resolved, exists, is_ext = _resolve_preset_ref(
                raw_ref, preset_dir, retroarch_dir
            )
            references.append(
                ShaderPassStatus(
                    key="#reference",
                    raw_path=raw_ref,
                    resolved_path=resolved,
                    exists=exists,
                    is_external=is_ext,
                )
            )
            continue

        m = _KV_LINE_RE.match(line)
        if not m:
            continue
        key = m.group(1)
        raw_val = m.group(2) if m.group(2) is not None else (m.group(3) or "")
        val = raw_val.strip()

        if _SHADER_KEY_RE.match(key):
            pass_entries += 1
            resolved, exists, is_ext = _resolve_preset_ref(
                val, preset_dir, retroarch_dir
            )
            references.append(
                ShaderPassStatus(
                    key=key,
                    raw_path=val,
                    resolved_path=resolved,
                    exists=exists,
                    is_external=is_ext,
                )
            )
            continue

        if key in texture_keys:
            resolved, exists, is_ext = _resolve_preset_ref(
                val, preset_dir, retroarch_dir
            )
            references.append(
                ShaderPassStatus(
                    key=key,
                    raw_path=val,
                    resolved_path=resolved,
                    exists=exists,
                    is_external=is_ext,
                )
            )
            continue

        kl = key.lower()
        if (
            kl in _STRUCTURAL_TOP_KEYS
            or _STRUCTURAL_PASS_KEY_RE.match(key)
            or kl in texture_attr_keys
        ):
            continue

        if key not in seen_param_keys:
            seen_param_keys.add(key)
            parameters.append((key, val))

    try:
        declared_passes = int(kv.get("shaders", "0"))
    except ValueError:
        declared_passes = 0
    pass_count = max(declared_passes, pass_entries)

    # Classify using both preset path and shader0/#reference target for better accuracy
    first_target = references[0].raw_path if references else ""
    classify_hint = f"{path.as_posix()} {first_target}"
    category, perf_tier = classify_shader_preset(classify_hint, pass_count=pass_count or None)
    missing_count = sum(1 for r in references if not r.exists)

    return ShaderPresetInspection(
        preset_path=path,
        category=category,
        perf_tier=perf_tier,
        pass_count=pass_count,
        references=references,
        missing_count=missing_count,
        parameters=parameters,
    )


def save_shader_preset_parameters(
    preset_path: Path,
    updates: dict[str, str],
) -> None:
    """Update parameter key/value pairs in a shader preset atomically."""
    path = Path(preset_path)
    text = _read_text_safe(path) if path.is_file() else ""
    for key, value in updates.items():
        text = _upsert_ini_key(text, key, str(value))
    write_bytes_atomic(path, text.encode("utf-8"))


def is_lightweight_platform(platform_id: str) -> bool:
    """Return True if the platform benefits from lightweight single-pass shaders."""
    return (platform_id or "").strip().lower() in LIGHTWEIGHT_PLATFORMS


def recommend_shader_for_core(
    core_dir: str,
    available_presets: Sequence[tuple[str, Path]],
    *,
    preferred_ext: str = ".glslp",
    lightweight_only: bool = False,
) -> tuple[Path | None, str, str]:
    """Recommend the best available shader preset for a RetroArch core.

    Returns (preset_path_or_None, target_category, reason_code).
    reason_code is one of:
      'handheld_lcd', 'console_crt', '3d_sharp', '3d_disable', 'no_compatible_preset'
    """
    core_l = (core_dir or "").strip().lower()
    pref_ext_l = (preferred_ext or ".glslp").lower()

    # Consider only library presets under shaders/ matching the active driver's extension
    compatible: list[tuple[str, Path, str, str]] = []
    for lbl, path in available_presets:
        if lbl.lower().startswith("config/"):
            continue
        if path.suffix.lower() != pref_ext_l:
            continue
        cat, perf = classify_shader_preset(lbl)
        if lightweight_only and perf == "heavy":
            continue
        compatible.append((lbl, path, cat, perf))

    def _pick(
        preferred_names: tuple[str, ...],
        fallback_categories: tuple[str, ...],
    ) -> Path | None:
        for token in preferred_names:
            for lbl, path, _cat, perf in compatible:
                if lightweight_only and perf != "light":
                    continue
                if token in lbl.lower():
                    return path
        if lightweight_only:
            for cat in fallback_categories:
                for _lbl, path, pcat, perf in compatible:
                    if pcat == cat and perf == "light":
                        return path
        for cat in fallback_categories:
            for _lbl, path, pcat, _perf in compatible:
                if pcat == cat:
                    return path
        return None

    if any(tok in core_l for tok in _HANDHELD_CORE_TOKENS):
        picked = _pick(
            ("zfast_lcd", "zfast-lcd", "lcd3x", "lcd1x", "dot", "lcd-grid", "lcd"),
            ("handheld", "sharp"),
        )
        if picked is not None:
            return picked, "handheld", "handheld_lcd"
        return None, "handheld", "no_compatible_preset"

    if any(tok in core_l for tok in _3D_CORE_TOKENS):
        if lightweight_only:
            return None, "sharp", "3d_disable"
        picked = _pick(
            ("sharp-bilinear", "sharp_bilinear", "pixellate", "quilez", "stock"),
            ("sharp",),
        )
        if picked is not None:
            return picked, "sharp", "3d_sharp"
        return None, "sharp", "3d_disable"

    # Default: 2D home console / arcade / 240p PS1
    if lightweight_only:
        preferred_crt = (
            "zfast_crt",
            "zfast-crt",
            "fakelottes",
            "crt-pi",
            "crt_pi",
            "crt-easymode",
            "crt_easymode",
            "crt-caligari",
        )
    else:
        preferred_crt = (
            "crt-lottes",
            "crt-easymode",
            "crt-geom",
            "crt-hyllian",
            "fakelottes",
            "zfast_crt",
            "zfast-crt",
        )
    picked = _pick(preferred_crt, ("crt", "scanlines", "sharp"))
    if picked is not None:
        return picked, "crt", "console_crt"
    return None, "crt", "no_compatible_preset"


_C_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_C_LINE_COMMENT_RE = re.compile(r"//[^\r\n]*")
_TEX_FETCH_RE = re.compile(
    r"\b(?:texture2D|texture2DLod|texture|tex2D|tex2Dlod|COMPAT_TEXTURE)\s*\("
)
_LOOP_RE = re.compile(r"\b(?:for|while)\s*\(")
_HEAVY_MATH_RE = re.compile(
    r"\b(?:pow|exp|exp2|log|log2|sin|cos|tan|atan|sqrt|inversesqrt)\s*\("
)
_MAX_SHADER_SOURCE_BYTES = 256 * 1024


def _strip_c_comments(source: str) -> str:
    return _C_LINE_COMMENT_RE.sub("", _C_BLOCK_COMMENT_RE.sub("", source))


def analyze_shader_static_metrics(
    preset_path: Path,
    retroarch_dir: Path | None = None,
    *,
    _depth: int = 0,
) -> ShaderStaticMetrics:
    """Parse a preset (following #reference) and its shader files for static GPU cost metrics."""
    metrics = ShaderStaticMetrics()
    path = Path(preset_path)
    if not path.is_file() or _depth > 3:
        return metrics

    text = _read_text_safe(path)
    kv = _parse_kv_map(text)
    preset_dir = path.parent.resolve() if path.parent.exists() else path.parent

    # If preset is a #reference wrapper without its own passes, inspect the target preset
    ref_target: Path | None = None
    for line in text.splitlines():
        ref_m = _REF_LINE_RE.match(line)
        if ref_m:
            raw_ref = next((g for g in ref_m.groups()[1:] if g), "").strip()
            resolved, exists, _is_ext = _resolve_preset_ref(
                raw_ref, preset_dir, retroarch_dir
            )
            if exists and resolved is not None and resolved != path.resolve():
                ref_target = resolved
            break

    shader_keys = [k for k in kv if _SHADER_KEY_RE.match(k)]
    if not shader_keys and ref_target is not None:
        return analyze_shader_static_metrics(
            ref_target, retroarch_dir, _depth=_depth + 1
        )

    try:
        declared = int(kv.get("shaders", "0"))
    except ValueError:
        declared = 0
    pass_count = max(declared, len(shader_keys))
    metrics.pass_count = pass_count

    tex_tokens = [t.strip() for t in kv.get("textures", "").split(";") if t.strip()]
    metrics.lut_count = len(tex_tokens)

    for idx in range(pass_count):
        st = kv.get(f"scale_type{idx}", "").lower()
        stx = kv.get(f"scale_type_x{idx}", "").lower()
        sty = kv.get(f"scale_type_y{idx}", "").lower()
        if "viewport" in (st, stx, sty) or (idx == pass_count - 1 and not st and not stx):
            metrics.viewport_passes += 1
        if kv.get(f"float_framebuffer{idx}", "").lower() == "true":
            metrics.float_fb_passes += 1
        if kv.get(f"mipmap_input{idx}", "").lower() == "true":
            metrics.mipmap_passes += 1

    seen_sources: set[Path] = set()
    for key in shader_keys:
        resolved, exists, _is_ext = _resolve_preset_ref(
            kv[key], preset_dir, retroarch_dir
        )
        if not exists or resolved is None or resolved in seen_sources:
            continue
        seen_sources.add(resolved)
        try:
            if resolved.stat().st_size > _MAX_SHADER_SOURCE_BYTES:
                continue
            src = _strip_c_comments(
                resolved.read_text(encoding="utf-8-sig", errors="replace")
            )
        except OSError:
            continue
        metrics.analyzed_files += 1
        metrics.texture_fetches += len(_TEX_FETCH_RE.findall(src))
        metrics.loop_count += len(_LOOP_RE.findall(src))
        metrics.math_ops += len(_HEAVY_MATH_RE.findall(src))

    return metrics


def estimate_shader_hardware_load(
    preset_path: Path,
    metrics: ShaderStaticMetrics,
    *,
    platform_id: str = "",
    core_dir: str = "",
) -> list[ShaderHardwareEstimate]:
    """Estimate shader performance on Switch, PS Vita, PS Classic, or PC."""
    ext = Path(preset_path).suffix.lower()
    core_l = (core_dir or "").strip().lower()
    is_3d_core = any(tok in core_l for tok in _3D_CORE_TOKENS)

    # Raw GPU cost heuristic (mobile tile/bandwidth weighted)
    raw_cost = (
        metrics.pass_count * 10.0
        + metrics.viewport_passes * 8.0
        + metrics.float_fb_passes * 18.0
        + metrics.mipmap_passes * 8.0
        + metrics.texture_fetches * 1.4
        + metrics.loop_count * 14.0
        + metrics.math_ops * 0.5
        + metrics.lut_count * 4.0
    )
    if metrics.analyzed_files == 0:
        # Fallback when shader source files are missing/external: use preset name tier
        _cat, tier = classify_shader_preset(
            Path(preset_path).as_posix(), pass_count=metrics.pass_count or None
        )
        raw_cost = max(
            raw_cost,
            {"light": 25.0, "medium": 65.0, "heavy": 140.0}.get(tier, 50.0),
        )
    if is_3d_core:
        raw_cost *= 1.35

    base_reasons: list[str] = []
    if metrics.pass_count >= 4:
        base_reasons.append("many_passes")
    if metrics.float_fb_passes > 0:
        base_reasons.append("float_fb")
    if metrics.texture_fetches >= 16:
        base_reasons.append("many_fetches")
    if metrics.loop_count >= 2:
        base_reasons.append("has_loops")
    if is_3d_core:
        base_reasons.append("heavy_3d_core")

    plat = (platform_id or "").strip().lower()
    if plat == "switch":
        targets = ("switch_720p", "switch_1080p")
    elif plat == "ps_vita":
        targets = ("ps_vita",)
    elif plat == "ps_classic":
        targets = ("ps_classic",)
    else:
        targets = ("switch_720p", "switch_1080p", "ps_vita", "ps_classic")

    capacities = {
        "switch_720p": 125.0,
        "switch_1080p": 78.0,
        "ps_vita": 55.0,
        "ps_classic": 42.0,
        "pc": 350.0,
    }
    required_ext = {
        "switch_720p": (".glslp", "switch_needs_glslp"),
        "switch_1080p": (".glslp", "switch_needs_glslp"),
        "ps_vita": (".cgp", "vita_needs_cgp"),
        "ps_classic": (".glslp", "psc_needs_glslp"),
    }

    estimates: list[ShaderHardwareEstimate] = []
    for target in targets:
        req = required_ext.get(target)
        if req is not None and ext in _PRESET_EXTS and ext != req[0]:
            estimates.append(
                ShaderHardwareEstimate(
                    target_id=target,
                    verdict="incompatible",
                    score=100,
                    reasons=[req[1]],
                )
            )
            continue

        cap = capacities[target]
        adj_cost = raw_cost
        if target in ("ps_vita", "ps_classic") and metrics.float_fb_passes > 0:
            adj_cost += 30.0
        score = int(round(min(150.0, (adj_cost / cap) * 100.0)))
        if score <= 48:
            verdict = "ok"
        elif score <= 82:
            verdict = "warn"
        else:
            verdict = "heavy"
        estimates.append(
            ShaderHardwareEstimate(
                target_id=target,
                verdict=verdict,
                score=score,
                reasons=list(base_reasons),
            )
        )
    return estimates



