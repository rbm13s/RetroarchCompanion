"""Tests for RetroArch .rdb parsing, playlist health RDB checking, and RDB matching UI."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QDialog, QHeaderView, QMessageBox

from retroarch_companion.config import AppConfig
from retroarch_companion.i18n import get_language, set_language
from retroarch_companion.playlist_manager import (
    PlaylistDocument,
    PlaylistItemRecord,
    analyze_playlist_health,
)
from retroarch_companion.playlist_parser import parse_playlist
from retroarch_companion.rdb_manager import (
    build_rdb_bytes,
    list_available_rdb_files,
    load_rdb_file,
    match_playlist_to_rdb,
    parse_rdb_bytes,
    resolve_rdb_dir,
    resolve_rdb_for_playlist,
)
from retroarch_companion.models import PlaylistInfo
from retroarch_companion.ui.playlist_panel import PlaylistPanel
from retroarch_companion.ui.rdb_match_dialog import RdbMatchDialog
from retroarch_companion.ui.searchable_combo import SearchableComboBox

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


def test_rdb_binary_roundtrip_and_skipped_msgpack_types(tmp_path: Path) -> None:
    raw = build_rdb_bytes(
        [
            {
                "name": "Castlevania - Symphony of the Night (USA)",
                "rom_name": "Castlevania - Symphony of the Night (USA).cue",
                "crc": b"\xde\xad\xbe\xef",
                "serial": "SLUS-00067",
                "releaseyear": 1997,
                "neg": -12,
                "rating": 4.5,
                "flag": True,
                "empty": None,
                "tags": ["Action", "RPG"],
                "extra": {"nested": [1, 2, 3]},
            },
            {
                "name": "Metal Gear Solid (USA)",
                "rom_name": "mgs.chd",
                "crc": "0x0abc",
                "serial": "SLUS_00594",
            },
        ],
        metadata_count=2,
    )
    parsed = parse_rdb_bytes(raw, source_name="Sony - PlayStation")
    assert len(parsed.entries) == 2
    assert "Castlevania - Symphony of the Night (USA)" in parsed.names_set
    assert parsed.crc_map["DEADBEEF"] == ["Castlevania - Symphony of the Night (USA)"]
    assert parsed.crc_map["00000ABC"] == ["Metal Gear Solid (USA)"]
    assert parsed.serial_map["SLUS00067"] == ["Castlevania - Symphony of the Night (USA)"]
    assert parsed.serial_map["SLUS00594"] == ["Metal Gear Solid (USA)"]
    assert parsed.rom_stem_map["mgs"] == ["Metal Gear Solid (USA)"]

    rdb_path = tmp_path / "Sony - PlayStation.rdb"
    rdb_path.write_bytes(raw)
    loaded1 = load_rdb_file(rdb_path)
    loaded2 = load_rdb_file(rdb_path)
    assert loaded1 is loaded2

    # Modifying file invalidates cache entry
    raw2 = build_rdb_bytes([{"name": "Silent Hill (USA)", "serial": "SLUS-00707"}])
    rdb_path.write_bytes(raw2)
    loaded3 = load_rdb_file(rdb_path)
    assert loaded3 is not loaded1
    assert loaded3.names_set == frozenset({"Silent Hill (USA)"})


def test_resolve_rdb_for_playlist_and_health_missing_detection(tmp_path: Path) -> None:
    ra = tmp_path / "ra"
    rdb_dir = ra / "database" / "rdb"
    rdb_dir.mkdir(parents=True)

    psx_rdb = rdb_dir / "Sony - PlayStation.rdb"
    psx_rdb.write_bytes(
        build_rdb_bytes(
            [
                {"name": "Tekken 3 (USA)"},
                {"name": "Crash Bandicoot (USA)"},
            ]
        )
    )

    doc_exact = PlaylistDocument(
        name="sony - playstation",
        file_path=ra / "playlists" / "sony - playstation.lpl",
        items=[
            PlaylistItemRecord(path="/roms/t3.chd", label="Tekken 3 (USA)"),
            PlaylistItemRecord(path="/roms/crash.chd", label="Crash Bandicoot"),
        ],
    )
    assert resolve_rdb_for_playlist(ra, doc_exact) == psx_rdb
    health = analyze_playlist_health(doc_exact, ra)
    assert health.rdb_path == psx_rdb
    assert health.not_in_rdb_indices == {1}

    # db_name resolution
    doc_dbname = PlaylistDocument(
        name="Custom Favorites",
        file_path=ra / "playlists" / "Custom Favorites.lpl",
        items=[
            PlaylistItemRecord(
                path="/roms/t3.chd",
                label="Tekken 3 (USA)",
                db_name="Sony - PlayStation.lpl",
            )
        ],
    )
    assert resolve_rdb_for_playlist(ra, doc_dbname) == psx_rdb

    # AutoBleem -> Sony_-_PlayStation -> Sony - PlayStation.rdb
    doc_ab = PlaylistDocument(
        name="AutoBleem",
        file_path=ra / "playlists" / "AutoBleem.lpl",
        items=[PlaylistItemRecord(path="/Games/Crash/Crash.cue", label="crash")],
    )
    assert resolve_rdb_for_playlist(ra, doc_ab) == psx_rdb


def test_resolve_rdb_directly_in_database_folder(tmp_path: Path) -> None:
    ra = tmp_path / "ra_retroboot"
    (ra / "database" / "rdb").mkdir(parents=True)  # empty subdir should not shadow database/
    dc_rdb = ra / "database" / "Sega - Dreamcast.rdb"
    dc_rdb.write_bytes(build_rdb_bytes([{"name": "Crazy Taxi (USA)"}]))

    assert resolve_rdb_dir(ra) == ra / "database"
    assert list_available_rdb_files(ra) == [dc_rdb]

    doc_dc = PlaylistDocument(
        name="Sega - Dreamcast",
        file_path=ra / "playlists" / "Sega - Dreamcast.lpl",
        items=[
            PlaylistItemRecord(path="/roms/dc/ct.chd", label="Crazy Taxi (USA)"),
            PlaylistItemRecord(path="/roms/dc/sc.chd", label="Soul Calibur"),
        ],
    )
    assert resolve_rdb_for_playlist(ra, doc_dc) == dc_rdb
    health = analyze_playlist_health(doc_dc, ra)
    assert health.rdb_path == dc_rdb
    assert health.not_in_rdb_indices == {1}


def test_match_playlist_to_rdb_crc_serial_stem_and_title(tmp_path: Path) -> None:
    rdb_idx = parse_rdb_bytes(
        build_rdb_bytes(
            [
                {
                    "name": "Castlevania - Symphony of the Night (USA)",
                    "rom_name": "slus00067.bin",
                    "crc": b"\x11\x22\x33\x44",
                    "serial": "SLUS-00067",
                },
                {
                    "name": "Resident Evil 2 (USA) (Disc 1)",
                    "rom_name": "re2d1.chd",
                    "serial": "SLUS-00421",
                },
                {
                    "name": "Gran Turismo 2 (USA) (Simulation Mode)",
                    "rom_name": "Gran Turismo 2 (USA) (Simulation Mode).chd",
                },
                {
                    "name": "Alundra 2 - A New Legend Begins (USA)",
                    "rom_name": "Alundra 2 (USA).cue",
                },
                {
                    "name": "Crash Bandicoot (USA)",
                    "rom_name": "Crash Bandicoot (USA).chd",
                },
            ]
        ),
        source_name="Sony - PlayStation",
    )

    doc = PlaylistDocument(
        name="Sony - PlayStation",
        file_path=tmp_path / "Sony - PlayStation.lpl",
        items=[
            PlaylistItemRecord(path="/roms/Crash.chd", label="Crash Bandicoot (USA)"),
            PlaylistItemRecord(path="/roms/mystery1.bin", label="Unknown Rip", crc32="11223344|crc"),
            PlaylistItemRecord(path="/roms/RE2 [SLUS-00421].chd", label="Res Evil 2"),
            PlaylistItemRecord(
                path="/roms/Gran Turismo 2 (USA) (Simulation Mode).chd",
                label="GT2 Sim",
            ),
            PlaylistItemRecord(path="/Games/Alundra 2/Alundra 2.cue", label="alundra 2"),
            PlaylistItemRecord(path="/roms/xyz_nonexistent.iso", label="Completely Nonexistent XYZ 999"),
        ],
    )

    proposals = match_playlist_to_rdb(doc, rdb_idx)
    by_idx = {p.doc_index: p for p in proposals}

    # Index 0 already matches DB exact label -> skipped
    assert 0 not in by_idx
    assert by_idx[1].matched_name == "Castlevania - Symphony of the Night (USA)"
    assert by_idx[1].reason == "CRC32"
    assert by_idx[1].auto_selected is True

    assert by_idx[2].matched_name == "Resident Evil 2 (USA) (Disc 1)"
    assert by_idx[2].score >= 0.98
    assert by_idx[2].auto_selected is True

    assert by_idx[3].matched_name == "Gran Turismo 2 (USA) (Simulation Mode)"
    assert by_idx[3].auto_selected is True

    assert by_idx[4].matched_name == "Alundra 2 - A New Legend Begins (USA)"
    assert by_idx[4].auto_selected is True

    assert by_idx[5].matched_name == ""
    assert by_idx[5].auto_selected is False


def test_rdb_match_dialog_and_playlist_panel_integration(tmp_path: Path, monkeypatch) -> None:
    app = _app()
    ra = tmp_path / "ra"
    (ra / "playlists").mkdir(parents=True)
    rdb_dir = ra / "database" / "rdb"
    rdb_dir.mkdir(parents=True)
    roms_dir = ra / "roms"
    roms_dir.mkdir()
    rom1 = roms_dir / "Crash.chd"
    rom2 = roms_dir / "Tekken3.chd"
    rom1.write_bytes(b"1")
    rom2.write_bytes(b"2")

    rdb_path = rdb_dir / "Sony - PlayStation.rdb"
    rdb_path.write_bytes(
        build_rdb_bytes(
            [
                {"name": "Crash Bandicoot (USA)", "rom_name": "Crash.chd"},
                {"name": "Tekken 3 (USA)", "rom_name": "Tekken3.chd"},
            ]
        )
    )

    lpl = ra / "playlists" / "Sony - PlayStation.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "items": [
                    {"path": str(rom1), "label": "Crash", "core_path": "DETECT", "core_name": "DETECT"},
                    {"path": str(rom2), "label": "Tekken 3 (USA)", "core_path": "DETECT", "core_name": "DETECT"},
                ],
            }
        ),
        encoding="utf-8",
    )

    cfg = AppConfig(retroarch_dir=str(ra))
    panel = PlaylistPanel(cfg)
    try:
        panel.set_playlists([PlaylistInfo("Sony - PlayStation", lpl, parse_playlist(lpl))])
        assert panel._health is not None
        assert panel._health.not_in_rdb_indices == {0}
        assert "Нет в базе" in panel.table.item(0, 4).text()
        assert panel.table.item(1, 4).text() == "OK"
        assert "RDB (Sony - PlayStation)" in panel.status_lbl.text()

        # Filter to only items missing from RDB
        idx_flt = panel.filter_combo.findData("not_in_rdb")
        assert idx_flt >= 0
        panel.filter_combo.setCurrentIndex(idx_flt)
        assert panel.table.rowCount() == 1
        assert panel.table.item(0, 1).text() == "Crash"
        panel.filter_combo.setCurrentIndex(0)

        # Exercise RdbMatchDialog directly
        dlg = RdbMatchDialog(panel._doc, ra)
        try:
            assert isinstance(dlg.rdb_combo, SearchableComboBox)
            hdr = dlg.table.horizontalHeader()
            assert hdr.sectionResizeMode(0) == QHeaderView.ResizeMode.Interactive
            assert dlg.table.rowCount() == 1
            assert dlg.table.item(0, 0).text() == "Crash"
            assert dlg.table.item(0, 1).text() == "Crash Bandicoot (USA)"
            assert dlg.chk_select_all.checkState() == Qt.CheckState.Checked
            assert dlg.btn_apply.isEnabled() is True

            # Uncheck / re-check via Select All
            dlg._on_select_all_clicked(False)
            assert dlg.btn_apply.isEnabled() is False
            dlg._on_select_all_clicked(True)
            assert dlg.btn_apply.isEnabled() is True
            assert dlg.selected_renames() == [(0, "Crash Bandicoot (USA)")]
        finally:
            dlg.close()

        # Simulate user accepting RdbMatchDialog from PlaylistPanel
        class _AcceptedDlg(RdbMatchDialog):
            def exec(self) -> int:
                return QDialog.DialogCode.Accepted

        monkeypatch.setattr("retroarch_companion.ui.playlist_panel.RdbMatchDialog", _AcceptedDlg)
        monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *_a, **_kw: QMessageBox.StandardButton.Ok))
        panel._on_match_rdb()

        assert panel._doc.items[0].label == "Crash Bandicoot (USA)"
        assert panel._doc.items[0].db_name == "Sony - PlayStation.lpl"
        assert ("Sony - PlayStation", "Crash", "Crash Bandicoot (USA)") in panel._pending_thumb_renames
        assert panel._health.not_in_rdb_indices == set()
        assert panel._dirty is True

        # English localization smoke check on RdbMatchDialog
        prev_lang = get_language()
        try:
            set_language("en")
            dlg_en = RdbMatchDialog(panel._doc, ra)
            try:
                assert not _CYRILLIC_RE.search(dlg_en.windowTitle())
                assert not _CYRILLIC_RE.search(dlg_en.btn_apply.text())
                assert not _CYRILLIC_RE.search(dlg_en.chk_select_all.text())
            finally:
                dlg_en.close()
        finally:
            set_language(prev_lang)
        app.processEvents()
    finally:
        panel.close()
