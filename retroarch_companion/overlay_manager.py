"""Multi-platform RetroArch overlay (GameBezels) inspection, matching, creation, and Bezel Project client."""

from __future__ import annotations

import difflib
import json
import logging
import os
import posixpath
import re
import struct
import threading
import time
import urllib.parse
import uuid
import weakref
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

import requests

from . import USER_AGENT
from .config import DEFAULT_CACHE_DIR
from .i18n import tr
from .libretro_client import PNG_MAGIC, LibretroError, RateLimitError, ThreadSessionBox, write_bytes_atomic
from .matcher import (
    GENERIC_DIRS,
    _is_variant_release,
    _looks_like_sequel_suffix,
    _region_rank,
    clean_rom_name,
    extract_path_hints,
    extract_region,
    normalize_base,
    split_archive_rom_path,
)
from .models import (
    GameEntry,
    OverlayTotalDiskStats,
    PlaylistInfo,
    PlaylistOverlayDiskStats,
    resolve_core_info_dir,
)
from .playlist_parser import sanitize_thumbnail_name
from .screenscraper_client import convert_to_png_bytes

logger = logging.getLogger(__name__)

INPUT_OVERLAY_RE = re.compile(
    r'^\s*input_overlay\s*=\s*"([^"\r\n]*)"|^\s*input_overlay\s*=\s*([^"\r\n#]+?)(?=\s*(?:#|\r?$))',
    re.IGNORECASE | re.MULTILINE,
)
INPUT_OVERLAY_ENABLE_RE = re.compile(
    r'^\s*input_overlay_enable\s*=\s*"?([^"\r\n]+)"?',
    re.IGNORECASE | re.MULTILINE,
)
INPUT_OVERLAY_OPACITY_RE = re.compile(
    r'^\s*input_overlay_opacity\s*=\s*"?([^"\r\n]+)"?',
    re.IGNORECASE | re.MULTILINE,
)
OVERLAY0_RE = re.compile(
    r'^\s*overlay0_overlay\s*=\s*"([^"\r\n]*)"|^\s*overlay0_overlay\s*=\s*([^"\r\n#]+?)(?=\s*(?:#|\r?$))',
    re.IGNORECASE | re.MULTILINE,
)

CORE_CONFIG_EXCLUDES = {
    "pcsx-rearmed",
    "pcsx-rearmed neon xtreme",
    "pcsx-rearmed peops xtreme",
    "swanstation",
    "title",
}

INTERNAL_CONFIG_DIRS = {"_retroarch defaults", "remaps", "rgui"}

# KMFDManic km_* core binaries report shortened or space/hyphen-variant corename
# strings in .info files that differ from the actual library_name compiled into .so.
KM_CORE_RUNTIME_DIR_OVERRIDES: dict[str, str] = {
    "km_fbneo_xtreme_libretro": "FinalBurn Neo",
    "km_fbneo_libretro": "FinalBurn Neo",
    "km_fbalpha2012_cps1_libretro": "FB Alpha 2012 CPS-1",
    "km_fbalpha2012_cps2_libretro": "FB Alpha 2012 CPS-2",
    "km_fbalpha2012_cps3_libretro": "FB Alpha 2012 CPS-3",
    "km_fbalpha2012_neogeo_libretro": "FB Alpha 2012 Neo Geo",
    "km_mame2003_xtreme_libretro": "MAME 2003-Xtreme",
    "km_mame2003_xtreme_amped_libretro": "MAME 2003-Xtreme",
}


@dataclass(frozen=True, slots=True)
class PlatformOverlayProfile:
    """Mapping between a RetroArch playlist and overlay core/repository settings."""

    bezels_subdir: str
    default_core_dir: str
    theme_repo: str
    sa_repo: str
    ss_system_id: str = ""


PLATFORM_OVERLAY_PROFILES: dict[str, PlatformOverlayProfile] = {
    "autobleem": PlatformOverlayProfile("PSX", "PCSX-ReARMed", "bezelproject-PSX", "bezelprojectSA-PSX", "57"),
    "sony - playstation": PlatformOverlayProfile("PSX", "PCSX-ReARMed", "bezelproject-PSX", "bezelprojectSA-PSX", "57"),
    "atari - 2600": PlatformOverlayProfile("Atari2600", "Stella 2014", "bezelproject-Atari2600", "bezelprojectSA-Atari2600", "26"),
    "atari - 5200": PlatformOverlayProfile("Atari5200", "Atari800", "bezelproject-Atari5200", "bezelprojectSA-Atari5200", ""),
    "atari - 7800": PlatformOverlayProfile("Atari7800", "ProSystem", "bezelproject-Atari7800", "bezelprojectSA-Atari7800", "41"),
    "atari - jaguar": PlatformOverlayProfile("AtariJaguar", "Virtual Jaguar", "bezelproject-AtariJaguar", "bezelprojectSA-AtariJaguar", "27"),
    "atari - lynx": PlatformOverlayProfile("AtariLynx", "Beetle Lynx", "bezelproject-AtariLynx", "bezelprojectSA-AtariLynx", ""),
    "fbneo - arcade games": PlatformOverlayProfile("MAME", "FinalBurn Neo", "bezelproject-MAME", "bezelprojectSA-MAME", "75"),
    "nec - pc engine - turbografx 16": PlatformOverlayProfile("PCEngine", "Beetle PCE", "bezelproject-PCEngine", "bezelprojectSA-PCEngine", ""),
    "nec - pc engine cd - turbografx-cd": PlatformOverlayProfile("PCE-CD", "Beetle PCE", "bezelproject-PCE-CD", "bezelprojectSA-PCE-CD", "114"),
    "nintendo - game boy": PlatformOverlayProfile("GB", "Gambatte", "bezelproject-GB", "bezelprojectSA-GB", "9"),
    "nintendo - game boy color": PlatformOverlayProfile("GBC", "Gambatte", "bezelproject-GBC", "bezelprojectSA-GBC", "10"),
    "nintendo - game boy advance": PlatformOverlayProfile("GBA", "mGBA", "bezelproject-GBA", "bezelprojectSA-GBA", "12"),
    "nintendo - nintendo 64": PlatformOverlayProfile("N64", "GLupeN64 Xtreme", "bezelproject-N64", "bezelprojectSA-N64", "14"),
    "nintendo - nintendo entertainment system": PlatformOverlayProfile("NES", "FCEUmm", "bezelproject-NES", "bezelprojectSA-NES", "3"),
    "nintendo - super nintendo entertainment system": PlatformOverlayProfile("SNES", "Snes9x", "bezelproject-SNES", "bezelprojectSA-SNES", "4"),
    "nintendo - virtual boy": PlatformOverlayProfile("Virtualboy", "Beetle VB", "bezelproject-Virtualboy", "bezelprojectSA-Virtualboy", ""),
    "sega - 32x": PlatformOverlayProfile("Sega32X", "PicoDrive", "bezelproject-Sega32X", "bezelprojectSA-Sega32X", "19"),
    "sega - dreamcast": PlatformOverlayProfile("Dreamcast", "Flycast", "bezelproject-Dreamcast", "bezelprojectSA-Dreamcast", "23"),
    "sega - game gear": PlatformOverlayProfile("GameGear", "PicoDrive", "bezelproject-GameGear", "bezelprojectSA-GameGear", "21"),
    "sega - master system - mark iii": PlatformOverlayProfile("MasterSystem", "PicoDrive", "bezelproject-MasterSystem", "bezelprojectSA-MasterSystem", "2"),
    "sega - mega drive - genesis": PlatformOverlayProfile("MegaDrive", "PicoDrive", "bezelproject-MegaDrive", "bezelprojectSA-MegaDrive", "1"),
    "sega - mega-cd - sega cd": PlatformOverlayProfile("SegaCD", "PicoDrive", "bezelproject-SegaCD", "bezelprojectSA-SegaCD", "20"),
    "sega - naomi": PlatformOverlayProfile("Naomi", "Flycast", "bezelproject-Naomi", "bezelproject-Atomiswave", "56"),
    "naomi": PlatformOverlayProfile("Naomi", "Flycast", "bezelproject-Naomi", "bezelproject-Atomiswave", "56"),
    "sony - playstation portable": PlatformOverlayProfile("PSP", "PPSSPP", "", "bezelprojectSA-PSP", "61"),
    "lowres nx": PlatformOverlayProfile("Lowres NX", "LowRes NX", "", "", ""),
}

OVERLAY_DIR_RE = re.compile(
    r'^\s*overlay_directory\s*=\s*"?([^"\r\n]+)"?',
    re.IGNORECASE | re.MULTILINE,
)
_CORE_PLATFORM_SUFFIX_RE = re.compile(
    r"_(?:libnx|vita|android|switch|wiiu|psl1ght|ps3|ps2|psp1|psp|ctr)$",
    re.IGNORECASE,
)
_PLATFORM_ROOT_PREFIX_RE = re.compile(
    r"^(?:ux\d+:/?data/retroarch/|uma\d+:/?data/retroarch/|sdmc:/?retroarch/"
    r"|sd:/?retroarch/|mass\d*:/?retroarch/|ms\d+:/?PSP/GAME/RetroArch/|ef\d+:/?PSP/GAME/RetroArch/"
    r"|/dev_hdd\d+/game/SSNE10000/USRDIR/|/media/retroarch/|/retroarch/)",
    re.IGNORECASE,
)
_OVERLAY_SUBPATH_RE = re.compile(r"(?:^|/)(overlays?/GameBezels/.+|overlays?/.+)$", re.IGNORECASE)


def get_platform_profile(playlist_name: str) -> PlatformOverlayProfile:
    """Return overlay profile for a playlist, falling back to generic defaults."""
    profile = PLATFORM_OVERLAY_PROFILES.get(playlist_name.strip().casefold())
    if profile is not None:
        return profile
    subdir = sanitize_thumbnail_name(playlist_name.strip()) or "Custom"
    return PlatformOverlayProfile(
        bezels_subdir=subdir,
        default_core_dir=subdir,
        theme_repo="",
        sa_repo="",
        ss_system_id="",
    )


def list_config_core_dirs(retroarch_dir: Path) -> list[str]:
    """Return sorted core subdirectories under <retroarch_dir>/config."""
    cfg_root = Path(retroarch_dir) / "config"
    if not cfg_root.is_dir():
        return []
    dirs: list[str] = []
    try:
        with os.scandir(cfg_root) as it:
            for entry in it:
                if entry.is_dir() and entry.name.casefold() not in INTERNAL_CONFIG_DIRS:
                    dirs.append(entry.name)
    except OSError:
        return []
    return sorted(dirs, key=str.casefold)


def _resolve_km_override(core_stem: str) -> str:
    if not core_stem:
        return ""
    cf = core_stem.casefold()
    if cf in KM_CORE_RUNTIME_DIR_OVERRIDES:
        return KM_CORE_RUNTIME_DIR_OVERRIDES[cf]
    stripped = _CORE_PLATFORM_SUFFIX_RE.sub("", core_stem).casefold()
    return KM_CORE_RUNTIME_DIR_OVERRIDES.get(stripped, "")


def _read_corename_from_info(retroarch_dir: Path, core_stem: str) -> str:
    if not core_stem:
        return ""
    km_canon = _resolve_km_override(core_stem)
    if km_canon:
        return km_canon
    stems_to_try = [core_stem]
    stripped = _CORE_PLATFORM_SUFFIX_RE.sub("", core_stem)
    if stripped and stripped != core_stem:
        stems_to_try.append(stripped)
    for base_st in list(stems_to_try):
        if base_st.casefold().startswith("km_") and len(base_st) > 3:
            stems_to_try.append(base_st[3:])
    info_dir = resolve_core_info_dir(Path(retroarch_dir))
    if info_dir is None:
        return ""
    for stem in stems_to_try:
        info_path = info_dir / f"{stem}.info"
        if not info_path.is_file():
            continue
        try:
            for line in info_path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                if line.strip().startswith("corename"):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
        except OSError:
            pass
    return ""


def _core_stem_from_path(core_path: str) -> str:
    cleaned = (core_path or "").strip()
    if not cleaned or cleaned.upper() == "DETECT":
        return ""
    base = posixpath.basename(cleaned.replace("\\", "/"))
    if ":" in base:
        base = base.rsplit(":", 1)[-1]
    stem, _ = posixpath.splitext(base)
    return stem.strip()


_CORE_BRACKET_RE = re.compile(r"\[[^\]]*\]")
_CORE_VARIANT_WORD_RE = re.compile(r"\b(?:xtreme|amped|oc|neon|peops)\b", re.IGNORECASE)
_CORE_VERSION_PAREN_RE = re.compile(r"\s*\(\d+(?:\.\d+)+\)\s*$")
_PAREN_INNER_RE = re.compile(r"\(([^()]+)\)")
_CORE_NONALNUM_RE = re.compile(r"[^a-z0-9]+")


def _clean_core_dir_name(name: str) -> str:
    cleaned = _CORE_VERSION_PAREN_RE.sub("", (name or "").strip()).strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or cleaned in {".", ".."} or ".." in cleaned:
        return ""
    return cleaned


def _compact_core_key(name: str, *, strip_variants: bool = False) -> str:
    cleaned = _CORE_VERSION_PAREN_RE.sub("", name or "")
    cleaned = _CORE_BRACKET_RE.sub(" ", cleaned)
    if strip_variants:
        cleaned = _CORE_VARIANT_WORD_RE.sub(" ", cleaned)
    return _CORE_NONALNUM_RE.sub("", cleaned.casefold())


def _match_existing_core_dir(candidate: str, existing_cf: dict[str, str]) -> str | None:
    cand = (candidate or "").strip()
    if not cand or cand.upper() == "DETECT":
        return None
    if cand.casefold() in existing_cf:
        return existing_cf[cand.casefold()]

    cand_compact = _compact_core_key(cand, strip_variants=False)
    if cand_compact:
        for _cf, actual in sorted(existing_cf.items()):
            if _compact_core_key(actual, strip_variants=False) == cand_compact:
                return actual

    cand_stripped = _compact_core_key(cand, strip_variants=True)
    if cand_stripped:
        for _cf, actual in sorted(existing_cf.items()):
            if _compact_core_key(actual, strip_variants=True) == cand_stripped:
                return actual

    for inner in _PAREN_INNER_RE.findall(cand):
        inner_clean = _clean_core_dir_name(inner)
        if not inner_clean or re.fullmatch(r"\d+(?:\.\d+)*", inner_clean):
            continue
        if inner_clean.casefold() in existing_cf:
            return existing_cf[inner_clean.casefold()]
        inner_compact = _compact_core_key(inner_clean, strip_variants=False)
        if inner_compact:
            for _cf, actual in sorted(existing_cf.items()):
                if _compact_core_key(actual, strip_variants=False) == inner_compact:
                    return actual
    return None


