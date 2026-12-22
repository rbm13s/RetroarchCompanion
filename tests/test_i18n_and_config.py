"""Tests for i18n language resolution, hardened AppConfig, and FirstRunDialog."""

from __future__ import annotations

import ast
import json
import re
import string
import sys
from pathlib import Path

import pytest
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QGroupBox,
    QLabel,
    QPushButton,
    QTableWidget,
    QTabWidget,
    QWidget,
)

from retroarch_companion import APP_NAME
from retroarch_companion.backup_manager import _BACKUP_SPECS
from retroarch_companion.config import AppConfig
from retroarch_companion.i18n import (
    RU_TO_EN,
    detect_system_language,
    get_language,
    resolve_language,
    set_language,
    tr,
)
from retroarch_companion.libretro_client import LibretroClient
from retroarch_companion.models import THUMB_LABELS, GameEntry, ThumbStatus
from retroarch_companion.overlay_manager import OverlayGameItem, OverlayManager
from retroarch_companion.screenscraper_client import SCREENSCRAPER_SYSTEMS
from retroarch_companion.ui.backup_dialog import BackupDialog
from retroarch_companion.ui.cleanup_dialog import CleanupDialog
from retroarch_companion.ui.disk_stats_dialog import DiskStatsDialog
from retroarch_companion.ui.first_run_dialog import FirstRunDialog
from retroarch_companion.ui.main_window import MainWindow
from retroarch_companion.ui.match_dialog import MatchDialog
from retroarch_companion.ui.overlay_dialog import OverlayDialog
from retroarch_companion.ui.report_dialog import ReportDialog
from retroarch_companion.ui.settings_dialog import SettingsDialog


_QAPP: QApplication | None = None


def _app() -> QApplication:
    global _QAPP
    inst = QApplication.instance()
    if inst is None:
        _QAPP = QApplication(sys.argv)
        return _QAPP
    _QAPP = inst  # type: ignore[assignment]
    return _QAPP


def test_detect_system_language_mappings(monkeypatch) -> None:
    for key in ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"):
        monkeypatch.delenv(key, raising=False)

    monkeypatch.setenv("LC_ALL", "ru_RU.UTF-8")
    assert detect_system_language() == "ru"
    assert resolve_language("auto") == "ru"

    monkeypatch.setenv("LC_ALL", "en_US.UTF-8")
    assert detect_system_language() == "en"
    assert resolve_language("auto") == "en"

    # Supported non-en/ru locales resolve to their own language; unsupported fall back to English
    for loc, expected in (
        ("de_DE.UTF-8", "de"),
        ("ja_JP.UTF-8", "ja"),
        ("fr_FR.UTF-8", "fr"),
        ("es_ES", "es"),
        ("pt_BR.UTF-8", "pt-br"),
        ("zh_CN.UTF-8", "zh-cn"),
        ("it_IT.UTF-8", "en"),
        ("ko_KR.UTF-8", "en"),
    ):
        monkeypatch.setenv("LC_ALL", loc)
        assert detect_system_language() == expected
        assert resolve_language("auto") == expected

    assert resolve_language("ru") == "ru"
    assert resolve_language("en") == "en"

    set_language("en")
    assert get_language() == "en"
    assert tr("Обзор...") == "Browse..."
    set_language("ru")
    assert get_language() == "ru"
    assert tr("Обзор...") == "Обзор..."


def test_app_config_load_missing_and_malformed(tmp_path: Path) -> None:
    missing = tmp_path / "missing_config.json"
    cfg = AppConfig.load(missing)
    # Must NOT write config.json as a side effect
    assert not missing.exists()
    assert cfg.retroarch_dir == ""
    assert not cfg.is_valid_retroarch_dir()
    assert cfg.language == "auto"

    # Non-dict JSON roots
    for payload in ("[]", "null", '"hello"', "{bad json"):
        p = tmp_path / "bad.json"
        p.write_text(payload, encoding="utf-8")
        loaded = AppConfig.load(p)
        assert loaded.retroarch_dir == ""
        assert loaded.fuzzy_threshold == 0.85

    # Null fields, invalid types, invalid enabled_types, explicit empty repo_overrides
    weird = tmp_path / "weird.json"
    weird.write_text(
        '{"retroarch_dir": null, "github_token": null, "fuzzy_threshold": "bad", '
        '"download_workers": null, "enabled_types": ["Invalid_Type"], '
        '"repo_overrides": {}, "language": "XX"}',
        encoding="utf-8",
    )
    loaded_weird = AppConfig.load(weird)
    assert loaded_weird.retroarch_dir == ""
    assert loaded_weird.github_token == ""
    assert loaded_weird.fuzzy_threshold == 0.85
    assert loaded_weird.download_workers == 4
    assert loaded_weird.enabled_types == ["Named_Snaps", "Named_Titles"]
    # Explicit empty dict must not resurrect deleted defaults
    assert loaded_weird.repo_overrides == {}
    assert loaded_weird.language == "auto"

    # Real dir validation
    ra_dir = tmp_path / "RA"
    ra_dir.mkdir()
    loaded_weird.retroarch_dir = str(ra_dir)
    assert loaded_weird.is_valid_retroarch_dir()


