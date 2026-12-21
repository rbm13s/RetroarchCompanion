"""Tests for Playlist Manager backend and PlaylistPanel UI."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from retroarch_companion.config import AppConfig
from retroarch_companion.playlist_manager import (
    analyze_playlist_health,
    bulk_replace_path_prefix,
    bulk_set_core,
    create_empty_playlist,
    deduplicate_playlist_items,
    delete_playlist,
    detect_cores_path_prefix,
    discover_installed_cores,
    load_playlist_document,
    rename_playlist_item,
    save_playlist_document,
    scan_rom_directory,
    sort_playlist_items,
)
from retroarch_companion.playlist_parser import parse_playlist
from retroarch_companion.ui.playlist_panel import PlaylistPanel, _EditPlaylistItemDialog

_QAPP: QApplication | None = None


def _qapp() -> QApplication:
    global _QAPP
    inst = QApplication.instance()
    if inst is None:
        _QAPP = QApplication(sys.argv)
        return _QAPP
    _QAPP = inst  # type: ignore[assignment]
    return _QAPP


def test_playlist_document_roundtrip_preserves_extra_and_converts_legacy(tmp_path: Path) -> None:
    lpl = tmp_path / "playlists" / "Sony - PlayStation.lpl"
    lpl.parent.mkdir(parents=True)
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_path": "/media/cores/swanstation_libretro.so",
                "default_core_name": "SwanStation",
                "custom_top_field": "preserve_me",
                "items": [
                    {
                        "path": "/media/Games/Doom.chd",
                        "label": "Doom",
                        "core_path": "DETECT",
                        "core_name": "DETECT",
                        "crc32": "ABCD1234|crc",
                        "db_name": "Sony - PlayStation.lpl",
                        "custom_item_key": 42,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    doc = load_playlist_document(lpl)
    assert doc.extra == {"custom_top_field": "preserve_me"}
    assert doc.items[0].extra == {"custom_item_key": 42}
    save_playlist_document(doc)
    raw_saved = json.loads(lpl.read_text(encoding="utf-8"))
    assert raw_saved["custom_top_field"] == "preserve_me"
    assert raw_saved["items"][0]["custom_item_key"] == 42

    # Legacy 6-line -> JSON conversion
    legacy = tmp_path / "playlists" / "Legacy.lpl"
    legacy.write_text(
        "/roms/Mario.nes\nSuper Mario Bros.\nDETECT\nDETECT\n\nNintendo.lpl\n",
        encoding="utf-8",
    )
    leg_doc = load_playlist_document(legacy)
    assert leg_doc.format_kind == "legacy"
    save_playlist_document(leg_doc)
    assert leg_doc.format_kind == "json"
    assert len(parse_playlist(legacy)) == 1


def test_rename_sync_thumbs_prefix_sort_dedupe_scan_and_health(tmp_path: Path) -> None:
    ra = tmp_path / "ra"
    pl_dir = ra / "playlists"
    (ra / "cores").mkdir(parents=True)
    (ra / "cores" / "pcsx_rearmed_libretro.dll").write_bytes(b"dll")
    pl_dir.mkdir(parents=True)

    # Setup ROMs with .cue + referenced .bin + standalone .chd
    roms = tmp_path / "roms"
    roms.mkdir()
    (roms / "Alundra.cue").write_text('FILE "Alundra (Track 1).bin" BINARY\n', encoding="utf-8")
    (roms / "Alundra (Track 1).bin").write_bytes(b"bin")
    (roms / "Doom.chd").write_bytes(b"chd")

    scanned = scan_rom_directory(roms)
    assert [r.label for r in scanned] == ["Alundra", "Doom"]

    doc = create_empty_playlist(pl_dir, "PSX")
    doc.items.extend(scanned)
    # Add duplicate + broken core + missing local ROM
    doc.items.append(scanned[0])
    doc.items.append(
        type(scanned[0])(
            path=str(roms / "Missing.chd"),
            label="Missing",
            core_path="C:\\RA\\cores\\gone.dll",
            core_name="Gone",
        )
    )
    # Console-only ROM path must NOT be falsely flagged as missing local ROM
    doc.items.append(
        type(scanned[0])(
            path="ux0:/roms/psx/ConsoleGame.chd",
            label="ConsoleGame",
            core_path="pcsx_rearmed_libretro.dll",
            core_name="PCSX",
        )
    )

    health = analyze_playlist_health(doc, ra)
    assert health.duplicate_indices == {2}
    assert health.broken_core_indices == {3}
    assert health.missing_rom_indices == {3}

    assert deduplicate_playlist_items(doc) == 1

    # Sync thumbnail rename
    snap_dir = ra / "thumbnails" / "PSX" / "Named_Snaps"
    snap_dir.mkdir(parents=True)
    (snap_dir / "Doom.png").write_bytes(b"png")
    ok, thumbs_renamed = rename_playlist_item(
        doc, 1, "Doom: Special", retroarch_dir=ra, sync_thumbnails=True
    )
    assert ok is True
    assert thumbs_renamed == 1
    assert (snap_dir / "Doom_ Special.png").is_file()

    # Prefix replacement + POSIX slashes
    changed = bulk_replace_path_prefix(doc, str(roms), "/media/PSX", slash_mode="posix")
    assert changed >= 2
    assert doc.items[0].path == "/media/PSX/Alundra.cue"

    assert sort_playlist_items(doc, by="label", descending=True) is True
    assert bulk_set_core(doc, "/media/cores/pcsx_rearmed_libretro.dll", "PCSX", update_items=True) >= 1

    bak = delete_playlist(doc.file_path, backup_dir=tmp_path / "bak")
    assert bak is not None and bak.is_file()
    assert not doc.file_path.exists()


def test_bulk_replace_path_prefix_requires_directory_boundary(tmp_path: Path) -> None:
    from retroarch_companion.playlist_manager import PlaylistItemRecord

    doc = create_empty_playlist(tmp_path, "Prefix")
    doc.items = [
        PlaylistItemRecord(path="C:/ROM/Game.zip", label="Game"),
        PlaylistItemRecord(path="C:/ROMs/Other.zip", label="Other"),
    ]

    changed = bulk_replace_path_prefix(doc, "C:/ROM", "/new", slash_mode="posix")

    assert changed == 1
    assert doc.items[0].path == "/new/Game.zip"
    assert doc.items[1].path == "C:/ROMs/Other.zip"


def test_rename_thumbnail_count_excludes_existing_destination(tmp_path: Path) -> None:
    ra = tmp_path / "ra"
    snap_dir = ra / "thumbnails" / "PSX" / "Named_Snaps"
    snap_dir.mkdir(parents=True)
    (snap_dir / "Old.png").write_bytes(b"old")
    (snap_dir / "New.png").write_bytes(b"new")

    from retroarch_companion.playlist_manager import sync_renamed_thumbnails

    renamed = sync_renamed_thumbnails(ra, "PSX", "Old", "New")

    assert renamed == 0
    assert (snap_dir / "Old.png").is_file()
    assert (snap_dir / "New.png").read_bytes() == b"new"


def test_playlist_panel_headless_workflow(tmp_path: Path) -> None:
    _qapp()
    ra = tmp_path / "ra"
    (ra / "playlists").mkdir(parents=True)
    (ra / "cores").mkdir(parents=True)
    (ra / "cores" / "snes9x_libretro.dll").write_bytes(b"core")
    lpl = ra / "playlists" / "SNES.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_path": "snes9x_libretro.dll",
                "default_core_name": "Snes9x",
                "items": [
                    {"path": "ux0:/roms/Zelda.sfc", "label": "Zelda", "core_path": "DETECT", "core_name": "DETECT"},
                    {"path": "ux0:/roms/Mario.sfc", "label": "Mario", "core_path": "DETECT", "core_name": "DETECT"},
                ],
            }
        ),
        encoding="utf-8",
    )

    cfg = AppConfig(retroarch_dir=str(ra))
    from retroarch_companion.playlist_parser import parse_playlist
    from retroarch_companion.models import PlaylistInfo

    pl = PlaylistInfo(name="SNES", file_path=lpl, games=parse_playlist(lpl))
    panel = PlaylistPanel(cfg)
    panel.set_playlists([pl])

    assert panel.table.rowCount() == 2
    panel._on_sort_items()
    assert panel.table.item(0, 1).text() == "Mario"
    assert panel.btn_save.isEnabled() is True
    panel._on_save_playlist()
    assert panel.btn_save.isEnabled() is False
    panel.close()


def test_mainwindow_switch_all_tabs_including_playlists(tmp_path: Path) -> None:
    app = _qapp()
    ra = tmp_path / "ra"
    (ra / "playlists").mkdir(parents=True)
    (ra / "cores").mkdir(parents=True)
    (ra / "retroarch.cfg").write_text('video_driver = "gl"\n', encoding="utf-8")
    lpl = ra / "playlists" / "SNES.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "items": [
                    {
                        "path": "/roms/Mario.sfc",
                        "label": "Mario",
                        "core_path": "DETECT",
                        "core_name": "DETECT",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    from retroarch_companion.ui.main_window import MainWindow

    cfg = AppConfig(retroarch_dir=str(ra))
    win = MainWindow(config=cfg)
    try:
        assert win.mode_tabs.count() == 7
        for idx in (0, 1, 2, 3, 4, 5, 6):
            win.mode_tabs.setCurrentIndex(idx)
            app.processEvents()
        assert win.playlist_panel._doc is not None
        assert win.playlist_panel.table.rowCount() == 1
    finally:
        win.close()
        app.processEvents()


def test_discover_installed_cores_and_unified_core_selectors(tmp_path: Path) -> None:
    _qapp()
    ra = tmp_path / "ra"
    (ra / "cores").mkdir(parents=True)
    (ra / "info").mkdir(parents=True)
    (ra / "playlists").mkdir(parents=True)
    (ra / "retroboot").mkdir(parents=True)

    (ra / "cores" / "fbneo_libretro.so").write_bytes(b"core")
    (ra / "cores" / "pcsx_rearmed_libretro.so").write_bytes(b"core")
    (ra / "cores" / "snes9x_libretro.so").write_bytes(b"core")

    (ra / "info" / "fbneo_libretro.info").write_text(
        'display_name = "Arcade (FinalBurn Neo)"\ncorename = "FinalBurn Neo"\n',
        encoding="utf-8",
    )
    (ra / "info" / "pcsx_rearmed_libretro.info").write_text(
        'corename = "PCSX-ReARMed"\n',
        encoding="utf-8",
    )

    # Retroboot fallback prefix
    assert detect_cores_path_prefix(ra) == "/media/retroarch/cores/"

    cores = discover_installed_cores(ra, path_prefix="/media/retroarch/cores/")
    assert [c.filename for c in cores] == [
        "fbneo_libretro.so",
        "pcsx_rearmed_libretro.so",
        "snes9x_libretro.so",
    ]
    assert cores[0].display_name == "Arcade (FinalBurn Neo)"
    assert cores[0].core_path == "/media/retroarch/cores/fbneo_libretro.so"
    assert cores[1].display_name == "PCSX-ReARMed"
    assert cores[2].display_name == "snes9x_libretro"

    lpl = ra / "playlists" / "Arcade.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_path": "/media/retroarch/cores/fbneo_libretro.so",
                "default_core_name": "Arcade (FinalBurn Neo)",
                "items": [
                    {
                        "path": "/media/roms/avsp.zip",
                        "label": "Alien vs Predator",
                        "core_path": "DETECT",
                        "core_name": "DETECT",
                    },
                    {
                        "path": "/media/roms/dino.zip",
                        "label": "Cadillacs",
                        "core_path": "DETECT",
                        "core_name": "DETECT",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    from retroarch_companion.models import PlaylistInfo

    cfg = AppConfig(retroarch_dir=str(ra))
    pl = PlaylistInfo(name="Arcade", file_path=lpl, games=parse_playlist(lpl))
    panel = PlaylistPanel(cfg)
    try:
        panel.set_playlists([pl])
        assert panel.def_core_combo.currentData() == (
            "/media/retroarch/cores/fbneo_libretro.so",
            "Arcade (FinalBurn Neo)",
        )

        # Switch default core cleanly in one dropdown
        snes_idx = next(
            i
            for i in range(panel.def_core_combo.count())
            if panel.def_core_combo.itemData(i)
            == ("/media/retroarch/cores/snes9x_libretro.so", "snes9x_libretro")
        )
        panel.def_core_combo.setCurrentIndex(snes_idx)
        assert panel._doc is not None
        assert panel._doc.default_core_path == "/media/retroarch/cores/snes9x_libretro.so"
        assert panel._doc.default_core_name == "snes9x_libretro"
        assert panel.btn_save.isEnabled() is True

        # Assign core to a specific game via row dropdown
        panel.table.selectRow(0)
        pcsx_item_idx = next(
            i
            for i in range(panel.item_core_combo.count())
            if panel.item_core_combo.itemData(i)
            == ("/media/retroarch/cores/pcsx_rearmed_libretro.so", "PCSX-ReARMed")
        )
        panel.item_core_combo.setCurrentIndex(pcsx_item_idx)
        panel._on_set_selected_items_core()
        assert panel._doc.items[0].core_path == "/media/retroarch/cores/pcsx_rearmed_libretro.so"
        assert panel._doc.items[0].core_name == "PCSX-ReARMed"
        assert "PCSX-ReARMed" in panel.table.item(0, 3).text()

        # Edit dialog uses unified core dropdown
        dlg = _EditPlaylistItemDialog(panel._doc.items[0], panel._installed_cores)
        assert dlg.selected_core() == (
            "/media/retroarch/cores/pcsx_rearmed_libretro.so",
            "PCSX-ReARMed",
        )
        dlg.close()
    finally:
        panel.close()


def test_destructive_actions_require_confirmation(tmp_path: Path, monkeypatch) -> None:
    """All destructive UI handlers prompt via QMessageBox.question defaulting to No."""
    from PyQt6.QtWidgets import QMessageBox

    from retroarch_companion.libretro_client import LibretroClient
    from retroarch_companion.models import PlaylistInfo
    from retroarch_companion.ui.main_window import MainWindow
    from retroarch_companion.ui.playlist_panel import PlaylistPanel
    from retroarch_companion.ui.settings_dialog import SettingsDialog
    from retroarch_companion.ui.shader_panel import ShaderPanel

    _app = QApplication.instance() or QApplication(sys.argv)
    ra = tmp_path / "retroarch"
    (ra / "playlists").mkdir(parents=True)
    core_cfg_dir = ra / "config" / "Snes9x"
    core_cfg_dir.mkdir(parents=True)
    (ra / "retroarch.cfg").write_text('video_shader_enable = "true"\n', encoding="utf-8")
    core_cfg = core_cfg_dir / "Snes9x.cfg"
    core_cfg.write_text('video_shader_enable = "false"\n', encoding="utf-8")
    core_preset = core_cfg_dir / "Snes9x.slangp"
    core_preset.write_text("shaders = 0\n", encoding="utf-8")

    lpl = ra / "playlists" / "Test.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "items": [
                    {
                        "path": "/roms/game1.zip",
                        "label": "Game One",
                        "core_path": "DETECT",
                        "core_name": "DETECT",
                    },
                    {
                        "path": "/roms/game1.zip",
                        "label": "Game One",
                        "core_path": "DETECT",
                        "core_name": "DETECT",
                    },
                    {
                        "path": "/roms/game2.zip",
                        "label": "Game Two",
                        "core_path": "DETECT",
                        "core_name": "DETECT",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    orig_save = AppConfig.save
    monkeypatch.setattr(
        AppConfig,
        "save",
        lambda self, path=tmp_path / "config.json": orig_save(self, path),
    )

    prompts: list[tuple[str, object, object]] = []
    answer = [QMessageBox.StandardButton.No]

    def fake_question(parent, title, text, buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, defaultButton=QMessageBox.StandardButton.No):
        prompts.append((title, buttons, defaultButton))
        return answer[0]

    monkeypatch.setattr(QMessageBox, "question", staticmethod(fake_question))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **kw: QMessageBox.StandardButton.Ok))

    cfg = AppConfig(
        retroarch_dir=str(ra),
        repo_overrides={"Test": "Test_Repo"},
        manual_matches={"Test": {"Game One": "Game One (USA)"}},
    )
    pl = PlaylistInfo(name="Test", file_path=lpl, games=parse_playlist(lpl))

    # 1. PlaylistPanel destructive actions
    pl_panel = PlaylistPanel(cfg)
    try:
        pl_panel.set_playlists([pl])
        assert pl_panel._doc is not None and len(pl_panel._doc.items) == 3

        # Decline remove selected
        answer[0] = QMessageBox.StandardButton.No
        pl_panel.table.selectRow(2)
        pl_panel._on_remove_selected()
        assert len(pl_panel._doc.items) == 3

        # Confirm remove selected
        answer[0] = QMessageBox.StandardButton.Yes
        pl_panel._on_remove_selected()
        assert len(pl_panel._doc.items) == 2

        # Decline deduplicate
        answer[0] = QMessageBox.StandardButton.No
        pl_panel._on_deduplicate()
        assert len(pl_panel._doc.items) == 2

        # Confirm deduplicate
        answer[0] = QMessageBox.StandardButton.Yes
        pl_panel._on_deduplicate()
        assert len(pl_panel._doc.items) == 1

        # Decline revert when dirty, then confirm revert
        assert pl_panel._dirty is True
        answer[0] = QMessageBox.StandardButton.No
        pl_panel._on_revert_playlist()
        assert pl_panel._dirty is True and len(pl_panel._doc.items) == 1

        answer[0] = QMessageBox.StandardButton.Yes
        pl_panel._on_revert_playlist()
        assert pl_panel._dirty is False and len(pl_panel._doc.items) == 3

        # Decline delete playlist, then confirm delete playlist
        answer[0] = QMessageBox.StandardButton.No
        pl_panel._on_delete_playlist()
        assert lpl.exists()

        answer[0] = QMessageBox.StandardButton.Yes
        pl_panel._on_delete_playlist()
        assert not lpl.exists()
    finally:
        pl_panel.close()

    # Recreate playlist for MainWindow test
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "items": [
                    {
                        "path": "/roms/game1.zip",
                        "label": "Game One",
                        "core_path": "DETECT",
                        "core_name": "DETECT",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    # 2. ShaderPanel destructive actions
    sh_panel = ShaderPanel(cfg)
    try:
        sh_panel.refresh_shaders()
        import time

        for _ in range(200):
            _app.processEvents()
            if sh_panel._scan_worker is None and sh_panel._core_rows:
                break
            time.sleep(0.01)
        assert len(sh_panel._core_rows) >= 1
        row_idx = next(i for i, r in enumerate(sh_panel._core_rows) if r.core_dir == "Snes9x")
        sh_panel.cores_table.selectRow(row_idx)

        answer[0] = QMessageBox.StandardButton.No
        sh_panel._on_set_core_override(None)
        assert "video_shader_enable" in core_cfg.read_text(encoding="utf-8")
        sh_panel._on_remove_core_preset()
        assert core_preset.exists()

        answer[0] = QMessageBox.StandardButton.Yes
        sh_panel._on_set_core_override(None)
        assert "video_shader_enable" not in core_cfg.read_text(encoding="utf-8")
        for _ in range(200):
            _app.processEvents()
            if sh_panel._scan_worker is None:
                break
            time.sleep(0.01)
        row_idx = next(i for i, r in enumerate(sh_panel._core_rows) if r.core_dir == "Snes9x")
        sh_panel.cores_table.selectRow(row_idx)
        sh_panel._on_remove_core_preset()
        assert not core_preset.exists()
        for _ in range(200):
            _app.processEvents()
            if sh_panel._scan_worker is None:
                break
            time.sleep(0.01)
    finally:
        sh_panel.close()

    # 3. SettingsDialog destructive actions
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    cache_file = cache_dir / "org_repos.json"
    cache_file.write_text("[]", encoding="utf-8")
    client = LibretroClient(cache_dir=cache_dir)
    s_dlg = SettingsDialog(cfg, client)
    try:
        initial_rows = s_dlg.mapping_table.rowCount()
        assert initial_rows >= 1
        s_dlg.mapping_table.selectRow(0)

        answer[0] = QMessageBox.StandardButton.No
        s_dlg._remove_mapping_row()
        assert s_dlg.mapping_table.rowCount() == initial_rows
        s_dlg._clear_cache()
        assert cache_file.exists()

        answer[0] = QMessageBox.StandardButton.Yes
        s_dlg._remove_mapping_row()
        assert s_dlg.mapping_table.rowCount() == initial_rows - 1
        s_dlg._clear_cache()
        assert not cache_file.exists()
    finally:
        s_dlg.close()

    # 4. MainWindow._reset_manual_match
    win = MainWindow(config=cfg)
    try:
        assert win.games_table.rowCount() == 1
        win.games_table.selectRow(0)

        answer[0] = QMessageBox.StandardButton.No
        win._reset_manual_match()
        assert cfg.get_manual_match("Test", "Game One") == "Game One (USA)"

        answer[0] = QMessageBox.StandardButton.Yes
        win._reset_manual_match()
        assert cfg.get_manual_match("Test", "Game One") is None
    finally:
        win.close()

    assert prompts, "Expected confirmation prompts to be triggered"
    for _title, buttons, default_btn in prompts:
        assert buttons == (QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        assert default_btn == QMessageBox.StandardButton.No


def test_infer_playlist_rom_prefix_and_map_paths(tmp_path: Path) -> None:
    from retroarch_companion.playlist_manager import (
        PlaylistItemRecord,
        infer_playlist_rom_prefix,
        map_local_rom_to_playlist_path,
    )

    ra_dir = tmp_path / "retroarch"
    dc_dir = tmp_path / "roms" / "dreamcast"
    games_dir = tmp_path / "Games" / "Alundra"
    ra_dir.mkdir(parents=True)
    dc_dir.mkdir(parents=True)
    games_dir.mkdir(parents=True)

    # PSC profile maps /roms/dreamcast -> /media/roms/dreamcast and /Games/Alundra -> /media/Games/Alundra
    assert (
        infer_playlist_rom_prefix(
            dc_dir, ra_dir, profile_platform="psc", profile_roms_prefix="/media/roms"
        )
        == "/media/roms/dreamcast"
    )
    assert (
        infer_playlist_rom_prefix(
            games_dir, ra_dir, profile_platform="psc", profile_roms_prefix="/media/roms"
        )
        == "/media/Games/Alundra"
    )
    assert (
        map_local_rom_to_playlist_path(
            dc_dir / "Crazy Taxi (USA).chd",
            ra_dir,
            profile_platform="psc",
            profile_roms_prefix="/media/roms",
        )
        == "/media/roms/dreamcast/Crazy Taxi (USA).chd"
    )

    # Switch & Vita profiles use their own prefixes
    assert (
        infer_playlist_rom_prefix(
            dc_dir, ra_dir, profile_platform="switch", profile_roms_prefix="/roms"
        )
        == "/roms/dreamcast"
    )
    assert (
        infer_playlist_rom_prefix(
            dc_dir, ra_dir, profile_platform="vita", profile_roms_prefix="ux0:/roms"
        )
        == "ux0:/roms/dreamcast"
    )

    # PC profile preserves local filesystem paths
    assert (
        infer_playlist_rom_prefix(
            dc_dir, ra_dir, profile_platform="pc", profile_roms_prefix="C:/ROMs"
        )
        == ""
    )
    assert map_local_rom_to_playlist_path(
        dc_dir / "Crazy Taxi (USA).chd", ra_dir, profile_platform="pc"
    ) == str(dc_dir / "Crazy Taxi (USA).chd")

    # Manual mode infers /media/roms prefix when existing items already use it
    existing = [PlaylistItemRecord(path="/media/roms/dreamcast/Cannon Spike (USA).cdi", label="Cannon Spike (USA)")]
    assert infer_playlist_rom_prefix(dc_dir, ra_dir, existing_items=existing) == "/media/roms/dreamcast"


def test_playlist_panel_revert_after_adding_items_and_scan_uses_psc_prefix(
    tmp_path: Path, monkeypatch
) -> None:
    from PyQt6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
    from retroarch_companion.models import PlaylistInfo
    from retroarch_companion.playlist_manager import PlaylistItemRecord
    from retroarch_companion.profile_manager import DeviceProfile, profiles_to_config

    app = _qapp()
    ra = tmp_path / "retroarch"
    (ra / "playlists").mkdir(parents=True)
    dc_dir = tmp_path / "roms" / "dreamcast"
    dc_dir.mkdir(parents=True)
    (dc_dir / "Cannon Spike (USA).cdi").write_bytes(b"cdi")
    (dc_dir / "Crazy Taxi 2 (USA).chd").write_bytes(b"chd")

    lpl = ra / "playlists" / "Sega - Dreamcast.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "items": [
                    {
                        "path": "/media/roms/dreamcast/Cannon Spike (USA).cdi",
                        "label": "Cannon Spike (USA)",
                        "core_path": "DETECT",
                        "core_name": "DETECT",
                    },
                    {
                        "path": "/media/roms/dreamcast/SoulCalibur (USA).cdi",
                        "label": "SoulCalibur (USA)",
                        "core_path": "DETECT",
                        "core_name": "DETECT",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    cfg = AppConfig(retroarch_dir=str(ra))
    profiles_to_config(
        cfg,
        [DeviceProfile("PSClassic", str(ra), "psc", "/media/roms", "/media/retroarch/cores", ".so", True)],
        "PSClassic",
    )
    pl = PlaylistInfo("Sega - Dreamcast", lpl, parse_playlist(lpl))
    panel = PlaylistPanel(cfg)
    try:
        panel.set_playlists([pl])
        assert panel.table.rowCount() == 2

        # 1. Regression: reverting after unsaved additions with the LAST added row selected must NOT crash
        assert panel._doc is not None
        for i in range(5):
            panel._doc.items.append(
                PlaylistItemRecord(path=f"/media/roms/dreamcast/Extra {i}.chd", label=f"Extra {i}")
            )
        panel._mark_dirty(True)
        panel._rebuild_table()
        assert panel.table.rowCount() == 7
        panel.table.selectRow(6)
        app.processEvents()

        monkeypatch.setattr(
            QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
        )
        panel._on_revert_playlist()
        assert panel._dirty is False
        assert panel.table.rowCount() == 2

        # 2. Scan folder pre-fills console-relative prefix from PSC profile and deduplicates existing entries
        captured_defaults: list[str] = []
        monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(dc_dir)))

        from PyQt6.QtWidgets import QDialog
        from retroarch_companion.ui.playlist_panel import _ScanRomDirDialog

        class _AcceptScanDlg(_ScanRomDirDialog):
            def exec(self) -> int:
                captured_defaults.append(self.prefix_edit.text())
                return QDialog.DialogCode.Accepted

        monkeypatch.setattr("retroarch_companion.ui.playlist_panel._ScanRomDirDialog", _AcceptScanDlg)
        monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))

        panel._on_scan_rom_dir()
        assert captured_defaults == ["/media/roms/dreamcast"]
        paths = [it.path for it in panel._doc.items]
        assert paths == [
            "/media/roms/dreamcast/Cannon Spike (USA).cdi",
            "/media/roms/dreamcast/SoulCalibur (USA).cdi",
            "/media/roms/dreamcast/Crazy Taxi 2 (USA).chd",
        ]
    finally:
        panel.close()


def test_infer_local_rom_browse_dir_flat_subfolders_and_panel(tmp_path: Path) -> None:
    from retroarch_companion.models import PlaylistInfo
    from retroarch_companion.playlist_manager import (
        PlaylistDocument,
        PlaylistItemRecord,
        infer_local_rom_browse_dir,
    )
    from retroarch_companion.ui.playlist_panel import PlaylistPanel

    _app = QApplication.instance() or QApplication(sys.argv)
    ra = tmp_path / "retroarch"
    (ra / "playlists").mkdir(parents=True)
    snes_dir = tmp_path / "roms" / "snes"
    snes_dir.mkdir(parents=True)
    (snes_dir / "Game1.zip").write_bytes(b"1")
    (snes_dir / "Game2.zip").write_bytes(b"2")

    games_root = tmp_path / "Games"
    (games_root / "Crash").mkdir(parents=True)
    (games_root / "Tekken").mkdir(parents=True)
    (games_root / "Crash" / "Crash.cue").write_text("FILE", encoding="utf-8")
    (games_root / "Tekken" / "Tekken.cue").write_text("FILE", encoding="utf-8")

    # 1. Flat console-prefixed playlist -> infers snes_dir
    lpl_snes = ra / "playlists" / "SNES.lpl"
    lpl_snes.write_text(
        json.dumps(
            {
                "version": "1.5",
                "items": [
                    {"path": "/media/roms/snes/Game1.zip#Game1.sfc", "label": "Game1"},
                    {"path": "/media/roms/snes/Game2.zip#Game2.sfc", "label": "Game2"},
                ],
            }
        ),
        encoding="utf-8",
    )
    pl_snes = PlaylistInfo("SNES", lpl_snes, parse_playlist(lpl_snes))

    # 2. Per-game subfolder playlist -> infers common Games parent folder
    doc_sub = PlaylistDocument(
        name="AutoBleem",
        file_path=ra / "playlists" / "AutoBleem.lpl",
        items=[
            PlaylistItemRecord(path="/media/Games/Crash/Crash.cue", label="Crash"),
            PlaylistItemRecord(path="/media/Games/Tekken/Tekken.cue", label="Tekken"),
        ],
    )
    assert infer_local_rom_browse_dir(doc_sub, ra) == games_root

    # 3. Empty playlist -> falls back to <usb>/roms
    lpl_empty = ra / "playlists" / "Empty.lpl"
    lpl_empty.write_text('{"version": "1.5", "items": []}', encoding="utf-8")
    pl_empty = PlaylistInfo("Empty", lpl_empty, parse_playlist(lpl_empty))

    cfg = AppConfig(retroarch_dir=str(ra))
    panel = PlaylistPanel(cfg)
    try:
        panel.set_playlists([pl_snes, pl_empty])
        assert panel._default_rom_browse_dir() == str(snes_dir)
        panel.playlist_combo.setCurrentIndex(1)
        assert panel._default_rom_browse_dir() == str(tmp_path / "roms")
    finally:
        panel.close()


def test_scan_inside_archives_update_existing_and_remove_missing(tmp_path: Path) -> None:
    import re
    import zipfile
    from retroarch_companion.i18n import get_language, set_language
    from retroarch_companion.playlist_manager import (
        PlaylistDocument,
        PlaylistItemRecord,
        merge_scanned_playlist_items,
    )
    from retroarch_companion.ui.playlist_panel import _ScanRomDirDialog

    _app = QApplication.instance() or QApplication(sys.argv)
    ra = tmp_path / "retroarch"
    (ra / "playlists").mkdir(parents=True)
    snes_dir = tmp_path / "roms" / "snes"
    snes_dir.mkdir(parents=True)

    # 1. SNES .zip archives containing .sfc ROMs
    with zipfile.ZipFile(snes_dir / "ActRaiser (USA).zip", "w") as zf:
        zf.writestr("ActRaiser (USA).sfc", b"ACTRAISER_ROM_BYTES")
    with zipfile.ZipFile(snes_dir / "Alien vs Predator (USA).zip", "w") as zf:
        zf.writestr("Alien vs Predator (USA).sfc", b"AVP_ROM_BYTES")
    # 2. Arcade-style zip (.bin / .rom) should stay as bare .zip (not split into .bin!)
    with zipfile.ZipFile(snes_dir / "mslug.zip", "w") as zf:
        zf.writestr("201-p1.bin", b"P1_DATA")
        zf.writestr("201-s1.rom", b"S1_DATA")

    scanned = scan_rom_directory(
        snes_dir,
        path_prefix_override="/media/roms/snes",
        core_path="/media/retroarch/cores/km_snes9x_libretro.so",
        core_name="Nintendo - SNES",
        db_name="Nintendo - Super Nintendo Entertainment System.lpl",
        scan_inside_archives=True,
    )
    by_path = {r.path: r for r in scanned}
    assert "/media/roms/snes/ActRaiser (USA).zip#ActRaiser (USA).sfc" in by_path
    assert by_path["/media/roms/snes/ActRaiser (USA).zip#ActRaiser (USA).sfc"].crc32.endswith("|crc")
    assert "/media/roms/snes/Alien vs Predator (USA).zip#Alien vs Predator (USA).sfc" in by_path
    assert "/media/roms/snes/mslug.zip" in by_path

    # Pre-existing playlist with: bare zip, duplicate (bare + inner), and missing entry
    doc = PlaylistDocument(
        name="Nintendo - Super Nintendo Entertainment System",
        file_path=ra / "playlists" / "Nintendo - Super Nintendo Entertainment System.lpl",
        items=[
            PlaylistItemRecord(path="/media/roms/snes/ActRaiser (USA).zip", label="ActRaiser (USA)"),
            PlaylistItemRecord(path="/media/roms/snes/Alien vs Predator (USA).zip", label="Alien vs Predator (USA)"),
            PlaylistItemRecord(
                path="/media/roms/snes/Alien vs Predator (USA).zip#Alien vs Predator (USA).sfc",
                label="Alien vs Predator (USA)",
            ),
            PlaylistItemRecord(
                path="/media/roms/snes/DeletedGame (USA).zip#DeletedGame (USA).sfc",
                label="DeletedGame (USA)",
            ),
        ],
    )

    res = merge_scanned_playlist_items(
        doc,
        scanned,
        retroarch_dir=ra,
        scanned_dir=snes_dir,
        prefix_override="/media/roms/snes",
        update_existing=True,
        remove_missing=True,
    )
    assert res.added == 1  # mslug.zip
    assert res.updated == 2  # ActRaiser upgraded to #, Alien# updated with crc/core/db_name
    assert res.removed == 2  # redundant Alien bare zip + DeletedGame
    paths = [it.path for it in doc.items]
    assert paths == [
        "/media/roms/snes/ActRaiser (USA).zip#ActRaiser (USA).sfc",
        "/media/roms/snes/Alien vs Predator (USA).zip#Alien vs Predator (USA).sfc",
        "/media/roms/snes/mslug.zip",
    ]
    assert doc.items[0].crc32.endswith("|crc")

    # Dialog defaults & English localization check
    prev_lang = get_language()
    try:
        set_language("en")
        dlg = _ScanRomDirDialog(snes_dir, "/media/roms/snes", default_scan_archives=True)
        try:
            assert dlg.chk_scan_archives.isChecked() is True
            assert dlg.chk_update_existing.isChecked() is False
            assert dlg.chk_remove_missing.isChecked() is False
            cyr = re.compile(r"[А-Яа-яЁё]")
            assert not cyr.search(dlg.windowTitle())
            assert not cyr.search(dlg.chk_scan_archives.text())
            assert not cyr.search(dlg.chk_update_existing.text())
            assert not cyr.search(dlg.chk_remove_missing.text())
        finally:
            dlg.close()
    finally:
        set_language(prev_lang)


def test_arcade_dat_parser_xml_clrmamepro_scan_and_update(tmp_path: Path, monkeypatch) -> None:
    import re
    from PyQt6.QtWidgets import QFileDialog
    from retroarch_companion.i18n import get_language, set_language
    from retroarch_companion.playlist_manager import (
        PlaylistDocument,
        PlaylistItemRecord,
        merge_scanned_playlist_items,
        parse_arcade_dat,
    )
    from retroarch_companion.ui.playlist_panel import _ScanRomDirDialog

    _app = QApplication.instance() or QApplication(sys.argv)
    ra = tmp_path / "retroarch"
    (ra / "playlists").mkdir(parents=True)
    arcade_dir = tmp_path / "roms" / "mame"
    arcade_dir.mkdir(parents=True)
    for nm in ("3wonders.zip", "mslug.zip", "homebrew.zip"):
        (arcade_dir / nm).write_bytes(b"PK")

    # 1. XML DAT (<game> and <machine> with XML entity) + cache invalidation check
    xml_dat = tmp_path / "MAME_v0.140.dat"
    xml_dat.write_text(
        '<?xml version="1.0"?>\n'
        '<datafile>\n'
        '  <game name="3wonders">\n'
        '    <description>Three Wonders (World 910520)</description>\n'
        '    <rom name="tw_01.rom" size="131072" crc="11223344"/>\n'
        '  </game>\n'
        '  <machine name="mslug">\n'
        '    <description>Metal Slug - Super Vehicle-001 &amp; Knuckles</description>\n'
        '  </machine>\n'
        '</datafile>\n',
        encoding="utf-8",
    )
    dat1 = parse_arcade_dat(xml_dat)
    dat2 = parse_arcade_dat(xml_dat)
    assert dat1 is dat2
    assert dat1["3wonders"] == "Three Wonders (World 910520)"
    assert dat1["mslug"] == "Metal Slug - Super Vehicle-001 & Knuckles"

    # Rewriting invalidates cache
    xml_dat.write_text(
        '<datafile><game name="3wonders"><description>Three Wonders Updated</description></game></datafile>',
        encoding="utf-8",
    )
    dat3 = parse_arcade_dat(xml_dat)
    assert dat3 is not dat1
    assert dat3["3wonders"] == "Three Wonders Updated"

    # 2. ClrMamePro text DAT (nested rom name must NOT overwrite top-level game name!)
    cmp_dat = tmp_path / "FBNeo_cmp.dat"
    cmp_dat.write_text(
        'clrmamepro (\n  name "FBNeo"\n)\n'
        'game (\n'
        '  name 3wonders\n'
        '  description "Three Wonders (World 910520)"\n'
        '  rom ( name "tw_01.bin" size 131072 crc 11223344 )\n'
        ')\n'
        'machine (\n'
        '  name "mslug"\n'
        '  description "Metal Slug - Super Vehicle-001"\n'
        '  rom ( name "201-p1.bin" size 1048576 )\n'
        ')\n',
        encoding="utf-8",
    )
    cmp_map = parse_arcade_dat(cmp_dat)
    assert cmp_map == {
        "3wonders": "Three Wonders (World 910520)",
        "mslug": "Metal Slug - Super Vehicle-001",
    }

    # 3. scan_rom_directory + merge_scanned_playlist_items with arcade_dat_map
    scanned = scan_rom_directory(
        arcade_dir,
        path_prefix_override="/media/roms/mame",
        arcade_dat_map=cmp_map,
    )
    labels_by_path = {r.path: r.label for r in scanned}
    assert labels_by_path["/media/roms/mame/3wonders.zip"] == "Three Wonders (World 910520)"
    assert labels_by_path["/media/roms/mame/mslug.zip"] == "Metal Slug - Super Vehicle-001"
    assert labels_by_path["/media/roms/mame/homebrew.zip"] == "homebrew"

    doc = PlaylistDocument(
        name="MAME",
        file_path=ra / "playlists" / "MAME.lpl",
        items=[
            PlaylistItemRecord(path="/media/roms/mame/3wonders.zip", label="3wonders"),
            PlaylistItemRecord(path="/media/roms/mame/homebrew.zip", label="My Custom Homebrew"),
        ],
    )
    res = merge_scanned_playlist_items(
        doc,
        scanned,
        retroarch_dir=ra,
        scanned_dir=arcade_dir,
        prefix_override="/media/roms/mame",
        update_existing=True,
        arcade_dat_map=cmp_map,
    )
    assert res.added == 1  # mslug.zip
    assert res.updated == 1  # 3wonders renamed from DAT
    assert doc.items[0].label == "Three Wonders (World 910520)"
    assert doc.items[1].label == "My Custom Homebrew"  # preserved since not in DAT
    assert doc.items[2].label == "Metal Slug - Super Vehicle-001"

    # 4. AppConfig persistence & _ScanRomDirDialog localization
    cfg_path = tmp_path / "config.json"
    cfg = AppConfig(retroarch_dir=str(ra), arcade_dat_path=str(cmp_dat))
    cfg.save(cfg_path)
    assert AppConfig.load(cfg_path).arcade_dat_path == str(cmp_dat)

    prev_lang = get_language()
    try:
        set_language("en")
        saved_dat_paths: list[str] = []
        dlg = _ScanRomDirDialog(
            arcade_dir,
            "/media/roms/mame",
            default_dat_path=str(cmp_dat),
            on_dat_path_changed=saved_dat_paths.append,
        )
        try:
            assert dlg.chk_use_dat.isChecked() is False
            assert not dlg.dat_edit.isEnabled()
            assert dlg.btn_browse_dat.isEnabled() is True
            assert dlg.dat_edit.text() == str(cmp_dat)

            monkeypatch.setattr(
                QFileDialog,
                "getOpenFileName",
                staticmethod(lambda *_a, **_kw: (str(xml_dat), "")),
            )
            dlg._on_browse_dat()
            assert dlg.chk_use_dat.isChecked() is True
            assert dlg.dat_edit.isEnabled() is True
            assert dlg.dat_edit.text() == str(xml_dat)
            assert saved_dat_paths == [str(xml_dat)]

            cyr = re.compile(r"[А-Яа-яЁё]")
            assert not cyr.search(dlg.chk_use_dat.text())
        finally:
            dlg.close()
    finally:
        set_language(prev_lang)


def test_extension_filtering_and_playlist_excludes_end_to_end(tmp_path: Path, monkeypatch) -> None:
    import re
    import zipfile
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QDialog, QFileDialog, QMessageBox
    from retroarch_companion.i18n import get_language, set_language
    from retroarch_companion.playlist_manager import (
        discover_folder_extensions,
        extract_exclude_key,
        is_path_excluded,
        parse_extension_list,
    )
    from retroarch_companion.ui.playlist_panel import _ExcludedFilesDialog, _ScanRomDirDialog

    _qapp()

    # 1. Pure helpers: extension discovery, parsing, exclude keys & matching
    assert parse_extension_list("*.zip, chd;.SFC") == {".zip", ".chd", ".sfc"}
    assert extract_exclude_key("/media/roms/fba/neogeo.zip") == "neogeo.zip"
    assert extract_exclude_key("/media/roms/snes/Multi.zip#folder/bios.sfc") == "Multi.zip#bios.sfc"
    assert is_path_excluded("/media/roms/fba/NEOGEO.ZIP", ["neogeo.zip"]) is True
    assert is_path_excluded("/media/roms/snes/Multi.zip#bios.sfc", ["Multi.zip#bios.sfc"]) is True
    assert is_path_excluded("/media/roms/fba/mslug.zip", ["neogeo.zip"]) is False

    roms_dir = tmp_path / "roms" / "fba"
    roms_dir.mkdir(parents=True)
    for name in ("mslug.zip", "neogeo.zip", "qsound.zip"):
        with zipfile.ZipFile(roms_dir / name, "w") as zf:
            zf.writestr("rom.bin", b"data")
    (roms_dir / "game.chd").write_bytes(b"CHD")
    (roms_dir / "readme.txt").write_text("notes", encoding="utf-8")

    # Multi-entry archive to test inner-archive exclusion + .zip-only inner scan
    snes_dir = tmp_path / "roms" / "snes"
    snes_dir.mkdir(parents=True)
    with zipfile.ZipFile(snes_dir / "Multi.zip", "w") as zf:
        zf.writestr("bios.sfc", b"BIOS")
        zf.writestr("Super Metroid (USA).sfc", b"ROM!")

    exts = discover_folder_extensions(roms_dir)
    assert exts == [(".zip", 3), (".chd", 1), (".txt", 1)]

    chd_only = scan_rom_directory(roms_dir, extensions={".chd"})
    assert [Path(r.path).name for r in chd_only] == ["game.chd"]

    zip_inner = scan_rom_directory(
        snes_dir,
        extensions={".zip"},
        scan_inside_archives=True,
        excluded_names=["Multi.zip#bios.sfc"],
    )
    assert [r.label for r in zip_inner] == ["Super Metroid (USA)"]

    filtered_arcade = scan_rom_directory(
        roms_dir,
        extensions={".zip"},
        excluded_names=["NEOGEO.ZIP", "qsound.zip"],
    )
    assert [Path(r.path).name for r in filtered_arcade] == ["mslug.zip"]

    # 2. AppConfig playlist_excludes CRUD & round-trip on tmp config
    cfg_file = tmp_path / "config.json"
    cfg = AppConfig(retroarch_dir=str(tmp_path / "retroarch"))
    assert cfg.add_playlist_excludes("FBNeo", ["neogeo.zip", "QSOUND.ZIP", "neogeo.zip"]) == 2
    assert cfg.get_playlist_excludes("FBNeo") == ["neogeo.zip", "QSOUND.ZIP"]
    cfg.save(cfg_file)
    reloaded = AppConfig.load(cfg_file)
    assert reloaded.get_playlist_excludes("FBNeo") == ["neogeo.zip", "QSOUND.ZIP"]
    assert reloaded.remove_playlist_excludes("FBNeo", ["qsound.zip"]) == 1
    assert reloaded.get_playlist_excludes("FBNeo") == ["neogeo.zip"]
    reloaded.set_playlist_excludes("FBNeo", [])
    assert reloaded.playlist_excludes == {}

    # 3. Headless _ScanRomDirDialog extension selection & i18n check
    prev_lang = get_language()
    try:
        set_language("en")
        dlg = _ScanRomDirDialog(
            roms_dir,
            "/media/roms/fba",
            excluded_files=["neogeo.zip"],
        )
        try:
            assert dlg.ext_list.count() == 3
            items_by_ext = {
                str(dlg.ext_list.item(i).data(Qt.ItemDataRole.UserRole)): dlg.ext_list.item(i)
                for i in range(dlg.ext_list.count())
            }
            assert items_by_ext[".zip"].checkState() == Qt.CheckState.Checked
            assert items_by_ext[".chd"].checkState() == Qt.CheckState.Checked
            assert items_by_ext[".txt"].checkState() == Qt.CheckState.Unchecked
            assert dlg.selected_extensions() == {".zip", ".chd"}

            dlg.btn_ext_none.click()
            assert dlg.selected_extensions() == set()
            items_by_ext[".chd"].setCheckState(Qt.CheckState.Checked)
            dlg.extra_exts_edit.setText("*.cue")
            assert dlg.selected_extensions() == {".chd", ".cue"}
            assert not dlg.chk_apply_excludes.isHidden()
            assert dlg.chk_apply_excludes.isChecked() is True

            cyr = re.compile(r"[А-Яа-яЁё]")
            assert not cyr.search(dlg.btn_ext_rom.text())
            assert not cyr.search(dlg.btn_ext_all.text())
            assert not cyr.search(dlg.btn_ext_none.text())
            assert not cyr.search(dlg.chk_apply_excludes.text())
        finally:
            dlg.close()

        excl_dlg = _ExcludedFilesDialog("FBNeo", ["neogeo.zip", "qsound.zip"])
        try:
            assert excl_dlg.excluded_entries() == ["neogeo.zip", "qsound.zip"]
            excl_dlg.add_edit.setText("pgm.zip")
            excl_dlg._on_add()
            excl_dlg.add_edit.setText("NEOGEO.ZIP")
            excl_dlg._on_add()
            assert excl_dlg.excluded_entries() == ["neogeo.zip", "qsound.zip", "pgm.zip"]
            excl_dlg.list_widget.item(1).setSelected(True)
            excl_dlg._on_remove_selected()
            assert excl_dlg.excluded_entries() == ["neogeo.zip", "pgm.zip"]
        finally:
            excl_dlg.close()
    finally:
        set_language(prev_lang)

    # 4. PlaylistPanel workflow: exclude neogeo.zip + qsound.zip, rescan skips them, remove 1 restore on rescan
    ra = tmp_path / "retroarch"
    (ra / "playlists").mkdir(parents=True)
    lpl_path = ra / "playlists" / "FBNeo.lpl"
    lpl_path.write_text(
        json.dumps(
            {
                "version": "1.5",
                "items": [
                    {"path": "/media/roms/fba/mslug.zip", "label": "mslug"},
                    {"path": "/media/roms/fba/neogeo.zip", "label": "neogeo"},
                    {"path": "/media/roms/fba/qsound.zip", "label": "qsound"},
                ],
            }
        ),
        encoding="utf-8",
    )
    panel_cfg = AppConfig(retroarch_dir=str(ra))
    monkeypatch.setattr(panel_cfg, "save", lambda path=None: AppConfig.save(panel_cfg, path or cfg_file))

    from retroarch_companion.models import PlaylistInfo
    from retroarch_companion.playlist_parser import parse_playlist

    games = parse_playlist(lpl_path)
    panel = PlaylistPanel(panel_cfg)
    try:
        panel.set_playlists([PlaylistInfo("FBNeo", lpl_path, games, {})])
        assert panel.table.rowCount() == 3

        panel.table.selectRow(1)
        # Multi-select rows 1 and 2 (neogeo.zip, qsound.zip)
        from PyQt6.QtCore import QItemSelectionModel

        sel_model = panel.table.selectionModel()
        sel_model.select(
            panel.table.model().index(2, 0),
            QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
        )
        panel._on_exclude_selected()

        assert [it.label for it in panel._doc.items] == ["mslug"]
        assert panel_cfg.get_playlist_excludes("FBNeo") == ["neogeo.zip", "qsound.zip"]
        assert "(2)" in panel.btn_excludes.text()

        # Rescanning folder skips excluded BIOS files automatically (.zip + .chd -> mslug.zip + game.chd)
        monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *_a, **_kw: str(roms_dir)))
        monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *_a, **_kw: QMessageBox.StandardButton.Ok))

        class _AcceptZipOnlyDlg(_ScanRomDirDialog):
            def exec(self) -> int:
                for i in range(self.ext_list.count()):
                    it = self.ext_list.item(i)
                    it.setCheckState(
                        Qt.CheckState.Checked
                        if it.data(Qt.ItemDataRole.UserRole) == ".zip"
                        else Qt.CheckState.Unchecked
                    )
                return QDialog.DialogCode.Accepted

        monkeypatch.setattr("retroarch_companion.ui.playlist_panel._ScanRomDirDialog", _AcceptZipOnlyDlg)
        panel._on_scan_rom_dir()
        assert [it.label for it in panel._doc.items] == ["mslug"]

        # Remove qsound.zip from excludes via _ExcludedFilesDialog -> next rescan picks it up again
        class _RemoveQsoundDlg(_ExcludedFilesDialog):
            def exec(self) -> int:
                for i in range(self.list_widget.count()):
                    if self.list_widget.item(i).text() == "qsound.zip":
                        self.list_widget.item(i).setSelected(True)
                self._on_remove_selected()
                return QDialog.DialogCode.Accepted

        monkeypatch.setattr("retroarch_companion.ui.playlist_panel._ExcludedFilesDialog", _RemoveQsoundDlg)
        panel._on_manage_excludes()
        assert panel_cfg.get_playlist_excludes("FBNeo") == ["neogeo.zip"]
        assert "(1)" in panel.btn_excludes.text()

        panel._on_scan_rom_dir()
        assert [it.label for it in panel._doc.items] == ["mslug", "qsound"]
    finally:
        panel.close()


def test_context_menu_bulk_set_core_for_selected_games(tmp_path: Path, monkeypatch) -> None:
    import re
    from PyQt6.QtCore import QItemSelectionModel
    from PyQt6.QtWidgets import QDialog
    from retroarch_companion.i18n import get_language, set_language
    from retroarch_companion.models import PlaylistInfo
    from retroarch_companion.ui.playlist_panel import _SetCoreDialog
    from retroarch_companion.ui.searchable_combo import SearchableComboBox

    _qapp()

    ra = tmp_path / "retroarch"
    (ra / "playlists").mkdir(parents=True)
    cores_dir = ra / "cores"
    info_dir = ra / "info"
    cores_dir.mkdir(parents=True)
    info_dir.mkdir(parents=True)

    (cores_dir / "fbneo_libretro.so").write_bytes(b"ELF")
    (info_dir / "fbneo_libretro.info").write_text('display_name = "Arcade (FinalBurn Neo)"\n', encoding="utf-8")
    (cores_dir / "km_fbalpha2012_neogeo_libretro.so").write_bytes(b"ELF")
    (info_dir / "km_fbalpha2012_neogeo_libretro.info").write_text(
        'display_name = "Arcade (km_FB Alpha 2012 Neo Geo)"\n',
        encoding="utf-8",
    )

    lpl_path = ra / "playlists" / "FBNeo.lpl"
    lpl_path.write_text(
        json.dumps(
            {
                "version": "1.5",
                "items": [
                    {
                        "path": "/media/roms/arcade/sf2.zip",
                        "label": "Street Fighter II",
                        "core_path": "/media/retroarch/cores/fbneo_libretro.so",
                        "core_name": "Arcade (FinalBurn Neo)",
                    },
                    {
                        "path": "/media/roms/arcade/mslug.zip",
                        "label": "Metal Slug",
                        "core_path": "/media/retroarch/cores/fbneo_libretro.so",
                        "core_name": "Arcade (FinalBurn Neo)",
                    },
                    {
                        "path": "/media/roms/arcade/garou.zip",
                        "label": "Garou",
                        "core_path": "/media/retroarch/cores/fbneo_libretro.so",
                        "core_name": "Arcade (FinalBurn Neo)",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    cfg = AppConfig(retroarch_dir=str(ra))
    games = parse_playlist(lpl_path)
    panel = PlaylistPanel(cfg)
    prev_lang = get_language()
    try:
        panel.set_playlists([PlaylistInfo("FBNeo", lpl_path, games, {})])
        assert panel.table.rowCount() == 3

        # 1. Verify _SetCoreDialog uses SearchableComboBox and clean English translation
        set_language("en")
        dlg_en = _SetCoreDialog(2, panel._installed_cores, "/media/retroarch/cores/fbneo_libretro.so", "Arcade (FinalBurn Neo)")
        try:
            assert isinstance(dlg_en.core_combo, SearchableComboBox)
            cyr = re.compile(r"[А-Яа-яЁё]")
            assert not cyr.search(dlg_en.windowTitle())
            for lbl in dlg_en.findChildren(type(dlg_en.layout().itemAt(0).widget())):
                assert not cyr.search(lbl.text())
        finally:
            dlg_en.close()
        set_language("ru")

        # 2. Multi-select rows 1 & 2 (Metal Slug, Garou) and bulk-assign km_fbalpha2012_neogeo
        panel.table.selectRow(1)
        panel.table.selectionModel().select(
            panel.table.model().index(2, 0),
            QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
        )

        class _PickNeoGeoCoreDlg(_SetCoreDialog):
            def exec(self) -> int:
                for i in range(self.core_combo.count()):
                    data = self.core_combo.itemData(i)
                    if isinstance(data, tuple) and "km_fbalpha2012_neogeo_libretro.so" in data[0]:
                        self.core_combo.setCurrentIndex(i)
                        break
                return QDialog.DialogCode.Accepted

        monkeypatch.setattr("retroarch_companion.ui.playlist_panel._SetCoreDialog", _PickNeoGeoCoreDlg)
        panel._on_choose_core_for_selected()

        assert panel._dirty is True
        assert panel._doc.items[0].core_path.endswith("fbneo_libretro.so")
        assert panel._doc.items[1].core_path.endswith("km_fbalpha2012_neogeo_libretro.so")
        assert panel._doc.items[1].core_name == "Arcade (km_FB Alpha 2012 Neo Geo)"
        assert panel._doc.items[2].core_path.endswith("km_fbalpha2012_neogeo_libretro.so")
        assert panel._doc.items[2].core_name == "Arcade (km_FB Alpha 2012 Neo Geo)"
        assert panel._selected_doc_indices() == [1, 2]
        assert "km_fbalpha2012_neogeo_libretro.so" in panel.item_core_combo.currentData()[0]
    finally:
        set_language(prev_lang)
        panel.close()


def test_core_change_auto_copies_overlay_on_save_and_skips_on_revert(
    tmp_path: Path, monkeypatch
) -> None:
    from PyQt6.QtWidgets import QMessageBox
    from retroarch_companion.models import PlaylistInfo
    from retroarch_companion.overlay_manager import parse_input_overlay

    _qapp()

    ra = tmp_path / "ra"
    (ra / "playlists").mkdir(parents=True)
    cores_dir = ra / "cores"
    info_dir = ra / "info"
    cfg_fbneo = ra / "config" / "FinalBurn Neo"
    cfg_fba12 = ra / "config" / "FB Alpha 2012"
    cores_dir.mkdir(parents=True)
    info_dir.mkdir(parents=True)
    cfg_fbneo.mkdir(parents=True)
    cfg_fba12.mkdir(parents=True)

    (cores_dir / "km_fbneo_xtreme_libretro.so").write_bytes(b"ELF")
    (info_dir / "km_fbneo_xtreme_libretro.info").write_text(
        'display_name = "ARC (km_FB NEO Xtreme)"\ncorename = "FB Neo Xtreme"\n',
        encoding="utf-8",
    )
    (cores_dir / "fbalpha2012_libretro.so").write_bytes(b"ELF")
    (info_dir / "fbalpha2012_libretro.info").write_text(
        'display_name = "Arcade (FB Alpha 2012)"\ncorename = "FB Alpha 2012"\n',
        encoding="utf-8",
    )

    (cfg_fbneo / "guwange.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/MAME/MAME-Vertical.cfg"\n',
        encoding="utf-8",
    )

    lpl = ra / "playlists" / "FBNeo - Arcade Games.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_path": "/media/retroarch/cores/km_fbneo_xtreme_libretro.so",
                "default_core_name": "ARC (km_FB NEO Xtreme)",
                "items": [
                    {
                        "path": "/media/roms/arcade/cave/guwange.zip",
                        "label": "Guwange",
                        "core_path": "/media/retroarch/cores/km_fbneo_xtreme_libretro.so",
                        "core_name": "ARC (km_FB NEO Xtreme)",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    panel = PlaylistPanel(AppConfig(retroarch_dir=str(ra)))
    try:
        panel.set_playlists([PlaylistInfo("FBNeo - Arcade Games", lpl, parse_playlist(lpl), {})])
        panel.table.selectRow(0)

        # 1. Assign FB Alpha 2012 -> pending until Save; Revert discards without copying
        panel._apply_core_to_indices([0], "/media/retroarch/cores/fbalpha2012_libretro.so", "Arcade (FB Alpha 2012)")
        assert not (cfg_fba12 / "guwange.cfg").exists()

        monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *_a, **_kw: QMessageBox.StandardButton.Yes))
        panel._on_revert_playlist()
        assert not (cfg_fba12 / "guwange.cfg").exists()

        # 2. Assign FB Alpha 2012 and Save -> overlay .cfg copied cleanly into config/FB Alpha 2012/
        panel.table.selectRow(0)
        panel._apply_core_to_indices([0], "/media/retroarch/cores/fbalpha2012_libretro.so", "Arcade (FB Alpha 2012)")
        panel._on_save_playlist()

        dest_cfg = cfg_fba12 / "guwange.cfg"
        assert dest_cfg.is_file()
        assert "MAME-Vertical.cfg" in parse_input_overlay(dest_cfg)
        assert (cfg_fbneo / "guwange.cfg").is_file()
    finally:
        panel.close()
