"""Tests for cross-repo manual matching and ScreenScraper API v2 integration."""

from __future__ import annotations

import os
import time
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QApplication

from retroarch_companion.config import AppConfig, encode_manual_match, parse_manual_match
from retroarch_companion.libretro_client import PNG_MAGIC, LibretroClient, RepoIndex
from retroarch_companion.matcher import GameMatcher
from retroarch_companion.models import GameEntry, ThumbStatus
from retroarch_companion.overlay_manager import BezelProjectClient, OverlayGameItem, OverlayManager
from retroarch_companion.screenscraper_client import (
    ScreenScraperClient,
    ScreenScraperError,
    convert_to_png_bytes,
    guess_screenscraper_system_id,
)
from retroarch_companion.steamgriddb_client import SteamGridDBClient, SteamGridDBError
from retroarch_companion.ui.match_dialog import MatchDialog
from retroarch_companion.ui.overlay_dialog import OverlayDialog
from retroarch_companion.ui.settings_dialog import SettingsDialog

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


def _make_image_bytes(fmt: str) -> bytes:
    _ensure_qapp()
    img = QImage(6, 6, QImage.Format.Format_RGB32)
    img.fill(0xFF2288CC)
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
    assert predicate(), "Timed out waiting for async condition"


def test_encode_and_parse_manual_match() -> None:
    assert encode_manual_match("Doom (USA)", "Sony_-_PlayStation", "Sony_-_PlayStation") == "Doom (USA)"
    assert encode_manual_match("fotns", "MAME", "Sega_-_Naomi") == "MAME::fotns"
    assert encode_manual_match("fotns", "MAME", None) == "MAME::fotns"

    assert parse_manual_match("Doom (USA)", "Sony_-_PlayStation") == ("Sony_-_PlayStation", "Doom (USA)")
    assert parse_manual_match("MAME::fotns", "Sega_-_Naomi") == ("MAME", "fotns")
    assert parse_manual_match("::fotns", "Sega_-_Naomi") == ("Sega_-_Naomi", "fotns")


def test_app_config_screenscraper_roundtrip(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg = AppConfig(
        screenscraper_dev_id="dev123",
        screenscraper_dev_password="devpass",
        screenscraper_user="myuser",
        screenscraper_password="mypass",
    )
    cfg.save(cfg_path)

    loaded = AppConfig.load(cfg_path)
    assert loaded.screenscraper_dev_id == "dev123"
    assert loaded.screenscraper_dev_password == "devpass"
    assert loaded.screenscraper_user == "myuser"
    assert loaded.screenscraper_password == "mypass"

    # Backwards compatibility when ScreenScraper keys are missing
    cfg_path.write_text('{"retroarch_dir": "D:/RA"}', encoding="utf-8")
    minimal = AppConfig.load(cfg_path)
    assert minimal.screenscraper_dev_id == ""
    assert minimal.screenscraper_dev_password == ""


def test_convert_to_png_bytes_from_jpeg_and_png() -> None:
    png_bytes = _make_image_bytes("PNG")
    assert convert_to_png_bytes(png_bytes) == png_bytes

    jpg_bytes = _make_image_bytes("JPG")
    assert not jpg_bytes.startswith(PNG_MAGIC)
    converted = convert_to_png_bytes(jpg_bytes)
    assert converted.startswith(PNG_MAGIC)


def test_screenscraper_client_search_parsing_and_errors() -> None:
    unconfigured = ScreenScraperClient()
    with pytest.raises(ScreenScraperError):
        unconfigured.search_games("Fist of the North Star")

    client = ScreenScraperClient("dev", "devpw", "user", "pw")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "response": {
            "jeux": [
                {
                    "id": "12345",
                    "noms": [
                        {"region": "jp", "text": "Hokuto no Ken"},
                        {"region": "us", "text": "Fist of the North Star"},
                    ],
                    "systeme": {"id": "75", "text": "MAME"},
                    "medias": [
                        {"type": "ss", "region": "jp", "url": "https://ss.example/snap_jp.jpg", "format": "jpg"},
                        {"type": "ss", "region": "us", "url": "https://ss.example/snap_us.png", "format": "png"},
                        {"type": "sstitle", "region": "wor", "url": "https://ss.example/title_wor.png", "format": "png"},
                        {"type": "box-3D", "region": "us", "url": "https://ss.example/box3d.png", "format": "png"},
                        {"type": "box-2D", "region": "eu", "url": "https://ss.example/box2d_eu.png", "format": "png"},
                    ],
                }
            ]
        }
    }
    client.session.get = MagicMock(return_value=mock_resp)

    results = client.search_games("Fist of the North Star", system_id="75", preferred_region="USA")
    assert len(results) == 1
    g = results[0]
    assert g.title == "Fist of the North Star"
    assert g.system_name == "MAME"
    assert g.snap_url == "https://ss.example/snap_us.png"
    assert g.title_url == "https://ss.example/title_wor.png"
    assert g.boxart_url == "https://ss.example/box2d_eu.png"

    # Auth / rate limit error handling
    err_resp = MagicMock()
    err_resp.status_code = 403
    err_resp.text = "Invalid dev credentials"
    client.session.get = MagicMock(return_value=err_resp)
    with pytest.raises(ScreenScraperError, match="HTTP 403"):
        client.search_games("Test")


