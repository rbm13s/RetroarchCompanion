"""Tests for Font Awesome (qtawesome) icons across UI modules."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication

from retroarch_companion.config import AppConfig
from retroarch_companion.libretro_client import LibretroClient
from retroarch_companion.ui import icons as icons_mod
from retroarch_companion.ui.icons import ICON_COLORS, clear_icon_cache, fa_icon


@pytest.fixture(scope="module")
def qapp():
    """Ensure a QApplication exists in offscreen mode for the module."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(["pytest-icons"])
    return app


def _collect_ui_fa_icon_calls() -> list[tuple[str, str, str]]:
    """Extract every static fa_icon(name[, color]) call across retroarch_companion/ui/*.py."""
    ui_dir = Path(__file__).resolve().parent.parent / "retroarch_companion" / "ui"
    calls: list[tuple[str, str, str]] = []
    for py_file in sorted(ui_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "fa_icon"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                name = node.args[0].value
                color = "neutral"
                if (
                    len(node.args) >= 2
                    and isinstance(node.args[1], ast.Constant)
                    and isinstance(node.args[1].value, str)
                ):
                    color = node.args[1].value
                for kw in node.keywords:
                    if (
                        kw.arg == "color"
                        and isinstance(kw.value, ast.Constant)
                        and isinstance(kw.value.value, str)
                    ):
                        color = kw.value.value
                calls.append((py_file.name, name, color))
    return calls


def test_all_ui_fa_icon_calls_resolve_non_null_pixmaps(qapp):
    """Every fa_icon(...) call in retroarch_companion/ui must resolve to a valid non-null QIcon."""
    calls = _collect_ui_fa_icon_calls()
    assert len(calls) > 40

    seen: set[tuple[str, str]] = set()
    for filename, name, color in calls:
        key = (name, color)
        if key in seen:
            continue
        seen.add(key)
        icon = fa_icon(name, color)
        assert not icon.isNull(), f"Null QIcon for fa_icon({name!r}, {color!r}) in {filename}"
        pm = icon.pixmap(16, 16)
        assert not pm.isNull(), f"Null pixmap for fa_icon({name!r}, {color!r}) in {filename}"


def test_fa_icon_invalid_name_returns_null_without_raising(qapp):
    """Invalid icon names should fail softly with an empty QIcon."""
    icon = fa_icon("nonexistent-icon-xyz-999")
    assert icon.isNull()


def test_fa_icon_cache_and_clear(qapp):
    """Cached icons reuse the same object until clear_icon_cache() resets the cache."""
    clear_icon_cache()
    assert len(icons_mod._ICON_CACHE) == 0

    i1 = fa_icon("gamepad", "primary")
    assert len(icons_mod._ICON_CACHE) == 1
    i2 = fa_icon("gamepad", "primary")
    assert i1 is i2
    assert ICON_COLORS["primary"]

    clear_icon_cache()
    assert len(icons_mod._ICON_CACHE) == 0

    i3 = fa_icon("gamepad", "primary")
    assert len(icons_mod._ICON_CACHE) == 1
    assert not i3.isNull()


def test_main_window_and_panels_have_icons(qapp, tmp_path: Path):
    """MainWindow, tabs, toolbar buttons, menu actions, and panels receive Font Awesome icons."""
    from retroarch_companion.ui.main_window import MainWindow

    ra_dir = tmp_path / "retroarch"
    (ra_dir / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra_dir))
    win = MainWindow(config=cfg)
    try:
        assert not win.windowIcon().isNull()

        # Mode tabs (Thumbnails, Overlays, Shaders, Playlists, Controls, Cheats, Status)
        assert win.mode_tabs.count() == 7
        for idx in range(7):
            assert not win.mode_tabs.tabIcon(idx).isNull(), f"Missing icon on tab {idx}"

        # Top toolbar buttons
        for btn_attr in (
            "btn_browse",
            "btn_refresh",
            "btn_settings",
            "btn_cleanup",
            "btn_bios",
            "btn_tools",
            "btn_about",
        ):
            btn = getattr(win, btn_attr)
            assert not btn.icon().isNull(), f"Missing icon on MainWindow.{btn_attr}"

        # Tools dropdown actions
        for act_attr in ("act_profiles", "act_saves", "act_backup", "act_optimizer", "act_history"):
            act = getattr(win, act_attr)
            assert not act.icon().isNull(), f"Missing icon on MainWindow.{act_attr}"

        # Thumbnail workspace action buttons
        for btn_attr in (
            "btn_dl_playlist",
            "btn_dl_all",
            "btn_report",
            "btn_disk_stats",
            "btn_refresh_index",
            "btn_manual_match",
            "btn_reset_match",
            "btn_dl_game_missing",
            "btn_dl_game_overwrite",
            "btn_open_folder",
            "btn_cancel",
        ):
            btn = getattr(win, btn_attr)
            assert not btn.icon().isNull(), f"Missing icon on MainWindow.{btn_attr}"

        # Embedded workspace panels
        assert not win.overlay_panel.btn_refresh.icon().isNull()
        assert not win.overlay_panel.btn_arcade_horizontal.icon().isNull()
        assert not win.shader_panel.btn_global_toggle.icon().isNull()
        assert not win.playlist_panel.btn_new_pl.icon().isNull()
        assert not win.playlist_panel.btn_save.icon().isNull()
        assert not win.cheat_panel.btn_dl_playlist.icon().isNull()
        assert not win.cheat_panel.btn_catalog.icon().isNull()
    finally:
        win.close()


def test_dialogs_have_window_and_action_icons(qapp, tmp_path: Path):
    """Sample dialogs initialize cleanly in offscreen mode with non-null Font Awesome icons."""
    from retroarch_companion.cheat_manager import LibretroCheatsClient
    from retroarch_companion.ui.about_dialog import AboutDialog
    from retroarch_companion.ui.bios_dialog import BiosDialog
    from retroarch_companion.ui.cheat_panel import CheatCatalogDialog
    from retroarch_companion.ui.disk_stats_dialog import DiskStatsDialog
    from retroarch_companion.ui.optimizer_dialog import OptimizerDialog
    from retroarch_companion.ui.profiles_dialog import ProfilesDialog
    from retroarch_companion.ui.report_dialog import ReportDialog
    from retroarch_companion.ui.saves_dialog import SavesDialog
    from retroarch_companion.ui.settings_dialog import SettingsDialog

    ra_dir = tmp_path / "retroarch_dlg"
    (ra_dir / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra_dir))

    dialogs = [
        AboutDialog(auto_check=False),
        BiosDialog(ra_dir, []),
        SavesDialog(cfg),
        OptimizerDialog(ra_dir, []),
        CheatCatalogDialog(ra_dir / "cheats", LibretroCheatsClient(cache_dir=tmp_path / "c")),
        ProfilesDialog(cfg),
        DiskStatsDialog([], {}, None),
        ReportDialog([], []),
        SettingsDialog(cfg, LibretroClient()),
    ]
    try:
        for dlg in dialogs:
            assert not dlg.windowIcon().isNull(), f"Missing windowIcon on {type(dlg).__name__}"
    finally:
        for dlg in dialogs:
            dlg.close()
