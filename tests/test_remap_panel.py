"""Tests for controller_profiles, remap_manager helpers, Steam-Input ControllerDiagramWidget, and RemapPanel."""

from __future__ import annotations

import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from retroarch_companion.config import AppConfig
from retroarch_companion.controller_profiles import (
    PHYSICAL_GAMEPADS,
    apply_preset_for_player,
    detect_controller_profile_id,
    get_controller_profile,
    get_physical_gamepad,
    get_physical_profile_id,
    player_has_overrides,
    summarize_rmp_multilayer,
)
from retroarch_companion.models import GameEntry, PlaylistInfo
from retroarch_companion.remap_manager import (
    core_remap_path,
    delete_remap_files,
    game_remap_path,
    inspect_playlist_remaps,
    parse_rmp,
    save_remap_to_stems,
    save_rmp,
    summarize_rmp,
)
from retroarch_companion.ui.remap_panel import RemapPanel

_QAPP: QApplication | None = None


def _app() -> QApplication:
    global _QAPP
    inst = QApplication.instance()
    if inst is None:
        _QAPP = QApplication([])
    else:
        _QAPP = inst  # type: ignore[assignment]
    return _QAPP


def _pump_until(pred, timeout_s: float = 5.0) -> None:
    app = _app()
    deadline = time.time() + timeout_s
    while not pred() and time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()


def test_controller_profile_detection_and_multilayer_summary() -> None:
    assert detect_controller_profile_id("Sony - PlayStation") == "playstation"
    assert detect_controller_profile_id("Sony - PlayStation Portable") == "psp"
    assert detect_controller_profile_id("Nintendo - Super Nintendo Entertainment System") == "snes"
    assert detect_controller_profile_id("Nintendo - Nintendo Entertainment System") == "nes"
    assert detect_controller_profile_id("Nintendo - Game Boy Advance", "gpSP") == "gba"
    assert detect_controller_profile_id("Nintendo - Nintendo 64") == "n64"
    assert detect_controller_profile_id("Sega - Mega Drive - Genesis", "PicoDrive") == "genesis"
    assert detect_controller_profile_id("Sega - Master System - Mark III", "Genesis Plus GX") == "sms"
    assert detect_controller_profile_id("Sega - Game Gear", "PicoDrive") == "sms"
    assert detect_controller_profile_id("Sega - Dreamcast", "Flycast") == "dreamcast"
    assert detect_controller_profile_id("Sega - Saturn", "YabaSanshiro") == "saturn"
    assert detect_controller_profile_id("NEC - PC Engine - TurboGrafx 16") == "pce"
    assert detect_controller_profile_id("Atari - 2600", "Stella 2014") == "atari2600"
    assert detect_controller_profile_id("FBNeo - Arcade Games") == "arcade"
    assert detect_controller_profile_id("Unknown System") == "retropad"

    # Physical gamepad auto-detection by device platform (including 'psc' -> stickless PS Classic!)
    assert get_physical_profile_id("psc") == "ps_classic"
    assert get_physical_profile_id("ps_classic") == "ps_classic"
    assert get_physical_gamepad("ps_classic").has_sticks is False
    assert get_physical_profile_id("ps2") == "playstation"
    assert get_physical_profile_id("vita") == "vita"
    assert get_physical_profile_id("switch") == "switch"
    assert get_physical_profile_id("pc") == "xbox"

    genesis = get_controller_profile("genesis")
    ps_phys = get_physical_gamepad("playstation")
    data = {
        "input_player1_btn_l2": "8",         # L2 -> C (Genesis)
        "input_player1_btn_up": "0",         # D-Pad Up -> B (Genesis)
        "input_player1_stk_l_y-": "4",       # L-Stick Up -> D-Pad Up
        "input_player2_btn_b": "8",          # P2 × -> C (Genesis)
        "input_player2_analog_dpad_mode": "1",
    }
    assert player_has_overrides(data, 1) is True
    assert player_has_overrides(data, 2) is True
    assert player_has_overrides(data, 3) is False
    summary = summarize_rmp_multilayer(data, genesis, max_items=10, physical=ps_phys)
    assert "L2→C" in summary
    assert "D-Pad ↑→B" in summary
    assert "L-Stick ↑→↑" in summary
    assert "P2:×→C" in summary
    assert "P2:Analog→L-Stick" in summary

    updated = apply_preset_for_player(data, 2, {"btn_b": "8"})
    assert updated["input_player1_btn_l2"] == "8"
    assert updated["input_player2_btn_b"] == "8"