def test_guess_screenscraper_system_id() -> None:
    assert guess_screenscraper_system_id("AutoBleem") == "57"
    assert guess_screenscraper_system_id("Sega - Naomi") == ""


def test_match_dialog_platform_switch_and_screenscraper_download(tmp_path: Path) -> None:
    _ensure_qapp()
    naomi_idx = RepoIndex(
        repo_name="Sega_-_Naomi",
        snaps={"Cosmic Smash (USA)"},
        titles={"Cosmic Smash (USA)"},
        boxarts={"Cosmic Smash (USA)"},
        all_names=["Cosmic Smash (USA)"],
    )
    mame_idx = RepoIndex(
        repo_name="MAME",
        snaps={"Fist of the North Star (Atomiswave)"},
        titles={"Fist of the North Star (Atomiswave)"},
        boxarts=set(),
        all_names=["Fist of the North Star (Atomiswave)"],
    )
    matchers_cache = {
        "Sega_-_Naomi": GameMatcher(naomi_idx),
        "MAME": GameMatcher(mame_idx),
    }

    client = LibretroClient(cache_dir=tmp_path / "cache")
    ss_client = ScreenScraperClient("dev", "devpw", "usr", "pw")
    jpg_bytes = _make_image_bytes("JPG")
    ss_client.download_image_bytes = MagicMock(return_value=jpg_bytes)  # type: ignore[method-assign]

    game = GameEntry(
        label="Fist Of The North Star",
        path="/media/roms/naomi/fotns.zip",
        sanitized_name="Fist Of The North Star",
        playlist_name="Sega - Naomi",
    )
    dest_snap = tmp_path / "thumbs" / "Named_Snaps" / "Fist Of The North Star.png"
    status = ThumbStatus(
        snaps=False,
        titles=False,
        boxarts=False,
        snaps_path=dest_snap,
        titles_path=tmp_path / "thumbs" / "Named_Titles" / "Fist Of The North Star.png",
        boxarts_path=tmp_path / "thumbs" / "Named_Boxarts" / "Fist Of The North Star.png",
    )

    dlg = MatchDialog(
        game=game,
        index=naomi_idx,
        matcher=matchers_cache["Sega_-_Naomi"],
        client=client,
        status=status,
        matchers_cache=matchers_cache,
        ss_client=ss_client,
        initial_repo="Sega_-_Naomi",
    )
    try:
        # 1. Switch platform to MAME and verify selected_repo and candidates update
        dlg._switch_repo("MAME")
        assert dlg.index is mame_idx
        assert dlg._candidates[0].remote_name == "Fist of the North Star (Atomiswave)"
        dlg._on_choose_only()
        assert dlg.selected_repo == "MAME"
        assert dlg.selected_remote == "Fist of the North Star (Atomiswave)"

        # 2. ScreenScraper tab download converts JPEG to PNG and emits thumbnail_downloaded
        from retroarch_companion.screenscraper_client import ScreenScraperGame

        ss_game = ScreenScraperGame(
            game_id="99",
            title="Hokuto no Ken",
            system_id="53",
            system_name="Sammy Atomiswave",
            snap_url="https://ss.example/hokuto.jpg",
        )
        dlg._on_ss_search_finished(dlg._ss_search_gen, [ss_game])
        dlg._ss_preview_timer.stop()

        emitted: list[tuple[str, str]] = []
        dlg.thumbnail_downloaded.connect(lambda t, r: emitted.append((t, r)))
        dlg._download_ss_types(["Named_Snaps"])
        _pump_until(lambda: len(emitted) == 1)

        assert emitted == [("Named_Snaps", "ScreenScraper: Hokuto no Ken")]
        assert dest_snap.is_file()
        assert dest_snap.read_bytes().startswith(PNG_MAGIC)
    finally:
        dlg.close()


