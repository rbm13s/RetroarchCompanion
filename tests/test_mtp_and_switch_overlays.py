"""Tests for Nintendo Switch overlay enable flags and Windows MTP sync support."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from retroarch_companion.config import AppConfig
from retroarch_companion.i18n import get_language, set_language
from retroarch_companion.mtp_manager import (
    MtpStorage,
    build_local_manifest,
    find_changed_local_files,
    list_mtp_devices,
    load_manifest,
    manifest_path_for_mirror,
    pull_from_mtp,
    push_to_mtp,
    save_manifest,
)
from retroarch_companion.overlay_manager import (
    create_config_for_bezel,
    sync_game_overlay_on_core_change,
)
from retroarch_companion.ui.mtp_dialog import MtpSyncDialog

_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")


def _app() -> QApplication:
    inst = QApplication.instance()
    return inst if isinstance(inst, QApplication) else QApplication(sys.argv)


def test_switch_overlay_configs_enable_overlay_and_opacity_by_default(tmp_path: Path) -> None:
    ra_dir = tmp_path / "retroarch"
    bezel_cfg = ra_dir / "overlays" / "GameBezels" / "GBA" / "Advance Guardian Heroes (USA).cfg"
    bezel_cfg.parent.mkdir(parents=True)
    bezel_cfg.write_text('overlay0_overlay = "Advance Guardian Heroes (USA).png"\n', encoding="utf-8")

    game_cfg = ra_dir / "config" / "mGBA" / "Advance Guardian Heroes (USA).cfg"
    create_config_for_bezel(bezel_cfg, game_cfg, ra_dir)
    text = game_cfg.read_text(encoding="utf-8")
    assert 'input_overlay = ":/overlays/GameBezels/GBA/Advance Guardian Heroes (USA).cfg"' in text
    assert 'input_overlay_enable = "true"' in text
    assert 'input_overlay_opacity = "1.000000"' in text

    # Cross-core sync must also preserve/enable input_overlay_enable & opacity
    synced = sync_game_overlay_on_core_change(
        ra_dir,
        "/roms/gba/Advance Guardian Heroes (USA).gba",
        "Advance Guardian Heroes (USA)",
        "Nintendo - Game Boy Advance",
        "mGBA",
        "VBA-M",
    )
    assert synced is True
    synced_cfg = ra_dir / "config" / "VBA-M" / "Advance Guardian Heroes (USA).cfg"
    synced_text = synced_cfg.read_text(encoding="utf-8")
    assert 'input_overlay_enable = "true"' in synced_text
    assert 'input_overlay_opacity = "1.000000"' in synced_text


def test_mtp_manifest_and_incremental_diff(tmp_path: Path) -> None:
    mirror = tmp_path / "Switch" / "retroarch"
    (mirror / "playlists").mkdir(parents=True)
    (mirror / "config" / "mGBA").mkdir(parents=True)
    (mirror / "shaders").mkdir(parents=True)

    f_cfg = mirror / "retroarch.cfg"
    f_lpl = mirror / "playlists" / "GBA.lpl"
    f_game = mirror / "config" / "mGBA" / "Game.cfg"
    f_shader = mirror / "shaders" / "crt.glslp"
    f_cfg.write_text('input_overlay_enable = "true"\n', encoding="utf-8")
    f_lpl.write_text("{}", encoding="utf-8")
    f_game.write_text('input_overlay = ":/overlays/g.cfg"\n', encoding="utf-8")
    f_shader.write_text("shaders = 1\n", encoding="utf-8")

    m_path = manifest_path_for_mirror(mirror)
    manifest = build_local_manifest(mirror, categories=["retroarch.cfg", "playlists", "config"])
    save_manifest(m_path, manifest)
    reloaded = load_manifest(m_path)
    assert reloaded == manifest

    # No changes yet for tracked categories
    assert find_changed_local_files(mirror, reloaded, categories=["retroarch.cfg", "playlists", "config"]) == []

    # Modify one file and add a new file
    f_game.write_text('input_overlay = ":/overlays/g2.cfg"\ninput_overlay_enable = "true"\n', encoding="utf-8")
    f_new = mirror / "config" / "mGBA" / "NewGame.cfg"
    f_new.write_text('input_overlay_enable = "true"\n', encoding="utf-8")

    changed = find_changed_local_files(mirror, reloaded, categories=["retroarch.cfg", "playlists", "config"])
    assert changed == ["config/mGBA/Game.cfg", "config/mGBA/NewGame.cfg"]


def test_mtp_discover_pull_and_push_with_mocked_bridge(tmp_path: Path, monkeypatch) -> None:
    import retroarch_companion.mtp_manager as mtp

    monkeypatch.setattr(mtp, "is_mtp_supported", lambda: True)

    fake_json = json.dumps(
        [
            {"device_name": "Switch", "storage_name": "2: Nand USER", "has_retroarch": False},
            {"device_name": "Switch", "storage_name": "1: SD Card", "has_retroarch": True},
        ]
    )
    monkeypatch.setattr(mtp, "_run_powershell", lambda _script, timeout=600: (0, fake_json, ""))
    devices = list_mtp_devices()
    assert len(devices) == 2
    assert devices[0].storage_name == "1: SD Card"
    assert devices[0].has_retroarch is True

    # Pull test
    mirror = tmp_path / "mirror" / "retroarch"
    calls: list[str] = []

    def fake_pull_ps(script: str, timeout: int = 1800):
        calls.append(script)
        (mirror / "playlists").mkdir(parents=True, exist_ok=True)
        (mirror / "playlists" / "SNES.lpl").write_text("{}", encoding="utf-8")
        return (0, "OK\n", "")

    monkeypatch.setattr(mtp, "_run_powershell", fake_pull_ps)
    pull_sum = pull_from_mtp(devices[0], mirror, ["playlists"])
    assert pull_sum.items_transferred == 1
    assert not pull_sum.errors
    assert manifest_path_for_mirror(mirror).is_file()

    # Push test (ignores traversal, pushes valid file, updates manifest)
    (mirror / "playlists" / "SNES.lpl").write_text('{"items": []}', encoding="utf-8")
    push_sum = push_to_mtp(mirror, devices[0], ["../escape.txt", "playlists/SNES.lpl"])
    assert push_sum.items_transferred == 1
    assert not push_sum.errors
    reloaded = load_manifest(manifest_path_for_mirror(mirror))
    assert find_changed_local_files(mirror, reloaded, categories=["playlists"]) == []


def test_mtp_sync_dialog_ui_and_mirror_activation(tmp_path: Path, monkeypatch) -> None:
    _keep_app = _app()
    import retroarch_companion.ui.mtp_dialog as mtp_ui

    monkeypatch.setattr(mtp_ui, "is_mtp_supported", lambda: False)
    mirror = tmp_path / "Switch" / "retroarch"
    mirror.mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(tmp_path))

    prev_lang = get_language()
    try:
        set_language("en")
        dlg = MtpSyncDialog(cfg)
        try:
            assert not _CYRILLIC_RE.search(dlg.windowTitle())
            dlg.mirror_edit.setText(str(mirror))
            dlg._on_activate_mirror()
            assert dlg.activated_profile is not None
            assert dlg.activated_profile.platform == "switch"
            assert dlg.activated_profile.retroarch_dir == str(mirror)
        finally:
            dlg.close()
    finally:
        set_language(prev_lang)


def test_switch_profile_connection_mode_local_vs_mtp(tmp_path: Path, monkeypatch) -> None:
    _keep_app = _app()
    import retroarch_companion.ui.profiles_dialog as prof_ui
    from retroarch_companion.profile_manager import profiles_from_config
    from retroarch_companion.ui.main_window import MainWindow
    from retroarch_companion.ui.profiles_dialog import ProfilesDialog

    monkeypatch.setattr(prof_ui, "is_mtp_supported", lambda: False)
    monkeypatch.setattr(prof_ui, "PROJECT_ROOT", tmp_path)
    ra_dir = tmp_path / "ra"
    (ra_dir / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra_dir))
    dlg = ProfilesDialog(cfg)
    try:
        # Non-Switch platform (PS Classic) hides connection_combo
        psc_idx = dlg.platform_combo.findData("psc")
        dlg.platform_combo.setCurrentIndex(psc_idx)
        assert dlg.connection_combo.isHidden() is True
        assert dlg.mtp_device_widget.isHidden() is True

        # Switch platform shows connection_combo (local vs mtp)
        sw_idx = dlg.platform_combo.findData("switch")
        dlg.platform_combo.setCurrentIndex(sw_idx)
        assert dlg.connection_combo.isHidden() is False
        assert dlg.connection_combo.currentData() == "local"
        assert dlg.mtp_device_widget.isHidden() is True

        # Selecting MTP mode hides RetroArch folder/local mirror and shows MTP controls
        mtp_idx = dlg.connection_combo.findData("mtp")
        dlg.connection_combo.setCurrentIndex(mtp_idx)
        assert dlg.dir_widget.isHidden() is True
        assert dlg.mtp_device_widget.isHidden() is False
        assert dlg.mtp_subpath_edit.isHidden() is False

        st = MtpStorage("Switch", "1: SD Card", "retroarch", has_retroarch=True)
        dlg._ensure_mtp_combo_has(st)
        dlg.name_edit.setText("My Switch MTP")
        dlg._save_profile()

        saved = profiles_from_config(cfg)
        assert len(saved) == 1
        assert saved[0].platform == "switch"
        assert saved[0].connection_type == "mtp"
        assert saved[0].mtp_device == "Switch"
        assert saved[0].mtp_storage == "1: SD Card"
        assert saved[0].mtp_subpath == "retroarch"
        assert "mtp_mirrors" in Path(saved[0].retroarch_dir).parts
        assert Path(saved[0].retroarch_dir).is_dir()

        # Round-trip through AppConfig.save() -> AppConfig.load() must preserve MTP fields!
        cfg_file = tmp_path / "roundtrip_config.json"
        cfg.save(cfg_file)
        reloaded_cfg = AppConfig.load(cfg_file)
        reloaded_profiles = profiles_from_config(reloaded_cfg)
        assert len(reloaded_profiles) == 1
        assert reloaded_profiles[0].connection_type == "mtp"
        assert reloaded_profiles[0].mtp_device == "Switch"
        assert reloaded_profiles[0].mtp_storage == "1: SD Card"
        assert reloaded_profiles[0].mtp_subpath == "retroarch"
    finally:
        dlg.close()

    # MainWindow shows btn_mtp_sync, hides btn_browse, and shows MTP label instead of local mirror path
    import retroarch_companion.ui.main_window as mw_mod

    monkeypatch.setattr(mw_mod, "is_mtp_supported", lambda: False)
    cfg.active_profile = "My Switch MTP"
    win = MainWindow(config=cfg)
    try:
        assert win.btn_mtp_sync.isHidden() is False
        assert win.btn_browse.isHidden() is True
        assert win.retroarch_edit.isReadOnly() is True
        assert win.retroarch_edit.text() == "MTP: Switch / 1: SD Card / retroarch"

        win.profile_combo.setCurrentIndex(0)  # (Manual)
        assert win.btn_mtp_sync.isHidden() is True
        assert win.btn_browse.isHidden() is False
        assert win.retroarch_edit.isReadOnly() is False
    finally:
        win.close()


def test_mtp_unpulled_category_warns_and_pulled_succeeds(tmp_path: Path, monkeypatch) -> None:
    _keep_app = _app()
    from PyQt6.QtWidgets import QMessageBox
    from retroarch_companion.mtp_manager import (
        MtpSyncSummary,
        load_pulled_categories,
        record_pulled_categories,
    )
    import retroarch_companion.ui.main_window as mw_mod
    import retroarch_companion.ui.mtp_dialog as mtp_ui
    from retroarch_companion.ui.main_window import MainWindow
    from retroarch_companion.ui.profiles_dialog import ProfilesDialog

    monkeypatch.setattr(mw_mod, "is_mtp_supported", lambda: False)
    monkeypatch.setattr(mtp_ui, "is_mtp_supported", lambda: False)

    mirror = tmp_path / "Switch" / "retroarch"
    (mirror / "playlists").mkdir(parents=True)
    record_pulled_categories(mirror, ["playlists", "config"])
    assert load_pulled_categories(mirror) == {"playlists", "config"}

    cfg = AppConfig(
        retroarch_dir=str(mirror),
        device_profiles=[
            {
                "name": "Switch MTP",
                "retroarch_dir": str(mirror),
                "platform": "switch",
                "connection_type": "mtp",
                "mtp_device": "Switch",
                "mtp_storage": "1: SD Card",
                "mtp_subpath": "retroarch",
            }
        ],
        active_profile="Switch MTP",
    )

    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda _p, title, body: (warnings.append((title, body)), QMessageBox.StandardButton.Ok)[1],
    )
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda _p, _t, _b: QMessageBox.StandardButton.Ok,
    )

    win = MainWindow(config=cfg)
    try:
        # 'cheats' and 'overlays' were NOT pulled -> must warn and return False
        assert win._ensure_mtp_category_pulled("cheats", "Cheat Manager") is False
        assert win._ensure_mtp_category_pulled("overlays", "Overlays") is False
        assert len(warnings) == 2
        assert "cheats" in warnings[0][1]
        assert "overlays" in warnings[1][1]

        # 'config' WAS pulled -> allowed without warning
        assert win._ensure_mtp_category_pulled("config", "Remap Editor") is True
        assert len(warnings) == 2
    finally:
        win.close()

    # MtpSyncDialog automatically activates mirror profile after Pull completes
    dlg = MtpSyncDialog(cfg)
    try:
        dlg.mirror_edit.setText(str(mirror))
        dlg._on_sync_done(MtpSyncSummary(direction="pull", items_transferred=2, bytes_transferred=100))
        assert dlg.synced_pull is True
        assert dlg.activated_profile is not None
        assert dlg.activated_profile.connection_type == "mtp"
    finally:
        dlg.close()

    # ProfilesDialog MTP option label includes Slow/Micro SD hint in EN
    prev_lang = get_language()
    try:
        set_language("en")
        pdlg = ProfilesDialog(cfg)
        try:
            mtp_idx = pdlg.connection_combo.findData("mtp")
            assert "Slow" in pdlg.connection_combo.itemText(mtp_idx)
            assert "Micro SD" in pdlg.connection_combo.itemText(mtp_idx)
        finally:
            pdlg.close()
    finally:
        set_language(prev_lang)


def test_mtp_leave_profile_prompts_push_and_clear_cache(tmp_path: Path, monkeypatch) -> None:
    _keep_app = _app()
    from PyQt6.QtWidgets import QMessageBox
    import retroarch_companion.ui.main_window as mw_mod
    from retroarch_companion.mtp_manager import pulled_meta_path_for_mirror, record_pulled_categories
    from retroarch_companion.ui.main_window import MainWindow

    monkeypatch.setattr(mw_mod, "is_mtp_supported", lambda: False)

    mirror = tmp_path / "Switch" / "retroarch"
    (mirror / "playlists").mkdir(parents=True)
    (mirror / "playlists" / "GBA.lpl").write_text('{"items": []}', encoding="utf-8")
    record_pulled_categories(mirror, ["playlists"])

    cfg = AppConfig(
        retroarch_dir=str(mirror),
        device_profiles=[
            {
                "name": "Switch MTP",
                "retroarch_dir": str(mirror),
                "platform": "switch",
                "connection_type": "mtp",
                "mtp_device": "Switch",
                "mtp_storage": "1: SD Card",
                "mtp_subpath": "retroarch",
            }
        ],
        active_profile="Switch MTP",
    )

    win = MainWindow(config=cfg)
    try:
        # 1) Unpushed changes -> Cancel keeps MTP profile active and mirror intact
        monkeypatch.setattr(
            QMessageBox,
            "question",
            lambda *_a, **_kw: QMessageBox.StandardButton.Cancel,
        )
        win.profile_combo.setCurrentIndex(0)  # Attempt switch to (Manual)
        assert cfg.active_profile == "Switch MTP"
        assert mirror.is_dir()

        # 2) Unpushed changes -> No (skip push), then Yes (clear cache) -> mirror & metadata removed
        answers = iter([QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes])
        monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_kw: next(answers))
        win.profile_combo.setCurrentIndex(0)
        assert cfg.active_profile == ""
        assert not mirror.exists()
        assert not pulled_meta_path_for_mirror(mirror).exists()
    finally:
        win.close()


def test_mtp_rom_index_health_chd_conversion_and_playlist_panel_buttons(
    tmp_path: Path, monkeypatch
) -> None:
    _keep_app = _app()
    import subprocess as sp
    import retroarch_companion.storage_optimizer as so_mod
    from retroarch_companion.models import GameEntry, PlaylistInfo
    from retroarch_companion.mtp_manager import (
        load_mtp_rom_index,
        mtp_rom_exists,
        save_mtp_rom_index,
    )
    from retroarch_companion.playlist_manager import (
        PlaylistDocument,
        PlaylistItemRecord,
        analyze_playlist_health,
        load_playlist_document,
        save_playlist_document,
    )
    from retroarch_companion.ui.playlist_panel import PlaylistPanel

    mirror = tmp_path / "Switch" / "retroarch"
    (mirror / "playlists").mkdir(parents=True)
    storage = MtpStorage("Switch", "1: SD Card", "retroarch", has_retroarch=True)
    save_mtp_rom_index(
        mirror,
        storage,
        "/roms",
        {
            "/roms/psx/Crash (USA).cue": 120,
            "/roms/psx/Crash (USA) (Track 1).bin": 5000,
            "/roms/gba/Metroid.gba": 4096,
        },
    )

    loaded_idx = load_mtp_rom_index(mirror)
    assert loaded_idx is not None
    assert mtp_rom_exists(loaded_idx, "/roms/psx/Crash (USA).cue") is True
    assert mtp_rom_exists(loaded_idx, "/roms/psx/Missing.cue") is False

    lpl_path = mirror / "playlists" / "Sony - PlayStation.lpl"
    doc = PlaylistDocument(
        name="Sony - PlayStation",
        file_path=lpl_path,
        items=[
            PlaylistItemRecord(path="/roms/psx/Crash (USA).cue", label="Crash (USA)"),
            PlaylistItemRecord(path="/roms/psx/Missing.cue", label="Missing"),
        ],
    )
    save_playlist_document(doc)

    # Playlist health uses MTP ROM index: Crash exists, Missing is missing
    health = analyze_playlist_health(doc, mirror)
    assert health.missing_rom_indices == {1}

    # CHD scan discovers MTP .cue entry with estimated size including .bin track
    pl_info = PlaylistInfo(
        name="Sony - PlayStation",
        file_path=lpl_path,
        games=[
            GameEntry("Crash (USA)", "/roms/psx/Crash (USA).cue", "Crash (USA)", "Sony - PlayStation"),
            GameEntry("Missing", "/roms/psx/Missing.cue", "Missing", "Sony - PlayStation"),
        ],
    )
    entries = so_mod.scan_convertible_disc_images(mirror, [pl_info])
    assert len(entries) == 1
    assert entries[0].is_mtp is True
    assert entries[0].remote_cue_path == "/roms/psx/Crash (USA).cue"
    assert entries[0].total_bytes == 5120

    # Mock MTP pull/push/delete and chdman for MTP CUE/BIN -> CHD conversion
    pushed: list[tuple[str, list[str]]] = []
    deleted: list[list[str]] = []

    def fake_pull_files(_st, remote_paths, dest_dir: Path):
        out = []
        for rp in remote_paths:
            name = rp.rsplit("/", 1)[-1]
            p = dest_dir / name
            if name.endswith(".cue"):
                p.write_text('FILE "Crash (USA) (Track 1).bin" BINARY\n  TRACK 01 MODE2/2352\n', encoding="utf-8")
            else:
                p.write_bytes(b"BIN-DATA" * 10)
            out.append(p)
        return out

    def fake_push_files(_st, remote_dir: str, local_files):
        pushed.append((remote_dir, [f.name for f in local_files]))
        return len(local_files)

    def fake_delete_files(_st, remote_paths):
        deleted.append(list(remote_paths))
        return len(remote_paths)

    def fake_chdman_run(cmd, **_kwargs):
        out_idx = cmd.index("-o") + 1
        Path(cmd[out_idx]).write_bytes(b"MComprHD" + b"\x00" * 64)
        return sp.CompletedProcess(cmd, 0, stdout="Compression complete", stderr="")

    monkeypatch.setattr(so_mod, "pull_mtp_files", fake_pull_files)
    monkeypatch.setattr(so_mod, "push_mtp_files_to_dir", fake_push_files)
    monkeypatch.setattr(so_mod, "delete_mtp_files", fake_delete_files)
    monkeypatch.setattr(so_mod.subprocess, "run", fake_chdman_run)

    chd_path, chd_sz = so_mod.convert_disc_to_chd(
        entries[0],
        mirror,
        Path("chdman"),
        remove_sources=True,
    )
    assert chd_path.as_posix() == "/roms/psx/Crash (USA).chd"
    assert chd_sz == 72
    assert pushed == [("/roms/psx", ["Crash (USA).chd"])]
    assert deleted == [["/roms/psx/Crash (USA).cue", "/roms/psx/Crash (USA) (Track 1).bin"]]

    # Playlist updated to .chd and MTP ROM index updated
    updated_doc = load_playlist_document(lpl_path)
    assert updated_doc.items[0].path == "/roms/psx/Crash (USA).chd"
    updated_idx = load_mtp_rom_index(mirror)
    assert updated_idx is not None
    assert mtp_rom_exists(updated_idx, "/roms/psx/Crash (USA).chd") is True
    assert mtp_rom_exists(updated_idx, "/roms/psx/Crash (USA).cue") is False

    # PlaylistPanel disables local-ROM-only buttons in MTP mode
    cfg = AppConfig(
        retroarch_dir=str(mirror),
        device_profiles=[
            {
                "name": "Switch MTP",
                "retroarch_dir": str(mirror),
                "platform": "switch",
                "connection_type": "mtp",
                "mtp_device": "Switch",
                "mtp_storage": "1: SD Card",
                "mtp_subpath": "retroarch",
            }
        ],
        active_profile="Switch MTP",
    )
    panel = PlaylistPanel(cfg)
    try:
        panel.set_playlists([pl_info])
        panel.ensure_loaded()
        assert panel.btn_scan_dir.isEnabled() is False
        assert panel.btn_arcade_filter.isEnabled() is False
        assert panel.btn_m3u.isEnabled() is False
        assert panel.btn_add_files.isEnabled() is False
        assert panel.btn_match_rdb.isEnabled() is True
        assert panel.btn_1g1r.isEnabled() is True
    finally:
        panel.close()


def test_enable_existing_overlay_configs_updates_only_overlay_cfgs(tmp_path: Path) -> None:
    from retroarch_companion.overlay_manager import enable_existing_overlay_configs

    ra = tmp_path / "retroarch"
    mgba = ra / "config" / "mGBA"
    remaps = ra / "config" / "remaps"
    mgba.mkdir(parents=True)
    remaps.mkdir(parents=True)

    # 1) Overlay cfg missing enable/opacity -> updated
    need_fix = mgba / "Game1.cfg"
    need_fix.write_text('input_overlay = ":/overlays/GameBezels/GBA/Game1.cfg"\n', encoding="utf-8")

    # 2) Overlay cfg already enabled with opacity=1.0 -> skipped
    already_ok = mgba / "Game2.cfg"
    already_ok.write_text(
        'input_overlay = ":/overlays/GameBezels/GBA/Game2.cfg"\n'
        'input_overlay_enable = "true"\n'
        'input_overlay_opacity = "1.000000"\n',
        encoding="utf-8",
    )

    # 3) Non-overlay cfg (e.g. aspect ratio override) -> untouched
    no_ov = mgba / "Other.cfg"
    no_ov.write_text('aspect_ratio_index = "0"\n', encoding="utf-8")

    # 4) Internal remaps dir -> ignored
    (remaps / "bad.cfg").write_text('input_overlay = ":/overlays/x.cfg"\n', encoding="utf-8")

    stats = enable_existing_overlay_configs(ra)
    assert stats == {"scanned": 3, "updated": 1, "skipped": 2, "errors": 0}
    fixed_text = need_fix.read_text(encoding="utf-8")
    assert 'input_overlay_enable = "true"' in fixed_text
    assert 'input_overlay_opacity = "1.000000"' in fixed_text
    assert no_ov.read_text(encoding="utf-8") == 'aspect_ratio_index = "0"\n'

    # Idempotent second run
    stats2 = enable_existing_overlay_configs(ra)
    assert stats2["updated"] == 0
    assert stats2["skipped"] == 3


def test_switch_overlay_uses_console_absolute_path_when_configured_in_retroarch_cfg(
    tmp_path: Path,
) -> None:
    from retroarch_companion.overlay_manager import (
        enable_existing_overlay_configs,
        resolve_retroarch_ref,
    )

    ra = tmp_path / "retroarch"
    bezel_cfg = ra / "overlays" / "GameBezels" / "GBA" / "Advance Guardian Heroes (USA).cfg"
    bezel_cfg.parent.mkdir(parents=True)
    bezel_cfg.write_text('overlay0_overlay = "Advance Guardian Heroes (USA).png"\n', encoding="utf-8")
    (ra / "retroarch.cfg").write_text('overlay_directory = "/retroarch/overlays"\n', encoding="utf-8")

    # New overlay cfg writes '/retroarch/overlays/...' instead of ':/overlays/...'
    game_cfg = ra / "config" / "mGBA" / "Advance Guardian Heroes (USA).cfg"
    create_config_for_bezel(bezel_cfg, game_cfg, ra)
    txt = game_cfg.read_text(encoding="utf-8")
    assert 'input_overlay = "/retroarch/overlays/GameBezels/GBA/Advance Guardian Heroes (USA).cfg"' in txt
    assert 'input_overlay_enable = "true"' in txt
    assert 'input_overlay_opacity = "1.000000"' in txt
    assert resolve_retroarch_ref(ra, "/retroarch/overlays/GameBezels/GBA/Advance Guardian Heroes (USA).cfg") == bezel_cfg

    # Existing legacy ':/overlays/...' cfg gets rewritten to '/retroarch/overlays/...' by enable_existing_overlay_configs
    old_cfg = ra / "config" / "mGBA" / "Legacy.cfg"
    old_cfg.write_text(
        'input_overlay = ":/overlays/GameBezels/GBA/Advance Guardian Heroes (USA).cfg"\n'
        'input_overlay_enable = "true"\n'
        'input_overlay_opacity = "1.000000"\n',
        encoding="utf-8",
    )
    stats = enable_existing_overlay_configs(ra)
    assert stats["updated"] == 1
    assert 'input_overlay = "/retroarch/overlays/GameBezels/GBA/Advance Guardian Heroes (USA).cfg"' in old_cfg.read_text(encoding="utf-8")


def test_ps_vita_overlay_paths_and_app0_core_stem(tmp_path: Path) -> None:
    from retroarch_companion.overlay_manager import (
        _core_stem_from_path,
        enable_existing_overlay_configs,
        resolve_retroarch_ref,
    )

    assert _core_stem_from_path("app0:snes9x2005_libretro.self") == "snes9x2005_libretro"
    assert _core_stem_from_path("app0:/pcsx_rearmed_libretro.self") == "pcsx_rearmed_libretro"

    # Case 1: retroarch.cfg has ux0:data/retroarch/overlays (no slash after ux0:)
    vita_root = tmp_path / "ux0"
    ra = vita_root / "data" / "retroarch"
    bezel_cfg = ra / "overlays" / "GameBezels" / "SNES" / "Super Mario World (USA).cfg"
    bezel_cfg.parent.mkdir(parents=True)
    bezel_cfg.write_text('overlay0_overlay = "Super Mario World (USA).png"\n', encoding="utf-8")
    (ra / "retroarch.cfg").write_text('overlay_directory = "ux0:data/retroarch/overlays"\n', encoding="utf-8")

    game_cfg = ra / "config" / "Snes9x 2005" / "Super Mario World (USA).cfg"
    create_config_for_bezel(bezel_cfg, game_cfg, ra)
    txt = game_cfg.read_text(encoding="utf-8")
    assert 'input_overlay = "ux0:data/retroarch/overlays/GameBezels/SNES/Super Mario World (USA).cfg"' in txt
    assert 'input_overlay_enable = "true"' in txt
    assert 'input_overlay_opacity = "1.000000"' in txt
    assert (
        resolve_retroarch_ref(ra, "ux0:data/retroarch/overlays/GameBezels/SNES/Super Mario World (USA).cfg")
        == bezel_cfg
    )

    # Case 2: overlay_directory = "default" on a PS Vita directory tree (sibling app/RETROVITA)
    (vita_root / "app" / "RETROVITA").mkdir(parents=True)
    (ra / "retroarch.cfg").write_text('overlay_directory = "default"\n', encoding="utf-8")
    old_cfg = ra / "config" / "Snes9x 2005" / "Legacy.cfg"
    old_cfg.write_text(
        'input_overlay = ":/overlays/GameBezels/SNES/Super Mario World (USA).cfg"\n',
        encoding="utf-8",
    )
    stats = enable_existing_overlay_configs(ra)
    assert stats["updated"] == 1
    assert (
        'input_overlay = "ux0:data/retroarch/overlays/GameBezels/SNES/Super Mario World (USA).cfg"'
        in old_cfg.read_text(encoding="utf-8")
    )
