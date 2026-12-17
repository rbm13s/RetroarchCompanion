"""RetroArch BIOS (system/) verification, filename case-fix, and MD5-based import."""

from __future__ import annotations

import hashlib
import logging
import os
import posixpath
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from .cleanup_manager import list_installed_cores
from .libretro_client import write_bytes_atomic
from .models import PlaylistInfo, resolve_core_info_dir
from .overlay_manager import _CORE_PLATFORM_SUFFIX_RE, _core_stem_from_path, resolve_retroarch_ref

logger = logging.getLogger(__name__)

SYSTEM_DIR_RE = re.compile(
    r'^\s*system_directory\s*=\s*"?([^"\r\n]+)"?',
    re.IGNORECASE | re.MULTILINE,
)
_NOTES_MD5_RE = re.compile(
    r"^\s*(?:[(!)\[\]!\s]+)?([A-Za-z0-9_.\-/ ()]+?)\s*\(md5\)\s*:\s*([0-9a-fA-F]{32})\b",
    re.IGNORECASE,
)

MAX_BIOS_FILE_BYTES = 64 * 1024 * 1024
MAX_IMPORT_SCAN_BYTES = 32 * 1024 * 1024

# Curated reference MD5 hashes (lowercase relative path / filename -> tuple of valid MD5s).
KNOWN_BIOS_MD5: dict[str, tuple[str, ...]] = {
    # Sony PlayStation
    "scph5500.bin": ("8dd7d5296a650fac7319bce665a6a53c",),
    "scph5501.bin": ("490f666e1afb15b7362b406ed1cea246",),
    "scph5502.bin": ("32736f17079d0b2b7024407c39bd3050",),
    "scph1001.bin": ("924e392ed05558ffdb115408c263dccf",),
    "scph7001.bin": ("1e68c231d0896b7eadcad1d7d8e76129",),
    "psxonpsp660.bin": ("c53ca5908936d412331790f4426c6c33",),
    # Sega CD / Mega-CD
    "bios_cd_u.bin": ("2efd74e3232ff260e371b99f84024f7f",),
    "bios_cd_e.bin": ("e66fa1dc5820d254611fdcdba0662372",),
    "bios_cd_j.bin": ("278a9397d192149e84e820ac621a8edd",),
    # Sega Dreamcast / NAOMI / Atomiswave
    "dc_boot.bin": ("e10c53c2f8b90bab96ead2d368858623",),
    "dc_flash.bin": ("0a93f7940c455905bea6e392dfde92a4",),
    "naomi.zip": ("eb4099aeb42ef089cfe94f8fe95e51f6",),
    "awbios.zip": ("0ec5ae5b5a5c4959fa8b43fcf8687f7c",),
    # PC Engine / TurboGrafx-CD
    "syscard3.pce": ("38179df8f4ac870017db21ebcbf53114",),
    "syscard2.pce": ("3cdd66cb4a546958e0f1c6282a99817a",),
    "syscard1.pce": ("2b5b75fe48499848f214f22c2a80e628",),
    # Nintendo
    "gba_bios.bin": ("a860e8c0b6d573d191e4ec7db1b1e4f6",),
    "gb_bios.bin": ("32fbbd84168d3482956eb3c5051637f5",),
    "gbc_bios.bin": ("dbfce9db9deaa2567f6a84fde55f9680",),
    "disksys.rom": ("ca30b50f880eb660a320674ed365ef7a",),
    # Sega Saturn
    "sega_101.bin": ("85ec9ca47d8f6807718151cbcca8b964",),
    "mpr-17933.bin": ("3240872c70984b6cbfda1586cab68dbe",),
    # 3DO
    "panafz1.bin": ("f47264dd47fe30f73ab3c010015c155b",),
    "panafz10.bin": ("51f2f43ae2f3508a14d9f56597e2d3ce",),
    "goldstar.bin": ("8639fd5e549bd6238cfee79e3e749114",),
    # Atari
    "5200.rom": ("281f20ea4320404ec820fb7ec0693b38",),
    "7800 bios (u).rom": ("0763f1ffb006ddbe32e52d497ee848ae",),
    "lynxboot.img": ("fcd403db69f54290b51035d82f835e7b",),
    # Amiga
    "kick34005.a500": ("82a21c1890cae844b3df741f2762d48d",),
    "kick40063.a600": ("e40a5dfb3d017ba8779faba30cbd1c8e",),
    "kick40068.a1200": ("646773759326fbac3b2311fd8c8793ee",),
    # ColecoVision
    "coleco.rom": ("2c66f5911e5b42b8ebe113403548eee7",),
}


