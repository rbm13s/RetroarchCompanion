"""Behavioral regression tests for backend cross-platform and bug-audit fixes."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from retroarch_companion.backup_manager import create_7z_backup, find_7z_executable
from retroarch_companion.cleanup_manager import (
    find_broken_playlist_cores,
    find_orphan_game_bezels,
    find_orphan_overlay_configs,
    list_installed_cores,
    replace_playlist_core,
)
from retroarch_companion.libretro_client import PNG_MAGIC, LibretroClient
from retroarch_companion.matcher import GameMatcher, extract_path_hints, split_archive_rom_path
from retroarch_companion.models import GameEntry, PlaylistInfo
from retroarch_companion.overlay_manager import (
    BezelProjectClient,
    detect_core_dir_for_playlist,
    extract_rom_stem,
    rename_config,
    resolve_overlays_dir,
    resolve_retroarch_ref,
)
from retroarch_companion.playlist_parser import parse_playlist
from retroarch_companion.screenscraper_client import ScreenScraperClient, ScreenScraperError
from retroarch_companion.shader_manager import (
    inspect_global_shader,
    list_available_shader_presets,
    rewrite_preset_relative_paths,
)
from retroarch_companion.steamgriddb_client import SteamGridDBClient
from retroarch_companion.thumbnail_checker import check_single_game


def test_cross_platform_overlays_dir_and_ref_resolution(tmp_path: Path) -> None:
    # PC / Switch / Vita use overlays/ (plural)
    ra_pc = tmp_path / "pc_ra"
    (ra_pc / "overlays" / "GameBezels" / "SNES").mkdir(parents=True)
    assert resolve_overlays_dir(ra_pc) == ra_pc / "overlays"

    # Console absolute paths in input_overlay map back to retroarch_dir so valid bezels aren't orphans!
    (ra_pc / "config" / "Snes9x").mkdir(parents=True)
    bezel_cfg = ra_pc / "overlays" / "GameBezels" / "SNES" / "Super Metroid.cfg"
    bezel_png = ra_pc / "overlays" / "GameBezels" / "SNES" / "Super_Metroid.png"
    bezel_cfg.write_text('overlay0_overlay = "Super_Metroid.png"\n', encoding="utf-8")
    bezel_png.write_bytes(PNG_MAGIC + b"x" * 20)

    game_cfg = ra_pc / "config" / "Snes9x" / "Super Metroid.cfg"
    game_cfg.write_text(
        'input_overlay = "ux0:/data/retroarch/overlays/GameBezels/SNES/Super Metroid.cfg"\n',
        encoding="utf-8",
    )
    resolved = resolve_retroarch_ref(
        ra_pc, "/media/retroarch/overlays/GameBezels/SNES/Super Metroid.cfg"
    )
    assert resolved == bezel_cfg
    assert resolve_retroarch_ref(ra_pc, "sdmc:/retroarch/overlays/GameBezels/SNES/Super Metroid.cfg") == bezel_cfg

    # Neither Super Metroid.cfg nor Super_Metroid.png may be flagged as orphans!
    orphans = find_orphan_game_bezels(ra_pc)
    assert orphans == []


def test_detect_core_dir_respects_actual_playlist_core_and_switch_suffix(tmp_path: Path) -> None:
    (tmp_path / "config" / "PCSX-ReARMed").mkdir(parents=True)
    (tmp_path / "config" / "SwanStation").mkdir(parents=True)
    (tmp_path / "info").mkdir(parents=True)
    (tmp_path / "info" / "swanstation_libretro.info").write_text(
        'corename = "SwanStation"\n', encoding="utf-8"
    )
    lpl = tmp_path / "playlists" / "Sony - PlayStation.lpl"
    lpl.parent.mkdir(parents=True)
    lpl.write_text(
        '\ufeff{"version": "1.5", "default_core_path": "/switch/cores/swanstation_libretro_libnx.nro", "items": []}',
        encoding="utf-8",
    )
    pl = PlaylistInfo(name="Sony - PlayStation", file_path=lpl, games=[])
    assert detect_core_dir_for_playlist(tmp_path, pl) == "SwanStation"


def test_detect_core_dir_autobleem_always_pcsx_rearmed_and_info_variant_matching(tmp_path: Path) -> None:
    (tmp_path / "config" / "PCSX-ReARMed").mkdir(parents=True)
    (tmp_path / "config" / "PCSX-ReARMed NEON Xtreme").mkdir(parents=True)
    (tmp_path / "config" / "Flycast").mkdir(parents=True)
    (tmp_path / "config" / "GLupeN64 Xtreme").mkdir(parents=True)
    (tmp_path / "config" / "LowRes NX").mkdir(parents=True)
    (tmp_path / "info").mkdir(parents=True)
    (tmp_path / "playlists").mkdir(parents=True)

    (tmp_path / "info" / "km_pcsx_rearmed_neon_libretro.info").write_text(
        'corename = "PCSX ReARMed [NEON Xtreme]"\n', encoding="utf-8"
    )
    (tmp_path / "info" / "pcsx_rearmed_libretro.info").write_text(
        'corename = "PCSX ReARMed [NEON Xtreme]"\n', encoding="utf-8"
    )
    (tmp_path / "info" / "km_flycast_libretro.info").write_text(
        'corename = "Flycast Xtreme"\n', encoding="utf-8"
    )
    (tmp_path / "info" / "km_glupen64_libretro.info").write_text(
        'corename = "GLupeN64"\n', encoding="utf-8"
    )
    (tmp_path / "info" / "lowresnx_libretro.info").write_text(
        'corename = "lowresnx"\n', encoding="utf-8"
    )

    ab_lpl = tmp_path / "playlists" / "AutoBleem.lpl"
    ab_lpl.write_text(
        '{"version": "1.0", "items": [{"path": "/Games/007.chd", "label": "007", '
        '"core_path": "/media/retroarch/cores/km_pcsx_rearmed_neon_libretro.so", "core_name": "DETECT"}]}',
        encoding="utf-8",
    )
    assert detect_core_dir_for_playlist(tmp_path, PlaylistInfo(name="AutoBleem", file_path=ab_lpl, games=[])) == "PCSX-ReARMed"

    psx_lpl = tmp_path / "playlists" / "Sony - PlayStation.lpl"
    psx_lpl.write_text(
        '{"version": "1.5", "default_core_path": "/media/retroarch/cores/pcsx_rearmed_libretro.so", "items": []}',
        encoding="utf-8",
    )
    assert detect_core_dir_for_playlist(tmp_path, PlaylistInfo(name="Sony - PlayStation", file_path=psx_lpl, games=[])) == "PCSX-ReARMed"

    dc_lpl = tmp_path / "playlists" / "Sega - Dreamcast.lpl"
    dc_lpl.write_text(
        '{"version": "1.5", "default_core_path": "/media/retroarch/cores/km_flycast_libretro.so", "items": []}',
        encoding="utf-8",
    )
    assert detect_core_dir_for_playlist(tmp_path, PlaylistInfo(name="Sega - Dreamcast", file_path=dc_lpl, games=[])) == "Flycast"

    n64_lpl = tmp_path / "playlists" / "Nintendo - Nintendo 64.lpl"
    n64_lpl.write_text(
        '{"version": "1.5", "default_core_path": "/media/retroarch/cores/km_glupen64_libretro.so", "items": []}',
        encoding="utf-8",
    )
    assert detect_core_dir_for_playlist(tmp_path, PlaylistInfo(name="Nintendo - Nintendo 64", file_path=n64_lpl, games=[])) == "GLupeN64 Xtreme"

    lr_lpl = tmp_path / "playlists" / "LowRes NX.lpl"
    lr_lpl.write_text(
        '{"version": "1.5", "default_core_path": "/media/retroarch/cores/lowresnx_libretro.so", "items": []}',
        encoding="utf-8",
    )
    assert detect_core_dir_for_playlist(tmp_path, PlaylistInfo(name="LowRes NX", file_path=lr_lpl, games=[])) == "LowRes NX"


def test_shader_manager_slangp_cross_drive_and_reference(tmp_path: Path) -> None:
    ra = tmp_path / "ra"
    (ra / "config").mkdir(parents=True)
    (ra / "retroarch.cfg").write_text('video_driver = "vulkan"\n', encoding="utf-8")
    (ra / "config" / "global.slangp").write_text('#reference "../shaders/crt/fakelottes.slangp"\n', encoding="utf-8")

    st = inspect_global_shader(ra)
    assert st.video_driver == "vulkan"
    assert st.global_preset_exists is True
    assert st.global_preset_path == ra / "config" / "global.slangp"
    assert "fakelottes.slangp" in st.global_shader0

    nested = ra / "shaders" / "shaders_slang" / "handheld" / "console-border"
    nested.mkdir(parents=True)
    (nested / "gb.slangp").write_text("shaders = 1\n", encoding="utf-8")
    presets = list_available_shader_presets(ra)
    assert any(p.name == "gb.slangp" for _, p in presets)

    # Cross-drive relpath must NOT raise ValueError even if C: -> E: or ux0:/
    rewritten = rewrite_preset_relative_paths(
        '#reference "../crt.slangp"\nshader0 = "ux0:/data/retroarch/shaders/a.slang"\n',
        Path("D:/RetroArch/shaders/sub"),
        Path("E:/RetroArch/config"),
    )
    assert "ux0:/data/retroarch/shaders/a.slang" in rewritten


def test_cores_extensions_bom_lpl_and_replace_separators(tmp_path: Path) -> None:
    cores = tmp_path / "cores"
    cores.mkdir()
    for fname in ("pcsx_rearmed_libretro.so", "snes9x_libretro.dll", "flycast_libretro_libnx.nro", "gambatte.self", "mame.dylib"):
        (cores / fname).write_bytes(b"core")

    installed = list_installed_cores(tmp_path)
    assert len(installed) == 5

    # BOM + Windows backslash core path + archive # and title #
    lpl = tmp_path / "playlists" / "Test.lpl"
    lpl.parent.mkdir()
    lpl.write_bytes(
        (
            '\ufeff{"version": "1.5", "default_core_path": "C:\\\\RA\\\\cores\\\\missing.dll", '
            '"items": [{"path": "C:\\\\ROMs\\\\#1080\\\\Game #2 (USA).zip#Game #2.bin", '
            '"label": "Game #2", "core_path": "/media/cores/flycast_libretro_libnx.nro"}]}'
        ).encode("utf-8")
    )
    games = parse_playlist(lpl)
    assert len(games) == 1
    assert games[0].core_path == "/media/cores/flycast_libretro_libnx.nro"

    pl = PlaylistInfo(name="Test", file_path=lpl, games=games)
    broken = find_broken_playlist_cores(tmp_path, [pl])
    assert len(broken) == 1
    assert broken[0].missing_core_path == "C:\\RA\\cores\\missing.dll"

    updated = replace_playlist_core(lpl, "C:\\RA\\cores\\missing.dll", "snes9x_libretro.dll", "Snes9x")
    assert updated == 1
    assert '"C:\\\\RA\\\\cores\\\\snes9x_libretro.dll"' in lpl.read_text(encoding="utf-8-sig")


def test_archive_split_and_rom_titles_with_hash() -> None:
    assert split_archive_rom_path("C:/ROMs/Game #2.chd") == ("C:/ROMs/Game #2.chd", "")
    assert split_archive_rom_path("C:/ROMs/Pack.zip#Game #2.sfc") == (
        "C:/ROMs/Pack.zip",
        "Game #2.sfc",
    )
    assert extract_rom_stem("/media/Games/Game #2 (USA).chd") == "Game #2 (USA)"
    assert extract_rom_stem("/media/Pack.7z#Inner #1.sfc") == "Inner #1"

    parent, stem = extract_path_hints("ux0:/Game.iso")
    assert parent is None
    assert stem == "Game"


def test_rename_config_case_only_and_orphan_archive_protection(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "config" / "SwanStation"
    cfg_dir.mkdir(parents=True)
    src = cfg_dir / "doom (usa).cfg"
    dest = cfg_dir / "Doom (USA).cfg"
    src.write_text('input_overlay = ":/overlays/Doom.cfg"\n', encoding="utf-8")

    rename_config(src, dest)
    names_on_disk = [p.name for p in cfg_dir.iterdir()]
    assert names_on_disk == ["Doom (USA).cfg"]
    dest.unlink()

    # Outer zip stem must also be protected from orphan config cleanup
    outer_cfg = cfg_dir / "OuterPack.cfg"
    outer_cfg.write_text('input_overlay = ":/overlays/Outer.cfg"\n', encoding="utf-8")
    pl_path = tmp_path / "playlists" / "PSX.lpl"
    pl_path.parent.mkdir()
    pl_path.write_text(
        '{"default_core_path": "swanstation_libretro.so", "items": []}',
        encoding="utf-8",
    )
    (tmp_path / "info").mkdir()
    (tmp_path / "info" / "swanstation_libretro.info").write_text(
        'corename = "SwanStation"\n', encoding="utf-8"
    )
    pl = PlaylistInfo(
        name="PSX",
        file_path=pl_path,
        games=[GameEntry("Inner", "/roms/OuterPack.zip#InnerName.bin", "Inner", "PSX")],
    )
    assert find_orphan_overlay_configs(tmp_path, [pl]) == []


def test_matcher_search_no_early_cutoff_and_single_game_casefold(tmp_path: Path, monkeypatch) -> None:
    from retroarch_companion.libretro_client import RepoIndex
    import retroarch_companion.thumbnail_checker as tc

    names = [f"War Game {i}" for i in range(150)] + ["War"]
    matcher = GameMatcher(RepoIndex(repo_name="Test", snaps=set(names), all_names=sorted(names)))
    war_hits = matcher.search("War", limit=5)
    assert war_hits and war_hits[0].remote_name == "War"

    # Case-insensitive fallback in check_single_game (simulate case-sensitive FS where exact misses)
    snap_dir = tmp_path / "Test" / "Named_Snaps"
    snap_dir.mkdir(parents=True)
    (snap_dir / "warcraft.png").write_bytes(PNG_MAGIC + b"123")
    monkeypatch.setattr(tc, "_file_exists_nonempty", lambda p: False)
    st = check_single_game(tmp_path, "Test", GameEntry("Warcraft", "", "Warcraft", "Test"))
    assert st.snaps is True
    assert st.snaps_path.name == "warcraft.png"


def test_clients_auth_isolation_redaction_and_repo_isolation(tmp_path: Path) -> None:
    # SteamGridDB CDN download must NOT leak Bearer header
    sgdb = SteamGridDBClient(api_key="top-secret-key")
    captured_headers = {}

    def fake_get(url, timeout=20, headers=None, **kwargs):
        captured_headers[url] = dict(sgdb.session.headers)
        if headers:
            for k, v in headers.items():
                if v is None:
                    captured_headers[url].pop(k, None)
                else:
                    captured_headers[url][k] = v
        resp = MagicMock()
        resp.status_code = 200
        resp.content = PNG_MAGIC + b"png"
        resp.raise_for_status = MagicMock()
        return resp

    sgdb.session.get = fake_get
    sgdb.download_media_png("https://cdn2.steamgriddb.com/grid/123.png")
    assert "Authorization" not in captured_headers["https://cdn2.steamgriddb.com/grid/123.png"]

    # ScreenScraper error must redact query secrets
    import requests

    ss = ScreenScraperClient(dev_id="MYDEVID", dev_password="MYDEVPASS", user_id="U", user_password="P")
    ss.session.get = MagicMock(
        side_effect=requests.ConnectionError(
            "https://api.screenscraper.fr/api2/jeuRecherche.php?devid=MYDEVID&devpassword=MYDEVPASS&ssid=U&sspassword=P"
        )
    )
    with pytest.raises(ScreenScraperError) as ei:
        ss.search_games("Doom")
    msg = str(ei.value)
    assert "MYDEVID" not in msg
    assert "MYDEVPASS" not in msg

    # BezelProjectClient isolates repo state even when set_repo switches active repo
    bp = BezelProjectClient(cache_dir=tmp_path / "cache", repo_name="bezelproject-PSX")
    (tmp_path / "cache" / "bezelproject").mkdir(parents=True)
    (tmp_path / "cache" / "bezelproject" / "bezelproject-NES.json").write_text(
        '{"branch": "master", "entries": {"Contra (USA)": "retroarch/overlay/GameBezels/NES/Contra (USA).png"}}',
        encoding="utf-8",
    )
    bp.set_repo("bezelproject-SNES")
    assert bp.get_bezel_names(repo_name="bezelproject-NES") == ["Contra (USA)"]
    assert bp.repo_name == "bezelproject-SNES"

    # LibretroClient raw download does not leak GitHub Authorization header
    lr = LibretroClient(cache_dir=tmp_path / "lr_cache", github_token="ghp_secret")
    raw_calls = {}

    class _FakeResp:
        status_code = 200
        content = PNG_MAGIC + b"data"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self):
            pass

    def fake_lr_get(url, **kwargs):
        raw_calls[url] = kwargs.get("headers") or {}
        return _FakeResp()

    lr.session.get = fake_lr_get
    dest = tmp_path / "thumb.png"
    assert lr.download_thumbnail("Sony_-_PlayStation", "Named_Snaps", "Doom (USA)", dest) is True
    assert raw_calls[next(iter(raw_calls))].get("Authorization") is None


def test_backup_preserves_existing_archive_when_7z_fails(tmp_path: Path) -> None:
    if find_7z_executable() is None:
        pytest.skip("7z CLI not installed")
    ra = tmp_path / "ra"
    (ra / "saves").mkdir(parents=True)
    (ra / "saves" / "a.srm").write_bytes(b"data")

    dest = tmp_path / "backup.7z"
    dest.write_bytes(b"ORIGINAL_BACKUP")

    bad_7z = tmp_path / "fake7z.bat"
    bad_7z.write_text("@echo off\nexit /b 2\n", encoding="utf-8")

    with pytest.raises(RuntimeError):
        create_7z_backup(ra, ["saves"], dest, seven_zip_exe=bad_7z)

    # Old backup MUST remain intact!
    assert dest.read_bytes() == b"ORIGINAL_BACKUP"


def test_unit1_overlay_core_default_ref_cfg_rename_and_bezel_cache(tmp_path: Path, monkeypatch) -> None:
    from retroarch_companion.overlay_manager import (
        detect_core_dir_for_game,
        parse_input_overlay,
        rename_config,
        _upsert_cfg_line,
        INPUT_OVERLAY_RE,
    )

    ra = tmp_path / "ra"
    (ra / "overlays").mkdir(parents=True)
    (ra / "info").mkdir(parents=True)
    (ra / "retroarch.cfg").write_text('overlay_directory = "default"\n', encoding="utf-8")
    # "default" must NOT resolve to ra/default
    assert resolve_overlays_dir(ra) == ra / "overlays"
    # Unrelated console device paths must NOT produce malformed joined paths
    assert resolve_retroarch_ref(ra, "sdmc:/saves/a.srm") is None

    # _read_corename_from_info strips km_ prefix & detect_core_dir_for_game never returns DETECT
    (ra / "info" / "mame2003_xtreme_libretro.info").write_text(
        'corename = "MAME 2003-Xtreme"\n', encoding="utf-8"
    )
    pl = PlaylistInfo("Arcade", tmp_path / "Arcade.lpl", [])
    g_km = GameEntry("Dino", "/roms/dino.zip", "Dino", "Arcade", core_path="/cores/km_mame2003_xtreme_libretro.so", core_name="DETECT")
    assert detect_core_dir_for_game(ra, pl, g_km, "FinalBurn Neo") == "MAME 2003-Xtreme"
    g_missing_info = GameEntry("Foo", "/roms/foo.zip", "Foo", "Arcade", core_path="/cores/missing_core.so", core_name="DETECT")
    assert detect_core_dir_for_game(ra, pl, g_missing_info, "FinalBurn Neo") == "FinalBurn Neo"

    # Last-key-wins + empty input_overlay="" support
    cfg_last = tmp_path / "last_wins.cfg"
    cfg_last.write_text(
        'input_overlay = ":/overlay/first.cfg"\ninput_overlay = ""\n',
        encoding="utf-8",
    )
    assert parse_input_overlay(cfg_last) == ""
    updated = _upsert_cfg_line(cfg_last.read_text(encoding="utf-8"), INPUT_OVERLAY_RE, 'input_overlay = ":/overlay/new.cfg"')
    cfg_last.write_text(updated, encoding="utf-8")
    assert parse_input_overlay(cfg_last) == ":/overlay/new.cfg"

    # Case-only rename rollback if second replace fails
    rc_dir = tmp_path / "rc"
    rc_dir.mkdir()
    src_cfg = rc_dir / "game.cfg"
    dst_cfg = rc_dir / "Game.cfg"
    src_cfg.write_text("x = 1\n", encoding="utf-8")
    orig_replace = Path.replace

    def failing_replace(self_p: Path, target: Path) -> Path:
        if self_p.name.startswith(".ren.") and target.name == dst_cfg.name:
            raise OSError("Simulated lock on destination")
        return orig_replace(self_p, target)

    monkeypatch.setattr(Path, "replace", failing_replace)
    monkeypatch.setattr("retroarch_companion.overlay_manager.os.path.samefile", lambda a, b: True)
    with pytest.raises(OSError):
        rename_config(src_cfg, dst_cfg)
    assert src_cfg.is_file()
    assert not list(rc_dir.glob(".ren.*"))

    # BezelProjectClient search() vs match_bezel() must not poison match_index_cache
    bp = BezelProjectClient(cache_dir=tmp_path / "bp_cache", repo_name="bezelproject-MAME")
    (tmp_path / "bp_cache" / "bezelproject").mkdir(parents=True)
    (tmp_path / "bp_cache" / "bezelproject" / "bezelproject-MAME.json").write_text(
        '{"branch": "master", "entries": {"MAME-Horizontal": "retroarch/overlay/MAME-Horizontal.png", "Dino": "retroarch/overlay/GameBezels/MAME/Dino.png"}}',
        encoding="utf-8",
    )
    assert "MAME-Horizontal" in bp.search("MAME")
    hits = bp.match_bezel("MAME-Horizontal", "/roms/MAME-Horizontal.zip")
    assert all(stem != "MAME-Horizontal" for stem, _ in hits)


def test_unit1_cleanup_safety_cross_drive_and_overlay1(tmp_path: Path) -> None:
    from retroarch_companion.cleanup_manager import OrphanFileEntry, execute_cleanup

    ra = tmp_path / "ra"
    gb = ra / "overlay" / "GameBezels" / "PSX"
    cfg_dir = ra / "config" / "PCSX-ReARMed"
    gb.mkdir(parents=True)
    cfg_dir.mkdir(parents=True)

    # Content-dir override psx.cfg must be protected even though "psx" is in GENERIC_DIRS
    (cfg_dir / "psx.cfg").write_text('input_overlay = ":/overlay/GameBezels/PSX/layer1.cfg"\n', encoding="utf-8")
    (gb / "layer1.cfg").write_text(
        'overlays = 2\noverlay0_overlay = layer0.png\noverlay1_overlay = layer1.png\n', encoding="utf-8"
    )
    (gb / "layer0.png").write_bytes(PNG_MAGIC + b"0")
    (gb / "layer1.png").write_bytes(PNG_MAGIC + b"1")
    # Cross-drive ref (simulated E:\ -> ra) also protects its bezel/png
    (cfg_dir / "cross.cfg").write_text(
        'input_overlay = "E:\\retroarch\\overlay\\GameBezels\\PSX\\Cross.cfg"\n', encoding="utf-8"
    )
    (gb / "Cross.cfg").write_text("overlay0_overlay = Cross.png\n", encoding="utf-8")
    (gb / "Cross.png").write_bytes(PNG_MAGIC + b"c")

    pl = PlaylistInfo(
        name="Sony - PlayStation",
        file_path=ra / "playlists" / "psx.lpl",
        games=[GameEntry("Cross", "/media/roms/psx/cross.chd", "Cross", "Sony - PlayStation")],
    )
    assert find_orphan_overlay_configs(ra, [pl]) == []
    assert find_orphan_game_bezels(ra) == []
    # Missing cores/ dir must NOT mark playlist cores broken
    assert find_broken_playlist_cores(ra, [pl]) == []

    # Path traversal in execute_cleanup must be rejected
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    bad_entry = OrphanFileEntry("overlay_configs", "../outside.txt", outside, 4, "bad")
    count, _, errs = execute_cleanup([bad_entry], ra, tmp_path / "quarantine")
    assert count == 0 and errs and outside.is_file()


def test_unit1_cheats_chd_saves_bios_remaps_and_profiles_safety(tmp_path: Path, monkeypatch) -> None:
    import subprocess
    import threading
    from retroarch_companion.bios_manager import _normalize_rel_posix, fix_bios_case, import_bios_file
    from retroarch_companion.cheat_manager import LibretroCheatsClient, parse_cht, save_cht
    from retroarch_companion.profile_manager import convert_core_path_for_platform
    from retroarch_companion.remap_manager import copy_remap_to_stems, save_rmp
    from retroarch_companion.saves_manager import format_mtime, sync_save_items, SaveFileEntry, SaveSyncItem
    from retroarch_companion.storage_optimizer import ConvertibleDiscEntry, convert_disc_to_chd, parse_cue_referenced_files

    # 1. Native RetroArch cheat fields preserved + raw token stripped + traversal blocked + >1000 trees support
    cht = tmp_path / "game.cht"
    cht.write_text(
        'cheats = 1\n'
        'cheat0_desc = "Inf HP"\n'
        'cheat0_code = "8001"\n'
        'cheat0_enable = true\n'
        'cheat0_handler = 1\n'
        'cheat0_address = "1234"\n'
        'cheat0_value = "99"\n'
        'cheat0_memory_search_size = 3\n'
        'cheat0_cheat_type = 1\n',
        encoding="utf-8",
    )
    cf = parse_cht(cht)
    assert cf.cheats[0].extra_fields["handler"] == "1"
    assert cf.cheats[0].extra_fields["address"] == "1234"
    save_cht(cf)
    saved_txt = cht.read_text(encoding="utf-8")
    assert 'cheat0_handler = "1"' in saved_txt or "cheat0_handler = 1" in saved_txt
    assert "cheat0_address" in saved_txt and "cheat0_memory_search_size" in saved_txt

    cc = LibretroCheatsClient(cache_dir=tmp_path / "c_cache", github_token="secret_tok")
    raw_headers = {}

    def fake_cc_get(url, **kw):
        raw_headers[url] = kw.get("headers") or {}
        m = MagicMock(status_code=200, content=b"cheats = 0\n")
        m.raise_for_status = lambda: None
        return m

    cc.session.get = fake_cc_get
    cc.download_cheat_file("NES", "Mario.cht", tmp_path / "cheats")
    assert raw_headers[next(iter(raw_headers))].get("Authorization") is None
    with pytest.raises(ValueError):
        cc.download_cheat_file("NES", "../../evil.cht", tmp_path / "cheats")

    # 2. CUE/CHD traversal, overwrite guard, multi-playlist sync, cancel support
    disc_dir = tmp_path / "disc"
    disc_dir.mkdir()
    outside_bin = tmp_path / "secret.bin"
    outside_bin.write_bytes(b"SECRET")
    inside_bin = disc_dir / "track01.bin"
    inside_bin.write_bytes(b"TRACKDATA")
    cue = disc_dir / "game.cue"
    cue.write_text('FILE "../secret.bin" BINARY\nFILE "track01.bin" BINARY\n', encoding="utf-8")
    assert parse_cue_referenced_files(cue) == [inside_bin]

    ra = tmp_path / "ra_chd"
    (ra / "playlists").mkdir(parents=True)
    pl1 = ra / "playlists" / "PSX.lpl"
    pl2 = ra / "playlists" / "Favorites.lpl"
    for p in (pl1, pl2):
        p.write_text(f'{{"version":"1.5","items":[{{"path":"{cue.as_posix()}","label":"Game"}}]}}', encoding="utf-8")

    chd_exe = tmp_path / "chdman.exe"
    chd_exe.write_bytes(b"exe")
    existing_chd = disc_dir / "game.chd"
    existing_chd.write_bytes(b"EXISTING")
    entry = ConvertibleDiscEntry(pl1, "PSX", "Game", cue.as_posix(), cue, [inside_bin], 100)
    with pytest.raises(FileExistsError):
        convert_disc_to_chd(entry, ra, chd_exe, overwrite=False)

    # Cancel event terminates conversion before overwriting or deleting sources
    cancel_ev = threading.Event()
    cancel_ev.set()

    class _FakePopen:
        def __init__(self, *a, **kw):
            self.returncode = None
        def poll(self):
            return None
        def terminate(self):
            self.returncode = -15
        def wait(self, timeout=None):
            return self.returncode
        def communicate(self):
            return ("", "")

    monkeypatch.setattr("retroarch_companion.storage_optimizer.subprocess.Popen", _FakePopen)
    with pytest.raises(RuntimeError):
        convert_disc_to_chd(entry, ra, chd_exe, overwrite=True, cancel_event=cancel_ev)
    assert existing_chd.read_bytes() == b"EXISTING"

    # Successful conversion updates BOTH playlists referencing the cue
    class _OkPopen:
        def __init__(self, cmd, **kw):
            out_idx = cmd.index("-o") + 1
            Path(cmd[out_idx]).write_bytes(b"NEWCHD")
            self.returncode = 0
        def poll(self):
            return 0
        def communicate(self):
            return ("", "")

    monkeypatch.setattr("retroarch_companion.storage_optimizer.subprocess.Popen", _OkPopen)
    convert_disc_to_chd(entry, ra, chd_exe, overwrite=True, remove_sources=True)
    assert not cue.exists() and not inside_bin.exists()
    assert existing_chd.read_bytes() == b"NEWCHD"
    assert "game.chd" in pl1.read_text(encoding="utf-8")
    assert "game.chd" in pl2.read_text(encoding="utf-8")

    # 3. Saves: PSC 1970 timestamps + utime safety + traversal guard
    assert isinstance(format_mtime(0.0), str)
    assert isinstance(format_mtime(10.0), str)
    s_left = tmp_path / "s_left"
    s_right = tmp_path / "s_right"
    (s_left / "saves" / "PCSX").mkdir(parents=True)
    (s_right / "saves" / "PCSX").mkdir(parents=True)
    l_file = s_left / "saves" / "PCSX" / "g.srm"
    l_file.write_bytes(b"save")
    bad_sync = SaveSyncItem("save", "../../evil.srm", SaveFileEntry("save", "PCSX", "../../evil.srm", l_file, "g", ".srm", 4, 100.0), None, "only_left")
    copied, errs = sync_save_items([bad_sync], s_left, s_right, "left_to_right")
    assert copied == 0 and errs

    # 4. BIOS traversal & Remap traversal & Profile compound suffixes
    assert _normalize_rel_posix("../../evil.bin") == ""
    with pytest.raises(ValueError):
        import_bios_file(l_file, tmp_path / "sys", "../../evil.bin")

    remaps_dir = tmp_path / "remaps"
    (remaps_dir / "PCSX").mkdir(parents=True)
    src_rmp = remaps_dir / "PCSX" / "PCSX.rmp"
    save_rmp(src_rmp, {"input_player1_btn_b": "0"})
    assert copy_remap_to_stems(src_rmp, remaps_dir, "PCSX", ["../../outside", "sub/game", "ValidGame"]) == 1
    assert not (tmp_path / "outside.rmp").exists()
    assert (remaps_dir / "PCSX" / "ValidGame.rmp").is_file()

    assert (
        convert_core_path_for_platform(
            "/cores/flycast_libretro_android.so", "cores", ".dll"
        )
        == "cores/flycast_libretro.dll"
    )
    assert (
        convert_core_path_for_platform(
            "/cores/swanstation_libretro_libnx.nro", "cores", ".so"
        )
        == "cores/swanstation_libretro.so"
    )


def test_unit2_unit3_ui_confirmations_deferred_thumbs_and_desync(tmp_path: Path, monkeypatch) -> None:
    import os
    import time
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication, QMessageBox
    from retroarch_companion.config import AppConfig
    from retroarch_companion.profile_manager import DeviceProfile, profiles_to_config
    from retroarch_companion.ui.bios_dialog import BiosDialog
    from retroarch_companion.ui.main_window import MainWindow
    from retroarch_companion.ui.playlist_panel import PlaylistPanel
    from retroarch_companion.ui.profiles_dialog import ProfilesDialog
    from retroarch_companion.ui.saves_dialog import SavesDialog

    app = QApplication.instance() or QApplication([])

    def pump(pred, timeout_s=3.0):
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            app.processEvents()
            if pred():
                return
            time.sleep(0.01)
        app.processEvents()
        assert pred()

    # 1. ProfilesDialog: deleting activated profile clears activated_profile; editing active flags modified
    ra1 = tmp_path / "ra1"
    ra2 = tmp_path / "ra2"
    for r in (ra1, ra2):
        (r / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra1))
    profiles_to_config(
        cfg,
        [
            DeviceProfile("P1", str(ra1), "psc"),
            DeviceProfile("P2", str(ra2), "pc"),
        ],
        "P1",
    )
    monkeypatch.setattr(cfg, "save", lambda *a, **k: None)
    monkeypatch.setattr(AppConfig, "save", lambda self, *a, **k: None)
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))

    pd = ProfilesDialog(cfg)
    try:
        pd.table.selectRow(1)
        pd._activate_selected()
        assert pd.activated_profile is not None and pd.activated_profile.name == "P2"
        pd._delete_selected()
        assert pd.activated_profile is None
    finally:
        pd.close()

    # MainWindow manual retroarch_edit change resets active_profile to (Manual)
    cfg.active_profile = "P1"
    cfg.retroarch_dir = str(ra1)
    win = MainWindow(config=cfg)
    try:
        assert win.profile_combo.currentIndex() >= 1
        win.retroarch_edit.setText(str(ra2))
        win._on_retroarch_path_edited()
        assert cfg.active_profile == ""
        assert win.profile_combo.currentIndex() == 0
    finally:
        win.close()

    # 2. PlaylistPanel: move buttons disabled under filter, deferred thumb rename on discard/save
    lpl = ra1 / "playlists" / "PSX.lpl"
    lpl.write_text(
        '{"version": "1.5", "items": [{"path": "/roms/a.chd", "label": "Alpha"}, {"path": "/roms/b.chd", "label": "Beta"}]}',
        encoding="utf-8",
    )
    snap_dir = ra1 / "thumbnails" / "PSX" / "Named_Snaps"
    snap_dir.mkdir(parents=True)
    (snap_dir / "Alpha.png").write_bytes(PNG_MAGIC + b"1")
    from retroarch_companion.playlist_parser import parse_playlist
    pp = PlaylistPanel(AppConfig(retroarch_dir=str(ra1)))
    try:
        pp.set_playlists([PlaylistInfo("PSX", lpl, parse_playlist(lpl))])
        pp.table.selectRow(0)
        assert pp.btn_move_down.isEnabled() is True
        pp.search_edit.setText("Alpha")
        pp._rebuild_table()
        pp._update_controls_enabled()
        assert pp.btn_move_down.isEnabled() is False
        # Queue a deferred thumbnail rename and verify disk untouched until save
        pp._pending_thumb_renames.append(("PSX", "Alpha", "AlphaRenamed"))
        pp._mark_dirty(True)
        assert (snap_dir / "Alpha.png").is_file()
        pp._on_revert_playlist()
        assert (snap_dir / "Alpha.png").is_file()
        assert not (snap_dir / "AlphaRenamed.png").exists()
        # Now apply & save -> thumbnail renamed on save
        pp._pending_thumb_renames.append(("PSX", "Alpha", "AlphaRenamed"))
        pp._on_save_playlist()
        assert not (snap_dir / "Alpha.png").exists()
        assert (snap_dir / "AlphaRenamed.png").is_file()
    finally:
        pp.close()

    # 3. BiosDialog._fix_all_cases respects No confirmation
    (ra1 / "cores").mkdir()
    (ra1 / "info").mkdir()
    (ra1 / "system").mkdir()
    (ra1 / "cores" / "fceumm_libretro.so").write_bytes(b"c")
    (ra1 / "info" / "fceumm_libretro.info").write_text(
        'display_name = "NES"\nfirmware_count = 1\nfirmware0_path = "disksys.rom"\nfirmware0_opt = "false"\n',
        encoding="utf-8",
    )
    (ra1 / "system" / "Disksys.rom").write_bytes(b"123")
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.No))
    bd = BiosDialog(ra1, [])
    try:
        pump(lambda: bd.table.rowCount() == 1)
        bd._fix_all_cases()
        assert "Disksys.rom" in os.listdir(ra1 / "system")
    finally:
        bd.close()

    # 4. SavesDialog invalidates compared target when target_dir_edit changes
    (ra1 / "saves" / "Core").mkdir(parents=True)
    (ra2 / "saves" / "Core").mkdir(parents=True)
    (ra1 / "saves" / "Core" / "g.srm").write_bytes(b"s1")
    sd = SavesDialog(AppConfig(retroarch_dir=str(ra1)))
    try:
        sd.target_dir_edit.setText(str(ra2))
        sd._start_compare()
        pump(lambda: sd._compared_target_dir == ra2 and sd.btn_sync_newest.isEnabled())
        sd.target_dir_edit.setText(str(tmp_path / "other"))
        assert sd._compared_target_dir is None
        assert sd.btn_sync_newest.isEnabled() is False
    finally:
        sd.close()
