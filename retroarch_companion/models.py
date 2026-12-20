"""Data models for RetroArch Companion."""

from __future__ import annotations

import errno
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

from .i18n import get_language, tr, tr_thumb_label

THUMB_TYPES: tuple[str, ...] = ("Named_Snaps", "Named_Titles", "Named_Boxarts")

THUMB_LABELS: dict[str, str] = {
    "Named_Snaps": "Snaps (Скриншоты)",
    "Named_Titles": "Titles (Титульные)",
    "Named_Boxarts": "Boxarts (Обложки)",
}


def get_thumb_label(thumb_type: str) -> str:
    """Return localized display label for thumb_type."""
    return tr_thumb_label(thumb_type)


@dataclass(slots=True)
class GameEntry:
    """Represents a single game item from a RetroArch .lpl playlist."""

    label: str
    path: str
    sanitized_name: str
    playlist_name: str
    core_name: str = ""
    crc32: str = ""
    core_path: str = ""
    db_name: str = ""


@dataclass(slots=True)
class ThumbStatus:
    """Local thumbnail availability and file paths for a single game."""

    snaps: bool
    titles: bool
    boxarts: bool
    snaps_path: Path
    titles_path: Path
    boxarts_path: Path

    def has(self, thumb_type: str) -> bool:
        """Return whether the given thumbnail type exists locally."""
        if thumb_type == "Named_Snaps":
            return self.snaps
        if thumb_type == "Named_Titles":
            return self.titles
        if thumb_type == "Named_Boxarts":
            return self.boxarts
        raise ValueError(f"Unknown thumbnail type: {thumb_type}")

    def set_has(self, thumb_type: str, value: bool) -> None:
        """Update local thumbnail availability flag in memory."""
        if thumb_type == "Named_Snaps":
            self.snaps = value
        elif thumb_type == "Named_Titles":
            self.titles = value
        elif thumb_type == "Named_Boxarts":
            self.boxarts = value
        else:
            raise ValueError(f"Unknown thumbnail type: {thumb_type}")

    def path_for(self, thumb_type: str) -> Path:
        """Return local target Path for the given thumbnail type."""
        if thumb_type == "Named_Snaps":
            return self.snaps_path
        if thumb_type == "Named_Titles":
            return self.titles_path
        if thumb_type == "Named_Boxarts":
            return self.boxarts_path
        raise ValueError(f"Unknown thumbnail type: {thumb_type}")

    def missing_types(self, enabled: Sequence[str]) -> list[str]:
        """Return enabled thumbnail types that are missing locally."""
        return [t for t in enabled if not self.has(t)]


@dataclass(slots=True)
class MatchCandidate:
    """Candidate remote thumbnail entry from a libretro-thumbnails repository."""

    remote_name: str
    score: float
    reason: str
    has_snap: bool = False
    has_title: bool = False
    has_boxart: bool = False

    def has_type(self, thumb_type: str) -> bool:
        """Return whether the remote entry has a PNG for thumb_type."""
        if thumb_type == "Named_Snaps":
            return self.has_snap
        if thumb_type == "Named_Titles":
            return self.has_title
        if thumb_type == "Named_Boxarts":
            return self.has_boxart
        return False


@dataclass(slots=True)
class PlaylistInfo:
    """Loaded RetroArch playlist with thumbnail statuses."""

    name: str
    file_path: Path
    games: list[GameEntry] = field(default_factory=list)
    statuses: dict[int, ThumbStatus] = field(default_factory=dict)
    repo_name: str | None = None


@dataclass(slots=True)
class MissingReportEntry:
    """Entry for the missing / not-found thumbnails report."""

    playlist_name: str
    game_index: int
    game_label: str
    rom_path: str
    missing_types: list[str]
    reason: str
    best_suggestion: str = ""
    best_score: float = 0.0


