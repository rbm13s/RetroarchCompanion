"""RetroArch .lpl playlist loading, editing, ROM scanning, health check, and atomic saving."""

from __future__ import annotations

import html
import json
import os
import posixpath
import re
import shutil
import subprocess
import threading
import uuid
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .cleanup_manager import list_installed_cores
from .i18n import tr
from .libretro_client import write_bytes_atomic
from .matcher import split_archive_rom_path
from .mtp_manager import load_mtp_rom_index, mtp_rom_exists
from .models import resolve_core_info_dir
from .models import THUMB_TYPES
from .playlist_parser import sanitize_thumbnail_name
from .rdb_manager import RdbIndex, load_rdb_for_playlist

LABEL_DISPLAY_MODES: tuple[tuple[int, str], ...] = (
    (0, "Показывать полностью"),
    (1, "Скрыть ()"),
    (2, "Скрыть []"),
    (3, "Скрыть () и []"),
    (4, "Оставить только регион"),
    (5, "Оставить только диск"),
    (6, "Оставить регион и диск"),
)


DEFAULT_ROM_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".chd",
        ".cue",
        ".bin",
        ".iso",
        ".img",
        ".pbp",
        ".m3u",
        ".zip",
        ".7z",
        ".sfc",
        ".smc",
        ".nes",
        ".gb",
        ".gbc",
        ".gba",
        ".md",
        ".gen",
        ".smd",
        ".sms",
        ".gg",
        ".32x",
        ".n64",
        ".z64",
        ".v64",
        ".nds",
        ".dsi",
        ".cso",
        ".gdi",
        ".cdi",
        ".nsp",
        ".xci",
        ".vpk",
        ".a26",
        ".a52",
        ".a78",
        ".j64",
        ".lnx",
        ".pce",
    }
)

ARCHIVE_INNER_ROM_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".sfc",
        ".smc",
        ".fig",
        ".swc",
        ".bs",
        ".st",
        ".nes",
        ".unf",
        ".fds",
        ".gb",
        ".gbc",
        ".gba",
        ".md",
        ".gen",
        ".smd",
        ".sms",
        ".gg",
        ".sg",
        ".32x",
        ".n64",
        ".z64",
        ".v64",
        ".nds",
        ".dsi",
        ".pce",
        ".a26",
        ".a52",
        ".a78",
        ".j64",
        ".lnx",
        ".ngp",
        ".ngc",
        ".ws",
        ".wsc",
        ".col",
        ".int",
        ".vec",
        ".o2",
        ".chd",
        ".cue",
        ".iso",
        ".cso",
        ".pbp",
        ".gdi",
        ".cdi",
        ".nsp",
        ".xci",
        ".vpk",
    }
)

_CUE_FILE_RE = re.compile(r'^\s*FILE\s+"([^"]+)"', re.IGNORECASE | re.MULTILINE)
_CONSOLE_ONLY_PREFIX_RE = re.compile(
    r"^(?:app\d+:|ux\d+:|uma\d+:|sdmc:|sd:|mass\d*:|ms\d+:|ef\d+:|mc\d+:"
    r"|/media/|/storage/|/retroarch/|/switch/|/vita/|/dev_hdd\d+/|/dev_usb\d+/)",
    re.IGNORECASE,
)
_CONSOLE_MOUNT_PREFIXES: tuple[str, ...] = (
    "/media/",
    "/storage/",
    "sdmc:/",
    "ux0:/",
    "uma0:/",
    "sd:/",
    "mass:/",
    "ms0:/",
    "ef0:/",
    "/dev_hdd0/",
    "/dev_usb000/",
)
_PLATFORM_DEFAULT_ROM_PREFIX: dict[str, str] = {
    "psc": "/media/roms",
    "switch": "/roms",
    "vita": "ux0:/roms",
    "wiiu": "sd:/roms",
    "ps3": "/dev_hdd0/ROMS",
    "ps2": "mass:/roms",
    "psp": "ms0:/roms",
    "3ds": "sdmc:/roms",
}
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


@dataclass(frozen=True, slots=True)
class InstalledCoreInfo:
    """Discovered RetroArch core library paired with .info display metadata."""

    filename: str
    stem: str
    display_name: str
    core_name: str
    core_path: str


@dataclass(slots=True)
class PlaylistItemRecord:
    """Editable entry inside a RetroArch .lpl playlist."""

    path: str
    label: str
    core_path: str = "DETECT"
    core_name: str = "DETECT"
    crc32: str = ""
    db_name: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out = dict(self.extra)
        out["path"] = self.path
        out["label"] = self.label
        out["core_path"] = self.core_path or "DETECT"
        out["core_name"] = self.core_name or "DETECT"
        out["crc32"] = self.crc32
        out["db_name"] = self.db_name
        return out


@dataclass(slots=True)
class PlaylistDocument:
    """Full editable representation of a RetroArch .lpl playlist."""

    name: str
    file_path: Path
    format_kind: str = "json"  # "json" | "legacy"
    version: str = "1.5"
    default_core_path: str = ""
    default_core_name: str = ""
    label_display_mode: int = 0
    right_thumbnail_mode: int = 0
    left_thumbnail_mode: int = 0
    sort_mode: int = 0
    items: list[PlaylistItemRecord] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_json_dict(self) -> dict[str, Any]:
        out = dict(self.extra)
        out["version"] = self.version or "1.5"
        out["default_core_path"] = self.default_core_path
        out["default_core_name"] = self.default_core_name
        out["label_display_mode"] = self.label_display_mode
        out["right_thumbnail_mode"] = self.right_thumbnail_mode
        out["left_thumbnail_mode"] = self.left_thumbnail_mode
        out["sort_mode"] = self.sort_mode
        out["items"] = [item.to_dict() for item in self.items]
        return out


@dataclass(slots=True)
class PlaylistHealthReport:
    """Health inspection results for a PlaylistDocument."""

    total_items: int
    duplicate_indices: set[int]
    broken_core_indices: set[int]
    missing_rom_indices: set[int]
    default_core_broken: bool
    broken_core_paths: list[str]
    rdb_path: Path | None = None
    not_in_rdb_indices: set[int] = field(default_factory=set)


@dataclass(slots=True)
class ScanMergeResult:
    """Counts of playlist entries added, updated, or removed during folder scan merge."""

    added: int = 0
    updated: int = 0
    removed: int = 0


