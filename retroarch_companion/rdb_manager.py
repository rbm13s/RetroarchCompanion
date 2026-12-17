"""RetroArch .rdb (MessagePack RARCHDB) parser, platform discovery, and playlist label matcher."""

from __future__ import annotations

import logging
import os
import posixpath
import re
import struct
import threading
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import DEFAULT_REPO_OVERRIDES
from .i18n import tr
from .libretro_client import RepoIndex
from .matcher import GameMatcher, extract_region, split_archive_rom_path
from .models import GameEntry
from .playlist_parser import sanitize_thumbnail_name

logger = logging.getLogger(__name__)

RDB_MAGIC = b"RARCHDB\x00"
_WANTED_KEYS = frozenset({b"name", b"rom_name", b"crc", b"serial"})
_SERIAL_EXTRACT_RE = re.compile(r"\b([A-Z]{4})[-_ ]?(\d{3,6})\b", re.IGNORECASE)
_CRC_HEX_RE = re.compile(r"^[0-9A-Fa-f]{1,8}$")
_VARIANT_TAGS = ("(beta", "(demo", "(proto", "(sample", "(promo", "(rev ", "(alt", "(unl")
_REGION_ORDER = {"USA": 1, "World": 2, "Europe": 3, "Japan": 4}

_RDB_CACHE_LOCK = threading.Lock()
_RDB_CACHE: dict[tuple[str, int, int], RdbIndex] = {}


@dataclass(frozen=True, slots=True)
class RdbEntry:
    """Normalized game metadata record extracted from a RetroArch .rdb file."""

    name: str
    rom_name: str = ""
    crc32: str = ""
    serial: str = ""


@dataclass(slots=True)
class RdbIndex:
    """In-memory index of titles, ROM filenames, CRCs, and serials from a .rdb database."""

    file_path: Path | None
    name: str
    entries: list[RdbEntry]
    names_set: frozenset[str]
    rom_name_map: dict[str, list[str]]
    rom_stem_map: dict[str, list[str]]
    crc_map: dict[str, list[str]]
    serial_map: dict[str, list[str]]


@dataclass(slots=True)
class RdbMatchProposal:
    """Suggested rename for a playlist entry missing from the target .rdb database."""

    doc_index: int
    current_label: str
    rom_path: str
    matched_name: str
    score: float
    reason: str
    auto_selected: bool
    candidates: list[tuple[str, float, str]]


def _normalize_crc(raw: Any) -> str:
    if raw is None or isinstance(raw, bool):
        return ""
    if isinstance(raw, (bytes, bytearray, memoryview)):
        raw_bytes = bytes(raw)
        if not raw_bytes:
            return ""
        return raw_bytes.hex().upper().zfill(8)
    if isinstance(raw, int):
        if raw < 0:
            return f"{raw & 0xFFFFFFFF:08X}"
        return f"{raw:08X}"
    text = str(raw).strip()
    if "|" in text:
        text = text.split("|", 1)[0].strip()
    if text.lower().startswith("0x"):
        text = text[2:]
    if _CRC_HEX_RE.match(text):
        return text.upper().zfill(8)
    return ""


def _normalize_serial(raw: Any) -> str:
    if not raw or isinstance(raw, bool):
        return ""
    text = str(raw).strip().upper()
    m = _SERIAL_EXTRACT_RE.search(text)
    if m:
        return f"{m.group(1).upper()}{m.group(2)}"
    return re.sub(r"[-_\s]+", "", text)


def _rank_title_key(name: str, preferred_region: str | None) -> tuple[int, int, int, str]:
    region = extract_region(name)
    if preferred_region and region == preferred_region:
        reg_rank = 0
    else:
        reg_rank = _REGION_ORDER.get(region or "", 5)
    lower = name.lower()
    is_var = 1 if any(tag in lower for tag in _VARIANT_TAGS) else 0
    return (reg_rank, is_var, len(name), name.casefold())


