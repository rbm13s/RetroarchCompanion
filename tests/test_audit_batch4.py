"""Regression tests for Batch 4 audit fixes and QMessageBox &Yes/&No rendering."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtWidgets import (
    QApplication,
    QDialogButtonBox,
    QMessageBox,
    QPushButton,
    QStyle,
    QStyleOptionButton,
)

from retroarch_companion import (
    cheat_manager,
    config as cfg_mod,
    libretro_client,
    remap_manager,
    screenscraper_client,
    steamgriddb_client,
)
from retroarch_companion.overlay_manager import BezelProjectClient
from retroarch_companion.ui.style import NoMnemonicProxyStyle, _is_standard_dialog_button, _strip_qt_mnemonic

_QAPP: QApplication | None = None


def _app() -> QApplication:
    global _QAPP
    _QAPP = QApplication.instance() or QApplication([])
    return _QAPP


def test_no_mnemonic_style_strips_standard_dialog_button_ampersands():
    _app()
    style = NoMnemonicProxyStyle("Fusion")

    mb = QMessageBox()
    mb.setStandardButtons(
        QMessageBox.StandardButton.Yes
        | QMessageBox.StandardButton.No
        | QMessageBox.StandardButton.Cancel
    )
    yes_btn = mb.button(QMessageBox.StandardButton.Yes)
    no_btn = mb.button(QMessageBox.StandardButton.No)
    assert yes_btn is not None and no_btn is not None
    assert _is_standard_dialog_button(yes_btn) is True
    assert _is_standard_dialog_button(no_btn) is True
    assert _strip_qt_mnemonic("&Yes") == "Yes"
    assert _strip_qt_mnemonic("&No") == "No"
    assert _strip_qt_mnemonic("Yes to &All") == "Yes to All"

    # Custom button outside QDialogButtonBox keeps literal '&'
    custom_btn = QPushButton("Cleanup & Repair")
    assert _is_standard_dialog_button(custom_btn) is False

    # Custom button added to QDialogButtonBox (not a StandardButton) keeps literal '&'
    box = QDialogButtonBox()
    custom_in_box = box.addButton("Save & Exit", QDialogButtonBox.ButtonRole.AcceptRole)
    assert _is_standard_dialog_button(custom_in_box) is False

    # Exercise drawControl and sizeFromContents on standard Yes button
    opt = QStyleOptionButton()
    opt.initFrom(yes_btn)
    opt.text = "&Yes"
    img = QImage(120, 40, QImage.Format.Format_ARGB32)
    painter = QPainter(img)
    try:
        style.drawControl(QStyle.ControlElement.CE_PushButtonLabel, opt, painter, yes_btn)
    finally:
        painter.end()
    mb.close()


def test_i18n_en_has_no_duplicate_keys():
    path = Path(__file__).resolve().parent.parent / "retroarch_companion" / "i18n_en.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    dups: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            seen: set[str] = set()
            for k in node.keys:
                if isinstance(k, ast.Constant) and isinstance(k.value, str):
                    if k.value in seen:
                        dups.append(k.value)
                    seen.add(k.value)
    assert dups == []


def test_http_clients_track_and_close_sessions(tmp_path: Path):
    clients = [
        libretro_client.LibretroClient(cache_dir=tmp_path / "c1"),
        screenscraper_client.ScreenScraperClient(),
        steamgriddb_client.SteamGridDBClient(),
        cheat_manager.LibretroCheatsClient(cache_dir=tmp_path / "c2"),
        BezelProjectClient(cache_dir=tmp_path / "c3"),
    ]
    for c in clients:
        assert len(c._sessions) >= 1
        c.close()
        assert len(c._sessions) == 0


def test_copy_file_atomic_streams_bytes(tmp_path: Path):
    src = tmp_path / "src.bin"
    dst = tmp_path / "sub" / "dst.bin"
    payload = b"retroarch-save-data" * 5000
    src.write_bytes(payload)
    libretro_client.copy_file_atomic(src, dst, chunk_size=4096)
    assert dst.read_bytes() == payload


def test_low_severity_helpers(tmp_path: Path):
    assert cfg_mod._safe_float("nan", 0.5, 0.0, 1.0) == 0.5
    assert cfg_mod._safe_float("inf", 0.5, 0.0, 1.0) == 0.5

    assert remap_manager.is_safe_filename_stem("Legend... Of Zelda") is True
    assert remap_manager.is_safe_filename_stem("bad\x00name") is False

    rmp = tmp_path / "test.rmp"
    remap_manager.save_rmp(rmp, {"input_libretro_device_p1": '1"\ninjected = "2'})
    txt = rmp.read_text(encoding="utf-8")
    assert txt.count("\n") == 1

    cht = tmp_path / "test.cht"
    cheat_manager.save_cht(
        cheat_manager.CheatFile(
            file_path=cht,
            system_dir="PS1",
            name="test",
            cheats=[cheat_manager.CheatCode(desc="Line1\nLine2", code="1234", enable=True)],
        )
    )
    assert 'cheat0_desc = "Line1Line2"' in cht.read_text(encoding="utf-8")
