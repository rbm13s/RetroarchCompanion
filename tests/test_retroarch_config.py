from pathlib import Path

from retroarch_companion.retroarch_config import (
    SETTING_CATEGORIES,
    RetroArchConfigDocument,
    category_for_setting,
    detect_retroarch_version,
)
from retroarch_companion.operation_history import OperationHistory
from retroarch_companion.ui.retroarch_config_dialog import RetroArchConfigDialog
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication


def test_config_document_preserves_comments_unknowns_and_duplicate_keys(tmp_path: Path):
    config = tmp_path / "retroarch.cfg"
    original = (
        "# keep this comment\r\n"
        "video_driver = \"gl\"\r\n"
        "future_setting = \"leave me\"\r\n"
        "# audio_enable = false\r\n"
        "video_driver = \"vulkan\"\r\n"
        "#include \"extra.cfg\"\r\n"
    )
    config.write_bytes(original.encode())

    document = RetroArchConfigDocument.load(config)
    assert document.get_value("video_driver") == "vulkan"
    assert document.get_value("future_setting") == "leave me"
    assert document.get_value("audio_enable") is None
    document.set_value("video_driver", "gl")
    document.save()

    result = config.read_bytes().decode()
    assert result == original.replace('video_driver = "vulkan"', 'video_driver = "gl"')


def test_config_document_appends_new_setting_and_groups_unknown(tmp_path: Path):
    document = RetroArchConfigDocument.load(tmp_path / "retroarch.cfg")
    document.set_value("video_smooth", "true")
    document.set_value("unrecognized_new_option", "42")

    assert "video_smooth" in document.settings_by_category()["Video"]
    assert "unrecognized_new_option" in document.settings_by_category()["Other"]
    assert "video_smooth = \"true\"" in document.render()


def test_editing_path_preserves_windows_backslashes_and_bom(tmp_path: Path):
    path = tmp_path / "retroarch.cfg"
    path.write_bytes(b'\xef\xbb\xbfsystem_directory = "C:\\RetroArch\\system"\r\n')
    document = RetroArchConfigDocument.load(path)
    assert document.get_value("system_directory") == "C:\\RetroArch\\system"
    document.set_value("system_directory", "D:\\RetroArch\\system")
    document.save()
    assert path.read_bytes() == b'\xef\xbb\xbfsystem_directory = "D:\\RetroArch\\system"\r\n'