@dataclass(slots=True)
class DownloadSummary:
    """Summary returned when a DownloadWorker finishes."""

    downloaded_files: int = 0
    skipped_existing: int = 0
    games_processed: int = 0
    games_not_found: int = 0
    cancelled: bool = False
    aborted: bool = False
    batch_limit_reached: int = 0
    rate_limited: bool = False
    fs_corruption_error: str = ""
    errors: list[str] = field(default_factory=list)
    not_found_entries: list[MissingReportEntry] = field(default_factory=list)


_FS_CORRUPTION_WINERRORS: frozenset[int] = frozenset({23, 1117, 1392, 1393})
_FS_CORRUPTION_ERRNOS: frozenset[int] = frozenset({errno.EIO, 1392, 1393})


def is_filesystem_corruption_error(exc: BaseException) -> bool:
    """Return True if exc indicates filesystem or storage medium corruption / I/O failure."""
    if not isinstance(exc, OSError):
        return False
    winerr = getattr(exc, "winerror", None)
    if isinstance(winerr, int) and winerr in _FS_CORRUPTION_WINERRORS:
        return True
    err_no = getattr(exc, "errno", None)
    return isinstance(err_no, int) and err_no in _FS_CORRUPTION_ERRNOS


def resolve_core_info_dir(retroarch_dir: Path) -> Path | None:
    """Resolve the RetroArch core .info directory (standard, PS Vita app/RETROVITA/info, or cores/info)."""
    ra_dir = Path(retroarch_dir)
    candidates: list[Path] = [ra_dir / "info"]
    if ra_dir.parent.name.casefold() == "data":
        candidates.append(ra_dir.parent.parent / "app" / "RETROVITA" / "info")
    candidates.append(ra_dir / "cores" / "info")
    for cand in candidates:
        if cand.is_dir():
            return cand
    return None


def format_bytes(num_bytes: int) -> str:
    """Format a byte count into compact localized human-readable units."""
    is_en = get_language() == "en"
    if is_en:
        b_unit = "B"
        units = ("KB", "MB", "GB", "TB")
    else:
        b_unit = "Б"
        units = ("КБ", "МБ", "ГБ", "ТБ")

    if num_bytes <= 0:
        return f"0 {b_unit}"
    if num_bytes < 1024:
        return f"{num_bytes} {b_unit}"
    val = float(num_bytes)
    for unit in units:
        val /= 1024.0
        if val < 1024.0 or unit == units[-1]:
            if val >= 100:
                return f"{val:.0f} {unit}"
            if val >= 10:
                return f"{val:.1f} {unit}"
            return f"{val:.2f} {unit}"
    return f"{num_bytes} {b_unit}"


@dataclass(slots=True)
class PlaylistThumbDiskStats:
    """Disk usage statistics for a single playlist's local thumbnails."""

    playlist_name: str
    snaps_bytes: int = 0
    titles_bytes: int = 0
    boxarts_bytes: int = 0
    snaps_files: int = 0
    titles_files: int = 0
    boxarts_files: int = 0

    @property
    def total_bytes(self) -> int:
        return self.snaps_bytes + self.titles_bytes + self.boxarts_bytes

    @property
    def total_files(self) -> int:
        return self.snaps_files + self.titles_files + self.boxarts_files


@dataclass(slots=True)
class PlaylistOverlayDiskStats:
    """Overlay config count and disk usage statistics for a playlist."""

    playlist_name: str
    core_dir: str
    bezels_subdir: str
    total_games: int
    missing_configs: int
    bezels_bytes: int = 0
    bezels_files: int = 0
    configs_bytes: int = 0
    configs_files: int = 0

    @property
    def total_bytes(self) -> int:
        return self.bezels_bytes + self.configs_bytes


@dataclass(slots=True)
class OverlayTotalDiskStats:
    """Per-playlist and deduplicated total disk usage statistics for overlays."""

    per_playlist: dict[str, PlaylistOverlayDiskStats] = field(default_factory=dict)
    total_bezels_bytes: int = 0
    total_bezels_files: int = 0
    total_configs_bytes: int = 0
    total_configs_files: int = 0

    @property
    def total_bytes(self) -> int:
        return self.total_bezels_bytes + self.total_configs_bytes