_KNOWN_DOC_KEYS = frozenset(
    {
        "version",
        "default_core_path",
        "default_core_name",
        "label_display_mode",
        "right_thumbnail_mode",
        "left_thumbnail_mode",
        "sort_mode",
        "items",
    }
)
_KNOWN_ITEM_KEYS = frozenset({"path", "label", "core_path", "core_name", "crc32", "db_name"})


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def load_playlist_document(lpl_path: Path) -> PlaylistDocument:
    """Load JSON or legacy 6-line .lpl file while preserving unknown fields."""
    raw = lpl_path.read_text(encoding="utf-8-sig", errors="replace")
    stripped = raw.lstrip()
    if stripped.startswith("{"):
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError(tr("Неподдерживаемый формат плейлиста: {name}", name=lpl_path.name))
        items: list[PlaylistItemRecord] = []
        for raw_item in data.get("items") or []:
            if not isinstance(raw_item, dict):
                continue
            extra_item = {k: v for k, v in raw_item.items() if k not in _KNOWN_ITEM_KEYS}
            items.append(
                PlaylistItemRecord(
                    path=str(raw_item.get("path") or ""),
                    label=str(raw_item.get("label") or ""),
                    core_path=str(raw_item.get("core_path") or "DETECT"),
                    core_name=str(raw_item.get("core_name") or "DETECT"),
                    crc32=str(raw_item.get("crc32") or ""),
                    db_name=str(raw_item.get("db_name") or ""),
                    extra=extra_item,
                )
            )
        extra_doc = {k: v for k, v in data.items() if k not in _KNOWN_DOC_KEYS}
        return PlaylistDocument(
            name=lpl_path.stem,
            file_path=lpl_path,
            format_kind="json",
            version=str(data.get("version") or "1.5"),
            default_core_path=str(data.get("default_core_path") or ""),
            default_core_name=str(data.get("default_core_name") or ""),
            label_display_mode=_safe_int(data.get("label_display_mode"), 0),
            right_thumbnail_mode=_safe_int(data.get("right_thumbnail_mode"), 0),
            left_thumbnail_mode=_safe_int(data.get("left_thumbnail_mode"), 0),
            sort_mode=_safe_int(data.get("sort_mode"), 0),
            items=items,
            extra=extra_doc,
        )

    lines = raw.splitlines()
    legacy_items: list[PlaylistItemRecord] = []
    for idx in range(0, len(lines), 6):
        chunk = lines[idx : idx + 6]
        if len(chunk) < 2:
            break
        rom_path = chunk[0].strip()
        label = chunk[1].strip()
        if not label and not rom_path:
            continue
        legacy_items.append(
            PlaylistItemRecord(
                path=rom_path,
                label=label or rom_path,
                core_path=(chunk[2].strip() if len(chunk) > 2 else "") or "DETECT",
                core_name=(chunk[3].strip() if len(chunk) > 3 else "") or "DETECT",
                crc32=chunk[4].strip() if len(chunk) > 4 else "",
                db_name=chunk[5].strip() if len(chunk) > 5 else "",
            )
        )
    return PlaylistDocument(
        name=lpl_path.stem,
        file_path=lpl_path,
        format_kind="legacy",
        version="1.5",
        items=legacy_items,
    )