def test_first_run_dialog_language_switch_and_save(tmp_path: Path) -> None:
    _app()
    ra_dir = tmp_path / "RetroArch"
    ra_dir.mkdir()
    cfg_path = tmp_path / "config.json"
    cfg = AppConfig()

    dlg = FirstRunDialog(cfg, candidates=[ra_dir], config_path=cfg_path)
    assert APP_NAME in dlg.windowTitle()
    assert dlg.path_edit.text() == str(ra_dir)

    # Switch to English live
    en_idx = dlg.lang_combo.findData("en")
    dlg.lang_combo.setCurrentIndex(en_idx)
    assert get_language() == "en"
    assert dlg.btn_save.text() == "Save & Continue"
    assert dlg.btn_browse.text() == "Browse..."

    dlg._on_save()
    assert dlg.result() == FirstRunDialog.DialogCode.Accepted
    assert cfg.retroarch_dir == str(ra_dir)
    assert cfg.language == "en"
    assert cfg_path.is_file()
    reloaded = AppConfig.load(cfg_path)
    assert reloaded.retroarch_dir == str(ra_dir)
    assert reloaded.language == "en"
    dlg.close()


_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")


def test_first_run_dialog_creates_device_profile(tmp_path: Path) -> None:
    _keep_app = _app()
    ra_dir = tmp_path / "retroarch"
    ra_dir.mkdir()
    cfg_path = tmp_path / "cfg.json"

    # No device selected -> no profile created
    cfg = AppConfig()
    dlg = FirstRunDialog(cfg, candidates=[ra_dir], config_path=cfg_path)
    dlg._on_save()
    assert cfg.device_profiles == [] and cfg.active_profile == ""
    dlg.close()

    # Switch selected -> profile with Switch presets becomes active
    cfg2 = AppConfig()
    dlg2 = FirstRunDialog(cfg2, candidates=[ra_dir], config_path=cfg_path)
    idx = dlg2.device_combo.findData("switch")
    assert idx >= 0
    dlg2.device_combo.setCurrentIndex(idx)
    assert dlg2.profile_name_edit.isEnabled()
    assert dlg2.profile_name_edit.text() == "Nintendo Switch"
    dlg2.profile_name_edit.setText("My Switch")
    dlg2._on_save()
    assert cfg2.active_profile == "My Switch"
    prof = cfg2.device_profiles[0]
    assert prof["platform"] == "switch"
    assert prof["retroarch_dir"] == str(ra_dir)
    assert prof["roms_prefix"] == "/roms"
    assert prof["connection_type"] == "local"
    reloaded = AppConfig.load(cfg_path)
    assert reloaded.active_profile == "My Switch"
    assert reloaded.device_profiles[0]["platform"] == "switch"
    dlg2.close()

    # Coming Soon platforms cannot be selected
    dlg3 = FirstRunDialog(AppConfig(), candidates=[], config_path=cfg_path)
    ps2_idx = dlg3.device_combo.findData("ps2")
    assert not dlg3.device_combo.model().item(ps2_idx).isEnabled()
    dlg3.close()


def _placeholder_fields(text: str) -> list[str]:
    return sorted(
        f for _, f, _, _ in string.Formatter().parse(text) if f is not None
    )


def test_all_tr_keys_have_valid_english_translations() -> None:
    pkg_dir = Path(__file__).resolve().parent.parent / "retroarch_companion"
    keys: set[str] = set()
    for py_file in pkg_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "tr"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                keys.add(node.args[0].value)

    for _k, label, desc, _rels, _def in _BACKUP_SPECS:
        keys.add(label)
        keys.add(desc)
    for val in THUMB_LABELS.values():
        keys.add(val)
    for cat in ("thumbnails", "overlay_configs", "game_bezels"):
        CleanupDialog._cat_label(cat)  # exercised directly too
    keys.update({"Эскиз (PNG)", "Конфиг оверлея (.cfg)", "Оверлей (GameBezels)"})
    for _sid, sys_label in SCREENSCRAPER_SYSTEMS:
        keys.add(sys_label)

    cyrillic_keys = {k for k in keys if _CYRILLIC_RE.search(k)}
    missing = sorted(k for k in cyrillic_keys if k not in RU_TO_EN)
    assert not missing, f"Missing English translations for keys: {missing[:10]}"

    for k in keys:
        if k in RU_TO_EN:
            val = RU_TO_EN[k]
            assert val, f"Empty translation for {k!r}"
            assert not _CYRILLIC_RE.search(val), f"Cyrillic left in translation for {k!r}: {val!r}"
            assert _placeholder_fields(k) == _placeholder_fields(val), (
                f"Placeholder mismatch for {k!r} -> {val!r}"
            )


