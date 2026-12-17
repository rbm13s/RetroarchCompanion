"""Tests for BIOS (system/) verification, case fixing, MD5 import, and BiosDialog UI."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from retroarch_companion.bios_manager import (
    discover_bios_requirements,
    fix_bios_case,
    import_bios_file,
    match_and_import_bios_folder,
    parse_core_info_firmware,
    resolve_system_dir,
    scan_bios_status,
)
from retroarch_companion.i18n import get_language, set_language
from retroarch_companion.models import PlaylistInfo
from retroarch_companion.playlist_parser import parse_playlist
from retroarch_companion.ui.bios_dialog import BiosDialog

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


def _pump_until(predicate, timeout_s: float = 3.0) -> None:
    app = _app()
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    app.processEvents()
    assert predicate(), "Timed out waiting for BiosDialog scan"


def test_resolve_system_dir_and_parse_info(tmp_path: Path) -> None:
    ra = tmp_path / "ra"
    (ra / "info").mkdir(parents=True)
    assert resolve_system_dir(ra) == ra / "system"

    (ra / "retroarch.cfg").write_text(
        'system_directory = "ux0:/data/retroarch/custom_sys"\n', encoding="utf-8"
    )
    assert resolve_system_dir(ra) == ra / "custom_sys"

    info = ra / "info" / "km_flycast_libretro.info"
    info.write_text(
        'display_name = "Sega - Dreamcast/NAOMI (Flycast)"\n'
        'corename = "Flycast"\n'
        "firmware_count = 3\n"
        'firmware0_desc = "dc_boot.bin (Dreamcast BIOS)"\n'
        'firmware0_path = "dc/dc_boot.bin"\n'
        'firmware0_opt = "false"\n'
        'firmware1_desc = "dc_flash.bin"\n'
        'firmware1_path = "dc/dc_flash.bin"\n'
        'firmware1_opt = "false"\n'
        'firmware2_desc = "naomi.zip"\n'
        'firmware2_path = "dc/naomi.zip"\n'
        'firmware2_opt = "true"\n'
        'notes = "(!) dc_boot.bin (md5): e10c53c2f8b90bab96ead2d368858623"\n',
        encoding="utf-8",
    )
    reqs = parse_core_info_firmware(info)
    assert len(reqs) == 3
    assert reqs[0].rel_path == "dc/dc_boot.bin"
    assert reqs[0].optional is False
    assert "e10c53c2f8b90bab96ead2d368858623" in reqs[0].expected_md5s
    assert reqs[1].rel_path == "dc/dc_flash.bin"
    assert "0a93f7940c455905bea6e392dfde92a4" in reqs[1].expected_md5s
    assert reqs[2].optional is True


def test_scan_bios_statuses_fix_case_and_md5_import(tmp_path: Path) -> None:
    ra = tmp_path / "ra"
    for d in ("cores", "info", "playlists", "system"):
        (ra / d).mkdir(parents=True)

    # Cores: fceumm, pcsx_rearmed, flycast (installed), plus unused gpsp (only in all_info/installed)
    (ra / "cores" / "fceumm_libretro.so").write_bytes(b"core")
    (ra / "cores" / "pcsx_rearmed_libretro.so").write_bytes(b"core")
    (ra / "cores" / "flycast_libretro.so").write_bytes(b"core")

    (ra / "info" / "fceumm_libretro.info").write_text(
        'display_name = "NES (FCEUmm)"\n'
        "firmware_count = 1\n"
        'firmware0_desc = "disksys.rom (FDS)"\n'
        'firmware0_path = "disksys.rom"\n'
        'firmware0_opt = "false"\n',
        encoding="utf-8",
    )
    (ra / "info" / "pcsx_rearmed_libretro.info").write_text(
        'display_name = "PS1 (PCSX ReARMed)"\n'
        "firmware_count = 2\n"
        'firmware0_desc = "scph5501.bin"\n'
        'firmware0_path = "scph5501.bin"\n'
        'firmware0_opt = "true"\n'
        'firmware1_desc = "scph5502.bin"\n'
        'firmware1_path = "scph5502.bin"\n'
        'firmware1_opt = "true"\n',
        encoding="utf-8",
    )
    custom_bytes = b"CUSTOM_BIOS_BYTES_FOR_HASH"
    custom_md5 = hashlib.md5(custom_bytes).hexdigest()
    (ra / "info" / "flycast_libretro.info").write_text(
        'display_name = "Dreamcast (Flycast)"\n'
        "firmware_count = 2\n"
        'firmware0_desc = "custom_boot.bin"\n'
        'firmware0_path = "dc/custom_boot.bin"\n'
        'firmware0_opt = "false"\n'
        'firmware1_desc = "extra_nohash.bin"\n'
        'firmware1_path = "dc/extra_nohash.bin"\n'
        'firmware1_opt = "true"\n'
        f'notes = "(!) custom_boot.bin (md5): {custom_md5}"\n',
        encoding="utf-8",
    )
    (ra / "info" / "gpsp_libretro.info").write_text(
        'display_name = "GBA (gpSP)"\n'
        "firmware_count = 1\n"
        'firmware0_desc = "gba_bios.bin"\n'
        'firmware0_path = "gba_bios.bin"\n'
        'firmware0_opt = "false"\n',
        encoding="utf-8",
    )

    nes_lpl = ra / "playlists" / "NES.lpl"
    nes_lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_path": "/media/retroarch/cores/fceumm_libretro.so",
                "items": [{"path": "/roms/zelda.fds", "label": "Zelda", "core_path": "DETECT", "core_name": "DETECT"}],
            }
        ),
        encoding="utf-8",
    )
    dc_lpl = ra / "playlists" / "Dreamcast.lpl"
    dc_lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_path": "/media/retroarch/cores/flycast_libretro.so",
                "items": [{"path": "/roms/sa.chd", "label": "Sonic", "core_path": "DETECT", "core_name": "DETECT"}],
            }
        ),
        encoding="utf-8",
    )
    pls = [
        PlaylistInfo("NES", nes_lpl, parse_playlist(nes_lpl)),
        PlaylistInfo("Dreamcast", dc_lpl, parse_playlist(dc_lpl)),
    ]

    # Place disksys.rom with WRONG CASE on disk: Disksys.rom
    (ra / "system" / "Disksys.rom").write_bytes(b"fds")
    # Place extra_nohash.bin in wrong folder casing DC/extra_nohash.bin (no expected MD5 -> wrong_case)
    (ra / "system" / "DC").mkdir()
    (ra / "system" / "DC" / "extra_nohash.bin").write_bytes(b"extra")

    # Playlists scope excludes gpsp (unused)
    pl_reqs = discover_bios_requirements(ra, pls, scope="playlists")
    assert {r.core_stem for r in pl_reqs} == {"fceumm_libretro", "flycast_libretro"}
    assert len(discover_bios_requirements(ra, pls, scope="all_info")) == 6

    _sys_dir, entries = scan_bios_status(ra, pls, scope="playlists")
    by_rel = {e.requirement.rel_path: e for e in entries}
    assert by_rel["disksys.rom"].status == "wrong_case"
    assert by_rel["disksys.rom"].actual_rel_path == "Disksys.rom"
    assert by_rel["dc/extra_nohash.bin"].status == "wrong_case"
    assert by_rel["dc/custom_boot.bin"].status == "missing"

    # Fix case on both root file and nested folder
    fix_bios_case(ra / "system", "Disksys.rom", "disksys.rom")
    fix_bios_case(ra / "system", "DC/extra_nohash.bin", "dc/extra_nohash.bin")
    assert "disksys.rom" in os.listdir(ra / "system")
    assert "dc" in os.listdir(ra / "system")

    # Import mismatched file first -> bad_md5
    bad_src = tmp_path / "wrong.bin"
    bad_src.write_bytes(b"WRONG_BYTES")
    import_bios_file(bad_src, ra / "system", "dc/custom_boot.bin")

    _sys_dir, entries_after_bad = scan_bios_status(ra, pls, scope="playlists")
    by_rel_2 = {e.requirement.rel_path: e for e in entries_after_bad}
    assert by_rel_2["disksys.rom"].status == "bad_md5"  # wrong hash vs KNOWN_BIOS_MD5
    assert by_rel_2["dc/extra_nohash.bin"].status == "present"
    assert by_rel_2["dc/custom_boot.bin"].status == "bad_md5"

    # Smart MD5 folder import with arbitrary source filename replaces bad_md5 when overwrite_bad=True
    pack_dir = tmp_path / "bios_pack"
    pack_dir.mkdir()
    (pack_dir / "arbitrary_dreamcast_dump.bin").write_bytes(custom_bytes)
    count, rels = match_and_import_bios_folder(
        pack_dir, ra / "system", entries_after_bad, overwrite_bad=True
    )
    assert count == 1 and rels == ["dc/custom_boot.bin"]

    _sys_dir, entries_final = scan_bios_status(ra, pls, scope="playlists")
    by_rel_3 = {e.requirement.rel_path: e for e in entries_final}
    assert by_rel_3["dc/custom_boot.bin"].status == "ok"
    assert by_rel_3["dc/custom_boot.bin"].md5_match is True


def test_bios_dialog_headless_scan_and_english_ui(tmp_path: Path) -> None:
    _app()
    prev_lang = get_language()
    try:
        set_language("en")
        ra = tmp_path / "ra_ui"
        for d in ("cores", "info", "playlists", "system"):
            (ra / d).mkdir(parents=True)
        (ra / "cores" / "fceumm_libretro.so").write_bytes(b"core")
        (ra / "info" / "fceumm_libretro.info").write_text(
            'display_name = "NES (FCEUmm)"\n'
            "firmware_count = 1\n"
            'firmware0_desc = "disksys.rom"\n'
            'firmware0_path = "disksys.rom"\n'
            'firmware0_opt = "false"\n',
            encoding="utf-8",
        )
        (ra / "system" / "Disksys.rom").write_bytes(b"bad")

        dlg = BiosDialog(ra, [])
        try:
            _pump_until(lambda: dlg.table.rowCount() == 1)
            assert not _CYRILLIC_RE.search(dlg.windowTitle())
            assert not _CYRILLIC_RE.search(dlg.summary_lbl.text())
            assert dlg.btn_fix_case_all.isEnabled() is True
            for col in range(dlg.table.columnCount()):
                hdr = dlg.table.horizontalHeaderItem(col)
                assert hdr is not None and not _CYRILLIC_RE.search(hdr.text())
        finally:
            dlg.close()
    finally:
        set_language(prev_lang)


def test_bios_dialog_google_search_is_enabled_for_md5_mismatch(
    tmp_path: Path, monkeypatch
) -> None:
    from urllib.parse import parse_qs, urlparse
    from PyQt6.QtGui import QDesktopServices

    _app()
    ra = tmp_path / "ra_search"
    for d in ("cores", "info", "playlists", "system"):
        (ra / d).mkdir(parents=True)
    (ra / "cores" / "pcsx_rearmed_libretro.dll").touch()
    (ra / "info" / "pcsx_rearmed_libretro.info").write_text(
        'display_name = "PlayStation (PCSX ReARMed)"\n'
        'firmware_count = "1"\n'
        'firmware0_desc = "PlayStation BIOS"\n'
        'firmware0_path = "scph5501.bin"\n'
        'firmware0_opt = "false"\n',
        encoding="utf-8",
    )
    (ra / "system" / "scph5501.bin").write_bytes(b"wrong bios")
    opened: list[str] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)

    dlg = BiosDialog(ra, [])
    try:
        _pump_until(lambda: dlg.table.rowCount() == 1)
        assert dlg._selected_entry().status == "bad_md5"
        assert dlg.btn_search_online.isEnabled()
        dlg._search_selected_online()

        assert len(opened) == 1
        query = parse_qs(urlparse(opened[0]).query)["q"][0]
        assert "scph5501.bin" in query
        assert "490f666e1afb15b7362b406ed1cea246" in query
        assert "download" in query.casefold()
        assert "archive" in query.casefold()
        assert "PlayStation BIOS" not in query
    finally:
        dlg.close()


def test_bios_dialog_google_search_is_enabled_for_missing_bios(
    tmp_path: Path, monkeypatch
) -> None:
    from urllib.parse import parse_qs, urlparse
    from PyQt6.QtGui import QDesktopServices

    _app()
    ra = tmp_path / "ra_missing_search"
    for d in ("cores", "info", "playlists", "system"):
        (ra / d).mkdir(parents=True)
    (ra / "cores" / "pcsx_rearmed_libretro.dll").touch()
    (ra / "info" / "pcsx_rearmed_libretro.info").write_text(
        'display_name = "PlayStation (PCSX ReARMed)"\n'
        'firmware_count = "1"\n'
        'firmware0_desc = "PlayStation BIOS"\n'
        'firmware0_path = "scph5501.bin"\n'
        'firmware0_opt = "false"\n',
        encoding="utf-8",
    )
    opened: list[str] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)

    dlg = BiosDialog(ra, [])
    try:
        _pump_until(lambda: dlg.table.rowCount() == 1)
        assert dlg._selected_entry().status == "missing"
        assert dlg.btn_search_online.isEnabled()
        dlg._search_selected_online()

        query = parse_qs(urlparse(opened[0]).query)["q"][0]
        assert "scph5501.bin" in query
        assert "490f666e1afb15b7362b406ed1cea246" in query
        assert "download" in query.casefold()
        assert "archive" in query.casefold()
        assert "PlayStation BIOS" not in query
    finally:
        dlg.close()
