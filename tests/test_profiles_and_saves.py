"""Tests for Device Profiles / Playlist Migration and Saves Manager / Cross-Device Sync."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from retroarch_companion.config import AppConfig
from retroarch_companion.i18n import get_language, set_language
from retroarch_companion.playlist_manager import load_playlist_document
from retroarch_companion.profile_manager import (
    DeviceProfile,
    convert_core_path_for_platform,
    convert_rom_path_prefix,
    preview_playlist_export,
    export_playlist_for_profile,
    profiles_from_config,
    profiles_to_config,
)
from retroarch_companion.saves_manager import (
    compare_save_directories,
    resolve_saves_dir,
    resolve_states_dir,
    scan_saves_and_states,
    sync_save_items,
)
from retroarch_companion.ui.profiles_dialog import ProfilesDialog
from retroarch_companion.ui.saves_dialog import SavesDialog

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
    assert predicate()


def test_device_profiles_roundtrip_and_playlist_migration(tmp_path: Path) -> None:
    cfg = AppConfig(retroarch_dir=str(tmp_path / "ra_psc"))
    profs = [
        DeviceProfile("PS Classic", str(tmp_path / "ra_psc"), "psc", "/media/roms", "/media/retroarch/cores", ".so", True),
        DeviceProfile("Switch", str(tmp_path / "ra_nx"), "switch", "/roms", "sdmc:/retroarch/cores", "_libnx.nro", False),
    ]
    profiles_to_config(cfg, profs, "PS Classic")
    cfg_path = tmp_path / "config.json"
    cfg.save(cfg_path)

    loaded = AppConfig.load(cfg_path)
    assert loaded.active_profile == "PS Classic"
    parsed_profs = profiles_from_config(loaded)
    assert len(parsed_profs) == 2
    assert parsed_profs[1].core_ext == "_libnx.nro"

    preview_src = tmp_path / "preview.lpl"
    preview_src.write_text(json.dumps({
        "version": "1.5",
        "items": [{"path": "/media/roms/game.zip#game.rom", "label": "Game",
                   "core_path": "/media/retroarch/cores/test_libretro.so"}],
    }), encoding="utf-8")
    preview = preview_playlist_export(
        preview_src, src_roms_prefix="/media/roms", dst_roms_prefix="/roms",
        target_cores_prefix="sdmc:/retroarch/cores", target_core_ext="_libnx.nro",
    )
    assert preview[0].new_rom_path == "/roms/game.zip#game.rom"
    assert preview[0].new_core_path.endswith("test_libretro_libnx.nro")
    assert preview[0].verification == "unverified"
    assert json.loads(preview_src.read_text(encoding="utf-8"))["items"][0]["path"].startswith("/media/roms")

    # Path conversions
    assert (
        convert_core_path_for_platform(
            "/media/retroarch/cores/km_snes9x_libretro.so",
            "sdmc:/retroarch/cores",
            "_libnx.nro",
            strip_km_prefix=True,
        )
        == "sdmc:/retroarch/cores/snes9x_libretro_libnx.nro"
    )
    assert (
        convert_core_path_for_platform(
            "/media/retroarch/cores/pcsx_rearmed_libretro.so",
            "ux0:/data/retroarch/cores",
            "_libretro_vita.self",
        )
        == "ux0:/data/retroarch/cores/pcsx_rearmed_libretro_vita.self"
    )
    assert convert_core_path_for_platform("DETECT", "cores", ".dll") == "DETECT"

    assert (
        convert_rom_path_prefix(
            "/media/roms/snes/Super Metroid.zip#Super Metroid.sfc",
            "/media/roms",
            "C:\\ROMs",
        )
        == r"C:\ROMs\snes\Super Metroid.zip#Super Metroid.sfc"
    )

    src_lpl = tmp_path / "SNES.lpl"
    dst_lpl = tmp_path / "out" / "SNES.lpl"
    src_lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_path": "/media/retroarch/cores/km_snes9x_libretro.so",
                "items": [
                    {
                        "path": "/media/roms/snes/Metroid.zip#Metroid.sfc",
                        "label": "Super Metroid",
                        "core_path": "/media/retroarch/cores/km_snes9x_libretro.so",
                        "core_name": "Snes9x",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    changed = export_playlist_for_profile(
        src_lpl,
        dst_lpl,
        src_roms_prefix="/media/roms",
        dst_roms_prefix="/roms",
        target_cores_prefix="sdmc:/retroarch/cores",
        target_core_ext="_libnx.nro",
        strip_km_prefix=True,
    )
    assert changed == 1
    doc = load_playlist_document(dst_lpl)
    assert doc.default_core_path == "sdmc:/retroarch/cores/snes9x_libretro_libnx.nro"
    assert doc.items[0].path == "/roms/snes/Metroid.zip#Metroid.sfc"
    assert doc.items[0].core_path == "sdmc:/retroarch/cores/snes9x_libretro_libnx.nro"


def test_saves_manager_compare_and_sync_with_backup(tmp_path: Path) -> None:
    left = tmp_path / "ra_left"
    right = tmp_path / "ra_right"
    (left / "saves" / "PCSX-ReARMed").mkdir(parents=True)
    (left / "states" / "PCSX-ReARMed").mkdir(parents=True)
    (right / "saves" / "PCSX-ReARMed").mkdir(parents=True)
    (right / "states" / "PCSX-ReARMed").mkdir(parents=True)

    assert resolve_saves_dir(left) == left / "saves"
    assert resolve_states_dir(left) == left / "states"

    now = time.time()
    f_left_only = left / "saves" / "PCSX-ReARMed" / "Alundra.srm"
    f_left_only.write_bytes(b"left_only")

    f_shared_l = left / "saves" / "PCSX-ReARMed" / "Crash.srm"
    f_shared_r = right / "saves" / "PCSX-ReARMed" / "Crash.srm"
    f_shared_l.write_bytes(b"old_left")
    f_shared_r.write_bytes(b"new_right_data")
    os.utime(f_shared_l, (now - 100, now - 100))
    os.utime(f_shared_r, (now, now))

    f_state_l = left / "states" / "PCSX-ReARMed" / "Crash.state0"
    f_state_l.write_bytes(b"state0")

    _, _, scanned = scan_saves_and_states(left)
    assert len(scanned) == 3

    diffs = compare_save_directories(left, right)
    by_rel = {(d.kind, d.rel_path): d for d in diffs}
    assert by_rel[("save", "PCSX-ReARMed/Alundra.srm")].status == "only_left"
    assert by_rel[("save", "PCSX-ReARMed/Crash.srm")].status == "right_newer"
    assert by_rel[("state", "PCSX-ReARMed/Crash.state0")].status == "only_left"

    bk_dir = tmp_path / "backup"
    copied, errors = sync_save_items(diffs, left, right, "newest", backup_dir=bk_dir)
    assert copied == 3 and not errors

    # Overwritten left Crash.srm was backed up before overwrite
    assert (bk_dir / "saves" / "PCSX-ReARMed" / "Crash.srm").read_bytes() == b"old_left"
    assert f_shared_l.read_bytes() == b"new_right_data"
    assert (right / "saves" / "PCSX-ReARMed" / "Alundra.srm").read_bytes() == b"left_only"
    assert (right / "states" / "PCSX-ReARMed" / "Crash.state0").read_bytes() == b"state0"

    # Re-comparing reports identical across all files
    diffs_after = compare_save_directories(left, right)
    assert all(d.status == "same" for d in diffs_after)


def test_profiles_and_saves_dialogs_english_ui(tmp_path: Path) -> None:
    _app()
    ra = tmp_path / "ra"
    (ra / "playlists").mkdir(parents=True)
    (ra / "saves" / "Snes9x").mkdir(parents=True)
    (ra / "saves" / "Snes9x" / "Mario.srm").write_bytes(b"srm")
    cfg = AppConfig(retroarch_dir=str(ra))

    prev_lang = get_language()
    try:
        set_language("en")
        p_dlg = ProfilesDialog(cfg)
        s_dlg = SavesDialog(cfg)
        try:
            _pump_until(lambda: s_dlg.local_table.rowCount() == 1)
            for dlg in (p_dlg, s_dlg):
                assert not _CYRILLIC_RE.search(dlg.windowTitle())
                for i in range(dlg.tabs.count()):
                    assert not _CYRILLIC_RE.search(dlg.tabs.tabText(i))
        finally:
            p_dlg.close()
            s_dlg.close()
    finally:
        set_language(prev_lang)


def test_mainwindow_profile_combo_manage_action_and_button(tmp_path: Path, monkeypatch) -> None:
    from retroarch_companion.ui.main_window import MainWindow

    _app()
    ra = tmp_path / "ra"
    (ra / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra))
    win = MainWindow(config=cfg)
    prev_lang = get_language()
    try:
        assert not win.btn_profiles.icon().isNull()
        assert win.btn_profiles.toolTip()
        assert win.profile_combo.itemData(0) is None
        manage_idx = win.profile_combo.findData("__manage_profiles__")
        assert manage_idx >= 1

        called: list[bool] = []
        monkeypatch.setattr(win, "_open_profiles_dialog", lambda: called.append(True))
        win.profile_combo.setCurrentIndex(manage_idx)
        assert called == [True]
        # Combo resets back to (Manual) rather than staying stuck on the action entry
        assert win.profile_combo.currentIndex() == 0

        set_language("en")
        win.retranslate_ui()
        assert not _CYRILLIC_RE.search(win.btn_profiles.toolTip())
        assert not _CYRILLIC_RE.search(win.profile_combo.itemText(manage_idx))
    finally:
        set_language(prev_lang)
        win.close()


def test_new_console_platform_presets_and_conversions(tmp_path: Path) -> None:
    from retroarch_companion.cleanup_manager import list_installed_cores
    from retroarch_companion.playlist_manager import infer_playlist_rom_prefix
    from retroarch_companion.profile_manager import PLATFORM_PRESETS

    expected_new = {
        "wiiu": ("sd:/roms", "sd:/retroarch/cores", "_libretro_wiiu.rpx", False),
        "ps3": ("/dev_hdd0/ROMS", "/dev_hdd0/game/SSNE10000/USRDIR/cores", "_libretro_psl1ght.self", False),
        "ps2": ("mass:/roms", "mass:/retroarch/cores", "_libretro_ps2.elf", False),
        "psp": ("ms0:/roms", "ms0:/PSP/GAME/RetroArch/cores", "_libretro_psp1.pbp", False),
        "3ds": ("sdmc:/roms", "sdmc:/retroarch/cores", "_libretro_ctr.cia", False),
    }
    assert PLATFORM_PRESETS["psc"]["legacy_arcade_config_names"] is True

    for key, (roms_pref, cores_pref, core_ext, legacy) in expected_new.items():
        assert key in PLATFORM_PRESETS
        preset = PLATFORM_PRESETS[key]
        assert preset["roms_prefix"] == roms_pref
        assert preset["cores_prefix"] == cores_pref
        assert preset["core_ext"] == core_ext
        assert preset["legacy_arcade_config_names"] is legacy

        converted_core = convert_core_path_for_platform(
            "/media/retroarch/cores/km_snes9x_libretro.so",
            cores_pref,
            core_ext,
            strip_km_prefix=True,
        )
        assert converted_core == f"{cores_pref}/snes9x{core_ext}"

        # Round-trip conversion back to PC DLL recognizes the new console core suffix
        back_to_pc = convert_core_path_for_platform(converted_core, "cores", ".dll")
        assert back_to_pc == "cores/snes9x_libretro.dll"

        converted_rom = convert_rom_path_prefix(
            "/media/roms/snes/Super Metroid.zip#Super Metroid.sfc",
            "/media/roms",
            roms_pref,
        )
        assert converted_rom == f"{roms_pref}/snes/Super Metroid.zip#Super Metroid.sfc"

    # Also recognize .3dsx for 3DS cores
    assert (
        convert_core_path_for_platform(
            "sdmc:/retroarch/cores/snes9x_libretro_ctr.3dsx",
            "cores",
            ".dll",
        )
        == "cores/snes9x_libretro.dll"
    )

    # list_installed_cores recognizes new console core extensions
    ra_dir = tmp_path / "ra"
    cores_dir = ra_dir / "cores"
    cores_dir.mkdir(parents=True)
    for fname in (
        "snes9x_libretro_wiiu.rpx",
        "snes9x_libretro_ps2.elf",
        "snes9x_libretro_psp1.pbp",
        "snes9x_libretro_ctr.cia",
        "snes9x_libretro_ctr.3dsx",
    ):
        (cores_dir / fname).write_bytes(b"core")
    installed = set(list_installed_cores(ra_dir))
    assert {
        "snes9x_libretro_wiiu.rpx",
        "snes9x_libretro_ps2.elf",
        "snes9x_libretro_psp1.pbp",
        "snes9x_libretro_ctr.cia",
        "snes9x_libretro_ctr.3dsx",
    }.issubset(installed)

    # infer_playlist_rom_prefix recognizes new console platforms
    roms_snes = tmp_path / "roms" / "snes"
    roms_snes.mkdir(parents=True)
    assert infer_playlist_rom_prefix(roms_snes, ra_dir, profile_platform="wiiu") == "sd:/roms/snes"
    assert infer_playlist_rom_prefix(roms_snes, ra_dir, profile_platform="ps2") == "mass:/roms/snes"
    assert infer_playlist_rom_prefix(roms_snes, ra_dir, profile_platform="psp") == "ms0:/roms/snes"
    assert infer_playlist_rom_prefix(roms_snes, ra_dir, profile_platform="3ds") == "sdmc:/roms/snes"


def test_ps_vita_retrovita_cores_preset_and_discovery(tmp_path: Path) -> None:
    from retroarch_companion.backup_manager import discover_backup_categories
    from retroarch_companion.bios_manager import discover_bios_requirements
    from retroarch_companion.cleanup_manager import list_installed_cores
    from retroarch_companion.overlay_manager import resolve_core_dir_for_core_spec
    from retroarch_companion.playlist_manager import detect_cores_path_prefix, discover_installed_cores
    from retroarch_companion.profile_manager import PLATFORM_PRESETS
    from retroarch_companion.remap_manager import resolve_remaps_dir

    assert PLATFORM_PRESETS["vita"]["cores_prefix"] == "app0:"
    assert PLATFORM_PRESETS["vita"]["core_ext"] == ".self"
    assert (
        convert_core_path_for_platform(
            "/media/retroarch/cores/pcsx_rearmed_libretro.so",
            str(PLATFORM_PRESETS["vita"]["cores_prefix"]),
            str(PLATFORM_PRESETS["vita"]["core_ext"]),
        )
        == "app0:/pcsx_rearmed_libretro.self"
    )

    vita_ra = tmp_path / "data" / "retroarch"
    (vita_ra / "savefiles").mkdir(parents=True)
    (vita_ra / "savefiles" / "game.srm").write_bytes(b"srm")
    (vita_ra / "savestates").mkdir(parents=True)
    (vita_ra / "savestates" / "game.state").write_bytes(b"st")
    (vita_ra / "remaps" / "Snes9x 2002").mkdir(parents=True)
    (vita_ra / "remaps" / "Snes9x 2002" / "Snes9x 2002.rmp").write_text("input_libretro_device_p1 = \"1\"\n", encoding="utf-8")

    vita_cores = tmp_path / "app" / "RETROVITA"
    vita_info = vita_cores / "info"
    vita_info.mkdir(parents=True)
    (vita_cores / "pcsx_rearmed_libretro.self").write_bytes(b"self")
    (vita_cores / "eboot.bin").write_bytes(b"eboot")
    (vita_info / "pcsx_rearmed_libretro.info").write_text(
        'display_name = "Sony - PlayStation (PCSX ReARMed)"\n'
        'corename = "PCSX-ReARMed"\n'
        'firmware_count = 1\n'
        'firmware0_desc = "scph5501.bin (PS1 US BIOS)"\n'
        'firmware0_path = "scph5501.bin"\n'
        'firmware0_opt = "false"\n',
        encoding="utf-8",
    )

    assert list_installed_cores(vita_ra) == ["pcsx_rearmed_libretro.self"]
    assert detect_cores_path_prefix(vita_ra) == "app0:/"
    discovered = discover_installed_cores(vita_ra)
    assert len(discovered) == 1
    assert discovered[0].core_name == "PCSX-ReARMed"
    assert discovered[0].core_path == "app0:/pcsx_rearmed_libretro.self"

    # Overlay manager resolves corename from app/RETROVITA/info
    assert resolve_core_dir_for_core_spec(vita_ra, "app0:/pcsx_rearmed_libretro.self") == "PCSX-ReARMed"

    # BIOS manager discovers requirements from app/RETROVITA/info
    bios_reqs = discover_bios_requirements(vita_ra, scope="installed")
    assert any(r.rel_path == "scph5501.bin" for r in bios_reqs)

    # Saves, states, remaps resolve Vita folders even without retroarch.cfg
    assert resolve_saves_dir(vita_ra) == vita_ra / "savefiles"
    assert resolve_states_dir(vita_ra) == vita_ra / "savestates"
    assert resolve_remaps_dir(vita_ra) == vita_ra / "remaps"

    # Backup categories include savefiles and remaps
    cats = {c.key: c for c in discover_backup_categories(vita_ra)}
    assert cats["saves"].file_count == 1
    assert cats["states"].file_count == 1
    assert cats["config"].file_count == 1


def test_profiles_dialog_legacy_tooltip_and_auto_toggle(tmp_path: Path) -> None:
    _app()
    ra = tmp_path / "ra"
    (ra / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra), legacy_arcade_config_names=False)

    prev_lang = get_language()
    try:
        # Russian tooltip & initial auto-toggle for default platform (psc)
        set_language("ru")
        dlg_ru = ProfilesDialog(cfg)
        try:
            tip_ru = dlg_ru.chk_legacy.toolTip()
            assert tip_ru
            assert "1.8" in tip_ru or "1.9" in tip_ru
            assert "RetroArch" in tip_ru
            # Default platform is PS Classic / Retroboot -> legacy checkbox auto-checked
            assert dlg_ru.platform_combo.currentData() == "psc"
            assert dlg_ru.chk_legacy.isChecked() is True

            # Switching to Wii U unchecks legacy and applies Wii U paths
            wiiu_idx = dlg_ru.platform_combo.findData("wiiu")
            assert wiiu_idx >= 0
            dlg_ru.platform_combo.setCurrentIndex(wiiu_idx)
            assert dlg_ru.chk_legacy.isChecked() is False
            assert dlg_ru.roms_prefix_edit.text() == "sd:/roms"
            assert dlg_ru.cores_prefix_edit.text() == "sd:/retroarch/cores"
            assert dlg_ru.core_ext_edit.text() == "_libretro_wiiu.rpx"

            # Switching back to PS Classic re-checks legacy automatically
            psc_idx = dlg_ru.platform_combo.findData("psc")
            assert psc_idx >= 0
            dlg_ru.platform_combo.setCurrentIndex(psc_idx)
            assert dlg_ru.chk_legacy.isChecked() is True

            # New profile form keeps preset aligned with selected platform
            dlg_ru.chk_legacy.setChecked(False)
            dlg_ru._new_profile_form()
            assert dlg_ru.chk_legacy.isChecked() is True
        finally:
            dlg_ru.close()

        # Selecting an existing saved profile preserves its saved legacy flag
        cfg_saved = AppConfig(retroarch_dir=str(ra))
        profiles_to_config(
            cfg_saved,
            [
                DeviceProfile("Custom Vita", str(ra), "vita", "ux0:/roms", "ux0:/data/retroarch/cores", "_libretro_vita.self", True),
                DeviceProfile("Wii U", str(ra), "wiiu", "sd:/roms", "sd:/retroarch/cores", "_libretro_wiiu.rpx", False),
            ],
            "Custom Vita",
        )
        dlg_saved = ProfilesDialog(cfg_saved)
        try:
            assert dlg_saved.chk_legacy.isChecked() is True
            dlg_saved.table.selectRow(1)
            assert dlg_saved.chk_legacy.isChecked() is False
        finally:
            dlg_saved.close()

        # English tooltip has no Cyrillic
        set_language("en")
        dlg_en = ProfilesDialog(cfg)
        try:
            tip_en = dlg_en.chk_legacy.toolTip()
            assert tip_en
            assert "RetroArch" in tip_en
            assert not _CYRILLIC_RE.search(tip_en)
            assert not _CYRILLIC_RE.search(dlg_en.chk_strip_km.text())
        finally:
            dlg_en.close()
    finally:
        set_language(prev_lang)


def test_unverified_platforms_disabled_as_coming_soon(tmp_path: Path) -> None:
    _app()
    from retroarch_companion.profile_manager import (
        format_platform_label,
        is_platform_coming_soon,
    )

    coming_soon_keys = ("wii", "wiiu", "ps2", "ps3", "3ds")
    active_keys = ("psc", "pc", "switch", "vita", "psp", "custom")

    for k in coming_soon_keys:
        assert is_platform_coming_soon(k) is True
        assert "(Coming Soon)" in format_platform_label(k)
    for k in active_keys:
        assert is_platform_coming_soon(k) is False
        assert "(Coming Soon)" not in format_platform_label(k)

    ra = tmp_path / "ra"
    (ra / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra))
    dlg = ProfilesDialog(cfg)
    try:
        model = dlg.platform_combo.model()
        for k in coming_soon_keys:
            idx = dlg.platform_combo.findData(k)
            assert idx >= 0
            assert "(Coming Soon)" in dlg.platform_combo.itemText(idx)
            assert model.item(idx).isEnabled() is False
        for k in active_keys:
            idx = dlg.platform_combo.findData(k)
            assert idx >= 0
            assert "(Coming Soon)" not in dlg.platform_combo.itemText(idx)
            assert model.item(idx).isEnabled() is True

        mig_model = dlg.mig_target_profile_combo.model()
        for row in range(dlg.mig_target_profile_combo.count()):
            data = dlg.mig_target_profile_combo.itemData(row)
            if isinstance(data, DeviceProfile) and data.platform in coming_soon_keys:
                assert "(Coming Soon)" in dlg.mig_target_profile_combo.itemText(row)
                assert mig_model.item(row).isEnabled() is False
    finally:
        dlg.close()
