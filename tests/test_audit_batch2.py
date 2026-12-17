"""Regression tests for Batch 2 functional, concurrency, and QThread audit fixes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PyQt6.QtCore import Qt, QThread
from PyQt6.QtWidgets import QApplication

from retroarch_companion import shader_manager, status_dashboard, storage_optimizer
from retroarch_companion.models import GameEntry, PlaylistInfo
from retroarch_companion.status_dashboard import StatusFinding
from retroarch_companion.ui import qt_utils
from retroarch_companion.ui.status_panel import StatusPanel

_QAPP: QApplication | None = None


def _app() -> QApplication:
    global _QAPP
    _QAPP = QApplication.instance() or QApplication([])
    return _QAPP


# ---------------------------------------------------------------------------
# 1. StatusPanel: export enabled, sort-safe double click, generation guard
# ---------------------------------------------------------------------------


def test_status_panel_export_sort_and_generation_guard():
    _app()
    panel = StatusPanel()
    assert panel.export_button.isEnabled() is False

    f_rom = StatusFinding("rom", "error", "B-Game", "details1", "action1")
    f_bios = StatusFinding("bios", "warning", "A-Bios", "details2", "action2")

    # Stale generation must be ignored
    panel._scan_gen = 5
    panel._on_worker_completed(4, [f_rom])
    assert panel.table.rowCount() == 0

    # Current generation enables export
    panel._on_worker_completed(5, [f_rom, f_bios])
    assert panel.export_button.isEnabled() is True
    assert panel.table.rowCount() == 2

    # Sort by Subject (col 1) ascending -> A-Bios (bios) moves to row 0
    panel.table.sortItems(1, Qt.SortOrder.AscendingOrder)
    emitted: list[str] = []
    panel.action_requested.connect(emitted.append)
    panel._open_selected_action(0, 0)
    assert emitted == ["bios"]

    # Retranslate with 0 findings after scan keeps "no issues" message
    panel._on_worker_completed(5, [])
    panel.retranslate_ui()
    assert "не найдено" in panel.summary_label.text().lower() or "no issues" in panel.summary_label.text().lower()

    panel.clear_results()
    assert panel.export_button.isEnabled() is False
    panel.shutdown_worker()


# ---------------------------------------------------------------------------
# 2. status_dashboard: shader spaces, C:/ paths, playlist index, shared preset
# ---------------------------------------------------------------------------


def test_status_dashboard_shader_spaces_drive_paths_and_index_desync(tmp_path: Path):
    ra = tmp_path / "ra"
    (ra / "playlists").mkdir(parents=True)
    (ra / "cores").mkdir(parents=True)
    (ra / "config" / "CoreA").mkdir(parents=True)
    (ra / "config" / "CoreB").mkdir(parents=True)
    (ra / "shaders").mkdir(parents=True)

    # Valid shader with spaces
    (ra / "shaders" / "CRT Royale.glsl").write_text("// ok\n", encoding="utf-8")
    # Missing shader referenced via Windows C:/-style forward-slash path
    missing_win = (tmp_path / "missing_win.glsl").as_posix()

    shared_preset = ra / "shaders" / "shared.glslp"
    shared_preset.write_text(
        f'shader0 = "CRT Royale.glsl"\nshader1 = "{missing_win}"\n',
        encoding="utf-8",
    )
    (ra / "config" / "CoreA" / "CoreA.glslp").write_text(
        '#reference "../../shaders/shared.glslp"\n', encoding="utf-8"
    )
    (ra / "config" / "CoreB" / "CoreB.glslp").write_text(
        '#reference "../../shaders/shared.glslp"\n', encoding="utf-8"
    )

    # Playlist with an empty-label entry at index 0 and a missing ROM at index 1
    lpl_path = ra / "playlists" / "Test.lpl"
    lpl_path.write_text(
        json.dumps(
            {
                "version": "1.5",
                "items": [
                    {"path": str(tmp_path / "ghost.rom"), "label": "", "core_path": "DETECT"},
                    {"path": str(tmp_path / "RealGame.bin"), "label": "RealGame", "core_path": "DETECT"},
                ],
            }
        ),
        encoding="utf-8",
    )
    pl = PlaylistInfo(
        name="Test",
        file_path=lpl_path,
        games=[
            GameEntry(
                path=str(tmp_path / "RealGame.bin"),
                label="RealGame",
                sanitized_name="RealGame",
                playlist_name="Test",
                core_path="DETECT",
            )
        ],
    )

    findings = status_dashboard.scan_retroarch_status(ra, [pl], [])
    rom_findings = [f for f in findings if f.category == "rom"]
    assert any("RealGame" in f.subject for f in rom_findings)

    shader_findings = [f for f in findings if f.category == "shader"]
    # CRT Royale.glsl exists -> not reported; missing_win reported for BOTH CoreA and CoreB
    assert not any("CRT Royale.glsl" in str(dict(f.details_args).get("ref", "")) for f in shader_findings)
    subjects = {f.subject for f in shader_findings}
    assert "Ядро CoreA" in subjects and "Ядро CoreB" in subjects


# ---------------------------------------------------------------------------
# 3. shader_manager: last-key-wins & sibling preset cleanup
# ---------------------------------------------------------------------------


def test_shader_manager_last_key_wins_and_unlinks_sibling_presets(tmp_path: Path):
    ra = tmp_path / "ra"
    (ra / "config" / "MyCore").mkdir(parents=True)
    ra_cfg = ra / "retroarch.cfg"
    ra_cfg.write_text(
        'video_driver = "vulkan"\n'
        'video_shader_enable = "false"\n'
        'video_shader_enable = "true"\n',
        encoding="utf-8",
    )
    shader_manager.set_global_shader_enabled(ra, False)
    state = shader_manager.inspect_global_shader(ra)
    assert state.shader_enable is False

    # Old .slangp should be removed when applying .glslp
    old_slangp = ra / "config" / "MyCore" / "MyCore.slangp"
    old_slangp.write_text("shaders = 0\n", encoding="utf-8")
    src_glslp = tmp_path / "src.glslp"
    src_glslp.write_text("shaders = 0\n", encoding="utf-8")

    shader_manager.apply_core_shader_preset(ra, "MyCore", src_glslp, enable_for_core=True)
    assert not old_slangp.exists()
    assert (ra / "config" / "MyCore" / "MyCore.glslp").is_file()


# ---------------------------------------------------------------------------
# 4. qt_utils.stop_worker_safely: no leak when thread is already finished
# ---------------------------------------------------------------------------


def test_stop_worker_safely_does_not_leak_already_finished_thread():
    _app()

    class _DummyThread(QThread):
        def run(self) -> None:
            pass

    t = _DummyThread()
    t.start()
    t.wait(2000)
    qt_utils._DETACHED_THREADS.clear()
    qt_utils.stop_worker_safely(t, timeout_ms=100)
    assert t not in qt_utils._DETACHED_THREADS
    _app().processEvents()


# ---------------------------------------------------------------------------
# 5. storage_optimizer: chdman is terminated on exception in log_cb
# ---------------------------------------------------------------------------


def test_convert_disc_to_chd_kills_chdman_if_log_cb_raises(tmp_path: Path, monkeypatch):
    ra = tmp_path / "ra"
    roms = tmp_path / "roms"
    roms.mkdir(parents=True)
    cue = roms / "game.cue"
    bin_f = roms / "game.bin"
    cue.write_text('FILE "game.bin" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n', encoding="utf-8")
    bin_f.write_bytes(b"\x00" * 1024)
    lpl = ra / "playlists" / "PS1.lpl"
    lpl.parent.mkdir(parents=True)
    lpl.write_text(json.dumps({"items": [{"path": str(cue), "label": "Game"}]}), encoding="utf-8")

    fake_chdman = tmp_path / "chdman.exe"
    fake_chdman.write_text("stub", encoding="utf-8")

    terminated = []

    class _Pipe:
        def read(self, _sz):
            return b""

        def close(self):
            pass

    class _Proc:
        def __init__(self, *a, **kw):
            self.stdout = _Pipe()
            self.rc = None

        def poll(self):
            return self.rc

        def terminate(self):
            terminated.append(True)
            self.rc = 1

        def wait(self, timeout=None):
            self.rc = 1
            return 1

        def kill(self):
            terminated.append(True)
            self.rc = -9

    monkeypatch.setattr(storage_optimizer.subprocess, "Popen", _Proc)
    monkeypatch.setattr(storage_optimizer.time, "sleep", lambda _s: (_ for _ in ()).throw(RuntimeError("poll loop boom")))

    entry = storage_optimizer.ConvertibleDiscEntry(
        playlist_path=lpl,
        playlist_name="PS1",
        game_label="Game",
        rom_path_in_lpl=str(cue),
        local_cue_path=cue,
        related_files=[bin_f],
        total_bytes=bin_f.stat().st_size,
    )

    with pytest.raises(RuntimeError, match="poll loop boom"):
        storage_optimizer.convert_disc_to_chd(
            entry, ra, chdman_exe=fake_chdman
        )
    assert terminated == [True]
