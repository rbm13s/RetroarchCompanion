from pathlib import Path
import threading

from PyQt6.QtTest import QTest
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

from retroarch_companion.models import GameEntry, PlaylistInfo
from retroarch_companion.status_dashboard import scan_retroarch_status
from retroarch_companion.config import AppConfig
from retroarch_companion.ui.main_window import MainWindow
from retroarch_companion.ui.status_panel import StatusPanel


def test_status_scan_reports_missing_thumbnail_rom_core_and_overlay(tmp_path: Path) -> None:
    (tmp_path / "playlists").mkdir()
    (tmp_path / "config").mkdir()
    (tmp_path / "cores").mkdir()
    (tmp_path / "retroarch.cfg").write_text('input_overlay = "overlays/missing.cfg"\n')
    game = GameEntry(
        label="Missing Game", path="missing.rom", sanitized_name="Missing Game",
        playlist_name="Test", core_path="cores/not-installed.dll",
    )
    playlist = PlaylistInfo("Test", tmp_path / "playlists/Test.lpl", [game])
    playlist.file_path.write_text(
        '{"version":1,"default_core_path":"DETECT","default_core_name":"DETECT",'
        '"label":"Test","db_name":"Test.lpl","items":[{"path":"missing.rom",'
        '"label":"Missing Game","core_path":"cores/not-installed.dll",'
        '"core_name":"Core","crc32":"DETECT","db_name":"DETECT"}]}',
        encoding="utf-8",
    )

    progress: list[tuple[str, str]] = []
    findings = scan_retroarch_status(
        tmp_path, [playlist], ["Named_Snaps"],
        progress_cb=lambda stage, detail: progress.append((stage, detail)),
    )

    assert {finding.category for finding in findings} >= {
        "thumbnail", "rom", "core", "overlay"
    }
    assert all(finding.action for finding in findings)
    assert [stage for stage, _detail in progress] == [
        "thumbnails", "playlists", "bios", "overlays", "cleanup", "shaders"
    ]


def test_status_scan_reports_unresolvable_platform_overlay_reference(tmp_path: Path) -> None:
    (tmp_path / "retroarch.cfg").write_text(
        'input_overlay = "unknown://host/resource.cfg"\n', encoding="utf-8"
    )

    findings = scan_retroarch_status(tmp_path, [], [])

    assert any(
        f.category == "overlay"
        and dict(f.details_args).get("overlay_ref") == "unknown://host/resource.cfg"
        for f in findings
    )


def test_status_scan_reports_missing_required_bios(tmp_path: Path) -> None:
    (tmp_path / "cores").mkdir()
    (tmp_path / "info").mkdir()
    (tmp_path / "system").mkdir()
    (tmp_path / "cores/test_libretro.dll").touch()
    (tmp_path / "info/test_libretro.info").write_text(
        'display_name = "Test Core"\nfirmware_count = "1"\n'
        'firmware0_path = "required.bin"\nfirmware0_desc = "Required BIOS"\n'
        'firmware0_opt = "false"\n'
    )

    game = GameEntry(
        label="Game", path="game.rom", sanitized_name="Game", playlist_name="Test",
        core_path="cores/test_libretro.dll", core_name="Test Core",
    )
    playlist_path = tmp_path / "playlists/Test.lpl"
    playlist_path.parent.mkdir()
    playlist_path.write_text(
        '{"version":1,"default_core_path":"DETECT","default_core_name":"DETECT",'
        '"label":"Test","db_name":"Test.lpl","items":[{"path":"game.rom",'
        '"label":"Game","core_path":"cores/test_libretro.dll",'
        '"core_name":"Test Core","crc32":"DETECT","db_name":"DETECT"}]}',
        encoding="utf-8",
    )
    findings = scan_retroarch_status(tmp_path, [PlaylistInfo("Test", playlist_path, [game])], [])

    bios = [finding for finding in findings if finding.category == "bios"]
    assert len(bios) == 1
    assert "required.bin" in bios[0].subject


def test_status_scan_reports_broken_overlay_image_and_shader_reference(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir()
    (tmp_path / "overlays").mkdir()
    (tmp_path / "retroarch.cfg").write_text(
        'input_overlay = "overlays/test.cfg"\nvideo_shader_enable = "true"\n',
        encoding="utf-8",
    )
    (tmp_path / "overlays/test.cfg").write_text(
        'overlay0_overlay = "missing.png"\n', encoding="utf-8"
    )
    (tmp_path / "config/global.glslp").write_text(
        'shader0 = "shaders/missing.glsl"\n', encoding="utf-8"
    )

    findings = scan_retroarch_status(tmp_path, [], [])

    assert any(f.category == "overlay" and "PNG" in f.details for f in findings)
    assert any(
        f.category == "shader" and dict(f.details_args).get("ref") == "shaders/missing.glsl"
        for f in findings
    )


def test_status_panel_shows_progress_indicator_during_scan(tmp_path: Path, monkeypatch) -> None:
    import retroarch_companion.ui.status_panel as status_ui

    started = threading.Event()
    release = threading.Event()

    def _paused_scan(*_args, **_kwargs):
        started.set()
        release.wait(3)
        return []

    monkeypatch.setattr(status_ui, "scan_retroarch_status", _paused_scan)
    app = QApplication.instance() or QApplication([])
    panel = status_ui.StatusPanel()
    panel.set_scan_context(tmp_path, [], [])
    panel.show()
    try:
        panel.start_scan()
        assert started.wait(1)
        app.processEvents()
        assert panel.progress_bar.isVisible()
        assert panel.progress_bar.minimum() == panel.progress_bar.maximum() == 0
        release.set()
        for _ in range(100):
            app.processEvents()
            if not panel.progress_bar.isVisible():
                break
            QTest.qWait(10)
        assert not panel.progress_bar.isVisible()
    finally:
        release.set()
        panel.shutdown_worker()
        panel.close()


def test_main_window_defers_status_scan_until_status_tab_is_opened(
    tmp_path: Path, monkeypatch
) -> None:
    app = QApplication.instance() or QApplication([])
    root = tmp_path / "retroarch"
    (root / "playlists").mkdir(parents=True)
    calls: list[StatusPanel] = []
    def start_scan(panel: StatusPanel) -> None:
        calls.append(panel)
        panel._has_results = True

    monkeypatch.setattr(StatusPanel, "start_scan", start_scan)
    window = MainWindow(config=AppConfig(retroarch_dir=str(root)))
    try:
        assert calls == []
        window.mode_tabs.setCurrentWidget(window.status_panel)
        assert calls == [window.status_panel]
        window.mode_tabs.setCurrentIndex(0)
        window.mode_tabs.setCurrentWidget(window.status_panel)
        assert calls == [window.status_panel]
    finally:
        window.close()


def test_closing_config_editor_keeps_main_window_open(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    root = tmp_path / "retroarch"
    (root / "playlists").mkdir(parents=True)
    (root / "retroarch.cfg").write_text('video_driver = "gl"\n', encoding="utf-8")
    window = MainWindow(config=AppConfig(retroarch_dir=str(root)))
    window.show()
    try:
        QTimer.singleShot(0, lambda: app.activeModalWidget().reject())
        window._open_retroarch_config_dialog()
        app.processEvents()
        assert window.isVisible()
        assert not app.closingDown()
    finally:
        window.close()
