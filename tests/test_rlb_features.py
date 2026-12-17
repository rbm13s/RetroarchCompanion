"""Tests for RLB-inspired features: 1G1R deduplication, M3U generator, 7z restore, device deploy, and Status quick-fixes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest


def test_1g1r_plan_and_apply_region_revision_and_beta_filtering():
    from retroarch_companion.playlist_curation import (
        OneG1ROptions,
        apply_1g1r_plan,
        plan_1g1r,
    )
    from retroarch_companion.playlist_manager import PlaylistDocument, PlaylistItemRecord

    items = [
        PlaylistItemRecord(path="/roms/Contra (Japan).nes", label="Contra (Japan)"),
        PlaylistItemRecord(path="/roms/Contra (USA).nes", label="Contra (USA)"),
        PlaylistItemRecord(path="/roms/Contra (USA) (Rev 1).nes", label="Contra (USA) (Rev 1)"),
        PlaylistItemRecord(path="/roms/Contra (USA) (Beta).nes", label="Contra (USA) (Beta)"),
        PlaylistItemRecord(path="/roms/Sonic (Europe).md", label="Sonic (Europe)"),
        PlaylistItemRecord(path="/roms/Sonic (World).md", label="Sonic (World)"),
        PlaylistItemRecord(path="/roms/OnlyBeta (USA) (Beta).nes", label="OnlyBeta (USA) (Beta)"),
        PlaylistItemRecord(path="/roms/Unique Game (USA).nes", label="Unique Game (USA)"),
        # Multi-disc entries for the same game must NOT collapse into each other in 1G1R
        PlaylistItemRecord(path="/roms/FF7 (USA) (Disc 1).chd", label="Final Fantasy VII (USA) (Disc 1)"),
        PlaylistItemRecord(path="/roms/FF7 (USA) (Disc 2).chd", label="Final Fantasy VII (USA) (Disc 2)"),
    ]

    opts = OneG1ROptions(
        region_order=("USA", "World", "Europe", "Japan"),
        prefer_higher_rev=True,
        exclude_betas=True,
    )
    plan = plan_1g1r(items, opts)

    # Contra keeps Rev 1 (idx 2), removes idx 0, 1, 3
    # Sonic keeps World (idx 5), removes idx 4
    # OnlyBeta is removed as standalone beta (idx 6)
    # Unique Game (idx 7) and FF7 Disc 1/2 (idx 8, 9) are kept!
    assert plan.kept_indices == [2, 5, 7, 8, 9]
    assert sorted(plan.removed_indices) == [0, 1, 3, 4, 6]

    doc = PlaylistDocument(
        file_path=Path("/tmp/test.lpl"),
        name="Test",
        format_kind="json",
        items=list(items),
    )
    removed = apply_1g1r_plan(doc, plan.removed_indices)
    assert len(removed) == 5
    assert [it.label for it in doc.items] == [
        "Contra (USA) (Rev 1)",
        "Sonic (World)",
        "Unique Game (USA)",
        "Final Fantasy VII (USA) (Disc 1)",
        "Final Fantasy VII (USA) (Disc 2)",
    ]


def test_multidisc_m3u_plan_and_apply(tmp_path: Path):
    from retroarch_companion.playlist_curation import apply_multidisc_m3u, plan_multidisc_m3u
    from retroarch_companion.playlist_manager import PlaylistDocument, PlaylistItemRecord

    roms = tmp_path / "psx"
    roms.mkdir()
    d1 = roms / "Metal Gear Solid (USA) (Disc 1).chd"
    d2 = roms / "Metal Gear Solid (USA) (Disc 2).chd"
    solo = roms / "Crash Bandicoot (USA).chd"
    for f in (d1, d2, solo):
        f.write_bytes(b"CHD")

    doc = PlaylistDocument(
        file_path=tmp_path / "PSX.lpl",
        name="Sony - PlayStation",
        format_kind="json",
        items=[
            PlaylistItemRecord(path=str(d2), label="Metal Gear Solid (USA) (Disc 2)", core_path="pcsx.dll"),
            PlaylistItemRecord(path=str(solo), label="Crash Bandicoot (USA)", core_path="pcsx.dll"),
            PlaylistItemRecord(path=str(d1), label="Metal Gear Solid (USA) (Disc 1)", core_path="pcsx.dll"),
        ],
    )

    groups = plan_multidisc_m3u(doc)
    assert len(groups) == 1
    grp = groups[0]
    assert grp.base_label == "Metal Gear Solid (USA)"
    assert grp.disc_numbers == (1, 2)
    assert grp.m3u_local_path == roms / "Metal Gear Solid (USA).m3u"

    written, collapsed, errors = apply_multidisc_m3u(doc, groups, write_files=True)
    assert written == 1
    assert collapsed == 1
    assert errors == []
    assert (roms / "Metal Gear Solid (USA).m3u").read_text(encoding="utf-8") == (
        "Metal Gear Solid (USA) (Disc 1).chd\nMetal Gear Solid (USA) (Disc 2).chd\n"
    )
    assert len(doc.items) == 2
    labels = {it.label for it in doc.items}
    assert labels == {"Metal Gear Solid (USA)", "Crash Bandicoot (USA)"}
    mgs = next(it for it in doc.items if it.label == "Metal Gear Solid (USA)")
    assert mgs.path.endswith("Metal Gear Solid (USA).m3u")


def test_backup_restore_inspect_safety_backup_and_traversal_guard(tmp_path: Path):
    import zipfile
    from retroarch_companion.backup_manager import inspect_7z_backup, restore_7z_backup

    archive = tmp_path / "ra_backup.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("playlists/NES.lpl", '{"version":"1.5","items":[]}')
        zf.writestr("saves/mario.srm", b"NEW-SAVE")
        zf.writestr("../escape.txt", b"EVIL")

    cats = inspect_7z_backup(archive)
    by_key = {c.key: c for c in cats}
    assert "playlists" in by_key
    assert "saves" in by_key
    # Path traversal member must never appear in inspect results
    all_members = [m for c in cats for m in c.members]
    assert "../escape.txt" not in all_members

    ra_dir = tmp_path / "retroarch"
    (ra_dir / "saves").mkdir(parents=True)
    (ra_dir / "saves" / "mario.srm").write_bytes(b"OLD-SAVE")

    summary = restore_7z_backup(
        archive,
        ra_dir,
        selected_members=all_members,
        create_safety_backup=True,
        overwrite=True,
    )
    assert summary.restored_files == 2
    assert summary.backed_up_files == 1
    assert summary.safety_backup_dir is not None
    assert (summary.safety_backup_dir / "saves" / "mario.srm").read_bytes() == b"OLD-SAVE"
    assert (ra_dir / "saves" / "mario.srm").read_bytes() == b"NEW-SAVE"
    assert (ra_dir / "playlists" / "NES.lpl").is_file()
    assert not (tmp_path / "escape.txt").exists()


def test_device_deploy_plan_execute_and_verify(tmp_path: Path):
    from retroarch_companion.deploy_manager import (
        DeployOptions,
        execute_device_deploy,
        plan_device_deploy,
    )
    from retroarch_companion.playlist_manager import load_playlist_document

    src_ra = tmp_path / "src_ra"
    dst_ra = tmp_path / "dst_ra"
    (src_ra / "playlists").mkdir(parents=True)
    (src_ra / "thumbnails" / "NES" / "Named_Boxarts").mkdir(parents=True)
    (src_ra / "system").mkdir(parents=True)

    lpl = src_ra / "playlists" / "NES.lpl"
    lpl.write_text(
        json.dumps(
            {
                "version": "1.5",
                "default_core_path": "E:\\roms\\cores\\km_fceumm_libretro.dll",
                "default_core_name": "FCEUmm",
                "items": [
                    {
                        "path": "E:\\roms\\nes\\Contra (USA).nes",
                        "label": "Contra (USA)",
                        "core_path": "E:\\roms\\cores\\km_fceumm_libretro.dll",
                        "core_name": "FCEUmm",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    # Matching thumbnail + unrelated thumbnail
    (src_ra / "thumbnails" / "NES" / "Named_Boxarts" / "Contra (USA).png").write_bytes(
        b"\x89PNG\r\n\x1a\ncontra"
    )
    (src_ra / "thumbnails" / "NES" / "Named_Boxarts" / "Other (USA).png").write_bytes(
        b"\x89PNG\r\n\x1a\nother"
    )

    opts = DeployOptions(
        source_ra_dir=src_ra,
        dest_ra_dir=dst_ra,
        playlist_files=[lpl],
        src_roms_prefix="E:/roms",
        dst_roms_prefix="ux0:/roms",
        target_cores_prefix="app0:/",
        target_core_ext="_libretro_vita.self",
        strip_km_prefix=True,
        include_thumbnails=True,
        include_overlays=False,
        include_bios=False,
    )
    plan = plan_device_deploy(opts)
    assert len(plan.playlists) == 1
    assert plan.counts_by_kind.get("thumbnail") == 1

    summary = execute_device_deploy(plan)
    assert summary.playlists_written == 1
    assert summary.files_copied == 1
    assert summary.verified_ok == 2  # 1 playlist + 1 thumbnail
    assert summary.verified_failed == 0
    assert summary.errors == []

    deployed_lpl = load_playlist_document(dst_ra / "playlists" / "NES.lpl")
    assert deployed_lpl.items[0].path == "ux0:/roms/nes/Contra (USA).nes"
    assert deployed_lpl.items[0].core_path == "app0:/fceumm_libretro_vita.self"
    assert (dst_ra / "thumbnails" / "NES" / "Named_Boxarts" / "Contra (USA).png").is_file()
    assert not (dst_ra / "thumbnails" / "NES" / "Named_Boxarts" / "Other (USA).png").exists()


def test_rlb_ui_dialogs_and_status_quick_fix_headless(tmp_path: Path):
    import sys
    from PyQt6.QtWidgets import QApplication, QPushButton
    from retroarch_companion.config import AppConfig
    from retroarch_companion.playlist_manager import PlaylistDocument, PlaylistItemRecord
    from retroarch_companion.status_dashboard import StatusFinding
    from retroarch_companion.ui.backup_dialog import RestoreBackupDialog
    from retroarch_companion.ui.curation_dialogs import MultiDiscM3uDialog, OneG1RDialog
    from retroarch_companion.ui.deploy_dialog import DeployDialog
    from retroarch_companion.ui.status_panel import StatusPanel

    _app = QApplication.instance() or QApplication(sys.argv)
    ra_dir = tmp_path / "ra"
    (ra_dir / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra_dir))

    doc = PlaylistDocument(
        file_path=ra_dir / "playlists" / "NES.lpl",
        name="NES",
        format_kind="json",
        items=[
            PlaylistItemRecord(path="/roms/Contra (USA).nes", label="Contra (USA)"),
            PlaylistItemRecord(path="/roms/Contra (Japan).nes", label="Contra (Japan)"),
        ],
    )

    d1 = OneG1RDialog(doc)
    try:
        assert d1.removed_indices() == [1]
    finally:
        d1.close()

    d2 = MultiDiscM3uDialog(doc, retroarch_dir=ra_dir)
    try:
        assert d2.selected_groups() == []
    finally:
        d2.close()

    d3 = RestoreBackupDialog(ra_dir)
    try:
        assert d3.btn_restore.isEnabled() is False
    finally:
        d3.close()

    d4 = DeployDialog(cfg)
    try:
        assert d4.btn_deploy.isEnabled() is False
    finally:
        d4.close()

    sp = StatusPanel()
    try:
        emitted: list[str] = []
        sp.action_requested.connect(emitted.append)
        sp._show_results(
            [
                StatusFinding("bios", "warning", "scph5501.bin", "Missing", "Install BIOS"),
                StatusFinding("playlists", "warning", "NES", "1 broken core", "Fix core"),
            ]
        )
        assert sp.quick_fix_widget.isHidden() is False
        row_btn = sp.table.cellWidget(0, 4)
        assert isinstance(row_btn, QPushButton)
        row_btn.click()
        assert emitted == ["bios"]
    finally:
        sp.close()


def test_switch_real_sd_layout_preset_detection_backup_and_dirs(tmp_path: Path):
    from retroarch_companion.backup_manager import (
        _categorize_archive_member,
        discover_backup_categories,
    )
    from retroarch_companion.bios_manager import resolve_system_dir
    from retroarch_companion.playlist_manager import detect_cores_path_prefix
    from retroarch_companion.profile_manager import PLATFORM_PRESETS, convert_core_path_for_platform
    from retroarch_companion.saves_manager import resolve_saves_dir, resolve_states_dir

    # 1. Switch platform preset matches real Switch SD layout
    sw = PLATFORM_PRESETS["switch"]
    assert sw["roms_prefix"] == "/roms"
    assert sw["cores_prefix"] == "/retroarch/cores"
    assert sw["core_ext"] == "_libretro_libnx.nro"
    assert (
        convert_core_path_for_platform(
            "/media/retroarch/cores/km_snes9x_libretro.so",
            str(sw["cores_prefix"]),
            str(sw["core_ext"]),
            strip_km_prefix=True,
        )
        == "/retroarch/cores/snes9x_libretro_libnx.nro"
    )

    # 2. Switch SD directory structure with cores/{savefiles,savestates,system} and *_libnx.nro
    sd_root = tmp_path / "sd"
    ra = sd_root / "retroarch"
    (sd_root / "atmosphere").mkdir(parents=True)
    (ra / "cores" / "savefiles").mkdir(parents=True)
    (ra / "cores" / "savestates").mkdir(parents=True)
    (ra / "cores" / "system").mkdir(parents=True)
    (ra / "system").mkdir(parents=True)  # empty, as on real Switch
    (ra / "cores" / "snes9x_libretro_libnx.nro").write_bytes(b"NRO")
    (ra / "cores" / "savefiles" / "game.srm").write_bytes(b"SRM")
    (ra / "cores" / "savestates" / "game.state").write_bytes(b"STATE")
    (ra / "cores" / "system" / "scph5501.bin").write_bytes(b"BIOS")

    assert detect_cores_path_prefix(ra) == "/retroarch/cores/"
    assert resolve_saves_dir(ra) == ra / "cores" / "savefiles"
    assert resolve_states_dir(ra) == ra / "cores" / "savestates"
    assert resolve_system_dir(ra) == ra / "cores" / "system"

    cats = {c.key: c for c in discover_backup_categories(ra)}
    assert "saves" in cats and "cores/savefiles" in cats["saves"].rel_paths
    assert "states" in cats and "cores/savestates" in cats["states"].rel_paths
    assert "system" in cats and "cores/system" in cats["system"].rel_paths

    assert _categorize_archive_member("cores/savefiles/game.srm")[0] == "saves"
    assert _categorize_archive_member("cores/savestates/game.state")[0] == "states"
    assert _categorize_archive_member("cores/system/scph5501.bin")[0] == "system"





