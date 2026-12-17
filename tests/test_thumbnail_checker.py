"""Tests for thumbnail_checker module."""

from __future__ import annotations

from pathlib import Path

from retroarch_companion.models import GameEntry, format_bytes
from retroarch_companion.thumbnail_checker import (
    check_playlist_thumbnails,
    check_playlist_thumbnails_with_stats,
    check_single_game,
)


def test_check_playlist_thumbnails_detects_present_missing_and_zero_byte(
    tmp_path: Path,
) -> None:
    thumbs_root = tmp_path / "thumbnails"
    snaps_dir = thumbs_root / "AutoBleem" / "Named_Snaps"
    titles_dir = thumbs_root / "AutoBleem" / "Named_Titles"
    boxarts_dir = thumbs_root / "AutoBleem" / "Named_Boxarts"
    snaps_dir.mkdir(parents=True)
    titles_dir.mkdir(parents=True)
    boxarts_dir.mkdir(parents=True)

    (snaps_dir / "Game _ One.png").write_bytes(b"\x89PNG\r\n\x1a\n1234")
    (titles_dir / "Game _ One.png").write_bytes(b"")  # 0 bytes -> missing
    (snaps_dir / "Game Two.png").write_bytes(b"\x89PNG\r\n\x1a\n5678")
    (titles_dir / "Game Two.png").write_bytes(b"\x89PNG\r\n\x1a\n9012")
    (boxarts_dir / "Game Two.png").write_bytes(b"\x89PNG\r\n\x1a\nabcd")

    games = [
        GameEntry(
            label="Game & One",
            path="/Games/g1.chd",
            sanitized_name="Game _ One",
            playlist_name="AutoBleem",
        ),
        GameEntry(
            label="Game Two",
            path="/Games/g2.chd",
            sanitized_name="Game Two",
            playlist_name="AutoBleem",
        ),
    ]

    statuses = check_playlist_thumbnails(thumbs_root, "AutoBleem", games)
    assert statuses[0].snaps is True
    assert statuses[0].titles is False
    assert statuses[0].boxarts is False
    assert statuses[0].missing_types(["Named_Snaps", "Named_Titles"]) == ["Named_Titles"]

    assert statuses[1].snaps is True
    assert statuses[1].titles is True
    assert statuses[1].boxarts is True
    assert statuses[1].missing_types(["Named_Snaps", "Named_Titles", "Named_Boxarts"]) == []


def test_check_single_game(tmp_path: Path) -> None:
    thumbs_root = tmp_path / "thumbnails"
    snaps_dir = thumbs_root / "Sony - PlayStation" / "Named_Snaps"
    snaps_dir.mkdir(parents=True)
    (snaps_dir / "Alundra (USA).png").write_bytes(b"data")

    game = GameEntry(
        label="Alundra (USA)",
        path="/Games/Alundra.chd",
        sanitized_name="Alundra (USA)",
        playlist_name="Sony - PlayStation",
    )
    status = check_single_game(thumbs_root, "Sony - PlayStation", game)
    assert status.snaps is True
    assert status.titles is False
    assert status.boxarts is False


def test_check_playlist_thumbnails_case_insensitive_filename_match(
    tmp_path: Path,
) -> None:
    thumbs_root = tmp_path / "thumbnails"
    snaps_dir = thumbs_root / "Sega - Naomi" / "Named_Snaps"
    titles_dir = thumbs_root / "Sega - Naomi" / "Named_Titles"
    snaps_dir.mkdir(parents=True)
    titles_dir.mkdir(parents=True)

    snap_file = snaps_dir / "Fist of the North Star.png"
    title_file = titles_dir / "Fist of the North Star.png"
    snap_file.write_bytes(b"\x89PNG\r\n\x1a\n1234")
    title_file.write_bytes(b"\x89PNG\r\n\x1a\n5678")

    games = [
        GameEntry(
            label="Fist Of The North Star",
            path="/media/roms/naomi/fotns.zip",
            sanitized_name="Fist Of The North Star",
            playlist_name="Sega - Naomi",
        )
    ]

    statuses = check_playlist_thumbnails(thumbs_root, "Sega - Naomi", games)
    assert statuses[0].snaps is True
    assert statuses[0].titles is True
    assert statuses[0].boxarts is False
    assert statuses[0].snaps_path.name == "Fist of the North Star.png"
    assert statuses[0].titles_path.name == "Fist of the North Star.png"


def test_check_playlist_thumbnails_with_stats_and_format_bytes(tmp_path: Path) -> None:
    thumbs_root = tmp_path / "thumbnails"
    snaps_dir = thumbs_root / "AutoBleem" / "Named_Snaps"
    titles_dir = thumbs_root / "AutoBleem" / "Named_Titles"
    boxarts_dir = thumbs_root / "AutoBleem" / "Named_Boxarts"
    snaps_dir.mkdir(parents=True)
    titles_dir.mkdir(parents=True)
    boxarts_dir.mkdir(parents=True)

    (snaps_dir / "A.png").write_bytes(b"1" * 100)
    (snaps_dir / "B.png").write_bytes(b"2" * 250)
    (snaps_dir / "Empty.png").write_bytes(b"")  # 0-byte excluded
    (titles_dir / "A.png").write_bytes(b"3" * 400)
    (boxarts_dir / "A.png").write_bytes(b"4" * 1024)

    games = [
        GameEntry("A", "/Games/A.chd", "A", "AutoBleem"),
        GameEntry("B", "/Games/B.chd", "B", "AutoBleem"),
    ]
    statuses, stats = check_playlist_thumbnails_with_stats(thumbs_root, "AutoBleem", games)
    assert statuses[0].snaps is True
    assert stats.snaps_bytes == 350
    assert stats.snaps_files == 2
    assert stats.titles_bytes == 400
    assert stats.titles_files == 1
    assert stats.boxarts_bytes == 1024
    assert stats.boxarts_files == 1
    assert stats.total_bytes == 1774
    assert stats.total_files == 4

    assert format_bytes(0) == "0 Б"
    assert format_bytes(512) == "512 Б"
    assert format_bytes(1024) == "1.00 КБ"
    assert format_bytes(15 * 1024 * 1024) == "15.0 МБ"
    assert format_bytes(2 * 1024 * 1024 * 1024) == "2.00 ГБ"
