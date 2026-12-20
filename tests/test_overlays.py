"""Tests for multi-platform RetroArch overlay inspection, matching, renaming, and UI."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QApplication, QComboBox, QStyle

from retroarch_companion.config import AppConfig
from retroarch_companion.libretro_client import PNG_MAGIC
from retroarch_companion.models import GameEntry, PlaylistInfo, PlaylistThumbDiskStats
from retroarch_companion.overlay_manager import (
    BezelProjectClient,
    OverlayGameItem,
    OverlayManager,
    compute_overlay_overview_stats,
    create_config_for_bezel,
    create_new_overlay_from_image,
    detect_content_dir_name,
    detect_core_dir_for_game,
    detect_core_dir_for_playlist,
    duplicate_config,
    ensure_shared_bezel_files,
    extract_rom_dir_name,
    extract_rom_stem,
    get_overlay_config_stem,
    get_platform_profile,
    install_platform_overlay,
    is_arcade_playlist,
    list_local_system_overlays,
    parse_input_overlay,
    parse_overlay_png_path,
    rename_config,
    resolve_retroarch_ref,
)
from retroarch_companion.screenscraper_client import ScreenScraperClient
from retroarch_companion.ui.disk_stats_dialog import DiskStatsDialog
from retroarch_companion.ui.main_window import MainWindow
from retroarch_companion.ui.overlay_dialog import BulkBezelDownloadDialog, OverlayDialog
from retroarch_companion.ui.overlay_panel import _OverlayApplyWorker
from retroarch_companion.ui.style import apply_app_style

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


def _make_img_bytes(fmt: str) -> bytes:
    _ensure_qapp()
    img = QImage(16, 9, QImage.Format.Format_RGB32)
    img.fill(0xFF4488AA)
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    assert img.save(buf, fmt)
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


def test_overlay_path_and_archive_cfg_helpers(tmp_path: Path) -> None:
    assert extract_rom_stem("/media/Games/Alundra (USA)/Alundra (USA) (Rev 1).chd") == "Alundra (USA) (Rev 1)"
    assert extract_rom_stem(r"E:\roms\Doom (USA).pbp") == "Doom (USA)"
    assert extract_rom_stem("/media/roms/nes/1942 (Japan, USA).zip#1942 (Japan, USA).nes") == "1942 (Japan, USA)"
    assert extract_rom_dir_name("/media/roms/megadrive/Sonic.zip#Sonic.md") == "megadrive"
    assert extract_rom_dir_name("/media/Games/Alundra (USA)/Alundra (USA).chd") == "Alundra (USA)"

    bezel_dir = tmp_path / "overlay" / "GameBezels" / "PSX"
    bezel_dir.mkdir(parents=True)
    (bezel_dir / "Alundra_(USA).png").write_bytes(b"png")
    bezel_cfg = bezel_dir / "Alundra (USA).cfg"
    bezel_cfg.write_text(
        "overlays = 1\noverlay0_overlay = Alundra_(USA).png\noverlay0_full_screen = true\n",
        encoding="utf-8",
    )

    game_cfg = tmp_path / "config" / "PCSX-ReARMed" / "Alundra (USA).cfg"
    game_cfg.parent.mkdir(parents=True)
    game_cfg.write_text(
        'input_overlay = ":/overlay/GameBezels/PSX/Alundra (USA).cfg"\n',
        encoding="utf-8",
    )

    ref = parse_input_overlay(game_cfg)
    assert ref == ":/overlay/GameBezels/PSX/Alundra (USA).cfg"
    resolved_cfg = resolve_retroarch_ref(tmp_path, ref)
    assert resolved_cfg == bezel_cfg
    resolved_png = parse_overlay_png_path(resolved_cfg)
    assert resolved_png == bezel_dir / "Alundra_(USA).png"


def test_platform_profiles_core_and_content_dir_detection(tmp_path: Path) -> None:
    (tmp_path / "config" / "PicoDrive").mkdir(parents=True)
    (tmp_path / "config" / "Gambatte").mkdir(parents=True)
    (tmp_path / "config" / "PPSSPP").mkdir(parents=True)

    md_pl = PlaylistInfo(
        name="Sega - Mega Drive - Genesis",
        file_path=tmp_path / "playlists" / "Sega - Mega Drive - Genesis.lpl",
        games=[
            GameEntry("Sonic", "/media/roms/megadrive/Sonic.zip#Sonic.md", "Sonic", "Sega - Mega Drive - Genesis"),
            GameEntry("Comix Zone", "/media/roms/megadrive/Comix.zip#Comix.md", "Comix Zone", "Sega - Mega Drive - Genesis"),
        ],
    )
    assert get_platform_profile(md_pl.name).theme_repo == "bezelproject-MegaDrive"
    assert detect_core_dir_for_playlist(tmp_path, md_pl) == "PicoDrive"
    assert detect_content_dir_name(md_pl) == "megadrive"

    gb_pl = PlaylistInfo(
        name="Nintendo - Game Boy",
        file_path=tmp_path / "playlists" / "Nintendo - Game Boy.lpl",
        games=[
            GameEntry("Tetris", "/media/roms/gb/Tetris.zip#Tetris.gb", "Tetris", "Nintendo - Game Boy"),
            GameEntry("Mario", "/media/roms/gb/Mario.zip#Mario.gb", "Mario", "Nintendo - Game Boy"),
        ],
    )
    assert detect_core_dir_for_playlist(tmp_path, gb_pl) == "Gambatte"
    assert detect_content_dir_name(gb_pl) == "gb"

    psp_prof = get_platform_profile("Sony - PlayStation Portable")
    assert psp_prof.theme_repo == ""
    assert psp_prof.sa_repo == "bezelprojectSA-PSP"

    psx_pl = PlaylistInfo(
        name="AutoBleem",
        file_path=tmp_path / "playlists" / "AutoBleem.lpl",
        games=[
            GameEntry("A", "/media/Games/Game A/Game A.chd", "A", "AutoBleem"),
            GameEntry("B", "/media/Games/Game B/Game B.chd", "B", "AutoBleem"),
        ],
    )
    assert detect_content_dir_name(psx_pl) == ""


def test_overlay_manager_inspect_and_matching(tmp_path: Path) -> None:
    bezel_dir = tmp_path / "overlay" / "GameBezels" / "PSX"
    cfg_dir = tmp_path / "config" / "PCSX-ReARMed"
    bezel_dir.mkdir(parents=True)
    cfg_dir.mkdir(parents=True)

    for stem, png_name in (
        ("Alundra (USA)", "Alundra_(USA).png"),
        ("Chaos Break (Europe)", "Chaos_Break_(Europe).png"),
        ("Fear Effect 2 - Retro Helix (USA)", "Fear_Effect_2.png"),
        ("007 Racing (USA)", "007_Racing_(USA).png"),
    ):
        (bezel_dir / png_name).write_bytes(_make_img_bytes("PNG"))
        (bezel_dir / f"{stem}.cfg").write_text(
            f"overlays = 1\noverlay0_overlay = {png_name}\n",
            encoding="utf-8",
        )
        (cfg_dir / f"{stem}.cfg").write_text(
            f'input_overlay = ":/overlay/GameBezels/PSX/{stem}.cfg"\ninput_overlay_scale = "1.010000"\n',
            encoding="utf-8",
        )

    pl = PlaylistInfo(
        name="AutoBleem",
        file_path=tmp_path / "playlists" / "AutoBleem.lpl",
        repo_name="Sony_-_PlayStation",
        games=[
            GameEntry("007 - Racing", "/media/Games/007 Racing (USA)/007 Racing (USA).chd", "007 - Racing", "AutoBleem"),
            GameEntry("Alundra", "/media/Games/Alundra (USA) (Rev 1)/Alundra (USA) (Rev 1).chd", "Alundra", "AutoBleem"),
            GameEntry("Chaos Break", "/media/Games/Chaos Break (Europe) (En-Fr-De-It)/Chaos Break (Europe) (En-Fr-De-It).chd", "Chaos Break", "AutoBleem"),
            GameEntry("Fear Effect 2 - Retro Helix", "/media/Games/Fear Effect 2/Fear Effect 2 - Retro Helix (USA) (Disc 1) (Rev 1).chd", "Fear Effect 2 - Retro Helix", "AutoBleem"),
        ],
    )

    mgr = OverlayManager(tmp_path)
    items = mgr.inspect_playlists([pl])
    assert len(items) == 4

    assert items[0].has_config is True
    assert items[0].overlay_valid is True

    assert items[1].has_config is False
    assert items[1].suggestion is not None
    assert items[1].suggestion.name == "Alundra (USA)"
    assert items[1].suggestion.score >= 0.90

    assert items[2].has_config is False
    assert items[2].suggestion is not None
    assert items[2].suggestion.name == "Chaos Break (Europe)"

    assert items[3].has_config is False
    assert items[3].suggestion is not None
    assert items[3].suggestion.name == "Fear Effect 2 - Retro Helix (USA)"


def test_rename_duplicate_and_install_platform_overlay(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "config" / "PCSX-ReARMed"
    bezel_dir = tmp_path / "overlay" / "GameBezels" / "PSX"
    cfg_dir.mkdir(parents=True)
    bezel_dir.mkdir(parents=True)

    src_cfg = cfg_dir / "Alundra (USA).cfg"
    src_cfg.write_text(
        'input_overlay = ":/overlay/GameBezels/PSX/Alundra (USA).cfg"\ninput_overlay_scale = "1.010000"\n',
        encoding="utf-8",
    )
    dup_cfg = cfg_dir / "Alundra (USA) (Dup).cfg"
    duplicate_config(src_cfg, dup_cfg)
    assert src_cfg.is_file()
    assert dup_cfg.read_text(encoding="utf-8") == src_cfg.read_text(encoding="utf-8")

    renamed_cfg = cfg_dir / "Alundra (USA) (Rev 1).cfg"
    rename_config(src_cfg, renamed_cfg)
    assert not src_cfg.exists()
    assert renamed_cfg.is_file()
    assert 'input_overlay_scale = "1.010000"' in renamed_cfg.read_text(encoding="utf-8")

    # create_config_for_bezel preserves unrelated lines
    target_cfg = cfg_dir / "Existing.cfg"
    target_cfg.write_text('video_smooth = "false"\n', encoding="utf-8")
    bezel_cfg = bezel_dir / "Chaos Break (Europe).cfg"
    bezel_cfg.write_text("overlays = 1\n", encoding="utf-8")
    create_config_for_bezel(bezel_cfg, target_cfg, tmp_path)
    updated_txt = target_cfg.read_text(encoding="utf-8")
    assert 'video_smooth = "false"' in updated_txt
    assert 'input_overlay = ":/overlay/GameBezels/PSX/Chaos Break (Europe).cfg"' in updated_txt

    # create_new_overlay_from_image converts JPEG -> PNG and creates all 3 files
    jpg_bytes = _make_img_bytes("JPG")
    g_cfg, b_cfg, b_png = create_new_overlay_from_image(
        image_bytes=jpg_bytes,
        rom_stem="Brave Prove (English v1.1a)",
        retroarch_dir=tmp_path,
    )
    assert b_png.is_file()
    assert b_png.read_bytes().startswith(PNG_MAGIC)
    assert b_cfg.is_file()
    assert parse_overlay_png_path(b_cfg) == b_png
    assert g_cfg.is_file()
    assert parse_input_overlay(g_cfg) == ":/overlay/GameBezels/PSX/Brave Prove (English v1.1a).cfg"

    # install_platform_overlay writes content-directory override with enable+opacity=1.0
    pico_dir_cfg = tmp_path / "config" / "PicoDrive" / "megadrive.cfg"
    pico_dir_cfg.parent.mkdir(parents=True)
    pico_dir_cfg.write_text('video_smooth = "true"\n', encoding="utf-8")
    plat_cfg, plat_bezel_cfg, plat_png = install_platform_overlay(
        image_bytes=_make_img_bytes("PNG"),
        bezel_cfg_path=None,
        retroarch_dir=tmp_path,
        core_dir="PicoDrive",
        override_stem="megadrive",
        bezels_subdir="MegaDrive",
        bezel_name="MegaDrive System",
    )
    assert plat_cfg == pico_dir_cfg
    assert plat_png is not None and plat_png.is_file()
    txt = plat_cfg.read_text(encoding="utf-8")
    assert 'video_smooth = "true"' in txt
    assert 'input_overlay = ":/overlay/GameBezels/MegaDrive/MegaDrive System.cfg"' in txt
    assert 'input_overlay_enable = "true"' in txt
    assert 'input_overlay_opacity = "1.000000"' in txt


def test_bezel_project_client_multi_repo_match_and_search(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    bp_dir = cache_dir / "bezelproject"
    bp_dir.mkdir(parents=True)
    (bp_dir / "bezelproject-MAME.json").write_text(
        json.dumps(
            {
                "branch": "master",
                "entries": {
                    "avsp": "retroarch/overlay/ArcadeBezels/avsp.png",
                    "sfz3ugd": "retroarch/overlay/ArcadeBezels/sfz3ugd.png",
                },
            }
        ),
        encoding="utf-8",
    )
    (cache_dir / "bezelproject_PSX.json").write_text(
        json.dumps(
            {
                "branch": "master",
                "names": [
                    "007_-_The_World_Is_Not_Enough_(USA)",
                    "Alundra_(USA)",
                ],
            }
        ),
        encoding="utf-8",
    )

    client = BezelProjectClient(cache_dir=cache_dir, repo_name="bezelproject-PSX")
    assert client.has_cached_names() is True
    hits = client.match_bezel(
        "Alundra",
        "/media/Games/Alundra (USA) (Rev 1)/Alundra (USA) (Rev 1).chd",
        top_n=1,
    )
    assert hits and hits[0][0] == "Alundra_(USA)" and hits[0][1] >= 0.90

    client.set_repo("bezelproject-MAME")
    assert client.has_cached_names() is True
    assert client.search("avsp") == ["avsp"]


def test_screenscraper_client_parses_bezel_media() -> None:
    client = ScreenScraperClient("dev", "dp", "user", "pw")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "response": {
            "jeux": [
                {
                    "id": "555",
                    "noms": [{"region": "us", "text": "Alundra"}],
                    "systeme": {"id": "57", "text": "PlayStation"},
                    "medias": [
                        {"type": "bezel-4-3", "region": "wor", "url": "https://ss.example/b43.png"},
                        {"type": "bezel-16-9", "region": "us", "url": "https://ss.example/b169.png"},
                    ],
                }
            ]
        }
    }
    client.session.get = MagicMock(return_value=mock_resp)
    res = client.search_games("Alundra", system_id="57")
    assert len(res) == 1
    assert res[0].has_bezel is True
    assert res[0].bezel_url == "https://ss.example/b169.png"


def test_mainwindow_overlay_tab_inplace_rename_and_platform_switch(tmp_path: Path) -> None:
    _ensure_qapp()
    ra_dir = tmp_path / "retroarch"
    pl_dir = ra_dir / "playlists"
    bezel_dir = ra_dir / "overlay" / "GameBezels" / "PSX"
    cfg_pcsx = ra_dir / "config" / "PCSX-ReARMed"
    cfg_pico = ra_dir / "config" / "PicoDrive"
    pl_dir.mkdir(parents=True)
    bezel_dir.mkdir(parents=True)
    cfg_pcsx.mkdir(parents=True)
    cfg_pico.mkdir(parents=True)

    (bezel_dir / "Alundra_(USA).png").write_bytes(_make_img_bytes("PNG"))
    (bezel_dir / "Alundra (USA).cfg").write_text(
        "overlays = 1\noverlay0_overlay = Alundra_(USA).png\n", encoding="utf-8"
    )
    (bezel_dir / "Doom_(USA).png").write_bytes(_make_img_bytes("PNG"))
    (bezel_dir / "Doom (USA).cfg").write_text(
        "overlays = 1\noverlay0_overlay = Doom_(USA).png\n", encoding="utf-8"
    )
    # Alundra (USA).cfg is unused by any game -> safe to rename
    (cfg_pcsx / "Alundra (USA).cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/PSX/Alundra (USA).cfg"\n',
        encoding="utf-8",
    )
    # Doom (USA).cfg IS used by game 1 -> game 2 must duplicate (not delete!) Doom (USA).cfg
    (cfg_pcsx / "Doom (USA).cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/PSX/Doom (USA).cfg"\n',
        encoding="utf-8",
    )

    (pl_dir / "AutoBleem.lpl").write_text(
        json.dumps(
            {
                "version": "1.0",
                "items": [
                    {
                        "path": "/media/Games/Alundra (USA) (Rev 1)/Alundra (USA) (Rev 1).chd",
                        "label": "Alundra",
                    },
                    {
                        "path": "/media/Games/Doom (USA)/Doom (USA).chd",
                        "label": "Doom",
                    },
                    {
                        "path": "/media/Games/Doom (USA) (Rev 1)/Doom (USA) (Rev 1).chd",
                        "label": "Doom Rev 1",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    (pl_dir / "Sega - Mega Drive - Genesis.lpl").write_text(
        json.dumps(
            {
                "version": "1.0",
                "items": [
                    {
                        "path": "/media/roms/megadrive/Sonic (USA).zip#Sonic (USA).md",
                        "label": "Sonic (USA)",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    cfg = AppConfig(
        retroarch_dir=str(ra_dir),
        repo_overrides={"AutoBleem": "Sony_-_PlayStation"},
        device_profiles=[
            {
                "name": "PS Classic",
                "retroarch_dir": str(ra_dir),
                "platform": "psc",
                "roms_prefix": "/media/roms",
                "cores_prefix": "/media/retroarch/cores",
                "core_ext": ".so",
                "legacy_arcade_config_names": True,
            }
        ],
        active_profile="PS Classic",
    )
    win = MainWindow(config=cfg)
    try:
        win.mode_tabs.setCurrentIndex(1)
        panel = win.overlay_panel

        _pump_until(lambda: panel.table.rowCount() == 3)
        scan_gen_before = panel._scan_gen
        assert "Авто" in panel.table.item(0, 3).text()
        assert panel.btn_dup_one.text() == "Переименовать конфиг"

        # 1. Rename Alundra (USA).cfg -> Alundra (USA) (Rev 1).cfg IN-PLACE (no full rescan!)
        panel._apply_selected_suggestion()
        _pump_until(lambda: "✓ Конфиг" in panel.table.item(0, 3).text())
        assert panel._scan_gen == scan_gen_before
        assert (cfg_pcsx / "Alundra (USA) (Rev 1).cfg").is_file()
        assert not (cfg_pcsx / "Alundra (USA).cfg").exists()

        # 2. Doom (USA) (Rev 1) duplicates Doom (USA).cfg without deleting Doom (USA).cfg
        panel.table.selectRow(2)
        _pump_until(lambda: panel._selected_item() is not None and panel._selected_item().game_index == 2)
        assert panel.btn_dup_one.text() == "Продублировать конфиг"
        panel._apply_selected_suggestion()
        _pump_until(lambda: "✓ Конфиг" in panel.table.item(2, 3).text())
        assert (cfg_pcsx / "Doom (USA).cfg").is_file()
        assert (cfg_pcsx / "Doom (USA) (Rev 1).cfg").is_file()
        assert panel._scan_gen == scan_gen_before

        # 3. Switch playlist to Sega - Mega Drive - Genesis -> auto-selects PicoDrive & MegaDrive
        md_idx = panel.playlist_combo.findData("Sega - Mega Drive - Genesis")
        assert md_idx >= 0
        panel.playlist_combo.setCurrentIndex(md_idx)
        assert panel.core_combo.currentText() == "PicoDrive"
        assert panel._current_bezel_repo() == "bezelproject-MegaDrive"
        _pump_until(lambda: panel.table.rowCount() == 1 and panel.table.item(0, 2).text() == "Sonic (USA)")
    finally:
        win.close()


def test_bezel_project_system_bezels_cache_matching_and_download(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    bp_dir = cache_dir / "bezelproject"
    bp_dir.mkdir(parents=True)

    # 1. Cache file with ONLY system_entries must NOT satisfy has_cached_names()
    client = BezelProjectClient(cache_dir=cache_dir, repo_name="bezelproject-MAME")
    mame_cache = bp_dir / "bezelproject-MAME.json"
    mame_cache.write_text(
        json.dumps({"repo_name": "bezelproject-MAME", "system_entries": {"MAME-Horizontal": "retroarch/overlay/MAME-Horizontal.png"}}),
        encoding="utf-8",
    )
    assert client.has_cached_system_bezels() is True
    assert client.has_cached_names() is False
    assert client.get_cached_system_bezels() == ["MAME-Horizontal"]

    # 2. Pre-populated legacy/truncated PSX cache without system_entries
    client.set_repo("bezelproject-PSX")
    psx_cache = bp_dir / "bezelproject-PSX.json"
    psx_cache.write_text(
        json.dumps(
            {
                "repo_name": "bezelproject-PSX",
                "branch": "master",
                "entries": {
                    "Sony-PlayStation": "retroarch/overlay/Sony-PlayStation.png",
                    "Alundra_(USA)": "retroarch/overlay/GameBezels/PSX/Alundra_(USA).png",
                },
                "names": ["Alundra_(USA)", "Sony-PlayStation"],
            }
        ),
        encoding="utf-8",
    )
    assert client.has_cached_names() is True
    assert client.has_cached_system_bezels() is False

    # Pure system bezel must never match a game named "PlayStation..."
    assert client.match_bezel("Sony PlayStation", "/media/Games/Sony PlayStation/Sony PlayStation.chd") == []

    # Mock /contents/retroarch/overlay response + raw PNG download
    contents_resp = MagicMock()
    contents_resp.status_code = 200
    contents_resp.headers = {}
    contents_resp.json.return_value = [
        {"type": "dir", "name": "GameBezels", "path": "retroarch/overlay/GameBezels"},
        {"type": "file", "name": "Sony-PlayStation.png", "path": "retroarch/overlay/Sony-PlayStation.png"},
    ]
    png_bytes = _make_img_bytes("PNG")
    raw_resp = MagicMock()
    raw_resp.status_code = 200
    raw_resp.content = png_bytes

    def fake_get(url: str, **_kwargs):
        if url.endswith("/contents/retroarch/overlay"):
            return contents_resp
        if url.endswith("/retroarch/overlay/Sony-PlayStation.png"):
            return raw_resp
        raise AssertionError(f"Unexpected URL: {url}")

    client.session.get = MagicMock(side_effect=fake_get)
    stems = client.get_system_bezels(force_refresh=False)
    assert stems == ["Sony-PlayStation"]

    # Existing 'entries' & 'names' preserved in cache file alongside 'system_entries'
    saved = json.loads(psx_cache.read_text(encoding="utf-8"))
    assert "Alundra_(USA)" in saved["entries"]
    assert saved["system_entries"] == {"Sony-PlayStation": "retroarch/overlay/Sony-PlayStation.png"}

    # Download system bezel resolves retroarch/overlay/Sony-PlayStation.png
    downloaded = client.download_bezel_png("Sony-PlayStation")
    assert downloaded == png_bytes


def test_ensure_shared_and_list_local_system_overlays(tmp_path: Path) -> None:
    png_bytes = _make_img_bytes("PNG")
    cfg1, png1 = ensure_shared_bezel_files(
        image_bytes=png_bytes,
        retroarch_dir=tmp_path,
        bezels_subdir="PSX",
        bezel_name="Sony-PlayStation",
    )
    assert cfg1.is_file()
    assert png1.is_file()
    assert parse_overlay_png_path(cfg1) == png1

    # Regular per-game bezel should NOT appear in list_local_system_overlays unless known
    ensure_shared_bezel_files(
        image_bytes=png_bytes,
        retroarch_dir=tmp_path,
        bezels_subdir="PSX",
        bezel_name="Alundra (USA)",
    )
    bezels_dir = tmp_path / "overlay" / "Bezels"
    bezels_dir.mkdir(parents=True)
    (bezels_dir / "PSX_Custom.png").write_bytes(png_bytes)
    (bezels_dir / "PSX_Custom.cfg").write_text(
        "overlays = 1\noverlay0_overlay = PSX_Custom.png\n", encoding="utf-8"
    )
    # scanlines.cfg in overlay/ root must be skipped
    overlay_root = tmp_path / "overlay"
    (overlay_root / "scanlines.png").write_bytes(png_bytes)
    (overlay_root / "scanlines.cfg").write_text(
        "overlays = 1\noverlay0_overlay = scanlines.png\n", encoding="utf-8"
    )

    found = list_local_system_overlays(
        tmp_path,
        "PSX",
        known_system_stems={"Sony-PlayStation"},
    )
    stems = [stem for stem, _ in found]
    assert "Sony-PlayStation" in stems
    assert "PSX_Custom" in stems
    assert "Alundra (USA)" not in stems
    assert "scanlines" not in stems


def test_overlay_apply_worker_remote_and_local_fallback(tmp_path: Path) -> None:
    _ensure_qapp()
    cache_dir = tmp_path / "cache"
    bp_dir = cache_dir / "bezelproject"
    bp_dir.mkdir(parents=True)
    (bp_dir / "bezelproject-PSX.json").write_text(
        json.dumps(
            {
                "repo_name": "bezelproject-PSX",
                "branch": "master",
                "entries": {
                    "Alundra_(USA)": "retroarch/overlay/GameBezels/PSX/Alundra_(USA).png",
                    "Sony-PlayStation": "retroarch/overlay/Sony-PlayStation.png",
                },
                "system_entries": {
                    "Sony-PlayStation": "retroarch/overlay/Sony-PlayStation.png",
                },
                "names": ["Alundra_(USA)", "Sony-PlayStation"],
            }
        ),
        encoding="utf-8",
    )

    ra_dir = tmp_path / "ra"
    cfg_dir = ra_dir / "config" / "PCSX-ReARMed"
    cfg_dir.mkdir(parents=True)

    items = [
        OverlayGameItem(
            "AutoBleem", 0, "Alundra", "/media/Games/Alundra (USA)/Alundra (USA).chd",
            "Alundra (USA)", cfg_dir / "Alundra (USA).cfg", False,
        ),
        OverlayGameItem(
            "AutoBleem", 1, "Unknown Game One", "/media/Games/Unknown1/Unknown Game One.chd",
            "Unknown Game One", cfg_dir / "Unknown Game One.cfg", False,
        ),
        OverlayGameItem(
            "AutoBleem", 2, "Unknown Game Two", "/media/Games/Unknown2/Unknown Game Two.chd",
            "Unknown Game Two", cfg_dir / "Unknown Game Two.cfg", False,
        ),
    ]

    png_bytes = _make_img_bytes("PNG")
    client = BezelProjectClient(cache_dir=cache_dir, repo_name="bezelproject-PSX")
    dl_calls: list[str] = []

    def fake_download(stem: str) -> bytes:
        dl_calls.append(stem)
        return png_bytes

    client.download_bezel_png = MagicMock(side_effect=fake_download)

    worker = _OverlayApplyWorker(
        mode="bezel_project",
        retroarch_dir=ra_dir,
        core_dir="PCSX-ReARMed",
        bezels_subdir="PSX",
        bezel_items=items,
        bezel_client=client,
        bezel_repo="bezelproject-PSX",
        fuzzy_threshold=0.85,
        fallback_source="remote",
        fallback_bezel_stem="Sony-PlayStation",
        fallback_bezel_repo="bezelproject-PSX",
    )
    results: list[tuple] = []
    worker.finished_apply.connect(lambda *args: results.append(args))
    worker.run()

    assert len(results) == 1
    applied, skipped, errors, cancelled, _ = results[0]
    assert applied == 3
    assert skipped == 0
    assert errors == []
    assert cancelled is False
    assert worker.fallback_applied == 2
    assert dl_calls == ["Alundra_(USA)", "Sony-PlayStation"]

    ref1 = parse_input_overlay(cfg_dir / "Unknown Game One.cfg")
    ref2 = parse_input_overlay(cfg_dir / "Unknown Game Two.cfg")
    assert ref1 == ":/overlay/GameBezels/PSX/Sony-PlayStation.cfg"
    assert ref1 == ref2
    assert (ra_dir / "overlay" / "GameBezels" / "PSX" / "Sony-PlayStation.cfg").is_file()

    # Now verify local_cfg fallback against an existing local system .cfg
    local_sys_cfg = ra_dir / "overlay" / "Bezels" / "CustomPSX.cfg"
    local_sys_cfg.parent.mkdir(parents=True)
    (local_sys_cfg.parent / "CustomPSX.png").write_bytes(png_bytes)
    local_sys_cfg.write_text("overlays = 1\noverlay0_overlay = CustomPSX.png\n", encoding="utf-8")

    item3 = OverlayGameItem(
        "AutoBleem", 3, "Unknown Game Three", "/media/Games/Unknown3/Unknown Game Three.chd",
        "Unknown Game Three", cfg_dir / "Unknown Game Three.cfg", False,
    )
    worker2 = _OverlayApplyWorker(
        mode="bezel_project",
        retroarch_dir=ra_dir,
        core_dir="PCSX-ReARMed",
        bezels_subdir="PSX",
        bezel_items=[item3],
        bezel_client=client,
        bezel_repo="bezelproject-PSX",
        fuzzy_threshold=0.85,
        fallback_source="local_cfg",
        fallback_local_path=local_sys_cfg,
    )
    results2: list[tuple] = []
    worker2.finished_apply.connect(lambda *args: results2.append(args))
    worker2.run()
    assert results2[0][0] == 1
    assert worker2.fallback_applied == 1
    assert parse_input_overlay(cfg_dir / "Unknown Game Three.cfg") == ":/overlay/Bezels/CustomPSX.cfg"


def test_bulk_and_overlay_dialogs_universal_overlay_ui(tmp_path: Path) -> None:
    _ensure_qapp()
    cache_dir = tmp_path / "cache"
    bp_dir = cache_dir / "bezelproject"
    bp_dir.mkdir(parents=True)
    (bp_dir / "bezelproject-PSX.json").write_text(
        json.dumps(
            {
                "repo_name": "bezelproject-PSX",
                "branch": "master",
                "entries": {
                    "Alundra_(USA)": "retroarch/overlay/GameBezels/PSX/Alundra_(USA).png",
                    "Sony-PlayStation": "retroarch/overlay/Sony-PlayStation.png",
                },
                "system_entries": {
                    "Sony-PlayStation": "retroarch/overlay/Sony-PlayStation.png",
                },
                "names": ["Alundra_(USA)", "Sony-PlayStation"],
            }
        ),
        encoding="utf-8",
    )

    ra_dir = tmp_path / "ra"
    bezels_dir = ra_dir / "overlay" / "Bezels"
    bezels_dir.mkdir(parents=True)
    (bezels_dir / "LocalPSX.png").write_bytes(_make_img_bytes("PNG"))
    (bezels_dir / "LocalPSX.cfg").write_text(
        "overlays = 1\noverlay0_overlay = LocalPSX.png\n", encoding="utf-8"
    )

    client = BezelProjectClient(cache_dir=cache_dir, repo_name="bezelproject-PSX")

    bulk_dlg = BulkBezelDownloadDialog(
        repo_name="bezelproject-PSX",
        missing_count=5,
        retroarch_dir=ra_dir,
        bezels_subdir="PSX",
        bezel_client=client,
        auto_fetch_remote=False,
    )
    try:
        assert bulk_dlg.chk_use_fallback.isChecked() is False
        assert bulk_dlg.fallback_combo.isEnabled() is False
        assert bulk_dlg.fallback_combo.count() == 2
        assert "Sony-PlayStation" in bulk_dlg.fallback_combo.itemText(0)
        assert "LocalPSX" in bulk_dlg.fallback_combo.itemText(1)
        assert bulk_dlg.get_fallback_selection()["enabled"] is False

        bulk_dlg.chk_use_fallback.setChecked(True)
        assert bulk_dlg.fallback_combo.isEnabled() is True
        sel = bulk_dlg.get_fallback_selection()
        assert sel["enabled"] is True
        assert sel["source"] == "remote"
        assert sel["bezel_stem"] == "Sony-PlayStation"
    finally:
        bulk_dlg.close()

    mgr = OverlayManager(ra_dir, core_dir="PCSX-ReARMed", bezels_subdir="PSX")
    unmatched = OverlayGameItem(
        playlist_name="AutoBleem",
        game_index=0,
        label="Completely Obscure Title XYZ",
        rom_path="/media/Games/Completely Obscure Title XYZ/Completely Obscure Title XYZ.chd",
        rom_stem="Completely Obscure Title XYZ",
        config_path=ra_dir / "config" / "PCSX-ReARMed" / "Completely Obscure Title XYZ.cfg",
        has_config=False,
    )
    ov_dlg = OverlayDialog(
        item=unmatched,
        manager=mgr,
        bezel_client=client,
        ss_client=None,
        bezel_repo="bezelproject-PSX",
    )
    try:
        assert ov_dlg.sys_bezel_combo.count() == 2
        assert ov_dlg.btn_sys_bezel_apply.isEnabled() is True
        assert ov_dlg.bezel_table.rowCount() >= 1
        assert ov_dlg.bezel_table.item(0, 0).text() == "Sony-PlayStation"
        assert ov_dlg.bezel_table.item(0, 1).text() == "Система"
    finally:
        ov_dlg.close()


def test_compute_overlay_overview_stats_deduplicates_shared_platforms(tmp_path: Path) -> None:
    cfg_pcsx = tmp_path / "config" / "PCSX-ReARMed"
    cfg_mame = tmp_path / "config" / "MAME 2003-Plus"
    gb_psx = tmp_path / "overlay" / "GameBezels" / "PSX"
    gb_mame = tmp_path / "overlay" / "GameBezels" / "MAME"
    cfg_pcsx.mkdir(parents=True)
    cfg_mame.mkdir(parents=True)
    gb_psx.mkdir(parents=True)
    gb_mame.mkdir(parents=True)

    (cfg_pcsx / "Game One.cfg").write_bytes(b"a" * 50)
    (cfg_mame / "avsp.cfg").write_bytes(b"b" * 70)
    (gb_psx / "Game One.png").write_bytes(b"c" * 300)
    (gb_mame / "avsp.png").write_bytes(b"d" * 500)

    pls = [
        PlaylistInfo(
            name="AutoBleem",
            file_path=tmp_path / "playlists" / "AutoBleem.lpl",
            games=[
                GameEntry("Game One", "/Games/Game One.chd", "Game One", "AutoBleem"),
                GameEntry("Game Two", "/Games/Game Two.chd", "Game Two", "AutoBleem"),
            ],
        ),
        PlaylistInfo(
            name="Sony - PlayStation",
            file_path=tmp_path / "playlists" / "Sony - PlayStation.lpl",
            games=[
                GameEntry("Game One", "/Games/Game One.chd", "Game One", "Sony - PlayStation"),
            ],
        ),
        PlaylistInfo(
            name="FBNeo - Arcade Games",
            file_path=tmp_path / "playlists" / "FBNeo - Arcade Games.lpl",
            games=[
                GameEntry("Aliens vs Predator", "/roms/fbneo/avsp.zip", "Aliens vs Predator", "FBNeo - Arcade Games"),
                GameEntry("1942", "/roms/fbneo/1942.zip", "1942", "FBNeo - Arcade Games"),
            ],
        ),
    ]
    # Point FBNeo profile to existing MAME 2003-Plus core dir (detect_core_dir_for_playlist prefers profile.default_core_dir if present)
    cfg_fbneo = tmp_path / "config" / "FinalBurn Neo"
    cfg_fbneo.mkdir(parents=True)
    (cfg_fbneo / "avsp.cfg").write_bytes(b"b" * 70)

    stats = compute_overlay_overview_stats(tmp_path, pls)
    assert stats.per_playlist["AutoBleem"].missing_configs == 1
    assert stats.per_playlist["AutoBleem"].total_games == 2
    assert stats.per_playlist["Sony - PlayStation"].missing_configs == 0
    assert stats.per_playlist["FBNeo - Arcade Games"].missing_configs == 1

    # AutoBleem + Sony - PlayStation share PCSX-ReARMed (50 bytes) and PSX (300 bytes), deduplicated in totals!
    assert stats.total_configs_bytes == 50 + 70
    assert stats.total_configs_files == 2
    assert stats.total_bezels_bytes == 300 + 500
    assert stats.total_bezels_files == 2
    assert stats.total_bytes == 920


def test_overlay_apply_worker_all_playlists_and_cancel(tmp_path: Path) -> None:
    _ensure_qapp()
    cache_dir = tmp_path / "cache"
    bp_dir = cache_dir / "bezelproject"
    bp_dir.mkdir(parents=True)
    (bp_dir / "bezelproject-PSX.json").write_text(
        json.dumps(
            {
                "repo_name": "bezelproject-PSX",
                "branch": "master",
                "entries": {
                    "Alundra_(USA)": "retroarch/overlay/GameBezels/PSX/Alundra_(USA).png",
                    "Sony-PlayStation": "retroarch/overlay/Sony-PlayStation.png",
                },
                "system_entries": {"Sony-PlayStation": "retroarch/overlay/Sony-PlayStation.png"},
                "names": ["Alundra_(USA)", "Sony-PlayStation"],
            }
        ),
        encoding="utf-8",
    )
    (bp_dir / "bezelproject-MAME.json").write_text(
        json.dumps(
            {
                "repo_name": "bezelproject-MAME",
                "branch": "master",
                "entries": {
                    "avsp": "retroarch/overlay/ArcadeBezels/avsp.png",
                    "MAME-Horizontal": "retroarch/overlay/MAME-Horizontal.png",
                    "MAME-Vertical": "retroarch/overlay/MAME-Vertical.png",
                },
                "system_entries": {
                    "MAME-Vertical": "retroarch/overlay/MAME-Vertical.png",
                    "MAME-Horizontal": "retroarch/overlay/MAME-Horizontal.png",
                },
                "names": ["avsp", "MAME-Horizontal", "MAME-Vertical"],
            }
        ),
        encoding="utf-8",
    )

    ra_dir = tmp_path / "ra"
    (ra_dir / "config" / "PCSX-ReARMed").mkdir(parents=True)
    (ra_dir / "config" / "FinalBurn Neo").mkdir(parents=True)

    pls = [
        PlaylistInfo(
            name="AutoBleem",
            file_path=ra_dir / "playlists" / "AutoBleem.lpl",
            games=[
                GameEntry("Alundra", "/Games/Alundra (USA).chd", "Alundra", "AutoBleem"),
                GameEntry("Obscure PSX", "/Games/Obscure PSX.chd", "Obscure PSX", "AutoBleem"),
            ],
        ),
        PlaylistInfo(
            name="FBNeo - Arcade Games",
            file_path=ra_dir / "playlists" / "FBNeo - Arcade Games.lpl",
            games=[
                GameEntry("Alien vs Predator", "/roms/fbneo/avsp.zip", "Alien vs Predator", "FBNeo - Arcade Games"),
                GameEntry("Obscure Arcade", "/roms/fbneo/obscarc.zip", "Obscure Arcade", "FBNeo - Arcade Games"),
            ],
        ),
    ]

    png_bytes = _make_img_bytes("PNG")
    client = BezelProjectClient(cache_dir=cache_dir)
    dl_calls: list[tuple[str, str]] = []

    def fake_dl(stem: str) -> bytes:
        dl_calls.append((client.repo_name, stem))
        return png_bytes

    client.download_bezel_png = MagicMock(side_effect=fake_dl)

    worker = _OverlayApplyWorker(
        mode="bezel_project_all",
        retroarch_dir=ra_dir,
        core_dir="PCSX-ReARMed",
        bezel_client=client,
        fuzzy_threshold=0.85,
        all_playlists=pls,
        bezel_style="theme",
        auto_system_fallback=True,
    )
    results: list[tuple] = []
    worker.finished_apply.connect(lambda *a: results.append(a))
    worker.run()

    assert len(results) == 1
    applied, skipped, errors, cancelled, _ = results[0]
    assert applied == 4
    assert skipped == 0
    assert errors == []
    assert cancelled is False
    assert worker.fallback_applied == 2
    assert ("bezelproject-MAME", "MAME-Horizontal") in dl_calls
    assert parse_input_overlay(ra_dir / "config" / "PCSX-ReARMed" / "Obscure PSX.cfg") == ":/overlay/GameBezels/PSX/Sony-PlayStation.cfg"
    assert parse_input_overlay(ra_dir / "config" / "FinalBurn Neo" / "obscarc.cfg") == ":/overlay/GameBezels/MAME/MAME-Horizontal.cfg"

    # Now verify cancellation stops early in bezel_project_all mode
    ra_dir2 = tmp_path / "ra2"
    (ra_dir2 / "config" / "PCSX-ReARMed").mkdir(parents=True)
    pls2 = [
        PlaylistInfo(
            name="AutoBleem",
            file_path=ra_dir2 / "playlists" / "AutoBleem.lpl",
            games=[
                GameEntry("Alundra", "/Games/Alundra (USA).chd", "Alundra", "AutoBleem"),
                GameEntry("Obscure PSX", "/Games/Obscure PSX.chd", "Obscure PSX", "AutoBleem"),
            ],
        )
    ]
    worker2 = _OverlayApplyWorker(
        mode="bezel_project_all",
        retroarch_dir=ra_dir2,
        core_dir="PCSX-ReARMed",
        bezel_client=client,
        fuzzy_threshold=0.85,
        all_playlists=pls2,
        bezel_style="theme",
        auto_system_fallback=True,
    )

    def cancel_on_first(_cur, _tot, _txt):
        if _cur >= 1:
            worker2.cancel()

    worker2.progress.connect(cancel_on_first)
    results2: list[tuple] = []
    worker2.finished_apply.connect(lambda *a: results2.append(a))
    worker2.run()
    assert results2[0][3] is True


def test_dropdown_style_disk_stats_dialog_and_overlay_counters_ui(tmp_path: Path) -> None:
    app = _ensure_qapp()
    apply_app_style(app)
    probe_cb = QComboBox()
    try:
        assert probe_cb.style().styleHint(QStyle.StyleHint.SH_ComboBox_Popup, None, probe_cb) == 0
    finally:
        probe_cb.close()

    ra_dir = tmp_path / "retroarch"
    pl_dir = ra_dir / "playlists"
    bezel_dir = ra_dir / "overlay" / "GameBezels" / "PSX"
    cfg_pcsx = ra_dir / "config" / "PCSX-ReARMed"
    pl_dir.mkdir(parents=True)
    bezel_dir.mkdir(parents=True)
    cfg_pcsx.mkdir(parents=True)

    (bezel_dir / "Game_One.png").write_bytes(_make_img_bytes("PNG"))
    (bezel_dir / "Game One.cfg").write_text("overlays = 1\n", encoding="utf-8")
    (cfg_pcsx / "Game One.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/PSX/Game One.cfg"\n', encoding="utf-8"
    )
    (pl_dir / "AutoBleem.lpl").write_text(
        json.dumps(
            {
                "version": "1.0",
                "items": [
                    {"path": "/Games/Game One.chd", "label": "Game One"},
                    {"path": "/Games/Game Two.chd", "label": "Game Two"},
                ],
            }
        ),
        encoding="utf-8",
    )

    cfg = AppConfig(
        retroarch_dir=str(ra_dir),
        repo_overrides={"AutoBleem": "Sony_-_PlayStation"},
        device_profiles=[
            {
                "name": "PS Classic",
                "retroarch_dir": str(ra_dir),
                "platform": "psc",
                "roms_prefix": "/media/roms",
                "cores_prefix": "/media/retroarch/cores",
                "core_ext": ".so",
                "legacy_arcade_config_names": True,
            }
        ],
        active_profile="PS Classic",
    )
    win = MainWindow(config=cfg)
    try:
        panel = win.overlay_panel
        _pump_until(lambda: panel.get_overview_stats() is not None)
        ab_idx = panel.playlist_combo.findData("AutoBleem")
        assert ab_idx >= 0
        assert "не хватает: 1 / 2" in panel.playlist_combo.itemText(ab_idx)
        assert "Все PS1 плейлисты — не хватает: 1 / 2" in panel.playlist_combo.itemText(0)
        assert "Место" in panel.disk_stats_label.text()
        assert win.btn_cancel.text() == "Отменить скачивание"
        assert panel.btn_cancel.text() == "Отменить скачивание"

        # Verify OverlayPanel.btn_cancel enables immediately when _start_apply_worker starts
        panel._start_apply_worker(mode="noop", total=1, status_text="Тест")
        assert panel.btn_cancel.isEnabled() is True
        _pump_until(lambda: panel._apply_worker is None)
        assert panel.btn_cancel.isEnabled() is False

        dlg = DiskStatsDialog(
            playlists=win.playlists,
            thumb_stats={"AutoBleem": PlaylistThumbDiskStats("AutoBleem", snaps_bytes=2048, snaps_files=1)},
            overlay_stats=panel.get_overview_stats(),
            initial_tab=1,
        )
        try:
            assert dlg.tabs.currentIndex() == 1
            assert dlg.thumbs_table.rowCount() == 2
            assert dlg.thumbs_table.item(1, 0).text() == "ИТОГО (все плейлисты)"
            assert dlg.overlays_table.rowCount() == 2
            assert "ИТОГО" in dlg.overlays_table.item(1, 0).text()
        finally:
            dlg.close()
    finally:
        win.close()


def test_overlay_panel_all_ps1_only_for_psc_profile(tmp_path: Path) -> None:
    _ensure_qapp()
    ra_dir = tmp_path / "ra"
    pl_dir = ra_dir / "playlists"
    pl_dir.mkdir(parents=True)
    (pl_dir / "Sony - PlayStation.lpl").write_text(
        json.dumps(
            {
                "version": "1.5",
                "items": [{"path": "/roms/ps1/Crash.chd", "label": "Crash Bandicoot (USA)"}],
            }
        ),
        encoding="utf-8",
    )

    from retroarch_companion.ui.overlay_panel import ALL_PS1_KEY

    # Non-PSC profile (Nintendo Switch): ALL_PS1_KEY must NOT appear
    cfg = AppConfig(
        retroarch_dir=str(ra_dir),
        device_profiles=[
            {
                "name": "Nintendo Switch",
                "retroarch_dir": str(ra_dir),
                "platform": "switch",
            },
            {
                "name": "PS Classic",
                "retroarch_dir": str(ra_dir),
                "platform": "psc",
            },
        ],
        active_profile="Nintendo Switch",
    )
    win = MainWindow(config=cfg)
    try:
        panel = win.overlay_panel
        assert panel.playlist_combo.findData(ALL_PS1_KEY) == -1
        assert panel.playlist_combo.findData("Sony - PlayStation") >= 0

        # Switching to PS Classic profile shows ALL_PS1_KEY
        psc_idx = win.profile_combo.findText("PS Classic")
        assert psc_idx >= 0
        win.profile_combo.setCurrentIndex(psc_idx)
        assert panel.playlist_combo.findData(ALL_PS1_KEY) == 0

        # Switching to (Manual) hides ALL_PS1_KEY again
        win.profile_combo.setCurrentIndex(0)
        assert panel.playlist_combo.findData(ALL_PS1_KEY) == -1
    finally:
        win.close()


def test_overlay_panel_broken_cfg_filter_and_drag_drop(tmp_path: Path) -> None:
    _ensure_qapp()
    ra_dir = tmp_path / "ra"
    pl_dir = ra_dir / "playlists"
    bezel_dir = ra_dir / "overlay" / "GameBezels" / "PSX"
    cfg_dir = ra_dir / "config" / "PCSX-ReARMed"
    pl_dir.mkdir(parents=True)
    bezel_dir.mkdir(parents=True)
    cfg_dir.mkdir(parents=True)

    # Valid config + PNG
    (bezel_dir / "Valid_Game.png").write_bytes(_make_img_bytes("PNG"))
    (bezel_dir / "Valid Game.cfg").write_text("overlay0_overlay = Valid_Game.png\n", encoding="utf-8")
    (cfg_dir / "Valid Game.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/PSX/Valid Game.cfg"\n', encoding="utf-8"
    )
    # Broken config: overlay .cfg points to missing PNG
    (bezel_dir / "Broken Game.cfg").write_text("overlay0_overlay = Missing_PNG.png\n", encoding="utf-8")
    (cfg_dir / "Broken Game.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/PSX/Broken Game.cfg"\n', encoding="utf-8"
    )

    (pl_dir / "AutoBleem.lpl").write_text(
        json.dumps(
            {
                "version": "1.4",
                "items": [
                    {"path": "/Games/Valid Game.chd", "label": "Valid Game"},
                    {"path": "/Games/Broken Game.chd", "label": "Broken Game"},
                    {"path": "/Games/NoCfg Game.chd", "label": "NoCfg Game"},
                ],
            }
        ),
        encoding="utf-8",
    )

    cfg = AppConfig(
        retroarch_dir=str(ra_dir),
        repo_overrides={"AutoBleem": "Sony_-_PlayStation"},
        device_profiles=[
            {
                "name": "PS Classic",
                "retroarch_dir": str(ra_dir),
                "platform": "psc",
                "roms_prefix": "/media/roms",
                "cores_prefix": "/media/retroarch/cores",
                "core_ext": ".so",
                "legacy_arcade_config_names": True,
            }
        ],
        active_profile="PS Classic",
    )
    win = MainWindow(config=cfg)
    try:
        win.mode_tabs.setCurrentIndex(1)
        panel = win.overlay_panel
        _pump_until(lambda: panel.table.rowCount() == 3)

        broken_idx = panel.filter_combo.findData("broken_cfg")
        assert broken_idx >= 0
        panel.filter_combo.setCurrentIndex(broken_idx)
        assert panel.table.rowCount() == 1
        assert panel.table.item(0, 1).text() == "Broken Game"

        # Drop a local JPG onto preview label -> creates valid PNG overlay & fixes item
        drop_img = tmp_path / "drop_bezel.jpg"
        drop_img.write_bytes(_make_img_bytes("JPG"))
        panel.filter_combo.setCurrentIndex(0)
        panel.table.selectRow(2)  # NoCfg Game
        _pump_until(lambda: panel._selected_item() is not None and panel._selected_item().rom_stem == "NoCfg Game")
        panel._on_overlay_image_dropped(drop_img)
        _pump_until(lambda: panel._items[2].has_config is True and panel._items[2].overlay_valid is True)
        assert (cfg_dir / "NoCfg Game.cfg").is_file()
        assert (bezel_dir / "NoCfg_Game.png").is_file()
    finally:
        win.close()


def test_legacy_arcade_config_names_and_checkbox(tmp_path: Path, monkeypatch) -> None:
    _ensure_qapp()
    import retroarch_companion.config as cfg_mod

    monkeypatch.setattr(cfg_mod, "DEFAULT_CONFIG_PATH", tmp_path / "config.json")

    assert is_arcade_playlist("FBNeo - Arcade Games", "FinalBurn Neo") is True
    assert is_arcade_playlist("Sega - Naomi", "Flycast") is True
    assert is_arcade_playlist("Sega - Dreamcast", "Flycast") is False
    assert is_arcade_playlist("AutoBleem", "PCSX-ReARMed") is False

    # Sanitized playlist label with illegal characters vs zip stem
    assert (
        get_overlay_config_stem(
            "Cadillacs & Dinosaurs (930201 World)",
            "/media/roms/arcade/cps1/dino.zip",
            "FBNeo - Arcade Games",
            legacy_arcade_names=True,
            core_dir="FinalBurn Neo",
        )
        == "Cadillacs _ Dinosaurs (930201 World)"
    )
    assert (
        get_overlay_config_stem(
            "Cadillacs & Dinosaurs (930201 World)",
            "/media/roms/arcade/cps1/dino.zip",
            "FBNeo - Arcade Games",
            legacy_arcade_names=False,
            core_dir="FinalBurn Neo",
        )
        == "dino"
    )
    assert (
        get_overlay_config_stem(
            "Driver - You're the wheelman",
            "/media/Games/Driver (USA)/Driver (USA).chd",
            "AutoBleem",
            legacy_arcade_names=True,
            core_dir="PCSX-ReARMed",
        )
        == "Driver (USA)"
    )

    ra_dir = tmp_path / "retroarch"
    cfg_dir = ra_dir / "config" / "FinalBurn Neo"
    gb_dir = ra_dir / "overlay" / "GameBezels" / "MAME"
    pl_dir = ra_dir / "playlists"
    cfg_dir.mkdir(parents=True)
    gb_dir.mkdir(parents=True)
    pl_dir.mkdir(parents=True)
    (ra_dir / "retroarch.cfg").write_text("", encoding="utf-8")

    (gb_dir / "dino.png").write_bytes(_make_img_bytes("PNG"))
    (gb_dir / "dino.cfg").write_text('overlay0_overlay = "dino.png"\n', encoding="utf-8")
    (gb_dir / "avsp.png").write_bytes(_make_img_bytes("PNG"))
    (gb_dir / "avsp.cfg").write_text('overlay0_overlay = "avsp.png"\n', encoding="utf-8")

    # Existing legacy-named cfg for Cadillacs & Dinosaurs, and existing zip-named cfg for Alien vs Predator
    (cfg_dir / "Cadillacs _ Dinosaurs (930201 World).cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/MAME/dino.cfg"\n', encoding="utf-8"
    )
    (cfg_dir / "avsp.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/MAME/avsp.cfg"\n', encoding="utf-8"
    )

    lpl = pl_dir / "FBNeo - Arcade Games.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_name": "FinalBurn Neo",
                "items": [
                    {
                        "path": "/media/roms/arcade/cps1/dino.zip",
                        "label": "Cadillacs & Dinosaurs (930201 World)",
                        "core_path": "DETECT",
                        "core_name": "DETECT",
                    },
                    {
                        "path": "/media/roms/arcade/cps2/avsp.zip",
                        "label": "Alien vs Predator (940520 Euro)",
                        "core_path": "DETECT",
                        "core_name": "DETECT",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    pl_info = PlaylistInfo(
        name="FBNeo - Arcade Games",
        file_path=lpl,
        games=[
            GameEntry("Cadillacs & Dinosaurs (930201 World)", "/media/roms/arcade/cps1/dino.zip", "Cadillacs _ Dinosaurs (930201 World)", "FBNeo - Arcade Games"),
            GameEntry("Alien vs Predator (940520 Euro)", "/media/roms/arcade/cps2/avsp.zip", "Alien vs Predator (940520 Euro)", "FBNeo - Arcade Games"),
        ],
    )
    mgr = OverlayManager(ra_dir, core_dir="FinalBurn Neo", bezels_subdir="MAME")
    items_legacy = mgr.inspect_playlists([pl_info], legacy_arcade_names=True)
    assert items_legacy[0].rom_stem == "Cadillacs _ Dinosaurs (930201 World)"
    assert items_legacy[0].has_config is True and items_legacy[0].overlay_valid is True
    assert items_legacy[1].rom_stem == "Alien vs Predator (940520 Euro)"
    assert items_legacy[1].has_config is False
    assert items_legacy[1].suggestion is not None and items_legacy[1].suggestion.name == "avsp"

    stats = compute_overlay_overview_stats(ra_dir, [pl_info], legacy_arcade_names=True)
    assert stats.per_playlist["FBNeo - Arcade Games"].missing_configs == 1

    # UI checkbox persists flag & rescans table
    cfg = AppConfig(retroarch_dir=str(ra_dir), legacy_arcade_config_names=False)
    win = MainWindow(config=cfg)
    try:
        win.mode_tabs.setCurrentIndex(1)
        panel = win.overlay_panel
        _pump_until(lambda: panel.table.rowCount() == 2)
        assert panel.chk_legacy_arcade_cfg.isChecked() is False
        assert panel.table.item(0, 2).text() == "dino"

        panel.chk_legacy_arcade_cfg.setChecked(True)
        _pump_until(lambda: panel.table.item(0, 2).text() == "Cadillacs _ Dinosaurs (930201 World)")
        assert cfg.legacy_arcade_config_names is True
        reloaded = AppConfig.load(tmp_path / "config.json")
        assert reloaded.legacy_arcade_config_names is True
    finally:
        win.close()


def test_per_game_core_dir_resolution_inspection_apply_and_cleanup(tmp_path: Path) -> None:
    from retroarch_companion.cleanup_manager import find_orphan_overlay_configs

    ra = tmp_path / "ra"
    pl_dir = ra / "playlists"
    info_dir = ra / "info"
    bezel_dir = ra / "overlay" / "GameBezels" / "MAME"
    fbneo_cfg_dir = ra / "config" / "FinalBurn Neo"
    mame03_cfg_dir = ra / "config" / "MAME 2003-Xtreme"
    pl_dir.mkdir(parents=True)
    info_dir.mkdir(parents=True)
    bezel_dir.mkdir(parents=True)
    fbneo_cfg_dir.mkdir(parents=True)
    mame03_cfg_dir.mkdir(parents=True)

    (info_dir / "fbneo_libretro.info").write_text(
        'corename = "FinalBurn Neo"\n', encoding="utf-8"
    )
    (info_dir / "fbalpha2012_cps2_libretro.info").write_text(
        'corename = "FB Alpha 2012 CPS-2"\n', encoding="utf-8"
    )
    (info_dir / "km_mame2003_xtreme_libretro.info").write_text(
        'corename = "MAME 2003 Xtreme (0.78)"\n', encoding="utf-8"
    )
    (info_dir / "km_mame2014_libretro.info").write_text(
        'corename = "MAME 2014 (0.160)"\n', encoding="utf-8"
    )

    png_bytes = _make_img_bytes("PNG")
    for stem in ("avsp", "dino", "sf2", "1941", "punisher"):
        (bezel_dir / f"{stem}.png").write_bytes(png_bytes)
        (bezel_dir / f"{stem}.cfg").write_text(
            f"overlays = 1\noverlay0_overlay = {stem}.png\n", encoding="utf-8"
        )

    # Misplaced avsp.cfg sits in FinalBurn Neo, whereas game uses FB Alpha 2012 CPS-2.
    (fbneo_cfg_dir / "avsp.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/MAME/avsp.cfg"\n', encoding="utf-8"
    )
    # Valid config in FinalBurn Neo for a DETECT game.
    (fbneo_cfg_dir / "sf2.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/MAME/sf2.cfg"\n', encoding="utf-8"
    )
    # Valid config in MAME 2003-Xtreme for a km_mame2003_xtreme game.
    (mame03_cfg_dir / "dino.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/MAME/dino.cfg"\n', encoding="utf-8"
    )
    # Actual orphan in MAME 2003-Xtreme.
    (mame03_cfg_dir / "orphan.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/MAME/sf2.cfg"\n', encoding="utf-8"
    )

    lpl = pl_dir / "FBNeo - Arcade Games.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_path": "/media/retroarch/cores/fbneo_libretro.so",
                "default_core_name": "Arcade (FinalBurn Neo)",
                "items": [
                    {
                        "path": "/media/roms/sf2.zip",
                        "label": "Street Fighter II",
                        "core_path": "DETECT",
                        "core_name": "DETECT",
                    },
                    {
                        "path": "/media/roms/avsp.zip",
                        "label": "Alien vs Predator",
                        "core_path": "/media/retroarch/cores/fbalpha2012_cps2_libretro.so",
                        "core_name": "Arcade (FB Alpha 2012 CPS-2)",
                    },
                    {
                        "path": "/media/roms/dino.zip",
                        "label": "Cadillacs and Dinosaurs",
                        "core_path": "/media/retroarch/cores/km_mame2003_xtreme_libretro.so",
                        "core_name": "Arcade (km_MAME 2003 Xtreme)",
                    },
                    {
                        "path": "/media/roms/1941.zip",
                        "label": "1941",
                        "core_path": "/media/retroarch/cores/km_mame2014_libretro.so",
                        "core_name": "Arcade (km_MAME 2014)",
                    },
                    {
                        "path": "/media/roms/punisher.zip",
                        "label": "The Punisher",
                        "core_path": "/media/retroarch/cores/km_mame2014_libretro.so",
                        "core_name": "Arcade (km_MAME 2014)",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    from retroarch_companion.playlist_parser import parse_playlist

    pl = PlaylistInfo(
        name="FBNeo - Arcade Games",
        file_path=lpl,
        games=parse_playlist(lpl),
    )

    # 1. Core directory resolution per game + AutoBleem exception
    assert detect_core_dir_for_game(ra, pl, pl.games[0], "FinalBurn Neo", playlist_default_core_dir="FinalBurn Neo") == "FinalBurn Neo"
    assert detect_core_dir_for_game(ra, pl, pl.games[1], "FinalBurn Neo", playlist_default_core_dir="FinalBurn Neo") == "FB Alpha 2012 CPS-2"
    assert detect_core_dir_for_game(ra, pl, pl.games[2], "FinalBurn Neo", playlist_default_core_dir="FinalBurn Neo") == "MAME 2003-Xtreme"
    assert detect_core_dir_for_game(ra, pl, pl.games[3], "FinalBurn Neo", playlist_default_core_dir="FinalBurn Neo") == "MAME 2014"

    ab_pl = PlaylistInfo(name="AutoBleem", file_path=pl_dir / "AutoBleem.lpl", games=[])
    ab_game = GameEntry(
        "Ridge Racer",
        "/media/Games/RR/RR.chd",
        "Ridge Racer",
        "AutoBleem",
        core_path="/media/retroarch/cores/km_pcsx_rearmed_neon_libretro.so",
        core_name="PCSX ReARMed [NEON Xtreme]",
    )
    assert detect_core_dir_for_game(ra, ab_pl, ab_game, "PCSX-ReARMed") == "PCSX-ReARMed"

    # 2. Multi-core inspection and stats
    mgr = OverlayManager(ra, core_dir="FinalBurn Neo", bezels_subdir="MAME")
    items = mgr.inspect_playlists([pl])
    assert len(items) == 5

    assert items[0].core_dir == "FinalBurn Neo" and items[0].has_config is True
    assert items[1].core_dir == "FB Alpha 2012 CPS-2"
    assert items[1].has_config is False
    assert items[1].config_path == ra / "config" / "FB Alpha 2012 CPS-2" / "avsp.cfg"
    assert items[1].suggestion is not None and items[1].suggestion.name == "avsp"
    assert items[1].suggestion.source_kind == "config"

    assert items[2].core_dir == "MAME 2003-Xtreme"
    assert items[2].has_config is True and items[2].config_path == mame03_cfg_dir / "dino.cfg"

    assert items[3].core_dir == "MAME 2014" and items[3].has_config is False

    stats = compute_overlay_overview_stats(ra, [pl])
    assert stats.per_playlist["FBNeo - Arcade Games"].missing_configs == 3

    # 3. Local apply moves unused FinalBurn Neo/avsp.cfg -> FB Alpha 2012 CPS-2/avsp.cfg
    worker_local = _OverlayApplyWorker(
        mode="local",
        retroarch_dir=ra,
        core_dir="FinalBurn Neo",
        bezels_subdir="MAME",
        prefer_rename=True,
        used_cfg_keys={(it.core_dir, it.rom_stem) for it in items if it.has_config},
        local_jobs=[(items[1], items[1].suggestion)],
    )
    worker_local.run()
    assert not (fbneo_cfg_dir / "avsp.cfg").exists()
    assert (ra / "config" / "FB Alpha 2012 CPS-2" / "avsp.cfg").is_file()
    mgr.refresh_single_item(items[1], removed_cfg_stem="avsp")
    assert items[1].has_config is True and items[1].overlay_valid is True

    # 4. Bezel Project single & bulk-all write into per-game core folder
    fake_client = MagicMock(spec=BezelProjectClient)
    fake_client.repo_name = "bezelproject-MAME"
    fake_client.list_available_repos.return_value = ["bezelproject-MAME"]
    fake_client.has_cached_names.return_value = True
    fake_client.has_cached_system_bezels.return_value = True
    fake_client.get_bezel_names.return_value = ["1941", "punisher", "avsp"]
    fake_client.get_system_bezels.return_value = []
    fake_client.match_bezel.side_effect = lambda label, rom_path, **kw: [
        (Path(rom_path).stem, 1.0)
    ]
    fake_client.download_bezel_png.return_value = png_bytes

    worker_bp = _OverlayApplyWorker(
        mode="bezel_project",
        retroarch_dir=ra,
        core_dir="FinalBurn Neo",
        bezels_subdir="MAME",
        bezel_items=[items[3]],
        bezel_client=fake_client,
        bezel_repo="bezelproject-MAME",
    )
    worker_bp.run()
    assert (ra / "config" / "MAME 2014" / "1941.cfg").is_file()
    assert not (fbneo_cfg_dir / "1941.cfg").exists()

    worker_all = _OverlayApplyWorker(
        mode="bezel_project_all",
        retroarch_dir=ra,
        core_dir="FinalBurn Neo",
        bezels_subdir="MAME",
        all_playlists=[pl],
        bezel_client=fake_client,
    )
    worker_all.run()
    assert (ra / "config" / "MAME 2014" / "punisher.cfg").is_file()
    assert not (fbneo_cfg_dir / "punisher.cfg").exists()

    # 5. OverlayDialog honors item.core_dir
    dlg = OverlayDialog(
        item=items[1],
        manager=mgr,
        bezel_client=fake_client,
        bezel_repo="bezelproject-MAME",
    )
    try:
        assert dlg.target_core_dir == "FB Alpha 2012 CPS-2"
    finally:
        dlg.close()

    # 6. Cleanup manager protects per-game core configs and flags real orphan
    orphans = find_orphan_overlay_configs(ra, [pl])
    orphan_rel_paths = [o.rel_path for o in orphans]
    assert orphan_rel_paths == ["config/MAME 2003-Xtreme/orphan.cfg"]


def test_vertical_game_detection_from_screenshots_and_fallback_overlays(tmp_path: Path) -> None:
    from retroarch_companion.overlay_manager import (
        detect_game_orientation,
        find_game_screenshot,
        is_vertical_game,
        read_png_dimensions,
    )
    from retroarch_companion.playlist_parser import parse_playlist

    def make_png(w: int, h: int) -> bytes:
        _ensure_qapp()
        img = QImage(w, h, QImage.Format.Format_RGB32)
        img.fill(0xFF336699)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        assert img.save(buf, "PNG")
        buf.close()
        return bytes(ba)

    ra = tmp_path / "ra"
    pl_dir = ra / "playlists"
    snaps_dir = ra / "thumbnails" / "FBNeo - Arcade Games" / "Named_Snaps"
    titles_dir = ra / "thumbnails" / "FBNeo - Arcade Games" / "Named_Titles"
    boxarts_dir = ra / "thumbnails" / "FBNeo - Arcade Games" / "Named_Boxarts"
    (ra / "config" / "FinalBurn Neo").mkdir(parents=True)
    pl_dir.mkdir(parents=True)
    snaps_dir.mkdir(parents=True)
    titles_dir.mkdir(parents=True)
    boxarts_dir.mkdir(parents=True)

    # Vertical game detected from Named_Snaps
    (snaps_dir / "DoDonPachi.png").write_bytes(make_png(24, 32))
    # Horizontal game detected from Named_Snaps (even if boxart is vertical!)
    (snaps_dir / "Metal Slug.png").write_bytes(make_png(32, 24))
    (boxarts_dir / "Metal Slug.png").write_bytes(make_png(20, 30))
    # Fallback to Named_Titles when Named_Snaps is absent
    (titles_dir / "Dimahoo.png").write_bytes(make_png(22, 38))
    # Vertical Named_Boxarts alone must NOT classify game as vertical
    (boxarts_dir / "UnknownGame.png").write_bytes(make_png(20, 30))

    assert read_png_dimensions(snaps_dir / "DoDonPachi.png") == (24, 32)
    assert detect_game_orientation(ra, "FBNeo - Arcade Games", "DoDonPachi") == "vertical"
    assert is_vertical_game(ra, "FBNeo - Arcade Games", "DoDonPachi") is True
    assert detect_game_orientation(ra, "FBNeo - Arcade Games", "Metal Slug") == "horizontal"
    assert is_vertical_game(ra, "FBNeo - Arcade Games", "Metal Slug") is False
    assert find_game_screenshot(ra, "FBNeo - Arcade Games", "Dimahoo") == titles_dir / "Dimahoo.png"
    assert is_vertical_game(ra, "FBNeo - Arcade Games", "Dimahoo") is True
    assert detect_game_orientation(ra, "FBNeo - Arcade Games", "UnknownGame") == "unknown"
    assert is_vertical_game(ra, "FBNeo - Arcade Games", "UnknownGame") is False

    lpl = pl_dir / "FBNeo - Arcade Games.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_name": "FinalBurn Neo",
                "items": [
                    {"path": "/roms/ddonpach.zip", "label": "DoDonPachi", "core_path": "DETECT", "core_name": "DETECT"},
                    {"path": "/roms/mslug.zip", "label": "Metal Slug", "core_path": "DETECT", "core_name": "DETECT"},
                ],
            }
        ),
        encoding="utf-8",
    )
    pl = PlaylistInfo("FBNeo - Arcade Games", lpl, parse_playlist(lpl))
    mgr = OverlayManager(ra, core_dir="FinalBurn Neo", bezels_subdir="MAME")
    items = mgr.inspect_playlists([pl])

    fake_client = MagicMock(spec=BezelProjectClient)
    fake_client.repo_name = "bezelproject-MAME"
    fake_client.get_cached_system_bezels.return_value = ["MAME-Horizontal", "MAME-Vertical"]
    fake_client.get_system_bezels.return_value = ["MAME-Horizontal", "MAME-Vertical"]
    fake_client.get_bezel_names.return_value = []
    fake_client.match_bezel.return_value = []
    fake_client.download_bezel_png.return_value = make_png(64, 36)

    dlg = BulkBezelDownloadDialog(
        repo_name="bezelproject-MAME",
        missing_count=2,
        retroarch_dir=ra,
        bezels_subdir="MAME",
        bezel_client=fake_client,
        auto_fetch_remote=False,
    )
    try:
        assert dlg.chk_auto_vertical.isChecked() is True
        dlg.chk_use_fallback.setChecked(True)
        sel = dlg.get_fallback_selection()
        assert sel["bezel_stem"] == "MAME-Horizontal"
        assert sel["auto_vertical"] is True
        assert sel["vertical_bezel_stem"] == "MAME-Vertical"
    finally:
        dlg.close()

    worker = _OverlayApplyWorker(
        mode="bezel_project",
        retroarch_dir=ra,
        core_dir="FinalBurn Neo",
        bezels_subdir="MAME",
        bezel_items=items,
        bezel_client=fake_client,
        bezel_repo="bezelproject-MAME",
        fallback_source="remote",
        fallback_bezel_stem="MAME-Horizontal",
        fallback_bezel_repo="bezelproject-MAME",
        auto_vertical_fallback=True,
        vertical_fallback_source="remote",
        vertical_fallback_bezel_stem="MAME-Vertical",
        vertical_fallback_bezel_repo="bezelproject-MAME",
    )
    worker.run()
    assert "MAME-Vertical.cfg" in (ra / "config" / "FinalBurn Neo" / "ddonpach.cfg").read_text(encoding="utf-8")
    assert "MAME-Horizontal.cfg" in (ra / "config" / "FinalBurn Neo" / "mslug.cfg").read_text(encoding="utf-8")

    # Bulk all playlists with auto_system_fallback also routes vertical games to MAME-Vertical
    (ra / "config" / "FinalBurn Neo" / "ddonpach.cfg").unlink()
    (ra / "config" / "FinalBurn Neo" / "mslug.cfg").unlink()
    worker_all = _OverlayApplyWorker(
        mode="bezel_project_all",
        retroarch_dir=ra,
        core_dir="FinalBurn Neo",
        bezels_subdir="MAME",
        all_playlists=[pl],
        bezel_client=fake_client,
        auto_system_fallback=True,
    )
    worker_all.run()
    assert "MAME-Vertical.cfg" in (ra / "config" / "FinalBurn Neo" / "ddonpach.cfg").read_text(encoding="utf-8")
    assert "MAME-Horizontal.cfg" in (ra / "config" / "FinalBurn Neo" / "mslug.cfg").read_text(encoding="utf-8")


def test_composite_screenshot_into_overlay_and_checkbox_persistence(
    tmp_path: Path, monkeypatch
) -> None:
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QColor, QPainter

    from retroarch_companion.ui.overlay_panel import composite_screenshot_into_overlay

    _ensure_qapp()

    # Build bezel 64x36 with opaque blue border and transparent cutout (16..48, 6..30)
    bezel = QImage(64, 36, QImage.Format.Format_ARGB32_Premultiplied)
    bezel.fill(QColor(17, 34, 170, 255))
    p = QPainter(bezel)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
    p.fillRect(16, 6, 32, 24, Qt.GlobalColor.transparent)
    p.end()

    shot = QImage(20, 30, QImage.Format.Format_ARGB32_Premultiplied)
    shot.fill(QColor(221, 34, 51, 255))

    composited = composite_screenshot_into_overlay(bezel, shot)
    assert QColor(composited.pixel(32, 18)).red() > 200
    assert QColor(composited.pixel(2, 2)).blue() > 150
    assert QColor(composited.pixel(18, 18)) == QColor(0, 0, 0, 255)

    # Config persistence & OverlayPanel checkbox behavior
    orig_save = AppConfig.save
    monkeypatch.setattr(
        AppConfig,
        "save",
        lambda self, path=tmp_path / "config.json": orig_save(self, path),
    )

    ra = tmp_path / "ra"
    pl_dir = ra / "playlists"
    cfg_dir = ra / "config" / "FinalBurn Neo"
    gb_dir = ra / "overlay" / "GameBezels" / "MAME"
    snaps_dir = ra / "thumbnails" / "FBNeo - Arcade Games" / "Named_Snaps"
    for d in (pl_dir, cfg_dir, gb_dir, snaps_dir):
        d.mkdir(parents=True)

    bezel.save(str(gb_dir / "MAME-Horizontal.png"), "PNG")
    (gb_dir / "MAME-Horizontal.cfg").write_text(
        "overlays = 1\noverlay0_overlay = MAME-Horizontal.png\n", encoding="utf-8"
    )
    (cfg_dir / "ddonpach.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/MAME/MAME-Horizontal.cfg"\n', encoding="utf-8"
    )
    shot.save(str(snaps_dir / "DoDonPachi.png"), "PNG")

    lpl = pl_dir / "FBNeo - Arcade Games.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_name": "FinalBurn Neo",
                "items": [
                    {"path": "/roms/ddonpach.zip", "label": "DoDonPachi", "core_path": "DETECT", "core_name": "DETECT"}
                ],
            }
        ),
        encoding="utf-8",
    )

    cfg = AppConfig(retroarch_dir=str(ra), show_screenshot_in_overlay=True)
    win = MainWindow(config=cfg)
    try:
        win.mode_tabs.setCurrentIndex(1)
        panel = win.overlay_panel
        _pump_until(lambda: panel.table.rowCount() == 1)
        _pump_until(
            lambda: panel.preview_img_lbl.pixmap() is not None
            and not panel.preview_img_lbl.pixmap().isNull()
        )
        assert panel.chk_show_screenshot.isChecked() is True
        img_with_shot = panel.preview_img_lbl.pixmap().toImage()
        center_with = img_with_shot.pixelColor(
            img_with_shot.width() // 2, img_with_shot.height() // 2
        )
        assert center_with.red() > 180 and center_with.alpha() > 200

        # Disable checkbox -> saves config and renders plain bezel (transparent center)
        panel.chk_show_screenshot.setChecked(False)
        assert cfg.show_screenshot_in_overlay is False
        reloaded = AppConfig.load(tmp_path / "config.json")
        assert reloaded.show_screenshot_in_overlay is False
        _pump_until(
            lambda: f"path:{gb_dir / 'MAME-Horizontal.png'}" in panel._preview_cache
        )
        img_plain = panel.preview_img_lbl.pixmap().toImage()
        center_plain = img_plain.pixelColor(
            img_plain.width() // 2, img_plain.height() // 2
        )
        assert center_plain.alpha() < 50
    finally:
        win.close()


def test_overlay_orientation_audit_and_one_click_vertical_fix(
    tmp_path: Path, monkeypatch
) -> None:
    from PyQt6.QtWidgets import QMessageBox

    from retroarch_companion.overlay_manager import detect_overlay_orientation
    from retroarch_companion.playlist_parser import parse_playlist

    def make_png(w: int, h: int) -> bytes:
        _ensure_qapp()
        img = QImage(w, h, QImage.Format.Format_RGB32)
        img.fill(0xFF225588)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        assert img.save(buf, "PNG")
        buf.close()
        return bytes(ba)

    ra = tmp_path / "ra"
    pl_dir = ra / "playlists"
    cfg_dir = ra / "config" / "FinalBurn Neo"
    gb_dir = ra / "overlay" / "GameBezels" / "MAME"
    snaps_dir = ra / "thumbnails" / "FBNeo - Arcade Games" / "Named_Snaps"
    for d in (pl_dir, cfg_dir, gb_dir, snaps_dir):
        d.mkdir(parents=True)

    (gb_dir / "MAME-Horizontal.png").write_bytes(make_png(64, 36))
    (gb_dir / "MAME-Horizontal.cfg").write_text(
        "overlays = 1\noverlay0_overlay = MAME-Horizontal.png\n", encoding="utf-8"
    )
    (gb_dir / "MAME-Vertical.png").write_bytes(make_png(64, 36))
    (gb_dir / "MAME-Vertical.cfg").write_text(
        "overlays = 1\noverlay0_overlay = MAME-Vertical.png\n", encoding="utf-8"
    )

    assert detect_overlay_orientation(":/overlay/GameBezels/MAME/MAME-Horizontal.cfg") == "horizontal"
    assert detect_overlay_orientation(":/overlay/GameBezels/MAME/MAME-Vertical.cfg") == "vertical"

    # Both games currently point to MAME-Horizontal.cfg, while DoDonPachi is vertical!
    (cfg_dir / "ddonpach.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/MAME/MAME-Horizontal.cfg"\n', encoding="utf-8"
    )
    (cfg_dir / "mslug.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/MAME/MAME-Horizontal.cfg"\n', encoding="utf-8"
    )
    (snaps_dir / "DoDonPachi.png").write_bytes(make_png(24, 32))
    (snaps_dir / "Metal Slug.png").write_bytes(make_png(32, 24))

    lpl = pl_dir / "FBNeo - Arcade Games.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_name": "FinalBurn Neo",
                "items": [
                    {"path": "/roms/ddonpach.zip", "label": "DoDonPachi", "core_path": "DETECT", "core_name": "DETECT"},
                    {"path": "/roms/mslug.zip", "label": "Metal Slug", "core_path": "DETECT", "core_name": "DETECT"},
                ],
            }
        ),
        encoding="utf-8",
    )
    pl = PlaylistInfo("FBNeo - Arcade Games", lpl, parse_playlist(lpl))
    mgr = OverlayManager(ra, core_dir="FinalBurn Neo", bezels_subdir="MAME")
    items = mgr.inspect_playlists([pl])
    assert items[0].orientation == "vertical" and items[0].orientation_mismatch is True
    assert items[1].orientation == "horizontal" and items[1].orientation_mismatch is False

    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *a, **kw: QMessageBox.StandardButton.Yes),
    )

    cfg = AppConfig(retroarch_dir=str(ra))
    win = MainWindow(config=cfg)
    try:
        win.mode_tabs.setCurrentIndex(1)
        panel = win.overlay_panel
        _pump_until(lambda: panel.table.rowCount() == 2)
        assert panel.btn_fix_vertical.isEnabled() is True

        idx_mismatch = panel.filter_combo.findData("orientation_mismatch")
        panel.filter_combo.setCurrentIndex(idx_mismatch)
        assert panel.table.rowCount() == 1

        panel._fix_vertical_overlays()
        _pump_until(lambda: "MAME-Vertical.cfg" in (cfg_dir / "ddonpach.cfg").read_text(encoding="utf-8"))
        assert "MAME-Horizontal.cfg" in (cfg_dir / "mslug.cfg").read_text(encoding="utf-8")
        _pump_until(lambda: panel.table.rowCount() == 0)
        assert panel.btn_fix_vertical.isEnabled() is False
    finally:
        win.close()


def test_default_horizontal_arcade_overlays_and_platform_selection(
    tmp_path: Path, monkeypatch
) -> None:
    from PyQt6.QtWidgets import QMessageBox

    from retroarch_companion.overlay_manager import (
        apply_default_horizontal_arcade_overlays,
        find_arcade_core_dirs,
        find_horizontal_local_cfg,
        list_local_system_overlays,
        parse_input_overlay,
        select_system_bezel_for_orientation,
    )
    from retroarch_companion.playlist_parser import parse_playlist

    def make_png(w: int, h: int) -> bytes:
        _ensure_qapp()
        img = QImage(w, h, QImage.Format.Format_RGB32)
        img.fill(0xFF114477)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        assert img.save(buf, "PNG")
        buf.close()
        return bytes(ba)

    assert select_system_bezel_for_orientation(["MAME-Vertical", "MAME-Horizontal"], vertical=False) == "MAME-Horizontal"
    assert select_system_bezel_for_orientation(["MAME-Vertical", "Arcade"], vertical=False) == "Arcade"

    ra = tmp_path / "ra"
    gb_mame = ra / "overlay" / "GameBezels" / "MAME"
    gb_mame.mkdir(parents=True)
    for stem in ("MAME-Horizontal", "MAME-Vertical"):
        (gb_mame / f"{stem}.png").write_bytes(make_png(64, 36))
        (gb_mame / f"{stem}.cfg").write_text(
            f"overlays = 1\noverlay0_overlay = {stem}.png\n", encoding="utf-8"
        )
    # Non-system game bezel in same folder should NOT be treated as a system overlay when known_system_stems=None
    (gb_mame / "Metal_Slug.png").write_bytes(make_png(64, 36))
    (gb_mame / "Metal_Slug.cfg").write_text(
        "overlays = 1\noverlay0_overlay = Metal_Slug.png\n", encoding="utf-8"
    )

    found_sys = list_local_system_overlays(ra, "MAME", known_system_stems=None)
    assert [s for s, _ in found_sys] == ["MAME-Horizontal", "MAME-Vertical"]
    assert find_horizontal_local_cfg(ra, "MAME") == gb_mame / "MAME-Horizontal.cfg"

    # Config dirs: pure arcade cores + mixed Flycast core (Naomi + Dreamcast)
    for d in ("FinalBurn Neo", "MAME 2003-Xtreme", "Flycast", "PCSX-ReARMed"):
        (ra / "config" / d).mkdir(parents=True)
    (ra / "config" / "Flycast" / "Flycast.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/Dreamcast/DC.cfg"\n', encoding="utf-8"
    )
    (ra / "retroarch.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/MAME/MAME-Vertical.cfg"\n', encoding="utf-8"
    )

    snaps_dir = ra / "thumbnails" / "FBNeo - Arcade Games" / "Named_Snaps"
    snaps_dir.mkdir(parents=True)
    (snaps_dir / "DoDonPachi.png").write_bytes(make_png(24, 32))
    (snaps_dir / "Metal Slug.png").write_bytes(make_png(32, 24))

    # Metal Slug accidentally has MAME-Vertical.cfg; DoDonPachi legitimately has MAME-Vertical.cfg
    (ra / "config" / "FinalBurn Neo" / "mslug.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/MAME/MAME-Vertical.cfg"\n', encoding="utf-8"
    )
    (ra / "config" / "FinalBurn Neo" / "ddonpach.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/MAME/MAME-Vertical.cfg"\n', encoding="utf-8"
    )

    pl_dir = ra / "playlists"
    pl_dir.mkdir(parents=True)
    fb_lpl = pl_dir / "FBNeo - Arcade Games.lpl"
    fb_lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_name": "FinalBurn Neo",
                "items": [
                    {"path": "/roms/mslug.zip", "label": "Metal Slug", "core_path": "DETECT", "core_name": "DETECT"},
                    {"path": "/roms/ddonpach.zip", "label": "DoDonPachi", "core_path": "DETECT", "core_name": "DETECT"},
                ],
            }
        ),
        encoding="utf-8",
    )
    naomi_lpl = pl_dir / "naomi.lpl"
    naomi_lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_name": "Flycast",
                "items": [
                    {"path": "/roms/naomi/mvsc2.zip", "label": "Marvel vs. Capcom 2", "core_path": "DETECT", "core_name": "DETECT"},
                    {"path": "/roms/naomi/ikaruga.zip", "label": "Ikaruga", "core_path": "DETECT", "core_name": "DETECT"},
                ],
            }
        ),
        encoding="utf-8",
    )
    pls = [
        PlaylistInfo("FBNeo - Arcade Games", fb_lpl, parse_playlist(fb_lpl)),
        PlaylistInfo("naomi", naomi_lpl, parse_playlist(naomi_lpl)),
    ]

    arcade_cores = find_arcade_core_dirs(ra, pls)
    assert "FinalBurn Neo" in arcade_cores
    assert "MAME 2003-Xtreme" in arcade_cores
    assert "Flycast" not in arcade_cores
    assert "PCSX-ReARMed" not in arcade_cores

    res = apply_default_horizontal_arcade_overlays(ra, gb_mame / "MAME-Horizontal.cfg", pls)
    assert (ra / "config" / "FinalBurn Neo" / "FinalBurn Neo.cfg") in res["core_overrides"]
    assert (ra / "config" / "MAME 2003-Xtreme" / "MAME 2003-Xtreme.cfg") in res["core_overrides"]
    assert (ra / "config" / "Flycast" / "naomi.cfg") in res["dir_overrides"]
    # Flycast core override stays pointing to Dreamcast, NOT overwritten
    assert "DC.cfg" in parse_input_overlay(ra / "config" / "Flycast" / "Flycast.cfg")
    # Global retroarch.cfg switched off vertical
    assert "MAME-Horizontal.cfg" in parse_input_overlay(ra / "retroarch.cfg")
    assert res["retroarch_cfg"] == [ra / "retroarch.cfg"]
    # Horizontal Metal Slug fixed to MAME-Horizontal.cfg, vertical DoDonPachi preserved
    assert "MAME-Horizontal.cfg" in parse_input_overlay(ra / "config" / "FinalBurn Neo" / "mslug.cfg")
    assert "MAME-Vertical.cfg" in parse_input_overlay(ra / "config" / "FinalBurn Neo" / "ddonpach.cfg")
    # Core cfg enabled with opacity 1.0
    fb_core_txt = (ra / "config" / "FinalBurn Neo" / "FinalBurn Neo.cfg").read_text(encoding="utf-8")
    assert 'input_overlay_enable = "true"' in fb_core_txt
    assert 'input_overlay_opacity = "1.000000"' in fb_core_txt

    # UI: MainWindow button exists and triggers confirm_destructive before any action
    asked: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda _p, title, *_a, **_kw: asked.append(title) or QMessageBox.StandardButton.No),
    )
    cfg = AppConfig(retroarch_dir=str(ra))
    win = MainWindow(config=cfg)
    try:
        win.mode_tabs.setCurrentIndex(1)
        panel = win.overlay_panel
        _pump_until(lambda: panel.table.rowCount() >= 2)
        panel.btn_arcade_horizontal.click()
        assert len(asked) == 1
    finally:
        win.close()


def test_km_runtime_core_dirs_and_sync_overlays_across_cores(
    tmp_path: Path, monkeypatch
) -> None:
    from retroarch_companion.cleanup_manager import find_orphan_overlay_configs
    from retroarch_companion.overlay_manager import (
        collect_sync_target_core_dirs,
        detect_core_dir_for_game,
        resolve_core_dir_for_core_spec,
        sync_game_overlay_on_core_change,
        sync_playlist_overlays_across_cores,
    )
    from retroarch_companion.playlist_parser import parse_playlist

    ra = tmp_path / "ra"
    pl_dir = ra / "playlists"
    info_dir = ra / "info"
    cfg_root = ra / "config"
    gb_mame = ra / "overlay" / "GameBezels" / "MAME"
    pl_dir.mkdir(parents=True)
    info_dir.mkdir(parents=True)
    gb_mame.mkdir(parents=True)

    # Create BOTH stale .info-style dirs and canonical RetroArch runtime dirs
    for d in (
        "FB Neo Xtreme",
        "FinalBurn Neo",
        "FBA 2012 CPS2",
        "FB Alpha 2012 CPS-2",
        "FB Alpha 2012 CPS1",
        "FB Alpha 2012 CPS-1",
        "FB Alpha 2012 CPS3",
        "FB Alpha 2012 CPS-3",
        "MAME 2003 Xtreme",
        "MAME 2003-Xtreme",
        "MAME 2010",
    ):
        (cfg_root / d).mkdir(parents=True)

    (info_dir / "km_fbneo_xtreme_libretro.info").write_text('corename = "FB Neo Xtreme"\n', encoding="utf-8")
    (info_dir / "km_fbalpha2012_cps1_libretro.info").write_text('corename = "FB Alpha 2012 CPS1"\n', encoding="utf-8")
    (info_dir / "km_fbalpha2012_cps2_libretro.info").write_text('corename = "FBA 2012 CPS2"\n', encoding="utf-8")
    (info_dir / "km_fbalpha2012_cps3_libretro.info").write_text('corename = "FB Alpha 2012 CPS3"\n', encoding="utf-8")
    (info_dir / "km_mame2003_xtreme_libretro.info").write_text('corename = "MAME 2003 Xtreme"\n', encoding="utf-8")

    # 1. Verify km_* cores resolve directly to canonical RetroArch runtime directories
    assert resolve_core_dir_for_core_spec(ra, "/media/retroarch/cores/km_fbneo_xtreme_libretro.so") == "FinalBurn Neo"
    assert resolve_core_dir_for_core_spec(ra, "/media/retroarch/cores/km_fbalpha2012_cps1_libretro.so") == "FB Alpha 2012 CPS-1"
    assert resolve_core_dir_for_core_spec(ra, "/media/retroarch/cores/km_fbalpha2012_cps2_libretro.so") == "FB Alpha 2012 CPS-2"
    assert resolve_core_dir_for_core_spec(ra, "/media/retroarch/cores/km_fbalpha2012_cps3_libretro.so") == "FB Alpha 2012 CPS-3"
    assert resolve_core_dir_for_core_spec(ra, "/media/retroarch/cores/km_mame2003_xtreme_libretro.so") == "MAME 2003-Xtreme"

    (gb_mame / "MAME-Vertical.cfg").write_text("overlays = 1\n", encoding="utf-8")
    (gb_mame / "avsp.cfg").write_text("overlays = 1\n", encoding="utf-8")

    (cfg_root / "FinalBurn Neo" / "guwange.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/MAME/MAME-Vertical.cfg"\n', encoding="utf-8"
    )
    (cfg_root / "FB Alpha 2012 CPS-2" / "avsp.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/MAME/avsp.cfg"\n', encoding="utf-8"
    )
    (cfg_root / "MAME 2010" / "guwange.cfg").write_text(
        'video_shader_enable = "true"\n', encoding="utf-8"
    )
    (cfg_root / "MAME 2003-Xtreme" / "orphan.cfg").write_text(
        'input_overlay = ":/overlay/GameBezels/MAME/avsp.cfg"\n', encoding="utf-8"
    )

    # 2. Single-game core change copy preserves non-overlay settings and leaves source intact
    assert (
        sync_game_overlay_on_core_change(
            ra,
            "/media/roms/arcade/cave/guwange.zip",
            "Guwange",
            "FBNeo - Arcade Games",
            "FinalBurn Neo",
            "MAME 2010",
        )
        is True
    )
    m2010_guwange = (cfg_root / "MAME 2010" / "guwange.cfg").read_text(encoding="utf-8")
    assert 'video_shader_enable = "true"' in m2010_guwange
    assert "MAME-Vertical.cfg" in m2010_guwange
    assert (cfg_root / "FinalBurn Neo" / "guwange.cfg").is_file()

    # 3. Sync entire playlist overlays across all core folders
    lpl = pl_dir / "FBNeo - Arcade Games.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_path": "/media/retroarch/cores/km_fbneo_xtreme_libretro.so",
                "items": [
                    {
                        "path": "/media/roms/arcade/cave/guwange.zip",
                        "label": "Guwange",
                        "core_path": "/media/retroarch/cores/km_fbneo_xtreme_libretro.so",
                        "core_name": "ARC (km_FB NEO Xtreme)",
                    },
                    {
                        "path": "/media/roms/arcade/cps2/avsp.zip",
                        "label": "Alien vs. Predator",
                        "core_path": "/media/retroarch/cores/km_fbalpha2012_cps2_libretro.so",
                        "core_name": "ARC (km_FBA 2012 CPS2)",
                    },
                    {
                        "path": "/media/roms/arcade/btoads.zip",
                        "label": "Battle Toads",
                        "core_path": "/media/retroarch/cores/km_mame2003_xtreme_libretro.so",
                        "core_name": "Arcade (km_MAME 2003 Xtreme)",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    pl = PlaylistInfo("FBNeo - Arcade Games", lpl, parse_playlist(lpl))
    assert detect_core_dir_for_game(ra, pl, pl.games[0], "FinalBurn Neo") == "FinalBurn Neo"
    assert detect_core_dir_for_game(ra, pl, pl.games[1], "FinalBurn Neo") == "FB Alpha 2012 CPS-2"
    assert detect_core_dir_for_game(ra, pl, pl.games[2], "FinalBurn Neo") == "MAME 2003-Xtreme"

    targets = collect_sync_target_core_dirs(ra, pl)
    assert "FinalBurn Neo" in targets
    assert "FB Alpha 2012 CPS-2" in targets
    assert "MAME 2003-Xtreme" in targets
    assert "FB Neo Xtreme" not in targets

    res = sync_playlist_overlays_across_cores(ra, pl, targets)
    assert res["games"] == 2
    assert res["copied"] > 0
    assert "MAME-Vertical.cfg" in parse_input_overlay(cfg_root / "MAME 2003-Xtreme" / "guwange.cfg")
    assert "avsp.cfg" in parse_input_overlay(cfg_root / "FinalBurn Neo" / "avsp.cfg")

    # Idempotent second pass copies nothing
    assert sync_playlist_overlays_across_cores(ra, pl, targets)["copied"] == 0

    # Synced overlays must NOT be flagged by Cleanup, while genuine orphan still is
    orphans = find_orphan_overlay_configs(ra, [pl])
    assert [o.rel_path for o in orphans] == ["config/MAME 2003-Xtreme/orphan.cfg"]

    # 4. UI button btn_sync_cores triggers confirmation & sync
    from PyQt6.QtWidgets import QMessageBox

    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *_a, **_kw: QMessageBox.StandardButton.Yes),
    )
    info_msgs: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "information",
        staticmethod(lambda _p, _t, msg, *_a, **_kw: info_msgs.append(msg) or QMessageBox.StandardButton.Ok),
    )
    win = MainWindow(config=AppConfig(retroarch_dir=str(ra)))
    try:
        win.mode_tabs.setCurrentIndex(1)
        panel = win.overlay_panel
        _pump_until(lambda: panel.table.rowCount() >= 2)
        panel.btn_sync_cores.click()
        _pump_until(lambda: len(info_msgs) == 1 and panel._sync_cores_worker is None)
        assert len(info_msgs) == 1
        assert panel._sync_cores_worker is None
    finally:
        win.close()


def test_sync_across_cores_progress_and_cancel(tmp_path):
    from retroarch_companion.models import GameEntry, PlaylistInfo
    from retroarch_companion.overlay_manager import sync_playlist_overlays_across_cores

    ra = tmp_path / "ra"
    (ra / "config" / "A").mkdir(parents=True)
    (ra / "config" / "B").mkdir(parents=True)
    games = [
        GameEntry(f"G{i}", f"/media/roms/g{i}.zip", f"G{i}", "Arcade")
        for i in range(3)
    ]
    pl = PlaylistInfo(name="Arcade", file_path=ra / "playlists" / "Arcade.lpl", games=games)
    seen: list[tuple[int, int, str]] = []
    res = sync_playlist_overlays_across_cores(
        ra, pl, ["A", "B"], progress_cb=lambda i, n, t: seen.append((i, n, t))
    )
    assert res["cancelled"] == 0
    assert [s[0] for s in seen] == [1, 2, 3] and seen[0][1] == 3

    seen.clear()
    res = sync_playlist_overlays_across_cores(
        ra, pl, ["A", "B"], progress_cb=lambda i, n, t: seen.append((i, n, t)), cancel_cb=lambda: len(seen) >= 1
    )
    assert res["cancelled"] == 1 and len(seen) == 1


def test_bulk_bezel_dialogs_overwrite_existing_and_repo_switch(tmp_path: Path) -> None:
    from retroarch_companion.models import GameEntry, PlaylistInfo
    from retroarch_companion.ui.overlay_dialog import BulkAllPlaylistsBezelDialog

    _ensure_qapp()
    ra = tmp_path / "ra"
    (ra / "config" / "PCSX-ReARMed").mkdir(parents=True)
    (ra / "overlays" / "GameBezels" / "PSX").mkdir(parents=True)
    (ra / "playlists").mkdir(parents=True)

    # Minimal valid PNG bytes
    img = QImage(4, 4, QImage.Format.Format_ARGB32)
    img.fill(0xFF224488)
    from PyQt6.QtCore import QBuffer, QIODevice

    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    png_bytes = bytes(buf.data())

    class _FakeRepoClient:
        def __init__(self) -> None:
            self.repo_name = "bezelproject-PSX"
            self.downloaded_repos: list[str] = []

        def set_repo(self, name: str) -> None:
            self.repo_name = name

        def has_cached_system_bezels(self, repo_name: str | None = None) -> bool:
            return True

        def get_cached_system_bezels(self, repo_name: str | None = None) -> list[str]:
            return []

        def get_bezel_names(self, force_refresh: bool = False, repo_name: str | None = None) -> list[str]:
            return ["Crash Bandicoot (USA)"]

        def match_bezel(
            self, label: str, rom_path: str, top_n: int = 1, repo_name: str | None = None
        ) -> list[tuple[str, float]]:
            return [("Crash Bandicoot (USA)", 1.0)]

        def download_bezel_png(self, stem: str, repo_name: str | None = None) -> bytes:
            self.downloaded_repos.append(repo_name or self.repo_name)
            return png_bytes

    fake = _FakeRepoClient()

    # Case 1: missing > 0 -> overwrite defaults to False, toggling updates count & info text
    dlg = BulkBezelDownloadDialog(
        repo_name="bezelproject-PSX",
        missing_count=2,
        total_count=5,
        retroarch_dir=ra,
        bezels_subdir="PSX",
        bezel_client=fake,  # type: ignore[arg-type]
        auto_fetch_remote=False,
        available_repos=[
            ("Theme (bezelproject-PSX)", "bezelproject-PSX"),
            ("System Art (bezelprojectSA-PSX)", "bezelprojectSA-PSX"),
        ],
    )
    try:
        assert dlg.should_overwrite() is False
        assert "<b>2</b>" in dlg.info_lbl.text()
        assert dlg.btn_ok.isEnabled() is True

        # Switch repo to SA
        sa_idx = dlg.repo_combo.findData("bezelprojectSA-PSX")  # type: ignore[union-attr]
        assert sa_idx >= 0
        dlg.repo_combo.setCurrentIndex(sa_idx)  # type: ignore[union-attr]
        assert dlg.repo_name == "bezelprojectSA-PSX"
        assert "bezelprojectSA-PSX" in dlg.info_lbl.text()

        # Enable overwrite -> targets all 5 games
        dlg.chk_overwrite.setChecked(True)
        assert dlg.should_overwrite() is True
        assert "<b>5</b>" in dlg.info_lbl.text()
    finally:
        dlg.close()

    # Case 2: missing == 0, total > 0 -> overwrite defaults to True; unchecking disables OK
    dlg_full = BulkBezelDownloadDialog(
        repo_name="bezelproject-PSX",
        missing_count=0,
        total_count=3,
        retroarch_dir=ra,
        bezels_subdir="PSX",
        bezel_client=fake,  # type: ignore[arg-type]
        auto_fetch_remote=False,
    )
    try:
        assert dlg_full.should_overwrite() is True
        assert dlg_full.btn_ok.isEnabled() is True
        dlg_full.chk_overwrite.setChecked(False)
        assert dlg_full.btn_ok.isEnabled() is False
    finally:
        dlg_full.close()

    # Case 3: BulkAllPlaylistsBezelDialog has overwrite checkbox (default False)
    dlg_all = BulkAllPlaylistsBezelDialog(
        playlists_count=2,
        missing_games_count=1,
        style_label="System Art",
    )
    try:
        assert dlg_all.chk_overwrite.isChecked() is False
    finally:
        dlg_all.close()

    # Case 4: _OverlayApplyWorker(mode="bezel_project_all", overwrite_existing=True) overwrites existing cfg
    old_cfg = ra / "config" / "PCSX-ReARMed" / "Crash Bandicoot (USA).cfg"
    old_cfg.write_text('input_overlay = ":/overlays/GameBezels/PSX/OLD.cfg"\n', encoding="utf-8")
    game = GameEntry(
        label="Crash Bandicoot (USA)",
        path="/roms/psx/Crash Bandicoot (USA).chd",
        sanitized_name="Crash Bandicoot (USA)",
        playlist_name="Sony - PlayStation",
    )
    pl = PlaylistInfo(
        name="Sony - PlayStation",
        file_path=ra / "playlists" / "Sony - PlayStation.lpl",
        games=[game],
    )
    worker_skip = _OverlayApplyWorker(
        mode="bezel_project_all",
        retroarch_dir=ra,
        core_dir="PCSX-ReARMed",
        bezels_subdir="PSX",
        all_playlists=[pl],
        bezel_client=fake,  # type: ignore[arg-type]
        bezel_style="sa",
        overwrite_existing=False,
    )
    worker_skip.run()
    assert "OLD.cfg" in old_cfg.read_text(encoding="utf-8")

    worker_over = _OverlayApplyWorker(
        mode="bezel_project_all",
        retroarch_dir=ra,
        core_dir="PCSX-ReARMed",
        bezels_subdir="PSX",
        all_playlists=[pl],
        bezel_client=fake,  # type: ignore[arg-type]
        bezel_style="sa",
        overwrite_existing=True,
    )
    worker_over.run()
    assert "OLD.cfg" not in old_cfg.read_text(encoding="utf-8")
    assert "Crash Bandicoot (USA).cfg" in old_cfg.read_text(encoding="utf-8")
    assert "bezelprojectSA-PSX" in fake.downloaded_repos
