"""Tests for XML/CMP DAT metadata filters, label_display_mode UI, Arcade Multifilter, and Offline Thumbnail Importer."""

from __future__ import annotations

import json
from pathlib import Path

import pytest


def test_parse_arcade_dat_entries_xml_metadata_and_scan_filters(tmp_path: Path):
    from retroarch_companion.playlist_manager import (
        ArcadeScanFilter,
        parse_arcade_dat,
        parse_arcade_dat_entries,
        scan_rom_directory,
    )

    dat = tmp_path / "mame.xml"
    dat.write_text(
        """<?xml version="1.0"?>
<datafile>
  <machine name="neogeo" isbios="yes">
    <description>Neo-Geo</description>
  </machine>
  <machine name="qsound" isdevice="yes" runnable="no">
    <description>QSound</description>
  </machine>
  <machine name="sf2">
    <description>Street Fighter II: The World Warrior (World 910522)</description>
    <driver status="good"/>
  </machine>
  <machine name="sf2ce" cloneof="sf2" romof="sf2">
    <description>Street Fighter II': Champion Edition (World 920513)</description>
    <driver status="good"/>
  </machine>
  <machine name="broken3d" romof="neogeo">
    <description>Broken 3D Game</description>
    <disk name="broken3d_chd"/>
    <driver status="preliminary"/>
  </machine>
</datafile>
""",
        encoding="utf-8",
    )

    entries = parse_arcade_dat_entries(dat)
    assert entries["neogeo"].is_bios is True
    assert entries["neogeo"].is_bios_or_device is True
    assert entries["qsound"].is_device is True
    assert entries["qsound"].runnable is False
    assert entries["sf2"].is_clone is False
    assert entries["sf2"].driver_status == "good"
    assert entries["sf2ce"].cloneof == "sf2"
    assert entries["sf2ce"].romof == "sf2"
    assert entries["sf2ce"].is_clone is True
    assert entries["broken3d"].is_preliminary is True
    assert entries["broken3d"].chd_names == ("broken3d_chd",)

    # Backwards-compatible wrapper still returns {name: description}
    compat = parse_arcade_dat(dat)
    assert compat["sf2ce"] == "Street Fighter II': Champion Edition (World 920513)"

    roms = tmp_path / "roms"
    roms.mkdir()
    for name in ("neogeo.zip", "qsound.zip", "sf2.zip", "sf2ce.zip", "broken3d.zip", "unknown.zip"):
        (roms / name).write_bytes(b"PK\x05\x06" + b"\x00" * 18)

    # Without filter: all 6 included, DAT labels applied
    all_items = scan_rom_directory(roms, extensions={".zip"}, arcade_dat_entries=entries)
    assert len(all_items) == 6

    # Exclude BIOS/Device only
    no_bios = scan_rom_directory(
        roms,
        extensions={".zip"},
        arcade_dat_entries=entries,
        arcade_filter=ArcadeScanFilter(exclude_bios_device=True),
    )
    assert {Path(it.path).stem for it in no_bios} == {"sf2", "sf2ce", "broken3d", "unknown"}

    # Exclude BIOS/Device + Clones + Preliminary
    strict = scan_rom_directory(
        roms,
        extensions={".zip"},
        arcade_dat_entries=entries,
        arcade_filter=ArcadeScanFilter(
            exclude_bios_device=True,
            exclude_clones=True,
            exclude_preliminary=True,
        ),
    )
    assert {Path(it.path).stem for it in strict} == {"sf2", "unknown"}
    sf2_item = next(it for it in strict if Path(it.path).stem == "sf2")
    assert sf2_item.label == "Street Fighter II: The World Warrior (World 910522)"


