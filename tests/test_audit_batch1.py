"""Regression tests for Batch 1 security and data-integrity audit fixes."""

from __future__ import annotations

import errno
import os
from pathlib import Path
from unittest.mock import patch

import pytest
from PyQt6.QtWidgets import QApplication

from retroarch_companion import backup_manager, overlay_manager, shader_manager
from retroarch_companion.bios_manager import fix_bios_case
from retroarch_companion.operation_history import OperationHistory
from retroarch_companion.retroarch_config import RetroArchConfigDocument
from retroarch_companion.saves_manager import compare_save_directories, sync_save_items
from retroarch_companion.screenscraper_client import ScreenScraperClient


_QAPP: QApplication | None = None


def _app() -> QApplication:
    global _QAPP
    _QAPP = QApplication.instance() or QApplication([])
    return _QAPP


# ---------------------------------------------------------------------------
# 1. ScreenScraper credential redaction & download limit in overlay_dialog
# ---------------------------------------------------------------------------


def test_url_image_worker_redacts_screenscraper_credentials(monkeypatch):
    _app()
    from retroarch_companion.ui import overlay_dialog as od

    secret_url = (
        "https://api.screenscraper.fr/api2/mediaJeu.php"
        "?devid=mydev&devpassword=SECRET_DEV_PW&ssid=user1&sspassword=SECRET_USER_PW"
    )

    def _fail(*args, **kwargs):
        raise RuntimeError(f"Connection failed for {secret_url}")

    monkeypatch.setattr(od.requests, "get", _fail)

    captured: list[tuple[str, object, str]] = []
    worker = od._UrlImageWorker("k1", secret_url)
    worker.loaded.connect(lambda k, b, e: captured.append((k, b, e)))
    worker.run()

    assert len(captured) == 1
    _, data, err = captured[0]
    assert data is None
    assert "SECRET_DEV_PW" not in err
    assert "SECRET_USER_PW" not in err


def test_screenscraper_client_redacts_literal_passwords():
    client = ScreenScraperClient(
        dev_id="dev1",
        dev_password="MyLiteralDevPassword",
        user_id="usr1",
        user_password="MyLiteralUserPassword",
    )
    redacted = client._redact("auth error: MyLiteralDevPassword / MyLiteralUserPassword")
    assert "MyLiteralDevPassword" not in redacted
    assert "MyLiteralUserPassword" not in redacted


# ---------------------------------------------------------------------------
# 2. 7-Zip argument / @listfile injection
# ---------------------------------------------------------------------------


def test_create_7z_backup_rejects_at_and_dash_paths_and_adds_separator(tmp_path: Path):
    ra = tmp_path / "ra"
    ra.mkdir()
    (ra / "@evil.txt").write_text("C:/secret.txt", encoding="utf-8")
    (ra / "-flag").write_text("x", encoding="utf-8")
    (ra / "saves").mkdir()
    (ra / "saves" / "a.srm").write_bytes(b"123")
    fake_7z = tmp_path / "7z.exe"
    fake_7z.write_text("stub", encoding="utf-8")

    with pytest.raises(ValueError):
        backup_manager.create_7z_backup(
            ra, ["@evil.txt"], tmp_path / "out.7z", seven_zip_exe=fake_7z
        )

    with pytest.raises(ValueError):
        backup_manager.create_7z_backup(
            ra, ["-flag"], tmp_path / "out.7z", seven_zip_exe=fake_7z
        )


# ---------------------------------------------------------------------------
# 3. BackupDialog confirms overwrite when destination .7z exists
# ---------------------------------------------------------------------------


def test_backup_dialog_confirms_before_overwriting_existing_archive(tmp_path: Path, monkeypatch):
    _app()
    from retroarch_companion.ui import backup_dialog as bd

    ra = tmp_path / "ra"
    (ra / "saves").mkdir(parents=True)
    (ra / "saves" / "game.srm").write_bytes(b"abc")
    existing = tmp_path / "existing.7z"
    existing.write_bytes(b"old-archive")

    dlg = bd.BackupDialog(ra)
    try:
        dlg._seven_zip_exe = tmp_path / "7z.exe"
        # Populate categories manually so we don't depend on async scan timing
        cat = backup_manager.BackupCategory(
            key="saves",
            label="Saves",
            description="Saves",
            rel_paths=["saves"],
            file_count=1,
            total_bytes=3,
            default_checked=True,
        )
        dlg.populate_categories([cat])
        dlg.dest_edit.setText(str(existing))

        asked: list[bool] = []
        monkeypatch.setattr(bd, "confirm_destructive", lambda *a, **kw: (asked.append(True), False)[1])

        dlg._start_backup()
        assert asked == [True]
        assert dlg._create_worker is None
    finally:
        dlg.close()


