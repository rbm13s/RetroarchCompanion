"""Regression tests for Batch 3 dialog, backend, performance, and reliability audit fixes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication, QTableWidget

from retroarch_companion import (
    cheat_manager,
    cleanup_manager,
    libretro_client,
    playlist_parser,
    profile_manager,
    retroarch_config,
    storage_optimizer,
)
from retroarch_companion.i18n import set_language
from retroarch_companion.libretro_client import RepoIndex
from retroarch_companion.matcher import GameMatcher
from retroarch_companion.models import GameEntry, PlaylistInfo
from retroarch_companion.operation_history import OperationHistory
from retroarch_companion.steamgriddb_client import SteamGridDBClient
from retroarch_companion.ui.history_dialog import HistoryDialog

_QAPP: QApplication | None = None


def _app() -> QApplication:
    global _QAPP
    _QAPP = QApplication.instance() or QApplication([])
    return _QAPP


def test_corrupt_json_playlist_does_not_fall_back_to_legacy(tmp_path: Path):
    bad = tmp_path / "broken.lpl"
    bad.write_text('{\n  "version": "1.5",\n  "items": [\n    broken\n', encoding="utf-8")
    assert playlist_parser.parse_playlist(bad) == []


def test_profile_manager_compound_ext_and_prefix_mismatch(tmp_path: Path):
    res = profile_manager.convert_core_path_for_platform(
        "/media/retroarch/cores/snes9x_libretro.so",
        "/data/cores",
        "_libretro_android.so",
    )
    assert res == "/data/cores/snes9x_libretro_android.so"

    lpl = tmp_path / "test.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "items": [{"path": "/roms/game.chd", "label": "Game", "core_path": "DETECT"}],
            }
        ),
        encoding="utf-8",
    )
    rows = profile_manager.preview_playlist_export(
        lpl,
        src_roms_prefix="/roms",
        dst_roms_prefix="/roms",
        target_cores_prefix="/cores",
        target_core_ext=".so",
    )
    assert all(r.verification != "source_prefix_mismatch" for r in rows)


def test_cleanup_plan_avoids_intra_batch_quarantine_collision(tmp_path: Path):
    ra = tmp_path / "ra"
    q = tmp_path / "quarantine"
    (ra / "thumbnails").mkdir(parents=True)
    f1 = ra / "thumbnails" / "a.png"
    f1.write_bytes(b"123")
    e1 = cleanup_manager.OrphanFileEntry("thumbnails", "same.png", f1, 3, "orphan")
    e2 = cleanup_manager.OrphanFileEntry("thumbnails", "same.png", f1, 3, "orphan")

    actions = cleanup_manager.plan_cleanup([e1, e2], ra, q)
    assert actions[0].destination_path != actions[1].destination_path


def test_storage_optimizer_deduplicates_cue_across_playlists(tmp_path: Path):
    ra = tmp_path / "ra"
    roms = tmp_path / "roms"
    (ra / "playlists").mkdir(parents=True)
    roms.mkdir(parents=True)
    cue = roms / "game.cue"
    bin_f = roms / "game.bin"
    cue.write_text('FILE "game.bin" BINARY\n', encoding="utf-8")
    bin_f.write_bytes(b"0" * 16)

    g = GameEntry(label="Game", path=str(cue), sanitized_name="Game", playlist_name="P1")
    pl1 = PlaylistInfo("P1", ra / "playlists" / "P1.lpl", [g])
    pl2 = PlaylistInfo("P2", ra / "playlists" / "P2.lpl", [g])

    entries = storage_optimizer.scan_convertible_disc_images(ra, [pl1, pl2])
    assert len(entries) == 1


def test_retroarch_config_driver_category():
    assert retroarch_config.category_for_setting("input_driver") == "Drivers"
    assert retroarch_config.category_for_setting("menu_driver") == "Drivers"
    assert retroarch_config.category_for_setting("recording_driver") == "Drivers"


def test_steamgriddb_search_skips_bad_gid(monkeypatch):
    client = SteamGridDBClient(api_key="testkey")
    monkeypatch.setattr(
        client,
        "_get_json",
        lambda *_a, **_kw: {
            "data": [
                {"id": "not-a-number", "name": "Bad", "types": "steam"},
                {"id": 42, "name": "Good", "types": "not-a-list"},
            ]
        },
    )
    results = client.search_games("test")
    assert len(results) == 1
    assert results[0].game_id == 42
    assert results[0].types == []


def test_matcher_cache_respects_language():
    idx = RepoIndex(
        repo_name="Test",
        branch="master",
        fetched_at=0.0,
        snaps={"Crash Bandicoot (USA)"},
        titles={"Crash Bandicoot (USA)"},
        boxarts=set(),
        all_names={"Crash Bandicoot (USA)"},
    )
    matcher = GameMatcher(idx)
    game = GameEntry(
        label="Crash Bandicoot (USA)",
        path="/roms/Crash Bandicoot (USA).chd",
        sanitized_name="Crash Bandicoot (USA)",
        playlist_name="PS1",
    )
    set_language("ru")
    res_ru = matcher.match(game)
    set_language("en")
    res_en = matcher.match(game)
    assert res_ru[0].reason != res_en[0].reason


def test_libretro_client_rejects_unsafe_repo_name():
    with pytest.raises(ValueError):
        libretro_client.LibretroClient.build_raw_url("../evil", "Named_Snaps", "Game")


def test_cheat_parse_caps_huge_count(tmp_path: Path):
    cht = tmp_path / "corrupt.cht"
    cht.write_text('cheats = 999999999\ncheat0_desc = "Lives"\ncheat0_code = "123"\ncheat0_enable = false\n', encoding="utf-8")
    parsed = cheat_manager.parse_cht(cht)
    assert len(parsed.cheats) == 1


def test_history_dialog_table_is_read_only(tmp_path: Path):
    _app()
    hist = OperationHistory(tmp_path / "history.json")
    dlg = HistoryDialog(hist)
    try:
        assert dlg.table.editTriggers() == QTableWidget.EditTrigger.NoEditTriggers
    finally:
        dlg.close()