def save_playlist_document(doc: PlaylistDocument, path: Path | None = None) -> Path:
    """Save PlaylistDocument atomically as RetroArch JSON v1.5 .lpl."""
    target = path or doc.file_path
    payload = (json.dumps(doc.to_json_dict(), indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    write_bytes_atomic(target, payload)
    doc.file_path = target
    doc.name = target.stem
    doc.format_kind = "json"
    return target


def create_empty_playlist(
    playlists_dir: Path,
    name: str,
    default_core_path: str = "",
    default_core_name: str = "",
) -> PlaylistDocument:
    """Create and persist a new empty JSON playlist in playlists_dir."""
    cleaned = name.strip()
    if cleaned.lower().endswith(".lpl"):
        cleaned = cleaned[:-4].strip()
    if not cleaned or any(sep in cleaned for sep in ("/", "\\", ":", "*", "?", '"', "<", ">", "|")):
        raise ValueError(tr("Недопустимое имя плейлиста: {name}", name=name))
    dest = Path(playlists_dir) / f"{cleaned}.lpl"
    if dest.exists():
        raise FileExistsError(tr("Плейлист «{name}.lpl» уже существует.", name=cleaned))
    doc = PlaylistDocument(
        name=cleaned,
        file_path=dest,
        format_kind="json",
        version="1.5",
        default_core_path=default_core_path.strip(),
        default_core_name=default_core_name.strip(),
        items=[],
    )
    save_playlist_document(doc, dest)
    return doc


def delete_playlist(lpl_path: Path, backup_dir: Path | None = None) -> Path | None:
    """Delete lpl_path, optionally moving it to backup_dir first."""
    target = Path(lpl_path)
    if not target.is_file():
        return None
    if backup_dir is not None:
        backup_dir = Path(backup_dir)
        backup_dir.mkdir(parents=True, exist_ok=True)
        dest = backup_dir / target.name
        if dest.exists():
            dest = backup_dir / f"{target.stem}_{uuid.uuid4().hex[:6]}{target.suffix}"
        shutil.move(str(target), str(dest))
        return dest
    target.unlink()
    return None


def _rename_file_safe(src: Path, dest: Path) -> bool:
    """Rename src to dest, returning whether the requested name is in place."""
    if src == dest and src.name == dest.name:
        return True
    try:
        same_file = dest.exists() and os.path.samefile(src, dest)
    except OSError:
        same_file = False
    if same_file:
        if src.name == dest.name:
            return True
        tmp = dest.parent / f".ren.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        src.replace(tmp)
        try:
            tmp.replace(dest)
        except OSError:
            try:
                tmp.replace(src)
            except OSError:
                pass
            raise
        return True
    if dest.exists():
        return False
    src.replace(dest)
    return True


def sync_renamed_thumbnails(
    retroarch_dir: Path,
    playlist_name: str,
    old_label: str,
    new_label: str,
) -> int:
    """Rename local PNG thumbnails matching old_label to new_label across THUMB_TYPES."""
    old_san = sanitize_thumbnail_name(old_label.strip())
    new_san = sanitize_thumbnail_name(new_label.strip())
    if not old_san or not new_san or old_san == new_san:
        return 0
    renamed_thumbs = 0
    pl_thumb_dir = Path(retroarch_dir) / "thumbnails" / playlist_name
    for thumb_type in THUMB_TYPES:
        folder = pl_thumb_dir / thumb_type
        if not folder.is_dir():
            continue
        src = folder / f"{old_san}.png"
        if not src.is_file():
            target_cf = f"{old_san}.png".casefold()
            try:
                with os.scandir(folder) as it:
                    for entry in it:
                        if entry.is_file() and entry.name.casefold() == target_cf:
                            src = Path(entry.path)
                            break
            except OSError:
                continue
        if src.is_file():
            dest = folder / f"{new_san}.png"
            if _rename_file_safe(src, dest):
                renamed_thumbs += 1
    return renamed_thumbs


def rename_playlist_item(
    doc: PlaylistDocument,
    index: int,
    new_label: str,
    retroarch_dir: Path | None = None,
    sync_thumbnails: bool = False,
) -> tuple[bool, int]:
    """Rename item label at index; optionally rename local PNG thumbnails matching old label."""
    if not (0 <= index < len(doc.items)):
        return False, 0
    cleaned = new_label.strip()
    if not cleaned:
        return False, 0
    item = doc.items[index]
    old_label = item.label
    if cleaned == old_label:
        return False, 0

    renamed_thumbs = 0
    if sync_thumbnails and retroarch_dir is not None:
        renamed_thumbs = sync_renamed_thumbnails(
            Path(retroarch_dir), doc.name, old_label, cleaned
        )

    item.label = cleaned
    return True, renamed_thumbs


def sort_playlist_items(
    doc: PlaylistDocument,
    by: str = "label",
    descending: bool = False,
) -> bool:
    """Sort playlist items in place by 'label' or 'path'. Returns True if order changed."""
    if len(doc.items) <= 1:
        return False
    before = [(i.label, i.path) for i in doc.items]
    if by == "path":
        doc.items.sort(key=lambda it: (it.path.casefold(), it.label.casefold()), reverse=descending)
    else:
        doc.items.sort(key=lambda it: (it.label.casefold(), it.path.casefold()), reverse=descending)
    after = [(i.label, i.path) for i in doc.items]
    return before != after


def deduplicate_playlist_items(doc: PlaylistDocument) -> int:
    """Remove duplicate entries by normalized (path, label), keeping first occurrence."""
    seen: set[tuple[str, str]] = set()
    kept: list[PlaylistItemRecord] = []
    removed = 0
    for item in doc.items:
        key = (
            item.path.strip().replace("\\", "/").casefold(),
            item.label.strip().casefold(),
        )
        if key in seen:
            removed += 1
            continue
        seen.add(key)
        kept.append(item)
    doc.items = kept
    return removed


def bulk_replace_path_prefix(
    doc: PlaylistDocument,
    old_prefix: str,
    new_prefix: str,
    slash_mode: str = "",
) -> int:
    """Replace old_prefix with new_prefix across item paths (and optional slash normalization)."""
    old_clean = old_prefix.strip()
    old_norm = old_clean.replace("\\", "/")
    new_norm = new_prefix.strip().replace("\\", "/")
    changed = 0

    for item in doc.items:
        orig = item.path
        outer_orig, inner = split_archive_rom_path(orig)
        cur = outer_orig.replace("\\", "/")
        if old_norm:
            if cur.casefold().startswith(old_norm.casefold()) and (
                len(cur) == len(old_norm)
                or old_norm.endswith("/")
                or cur[len(old_norm)] == "/"
            ):
                suffix = cur[len(old_norm) :]
                if new_norm.endswith("/") and suffix.startswith("/"):
                    cur = new_norm + suffix.lstrip("/")
                elif new_norm and suffix and not new_norm.endswith("/") and not suffix.startswith("/"):
                    cur = f"{new_norm}/{suffix}"
                else:
                    cur = f"{new_norm}{suffix}"
        if slash_mode == "posix":
            cur = cur.replace("\\", "/")
        elif slash_mode == "windows":
            cur = cur.replace("/", "\\")
        elif slash_mode == "":
            # Preserve separator style of new_prefix if given, else original
            if "\\" in new_prefix and "/" not in new_prefix:
                cur = cur.replace("/", "\\")
            elif "\\" in outer_orig and "/" not in outer_orig and "/" not in new_prefix:
                cur = cur.replace("/", "\\")
        final_path = f"{cur}#{inner}" if inner else cur
        if final_path != orig:
            item.path = final_path
            changed += 1
    return changed


def bulk_set_core(
    doc: PlaylistDocument,
    core_path: str,
    core_name: str,
    update_items: bool = True,
    indices: list[int] | None = None,
) -> int:
    """Update playlist default core and/or item cores."""
    cp = core_path.strip() or "DETECT"
    cn = core_name.strip() or "DETECT"
    changed = 0
    if indices is None:
        if doc.default_core_path != cp or doc.default_core_name != cn:
            doc.default_core_path = cp
            doc.default_core_name = cn
            changed += 1
        target_indices = range(len(doc.items)) if update_items else range(0)
    else:
        target_indices = [i for i in indices if 0 <= i < len(doc.items)]

    for i in target_indices:
        it = doc.items[i]
        if it.core_path != cp or it.core_name != cn:
            it.core_path = cp
            it.core_name = cn
            changed += 1
    return changed


def _inspect_zip_roms(zip_path: Path, inner_exts: frozenset[str]) -> list[tuple[str, str]]:
    """Return sorted (member_path, crc32_tag) tuples for ROM files inside a .zip archive."""
    out: list[tuple[str, str]] = []
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                member = info.filename.replace("\\", "/").lstrip("/")
                if not member:
                    continue
                ext = posixpath.splitext(member)[1].lower()
                if ext not in inner_exts:
                    continue
                crc_str = f"{info.CRC:08X}|crc" if info.file_size > 0 else ""
                out.append((member, crc_str))
    except (OSError, zipfile.BadZipFile):
        return []
    out.sort(key=lambda pair: pair[0].casefold())
    return out


def _inspect_7z_roms(archive_path: Path, inner_exts: frozenset[str]) -> list[tuple[str, str]]:
    """Return sorted (member_path, crc32_tag) tuples inside a .7z archive via 7z CLI."""
    try:
        from .backup_manager import find_7z_executable

        exe = find_7z_executable()
    except Exception:
        return []
    if exe is None:
        return []
    try:
        proc = subprocess.run(
            [str(exe), "l", "-slt", "-sccUTF-8", str(archive_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0 or not proc.stdout:
        return []

    body = proc.stdout.split("----------", 1)[-1]
    out: list[tuple[str, str]] = []
    for block in re.split(r"\r?\n\s*\r?\n", body):
        kv: dict[str, str] = {}
        for line in block.splitlines():
            if " = " in line:
                k, v = line.split(" = ", 1)
                kv[k.strip()] = v.strip()
        if not kv or kv.get("Folder") == "+":
            continue
        member = kv.get("Path", "").replace("\\", "/").lstrip("/")
        if not member:
            continue
        ext = posixpath.splitext(member)[1].lower()
        if ext not in inner_exts:
            continue
        raw_crc = kv.get("CRC", "").strip()
        crc_str = f"{raw_crc.upper()}|crc" if re.match(r"^[0-9A-Fa-f]{8}$", raw_crc) else ""
        out.append((member, crc_str))
    out.sort(key=lambda pair: pair[0].casefold())
    return out


def _inspect_archive_roms(archive_path: Path, inner_exts: frozenset[str]) -> list[tuple[str, str]]:
    ext = archive_path.suffix.lower()
    if ext == ".zip":
        return _inspect_zip_roms(archive_path, inner_exts)
    if ext == ".7z":
        return _inspect_7z_roms(archive_path, inner_exts)
    return []


@dataclass(frozen=True, slots=True)
class ArcadeDatEntry:
    """Metadata for a single machine/game parsed from a MAME/FBNeo XML or ClrMamePro DAT."""

    name: str
    description: str
    cloneof: str = ""
    romof: str = ""
    is_bios: bool = False
    is_device: bool = False
    runnable: bool = True
    driver_status: str = ""
    chd_names: tuple[str, ...] = ()

    @property
    def is_clone(self) -> bool:
        return bool(self.cloneof)

    @property
    def is_bios_or_device(self) -> bool:
        return self.is_bios or self.is_device or not self.runnable

    @property
    def is_preliminary(self) -> bool:
        return self.driver_status == "preliminary"


@dataclass(frozen=True, slots=True)
class ArcadeScanFilter:
    """Optional DAT-based exclusions applied during arcade ROM directory scans."""

    exclude_bios_device: bool = False
    exclude_clones: bool = False
    exclude_preliminary: bool = False

    def is_active(self) -> bool:
        return self.exclude_bios_device or self.exclude_clones or self.exclude_preliminary

    def should_exclude(self, entry: ArcadeDatEntry | None) -> bool:
        if entry is None:
            return False
        if self.exclude_bios_device and entry.is_bios_or_device:
            return True
        if self.exclude_clones and entry.is_clone:
            return True
        if self.exclude_preliminary and entry.is_preliminary:
            return True
        return False


_ARCADE_DAT_CACHE_LOCK = threading.Lock()
_ARCADE_DAT_CACHE: dict[tuple[str, int, int], tuple[dict[str, ArcadeDatEntry], dict[str, str]]] = {}
_CMP_TOKEN_RE = re.compile(r'"((?:\\.|[^"\\])*)"|[()]|[^\s()"]+')
_XML_DAT_FALLBACK_RE = re.compile(
    r'<(?:game|machine)\b[^>]*\bname="([^"]+)"[^>]*>.*?<description\b[^>]*>(.*?)</description>',
    re.DOTALL | re.IGNORECASE,
)


def _parse_dat_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    val = raw.strip().lower()
    if val in ("yes", "true", "1"):
        return True
    if val in ("no", "false", "0"):
        return False
    return default


def _parse_xml_arcade_dat_entries(dat_path: Path) -> dict[str, ArcadeDatEntry]:
    out: dict[str, ArcadeDatEntry] = {}
    try:
        for _ev, elem in ET.iterparse(dat_path, events=("end",)):
            tag = elem.tag.rsplit("}", 1)[-1].lower()
            if tag in ("game", "machine"):
                short = (elem.attrib.get("name") or "").strip()
                desc = ""
                driver_status = ""
                chds: list[str] = []
                for child in elem:
                    ctag = child.tag.rsplit("}", 1)[-1].lower()
                    if ctag == "description" and not desc and child.text:
                        desc = html.unescape(child.text).strip()
                    elif ctag == "driver" and not driver_status:
                        driver_status = (child.attrib.get("status") or "").strip().lower()
                    elif ctag == "disk":
                        dname = (child.attrib.get("name") or "").strip()
                        if dname and (child.attrib.get("status") or "").strip().lower() != "nodump":
                            chds.append(dname)
                if short and desc:
                    out[short.casefold()] = ArcadeDatEntry(
                        name=short,
                        description=desc,
                        cloneof=(elem.attrib.get("cloneof") or "").strip(),
                        romof=(elem.attrib.get("romof") or "").strip(),
                        is_bios=_parse_dat_bool(elem.attrib.get("isbios"), False),
                        is_device=_parse_dat_bool(elem.attrib.get("isdevice"), False),
                        runnable=_parse_dat_bool(elem.attrib.get("runnable"), True),
                        driver_status=driver_status,
                        chd_names=tuple(dict.fromkeys(chds)),
                    )
                elem.clear()
        return out
    except ET.ParseError:
        text = dat_path.read_text(encoding="utf-8-sig", errors="replace")
        fallback: dict[str, ArcadeDatEntry] = {}
        for m in _XML_DAT_FALLBACK_RE.finditer(text):
            short = html.unescape(m.group(1)).strip()
            desc = html.unescape(m.group(2)).strip()
            if short and desc:
                fallback[short.casefold()] = ArcadeDatEntry(name=short, description=desc)
        if fallback:
            return fallback
        raise


def _parse_clrmamepro_arcade_dat_entries(text: str) -> dict[str, ArcadeDatEntry]:
    out: dict[str, ArcadeDatEntry] = {}
    depth = 0
    in_entry = False
    prev_top = ""
    pending_key = ""
    fields: dict[str, str] = {}
    _CMP_KEYS = frozenset({"name", "description", "cloneof", "romof", "isbios", "isdevice", "runnable"})

    for m in _CMP_TOKEN_RE.finditer(text):
        quoted = m.group(1)
        tok = quoted if quoted is not None else m.group(0)
        if quoted is not None:
            tok = tok.replace('\\"', '"')
            if in_entry and depth == 1:
                if pending_key in _CMP_KEYS:
                    fields[pending_key] = tok.strip()
                pending_key = ""
            elif depth == 0:
                prev_top = ""
            continue

        if tok == "(":
            if depth == 0:
                if prev_top in ("game", "machine"):
                    in_entry = True
                    fields = {}
                    pending_key = ""
                prev_top = ""
            elif depth == 1:
                pending_key = ""
            depth += 1
            continue

        if tok == ")":
            if depth > 0:
                depth -= 1
                if depth == 0:
                    cur_name = fields.get("name", "")
                    cur_desc = fields.get("description", "")
                    if in_entry and cur_name and cur_desc:
                        out[cur_name.casefold()] = ArcadeDatEntry(
                            name=cur_name,
                            description=cur_desc,
                            cloneof=fields.get("cloneof", ""),
                            romof=fields.get("romof", ""),
                            is_bios=_parse_dat_bool(fields.get("isbios"), False),
                            is_device=_parse_dat_bool(fields.get("isdevice"), False),
                            runnable=_parse_dat_bool(fields.get("runnable"), True),
                        )
                    in_entry = False
                    pending_key = ""
                elif depth == 1:
                    pending_key = ""
            continue

        if depth == 0:
            prev_top = tok.lower()
        elif in_entry and depth == 1:
            if pending_key in _CMP_KEYS:
                fields[pending_key] = tok.strip()
                pending_key = ""
            else:
                low = tok.lower()
                pending_key = low if low in _CMP_KEYS else ""

    return out


def _load_arcade_dat_cached(
    dat_path: Path,
) -> tuple[dict[str, ArcadeDatEntry], dict[str, str]]:
    p = Path(dat_path)
    if not p.is_file():
        raise FileNotFoundError(f"DAT file not found: {p}")
    try:
        resolved = str(p.resolve()).casefold()
    except OSError:
        resolved = str(p).casefold()
    st = p.stat()
    cache_key = (resolved, st.st_size, st.st_mtime_ns)
    with _ARCADE_DAT_CACHE_LOCK:
        cached = _ARCADE_DAT_CACHE.get(cache_key)
        if cached is not None:
            return cached

    with open(p, "rb") as fh:
        head = fh.read(512).lstrip(b"\xef\xbb\xbf\r\n\t ")
    if head.startswith(b"<"):
        parsed = _parse_xml_arcade_dat_entries(p)
    else:
        parsed = _parse_clrmamepro_arcade_dat_entries(
            p.read_text(encoding="utf-8-sig", errors="replace")
        )
    if not parsed:
        raise ValueError(f"No game entries found in DAT file: {p.name}")

    labels = {k: v.description for k, v in parsed.items()}
    pair = (parsed, labels)
    with _ARCADE_DAT_CACHE_LOCK:
        _ARCADE_DAT_CACHE[cache_key] = pair
    return pair


def parse_arcade_dat_entries(dat_path: Path) -> dict[str, ArcadeDatEntry]:
    """Parse an XML or ClrMamePro Arcade DAT file into {short_rom_name_cf: ArcadeDatEntry}."""
    return _load_arcade_dat_cached(dat_path)[0]


def parse_arcade_dat(dat_path: Path) -> dict[str, str]:
    """Parse an XML or ClrMamePro Arcade DAT file into {short_rom_name_cf: description}."""
    return _load_arcade_dat_cached(dat_path)[1]


def _lookup_arcade_dat_entry(
    arcade_dat_entries: dict[str, ArcadeDatEntry] | None,
    *candidate_stems: str,
) -> ArcadeDatEntry | None:
    if not arcade_dat_entries:
        return None
    for stem in candidate_stems:
        cleaned = stem.strip()
        if not cleaned:
            continue
        hit = arcade_dat_entries.get(cleaned.casefold())
        if hit is not None:
            return hit
    return None


def _lookup_arcade_dat_label(
    arcade_dat_map: dict[str, str] | None,
    *candidate_stems: str,
) -> str:
    if not arcade_dat_map:
        return ""
    for stem in candidate_stems:
        cleaned = stem.strip()
        if not cleaned:
            continue
        hit = arcade_dat_map.get(cleaned.casefold())
        if hit:
            return hit
    return ""


def discover_folder_extensions(
    rom_dir: Path,
    recursive: bool = True,
) -> list[tuple[str, int]]:
    """Count lowercase file extensions in rom_dir, prioritizing known ROM extensions first."""
    root = Path(rom_dir)
    if not root.is_dir():
        return []
    counts: Counter[str] = Counter()
    if recursive:
        for _walk_root, _dirs, files in os.walk(root):
            for fname in files:
                ext = posixpath.splitext(fname)[1].lower()
                if ext:
                    counts[ext] += 1
    else:
        try:
            with os.scandir(root) as it:
                for entry in it:
                    if not entry.is_file():
                        continue
                    ext = posixpath.splitext(entry.name)[1].lower()
                    if ext:
                        counts[ext] += 1
        except OSError:
            return []
    return sorted(
        counts.items(),
        key=lambda item: (item[0] not in DEFAULT_ROM_EXTENSIONS, -item[1], item[0]),
    )


def parse_extension_list(raw: str) -> set[str]:
    """Parse user-entered extensions (e.g. '*.zip, chd .SFC') into normalized lowercase '.ext' set."""
    out: set[str] = set()
    for token in re.split(r"[\s,;]+", raw or ""):
        cleaned = token.strip().lstrip("*")
        if not cleaned:
            continue
        if not cleaned.startswith("."):
            cleaned = f".{cleaned}"
        out.add(cleaned.lower())
    return out


def extract_exclude_key(rom_path: str) -> str:
    """Extract canonical filename key (or 'archive.zip#member') from a playlist ROM path."""
    outer, inner = split_archive_rom_path(rom_path)
    outer_name = posixpath.basename(outer.replace("\\", "/")).strip()
    if inner:
        inner_name = posixpath.basename(inner.replace("\\", "/")).strip()
        if outer_name and inner_name:
            return f"{outer_name}#{inner_name}"
    return outer_name


def _is_path_excluded_cf(rom_path: str, excl_cf: Collection[str]) -> bool:
    if not excl_cf:
        return False
    full_norm = rom_path.strip().replace("\\", "/").casefold()
    outer, inner = split_archive_rom_path(rom_path)
    outer_name = posixpath.basename(outer.replace("\\", "/")).strip().casefold()
    if (outer_name and outer_name in excl_cf) or (full_norm and full_norm in excl_cf):
        return True
    if inner:
        inner_norm = inner.replace("\\", "/").lstrip("/").casefold()
        inner_name = posixpath.basename(inner_norm)
        if (
            (outer_name and inner_norm and f"{outer_name}#{inner_norm}" in excl_cf)
            or (outer_name and inner_name and f"{outer_name}#{inner_name}" in excl_cf)
            or (inner_name and inner_name in excl_cf)
        ):
            return True
    return False


def is_path_excluded(rom_path: str, excluded_entries: Collection[str]) -> bool:
    """Return True if rom_path matches any entry in excluded_entries (case-insensitive)."""
    excl_cf = {str(e).strip().casefold() for e in excluded_entries if e and str(e).strip()}
    return _is_path_excluded_cf(rom_path, excl_cf)


def scan_rom_directory(
    rom_dir: Path,
    extensions: set[str] | None = None,
    recursive: bool = True,
    path_prefix_override: str = "",
    core_path: str = "DETECT",
    core_name: str = "DETECT",
    db_name: str = "",
    *,
    scan_inside_archives: bool = False,
    arcade_dat_map: dict[str, str] | None = None,
    arcade_dat_entries: dict[str, ArcadeDatEntry] | None = None,
    arcade_filter: ArcadeScanFilter | None = None,
    excluded_names: Collection[str] | None = None,
) -> list[PlaylistItemRecord]:
    """Scan rom_dir for ROM files, skipping .bin/.img/.iso tracks referenced by a .cue."""
    root = Path(rom_dir)
    if not root.is_dir():
        return []

    allowed_exts = (
        {e.lower() if e.startswith(".") else f".{e.lower()}" for e in extensions}
        if extensions is not None
        else set(DEFAULT_ROM_EXTENSIONS)
    )
    if extensions is None:
        inner_exts = frozenset((allowed_exts - {".zip", ".7z", ".bin", ".img"}) | ARCHIVE_INNER_ROM_EXTENSIONS)
    else:
        non_archive = allowed_exts - {".zip", ".7z"}
        inner_exts = frozenset(non_archive) if non_archive else ARCHIVE_INNER_ROM_EXTENSIONS
    excluded_cf = frozenset(e.strip().casefold() for e in (excluded_names or ()) if e and e.strip())

    folder_files: list[tuple[Path, list[Path]]] = []
    if recursive:
        for walk_root, _dirs, files in os.walk(root):
            wp = Path(walk_root)
            folder_files.append((wp, [wp / f for f in files]))
    else:
        with os.scandir(root) as it:
            entries = [Path(e.path) for e in it if e.is_file()]
        folder_files.append((root, entries))

    prefix_norm = path_prefix_override.strip().replace("\\", "/").rstrip("/")
    records: list[PlaylistItemRecord] = []

    for wp, files in folder_files:
        cue_referenced_cf: set[str] = set()
        for f in files:
            if f.suffix.lower() == ".cue":
                try:
                    cue_text = f.read_text(encoding="utf-8-sig", errors="replace")
                    for m in _CUE_FILE_RE.finditer(cue_text):
                        cue_referenced_cf.add(posixpath.basename(m.group(1).replace("\\", "/")).casefold())
                except OSError:
                    continue

        for f in sorted(files, key=lambda p: p.name.casefold()):
            ext = f.suffix.lower()
            if ext not in allowed_exts:
                continue
            if ext in (".bin", ".img", ".iso") and f.name.casefold() in cue_referenced_cf:
                continue
            if excluded_cf and _is_path_excluded_cf(str(f), excluded_cf):
                continue

            if prefix_norm:
                rel = f.relative_to(root).as_posix()
                item_path = f"{prefix_norm}/{rel}"
            else:
                item_path = str(f)

            if scan_inside_archives and ext in (".zip", ".7z"):
                inner_roms = _inspect_archive_roms(f, inner_exts)
                if inner_roms:
                    for member, crc_val in inner_roms:
                        if excluded_cf and _is_path_excluded_cf(f"{item_path}#{member}", excluded_cf):
                            continue
                        member_stem = posixpath.splitext(posixpath.basename(member))[0] or f.stem
                        dat_entry = _lookup_arcade_dat_entry(arcade_dat_entries, f.stem, member_stem)
                        if arcade_filter is not None and arcade_filter.should_exclude(dat_entry):
                            continue
                        dat_label = (
                            dat_entry.description
                            if dat_entry is not None
                            else _lookup_arcade_dat_label(arcade_dat_map, f.stem, member_stem)
                        )
                        records.append(
                            PlaylistItemRecord(
                                path=f"{item_path}#{member}",
                                label=dat_label or member_stem,
                                core_path=core_path or "DETECT",
                                core_name=core_name or "DETECT",
                                crc32=crc_val,
                                db_name=db_name,
                            )
                        )
                    continue

            dat_entry = _lookup_arcade_dat_entry(arcade_dat_entries, f.stem)
            if arcade_filter is not None and arcade_filter.should_exclude(dat_entry):
                continue
            dat_label = (
                dat_entry.description
                if dat_entry is not None
                else _lookup_arcade_dat_label(arcade_dat_map, f.stem)
            )
            records.append(
                PlaylistItemRecord(
                    path=item_path,
                    label=dat_label or f.stem,
                    core_path=core_path or "DETECT",
                    core_name=core_name or "DETECT",
                    crc32="",
                    db_name=db_name,
                )
            )
    return records


def _norm_playlist_key(path: str) -> str:
    return path.strip().replace("\\", "/").casefold()


def _resolve_existing_local_rom_file(
    rom_path: str,
    retroarch_dir: Path,
    *,
    scanned_dir: Path | None = None,
    prefix_override: str = "",
) -> bool:
    """Return True if rom_path (and its inner archive member when .zip) exists locally."""
    raw = rom_path.strip()
    if not raw:
        return False
    outer, inner = split_archive_rom_path(raw)
    if not outer:
        return False

    ra_dir = Path(retroarch_dir)
    posix_outer = outer.replace("\\", "/")
    candidates: list[Path] = []

    pref = prefix_override.strip().replace("\\", "/").rstrip("/")
    if pref and scanned_dir is not None and posix_outer.casefold().startswith(pref.casefold() + "/"):
        rel = posix_outer[len(pref) + 1 :].lstrip("/")
        if rel:
            candidates.append(Path(scanned_dir) / Path(rel))

    p = Path(outer)
    if _WINDOWS_DRIVE_RE.match(outer) or (p.is_absolute() and not posix_outer.startswith("/")):
        candidates.append(p)

    stripped_prefix = False
    for console_pref in _CONSOLE_MOUNT_PREFIXES:
        if posix_outer.casefold().startswith(console_pref):
            rel = posix_outer[len(console_pref) :].lstrip("/")
            if rel:
                candidates.append(ra_dir.parent / Path(rel))
                if ra_dir.anchor:
                    candidates.append(Path(ra_dir.anchor) / Path(rel))
            stripped_prefix = True
            break

    if not stripped_prefix and posix_outer.casefold().startswith("/retroarch/"):
        rel = posix_outer[len("/retroarch/") :].lstrip("/")
        if rel:
            candidates.append(ra_dir / Path(rel))
        stripped_prefix = True

    if not stripped_prefix and posix_outer.startswith("/"):
        rel = posix_outer.lstrip("/")
        if rel:
            candidates.append(ra_dir.parent / Path(rel))
            if ra_dir.anchor:
                candidates.append(Path(ra_dir.anchor) / Path(rel))
            candidates.append(ra_dir / Path(rel))
    elif not stripped_prefix and not p.is_absolute():
        candidates.append(ra_dir / Path(posix_outer))
        candidates.append(ra_dir.parent / Path(posix_outer))

    found_file: Path | None = None
    for cand in candidates:
        try:
            if cand.is_file():
                found_file = cand
                break
        except OSError:
            continue
    if found_file is None:
        return False

    if inner and found_file.suffix.lower() == ".zip":
        inner_cf = inner.replace("\\", "/").lstrip("/").casefold()
        try:
            with zipfile.ZipFile(found_file, "r") as zf:
                return any(
                    not info.is_dir()
                    and info.filename.replace("\\", "/").lstrip("/").casefold() == inner_cf
                    for info in zf.infolist()
                )
        except (OSError, zipfile.BadZipFile):
            return False

    return True


def _apply_record_updates(
    existing: PlaylistItemRecord,
    rec: PlaylistItemRecord,
    *,
    update_label: bool = False,
) -> bool:
    """Update existing PlaylistItemRecord metadata/path from scanned record, returning True if changed."""
    changed = False
    if rec.path and existing.path != rec.path:
        existing.path = rec.path
        changed = True
    if update_label and rec.label.strip() and existing.label != rec.label.strip():
        existing.label = rec.label.strip()
        changed = True
    elif not existing.label.strip() and rec.label.strip():
        existing.label = rec.label.strip()
        changed = True
    if rec.crc32 and existing.crc32 != rec.crc32:
        existing.crc32 = rec.crc32
        changed = True
    if (
        (not existing.core_path.strip() or existing.core_path.strip().upper() == "DETECT")
        and rec.core_path.strip()
        and rec.core_path.strip().upper() != "DETECT"
    ):
        existing.core_path = rec.core_path
        existing.core_name = rec.core_name
        changed = True
    if not existing.db_name.strip() and rec.db_name.strip():
        existing.db_name = rec.db_name
        changed = True
    return changed


def merge_scanned_playlist_items(
    doc: PlaylistDocument,
    scanned: Sequence[PlaylistItemRecord],
    *,
    retroarch_dir: Path | None = None,
    scanned_dir: Path | None = None,
    prefix_override: str = "",
    update_existing: bool = False,
    remove_missing: bool = False,
    arcade_dat_map: dict[str, str] | None = None,
) -> ScanMergeResult:
    """Merge scanned ROM records into doc, optionally updating existing entries and pruning missing ones."""
    initial_count = len(doc.items)
    exact_map: dict[str, int] = {}
    bare_outer_indices: dict[str, list[int]] = {}
    inner_outer_set: set[str] = set()

    for idx, it in enumerate(doc.items):
        fk = _norm_playlist_key(it.path)
        exact_map.setdefault(fk, idx)
        outer_p, inner_p = split_archive_rom_path(it.path)
        ok = _norm_playlist_key(outer_p)
        if inner_p:
            inner_outer_set.add(ok)
        else:
            bare_outer_indices.setdefault(ok, []).append(idx)

    scanned_full_keys: set[str] = set()
    scanned_outer_keys: set[str] = set()
    upgraded_outers: set[str] = set()
    indices_to_drop: set[int] = set()
    added = 0
    updated = 0

    def _has_dat_match(outer_str: str, inner_str: str) -> bool:
        if not arcade_dat_map:
            return False
        o_stem = posixpath.splitext(posixpath.basename(outer_str.replace("\\", "/")))[0]
        i_stem = posixpath.splitext(posixpath.basename(inner_str.replace("\\", "/")))[0] if inner_str else ""
        return bool(_lookup_arcade_dat_label(arcade_dat_map, o_stem, i_stem))

    for rec in scanned:
        fk = _norm_playlist_key(rec.path)
        outer_rec, inner_rec = split_archive_rom_path(rec.path)
        ok = _norm_playlist_key(outer_rec)
        scanned_full_keys.add(fk)
        scanned_outer_keys.add(ok)

        if fk in exact_map:
            if update_existing:
                if _apply_record_updates(
                    doc.items[exact_map[fk]],
                    rec,
                    update_label=_has_dat_match(outer_rec, inner_rec),
                ):
                    updated += 1
                if inner_rec:
                    upgraded_outers.add(ok)
            continue

        bare_list = bare_outer_indices.get(ok)
        if inner_rec and bare_list:
            if update_existing:
                b_idx = bare_list.pop(0)
                if _apply_record_updates(
                    doc.items[b_idx],
                    rec,
                    update_label=_has_dat_match(outer_rec, inner_rec),
                ):
                    updated += 1
                exact_map[fk] = b_idx
                inner_outer_set.add(ok)
                upgraded_outers.add(ok)
            continue

        if (not inner_rec and ok in inner_outer_set) or (inner_rec and ok in bare_outer_indices and not update_existing):
            continue

        new_idx = len(doc.items)
        doc.items.append(rec)
        exact_map[fk] = new_idx
        if inner_rec:
            inner_outer_set.add(ok)
        else:
            bare_outer_indices.setdefault(ok, []).append(new_idx)
        added += 1

    if update_existing and upgraded_outers:
        for ok in upgraded_outers:
            for b_idx in bare_outer_indices.get(ok, ()):
                indices_to_drop.add(b_idx)

    if remove_missing:
        for idx in range(initial_count):
            if idx in indices_to_drop:
                continue
            it = doc.items[idx]
            fk = _norm_playlist_key(it.path)
            outer_it, inner_it = split_archive_rom_path(it.path)
            ok = _norm_playlist_key(outer_it)
            if fk in scanned_full_keys:
                continue
            if not inner_it and ok in scanned_outer_keys and not update_existing:
                continue
            if retroarch_dir is not None and _resolve_existing_local_rom_file(
                it.path,
                retroarch_dir,
                scanned_dir=scanned_dir,
                prefix_override=prefix_override,
            ):
                continue
            indices_to_drop.add(idx)

    if indices_to_drop:
        doc.items = [it for idx, it in enumerate(doc.items) if idx not in indices_to_drop]

    return ScanMergeResult(added=added, updated=updated, removed=len(indices_to_drop))


def infer_playlist_rom_prefix(
    local_dir: Path,
    retroarch_dir: Path,
    *,
    profile_platform: str = "",
    profile_roms_prefix: str = "",
    existing_items: Sequence[PlaylistItemRecord] = (),
) -> str:
    """Map a local ROM folder to a console-relative playlist prefix based on profile or items."""
    plat_cf = profile_platform.strip().casefold()
    if plat_cf == "pc":
        return ""

    raw_prof = profile_roms_prefix.strip().replace("\\", "/").rstrip("/")
    console_prefix = ""
    if (
        raw_prof
        and not _WINDOWS_DRIVE_RE.match(raw_prof)
        and (
            raw_prof.startswith("/")
            or raw_prof.lower().startswith(("sdmc:", "ux0:", "uma0:", "sd:", "mass:", "ms0:", "ef0:"))
        )
    ):
        console_prefix = raw_prof
    elif plat_cf in _PLATFORM_DEFAULT_ROM_PREFIX:
        console_prefix = _PLATFORM_DEFAULT_ROM_PREFIX[plat_cf]
    else:
        for it in existing_items:
            p = it.path.strip().replace("\\", "/")
            p_cf = p.casefold()
            for cand in (
                "/media/roms",
                "ux0:/roms",
                "sdmc:/roms",
                "sd:/roms",
                "/dev_hdd0/ROMS",
                "mass:/roms",
                "ms0:/roms",
                "/roms",
                "/media",
            ):
                if p_cf.startswith(cand.casefold() + "/") or p_cf == cand.casefold():
                    console_prefix = cand
                    break
            if console_prefix:
                break

    if not console_prefix:
        return ""

    if console_prefix.casefold() in ("/media", "/storage"):
        mount_root, tail_folder = console_prefix, ""
    else:
        mount_root, _, tail_folder = console_prefix.rpartition("/")

    try:
        local_resolved = Path(local_dir).resolve()
        ra_resolved = Path(retroarch_dir).resolve()
    except OSError:
        return console_prefix

    rel_parts: tuple[str, ...] | None = None
    for base in (
        ra_resolved.parent,
        Path(ra_resolved.anchor) if ra_resolved.anchor else None,
    ):
        if base is None:
            continue
        if (
            local_resolved.anchor
            and base.anchor
            and local_resolved.anchor.casefold() != base.anchor.casefold()
        ):
            continue
        try:
            rel_parts = local_resolved.relative_to(base).parts
            break
        except ValueError:
            continue

    if rel_parts is not None:
        if not rel_parts:
            return mount_root or console_prefix
        if tail_folder and rel_parts[0].casefold() == tail_folder.casefold():
            rest = rel_parts[1:]
            return f"{console_prefix}/{'/'.join(rest)}" if rest else console_prefix
        joined = "/".join(rel_parts)
        return f"{mount_root}/{joined}" if mount_root else f"/{joined}"

    if tail_folder and local_resolved.name.casefold() == tail_folder.casefold():
        return console_prefix
    return f"{console_prefix}/{local_resolved.name}" if local_resolved.name else console_prefix


def map_local_rom_to_playlist_path(
    local_file: Path,
    retroarch_dir: Path,
    *,
    profile_platform: str = "",
    profile_roms_prefix: str = "",
    existing_items: Sequence[PlaylistItemRecord] = (),
) -> str:
    """Map a local ROM file path to a console-relative playlist entry path if applicable."""
    p = Path(local_file)
    prefix = infer_playlist_rom_prefix(
        p.parent,
        retroarch_dir,
        profile_platform=profile_platform,
        profile_roms_prefix=profile_roms_prefix,
        existing_items=existing_items,
    )
    if prefix:
        return f"{prefix.rstrip('/')}/{p.name}"
    return str(p)


def _resolve_local_rom_parent_dir(rom_path: str, retroarch_dir: Path) -> Path | None:
    """Resolve an existing local parent directory for a playlist ROM entry."""
    raw = rom_path.strip()
    if not raw:
        return None
    outer, _inner = split_archive_rom_path(raw)
    if not outer:
        return None

    ra_dir = Path(retroarch_dir)
    candidates: list[Path] = []
    posix_raw = outer.replace("\\", "/")

    p = Path(outer)
    if _WINDOWS_DRIVE_RE.match(outer) or (p.is_absolute() and not posix_raw.startswith("/")):
        candidates.append(p.parent)

    stripped_prefix = False
    for pref in _CONSOLE_MOUNT_PREFIXES:
        if posix_raw.casefold().startswith(pref):
            rel = posix_raw[len(pref) :].lstrip("/")
            if rel:
                candidates.append((ra_dir.parent / Path(rel)).parent)
                if ra_dir.anchor:
                    candidates.append((Path(ra_dir.anchor) / Path(rel)).parent)
            stripped_prefix = True
            break

    if not stripped_prefix and posix_raw.casefold().startswith("/retroarch/"):
        rel = posix_raw[len("/retroarch/") :].lstrip("/")
        if rel:
            candidates.append((ra_dir / Path(rel)).parent)
        stripped_prefix = True

    if not stripped_prefix and posix_raw.startswith("/"):
        rel = posix_raw.lstrip("/")
        if rel:
            candidates.append((ra_dir.parent / Path(rel)).parent)
            if ra_dir.anchor:
                candidates.append((Path(ra_dir.anchor) / Path(rel)).parent)
            candidates.append((ra_dir / Path(rel)).parent)
    elif not stripped_prefix and not p.is_absolute():
        candidates.append((ra_dir / Path(posix_raw)).parent)
        candidates.append((ra_dir.parent / Path(posix_raw)).parent)

    for cand in candidates:
        try:
            if cand.is_dir() and (not cand.anchor or cand != Path(cand.anchor)):
                return cand
        except OSError:
            continue
    return None


def infer_local_rom_browse_dir(
    doc: PlaylistDocument | None,
    retroarch_dir: Path,
) -> Path | None:
    """Infer the best starting local folder for browsing/scanning ROMs from existing playlist items."""
    if doc is None or not doc.items:
        return None
    resolved_dirs: list[Path] = []
    for item in doc.items[:60]:
        parent_dir = _resolve_local_rom_parent_dir(item.path, retroarch_dir)
        if parent_dir is not None:
            resolved_dirs.append(parent_dir)
    if not resolved_dirs:
        return None

    counts = Counter(resolved_dirs)
    top_dir, top_count = counts.most_common(1)[0]
    if len(counts) == 1 or top_count * 2 > len(resolved_dirs):
        return top_dir

    anchor_groups: dict[str, list[Path]] = {}
    for d in resolved_dirs:
        anchor_groups.setdefault(d.anchor.casefold(), []).append(d)
    dom_dirs = max(anchor_groups.values(), key=len)
    try:
        common = Path(os.path.commonpath([str(d) for d in dom_dirs]))
        if common.is_dir() and (not common.anchor or common != Path(common.anchor)):
            return common
    except (ValueError, OSError):
        pass
    return top_dir


def _is_missing_local_rom(rom_path: str, retroarch_dir: Path) -> bool:
    """Check existence only for locally checkable paths; skip console-specific mount URIs."""
    raw = rom_path.strip()
    if not raw:
        return True
    outer, _inner = split_archive_rom_path(raw)
    posix_outer = outer.replace("\\", "/")

    if _CONSOLE_ONLY_PREFIX_RE.match(posix_outer):
        # On POSIX host /media might actually exist locally only if mounted; check host drive/mount.
        return False

    if posix_outer.startswith(":/") or posix_outer.startswith(":\\"):
        candidate = Path(retroarch_dir) / Path(posix_outer[2:].lstrip("/"))
        return not candidate.exists()

    if _WINDOWS_DRIVE_RE.match(outer):
        if os.name != "nt":
            return False
        return not Path(outer).exists()

    p = Path(outer)
    if p.is_absolute():
        return not p.exists()
    return not (Path(retroarch_dir) / p).exists()


def analyze_playlist_health(
    doc: PlaylistDocument,
    retroarch_dir: Path,
    *,
    rdb_index: RdbIndex | None = None,
    repo_overrides: dict[str, str] | None = None,
) -> PlaylistHealthReport:
    """Detect duplicates, broken core paths, missing ROM files, and labels missing from RDB."""
    ra_dir = Path(retroarch_dir)
    installed_cores = {c.casefold() for c in list_installed_cores(ra_dir)}
    check_cores = bool(installed_cores) or (ra_dir / "cores").is_dir()
    mtp_rom_index = load_mtp_rom_index(ra_dir)

    seen_keys: dict[tuple[str, str], int] = {}
    dup_indices: set[int] = set()
    broken_core_indices: set[int] = set()
    missing_rom_indices: set[int] = set()
    broken_paths: set[str] = set()

    default_broken = False
    dcp = doc.default_core_path.strip()
    if check_cores and dcp and dcp.upper() != "DETECT":
        base = posixpath.basename(dcp.replace("\\", "/")).casefold()
        if base and base not in installed_cores:
            default_broken = True
            broken_paths.add(dcp)

    for idx, item in enumerate(doc.items):
        key = (
            item.path.strip().replace("\\", "/").casefold(),
            item.label.strip().casefold(),
        )
        if key in seen_keys:
            dup_indices.add(idx)
        else:
            seen_keys[key] = idx

        cp = item.core_path.strip()
        if check_cores and cp and cp.upper() != "DETECT":
            base = posixpath.basename(cp.replace("\\", "/")).casefold()
            if base and base not in installed_cores:
                broken_core_indices.add(idx)
                broken_paths.add(cp)

        if mtp_rom_index is not None:
            if not mtp_rom_exists(mtp_rom_index, item.path):
                missing_rom_indices.add(idx)
        elif _is_missing_local_rom(item.path, ra_dir):
            missing_rom_indices.add(idx)

    resolved_rdb = rdb_index
    if resolved_rdb is None:
        resolved_rdb = load_rdb_for_playlist(ra_dir, doc, repo_overrides=repo_overrides)

    rdb_path: Path | None = None
    not_in_rdb: set[int] = set()
    if resolved_rdb is not None:
        rdb_path = resolved_rdb.file_path
        not_in_rdb = {
            idx for idx, it in enumerate(doc.items) if it.label not in resolved_rdb.names_set
        }

    return PlaylistHealthReport(
        total_items=len(doc.items),
        duplicate_indices=dup_indices,
        broken_core_indices=broken_core_indices,
        missing_rom_indices=missing_rom_indices,
        default_core_broken=default_broken,
        broken_core_paths=sorted(broken_paths, key=str.casefold),
        rdb_path=rdb_path,
        not_in_rdb_indices=not_in_rdb,
    )


_INFO_SUFFIX_RE = re.compile(
    r"_(?:libnx|vita|android|switch|wiiu|psl1ght|ps3|ps2|psp1|psp|ctr)$",
    re.IGNORECASE,
)


def _read_core_info_names(retroarch_dir: Path, core_stem: str) -> tuple[str, str]:
    """Return (display_name, corename) from info/<core_stem>.info."""
    if not core_stem:
        return "", ""
    stems = [core_stem]
    stripped = _INFO_SUFFIX_RE.sub("", core_stem)
    if stripped and stripped != core_stem:
        stems.append(stripped)

    info_dir = resolve_core_info_dir(Path(retroarch_dir))
    if info_dir is None:
        return "", ""
    for stem in stems:
        info_path = info_dir / f"{stem}.info"
        if not info_path.is_file():
            continue
        disp = ""
        cname = ""
        try:
            for line in info_path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                s = line.strip()
                if s.startswith("display_name") and "=" in s:
                    disp = s.split("=", 1)[1].strip().strip('"').strip("'")
                elif s.startswith("corename") and "=" in s:
                    cname = s.split("=", 1)[1].strip().strip('"').strip("'")
        except OSError:
            pass
        if disp or cname:
            return disp, cname
    return "", ""


def _extract_core_dir_prefix(core_path: str) -> str:
    raw = (core_path or "").strip()
    if not raw or raw.upper() == "DETECT":
        return ""
    for sep in ("/", "\\"):
        if sep in raw:
            idx = max(raw.rfind("/"), raw.rfind("\\"))
            return raw[: idx + 1]
    return ""


def detect_cores_path_prefix(
    retroarch_dir: Path,
    doc: PlaylistDocument | None = None,
    playlists: list[Any] | None = None,
) -> str:
    """Detect the playlist core_path directory prefix (Retroboot/PC/Vita/Switch)."""
    if doc is not None:
        p = _extract_core_dir_prefix(doc.default_core_path)
        if p:
            return p
        for item in doc.items[:30]:
            p = _extract_core_dir_prefix(item.core_path)
            if p:
                return p

    if playlists:
        for pl in playlists:
            for g in getattr(pl, "games", [])[:10]:
                p = _extract_core_dir_prefix(getattr(g, "core_path", ""))
                if p:
                    return p

    ra_dir = Path(retroarch_dir)
    if (ra_dir / "retroboot").is_dir():
        return "/media/retroarch/cores/"
    if (
        ra_dir.parent.name.casefold() == "data"
        and (ra_dir.parent.parent / "app" / "RETROVITA").is_dir()
    ):
        return "app0:/"
    cores_dir = ra_dir / "cores"
    if (ra_dir.parent / "atmosphere").is_dir() or (
        cores_dir.is_dir() and any(cores_dir.glob("*_libnx.nro"))
    ):
        return "/retroarch/cores/"
    return str(cores_dir.resolve()) + os.sep


def discover_installed_cores(
    retroarch_dir: Path,
    path_prefix: str = "",
) -> list[InstalledCoreInfo]:
    """List installed core files paired with display names from RetroArch .info files."""
    ra_dir = Path(retroarch_dir)
    prefix = path_prefix if path_prefix else detect_cores_path_prefix(ra_dir)
    cores: list[InstalledCoreInfo] = []
    for filename in list_installed_cores(ra_dir):
        stem = posixpath.splitext(filename)[0]
        disp, cname = _read_core_info_names(ra_dir, stem)
        display_name = disp or cname or stem
        core_name = cname or disp or stem
        full_path = f"{prefix}{filename}" if prefix else filename
        cores.append(
            InstalledCoreInfo(
                filename=filename,
                stem=stem,
                display_name=display_name,
                core_name=core_name,
                core_path=full_path,
            )
        )
    cores.sort(key=lambda c: (c.display_name.casefold(), c.filename.casefold()))
    return cores


def format_core_entry_label(info: InstalledCoreInfo) -> str:
    """Format unified dropdown label containing display name and full core path."""
    return f"{info.display_name} — {info.core_path}"