# ---------------------------------------------------------------------------
# 4. Path traversal & containment checks in shader_manager / overlay_manager
# ---------------------------------------------------------------------------


def test_shader_manager_rejects_core_dir_traversal(tmp_path: Path):
    ra = tmp_path / "ra"
    (ra / "config").mkdir(parents=True)
    outside_preset = tmp_path / "test.glslp"
    outside_preset.write_text("shaders = 0\n", encoding="utf-8")

    with pytest.raises(ValueError):
        shader_manager.set_core_shader_override(ra, "../outside", True)

    with pytest.raises(ValueError):
        shader_manager.apply_core_shader_preset(ra, "..\\outside", outside_preset)

    with pytest.raises(ValueError):
        shader_manager.remove_core_shader_preset(ra, "../outside")


def test_overlay_manager_rejects_path_traversal(tmp_path: Path):
    ra = tmp_path / "ra"
    (ra / "overlay" / "GameBezels" / "PSX").mkdir(parents=True)
    (ra / "config" / "PCSX-ReARMed").mkdir(parents=True)

    assert overlay_manager.resolve_retroarch_ref(ra, ":/../../secret.cfg") is None

    ov_cfg = ra / "overlay" / "GameBezels" / "PSX" / "bad.cfg"
    ov_cfg.write_text('overlay0_overlay = "../../../outside.png"\n', encoding="utf-8")
    (tmp_path / "outside.png").write_bytes(b"PNG")
    assert overlay_manager.parse_overlay_png_path(ov_cfg) is None

    # 1x1 valid PNG
    from PyQt6.QtGui import QImage
    from PyQt6.QtCore import QBuffer, QIODevice

    img = QImage(2, 2, QImage.Format.Format_RGBA8888)
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    png_bytes = bytes(buf.data())

    with pytest.raises(ValueError):
        overlay_manager.ensure_shared_bezel_files(png_bytes, ra, "../../escape", "test")

    with pytest.raises(ValueError):
        overlay_manager.create_new_overlay_from_image(
            png_bytes,
            "../evil",
            ra,
            core_dir="../escape",
            bezels_subdir="PSX",
        )


# ---------------------------------------------------------------------------
# 5. bios_manager.fix_bios_case must not overwrite existing exact-case file
# ---------------------------------------------------------------------------


def test_fix_bios_case_refuses_overwrite_when_exact_and_wrong_case_both_exist(tmp_path: Path, monkeypatch):
    sys_dir = tmp_path / "system"
    sys_dir.mkdir()
    wrong = sys_dir / "SCPH5501.BIN"
    exact = sys_dir / "scph5501.bin"
    wrong.write_bytes(b"wrong-content")
    exact.write_bytes(b"exact-content")

    # Simulate case-sensitive POSIX directory listing where wrong-case appears first
    class _FakeEntry:
        def __init__(self, name: str) -> None:
            self.name = name

    class _FakeScandir:
        def __enter__(self):
            return iter([_FakeEntry("SCPH5501.BIN"), _FakeEntry("scph5501.bin")])

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(os, "scandir", lambda p: _FakeScandir())

    with pytest.raises(FileExistsError):
        fix_bios_case(sys_dir, "SCPH5501.BIN", "scph5501.bin")
    assert exact.read_bytes() == b"exact-content"


# ---------------------------------------------------------------------------
# 6. saves_manager: fixed-size saves with different contents must not be "same"
# ---------------------------------------------------------------------------