def test_remap_manager_summarize_save_delete_and_inspect(tmp_path: Path) -> None:
    ra = tmp_path / "ra"
    remaps = ra / "config" / "remaps"
    (ra / "config" / "PCSX-ReARMed").mkdir(parents=True)

    assert (
        summarize_rmp(
            {
                "input_player1_btn_b": "8",
                "input_player1_btn_a": "0",
                "input_player1_analog_dpad_mode": "1",
                "input_libretro_device_p1": "5",
            }
        )
        == "B→A, A→B, Analog→Left Analog, +1 key(s)"
    )

    written = save_remap_to_stems(
        {"input_player1_btn_b": "8"},
        remaps,
        "PCSX-ReARMed",
        ["../../evil", "sub/bad", "Crash", "crash"],
    )
    assert len(written) == 1
    assert written[0] == game_remap_path(remaps, "PCSX-ReARMed", "Crash")
    assert not (tmp_path / "evil.rmp").exists()

    c_path = core_remap_path(remaps, "PCSX-ReARMed")
    save_rmp(c_path, {"input_player1_analog_dpad_mode": "1"})

    pl = PlaylistInfo(
        name="Sony - PlayStation",
        file_path=ra / "playlists" / "Sony - PlayStation.lpl",
        games=[
            GameEntry("Crash", "/roms/Crash.chd", "Crash", "Sony - PlayStation"),
            GameEntry("Spyro", "/roms/Spyro.chd", "Spyro", "Sony - PlayStation"),
        ],
    )
    detected_core, items = inspect_playlist_remaps(ra, pl)
    assert detected_core == "PCSX-ReARMed"
    assert items[0].has_game_remap is True
    assert items[0].summary == "×→○"
    assert items[1].has_game_remap is False
    assert items[1].has_core_remap is True
    assert items[1].summary == "Analog→L-Stick"

    outside = tmp_path / "outside.rmp"
    outside.write_text("x = 1\n", encoding="utf-8")
    assert delete_remap_files([outside, written[0]], remaps) == 1
    assert outside.is_file()
    assert not written[0].exists()