@dataclass(slots=True)
class BiosRequirement:
    """Single BIOS/firmware requirement parsed from a RetroArch core .info file."""

    core_stem: str
    core_display_name: str
    rel_path: str
    description: str
    optional: bool
    expected_md5s: tuple[str, ...]
    used_by_playlists: tuple[str, ...] = ()


@dataclass(slots=True)
class BiosCheckEntry:
    """Verification status of one BIOS requirement inside RetroArch system/."""

    requirement: BiosRequirement
    status: str  # "ok", "present", "wrong_case", "bad_md5", "missing"
    expected_path: Path
    actual_path: Path | None
    actual_rel_path: str
    size_bytes: int
    actual_md5: str
    md5_match: bool | None


def _normalize_rel_posix(raw_path: str) -> str:
    cleaned = (raw_path or "").strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.lstrip("/")
    if not cleaned:
        return ""
    parts: list[str] = []
    for p in cleaned.split("/"):
        if not p or p == ".":
            continue
        if p == ".." or ":" in p:
            return ""
        parts.append(p)
    return posixpath.join(*parts) if parts else ""


def resolve_system_dir(retroarch_dir: Path) -> Path:
    """Resolve RetroArch system/ directory from retroarch.cfg or default fallback."""
    ra_dir = Path(retroarch_dir)
    ra_cfg = ra_dir / "retroarch.cfg"
    if ra_cfg.is_file():
        try:
            text = ra_cfg.read_text(encoding="utf-8-sig", errors="replace")
            matches = list(SYSTEM_DIR_RE.finditer(text))
            if matches:
                raw_val = matches[-1].group(1).split("#", 1)[0].strip().strip('"').strip("'")
                if raw_val and raw_val.casefold() != "default":
                    mapped = resolve_retroarch_ref(ra_dir, raw_val)
                    if mapped is not None:
                        return mapped
        except OSError as exc:
            logger.warning("Failed to inspect retroarch.cfg system_directory: %s", exc)
    default_sys = ra_dir / "system"
    switch_sys = ra_dir / "cores" / "system"
    if switch_sys.is_dir() and (not default_sys.is_dir() or not any(default_sys.iterdir())):
        return switch_sys
    return default_sys


def _parse_info_fields(info_path: Path) -> dict[str, str]:
    fields: dict[str, str] = {}
    text = info_path.read_text(encoding="utf-8-sig", errors="replace")
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        key = k.strip().casefold()
        val = v.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        fields[key] = val
    return fields


def _extract_notes_md5s(notes: str) -> dict[str, list[str]]:
    md5s: dict[str, list[str]] = defaultdict(list)
    if not notes:
        return md5s
    for part in notes.split("|"):
        m = _NOTES_MD5_RE.match(part.strip())
        if not m:
            continue
        name_raw = _normalize_rel_posix(m.group(1))
        digest = m.group(2).lower()
        if not name_raw:
            continue
        for key in {name_raw.casefold(), posixpath.basename(name_raw).casefold()}:
            if digest not in md5s[key]:
                md5s[key].append(digest)
    return md5s


