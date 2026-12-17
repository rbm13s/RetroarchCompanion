from pathlib import Path

from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication, QMenu, QMessageBox

from retroarch_companion.operation_history import OperationHistory
from retroarch_companion.i18n import set_language
from retroarch_companion.status_dashboard import StatusFinding
from retroarch_companion.ui.history_dialog import HistoryDialog
from retroarch_companion.ui.status_panel import StatusPanel


def test_history_context_menu_undoes_selected_entry_and_clear_button(
    tmp_path: Path, monkeypatch
) -> None:
    app = QApplication.instance() or QApplication([])
    history = OperationHistory(tmp_path / "history.json")
    first = tmp_path / "first.cfg"
    second = tmp_path / "second.cfg"
    with history.capture("First settings change", [first]):
        first.write_text("one", encoding="utf-8")
    with history.capture("Second settings change", [second]):
        second.write_text("two", encoding="utf-8")

    dialog = HistoryDialog(history)
    dialog.show()
    app.processEvents()
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *_args, **_kwargs: None)

    def trigger_first_action(menu: QMenu, *_args) -> None:
        menu.actions()[0].trigger()

    monkeypatch.setattr(QMenu, "exec", trigger_first_action)
    try:
        dialog.table.selectRow(1)
        point = dialog.table.visualItemRect(dialog.table.item(1, 0)).center()
        dialog._show_context_menu(point)
        assert not first.exists()
        assert second.read_text(encoding="utf-8") == "two"

        dialog.clear_button.click()
        assert history.entries() == []
        assert dialog.table.rowCount() == 0
    finally:
        dialog.close()


def test_history_and_status_retranslate_saved_results(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    history = OperationHistory(tmp_path / "history.json")
    target = tmp_path / "bios.bin"
    with history.capture("Import BIOS file", [target]):
        target.write_bytes(b"bios")

    set_language("ru")
    dialog = HistoryDialog(history)
    panel = StatusPanel()
    finding = StatusFinding(
        "shader", "error", "Глобальный шейдер", "Пресет {preset_name} не найден",
        "Открыть вкладку «Шейдеры» и выбрать исправный пресет",
        details_args=(("preset_name", "global.glslp"),),
    )
    try:
        set_language("en")
        dialog._refresh()
        panel._show_results([finding])
        assert dialog.table.item(0, 1).text() == "Import BIOS file"
        assert panel.table.item(0, 0).text() == "Shader"
        assert panel.table.item(0, 1).text() == "Global shader"
        assert panel.table.item(0, 2).text() == "Preset global.glslp was not found"

        set_language("ru")
        dialog._refresh()
        panel.retranslate_ui()
        assert dialog.table.item(0, 1).text() == "Импорт файла BIOS"
        assert panel.table.item(0, 1).text() == "Глобальный шейдер"
        assert panel.table.item(0, 2).text() == "Пресет global.glslp не найден"
    finally:
        dialog.close()
        panel.close()
        set_language("ru")
