"""Tests for atomic writes, ThumbStatus.set_has, and non-blocking async UI flows."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QByteArray, QBuffer, QIODevice
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QApplication

from retroarch_companion.config import AppConfig
from retroarch_companion.libretro_client import LibretroClient, RepoIndex, write_bytes_atomic
from retroarch_companion.matcher import GameMatcher
from retroarch_companion.models import DownloadSummary, GameEntry, MatchCandidate, PlaylistInfo, ThumbStatus
from retroarch_companion.ui.main_window import MainWindow
from retroarch_companion.ui.match_dialog import MatchDialog
from retroarch_companion.workers import DownloadWorker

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


def _make_valid_png_bytes() -> bytes:
    _ensure_qapp()
    img = QImage(4, 4, QImage.Format.Format_RGBA8888)
    img.fill(0xFF336699)
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    assert img.save(buf, "PNG")
    buf.close()
    return bytes(ba)


def _pump_until(predicate, timeout_s: float = 3.0) -> None:
    app = _ensure_qapp()
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    app.processEvents()
    assert predicate(), "Timed out waiting for async UI condition"


def test_write_bytes_atomic_leaves_no_tmp_files(tmp_path: Path) -> None:
    dest = tmp_path / "Named_Snaps" / "Test Game (USA).png"
    payload = _make_valid_png_bytes()

    write_bytes_atomic(dest, payload)

    assert dest.is_file()
    assert dest.read_bytes() == payload
    tmp_leftovers = [p for p in dest.parent.iterdir() if p.name != dest.name]
    assert tmp_leftovers == []


def test_thumb_status_set_has(tmp_path: Path) -> None:
    status = ThumbStatus(
        snaps=False,
        titles=False,
        boxarts=False,
        snaps_path=tmp_path / "s.png",
        titles_path=tmp_path / "t.png",
        boxarts_path=tmp_path / "b.png",
    )
    status.set_has("Named_Snaps", True)
    status.set_has("Named_Boxarts", True)
    assert status.snaps is True
    assert status.titles is False
    assert status.boxarts is True

    with pytest.raises(ValueError):
        status.set_has("Invalid_Type", True)


def test_mainwindow_async_preview_fuzzy_match_and_incremental_finish(
    tmp_path: Path,
) -> None:
    _ensure_qapp()
    ra_dir = tmp_path / "retroarch"
    pl_dir = ra_dir / "playlists"
    snaps_dir = ra_dir / "thumbnails" / "TestPS1" / "Named_Snaps"
    pl_dir.mkdir(parents=True)
    snaps_dir.mkdir(parents=True)

    png_bytes = _make_valid_png_bytes()
    (snaps_dir / "Doom (USA).png").write_bytes(png_bytes)

    (pl_dir / "TestPS1.lpl").write_text(
        json.dumps(
            {
                "version": "1.0",
                "items": [
                    {"path": "/roms/Doom (USA).chd", "label": "Doom (USA)"},
                    {
                        "path": "/roms/Legend of Dragoon.chd",
                        "label": "Legend of Dragoon- The (USA) (Disc 1)",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    cfg = AppConfig(
        retroarch_dir=str(ra_dir),
        enabled_types=["Named_Snaps", "Named_Titles"],
        repo_overrides={"TestPS1": "Test_-_PS1"},
    )
    win = MainWindow(config=cfg)
    try:
        idx = RepoIndex(
            repo_name="Test_-_PS1",
            snaps={"Doom (USA)", "Legend of Dragoon, The (USA)"},
            titles={"Doom (USA)", "Legend of Dragoon, The (USA)"},
            boxarts={"Doom (USA)", "Legend of Dragoon, The (USA)"},
            all_names=["Doom (USA)", "Legend of Dragoon, The (USA)"],
        )
        win._matchers["Test_-_PS1"] = GameMatcher(idx)
        win._rebuild_games_table()

        # 1. LocalPreviewWorker loads Doom's snap asynchronously
        _pump_until(
            lambda: "4×4 px" in win.preview_cards["Named_Snaps"].meta_label.text()
        )
        assert not win.preview_cards["Named_Snaps"].image_label.pixmap().isNull()

        # 2. MatchWorker fills fuzzy match asynchronously in column 4
        _pump_until(
            lambda: "Legend of Dragoon, The (USA)" in win.games_table.item(1, 4).text()
        )

        # 3. _on_download_finished updates rows incrementally without clearing playlist_combo
        combo_before = [
            win.playlist_combo.itemData(i) for i in range(win.playlist_combo.count())
        ]
        pl = win._current_playlist()
        assert pl is not None
        titles_path = pl.statuses[0].path_for("Named_Titles")
        titles_path.parent.mkdir(parents=True, exist_ok=True)
        titles_path.write_bytes(png_bytes)
        pl.statuses[0].set_has("Named_Titles", True)

        win._on_game_updated("TestPS1", 0)
        win._on_download_finished(
            DownloadSummary(downloaded_files=1, games_processed=1, games_not_found=0)
        )

        combo_after = [
            win.playlist_combo.itemData(i) for i in range(win.playlist_combo.count())
        ]
        assert combo_after == combo_before
        assert win.games_table.item(0, 2).text() == "✓"
        _pump_until(
            lambda: "4×4 px" in win.preview_cards["Named_Titles"].meta_label.text()
        )
    finally:
        win.close()


def test_match_dialog_direct_save_from_cached_bytes_is_async(tmp_path: Path) -> None:
    _ensure_qapp()
    png_bytes = _make_valid_png_bytes()
    idx = RepoIndex(
        repo_name="Sony_-_PlayStation",
        snaps={"Doom (USA)"},
        titles={"Doom (USA)"},
        boxarts={"Doom (USA)"},
        all_names=["Doom (USA)"],
    )
    matcher = GameMatcher(idx)
    client = LibretroClient(cache_dir=tmp_path / "cache")
    game = GameEntry(
        label="Doom (USA)",
        path="/roms/Doom (USA).chd",
        sanitized_name="Doom (USA)",
        playlist_name="Sony - PlayStation",
    )
    dest_boxart = tmp_path / "thumbs" / "Named_Boxarts" / "Doom (USA).png"
    status = ThumbStatus(
        snaps=False,
        titles=False,
        boxarts=False,
        snaps_path=tmp_path / "thumbs" / "Named_Snaps" / "Doom (USA).png",
        titles_path=tmp_path / "thumbs" / "Named_Titles" / "Doom (USA).png",
        boxarts_path=dest_boxart,
    )

    dlg = MatchDialog(
        game=game,
        index=idx,
        matcher=matcher,
        client=client,
        status=status,
    )
    try:
        dlg._preview_timer.stop()
        dlg._candidates = [
            MatchCandidate(
                remote_name="Doom (USA)",
                score=1.0,
                reason="Test",
                has_snap=True,
                has_title=True,
                has_boxart=True,
            )
        ]
        dlg._set_candidates(dlg._candidates)
        dlg.table.selectRow(0)
        dlg._preview_timer.stop()
        dlg._preview_bytes["Named_Boxarts"] = png_bytes

        emitted: list[tuple[str, str]] = []
        dlg.thumbnail_downloaded.connect(lambda t, r: emitted.append((t, r)))

        dlg._download_single_type("Named_Boxarts")
        _pump_until(lambda: len(emitted) == 1)

        assert emitted == [("Named_Boxarts", "Doom (USA)")]
        assert dest_boxart.is_file()
        assert dest_boxart.read_bytes() == png_bytes
        assert [p.name for p in dest_boxart.parent.iterdir()] == ["Doom (USA).png"]
    finally:
        dlg.close()


def test_download_worker_cancel_skips_404_and_stops(tmp_path: Path) -> None:
    _ensure_qapp()
    png_bytes = _make_valid_png_bytes()
    idx = RepoIndex(
        repo_name="Sony_-_PlayStation",
        snaps={"Game A (USA)", "Game B (USA)", "Game C (USA)"},
        titles=set(),
        boxarts=set(),
        all_names=["Game A (USA)", "Game B (USA)", "Game C (USA)"],
    )
    matcher = GameMatcher(idx)
    client = LibretroClient(cache_dir=tmp_path / "cache")

    cfg = AppConfig(retroarch_dir=str(tmp_path), download_workers=1)
    games = [
        GameEntry("Game A (USA)", "/roms/A.chd", "Game A (USA)", "Sony - PlayStation"),
        GameEntry("Game B (USA)", "/roms/B.chd", "Game B (USA)", "Sony - PlayStation"),
        GameEntry("Game C (USA)", "/roms/C.chd", "Game C (USA)", "Sony - PlayStation"),
    ]
    statuses = {
        i: ThumbStatus(
            snaps=False,
            titles=False,
            boxarts=False,
            snaps_path=tmp_path / "thumbnails" / "Sony - PlayStation" / "Named_Snaps" / f"{g.sanitized_name}.png",
            titles_path=tmp_path / "thumbnails" / "Sony - PlayStation" / "Named_Titles" / f"{g.sanitized_name}.png",
            boxarts_path=tmp_path / "thumbnails" / "Sony - PlayStation" / "Named_Boxarts" / f"{g.sanitized_name}.png",
        )
        for i, g in enumerate(games)
    }
    pl = PlaylistInfo(
        name="Sony - PlayStation",
        file_path=tmp_path / "playlists" / "Sony - PlayStation.lpl",
        games=games,
        statuses=statuses,
        repo_name="Sony_-_PlayStation",
    )

    worker = DownloadWorker(
        client=client,
        config=cfg,
        tasks=[(pl, [0, 1, 2])],
        thumb_types=["Named_Snaps"],
        existing_matchers={"Sony_-_PlayStation": matcher},
    )

    calls = 0

    def fake_dl(_repo, _ttype, _remote, dest: Path, branch="HEAD") -> bool:
        nonlocal calls
        calls += 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(png_bytes)
        if calls == 1:
            worker.cancel()
        return True

    client.download_thumbnail = fake_dl  # type: ignore[method-assign]
    summaries: list[DownloadSummary] = []
    worker.finished_summary.connect(summaries.append)
    worker.run()

    assert len(summaries) == 1
    assert summaries[0].cancelled is True
    assert summaries[0].games_not_found == 0
    assert summaries[0].not_found_entries == []
    assert calls < 3


def test_download_finished_status_and_progress_bar_consistency(tmp_path: Path) -> None:
    from retroarch_companion.i18n import get_language, set_language

    _ensure_qapp()
    ra = tmp_path / "ra"
    (ra / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra))
    win = MainWindow(config=cfg)
    prev_lang = get_language()
    try:
        set_language("en")
        win.progress_bar.setRange(0, 100)
        win.progress_bar.setValue(39)

        # Fatal abort keeps progress bar at 39% and does NOT say "Done"
        win._on_download_finished(
            DownloadSummary(
                downloaded_files=10,
                games_processed=39,
                aborted=True,
                errors=["[WinError 1392] corrupted"],
            )
        )
        assert win.progress_bar.value() == 39
        assert win.status_label.text() != "Done"
        assert "error" in win.status_label.text().lower()

        # Normal completion with non-fatal errors completes progress bar to 100% and shows error count
        win.progress_bar.setValue(95)
        win._on_download_finished(
            DownloadSummary(
                downloaded_files=99,
                games_processed=100,
                errors=["one file failed"],
            )
        )
        assert win.progress_bar.value() == 100
        assert "1" in win.status_label.text()

        # Clean normal completion sets progress bar to 100% and says "Done"
        win.progress_bar.setValue(0)
        win._on_download_finished(DownloadSummary(downloaded_files=0, games_processed=0))
        assert win.progress_bar.value() == 100
        assert win.status_label.text() == "Done"
    finally:
        set_language(prev_lang)
        win.close()


def test_download_fs_corruption_warns_user_to_stop_and_check_fs(
    tmp_path: Path, monkeypatch
) -> None:
    import re
    from PyQt6.QtWidgets import QMessageBox
    from retroarch_companion.i18n import get_language, set_language

    _ensure_qapp()
    ra = tmp_path / "ra"
    (ra / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra))
    win = MainWindow(config=cfg)

    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda _parent, title, text: warnings.append((title, text)),
    )

    prev_lang = get_language()
    try:
        set_language("ru")
        win.progress_bar.setRange(0, 100)
        win.progress_bar.setValue(39)
        win._on_download_finished(
            DownloadSummary(
                aborted=True,
                fs_corruption_error="[WinError 1392] The file or directory is corrupted and unreadable",
                errors=["[WinError 1392] The file or directory is corrupted and unreadable"],
            )
        )
        assert win.progress_bar.value() == 39
        assert len(warnings) == 1
        assert "chkdsk" in warnings[0][1].lower()
        assert "поврежд" in warnings[0][1].lower()

        warnings.clear()
        set_language("en")
        win._on_download_finished(
            DownloadSummary(
                aborted=True,
                fs_corruption_error="[WinError 1392] corrupted",
                errors=["[WinError 1392] corrupted"],
            )
        )
        assert len(warnings) == 1
        assert "chkdsk" in warnings[0][1].lower()
        assert not re.search(r"[А-Яа-яЁё]", warnings[0][0])
        assert not re.search(r"[А-Яа-яЁё]", warnings[0][1])
    finally:
        set_language(prev_lang)
        win.close()


def test_download_errors_button_and_viewer_dialog(tmp_path: Path) -> None:
    import re
    from PyQt6.QtWidgets import QTableWidget
    from retroarch_companion.i18n import get_language, set_language

    _ensure_qapp()
    ra = tmp_path / "ra"
    (ra / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra))
    win = MainWindow(config=cfg)
    prev_lang = get_language()
    try:
        assert win.btn_download_errors.isHidden()

        set_language("en")
        win.retranslate_ui()
        win._on_download_finished(
            DownloadSummary(
                downloaded_files=10,
                games_processed=12,
                errors=[
                    (
                        "Game A (USA) [Named_Snaps]: Response is not a valid PNG: "
                        "https://raw.githubusercontent.com/libretro-thumbnails/"
                        "Atari_-_Lynx/HEAD/Named_Snaps/Game%20A%20%28USA%29.png"
                    ),
                    "Game B [Named_Titles]: HTTP 500",
                ],
            )
        )
        assert not win.btn_download_errors.isHidden()
        assert "2" in win.btn_download_errors.text()
        assert not re.search(r"[А-Яа-яЁё]", win.btn_download_errors.text())
        assert not re.search(r"[А-Яа-яЁё]", win.btn_download_errors.toolTip())

        dlg = win._build_download_errors_dialog()
        try:
            assert not re.search(r"[А-Яа-яЁё]", dlg.windowTitle())
            table = dlg.findChild(QTableWidget)
            assert table is not None
            assert table.rowCount() == 2
            assert table.columnCount() == 4
            for col in range(4):
                hdr = table.horizontalHeaderItem(col)
                assert hdr is not None
                assert not re.search(r"[А-Яа-яЁё]", hdr.text())
            assert table.item(0, 0).text() == "Game A (USA)"
            assert "Snaps" in table.item(0, 1).text()
            assert table.item(0, 2).text() == "Response is not a valid PNG"
            detail = table.item(0, 3).text()
            assert "Game A (USA).png" in detail
            assert "%20" not in detail and "%28" not in detail
            assert table.item(1, 0).text() == "Game B"
            assert table.item(1, 2).text() == "HTTP 500"
        finally:
            dlg.close()

        # Subsequent clean finish hides the button again
        win._on_download_finished(DownloadSummary(downloaded_files=1, games_processed=1))
        assert win.btn_download_errors.isHidden()
    finally:
        set_language(prev_lang)
        win.close()