def parse_core_info_firmware(info_path: Path) -> list[BiosRequirement]:
    """Parse firmwareN_* entries and expected MD5 hashes from a libretro .info file."""
    try:
        fields = _parse_info_fields(info_path)
    except OSError as exc:
        logger.warning("Failed to parse %s: %s", info_path, exc)
        return []

    raw_count = fields.get("firmware_count", "0")
    try:
        count = int(raw_count)
    except ValueError:
        count = 0
    if count <= 0:
        return []

    core_display = (
        fields.get("display_name") or fields.get("corename") or info_path.stem
    ).strip()
    notes_md5s = _extract_notes_md5s(fields.get("notes", ""))

    reqs: list[BiosRequirement] = []
    for idx in range(count):
        rel_path = _normalize_rel_posix(fields.get(f"firmware{idx}_path", ""))
        if not rel_path:
            continue
        desc = fields.get(f"firmware{idx}_desc", "").strip() or rel_path
        opt = fields.get(f"firmware{idx}_opt", "false").strip().lower() == "true"

        base_cf = posixpath.basename(rel_path).casefold()
        rel_cf = rel_path.casefold()
        collected: list[str] = []
        for src_list in (
            notes_md5s.get(rel_cf, ()),
            notes_md5s.get(base_cf, ()),
            KNOWN_BIOS_MD5.get(rel_cf, ()),
            KNOWN_BIOS_MD5.get(base_cf, ()),
        ):
            for digest in src_list:
                if digest not in collected:
                    collected.append(digest)

        reqs.append(
            BiosRequirement(
                core_stem=info_path.stem,
                core_display_name=core_display,
                rel_path=rel_path,
                description=desc,
                optional=opt,
                expected_md5s=tuple(collected),
            )
        )
    return reqs


def collect_playlist_core_usage(
    retroarch_dir: Path,
    playlists: Sequence[PlaylistInfo],
) -> dict[str, list[str]]:
    """Map core_stem (casefolded) -> sorted playlist names referencing that core."""
    installed = list_installed_cores(Path(retroarch_dir))
    installed_map: dict[str, str] = {}
    pcsx_stems: list[str] = []
    for raw_path in installed:
        stem = _core_stem_from_path(raw_path)
        if not stem:
            continue
        installed_map[stem.casefold()] = stem
        stripped = _CORE_PLATFORM_SUFFIX_RE.sub("", stem)
        if stripped:
            installed_map.setdefault(stripped.casefold(), stem)
        if "pcsx_rearmed" in stem.casefold():
            pcsx_stems.append(stem)

    def normalize_stem(core_path: str) -> str:
        stem = _core_stem_from_path(core_path)
        if not stem:
            return ""
        if stem.casefold() in installed_map:
            return installed_map[stem.casefold()]
        stripped = _CORE_PLATFORM_SUFFIX_RE.sub("", stem)
        if stripped and stripped.casefold() in installed_map:
            return installed_map[stripped.casefold()]
        return stem

    usage_sets: dict[str, set[str]] = defaultdict(set)
    for pl in playlists:
        if pl.name.strip().casefold() == "autobleem":
            for psx_stem in pcsx_stems or ["pcsx_rearmed_libretro"]:
                usage_sets[psx_stem.casefold()].add(pl.name)
            continue

        if pl.file_path.is_file():
            try:
                raw = pl.file_path.read_text(encoding="utf-8-sig", errors="replace")
                if raw.lstrip().startswith("{"):
                    import json

                    data = json.loads(raw)
                    if isinstance(data, dict):
                        def_stem = normalize_stem(str(data.get("default_core_path") or ""))
                        if def_stem:
                            usage_sets[def_stem.casefold()].add(pl.name)
                        for item in data.get("items") or []:
                            if isinstance(item, dict):
                                st = normalize_stem(str(item.get("core_path") or ""))
                                if st:
                                    usage_sets[st.casefold()].add(pl.name)
            except Exception:
                pass

        for g in pl.games:
            st = normalize_stem(getattr(g, "core_path", ""))
            if st:
                usage_sets[st.casefold()].add(pl.name)

    return {k: sorted(v, key=str.casefold) for k, v in usage_sets.items()}