def detect_core_dir_for_playlist(retroarch_dir: Path, pl: PlaylistInfo) -> str:
    """Resolve the RetroArch config/<Core>/ folder name for a playlist."""
    existing_dirs = list_config_core_dirs(retroarch_dir)
    existing_cf = {d.casefold(): d for d in existing_dirs}

    if pl.name.strip().casefold() == "autobleem":
        return existing_cf.get("pcsx-rearmed", "PCSX-ReARMed")

    # 1. Inspect actual playlist core configuration first (JSON default_core_path / item core_path)
    core_stem = ""
    json_core_name = ""
    if pl.file_path.is_file():
        try:
            raw = pl.file_path.read_text(encoding="utf-8-sig", errors="replace")
            if raw.lstrip().startswith("{"):
                data = json.loads(raw)
                if isinstance(data, dict):
                    core_stem = _core_stem_from_path(str(data.get("default_core_path") or ""))
                    dcn = str(data.get("default_core_name") or "").strip()
                    if dcn and dcn.upper() != "DETECT":
                        json_core_name = dcn
                    if not core_stem:
                        for it in data.get("items", [])[:20]:
                            if isinstance(it, dict):
                                core_stem = _core_stem_from_path(str(it.get("core_path") or ""))
                                if core_stem:
                                    break
        except Exception:
            pass

    if not core_stem:
        for g in pl.games[:20]:
            core_stem = _core_stem_from_path(getattr(g, "core_path", ""))
            if core_stem:
                break

    km_canon = _resolve_km_override(core_stem) if core_stem else ""
    if km_canon and pl.name.strip().casefold() != "autobleem":
        return existing_cf.get(km_canon.casefold(), km_canon)

    corename = _read_corename_from_info(retroarch_dir, core_stem) if core_stem else ""
    item_core_name = ""
    for g in pl.games[:10]:
        if g.core_name and g.core_name.upper() != "DETECT":
            item_core_name = g.core_name
            break

    profile = PLATFORM_OVERLAY_PROFILES.get(pl.name.strip().casefold())
    candidates: list[str] = [corename, json_core_name, item_core_name]
    if profile is not None:
        candidates.append(profile.default_core_dir)

    for cand in candidates:
        matched = _match_existing_core_dir(cand, existing_cf)
        if matched is not None:
            return matched

    for cand in (corename, json_core_name, item_core_name):
        cleaned = _clean_core_dir_name(cand)
        if cleaned and cleaned.upper() != "DETECT":
            return cleaned

    if profile is not None:
        return profile.default_core_dir
    return get_platform_profile(pl.name).default_core_dir


def detect_core_dir_for_game(
    retroarch_dir: Path,
    pl: PlaylistInfo,
    game: GameEntry,
    fallback_core_dir: str,
    *,
    existing_cf: dict[str, str] | None = None,
    info_cache: dict[str, str] | None = None,
    playlist_default_core_dir: str | None = None,
) -> str:
    """Resolve RetroArch config/<Core>/ folder for one game, honoring per-item cores."""
    if pl.name.strip().casefold() == "autobleem":
        return fallback_core_dir

    core_stem = _core_stem_from_path(getattr(game, "core_path", ""))
    raw_name = (getattr(game, "core_name", "") or "").strip()
    has_name = bool(raw_name and raw_name.upper() != "DETECT")
    if not core_stem and not has_name:
        return fallback_core_dir

    if existing_cf is None:
        existing_cf = {d.casefold(): d for d in list_config_core_dirs(retroarch_dir)}

    km_canon = _resolve_km_override(core_stem) if core_stem else ""
    if km_canon:
        resolved = existing_cf.get(km_canon.casefold(), km_canon)
        if (
            playlist_default_core_dir
            and resolved.casefold() == playlist_default_core_dir.casefold()
            and fallback_core_dir
        ):
            return fallback_core_dir
        return resolved

    corename = ""
    if core_stem:
        if info_cache is not None and core_stem in info_cache:
            corename = info_cache[core_stem]
        else:
            corename = _read_corename_from_info(retroarch_dir, core_stem)
            if info_cache is not None:
                info_cache[core_stem] = corename

    matched: str | None = None
    for cand in (corename, raw_name if has_name else ""):
        matched = _match_existing_core_dir(cand, existing_cf)
        if matched is not None:
            break

    if matched is not None:
        resolved = matched
    else:
        resolved = (
            _clean_core_dir_name(corename)
            if corename
            else (_clean_core_dir_name(raw_name) if has_name else "")
        )
        if not resolved or resolved.upper() == "DETECT":
            return fallback_core_dir

    if (
        playlist_default_core_dir
        and resolved.casefold() == playlist_default_core_dir.casefold()
        and fallback_core_dir
    ):
        return fallback_core_dir
    return resolved


def resolve_core_dir_for_core_spec(
    retroarch_dir: Path,
    core_path: str,
    core_name: str = "",
    *,
    fallback_core_dir: str = "",
    existing_cf: dict[str, str] | None = None,
    info_cache: dict[str, str] | None = None,
) -> str:
    """Resolve RetroArch config/<Core>/ folder for an arbitrary (core_path, core_name) pair."""
    if existing_cf is None:
        existing_cf = {d.casefold(): d for d in list_config_core_dirs(retroarch_dir)}

    core_stem = _core_stem_from_path(core_path)
    raw_name = (core_name or "").strip()
    has_name = bool(raw_name and raw_name.upper() != "DETECT")
    if not core_stem and not has_name:
        return fallback_core_dir

    km_canon = _resolve_km_override(core_stem) if core_stem else ""
    if km_canon:
        return existing_cf.get(km_canon.casefold(), km_canon)

    corename = ""
    if core_stem:
        if info_cache is not None and core_stem in info_cache:
            corename = info_cache[core_stem]
        else:
            corename = _read_corename_from_info(retroarch_dir, core_stem)
            if info_cache is not None:
                info_cache[core_stem] = corename

    for cand in (corename, raw_name if has_name else ""):
        matched = _match_existing_core_dir(cand, existing_cf)
        if matched is not None:
            return matched

    resolved = (
        _clean_core_dir_name(corename)
        if corename
        else (_clean_core_dir_name(raw_name) if has_name else "")
    )
    if not resolved or resolved.upper() == "DETECT":
        return fallback_core_dir
    return resolved


def extract_rom_stem(rom_path: str) -> str:
    """Extract ROM filename stem from POSIX/Windows path (including zip#inner paths)."""
    if not rom_path:
        return ""
    outer, inner = split_archive_rom_path(rom_path)
    target = inner.strip() or outer.strip() if inner else outer
    normalized = target.replace("\\", "/")
    basename = posixpath.basename(normalized)
    if not basename:
        return ""
    stem, _ext = posixpath.splitext(basename)
    return stem.strip()


ARCADE_PLAYLIST_KEYWORDS: tuple[str, ...] = (
    "arcade",
    "fbneo",
    "fb alpha",
    "fba",
    "mame",
    "naomi",
    "atomiswave",
    "neo geo",
    "neogeo",
    "cp system",
    "cps1",
    "cps2",
    "cps3",
    "cps-1",
    "cps-2",
    "cps-3",
    "daphne",
    "hikaru",
    "model 2",
    "model 3",
    "cave",
)

ARCADE_CORE_KEYWORDS: tuple[str, ...] = (
    "finalburn",
    "fb alpha",
    "fbneo",
    "mame",
    "neogeo",
    "geolith",
    "daphne",
)


def is_arcade_playlist(playlist_name: str, core_dir: str = "") -> bool:
    """Return True when playlist_name or core_dir belongs to an arcade system."""
    pl_cf = (playlist_name or "").casefold()
    if any(kw in pl_cf for kw in ARCADE_PLAYLIST_KEYWORDS):
        return True
    core_cf = (core_dir or "").casefold()
    return any(kw in core_cf for kw in ARCADE_CORE_KEYWORDS)


def get_overlay_config_stem(
    label: str,
    rom_path: str,
    playlist_name: str,
    *,
    legacy_arcade_names: bool = False,
    core_dir: str = "",
    sanitized_label: str = "",
) -> str:
    """Return expected .cfg filename stem for a game's overlay config."""
    if legacy_arcade_names and is_arcade_playlist(playlist_name, core_dir):
        sanitized = sanitize_thumbnail_name(label).strip() if label else sanitized_label.strip()
        if sanitized:
            return sanitized
    return extract_rom_stem(rom_path) or sanitized_label.strip() or (
        sanitize_thumbnail_name(label).strip() if label else ""
    )


_DEVICE_PREFIX_RE = re.compile(r"^[A-Za-z0-9]+:$")


def extract_rom_dir_name(rom_path: str) -> str:
    """Extract immediate parent directory name of a ROM path (stripping #archive suffix)."""
    if not rom_path:
        return ""
    outer, _ = split_archive_rom_path(rom_path)
    outer = outer.replace("\\", "/")
    dirname = posixpath.dirname(outer.rstrip("/"))
    if not dirname:
        return ""
    base = posixpath.basename(dirname.rstrip("/")).strip()
    if not base or _DEVICE_PREFIX_RE.match(base):
        return ""
    return base


_CONTENT_DIR_CONTAINER_EXCLUDES = {
    "games",
    "roms",
    "media",
    "retroarch",
    "downloads",
    "usb",
    "iso",
    "chd",
    "pbp",
}


def detect_content_dir_name(pl: PlaylistInfo) -> str:
    """Return shared parent ROM folder name for Content-Directory Override, or '' if per-game folders."""
    if not pl.games:
        return ""
    dirs: list[str] = []
    for g in pl.games:
        d = extract_rom_dir_name(g.path)
        if d and d.casefold() not in _CONTENT_DIR_CONTAINER_EXCLUDES:
            dirs.append(d)
    if not dirs:
        return ""
    counts = Counter(dirs)
    top_dir, top_count = counts.most_common(1)[0]
    if len(pl.games) == 1:
        stem = extract_rom_stem(pl.games[0].path)
        return top_dir if top_dir.casefold() != stem.casefold() else ""
    if top_count >= max(2, len(pl.games) * 0.5):
        return top_dir
    return ""


@dataclass(slots=True)
class OverlayCandidate:
    """Candidate local per-game config or GameBezel overlay."""

    name: str
    source_kind: str  # "config" or "bezel"
    score: float
    reason: str
    config_path: Path | None = None
    bezel_cfg_path: Path | None = None
    png_path: Path | None = None


@dataclass(slots=True)
class OverlayGameItem:
    """Overlay status for a single game in a playlist."""

    playlist_name: str
    game_index: int
    label: str
    rom_path: str
    rom_stem: str
    config_path: Path
    has_config: bool
    overlay_ref: str = ""
    overlay_cfg_path: Path | None = None
    overlay_png_path: Path | None = None
    overlay_valid: bool = False
    suggestion: OverlayCandidate | None = None
    core_dir: str = ""
    orientation: str = ""
    orientation_mismatch: bool = False


def detect_overlay_orientation(
    overlay_ref: str, overlay_cfg_path: Path | None = None
) -> str:
    """Infer 'vertical' or 'horizontal' from an overlay reference/config filename."""
    name = (
        overlay_cfg_path.stem
        if overlay_cfg_path is not None
        else posixpath.basename((overlay_ref or "").replace("\\", "/"))
    ).casefold()
    if "vertical" in name:
        return "vertical"
    if "horizontal" in name:
        return "horizontal"
    return ""


def parse_input_overlay(cfg_path: Path) -> str:
    """Extract effective (last-key-wins) input_overlay path value from a RetroArch .cfg file."""
    try:
        text = cfg_path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""
    matches = list(INPUT_OVERLAY_RE.finditer(text))
    if not matches:
        return ""
    last = matches[-1]
    val = last.group(1) if last.group(1) is not None else (last.group(2) or "")
    return val.strip()


def resolve_overlays_dir(retroarch_dir: Path) -> Path:
    """Resolve RetroArch overlay root (overlay/ on Retroboot, overlays/ on PC/Switch/Vita)."""
    ra_dir = Path(retroarch_dir)
    ra_cfg = ra_dir / "retroarch.cfg"
    if ra_cfg.is_file():
        try:
            text = ra_cfg.read_text(encoding="utf-8-sig", errors="replace")
            matches = list(OVERLAY_DIR_RE.finditer(text))
            if matches:
                raw_val = matches[-1].group(1).strip().strip('"').strip("'")
                if raw_val and raw_val.casefold() != "default":
                    mapped = resolve_retroarch_ref(ra_dir, raw_val)
                    if mapped is not None:
                        return mapped
        except OSError:
            pass
    if (ra_dir / "overlays").is_dir():
        return ra_dir / "overlays"
    if (ra_dir / "overlay").is_dir():
        return ra_dir / "overlay"
    return ra_dir / "overlay"


def _ensure_within(path: Path, root: Path, label: str = "path") -> Path:
    resolved_root = Path(root).resolve()
    resolved_path = Path(path).resolve()
    if not resolved_path.is_relative_to(resolved_root):
        raise ValueError(f"{label} escapes target root: {path}")
    return resolved_path


def resolve_retroarch_ref(retroarch_dir: Path, ref_path: str) -> Path | None:
    """Resolve RetroArch ':/overlay/...', relative, or console/absolute overlay paths."""
    ref = ref_path.strip().strip('"').strip("'")
    if not ref:
        return None
    ra_dir = Path(retroarch_dir)
    ra_resolved = ra_dir.resolve()

    def _checked(target: Path) -> Path | None:
        try:
            return target if target.resolve().is_relative_to(ra_resolved) else None
        except OSError:
            return None

    if ref.startswith(":/") or ref.startswith(":\\"):
        rel = ref[2:].replace("\\", "/").lstrip("/")
        return _checked(ra_dir / Path(rel))

    posix_ref = ref.replace("\\", "/")
    stripped = _PLATFORM_ROOT_PREFIX_RE.sub("", posix_ref)
    if stripped != posix_ref:
        return _checked(ra_dir / Path(stripped.lstrip("/")))

    p = Path(ref)
    if p.is_absolute():
        if p.exists():
            return p
        sub_m = _OVERLAY_SUBPATH_RE.search(posix_ref)
        if sub_m:
            return _checked(ra_dir / Path(sub_m.group(1).lstrip("/")))
        return p

    sub_m = _OVERLAY_SUBPATH_RE.search(posix_ref)
    if posix_ref.startswith("/") or ":" in posix_ref.split("/", 1)[0]:
        if sub_m:
            return _checked(ra_dir / Path(sub_m.group(1).lstrip("/")))
        return None
    return _checked(ra_dir / Path(posix_ref.lstrip("/")))


def parse_overlay_png_path(overlay_cfg_path: Path) -> Path | None:
    """Read overlay0_overlay from an overlay .cfg and resolve its PNG path."""
    if not overlay_cfg_path.is_file():
        return None
    try:
        text = overlay_cfg_path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    matches = list(OVERLAY0_RE.finditer(text))
    if not matches:
        return None
    last_m = matches[-1]
    raw_ref = (last_m.group(1) if last_m.group(1) is not None else (last_m.group(2) or "")).strip().strip('"').strip("'")
    if not raw_ref:
        return None
    norm_ref = raw_ref.replace("\\", "/")
    if Path(norm_ref).is_absolute():
        return None
    cfg_dir_resolved = overlay_cfg_path.parent.resolve()
    candidate = overlay_cfg_path.parent / Path(norm_ref)
    try:
        if not candidate.resolve().is_relative_to(cfg_dir_resolved):
            return None
    except OSError:
        return None
    if candidate.is_file():
        return candidate
    target_cf = candidate.name.casefold()
    try:
        with os.scandir(candidate.parent) as it:
            for entry in it:
                if entry.name.casefold() == target_cf and entry.is_file():
                    return Path(entry.path)
    except OSError:
        pass
    return candidate


def find_game_screenshot(
    retroarch_dir: Path,
    playlist_name: str,
    label: str,
    sanitized_name: str = "",
) -> Path | None:
    """Return local Named_Snaps or Named_Titles PNG for a game (never Named_Boxarts)."""
    pl_name = (playlist_name or "").strip()
    stem = sanitized_name.strip() or sanitize_thumbnail_name(label or "").strip()
    if not pl_name or not stem:
        return None
    thumbs_root = Path(retroarch_dir) / "thumbnails" / pl_name
    for thumb_type in ("Named_Snaps", "Named_Titles"):
        cand = thumbs_root / thumb_type / f"{stem}.png"
        try:
            if cand.is_file() and cand.stat().st_size > 0:
                return cand
        except OSError:
            continue
    return None


