"""Tests for conservative orphan cleanup and broken playlist core detection/repair."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QDialog
from PyQt6.QtWidgets import QApplication

from retroarch_companion.cleanup_manager import (
    OrphanFileEntry,
    execute_cleanup,
    execute_cleanup_plan,
    find_broken_playlist_cores,
    find_orphan_game_bezels,
    find_orphan_overlay_configs,
    find_orphan_thumbnails,
    plan_cleanup,
    replace_playlist_core,
)
from retroarch_companion.models import GameEntry, PlaylistInfo
from retroarch_companion.ui.cleanup_dialog import CleanupDialog, _CleanupPreviewDialog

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


def test_orphan_detectors_are_conservative_and_protect_active_files(tmp_path: Path) -> None:
    snaps = tmp_path / "thumbnails" / "AutoBleem" / "Named_Snaps"
    snaps.mkdir(parents=True)
    (snaps / "Alundra.png").write_bytes(b"a" * 100)
    (snaps / "Deleted Game.png").write_bytes(b"b" * 200)

    cfg_pcsx = tmp_path / "config" / "PCSX-ReARMed"
    cfg_pcsx.mkdir(parents=True)
    (cfg_pcsx / "PCSX-ReARMed.cfg").write_text(
        'input_overlay = ":/overlay/Bezels/Sony-PlayStation.cfg"\n', encoding="utf-8"
    )
    (cfg_pcsx / "Alundra (USA).cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/PSX/Alundra (USA).cfg"\n', encoding="utf-8"
    )
    (cfg_pcsx / "CustomVideoOnly.cfg").write_text('video_smooth = "true"\n', encoding="utf-8")
    (cfg_pcsx / "Removed Game (USA).cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/PSX/Removed Game (USA).cfg"\n', encoding="utf-8"
    )

    gb_psx = tmp_path / "overlay" / "GameBezels" / "PSX"
    gb_psx.mkdir(parents=True)
    (gb_psx / "Alundra (USA).cfg").write_text("overlay0_overlay = Alundra_(USA).png\n", encoding="utf-8")
    (gb_psx / "Alundra_(USA).png").write_bytes(b"p" * 300)
    (gb_psx / "Sony-PlayStation.png").write_bytes(b"s" * 400)
    (gb_psx / "Unused Bezel.cfg").write_text("overlay0_overlay = Unused_Bezel.png\n", encoding="utf-8")
    (gb_psx / "Unused_Bezel.png").write_bytes(b"u" * 500)

    pl = PlaylistInfo(
        name="AutoBleem",
        file_path=tmp_path / "playlists" / "AutoBleem.lpl",
        games=[GameEntry("Alundra", "/Games/Alundra (USA)/Alundra (USA).chd", "Alundra", "AutoBleem")],
    )

    thumb_orphans = find_orphan_thumbnails(tmp_path, [pl])
    assert [e.abs_path.name for e in thumb_orphans] == ["Deleted Game.png"]

    cfg_orphans = find_orphan_overlay_configs(tmp_path, [pl])
    assert [e.abs_path.name for e in cfg_orphans] == ["Removed Game (USA).cfg"]

    bezel_orphans = find_orphan_game_bezels(tmp_path)
    bezel_names = {e.abs_path.name for e in bezel_orphans}
    assert bezel_names == {"Unused Bezel.cfg", "Unused_Bezel.png"}

    q_dir = tmp_path / "quarantine"
    count, reclaimed, errors = execute_cleanup(thumb_orphans, tmp_path, q_dir)
    assert count == 1
    assert reclaimed == 200
    assert errors == []
    assert not (snaps / "Deleted Game.png").exists()
    assert (q_dir / "thumbnails" / "AutoBleem" / "Named_Snaps" / "Deleted Game.png").is_file()

    count2, _, errors2 = execute_cleanup(cfg_orphans, tmp_path, None)
    assert count2 == 1
    assert errors2 == []
    assert not (cfg_pcsx / "Removed Game (USA).cfg").exists()


def test_cleanup_plan_preview_uses_actual_collision_safe_destination(tmp_path: Path) -> None:
    _ensure_qapp()
    source = tmp_path / "thumbnails" / "PSX" / "Named_Snaps" / "Unused.png"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"orphan-data")
    quarantine = tmp_path / "quarantine"
    existing_target = quarantine / "thumbnails" / "PSX" / "Named_Snaps" / "Unused.png"
    existing_target.parent.mkdir(parents=True)
    existing_target.write_bytes(b"preserve-this")
    entry = OrphanFileEntry(
        category="thumbnails",
        rel_path="thumbnails/PSX/Named_Snaps/Unused.png",
        abs_path=source,
        size_bytes=source.stat().st_size,
        reason="not referenced",
    )

    plan = plan_cleanup([entry], tmp_path, quarantine)
    preview = _CleanupPreviewDialog(plan, quarantine=True)
    try:
        assert plan[0].destination_path == existing_target.with_name("Unused_1.png")
        assert preview.table.item(0, 0).text() == entry.rel_path
        assert preview.table.item(0, 2).text() == str(plan[0].destination_path)
        assert preview.table.item(0, 3).text()
        assert source.is_file()  # Creating the preview must not change files.
        assert existing_target.read_bytes() == b"preserve-this"
    finally:
        preview.reject()

    processed, reclaimed, errors = execute_cleanup_plan(plan, tmp_path, quarantine)
    assert (processed, reclaimed, errors) == (1, len(b"orphan-data"), [])
    assert not source.exists()
    assert existing_target.read_bytes() == b"preserve-this"
    assert plan[0].destination_path.read_bytes() == b"orphan-data"


def test_cleanup_plan_refuses_files_changed_after_preview(tmp_path: Path) -> None:
    source = tmp_path / "thumbnails" / "PSX" / "Unused.png"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"before")
    entry = OrphanFileEntry("thumbnails", "thumbnails/PSX/Unused.png", source, 6, "orphan")
    plan = plan_cleanup([entry], tmp_path, None)
    source.write_bytes(b"changed-after-preview")

    processed, reclaimed, errors = execute_cleanup_plan(plan, tmp_path, None)

    assert processed == 0
    assert reclaimed == 0
    assert "changed since preview" in errors[0]
    assert source.read_bytes() == b"changed-after-preview"


def test_cleanup_plan_refuses_same_size_content_change(tmp_path: Path) -> None:
    source = tmp_path / "thumbnails" / "PSX" / "Unused.png"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"before")
    entry = OrphanFileEntry("thumbnails", "thumbnails/PSX/Unused.png", source, 6, "orphan")
    plan = plan_cleanup([entry], tmp_path, None)
    source.write_bytes(b"after!")

    processed, reclaimed, errors = execute_cleanup_plan(plan, tmp_path, None)

    assert (processed, reclaimed) == (0, 0)
    assert "changed since preview" in errors[0]
    assert source.read_bytes() == b"after!"


def test_cancelling_cleanup_preview_does_not_execute_plan(
    tmp_path: Path, monkeypatch
) -> None:
    _ensure_qapp()
    import retroarch_companion.ui.cleanup_dialog as cleanup_ui

    source = tmp_path / "thumbnails" / "PSX" / "Unused.png"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"keep-until-confirmed")
    entry = OrphanFileEntry(
        "thumbnails", "thumbnails/PSX/Unused.png", source, source.stat().st_size, "orphan"
    )
    dlg = CleanupDialog(tmp_path, [])
    shown_plans = []

    class _CancelledPreview:
        def __init__(self, actions, _quarantine, _parent):
            shown_plans.append(actions)

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr(cleanup_ui, "_CleanupPreviewDialog", _CancelledPreview)
    monkeypatch.setattr(
        cleanup_ui,
        "execute_cleanup_plan",
        lambda *_args: (_ for _ in ()).throw(AssertionError("plan must not execute")),
    )
    try:
        dlg._all_orphans = [entry]
        dlg._rebuild_orphan_table()
        dlg._set_all_checked(True)
        dlg._run_cleanup()

        assert len(shown_plans) == 1
        assert shown_plans[0][0].entry is entry
        assert source.read_bytes() == b"keep-until-confirmed"
    finally:
        dlg.close()


def test_find_and_replace_broken_playlist_cores(tmp_path: Path) -> None:
    cores_dir = tmp_path / "cores"
    cores_dir.mkdir(parents=True)
    (cores_dir / "pcsx_rearmed_libretro.so").write_bytes(b"elf")

    pl_dir = tmp_path / "playlists"
    pl_dir.mkdir(parents=True)
    ab_lpl = pl_dir / "AutoBleem.lpl"
    ab_lpl.write_text(
        json.dumps(
            {
                "version": "1.4",
                "default_core_path": "",
                "items": [
                    {
                        "path": "/media/Games/A/A.chd",
                        "label": "A",
                        "core_path": "/media/retroarch/cores/km_pcsx_rearmed_neon_libretro.so",
                        "core_name": "DETECT",
                    },
                    {
                        "path": "/media/Games/B/B.chd",
                        "label": "B",
                        "core_path": "/media/retroarch/cores/km_pcsx_rearmed_neon_libretro.so",
                        "core_name": "DETECT",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    pl = PlaylistInfo(name="AutoBleem", file_path=ab_lpl, games=[])

    broken = find_broken_playlist_cores(tmp_path, [pl])
    assert len(broken) == 1
    assert broken[0].missing_core_path == "/media/retroarch/cores/km_pcsx_rearmed_neon_libretro.so"
    assert broken[0].affected_items == 2

    updated = replace_playlist_core(ab_lpl, broken[0].missing_core_path, "pcsx_rearmed_libretro.so")
    assert updated == 2
    assert find_broken_playlist_cores(tmp_path, [pl]) == []

    reloaded = json.loads(ab_lpl.read_text(encoding="utf-8"))
    assert reloaded["items"][0]["core_path"] == "/media/retroarch/cores/pcsx_rearmed_libretro.so"


def test_cleanup_dialog_headless_scan(tmp_path: Path) -> None:
    app = _ensure_qapp()
    (tmp_path / "cores").mkdir(parents=True)
    (tmp_path / "cores" / "pcsx_rearmed_libretro.so").write_bytes(b"elf")
    snaps = tmp_path / "thumbnails" / "AutoBleem" / "Named_Snaps"
    snaps.mkdir(parents=True)
    (snaps / "Ghost.png").write_bytes(b"g" * 50)
    pl_file = tmp_path / "playlists" / "AutoBleem.lpl"
    pl_file.parent.mkdir(parents=True)
    pl_file.write_text(
        json.dumps(
            {
                "version": "1.4",
                "items": [
                    {
                        "path": "/Games/A.chd",
                        "label": "A",
                        "core_path": "/media/retroarch/cores/km_pcsx_rearmed_neon_libretro.so",
                        "core_name": "DETECT",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    pl = PlaylistInfo(
        name="AutoBleem",
        file_path=pl_file,
        games=[GameEntry("A", "/Games/A.chd", "A", "AutoBleem")],
    )

    dlg = CleanupDialog(tmp_path, [pl])
    try:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            app.processEvents()
            if dlg.orphan_table.rowCount() == 1 and dlg.cores_table.rowCount() == 1:
                break
            time.sleep(0.01)
        assert dlg.orphan_table.rowCount() == 1
        assert dlg.cores_table.rowCount() == 1
        assert dlg.chk_quarantine.isChecked() is True
        assert dlg.progress_bar.isHidden() is True
        assert dlg.btn_cancel_scan.isEnabled() is False
        assert dlg.btn_rescan.isEnabled() is True
    finally:
        dlg.close()


def test_cleanup_scan_progress_and_cancel(tmp_path: Path, monkeypatch) -> None:
    import threading
    from retroarch_companion.i18n import tr

    app = _ensure_qapp()
    (tmp_path / "cores").mkdir(parents=True)
    (tmp_path / "cores" / "pcsx_rearmed_libretro.so").write_bytes(b"elf")
    snaps = tmp_path / "thumbnails" / "AutoBleem" / "Named_Snaps"
    snaps.mkdir(parents=True)
    (snaps / "Ghost.png").write_bytes(b"g" * 50)
    cfg_dir = tmp_path / "config" / "PCSX-ReARMed"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "Unused.cfg").write_text('input_overlay = ":/overlay/GameBezels/PSX/Unused.cfg"\n', encoding="utf-8")
    gb_psx = tmp_path / "overlay" / "GameBezels" / "PSX"
    gb_psx.mkdir(parents=True)
    (gb_psx / "Orphan.png").write_bytes(b"x" * 10)
    pl_file = tmp_path / "playlists" / "AutoBleem.lpl"
    pl_file.parent.mkdir(parents=True)
    pl_file.write_text(json.dumps({"version": "1.5", "items": []}), encoding="utf-8")
    pl = PlaylistInfo(
        name="AutoBleem",
        file_path=pl_file,
        games=[GameEntry("A", "/Games/A.chd", "A", "AutoBleem")],
    )

    # 1. Backend progress_cb & cancel_cb
    seen: list[tuple[int, int, str]] = []
    assert len(find_orphan_thumbnails(tmp_path, [pl], progress_cb=lambda d, t, s: seen.append((d, t, s)))) == 1
    assert find_orphan_thumbnails(tmp_path, [pl], cancel_cb=lambda: True) == []
    assert len(find_orphan_overlay_configs(tmp_path, [pl], progress_cb=lambda d, t, s: seen.append((d, t, s)))) == 1
    assert find_orphan_overlay_configs(tmp_path, [pl], cancel_cb=lambda: True) == []
    assert len(find_orphan_game_bezels(tmp_path, progress_cb=lambda d, t, s: seen.append((d, t, s)))) == 1
    assert find_orphan_game_bezels(tmp_path, cancel_cb=lambda: True) == []
    assert find_broken_playlist_cores(tmp_path, [pl], progress_cb=lambda d, t, s: seen.append((d, t, s))) == []
    assert find_broken_playlist_cores(tmp_path, [pl], cancel_cb=lambda: True) == []
    assert len(seen) >= 4

    # 2. CleanupDialog progress bar + Cancel button during active scan
    entered_stage = threading.Event()
    release_stage = threading.Event()

    def _paused_bezels(ra_dir: Path, *, progress_cb=None, cancel_cb=None):
        if progress_cb is not None:
            progress_cb(1, 2, "Paused stage")
        entered_stage.set()
        release_stage.wait(timeout=3.0)
        if cancel_cb is not None and cancel_cb():
            return []
        return []

    monkeypatch.setattr("retroarch_companion.ui.cleanup_dialog.find_orphan_game_bezels", _paused_bezels)

    dlg = CleanupDialog(tmp_path, [pl])
    try:
        assert entered_stage.wait(timeout=3.0)
        app.processEvents()
        assert dlg.progress_bar.isHidden() is False
        assert dlg.btn_cancel_scan.isEnabled() is True
        assert dlg.btn_rescan.isEnabled() is False

        dlg.btn_cancel_scan.click()
        app.processEvents()
        assert dlg.btn_cancel_scan.isEnabled() is False
        release_stage.set()

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            app.processEvents()
            if dlg._scan_worker is None and dlg.progress_bar.isHidden():
                break
            time.sleep(0.01)

        assert dlg.progress_bar.isHidden() is True
        assert dlg.btn_cancel_scan.isEnabled() is False
        assert dlg.btn_rescan.isEnabled() is True
        assert dlg.status_lbl.text() == tr("Сканирование отменено")
    finally:
        release_stage.set()
        dlg.close()