def _dedupe_rank_names(names: Sequence[str], preferred_region: str | None) -> list[str]:
    unique = list(dict.fromkeys(names))
    unique.sort(key=lambda n: _rank_title_key(n, preferred_region))
    return unique


def _read_u8(mv: memoryview, pos: int, end: int) -> tuple[int, int]:
    if pos + 1 > end:
        raise ValueError("Unexpected EOF in .rdb")
    return mv[pos], pos + 1


def _read_u16(mv: memoryview, pos: int, end: int) -> tuple[int, int]:
    if pos + 2 > end:
        raise ValueError("Unexpected EOF in .rdb")
    return struct.unpack_from(">H", mv, pos)[0], pos + 2


def _read_u32(mv: memoryview, pos: int, end: int) -> tuple[int, int]:
    if pos + 4 > end:
        raise ValueError("Unexpected EOF in .rdb")
    return struct.unpack_from(">I", mv, pos)[0], pos + 4


def _read_map_header(mv: memoryview, pos: int, end: int) -> tuple[int, int]:
    tag, pos = _read_u8(mv, pos, end)
    if 0x80 <= tag <= 0x8F:
        return tag & 0x0F, pos
    if tag == 0xDE:
        return _read_u16(mv, pos, end)
    if tag == 0xDF:
        return _read_u32(mv, pos, end)
    raise ValueError(f"Expected MessagePack map at offset {pos - 1}, got 0x{tag:02X}")


def _read_raw_key(mv: memoryview, pos: int, end: int) -> tuple[bytes | None, int]:
    tag, pos = _read_u8(mv, pos, end)
    if 0xA0 <= tag <= 0xBF:
        n = tag & 0x1F
        if pos + n > end:
            raise ValueError("Unexpected EOF reading fixstr key")
        return bytes(mv[pos : pos + n]), pos + n
    if tag in (0xD9, 0xC4):
        n, pos = _read_u8(mv, pos, end)
        if pos + n > end:
            raise ValueError("Unexpected EOF reading str8 key")
        return bytes(mv[pos : pos + n]), pos + n
    if tag in (0xDA, 0xC5):
        n, pos = _read_u16(mv, pos, end)
        if pos + n > end:
            raise ValueError("Unexpected EOF reading str16 key")
        return bytes(mv[pos : pos + n]), pos + n
    if tag in (0xDB, 0xC6):
        n, pos = _read_u32(mv, pos, end)
        if pos + n > end:
            raise ValueError("Unexpected EOF reading str32 key")
        return bytes(mv[pos : pos + n]), pos + n
    pos = _skip_msgpack_body(mv, tag, pos, end)
    return None, pos