def read_png_dimensions(png_path: Path) -> tuple[int, int] | None:
    """Read (width, height) from a PNG IHDR chunk without loading full pixel data."""
    try:
        with open(png_path, "rb", buffering=0) as fh:
            hdr = fh.read(24)
    except OSError:
        return None
    if len(hdr) < 24 or hdr[:8] != PNG_MAGIC or hdr[12:16] != b"IHDR":
        return None
    w, h = struct.unpack(">II", hdr[16:24])
    if w > 0 and h > 0:
        return int(w), int(h)
    return None


def detect_game_orientation(
    retroarch_dir: Path,
    playlist_name: str,
    label: str,
    sanitized_name: str = "",
) -> str:
    """Detect 'vertical', 'horizontal', or 'unknown' from game screenshot dimensions."""
    shot = find_game_screenshot(retroarch_dir, playlist_name, label, sanitized_name)
    if shot is None:
        return "unknown"
    dims = read_png_dimensions(shot)
    if dims is None:
        return "unknown"
    w, h = dims
    return "vertical" if h > w else "horizontal"


def is_vertical_game(
    retroarch_dir: Path,
    playlist_name: str,
    label: str,
    sanitized_name: str = "",
) -> bool:
    """Return True iff the game's downloaded screenshot is taller than wide."""
    return (
        detect_game_orientation(retroarch_dir, playlist_name, label, sanitized_name)
        == "vertical"
    )


def select_system_bezel_for_orientation(
    stems: Sequence[str], vertical: bool = False
) -> str | None:
    """Pick a vertical or horizontal universal system bezel stem from stems."""
    if not stems:
        return None
    if vertical:
        return next((s for s in stems if "vertical" in s.casefold()), None)
    return next(
        (s for s in stems if "horizontal" in s.casefold()),
        next((s for s in stems if "vertical" not in s.casefold()), stems[0]),
    )


def find_vertical_local_cfg(
    horizontal_cfg: Path,
    retroarch_dir: Path,
    bezels_subdir: str,
) -> Path | None:
    """Find a local vertical system overlay .cfg matching a horizontal fallback .cfg."""
    stem = horizontal_cfg.stem
    if "horizontal" in stem.casefold():
        vert_stem = re.sub("horizontal", "Vertical", stem, flags=re.IGNORECASE)
        sibling = horizontal_cfg.parent / f"{vert_stem}{horizontal_cfg.suffix}"
        if sibling.is_file():
            png_p = parse_overlay_png_path(sibling)
            if png_p is not None and png_p.is_file():
                return sibling

    for s, cfg_path in list_local_system_overlays(retroarch_dir, bezels_subdir):
        if "vertical" in s.casefold() and cfg_path.is_file():
            return cfg_path
    return None


def find_horizontal_local_cfg(
    retroarch_dir: Path,
    bezels_subdir: str = "MAME",
    known_system_stems: set[str] | None = None,
) -> Path | None:
    """Find a local horizontal universal system overlay .cfg (e.g. MAME-Horizontal.cfg)."""
    overlays = list_local_system_overlays(
        retroarch_dir, bezels_subdir, known_system_stems=known_system_stems
    )
    for stem, cfg_path in overlays:
        if "horizontal" in stem.casefold() and cfg_path.is_file():
            return cfg_path
    for stem, cfg_path in overlays:
        if "vertical" not in stem.casefold() and cfg_path.is_file():
            return cfg_path
    return None


def find_arcade_core_dirs(
    retroarch_dir: Path,
    playlists: Sequence[PlaylistInfo] = (),
) -> list[str]:
    """Return deduplicated pure arcade core directory names under config/ or arcade playlists."""
    ra_dir = Path(retroarch_dir)
    by_cf: dict[str, str] = {}

    def _maybe_add(core_dir: str) -> None:
        cleaned = (core_dir or "").strip()
        if not cleaned:
            return
        cf = cleaned.casefold()
        if any(kw in cf for kw in ARCADE_CORE_KEYWORDS):
            by_cf.setdefault(cf, cleaned)

    for d in list_config_core_dirs(ra_dir):
        _maybe_add(d)

    existing_cf = {d.casefold(): d for d in list_config_core_dirs(ra_dir)}
    info_cache: dict[str, str] = {}
    for pl in playlists:
        if pl.name.casefold() == "applications":
            continue
        pl_core = detect_core_dir_for_playlist(ra_dir, pl)
        if is_arcade_playlist(pl.name, pl_core):
            _maybe_add(pl_core)
            for g in pl.games:
                g_core = detect_core_dir_for_game(
                    ra_dir,
                    pl,
                    g,
                    pl_core,
                    existing_cf=existing_cf,
                    info_cache=info_cache,
                    playlist_default_core_dir=pl_core,
                )
                _maybe_add(g_core)

    return sorted(by_cf.values(), key=str.casefold)


def apply_default_horizontal_arcade_overlays(
    retroarch_dir: Path,
    horizontal_cfg: Path,
    playlists: Sequence[PlaylistInfo] = (),
    *,
    fix_retroarch_cfg_vertical: bool = True,
    fix_horizontal_game_cfgs: bool = True,
    legacy_arcade_names: bool = False,
) -> dict[str, list[Path]]:
    """Assign horizontal_cfg as default overlay for arcade cores, arcade content dirs, and misconfigured games."""
    ra_dir = Path(retroarch_dir)
    hz_cfg = Path(horizontal_cfg)
    result: dict[str, list[Path]] = {
        "core_overrides": [],
        "dir_overrides": [],
        "retroarch_cfg": [],
        "game_cfgs": [],
    }
    seen_targets: set[Path] = set()

    for core_dir in find_arcade_core_dirs(ra_dir, playlists):
        dest_cfg = ra_dir / "config" / core_dir / f"{core_dir}.cfg"
        create_config_for_bezel(hz_cfg, dest_cfg, ra_dir, enable_overlay=True)
        resolved = dest_cfg.resolve()
        if resolved not in seen_targets:
            seen_targets.add(resolved)
            result["core_overrides"].append(dest_cfg)

    existing_cf = {d.casefold(): d for d in list_config_core_dirs(ra_dir)}
    info_cache: dict[str, str] = {}

    for pl in playlists:
        if pl.name.casefold() == "applications":
            continue
        pl_core = detect_core_dir_for_playlist(ra_dir, pl)
        if not is_arcade_playlist(pl.name, pl_core):
            continue

        content_dir = detect_content_dir_name(pl)
        if content_dir:
            dir_cfg = ra_dir / "config" / pl_core / f"{content_dir}.cfg"
            if dir_cfg.resolve() not in seen_targets:
                create_config_for_bezel(hz_cfg, dir_cfg, ra_dir, enable_overlay=True)
                seen_targets.add(dir_cfg.resolve())
                result["dir_overrides"].append(dir_cfg)

        if fix_horizontal_game_cfgs:
            for g in pl.games:
                g_core = detect_core_dir_for_game(
                    ra_dir,
                    pl,
                    g,
                    pl_core,
                    existing_cf=existing_cf,
                    info_cache=info_cache,
                    playlist_default_core_dir=pl_core,
                )
                stem = get_overlay_config_stem(
                    g.label,
                    g.path,
                    pl.name,
                    legacy_arcade_names=legacy_arcade_names,
                    core_dir=g_core,
                    sanitized_label=g.sanitized_name,
                )
                game_cfg = ra_dir / "config" / g_core / f"{stem}.cfg"
                if not game_cfg.is_file():
                    continue
                ref = parse_input_overlay(game_cfg)
                if not ref:
                    continue
                ov_cfg = resolve_retroarch_ref(ra_dir, ref)
                if detect_overlay_orientation(ref, ov_cfg) != "vertical":
                    continue
                if (
                    detect_game_orientation(
                        ra_dir, pl.name, g.label, getattr(g, "sanitized_name", "")
                    )
                    == "horizontal"
                ):
                    create_config_for_bezel(hz_cfg, game_cfg, ra_dir, enable_overlay=True)
                    result["game_cfgs"].append(game_cfg)

    if fix_retroarch_cfg_vertical:
        ra_cfg = ra_dir / "retroarch.cfg"
        if ra_cfg.is_file():
            ref = parse_input_overlay(ra_cfg)
            ov_cfg = resolve_retroarch_ref(ra_dir, ref) if ref else None
            if ref and detect_overlay_orientation(ref, ov_cfg) == "vertical":
                create_config_for_bezel(hz_cfg, ra_cfg, ra_dir, enable_overlay=True)
                result["retroarch_cfg"].append(ra_cfg)

    return result


def is_ps1_playlist(pl: PlaylistInfo) -> bool:
    """Return True if playlist targets PlayStation 1 (AutoBleem / Sony - PlayStation)."""
    name_cf = pl.name.casefold()
    repo_cf = (pl.repo_name or "").casefold()
    return name_cf in {"autobleem", "sony - playstation"} or repo_cf == "sony_-_playstation"


