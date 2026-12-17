"""Regression tests for v1.0.0 full-codebase audit fixes."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from retroarch_companion.config import AppConfig
from retroarch_companion.deploy_manager import DeployOptions, execute_device_deploy, plan_device_deploy
from retroarch_companion.operation_history import OperationHistory
from retroarch_companion.overlay_manager import (
    _clean_core_dir_name,
    extract_rom_dir_name,
    parse_input_overlay,
    parse_overlay_png_path,
)
from retroarch_companion.playlist_manager import (
    PlaylistDocument,
    PlaylistItemRecord,
    bulk_replace_path_prefix,
)
from retroarch_companion.profile_manager import convert_core_path_for_platform
from retroarch_companion.shader_manager import parse_shader0, rewrite_preset_relative_paths
from retroarch_companion.status_dashboard import StatusFinding
from retroarch_companion.ui.status_panel import StatusPanel


def _app() -> QApplication:
    inst = QApplication.instance()
    return inst if isinstance(inst, QApplication) else QApplication(sys.argv)


def test_deploy_includes_bios_and_respects_overwrite_false(tmp_path: Path) -> None:
    src_ra = tmp_path / "src_ra"
    dst_ra = tmp_path / "dst_ra"
    (src_ra / "playlists").mkdir(parents=True)
    (src_ra / "info").mkdir(parents=True)
    (src_ra / "system").mkdir(parents=True)
    (dst_ra / "system").mkdir(parents=True)

    (src_ra / "info" / "pcsx_rearmed_libretro.info").write_text(
        'display_name = "Sony - PlayStation (PCSX ReARMed)"\n'
        'firmware_count = 1\n'
        'firmware0_desc = "scph5501.bin"\n'
        'firmware0_path = "scph5501.bin"\n'
        'firmware0_opt = "false"\n',
        encoding="utf-8",
    )
    (src_ra / "system" / "scph5501.bin").write_bytes(b"SOURCE-BIOS-BYTES")
    lpl = src_ra / "playlists" / "Sony - PlayStation.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "items": [
                    {
                        "path": "/roms/ps1/Crash.chd",
                        "label": "Crash",
                        "core_path": "cores/pcsx_rearmed_libretro.dll",
                        "core_name": "PCSX-ReARMed",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    opts = DeployOptions(
        source_ra_dir=src_ra,
        dest_ra_dir=dst_ra,
        playlist_files=[lpl],
        include_thumbnails=False,
        include_overlays=False,
        include_bios=True,
        overwrite=False,
    )
    plan = plan_device_deploy(opts)
    assert plan.counts_by_kind.get("bios", 0) == 1

    # Pre-existing target BIOS with DIFFERENT size must NOT be overwritten when overwrite=False
    existing_dst = dst_ra / "system" / "scph5501.bin"
    existing_dst.write_bytes(b"CUSTOM-TARGET")
    summary = execute_device_deploy(plan)
    assert summary.files_skipped == 1
    assert summary.files_copied == 0
    assert existing_dst.read_bytes() == b"CUSTOM-TARGET"


def test_operation_history_undo_rollback_preserves_new_files(tmp_path: Path, monkeypatch) -> None:
    hist = OperationHistory(tmp_path / "history.json")
    f1 = tmp_path / "created.txt"
    f2 = tmp_path / "modified.txt"
    f2.write_text("before", encoding="utf-8")

    with hist.capture("Test op", [f1, f2]):
        f1.write_text("newly-created", encoding="utf-8")
        f2.write_text("after", encoding="utf-8")

    entry_id = hist.entries()[0]["id"]

    # Force failure on the second file during undo
    import retroarch_companion.operation_history as oh_mod

    orig_restore = oh_mod._atomic_restore

    def fail_on_f2(src: Path, dst: Path) -> None:
        if dst == f2:
            raise PermissionError("locked")
        orig_restore(src, dst)

    monkeypatch.setattr(oh_mod, "_atomic_restore", fail_on_f2)

    with pytest.raises(PermissionError):
        hist.undo_entry(entry_id)

    # f1 (existed=False) must have been rolled back and NOT permanently lost!
    assert f1.is_file()
    assert f1.read_text(encoding="utf-8") == "newly-created"
    assert f2.read_text(encoding="utf-8") == "after"


def test_status_panel_quick_fix_uses_translated_category_labels() -> None:
    _keep_app = _app()
    panel = StatusPanel()
    try:
        findings = [
            StatusFinding("thumbnail", "warning", "A", "msg", "act"),
            StatusFinding("overlay", "warning", "B", "msg", "act"),
            StatusFinding("rom", "error", "C", "msg", "act"),
        ]
        panel._rebuild_quick_fix_bar(findings)
        btn_texts = [
            panel.quick_fix_layout.itemAt(i).widget().text()
            for i in range(panel.quick_fix_layout.count())
            if panel.quick_fix_layout.itemAt(i).widget() is not None
        ]
        joined = " | ".join(btn_texts)
        assert "thumbnail (" not in joined
        assert "overlay (" not in joined
        assert "rom (" not in joined
    finally:
        panel.close()


def test_overlay_bom_core_validation_and_drive_prefix_filter(tmp_path: Path) -> None:
    assert _clean_core_dir_name("../../evil") == ""
    assert _clean_core_dir_name("PCSX-ReARMed (1.0)") == "PCSX-ReARMed"
    assert extract_rom_dir_name(r"E:\game.zip") == ""
    assert extract_rom_dir_name("sdmc:/game.zip") == ""
    assert extract_rom_dir_name("/roms/mame/sf2.zip") == "mame"

    # UTF-8 BOM on line 1 must still parse cleanly
    cfg = tmp_path / "game.cfg"
    cfg.write_bytes('\ufeffinput_overlay = ":/overlay/GameBezels/PSX/Test.cfg"\n'.encode("utf-8"))
    assert parse_input_overlay(cfg) == ":/overlay/GameBezels/PSX/Test.cfg"

    bezel_png = tmp_path / "Test.png"
    bezel_png.write_bytes(b"\x89PNG\r\n\x1a\n")
    bezel_cfg = tmp_path / "Test.cfg"
    bezel_cfg.write_bytes('\ufeffoverlay0_overlay = "Test.png"\n'.encode("utf-8"))
    assert parse_overlay_png_path(bezel_cfg) == bezel_png


def test_shader_unquoted_reference_wii_core_and_archive_prefix(tmp_path: Path) -> None:
    preset = tmp_path / "test.slangp"
    preset.write_text("#reference shaders_slang/crt/crt-easymode.slangp # comment\n", encoding="utf-8")
    assert parse_shader0(preset) == "shaders_slang/crt/crt-easymode.slangp"

    rewritten = rewrite_preset_relative_paths(
        "#reference sub/base.slangp # inline\n",
        tmp_path / "shaders",
        tmp_path / "config",
    )
    assert '../shaders/sub/base.slangp"' in rewritten

    assert (
        convert_core_path_for_platform("sd:/retroarch/cores/snes9x_libretro_wii.dol", "cores", ".dll")
        == "cores/snes9x_libretro.dll"
    )

    doc = PlaylistDocument(
        name="SNES",
        file_path=tmp_path / "SNES.lpl",
        items=[PlaylistItemRecord(path="C:/ROMs/pack.zip#usa/game.sfc", label="Game")],
    )
    changed = bulk_replace_path_prefix(doc, "C:/ROMs", "D:\\Games", slash_mode="windows")
    assert changed == 1
    assert doc.items[0].path == "D:\\Games\\pack.zip#usa/game.sfc"