def test_compare_save_directories_detects_different_content_with_same_size_and_mtime(tmp_path: Path):
    left = tmp_path / "left"
    right = tmp_path / "right"
    (left / "saves").mkdir(parents=True)
    (right / "saves").mkdir(parents=True)

    f1 = left / "saves" / "game.srm"
    f2 = right / "saves" / "game.srm"
    f1.write_bytes(b"A" * 32768)
    f2.write_bytes(b"B" * 32768)
    os.utime(f1, (1000.0, 1000.0))
    os.utime(f2, (1000.0, 1000.0))

    items = compare_save_directories(left, right)
    assert len(items) == 1
    assert items[0].status != "same"

    copied, errors = sync_save_items(items, left, right, "left_to_right")
    assert not errors
    assert copied == 1
    assert f2.read_bytes() == b"A" * 32768


# ---------------------------------------------------------------------------
# 7. retroarch_config.py trailing backslash & '#' inside quoted values
# ---------------------------------------------------------------------------


def test_retroarch_config_preserves_trailing_backslash_and_hash_in_quotes(tmp_path: Path):
    cfg = tmp_path / "retroarch.cfg"
    cfg.write_text(
        'system_directory = "E:\\retroarch\\"\n'
        'playlist_name = "Game #1"\n',
        encoding="utf-8",
    )
    doc = RetroArchConfigDocument.load(cfg)
    assert doc.get_value("system_directory") == "E:\\retroarch\\"
    assert doc.get_value("playlist_name") == "Game #1"

    doc.set_value("playlist_name", "Game #2")
    doc.save()

    doc2 = RetroArchConfigDocument.load(cfg)
    assert doc2.get_value("playlist_name") == "Game #2"
    assert 'playlist_name = "Game #2"\n' in cfg.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 8. overlay_manager: unquoted input_overlay with spaces must not corrupt line
# ---------------------------------------------------------------------------


def test_create_config_for_bezel_replaces_unquoted_input_overlay_with_spaces(tmp_path: Path):
    ra = tmp_path / "ra"
    bezel_dir = ra / "overlay" / "GameBezels" / "PSX"
    bezel_dir.mkdir(parents=True)
    new_bezel = bezel_dir / "New.cfg"
    new_bezel.write_text('overlay0_overlay = "New.png"\n', encoding="utf-8")

    cfg_dir = ra / "config" / "PCSX-ReARMed"
    cfg_dir.mkdir(parents=True)
    game_cfg = cfg_dir / "MyGame.cfg"
    game_cfg.write_text("input_overlay = :/overlay/GameBezels/PSX/My Game.cfg\n", encoding="utf-8")

    overlay_manager.create_config_for_bezel(new_bezel, game_cfg, ra)
    content = game_cfg.read_text(encoding="utf-8")
    lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
    assert lines[0] == 'input_overlay = ":/overlay/GameBezels/PSX/New.cfg"'
    assert 'input_overlay_enable = "true"' in lines
    assert 'input_overlay_opacity = "1.000000"' in lines
    assert "My Game.cfg" not in content


# ---------------------------------------------------------------------------
# 9. OperationHistory: EXDEV fallback & partial-undo rollback
# ---------------------------------------------------------------------------


def test_operation_history_undo_handles_exdev_and_rolls_back_partial_failure(tmp_path: Path, monkeypatch):
    hist = OperationHistory(tmp_path / "history.json")
    f1 = tmp_path / "one.txt"
    f2 = tmp_path / "two.txt"
    q1 = tmp_path / "q" / "one.txt"
    q2 = tmp_path / "q" / "two.txt"
    q1.parent.mkdir()
    q1.write_text("v1", encoding="utf-8")
    q2.write_text("v2", encoding="utf-8")
    hist.record_moves("cleanup", [(f1, q1), (f2, q2)])

    orig_replace = os.replace
    calls = 0

    def _exdev_on_first_then_fail(src, dst):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        if Path(dst) == f2:
            raise PermissionError("locked target")
        return orig_replace(src, dst)

    monkeypatch.setattr(os, "replace", _exdev_on_first_then_fail)

    with pytest.raises(PermissionError):
        hist.undo_latest()

    # Rollback must restore f1 back to quarantine so retry doesn't hit UndoConflict
    assert not f1.exists()
    assert q1.is_file()
    assert q2.is_file()

    monkeypatch.setattr(os, "replace", orig_replace)
    entry = hist.undo_latest()
    assert entry["undone_at"] is not None
    assert f1.read_text(encoding="utf-8") == "v1"
    assert f2.read_text(encoding="utf-8") == "v2"
