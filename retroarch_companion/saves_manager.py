"""RetroArch saves/ and states/ inspection and cross-device synchronization."""

from __future__ import annotations

import os
import posixpath
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Sequence

from .libretro_client import copy_file_atomic
from .overlay_manager import resolve_retroarch_ref

SAVEFILE_DIR_RE = re.compile(
    r'^\s*savefile_directory\s*=\s*"?([^"\r\n]+)"?',
    re.IGNORECASE | re.MULTILINE,
)
SAVESTATE_DIR_RE = re.compile(
    r'^\s*savestate_directory\s*=\s*"?([^"\r\n]+)"?',
    re.IGNORECASE | re.MULTILINE,
)


@dataclass(slots=True)
class SaveFileEntry:
    """Single save (.srm/.mcr/etc.) or savestate (.state*) file."""

    kind: str  # "save" or "state"
    core_dir: str
    rel_path: str
    abs_path: Path
    game_stem: str
    ext: str
    size_bytes: int
    mtime: float


@dataclass(slots=True)
class SaveSyncItem:
    """Comparison row between two RetroArch save/state directories."""

    kind: str
    rel_path: str
    left: SaveFileEntry | None
    right: SaveFileEntry | None
    status: str  # "only_left", "only_right", "left_newer", "right_newer", "same"


def _resolve_cfg_dir(
    retroarch_dir: Path, pattern: re.Pattern[str], default_subdir: str
) -> Path:
    ra_dir = Path(retroarch_dir)
    ra_cfg = ra_dir / "retroarch.cfg"
    if ra_cfg.is_file():
        try:
            text = ra_cfg.read_text(encoding="utf-8-sig", errors="replace")
            matches = list(pattern.finditer(text))
            if matches:
                raw_val = matches[-1].group(1).split("#", 1)[0].strip().strip('"').strip("'")
                if raw_val and raw_val.casefold() != "default":
                    mapped = resolve_retroarch_ref(ra_dir, raw_val)
                    if mapped is not None:
                        return mapped
        except OSError:
            pass
    return ra_dir / default_subdir


def resolve_saves_dir(retroarch_dir: Path) -> Path:
    """Resolve RetroArch saves/ (or PS Vita savefiles/ or Switch cores/savefiles/)."""
    resolved = _resolve_cfg_dir(retroarch_dir, SAVEFILE_DIR_RE, "saves")
    if not resolved.is_dir():
        for rel in ("savefiles", "cores/savefiles"):
            cand = Path(retroarch_dir) / rel
            if cand.is_dir():
                return cand
    return resolved


def resolve_states_dir(retroarch_dir: Path) -> Path:
    """Resolve RetroArch states/ (or PS Vita savestates/ or Switch cores/savestates/)."""
    resolved = _resolve_cfg_dir(retroarch_dir, SAVESTATE_DIR_RE, "states")
    if not resolved.is_dir():
        for rel in ("savestates", "cores/savestates"):
            cand = Path(retroarch_dir) / rel
            if cand.is_dir():
                return cand
    return resolved


def _scan_dir(root_dir: Path, kind: str) -> list[SaveFileEntry]:
    entries: list[SaveFileEntry] = []
    if not root_dir.is_dir():
        return entries

    stack: list[tuple[Path, str]] = [(root_dir, "")]
    while stack:
        cur_dir, prefix = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                for entry in it:
                    rel = f"{prefix}/{entry.name}" if prefix else entry.name
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append((Path(entry.path), rel))
                        elif entry.is_file(follow_symlinks=False):
                            st = entry.stat(follow_symlinks=False)
                            p = Path(entry.path)
                            parts = rel.split("/")
                            core_dir = parts[0] if len(parts) > 1 else "(root)"
                            stem = p.stem
                            if ".state" in entry.name.lower() and kind == "state":
                                stem = entry.name[: entry.name.lower().find(".state")]
                            entries.append(
                                SaveFileEntry(
                                    kind=kind,
                                    core_dir=core_dir,
                                    rel_path=rel,
                                    abs_path=p,
                                    game_stem=stem or p.stem,
                                    ext=posixpath.splitext(entry.name)[1].lower(),
                                    size_bytes=st.st_size,
                                    mtime=st.st_mtime,
                                )
                            )
                    except OSError:
                        continue
        except OSError:
            continue
    return entries


def scan_saves_and_states(
    retroarch_dir: Path,
) -> tuple[Path, Path, list[SaveFileEntry]]:
    """Scan local saves/ and states/ directories and return sorted SaveFileEntry list."""
    saves_dir = resolve_saves_dir(retroarch_dir)
    states_dir = resolve_states_dir(retroarch_dir)
    entries = _scan_dir(saves_dir, "save") + _scan_dir(states_dir, "state")
    entries.sort(key=lambda e: (e.kind, e.rel_path.casefold()))
    return saves_dir, states_dir, entries


def _files_identical(path_a: Path, path_b: Path, chunk_size: int = 65536) -> bool:
    try:
        with path_a.open("rb") as fa, path_b.open("rb") as fb:
            while True:
                ba = fa.read(chunk_size)
                bb = fb.read(chunk_size)
                if ba != bb:
                    return False
                if not ba:
                    return True
    except OSError:
        return False


