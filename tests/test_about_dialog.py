"""Tests for AboutDialog, license display, and GitHub release update check."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from retroarch_companion import __version__
from retroarch_companion.config import AppConfig
from retroarch_companion.i18n import get_language, set_language
from retroarch_companion.ui.about_dialog import (
    GITHUB_URL,
    AboutDialog,
    fetch_latest_github_release,
    is_newer_version,
    parse_semver,
)
from retroarch_companion.ui.main_window import MainWindow

_QAPP: QApplication | None = None
_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")


def _app() -> QApplication:
    global _QAPP
    inst = QApplication.instance()
    if inst is None:
        _QAPP = QApplication(sys.argv)
    else:
        _QAPP = inst  # type: ignore[assignment]
    return _QAPP


def test_semver_comparison() -> None:
    assert parse_semver("v1.2.3") == (1, 2, 3)
    assert is_newer_version("v1.0.1", "1.0.0") is True
    assert is_newer_version("1.1.0", "1.0.9") is True
    assert is_newer_version("v1.0.0", "1.0.0") is False
    assert is_newer_version("v0.9.9", "1.0.0") is False


def test_fetch_latest_github_release(monkeypatch) -> None:
    import requests

    resp_404 = MagicMock()
    resp_404.status_code = 404
    monkeypatch.setattr(requests, "get", lambda *a, **kw: resp_404)
    assert fetch_latest_github_release() is None

    resp_ok = MagicMock()
    resp_ok.status_code = 200
    resp_ok.json.return_value = {
        "tag_name": "v2.5.0",
        "html_url": f"{GITHUB_URL}/releases/tag/v2.5.0",
        "name": "v2.5.0",
    }
    resp_ok.raise_for_status = lambda: None
    monkeypatch.setattr(requests, "get", lambda *a, **kw: resp_ok)
    assert fetch_latest_github_release() == (
        "v2.5.0",
        f"{GITHUB_URL}/releases/tag/v2.5.0",
        "v2.5.0",
    )


def test_about_dialog_update_states_and_english_ui(tmp_path: Path) -> None:
    _app()
    prev_lang = get_language()
    try:
        set_language("en")
        dlg = AboutDialog(auto_check=False)
        try:
            assert "MIT License" in dlg.license_edit.toPlainText()
            assert not _CYRILLIC_RE.search(dlg.windowTitle())
            assert not _CYRILLIC_RE.search(dlg.btn_recheck.text())

            # Newer version available
            dlg._on_check_finished(
                True,
                "v9.9.9",
                f"{GITHUB_URL}/releases/tag/v9.9.9",
                "v9.9.9",
            )
            assert "v9.9.9" in dlg.update_lbl.text()
            assert f"{GITHUB_URL}/releases/tag/v9.9.9" in dlg.update_lbl.text()
            assert not _CYRILLIC_RE.search(dlg.update_lbl.text())

            # Up to date
            dlg._on_check_finished(True, f"v{__version__}", GITHUB_URL, "")
            assert __version__ in dlg.update_lbl.text()
            assert not _CYRILLIC_RE.search(dlg.update_lbl.text())

            # Network error
            dlg._on_check_finished(False, "", "", "timeout")
            assert "timeout" in dlg.update_lbl.text()
            assert not _CYRILLIC_RE.search(dlg.update_lbl.text())
        finally:
            dlg.close()

        ra = tmp_path / "ra"
        (ra / "playlists").mkdir(parents=True)
        win = MainWindow(config=AppConfig(retroarch_dir=str(ra)))
        try:
            assert not win.btn_about.icon().isNull()
            assert win.btn_about.isHidden() is False
        finally:
            win.close()
    finally:
        set_language(prev_lang)