def test_settings_dialog_screenscraper_fields(tmp_path: Path) -> None:
    _ensure_qapp()
    cfg = AppConfig(
        retroarch_dir=str(tmp_path),
        screenscraper_dev_id="d1",
        screenscraper_dev_password="dp1",
        screenscraper_user="u1",
        screenscraper_password="p1",
    )
    client = LibretroClient(cache_dir=tmp_path / "cache")
    ss_client = ScreenScraperClient()
    dlg = SettingsDialog(cfg, client, ss_client=ss_client)
    try:
        assert dlg.ss_dev_id_edit.text() == "d1"
        dlg.ss_user_edit.setText("u2")
        # Save directly via _save_and_accept with temporary config path untouched on repo
        dlg.config.screenscraper_user = "u2"
        ss_client.update_credentials(
            dlg.ss_dev_id_edit.text(),
            dlg.ss_dev_pass_edit.text(),
            dlg.ss_user_edit.text(),
            dlg.ss_pass_edit.text(),
        )
        assert ss_client.user_id == "u2"
        assert ss_client.is_configured() is True
    finally:
        dlg.close()


def test_dialogs_hide_screenscraper_tab_when_unconfigured(tmp_path: Path) -> None:
    _ensure_qapp()
    client = LibretroClient(cache_dir=tmp_path / "cache")
    game = GameEntry(
        label="Test Game (USA)",
        path="/roms/Test Game (USA).bin",
        sanitized_name="Test Game (USA)",
        playlist_name="AutoBleem",
    )

    for unconfigured in (None, ScreenScraperClient()):
        dlg = MatchDialog(
            game=game,
            index=None,
            matcher=None,
            client=client,
            ss_client=unconfigured,
        )
        try:
            assert dlg.tabs.isTabVisible(1) is False
            assert dlg.tabs.tabBar().isHidden() is True
        finally:
            dlg.close()

    configured_ss = ScreenScraperClient(dev_id="dev", dev_password="dp")
    dlg_cfg = MatchDialog(
        game=game,
        index=None,
        matcher=None,
        client=client,
        ss_client=configured_ss,
    )
    try:
        assert dlg_cfg.tabs.isTabVisible(1) is True
        assert dlg_cfg.tabs.tabBar().isHidden() is False
    finally:
        dlg_cfg.close()

    manager = OverlayManager(tmp_path, core_dir="PCSX-ReARMed", bezels_subdir="PSX")
    bezel_client = BezelProjectClient(cache_dir=tmp_path / "cache")
    ov_item = OverlayGameItem(
        playlist_name="AutoBleem",
        game_index=0,
        label="Test Game (USA)",
        rom_path="/roms/Test Game (USA).bin",
        rom_stem="Test Game (USA)",
        config_path=tmp_path / "config" / "PCSX-ReARMed" / "Test Game (USA).cfg",
        has_config=False,
    )

    for unconfigured in (None, ScreenScraperClient()):
        ov_dlg = OverlayDialog(
            item=ov_item,
            manager=manager,
            bezel_client=bezel_client,
            ss_client=unconfigured,
        )
        try:
            assert ov_dlg.tabs.isTabVisible(2) is False
            assert ov_dlg.tabs.tabText(1) == "The Bezel Project (GitHub)"
        finally:
            ov_dlg.close()

    ov_dlg_cfg = OverlayDialog(
        item=ov_item,
        manager=manager,
        bezel_client=bezel_client,
        ss_client=configured_ss,
    )
    try:
        assert ov_dlg_cfg.tabs.isTabVisible(2) is True
    finally:
        ov_dlg_cfg.close()