def test_playlist_panel_label_display_mode_roundtrip(tmp_path: Path, monkeypatch):
    import sys
    from PyQt6.QtWidgets import QApplication, QMessageBox
    from retroarch_companion.config import AppConfig
    from retroarch_companion.models import PlaylistInfo
    from retroarch_companion.playlist_manager import load_playlist_document
    from retroarch_companion.playlist_parser import parse_playlist
    from retroarch_companion.ui.playlist_panel import PlaylistPanel

    _app = QApplication.instance() or QApplication(sys.argv)
    ra = tmp_path / "retroarch"
    pl_dir = ra / "playlists"
    pl_dir.mkdir(parents=True)
    lpl = pl_dir / "Arcade.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "label_display_mode": 3,
                "items": [
                    {
                        "path": "/roms/sf2.zip",
                        "label": "Street Fighter II (World 910522)",
                        "core_path": "DETECT",
                        "core_name": "DETECT",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        QMessageBox,
        "information",
        staticmethod(lambda *a, **kw: QMessageBox.StandardButton.Ok),
    )

    cfg = AppConfig(retroarch_dir=str(ra))
    pl = PlaylistInfo(name="Arcade", file_path=lpl, games=parse_playlist(lpl))
    panel = PlaylistPanel(cfg)
    try:
        panel.set_playlists([pl])
        assert panel.label_display_mode_combo.currentData() == 3
        assert panel._dirty is False

        idx = panel.label_display_mode_combo.findData(1)
        assert idx >= 0
        panel.label_display_mode_combo.setCurrentIndex(idx)
        assert panel._doc is not None
        assert panel._doc.label_display_mode == 1
        assert panel._dirty is True

        assert panel._on_save_playlist() is True
        reloaded = load_playlist_document(lpl)
        assert reloaded.label_display_mode == 1
    finally:
        panel.close()


def test_arcade_multifilter_catver_nplayers_genre_split_and_export(tmp_path: Path):
    from retroarch_companion.arcade_multifilter import (
        ArcadeMultifilterOptions,
        build_genre_playlists,
        export_arcade_filter_result,
        parse_catver_ini,
        parse_nplayers_ini,
        plan_arcade_filter,
    )
    from retroarch_companion.playlist_manager import load_playlist_document, parse_arcade_dat_entries

    dat = tmp_path / "mame.xml"
    dat.write_text(
        """<?xml version="1.0"?>
<datafile>
  <machine name="neogeo" isbios="yes">
    <description>Neo-Geo</description>
  </machine>
  <machine name="mslug" romof="neogeo">
    <description>Metal Slug - Super Vehicle-001</description>
    <driver status="good"/>
  </machine>
  <machine name="sf2">
    <description>Street Fighter II: The World Warrior</description>
    <driver status="good"/>
  </machine>
  <machine name="sf2ce" cloneof="sf2" romof="sf2">
    <description>Street Fighter II': Champion Edition</description>
    <driver status="good"/>
  </machine>
  <machine name="mahjng" romof="neogeo">
    <description>Adult Mahjong</description>
    <driver status="good"/>
  </machine>
  <machine name="area51">
    <description>Area 51</description>
    <disk name="area51"/>
    <driver status="good"/>
  </machine>
</datafile>
""",
        encoding="utf-8",
    )

    catver_path = tmp_path / "catver.ini"
    catver_path.write_text(
        """[Category]
mslug=Platform / Shooter Scrolling
sf2=Fighter / Versus
sf2ce=Fighter / Versus
mahjng=Tabletop / Mahjong * Mature *
area51=Shooter / Gun
""",
        encoding="utf-8",
    )

    nplayers_path = tmp_path / "nplayers.ini"
    nplayers_path.write_text(
        """[NPlayers]
mslug=2P sim
sf2=2P sim
sf2ce=2P sim
mahjng=1P
area51=2P sim
""",
        encoding="utf-8",
    )

    roms = tmp_path / "roms"
    roms.mkdir()
    for name in ("neogeo.zip", "mslug.zip", "sf2.zip", "sf2ce.zip", "mahjng.zip", "area51.zip"):
        (roms / name).write_bytes(b"ROMDATA-" + name.encode("ascii"))
    chd_dir = roms / "area51"
    chd_dir.mkdir()
    (chd_dir / "area51.chd").write_bytes(b"MComprHD-dummy")

    entries = parse_arcade_dat_entries(dat)
    catver = parse_catver_ini(catver_path)
    nplayers = parse_nplayers_ini(nplayers_path)

    assert catver["mahjng"].is_mature is True
    assert catver["mahjng"].category == "Tabletop"
    assert catver["mahjng"].subcategory == "Mahjong"
    assert nplayers["mslug"] == "2P sim"

    opts = ArcadeMultifilterOptions(
        exclude_bios_device=True,
        exclude_clones=True,
        exclude_mature=True,
        manual_exclude="Mahjong",
        include_bios_dependencies=True,
        include_chd=True,
    )
    res = plan_arcade_filter(roms, entries, catver, nplayers, opts)
    assert {g.short_name for g in res.matched} == {"mslug", "sf2", "area51"}
    assert {p.name for p in res.dependency_roms} == {"neogeo.zip"}
    assert any(p.name == "area51" for p in res.chd_paths)
    assert res.skipped_bios == 1
    assert res.skipped_clones == 1
    assert res.skipped_mature == 1

    # Export ROMs + BIOS + CHD + genre sub-playlists
    dest = tmp_path / "export_roms"
    pl_dir = tmp_path / "playlists"
    summary = export_arcade_filter_result(
        res,
        dest,
        playlists_dir=pl_dir,
        playlist_name="MAME",
        path_prefix="/roms/mame",
        split_by_genre=True,
    )
    assert summary.copied_roms == 3
    assert summary.copied_deps == 1
    assert summary.copied_chds == 1
    assert (dest / "neogeo.zip").is_file()
    assert (dest / "mslug.zip").is_file()
    assert (dest / "area51" / "area51.chd").is_file()
    assert not (dest / "sf2ce.zip").exists()
    assert not (dest / "mahjng.zip").exists()

    # Check generated genre playlists
    lpl_names = sorted(p.name for p in pl_dir.glob("*.lpl"))
    assert lpl_names == ["MAME - Fighter.lpl", "MAME - Platform.lpl", "MAME - Shooter.lpl"]
    fighter_doc = load_playlist_document(pl_dir / "MAME - Fighter.lpl")
    assert len(fighter_doc.items) == 1
    assert fighter_doc.items[0].path == "/roms/mame/sf2.zip"
    assert fighter_doc.items[0].label == "Street Fighter II: The World Warrior"


def test_offline_thumbnail_importer_from_folder_and_zip(tmp_path: Path):
    import zipfile
    from retroarch_companion.models import GameEntry, PlaylistInfo
    from retroarch_companion.thumbnail_importer import import_thumbnails_from_pack

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    ra_dir = tmp_path / "retroarch"
    (ra_dir / "thumbnails").mkdir(parents=True)

    from retroarch_companion.playlist_parser import sanitize_thumbnail_name

    playlist = PlaylistInfo(
        name="Sony - PlayStation",
        file_path=ra_dir / "playlists" / "Sony - PlayStation.lpl",
        games=[
            GameEntry(
                path="/roms/Crash Bandicoot.chd",
                label="Crash Bandicoot (USA)",
                sanitized_name=sanitize_thumbnail_name("Crash Bandicoot (USA)"),
                playlist_name="Sony - PlayStation",
            ),
            GameEntry(
                path="/roms/Metal Gear Solid.chd",
                label="Metal Gear Solid: VR Missions",
                sanitized_name=sanitize_thumbnail_name("Metal Gear Solid: VR Missions"),
                playlist_name="Sony - PlayStation",
            ),
        ],
    )

    # 1. Test ZIP pack import (nested GitHub-style folder inside zip)
    pack_zip = tmp_path / "Sony_-_PlayStation-master.zip"
    with zipfile.ZipFile(pack_zip, "w") as zf:
        zf.writestr(
            "Sony_-_PlayStation-master/Named_Boxarts/Crash Bandicoot (USA).png",
            png_bytes,
        )
        zf.writestr(
            "Sony_-_PlayStation-master/Named_Snaps/Metal Gear Solid_ VR Missions.png",
            png_bytes,
        )
        # Invalid PNG should be skipped with error
        zf.writestr(
            "Sony_-_PlayStation-master/Named_Titles/Crash Bandicoot (USA).png",
            b"NOT-A-PNG",
        )
        # Unrelated game should NOT be extracted
        zf.writestr(
            "Sony_-_PlayStation-master/Named_Boxarts/Other Game (USA).png",
            png_bytes,
        )

    summary = import_thumbnails_from_pack(
        pack_zip,
        playlist,
        ra_dir,
        enabled_types=("Named_Boxarts", "Named_Snaps", "Named_Titles"),
        allow_fuzzy=False,
    )
    assert summary.imported == 2
    assert summary.invalid_png == 1
    assert (
        ra_dir / "thumbnails" / "Sony - PlayStation" / "Named_Boxarts" / "Crash Bandicoot (USA).png"
    ).is_file()
    assert (
        ra_dir
        / "thumbnails"
        / "Sony - PlayStation"
        / "Named_Snaps"
        / "Metal Gear Solid_ VR Missions.png"
    ).is_file()
    assert not (
        ra_dir / "thumbnails" / "Sony - PlayStation" / "Named_Boxarts" / "Other Game (USA).png"
    ).exists()

    # 2. Test folder import with overwrite=False skips existing, imports new
    pack_dir = tmp_path / "local_pack"
    (pack_dir / "Named_Titles").mkdir(parents=True)
    (pack_dir / "Named_Titles" / "Crash Bandicoot (USA).png").write_bytes(png_bytes)
    (pack_dir / "Named_Boxarts").mkdir(parents=True)
    (pack_dir / "Named_Boxarts" / "Crash Bandicoot (USA).png").write_bytes(png_bytes)

    summary2 = import_thumbnails_from_pack(
        pack_dir,
        playlist,
        ra_dir,
        enabled_types=("Named_Boxarts", "Named_Titles"),
        overwrite=False,
        allow_fuzzy=False,
    )
    assert summary2.imported == 1
    assert summary2.skipped_existing == 1
    assert (
        ra_dir / "thumbnails" / "Sony - PlayStation" / "Named_Titles" / "Crash Bandicoot (USA).png"
    ).is_file()


def test_arcade_filter_and_thumbnail_import_dialogs_headless(tmp_path: Path):
    import sys
    from PyQt6.QtWidgets import QApplication
    from retroarch_companion.config import AppConfig
    from retroarch_companion.models import GameEntry, PlaylistInfo
    from retroarch_companion.playlist_parser import sanitize_thumbnail_name
    from retroarch_companion.ui.arcade_filter_dialog import ArcadeFilterDialog
    from retroarch_companion.ui.thumbnail_import_dialog import ThumbnailImportDialog

    _app = QApplication.instance() or QApplication(sys.argv)
    ra_dir = tmp_path / "retroarch"
    (ra_dir / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra_dir))

    af_dlg = ArcadeFilterDialog(cfg)
    try:
        assert af_dlg.btn_export.isEnabled() is False
        assert af_dlg.chk_no_bios.isChecked() is True
    finally:
        af_dlg.close()

    pl = PlaylistInfo(
        name="NES",
        file_path=ra_dir / "playlists" / "NES.lpl",
        games=[
            GameEntry(
                path="/roms/Mario.nes",
                label="Super Mario Bros. (World)",
                sanitized_name=sanitize_thumbnail_name("Super Mario Bros. (World)"),
                playlist_name="NES",
            )
        ],
    )
    ti_dlg = ThumbnailImportDialog(pl, ra_dir)
    try:
        assert ti_dlg.chk_fuzzy.isChecked() is True
        assert ti_dlg.chk_overwrite.isChecked() is False
    finally:
        ti_dlg.close()


