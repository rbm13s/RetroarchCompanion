"""Tests for Storage Optimizer (PNG/CHD), Control Remap Editor, and Cheat Manager."""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QImage
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox

from retroarch_companion.config import AppConfig

from retroarch_companion.cheat_manager import (
    CheatCode,
    CheatFile,
    LibretroCheatsClient,
    list_local_cheat_files,
    parse_cht,
    save_cht,
)
from retroarch_companion.i18n import get_language, set_language
from retroarch_companion.models import PlaylistInfo
from retroarch_companion.playlist_manager import load_playlist_document
from retroarch_companion.playlist_parser import parse_playlist
from retroarch_companion.remap_manager import copy_remap_to_stems, list_remap_files, parse_rmp, save_rmp
from retroarch_companion.storage_optimizer import (
    ConvertibleDiscEntry,
    HeavyImageEntry,
    convert_disc_to_chd,
    optimize_png_file,
    parse_cue_referenced_files,
    scan_convertible_disc_images,
    scan_heavy_thumbnails,
)
from retroarch_companion.ui.cheat_dialog import CheatDialog
from retroarch_companion.ui.optimizer_dialog import OptimizerDialog
from retroarch_companion.ui.remap_dialog import RemapDialog

_QAPP: QApplication | None = None
_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")


def _app() -> QApplication:
    global _QAPP
    inst = QApplication.instance()
    if inst is None:
        _QAPP = QApplication([])
        return _QAPP
    _QAPP = inst  # type: ignore[assignment]
    return _QAPP


