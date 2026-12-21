"""Tests for Simple vs Pro UI modes and hiding ScreenScraper UI."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from retroarch_companion.config import AppConfig
from retroarch_companion.libretro_client import LibretroClient
from retroarch_companion.ui.first_run_dialog import FirstRunDialog
from retroarch_companion.ui.main_window import MainWindow
from retroarch_companion.ui.match_dialog import MatchDialog
from retroarch_companion.ui.settings_dialog import SettingsDialog

_QAPP: QApplication | None = None


def _app() -> QApplication:
    global _QAPP
    inst = QApplication.instance()
    if inst is None:
        _QAPP = QApplication(sys.argv)
    else:
        _QAPP = inst  # type: ignore[assignment]
    from retroarch_companion.ui.style import apply_app_style

    apply_app_style(_QAPP)
    return _QAPP


def test_ui_mode_defaults_and_legacy_config_migration(tmp_path: Path) -> None:
    # Fresh installation defaults to "simple"
    fresh = AppConfig()
    assert fresh.ui_mode == "simple"

    # Existing config without ui_mode defaults to "pro"
    legacy_path = tmp_path / "legacy.json"
    legacy_path.write_text(json.dumps({"retroarch_dir": str(tmp_path)}), encoding="utf-8")
    assert AppConfig.load(legacy_path).ui_mode == "pro"

    # Explicit "simple" persists properly
    saved_path = tmp_path / "simple.json"
    AppConfig(retroarch_dir=str(tmp_path), ui_mode="simple").save(saved_path)
    assert AppConfig.load(saved_path).ui_mode == "simple"

    # Invalid value falls back safely to "pro"
    bad_path = tmp_path / "bad.json"
    bad_path.write_text(json.dumps({"ui_mode": "unknown"}), encoding="utf-8")
    assert AppConfig.load(bad_path).ui_mode == "pro"


def test_first_run_dialog_ui_mode_selection(tmp_path: Path) -> None:
    _keep_app = _app()
    ra_dir = tmp_path / "ra"
    ra_dir.mkdir()
    cfg = AppConfig()
    cfg_path = tmp_path / "cfg.json"
    dlg = FirstRunDialog(cfg, candidates=[ra_dir], config_path=cfg_path)
    try:
        assert dlg.mode_combo.currentData() == "simple"
        pro_idx = dlg.mode_combo.findData("pro")
        assert pro_idx >= 0
        dlg.mode_combo.setCurrentIndex(pro_idx)
        dlg._on_save()
        assert cfg.ui_mode == "pro"
        assert AppConfig.load(cfg_path).ui_mode == "pro"
    finally:
        dlg.close()


def test_main_window_simple_and_pro_mode_visibility(tmp_path: Path) -> None:
    app = _app()
    ra_dir = tmp_path / "ra"
    (ra_dir / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra_dir), ui_mode="simple")
    win = MainWindow(config=cfg)
    try:
        # Simple mode: Playlists tab & Pro controls hidden; Backup & Check BIOS stay visible
        assert win.mode_tabs.isTabVisible(3) is False
        assert win.btn_cleanup.isHidden() is True
        assert win.act_backup.isVisible() is True
        assert win.btn_bios.isHidden() is False
        assert win.act_ra_config.isVisible() is False
        assert win.act_optimizer.isVisible() is False
        assert win.act_history.isVisible() is False
        assert win.act_profiles.isVisible() is True
        assert win.act_saves.isVisible() is True
        assert not hasattr(win, "act_cheats")
        assert win.mode_tabs.isTabVisible(5) is True
        assert win.cheat_panel.btn_open_dir.isHidden() is True
        assert win.cheat_panel.filter_combo.isHidden() is True
        assert win.cheat_panel.btn_add_code.isHidden() is True
        assert win.cheat_panel.btn_del_code.isHidden() is True
        assert win.cheat_panel.btn_import_cht.isHidden() is True
        assert win.cheat_panel.btn_import_empty.isHidden() is True
        assert win.cheat_panel.btn_create_empty.isHidden() is True
        assert win.cheat_panel.code_table.isColumnHidden(2) is False
        assert win.btn_disk_stats.isHidden() is True
        assert win.btn_report.isHidden() is True
        assert win.info_group.isHidden() is True
        assert win.repo_label.isHidden() is True
        assert win.log_group.isHidden() is True
        assert all(c.meta_label.isHidden() is True for c in win.preview_cards.values())
        assert win.overlay_panel.btn_sync_cores.isHidden() is True
        assert win.overlay_panel.info_box.isHidden() is True
        assert win.overlay_panel.log_group.isHidden() is True
        assert win.shader_panel.btn_edit_raw.isHidden() is True
        assert win.shader_panel.btn_auto_recommend.isHidden() is False
        assert win.remap_panel.core_combo.isHidden() is True
        assert win.remap_panel.filter_combo.isHidden() is True
        assert win.remap_panel.btn_open_dir.isHidden() is True
        assert win.remap_panel.device_type_combo.isHidden() is True

        # Toggle to Pro live
        win.btn_ui_mode.setChecked(True)
        win._on_toggle_ui_mode()
        app.processEvents()
        assert win.config.ui_mode == "pro"
        assert win.mode_tabs.isTabVisible(3) is True
        assert win.btn_cleanup.isHidden() is False
        assert win.act_ra_config.isVisible() is True
        assert win.act_optimizer.isVisible() is True
        assert win.act_history.isVisible() is True
        assert win.btn_disk_stats.isHidden() is False
        assert win.info_group.isHidden() is False
        assert win.repo_label.isHidden() is False
        assert win.log_group.isHidden() is False
        assert all(c.meta_label.isHidden() is False for c in win.preview_cards.values())
        assert win.overlay_panel.btn_sync_cores.isHidden() is False
        assert win.overlay_panel.info_box.isHidden() is False
        assert win.overlay_panel.log_group.isHidden() is False
        assert win.shader_panel.btn_edit_raw.isHidden() is False
        assert win.remap_panel.core_combo.isHidden() is False
        assert win.remap_panel.filter_combo.isHidden() is False
        assert win.remap_panel.btn_open_dir.isHidden() is False
        assert win.remap_panel.device_type_combo.isHidden() is False
        assert win.cheat_panel.btn_open_dir.isHidden() is False
        assert win.cheat_panel.filter_combo.isHidden() is False
        assert win.cheat_panel.btn_add_code.isHidden() is False
        assert win.cheat_panel.btn_del_code.isHidden() is False
        assert win.cheat_panel.btn_import_cht.isHidden() is False
        assert win.cheat_panel.btn_import_empty.isHidden() is False
        assert win.cheat_panel.btn_create_empty.isHidden() is False

        # Switch back to Simple while on Playlists -> jumps to tab 0
        win.mode_tabs.setCurrentIndex(3)
        win.btn_ui_mode.setChecked(False)
        win._on_toggle_ui_mode()
        app.processEvents()
        assert win.mode_tabs.currentIndex() == 0
        assert win.mode_tabs.isTabVisible(3) is False
    finally:
        win.close()


def test_shader_panel_simple_mode_compact_layout(tmp_path: Path) -> None:
    app = _app()
    ra_dir = tmp_path / "ra"
    (ra_dir / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra_dir), ui_mode="simple")
    win = MainWindow(config=cfg)
    try:
        win.resize(1920, 1080)
        win.show()
        win.mode_tabs.setCurrentIndex(2)
        app.processEvents()

        sp = win.shader_panel
        sp.inspector_title_lbl.setText("Preview (global) — test.glslp")
        sp.inspector_meta_lbl.setText("Type: CRT | Performance: Light | Passes: 1")
        sp.inspector_hw_lbl.setText("Switch 720p: OK\nSwitch 1080p: OK")
        app.processEvents()

        # Global preset combo must not stretch across a 1920px window
        assert sp.global_preset_combo.width() <= 560
        assert win.retroarch_edit.width() <= 660
        assert win.btn_settings.x() - (win.btn_refresh.x() + win.btn_refresh.width()) >= 60

        # Inspector header labels and preview must stay packed at the top (no giant vertical gaps)
        gap_title_to_meta = sp.inspector_meta_lbl.y() - (
            sp.inspector_title_lbl.y() + sp.inspector_title_lbl.height()
        )
        gap_meta_to_hw = sp.inspector_hw_lbl.y() - (
            sp.inspector_meta_lbl.y() + sp.inspector_meta_lbl.height()
        )
        gap_hw_to_preview = sp.preview_widget.y() - (
            sp.inspector_hw_lbl.y() + sp.inspector_hw_lbl.height()
        )
        assert gap_title_to_meta <= 24
        assert gap_meta_to_hw <= 24
        assert gap_hw_to_preview <= 24

        # Preview widget expands to fill remaining inspector height in Simple mode
        assert sp.preview_widget.preview_lbl.height() >= 360

        # In Pro mode, params_scroll gets the vertical stretch and preview stays compact
        win.btn_ui_mode.setChecked(True)
        win._on_toggle_ui_mode()
        app.processEvents()
        assert sp.params_scroll.isHidden() is False
        assert sp.preview_widget.preview_lbl.maximumHeight() == 320
    finally:
        win.close()


def test_main_window_displays_detected_retroarch_version_badge(tmp_path: Path) -> None:
    from retroarch_companion.retroarch_config import RetroArchVersion

    _app()
    ra_dir = tmp_path / "ra"
    (ra_dir / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra_dir), ui_mode="simple")
    win = MainWindow(config=cfg)
    try:
        # Initially hidden when version unavailable
        win._on_ra_version_detected(win._ra_version_gen, RetroArchVersion(None, "unavailable"))
        assert win.ra_version_label.isHidden() is True

        # Detected version displays compact badge + tooltip with source
        win._on_ra_version_detected(
            win._ra_version_gen,
            RetroArchVersion("1.19.1", "log"),
        )
        assert win.ra_version_label.isHidden() is False
        assert win.ra_version_label.text() == "RetroArch v1.19.1"
        assert "1.19.1" in win.ra_version_label.toolTip()
        assert "log" in win.ra_version_label.toolTip()

        # Stale generation result is ignored
        win._on_ra_version_detected(
            win._ra_version_gen - 1,
            RetroArchVersion("1.9.0", "old"),
        )
        assert win.ra_version_label.text() == "RetroArch v1.19.1"
    finally:
        win.close()


def test_profiles_dialog_hides_migration_tab_in_simple_mode(tmp_path: Path) -> None:
    from retroarch_companion.ui.profiles_dialog import ProfilesDialog

    _app()
    simple_cfg = AppConfig(retroarch_dir=str(tmp_path), ui_mode="simple")
    dlg_simple = ProfilesDialog(simple_cfg)
    try:
        assert dlg_simple.tabs.isTabVisible(0) is True
        assert dlg_simple.tabs.isTabVisible(1) is False
        assert dlg_simple.btn_deploy.isHidden() is True
    finally:
        dlg_simple.close()

    pro_cfg = AppConfig(retroarch_dir=str(tmp_path), ui_mode="pro")
    dlg_pro = ProfilesDialog(pro_cfg)
    try:
        assert dlg_pro.tabs.isTabVisible(0) is True
        assert dlg_pro.tabs.isTabVisible(1) is True
        assert dlg_pro.btn_deploy.isHidden() is False
    finally:
        dlg_pro.close()


def test_screenscraper_hidden_in_settings_and_match_dialog(tmp_path: Path) -> None:
    _keep_app = _app()
    from PyQt6.QtWidgets import QGroupBox

    from retroarch_companion.models import GameEntry, ThumbStatus

    cfg = AppConfig(retroarch_dir=str(tmp_path), ui_mode="pro")
    client = LibretroClient(cache_dir=tmp_path / "cache")
    dlg = SettingsDialog(cfg, client)
    try:
        ss_groups = [
            g for g in dlg.findChildren(QGroupBox) if "ScreenScraper" in g.title()
        ]
        assert ss_groups and all(g.isHidden() for g in ss_groups)
    finally:
        dlg.close()

    game = GameEntry(
        label="Mario",
        sanitized_name="Mario",
        path="/roms/mario.sfc",
        playlist_name="SNES",
    )
    status = ThumbStatus(
        snaps=False,
        titles=False,
        boxarts=False,
        snaps_path=tmp_path / "s.png",
        titles_path=tmp_path / "t.png",
        boxarts_path=tmp_path / "b.png",
    )
    md = MatchDialog(game, None, None, client, None, status)
    try:
        ss_indices = [
            i
            for i in range(md.tabs.count())
            if "ScreenScraper" in md.tabs.tabText(i)
        ]
        assert ss_indices and all(not md.tabs.isTabVisible(i) for i in ss_indices)
    finally:
        md.close()
