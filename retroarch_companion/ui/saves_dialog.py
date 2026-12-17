"""Dialog for browsing local saves/states and synchronizing between RetroArch devices."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor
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

from ..config import AppConfig, PROJECT_ROOT
from ..i18n import tr
from ..models import format_bytes
from ..profile_manager import profiles_from_config
from ..saves_manager import (
    SaveFileEntry,
    SaveSyncItem,
    compare_save_directories,
    format_mtime,
    scan_saves_and_states,
    sync_save_items,
)
from .icons import fa_icon
from .qt_utils import (
    configure_resizable_table,
    confirm_destructive,
    open_local_path,
    reorder_list_inplace,
    stop_worker_safely,
)
from .searchable_combo import SearchableComboBox


class _LocalSavesWorker(QThread):
    finished_scan = pyqtSignal(object, object, object)
    error_occurred = pyqtSignal(str)

    def __init__(self, retroarch_dir: Path, parent=None) -> None:
        super().__init__(parent)
        self.retroarch_dir = retroarch_dir

    def run(self) -> None:
        try:
            saves_dir, states_dir, entries = scan_saves_and_states(self.retroarch_dir)
            self.finished_scan.emit(saves_dir, states_dir, entries)
        except Exception as exc:
            self.error_occurred.emit(str(exc))


class _SyncCompareWorker(QThread):
    finished_compare = pyqtSignal(int, object, object)  # gen, target_dir, items
    error_occurred = pyqtSignal(int, str)

    def __init__(self, left_dir: Path, right_dir: Path, gen: int = 0, parent=None) -> None:
        super().__init__(parent)
        self.left_dir = left_dir
        self.right_dir = right_dir
        self.gen = gen

    def run(self) -> None:
        try:
            items = compare_save_directories(self.left_dir, self.right_dir)
            self.finished_compare.emit(self.gen, self.right_dir, items)
        except Exception as exc:
            self.error_occurred.emit(self.gen, str(exc))


class _SaveSyncWorker(QThread):
    finished_sync = pyqtSignal(int, object)  # copied, errors

    def __init__(
        self,
        targets: list[SaveSyncItem],
        left_dir: Path,
        right_dir: Path,
        direction: str,
        backup_dir: Path,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.targets = list(targets)
        self.left_dir = left_dir
        self.right_dir = right_dir
        self.direction = direction
        self.backup_dir = backup_dir

    def run(self) -> None:
        try:
            copied, errors = sync_save_items(
                self.targets,
                self.left_dir,
                self.right_dir,
                self.direction,
                backup_dir=self.backup_dir,
            )
            self.finished_sync.emit(copied, errors)
        except Exception as exc:
            self.finished_sync.emit(0, [str(exc)])


class SavesDialog(QDialog):
    """Browse local RetroArch saves/states and sync them with another device/profile."""

    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        self._compare_gen = 0
        self.retroarch_dir = Path(config.retroarch_dir)

        self._saves_dir = self.retroarch_dir / "saves"
        self._states_dir = self.retroarch_dir / "states"
        self._local_entries: list[SaveFileEntry] = []
        self._visible_entries: list[SaveFileEntry] = []
        self._sync_items: list[SaveSyncItem] = []
        self._compared_target_dir: Path | None = None

        self._local_worker: _LocalSavesWorker | None = None
        self._compare_worker: _SyncCompareWorker | None = None
        self._sync_worker: _SaveSyncWorker | None = None
        self._stopping = False

        self.setWindowTitle(tr("Менеджер и синхронизация сохранений (saves / states)"))
        self.setWindowIcon(fa_icon("floppy-disk", "primary"))
        self.resize(1020, 660)

        self._build_ui()
        self._start_local_scan()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_local_tab()
        self._build_sync_tab()

        bottom = QHBoxLayout()
        bottom.addStretch()
        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(self.accept)
        bottom.addWidget(btn_close)
        root.addLayout(bottom)

    def _build_local_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        top = QHBoxLayout()
        top.addWidget(QLabel(tr("Тип:")))
        self.kind_combo = SearchableComboBox()
        self.kind_combo.addItem(tr("Все"), "all")
        self.kind_combo.addItem(tr("Сохранения (saves)"), "save")
        self.kind_combo.addItem(tr("Сейвстейты (states)"), "state")
        self.kind_combo.currentIndexChanged.connect(self._rebuild_local_table)
        top.addWidget(self.kind_combo)

        top.addWidget(QLabel(tr("Ядро:")))
        self.core_combo = SearchableComboBox()
        self.core_combo.addItem(tr("Все"), "")
        self.core_combo.currentIndexChanged.connect(self._rebuild_local_table)
        top.addWidget(self.core_combo)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(tr("Поиск игры или файла..."))
        self.search_edit.textChanged.connect(self._rebuild_local_table)
        top.addWidget(self.search_edit, 1)

        btn_refresh = QPushButton(tr("Обновить"))
        btn_refresh.setIcon(fa_icon("arrows-rotate", "primary"))
        btn_refresh.clicked.connect(self._start_local_scan)
        top.addWidget(btn_refresh)
        layout.addLayout(top)

        self.local_summary_lbl = QLabel(tr("Сканирование..."))
        layout.addWidget(self.local_summary_lbl)

        self.local_table = QTableWidget(0, 5)
        self.local_table.setHorizontalHeaderLabels(
            [tr("Тип"), tr("Ядро"), tr("Файл"), tr("Размер"), tr("Изменён")]
        )
        self.local_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.local_table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.local_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.local_table,
            [90, 150, 390, 100, 150],
            on_sort=lambda perm: reorder_list_inplace(self._visible_entries, perm),
        )
        layout.addWidget(self.local_table, 1)

        btns = QHBoxLayout()
        btn_open_saves = QPushButton(tr("Открыть saves/"))
        btn_open_saves.setIcon(fa_icon("folder-open", "folder"))
        btn_open_saves.clicked.connect(lambda: self._open_dir(self._saves_dir))
        btns.addWidget(btn_open_saves)

        btn_open_states = QPushButton(tr("Открыть states/"))
        btn_open_states.setIcon(fa_icon("folder-open", "folder"))
        btn_open_states.clicked.connect(lambda: self._open_dir(self._states_dir))
        btns.addWidget(btn_open_states)

        btns.addStretch()

        self.btn_delete_local = QPushButton(tr("Удалить выбранное"))
        self.btn_delete_local.setIcon(fa_icon("trash", "danger"))
        self.btn_delete_local.clicked.connect(self._delete_selected_local)
        btns.addWidget(self.btn_delete_local)
        layout.addLayout(btns)

        self.tabs.addTab(tab, fa_icon("floppy-disk", "primary"), tr("Локальные сохранения"))

    def _build_sync_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        info = QLabel(
            tr(
                "Сравнение saves/ и states/ между текущим RetroArch и вторым устройством/профилем. "
                "Перед перезаписью существующих файлов автоматически создаётся бэкап."
            )
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Второй RetroArch:")))
        self.target_profile_combo = SearchableComboBox()
        for prof in profiles_from_config(self.config):
            if prof.retroarch_dir:
                self.target_profile_combo.addItem(
                    f"{prof.name} ({prof.retroarch_dir})", prof.retroarch_dir
                )
        self.target_profile_combo.currentIndexChanged.connect(self._on_target_combo_changed)
        row.addWidget(self.target_profile_combo, 1)

        self.target_dir_edit = QLineEdit()
        if self.target_profile_combo.count() > 0:
            self.target_dir_edit.setText(str(self.target_profile_combo.currentData() or ""))
        self.target_dir_edit.textChanged.connect(self._invalidate_comparison)
        row.addWidget(self.target_dir_edit, 1)

        btn_browse = QPushButton(tr("Обзор..."))
        btn_browse.setIcon(fa_icon("folder-open", "folder"))
        btn_browse.clicked.connect(self._browse_target_dir)
        row.addWidget(btn_browse)

        self.btn_compare = QPushButton(tr("Сравнить"))
        self.btn_compare.setIcon(fa_icon("magnifying-glass", "primary"))
        self.btn_compare.clicked.connect(self._start_compare)
        row.addWidget(self.btn_compare)
        layout.addLayout(row)

        self.sync_summary_lbl = QLabel(tr("Выберите вторую папку RetroArch и нажмите «Сравнить»."))
        layout.addWidget(self.sync_summary_lbl)

        self.sync_table = QTableWidget(0, 5)
        self.sync_table.setHorizontalHeaderLabels(
            [tr("Статус"), tr("Тип"), tr("Файл"), tr("Текущий"), tr("Второй")]
        )
        self.sync_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.sync_table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.sync_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.sync_table,
            [140, 85, 360, 150, 150],
            on_sort=lambda perm: reorder_list_inplace(self._sync_items, perm),
        )
        layout.addWidget(self.sync_table, 1)

        act_row = QHBoxLayout()
        self.btn_sync_newest = QPushButton(tr("Синхронизировать новейшие (с бэкапом)"))
        self.btn_sync_newest.setIcon(fa_icon("arrows-left-right", "success"))
        self.btn_sync_newest.setEnabled(False)
        self.btn_sync_newest.clicked.connect(lambda: self._run_sync("newest"))
        act_row.addWidget(self.btn_sync_newest)

        self.btn_sync_ltr = QPushButton(tr("Скопировать туда →"))
        self.btn_sync_ltr.setIcon(fa_icon("arrow-right", "primary"))
        self.btn_sync_ltr.setEnabled(False)
        self.btn_sync_ltr.clicked.connect(lambda: self._run_sync("left_to_right"))
        act_row.addWidget(self.btn_sync_ltr)

        self.btn_sync_rtl = QPushButton(tr("← Скопировать сюда"))
        self.btn_sync_rtl.setIcon(fa_icon("arrow-left", "primary"))
        self.btn_sync_rtl.setEnabled(False)
        self.btn_sync_rtl.clicked.connect(lambda: self._run_sync("right_to_left"))
        act_row.addWidget(self.btn_sync_rtl)
        act_row.addStretch()
        layout.addLayout(act_row)

        self.tabs.addTab(tab, fa_icon("arrows-left-right", "accent"), tr("Синхронизация"))

    def _start_local_scan(self) -> None:
        if self._stopping or (self._local_worker is not None and self._local_worker.isRunning()):
            return
        self.local_summary_lbl.setText(tr("Сканирование..."))
        worker = _LocalSavesWorker(self.retroarch_dir, parent=self)
        worker.finished_scan.connect(self._on_local_scan_done)
        worker.error_occurred.connect(self._on_local_scan_error)
        worker.finished.connect(self._on_local_worker_done)
        self._local_worker = worker
        worker.start()

    def _on_local_scan_error(self, message: str) -> None:
        if not self._stopping:
            self.local_summary_lbl.setText(f"{tr('Ошибка')}: {message}")

    def _on_local_worker_done(self) -> None:
        if self._local_worker is not None:
            self._local_worker.deleteLater()
            self._local_worker = None

    def _on_local_scan_done(
        self, saves_dir: object, states_dir: object, entries: object
    ) -> None:
        if self._stopping:
            return
        if isinstance(saves_dir, Path):
            self._saves_dir = saves_dir
        if isinstance(states_dir, Path):
            self._states_dir = states_dir
        if isinstance(entries, list):
            self._local_entries = entries
            cores = sorted({e.core_dir for e in entries}, key=str.casefold)
            prev_core = self.core_combo.currentData() or ""
            self.core_combo.blockSignals(True)
            self.core_combo.clear()
            self.core_combo.addItem(tr("Все"), "")
            for c in cores:
                self.core_combo.addItem(c, c)
            idx = self.core_combo.findData(prev_core)
            if idx >= 0:
                self.core_combo.setCurrentIndex(idx)
            self.core_combo.blockSignals(False)
            self._rebuild_local_table()

    def _rebuild_local_table(self) -> None:
        kind_filter = str(self.kind_combo.currentData() or "all")
        core_filter = str(self.core_combo.currentData() or "")
        q = self.search_edit.text().strip().casefold()

        vis = [
            e
            for e in self._local_entries
            if (kind_filter == "all" or e.kind == kind_filter)
            and (not core_filter or e.core_dir == core_filter)
            and (not q or q in e.rel_path.casefold() or q in e.core_dir.casefold())
        ]
        self._visible_entries = vis

        total_bytes = sum(e.size_bytes for e in self._local_entries)
        saves_cnt = sum(1 for e in self._local_entries if e.kind == "save")
        states_cnt = len(self._local_entries) - saves_cnt
        self.local_summary_lbl.setText(
            tr(
                "Файлов: {total} (saves: {saves}, states: {states}) | Размер: {size} | Показано: {shown}",
                total=len(self._local_entries),
                saves=saves_cnt,
                states=states_cnt,
                size=format_bytes(total_bytes),
                shown=len(vis),
            )
        )

        self.local_table.blockSignals(True)
        self.local_table.setRowCount(len(vis))
        for row, e in enumerate(vis):
            self.local_table.setItem(
                row, 0, QTableWidgetItem(tr("Сохранение") if e.kind == "save" else tr("Состояние"))
            )
            self.local_table.setItem(row, 1, QTableWidgetItem(e.core_dir))
            self.local_table.setItem(row, 2, QTableWidgetItem(e.rel_path))
            sz_item = QTableWidgetItem(format_bytes(e.size_bytes))
            sz_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.local_table.setItem(row, 3, sz_item)
            self.local_table.setItem(row, 4, QTableWidgetItem(format_mtime(e.mtime)))
        self.local_table.blockSignals(False)

    def _open_dir(self, path: Path) -> None:
        if path.is_dir():
            open_local_path(path)
        else:
            QMessageBox.warning(
                self,
                tr("Папка не найдена"),
                tr("Директория не существует:\n{path}", path=path),
            )

    def _delete_selected_local(self) -> None:
        rows = sorted({idx.row() for idx in self.local_table.selectedIndexes()})
        targets = [self._visible_entries[r] for r in rows if 0 <= r < len(self._visible_entries)]
        if not targets:
            return
        if not confirm_destructive(
            self,
            tr("Удалить сохранения"),
            tr("Удалить выбранные файлы сохранений ({count})?", count=len(targets)),
        ):
            return
        for e in targets:
            try:
                e.abs_path.unlink(missing_ok=True)
            except OSError as exc:
                QMessageBox.warning(self, tr("Ошибка"), str(exc))
                break
        self._start_local_scan()

    def _on_target_combo_changed(self) -> None:
        val = str(self.target_profile_combo.currentData() or "")
        if val:
            self.target_dir_edit.setText(val)

    def _browse_target_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, tr("Выберите вторую папку RetroArch"), self.target_dir_edit.text()
        )
        if chosen:
            self.target_dir_edit.setText(chosen)

    def _start_compare(self) -> None:
        if self._stopping:
            return
        right_str = self.target_dir_edit.text().strip()
        if not right_str or not Path(right_str).is_dir():
            QMessageBox.warning(
                self,
                tr("Папка не найдена"),
                tr("Директория не существует:\n{path}", path=right_str),
            )
            return
        if self._compare_worker is not None and self._compare_worker.isRunning():
            return
        self._compare_gen += 1
        gen = self._compare_gen
        self.btn_compare.setEnabled(False)
        self.sync_summary_lbl.setText(tr("Сравнение..."))
        worker = _SyncCompareWorker(self.retroarch_dir, Path(right_str), gen=gen, parent=self)
        worker.finished_compare.connect(self._on_compare_done)
        worker.error_occurred.connect(self._on_compare_error)
        worker.finished.connect(self._on_compare_worker_done)
        self._compare_worker = worker
        worker.start()

    def _on_compare_worker_done(self) -> None:
        if self._compare_worker is not None:
            self._compare_worker.deleteLater()
            self._compare_worker = None
        if not self._stopping:
            self.btn_compare.setEnabled(True)

    def _on_compare_error(self, gen: int, message: str) -> None:
        if self._stopping or gen != self._compare_gen:
            return
        self.sync_summary_lbl.setText(f"{tr('Ошибка')}: {message}")

    def _invalidate_comparison(self) -> None:
        self._compare_gen += 1
        self._compared_target_dir = None
        self._sync_items = []
        self.sync_table.setRowCount(0)
        self.btn_sync_newest.setEnabled(False)
        self.btn_sync_ltr.setEnabled(False)
        self.btn_sync_rtl.setEnabled(False)
        self.sync_summary_lbl.setText(tr("Выберите вторую папку RetroArch и нажмите «Сравнить»."))

    def _on_compare_done(self, gen: int, target_dir_obj: object, items: object) -> None:
        if self._stopping or gen != self._compare_gen or not isinstance(items, list):
            return
        self._compared_target_dir = Path(target_dir_obj) if target_dir_obj else None
        self._sync_items = items
        status_map = {
            "only_left": (tr("Только здесь"), QColor(120, 190, 255)),
            "only_right": (tr("Только там"), QColor(230, 180, 90)),
            "left_newer": (tr("Новее здесь"), QColor(90, 200, 120)),
            "right_newer": (tr("Новее там"), QColor(230, 150, 80)),
            "same": (tr("Одинаковы"), QColor(160, 160, 160)),
        }
        self.sync_table.blockSignals(True)
        self.sync_table.setRowCount(len(items))
        diffs = 0
        for row, it in enumerate(items):
            if it.status != "same":
                diffs += 1
            lbl, col = status_map.get(it.status, (it.status, QColor(200, 200, 200)))
            st_item = QTableWidgetItem(lbl)
            st_item.setForeground(col)
            self.sync_table.setItem(row, 0, st_item)
            self.sync_table.setItem(
                row, 1, QTableWidgetItem(tr("Сохранение") if it.kind == "save" else tr("Состояние"))
            )
            self.sync_table.setItem(row, 2, QTableWidgetItem(it.rel_path))
            l_txt = (
                f"{format_mtime(it.left.mtime)} ({format_bytes(it.left.size_bytes)})"
                if it.left
                else "—"
            )
            r_txt = (
                f"{format_mtime(it.right.mtime)} ({format_bytes(it.right.size_bytes)})"
                if it.right
                else "—"
            )
            self.sync_table.setItem(row, 3, QTableWidgetItem(l_txt))
            self.sync_table.setItem(row, 4, QTableWidgetItem(r_txt))
        self.sync_table.blockSignals(False)

        self.sync_summary_lbl.setText(
            tr("Всего файлов: {total} | Отличий: {diffs}", total=len(items), diffs=diffs)
        )
        has_diffs = diffs > 0
        self.btn_sync_newest.setEnabled(has_diffs)
        self.btn_sync_ltr.setEnabled(has_diffs)
        self.btn_sync_rtl.setEnabled(has_diffs)

    def _run_sync(self, direction: str) -> None:
        if (
            self._compared_target_dir is None
            or not self._sync_items
            or (self._sync_worker is not None and self._sync_worker.isRunning())
        ):
            return
        selected_rows = sorted({idx.row() for idx in self.sync_table.selectedIndexes()})
        targets = (
            [self._sync_items[r] for r in selected_rows if 0 <= r < len(self._sync_items)]
            if selected_rows
            else [it for it in self._sync_items if it.status != "same"]
        )
        if not targets:
            return
        if not confirm_destructive(
            self,
            tr("Синхронизация сохранений"),
            tr(
                "Синхронизировать файлов: {count} (с резервным копированием перезаписываемых файлов)?",
                count=len(targets),
            ),
        ):
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_dir = PROJECT_ROOT / "cache" / "save_backups" / stamp
        self.btn_sync_newest.setEnabled(False)
        self.btn_sync_ltr.setEnabled(False)
        self.btn_sync_rtl.setEnabled(False)
        self.btn_compare.setEnabled(False)
        self.sync_summary_lbl.setText(tr("Синхронизация сохранений..."))
        w = _SaveSyncWorker(
            targets,
            self.retroarch_dir,
            self._compared_target_dir,
            direction,
            backup_dir,
            parent=self,
        )
        w.finished_sync.connect(self._on_sync_finished)
        w.finished.connect(self._on_sync_worker_done)
        self._sync_worker = w
        w.start()

    def _on_sync_worker_done(self) -> None:
        if self._sync_worker is not None:
            self._sync_worker.deleteLater()
            self._sync_worker = None
        if not self._stopping:
            self.btn_compare.setEnabled(True)

    def _on_sync_finished(self, copied: int, errors_obj: object) -> None:
        if self._stopping:
            return
        errors = errors_obj if isinstance(errors_obj, list) else []
        msg = tr("Скопировано файлов: {count}.", count=copied)
        if errors:
            msg += "\n\n" + "\n".join(str(e) for e in errors[:5])
            QMessageBox.warning(self, tr("Синхронизация сохранений"), msg)
        else:
            QMessageBox.information(self, tr("Синхронизация сохранений"), msg)
        if self._stopping:
            return
        self._start_local_scan()
        self._start_compare()

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        stop_worker_safely(self._local_worker, timeout_ms=2000)
        stop_worker_safely(self._compare_worker, timeout_ms=2000)
        stop_worker_safely(self._sync_worker, timeout_ms=3000)
        self._local_worker = None
        self._compare_worker = None
        self._sync_worker = None

    def done(self, result: int) -> None:
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._stop_workers()
        super().closeEvent(event)
