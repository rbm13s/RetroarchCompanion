"""Tests for playlist-aware cheat backend, CheatPanel tab, and CheatCatalogDialog."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QMessageBox

from retroarch_companion.cheat_manager import (
    CheatCode,
    CheatFile,
    CwCheatDatabaseClient,
    DuckStationCheatEntry,
    DuckStationCheatsClient,
    LibretroCheatsClient,
    build_gamehacking_search_url,
    inspect_playlist_cheats,
    match_remote_cheat_filename,
    matches_cheat_search_query,
    merge_cheat_codes,
    parse_cht,
    parse_external_cheat_text,
    resolve_cheat_system_name,
    save_cht,
)
from retroarch_companion.config import AppConfig
from retroarch_companion.models import GameEntry, PlaylistInfo
from retroarch_companion.playlist_parser import sanitize_thumbnail_name
from retroarch_companion.ui.cheat_panel import (
    CheatCatalogDialog,
    CheatImportDialog,
    CheatPanel,
    _BatchCheatDownloadWorker,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(["pytest-cheat-panel"])
    return app


def _game(label: str, path: str, playlist: str = "Sony - PlayStation") -> GameEntry:
    return GameEntry(
        label=label,
        path=path,
        sanitized_name=sanitize_thumbnail_name(label),
        playlist_name=playlist,
    )


def test_resolve_cheat_system_name_and_matching() -> None:
    systems = [
        "Sony - PlayStation",
        "Nintendo - Super Nintendo Entertainment System",
        "Sega - Mega Drive - Genesis",
        "Nintendo - Game Boy Advance",
    ]
    assert resolve_cheat_system_name("Sony - PlayStation", systems) == "Sony - PlayStation"
    assert resolve_cheat_system_name("AutoBleem", systems) == "Sony - PlayStation"
    assert resolve_cheat_system_name("SNES", systems) == "Nintendo - Super Nintendo Entertainment System"
    assert resolve_cheat_system_name("Sega - Mega Drive", systems) == "Sega - Mega Drive - Genesis"
    # Unknown playlist falls back to playlist name itself
    assert resolve_cheat_system_name("Unknown System XYZ", systems) == "Unknown System XYZ"

    remote_files = [
        "Metal Gear Solid (USA).cht",
        "Metal Gear Solid (Europe).cht",
        "Super Mario World (USA).cht",
        "Crash Bandicoot (USA).cht",
    ]
    g_eu = _game("Metal Gear Solid (Europe)", "/roms/mgs.chd")
    assert match_remote_cheat_filename(g_eu, remote_files) == "Metal Gear Solid (Europe).cht"

    g_usa_rev = _game("Metal Gear Solid (USA) (Disc 1)", "/roms/mgs_usa.chd")
    assert match_remote_cheat_filename(g_usa_rev, remote_files) == "Metal Gear Solid (USA).cht"

    g_fuzzy = _game("Super Mario World", "/roms/smw.sfc", "SNES")
    assert match_remote_cheat_filename(g_fuzzy, remote_files) == "Super Mario World (USA).cht"

    g_miss = _game("Totally Unrelated Game 999", "/roms/nonexistent.bin")
    assert match_remote_cheat_filename(g_miss, remote_files) is None

    # Sanitized symbols (& -> _, : -> _) must match both in batch matcher and catalog search
    sym_remote = [
        "Adventures of Batman _ Robin, The (Europe).cht",
        "Adventures of Batman _ Robin, The (USA).cht",
        "Sonic _ Knuckles (World).cht",
    ]
    g_batman = _game("Adventures of Batman & Robin, The (USA)", "/roms/batman.md", "Genesis")
    assert (
        match_remote_cheat_filename(g_batman, sym_remote)
        == "Adventures of Batman _ Robin, The (USA).cht"
    )
    g_batman_and = _game("Adventures of Batman and Robin, The (USA)", "/roms/batman.md", "Genesis")
    assert (
        match_remote_cheat_filename(g_batman_and, sym_remote)
        == "Adventures of Batman _ Robin, The (USA).cht"
    )
    assert matches_cheat_search_query(
        "Adventures of Batman & Robin, The",
        "Adventures of Batman _ Robin, The (USA).cht",
    )
    assert matches_cheat_search_query(
        "Adventures of Batman and Robin, The",
        "Adventures of Batman _ Robin, The (USA).cht",
    )
    assert matches_cheat_search_query(
        "Adventurs of Batmen Robin",
        "Adventures of Batman _ Robin, The (USA).cht",
    )
    assert matches_cheat_search_query(
        "Sonic: Knuckles",
        "Sonic _ Knuckles (World).cht",
    )


def test_inspect_playlist_cheats_matches_label_and_rom_stem(tmp_path: Path) -> None:
    ra = tmp_path / "ra"
    sys_dir = ra / "cheats" / "Sony - PlayStation"
    sys_dir.mkdir(parents=True)
    save_cht(
        CheatFile(
            sys_dir / "Crash Bandicoot (USA).cht",
            "Sony - PlayStation",
            "Crash Bandicoot (USA)",
            [
                CheatCode("Infinite Lives", "80010000 0063", True),
                CheatCode("Invincible", "80020000 0001", False),
            ],
        )
    )
    save_cht(
        CheatFile(
            sys_dir / "tekken3.cht",
            "Sony - PlayStation",
            "tekken3",
            [CheatCode("All Characters", "80030000 FFFF", False)],
        )
    )

    pl = PlaylistInfo(
        name="Sony - PlayStation",
        file_path=ra / "playlists" / "Sony - PlayStation.lpl",
        games=[
            _game("Crash Bandicoot (USA)", "/roms/crash.chd"),
            _game("Tekken 3 (USA)", "/roms/tekken3.chd"),
            _game("Spyro the Dragon (USA)", "/roms/spyro.chd"),
        ],
    )

    resolved_dir, statuses = inspect_playlist_cheats(ra, pl)
    assert resolved_dir == "Sony - PlayStation"
    assert len(statuses) == 3

    assert statuses[0].has_cheats is True
    assert statuses[0].total_cheats == 2
    assert statuses[0].enabled_cheats == 1

    assert statuses[1].has_cheats is True
    assert statuses[1].total_cheats == 1
    assert statuses[1].enabled_cheats == 0

    assert statuses[2].has_cheats is False
    assert statuses[2].cht_path is None


def test_cheat_panel_scan_filter_toggle_save_and_unsaved_guard(qapp, tmp_path: Path, monkeypatch) -> None:
    ra = tmp_path / "ra"
    sys_dir = ra / "cheats" / "Sony - PlayStation"
    sys_dir.mkdir(parents=True)
    cht_path = sys_dir / "Crash Bandicoot (USA).cht"
    save_cht(
        CheatFile(
            cht_path,
            "Sony - PlayStation",
            "Crash Bandicoot (USA)",
            [
                CheatCode("Infinite Lives", "80010000 0063", False),
                CheatCode("Max Apples", "80020000 0063", False),
            ],
        )
    )

    pl = PlaylistInfo(
        name="Sony - PlayStation",
        file_path=ra / "playlists" / "Sony - PlayStation.lpl",
        games=[
            _game("Crash Bandicoot (USA)", "/roms/crash.chd"),
            _game("Spyro the Dragon (USA)", "/roms/spyro.chd"),
        ],
    )

    cfg = AppConfig(retroarch_dir=str(ra), ui_mode="pro")
    panel = CheatPanel(cfg)
    try:
        panel.set_playlists([pl])
        _, statuses = inspect_playlist_cheats(ra, pl)
        panel._on_scan_finished(panel._scan_gen, "Sony - PlayStation", statuses)
        qapp.processEvents()

        assert panel.table.rowCount() == 2
        # Select Crash Bandicoot -> editor shows 2 cheats
        panel.table.selectRow(0)
        qapp.processEvents()
        assert panel.code_table.rowCount() == 2
        assert panel.empty_banner.isHidden() is True

        # In-file cheat search filter hides non-matching row
        panel.code_search_edit.setText("apples")
        qapp.processEvents()
        assert panel.code_table.isRowHidden(0) is True
        assert panel.code_table.isRowHidden(1) is False
        panel.code_search_edit.clear()
        qapp.processEvents()
        assert panel.code_table.isRowHidden(0) is False

        # Toggle first cheat -> marks dirty
        panel.code_table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        qapp.processEvents()
        assert panel._dirty is True
        assert panel.btn_save_cht.isEnabled() is True

        # Unsaved guard: Cancel keeps selection on row 0
        monkeypatch.setattr(
            QMessageBox,
            "question",
            lambda *a, **kw: QMessageBox.StandardButton.Cancel,
        )
        panel.table.selectRow(1)
        qapp.processEvents()
        assert panel.table.currentRow() == 0
        assert panel._dirty is True

        # Save persists enabled state to disk
        panel._on_save_cht()
        assert panel._dirty is False
        reloaded = parse_cht(cht_path)
        assert reloaded.cheats[0].enable is True
        assert reloaded.cheats[1].enable is False

        # Select Spyro (no .cht) -> shows empty-state banner
        panel.table.selectRow(1)
        qapp.processEvents()
        assert panel.empty_banner.isHidden() is False

        # Create empty .cht for Spyro (Pro mode)
        panel._on_create_empty_cht()
        qapp.processEvents()
        spyro_cht = sys_dir / "Spyro the Dragon (USA).cht"
        assert spyro_cht.is_file()
        assert panel.empty_banner.isHidden() is True
    finally:
        panel.shutdown_workers()
        panel.close()


def test_cheat_panel_batch_download_worker_and_catalog_dialog(qapp, tmp_path: Path) -> None:
    ra = tmp_path / "ra"
    (ra / "cheats").mkdir(parents=True)
    pl = PlaylistInfo(
        name="Sony - PlayStation",
        file_path=ra / "playlists" / "Sony - PlayStation.lpl",
        games=[
            _game("Metal Gear Solid (USA)", "/roms/mgs.chd"),
            _game("Unknown Title 12345", "/roms/unknown.chd"),
        ],
    )

    client = LibretroCheatsClient(cache_dir=tmp_path / "cache")
    client.list_systems = MagicMock(return_value=["Sony - PlayStation"])
    client.list_system_cheats = MagicMock(return_value=["Metal Gear Solid (USA).cht"])
    resp = MagicMock()
    resp.status_code = 200
    resp.content = b'cheats = 1\ncheat0_desc = "Infinite Ammo"\ncheat0_code = "8001"\ncheat0_enable = false\n'
    resp.raise_for_status = lambda: None
    client.session.get = MagicMock(return_value=resp)

    worker = _BatchCheatDownloadWorker(
        gen=1,
        client=client,
        retroarch_dir=ra,
        playlist_name="Sony - PlayStation",
        games=pl.games,
    )
    results: list[tuple[int, int, int, int, str]] = []
    worker.finished_batch.connect(lambda *args: results.append(args))
    worker.run()

    assert results == [(1, 1, 1, 0, "")]
    dl_file = ra / "cheats" / "Sony - PlayStation" / "Metal Gear Solid (USA).cht"
    assert dl_file.is_file()
    assert parse_cht(dl_file).cheats[0].desc == "Infinite Ammo"

    # Catalog dialog opens cleanly with pre-selected system & search query
    dlg = CheatCatalogDialog(
        ra / "cheats",
        client,
        preferred_system="Sony - PlayStation",
        initial_query="Metal Gear",
    )
    try:
        assert dlg.remote_search.text() == "Metal Gear"
    finally:
        dlg.close()


def test_external_cheat_parsers_merge_and_gamehacking_url(tmp_path: Path) -> None:
    # DuckStation INI: imports Gameshark & Option, skips Assembly
    ds_text = (
        "; comment\n"
        "[Infinite Health]\n"
        "Type = Gameshark\n"
        "Activation = EndFrame\n"
        "80010000 0064\n"
        "30010002 00FF\n"
        "\n"
        "[60 FPS Patch]\n"
        "Type = Assembly\n"
        "80020000 0000\n"
        "\n"
        "[Difficulty]\n"
        "Type = Gameshark\n"
        "Option = Easy:0001\n"
        "Option = Hard:0002\n"
        "30030000 ????\n"
    )
    res_ds = parse_external_cheat_text(ds_text)
    assert res_ds.format_name == "duckstation"
    assert res_ds.skipped_count == 1
    assert len(res_ds.cheats) == 3
    assert res_ds.cheats[0].desc == "Infinite Health"
    assert res_ds.cheats[0].code == "80010000 0064+30010002 00FF"
    assert res_ds.cheats[1].desc == "Difficulty (Easy)"
    assert res_ds.cheats[1].code == "30030000 0001"

    # CWCheat multi-game DB
    cw_text = (
        "_S ULUS-10041\n"
        "_G Grand Theft Auto: Liberty City Stories\n"
        "_C0 Infinite Health\n"
        "_L 0x20123456 0x00000064\n"
        "_L 0x2012345A 0x00000064\n"
        "_S ULUS-10272\n"
        "_G Crisis Core\n"
        "_C1 Max Gil\n"
        "_L 0x20999999 0x000F423F\n"
    )
    res_cw = parse_external_cheat_text(cw_text)
    assert res_cw.format_name == "cwcheat"
    assert len(res_cw.cwcheat_games) == 2
    assert res_cw.cwcheat_games[0].serial == "ULUS-10041"
    assert res_cw.cwcheat_games[0].cheats[0].code == "0X20123456 0X00000064+0X2012345A 0X00000064"
    assert res_cw.cwcheat_games[1].cheats[0].enable is True

    # Raw text (GameShark + Game Genie)
    raw_text = (
        "Infinite Lives\n"
        "SXIOPO\n"
        "\n"
        "Max Ammo\n"
        "80050000 0063\n"
    )
    res_raw = parse_external_cheat_text(raw_text)
    assert res_raw.format_name == "raw_text"
    assert len(res_raw.cheats) == 2
    assert res_raw.cheats[0].code == "SXIOPO"

    # Merge deduplication vs replace
    existing = [CheatCode("Infinite Lives", "SXIOPO", False)]
    merged, added = merge_cheat_codes(existing, res_raw.cheats, replace=False)
    assert added == 1
    assert len(merged) == 2
    replaced, r_added = merge_cheat_codes(existing, [CheatCode("New", "AAAA", True)], replace=True)
    assert r_added == 1
    assert len(replaced) == 1 and replaced[0].desc == "New"

    # GameHacking.org search URL strips region/disc tags
    url = build_gamehacking_search_url("SoulStar (USA) (Disc 1)", "Sega - Mega-CD - Sega CD")
    assert "site%3Agamehacking.org" in url
    assert "SoulStar" in url
    assert "USA" not in url

    # DuckStationCheatsClient download_and_convert (mocked)
    ds_client = DuckStationCheatsClient(cache_dir=tmp_path / "cache")
    resp = MagicMock()
    resp.status_code = 200
    resp.content = ds_text.encode("utf-8")
    resp.raise_for_status = lambda: None
    ds_client.session.get = MagicMock(return_value=resp)
    entry = DuckStationCheatEntry("SLUS-00986.cht", "cheats", False, "SLUS-00986")
    saved, imported, skipped = ds_client.download_and_convert(
        entry, tmp_path / "cheats", local_filename="Game.cht"
    )
    assert saved == tmp_path / "cheats" / "Sony - PlayStation" / "Game.cht"
    assert imported == 3 and skipped == 1
    assert len(parse_cht(saved).cheats) == 3

    # CwCheatDatabaseClient export_game_to_cht
    cw_client = CwCheatDatabaseClient(cache_dir=tmp_path / "cache")
    cw_saved = cw_client.export_game_to_cht(res_cw.cwcheat_games[1], tmp_path / "cheats")
    assert cw_saved.is_file()
    assert parse_cht(cw_saved).cheats[0].desc == "Max Gil"


def test_cheat_catalog_empty_state_and_import_dialog(qapp, tmp_path: Path) -> None:
    client = LibretroCheatsClient(cache_dir=tmp_path / "cache")
    dlg = CheatCatalogDialog(
        tmp_path / "cheats",
        client,
        preferred_system="Sega - Mega-CD - Sega CD",
        initial_query="SoulStar",
        ui_mode="pro",
    )
    try:
        # Simulate loaded system with 2 unrelated games -> empty state banner visible!
        dlg._cancel_remote_load()
        dlg._remote_files = ["Sonic CD (USA).cht", "Lunar (USA).cht"]
        dlg._has_loaded_source = True
        dlg._rebuild_remote_list()
        qapp.processEvents()
        assert dlg.remote_list.count() == 0
        assert dlg.remote_empty_banner.isHidden() is False
        assert dlg.btn_clear_remote_filter.isHidden() is False

        # Clearing filter hides banner and shows all 2 items
        dlg.remote_search.clear()
        qapp.processEvents()
        assert dlg.remote_list.count() == 2
        assert dlg.remote_empty_banner.isHidden() is True

        # Source combo visible in Pro, hidden in Simple
        assert dlg.source_row_widget.isHidden() is False
    finally:
        dlg.close()

    # Import dialog auto-detects DuckStation & enables Import button
    imp = CheatImportDialog(game_label="Crash Bandicoot", has_existing=True)
    try:
        imp.text_edit.setPlainText("[Lives]\nType = Gameshark\n80010000 0063\n")
        qapp.processEvents()
        assert imp.btn_import.isEnabled() is True
        imp._on_accept()
        assert len(imp.imported_codes) == 1
        assert imp.format_name == "duckstation"
        assert imp.replace_mode is False

        # Dropping a local .cht file onto text_edit loads its contents instead of file:/// URL
        dropped_cht = tmp_path / "gh_export.cht"
        dropped_cht.write_text(
            'cheats = 1\ncheat0_desc = "Infinite Health"\ncheat0_code = "00D8-0A28"\ncheat0_enable = false\n',
            encoding="utf-8",
        )
        imp.text_edit.file_dropped.emit(dropped_cht)
        qapp.processEvents()
        assert "file:///" not in imp.text_edit.toPlainText()
        assert imp.btn_import.isEnabled() is True
        assert imp._last_result.format_name == "libretro"
        assert len(imp._last_result.cheats) == 1
    finally:
        imp.close()


def test_cheat_panel_initial_playlist_selects_first_not_all_local(qapp, tmp_path: Path) -> None:
    """In Pro mode, initial set_playlists() must select the first playlist, not '__all_local__'."""
    ra = tmp_path / "ra"
    (ra / "cheats" / "Sony - PlayStation").mkdir(parents=True)
    save_cht(
        CheatFile(
            ra / "cheats" / "Sony - PlayStation" / "Crash.cht",
            "Sony - PlayStation",
            "Crash",
            [CheatCode("Lives", "8001", False)],
        )
    )
    pl_atari = PlaylistInfo(
        name="Atari - 2600",
        file_path=ra / "playlists" / "Atari - 2600.lpl",
        games=[_game("Adventure (USA)", "/roms/adv.a26", "Atari - 2600")],
    )
    pl_psx = PlaylistInfo(
        name="Sony - PlayStation",
        file_path=ra / "playlists" / "Sony - PlayStation.lpl",
        games=[_game("Crash", "/roms/crash.chd", "Sony - PlayStation")],
    )

    cfg = AppConfig(retroarch_dir=str(ra), ui_mode="pro")
    panel = CheatPanel(cfg)
    try:
        # Before playlists arrive, Pro mode only has __all_local__
        assert panel._is_all_local_mode() is True
        # Once playlists arrive, the first real playlist must be selected
        panel.set_playlists([pl_atari, pl_psx])
        assert panel._is_all_local_mode() is False
        assert panel.playlist_combo.currentData() == "Atari - 2600"
    finally:
        panel.shutdown_workers()
        panel.close()
