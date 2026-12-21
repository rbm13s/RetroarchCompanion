"""Device profile management and cross-platform RetroArch playlist migration."""

from __future__ import annotations

import posixpath
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Sequence

from .config import AppConfig
from .matcher import split_archive_rom_path
from .playlist_manager import load_playlist_document, save_playlist_document

LEGACY_CONFIG_NAMES_TOOLTIP: str = (
    "Для старых версий RetroArch (1.8.x и ниже, PS Classic / Retroboot): имена .cfg "
    "для аркадных игр (FBNeo, MAME, Naomi и др.) берутся из названия в плейлисте с заменой "
    "спецсимволов на '_', а не из имени ROM/zip-файла.\n"
    "Для современных версий RetroArch 1.9+ (ПК, Switch, PS Vita, Wii U, PS3, PS2, PSP, 3DS) "
    "оставьте выключенным."
)

PLATFORM_PRESETS: dict[str, dict[str, object]] = {
    "psc": {
        "label": "PS Classic / Retroboot / AutoBleem",
        "roms_prefix": "/media/roms",
        "cores_prefix": "/media/retroarch/cores",
        "core_ext": ".so",
        "legacy_arcade_config_names": True,
    },
    "pc": {
        "label": "Windows / Linux PC",
        "roms_prefix": "C:/ROMs",
        "cores_prefix": "cores",
        "core_ext": ".dll",
        "legacy_arcade_config_names": False,
    },
    "switch": {
        "label": "Nintendo Switch",
        "roms_prefix": "/roms",
        "cores_prefix": "/retroarch/cores",
        "core_ext": "_libretro_libnx.nro",
        "legacy_arcade_config_names": False,
    },
    "vita": {
        "label": "PS Vita",
        "roms_prefix": "ux0:/Roms",
        "cores_prefix": "app0:",
        "core_ext": ".self",
        "legacy_arcade_config_names": False,
    },
    "wii": {
        "label": "Nintendo Wii",
        "roms_prefix": "sd:/roms",
        "cores_prefix": "sd:/retroarch/cores",
        "core_ext": "_libretro_wii.dol",
        "legacy_arcade_config_names": False,
        "coming_soon": True,
    },
    "wiiu": {
        "label": "Nintendo Wii U",
        "roms_prefix": "sd:/roms",
        "cores_prefix": "sd:/retroarch/cores",
        "core_ext": "_libretro_wiiu.rpx",
        "legacy_arcade_config_names": False,
        "coming_soon": True,
    },
    "ps3": {
        "label": "PS3",
        "roms_prefix": "/dev_hdd0/ROMS",
        "cores_prefix": "/dev_hdd0/game/SSNE10000/USRDIR/cores",
        "core_ext": "_libretro_psl1ght.self",
        "legacy_arcade_config_names": False,
        "coming_soon": True,
    },
    "ps2": {
        "label": "PS2",
        "roms_prefix": "mass:/roms",
        "cores_prefix": "mass:/retroarch/cores",
        "core_ext": "_libretro_ps2.elf",
        "legacy_arcade_config_names": False,
        "coming_soon": True,
    },
    "psp": {
        "label": "PSP",
        "roms_prefix": "ms0:/roms",
        "cores_prefix": "ms0:/PSP/GAME/RetroArch/cores",
        "core_ext": "_libretro_psp1.pbp",
        "legacy_arcade_config_names": False,
    },
    "3ds": {
        "label": "Nintendo 3DS",
        "roms_prefix": "sdmc:/roms",
        "cores_prefix": "sdmc:/retroarch/cores",
        "core_ext": "_libretro_ctr.cia",
        "legacy_arcade_config_names": False,
        "coming_soon": True,
    },
    "custom": {
        "label": "Custom",
        "roms_prefix": "",
        "cores_prefix": "",
        "core_ext": ".so",
        "legacy_arcade_config_names": False,
    },
}

_CONSOLE_POSIX_SCHEMES: tuple[str, ...] = (
    "/",
    "app0:",
    "sdmc:",
    "ux0:",
    "uma0:",
    "sd:",
    "mass:",
    "ms0:",
    "ef0:",
    "mc0:",
    "mc1:",
)

_CORE_SUFFIXES: tuple[str, ...] = (
    "_libretro_libnx.nro",
    "_libretro_vita.self",
    "_libretro_android.so",
    "_libretro_wii.dol",
    "_libretro_wiiu.rpx",
    "_libretro_wiiu.elf",
    "_libretro_psl1ght.self",
    "_libretro_ps3.self",
    "_libretro_ps2.elf",
    "_libretro_psp1.pbp",
    "_libretro_psp.pbp",
    "_libretro_ctr.cia",
    "_libretro_ctr.3dsx",
    "_libretro.dll",
    "_libretro.so",
    "_libretro.dylib",
    "_libnx.nro",
    "_vita.self",
    "_wii.dol",
    "_wiiu.rpx",
    "_psl1ght.self",
    "_ps3.self",
    "_ps2.elf",
    "_psp1.pbp",
    "_ctr.cia",
    "_ctr.3dsx",
    ".dll",
    ".so",
    ".nro",
    ".self",
    ".dylib",
    ".dol",
    ".rpx",
    ".elf",
    ".pbp",
    ".cia",
    ".3dsx",
)
_CORE_COMPOUND_SUFFIX_RE = re.compile(
    r"_libretro(?:_[a-z0-9]+)?\.(?:dll|so|nro|self|dylib|cia|3dsx|dol|rpx|elf|pbp)$",
    re.IGNORECASE,
)