def _skip_msgpack_body(mv: memoryview, tag: int, pos: int, end: int) -> int:
    if tag <= 0x7F or tag >= 0xE0 or tag in (0xC0, 0xC1, 0xC2, 0xC3):
        return pos
    if 0x80 <= tag <= 0x8F:
        count = tag & 0x0F
        for _ in range(count * 2):
            pos = _skip_msgpack(mv, pos, end)
        return pos
    if 0x90 <= tag <= 0x9F:
        count = tag & 0x0F
        for _ in range(count):
            pos = _skip_msgpack(mv, pos, end)
        return pos
    if 0xA0 <= tag <= 0xBF:
        n = tag & 0x1F
        if pos + n > end:
            raise ValueError("Unexpected EOF skipping fixstr")
        return pos + n
    if tag in (0xC4, 0xD9):
        n, pos = _read_u8(mv, pos, end)
        if pos + n > end:
            raise ValueError("Unexpected EOF skipping str8/bin8")
        return pos + n
    if tag in (0xC5, 0xDA):
        n, pos = _read_u16(mv, pos, end)
        if pos + n > end:
            raise ValueError("Unexpected EOF skipping str16/bin16")
        return pos + n
    if tag in (0xC6, 0xDB):
        n, pos = _read_u32(mv, pos, end)
        if pos + n > end:
            raise ValueError("Unexpected EOF skipping str32/bin32")
        return pos + n
    if tag == 0xC7:
        n, pos = _read_u8(mv, pos, end)
        if pos + 1 + n > end:
            raise ValueError("Unexpected EOF skipping ext8")
        return pos + 1 + n
    if tag == 0xC8:
        n, pos = _read_u16(mv, pos, end)
        if pos + 1 + n > end:
            raise ValueError("Unexpected EOF skipping ext16")
        return pos + 1 + n
    if tag == 0xC9:
        n, pos = _read_u32(mv, pos, end)
        if pos + 1 + n > end:
            raise ValueError("Unexpected EOF skipping ext32")
        return pos + 1 + n
    if tag in (0xCC, 0xD0):
        step = 1
    elif tag in (0xCD, 0xD1):
        step = 2
    elif tag in (0xCA, 0xCE, 0xD2):
        step = 4
    elif tag in (0xCB, 0xCF, 0xD3):
        step = 8
    elif tag == 0xD4:
        step = 2
    elif tag == 0xD5:
        step = 3
    elif tag == 0xD6:
        step = 5
    elif tag == 0xD7:
        step = 9
    elif tag == 0xD8:
        step = 17
    elif tag == 0xDC:
        n, pos = _read_u16(mv, pos, end)
        for _ in range(n):
            pos = _skip_msgpack(mv, pos, end)
        return pos
    elif tag == 0xDD:
        n, pos = _read_u32(mv, pos, end)
        for _ in range(n):
            pos = _skip_msgpack(mv, pos, end)
        return pos
    elif tag == 0xDE:
        n, pos = _read_u16(mv, pos, end)
        for _ in range(n * 2):
            pos = _skip_msgpack(mv, pos, end)
        return pos
    elif tag == 0xDF:
        n, pos = _read_u32(mv, pos, end)
        for _ in range(n * 2):
            pos = _skip_msgpack(mv, pos, end)
        return pos
    else:
        raise ValueError(f"Unsupported MessagePack tag 0x{tag:02X}")

    if pos + step > end:
        raise ValueError("Unexpected EOF skipping scalar")
    return pos + step


def _skip_msgpack(mv: memoryview, pos: int, end: int) -> int:
    tag, pos = _read_u8(mv, pos, end)
    return _skip_msgpack_body(mv, tag, pos, end)


def _decode_scalar(mv: memoryview, pos: int, end: int) -> tuple[Any, int]:
    tag, pos = _read_u8(mv, pos, end)
    if tag <= 0x7F:
        return tag, pos
    if tag >= 0xE0:
        return struct.unpack("b", bytes([tag]))[0], pos
    if tag == 0xC0:
        return None, pos
    if tag == 0xC2:
        return False, pos
    if tag == 0xC3:
        return True, pos
    if 0xA0 <= tag <= 0xBF:
        n = tag & 0x1F
        if pos + n > end:
            raise ValueError("Unexpected EOF decoding fixstr")
        return bytes(mv[pos : pos + n]).decode("utf-8", errors="replace"), pos + n
    if tag in (0xD9, 0xDA, 0xDB):
        if tag == 0xD9:
            n, pos = _read_u8(mv, pos, end)
        elif tag == 0xDA:
            n, pos = _read_u16(mv, pos, end)
        else:
            n, pos = _read_u32(mv, pos, end)
        if pos + n > end:
            raise ValueError("Unexpected EOF decoding str")
        return bytes(mv[pos : pos + n]).decode("utf-8", errors="replace"), pos + n
    if tag in (0xC4, 0xC5, 0xC6):
        if tag == 0xC4:
            n, pos = _read_u8(mv, pos, end)
        elif tag == 0xC5:
            n, pos = _read_u16(mv, pos, end)
        else:
            n, pos = _read_u32(mv, pos, end)
        if pos + n > end:
            raise ValueError("Unexpected EOF decoding bin")
        return bytes(mv[pos : pos + n]), pos + n
    scalar_formats = {
        0xCC: (">B", 1),
        0xCD: (">H", 2),
        0xCE: (">I", 4),
        0xCF: (">Q", 8),
        0xD0: (">b", 1),
        0xD1: (">h", 2),
        0xD2: (">i", 4),
        0xD3: (">q", 8),
    }
    if tag in scalar_formats:
        fmt, size = scalar_formats[tag]
        if pos + size > end:
            raise ValueError("Unexpected EOF decoding int")
        return struct.unpack_from(fmt, mv, pos)[0], pos + size
    pos = _skip_msgpack_body(mv, tag, pos, end)
    return None, pos