def _assert_widget_no_cyrillic(widget: QWidget, context: str) -> None:
    title = widget.windowTitle()
    assert not _CYRILLIC_RE.search(title), f"{context} windowTitle has Cyrillic: {title!r}"

    for tab_w in widget.findChildren(QTabWidget):
        for i in range(tab_w.count()):
            t = tab_w.tabText(i)
            assert not _CYRILLIC_RE.search(t), f"{context} tab[{i}] has Cyrillic: {t!r}"

    for btn in widget.findChildren(QPushButton):
        t = btn.text()
        if t:
            assert not _CYRILLIC_RE.search(t), f"{context} button has Cyrillic: {t!r}"

    for chk in widget.findChildren(QCheckBox):
        t = chk.text()
        if t:
            assert not _CYRILLIC_RE.search(t), f"{context} checkbox has Cyrillic: {t!r}"

    for grp in widget.findChildren(QGroupBox):
        t = grp.title()
        if t:
            assert not _CYRILLIC_RE.search(t), f"{context} groupBox has Cyrillic: {t!r}"

    for tbl in widget.findChildren(QTableWidget):
        for col in range(tbl.columnCount()):
            hdr = tbl.horizontalHeaderItem(col)
            if hdr is not None:
                t = hdr.text()
                assert not _CYRILLIC_RE.search(t), f"{context} table col[{col}] has Cyrillic: {t!r}"


