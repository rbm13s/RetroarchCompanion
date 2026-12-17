"""Tests for 7z backup discovery, archive creation, and BackupDialog."""

from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from retroarch_companion.backup_manager import (
    create_7z_backup,
    discover_backup_categories,
    find_7z_executable,
)
from retroarch_companion.ui.backup_dialog import BackupDialog

_QAPP: QApplication | None = None


def _ensure_qapp() -> QApplication:
    global _QAPP
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        _QAPP = QApplication([])
        return _QAPP
    _QAPP = app  # type: ignore[assignment]
    return _QAPP


def _seed_sample_retroarch(ra_dir: Path) -> None:
    (ra_dir / "saves").mkdir(parents=True)
    (ra_dir / "saves" / "Alundra.srm").write_bytes(b"s" * 512)
    (ra_dir / "config" / "PCSX-ReARMed").mkdir(parents=True)
    (ra_dir / "config" / "PCSX-ReARMed" / "Alundra.cfg").write_text("x=1\n", encoding="utf-8")
    (ra_dir / "playlists").mkdir(parents=True)
    (ra_dir / "playlists" / "AutoBleem.lpl").write_text("{}", encoding="utf-8")
    (ra_dir / "retroarch.cfg").write_text('video_driver = "gl"\n', encoding="utf-8")
    (ra_dir / "thumbnails" / "AutoBleem").mkdir(parents=True)
    (ra_dir / "thumbnails" / "AutoBleem" / "a.png").write_bytes(b"p" * 1024)


def test_discover_backup_categories_calculates_sizes_and_defaults(tmp_path: Path) -> None:
    _seed_sample_retroarch(tmp_path)

    cats = discover_backup_categories(tmp_path)
    by_key = {c.key: c for c in cats}

    assert "saves" in by_key
    assert by_key["saves"].total_bytes == 512
    assert by_key["saves"].file_count == 1
    assert by_key["saves"].default_checked is True

    assert "config" in by_key
    assert by_key["config"].default_checked is True

    assert "thumbnails" in by_key
    assert by_key["thumbnails"].total_bytes == 1024
    assert by_key["thumbnails"].default_checked is False

    # Missing categories such as system/ or states/ must be omitted
    assert "system" not in by_key
    assert "states" not in by_key


def test_create_7z_backup_preserves_relative_paths(tmp_path: Path) -> None:
    exe = find_7z_executable()
    if exe is None:
        pytest.skip("7z.exe is not installed on this machine")

    ra_dir = tmp_path / "retroarch"
    _seed_sample_retroarch(ra_dir)
    archive = tmp_path / "out" / "test_backup.7z"

    progress_updates: list[int] = []
    out_path = create_7z_backup(
        retroarch_dir=ra_dir,
        rel_paths=["saves", "config", "retroarch.cfg"],
        dest_archive=archive,
        seven_zip_exe=exe,
        on_progress=lambda pct, _line: progress_updates.append(pct),
    )

    assert out_path == archive.resolve()
    assert archive.is_file()
    assert progress_updates and progress_updates[-1] == 100

    listing = subprocess.check_output(
        [str(exe), "l", "-slt", str(archive)],
        text=True,
        encoding="utf-8",
        errors="replace",
    ).replace("\\", "/")
    assert "saves/Alundra.srm" in listing
    assert "config/PCSX-ReARMed/Alundra.cfg" in listing
    assert "retroarch.cfg" in listing


def test_create_7z_backup_rejects_paths_outside_retroarch(tmp_path: Path) -> None:
    ra_dir = tmp_path / "retroarch"
    ra_dir.mkdir()
    outside_file = tmp_path / "outside.txt"
    outside_file.write_text("private", encoding="utf-8")
    fake_7z = tmp_path / "unused-7z.exe"
    fake_7z.write_bytes(b"not executed")

    for outside_path in ("../outside.txt", str(outside_file)):
        with pytest.raises(ValueError, match="outside|RetroArch|retroarch"):
            create_7z_backup(
                retroarch_dir=ra_dir,
                rel_paths=[outside_path],
                dest_archive=tmp_path / "backup.7z",
                seven_zip_exe=fake_7z,
            )


def test_backup_cancellation_is_checked_while_process_output_is_idle(
    tmp_path: Path, monkeypatch
) -> None:
    import retroarch_companion.backup_manager as backup

    class _QuietPipe:
        def __init__(self):
            self.released = threading.Event()

        def read1(self, _size):
            self.released.wait(5)
            return b""

        def close(self):
            self.released.set()

    class _QuietProcess:
        def __init__(self, *_args, **_kwargs):
            self.stdout = _QuietPipe()
            self.code = None

        def poll(self):
            return self.code

        def terminate(self):
            self.code = 1
            self.stdout.released.set()

        def wait(self, timeout=None):
            self.code = 1
            return self.code

        def kill(self):
            self.code = -9
            self.stdout.released.set()

    ra = tmp_path / "retroarch"
    (ra / "saves").mkdir(parents=True)
    (ra / "saves" / "game.srm").write_bytes(b"save")
    exe = tmp_path / "7z.exe"
    exe.touch()
    monkeypatch.setattr(backup.subprocess, "Popen", _QuietProcess)

    started = time.monotonic()
    with pytest.raises(InterruptedError):
        create_7z_backup(
            ra, ["saves"], tmp_path / "backup.7z", exe,
            is_cancelled=lambda: time.monotonic() - started >= 0.05,
        )
    assert time.monotonic() - started < 0.3


def test_backup_dialog_selection_and_size_summary(tmp_path: Path) -> None:
    _ensure_qapp()
    _seed_sample_retroarch(tmp_path)

    dlg = BackupDialog(retroarch_dir=tmp_path)
    try:
        cats = discover_backup_categories(tmp_path)
        dlg.populate_categories(cats)

        assert dlg.table.rowCount() == len(cats)
        # thumbnails (1024 B) is unchecked by default
        assert all(c.key != "thumbnails" for c in dlg.selected_categories())

        # Check all -> thumbnails included
        dlg._apply_preset("all")
        assert len(dlg.selected_categories()) == len(cats)
        assert "1.5" in dlg.summary_lbl.text() or "КБ" in dlg.summary_lbl.text()

        # Uncheck all -> summary updates to 0 and Create button disabled
        dlg._apply_preset("none")
        assert dlg.selected_categories() == []
        assert dlg.btn_create.isEnabled() is False

        # Verify manual checkbox toggle re-enables selection
        dlg.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        assert len(dlg.selected_categories()) == 1
    finally:
        dlg.close()