@dataclass(slots=True)
class DeviceProfile:
    """Saved RetroArch installation profile for quick switching & migration."""

    name: str
    retroarch_dir: str
    platform: str = "custom"
    roms_prefix: str = ""
    cores_prefix: str = ""
    core_ext: str = ".so"
    legacy_arcade_config_names: bool = False
    connection_type: str = "local"  # "local" | "mtp"
    mtp_device: str = ""
    mtp_storage: str = ""
    mtp_subpath: str = "retroarch"
    shader_preview_image: str = ""
    remap_gamepad: str = ""


@dataclass(frozen=True, slots=True)
class PlaylistExportPreview:
    item_index: int | None
    label: str
    old_rom_path: str
    new_rom_path: str
    old_core_path: str
    new_core_path: str
    verification: str


def profiles_from_config(config: AppConfig) -> list[DeviceProfile]:
    """Load validated DeviceProfile objects from AppConfig."""
    out: list[DeviceProfile] = []
    for raw in config.device_profiles:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        conn = str(raw.get("connection_type") or "local").strip().casefold()
        if conn not in ("local", "mtp"):
            conn = "local"
        out.append(
            DeviceProfile(
                name=name,
                retroarch_dir=str(raw.get("retroarch_dir") or "").strip(),
                platform=str(raw.get("platform") or "custom").strip() or "custom",
                roms_prefix=str(raw.get("roms_prefix") or "").strip(),
                cores_prefix=str(raw.get("cores_prefix") or "").strip(),
                core_ext=str(raw.get("core_ext") or ".so").strip() or ".so",
                legacy_arcade_config_names=bool(
                    raw.get("legacy_arcade_config_names", False)
                ),
                connection_type=conn,
                mtp_device=str(raw.get("mtp_device") or "").strip(),
                mtp_storage=str(raw.get("mtp_storage") or "").strip(),
                mtp_subpath=str(raw.get("mtp_subpath") or "retroarch").strip() or "retroarch",
                shader_preview_image=str(raw.get("shader_preview_image") or "").strip(),
                remap_gamepad=str(raw.get("remap_gamepad") or "").strip().lower(),
            )
        )
    return out


def profiles_to_config(
    config: AppConfig,
    profiles: Sequence[DeviceProfile],
    active_name: str = "",
) -> None:
    """Persist DeviceProfile list and active profile name onto AppConfig."""
    config.device_profiles = [asdict(p) for p in profiles]
    config.active_profile = active_name.strip()


def get_active_profile(config: AppConfig) -> DeviceProfile | None:
    """Return the active DeviceProfile from config, or None if unset/manual."""
    active_name = (config.active_profile or "").strip().casefold()
    if not active_name:
        return None
    for prof in profiles_from_config(config):
        if prof.name.casefold() == active_name:
            return prof
    return None


def is_platform_coming_soon(platform: str) -> bool:
    """Return True if a platform preset is temporarily disabled as Coming Soon."""
    meta = PLATFORM_PRESETS.get((platform or "").strip().casefold())
    return bool(meta and meta.get("coming_soon", False))


def format_platform_label(platform: str) -> str:
    """Return display label for a platform preset, appending '(Coming Soon)' when disabled."""
    key = (platform or "").strip().casefold()
    meta = PLATFORM_PRESETS.get(key)
    label = str(meta["label"]) if meta else platform
    if meta and meta.get("coming_soon", False):
        return f"{label} (Coming Soon)"
    return label


def is_ps_classic_profile(config: AppConfig) -> bool:
    """Return True only when the active device profile targets PS Classic ('psc')."""
    prof = get_active_profile(config)
    return prof is not None and prof.platform.strip().casefold() == "psc"


