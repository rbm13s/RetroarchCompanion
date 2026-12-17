"""Tests for playlist_parser module."""

from __future__ import annotations

import json
from pathlib import Path

from retroarch_companion.playlist_parser import (
    discover_playlists,
    parse_playlist,
    sanitize_thumbnail_name,
)


def test_sanitize_thumbnail_name_replaces_all_illegal_chars() -> None:
    raw = 'A&B*C/D:E`F<G>H?I\\J|K"L'
    assert sanitize_thumbnail_name(raw) == "A_B_C_D_E_F_G_H_I_J_K_L"


def test_parse_json_playlist(tmp_path: Path) -> None:
    lpl = tmp_path / "AutoBleem.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.0",
                "items": [
                    {
                        "path": "/media/Games/007 Racing (USA)/007 Racing (USA).chd",
                        "label": "007 - Racing",
                        "core_name": "DETECT",
                        "crc32": "00000000|crc",
                    },
                    {
                        "path": "/media/Games/A/B.chd",
                        "label": "Tom & Jerry: House Trap",
                    },
                    {"path": "/media/Games/empty.chd", "label": "   "},
                ],
            }
        ),
        encoding="utf-8",
    )

    entries = parse_playlist(lpl)
    assert len(entries) == 2
    assert entries[0].label == "007 - Racing"
    assert entries[0].playlist_name == "AutoBleem"
    assert entries[1].sanitized_name == "Tom _ Jerry_ House Trap"


def test_parse_legacy_6line_playlist(tmp_path: Path) -> None:
    lpl = tmp_path / "Legacy.lpl"
    lpl.write_text(
        "\n".join(
            [
                "/roms/game1.nes",
                "Super Mario Bros.",
                "/cores/fceumm.so",
                "FCEUmm",
                "12345678|crc",
                "Nintendo - Nintendo Entertainment System.lpl",
                "/roms/game2.nes",
                "Zelda: II?",
                "/cores/fceumm.so",
                "FCEUmm",
                "87654321|crc",
                "Nintendo - Nintendo Entertainment System.lpl",
            ]
        ),
        encoding="utf-8",
    )

    entries = parse_playlist(lpl)
    assert len(entries) == 2
    assert entries[0].label == "Super Mario Bros."
    assert entries[1].sanitized_name == "Zelda_ II_"
    assert entries[1].core_name == "FCEUmm"


def test_discover_playlists_sorted_and_filtered(tmp_path: Path) -> None:
    (tmp_path / "b.lpl").write_text("{}", encoding="utf-8")
    (tmp_path / "A.lpl").write_text("{}", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
    (tmp_path / "subdir.lpl").mkdir()

    found = discover_playlists(tmp_path)
    assert [p.name for p in found] == ["A.lpl", "b.lpl"]