def parse_rdb_bytes(
    data: bytes,
    *,
    source_name: str = "",
    file_path: Path | None = None,
) -> RdbIndex:
    """Parse RetroArch RARCHDB binary bytes into a fast lookup RdbIndex."""
    if len(data) < 16 or data[:8] != RDB_MAGIC:
        raise ValueError("Invalid RetroArch .rdb header (expected RARCHDB)")
    metadata_offset = struct.unpack_from(">Q", data, 8)[0]
    body_end = metadata_offset if 16 <= metadata_offset <= len(data) else len(data)

    mv = memoryview(data)
    pos = 16
    entries: list[RdbEntry] = []
    names_list: list[str] = []
    rom_name_map: dict[str, list[str]] = defaultdict(list)
    rom_stem_map: dict[str, list[str]] = defaultdict(list)
    crc_map: dict[str, list[str]] = defaultdict(list)
    serial_map: dict[str, list[str]] = defaultdict(list)

    while pos < body_end:
        tag = mv[pos]
        if tag == 0xC0:
            break
        pair_count, pos = _read_map_header(mv, pos, body_end)
        name_val = ""
        rom_val = ""
        crc_val = ""
        serial_val = ""

        for _ in range(pair_count):
            key, pos = _read_raw_key(mv, pos, body_end)
            if key in _WANTED_KEYS:
                val, pos = _decode_scalar(mv, pos, body_end)
                if key == b"name" and val is not None:
                    name_val = str(val).strip()
                elif key == b"rom_name" and val is not None:
                    rom_val = str(val).strip()
                elif key == b"crc":
                    crc_val = _normalize_crc(val)
                elif key == b"serial":
                    serial_val = _normalize_serial(val)
            else:
                pos = _skip_msgpack(mv, pos, body_end)

        if name_val:
            entries.append(
                RdbEntry(
                    name=name_val,
                    rom_name=rom_val,
                    crc32=crc_val,
                    serial=serial_val,
                )
            )
            names_list.append(name_val)
            if rom_val:
                rom_base = posixpath.basename(rom_val.replace("\\", "/")).strip()
                if rom_base:
                    rom_name_map[rom_base.casefold()].append(name_val)
                    stem, _ext = posixpath.splitext(rom_base)
                    if stem:
                        rom_stem_map[stem.casefold()].append(name_val)
            if crc_val:
                crc_map[crc_val].append(name_val)
            if serial_val:
                serial_map[serial_val].append(name_val)

    db_name = source_name or (file_path.stem if file_path is not None else "")
    return RdbIndex(
        file_path=file_path,
        name=db_name,
        entries=entries,
        names_set=frozenset(names_list),
        rom_name_map=dict(rom_name_map),
        rom_stem_map=dict(rom_stem_map),
        crc_map=dict(crc_map),
        serial_map=dict(serial_map),
    )