def test_libretro_client_follows_git_symlink_and_guards_cycles_and_traversal(tmp_path: Path):
    from retroarch_companion.libretro_client import LibretroClient, LibretroError, PNG_MAGIC

    png_bytes = PNG_MAGIC + b"valid-png-payload"
    requested_urls: list[str] = []

    class _Resp:
        def __init__(self, status_code: int, content: bytes):
            self.status_code = status_code
            self.content = content

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    responses: dict[str, _Resp] = {
        # Same-folder symlink
        "https://raw.githubusercontent.com/libretro-thumbnails/Sega_-_Game_Gear/HEAD/Named_Boxarts/Smurfs%20%28Europe%29.png": _Resp(
            200, b"Smurfs (World).png\n"
        ),
        "https://raw.githubusercontent.com/libretro-thumbnails/Sega_-_Game_Gear/HEAD/Named_Boxarts/Smurfs%20%28World%29.png": _Resp(
            200, png_bytes
        ),
        # Cross-folder relative symlink
        "https://raw.githubusercontent.com/libretro-thumbnails/Sega_-_Game_Gear/HEAD/Named_Snaps/Alias.png": _Resp(
            200, b"../Named_Titles/Real.png"
        ),
        "https://raw.githubusercontent.com/libretro-thumbnails/Sega_-_Game_Gear/HEAD/Named_Titles/Real.png": _Resp(
            200, png_bytes
        ),
        # Cycle
        "https://raw.githubusercontent.com/libretro-thumbnails/Sega_-_Game_Gear/HEAD/Named_Boxarts/LoopA.png": _Resp(
            200, b"LoopB.png"
        ),
        "https://raw.githubusercontent.com/libretro-thumbnails/Sega_-_Game_Gear/HEAD/Named_Boxarts/LoopB.png": _Resp(
            200, b"LoopA.png"
        ),
        # Path traversal attempt
        "https://raw.githubusercontent.com/libretro-thumbnails/Sega_-_Game_Gear/HEAD/Named_Boxarts/Evil.png": _Resp(
            200, b"../../outside.png"
        ),
    }

    class _FakeSession:
        def get(self, url, **kwargs):
            requested_urls.append(url)
            return responses.get(url, _Resp(404, b"Not Found"))

    client = LibretroClient(cache_dir=tmp_path / "cache")
    client._get_session = lambda: _FakeSession()  # type: ignore[method-assign]

    # 1. Same-folder symlink in download_thumbnail
    dest1 = tmp_path / "smurfs.png"
    assert client.download_thumbnail("Sega_-_Game_Gear", "Named_Boxarts", "Smurfs (Europe)", dest1, branch="HEAD") is True
    assert dest1.read_bytes() == png_bytes

    # 2. Cross-folder relative symlink in download_preview_bytes
    preview = client.download_preview_bytes("Sega_-_Game_Gear", "Named_Snaps", "Alias", branch="HEAD")
    assert preview == png_bytes

    # 3. Symlink cycle must raise LibretroError (no infinite loop)
    with pytest.raises(LibretroError):
        client.download_thumbnail("Sega_-_Game_Gear", "Named_Boxarts", "LoopA", tmp_path / "loop.png", branch="HEAD")

    # 4. Path traversal symlink must raise LibretroError and never fetch outside repo
    before_raw = sum("raw.githubusercontent.com" in u for u in requested_urls)
    with pytest.raises(LibretroError):
        client.download_thumbnail("Sega_-_Game_Gear", "Named_Boxarts", "Evil", tmp_path / "evil.png", branch="HEAD")
    assert sum("raw.githubusercontent.com" in u for u in requested_urls) == before_raw + 1