def test_headless_ui_english_has_no_cyrillic_and_live_switch(tmp_path: Path) -> None:
    app = _app()
    ra_dir = tmp_path / "RetroArch"
    pl_dir = ra_dir / "playlists"
    cfg_dir = ra_dir / "config" / "PCSX-ReARMed"
    pl_dir.mkdir(parents=True)
    cfg_dir.mkdir(parents=True)
    (ra_dir / "retroarch.cfg").write_text('video_driver = "gl"\n', encoding="utf-8")

    pl_file = pl_dir / "Test.lpl"
    pl_file.write_text(
        json.dumps(
            {
                "version": "1.5",
                "items": [
                    {
                        "path": "/roms/Crash.chd",
                        "label": "Crash",
                        "core_path": "DETECT",
                        "core_name": "DETECT",
                        "db_name": "Test.lpl",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    cfg = AppConfig(retroarch_dir=str(ra_dir), language="en")
    set_language("en")

    win = None
    dialogs: list[QWidget] = []
    try:
        from retroarch_companion import __version__
        win = MainWindow(config=cfg)
        assert win.windowTitle() == f"RetroArch Companion v{__version__}"
        assert win.mode_tabs.count() == 7
        _assert_widget_no_cyrillic(win, "MainWindow(en)")

        client = LibretroClient(cache_dir=tmp_path / "cache")
        game = GameEntry("Crash", "/roms/Crash.chd", "Crash", "Test")
        status = ThumbStatus(
            False,
            False,
            False,
            ra_dir / "thumbnails" / "Test" / "Named_Snaps" / "Crash.png",
            ra_dir / "thumbnails" / "Test" / "Named_Titles" / "Crash.png",
            ra_dir / "thumbnails" / "Test" / "Named_Boxarts" / "Crash.png",
        )
        ov_mgr = OverlayManager(ra_dir, core_dir="PCSX-ReARMed", bezels_subdir="PSX")
        ov_item = OverlayGameItem(
            playlist_name="Test",
            game_index=0,
            label="Crash",
            rom_path="/roms/Crash.chd",
            rom_stem="Crash",
            config_path=cfg_dir / "Crash.cfg",
            has_config=False,
        )

        dialogs = [
            FirstRunDialog(cfg, candidates=[ra_dir], config_path=tmp_path / "cfg.json"),
            SettingsDialog(cfg, client),
            BackupDialog(ra_dir),
            CleanupDialog(ra_dir, win.playlists),
            DiskStatsDialog(win.playlists, win._thumb_disk_stats, None),
            ReportDialog([], []),
            MatchDialog(game, None, None, client, None, status),
            OverlayDialog(ov_item, ov_mgr, win.overlay_panel.bezel_client),
        ]
        app.processEvents()
        for dlg in dialogs:
            _assert_widget_no_cyrillic(dlg, type(dlg).__name__)

        # Live switch en -> ru -> en
        set_language("ru")
        win.retranslate_ui()
        win.overlay_panel.retranslate_ui()
        win.shader_panel.retranslate_ui()
        win.playlist_panel.retranslate_ui()
        win.status_panel.retranslate_ui()
        assert win.mode_tabs.tabText(2) == "Шейдеры"
        assert win.mode_tabs.tabText(3) == "Плейлисты"
        assert win.mode_tabs.tabText(4) == "Управление"
        assert win.mode_tabs.tabText(5) == "Читы"
        assert win.mode_tabs.tabText(6) == "Состояние RetroArch"
        assert win.status_panel.scan_button.text() == "Проверить сейчас"
        assert win.btn_cancel.text() == "Отменить скачивание"

        set_language("en")
        win.retranslate_ui()
        win.overlay_panel.retranslate_ui()
        win.shader_panel.retranslate_ui()
        win.playlist_panel.retranslate_ui()
        win.status_panel.retranslate_ui()
        assert win.mode_tabs.tabText(2) == "Shaders"
        assert win.mode_tabs.tabText(3) == "Playlists"
        assert win.mode_tabs.tabText(4) == "Controls"
        assert win.mode_tabs.tabText(5) == "Cheats"
        assert win.mode_tabs.tabText(6) == "RetroArch status"
        assert win.status_panel.scan_button.text() == "Scan now"
        assert win.btn_cancel.text() == "Cancel download"
    finally:
        for dlg in dialogs:
            dlg.close()
        if win is not None:
            win.close()
        app.processEvents()
        set_language("ru")


def test_config_example_matches_defaults_and_gitignore_excludes_config() -> None:
    from retroarch_companion.config import PROJECT_ROOT

    example_path = PROJECT_ROOT / "config.example.json"
    gitignore_path = PROJECT_ROOT / ".gitignore"

    assert example_path.is_file()
    assert gitignore_path.is_file()

    loaded = AppConfig.load(example_path)
    defaults = AppConfig()
    assert loaded == defaults
    assert not loaded.retroarch_dir
    assert not loaded.github_token
    assert not loaded.screenscraper_dev_password
    assert not loaded.screenscraper_password
    assert not loaded.steamgriddb_api_key
    assert not loaded.chdman_path
    assert not loaded.arcade_dat_path

    gi_lines = {line.strip() for line in gitignore_path.read_text(encoding="utf-8").splitlines()}
    assert "config.json" in gi_lines


def test_settings_dialog_has_key_and_account_links(tmp_path: Path) -> None:
    _app()
    dialog = SettingsDialog(
        AppConfig(), LibretroClient(cache_dir=tmp_path / "cache")
    )
    try:
        hrefs = {
            match.group(1)
            for label in dialog.findChildren(QLabel)
            if label.openExternalLinks()
            for match in [re.search(r'href="([^"]+)"', label.text())]
            if match is not None
        }
        assert hrefs == {
            "https://github.com/settings/personal-access-tokens",
            "https://www.screenscraper.fr/forumsujets.php?frub=12&numpage=0",
            "https://www.screenscraper.fr/",
            "https://www.steamgriddb.com/profile/preferences/api",
        }
    finally:
        dialog.close()


def test_all_translations_complete_placeholders_and_headless_ui(tmp_path: Path) -> None:
    from retroarch_companion.i18n import RU_TO_EN, SUPPORTED_LANGUAGES, TRANSLATIONS, tr

    _app()
    placeholder_re = re.compile(r"\{[a-zA-Z0-9_]+\}")
    new_langs = ("es", "pt-br", "zh-cn", "ja", "fr", "de")
    for lang in new_langs:
        assert lang in SUPPORTED_LANGUAGES
        cat = TRANSLATIONS[lang]
        assert len(cat) == len(RU_TO_EN), f"{lang} key count mismatch"
        for ru_key, en_val in RU_TO_EN.items():
            assert ru_key in cat, f"Missing key in {lang}: {ru_key!r}"
            tr_val = cat[ru_key]
            assert tr_val.strip(), f"Empty translation in {lang}: {ru_key!r}"
            assert not _CYRILLIC_RE.search(tr_val), f"Cyrillic left in {lang}: {tr_val!r}"
            assert set(placeholder_re.findall(en_val)) == set(
                placeholder_re.findall(tr_val)
            ), f"Placeholder mismatch in {lang} for {ru_key!r}"

    ra = tmp_path / "ra_langs"
    (ra / "playlists").mkdir(parents=True)
    prev_lang = get_language()
    try:
        for lang in new_langs:
            cfg = AppConfig(retroarch_dir=str(ra), language=lang)
            set_language(lang)
            win = MainWindow(config=cfg)
            try:
                _assert_widget_no_cyrillic(win, f"MainWindow({lang})")
            finally:
                win.close()
        assert tr("Обзор...") != "Обзор..." or get_language() == "ru"
    finally:
        set_language(prev_lang)
