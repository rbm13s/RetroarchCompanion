"""Review and undo reversible application file operations."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QHBoxLayout, QMenu, QMessageBox, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from ..i18n import RU_TO_EN, tr
from ..operation_history import OperationHistory, UndoConflict
from .icons import fa_icon
from .qt_utils import configure_resizable_table

_EN_TO_RU = {translated: source for source, translated in RU_TO_EN.items()}


def _translate_stored_action(action: str) -> str:
    """Translate action labels saved under either UI language by older versions."""
    return tr(_EN_TO_RU.get(action, action))


class HistoryDialog(QDialog):
    def __init__(self, history: OperationHistory, parent=None) -> None:
        super().__init__(parent)
        self.history = history
        self.setWindowTitle(tr("История операций"))
        self.setWindowIcon(fa_icon("clock-rotate-left", "primary"))
        self.resize(850, 440)
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([
            tr("Дата"), tr("Операция"), tr("Файлов"), tr("Состояние")
        ])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.itemSelectionChanged.connect(self._update_undo_button)
        configure_resizable_table(self.table, [170, 380, 80, 140])
        layout.addWidget(self.table, 1)
        buttons = QHBoxLayout()
        self.undo_button = QPushButton(tr("Откатить выбранное действие"))
        self.undo_button.setIcon(fa_icon("rotate-left", "warning"))
        self.undo_button.clicked.connect(self._undo_selected)
        buttons.addWidget(self.undo_button)
        self.clear_button = QPushButton(tr("Очистить журнал"))
        self.clear_button.setIcon(fa_icon("trash", "danger"))
        self.clear_button.clicked.connect(self._clear_history)
        buttons.addWidget(self.clear_button)
        buttons.addStretch()
        close_button = QPushButton(tr("Закрыть"))
        close_button.clicked.connect(self.accept)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)
        self._refresh()

    def _refresh(self) -> None:
        entries = self.history.entries()
        self._displayed_entries = list(reversed(entries))
        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        selected_row = -1
        try:
            self.table.setRowCount(len(entries))
            for row, entry in enumerate(self._displayed_entries):
                undone = bool(entry.get("undone_at"))
                created = str(entry.get("created_at") or "")
                date_item = QTableWidgetItem(created.replace("T", " "))
                date_item.setData(Qt.ItemDataRole.UserRole, str(entry.get("id") or ""))
                self.table.setItem(row, 0, date_item)
                self.table.setItem(
                    row, 1, QTableWidgetItem(_translate_stored_action(str(entry.get("action") or "")))
                )
                changes = entry.get("changes")
                self.table.setItem(row, 2, QTableWidgetItem(str(len(changes) if isinstance(changes, list) else 0)))
                self.table.setItem(row, 3, QTableWidgetItem(tr("Отменено") if undone else tr("Можно отменить")))
                if selected_row < 0 and not undone:
                    selected_row = row
        finally:
            self.table.setUpdatesEnabled(True)
            self.table.blockSignals(False)
        if selected_row >= 0:
            self.table.selectRow(selected_row)
        self.clear_button.setEnabled(bool(entries))
        self._update_undo_button()

    def _selected_operation(self) -> dict[str, object] | None:
        row = self.table.currentRow()
        item = self.table.item(row, 0) if row >= 0 else None
        operation_id = str(item.data(Qt.ItemDataRole.UserRole) or "") if item else ""
        for entry in self._displayed_entries:
            if str(entry.get("id") or "") == operation_id and not entry.get("undone_at"):
                return entry
        return None

    def _update_undo_button(self) -> None:
        self.undo_button.setEnabled(self._selected_operation() is not None)

    def _show_context_menu(self, point) -> None:
        row = self.table.rowAt(point.y())
        if row < 0:
            return
        self.table.selectRow(row)
        entry = self._selected_operation()
        if entry is None:
            return
        menu = QMenu(self)
        undo_action = menu.addAction(fa_icon("rotate-left", "warning"), tr("Откатить это действие"))
        undo_action.triggered.connect(self._undo_selected)
        menu.exec(self.table.viewport().mapToGlobal(point))

    def _undo_selected(self) -> None:
        entry = self._selected_operation()
        if entry is None:
            return
        action_name = _translate_stored_action(str(entry.get("action") or ""))
        reply = QMessageBox.question(
            self, tr("Откат операции"),
            tr("Восстановить файлы до действия «{action}»?", action=action_name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            entry = self.history.undo_entry(str(entry.get("id") or ""))
        except UndoConflict as exc:
            QMessageBox.warning(self, tr("Откат невозможен"), tr(
                "Файл изменился после операции; чтобы не затереть новые данные, откат остановлен:\n{error}",
                error=exc,
            ))
        except (OSError, ValueError, LookupError) as exc:
            QMessageBox.warning(self, tr("Откат невозможен"), str(exc))
        else:
            QMessageBox.information(
                self, tr("Операция отменена"),
                tr("Восстановлено файлов: {count}", count=len(entry.get("changes", []))),
            )
        self._refresh()

    def _clear_history(self) -> None:
        reply = QMessageBox.question(
            self, tr("Очистить журнал"),
            tr("Удалить все записи и снимки для отката? Это действие нельзя отменить."),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            self.history.clear()
        except OSError as exc:
            QMessageBox.warning(self, tr("Не удалось очистить журнал"), str(exc))
        self._refresh()
