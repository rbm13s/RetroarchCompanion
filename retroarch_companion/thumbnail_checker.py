"""Local RetroArch thumbnail presence checker."""

from __future__ import annotations

import os
from pathlib import Path

from .models import GameEntry, PlaylistThumbDiskStats, ThumbStatus


def _scan_valid_pngs_with_stats(folder: Path) -> tuple[set[str], dict[str, str], int, int]:
    """Return (exact_names, casefold_map, total_bytes, file_count) for non-zero PNGs."""
    if not folder.is_dir():
        return set(), {}, 0, 0
    exact: set[str] = set()
    casefolded: dict[str, str] = {}
    total_bytes = 0
    file_count = 0
    try:
        with os.scandir(folder) as it:
            for entry in it:
                if not entry.name.lower().endswith(".png"):
                    continue
                try:
                    if not entry.is_file():
                        continue
                    size = entry.stat().st_size
                except OSError:
                    continue
                if size > 0:
                    exact.add(entry.name)
                    casefolded.setdefault(entry.name.casefold(), entry.name)
                    total_bytes += size
                    file_count += 1
    except OSError:
        return set(), {}, 0, 0
    return exact, casefolded, total_bytes, file_count


def _scan_valid_pngs(folder: Path) -> tuple[set[str], dict[str, str]]:
    """Return (exact_names, casefold_map) for non-zero PNG files inside folder."""
    exact, casefolded, _, _ = _scan_valid_pngs_with_stats(folder)
    return exact, casefolded


def _resolve_local(
    folder: Path,
    filename: str,
    scanned: tuple[set[str], dict[str, str]],
) -> tuple[bool, Path]:
    exact, casefolded = scanned
    if filename in exact:
        return True, folder / filename
    matched = casefolded.get(filename.casefold())
    if matched is not None:
        return True, folder / matched
    return False, folder / filename


def check_playlist_thumbnails_with_stats(
    thumbnails_root: Path,
    playlist_name: str,
    games: list[GameEntry],
) -> tuple[dict[int, ThumbStatus], PlaylistThumbDiskStats]:
    """Check local thumbnails for a playlist and collect per-folder PNG disk usage."""
    base_dir = thumbnails_root / playlist_name
    snaps_dir = base_dir / "Named_Snaps"
    titles_dir = base_dir / "Named_Titles"
    boxarts_dir = base_dir / "Named_Boxarts"

    snaps_ex, snaps_cf, snaps_bytes, snaps_files = _scan_valid_pngs_with_stats(snaps_dir)
    titles_ex, titles_cf, titles_bytes, titles_files = _scan_valid_pngs_with_stats(titles_dir)
    boxarts_ex, boxarts_cf, boxarts_bytes, boxarts_files = _scan_valid_pngs_with_stats(boxarts_dir)

    snaps_scanned = (snaps_ex, snaps_cf)
    titles_scanned = (titles_ex, titles_cf)
    boxarts_scanned = (boxarts_ex, boxarts_cf)

    statuses: dict[int, ThumbStatus] = {}
    for idx, game in enumerate(games):
        filename = f"{game.sanitized_name}.png"
        has_snap, snap_path = _resolve_local(snaps_dir, filename, snaps_scanned)
        has_title, title_path = _resolve_local(titles_dir, filename, titles_scanned)
        has_boxart, boxart_path = _resolve_local(boxarts_dir, filename, boxarts_scanned)
        statuses[idx] = ThumbStatus(
            snaps=has_snap,
            titles=has_title,
            boxarts=has_boxart,
            snaps_path=snap_path,
            titles_path=title_path,
            boxarts_path=boxart_path,
        )

    stats = PlaylistThumbDiskStats(
        playlist_name=playlist_name,
        snaps_bytes=snaps_bytes,
        titles_bytes=titles_bytes,
        boxarts_bytes=boxarts_bytes,
        snaps_files=snaps_files,
        titles_files=titles_files,
        boxarts_files=boxarts_files,
    )
    return statuses, stats


def check_playlist_thumbnails(
    thumbnails_root: Path,
    playlist_name: str,
    games: list[GameEntry],
) -> dict[int, ThumbStatus]:
    """Check local Named_Snaps, Named_Titles, Named_Boxarts for every game in a playlist."""
    statuses, _ = check_playlist_thumbnails_with_stats(thumbnails_root, playlist_name, games)
    return statuses


def compute_playlist_thumb_disk_stats(
    thumbnails_root: Path,
    playlist_name: str,
) -> PlaylistThumbDiskStats:
    """Compute PNG disk usage for one playlist without matching game entries."""
    base_dir = thumbnails_root / playlist_name
    _, _, snaps_bytes, snaps_files = _scan_valid_pngs_with_stats(base_dir / "Named_Snaps")
    _, _, titles_bytes, titles_files = _scan_valid_pngs_with_stats(base_dir / "Named_Titles")
    _, _, boxarts_bytes, boxarts_files = _scan_valid_pngs_with_stats(base_dir / "Named_Boxarts")
    return PlaylistThumbDiskStats(
        playlist_name=playlist_name,
        snaps_bytes=snaps_bytes,
        titles_bytes=titles_bytes,
        boxarts_bytes=boxarts_bytes,
        snaps_files=snaps_files,
        titles_files=titles_files,
        boxarts_files=boxarts_files,
    )


def _file_exists_nonempty(path: Path) -> bool:
    """Return True if path exists as a non-empty file."""
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _resolve_single_file(folder: Path, filename: str) -> tuple[bool, Path]:
    """Check filename existence with case-insensitive fallback on POSIX/console drives."""
    exact_path = folder / filename
    if _file_exists_nonempty(exact_path):
        return True, exact_path
    if not folder.is_dir():
        return False, exact_path
    target_cf = filename.casefold()
    try:
        with os.scandir(folder) as it:
            for entry in it:
                if entry.name.casefold() == target_cf:
                    try:
                        if entry.is_file() and entry.stat().st_size > 0:
                            return True, folder / entry.name
                    except OSError:
                        continue
    except OSError:
        pass
    return False, exact_path


def check_single_game(
    thumbnails_root: Path,
    playlist_name: str,
    game: GameEntry,
) -> ThumbStatus:
    """Check local thumbnails for a single game."""
    base_dir = thumbnails_root / playlist_name
    filename = f"{game.sanitized_name}.png"
    has_snap, snaps_path = _resolve_single_file(base_dir / "Named_Snaps", filename)
    has_title, titles_path = _resolve_single_file(base_dir / "Named_Titles", filename)
    has_boxart, boxarts_path = _resolve_single_file(base_dir / "Named_Boxarts", filename)

    return ThumbStatus(
        snaps=has_snap,
        titles=has_title,
        boxarts=has_boxart,
        snaps_path=snaps_path,
        titles_path=titles_path,
        boxarts_path=boxarts_path,
    )