def _resolve_info_path(stem: str, info_map: dict[str, Path]) -> Path | None:
    cf = stem.casefold()
    if cf in info_map:
        return info_map[cf]
    stripped = _CORE_PLATFORM_SUFFIX_RE.sub("", stem)
    if stripped and stripped.casefold() in info_map:
        return info_map[stripped.casefold()]
    if cf.startswith("km_") and cf[3:] in info_map:
        return info_map[cf[3:]]
    return None


def discover_bios_requirements(
    retroarch_dir: Path,
    playlists: Sequence[PlaylistInfo] = (),
    scope: str = "playlists",
) -> list[BiosRequirement]:
    """Discover deduplicated BIOS requirements for the requested scope."""
    ra_dir = Path(retroarch_dir)
    info_dir = resolve_core_info_dir(ra_dir)
    if info_dir is None:
        return []

    info_map: dict[str, Path] = {}
    try:
        for p in sorted(info_dir.glob("*.info"), key=lambda x: x.name.casefold()):
            if p.is_file():
                info_map[p.stem.casefold()] = p
    except OSError:
        return []

    if not info_map:
        return []

    usage = collect_playlist_core_usage(ra_dir, playlists)
    installed_stems = [
        s for raw in list_installed_cores(ra_dir) if (s := _core_stem_from_path(raw))
    ]

    effective_scope = scope
    if effective_scope == "playlists" and not usage:
        effective_scope = "installed" if installed_stems else "all_info"

    target_infos: list[tuple[str, Path, tuple[str, ...]]] = []
    if effective_scope == "all_info":
        for stem_cf, ipath in info_map.items():
            target_infos.append((ipath.stem, ipath, tuple(usage.get(stem_cf, ()))))
    elif effective_scope == "installed":
        seen_info: set[Path] = set()
        for stem in installed_stems:
            ipath = _resolve_info_path(stem, info_map)
            if ipath is None or ipath in seen_info:
                continue
            seen_info.add(ipath)
            pls = sorted(
                set(usage.get(stem.casefold(), ()))
                | set(usage.get(ipath.stem.casefold(), ())),
                key=str.casefold,
            )
            target_infos.append((stem, ipath, tuple(pls)))
    else:
        seen_info = set()
        for stem_cf, pl_names in usage.items():
            ipath = _resolve_info_path(stem_cf, info_map)
            if ipath is None or ipath in seen_info:
                continue
            seen_info.add(ipath)
            target_infos.append((ipath.stem, ipath, tuple(pl_names)))

    seen_reqs: set[tuple[str, str]] = set()
    results: list[BiosRequirement] = []
    for _stem, ipath, pl_tuple in target_infos:
        for req in parse_core_info_firmware(ipath):
            key = (req.core_stem.casefold(), req.rel_path.casefold())
            if key in seen_reqs:
                continue
            seen_reqs.add(key)
            results.append(
                BiosRequirement(
                    core_stem=req.core_stem,
                    core_display_name=req.core_display_name,
                    rel_path=req.rel_path,
                    description=req.description,
                    optional=req.optional,
                    expected_md5s=req.expected_md5s,
                    used_by_playlists=pl_tuple,
                )
            )

    results.sort(
        key=lambda r: (
            r.core_display_name.casefold(),
            1 if r.optional else 0,
            r.rel_path.casefold(),
        )
    )
    return results


def compute_file_md5(file_path: Path, max_bytes: int = MAX_BIOS_FILE_BYTES) -> str:
    """Compute lowercase hexadecimal MD5 digest of file_path (empty if unreadable/too large)."""
    try:
        st = file_path.stat()
        if max_bytes > 0 and st.st_size > max_bytes:
            return ""
        h = hashlib.md5()
        with open(file_path, "rb") as fh:
            while chunk := fh.read(65536):
                h.update(chunk)
        return h.hexdigest().lower()
    except OSError:
        return ""