class OverlayManager:
    """Scans, matches, renames, duplicates, and creates RetroArch overlay configurations."""

    def __init__(
        self,
        retroarch_dir: Path,
        core_dir: str = "PCSX-ReARMed",
        bezels_subdir: str = "PSX",
    ) -> None:
        self.retroarch_dir = Path(retroarch_dir)
        self.core_dir = core_dir
        self.bezels_subdir = bezels_subdir

        self.config_dir = self.retroarch_dir / "config" / self.core_dir
        self.overlay_dir = resolve_overlays_dir(self.retroarch_dir)
        self.bezels_dir = self.overlay_dir / "GameBezels" / self.bezels_subdir

        self._cfg_paths: dict[str, Path] = {}
        self._cfg_casefold: dict[str, str] = {}
        self._core_cfg_paths: dict[str, dict[str, Path]] = {}
        self._core_cfg_casefold: dict[str, dict[str, str]] = {}
        self._bezel_cfg_paths: dict[str, Path] = {}
        self._bezel_cfg_casefold: dict[str, str] = {}
        self._bezel_png_paths: dict[str, Path] = {}
        self._bezel_png_casefold: dict[str, str] = {}

        self._all_stems: list[str] = []
        self._exact_set: set[str] = set()
        self._lower_map: dict[str, list[str]] = defaultdict(list)
        self._norm_base_map: dict[str, list[str]] = defaultdict(list)
        self._compact_base_map: dict[str, list[str]] = defaultdict(list)
        self._unique_norm_bases: list[tuple[str, frozenset[str], list[str]]] = []
        self._png_cache: dict[tuple[str, str], Path | None] = {}
        self._match_cache: dict[tuple[str, str, int], list[OverlayCandidate]] = {}
        self._lock = threading.RLock()

    def _rebuild_search_maps(self) -> None:
        self._all_stems = sorted(
            set(self._cfg_paths.keys()) | set(self._bezel_cfg_paths.keys()),
            key=str.casefold,
        )
        self._exact_set = set(self._all_stems)
        self._lower_map.clear()
        self._norm_base_map.clear()
        self._compact_base_map.clear()
        self._match_cache.clear()

        for stem in self._all_stems:
            self._lower_map[stem.casefold()].append(stem)
            nb = normalize_base(stem)
            if nb:
                self._norm_base_map[nb].append(stem)
            cb = nb.replace(" ", "")
            if cb:
                self._compact_base_map[cb].append(stem)

        self._unique_norm_bases = [
            (nb, frozenset(nb.split()), stems)
            for nb, stems in self._norm_base_map.items()
        ]

    def _scan_core_config_dir(
        self, core_dir: str
    ) -> tuple[dict[str, Path], dict[str, str]]:
        core_cf = core_dir.casefold()
        if core_cf in self._core_cfg_paths:
            return self._core_cfg_paths[core_cf], self._core_cfg_casefold[core_cf]

        cfg_paths: dict[str, Path] = {}
        cfg_cf: dict[str, str] = {}
        cfg_dir = self.retroarch_dir / "config" / core_dir
        excludes = CORE_CONFIG_EXCLUDES | {core_cf}
        if cfg_dir.is_dir():
            try:
                with os.scandir(cfg_dir) as it:
                    for entry in it:
                        if not entry.name.lower().endswith(".cfg") or not entry.is_file():
                            continue
                        stem = entry.name[:-4]
                        if stem.casefold() in excludes:
                            continue
                        cfg_paths[stem] = Path(entry.path)
                        cfg_cf.setdefault(stem.casefold(), stem)
            except OSError as exc:
                logger.warning("Failed to scan config dir %s: %s", cfg_dir, exc)

        self._core_cfg_paths[core_cf] = cfg_paths
        self._core_cfg_casefold[core_cf] = cfg_cf
        return cfg_paths, cfg_cf

    def scan_local_index(self, extra_core_dirs: Sequence[str] = ()) -> None:
        """Scan local core config/*.cfg and GameBezels/*.cfg+png via os.scandir."""
        with self._lock:
            self._scan_local_index_locked(extra_core_dirs)

    def _scan_local_index_locked(self, extra_core_dirs: Sequence[str] = ()) -> None:
        self._cfg_paths.clear()
        self._cfg_casefold.clear()
        self._core_cfg_paths.clear()
        self._core_cfg_casefold.clear()
        self._bezel_cfg_paths.clear()
        self._bezel_cfg_casefold.clear()
        self._bezel_png_paths.clear()
        self._bezel_png_casefold.clear()
        self._png_cache.clear()

        primary_paths, primary_cf = self._scan_core_config_dir(self.core_dir)
        self._cfg_paths.update(primary_paths)
        self._cfg_casefold.update(primary_cf)

        for extra_dir in extra_core_dirs:
            cleaned = (extra_dir or "").strip()
            if not cleaned or cleaned.casefold() in self._core_cfg_paths:
                continue
            extra_paths, _extra_cf = self._scan_core_config_dir(cleaned)
            for stem, p in extra_paths.items():
                self._cfg_paths.setdefault(stem, p)
                self._cfg_casefold.setdefault(stem.casefold(), stem)

        if self.bezels_dir.is_dir():
            try:
                with os.scandir(self.bezels_dir) as it:
                    for entry in it:
                        if not entry.is_file():
                            continue
                        low = entry.name.lower()
                        p = Path(entry.path)
                        if low.endswith(".cfg"):
                            stem = entry.name[:-4]
                            self._bezel_cfg_paths[stem] = p
                            self._bezel_cfg_casefold.setdefault(stem.casefold(), stem)
                        elif low.endswith(".png"):
                            self._bezel_png_paths[entry.name] = p
                            self._bezel_png_casefold.setdefault(entry.name.casefold(), entry.name)
            except OSError as exc:
                logger.warning("Failed to scan bezels dir %s: %s", self.bezels_dir, exc)

        self._rebuild_search_maps()

    def _make_candidate(self, stem: str, score: float, reason: str) -> OverlayCandidate:
        cfg_path = self._cfg_paths.get(stem)
        bezel_cfg_path = self._bezel_cfg_paths.get(stem)
        source_kind = "config" if cfg_path is not None else "bezel"
        return OverlayCandidate(
            name=stem,
            source_kind=source_kind,
            score=round(min(1.0, max(0.0, score)), 4),
            reason=reason,
            config_path=cfg_path,
            bezel_cfg_path=bezel_cfg_path,
            png_path=None,
        )

    def resolve_candidate_png(self, candidate: OverlayCandidate) -> Path | None:
        """Lazily resolve the PNG image path behind a local config or GameBezel candidate."""
        key = (candidate.source_kind, candidate.name)
        with self._lock:
            if key in self._png_cache:
                cached = self._png_cache[key]
                candidate.png_path = cached
                return cached

        png_path: Path | None = None
        if candidate.png_path is not None and candidate.png_path.is_file():
            png_path = candidate.png_path
        elif candidate.config_path is not None and candidate.config_path.is_file():
            ref = parse_input_overlay(candidate.config_path)
            bezel_cfg = resolve_retroarch_ref(self.retroarch_dir, ref) if ref else None
            if bezel_cfg is not None:
                png_path = parse_overlay_png_path(bezel_cfg)
        elif candidate.bezel_cfg_path is not None and candidate.bezel_cfg_path.is_file():
            png_path = parse_overlay_png_path(candidate.bezel_cfg_path)

        if png_path is not None and not png_path.is_file():
            png_path = None
        with self._lock:
            self._png_cache[key] = png_path
        candidate.png_path = png_path
        return png_path

    def match_overlay(
        self, label: str, rom_path: str, top_n: int = 10
    ) -> list[OverlayCandidate]:
        """Find best matching local config/GameBezel candidates for a game."""
        with self._lock:
            return self._match_overlay_locked(label, rom_path, top_n)

    def _match_overlay_locked(
        self, label: str, rom_path: str, top_n: int = 10
    ) -> list[OverlayCandidate]:
        if not self._all_stems:
            return []

        cache_key = (label, rom_path, top_n)
        cached = self._match_cache.get(cache_key)
        if cached is not None:
            return list(cached)

        rom_stem = extract_rom_stem(rom_path)
        folder_hint, _ = extract_path_hints(split_archive_rom_path(rom_path)[0])
        preferred_region = (
            extract_region(rom_stem)
            or (extract_region(folder_hint) if folder_hint else None)
            or extract_region(label)
        )

        best_by_name: dict[str, OverlayCandidate] = {}

        def add_match(stem: str, score: float, reason: str) -> None:
            existing = best_by_name.get(stem)
            if existing is None or score > existing.score:
                best_by_name[stem] = self._make_candidate(stem, score, reason)

        raw_sources: list[tuple[str, str, float]] = []
        if rom_stem:
            raw_sources.append((rom_stem, tr("ROM"), 1.00))
        if folder_hint and folder_hint != rom_stem:
            raw_sources.append((folder_hint, tr("папка"), 0.99))
        if label and label not in (rom_stem, folder_hint):
            raw_sources.append((label, tr("название"), 0.98))

        # Stage 1 & 2: Exact and case-insensitive exact match
        for src, src_kind, base_score in raw_sources:
            if src in self._exact_set:
                add_match(src, base_score, tr("Точное ({kind})", kind=src_kind))
            san = sanitize_thumbnail_name(src)
            if san in self._exact_set:
                add_match(san, base_score, tr("Точное ({kind})", kind=src_kind))
            for hit in self._lower_map.get(src.casefold(), []):
                add_match(hit, min(base_score, 0.98), tr("Без регистра ({kind})", kind=src_kind))
            if san != src:
                for hit in self._lower_map.get(san.casefold(), []):
                    add_match(hit, min(base_score, 0.98), tr("Без регистра ({kind})", kind=src_kind))

        # Stage 3: Cleaned ROM name
        for src, src_kind, _ in raw_sources:
            cleaned = clean_rom_name(src)
            if cleaned in self._exact_set:
                add_match(cleaned, 0.96, tr("Очищенное имя ({kind})", kind=src_kind))
            for hit in self._lower_map.get(cleaned.casefold(), []):
                add_match(hit, 0.96, tr("Очищенное имя ({kind})", kind=src_kind))

        # Stage 4: Normalized base title
        query_norms: list[tuple[str, str]] = []
        for src, src_kind, _ in raw_sources:
            nb = normalize_base(src)
            if nb and not any(existing_nb == nb for existing_nb, _ in query_norms):
                query_norms.append((nb, src_kind))
            for hit in self._norm_base_map.get(nb, []):
                add_match(hit, 0.94, tr("Базовое название ({kind})", kind=src_kind))

        # Stage 5: Spaceless compact base title
        for nb, src_kind in query_norms:
            cb = nb.replace(" ", "")
            for hit in self._compact_base_map.get(cb, []):
                add_match(hit, 0.92, tr("Без пробелов ({kind})", kind=src_kind))

        def sort_key(c: OverlayCandidate) -> tuple:
            return (
                -round(c.score, 4),
                _region_rank(c.name, preferred_region),
                1 if _is_variant_release(c.name) else 0,
                0 if c.source_kind == "config" else 1,
                len(c.name),
                c.name.casefold(),
            )

        strong_hits = [c for c in best_by_name.values() if c.score >= 0.92]
        if len(strong_hits) >= top_n or (top_n == 1 and strong_hits):
            ranked = sorted(best_by_name.values(), key=sort_key)[:top_n]
            self._match_cache[cache_key] = ranked
            return list(ranked)

        # Stage 6 & 7: Word-prefix subtitle & fuzzy matching
        for nb, src_kind in query_norms:
            if not nb:
                continue
            q_tokens = nb.split()
            q_token_set = frozenset(q_tokens)
            q_len = len(nb)
            sm = difflib.SequenceMatcher(None, "", nb)

            for r_nb, r_token_set, r_stems in self._unique_norm_bases:
                if (
                    len(q_tokens) >= 2
                    and r_nb.startswith(nb + " ")
                    and not _looks_like_sequel_suffix(r_nb[len(nb) + 1 :])
                ):
                    score = 0.87 + 0.03 * (len(nb) / max(1, len(r_nb)))
                    for rs in r_stems:
                        add_match(rs, score, tr("Подзаголовок ({kind})", kind=src_kind))
                    continue

                len_ratio = min(q_len, len(r_nb)) / max(q_len, len(r_nb), 1)
                if len_ratio < 0.50 and not (q_token_set & r_token_set):
                    continue
                if not (q_token_set & r_token_set) and nb[:2] != r_nb[:2]:
                    continue

                sm.set_seq1(r_nb)
                if sm.real_quick_ratio() < 0.62 or sm.quick_ratio() < 0.62:
                    continue
                seq_ratio = sm.ratio()
                if seq_ratio < 0.62:
                    continue

                union_len = len(q_token_set | r_token_set)
                jaccard = len(q_token_set & r_token_set) / union_len if union_len else 0.0
                combined = 0.70 * seq_ratio + 0.30 * jaccard
                fuzzy_score = min(0.89, combined)
                if fuzzy_score >= 0.60:
                    for rs in r_stems:
                        add_match(rs, fuzzy_score, tr("Нечёткое ({kind})", kind=src_kind))

        ranked = sorted(best_by_name.values(), key=sort_key)[:top_n]
        self._match_cache[cache_key] = ranked
        return list(ranked)

    def search_local(self, query: str, limit: int = 80) -> list[OverlayCandidate]:
        """Interactive search across all indexed local configs and GameBezels."""
        q = query.strip()
        if not q:
            return [
                self._make_candidate(stem, 1.0, tr("Локальный список"))
                for stem in self._all_stems[:limit]
            ]

        q_lower = q.casefold()
        q_norm = normalize_base(q)
        results: list[OverlayCandidate] = []
        seen: set[str] = set()

        for stem in self._all_stems:
            low = stem.casefold()
            if q_lower in low:
                score = 1.0 if low == q_lower else (0.95 if low.startswith(q_lower) else 0.88)
                results.append(self._make_candidate(stem, score, tr("Поиск по подстроке")))
                seen.add(stem)

        if len(results) < limit and q_norm:
            q_tokens = frozenset(q_norm.split())
            sm = difflib.SequenceMatcher(None, "", q_norm)
            for r_nb, r_token_set, r_stems in self._unique_norm_bases:
                if not (q_tokens & r_token_set) and q_norm[:1] != r_nb[:1]:
                    continue
                sm.set_seq1(r_nb)
                if sm.quick_ratio() < 0.55:
                    continue
                ratio = sm.ratio()
                if ratio >= 0.55:
                    for rs in r_stems:
                        if rs not in seen:
                            results.append(
                                self._make_candidate(rs, ratio * 0.85, tr("Похожее название"))
                            )
                            seen.add(rs)

        results.sort(
            key=lambda c: (
                -c.score,
                0 if c.source_kind == "config" else 1,
                len(c.name),
                c.name.casefold(),
            )
        )
        return results[:limit]

    def inspect_playlists(
        self,
        playlists: list[PlaylistInfo],
        ps1_only: bool = False,
        legacy_arcade_names: bool = False,
    ) -> list[OverlayGameItem]:
        """Inspect playlists and report per-game overlay config status and matches."""
        existing_cf = {d.casefold(): d for d in list_config_core_dirs(self.retroarch_dir)}
        info_cache: dict[str, str] = {}
        resolved_games: list[tuple[PlaylistInfo, int, GameEntry, str]] = []
        extra_core_dirs: list[str] = []
        seen_core_cfs: set[str] = {self.core_dir.casefold()}

        for pl in playlists:
            if ps1_only and not is_ps1_playlist(pl):
                continue
            pl_default_core = detect_core_dir_for_playlist(self.retroarch_dir, pl)
            for idx, game in enumerate(pl.games):
                game_core_dir = detect_core_dir_for_game(
                    self.retroarch_dir,
                    pl,
                    game,
                    self.core_dir,
                    existing_cf=existing_cf,
                    info_cache=info_cache,
                    playlist_default_core_dir=pl_default_core,
                )
                resolved_games.append((pl, idx, game, game_core_dir))
                gc_cf = game_core_dir.casefold()
                if gc_cf not in seen_core_cfs:
                    seen_core_cfs.add(gc_cf)
                    extra_core_dirs.append(game_core_dir)

        self.scan_local_index(extra_core_dirs=extra_core_dirs)
        items: list[OverlayGameItem] = []
        has_local_index = bool(self._all_stems)
        overlay_cfg_cache: dict[str, tuple[Path | None, bool]] = {}
        shot_maps: dict[str, dict[str, Path]] = {}

        def _get_shot_map(playlist_name: str) -> dict[str, Path]:
            cached_map = shot_maps.get(playlist_name)
            if cached_map is not None:
                return cached_map
            mapping: dict[str, Path] = {}
            thumbs_root = self.retroarch_dir / "thumbnails" / playlist_name
            for t_type in ("Named_Snaps", "Named_Titles"):
                folder = thumbs_root / t_type
                if not folder.is_dir():
                    continue
                try:
                    with os.scandir(folder) as it:
                        for entry in it:
                            if not entry.name.lower().endswith(".png"):
                                continue
                            try:
                                if entry.is_file() and entry.stat().st_size > 0:
                                    mapping.setdefault(
                                        entry.name[:-4].casefold(), Path(entry.path)
                                    )
                            except OSError:
                                continue
                except OSError:
                    continue
            shot_maps[playlist_name] = mapping
            return mapping

        def _detect_orient_fast(pl_name: str, g_core_dir: str, game: GameEntry) -> str:
            if not is_arcade_playlist(pl_name, g_core_dir):
                return ""
            stem = game.sanitized_name.strip() or sanitize_thumbnail_name(game.label or "").strip()
            if not stem:
                return ""
            shot = _get_shot_map(pl_name).get(stem.casefold())
            if shot is None:
                return ""
            dims = read_png_dimensions(shot)
            if dims is None:
                return ""
            return "vertical" if dims[1] > dims[0] else "horizontal"

        for pl, idx, game, game_core_dir in resolved_games:
            rom_stem = get_overlay_config_stem(
                game.label,
                game.path,
                pl.name,
                legacy_arcade_names=legacy_arcade_names,
                core_dir=game_core_dir,
                sanitized_label=game.sanitized_name,
            )
            core_cf = game_core_dir.casefold()
            core_cfg_paths = self._core_cfg_paths.get(core_cf, {})
            core_cfg_cf = self._core_cfg_casefold.get(core_cf, {})
            expected_cfg = self.retroarch_dir / "config" / game_core_dir / f"{rom_stem}.cfg"

            matched_stem: str | None = None
            if rom_stem in core_cfg_paths:
                matched_stem = rom_stem
            elif rom_stem.casefold() in core_cfg_cf:
                matched_stem = core_cfg_cf[rom_stem.casefold()]

            if matched_stem is not None:
                actual_cfg = core_cfg_paths[matched_stem]
                overlay_ref = parse_input_overlay(actual_cfg)
                overlay_cfg = (
                    resolve_retroarch_ref(self.retroarch_dir, overlay_ref)
                    if overlay_ref
                    else None
                )
                overlay_png: Path | None = None
                valid = False
                if overlay_cfg is not None:
                    ov_key = str(overlay_cfg).casefold()
                    cached_ov = overlay_cfg_cache.get(ov_key)
                    if cached_ov is None:
                        png_cand = parse_overlay_png_path(overlay_cfg)
                        is_ok = bool(png_cand and png_cand.is_file())
                        cached_ov = (png_cand if is_ok else None, is_ok)
                        overlay_cfg_cache[ov_key] = cached_ov
                    overlay_png, valid = cached_ov
                orient = _detect_orient_fast(pl.name, game_core_dir, game)
                ov_orient = detect_overlay_orientation(overlay_ref, overlay_cfg)
                mismatch = bool(
                    (orient == "vertical" and ov_orient == "horizontal")
                    or (orient == "horizontal" and ov_orient == "vertical")
                )
                items.append(
                    OverlayGameItem(
                        playlist_name=pl.name,
                        game_index=idx,
                        label=game.label,
                        rom_path=game.path,
                        rom_stem=rom_stem,
                        config_path=actual_cfg,
                        has_config=True,
                        overlay_ref=overlay_ref,
                        overlay_cfg_path=overlay_cfg,
                        overlay_png_path=overlay_png if valid else None,
                        overlay_valid=valid,
                        suggestion=None,
                        core_dir=game_core_dir,
                        orientation=orient,
                        orientation_mismatch=mismatch,
                    )
                )
            else:
                suggestion: OverlayCandidate | None = None
                if has_local_index:
                    cands = self.match_overlay(game.label, game.path, top_n=1)
                    suggestion = cands[0] if cands else None
                orient = _detect_orient_fast(pl.name, game_core_dir, game)
                items.append(
                    OverlayGameItem(
                        playlist_name=pl.name,
                        game_index=idx,
                        label=game.label,
                        rom_path=game.path,
                        rom_stem=rom_stem,
                        config_path=expected_cfg,
                        has_config=False,
                        suggestion=suggestion,
                        core_dir=game_core_dir,
                        orientation=orient,
                        orientation_mismatch=False,
                    )
                )

        return items

    def refresh_single_item(
        self,
        item: OverlayGameItem,
        removed_cfg_stem: str | None = None,
    ) -> None:
        """Update in-memory index and inspect one item without rescanning the whole drive."""
        with self._lock:
            self._refresh_single_item_locked(item, removed_cfg_stem)

    def _refresh_single_item_locked(
        self,
        item: OverlayGameItem,
        removed_cfg_stem: str | None = None,
    ) -> None:
        index_changed = False
        with self._lock:
            self._png_cache.pop(("config", item.rom_stem), None)

        item_core_dir = item.core_dir or self.core_dir
        core_cf = item_core_dir.casefold()
        core_paths = self._core_cfg_paths.setdefault(core_cf, {})
        core_cf_map = self._core_cfg_casefold.setdefault(core_cf, {})

        if removed_cfg_stem:
            rem_cf = removed_cfg_stem.casefold()
            for c_cf, c_paths in self._core_cfg_paths.items():
                c_map = self._core_cfg_casefold.get(c_cf, {})
                rem_actual = c_map.get(rem_cf, removed_cfg_stem)
                if rem_actual in c_paths and not c_paths[rem_actual].is_file():
                    c_paths.pop(rem_actual, None)
                    c_map.pop(rem_cf, None)
                    with self._lock:
                        self._png_cache.pop(("config", rem_actual), None)
                    index_changed = True
            top_actual = self._cfg_casefold.get(rem_cf, removed_cfg_stem)
            if top_actual in self._cfg_paths and not self._cfg_paths[top_actual].is_file():
                self._cfg_paths.pop(top_actual, None)
                self._cfg_casefold.pop(rem_cf, None)
                with self._lock:
                    self._png_cache.pop(("config", top_actual), None)
                index_changed = True
                # Re-seed if another scanned core directory still holds a file for this stem
                for c_paths in self._core_cfg_paths.values():
                    for s_key, s_path in c_paths.items():
                        if s_key.casefold() == rem_cf and s_path.is_file():
                            self._cfg_paths[s_key] = s_path
                            self._cfg_casefold[rem_cf] = s_key
                            break
                    if rem_cf in self._cfg_casefold:
                        break

        target_cfg = self.retroarch_dir / "config" / item_core_dir / f"{item.rom_stem}.cfg"
        actual_cfg: Path | None = None
        if target_cfg.is_file():
            actual_cfg = target_cfg
            if item.rom_stem not in core_paths:
                core_paths[item.rom_stem] = target_cfg
                core_cf_map.setdefault(item.rom_stem.casefold(), item.rom_stem)
                index_changed = True
            existing_top = self._cfg_paths.get(item.rom_stem)
            if existing_top is None or not existing_top.is_file():
                self._cfg_paths[item.rom_stem] = target_cfg
                self._cfg_casefold.setdefault(item.rom_stem.casefold(), item.rom_stem)
                index_changed = True
        else:
            cf_stem = core_cf_map.get(item.rom_stem.casefold())
            if cf_stem:
                with self._lock:
                    self._png_cache.pop(("config", cf_stem), None)
            if cf_stem and core_paths.get(cf_stem) and core_paths[cf_stem].is_file():
                actual_cfg = core_paths[cf_stem]
            elif cf_stem:
                core_paths.pop(cf_stem, None)
                core_cf_map.pop(item.rom_stem.casefold(), None)
                top_cf = item.rom_stem.casefold()
                top_actual = self._cfg_casefold.get(top_cf)
                if (
                    top_actual
                    and top_actual in self._cfg_paths
                    and not self._cfg_paths[top_actual].is_file()
                ):
                    self._cfg_paths.pop(top_actual, None)
                    self._cfg_casefold.pop(top_cf, None)
                index_changed = True

        if index_changed:
            self._rebuild_search_maps()

        if actual_cfg is not None:
            overlay_ref = parse_input_overlay(actual_cfg)
            overlay_cfg = (
                resolve_retroarch_ref(self.retroarch_dir, overlay_ref)
                if overlay_ref
                else None
            )
            overlay_png = (
                parse_overlay_png_path(overlay_cfg)
                if overlay_cfg is not None
                else None
            )
            valid = bool(overlay_png and overlay_png.is_file())
            item.config_path = actual_cfg
            item.has_config = True
            item.overlay_ref = overlay_ref
            item.overlay_cfg_path = overlay_cfg
            item.overlay_png_path = overlay_png if valid else None
            item.overlay_valid = valid
            item.suggestion = None
            ov_orient = detect_overlay_orientation(overlay_ref, overlay_cfg)
            item.orientation_mismatch = bool(
                (item.orientation == "vertical" and ov_orient == "horizontal")
                or (item.orientation == "horizontal" and ov_orient == "vertical")
            )
        else:
            item.config_path = target_cfg
            item.has_config = False
            item.overlay_ref = ""
            item.overlay_cfg_path = None
            item.overlay_png_path = None
            item.overlay_valid = False
            item.orientation_mismatch = False
            cands = self.match_overlay(item.label, item.rom_path, top_n=1) if self._all_stems else []
            item.suggestion = cands[0] if cands else None