def test_remap_panel_pinned_platform_dpad_sticks_and_gamepads(tmp_path: Path) -> None:
    app = _app()
    ra = tmp_path / "ra"
    (ra / "config" / "PicoDrive").mkdir(parents=True)
    (ra / "playlists").mkdir(parents=True)
    pl = PlaylistInfo(
        name="Sega - Mega Drive - Genesis",
        file_path=ra / "playlists" / "Sega - Mega Drive - Genesis.lpl",
        games=[
            GameEntry("Sonic", "/roms/Sonic.md", "Sonic", "Sega - Mega Drive - Genesis"),
            GameEntry("Xeno Crisis", "/roms/Xeno Crisis.md", "Xeno Crisis", "Sega - Mega Drive - Genesis"),
        ],
    )
    cfg = AppConfig(
        retroarch_dir=str(ra),
        ui_mode="simple",
        active_profile="PS Classic",
        device_profiles=[{"name": "PS Classic", "retroarch_dir": str(ra), "platform": "psc"}],
    )
    panel = RemapPanel(cfg)
    try:
        assert panel.btn_edit_raw.isHidden() is True
        assert panel.btn_apply_all_games.isHidden() is True
        assert panel.core_combo.isHidden() is True
        assert panel.filter_combo.isHidden() is True
        assert panel.btn_open_dir.isHidden() is True
        assert panel.device_type_combo.isHidden() is True

        panel.set_playlists([pl])
        panel.refresh_remaps()
        # Simple mode hides ROM Folder row: Row 0 = ★ Entire platform, Rows 1-2 = 2 games -> 3 rows
        _pump_until(lambda: panel._scan_worker is None and panel.table.rowCount() == 3)

        assert panel._physical_gamepad.gamepad_id == "ps_classic"
        assert panel._emulated_profile.profile_id == "genesis"
        assert panel._is_platform_row_selected() is True

        # Edit P1: L2 -> C, D-Pad Up -> B, L-Stick Up -> D-Pad Up; P2: × -> C
        panel._on_diagram_button_remapped("btn_l2", "8")
        panel._on_diagram_button_remapped("btn_up", "0")
        panel._on_diagram_button_remapped("stk_l_y-", "4")
        panel._set_active_player(2)
        panel._on_diagram_button_remapped("btn_b", "8")
        panel._on_analog_changed("1")
        assert "P1 •" in panel._player_btns[1].text()
        assert "P2 •" in panel._player_btns[2].text()

        # Save to pinned platform row -> writes PicoDrive.rmp
        panel._on_save_current_target()
        _pump_until(lambda: panel._save_worker is None and panel._scan_worker is None)

        core_rmp = ra / "config" / "remaps" / "PicoDrive" / "PicoDrive.rmp"
        assert core_rmp.is_file()
        parsed_core = parse_rmp(core_rmp)
        assert parsed_core["input_player1_btn_l2"] == "8"
        assert parsed_core["input_player1_btn_up"] == "0"
        assert parsed_core["input_player1_stk_l_y-"] == "4"
        assert parsed_core["input_player2_btn_b"] == "8"
        assert parsed_core["input_player2_analog_dpad_mode"] == "1"

        # Select row 2 (Xeno Crisis in Simple mode) -> creates individual game .rmp on save
        panel.table.selectRow(2)
        app.processEvents()
        assert panel._is_platform_row_selected() is False
        panel._set_active_player(1)
        panel._on_diagram_button_remapped("btn_r2", "9")
        panel._on_save_current_target()
        _pump_until(lambda: panel._save_worker is None and panel._scan_worker is None)

        xeno_rmp = ra / "config" / "remaps" / "PicoDrive" / "Xeno Crisis.rmp"
        assert xeno_rmp.is_file()
        assert parse_rmp(xeno_rmp)["input_player1_btn_r2"] == "9"

        # PC/manual physical gamepad switch works and PNG assets are loaded for DS4/Switch/Xbox
        assert {"playstation", "switch", "xbox"}.issubset(panel.diagram._png_pixmaps.keys())
        for gid, gp in PHYSICAL_GAMEPADS.items():
            idx = panel.gamepad_combo.findData(gid)
            assert idx >= 0
            panel.gamepad_combo.setCurrentIndex(idx)
            assert panel._physical_gamepad.gamepad_id == gid
            pix = panel.diagram.grab()
            assert not pix.isNull(), f"Failed rendering physical shell {gid}"

        # Pro mode reveals raw editor, write-to-all-games, Core, Filter, Device Type, Mapped Port & ROM Folder row
        assert panel.mapped_port_combo.isHidden() is True
        panel.apply_ui_mode("pro")
        assert panel.btn_edit_raw.isHidden() is False
        assert panel.btn_apply_all_games.isHidden() is False
        assert panel.core_combo.isHidden() is False
        assert panel.filter_combo.isHidden() is False
        assert panel.btn_open_dir.isHidden() is False
        assert panel.device_type_combo.isHidden() is False
        assert panel.mapped_port_combo.isHidden() is False
        assert panel.table.rowCount() == 4
    finally:
        panel.shutdown_workers()
        panel.close()


def test_remap_gamepad_persists_per_device_profile(tmp_path: Path, monkeypatch) -> None:
    _app()
    orig_save = AppConfig.save
    cfg_path = tmp_path / "config.json"
    monkeypatch.setattr(AppConfig, "save", lambda self, path=cfg_path: orig_save(self, path))

    cfg = AppConfig(
        retroarch_dir=str(tmp_path),
        active_profile="PC",
        device_profiles=[
            {"name": "PC", "retroarch_dir": str(tmp_path), "platform": "pc"},
            {"name": "PS Classic", "retroarch_dir": str(tmp_path), "platform": "psc"},
        ],
    )
    panel = RemapPanel(cfg)
    try:
        # Pick DualShock for PC profile -> saved on PC profile only
        ps_idx = panel.gamepad_combo.findData("playstation")
        assert ps_idx >= 0
        panel.gamepad_combo.setCurrentIndex(ps_idx)
        assert cfg.get_remap_gamepad() == "playstation"

        # Switch to PS Classic -> still auto ("") -> resolves to ps_classic
        cfg.active_profile = "PS Classic"
        panel.reset_for_new_dir()
        assert panel.gamepad_combo.currentData() == ""
        assert panel._physical_gamepad.gamepad_id == "ps_classic"

        # Reload config from disk -> PC profile still remembers "playstation"
        loaded = AppConfig.load(cfg_path)
        loaded.active_profile = "PC"
        assert loaded.get_remap_gamepad() == "playstation"
        loaded.active_profile = "PS Classic"
        assert loaded.get_remap_gamepad() == ""
    finally:
        panel.shutdown_workers()
        panel.close()