def test_storage_optimizer_png_and_chd_conversion(tmp_path: Path, monkeypatch) -> None:
    _app()
    ra = tmp_path / "ra"
    snaps = ra / "thumbnails" / "PS1" / "Named_Snaps"
    snaps.mkdir(parents=True)
    games_dir = tmp_path / "Games" / "Crash"
    games_dir.mkdir(parents=True)
    (ra / "playlists").mkdir(parents=True)

    # Create large 1024x1024 noisy PNG -> scan & optimize_png_file shrinks it
    big_png = snaps / "Crash.png"
    img = QImage(1024, 1024, QImage.Format.Format_ARGB32)
    img.fill(QColor(40, 120, 200))
    for i in range(1024):
        img.setPixelColor(i, i, QColor(255, (i * 7) % 256, 0))
    assert img.save(str(big_png), "PNG")
    orig_size = big_png.stat().st_size

    heavy = scan_heavy_thumbnails(ra, min_size_kb=1, max_dim=512)
    assert len(heavy) == 1 and heavy[0].width == 1024
    saved = optimize_png_file(big_png, max_dim=512)
    assert saved > 0
    assert big_png.stat().st_size < orig_size
    reloaded_img = QImage(str(big_png))
    assert max(reloaded_img.width(), reloaded_img.height()) == 512

    # Create .cue + .bin and playlist entry + stub chdman via subprocess mock
    bin_path = games_dir / "Crash.bin"
    bin_path.write_bytes(b"BINARY_DISC_DATA" * 64)
    cue_path = games_dir / "Crash.cue"
    cue_path.write_text('FILE "Crash.bin" BINARY\n  TRACK 01 MODE2/2352\n', encoding="utf-8")

    tracks = parse_cue_referenced_files(cue_path)
    assert tracks == [bin_path]

    lpl = ra / "playlists" / "PS1.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_name": "PCSX-ReARMed",
                "items": [
                    {
                        "path": "/media/Games/Crash/Crash.cue",
                        "label": "Crash",
                        "core_path": "DETECT",
                        "core_name": "DETECT",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    pl = PlaylistInfo("PS1", lpl, parse_playlist(lpl))
    conv_list = scan_convertible_disc_images(ra, [pl])
    assert len(conv_list) == 1 and conv_list[0].local_cue_path == cue_path

    # Mock subprocess.run to produce compressed output CHD
    def fake_subproc_run(cmd, **_kwargs):
        out_idx = cmd.index("-o") + 1
        Path(cmd[out_idx]).write_bytes(b"CHDv5_COMPRESSED")
        m = MagicMock()
        m.returncode = 0
        m.stderr = ""
        m.stdout = ""
        return m

    monkeypatch.setattr("retroarch_companion.storage_optimizer.subprocess.run", fake_subproc_run)
    chd_exe = tmp_path / "chdman.exe"
    chd_exe.write_bytes(b"stub")

    target_chd, bytes_saved = convert_disc_to_chd(
        conv_list[0], ra, chd_exe, remove_sources=True
    )
    assert target_chd == games_dir / "Crash.chd" and target_chd.is_file()
    assert bytes_saved > 0
    assert not cue_path.exists() and not bin_path.exists()
    doc = load_playlist_document(lpl)
    assert doc.items[0].path == "/media/Games/Crash/Crash.chd"


def test_remap_editor_and_cheat_manager_roundtrip(tmp_path: Path) -> None:
    ra = tmp_path / "ra"
    remaps_core = ra / "config" / "remaps" / "FinalBurn Neo"
    cheats_dir = ra / "cheats" / "NES"
    remaps_core.mkdir(parents=True)
    cheats_dir.mkdir(parents=True)

    core_rmp = remaps_core / "FinalBurn Neo.rmp"
    save_rmp(core_rmp, {"input_player1_btn_b": "8", "input_player1_btn_y": "0"})
    files = list_remap_files(ra)
    assert len(files) == 1 and files[0].is_core_remap is True
    parsed = parse_rmp(core_rmp)
    assert parsed["input_player1_btn_b"] == "8"

    copied = copy_remap_to_stems(core_rmp, ra / "config" / "remaps", "FinalBurn Neo", ["dino", "avsp"])
    assert copied == 2
    assert (remaps_core / "dino.rmp").is_file()
    assert (remaps_core / "avsp.rmp").is_file()

    # Cheat parse / save
    cht_path = cheats_dir / "Super Mario Bros..cht"
    cf = CheatFile(
        file_path=cht_path,
        system_dir="NES",
        name="Super Mario Bros.",
        cheats=[
            CheatCode("Infinite Lives", "SXIOPO", True),
            CheatCode("Moon Jump", "APZLGK", False),
        ],
    )
    save_cht(cf)
    local_chts = list_local_cheat_files(ra)
    assert len(local_chts) == 1 and local_chts[0] == ("NES", cht_path)
    parsed_cht = parse_cht(cht_path)
    assert len(parsed_cht.cheats) == 2
    assert parsed_cht.cheats[0].enable is True and parsed_cht.cheats[1].code == "APZLGK"

    # Mocked LibretroCheatsClient download
    client = LibretroCheatsClient(cache_dir=tmp_path / "cache")
    resp = MagicMock()
    resp.status_code = 200
    resp.content = b'cheats = 1\ncheat0_desc = "God Mode"\ncheat0_code = "0001"\ncheat0_enable = false\n'
    resp.raise_for_status = lambda: None
    client.session.get = MagicMock(return_value=resp)
    dl_path = client.download_cheat_file("NES", "Contra.cht", ra / "cheats")
    assert dl_path == cheats_dir / "Contra.cht" and parse_cht(dl_path).cheats[0].desc == "God Mode"


def test_optimizer_remap_and_cheat_dialogs_english_ui(tmp_path: Path) -> None:
    _app()
    ra = tmp_path / "ra"
    for d in ("thumbnails", "config/remaps/PCSX-ReARMed", "cheats/PS1"):
        (ra / d).mkdir(parents=True)
    save_rmp(ra / "config" / "remaps" / "PCSX-ReARMed" / "Crash.rmp", {"input_player1_btn_b": "0"})
    save_cht(CheatFile(ra / "cheats" / "PS1" / "Crash.cht", "PS1", "Crash", [CheatCode("Lives", "8001", False)]))

    prev_lang = get_language()
    try:
        set_language("en")
        dlgs = [
            OptimizerDialog(ra, []),
            RemapDialog(ra, []),
            CheatDialog(ra, cheats_client=LibretroCheatsClient(cache_dir=tmp_path / "c")),
        ]
        try:
            for d in dlgs:
                assert not _CYRILLIC_RE.search(d.windowTitle()), f"Cyrillic in {type(d).__name__}"
        finally:
            for d in dlgs:
                d.close()
    finally:
        set_language(prev_lang)


def test_optimizer_dialog_select_all_checkboxes_png_and_chd(tmp_path: Path) -> None:
    _app()
    ra = tmp_path / "ra"
    (ra / "thumbnails").mkdir(parents=True)
    dlg = OptimizerDialog(ra, [])
    prev_lang = get_language()
    try:
        assert not dlg.chk_select_all_chd.isEnabled()
        assert not dlg.chk_select_all_png.isEnabled()

        # Populate BIN/CUE -> CHD table
        pl_file = ra / "playlists" / "PSX.lpl"
        cue1 = tmp_path / "a.cue"
        cue2 = tmp_path / "b.cue"
        dlg._on_cue_scan_finished(
            [
                ConvertibleDiscEntry(pl_file, "PSX", "Game A", "/roms/a.cue", cue1, [cue1], 1024),
                ConvertibleDiscEntry(pl_file, "PSX", "Game B", "/roms/b.cue", cue2, [cue2], 2048),
            ]
        )
        assert dlg.chk_select_all_chd.isEnabled()
        assert dlg.chk_select_all_chd.checkState() == Qt.CheckState.Checked
        assert dlg.btn_convert_chd.isEnabled()

        # Deselect all via checkbox
        dlg._on_chd_select_all_clicked(False)
        assert dlg.chk_select_all_chd.checkState() == Qt.CheckState.Unchecked
        assert dlg.chd_table.item(0, 0).checkState() == Qt.CheckState.Unchecked
        assert dlg.chd_table.item(1, 0).checkState() == Qt.CheckState.Unchecked
        assert not dlg.btn_convert_chd.isEnabled()

        # Select all via checkbox
        dlg._on_chd_select_all_clicked(True)
        assert dlg.chk_select_all_chd.checkState() == Qt.CheckState.Checked
        assert dlg.chd_table.item(0, 0).checkState() == Qt.CheckState.Checked
        assert dlg.chd_table.item(1, 0).checkState() == Qt.CheckState.Checked
        assert dlg.btn_convert_chd.isEnabled()

        # Partial row selection updates header checkbox to PartiallyChecked
        dlg.chd_table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
        assert dlg.chk_select_all_chd.checkState() == Qt.CheckState.PartiallyChecked
        assert dlg.btn_convert_chd.isEnabled()

        # Populate PNG compression table and toggle its Select-All checkbox
        dlg._on_png_scan_finished(
            [
                HeavyImageEntry(tmp_path / "1.png", "PSX/Named_Snaps/1.png", 800, 600, 5000),
                HeavyImageEntry(tmp_path / "2.png", "PSX/Named_Snaps/2.png", 800, 600, 6000),
            ]
        )
        assert dlg.chk_select_all_png.checkState() == Qt.CheckState.Checked
        dlg._on_png_select_all_clicked(False)
        assert dlg.chk_select_all_png.checkState() == Qt.CheckState.Unchecked
        assert not dlg.btn_opt_png.isEnabled()
        dlg._on_png_select_all_clicked(True)
        assert dlg.chk_select_all_png.checkState() == Qt.CheckState.Checked
        assert dlg.btn_opt_png.isEnabled()

        # English localization check
        set_language("en")
        dlg_en = OptimizerDialog(ra, [])
        try:
            assert dlg_en.chk_select_all_chd.text() == "Select all / Deselect all"
            assert not _CYRILLIC_RE.search(dlg_en.chk_select_all_chd.text())
        finally:
            dlg_en.close()
    finally:
        set_language(prev_lang)
        dlg.close()


def test_heavy_png_scan_progress_and_cancel(tmp_path: Path) -> None:
    _app()
    ra = tmp_path / "ra"
    snap_dir = ra / "thumbnails" / "PSX" / "Named_Snaps"
    snap_dir.mkdir(parents=True)
    for idx in range(5):
        img = QImage(640 if idx % 2 == 0 else 128, 480 if idx % 2 == 0 else 128, QImage.Format.Format_RGBA8888)
        img.fill(QColor(10, 20, 30))
        assert img.save(str(snap_dir / f"g{idx}.png"), "PNG")

    events: list[tuple[int, int, int, str]] = []
    entries = scan_heavy_thumbnails(
        ra,
        min_size_kb=9999,
        max_dim=512,
        progress_cb=lambda cur, tot, found, detail: events.append((cur, tot, found, detail)),
    )
    assert len(entries) == 3
    assert events and events[-1][0] == 5 and events[-1][1] == 5 and events[-1][2] == 3
    assert all(cur <= tot for cur, tot, _f, _d in events if tot > 0)

    cancel_ev = threading.Event()
    cancel_ev.set()
    cancelled = scan_heavy_thumbnails(ra, min_size_kb=1, max_dim=512, cancel_event=cancel_ev)
    assert cancelled == []

    dlg = OptimizerDialog(ra, [])
    try:
        assert not dlg.btn_cancel.isEnabled()
        dlg._on_png_scan_progress(0, 0, 120, "PSX")
        assert dlg.progress.minimum() == 0 and dlg.progress.maximum() == 0
        assert "120" in dlg.status_lbl.text()

        dlg._on_png_scan_progress(40, 120, 5, "PSX/Named_Snaps/g0.png")
        assert dlg.progress.minimum() == 0 and dlg.progress.maximum() == 120
        assert dlg.progress.value() == 40
        assert "40 / 120" in dlg.png_summary_lbl.text()

        dlg._on_png_scan_finished(entries)
        assert dlg.progress.minimum() == 0 and dlg.progress.maximum() == 100
        assert dlg.progress.value() == 100
    finally:
        dlg.close()


def test_chd_conversion_hides_console_streams_log_and_summarizes_errors(
    tmp_path: Path, monkeypatch
) -> None:
    ra = tmp_path / "ra"
    (ra / "playlists").mkdir(parents=True)
    disc_dir = tmp_path / "disc"
    disc_dir.mkdir()
    cue = disc_dir / "Game.cue"
    cue.write_text('FILE "Game.bin" BINARY\n  TRACK 01 MODE2/2352\n', encoding="utf-8")
    pl_file = ra / "playlists" / "PSX.lpl"
    pl_file.write_text('{"version":"1.5","items":[]}', encoding="utf-8")
    entry = ConvertibleDiscEntry(pl_file, "PSX", "Game", cue.as_posix(), cue, [], 100)
    chd_exe = tmp_path / "chdman.exe"
    chd_exe.write_bytes(b"exe")

    raw_output = (
        "".join(f"Compressing, {i}.0% complete...\r" for i in range(1, 100))
        + "Compressing, 100.0% complete...\r\n"
        + "Error opening input file (Game.bin)\n"
    ).encode("utf-8")

    captured: dict[str, object] = {}

    class _StreamingFailPopen:
        def __init__(self, cmd, **kwargs):
            captured["cmd"] = cmd
            captured["stderr"] = kwargs.get("stderr")
            captured["creationflags"] = kwargs.get("creationflags")
            self.stdout = io.BytesIO(raw_output)
            self.returncode = 1

        def poll(self):
            return self.returncode

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return self.returncode

    monkeypatch.setattr("retroarch_companion.storage_optimizer.subprocess.Popen", _StreamingFailPopen)
    log_events: list[tuple[str, bool]] = []

    with pytest.raises(RuntimeError) as exc_info:
        convert_disc_to_chd(
            entry,
            ra,
            chd_exe,
            overwrite=True,
            log_cb=lambda line, rep: log_events.append((line, rep)),
        )

    assert captured["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert captured["stderr"] == subprocess.STDOUT
    assert any(rep is True for _line, rep in log_events)
    assert any(line == "Error opening input file (Game.bin)" and rep is False for line, rep in log_events)

    err_text = str(exc_info.value)
    assert "\n" not in err_text
    assert len(err_text) < 300
    assert "Error opening input file" in err_text


def test_optimizer_dialog_chd_live_log_and_compact_message_box(tmp_path: Path, monkeypatch) -> None:
    _app()
    ra = tmp_path / "ra"
    (ra / "thumbnails").mkdir(parents=True)
    dlg = OptimizerDialog(ra, [])
    try:
        assert dlg.chd_log.isReadOnly()

        dlg._append_chd_log("Start", False)
        dlg._append_chd_log("Compressing, 10%", True)
        dlg._append_chd_log("Compressing, 50%", True)
        dlg._append_chd_log("Done", False)
        assert dlg.chd_log.toPlainText().splitlines() == ["Start", "Compressing, 50%", "Done"]

        shown: list[tuple[str, str]] = []
        monkeypatch.setattr(
            QMessageBox,
            "warning",
            staticmethod(lambda _parent, title, text: shown.append((title, text))),
        )
        monkeypatch.setattr(dlg, "_scan_cues", lambda: None)

        huge_errors = [
            f"Game {i}: " + "\n".join(f"Compressing, {k}% complete..." for k in range(60))
            for i in range(10)
        ]
        dlg._on_chd_finished(0, 0, huge_errors)

        assert len(shown) == 1
        msg_lines = shown[0][1].splitlines()
        assert len(msg_lines) <= 12
        assert all(len(line) <= 200 for line in msg_lines)
    finally:
        dlg.close()


def test_chdman_path_config_roundtrip_and_dialog_persistence(tmp_path: Path, monkeypatch) -> None:
    _app()
    ra = tmp_path / "ra"
    (ra / "thumbnails").mkdir(parents=True)
    fake_chdman = tmp_path / "tools1" / "chdman.exe"
    fake_chdman.parent.mkdir(parents=True)
    fake_chdman.write_bytes(b"stub1")
    other_chdman = tmp_path / "tools2" / "chdman.exe"
    other_chdman.parent.mkdir(parents=True)
    other_chdman.write_bytes(b"stub2")

    cfg_path = tmp_path / "config.json"
    cfg = AppConfig(retroarch_dir=str(ra), chdman_path=str(fake_chdman))
    cfg.save(cfg_path)
    reloaded = AppConfig.load(cfg_path)
    assert reloaded.chdman_path == str(fake_chdman)

    saved: list[str] = []
    dlg = OptimizerDialog(
        ra,
        [],
        chdman_path=reloaded.chdman_path,
        on_chdman_path_changed=saved.append,
    )
    try:
        assert dlg.chdman_edit.text() == str(fake_chdman)

        monkeypatch.setattr(
            QFileDialog,
            "getOpenFileName",
            staticmethod(lambda *_a, **_kw: (str(other_chdman), "")),
        )
        dlg._browse_chdman()
        assert dlg.chdman_edit.text() == str(other_chdman)
        assert saved[-1] == str(other_chdman)

        dlg.chdman_edit.setText(str(fake_chdman))
        dlg._on_chdman_editing_finished()
        assert saved[-1] == str(fake_chdman)

        prev_count = len(saved)
        dlg.chdman_edit.setText(str(tmp_path / "missing" / "chdman.exe"))
        dlg._on_chdman_editing_finished()
        assert len(saved) == prev_count
    finally:
        dlg.close()


def test_scan_heavy_thumbnails_size_only_and_persistent_dim_cache(
    tmp_path: Path, monkeypatch
) -> None:
    _app()
    import retroarch_companion.storage_optimizer as so

    ra = tmp_path / "ra"
    snap_dir = ra / "thumbnails" / "PSX" / "Named_Snaps"
    snap_dir.mkdir(parents=True)

    # 1) Small low-res PNG (< 15 KB, 64x64)
    img_low = QImage(64, 64, QImage.Format.Format_RGBA8888)
    img_low.fill(QColor(20, 40, 60))
    assert img_low.save(str(snap_dir / "small_lowres.png"), "PNG")

    # 2) Small high-res PNG (< 15 KB, 640x480 solid)
    img_high = QImage(640, 480, QImage.Format.Format_RGBA8888)
    img_high.fill(QColor(80, 160, 220))
    assert img_high.save(str(snap_dir / "small_highres.png"), "PNG")

    # 3) Large noisy PNG (> 15 KB, 1024x1024)
    import random

    rng = random.Random(42)
    img_big = QImage(1024, 1024, QImage.Format.Format_ARGB32)
    img_big.fill(QColor(40, 120, 200))
    for i in range(250):
        for j in range(250):
            img_big.setPixelColor(i, j, QColor(rng.randrange(256), rng.randrange(256), rng.randrange(256)))
    big_path = snap_dir / "big_heavy.png"
    assert img_big.save(str(big_path), "PNG")
    assert big_path.stat().st_size > 15 * 1024
    assert (snap_dir / "small_highres.png").stat().st_size < 15 * 1024

    orig_read_dims = so.read_png_dimensions
    read_calls = 0

    def _spy_read_dims(path: Path):
        nonlocal read_calls
        read_calls += 1
        return orig_read_dims(path)

    monkeypatch.setattr(so, "read_png_dimensions", _spy_read_dims)

    # Size-only mode skips opening both small files completely
    size_entries = scan_heavy_thumbnails(
        ra, min_size_kb=15, max_dim=512, size_only=True
    )
    assert [e.rel_path for e in size_entries] == ["PSX/Named_Snaps/big_heavy.png"]
    assert (size_entries[0].width, size_entries[0].height) == (1024, 1024)
    assert read_calls == 1

    # Full mode with persistent cache: 1st scan reads headers and writes cache
    cache_dir = tmp_path / "cache"
    read_calls = 0
    full_1 = scan_heavy_thumbnails(
        ra, min_size_kb=15, max_dim=512, size_only=False, cache_dir=cache_dir
    )
    assert {e.rel_path for e in full_1} == {
        "PSX/Named_Snaps/big_heavy.png",
        "PSX/Named_Snaps/small_highres.png",
    }
    assert read_calls == 3

    # 2nd scan with unchanged files uses cache -> 0 file header reads
    read_calls = 0
    full_2 = scan_heavy_thumbnails(
        ra, min_size_kb=15, max_dim=512, size_only=False, cache_dir=cache_dir
    )
    assert [e.rel_path for e in full_2] == [e.rel_path for e in full_1]
    assert read_calls == 0

    # Updating 1 file invalidates only that entry -> 1 header read
    img_new = QImage(700, 700, QImage.Format.Format_RGBA8888)
    img_new.fill(QColor(1, 2, 3))
    low_path = snap_dir / "small_lowres.png"
    assert img_new.save(str(low_path), "PNG")
    read_calls = 0
    full_3 = scan_heavy_thumbnails(
        ra, min_size_kb=15, max_dim=512, size_only=False, cache_dir=cache_dir
    )
    assert read_calls == 1
    assert "PSX/Named_Snaps/small_lowres.png" in {e.rel_path for e in full_3}


def test_optimizer_dialog_cancel_button_enables_during_png_scan(
    tmp_path: Path, monkeypatch
) -> None:
    app = _app()
    ra = tmp_path / "ra"
    (ra / "thumbnails").mkdir(parents=True)
    dlg = OptimizerDialog(ra, [], cache_dir=tmp_path / "cache")
    started_ev = threading.Event()
    cancel_seen = threading.Event()

    def _blocking_scan(*_args, cancel_event=None, **_kwargs):
        started_ev.set()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                cancel_seen.set()
                return []
            time.sleep(0.02)
        return []

    monkeypatch.setattr("retroarch_companion.ui.optimizer_dialog.scan_heavy_thumbnails", _blocking_scan)
    try:
        assert not dlg.btn_cancel.isEnabled()
        dlg._scan_pngs()
        assert started_ev.wait(timeout=2.0)

        # Wait briefly for Qt worker.started signal / _update_cancel_button
        wait_dl = time.monotonic() + 1.0
        while time.monotonic() < wait_dl and not dlg.btn_cancel.isEnabled():
            app.processEvents()
            time.sleep(0.01)
        assert dlg.btn_cancel.isEnabled() is True

        dlg._cancel_active_operation()
        assert not dlg.btn_cancel.isEnabled()

        fin_dl = time.monotonic() + 3.0
        while time.monotonic() < fin_dl and dlg._png_scan_worker is not None:
            app.processEvents()
            time.sleep(0.01)

        assert cancel_seen.is_set() is True
        assert dlg._png_scan_worker is None
        assert not dlg.btn_cancel.isEnabled()
    finally:
        dlg.close()


def test_cheat_dialog_shows_progress_while_loading_system_list(tmp_path):
    from PyQt6.QtWidgets import QApplication
    from retroarch_companion.cheat_manager import LibretroCheatsClient
    from retroarch_companion.ui.cheat_dialog import CheatDialog

    QApplication.instance() or QApplication([])
    dlg = CheatDialog(tmp_path, cheats_client=LibretroCheatsClient(cache_dir=tmp_path / "c"))
    try:
        dlg.remote_sys_combo.addItem("Sony - PlayStation", "Sony - PlayStation")
        dlg._remote_files = ["old.cht"]
        dlg._rebuild_remote_list()
        dlg._load_remote_files()
        assert not dlg.remote_progress.isHidden()
        assert not dlg.btn_remote_cancel.isHidden()
        assert dlg.remote_list.count() == 0  # stale list cleared immediately
        dlg._cancel_remote_load()
        assert dlg.remote_progress.isHidden()
    finally:
        dlg.close()
