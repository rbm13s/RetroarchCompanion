"""Tests for Light / Dark / Auto color theme configuration and live switching."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtGui import QPalette
from PyQt6.QtWidgets import QApplication

from retroarch_companion.config import AppConfig
from retroarch_companion.libretro_client import LibretroClient
from retroarch_companion.ui.main_window import MainWindow
from retroarch_companion.ui.settings_dialog import SettingsDialog
from retroarch_companion.ui.style import (
    apply_app_style,
    apply_app_theme,
    is_dark_theme,
    muted_text_hex,
    resolve_effective_theme,
)

_QAPP: QApplication | None = None


def _app() -> QApplication:
    global _QAPP
    inst = QApplication.instance()
    if inst is None:
        _QAPP = QApplication(sys.argv)
    else:
        _QAPP = inst  # type: ignore[assignment]
    apply_app_style(_QAPP, set_fusion=True)
    return _QAPP


def test_theme_config_defaults_persistence_and_validation(tmp_path: Path) -> None:
    fresh = AppConfig()
    assert fresh.theme == "auto"

    for val in ("auto", "light", "dark"):
        p = tmp_path / f"{val}.json"
        AppConfig(retroarch_dir=str(tmp_path), theme=val).save(p)
        assert AppConfig.load(p).theme == val

    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"theme": "neon-pink"}), encoding="utf-8")
    assert AppConfig.load(bad).theme == "auto"


def test_apply_app_theme_light_dark_and_auto() -> None:
    app = _app()

    eff_light = apply_app_theme(app, "light")
    assert eff_light == "light"
    assert is_dark_theme(app) is False
    assert app.palette().color(QPalette.ColorRole.Window).lightness() > 200
    assert app.palette().color(QPalette.ColorRole.WindowText).lightness() < 60
    assert muted_text_hex(app) == "#5f6368"

    eff_dark = apply_app_theme(app, "dark")
    assert eff_dark == "dark"
    assert is_dark_theme(app) is True
    assert app.palette().color(QPalette.ColorRole.Window).lightness() < 60
    assert app.palette().color(QPalette.ColorRole.WindowText).lightness() > 200
    assert muted_text_hex(app) == "#9aa0a6"

    eff_auto = apply_app_theme(app, "auto")
    assert eff_auto in ("light", "dark")
    assert resolve_effective_theme("auto", app) == eff_auto


def test_settings_dialog_theme_switching_and_main_window(tmp_path: Path) -> None:
    app = _app()
    ra_dir = tmp_path / "ra"
    (ra_dir / "playlists").mkdir(parents=True)
    cfg_path = tmp_path / "cfg.json"
    cfg = AppConfig(retroarch_dir=str(ra_dir), theme="auto")

    win = MainWindow(config=cfg)
    try:
        dlg = SettingsDialog(cfg, LibretroClient(), parent=win)
        try:
            assert dlg.theme_combo.currentData() == "auto"
            light_idx = dlg.theme_combo.findData("light")
            assert light_idx >= 0
            dlg.theme_combo.setCurrentIndex(light_idx)
            # Save without overwriting user's real config.json by monkeypatching AppConfig.save
            orig_save = cfg.save
            cfg.save = lambda p=cfg_path: orig_save(p)  # type: ignore[method-assign]
            try:
                dlg._save_and_accept()
            finally:
                cfg.save = orig_save  # type: ignore[method-assign]
            assert dlg.theme_changed is True
            assert cfg.theme == "light"
            assert is_dark_theme(app) is False
        finally:
            dlg.close()

        win._apply_theme_styles()
        assert "#5f6368" in win.repo_label.styleSheet()
    finally:
        win.close()
        apply_app_theme(app, "auto")