def compare_save_directories(
    left_ra_dir: Path,
    right_ra_dir: Path,
    *,
    tolerance_sec: float = 2.0,
) -> list[SaveSyncItem]:
    """Compare saves/ and states/ between left and right RetroArch installations."""
    _, _, left_entries = scan_saves_and_states(left_ra_dir)
    _, _, right_entries = scan_saves_and_states(right_ra_dir)

    left_map = {(e.kind, e.rel_path.casefold()): e for e in left_entries}
    right_map = {(e.kind, e.rel_path.casefold()): e for e in right_entries}
    all_keys = sorted(set(left_map.keys()) | set(right_map.keys()))

    items: list[SaveSyncItem] = []
    for key in all_keys:
        le = left_map.get(key)
        re_ = right_map.get(key)
        kind = le.kind if le else re_.kind  # type: ignore[union-attr]
        rel = le.rel_path if le else re_.rel_path  # type: ignore[union-attr]

        if le is not None and re_ is None:
            status = "only_left"
        elif re_ is not None and le is None:
            status = "only_right"
        else:
            assert le is not None and re_ is not None
            diff = le.mtime - re_.mtime
            if diff > tolerance_sec:
                status = "left_newer"
            elif diff < -tolerance_sec:
                status = "right_newer"
            elif le.size_bytes != re_.size_bytes:
                status = "left_newer" if diff >= 0 else "right_newer"
            elif not _files_identical(le.abs_path, re_.abs_path):
                status = "left_newer" if diff >= 0 else "right_newer"
            else:
                status = "same"

        items.append(
            SaveSyncItem(
                kind=kind,
                rel_path=rel,
                left=le,
                right=re_,
                status=status,
            )
        )
    return items


def sync_save_items(
    items: Sequence[SaveSyncItem],
    left_ra_dir: Path,
    right_ra_dir: Path,
    direction: str,
    *,
    backup_dir: Path | None = None,
) -> tuple[int, list[str]]:
    """Synchronize saves/states according to direction ('left_to_right', 'right_to_left', 'newest')."""
    left_saves = resolve_saves_dir(left_ra_dir)
    left_states = resolve_states_dir(left_ra_dir)
    right_saves = resolve_saves_dir(right_ra_dir)
    right_states = resolve_states_dir(right_ra_dir)

    copied = 0
    errors: list[str] = []

    for it in items:
        copy_dir: str | None = None
        if direction == "left_to_right":
            if it.left is not None and it.status != "same":
                copy_dir = "ltr"
        elif direction == "right_to_left":
            if it.right is not None and it.status != "same":
                copy_dir = "rtl"
        elif direction == "newest":
            if it.status in ("only_left", "left_newer"):
                copy_dir = "ltr"
            elif it.status in ("only_right", "right_newer"):
                copy_dir = "rtl"

        if copy_dir is None:
            continue

        try:
            if copy_dir == "ltr":
                assert it.left is not None
                src_path = it.left.abs_path
                src_mtime = it.left.mtime
                dst_root = right_saves if it.kind == "save" else right_states
                rel_posix = it.left.rel_path
                existing_dst = it.right.abs_path if it.right is not None else None
            else:
                assert it.right is not None
                src_path = it.right.abs_path
                src_mtime = it.right.mtime
                dst_root = left_saves if it.kind == "save" else left_states
                rel_posix = it.right.rel_path
                existing_dst = it.left.abs_path if it.left is not None else None

            dst_root_resolved = dst_root.resolve()
            dst_cand = (dst_root / Path(rel_posix)).resolve()
            if not dst_cand.is_relative_to(dst_root_resolved):
                raise OSError(f"Unsafe relative path: {rel_posix}")

            dst_path = existing_dst if (existing_dst is not None and existing_dst.is_file()) else (dst_root / Path(rel_posix))
            if not dst_path.resolve().is_relative_to(dst_root_resolved):
                raise OSError(f"Unsafe destination path: {dst_path}")

            if backup_dir is not None and dst_path.is_file():
                kind_sub = "saves" if it.kind == "save" else "states"
                bk_root = backup_dir.resolve()
                bk_path = backup_dir / kind_sub / Path(rel_posix)
                if not bk_path.resolve().is_relative_to(bk_root):
                    raise OSError(f"Unsafe backup path: {rel_posix}")
                copy_file_atomic(dst_path, bk_path)

            copy_file_atomic(src_path, dst_path)
            # PlayStation Classic without RTC produces 1970 timestamps; FAT32/Windows require >= 1980
            try:
                os.utime(dst_path, (src_mtime, src_mtime))
            except OSError:
                try:
                    clamped = max(float(src_mtime), 315532800.0)
                    os.utime(dst_path, (clamped, clamped))
                except OSError:
                    pass
            copied += 1
        except OSError as exc:
            errors.append(f"{it.rel_path}: {exc}")

    return copied, errors


def format_mtime(ts: float) -> str:
    """Format POSIX timestamp safely for table display (handles PSC 1970 timestamps on Windows)."""
    if ts <= 0:
        return "—"
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return "—"