def test_short_rmp_keys_rmp_templates_and_autoconfig_gamepads(tmp_path: Path, monkeypatch) -> None:
    from retroarch_companion.controller_profiles import (
        discover_autoconfig_gamepads,
        get_player_overrides,
        normalize_rmp_key,
        set_player_remap_key,
    )

    _app()
    orig_save = AppConfig.save
    monkeypatch.setattr(
        AppConfig, "save", lambda self, path=tmp_path / "cfg.json": orig_save(self, path)
    )

    # 1. Short .rmp keys without '_btn_' (e.g. Nintendo 64 FPS.rmp)
    assert normalize_rmp_key("input_player1_r") == (1, "btn_r")
    assert normalize_rmp_key("input_player2_l2") == (2, "btn_l2")
    assert normalize_rmp_key("input_player1_btn_b") == (1, "btn_b")
    assert normalize_rmp_key("input_player1_stk_l_x+") == (1, "stk_l_x+")
    assert normalize_rmp_key("input_libretro_device_p1") is None

    raw = {"input_player1_r": "12", "input_player1_l2": "11", "input_libretro_device_p1": "5"}
    assert get_player_overrides(raw, 1) == {"btn_r": "12", "btn_l2": "11"}
    set_player_remap_key(raw, 1, "btn_r", "10")
    assert "input_player1_r" not in raw
    assert raw["input_player1_btn_r"] == "10"

    # 2. Autoconfig .cfg discovery & custom button labels (e.g. 8BitDo M30 & Retrolink N64)
    ra = tmp_path / "ra"
    (ra / "autoconfig").mkdir(parents=True)
    (ra / "autoconfig" / "8BitDo M30 gamepad.cfg").write_text(
        'input_device_display_name = "8Bitdo M30"\n'
        'input_b_btn_label = "A"\n'
        'input_a_btn_label = "B"\n'
        'input_l_btn_label = "Z"\n'
        'input_r_btn_label = "C"\n',
        encoding="utf-8",
    )
    (ra / "autoconfig" / "Retrolink_N64_USB_controller.cfg").write_text(
        'input_device = "Generic   USB  Joystick  "\n'
        'input_device_display_name = "Retrolink N64 USB"\n'
        'input_l_x_plus_axis = "+0"\n',
        encoding="utf-8",
    )
    gps = discover_autoconfig_gamepads(ra)
    assert len(gps) == 2
    by_name = {g.display_name: g for g in gps}
    m30 = by_name["8Bitdo M30 (autoconfig)"]
    assert m30.svg_style == "8bitdo_m30"
    assert m30.labels["btn_b"] == "A"
    assert m30.labels["btn_l"] == "Z"
    assert m30.has_sticks is False
    n64_gp = by_name["Retrolink N64 USB (autoconfig)"]
    assert n64_gp.svg_style == "n64"
    gps = [m30]

    # 3. RemapPanel discovers both autoconfig gamepad and existing .rmp template
    (ra / "config" / "Mupen64Plus").mkdir(parents=True)
    (ra / "playlists").mkdir(parents=True)
    tpl_path = ra / "config" / "remaps" / "NINTENDO 64 FPS" / "Nintendo 64 FPS.rmp"
    save_rmp(
        tpl_path,
        {
            "input_player1_r": "12",
            "input_player1_l2": "11",
            "input_player2_analog_dpad_mode": "1",
        },
    )
    pl = PlaylistInfo(
        name="Nintendo - Nintendo 64",
        file_path=ra / "playlists" / "Nintendo - Nintendo 64.lpl",
        games=[GameEntry("GoldenEye 007", "/roms/ge.n64", "ge", "Nintendo - Nintendo 64")],
    )
    cfg = AppConfig(retroarch_dir=str(ra), ui_mode="pro")
    panel = RemapPanel(cfg)
    try:
        panel.set_playlists([pl])
        panel.refresh_remaps()
        _pump_until(lambda: panel._scan_worker is None and bool(panel._autoconfig_gamepads))

        # Select autoconfig gamepad from dropdown
        ac_id = gps[0].gamepad_id
        ac_idx = panel.gamepad_combo.findData(ac_id)
        assert ac_idx >= 0
        panel.gamepad_combo.setCurrentIndex(ac_idx)
        assert panel._physical_gamepad.labels["btn_l"] == "Z"

        # Load existing .rmp template from Preset dropdown
        tpl_idx = panel.preset_combo.findData(f"file:{tpl_path}")
        assert tpl_idx >= 0
        panel.preset_combo.setCurrentIndex(tpl_idx)
        panel._on_load_preset()
        assert panel._current_player_overrides() == {"btn_r": "12", "btn_l2": "11"}
        assert "P1 •" in panel._player_btns[1].text()
        assert "P2 •" in panel._player_btns[2].text()
    finally:
        panel.shutdown_workers()
        panel.close()