def _encode_msgpack_value(val: Any, out: bytearray) -> None:
    if val is None:
        out.append(0xC0)
    elif isinstance(val, bool):
        out.append(0xC3 if val else 0xC2)
    elif isinstance(val, int):
        if 0 <= val <= 0x7F:
            out.append(val)
        elif -32 <= val < 0:
            out.extend(struct.pack(">b", val))
        elif 0 <= val <= 0xFF:
            out.extend((0xCC, val))
        elif 0 <= val <= 0xFFFF:
            out.extend(struct.pack(">BH", 0xCD, val))
        elif 0 <= val <= 0xFFFFFFFF:
            out.extend(struct.pack(">BI", 0xCE, val))
        elif val >= 0:
            out.extend(struct.pack(">BQ", 0xCF, val))
        else:
            out.extend(struct.pack(">Bq", 0xD3, val))
    elif isinstance(val, float):
        out.extend(struct.pack(">Bd", 0xCB, val))
    elif isinstance(val, (bytes, bytearray)):
        raw = bytes(val)
        n = len(raw)
        if n <= 0xFF:
            out.extend((0xC4, n))
        elif n <= 0xFFFF:
            out.extend(struct.pack(">BH", 0xC5, n))
        else:
            out.extend(struct.pack(">BI", 0xC6, n))
        out.extend(raw)
    elif isinstance(val, str):
        raw = val.encode("utf-8")
        n = len(raw)
        if n <= 31:
            out.append(0xA0 | n)
        elif n <= 0xFF:
            out.extend((0xD9, n))
        elif n <= 0xFFFF:
            out.extend(struct.pack(">BH", 0xDA, n))
        else:
            out.extend(struct.pack(">BI", 0xDB, n))
        out.extend(raw)
    elif isinstance(val, (list, tuple)):
        n = len(val)
        if n <= 15:
            out.append(0x90 | n)
        elif n <= 0xFFFF:
            out.extend(struct.pack(">BH", 0xDC, n))
        else:
            out.extend(struct.pack(">BI", 0xDD, n))
        for item in val:
            _encode_msgpack_value(item, out)
    elif isinstance(val, dict):
        n = len(val)
        if n <= 15:
            out.append(0x80 | n)
        elif n <= 0xFFFF:
            out.extend(struct.pack(">BH", 0xDE, n))
        else:
            out.extend(struct.pack(">BI", 0xDF, n))
        for k, v in val.items():
            _encode_msgpack_value(str(k), out)
            _encode_msgpack_value(v, out)
    else:
        _encode_msgpack_value(str(val), out)


def build_rdb_bytes(entries: Sequence[dict[str, Any]], metadata_count: int | None = None) -> bytes:
    """Serialize entry dicts into a valid RetroArch .rdb binary payload (for tests/tools)."""
    body = bytearray()
    for entry in entries:
        _encode_msgpack_value(dict(entry), body)
    body.append(0xC0)  # sentinel marking end of entries before metadata
    meta_offset = 16 + len(body)
    meta = bytearray()
    if metadata_count is not None:
        _encode_msgpack_value({"count": int(metadata_count)}, meta)
    header = RDB_MAGIC + struct.pack(">Q", meta_offset)
    return bytes(header + body + meta)


def load_rdb_file(rdb_path: Path) -> RdbIndex:
    """Load and cache a parsed RdbIndex keyed by resolved path, file size, and mtime."""
    p = Path(rdb_path)
    try:
        resolved = str(p.resolve())
    except OSError:
        resolved = str(p)
    st = p.stat()
    cache_key = (resolved.casefold(), st.st_size, st.st_mtime_ns)
    with _RDB_CACHE_LOCK:
        cached = _RDB_CACHE.get(cache_key)
        if cached is not None:
            return cached

    idx = parse_rdb_bytes(p.read_bytes(), source_name=p.stem, file_path=p)
    with _RDB_CACHE_LOCK:
        _RDB_CACHE[cache_key] = idx
    return idx


def _iter_rdb_dirs(retroarch_dir: Path) -> list[Path]:
    ra = Path(retroarch_dir)
    dirs: list[Path] = []
    for rel in (
        ("database", "rdb"),
        ("database",),
        ("assets", "database", "rdb"),
        ("assets", "database"),
    ):
        cand = ra.joinpath(*rel)
        if cand.is_dir():
            dirs.append(cand)
    return dirs


def _scan_dir_rdb_files(directory: Path) -> list[Path]:
    try:
        with os.scandir(directory) as it:
            return [
                Path(e.path)
                for e in it
                if e.is_file() and e.name.lower().endswith(".rdb")
            ]
    except OSError:
        return []