def test_steamgriddb_client_config_and_match_dialog_tab(tmp_path: Path) -> None:
    _ensure_qapp()
    cfg_file = tmp_path / "cfg.json"
    cfg = AppConfig(retroarch_dir=str(tmp_path), steamgriddb_api_key="sgdb-secret")
    cfg.save(cfg_file)
    reloaded = AppConfig.load(cfg_file)
    assert reloaded.steamgriddb_api_key == "sgdb-secret"

    sgdb = SteamGridDBClient()
    assert sgdb.is_configured() is False
    with pytest.raises(SteamGridDBError):
        sgdb.search_games("Alundra")

    sgdb.update_api_key("sgdb-secret")
    assert sgdb.is_configured() is True

    def fake_get(url: str, **_kwargs):
        resp = MagicMock()
        resp.status_code = 200
        if "/search/autocomplete/" in url:
            resp.json.return_value = {
                "success": True,
                "data": [{"id": 101, "name": "Alundra", "types": ["steam", "manual"]}],
            }
        elif "/grids/game/" in url:
            resp.json.return_value = {"success": True, "data": [{"url": "https://sgdb/grid.png"}]}
        elif "/logos/game/" in url:
            resp.json.return_value = {"success": True, "data": [{"url": "https://sgdb/logo.png"}]}
        elif "/heroes/game/" in url:
            resp.json.return_value = {"success": True, "data": [{"url": "https://sgdb/hero.png"}]}
        else:
            resp.json.return_value = {"success": True, "data": []}
        return resp

    sgdb.session.get = MagicMock(side_effect=fake_get)
    games = sgdb.search_games("Alundra")
    assert len(games) == 1
    assert games[0].game_id == 101
    box, title, snap = sgdb.fetch_media_urls(101)
    assert (box, title, snap) == (
        "https://sgdb/grid.png",
        "https://sgdb/logo.png",
        "https://sgdb/hero.png",
    )

    client = LibretroClient(cache_dir=tmp_path / "cache")
    game = GameEntry("Alundra", "/roms/Alundra.chd", "Alundra", "AutoBleem")

    dlg_unconf = MatchDialog(
        game=game, index=None, matcher=None, client=client, ss_client=None, sgdb_client=SteamGridDBClient()
    )
    try:
        assert dlg_unconf.tabs.isTabVisible(2) is False
        assert dlg_unconf.tabs.tabBar().isHidden() is True
    finally:
        dlg_unconf.close()

    dlg_conf = MatchDialog(
        game=game, index=None, matcher=None, client=client, ss_client=None, sgdb_client=sgdb
    )
    try:
        assert dlg_conf.tabs.isTabVisible(2) is True
        assert dlg_conf.tabs.tabText(2) == "SteamGridDB"
        assert dlg_conf.tabs.tabBar().isHidden() is False
    finally:
        dlg_conf.close()


def test_match_dialog_search_online_when_no_matches(tmp_path: Path, monkeypatch) -> None:
    _ensure_qapp()
    from urllib.parse import parse_qs, urlparse
    from PyQt6.QtGui import QDesktopServices
    from retroarch_companion.libretro_client import RepoIndex
    from retroarch_companion.matcher import GameMatcher
    from retroarch_companion.ui.match_dialog import build_online_thumbnail_search_url

    # Unit-test URL builder
    url_default = build_online_thumbnail_search_url(
        "Quake (USA) (Proto)",
        platform_name="Nintendo_-_Game_Boy_Advance",
    )
    parsed = urlparse(url_default)
    qs = parse_qs(parsed.query)
    assert parsed.netloc == "www.google.com"
    assert qs["tbm"] == ["isch"]
    assert "Quake" in qs["q"][0]
    assert "Nintendo Game Boy Advance" in qs["q"][0]
    assert "(USA)" not in qs["q"][0]

    url_custom = build_online_thumbnail_search_url(
        "Quake (USA) (Proto)",
        platform_name="Nintendo_-_Game_Boy_Advance",
        custom_query="Quake GBA boxart",
    )
    assert "Quake GBA boxart" in parse_qs(urlparse(url_custom).query)["q"][0]

    # Dialog integration: empty match result shows hint and Search online button opens browser URL
    opened_urls: list[str] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda u: (opened_urls.append(u.toString()), True)[1])

    client = LibretroClient(cache_dir=tmp_path / "cache")
    index = RepoIndex(
        repo_name="Nintendo_-_Game_Boy_Advance",
        branch="master",
        snaps={"Advance Wars (USA)"},
        titles={"Advance Wars (USA)"},
        boxarts={"Advance Wars (USA)"},
    )
    matcher = GameMatcher(index)
    game = GameEntry(
        label="Quake (USA) (Proto)",
        path="/roms/gba/Quake (USA) (Proto).gba",
        sanitized_name="Quake (USA) (Proto)",
        playlist_name="Nintendo - Game Boy Advance",
    )
    dlg = MatchDialog(game=game, index=index, matcher=matcher, client=client)
    try:
        assert dlg.table.rowCount() == 0
        assert dlg.btn_search_online.isEnabled() is True
        assert "Поиск в интернете" in dlg.preview_title_lbl.text() or "Search online" in dlg.preview_title_lbl.text()

        dlg.btn_search_online.click()
        assert len(opened_urls) == 1
        clicked_qs = parse_qs(urlparse(opened_urls[0]).query)
        assert clicked_qs["tbm"] == ["isch"]
        assert "Quake" in clicked_qs["q"][0]
        assert "Nintendo Game Boy Advance" in clicked_qs["q"][0]
    finally:
        dlg.close()
