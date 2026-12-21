"""RetroArch control remap (.rmp) discovery, parsing, editing, and bulk assignment."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from .controller_profiles import (
    detect_controller_profile_id,
    get_controller_profile,
    summarize_rmp_multilayer,
)
from .libretro_client import write_bytes_atomic
from .models import PlaylistInfo
from .overlay_manager import (
    detect_core_dir_for_game,
    detect_core_dir_for_playlist,
    extract_rom_stem,
    list_config_core_dirs,
    resolve_retroarch_ref,
)

REMAPS_DIR_RE = re.compile(
    r'^\s*input_remapping_directory\s*=\s*"?([^"\r\n]+)"?',
    re.IGNORECASE | re.MULTILINE,
)

RETRO_BUTTON_NAMES: dict[int, str] = {
    -1: "--- (Unmapped)",
    0: "B (Down)",
    1: "Y (Left)",
    2: "Select",
    3: "Start",
    4: "D-Pad Up",
    5: "D-Pad Down",
    6: "D-Pad Left",
    7: "D-Pad Right",
    8: "A (Right)",
    9: "X (Up)",
    10: "L1",
    11: "R1",
    12: "L2",
    13: "R2",
    14: "L3",
    15: "R3",
}

COMMON_REMAP_KEYS: tuple[str, ...] = (
    "input_player1_btn_b",
    "input_player1_btn_y",
    "input_player1_btn_a",
    "input_player1_btn_x",
    "input_player1_btn_l",
    "input_player1_btn_r",
    "input_player1_btn_l2",
    "input_player1_btn_r2",
    "input_player1_btn_l3",
    "input_player1_btn_r3",
    "input_player1_btn_select",
    "input_player1_btn_start",
    "input_player1_analog_dpad_mode",
)

# (rmp_key, display_name, default_retropad_id)
P1_BUTTON_KEYS: tuple[tuple[str, str, int], ...] = (
    ("input_player1_btn_b", "B (Down)", 0),
    ("input_player1_btn_y", "Y (Left)", 1),
    ("input_player1_btn_a", "A (Right)", 8),
    ("input_player1_btn_x", "X (Up)", 9),
    ("input_player1_btn_l", "L1", 10),
    ("input_player1_btn_r", "R1", 11),
    ("input_player1_btn_l2", "L2", 12),
    ("input_player1_btn_r2", "R2", 13),
    ("input_player1_btn_l3", "L3", 14),
    ("input_player1_btn_r3", "R3", 15),
    ("input_player1_btn_select", "Select", 2),
    ("input_player1_btn_start", "Start", 3),
)

_BUTTON_KEY_SHORT: dict[str, str] = {
    "input_player1_btn_b": "B",
    "input_player1_btn_y": "Y",
    "input_player1_btn_a": "A",
    "input_player1_btn_x": "X",
    "input_player1_btn_l": "L1",
    "input_player1_btn_r": "R1",
    "input_player1_btn_l2": "L2",
    "input_player1_btn_r2": "R2",
    "input_player1_btn_l3": "L3",
    "input_player1_btn_r3": "R3",
    "input_player1_btn_select": "Sel",
    "input_player1_btn_start": "Start",
    "input_player1_btn_up": "Up",
    "input_player1_btn_down": "Down",
    "input_player1_btn_left": "Left",
    "input_player1_btn_right": "Right",
}

_BUTTON_ID_SHORT: dict[int, str] = {
    -1: "Off",
    0: "B",
    1: "Y",
    2: "Sel",
    3: "Start",
    4: "Up",
    5: "Down",
    6: "Left",
    7: "Right",
    8: "A",
    9: "X",
    10: "L1",
    11: "R1",
    12: "L2",
    13: "R2",
    14: "L3",
    15: "R3",
}

ANALOG_DPAD_KEY = "input_player1_analog_dpad_mode"

ANALOG_DPAD_MODES: tuple[tuple[str, str], ...] = (
    ("0", "Off"),
    ("1", "Left Analog"),
    ("2", "Right Analog"),
    ("3", "Left Analog (Forced)"),
)

REMAP_PRESETS: tuple[tuple[str, dict[str, str]], ...] = (
    ("default", {}),
    (
        "swap_ab_xy",
        {
            "input_player1_btn_b": "8",
            "input_player1_btn_a": "0",
            "input_player1_btn_y": "9",
            "input_player1_btn_x": "1",
        },
    ),
    (
        "swap_ab",
        {
            "input_player1_btn_b": "8",
            "input_player1_btn_a": "0",
        },
    ),
    (
        "swap_lr_triggers",
        {
            "input_player1_btn_l": "12",
            "input_player1_btn_r": "13",
            "input_player1_btn_l2": "10",
            "input_player1_btn_r2": "11",
        },
    ),
    (
        "left_analog_dpad",
        {
            ANALOG_DPAD_KEY: "1",
        },
    ),
)


@dataclass(slots=True)
class RemapGameStatus:
    """Control remap status for a single game entry in a playlist."""

    playlist_name: str
    game_index: int
    label: str
    rom_path: str
    rom_stem: str
    core_dir: str
    game_rmp_path: Path
    core_rmp_path: Path
    has_game_remap: bool
    has_core_remap: bool
    summary: str
    content_dir_name: str = ""
    content_dir_rmp_path: Path | None = None
    has_content_dir_remap: bool = False


@dataclass(slots=True)
class RemapFileEntry:
    """Single RetroArch .rmp remap configuration file."""

    core_dir: str
    name: str
    file_path: Path
    is_core_remap: bool = False


def resolve_remaps_dir(retroarch_dir: Path) -> Path:
    """Resolve RetroArch config/remaps directory."""
    ra_dir = Path(retroarch_dir)
    ra_cfg = ra_dir / "retroarch.cfg"
    if ra_cfg.is_file():
        try:
            text = ra_cfg.read_text(encoding="utf-8-sig", errors="replace")
            matches = list(REMAPS_DIR_RE.finditer(text))
            if matches:
                raw_val = matches[-1].group(1).split("#", 1)[0].strip().strip('"').strip("'")
                if raw_val and raw_val.casefold() != "default":
                    mapped = resolve_retroarch_ref(ra_dir, raw_val)
                    if mapped is not None:
                        return mapped
        except OSError:
            pass
    default_dir = ra_dir / "config" / "remaps"
    if not default_dir.is_dir():
        vita_cand = ra_dir / "remaps"
        if vita_cand.is_dir():
            return vita_cand
    return default_dir


def list_remap_files(retroarch_dir: Path) -> list[RemapFileEntry]:
    """List all .rmp files under config/remaps/<Core>/."""
    remaps_root = resolve_remaps_dir(retroarch_dir)
    if not remaps_root.is_dir():
        return []
    entries: list[RemapFileEntry] = []
    try:
        with os.scandir(remaps_root) as it:
            for core_ent in it:
                if not core_ent.is_dir(follow_symlinks=False):
                    continue
                core_dir = core_ent.name
                try:
                    with os.scandir(core_ent.path) as sub_it:
                        for f_ent in sub_it:
                            if f_ent.is_file(follow_symlinks=False) and f_ent.name.lower().endswith(".rmp"):
                                stem = f_ent.name[:-4]
                                entries.append(
                                    RemapFileEntry(
                                        core_dir=core_dir,
                                        name=stem,
                                        file_path=Path(f_ent.path),
                                        is_core_remap=(stem.casefold() == core_dir.casefold()),
                                    )
                                )
                except OSError:
                    continue
    except OSError:
        return []
    entries.sort(key=lambda e: (e.core_dir.casefold(), 0 if e.is_core_remap else 1, e.name.casefold()))
    return entries


def parse_rmp(rmp_path: Path) -> dict[str, str]:
    """Parse RetroArch key = "value" .rmp entries preserving key order."""
    if not rmp_path.is_file():
        return {}
    out: dict[str, str] = {}
    text = rmp_path.read_text(encoding="utf-8-sig", errors="replace")
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        key = k.strip()
        val = v.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        if key:
            out[key] = val
    return out


def _sanitize_rmp_field(val: str) -> str:
    return str(val).replace("\r", "").replace("\n", "").replace('"', "'")


def save_rmp(rmp_path: Path, data: dict[str, str]) -> None:
    """Save RetroArch .rmp dictionary atomically."""
    lines = [
        f'{_sanitize_rmp_field(k.strip())} = "{_sanitize_rmp_field(v)}"'
        for k, v in data.items()
        if k.strip()
    ]
    content = ("\n".join(lines) + "\n") if lines else ""
    write_bytes_atomic(Path(rmp_path), content.encode("utf-8"))


def is_safe_filename_stem(name: str) -> bool:
    """Return True if name is a single safe filename stem with no separators or traversal."""
    cleaned = (name or "").strip()
    if (
        not cleaned
        or cleaned in (".", "..")
        or "/" in cleaned
        or "\\" in cleaned
        or any(ord(ch) < 32 for ch in cleaned)
        or any(ch in cleaned for ch in '<>:"|?*')
    ):
        return False
    return True


def copy_remap_to_stems(
    src_rmp: Path,
    remaps_dir: Path,
    core_dir: str,
    target_stems: Sequence[str],
) -> int:
    """Copy src_rmp atomically to <remaps_dir>/<core_dir>/<stem>.rmp for each safe target stem."""
    if not is_safe_filename_stem(core_dir):
        raise ValueError(f"Unsafe core folder name: {core_dir!r}")
    remaps_resolved = Path(remaps_dir).resolve()
    raw = Path(src_rmp).read_bytes()
    src_resolved = Path(src_rmp).resolve()
    copied = 0
    for stem in target_stems:
        cleaned = (stem or "").strip()
        if not is_safe_filename_stem(cleaned):
            continue
        dest = Path(remaps_dir) / core_dir / f"{cleaned}.rmp"
        dest_resolved = dest.resolve()
        if not dest_resolved.is_relative_to(remaps_resolved) or dest_resolved == src_resolved:
            continue
        write_bytes_atomic(dest, raw)
        copied += 1
    return copied


def core_remap_path(remaps_dir: Path, core_dir: str) -> Path:
    """Return path to <remaps_dir>/<core_dir>/<core_dir>.rmp."""
    return Path(remaps_dir) / core_dir / f"{core_dir}.rmp"


def game_remap_path(remaps_dir: Path, core_dir: str, rom_stem: str) -> Path:
    """Return path to <remaps_dir>/<core_dir>/<rom_stem>.rmp."""
    return Path(remaps_dir) / core_dir / f"{rom_stem}.rmp"


def content_dir_remap_path(remaps_dir: Path, core_dir: str, content_dir_name: str) -> Path:
    """Return path to RetroArch Content Directory Remap: <remaps_dir>/<core_dir>/<content_dir>.rmp."""
    return Path(remaps_dir) / core_dir / f"{content_dir_name}.rmp"


def extract_content_dir_name(rom_path: str) -> str:
    """Return the immediate parent directory name of a ROM path (stripping archive member suffixes)."""
    raw = (rom_path or "").split("#", 1)[0].strip()
    if not raw:
        return ""
    parts = [p for p in re.split(r"[\\/]+", raw) if p]
    if len(parts) < 2:
        return ""
    parent = parts[-2].strip()
    return parent if is_safe_filename_stem(parent) else ""


def detect_playlist_content_dir(playlist: PlaylistInfo, core_dir: str = "") -> str:
    """Return shared ROM content directory name for a playlist (if games share a common folder)."""
    counts: dict[str, int] = {}
    for game in playlist.games:
        folder = extract_content_dir_name(game.path)
        if not folder:
            continue
        if core_dir and folder.casefold() == core_dir.casefold():
            continue
        counts[folder] = counts.get(folder, 0) + 1
    if not counts:
        return ""
    best_folder, best_cnt = max(counts.items(), key=lambda kv: kv[1])
    total = len(playlist.games)
    # Require either a single-game playlist or a shared folder (>=2 games and >=50% of playlist)
    if total == 1 or (best_cnt >= 2 and best_cnt * 2 >= total):
        return best_folder
    return ""


def summarize_rmp(data: dict[str, str], max_items: int = 4) -> str:
    """Build a short human-readable summary of .rmp overrides."""
    if not data:
        return ""
    parts: list[str] = []
    for k, v in data.items():
        if k in _BUTTON_KEY_SHORT:
            try:
                btn_id = int(str(v).strip())
            except ValueError:
                continue
            target = _BUTTON_ID_SHORT.get(btn_id, str(btn_id))
            parts.append(f"{_BUTTON_KEY_SHORT[k]}→{target}")
        elif k == ANALOG_DPAD_KEY:
            mode_val = str(v).strip()
            if mode_val and mode_val != "0":
                lbl = dict(ANALOG_DPAD_MODES).get(mode_val, mode_val)
                parts.append(f"Analog→{lbl}")
    extra = len([k for k in data if k not in _BUTTON_KEY_SHORT and k != ANALOG_DPAD_KEY])
    if len(parts) > max_items:
        shown = ", ".join(parts[:max_items]) + f" (+{len(parts) - max_items})"
    else:
        shown = ", ".join(parts)
    if extra:
        extra_txt = f"+{extra} key(s)"
        return f"{shown}, {extra_txt}" if shown else extra_txt
    return shown


def save_remap_to_stems(
    data: dict[str, str],
    remaps_dir: Path,
    core_dir: str,
    target_stems: Sequence[str],
) -> list[Path]:
    """Save a remap dict atomically to <remaps_dir>/<core_dir>/<stem>.rmp for each safe stem."""
    if not is_safe_filename_stem(core_dir):
        raise ValueError(f"Unsafe core folder name: {core_dir!r}")
    remaps_resolved = Path(remaps_dir).resolve()
    written: list[Path] = []
    seen: set[str] = set()
    for stem in target_stems:
        cleaned = (stem or "").strip()
        if not is_safe_filename_stem(cleaned):
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        dest = Path(remaps_dir) / core_dir / f"{cleaned}.rmp"
        dest_resolved = dest.resolve()
        if not dest_resolved.is_relative_to(remaps_resolved):
            continue
        save_rmp(dest, data)
        written.append(dest)
    return written


def delete_remap_files(paths: Sequence[Path], remaps_dir: Path) -> int:
    """Safely delete .rmp files contained inside remaps_dir."""
    remaps_resolved = Path(remaps_dir).resolve()
    removed = 0
    for p in paths:
        target = Path(p)
        try:
            resolved = target.resolve()
        except OSError:
            continue
        if not resolved.is_relative_to(remaps_resolved) or target.suffix.lower() != ".rmp":
            continue
        if target.is_file():
            target.unlink()
            removed += 1
    return removed


def inspect_playlist_remaps(
    retroarch_dir: Path,
    playlist: PlaylistInfo,
    core_dir_override: str = "",
) -> tuple[str, list[RemapGameStatus]]:
    """Inspect game-level and core-level .rmp remap statuses for a playlist."""
    ra_dir = Path(retroarch_dir)
    remaps_dir = resolve_remaps_dir(ra_dir)
    pl_core_dir = (
        core_dir_override.strip()
        if core_dir_override.strip()
        else detect_core_dir_for_playlist(ra_dir, playlist)
    )
    existing_cf = {d.casefold(): d for d in list_config_core_dirs(ra_dir)}
    info_cache: dict[str, str] = {}
    rmp_summary_cache: dict[Path, str] = {}

    def _get_summary(path: Path, core_dir: str) -> str:
        cache_key = (path, core_dir)
        if cache_key not in rmp_summary_cache:
            try:
                prof = get_controller_profile(detect_controller_profile_id(playlist.name, core_dir))
                rmp_summary_cache[cache_key] = summarize_rmp_multilayer(parse_rmp(path), prof)
            except OSError:
                rmp_summary_cache[cache_key] = ""
        return rmp_summary_cache[cache_key]

    items: list[RemapGameStatus] = []
    for idx, game in enumerate(playlist.games):
        g_core = (
            core_dir_override.strip()
            if core_dir_override.strip()
            else detect_core_dir_for_game(
                ra_dir,
                playlist,
                game,
                pl_core_dir,
                existing_cf=existing_cf,
                info_cache=info_cache,
                playlist_default_core_dir=pl_core_dir,
            )
        )
        stem = extract_rom_stem(game.path) or game.sanitized_name or game.label
        c_path = core_remap_path(remaps_dir, g_core)
        g_path = game_remap_path(remaps_dir, g_core, stem)
        cd_name = extract_content_dir_name(game.path)
        cd_path = (
            content_dir_remap_path(remaps_dir, g_core, cd_name)
            if cd_name and cd_name.casefold() != g_core.casefold()
            else None
        )
        has_game = g_path.is_file() and g_path.resolve() != c_path.resolve()
        has_cd = (
            cd_path is not None
            and cd_path.is_file()
            and cd_path.resolve() != c_path.resolve()
            and cd_path.resolve() != g_path.resolve()
        )
        has_core = c_path.is_file()
        if has_game:
            summary = _get_summary(g_path, g_core)
        elif has_cd and cd_path is not None:
            summary = _get_summary(cd_path, g_core)
        elif has_core:
            summary = _get_summary(c_path, g_core)
        else:
            summary = ""
        items.append(
            RemapGameStatus(
                playlist_name=playlist.name,
                game_index=idx,
                label=game.label,
                rom_path=game.path,
                rom_stem=stem,
                core_dir=g_core,
                game_rmp_path=g_path,
                core_rmp_path=c_path,
                has_game_remap=has_game,
                has_core_remap=has_core,
                summary=summary,
                content_dir_name=cd_name,
                content_dir_rmp_path=cd_path,
                has_content_dir_remap=has_cd,
            )
        )
    return pl_core_dir, items


LIBRETRO_AUTOCONFIG_ZIP_URL = (
    "https://github.com/libretro/retroarch-joypad-autoconfig/archive/refs/heads/master.zip"
)


def update_autoconfig_from_libretro(
    retroarch_dir: Path,
    platform_id: str = "",
    *,
    archive_bytes: bytes | None = None,
    timeout: int = 30,
) -> tuple[int, tuple[str, ...]]:
    """Download and extract ONLY the active platform's driver autoconfigs from libretro.

    Extracts safe `.cfg` files strictly into `<retroarch_dir>/autoconfig/<driver>/`
    with path-containment validation, avoiding clutter from unrelated OS/mobile drivers.
    Returns `(written_count, extracted_drivers)`.
    """
    import io
    import zipfile
    import requests
    from .controller_profiles import autoconfig_drivers_for_platform

    drivers = autoconfig_drivers_for_platform(platform_id)
    allowed_set = {d.lower() for d in drivers}

    raw = archive_bytes
    if raw is None:
        resp = requests.get(LIBRETRO_AUTOCONFIG_ZIP_URL, timeout=timeout)
        resp.raise_for_status()
        raw = resp.content

    ac_root = Path(retroarch_dir) / "autoconfig"
    ac_root.mkdir(parents=True, exist_ok=True)
    ac_root_resolved = ac_root.resolve()

    written = 0
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            member = info.filename.replace("\\", "/")
            parts = [p for p in member.split("/") if p]
            # Expect: <repo-root>/<driver>/<filename>.cfg
            if len(parts) != 3:
                continue
            _root_dir, drv, fname = parts
            if drv.lower() not in allowed_set:
                continue
            if not fname.lower().endswith(".cfg") or not is_safe_filename_stem(fname[:-4]):
                continue
            dest = (ac_root / drv.lower() / fname).resolve()
            try:
                dest.relative_to(ac_root_resolved)
            except ValueError:
                continue
            data = zf.read(info.filename)
            write_bytes_atomic(dest, data)
            written += 1
    return written, drivers


def resolve_core_opt_path(
    retroarch_dir: Path,
    core_dir: str,
    stem: str = "",
) -> Path | None:
    """Return a validated <retroarch_dir>/config/<core_dir>/<stem or core_dir>.opt path."""
    c_clean = (core_dir or "").strip()
    target_stem = (stem or "").strip() or c_clean
    if not is_safe_filename_stem(c_clean) or not is_safe_filename_stem(target_stem):
        return None
    config_root = (Path(retroarch_dir) / "config").resolve()
    opt_path = (config_root / c_clean / f"{target_stem}.opt").resolve()
    try:
        opt_path.relative_to(config_root)
    except ValueError:
        return None
    return opt_path


def read_core_opt_value(opt_path: Path | None, key: str) -> str:
    """Read a single key from a RetroArch .opt file (same key = "value" syntax as .rmp)."""
    if opt_path is None or not opt_path.is_file():
        return ""
    try:
        return str(parse_rmp(opt_path).get(key, "")).strip()
    except OSError:
        return ""


def write_core_opt_value(
    opt_path: Path | None,
    key: str,
    value: str,
    retroarch_dir: Path,
) -> bool:
    """Atomically set or remove a single key in a RetroArch .opt file inside config/."""
    if opt_path is None or not key.strip():
        return False
    config_root = (Path(retroarch_dir) / "config").resolve()
    resolved = opt_path.resolve()
    try:
        resolved.relative_to(config_root)
    except ValueError:
        return False
    data = parse_rmp(resolved) if resolved.is_file() else {}
    cleaned = str(value or "").strip()
    if cleaned:
        data[key] = cleaned
    else:
        data.pop(key, None)
        if not data and not resolved.is_file():
            return False
    save_rmp(resolved, data)
    return True