def resolve_rdb_dir(retroarch_dir: Path) -> Path | None:
    """Return the first RetroArch RDB directory containing .rdb files (or existing fallback)."""
    dirs = _iter_rdb_dirs(retroarch_dir)
    for d in dirs:
        if _scan_dir_rdb_files(d):
            return d
    return dirs[0] if dirs else None


def list_available_rdb_files(retroarch_dir: Path) -> list[Path]:
    """Return sorted *.rdb files found under RetroArch's database/rdb or database/ folders."""
    by_stem_cf: dict[str, Path] = {}
    for d in _iter_rdb_dirs(retroarch_dir):
        for p in _scan_dir_rdb_files(d):
            by_stem_cf.setdefault(p.stem.casefold(), p)
    files = list(by_stem_cf.values())
    files.sort(key=lambda p: p.stem.casefold())
    return files


def _strip_db_suffix(name: str) -> str:
    cleaned = name.strip()
    for ext in (".lpl", ".rdb"):
        if cleaned.lower().endswith(ext):
            return cleaned[: -len(ext)]
    return cleaned


def resolve_rdb_for_playlist(
    retroarch_dir: Path,
    doc: Any,
    *,
    repo_overrides: dict[str, str] | None = None,
    custom_rdb: Path | None = None,
) -> Path | None:
    """Find the best matching .rdb database file for a playlist document."""
    if custom_rdb is not None:
        cp = Path(custom_rdb)
        if cp.is_file():
            return cp

    available = list_available_rdb_files(retroarch_dir)
    if not available:
        return None
    by_stem_cf = {p.stem.casefold(): p for p in available}

    candidates: list[str] = []
    pl_name = _strip_db_suffix(str(getattr(doc, "name", "") or ""))
    if pl_name:
        candidates.append(pl_name)

    db_counts: Counter[str] = Counter()
    for it in getattr(doc, "items", []) or []:
        db_raw = _strip_db_suffix(str(getattr(it, "db_name", "") or ""))
        if db_raw:
            db_counts[db_raw] += 1
    for db_stem, _cnt in db_counts.most_common():
        if db_stem not in candidates:
            candidates.append(db_stem)

    merged_overrides = dict(DEFAULT_REPO_OVERRIDES)
    if repo_overrides:
        merged_overrides.update(repo_overrides)
    for k, v in merged_overrides.items():
        if k.casefold() == pl_name.casefold() and v:
            candidates.append(_strip_db_suffix(v.replace("_", " ")))
    if pl_name.casefold() == "autobleem":
        candidates.append("Sony - PlayStation")

    for cand in candidates:
        hit = by_stem_cf.get(cand.casefold())
        if hit is not None:
            return hit
        alt = cand.replace("_", " ").casefold()
        if alt in by_stem_cf:
            return by_stem_cf[alt]
    return None


def load_rdb_for_playlist(
    retroarch_dir: Path,
    doc: Any,
    *,
    repo_overrides: dict[str, str] | None = None,
    custom_rdb: Path | None = None,
) -> RdbIndex | None:
    """Resolve and load RdbIndex for a playlist, returning None if absent or unreadable."""
    rdb_path = resolve_rdb_for_playlist(
        retroarch_dir,
        doc,
        repo_overrides=repo_overrides,
        custom_rdb=custom_rdb,
    )
    if rdb_path is None:
        return None
    try:
        return load_rdb_file(rdb_path)
    except Exception as exc:
        logger.warning("Failed to parse RDB %s: %s", rdb_path, exc)
        return None


def _extract_serial_from_item(label: str, path: str) -> str:
    for text in (path, label):
        m = _SERIAL_EXTRACT_RE.search(text or "")
        if m:
            return f"{m.group(1).upper()}{m.group(2)}"
    return ""


def _rom_lookup_candidates(rom_path: str) -> tuple[list[str], list[str]]:
    outer, inner = split_archive_rom_path(rom_path or "")
    bases: list[str] = []
    stems: list[str] = []
    for raw in (inner, outer):
        if not raw:
            continue
        base = posixpath.basename(raw.replace("\\", "/")).strip()
        if base:
            bases.append(base.casefold())
            stem, _ext = posixpath.splitext(base)
            if stem:
                stems.append(stem.casefold())
    return bases, stems