def duplicate_config(src_cfg: Path, dest_cfg: Path) -> Path:
    """Copy an existing RetroArch game config file atomically to dest_cfg."""
    content = src_cfg.read_bytes()
    write_bytes_atomic(dest_cfg, content)
    return dest_cfg


def rename_config(src_cfg: Path, dest_cfg: Path) -> Path:
    """Rename/move src_cfg to dest_cfg atomically, supporting case-only Windows renames."""
    if not src_cfg.exists():
        raise FileNotFoundError(src_cfg)
    if dest_cfg.exists():
        is_same = False
        try:
            is_same = os.path.samefile(src_cfg, dest_cfg)
        except OSError:
            is_same = False
        if is_same:
            if src_cfg.name == dest_cfg.name:
                return dest_cfg
            # Case-only rename on Windows/FAT32: go through a unique intermediate name with rollback
            tmp = dest_cfg.parent / f".ren.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
            src_cfg.replace(tmp)
            try:
                tmp.replace(dest_cfg)
            except OSError:
                try:
                    if tmp.exists() and not src_cfg.exists():
                        tmp.replace(src_cfg)
                except OSError:
                    pass
                raise
            return dest_cfg

    content = src_cfg.read_bytes()
    write_bytes_atomic(dest_cfg, content)
    for attempt in range(3):
        try:
            src_cfg.unlink(missing_ok=True)
            break
        except PermissionError:
            if attempt == 2:
                raise
            time.sleep(0.05)
    return dest_cfg


def _upsert_cfg_line(existing: str, pattern: re.Pattern[str], new_line: str) -> str:
    matches = list(pattern.finditer(existing))
    if matches:
        last = matches[-1]
        return existing[: last.start()] + new_line + existing[last.end() :]
    sep = "" if (not existing or existing.endswith("\n")) else "\n"
    return existing + sep + new_line + "\n"


def _read_console_overlay_dir_ref(retroarch_dir: Path) -> str:
    """Return configured console-style overlay_directory (e.g. '/retroarch/overlays' or 'ux0:data/retroarch/overlays') from retroarch.cfg, or ''."""
    ra_dir = Path(retroarch_dir)
    ra_cfg = ra_dir / "retroarch.cfg"
    text = ""
    if ra_cfg.is_file():
        try:
            text = ra_cfg.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            text = ""
    if text:
        matches = list(OVERLAY_DIR_RE.finditer(text))
        if matches:
            raw_val = matches[-1].group(1).split("#", 1)[0].strip().strip('"').strip("'").replace("\\", "/")
            if raw_val and raw_val.casefold() != "default" and not raw_val.startswith(":/"):
                if _PLATFORM_ROOT_PREFIX_RE.match(raw_val):
                    return raw_val.rstrip("/")
    # Fallback detection for PS Vita when overlay_directory is 'default' or absent
    is_vita_tree = (
        ra_dir.parent.name.casefold() == "data"
        and (ra_dir.parent.parent / "app" / "RETROVITA").is_dir()
    )
    if is_vita_tree or ("ux0:data/retroarch" in text.casefold()) or ("ux0:/data/retroarch" in text.casefold()):
        ov_name = "overlays" if (ra_dir / "overlays").is_dir() or not (ra_dir / "overlay").is_dir() else "overlay"
        return f"ux0:data/retroarch/{ov_name}"
    return ""


def format_overlay_ref(bezel_cfg_path: Path, retroarch_dir: Path) -> str:
    """Format input_overlay path using console absolute prefix (e.g. Switch '/retroarch/overlays/...') when configured, else ':/...'."""
    ra_dir = Path(retroarch_dir)
    bezel_res = Path(bezel_cfg_path).resolve()
    console_ov = _read_console_overlay_dir_ref(ra_dir)
    if console_ov:
        ov_root = resolve_overlays_dir(ra_dir).resolve()
        try:
            rel_ov = bezel_res.relative_to(ov_root).as_posix()
            return f"{console_ov}/{rel_ov}"
        except ValueError:
            m = _PLATFORM_ROOT_PREFIX_RE.match(console_ov + "/")
            if m:
                try:
                    rel_ra = bezel_res.relative_to(ra_dir.resolve()).as_posix()
                    return f"{m.group(0).rstrip('/')}/{rel_ra}"
                except ValueError:
                    pass
    try:
        rel = bezel_res.relative_to(ra_dir.resolve())
        return f":/{rel.as_posix()}"
    except ValueError:
        return Path(bezel_cfg_path).as_posix()


def create_config_for_bezel(
    bezel_cfg_path: Path,
    dest_cfg: Path,
    retroarch_dir: Path,
    enable_overlay: bool = True,
) -> Path:
    """Write or update input_overlay in dest_cfg pointing to bezel_cfg_path."""
    _ensure_within(dest_cfg, retroarch_dir, "dest_cfg")
    ref_str = format_overlay_ref(bezel_cfg_path, retroarch_dir)

    new_line = f'input_overlay = "{ref_str}"'
    if dest_cfg.is_file():
        updated = dest_cfg.read_text(encoding="utf-8-sig", errors="replace")
        updated = _upsert_cfg_line(updated, INPUT_OVERLAY_RE, new_line)
    else:
        updated = new_line + "\n"

    if enable_overlay:
        updated = _upsert_cfg_line(
            updated, INPUT_OVERLAY_ENABLE_RE, 'input_overlay_enable = "true"'
        )
        updated = _upsert_cfg_line(
            updated, INPUT_OVERLAY_OPACITY_RE, 'input_overlay_opacity = "1.000000"'
        )

    write_bytes_atomic(dest_cfg, updated.encode("utf-8"))
    return dest_cfg


def _write_overlay_ref_to_cfg(
    dest_cfg: Path, overlay_ref: str, *, enable_overlay: bool = True
) -> None:
    new_line = f'input_overlay = "{overlay_ref}"'
    if dest_cfg.is_file():
        existing = dest_cfg.read_text(encoding="utf-8-sig", errors="replace")
        updated = _upsert_cfg_line(existing, INPUT_OVERLAY_RE, new_line)
    else:
        updated = new_line + "\n"
    if enable_overlay:
        updated = _upsert_cfg_line(
            updated, INPUT_OVERLAY_ENABLE_RE, 'input_overlay_enable = "true"'
        )
        updated = _upsert_cfg_line(
            updated, INPUT_OVERLAY_OPACITY_RE, 'input_overlay_opacity = "1.000000"'
        )
    write_bytes_atomic(dest_cfg, updated.encode("utf-8"))


def enable_existing_overlay_configs(
    retroarch_dir: Path,
    *,
    core_dirs: Sequence[str] | None = None,
) -> dict[str, int]:
    """Ensure every existing config/<Core>/*.cfg with input_overlay sets enable=true and opacity=1.0."""
    ra_dir = Path(retroarch_dir)
    config_root = ra_dir / "config"
    if not config_root.is_dir():
        return {"scanned": 0, "updated": 0, "skipped": 0, "errors": 0}

    targets = (
        [c.strip() for c in core_dirs if c and c.strip()]
        if core_dirs is not None
        else list_config_core_dirs(ra_dir)
    )
    scanned = 0
    updated = 0
    skipped = 0
    errors = 0
    for core in targets:
        if core.casefold() in INTERNAL_CONFIG_DIRS:
            continue
        try:
            cdir = _ensure_within(config_root / core, config_root, "core config dir")
        except ValueError:
            continue
        if not cdir.is_dir():
            continue
        try:
            with os.scandir(cdir) as it:
                cfg_files = [
                    Path(e.path) for e in it if e.is_file() and e.name.lower().endswith(".cfg")
                ]
        except OSError:
            continue
        for cfg_path in cfg_files:
            scanned += 1
            ref = parse_input_overlay(cfg_path)
            if not ref:
                skipped += 1
                continue
            try:
                text = cfg_path.read_text(encoding="utf-8-sig", errors="replace")
                en_matches = list(INPUT_OVERLAY_ENABLE_RE.finditer(text))
                op_matches = list(INPUT_OVERLAY_OPACITY_RE.finditer(text))
                has_en = bool(
                    en_matches
                    and en_matches[-1].group(1).strip().strip('"').strip("'").casefold() == "true"
                )
                has_op = bool(
                    op_matches
                    and op_matches[-1].group(1).strip().strip('"').strip("'") == "1.000000"
                )
                new_ref = ref
                resolved_bezel = resolve_retroarch_ref(ra_dir, ref)
                if resolved_bezel is not None:
                    formatted_ref = format_overlay_ref(resolved_bezel, ra_dir)
                    if formatted_ref and formatted_ref != ref:
                        new_ref = formatted_ref
                has_same_ref = new_ref == ref
                if has_en and has_op and has_same_ref:
                    skipped += 1
                    continue
                new_text = text
                if not has_same_ref:
                    new_text = _upsert_cfg_line(
                        new_text, INPUT_OVERLAY_RE, f'input_overlay = "{new_ref}"'
                    )
                new_text = _upsert_cfg_line(
                    new_text, INPUT_OVERLAY_ENABLE_RE, 'input_overlay_enable = "true"'
                )
                new_text = _upsert_cfg_line(
                    new_text, INPUT_OVERLAY_OPACITY_RE, 'input_overlay_opacity = "1.000000"'
                )
                write_bytes_atomic(cfg_path, new_text.encode("utf-8"))
                updated += 1
            except OSError:
                errors += 1
    return {"scanned": scanned, "updated": updated, "skipped": skipped, "errors": errors}


def _find_existing_cfg_ci(core_cfg_dir: Path, stem: str) -> Path | None:
    exact = core_cfg_dir / f"{stem}.cfg"
    if exact.is_file():
        return exact
    if not core_cfg_dir.is_dir():
        return None
    target_cf = f"{stem}.cfg".casefold()
    try:
        with os.scandir(core_cfg_dir) as it:
            for entry in it:
                if entry.is_file() and entry.name.casefold() == target_cf:
                    return Path(entry.path)
    except OSError:
        return None
    return None


def sync_game_overlay_on_core_change(
    retroarch_dir: Path,
    rom_path: str,
    label: str,
    playlist_name: str,
    old_core_dir: str,
    new_core_dir: str,
    *,
    legacy_arcade_names: bool = False,
    overwrite: bool = False,
) -> bool:
    """Copy a game's input_overlay from old_core_dir to new_core_dir when its core changes."""
    old_clean = (old_core_dir or "").strip()
    new_clean = (new_core_dir or "").strip()
    if not old_clean or not new_clean or old_clean.casefold() == new_clean.casefold():
        return False

    stem = get_overlay_config_stem(
        label,
        rom_path,
        playlist_name,
        legacy_arcade_names=legacy_arcade_names,
        core_dir=old_clean,
    )
    if not stem:
        return False

    ra_dir = Path(retroarch_dir)
    src_cfg = _find_existing_cfg_ci(ra_dir / "config" / old_clean, stem)
    if src_cfg is None:
        return False
    ref = parse_input_overlay(src_cfg)
    if not ref:
        return False

    dest_dir = _ensure_within(ra_dir / "config" / new_clean, ra_dir / "config", "core config dir")
    dest_existing = _find_existing_cfg_ci(dest_dir, stem)
    dest_cfg = _ensure_within(dest_existing or (dest_dir / f"{stem}.cfg"), ra_dir / "config", "overlay cfg")
    if dest_existing is not None:
        dest_ref = parse_input_overlay(dest_existing)
        if dest_ref.casefold() == ref.casefold():
            return False
        if dest_ref and not overwrite:
            return False

    _write_overlay_ref_to_cfg(dest_cfg, ref)
    return True