def test_content_dir_remap_device_type_and_mapped_port(tmp_path: Path) -> None:
    app = _app()
    ra = tmp_path / "ra"
    remaps = ra / "config" / "remaps"
    (ra / "config" / "PicoDrive").mkdir(parents=True)
    (ra / "playlists").mkdir(parents=True)

    # Core remap vs Content Directory remap vs Game remap precedence
    save_rmp(core_remap_path(remaps, "PicoDrive"), {"input_player1_btn_l": "9"})
    pl = PlaylistInfo(
        name="Sega - Game Gear",
        file_path=ra / "playlists" / "Sega - Game Gear.lpl",
        games=[
            GameEntry("Sonic GG", "/roms/GameGear/Sonic GG.gg", "Sonic GG", "Sega - Game Gear"),
            GameEntry("Shinobi GG", "/roms/GameGear/Shinobi GG.gg", "Shinobi GG", "Sega - Game Gear"),
        ],
    )
    cfg = AppConfig(retroarch_dir=str(ra), ui_mode="pro")
    panel = RemapPanel(cfg)
    try:
        panel.set_playlists([pl])
        panel.refresh_remaps()
        _pump_until(lambda: panel._scan_worker is None and panel.table.rowCount() == 4)

        # Row 1 is the Content Directory row for "GameGear"
        panel.table.selectRow(1)
        app.processEvents()
        assert panel._selected_scope_kind() == "content_dir"

        # Set Device Type (5 = RetroPad w/ Analog) and Mapped Port (P1 -> Port 2)
        dev_idx = panel.device_type_combo.findData("5")
        assert dev_idx >= 0
        panel.device_type_combo.setCurrentIndex(dev_idx)
        port_idx = panel.mapped_port_combo.findData("1")
        assert port_idx >= 0
        panel.mapped_port_combo.setCurrentIndex(port_idx)
        panel._on_diagram_button_remapped("btn_b", "8")

        panel._on_save_current_target()
        _pump_until(lambda: panel._save_worker is None and panel._scan_worker is None)

        dir_rmp = remaps / "PicoDrive" / "GameGear.rmp"
        assert dir_rmp.is_file()
        parsed = parse_rmp(dir_rmp)
        assert parsed["input_libretro_device_p1"] == "5"
        assert parsed["input_remap_port_p1"] == "1"
        assert parsed["input_player1_btn_b"] == "8"

        # Inspect verifies Content Directory overrides Core for both games
        _, statuses = inspect_playlist_remaps(ra, pl)
        assert all(s.has_content_dir_remap for s in statuses)
        assert all(s.content_dir_name == "GameGear" for s in statuses)
        assert "Port 2" in statuses[0].summary

        # Expanded core-aware Device Types include Mouse & Light Guns across major cores
        from retroarch_companion.controller_profiles import get_device_types_for_profile

        swan_ids = {did for did, _ in get_device_types_for_profile("playstation", "SwanStation")}
        assert {"517", "1029", "260", "516", "2"}.issubset(swan_ids)
        pcsx_ids = {did for did, _ in get_device_types_for_profile("playstation", "PCSX-ReARMed")}
        assert {"517", "773", "260", "2"}.issubset(pcsx_ids)
        gpgx_ids = {did for did, _ in get_device_types_for_profile("genesis", "Genesis Plus GX")}
        assert {"257", "513", "260", "516", "772", "2"}.issubset(gpgx_ids)
        pico_ids = {did for did, _ in get_device_types_for_profile("genesis", "PicoDrive")}
        assert {"257", "513"}.issubset(pico_ids)
        assert "260" not in pico_ids
        snes_ids = {did for did, _ in get_device_types_for_profile("snes", "Snes9x")}
        assert {"260", "516", "772", "2"}.issubset(snes_ids)
        nes_ids = {did for did, _ in get_device_types_for_profile("nes", "FCEUmm")}
        assert {"258", "4", "514"}.issubset(nes_ids)
    finally:
        panel.shutdown_workers()
        panel.close()