def match_playlist_to_rdb(
    doc: Any,
    rdb_index: RdbIndex,
    *,
    auto_threshold: float = 0.85,
    min_suggest_threshold: float = 0.65,
) -> list[RdbMatchProposal]:
    """Find RDB rename candidates for every playlist entry whose label is absent from rdb_index."""
    items = getattr(doc, "items", []) or []
    missing_indices = [
        idx for idx, it in enumerate(items) if str(getattr(it, "label", "")) not in rdb_index.names_set
    ]
    if not missing_indices:
        return []

    snaps_set = set(rdb_index.names_set)
    matcher = GameMatcher(
        RepoIndex(
            repo_name=rdb_index.name,
            snaps=snaps_set,
            all_names=sorted(snaps_set),
        )
    )
    pl_name = str(getattr(doc, "name", "") or rdb_index.name)
    proposals: list[RdbMatchProposal] = []

    for idx in missing_indices:
        item = items[idx]
        cur_label = str(getattr(item, "label", ""))
        rom_path = str(getattr(item, "path", ""))
        pref_region = extract_region(rom_path) or extract_region(cur_label)

        candidate_map: dict[str, tuple[float, str]] = {}

        def _add(name: str, score: float, reason: str) -> None:
            prev = candidate_map.get(name)
            if prev is None or score > prev[0]:
                candidate_map[name] = (score, reason)

        # 1. CRC32 match
        crc_key = _normalize_crc(getattr(item, "crc32", ""))
        if crc_key and crc_key in rdb_index.crc_map:
            for nm in _dedupe_rank_names(rdb_index.crc_map[crc_key], pref_region):
                _add(nm, 1.00, "CRC32")

        # 2. Console serial match
        serial_key = _extract_serial_from_item(cur_label, rom_path)
        if serial_key and serial_key in rdb_index.serial_map:
            for nm in _dedupe_rank_names(rdb_index.serial_map[serial_key], pref_region):
                _add(nm, 0.99, tr("Серийный номер"))

        # 3. Exact ROM filename / stem match
        bases, stems = _rom_lookup_candidates(rom_path)
        for b in bases:
            if b in rdb_index.rom_name_map:
                for nm in _dedupe_rank_names(rdb_index.rom_name_map[b], pref_region):
                    _add(nm, 0.98, tr("Имя файла ROM"))
        for st in stems:
            if st in rdb_index.rom_stem_map:
                for nm in _dedupe_rank_names(rdb_index.rom_stem_map[st], pref_region):
                    _add(nm, 0.97, tr("Имя файла ROM"))

        # 4. Smart title / folder / stem matching via GameMatcher
        title_cands = matcher.match(
            GameEntry(
                label=cur_label,
                path=rom_path,
                sanitized_name=sanitize_thumbnail_name(cur_label),
                playlist_name=pl_name,
            ),
            required_types=("Named_Snaps",),
            top_n=5,
            allow_fuzzy=True,
        )
        for cand in title_cands:
            _add(cand.remote_name, cand.score, cand.reason)

        ranked: list[tuple[str, float, str]] = [
            (nm, sc, rsn) for nm, (sc, rsn) in candidate_map.items()
        ]
        ranked.sort(
            key=lambda row: (-round(row[1], 4), _rank_title_key(row[0], pref_region))
        )
        ranked = ranked[:5]

        best_name, best_score, best_reason = ("", 0.0, "")
        if ranked and ranked[0][1] >= min_suggest_threshold:
            best_name, best_score, best_reason = ranked[0]

        proposals.append(
            RdbMatchProposal(
                doc_index=idx,
                current_label=cur_label,
                rom_path=rom_path,
                matched_name=best_name,
                score=best_score,
                reason=best_reason,
                auto_selected=bool(best_name and best_score >= auto_threshold),
                candidates=ranked,
            )
        )

    return proposals