def test_editor_saves_setting_and_records_undo_history(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    config = tmp_path / "retroarch.cfg"
    config.write_text('video_smooth = "false"\n', encoding="utf-8")
    history = OperationHistory(tmp_path / "history.json")
    dialog = RetroArchConfigDialog(config, history)
    table, row = dialog._setting_rows["video_smooth"]
    table.item(row, 1).setCheckState(Qt.CheckState.Checked)
    dialog._save()
    assert 'video_smooth = "true"' in config.read_text(encoding="utf-8")
    assert history.entries()[0]["action"] == "Редактирование конфигурации RetroArch"
    dialog.close()


def test_editor_search_can_be_cleared_with_many_settings(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    config = tmp_path / "retroarch.cfg"
    config.write_text("".join(f'video_option_{index} = "value-{index}"\n' for index in range(1200)), encoding="utf-8")
    dialog = RetroArchConfigDialog(config, OperationHistory(tmp_path / "history.json"))
    table = dialog._tables["Video"]
    target_row = next(row for row in range(table.rowCount()) if table.item(row, 0).text() == "video_option_1199")

    dialog.search.setText("not-a-match")
    assert table.isRowHidden(target_row)
    dialog.search.clear()
    assert not table.isRowHidden(target_row)
    dialog.reject()
    assert dialog.result() == dialog.DialogCode.Rejected


def test_categories_cover_official_settings_menu_and_version_from_log(tmp_path: Path):
    expected = {
        "Drivers", "Video", "Audio", "Input", "Latency", "Core", "Configuration",
        "Saving", "Logging", "File Browser", "Frame Throttle", "Recording",
        "On-Screen Display", "User Interface", "AI Service", "Accessibility",
        "Power Management", "Achievements", "Network", "Playlists", "User",
        "Directory", "Other",
    }
    assert expected <= set(SETTING_CATEGORIES)
    assert category_for_setting("audio_latency") == "Latency"
    assert category_for_setting("input_overlay_enable") == "On-Screen Display"

    log = tmp_path / "retroarch.log"
    log.write_text("[INFO] RetroArch 1.9.0 (Git 123abc)\n", encoding="utf-8")
    version = detect_retroarch_version(tmp_path)
    assert version.version == "1.9.0"
    assert version.source == "log"


def test_detect_retroarch_version_from_ps_vita_self(tmp_path: Path):
    import zlib

    vita_ra = tmp_path / "data" / "retroarch"
    vita_ra.mkdir(parents=True)
    vita_app = tmp_path / "app" / "RETROVITA"
    vita_app.mkdir(parents=True)

    payload = b"prefix\x001.22.2\x00\x00Version: %s\x00 Nov 19 2025\n"
    compressed = b"SCE\x00" + b"\x00" * 32 + zlib.compress(payload, level=9)
    (vita_app / "2048_libretro.self").write_bytes(compressed)

    detected = detect_retroarch_version(vita_ra)
    assert detected.version == "1.22.2"
    assert detected.source == "PS Vita binary"
    assert detected.display == "RetroArch 1.22.2"


def test_detect_retroarch_version_from_switch_nro(tmp_path: Path):
    sd_root = tmp_path / "sd"
    ra_dir = sd_root / "retroarch"
    (ra_dir / "cores").mkdir(parents=True)
    switch_dir = sd_root / "switch"
    switch_dir.mkdir(parents=True)

    payload = b"\x00" * 16 + b"NRO0" + b"\x00" * 64 + b"\x001.22.1\x00\x00Version: %s\x00 Nov 15 2025\n"
    (switch_dir / "retroarch_switch.nro").write_bytes(payload)

    detected = detect_retroarch_version(ra_dir)
    assert detected.version == "1.22.1"
    assert detected.source == "Nintendo Switch binary"
    assert detected.display == "RetroArch 1.22.1"

    # Fallback to cores/*_libnx.nro when switch/retroarch_switch.nro is absent
    (switch_dir / "retroarch_switch.nro").unlink()
    (ra_dir / "cores" / "snes9x_libretro_libnx.nro").write_bytes(
        b"\x00" * 16 + b"NRO0" + b"\x001.21.0\x00\x00Version: %s\x00"
    )
    detected_core = detect_retroarch_version(ra_dir)
    assert detected_core.version == "1.21.0"
    assert detected_core.source == "Nintendo Switch binary"


def test_editor_two_pane_category_list_switches_pages_and_filters(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    config = tmp_path / "retroarch.cfg"
    config.write_text('video_driver = "gl"\nvideo_smooth = "true"\naudio_volume = "0.0"\n', encoding="utf-8")
    dialog = RetroArchConfigDialog(config, OperationHistory(tmp_path / "history.json"))
    try:
        assert dialog.minimumWidth() >= 1000
        assert dialog.category_list.count() == len(SETTING_CATEGORIES)
        assert dialog.pages.count() == len(SETTING_CATEGORIES)

        # Select "Audio" category on left list -> right stack switches to Audio page
        audio_idx = SETTING_CATEGORIES.index("Audio")
        dialog.category_list.setCurrentRow(audio_idx)
        assert dialog.pages.currentIndex() == audio_idx

        # Searching for audio_volume keeps Audio visible and hides Drivers/Video items
        dialog.search.setText("audio_volume")
        assert dialog.category_list.item(audio_idx).isHidden() is False
        assert dialog.category_list.item(SETTING_CATEGORIES.index("Drivers")).isHidden() is True

        # Clearing search restores all categories
        dialog.search.clear()
        assert dialog.category_list.item(SETTING_CATEGORIES.index("Drivers")).isHidden() is False
    finally:
        dialog.close()