def collect_sync_target_core_dirs(
    retroarch_dir: Path,
    pl: PlaylistInfo,
) -> list[str]:
    """Collect all RetroArch config/<Core>/ directories used by games in pl."""
    ra_dir = Path(retroarch_dir)
    existing_cf = {d.casefold(): d for d in list_config_core_dirs(ra_dir)}
    info_cache: dict[str, str] = {}
    pl_core = detect_core_dir_for_playlist(ra_dir, pl)

    by_cf: dict[str, str] = {}

    def _add(core_dir: str) -> None:
        cleaned = (core_dir or "").strip()
        if not cleaned or cleaned.upper() == "DETECT":
            return
        by_cf.setdefault(cleaned.casefold(), existing_cf.get(cleaned.casefold(), cleaned))

    _add(pl_core)
    for g in pl.games:
        g_core = detect_core_dir_for_game(
            ra_dir,
            pl,
            g,
            pl_core,
            existing_cf=existing_cf,
            info_cache=info_cache,
            playlist_default_core_dir=pl_core,
        )
        _add(g_core)

    deprecated_aliases = {
        "fb neo xtreme",
        "fba 2012 cps2",
        "fb alpha 2012 cps1",
        "fb alpha 2012 cps3",
        "mame 2003 xtreme",
    }
    if is_arcade_playlist(pl.name, pl_core):
        for arc_dir in find_arcade_core_dirs(ra_dir, [pl]):
            if arc_dir.casefold() not in deprecated_aliases or arc_dir.casefold() in by_cf:
                _add(arc_dir)

    return sorted(by_cf.values(), key=str.casefold)


