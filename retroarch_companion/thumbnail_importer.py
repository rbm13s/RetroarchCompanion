"""Offline thumbnail pack importer for local folders and ZIP archives (libretro-thumbnails layout)."""

from __future__ import annotations

import os
import posixpath
import threading
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .libretro_client import PNG_MAGIC, RepoIndex, write_bytes_atomic
from .matcher import GameMatcher
from .models import THUMB_TYPES, PlaylistInfo
from .playlist_parser import sanitize_thumbnail_name

_THUMB_TYPE_BY_CF: dict[str, str] = {t.casefold(): t for t in THUMB_TYPES}


@dataclass(slots=True)
class ThumbnailImportSummary:
    """Counts and diagnostics for an offline thumbnail pack import."""

    imported: int = 0
    skipped_existing: int = 0
    not_found: int = 0
    invalid_png: int = 0
    cancelled: bool = False
    errors: list[str] = field(default_factory=list)


@dataclass(slots=True)
class _PackSourceIndex:
    """Mapping of (thumb_type, stem_cf) -> (original_stem, Path | zip_member_name)."""

    is_zip: bool
    source_path: Path
    by_type: dict[str, dict[str, tuple[str, Path | str]]]

    def to_repo_index(self) -> RepoIndex:
        snaps = {orig for orig, _ in self.by_type.get("Named_Snaps", {}).values()}
        titles = {orig for orig, _ in self.by_type.get("Named_Titles", {}).values()}
        boxarts = {orig for orig, _ in self.by_type.get("Named_Boxarts", {}).values()}
        all_names = sorted(snaps | titles | boxarts)
        return RepoIndex(
            repo_name=self.source_path.name,
            snaps=snaps,
            titles=titles,
            boxarts=boxarts,
            all_names=all_names,
        )


def _detect_thumb_type_from_parts(parts: Sequence[str]) -> str | None:
    for part in reversed(parts):
        hit = _THUMB_TYPE_BY_CF.get(part.casefold())
        if hit is not None:
            return hit
    return None


def _index_folder_pack(
    pack_dir: Path,
    single_type: str | None = None,
) -> _PackSourceIndex:
    by_type: dict[str, dict[str, tuple[str, Path | str]]] = {t: {} for t in THUMB_TYPES}
    flat_pngs: list[Path] = []

    for walk_root, _dirs, files in os.walk(pack_dir):
        rel_parts = Path(walk_root).relative_to(pack_dir).parts
        detected = _detect_thumb_type_from_parts(rel_parts)
        for fname in files:
            if not fname.lower().endswith(".png"):
                continue
            fpath = Path(walk_root) / fname
            stem = fpath.stem
            if detected is not None:
                by_type[detected].setdefault(stem.casefold(), (stem, fpath))
            elif single_type in by_type:
                flat_pngs.append(fpath)

    if single_type in by_type and not any(by_type.values()):
        for fpath in flat_pngs:
            stem = fpath.stem
            by_type[single_type].setdefault(stem.casefold(), (stem, fpath))

    return _PackSourceIndex(is_zip=False, source_path=pack_dir, by_type=by_type)


def _index_zip_pack(
    zip_path: Path,
    single_type: str | None = None,
) -> _PackSourceIndex:
    by_type: dict[str, dict[str, tuple[str, Path | str]]] = {t: {} for t in THUMB_TYPES}
    flat_members: list[tuple[str, str]] = []

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            norm = info.filename.replace("\\", "/").lstrip("/")
            parts = [p for p in norm.split("/") if p]
            if not parts or any(p == ".." for p in parts):
                continue
            fname = parts[-1]
            if not fname.lower().endswith(".png"):
                continue
            stem = posixpath.splitext(fname)[0]
            if not stem:
                continue
            detected = _detect_thumb_type_from_parts(parts[:-1])
            if detected is not None:
                by_type[detected].setdefault(stem.casefold(), (stem, info.filename))
            elif single_type in by_type:
                flat_members.append((stem, info.filename))

    if single_type in by_type and not any(by_type.values()):
        for stem, member in flat_members:
            by_type[single_type].setdefault(stem.casefold(), (stem, member))

    return _PackSourceIndex(is_zip=True, source_path=zip_path, by_type=by_type)


def _index_pack_source(
    source_path: Path,
    single_type: str | None = None,
) -> _PackSourceIndex:
    p = Path(source_path)
    if p.is_dir():
        return _index_folder_pack(p, single_type=single_type)
    if p.is_file() and p.suffix.lower() == ".zip":
        return _index_zip_pack(p, single_type=single_type)
    raise ValueError(f"Unsupported thumbnail pack source (expected folder or .zip): {p}")


def _read_source_bytes(
    src_ref: Path | str,
    zf: zipfile.ZipFile | None,
) -> bytes:
    if zf is not None and isinstance(src_ref, str):
        return zf.read(src_ref)
    return Path(src_ref).read_bytes()


def import_thumbnails_from_pack(
    source_path: Path,
    playlist: PlaylistInfo,
    retroarch_dir: Path,
    *,
    enabled_types: Sequence[str] = THUMB_TYPES,
    single_type: str | None = None,
    overwrite: bool = False,
    allow_fuzzy: bool = True,
    min_fuzzy_score: float = 0.78,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> ThumbnailImportSummary:
    """Match playlist games against a local folder or .zip thumbnail pack and copy/extract PNGs."""
    summary = ThumbnailImportSummary()
    active_types = [t for t in enabled_types if t in THUMB_TYPES]
    if not active_types or not playlist.games:
        return summary

    pack_idx = _index_pack_source(Path(source_path), single_type=single_type)
    matcher = GameMatcher(pack_idx.to_repo_index()) if allow_fuzzy else None
    thumbs_root = Path(retroarch_dir) / "thumbnails" / playlist.name
    total = len(playlist.games)

    zf: zipfile.ZipFile | None = (
        zipfile.ZipFile(pack_idx.source_path, "r") if pack_idx.is_zip else None
    )
    try:
        for idx, game in enumerate(playlist.games, start=1):
            if cancel_event is not None and cancel_event.is_set():
                summary.cancelled = True
                return summary
            if progress_cb is not None:
                progress_cb(idx, total, game.label)

            sanitized = sanitize_thumbnail_name(game.label)
            sanitized_cf = sanitized.casefold()
            fuzzy_stem_cf: str | None = None
            game_found_any = False

            for ttype in active_types:
                dest_file = thumbs_root / ttype / f"{sanitized}.png"
                if dest_file.is_file() and not overwrite:
                    summary.skipped_existing += 1
                    game_found_any = True
                    continue

                type_map = pack_idx.by_type.get(ttype, {})
                hit = type_map.get(sanitized_cf)
                if hit is None and matcher is not None:
                    if fuzzy_stem_cf is None:
                        match = matcher.match_game(game)
                        fuzzy_stem_cf = (
                            match.remote_name.casefold()
                            if match is not None and match.score >= min_fuzzy_score
                            else ""
                        )
                    if fuzzy_stem_cf:
                        hit = type_map.get(fuzzy_stem_cf)

                if hit is None:
                    continue

                game_found_any = True
                _orig_stem, src_ref = hit
                try:
                    data = _read_source_bytes(src_ref, zf)
                    if not data.startswith(PNG_MAGIC):
                        summary.invalid_png += 1
                        continue
                    write_bytes_atomic(dest_file, data)
                    summary.imported += 1
                except Exception as exc:
                    summary.errors.append(f"{game.label} ({ttype}): {exc}")

            if not game_found_any:
                summary.not_found += 1
    finally:
        if zf is not None:
            zf.close()

    return summary