def test_update_autoconfig_filters_platform_drivers_and_deduplicates(tmp_path: Path) -> None:
    import io
    import zipfile
    from retroarch_companion.controller_profiles import discover_autoconfig_gamepads
    from retroarch_companion.remap_manager import update_autoconfig_from_libretro

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "repo-master/xinput/Logitech_F310.cfg",
            'input_device_display_name = "Logitech F310"\ninput_l_x_plus_axis = "+0"\n',
        )
        zf.writestr(
            "repo-master/dinput/Logitech_F310.cfg",
            'input_device_display_name = "Logitech F310"\ninput_l_x_plus_axis = "+0"\n',
        )
        zf.writestr(
            "repo-master/xinput/8BitDo_Pro_2.cfg",
            'input_device_display_name = "8BitDo Pro 2"\ninput_l_x_plus_axis = "+0"\n',
        )
        zf.writestr(
            "repo-master/android/Android_Junk.cfg",
            'input_device_display_name = "Android Junk"\n',
        )
        zf.writestr(
            "repo-master/xinput/../../evil.cfg",
            'input_device_display_name = "Evil"\n',
        )

    ra = tmp_path / "ra"
    count, drivers = update_autoconfig_from_libretro(
        ra, platform_id="pc", archive_bytes=buf.getvalue()
    )
    assert count == 3
    assert "xinput" in drivers
    assert (ra / "autoconfig" / "xinput" / "Logitech_F310.cfg").is_file()
    assert not (ra / "autoconfig" / "android" / "Android_Junk.cfg").exists()
    assert not (tmp_path / "evil.cfg").exists()

    # Discover deduplicates Logitech F310 across xinput/dinput and maps styles accurately
    gps = discover_autoconfig_gamepads(ra, platform_id="pc")
    by_name = {g.display_name: g for g in gps}
    assert len(by_name) == 2
    assert by_name["Logitech F310 (autoconfig)"].svg_style == "dualshock3"
    assert by_name["8BitDo Pro 2 (autoconfig)"].svg_style == "8bitdo_pro2"

    # Bliss-Box 4-Play short console codes (GC, GEN_6, PSX_DS2, WII_CLASSIC)
    for fname, disp, expected in [
        ("Bliss-Box 4-Play GC Port 1.cfg", "4-Play P1 GC", "gamecube"),
        ("Bliss-Box 4-Play GEN_3 Port 1.cfg", "4-Play P1 GEN_3", "genesis_3btn"),
        ("Bliss-Box 4-Play GEN_6 Port 1.cfg", "4-Play P1 GEN_6", "genesis"),
        ("Bliss-Box 4-Play PSX_DS2 Port 1.cfg", "4-Play P1 PSX_DS2", "dualshock2"),
        ("Bliss-Box 4-Play WII_CLASSIC Port 1.cfg", "4-Play P1 WII_CLASSIC", "8bitdo_pro2"),
        ("Bliss-Box 4-Play ATARI Port 1.cfg", "4-Play P1 ATARI", "atari2600"),
        ("Densha_de_Go_DC.cfg", "Densha de Go! (DC Two Handle mode)", "densha"),
        ("Guitar_Hero_PS3.cfg", "RedOctane Guitar Hero", "guitar"),
        ("Guitar_Hero_Drum_Controller.cfg", "Guitar Hero Drum Controller", "drums"),
    ]:
        (ra / "autoconfig" / fname).write_text(
            f'input_device_display_name = "{disp}"\n'
            'input_l_x_plus_axis = "+0"\n'
            'input_l_btn_label = "Left Bumper"\n'
            'input_r_btn_label = "Right Bumper"\n'
            'input_l2_btn_label = "Left Trigger"\n',
            encoding="utf-8",
        )
    gps2 = {g.display_name: g for g in discover_autoconfig_gamepads(ra, platform_id="pc")}
    assert gps2["4-Play P1 GC (autoconfig)"].svg_style == "gamecube"
    assert gps2["4-Play P1 GC (autoconfig)"].labels["btn_l"] == "LB"
    assert gps2["4-Play P1 GC (autoconfig)"].labels["btn_r"] == "RB"
    assert gps2["4-Play P1 GC (autoconfig)"].labels["btn_l2"] == "LT"
    assert gps2["4-Play P1 GEN_3 (autoconfig)"].svg_style == "genesis_3btn"
    assert gps2["4-Play P1 GEN_3 (autoconfig)"].face_buttons == ("btn_a", "btn_b", "btn_y")
    assert gps2["4-Play P1 GEN_6 (autoconfig)"].svg_style == "genesis"
    assert gps2["4-Play P1 PSX_DS2 (autoconfig)"].svg_style == "dualshock2"
    assert gps2["4-Play P1 WII_CLASSIC (autoconfig)"].svg_style == "8bitdo_pro2"
    assert gps2["4-Play P1 ATARI (autoconfig)"].svg_style == "atari2600"
    assert gps2["Densha de Go! (DC Two Handle mode) (autoconfig)"].svg_style == "densha"
    assert gps2["RedOctane Guitar Hero (autoconfig)"].svg_style == "guitar"
    assert gps2["Guitar Hero Drum Controller (autoconfig)"].svg_style == "drums"


