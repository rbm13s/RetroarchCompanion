"""Report dialog for missing and server-unmatched thumbnails."""

from __future__ import annotations

import csv
from pathlib import Path

from PyQt6.QtCore import QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..i18n import tr
from ..models import MissingReportEntry
from .icons import fa_icon
from .qt_utils import configure_resizable_table, reorder_list_inplace
from .searchable_combo import SearchableComboBox


class ReportDialog(QDialog):
    """Displays server-not-found entries and locally missing thumbnails with export."""

    jump_to_game = pyqtSignal(str, int)  # playlist_name, game_index

    def __init__(
        self,
        not_found_entries: list[MissingReportEntry],
        local_missing_entries: list[MissingReportEntry],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.not_found_entries = list(not_found_entries)
        self.local_missing_entries = list(local_missing_entries)
        self._filtered_not_found: list[MissingReportEntry] = []
        self._filtered_local: list[MissingReportEntry] = []
        self._tab_dirty: list[bool] = [True, True]

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(120)
        self._search_timer.timeout.connect(self._refresh_tables)

        self.setWindowTitle(tr("Отчёт по отсутствующим и ненайденным эскизам"))
        self.setWindowIcon(fa_icon("file-lines", "primary"))
        self.resize(1040, 640)
        self._build_ui()
        self._populate_filters()
        self._refresh_tables()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        # Filter bar
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel(tr("Плейлист:")))
        self.playlist_filter = SearchableComboBox()
        self.playlist_filter.currentIndexChanged.connect(self._refresh_tables)
        filter_row.addWidget(self.playlist_filter)

        filter_row.addWidget(QLabel(tr("Поиск:")))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(tr("Фильтр по названию игры или пути..."))
        self.search_edit.textChanged.connect(lambda: self._search_timer.start())
        filter_row.addWidget(self.search_edit, 1)
        root.addLayout(filter_row)

        self.tabs = QTabWidget()
        self.not_found_table = self._create_table(
            on_sort=lambda perm: reorder_list_inplace(self._filtered_not_found, perm)
        )
        self.local_table = self._create_table(
            on_sort=lambda perm: reorder_list_inplace(self._filtered_local, perm)
        )

        self.not_found_table.doubleClicked.connect(
            lambda idx: self._on_row_double_clicked(self._filtered_not_found, idx.row())
        )
        self.local_table.doubleClicked.connect(
            lambda idx: self._on_row_double_clicked(self._filtered_local, idx.row())
        )

        tab1 = QWidget()
        t1_layout = QVBoxLayout(tab1)
        t1_layout.addWidget(
            QLabel(
                tr(
                    "Игры, для которых не удалось найти или скачать эскизы во время загрузки "
                    "(двойной клик — перейти к игре):"
                )
            )
        )
        t1_layout.addWidget(self.not_found_table)

        tab2 = QWidget()
        t2_layout = QVBoxLayout(tab2)
        t2_layout.addWidget(
            QLabel(
                tr(
                    "Все игры, у которых сейчас отсутствуют локальные эскизы выбранных типов "
                    "(двойной клик — перейти к игре):"
                )
            )
        )
        t2_layout.addWidget(self.local_table)

        self.tabs.addTab(
            tab1,
            fa_icon("ban", "danger"),
            tr("Не найдено на сервере ({count})", count=len(self.not_found_entries)),
        )
        self.tabs.addTab(
            tab2,
            fa_icon("images", "warning"),
            tr("Отсутствует локально ({count})", count=len(self.local_missing_entries)),
        )
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.tabs, 1)

        btn_row = QHBoxLayout()
        btn_csv = QPushButton(tr("Экспорт в CSV..."))
        btn_csv.setIcon(fa_icon("file-export", "primary"))
        btn_csv.clicked.connect(self._export_csv)
        btn_row.addWidget(btn_csv)

        btn_txt = QPushButton(tr("Экспорт в TXT..."))
        btn_txt.setIcon(fa_icon("file-lines", "primary"))
        btn_txt.clicked.connect(self._export_txt)
        btn_row.addWidget(btn_txt)

        btn_row.addStretch()
        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        root.addLayout(btn_row)

    @staticmethod
    def _create_table(on_sort=None) -> QTableWidget:
        table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels(
            [
                tr("Плейлист"),
                tr("Игра"),
                tr("Отсутствуют"),
                tr("Причина / Предположение"),
                tr("Путь к ROM"),
            ]
        )
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(table, [150, 220, 130, 230, 240], on_sort=on_sort)
        return table

    def _populate_filters(self) -> None:
        playlists = sorted(
            {e.playlist_name for e in self.not_found_entries}
            | {e.playlist_name for e in self.local_missing_entries}
        )
        self.playlist_filter.clear()
        self.playlist_filter.addItem(tr("Все плейлисты"), "")
        for pl in playlists:
            self.playlist_filter.addItem(pl, pl)

    def _filter_entries(self, entries: list[MissingReportEntry]) -> list[MissingReportEntry]:
        pl = self.playlist_filter.currentData() or ""
        q = self.search_edit.text().strip().casefold()
        result: list[MissingReportEntry] = []
        for e in entries:
            if pl and e.playlist_name != pl:
                continue
            if q and q not in e.game_label.casefold() and q not in e.rom_path.casefold():
                continue
            result.append(e)
        return result

    def _refresh_tables(self) -> None:
        self._filtered_not_found = self._filter_entries(self.not_found_entries)
        self._filtered_local = self._filter_entries(self.local_missing_entries)
        self._tab_dirty = [True, True]
        cur = self.tabs.currentIndex()
        if cur == 0:
            self._fill_table(self.not_found_table, self._filtered_not_found)
            self._tab_dirty[0] = False
        else:
            self._fill_table(self.local_table, self._filtered_local)
            self._tab_dirty[1] = False
        self.tabs.setTabText(
            0, tr("Не найдено на сервере ({count})", count=len(self._filtered_not_found))
        )
        self.tabs.setTabText(
            1, tr("Отсутствует локально ({count})", count=len(self._filtered_local))
        )

    def _on_tab_changed(self, idx: int) -> None:
        if idx == 0 and self._tab_dirty[0]:
            self._fill_table(self.not_found_table, self._filtered_not_found)
            self._tab_dirty[0] = False
        elif idx == 1 and self._tab_dirty[1]:
            self._fill_table(self.local_table, self._filtered_local)
            self._tab_dirty[1] = False

    @staticmethod
    def _fill_table(table: QTableWidget, entries: list[MissingReportEntry]) -> None:
        table.blockSignals(True)
        table.setUpdatesEnabled(False)
        try:
            table.setRowCount(len(entries))
            for row, e in enumerate(entries):
                reason_text = e.reason
                if e.best_suggestion and e.best_suggestion not in reason_text:
                    reason_text += " | " + tr(
                        "Кандидат: {name} ({score})",
                        name=e.best_suggestion,
                        score=f"{e.best_score:.0%}",
                    )
                table.setItem(row, 0, QTableWidgetItem(e.playlist_name))
                table.setItem(row, 1, QTableWidgetItem(e.game_label))
                table.setItem(row, 2, QTableWidgetItem(", ".join(e.missing_types)))
                table.setItem(row, 3, QTableWidgetItem(reason_text))
                table.setItem(row, 4, QTableWidgetItem(e.rom_path))
        finally:
            table.setUpdatesEnabled(True)
            table.blockSignals(False)

    def _on_row_double_clicked(
        self, entries: list[MissingReportEntry], row: int
    ) -> None:
        if 0 <= row < len(entries):
            entry = entries[row]
            self.jump_to_game.emit(entry.playlist_name, entry.game_index)
            self.accept()

    def _current_entries(self) -> list[MissingReportEntry]:
        return (
            self._filtered_not_found
            if self.tabs.currentIndex() == 0
            else self._filtered_local
        )

    def _export_csv(self) -> None:
        entries = self._current_entries()
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            tr("Сохранить отчёт в CSV"),
            "retroarch_companion_missing_report.csv",
            "CSV Files (*.csv);;All Files (*)",
        )
        if not path_str:
            return
        try:
            with open(Path(path_str), "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f, delimiter=";")
                writer.writerow(
                    [
                        tr("Плейлист"),
                        tr("Игра"),
                        tr("Отсутствуют"),
                        tr("Причина"),
                        tr("Лучшее совпадение"),
                        tr("Оценка"),
                        tr("Путь к ROM"),
                    ]
                )
                for e in entries:
                    writer.writerow(
                        [
                            e.playlist_name,
                            e.game_label,
                            ", ".join(e.missing_types),
                            e.reason,
                            e.best_suggestion,
                            f"{e.best_score:.2f}" if e.best_score else "",
                            e.rom_path,
                        ]
                    )
            QMessageBox.information(
                self,
                tr("Экспорт завершён"),
                tr("Отчёт сохранён в:\n{path}", path=path_str),
            )
        except Exception as exc:
            QMessageBox.critical(self, tr("Ошибка экспорта"), str(exc))

    def _export_txt(self) -> None:
        entries = self._current_entries()
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            tr("Сохранить отчёт в TXT"),
            "retroarch_companion_missing_report.txt",
            "Text Files (*.txt);;All Files (*)",
        )
        if not path_str:
            return
        try:
            lines: list[str] = []
            for e in entries:
                sugg = (
                    " | "
                    + tr(
                        "Кандидат: {name} ({score})",
                        name=e.best_suggestion,
                        score=f"{e.best_score:.0%}",
                    )
                    if e.best_suggestion
                    else ""
                )
                lines.append(
                    f"[{e.playlist_name}] {e.game_label} | {tr('Нет')}: {', '.join(e.missing_types)} | "
                    f"{e.reason}{sugg} | ROM: {e.rom_path}"
                )
            Path(path_str).write_text("\n".join(lines), encoding="utf-8")
            QMessageBox.information(
                self,
                tr("Экспорт завершён"),
                tr("Отчёт сохранён в:\n{path}", path=path_str),
            )
        except Exception as exc:
            QMessageBox.critical(self, tr("Ошибка экспорта"), str(exc))

    def closeEvent(self, event) -> None:
        self._search_timer.stop()
        super().closeEvent(event)
