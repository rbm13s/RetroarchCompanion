"""RetroArch .lpl playlist parsing and thumbnail filename sanitization."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from .models import GameEntry

logger = logging.getLogger(__name__)

# RetroArch replaces these characters with '_' in thumbnail filenames.
ILLEGAL_CHARS_RE = re.compile(r'[&*/:`<>?\\|"]')


def sanitize_thumbnail_name(name: str) -> str:
    """Sanitize a playlist label or game title according to RetroArch rules."""
    return ILLEGAL_CHARS_RE.sub("_", name)


def discover_playlists(playlists_dir: Path) -> list[Path]:
    """Return sorted list of .lpl playlist files in playlists_dir."""
    if not playlists_dir.is_dir():
        return []
    try:
        files = [
            p
            for p in playlists_dir.iterdir()
            if p.is_file() and p.suffix.lower() == ".lpl"
        ]
    except OSError as exc:
        logger.warning("Failed to list playlists in %s: %s", playlists_dir, exc)
        return []
    return sorted(files, key=lambda p: p.name.casefold())


def parse_playlist(lpl_path: Path) -> list[GameEntry]:
    """Parse a RetroArch JSON or legacy 6-line .lpl playlist file."""
    playlist_name = lpl_path.stem
    raw_text = lpl_path.read_text(encoding="utf-8-sig", errors="replace")
    stripped = raw_text.lstrip()

    if stripped.startswith("{"):
        try:
            data = json.loads(raw_text)
            if not isinstance(data, dict):
                return []
            items = data.get("items", [])
            entries: list[GameEntry] = []
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    label = str(item.get("label") or "").strip()
                    if not label:
                        continue
                    path = str(item.get("path") or "")
                    core_name = str(item.get("core_name") or "")
                    core_path = str(item.get("core_path") or "")
                    crc32 = str(item.get("crc32") or "")
                    db_name = str(item.get("db_name") or "")
                    entries.append(
                        GameEntry(
                            label=label,
                            path=path,
                            sanitized_name=sanitize_thumbnail_name(label),
                            playlist_name=playlist_name,
                            core_name=core_name,
                            crc32=crc32,
                            core_path=core_path,
                            db_name=db_name,
                        )
                    )
            return entries
        except json.JSONDecodeError as exc:
            logger.warning("Failed JSON parse for %s: %s", lpl_path, exc)
            return []

    return _parse_legacy_playlist(raw_text, playlist_name)


def _parse_legacy_playlist(raw_text: str, playlist_name: str) -> list[GameEntry]:
    """Parse RetroArch legacy 6-line plain-text .lpl playlist format."""
    lines = raw_text.splitlines()
    entries: list[GameEntry] = []
    for idx in range(0, len(lines), 6):
        chunk = lines[idx : idx + 6]
        if len(chunk) < 2:
            break
        rom_path = chunk[0].strip()
        label = chunk[1].strip()
        if not label:
            continue
        core_path = chunk[2].strip() if len(chunk) > 2 else ""
        core_name = chunk[3].strip() if len(chunk) > 3 else ""
        crc32 = chunk[4].strip() if len(chunk) > 4 else ""
        db_name = chunk[5].strip() if len(chunk) > 5 else ""
        entries.append(
            GameEntry(
                label=label,
                path=rom_path,
                sanitized_name=sanitize_thumbnail_name(label),
                playlist_name=playlist_name,
                core_name=core_name,
                crc32=crc32,
                core_path=core_path,
                db_name=db_name,
            )
        )
    return entries