def test_copy_player_remap_preserves_ports_and_copies_buttons() -> None:
    from retroarch_companion.controller_profiles import copy_player_remap

    data = {
        "input_player1_btn_b": "8",
        "input_player1_stk_l_y-": "4",
        "input_player1_analog_dpad_mode": "1",
        "input_libretro_device_p1": "517",
        "input_remap_port_p1": "2",
        "input_player2_btn_a": "0",
        "input_remap_port_p2": "3",
    }
    copied = copy_player_remap(data, 1, [2, 3])
    # P2 & P3 receive P1 buttons, sticks, analog mode, and device type
    assert copied["input_player2_btn_b"] == "8"
    assert copied["input_player2_stk_l_y-"] == "4"
    assert copied["input_player2_analog_dpad_mode"] == "1"
    assert copied["input_libretro_device_p2"] == "517"
    assert "input_player2_btn_a" not in copied
    assert copied["input_player3_btn_b"] == "8"
    assert copied["input_libretro_device_p3"] == "517"
    # Mapped ports are never overwritten or copied across players
    assert copied["input_remap_port_p1"] == "2"
    assert copied["input_remap_port_p2"] == "3"
    assert "input_remap_port_p3" not in copied


def test_device_type_updates_emulated_diagram_profile() -> None:
    from retroarch_companion.controller_profiles import (
        get_controller_profile,
        resolve_emulated_profile_for_device,
    )

    snes = get_controller_profile("snes")
    justifier = resolve_emulated_profile_for_device(snes, "516", "Snes9x")
    assert "Justifier" in justifier.display_name
    assert justifier.buttons["btn_b"].full_label == "Trigger"
    assert justifier.buttons["btn_a"].full_label == "Offscreen Reload"
    assert "btn_l" not in justifier.buttons

    scope = resolve_emulated_profile_for_device(snes, "260", "Snes9x")
    assert scope.buttons["btn_b"].full_label == "Fire (Trigger)"
    assert scope.buttons["btn_y"].full_label == "Turbo"

    mouse = resolve_emulated_profile_for_device(snes, "2", "Snes9x")
    assert mouse.buttons["btn_b"].full_label == "Left Click"
    assert mouse.buttons["btn_a"].full_label == "Right Click"

    gen = get_controller_profile("genesis")
    md3 = resolve_emulated_profile_for_device(gen, "257", "Genesis Plus GX")
    assert set(md3.buttons.keys()) == {"btn_y", "btn_b", "btn_a", "btn_start"}

    disconn = resolve_emulated_profile_for_device(snes, "0", "Snes9x")
    assert disconn.buttons == {}