def sync_playlist_overlays_across_cores(
    retroarch_dir: Path,
    pl: PlaylistInfo,
    target_core_dirs: Sequence[str] | None = None,
    *,
    legacy_arcade_names: bool = False,
    overwrite_existing: bool = True,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> dict[str, int]:
    """Duplicate each game's overlay .cfg across all target core directories of a playlist.

    ``progress_cb(done, total, label)`` and ``cancel_cb() -> bool`` are optional.
    The result has ``cancelled`` = 1 when stopped early.
    """
    ra_dir = Path(retroarch_dir)
    targets = (
        list(dict.fromkeys(d.strip() for d in target_core_dirs if d and d.strip()))
        if target_core_dirs is not None
        else collect_sync_target_core_dirs(ra_dir, pl)
    )
    if len(targets) < 2:
        return {"games": 0, "cores": len(targets), "copied": 0, "cancelled": 0}

    existing_cf = {d.casefold(): d for d in list_config_core_dirs(ra_dir)}
    info_cache: dict[str, str] = {}
    pl_core = detect_core_dir_for_playlist(ra_dir, pl)

    games_synced = 0
    copied = 0
    cancelled = 0
    total = len(pl.games)
    for idx, g in enumerate(pl.games, start=1):
        if cancel_cb is not None and cancel_cb():
            cancelled = 1
            break
        if progress_cb is not None:
            progress_cb(idx, total, g.label)
        assigned_core = detect_core_dir_for_game(
            ra_dir,
            pl,
            g,
            pl_core,
            existing_cf=existing_cf,
            info_cache=info_cache,
            playlist_default_core_dir=pl_core,
        )
        stem = get_overlay_config_stem(
            g.label,
            g.path,
            pl.name,
            legacy_arcade_names=legacy_arcade_names,
            core_dir=assigned_core,
            sanitized_label=g.sanitized_name,
        )
        if not stem:
            continue

        # Search order: game's currently assigned core first, then remaining target cores
        search_order = [assigned_core] + [
            d for d in targets if d.casefold() != assigned_core.casefold()
        ]
        source_ref = ""
        for cand_core in search_order:
            src_cfg = _find_existing_cfg_ci(ra_dir / "config" / cand_core, stem)
            if src_cfg is not None:
                source_ref = parse_input_overlay(src_cfg)
                if source_ref:
                    break
        if not source_ref:
            continue

        games_synced += 1
        for dest_core in targets:
            try:
                dest_dir = _ensure_within(ra_dir / "config" / dest_core, ra_dir / "config", "core config dir")
                dest_existing = _find_existing_cfg_ci(dest_dir, stem)
                dest_cfg = _ensure_within(
                    dest_existing or (dest_dir / f"{stem}.cfg"),
                    ra_dir / "config",
                    "overlay cfg",
                )
            except ValueError:
                continue
            if dest_existing is not None:
                cur_ref = parse_input_overlay(dest_existing)
                if cur_ref.casefold() == source_ref.casefold():
                    continue
                if cur_ref and not overwrite_existing:
                    continue
            _write_overlay_ref_to_cfg(dest_cfg, source_ref)
            copied += 1

    return {
        "games": games_synced,
        "cores": len(targets),
        "copied": copied,
        "cancelled": cancelled,
    }


def _scan_dir_files_size(
    folder: Path, extensions: tuple[str, ...] | None = None
) -> tuple[int, int]:
    """Return (total_bytes, file_count) for immediate regular files in folder."""
    if not folder.is_dir():
        return 0, 0
    total_bytes = 0
    file_count = 0
    exts = tuple(e.lower() for e in extensions) if extensions else None
    try:
        with os.scandir(folder) as it:
            for entry in it:
                if exts is not None and not entry.name.lower().endswith(exts):
                    continue
                try:
                    if entry.is_file():
                        total_bytes += entry.stat().st_size
                        file_count += 1
                except OSError:
                    continue
    except OSError:
        return 0, 0
    return total_bytes, file_count


def compute_overlay_overview_stats(
    retroarch_dir: Path,
    playlists: list[PlaylistInfo],
    legacy_arcade_names: bool = False,
) -> OverlayTotalDiskStats:
    """Compute per-playlist missing config counts and deduplicated disk usage for overlays."""
    ra_dir = Path(retroarch_dir)
    overlay_root = resolve_overlays_dir(ra_dir)
    existing_cf = {d.casefold(): d for d in list_config_core_dirs(ra_dir)}
    info_cache: dict[str, str] = {}
    core_cache: dict[str, tuple[set[str], int, int]] = {}
    bezel_subdir_cache: dict[str, tuple[int, int]] = {}
    per_playlist: dict[str, PlaylistOverlayDiskStats] = {}

    def get_core_cache(c_dir: str) -> tuple[set[str], int, int]:
        c_cf = c_dir.casefold()
        if c_cf not in core_cache:
            cfg_folder = ra_dir / "config" / c_dir
            cfg_stems: set[str] = set()
            cfg_bytes = 0
            cfg_files = 0
            if cfg_folder.is_dir():
                try:
                    with os.scandir(cfg_folder) as it:
                        for entry in it:
                            if not entry.name.lower().endswith(".cfg"):
                                continue
                            try:
                                if entry.is_file():
                                    cfg_stems.add(entry.name[:-4].casefold())
                                    cfg_bytes += entry.stat().st_size
                                    cfg_files += 1
                            except OSError:
                                continue
                except OSError:
                    pass
            core_cache[c_cf] = (cfg_stems, cfg_bytes, cfg_files)
        return core_cache[c_cf]

    total_configs_bytes = 0
    total_configs_files = 0
    seen_cores: set[str] = set()

    for pl in playlists:
        if pl.name.casefold() == "applications":
            continue
        prof = get_platform_profile(pl.name)
        pl_core_dir = detect_core_dir_for_playlist(ra_dir, pl)

        subdir_cf = prof.bezels_subdir.casefold()
        if subdir_cf not in bezel_subdir_cache:
            bezel_subdir_cache[subdir_cf] = _scan_dir_files_size(
                overlay_root / "GameBezels" / prof.bezels_subdir
            )
        bez_bytes, bez_files = bezel_subdir_cache[subdir_cf]

        pl_cores_cf: set[str] = {pl_core_dir.casefold()}
        get_core_cache(pl_core_dir)

        missing_configs = 0
        for g in pl.games:
            g_core = detect_core_dir_for_game(
                ra_dir,
                pl,
                g,
                pl_core_dir,
                existing_cf=existing_cf,
                info_cache=info_cache,
                playlist_default_core_dir=pl_core_dir,
            )
            pl_cores_cf.add(g_core.casefold())
            cfg_stems, _, _ = get_core_cache(g_core)
            stem = get_overlay_config_stem(
                g.label,
                g.path,
                pl.name,
                legacy_arcade_names=legacy_arcade_names,
                core_dir=g_core,
                sanitized_label=g.sanitized_name,
            )
            if stem.casefold() not in cfg_stems:
                missing_configs += 1

        pl_cfg_bytes = 0
        pl_cfg_files = 0
        for c_cf in pl_cores_cf:
            _stems, c_bytes, c_files = core_cache[c_cf]
            pl_cfg_bytes += c_bytes
            pl_cfg_files += c_files
            if c_cf not in seen_cores:
                seen_cores.add(c_cf)
                total_configs_bytes += c_bytes
                total_configs_files += c_files

        total_games = len(pl.games)
        per_playlist[pl.name] = PlaylistOverlayDiskStats(
            playlist_name=pl.name,
            core_dir=pl_core_dir,
            bezels_subdir=prof.bezels_subdir,
            total_games=total_games,
            missing_configs=missing_configs,
            bezels_bytes=bez_bytes,
            bezels_files=bez_files,
            configs_bytes=pl_cfg_bytes,
            configs_files=pl_cfg_files,
        )

    total_bezels_bytes = 0
    total_bezels_files = 0
    gb_root = overlay_root / "GameBezels"
    if gb_root.is_dir():
        try:
            with os.scandir(gb_root) as it:
                for entry in it:
                    if entry.is_dir():
                        cached = bezel_subdir_cache.get(entry.name.casefold())
                        if cached is None:
                            cached = _scan_dir_files_size(Path(entry.path))
                            bezel_subdir_cache[entry.name.casefold()] = cached
                        b_bytes, b_files = cached
                        total_bezels_bytes += b_bytes
                        total_bezels_files += b_files
        except OSError:
            pass
    for extra_folder, exts in (
        (overlay_root / "Bezels", None),
        (overlay_root, (".png", ".cfg")),
    ):
        b_bytes, b_files = _scan_dir_files_size(extra_folder, extensions=exts)
        total_bezels_bytes += b_bytes
        total_bezels_files += b_files

    return OverlayTotalDiskStats(
        per_playlist=per_playlist,
        total_bezels_bytes=total_bezels_bytes,
        total_bezels_files=total_bezels_files,
        total_configs_bytes=total_configs_bytes,
        total_configs_files=total_configs_files,
    )


def ensure_shared_bezel_files(
    image_bytes: bytes,
    retroarch_dir: Path,
    bezels_subdir: str,
    bezel_name: str,
) -> tuple[Path, Path]:
    """Convert image_bytes to PNG and create shared GameBezel PNG + CFG files."""
    png_bytes = convert_to_png_bytes(image_bytes)
    base_name = sanitize_thumbnail_name(bezel_name.strip()) or "overlay"
    png_name = base_name.replace(" ", "_") + ".png"

    overlay_root = resolve_overlays_dir(retroarch_dir)
    game_bezels_root = overlay_root / "GameBezels"
    bezels_dir = _ensure_within(game_bezels_root / bezels_subdir, game_bezels_root, "bezels_subdir")
    bezel_png_path = _ensure_within(bezels_dir / png_name, bezels_dir, "bezel_png")
    bezel_cfg_path = _ensure_within(bezels_dir / f"{base_name}.cfg", bezels_dir, "bezel_cfg")

    write_bytes_atomic(bezel_png_path, png_bytes)
    bezel_cfg_text = (
        "overlays = 1\n"
        f'overlay0_overlay = "{png_name}"\n'
        "overlay0_full_screen = true\n"
        "overlay0_descs = 0\n"
    )
    write_bytes_atomic(bezel_cfg_path, bezel_cfg_text.encode("utf-8"))
    return bezel_cfg_path, bezel_png_path


def create_new_overlay_from_image(
    image_bytes: bytes,
    rom_stem: str,
    retroarch_dir: Path,
    core_dir: str = "PCSX-ReARMed",
    bezels_subdir: str = "PSX",
    bezel_name: str | None = None,
    enable_overlay: bool = True,
) -> tuple[Path, Path, Path]:
    """Convert image_bytes to PNG, create GameBezel PNG+CFG, and link core game CFG."""
    base_name = sanitize_thumbnail_name((bezel_name or rom_stem).strip())
    if not base_name:
        base_name = sanitize_thumbnail_name(rom_stem) or "overlay"

    ra_dir = Path(retroarch_dir)
    bezel_cfg_path, bezel_png_path = ensure_shared_bezel_files(
        image_bytes=image_bytes,
        retroarch_dir=ra_dir,
        bezels_subdir=bezels_subdir,
        bezel_name=base_name,
    )
    config_root = ra_dir / "config"
    game_cfg_path = _ensure_within(config_root / core_dir / f"{rom_stem}.cfg", config_root, "game_cfg_path")
    create_config_for_bezel(
        bezel_cfg_path,
        game_cfg_path,
        ra_dir,
        enable_overlay=enable_overlay,
    )
    return game_cfg_path, bezel_cfg_path, bezel_png_path


def list_local_system_overlays(
    retroarch_dir: Path,
    bezels_subdir: str,
    known_system_stems: set[str] | None = None,
) -> list[tuple[str, Path]]:
    """Return sorted local system-wide overlay (stem, cfg_path) pairs with valid PNGs."""
    ra_dir = Path(retroarch_dir)
    overlay_root = resolve_overlays_dir(ra_dir)
    known_cf: set[str] = set()
    for s in known_system_stems or set():
        cleaned = s.strip()
        if cleaned:
            known_cf.add(cleaned.casefold())
            known_cf.add(cleaned.replace("_", " ").casefold())
    if bezels_subdir.strip():
        known_cf.add(bezels_subdir.strip().casefold())

    scan_dirs: list[tuple[Path, bool]] = [
        (overlay_root / "Bezels", False),
        (overlay_root, True),
        (overlay_root / "GameBezels" / bezels_subdir, False),
    ]

    found: dict[str, tuple[str, Path]] = {}
    for folder, skip_scanlines in scan_dirs:
        if not folder.is_dir():
            continue
        is_game_bezels = folder == (overlay_root / "GameBezels" / bezels_subdir)
        try:
            with os.scandir(folder) as it:
                for entry in it:
                    if not entry.is_file() or not entry.name.lower().endswith(".cfg"):
                        continue
                    stem = entry.name[:-4]
                    if not stem:
                        continue
                    stem_cf = stem.casefold()
                    if skip_scanlines and stem_cf.startswith("scanlines"):
                        continue
                    if is_game_bezels:
                        stem_spaced_cf = stem.replace("_", " ").casefold()
                        sub_cf = bezels_subdir.strip().casefold()
                        is_oriented_system = bool(
                            sub_cf
                            and (
                                stem_cf.startswith(sub_cf + "-")
                                or stem_cf.startswith(sub_cf + "_")
                                or stem_cf.startswith(sub_cf + " ")
                            )
                            and ("horizontal" in stem_cf or "vertical" in stem_cf)
                        )
                        if (
                            not is_oriented_system
                            and stem_cf not in known_cf
                            and stem_spaced_cf not in known_cf
                        ):
                            continue
                    cfg_path = Path(entry.path)
                    png_path = parse_overlay_png_path(cfg_path)
                    if png_path is None or not png_path.is_file():
                        continue
                    found.setdefault(stem_cf, (stem, cfg_path))
        except OSError:
            continue

    return sorted(found.values(), key=lambda item: item[0].casefold())


def install_platform_overlay(
    image_bytes: bytes | None,
    bezel_cfg_path: Path | None,
    retroarch_dir: Path,
    core_dir: str,
    override_stem: str,
    bezels_subdir: str,
    bezel_name: str,
) -> tuple[Path, Path, Path | None]:
    """Install a content-directory or core override overlay with opacity=1.0 enabled."""
    ra_dir = Path(retroarch_dir)
    dest_cfg = ra_dir / "config" / core_dir / f"{override_stem}.cfg"
    if image_bytes is not None:
        return create_new_overlay_from_image(
            image_bytes=image_bytes,
            rom_stem=override_stem,
            retroarch_dir=ra_dir,
            core_dir=core_dir,
            bezels_subdir=bezels_subdir,
            bezel_name=bezel_name,
            enable_overlay=True,
        )
    if bezel_cfg_path is not None:
        create_config_for_bezel(
            bezel_cfg_path, dest_cfg, ra_dir, enable_overlay=True
        )
        return dest_cfg, bezel_cfg_path, parse_overlay_png_path(bezel_cfg_path)
    raise ValueError(tr("Не указан источник изображения или .cfg оверлея"))


@dataclass
class _BezelRepoState:
    branch: str = "master"
    entries: dict[str, str] | None = None
    system_entries: dict[str, str] | None = None
    names: list[str] | None = None
    match_index_all: (
        tuple[dict[str, list[str]], dict[str, list[str]], dict[str, list[str]]] | None
    ) = None
    match_index_games: (
        tuple[dict[str, list[str]], dict[str, list[str]], dict[str, list[str]]] | None
    ) = None


class BezelProjectClient:
    """Thread-safe client for browsing and downloading overlays from any github.com/thebezelproject repo."""

    OWNER = "thebezelproject"

    def __init__(
        self,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        github_token: str = "",
        timeout: int = 25,
        repo_name: str = "bezelproject-PSX",
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.repo_cache_dir = self.cache_dir / "bezelproject"
        self.repos_list_file = self.cache_dir / "bezelproject_repos.json"
        self.timeout = timeout
        self._lock = threading.RLock()
        self.repo_name = repo_name.strip() or "bezelproject-PSX"
        self._repo_states: dict[str, _BezelRepoState] = {}
        self._org_repos_cache: list[str] | None = None
        self._github_token = ""
        self._token_version = 0
        self._init_thread_id = threading.get_ident()
        self._thread_local = threading.local()
        self._sessions: weakref.WeakSet[requests.Session] = weakref.WeakSet()

        self.session = self._make_session("")
        self.update_token(github_token)

    def _make_session(self, token: str) -> requests.Session:
        sess = requests.Session()
        self._apply_session_headers(sess, token)
        with self._lock:
            self._sessions.add(sess)
        return sess

    def close(self) -> None:
        """Close all tracked HTTP sessions."""
        with self._lock:
            sessions = list(self._sessions)
            self._sessions.clear()
        for sess in sessions:
            try:
                sess.close()
            except Exception:
                pass

    def _apply_session_headers(self, sess: requests.Session, token: str) -> None:
        sess.headers["User-Agent"] = USER_AGENT
        sess.headers["Accept"] = "application/vnd.github+json"
        if token:
            sess.headers["Authorization"] = f"Bearer {token}"
        else:
            sess.headers.pop("Authorization", None)

    def _get_session(self) -> requests.Session:
        with self._lock:
            token = self._github_token
            ver = self._token_version
        if (
            threading.get_ident() == self._init_thread_id
            or getattr(self.session.get, "__func__", None) is not requests.Session.get
        ):
            return self.session
        box = getattr(self._thread_local, "session_box", None)
        sess = box.session if box is not None else None
        sess_ver = getattr(self._thread_local, "token_version", -1)
        if sess is None:
            sess = self._make_session(token)
            self._thread_local.session_box = ThreadSessionBox(sess)
            self._thread_local.token_version = ver
        elif sess_ver != ver:
            self._apply_session_headers(sess, token)
            self._thread_local.token_version = ver
        return sess

    def _active_repo(self, repo_name: str | None = None) -> str:
        with self._lock:
            val = repo_name if repo_name is not None else self.repo_name
            return val.strip() or "bezelproject-PSX"

    def _state(self, repo: str) -> _BezelRepoState:
        with self._lock:
            st = self._repo_states.get(repo)
            if st is None:
                st = _BezelRepoState()
                self._repo_states[repo] = st
            return st

    def set_repo(self, repo_name: str) -> None:
        """Switch default target repository (e.g. bezelproject-NES, bezelprojectSA-PSP)."""
        with self._lock:
            self.repo_name = repo_name.strip() or "bezelproject-PSX"

    def _cache_file_for_repo(self, repo_name: str) -> Path:
        safe = re.sub(r'[<>:"/\\|?*]+', "_", repo_name.strip()).strip(".") or "repo"
        return self.repo_cache_dir / f"{safe}.json"

    def _legacy_psx_cache_file(self) -> Path:
        return self.cache_dir / "bezelproject_PSX.json"

    def update_token(self, github_token: str) -> None:
        with self._lock:
            token = github_token.strip()
            self._github_token = token
            self._token_version += 1
            self._apply_session_headers(self.session, token)

    def clear_cache(self) -> int:
        """Remove cached Bezel Project JSON files from memory and disk."""
        removed = 0
        with self._lock:
            self._repo_states.clear()
            self._org_repos_cache = None
        if self.repos_list_file.is_file():
            self.repos_list_file.unlink(missing_ok=True)
            removed += 1
        if self._legacy_psx_cache_file().is_file():
            self._legacy_psx_cache_file().unlink(missing_ok=True)
            removed += 1
        if self.repo_cache_dir.is_dir():
            for f in self.repo_cache_dir.glob("*.json"):
                f.unlink(missing_ok=True)
                removed += 1
        return removed

    def has_cached_names(self, repo_name: str | None = None) -> bool:
        repo = self._active_repo(repo_name)
        with self._lock:
            st = self._repo_states.get(repo)
            if st is not None and st.names is not None:
                return True
        candidates = [self._cache_file_for_repo(repo)]
        if repo == "bezelproject-PSX":
            candidates.append(self._legacy_psx_cache_file())
        for cf in candidates:
            if not cf.is_file():
                continue
            try:
                data = json.loads(cf.read_text(encoding="utf-8-sig"))
                if not isinstance(data, dict):
                    continue
                entries_raw = data.get("entries")
                names_raw = data.get("names")
                if (isinstance(entries_raw, dict) and entries_raw) or (
                    isinstance(names_raw, list) and names_raw
                ):
                    return True
            except Exception:
                continue
        return False

    def _check_rate_limit(self, resp: requests.Response, url: str) -> None:
        if resp.status_code in (403, 429):
            remaining = resp.headers.get("X-RateLimit-Remaining", "")
            reset_ts = resp.headers.get("X-RateLimit-Reset", "")
            if remaining == "0" or "rate limit" in resp.text.lower() or resp.status_code == 429:
                reset_note = ""
                if reset_ts.isdigit():
                    wait_min = max(1, int((int(reset_ts) - time.time()) // 60) + 1)
                    reset_note = tr(" (сброс примерно через {minutes} мин.)", minutes=wait_min)
                raise RateLimitError(
                    tr("Превышен лимит GitHub API при запросе {url}{reset_note}.", url=url, reset_note=reset_note)
                )

    def list_available_repos(self, force_refresh: bool = False) -> list[str]:
        """Return known/cached or fetched bezelproject-* / bezelprojectSA-* repositories."""
        fallback: set[str] = set()
        for prof in PLATFORM_OVERLAY_PROFILES.values():
            if prof.theme_repo:
                fallback.add(prof.theme_repo)
            if prof.sa_repo:
                fallback.add(prof.sa_repo)

        with self._lock:
            if not force_refresh and self._org_repos_cache is not None:
                return sorted(fallback | set(self._org_repos_cache), key=str.casefold)

        if not force_refresh and self.repos_list_file.is_file():
            try:
                data = json.loads(self.repos_list_file.read_text(encoding="utf-8-sig"))
                repos = data.get("repos") if isinstance(data, dict) else None
                if isinstance(repos, list) and repos:
                    with self._lock:
                        self._org_repos_cache = [str(r) for r in repos]
                        return sorted(fallback | set(self._org_repos_cache), key=str.casefold)
            except Exception:
                pass

        if not force_refresh:
            return sorted(fallback, key=str.casefold)

        sess = self._get_session()
        fetched: list[str] = []
        page = 1
        while page <= 5:
            url = f"https://api.github.com/users/{self.OWNER}/repos?per_page=100&page={page}"
            resp = sess.get(url, timeout=self.timeout)
            self._check_rate_limit(resp, url)
            resp.raise_for_status()
            batch = resp.json()
            if not isinstance(batch, list) or not batch:
                break
            for item in batch:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "")
                if name.startswith("bezelproject-") or name.startswith("bezelprojectSA-"):
                    fetched.append(name)
            if len(batch) < 100:
                break
            page += 1

        write_bytes_atomic(
            self.repos_list_file,
            json.dumps({"repos": fetched, "fetched_at": time.time()}, indent=2).encode("utf-8"),
        )
        with self._lock:
            self._org_repos_cache = fetched
        return sorted(fallback | set(fetched), key=str.casefold)

    @staticmethod
    def _default_prefix_for_repo(repo_name: str) -> str:
        suffix = repo_name.split("-", 1)[1] if "-" in repo_name else "PSX"
        return f"retroarch/overlay/GameBezels/{suffix}/"

    @staticmethod
    def _is_system_overlay_path(rel_path: str) -> bool:
        """Return True if rel_path points to a top-level or Bezels/ universal system overlay."""
        return rel_path.startswith("retroarch/overlay/") and (
            rel_path.count("/") == 2 or "/Bezels/" in rel_path
        )

    @staticmethod
    def _quote_repo_segment(value: str) -> str:
        clean = (value or "").strip()
        if not clean or "/" in clean or "\\" in clean or clean in {".", ".."} or ".." in clean:
            raise ValueError(f"Invalid GitHub repository or branch segment: {value!r}")
        return urllib.parse.quote(clean, safe="-._")

    def _fetch_system_bezels_from_contents(self, repo: str) -> dict[str, str]:
        """Query GitHub contents API for top-level system overlay PNGs under retroarch/overlay."""
        q_repo = self._quote_repo_segment(repo)
        url = (
            f"https://api.github.com/repos/{self.OWNER}/{q_repo}"
            "/contents/retroarch/overlay"
        )
        resp = self._get_session().get(url, timeout=self.timeout)
        self._check_rate_limit(resp, url)
        if resp.status_code == 404:
            return {}
        resp.raise_for_status()
        items = resp.json()
        if not isinstance(items, list):
            return {}
        found: dict[str, str] = {}
        for item in items:
            if not isinstance(item, dict) or item.get("type") != "file":
                continue
            name = str(item.get("name") or "")
            if not name.lower().endswith(".png"):
                continue
            stem = name[:-4]
            if stem:
                found[stem] = str(item.get("path") or f"retroarch/overlay/{name}")
        return found

    def has_cached_system_bezels(self, repo_name: str | None = None) -> bool:
        """Return True if universal system bezels for repo are already cached."""
        repo = self._active_repo(repo_name)
        with self._lock:
            st = self._repo_states.get(repo)
            if st is not None and st.system_entries is not None:
                return True
        cf = self._cache_file_for_repo(repo)
        if cf.is_file():
            try:
                data = json.loads(cf.read_text(encoding="utf-8-sig"))
                if isinstance(data, dict) and isinstance(data.get("system_entries"), dict):
                    return True
            except Exception:
                pass
        return False

    def get_cached_system_bezels(self, repo_name: str | None = None) -> list[str]:
        """Return cached universal system bezel stems without hitting the network."""
        repo = self._active_repo(repo_name)
        with self._lock:
            st = self._state(repo)
            if st.system_entries is not None:
                return sorted(st.system_entries.keys(), key=str.casefold)
        cf = self._cache_file_for_repo(repo)
        if cf.is_file():
            try:
                data = json.loads(cf.read_text(encoding="utf-8-sig"))
                sys_raw = data.get("system_entries") if isinstance(data, dict) else None
                if isinstance(sys_raw, dict):
                    cleaned = {str(k): str(v) for k, v in sys_raw.items()}
                    with self._lock:
                        st = self._state(repo)
                        st.system_entries = cleaned
                        if st.entries is None:
                            st.entries = {}
                        for k, v in cleaned.items():
                            st.entries.setdefault(k, v)
                    return sorted(cleaned.keys(), key=str.casefold)
            except Exception:
                pass
        with self._lock:
            st = self._state(repo)
            derived = {
                k: v
                for k, v in (st.entries or {}).items()
                if self._is_system_overlay_path(v)
            }
            return sorted(derived.keys(), key=str.casefold)

    def get_system_bezels(
        self, force_refresh: bool = False, repo_name: str | None = None
    ) -> list[str]:
        """Return universal system overlay stems for repo (cached or fetched)."""
        repo = self._active_repo(repo_name)
        if not force_refresh:
            with self._lock:
                st = self._state(repo)
                if st.system_entries is not None:
                    return sorted(st.system_entries.keys(), key=str.casefold)
            cf = self._cache_file_for_repo(repo)
            if cf.is_file():
                try:
                    data = json.loads(cf.read_text(encoding="utf-8-sig"))
                    sys_raw = data.get("system_entries") if isinstance(data, dict) else None
                    if isinstance(sys_raw, dict):
                        cleaned = {str(k): str(v) for k, v in sys_raw.items()}
                        with self._lock:
                            st = self._state(repo)
                            st.system_entries = cleaned
                            if st.entries is None:
                                st.entries = {}
                            for k, v in cleaned.items():
                                st.entries.setdefault(k, v)
                        return sorted(cleaned.keys(), key=str.casefold)
                except Exception as exc:
                    logger.warning("Failed to read system bezels from %s: %s", cf, exc)

        sys_entries = self._fetch_system_bezels_from_contents(repo)
        with self._lock:
            st = self._state(repo)
            for k, v in (st.entries or {}).items():
                if self._is_system_overlay_path(v) and k not in sys_entries:
                    sys_entries[k] = v
            branch = st.branch

        cf = self._cache_file_for_repo(repo)
        payload: dict = {}
        if cf.is_file():
            try:
                existing = json.loads(cf.read_text(encoding="utf-8-sig"))
                if isinstance(existing, dict):
                    payload = existing
            except Exception:
                payload = {}
        payload.setdefault("repo_name", repo)
        payload.setdefault("branch", branch)
        payload["system_entries"] = sys_entries
        payload.setdefault("fetched_at", time.time())
        write_bytes_atomic(cf, json.dumps(payload, ensure_ascii=False).encode("utf-8"))

        with self._lock:
            st = self._state(repo)
            st.system_entries = sys_entries
            if st.entries is None:
                st.entries = {}
            changed = False
            for k, v in sys_entries.items():
                if k not in st.entries:
                    st.entries[k] = v
                    changed = True
            if changed:
                st.match_index_all = None
                st.match_index_games = None
        return sorted(sys_entries.keys(), key=str.casefold)

    def get_bezel_names(
        self, force_refresh: bool = False, repo_name: str | None = None
    ) -> list[str]:
        """Return sorted list of PNG stems available in repo."""
        repo = self._active_repo(repo_name)
        if not force_refresh:
            with self._lock:
                st = self._state(repo)
                if st.names is not None:
                    return list(st.names)

            cache_candidates = [self._cache_file_for_repo(repo)]
            if repo == "bezelproject-PSX":
                cache_candidates.append(self._legacy_psx_cache_file())

            for cf in cache_candidates:
                if not cf.is_file():
                    continue
                try:
                    data = json.loads(cf.read_text(encoding="utf-8-sig"))
                    if not isinstance(data, dict):
                        continue
                    sys_raw = data.get("system_entries")
                    sys_loaded: dict[str, str] | None = (
                        {str(k): str(v) for k, v in sys_raw.items()}
                        if isinstance(sys_raw, dict)
                        else None
                    )
                    entries_raw = data.get("entries")
                    names_raw = data.get("names")
                    if isinstance(entries_raw, dict) and entries_raw:
                        entries = {str(k): str(v) for k, v in entries_raw.items()}
                        if sys_loaded is not None:
                            for k, v in sys_loaded.items():
                                entries.setdefault(k, v)
                        names_list = sorted(entries.keys(), key=str.casefold)
                        with self._lock:
                            st = self._state(repo)
                            st.branch = str(data.get("branch", "master"))
                            st.entries = entries
                            if sys_loaded is not None:
                                st.system_entries = sys_loaded
                            st.names = names_list
                            st.match_index_all = None
                            st.match_index_games = None
                        return list(names_list)
                    if isinstance(names_raw, list) and names_raw:
                        prefix = self._default_prefix_for_repo(repo)
                        entries = {str(n): f"{prefix}{n}.png" for n in names_raw}
                        if sys_loaded is not None:
                            for k, v in sys_loaded.items():
                                entries.setdefault(k, v)
                        names_list = sorted(set(entries.keys()), key=str.casefold)
                        with self._lock:
                            st = self._state(repo)
                            st.branch = str(data.get("branch", "master"))
                            st.entries = entries
                            if sys_loaded is not None:
                                st.system_entries = sys_loaded
                            st.names = names_list
                            st.match_index_all = None
                            st.match_index_games = None
                        return list(names_list)
                except Exception as exc:
                    logger.warning("Failed to read Bezel Project cache %s: %s", cf, exc)

        sess = self._get_session()
        data: dict | None = None
        branch = "master"
        last_err: Exception | None = None
        q_repo = self._quote_repo_segment(repo)
        full_repo = f"{self.OWNER}/{repo}"
        for br in ("HEAD", "master"):
            q_br = self._quote_repo_segment(br)
            url = f"https://api.github.com/repos/{self.OWNER}/{q_repo}/git/trees/{q_br}?recursive=1"
            resp = sess.get(url, timeout=self.timeout)
            self._check_rate_limit(resp, url)
            if resp.status_code == 404:
                last_err = LibretroError(tr("Репозиторий {repo} не найден", repo=full_repo))
                continue
            resp.raise_for_status()
            data = resp.json()
            branch = br
            break

        if data is None:
            raise (last_err or LibretroError(tr("Не удалось загрузить дерево {repo}", repo=full_repo)))

        entries: dict[str, str] = {}
        for entry in data.get("tree", []):
            if not isinstance(entry, dict) or entry.get("type") != "blob":
                continue
            rel = str(entry.get("path") or "")
            if not rel.startswith("retroarch/overlay/") or not rel.lower().endswith(".png"):
                continue
            filename = posixpath.basename(rel)
            stem = filename[:-4]
            if not stem:
                continue
            prev = entries.get(stem)
            if prev is None or (
                "/GameBezels/" in rel and "/GameBezels/" not in prev
            ):
                entries[stem] = rel

        sys_entries: dict[str, str] = {
            k: v for k, v in entries.items() if self._is_system_overlay_path(v)
        }
        cache_complete = True
        if data.get("truncated"):
            # Fetch GameBezels/<subdir> subtrees directly when recursive tree was truncated.
            try:
                gb_url = f"https://api.github.com/repos/{self.OWNER}/{q_repo}/contents/retroarch/overlay/GameBezels"
                gb_resp = sess.get(gb_url, timeout=self.timeout)
                self._check_rate_limit(gb_resp, gb_url)
                if gb_resp.status_code == 200:
                    gb_items = gb_resp.json()
                    if isinstance(gb_items, list):
                        for item in gb_items:
                            if not isinstance(item, dict) or item.get("type") != "dir":
                                continue
                            sub_name = str(item.get("name") or "")
                            sub_sha = str(item.get("sha") or "")
                            if not sub_name or not sub_sha:
                                continue
                            sub_url = f"https://api.github.com/repos/{self.OWNER}/{q_repo}/git/trees/{self._quote_repo_segment(sub_sha)}"
                            sub_resp = sess.get(sub_url, timeout=self.timeout)
                            self._check_rate_limit(sub_resp, sub_url)
                            sub_resp.raise_for_status()
                            sub_data = sub_resp.json()
                            for sub_entry in sub_data.get("tree", []):
                                if not isinstance(sub_entry, dict) or sub_entry.get("type") != "blob":
                                    continue
                                fn = str(sub_entry.get("path") or "")
                                if not fn.lower().endswith(".png"):
                                    continue
                                stem = posixpath.basename(fn)[:-4]
                                if stem:
                                    entries[stem] = f"retroarch/overlay/GameBezels/{sub_name}/{fn}"
                elif gb_resp.status_code != 404:
                    cache_complete = False
            except RateLimitError:
                raise
            except Exception as exc:
                cache_complete = False
                logger.warning("Failed to fetch truncated GameBezels subtree for %s: %s", repo, exc)
        if data.get("truncated") or not sys_entries:
            try:
                fetched_sys = self._fetch_system_bezels_from_contents(repo)
                for k, v in fetched_sys.items():
                    sys_entries[k] = v
                    entries.setdefault(k, v)
            except RateLimitError:
                raise
            except Exception as exc:
                if data.get("truncated"):
                    cache_complete = False
                logger.warning("Failed to fetch system bezels for %s: %s", repo, exc)

        names_list = sorted(entries.keys(), key=str.casefold)
        payload = {
            "repo_name": repo,
            "branch": branch,
            "entries": entries,
            "system_entries": sys_entries,
            "names": names_list,
            "fetched_at": time.time(),
        }
        if cache_complete:
            write_bytes_atomic(
                self._cache_file_for_repo(repo),
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            )
        with self._lock:
            st = self._state(repo)
            st.branch = branch
            st.entries = entries
            st.system_entries = sys_entries
            st.names = names_list
            st.match_index_all = None
            st.match_index_games = None
        return list(names_list)

    def _ensure_match_index(
        self, repo: str, names: list[str], *, games_only: bool = False
    ) -> tuple[dict[str, list[str]], dict[str, list[str]], dict[str, list[str]]]:
        attr = "match_index_games" if games_only else "match_index_all"
        with self._lock:
            st = self._state(repo)
            cached = getattr(st, attr)
            if cached is not None:
                return cached
        spaced_map: dict[str, list[str]] = defaultdict(list)
        norm_map: dict[str, list[str]] = defaultdict(list)
        compact_map: dict[str, list[str]] = defaultdict(list)
        for n in names:
            spaced_map[n.replace("_", " ").casefold()].append(n)
            nb = normalize_base(n)
            if nb:
                norm_map[nb].append(n)
                compact_map[nb.replace(" ", "")].append(n)
        idx_tuple = (spaced_map, norm_map, compact_map)
        with self._lock:
            setattr(self._state(repo), attr, idx_tuple)
        return idx_tuple

    def search(
        self, query: str, limit: int = 80, repo_name: str | None = None
    ) -> list[str]:
        """Search cached bezel names by substring and normalized fuzzy match."""
        repo = self._active_repo(repo_name)
        names = self.get_bezel_names(force_refresh=False, repo_name=repo)
        q = query.strip()
        if not q:
            return names[:limit]

        q_lower = q.casefold()
        q_norm = normalize_base(q)
        exact_hits: list[tuple[float, str]] = []
        seen: set[str] = set()

        for n in names:
            low = n.casefold()
            if q_lower in low:
                score = 1.0 if low == q_lower else (0.95 if low.startswith(q_lower) else 0.88)
                exact_hits.append((score, n))
                seen.add(n)

        _, norm_map, _ = self._ensure_match_index(repo, names)
        if q_norm:
            for r_nb, r_names in norm_map.items():
                if q_norm in r_nb:
                    for rn in r_names:
                        if rn not in seen:
                            exact_hits.append((0.86, rn))
                            seen.add(rn)

        if len(exact_hits) < limit and q_norm:
            q_tokens = frozenset(q_norm.split())
            sm = difflib.SequenceMatcher(None, "", q_norm)
            for r_nb, r_names in norm_map.items():
                r_tokens = frozenset(r_nb.split())
                if not (q_tokens & r_tokens) and q_norm[:1] != r_nb[:1]:
                    continue
                sm.set_seq1(r_nb)
                if sm.quick_ratio() < 0.55:
                    continue
                ratio = sm.ratio()
                if ratio >= 0.55:
                    for rn in r_names:
                        if rn not in seen:
                            exact_hits.append((ratio * 0.85, rn))
                            seen.add(rn)

        exact_hits.sort(key=lambda item: (-item[0], len(item[1]), item[1].casefold()))
        return [name for _, name in exact_hits[:limit]]

    def match_bezel(
        self,
        label: str,
        rom_path: str,
        top_n: int = 10,
        repo_name: str | None = None,
    ) -> list[tuple[str, float]]:
        """Rank repo PNG stems against a game's ROM stem, folder, and label."""
        repo = self._active_repo(repo_name)
        names = self.get_bezel_names(force_refresh=False, repo_name=repo)
        with self._lock:
            entries_map = dict(self._state(repo).entries or {})
        game_names = [
            n for n in names if not self._is_system_overlay_path(entries_map.get(n, ""))
        ]
        if not game_names:
            return []

        rom_stem = extract_rom_stem(rom_path)
        folder_hint, _ = extract_path_hints(split_archive_rom_path(rom_path)[0])
        preferred_region = (
            extract_region(rom_stem)
            or (extract_region(folder_hint) if folder_hint else None)
            or extract_region(label)
        )

        spaced_map, norm_map, compact_map = self._ensure_match_index(
            repo, game_names, games_only=True
        )
        best_scores: dict[str, float] = {}

        def add_hit(stem: str, score: float) -> None:
            prev = best_scores.get(stem)
            if prev is None or score > prev:
                best_scores[stem] = score

        sources: list[tuple[str, float]] = []
        if rom_stem:
            sources.append((rom_stem, 1.00))
        if folder_hint and folder_hint != rom_stem:
            sources.append((folder_hint, 0.99))
        if label and label not in (rom_stem, folder_hint):
            sources.append((label, 0.98))

        for src, base_score in sources:
            for hit in spaced_map.get(src.replace("_", " ").casefold(), []):
                add_hit(hit, base_score)
            cleaned = clean_rom_name(src)
            for hit in spaced_map.get(cleaned.replace("_", " ").casefold(), []):
                add_hit(hit, 0.96)
            nb = normalize_base(src)
            if nb:
                for hit in norm_map.get(nb, []):
                    add_hit(hit, 0.94)
                for hit in compact_map.get(nb.replace(" ", ""), []):
                    add_hit(hit, 0.92)

        def sort_key(item: tuple[str, float]) -> tuple:
            stem, sc = item
            return (
                -round(sc, 4),
                _region_rank(stem.replace("_", " "), preferred_region),
                1 if _is_variant_release(stem) else 0,
                len(stem),
                stem.casefold(),
            )

        strong = [k for k, sc in best_scores.items() if sc >= 0.92]
        if len(strong) >= top_n or (top_n == 1 and strong):
            return sorted(best_scores.items(), key=sort_key)[:top_n]

        query_norms = [normalize_base(src) for src, _ in sources]
        query_norms = [qn for qn in dict.fromkeys(query_norms) if qn]
        for qn in query_norms:
            q_tokens = frozenset(qn.split())
            q_len = len(qn)
            sm = difflib.SequenceMatcher(None, "", qn)
            for r_nb, r_names in norm_map.items():
                r_tokens = frozenset(r_nb.split())
                if (
                    len(q_tokens) >= 2
                    and r_nb.startswith(qn + " ")
                    and not _looks_like_sequel_suffix(r_nb[len(qn) + 1 :])
                ):
                    sc = 0.87 + 0.03 * (len(qn) / max(1, len(r_nb)))
                    for rn in r_names:
                        add_hit(rn, sc)
                    continue
                len_ratio = min(q_len, len(r_nb)) / max(q_len, len(r_nb), 1)
                if len_ratio < 0.50 and not (q_tokens & r_tokens):
                    continue
                if not (q_tokens & r_tokens) and qn[:2] != r_nb[:2]:
                    continue
                sm.set_seq1(r_nb)
                if sm.real_quick_ratio() < 0.62 or sm.quick_ratio() < 0.62:
                    continue
                seq = sm.ratio()
                if seq < 0.62:
                    continue
                union_len = len(q_tokens | r_tokens)
                jaccard = len(q_tokens & r_tokens) / union_len if union_len else 0.0
                fuzzy = min(0.89, 0.70 * seq + 0.30 * jaccard)
                if fuzzy >= 0.60:
                    for rn in r_names:
                        add_hit(rn, fuzzy)

        return sorted(best_scores.items(), key=sort_key)[:top_n]

    def download_bezel_png(
        self, bezel_stem: str, repo_name: str | None = None
    ) -> bytes:
        """Download raw PNG bytes for bezel_stem from raw.githubusercontent.com."""
        repo = self._active_repo(repo_name)
        with self._lock:
            st = self._state(repo)
            rel_path = (st.entries or {}).get(bezel_stem) or (
                st.system_entries or {}
            ).get(bezel_stem)
            branch = st.branch
        if not rel_path and self.has_cached_names(repo_name=repo):
            try:
                self.get_bezel_names(force_refresh=False, repo_name=repo)
            except Exception:
                pass
        if not rel_path:
            self.get_cached_system_bezels(repo_name=repo)
        with self._lock:
            st = self._state(repo)
            rel_path = (st.entries or {}).get(bezel_stem) or (
                st.system_entries or {}
            ).get(bezel_stem)
            branch = st.branch
        if not rel_path:
            rel_path = f"{self._default_prefix_for_repo(repo)}{bezel_stem}.png"
        quoted_rel = "/".join(urllib.parse.quote(part, safe="") for part in rel_path.split("/"))
        branches = [branch] if branch == "master" else [branch, "master"]
        sess = self._get_session()
        raw_headers = {"Authorization": None, "Accept": "*/*"}
        q_repo = self._quote_repo_segment(repo)
        for br in branches:
            q_br = self._quote_repo_segment(br)
            url = f"https://raw.githubusercontent.com/{self.OWNER}/{q_repo}/{q_br}/{quoted_rel}"
            resp = sess.get(url, timeout=self.timeout, headers=raw_headers)
            if resp.status_code == 404:
                continue
            resp.raise_for_status()
            if not resp.content.startswith(PNG_MAGIC):
                raise LibretroError(tr("Ответ не является PNG: {url}", url=url))
            return resp.content
        raise LibretroError(tr("Оверлей '{name}.png' не найден (404)", name=bezel_stem))
