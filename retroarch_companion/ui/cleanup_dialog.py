"""Dialog for safe orphan file cleanup and playlist core repair."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import threading

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..cleanup_manager import (
    BrokenPlaylistCore,
    CleanupAction,
    OrphanFileEntry,
    execute_cleanup_plan,
    find_broken_playlist_cores,
    find_orphan_game_bezels,
    find_orphan_overlay_configs,
    find_orphan_thumbnails,
    list_installed_cores,
    plan_cleanup,
    replace_playlist_core,
)
from ..config import PROJECT_ROOT
from ..operation_history import OperationHistory
from ..i18n import tr
from ..models import PlaylistInfo, format_bytes
from .icons import fa_icon
from .qt_utils import (
    configure_resizable_table,
    confirm_destructive,
    reorder_list_inplace,
    stop_worker_safely,
)
from .searchable_combo import SearchableComboBox


class _CleanupScanWorker(QThread):
    progress_updated = pyqtSignal(int, int, int, str)
    finished_scan = pyqtSignal(int, object, object, object)
    scan_cancelled = pyqtSignal(int)
    error_occurred = pyqtSignal(int, str)

    def __init__(
        self,
        generation: int,
        retroarch_dir: Path,
        playlists: list[PlaylistInfo],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.retroarch_dir = retroarch_dir
        self.playlists = list(playlists)
        self._cancel_event = threading.Event()
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True
        self._cancel_event.set()

    def _is_cancelled(self) -> bool:
        return self._cancel_event.is_set() or self._cancelled or self.isInterruptionRequested()

    def _emit_stage(self, base: int, span: int, done: int, total: int, message: str) -> None:
        if self._is_cancelled():
            return
        safe_total = max(1, total)
        pct = base + int(span * min(done, safe_total) / safe_total)
        self.progress_updated.emit(self.generation, min(100, pct), 100, message)

    def run(self) -> None:
        try:
            orphans: list[OrphanFileEntry] = []
            if self._is_cancelled():
                self.scan_cancelled.emit(self.generation)
                return

            orphans.extend(
                find_orphan_thumbnails(
                    self.retroarch_dir,
                    self.playlists,
                    progress_cb=lambda d, t, name: self._emit_stage(
                        0, 20, d, t, tr("Сканирование эскизов: {name}", name=name)
                    ),
                    cancel_cb=self._is_cancelled,
                )
            )
            if self._is_cancelled():
                self.scan_cancelled.emit(self.generation)
                return

            orphans.extend(
                find_orphan_overlay_configs(
                    self.retroarch_dir,
                    self.playlists,
                    progress_cb=lambda d, t, name: self._emit_stage(
                        20, 25, d, t, tr("Сканирование конфигов оверлеев: {name}", name=name)
                    ),
                    cancel_cb=self._is_cancelled,
                )
            )
            if self._is_cancelled():
                self.scan_cancelled.emit(self.generation)
                return

            orphans.extend(
                find_orphan_game_bezels(
                    self.retroarch_dir,
                    progress_cb=lambda d, t, msg: self._emit_stage(45, 40, d, t, msg),
                    cancel_cb=self._is_cancelled,
                )
            )
            if self._is_cancelled():
                self.scan_cancelled.emit(self.generation)
                return

            broken = find_broken_playlist_cores(
                self.retroarch_dir,
                self.playlists,
                progress_cb=lambda d, t, name: self._emit_stage(
                    85, 15, d, t, tr("Проверка ядер плейлистов: {name}", name=name)
                ),
                cancel_cb=self._is_cancelled,
            )
            if self._is_cancelled():
                self.scan_cancelled.emit(self.generation)
                return

            installed = list_installed_cores(self.retroarch_dir)
            if self._is_cancelled():
                self.scan_cancelled.emit(self.generation)
                return

            self.progress_updated.emit(self.generation, 100, 100, "")
            self.finished_scan.emit(self.generation, orphans, broken, installed)
        except Exception as exc:
            if not self._is_cancelled():
                self.error_occurred.emit(self.generation, str(exc))


class _CleanupExecuteWorker(QThread):
    finished_cleanup = pyqtSignal(int, int, object, str)

    def __init__(
        self,
        plan: list[CleanupAction],
        retroarch_dir: Path,
        quarantine_dir: Path | None,
        safe: bool,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.plan = list(plan)
        self.retroarch_dir = retroarch_dir
        self.quarantine_dir = quarantine_dir
        self.safe = safe

    def run(self) -> None:
        history = OperationHistory(PROJECT_ROOT / "cache" / "operation_history.json")
        hist_err = ""
        try:
            if self.safe and self.quarantine_dir is not None:
                processed, reclaimed, errors = execute_cleanup_plan(
                    self.plan, self.retroarch_dir, self.quarantine_dir
                )
                try:
                    history.record_moves(
                        tr("Перемещение файлов очистки в карантин"),
                        [
                            (action.entry.abs_path, action.destination_path)
                            for action in self.plan
                            if action.destination_path is not None
                            and not action.entry.abs_path.exists()
                            and action.destination_path.exists()
                        ],
                    )
                except Exception as exc:
                    hist_err = str(exc)
            else:
                with history.capture(
                    tr("Удаление файлов при очистке"),
                    [action.entry.abs_path for action in self.plan if not action.issue],
                ):
                    processed, reclaimed, errors = execute_cleanup_plan(
                        self.plan, self.retroarch_dir, self.quarantine_dir
                    )
            self.finished_cleanup.emit(processed, reclaimed, errors, hist_err)
        except Exception as exc:
            self.finished_cleanup.emit(0, 0, [str(exc)], hist_err)


class _CleanupPreviewDialog(QDialog):
    """Show the exact file actions and destinations before cleanup executes."""

    def __init__(
        self,
        actions: list[CleanupAction],
        quarantine: bool,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Предпросмотр очистки"))
        self.resize(1000, 520)
        layout = QVBoxLayout(self)

        ready = [action for action in actions if not action.issue]
        total_size = sum(action.size_bytes for action in ready)
        summary_text = (
            tr(
                "Будет перемещено: {count} файлов, {size}. Проверьте назначения перед продолжением.",
                count=len(ready),
                size=format_bytes(total_size),
            )
            if quarantine
            else tr(
                "Будет удалено навсегда: {count} файлов, {size}. Это действие нельзя отменить.",
                count=len(ready),
                size=format_bytes(total_size),
            )
        )
        if len(ready) != len(actions):
            summary_text += " " + tr("Некоторые строки будут пропущены; см. результат в таблице.")
        summary = QLabel(summary_text)
        summary.setWordWrap(True)
        layout.addWidget(summary)

        self.table = QTableWidget(len(actions), 5)
        self.table.setHorizontalHeaderLabels(
            [
                tr("Исходный файл"),
                tr("Действие"),
                tr("Путь назначения"),
                tr("Размер"),
                tr("Проверка"),
            ]
        )
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(self.table, [250, 140, 320, 100, 220])
        for row, action in enumerate(actions):
            source_item = QTableWidgetItem(action.entry.rel_path)
            source_item.setToolTip(str(action.entry.abs_path))
            destination = str(action.destination_path) if action.destination_path else tr("—")
            dest_item = QTableWidgetItem(destination)
            if action.destination_path is not None:
                dest_item.setToolTip(str(action.destination_path))
            self.table.setItem(row, 0, source_item)
            self.table.setItem(
                row,
                1,
                QTableWidgetItem(tr("В карантин") if quarantine else tr("Удалить")),
            )
            self.table.setItem(row, 2, dest_item)
            self.table.setItem(row, 3, QTableWidgetItem(format_bytes(action.size_bytes)))
            self.table.setItem(
                row,
                4,
                QTableWidgetItem(action.issue or tr("Будет выполнено")),
            )
        layout.addWidget(self.table, 1)

        buttons = QDialogButtonBox(self)
        self.btn_apply = buttons.addButton(
            tr("Переместить в карантин") if quarantine else tr("Удалить навсегда"),
            QDialogButtonBox.ButtonRole.AcceptRole,
        )
        self.btn_cancel = buttons.addButton(
            tr("Отмена"), QDialogButtonBox.ButtonRole.RejectRole
        )
        self.btn_apply.setEnabled(bool(ready))
        self.btn_apply.clicked.connect(self.accept)
        self.btn_cancel.clicked.connect(self.reject)
        layout.addWidget(buttons)


class CleanupDialog(QDialog):
    """Maintenance dialog: safe orphan cleaner + broken playlist core fixer."""

    def __init__(
        self,
        retroarch_dir: Path,
        playlists: list[PlaylistInfo],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.retroarch_dir = Path(retroarch_dir)
        self.playlists = list(playlists)
        self.changed = False

        self._all_orphans: list[OrphanFileEntry] = []
        self._visible_orphans: list[OrphanFileEntry] = []
        self._broken_cores: list[BrokenPlaylistCore] = []
        self._installed_cores: list[str] = []
        self._scan_worker: _CleanupScanWorker | None = None
        self._exec_worker: _CleanupExecuteWorker | None = None
        self._scan_gen = 0
        self._pending_rescan = False
        self._stopping = False

        self.setWindowTitle(tr("Очистка неиспользуемых файлов и проверка ядер"))
        self.setWindowIcon(fa_icon("broom", "warning"))
        self.resize(960, 640)

        self._build_ui()
        self._start_scan()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_orphans_tab()
        self._build_cores_tab()

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setVisible(False)
        root.addWidget(self.progress_bar)

        bottom = QHBoxLayout()
        self.status_lbl = QLabel(tr("Сканирование..."))
        bottom.addWidget(self.status_lbl, 1)

        self.btn_cancel_scan = QPushButton(tr("Отменить"))
        self.btn_cancel_scan.setIcon(fa_icon("ban", "danger"))
        self.btn_cancel_scan.setEnabled(False)
        self.btn_cancel_scan.clicked.connect(self._cancel_scan)
        bottom.addWidget(self.btn_cancel_scan)

        self.btn_rescan = QPushButton(tr("Пересканировать"))
        self.btn_rescan.setIcon(fa_icon("arrows-rotate", "primary"))
        self.btn_rescan.clicked.connect(self._start_scan)
        bottom.addWidget(self.btn_rescan)

        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(self.accept)
        bottom.addWidget(btn_close)
        root.addLayout(bottom)

    def _build_orphans_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        top = QHBoxLayout()
        top.addWidget(QLabel(tr("Категория:")))
        self.cat_combo = SearchableComboBox()
        self.cat_combo.addItem(tr("Все категории"), "all")
        self.cat_combo.addItem(tr("Неиспользуемые эскизы (PNG)"), "thumbnails")
        self.cat_combo.addItem(tr("Неиспользуемые конфиги оверлеев (.cfg)"), "overlay_configs")
        self.cat_combo.addItem(tr("Неиспользуемые GameBezels"), "game_bezels")
        self.cat_combo.currentIndexChanged.connect(self._rebuild_orphan_table)
        top.addWidget(self.cat_combo)

        btn_all = QPushButton(tr("Выбрать все"))
        btn_all.setIcon(fa_icon("check", "success"))
        btn_all.clicked.connect(lambda: self._set_all_checked(True))
        top.addWidget(btn_all)

        btn_none = QPushButton(tr("Снять все"))
        btn_none.setIcon(fa_icon("ban", "warning"))
        btn_none.clicked.connect(lambda: self._set_all_checked(False))
        top.addWidget(btn_none)
        top.addStretch()
        layout.addLayout(top)

        self.orphan_table = QTableWidget(0, 4)
        self.orphan_table.setHorizontalHeaderLabels(
            [tr("Файл (относительный путь)"), tr("Категория"), tr("Размер"), tr("Причина")]
        )
        self.orphan_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.orphan_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.orphan_table,
            [360, 180, 100, 240],
            on_sort=lambda perm: reorder_list_inplace(self._visible_orphans, perm),
        )
        self.orphan_table.itemChanged.connect(lambda _it: self._update_orphan_summary())
        layout.addWidget(self.orphan_table, 1)

        self.orphan_summary_lbl = QLabel(
            tr("Выбрано: {sel} из {total} файлов ({size})", sel=0, total=0, size=format_bytes(0))
        )
        layout.addWidget(self.orphan_summary_lbl)

        safe_row = QHBoxLayout()
        self.chk_quarantine = QCheckBox(
            tr("Безопасный режим: переместить в карантин вместо удаления")
        )
        self.chk_quarantine.setChecked(True)
        self.chk_quarantine.stateChanged.connect(self._on_quarantine_toggled)
        safe_row.addWidget(self.chk_quarantine)

        stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        self.quarantine_edit = QLineEdit(str(PROJECT_ROOT / "quarantine" / stamp))
        safe_row.addWidget(self.quarantine_edit, 1)

        self.btn_browse_quarantine = QPushButton(tr("Папка..."))
        self.btn_browse_quarantine.setIcon(fa_icon("folder-open", "folder"))
        self.btn_browse_quarantine.clicked.connect(self._browse_quarantine)
        safe_row.addWidget(self.btn_browse_quarantine)
        layout.addLayout(safe_row)

        act_row = QHBoxLayout()
        act_row.addStretch()
        self.btn_run_cleanup = QPushButton(tr("Переместить выбранные в карантин"))
        self.btn_run_cleanup.setIcon(fa_icon("broom", "danger"))
        self.btn_run_cleanup.setEnabled(False)
        self.btn_run_cleanup.clicked.connect(self._run_cleanup)
        act_row.addWidget(self.btn_run_cleanup)
        layout.addLayout(act_row)

        self.tabs.addTab(tab, fa_icon("broom", "warning"), tr("Очистка неиспользуемых файлов"))

    def _build_cores_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        note = QLabel(
            tr(
                "Проверка ссылок на отсутствующие ядра в файлах *.lpl. "
                "После повторного сканирования игр замену можно повторить здесь одним кликом."
            )
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #aaa;")
        layout.addWidget(note)

        self.cores_table = QTableWidget(0, 4)
        self.cores_table.setHorizontalHeaderLabels(
            [
                tr("Плейлист"),
                tr("Отсутствующее ядро (core_path)"),
                tr("Затронуто записей"),
                tr("Ядро по умолчанию"),
            ]
        )
        self.cores_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.cores_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.cores_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.cores_table,
            [180, 340, 130, 220],
            on_sort=lambda perm: reorder_list_inplace(self._broken_cores, perm),
        )
        self.cores_table.itemSelectionChanged.connect(self._on_broken_core_selected)
        layout.addWidget(self.cores_table, 1)

        fix_row = QHBoxLayout()
        fix_row.addWidget(QLabel(tr("Заменить на установленное ядро:")))
        self.installed_core_combo = SearchableComboBox()
        self.installed_core_combo.setMaxVisibleItems(16)
        fix_row.addWidget(self.installed_core_combo, 1)

        self.btn_fix_core = QPushButton(tr("Заменить ядро в плейлисте"))
        self.btn_fix_core.setIcon(fa_icon("wrench", "primary"))
        self.btn_fix_core.setEnabled(False)
        self.btn_fix_core.clicked.connect(self._fix_selected_core)
        fix_row.addWidget(self.btn_fix_core)
        layout.addLayout(fix_row)

        self.tabs.addTab(tab, fa_icon("microchip", "accent"), tr("Проверка ядер плейлистов (*.lpl)"))

    def _set_scanning_state(self, scanning: bool) -> None:
        self.progress_bar.setVisible(scanning)
        self.btn_cancel_scan.setEnabled(scanning)
        self.btn_rescan.setEnabled(not scanning)
        self.btn_run_cleanup.setEnabled(not scanning and self._exec_worker is None and bool(self._selected_orphans()))
        self.btn_fix_core.setEnabled(not scanning and self._exec_worker is None and self._selected_broken_core() is not None and bool(self._installed_cores))
        if scanning:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)

    def _start_scan(self) -> None:
        if self._scan_worker is not None:
            self._pending_rescan = True
            self._scan_worker.cancel()
            return
        self._pending_rescan = False
        self._scan_gen += 1
        gen = self._scan_gen
        self._set_scanning_state(True)
        self.status_lbl.setText(tr("Поиск неиспользуемых файлов и проверка ядер..."))
        worker = _CleanupScanWorker(gen, self.retroarch_dir, self.playlists, parent=self)
        worker.progress_updated.connect(self._on_scan_progress)
        worker.finished_scan.connect(self._on_scan_finished)
        worker.scan_cancelled.connect(self._on_scan_cancelled)
        worker.error_occurred.connect(self._on_scan_error)
        worker.finished.connect(self._on_scan_worker_done)
        self._scan_worker = worker
        worker.start()

    def _cancel_scan(self) -> None:
        self._pending_rescan = False
        if self._scan_worker is not None:
            self._scan_worker.cancel()
            self.btn_cancel_scan.setEnabled(False)
            self.status_lbl.setText(tr("Отмена сканирования..."))

    def _on_scan_progress(self, gen: int, value: int, maximum: int, message: str) -> None:
        if gen != self._scan_gen:
            return
        if self.progress_bar.maximum() != maximum:
            self.progress_bar.setRange(0, maximum)
        self.progress_bar.setValue(value)
        if message:
            self.status_lbl.setText(message)

    def _on_scan_cancelled(self, gen: int) -> None:
        if gen != self._scan_gen:
            return
        self._set_scanning_state(False)
        self.status_lbl.setText(tr("Сканирование отменено"))

    def _on_scan_worker_done(self) -> None:
        if self._scan_worker is not None:
            self._scan_worker.deleteLater()
            self._scan_worker = None
        if self._pending_rescan and not self._stopping:
            self._start_scan()
        elif self.progress_bar.isVisible():
            self._set_scanning_state(False)

    def _on_scan_error(self, gen: int, msg: str) -> None:
        if gen != self._scan_gen:
            return
        self._set_scanning_state(False)
        self.status_lbl.setText(tr("Ошибка сканирования: {error}", error=msg))

    def _on_scan_finished(
        self, gen: int, orphans: object, broken_cores: object, installed_cores: object
    ) -> None:
        if gen != self._scan_gen:
            return
        self._set_scanning_state(False)
        if isinstance(orphans, list):
            self._all_orphans = orphans
            self._rebuild_orphan_table()
        if isinstance(installed_cores, list):
            self._installed_cores = installed_cores
            self.installed_core_combo.clear()
            self.installed_core_combo.addItems(installed_cores)
            idx = self.installed_core_combo.findText("pcsx_rearmed_libretro.so")
            if idx >= 0:
                self.installed_core_combo.setCurrentIndex(idx)
        if isinstance(broken_cores, list):
            self._broken_cores = broken_cores
            self._populate_cores_table()

        self.status_lbl.setText(
            tr(
                "Найдено неиспользуемых файлов: {orphans} | Битых ссылок на ядра: {cores}",
                orphans=len(self._all_orphans),
                cores=len(self._broken_cores),
            )
        )

    @staticmethod
    def _cat_label(category: str) -> str:
        mapping = {
            "thumbnails": "Эскиз (PNG)",
            "overlay_configs": "Конфиг оверлея (.cfg)",
            "game_bezels": "Оверлей (GameBezels)",
        }
        raw = mapping.get(category)
        return tr(raw) if raw else category

    def _rebuild_orphan_table(self) -> None:
        cat = str(self.cat_combo.currentData() or "all")
        visible = [
            e for e in self._all_orphans if cat == "all" or e.category == cat
        ]
        self._visible_orphans = visible
        self.orphan_table.blockSignals(True)
        self.orphan_table.setUpdatesEnabled(False)
        try:
            self.orphan_table.setRowCount(len(visible))
            for row, entry in enumerate(visible):
                f_item = QTableWidgetItem(entry.rel_path)
                f_item.setFlags(
                    Qt.ItemFlag.ItemIsUserCheckable
                    | Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                )
                f_item.setCheckState(Qt.CheckState.Unchecked)
                c_item = QTableWidgetItem(self._cat_label(entry.category))
                s_item = QTableWidgetItem(format_bytes(entry.size_bytes))
                s_item.setTextAlignment(
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                )
                r_item = QTableWidgetItem(entry.reason)
                self.orphan_table.setItem(row, 0, f_item)
                self.orphan_table.setItem(row, 1, c_item)
                self.orphan_table.setItem(row, 2, s_item)
                self.orphan_table.setItem(row, 3, r_item)
        finally:
            self.orphan_table.setUpdatesEnabled(True)
            self.orphan_table.blockSignals(False)
        self._update_orphan_summary()

    def _set_all_checked(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self.orphan_table.blockSignals(True)
        for row in range(self.orphan_table.rowCount()):
            item = self.orphan_table.item(row, 0)
            if item is not None:
                item.setCheckState(state)
        self.orphan_table.blockSignals(False)
        self._update_orphan_summary()

    def _selected_orphans(self) -> list[OrphanFileEntry]:
        selected: list[OrphanFileEntry] = []
        for row, entry in enumerate(self._visible_orphans):
            item = self.orphan_table.item(row, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                selected.append(entry)
        return selected

    def _update_orphan_summary(self) -> None:
        sel = self._selected_orphans()
        tot_bytes = sum(e.size_bytes for e in sel)
        self.orphan_summary_lbl.setText(
            tr(
                "Выбрано: {sel} из {total} файлов ({size})",
                sel=len(sel),
                total=len(self._visible_orphans),
                size=format_bytes(tot_bytes),
            )
        )
        self.btn_run_cleanup.setEnabled(bool(sel))

    def _on_quarantine_toggled(self) -> None:
        safe = self.chk_quarantine.isChecked()
        self.quarantine_edit.setEnabled(safe)
        self.btn_browse_quarantine.setEnabled(safe)
        self.btn_run_cleanup.setText(
            tr("Переместить выбранные в карантин")
            if safe
            else tr("Удалить выбранные навсегда")
        )

    def _browse_quarantine(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, tr("Папка карантина"), self.quarantine_edit.text().strip()
        )
        if chosen:
            self.quarantine_edit.setText(chosen)

    def _run_cleanup(self) -> None:
        if self._exec_worker is not None and self._exec_worker.isRunning():
            return
        sel = self._selected_orphans()
        if not sel:
            return
        safe = self.chk_quarantine.isChecked()
        q_dir: Path | None = None

        if safe:
            q_text = self.quarantine_edit.text().strip()
            if not q_text:
                QMessageBox.warning(self, tr("Нет папки"), tr("Укажите папку карантина."))
                return
            q_dir = Path(q_text)
        plan = plan_cleanup(sel, self.retroarch_dir, q_dir)
        preview = _CleanupPreviewDialog(plan, safe, self)
        if preview.exec() != QDialog.DialogCode.Accepted:
            return

        self.btn_run_cleanup.setEnabled(False)
        self.btn_rescan.setEnabled(False)
        self.btn_fix_core.setEnabled(False)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        self.status_lbl.setText(tr("Выполнение очистки..."))
        worker = _CleanupExecuteWorker(plan, self.retroarch_dir, q_dir, safe, parent=self)
        worker.finished_cleanup.connect(self._on_cleanup_finished)
        worker.finished.connect(self._on_exec_worker_done)
        self._exec_worker = worker
        worker.start()

    def _on_exec_worker_done(self) -> None:
        if self.sender() is self._exec_worker:
            self._exec_worker = None
        if self.sender() is not None:
            try:
                self.sender().deleteLater()
            except RuntimeError:
                pass
        if not self._stopping:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setVisible(False)
            self.btn_rescan.setEnabled(True)

    def _on_cleanup_finished(self, processed: int, reclaimed: int, errors_obj: object, hist_err: str) -> None:
        if self._stopping:
            return
        errors = list(errors_obj) if isinstance(errors_obj, list) else []
        if hist_err:
            errors.append(hist_err)
        if processed > 0:
            self.changed = True
        msg = tr(
            "Обработано файлов: {count} ({size}).",
            count=processed,
            size=format_bytes(reclaimed),
        )
        if errors:
            QMessageBox.warning(
                self,
                tr("Ошибки очистки"),
                msg + "\n\n" + tr("Ошибки:") + "\n" + "\n".join(str(e) for e in errors[:5]),
            )
        else:
            QMessageBox.information(self, tr("Очистка завершена"), msg)
        if self._stopping:
            return
        self._start_scan()

    def _populate_cores_table(self) -> None:
        self.cores_table.blockSignals(True)
        self.cores_table.setUpdatesEnabled(False)
        try:
            self.cores_table.setRowCount(len(self._broken_cores))
            for row, bc in enumerate(self._broken_cores):
                self.cores_table.setItem(row, 0, QTableWidgetItem(bc.playlist_name))
                self.cores_table.setItem(row, 1, QTableWidgetItem(bc.missing_core_path))
                cnt_item = QTableWidgetItem(str(bc.affected_items))
                cnt_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.cores_table.setItem(row, 2, cnt_item)
                def_item = QTableWidgetItem(
                    tr("Да") if bc.is_default_core else tr("Нет")
                )
                def_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.cores_table.setItem(row, 3, def_item)
            if self._broken_cores:
                self.cores_table.selectRow(0)
        finally:
            self.cores_table.setUpdatesEnabled(True)
            self.cores_table.blockSignals(False)
        self._on_broken_core_selected()

    def _selected_broken_core(self) -> BrokenPlaylistCore | None:
        row = self.cores_table.currentRow()
        if 0 <= row < len(self._broken_cores):
            return self._broken_cores[row]
        return None

    def _on_broken_core_selected(self) -> None:
        bc = self._selected_broken_core()
        self.btn_fix_core.setEnabled(bc is not None and bool(self._installed_cores))

    def _fix_selected_core(self) -> None:
        bc = self._selected_broken_core()
        new_core = self.installed_core_combo.currentText().strip()
        if bc is None or not new_core:
            return
        if not confirm_destructive(
            self,
            tr("Замена ядра в плейлисте"),
            tr(
                "Заменить в {playlist}:\n  {old}\n→ {new}?",
                playlist=bc.playlist_path.name,
                old=bc.missing_core_path,
                new=new_core,
            ),
        ):
            return
        history = OperationHistory(PROJECT_ROOT / "cache" / "operation_history.json")
        try:
            with history.capture(tr("Исправление ядра плейлиста"), [bc.playlist_path]):
                updated = replace_playlist_core(bc.playlist_path, bc.missing_core_path, new_core)
        except Exception as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        if updated > 0:
            self.changed = True
        QMessageBox.information(
            self,
            tr("Плейлист обновлён"),
            tr(
                "Обновлено записей в {playlist}: {count}.",
                playlist=bc.playlist_path.name,
                count=updated,
            ),
        )
        self._start_scan()

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        self._pending_rescan = False
        stop_worker_safely(self._scan_worker, timeout_ms=2000)
        self._scan_worker = None
        stop_worker_safely(self._exec_worker, timeout_ms=3000)
        self._exec_worker = None

    def done(self, result: int) -> None:
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._stop_workers()
        super().closeEvent(event)