def _index_system_dir(
    system_dir: Path,
) -> tuple[dict[str, tuple[Path, int]], dict[str, tuple[str, Path, int]]]:
    """Scan system_dir recursively preserving exact relative casing via os.scandir."""
    exact_map: dict[str, tuple[Path, int]] = {}
    cf_map: dict[str, tuple[str, Path, int]] = {}
    if not system_dir.is_dir():
        return exact_map, cf_map

    stack: list[tuple[Path, str]] = [(system_dir, "")]
    while stack:
        cur_dir, rel_prefix = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                for entry in it:
                    rel = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append((Path(entry.path), rel))
                        elif entry.is_file(follow_symlinks=False):
                            size = entry.stat(follow_symlinks=False).st_size
                            p = Path(entry.path)
                            exact_map[rel] = (p, size)
                            cf_map.setdefault(rel.casefold(), (rel, p, size))
                    except OSError:
                        continue
        except OSError:
            continue
    return exact_map, cf_map


def scan_bios_status(
    retroarch_dir: Path,
    playlists: Sequence[PlaylistInfo] = (),
    scope: str = "playlists",
) -> tuple[Path, list[BiosCheckEntry]]:
    """Inspect system/ BIOS files for existence, exact case, and MD5 validity."""
    ra_dir = Path(retroarch_dir)
    system_dir = resolve_system_dir(ra_dir)
    reqs = discover_bios_requirements(ra_dir, playlists, scope=scope)
    exact_map, cf_map = _index_system_dir(system_dir)
    md5_cache: dict[Path, str] = {}

    def get_md5(p: Path) -> str:
        if p not in md5_cache:
            md5_cache[p] = compute_file_md5(p)
        return md5_cache[p]

    entries: list[BiosCheckEntry] = []
    for req in reqs:
        expected_path = system_dir / Path(req.rel_path)
        exact_hit = exact_map.get(req.rel_path)
        if exact_hit is not None:
            act_path, size = exact_hit
            digest = get_md5(act_path)
            if req.expected_md5s:
                matched = bool(digest and digest in req.expected_md5s)
                status = "ok" if matched else "bad_md5"
            else:
                matched = None
                status = "present"
            entries.append(
                BiosCheckEntry(
                    requirement=req,
                    status=status,
                    expected_path=expected_path,
                    actual_path=act_path,
                    actual_rel_path=req.rel_path,
                    size_bytes=size,
                    actual_md5=digest,
                    md5_match=matched,
                )
            )
            continue

        cf_hit = cf_map.get(req.rel_path.casefold())
        if cf_hit is not None:
            act_rel, act_path, size = cf_hit
            digest = get_md5(act_path)
            matched = (
                bool(digest and digest in req.expected_md5s)
                if req.expected_md5s
                else None
            )
            entries.append(
                BiosCheckEntry(
                    requirement=req,
                    status="wrong_case",
                    expected_path=expected_path,
                    actual_path=act_path,
                    actual_rel_path=act_rel,
                    size_bytes=size,
                    actual_md5=digest,
                    md5_match=matched,
                )
            )
            continue

        entries.append(
            BiosCheckEntry(
                requirement=req,
                status="missing",
                expected_path=expected_path,
                actual_path=None,
                actual_rel_path="",
                size_bytes=0,
                actual_md5="",
                md5_match=None,
            )
        )

    return system_dir, entries


