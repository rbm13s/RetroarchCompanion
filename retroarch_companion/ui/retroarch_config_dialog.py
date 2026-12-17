"""Two-pane, version-agnostic editor for retroarch.cfg."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..i18n import tr
from ..operation_history import OperationHistory
from ..retroarch_config import (
    RetroArchConfigDocument,
    SETTING_CATEGORIES,
    detect_retroarch_version,
)
from .icons import fa_icon
from .qt_utils import stop_worker_safely


class _VersionDetectWorker(QThread):
    detected = pyqtSignal(object)

    def __init__(self, retroarch_dir: Path, parent=None) -> None:
        super().__init__(parent)
        self.retroarch_dir = retroarch_dir

    def run(self) -> None:
        self.detected.emit(detect_retroarch_version(self.retroarch_dir))


class RetroArchConfigDialog(QDialog):
    def __init__(self, config_path: Path, history: OperationHistory, parent=None) -> None:
        super().__init__(parent)
        self.config_path = Path(config_path)
        self.history = history
        self._stopping = False
        self._version_worker: _VersionDetectWorker | None = None
        try:
            self.document = RetroArchConfigDocument.load(self.config_path)
            self._original_bytes = self.config_path.read_bytes() if self.config_path.is_file() else None
        except OSError:
            self.document = RetroArchConfigDocument(self.config_path, b"")
            self._original_bytes = None
        self._tables: dict[str, QTableWidget] = {}
        self._setting_rows: dict[str, tuple[QTableWidget, int]] = {}
        self._category_totals: dict[str, int] = {}

        self.setMinimumSize(1040, 700)
        self.resize(1160, 760)
        self.setWindowTitle(tr("Редактор конфигурации RetroArch"))
        self.setWindowIcon(fa_icon("sliders", "primary"))

        layout = QVBoxLayout(self)
        self.version_label = QLabel(tr("Версия: определение..."))
        self.version_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.version_label)

        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(tr("Поиск параметра или значения..."))
        self.search.textChanged.connect(self._filter_settings)
        layout.addWidget(self.search)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.category_list = QListWidget()
        self.category_list.setMinimumWidth(210)
        self.category_list.setMaximumWidth(320)
        self.category_list.setAlternatingRowColors(False)
        splitter.addWidget(self.category_list)

        self.pages = QStackedWidget()
        splitter.addWidget(self.pages)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([240, 880])
        layout.addWidget(splitter, 1)

        grouped = self.document.settings_by_category()
        for category in SETTING_CATEGORIES:
            keys = grouped[category]
            self._category_totals[category] = len(keys)

            cat_item = QListWidgetItem(f"{tr(category)} ({len(keys)})")
            cat_item.setData(Qt.ItemDataRole.UserRole, category)
            self.category_list.addItem(cat_item)

            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(6, 0, 0, 0)

            hdr = QLabel(f"<b>{tr(category)}</b> ({len(keys)})")
            page_layout.addWidget(hdr)

            table = QTableWidget(len(keys), 2)
            table.setHorizontalHeaderLabels([tr("Параметр"), tr("Значение")])
            table.setEditTriggers(
                QTableWidget.EditTrigger.DoubleClicked | QTableWidget.EditTrigger.EditKeyPressed
            )
            table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
            table.setAlternatingRowColors(True)
            table.verticalHeader().setVisible(False)
            table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
            table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
            table.horizontalHeader().setStretchLastSection(True)
            table.setColumnWidth(0, 340)
            table.setColumnWidth(1, 500)
            self._tables[category] = table
            for row, key in enumerate(keys):
                value = self.document.get_value(key) or ""
                key_item = QTableWidgetItem(key)
                key_item.setFlags(key_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                value_item = self._value_item(value)
                table.setItem(row, 0, key_item)
                table.setItem(row, 1, value_item)
                self._setting_rows[key] = (table, row)
            page_layout.addWidget(table, 1)
            if not keys:
                empty = QLabel(tr("В этой категории пока нет параметров конфигурации"))
                empty.setStyleSheet("color: #888; padding: 12px;")
                page_layout.addWidget(empty)
            self.pages.addWidget(page)

        self.category_list.currentRowChanged.connect(self._on_category_selected)
        if self.category_list.count() > 0:
            self.category_list.setCurrentRow(0)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        worker = _VersionDetectWorker(self.config_path.parent, parent=self)
        worker.detected.connect(self._on_version_detected)
        worker.finished.connect(self._on_version_worker_done)
        self._version_worker = worker
        worker.start()

    def _on_category_selected(self, row: int) -> None:
        if 0 <= row < self.pages.count():
            self.pages.setCurrentIndex(row)

    def _on_version_detected(self, version) -> None:
        if self._stopping:
            return
        self.version_label.setText(
            tr(
                "Версия: {version} (источник: {source})",
                version=version.display,
                source=version.source,
            )
        )

    def _on_version_worker_done(self) -> None:
        if self.sender() is self._version_worker:
            self._version_worker = None
        if self.sender() is not None:
            try:
                self.sender().deleteLater()
            except RuntimeError:
                pass

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        stop_worker_safely(self._version_worker, timeout_ms=1500)
        self._version_worker = None

    def done(self, result: int) -> None:
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._stop_workers()
        super().closeEvent(event)

    @staticmethod
    def _value_item(value: str) -> QTableWidgetItem:
        item = QTableWidgetItem()
        item.setData(Qt.ItemDataRole.UserRole, value)
        if value.lower() in {"true", "false"}:
            item.setFlags(
                (item.flags() & ~Qt.ItemFlag.ItemIsEditable) | Qt.ItemFlag.ItemIsUserCheckable
            )
            item.setCheckState(
                Qt.CheckState.Checked if value.lower() == "true" else Qt.CheckState.Unchecked
            )
        else:
            item.setText(value)
        return item

    def _filter_settings(self, query: str) -> None:
        needle = query.casefold().strip()
        visible_counts: dict[str, int] = {cat: 0 for cat in SETTING_CATEGORIES}

        for table in self._tables.values():
            table.setUpdatesEnabled(False)
        try:
            for category, table in self._tables.items():
                shown = 0
                for row in range(table.rowCount()):
                    key_item = table.item(row, 0)
                    value_item = table.item(row, 1)
                    key_txt = key_item.text() if key_item is not None else ""
                    if value_item is not None and (value_item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                        val_txt = "true" if value_item.checkState() == Qt.CheckState.Checked else "false"
                    else:
                        val_txt = value_item.text() if value_item is not None else ""
                    visible = not needle or needle in key_txt.casefold() or needle in val_txt.casefold()
                    table.setRowHidden(row, not visible)
                    if visible:
                        shown += 1
                visible_counts[category] = shown
        finally:
            for table in self._tables.values():
                table.setUpdatesEnabled(True)

        first_visible_row = -1
        cur_row = self.category_list.currentRow()
        cur_still_visible = False
        for idx, category in enumerate(SETTING_CATEGORIES):
            item = self.category_list.item(idx)
            if item is None:
                continue
            total = self._category_totals.get(category, 0)
            shown = visible_counts.get(category, 0)
            if needle:
                item.setText(f"{tr(category)} ({shown}/{total})")
                hidden = shown == 0
            else:
                item.setText(f"{tr(category)} ({total})")
                hidden = False
            item.setHidden(hidden)
            if not hidden:
                if first_visible_row < 0:
                    first_visible_row = idx
                if idx == cur_row:
                    cur_still_visible = True

        if not cur_still_visible and first_visible_row >= 0:
            self.category_list.setCurrentRow(first_visible_row)

    def _save(self) -> None:
        try:
            current = self.config_path.read_bytes() if self.config_path.is_file() else None
        except OSError as exc:
            QMessageBox.critical(self, tr("Не удалось сохранить"), str(exc))
            return
        if current != self._original_bytes:
            QMessageBox.warning(
                self,
                tr("Конфигурация изменилась"),
                tr("Файл был изменён во время редактирования. Перечитайте конфигурацию и повторите изменения."),
            )
            return
        try:
            for key, (table, row) in self._setting_rows.items():
                item = table.item(row, 1)
                if item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                    value = "true" if item.checkState() == Qt.CheckState.Checked else "false"
                else:
                    value = item.text()
                self.document.set_value(key, value)
            with self.history.capture(tr("Редактирование конфигурации RetroArch"), [self.config_path]):
                self.document.save()
        except ValueError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        except OSError as exc:
            QMessageBox.critical(self, tr("Не удалось сохранить"), str(exc))
            return
        self.accept()