def test_scan_rom_dir_dialog_warns_when_saved_dat_missing(tmp_path: Path):
    import sys
    from PyQt6.QtWidgets import QApplication
    from retroarch_companion.ui.playlist_panel import _ScanRomDirDialog

    _app = QApplication.instance() or QApplication(sys.argv)
    roms = tmp_path / "roms"
    roms.mkdir()
    (roms / "sf2.zip").write_bytes(b"PK")

    missing_dat = tmp_path / "missing_mame.dat"
    existing_dat = tmp_path / "real_mame.dat"
    existing_dat.write_text("<datafile/>", encoding="utf-8")

    dlg = _ScanRomDirDialog(roms, default_dat_path=str(missing_dat))
    try:
        # Immediately warns on open when saved DAT does not exist
        assert dlg.dat_warning_lbl.isHidden() is False
        assert missing_dat.name in dlg.dat_warning_lbl.text() or "DAT" in dlg.dat_warning_lbl.text()

        # Clears warning when valid existing file is entered
        dlg.dat_edit.setText(str(existing_dat))
        assert dlg.dat_warning_lbl.isHidden() is True

        # Reappears if edited back to missing file
        dlg.dat_edit.setText(str(missing_dat))
        assert dlg.dat_warning_lbl.isHidden() is False

        # Clears warning when field is emptied
        dlg.dat_edit.setText("")
        assert dlg.dat_warning_lbl.isHidden() is True
    finally:
        dlg.close()