def test_remap_panel_dirty_guard_copy_player_and_autoconfig_tooltip(
    tmp_path: Path, monkeypatch
) -> None:
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QMessageBox

    app = _app()
    ra = tmp_path / "ra"
    (ra / "config" / "PicoDrive").mkdir(parents=True)
    ac_file = ra / "autoconfig" / "xinput" / "Logitech_F310.cfg"
    ac_file.parent.mkdir(parents=True)
    ac_file.write_text(
        'input_device_display_name = "Logitech F310"\ninput_l_x_plus_axis = "+0"\n',
        encoding="utf-8",
    )
    pl = PlaylistInfo(
        name="Sega - Mega Drive - Genesis",
        file_path=ra / "playlists" / "Sega - Mega Drive - Genesis.lpl",
        games=[
            GameEntry("Sonic", "/roms/Sonic.md", "Sonic", "Sega - Mega Drive - Genesis"),
        ],
    )
    cfg = AppConfig(
        retroarch_dir=str(ra),
        ui_mode="pro",
        active_profile="PC",
        device_profiles=[{"name": "PC", "retroarch_dir": str(ra), "platform": "pc"}],
    )
    panel = RemapPanel(cfg)
    try:
        panel.set_playlists([pl])
        panel.refresh_remaps()
        _pump_until(lambda: panel._scan_worker is None and panel.table.rowCount() == 3)

        # Autoconfig tooltip carries source .cfg path in both combo item and widget tooltip
        ac_idx = panel.gamepad_combo.findData("autoconfig:xinput/logitech_f310.cfg")
        assert ac_idx >= 0
        assert str(ac_file) in str(panel.gamepad_combo.itemData(ac_idx, Qt.ItemDataRole.ToolTipRole))
        panel.gamepad_combo.setCurrentIndex(ac_idx)
        assert str(ac_file) in panel.gamepad_combo.toolTip()

        # Copy P1 -> P2 marks dirty and copies override
        panel._on_diagram_button_remapped("btn_b", "8")
        panel._copy_active_player_to([2])
        assert panel._full_data.get("input_player2_btn_b") == "8"
        assert panel._dirty is True

        # Switching table row with Cancel keeps selection on row 0 and preserves _dirty
        monkeypatch.setattr(
            QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Cancel
        )
        panel.table.selectRow(2)
        app.processEvents()
        assert panel._is_platform_row_selected() is True
        assert panel._dirty is True

        # Switching table row with Save writes PicoDrive.rmp and moves to game row 2
        monkeypatch.setattr(
            QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Save
        )
        panel.table.selectRow(2)
        app.processEvents()
        _pump_until(lambda: panel._scan_worker is None)
        core_rmp = ra / "config" / "remaps" / "PicoDrive" / "PicoDrive.rmp"
        assert core_rmp.is_file()
        assert parse_rmp(core_rmp)["input_player2_btn_b"] == "8"
        assert panel._dirty is False
        assert panel._selected_scope_kind() == "game"

        # Switching away with Discard drops unsaved edit without writing game .rmp
        panel._on_diagram_button_remapped("btn_a", "0")
        assert panel._dirty is True
        monkeypatch.setattr(
            QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Discard
        )
        panel.table.selectRow(0)
        app.processEvents()
        assert panel._is_platform_row_selected() is True
        assert panel._dirty is False
        assert not (ra / "config" / "remaps" / "PicoDrive" / "Sonic.rmp").exists()
    finally:
        panel.shutdown_workers()
        panel.close()


def test_lightgun_hint_and_core_opt_touchscreen_toggle(tmp_path: Path) -> None:
    app = _app()
    ra = tmp_path / "ra"
    snes_cfg_dir = ra / "config" / "Snes9x"
    snes_cfg_dir.mkdir(parents=True)
    opt_file = snes_cfg_dir / "Snes9x.opt"
    opt_file.write_text('snes9x_aspect = "4:3"\n', encoding="utf-8")

    pl = PlaylistInfo(
        name="Nintendo - Super Nintendo Entertainment System",
        file_path=ra / "playlists" / "Nintendo - Super Nintendo Entertainment System.lpl",
        games=[
            GameEntry("Lethal Enforcers", "/roms/snes/Lethal Enforcers.sfc", "Lethal Enforcers", "SNES"),
        ],
    )
    cfg = AppConfig(
        retroarch_dir=str(ra),
        ui_mode="pro",
        active_profile="PS Vita",
        device_profiles=[{"name": "PS Vita", "retroarch_dir": str(ra), "platform": "vita"}],
    )
    panel = RemapPanel(cfg)
    try:
        panel.set_playlists([pl])
        panel.refresh_remaps()
        _pump_until(lambda: panel._scan_worker is None and panel.table.rowCount() == 3)

        # Default gamepad hides lightgun hint and aiming selector
        assert panel.lbl_device_hint.isHidden() is True
        assert panel.gun_input_combo.isHidden() is True

        # Selecting Justifier (516) on P1 shows Port 2 reminder & Touchscreen aiming selector
        j_idx = panel.device_type_combo.findData("516")
        assert j_idx >= 0
        panel.device_type_combo.setCurrentIndex(j_idx)
        app.processEvents()
        assert panel.lbl_device_hint.isHidden() is False
        assert "P2" in panel.lbl_device_hint.text()
        assert panel.gun_input_combo.isHidden() is False

        # Switching to P2 with Justifier on Vita reminds about Touchscreen and writes .opt
        panel._set_active_player(2)
        panel.device_type_combo.setCurrentIndex(panel.device_type_combo.findData("516"))
        app.processEvents()
        assert "Touchscreen" in panel.lbl_device_hint.text()

        t_idx = panel.gun_input_combo.findData("Touchscreen")
        assert t_idx >= 0
        panel.gun_input_combo.setCurrentIndex(t_idx)
        app.processEvents()

        parsed_opt = parse_rmp(opt_file)
        assert parsed_opt["snes9x_aspect"] == "4:3"
        assert parsed_opt["snes9x_lightgun_mode"] == "Touchscreen"
    finally:
        panel.shutdown_workers()
        panel.close()
