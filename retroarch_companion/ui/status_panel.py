"""Unified RetroArch health overview."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Sequence

from PyQt6.QtCore import QThread, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ..i18n import tr
from ..models import PlaylistInfo
from ..status_dashboard import StatusFinding, scan_retroarch_status
from .qt_utils import configure_resizable_table, reorder_list_inplace, stop_worker_safely

_CATEGORY_LABELS = {
    "thumbnail": "Эскизы", "rom": "Путь к ROM", "core": "Ядро",
    "bios": "BIOS", "overlay": "Оверлей", "shader": "Шейдер",
    "cleanup": "Очистка",
}


def _localized_finding(finding: StatusFinding) -> tuple[str, str, str, str]:
    return (
        tr(_CATEGORY_LABELS.get(finding.category, finding.category)),
        tr(finding.subject, **dict(finding.subject_args)),
        tr(finding.details, **dict(finding.details_args)),
        tr(finding.action),
    )


class _StatusScanWorker(QThread):
    completed = pyqtSignal(int, object)
    failed = pyqtSignal(int, str)
    progress = pyqtSignal(int, str)

    def __init__(self, root: Path, playlists: Sequence[PlaylistInfo], types: Sequence[str], gen: int = 0):
        super().__init__()
        self.root = root
        self.playlists = list(playlists)
        self.types = list(types)
        self.gen = gen

    def run(self) -> None:
        try:
            findings = scan_retroarch_status(
                self.root, self.playlists, self.types,
                progress_cb=lambda _stage, detail: self.progress.emit(self.gen, detail),
            )
            self.completed.emit(self.gen, findings)
        except Exception as exc:
            self.failed.emit(self.gen, str(exc))


class StatusPanel(QWidget):
    action_requested = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._worker: _StatusScanWorker | None = None
        self._pending_scan = False
        self._scan_gen = 0
        self._root: Path | None = None
        self._playlists: list[PlaylistInfo] = []
        self._thumbnail_types: list[str] = []
        layout = QVBoxLayout(self)
        toolbar = QHBoxLayout()
        self.summary_label = QLabel(tr("Состояние ещё не проверено"))
        toolbar.addWidget(self.summary_label, 1)
        self.scan_button = QPushButton(tr("Проверить сейчас"))
        self.scan_button.clicked.connect(self.start_scan)
        toolbar.addWidget(self.scan_button)
        self.export_button = QPushButton(tr("Экспорт отчёта…"))
        self.export_button.clicked.connect(self._export_report)
        self.export_button.setEnabled(False)
        toolbar.addWidget(self.export_button)
        layout.addLayout(toolbar)

        self.quick_fix_widget = QWidget()
        self.quick_fix_layout = QHBoxLayout(self.quick_fix_widget)
        self.quick_fix_layout.setContentsMargins(0, 0, 0, 0)
        self.quick_fix_widget.hide()
        layout.addWidget(self.quick_fix_widget)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([
            tr("Категория"), tr("Объект"), tr("Найдено"), tr("Что сделать"), tr("Действие")
        ])
        self.table.setWordWrap(True)
        self.table.setAlternatingRowColors(True)
        self.table.cellDoubleClicked.connect(self._open_selected_action)
        configure_resizable_table(self.table, on_sort=self._on_table_sorted)
        layout.addWidget(self.table, 1)
        self._findings: list[StatusFinding] = []
        self._has_results = False
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.scan_button.setText(tr("Проверить сейчас"))
        self.export_button.setText(tr("Экспорт отчёта…"))
        self.table.setHorizontalHeaderLabels([
            tr("Категория"), tr("Объект"), tr("Найдено"), tr("Что сделать"), tr("Действие")
        ])
        if self._findings:
            self._show_results(self._findings)
        elif self._has_results:
            self.summary_label.setText(tr("Проблем не найдено — состояние в порядке"))
        else:
            self.summary_label.setText(tr("Состояние ещё не проверено"))

    def set_scan_context(self, root: Path | None, playlists: Sequence[PlaylistInfo],
                         thumbnail_types: Sequence[str]) -> None:
        self._scan_gen += 1
        self._root = root
        self._playlists = list(playlists)
        self._thumbnail_types = list(thumbnail_types)

    def start_scan(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._pending_scan = True
            return
        if self._root is None:
            return
        self._scan_gen += 1
        gen = self._scan_gen
        self.scan_button.setEnabled(False)
        self.progress_bar.show()
        self.summary_label.setText(tr("Проверка RetroArch…"))
        worker = _StatusScanWorker(self._root, self._playlists, self._thumbnail_types, gen=gen)
        worker.completed.connect(self._on_worker_completed)
        worker.failed.connect(self._show_error)
        worker.progress.connect(self._show_progress)
        worker.finished.connect(self._on_scan_finished)
        self._worker = worker
        worker.start()

    def _on_worker_completed(self, gen: int, findings: list[StatusFinding]) -> None:
        if gen != self._scan_gen:
            return
        self._show_results(findings)

    def ensure_scanned(self) -> None:
        """Run the initial health scan only when the user opens this tab."""
        if self._has_results or (self._worker is not None and self._worker.isRunning()):
            return
        self.start_scan()

    def _on_scan_finished(self) -> None:
        sender = self.sender()
        if sender is not None:
            try:
                sender.deleteLater()
            except RuntimeError:
                pass
        if sender is self._worker:
            self._worker = None
        self.scan_button.setEnabled(True)
        self.progress_bar.hide()
        if self._pending_scan:
            self._pending_scan = False
            QTimer.singleShot(0, self.start_scan)

    def _show_results(self, findings: list[StatusFinding]) -> None:
        self._findings = findings
        self._has_results = True
        self.export_button.setEnabled(True)
        sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(findings))
            for row, finding in enumerate(findings):
                values = (*_localized_finding(finding), tr("Открыть"))
                for col, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setData(256, row)
                    self.table.setItem(row, col, item)
                btn = QPushButton(tr("Исправить →"))
                cat = finding.category
                btn.clicked.connect(lambda _checked=False, c=cat: self.action_requested.emit(c))
                self.table.setCellWidget(row, 4, btn)
        finally:
            self.table.setUpdatesEnabled(True)
            self.table.setSortingEnabled(sorting)
        self._rebuild_quick_fix_bar(findings)
        if findings:
            self.summary_label.setText(tr("Найдено проблем: {count}", count=len(findings)))
        else:
            self.summary_label.setText(tr("Проблем не найдено — состояние в порядке"))
        self.table.resizeColumnsToContents()

    def _on_table_sorted(self, perm: list[int]) -> None:
        reorder_list_inplace(self._findings, perm)
        for row, finding in enumerate(self._findings):
            for col in range(self.table.columnCount()):
                item = self.table.item(row, col)
                if item is not None:
                    item.setData(256, row)
            btn = QPushButton(tr("Исправить →"))
            cat = finding.category
            btn.clicked.connect(lambda _checked=False, c=cat: self.action_requested.emit(c))
            self.table.setCellWidget(row, 4, btn)

    def _rebuild_quick_fix_bar(self, findings: list[StatusFinding]) -> None:
        while self.quick_fix_layout.count():
            child = self.quick_fix_layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.deleteLater()
        if not findings:
            self.quick_fix_widget.hide()
            return
        counts: dict[str, int] = {}
        for f in findings:
            counts[f.category] = counts.get(f.category, 0) + 1
        lbl = QLabel(tr("Быстрые исправления:"))
        self.quick_fix_layout.addWidget(lbl)
        for cat, cnt in counts.items():
            title = tr(_CATEGORY_LABELS.get(cat, cat))
            btn = QPushButton(f"{title} ({cnt}) →")
            btn.clicked.connect(lambda _checked=False, c=cat: self.action_requested.emit(c))
            self.quick_fix_layout.addWidget(btn)
        self.quick_fix_layout.addStretch()
        self.quick_fix_widget.show()

    def _show_error(self, gen: int, message: str) -> None:
        if gen != self._scan_gen:
            return
        self.summary_label.setText(tr("Не удалось проверить: {error}", error=message))

    def _show_progress(self, gen: int, stage: str) -> None:
        if gen != self._scan_gen:
            return
        translated = tr({
            "thumbnails": "Эскизы", "playlists": "Плейлисты", "bios": "BIOS",
            "overlays": "Оверлеи", "shaders": "Шейдеры",
            "cleanup": "Очистка",
        }.get(stage, stage))
        self.summary_label.setText(tr("Проверка: {stage}…", stage=translated))

    def _export_report(self) -> None:
        if not self._has_results:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Экспорт отчёта состояния"), "retroarch_status.csv", "CSV (*.csv)"
        )
        if not path:
            return
        try:
            with Path(path).open("w", newline="", encoding="utf-8-sig") as stream:
                writer = csv.writer(stream)
                writer.writerow([tr("Категория"), tr("Объект"), tr("Найдено"), tr("Что сделать")])
                for finding in self._findings:
                    writer.writerow(_localized_finding(finding))
        except OSError as exc:
            self.summary_label.setText(tr("Не удалось экспортировать: {error}", error=exc))

    def _open_selected_action(self, row: int, _column: int) -> None:
        item = self.table.item(row, 0)
        idx = item.data(256) if item is not None else row
        if not isinstance(idx, int):
            idx = row
        if 0 <= idx < len(self._findings):
            self.action_requested.emit(self._findings[idx].category)

    def shutdown_worker(self) -> None:
        self._scan_gen += 1
        stop_worker_safely(self._worker, 2000)
        self._worker = None
        self.progress_bar.hide()

    def clear_results(self) -> None:
        self._scan_gen += 1
        self._findings = []
        self._has_results = False
        self.export_button.setEnabled(False)
        self.table.setRowCount(0)
        self._rebuild_quick_fix_bar([])
        self.summary_label.setText(tr("Состояние ещё не проверено"))