def fix_bios_case(
    system_dir: Path, actual_rel_path: str, expected_rel_path: str
) -> Path:
    """Fix case-only mismatches along every segment of expected_rel_path safely with rollback."""
    sys_resolved = Path(system_dir).resolve()
    cur = Path(system_dir)
    act_norm = _normalize_rel_posix(actual_rel_path)
    exp_norm = _normalize_rel_posix(expected_rel_path)
    if not act_norm or not exp_norm:
        raise ValueError(f"Unsafe BIOS relative path: {actual_rel_path!r} / {expected_rel_path!r}")
    act_parts = act_norm.split("/")
    exp_parts = exp_norm.split("/")
    if len(act_parts) != len(exp_parts):
        raise ValueError(
            f"Path depth mismatch: {actual_rel_path!r} vs {expected_rel_path!r}"
        )

    for act_seg, exp_seg in zip(act_parts, exp_parts):
        if not cur.is_dir():
            raise FileNotFoundError(cur)
        on_disk_seg = act_seg
        exact_exists = False
        case_matches: list[str] = []
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if entry.name == exp_seg:
                        exact_exists = True
                    if entry.name.casefold() == exp_seg.casefold():
                        case_matches.append(entry.name)
        except OSError:
            pass
        if case_matches:
            if act_seg in case_matches:
                on_disk_seg = act_seg
            else:
                on_disk_seg = case_matches[0]

        src = cur / on_disk_seg
        dst = cur / exp_seg
        if not dst.resolve().is_relative_to(sys_resolved):
            raise ValueError(f"Path escapes system directory: {dst}")
        if on_disk_seg != exp_seg and src.exists():
            if exact_exists:
                raise FileExistsError(
                    f"Target path with exact casing already exists: {dst}"
                )
            tmp = cur / f".casefix.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
            src.replace(tmp)
            try:
                tmp.replace(dst)
            except OSError:
                try:
                    if tmp.exists() and not src.exists():
                        tmp.replace(src)
                except OSError:
                    pass
                raise
        cur = dst
    return cur


def import_bios_file(src_path: Path, system_dir: Path, expected_rel_path: str) -> Path:
    """Copy a BIOS file atomically into system_dir/expected_rel_path."""
    rel = _normalize_rel_posix(expected_rel_path)
    if not rel:
        raise ValueError("Empty or unsafe target BIOS path")
    src = Path(src_path)
    if src.stat().st_size > MAX_BIOS_FILE_BYTES:
        raise ValueError(f"BIOS file exceeds maximum allowed size ({MAX_BIOS_FILE_BYTES} bytes): {src.name}")
    sys_resolved = Path(system_dir).resolve()
    dest = Path(system_dir) / Path(rel)
    if not dest.resolve().is_relative_to(sys_resolved):
        raise ValueError(f"Path escapes system directory: {dest}")
    write_bytes_atomic(dest, src.read_bytes())
    return dest


def match_and_import_bios_folder(
    source_dir: Path,
    system_dir: Path,
    entries: Sequence[BiosCheckEntry],
    *,
    overwrite_bad: bool = False,
) -> tuple[int, list[str]]:
    """Scan source_dir and import matching BIOS files (preferring MD5 match) into system_dir."""
    src_root = Path(source_dir)
    if not src_root.is_dir():
        return 0, []

    by_name: dict[str, Path] = {}
    by_md5: dict[str, Path] = {}
    for root, _dirs, files in os.walk(src_root):
        root_path = Path(root)
        for fname in files:
            p = root_path / fname
            try:
                st = p.stat()
            except OSError:
                continue
            if not p.is_file() or st.st_size <= 0 or st.st_size > MAX_IMPORT_SCAN_BYTES:
                continue
            by_name.setdefault(fname.casefold(), p)
            digest = compute_file_md5(p, max_bytes=MAX_IMPORT_SCAN_BYTES)
            if digest and digest not in by_md5:
                by_md5[digest] = p

    imported_rels: list[str] = []
    seen_targets: set[str] = set()
    for entry in entries:
        if entry.status != "missing" and not (overwrite_bad and entry.status == "bad_md5"):
            continue
        req = entry.requirement
        rel_cf = req.rel_path.casefold()
        if rel_cf in seen_targets:
            continue

        matched_src: Path | None = None
        for digest in req.expected_md5s:
            cand = by_md5.get(digest)
            if cand is not None:
                matched_src = cand
                break

        if matched_src is None and not req.expected_md5s:
            matched_src = by_name.get(posixpath.basename(req.rel_path).casefold())

        if matched_src is None:
            continue

        import_bios_file(matched_src, Path(system_dir), req.rel_path)
        seen_targets.add(rel_cf)
        imported_rels.append(req.rel_path)

    return len(imported_rels), imported_rels