def convert_core_path_for_platform(
    core_path: str,
    target_cores_prefix: str,
    target_core_ext: str,
    *,
    strip_km_prefix: bool = True,
) -> str:
    """Convert a RetroArch core_path for another platform/device."""
    raw = (core_path or "").strip()
    if not raw or raw.upper() == "DETECT":
        return raw

    base = posixpath.basename(raw.replace("\\", "/"))
    base_low = base.casefold()
    m_compound = _CORE_COMPOUND_SUFFIX_RE.search(base)
    if m_compound:
        core_id = base[: m_compound.start()]
    else:
        core_id = base
        for sfx in _CORE_SUFFIXES:
            if base_low.endswith(sfx):
                core_id = base[: len(base) - len(sfx)]
                break
    if not core_id:
        core_id = posixpath.splitext(base)[0]

    if strip_km_prefix and core_id.casefold().startswith("km_"):
        core_id = core_id[3:]

    ext = (target_core_ext or ".so").strip()
    if ext.startswith("_"):
        clean_id = core_id[:-len("_libretro")] if core_id.endswith("_libretro") else core_id
        suffix = ext if ext.startswith("_libretro") else f"_libretro{ext}"
        filename = f"{clean_id}{suffix}"
    else:
        if not ext.startswith("."):
            ext = "." + ext
        clean_id = core_id if core_id.endswith("_libretro") else f"{core_id}_libretro"
        filename = f"{clean_id}{ext}"

    prefix = (target_cores_prefix or "").strip().replace("\\", "/").rstrip("/")
    return f"{prefix}/{filename}" if prefix else filename


def convert_rom_path_prefix(rom_path: str, src_prefix: str, dst_prefix: str) -> str:
    """Replace src_prefix with dst_prefix on rom_path while preserving #inner archive suffix."""
    raw = (rom_path or "").strip()
    src_norm = (src_prefix or "").strip().replace("\\", "/").rstrip("/")
    dst_norm = (dst_prefix or "").strip().replace("\\", "/").rstrip("/")
    if not raw or not src_norm or not dst_norm:
        return raw

    outer, inner = split_archive_rom_path(raw)
    outer_norm = outer.replace("\\", "/")
    if outer_norm.casefold() == src_norm.casefold():
        new_outer = dst_norm
    elif outer_norm.casefold().startswith(src_norm.casefold() + "/"):
        rel = outer_norm[len(src_norm) :]
        new_outer = dst_norm + rel
    else:
        return raw

    if "\\" in dst_prefix and not dst_norm.casefold().startswith(_CONSOLE_POSIX_SCHEMES):
        new_outer = new_outer.replace("/", "\\")
    return f"{new_outer}#{inner}" if inner else new_outer


def export_playlist_for_profile(
    src_lpl: Path,
    dst_lpl: Path,
    *,
    src_roms_prefix: str,
    dst_roms_prefix: str,
    target_cores_prefix: str,
    target_core_ext: str,
    strip_km_prefix: bool = True,
) -> int:
    """Load src_lpl, rewrite ROM & core paths for target platform, and save atomically to dst_lpl."""
    doc = load_playlist_document(src_lpl)
    converted = 0
    if doc.default_core_path:
        doc.default_core_path = convert_core_path_for_platform(
            doc.default_core_path,
            target_cores_prefix,
            target_core_ext,
            strip_km_prefix=strip_km_prefix,
        )
    for item in doc.items:
        new_rom = convert_rom_path_prefix(item.path, src_roms_prefix, dst_roms_prefix)
        new_core = convert_core_path_for_platform(
            item.core_path,
            target_cores_prefix,
            target_core_ext,
            strip_km_prefix=strip_km_prefix,
        )
        if new_rom != item.path or new_core != item.core_path:
            converted += 1
        item.path = new_rom
        item.core_path = new_core

    doc.file_path = Path(dst_lpl)
    save_playlist_document(doc)
    return converted


def preview_playlist_export(
    src_lpl: Path,
    *,
    src_roms_prefix: str,
    dst_roms_prefix: str,
    target_cores_prefix: str,
    target_core_ext: str,
    strip_km_prefix: bool = True,
) -> list[PlaylistExportPreview]:
    """Describe path/core rewrites without writing files or claiming target validation."""
    doc = load_playlist_document(src_lpl)
    rows: list[PlaylistExportPreview] = []

    src_norm = (src_roms_prefix or "").strip().replace("\\", "/").rstrip("/")
    dst_norm = (dst_roms_prefix or "").strip().replace("\\", "/").rstrip("/")

    def verification(old_rom: str, new_rom: str, old_core: str, new_core: str) -> str:
        if src_norm and dst_norm and old_rom and old_rom == new_rom and src_norm.casefold() != dst_norm.casefold():
            return "source_prefix_mismatch"
        if old_rom != new_rom or old_core != new_core:
            return "unverified"
        return "unchanged"

    if doc.default_core_path:
        new_default = convert_core_path_for_platform(
            doc.default_core_path, target_cores_prefix, target_core_ext,
            strip_km_prefix=strip_km_prefix,
        )
        if new_default != doc.default_core_path:
            rows.append(PlaylistExportPreview(
                None, "Default core", "", "", doc.default_core_path, new_default,
                "unverified",
            ))
    for index, item in enumerate(doc.items):
        new_rom = convert_rom_path_prefix(item.path, src_roms_prefix, dst_roms_prefix)
        new_core = convert_core_path_for_platform(
            item.core_path, target_cores_prefix, target_core_ext,
            strip_km_prefix=strip_km_prefix,
        )
        state = verification(item.path, new_rom, item.core_path, new_core)
        if state != "unchanged":
            rows.append(PlaylistExportPreview(
                index, item.label, item.path, new_rom, item.core_path, new_core, state,
            ))
    return rows
