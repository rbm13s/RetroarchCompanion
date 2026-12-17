"""Dialog for managing local RetroArch cheats (.cht) and downloading from libretro-database."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..cheat_manager import (
    CheatCode,
    CheatFile,
    LibretroCheatsClient,
    _validate_safe_name,
    list_local_cheat_files,
    parse_cht,
    resolve_cheats_dir,
    save_cht,
)
from ..i18n import tr
from .icons import fa_icon
from .qt_utils import (
    configure_resizable_table,
    confirm_destructive,
    open_local_path,
    stop_worker_safely,
)
from .searchable_combo import SearchableComboBox


class _LocalCheatScanWorker(QThread):
    finished_scan = pyqtSignal(object)  # list[tuple[str, Path]]

    def __init__(self, retroarch_dir: Path, parent=None) -> None:
        super().__init__(parent)
        self.retroarch_dir = retroarch_dir

    def run(self) -> None:
        try:
            self.finished_scan.emit(list_local_cheat_files(self.retroarch_dir))
        except Exception:
            self.finished_scan.emit([])


class _CheatSystemsWorker(QThread):
    finished_systems = pyqtSignal(object)
    error_occurred = pyqtSignal(str)

    def __init__(self, client: LibretroCheatsClient, parent=None) -> None:
        super().__init__(parent)
        self.client = client

    def run(self) -> None:
        try:
            self.finished_systems.emit(self.client.list_systems(force_refresh=False))
        except Exception as exc:
            self.error_occurred.emit(str(exc))


class _CheatFilesWorker(QThread):
    finished_files = pyqtSignal(int, str, object)
    error_occurred = pyqtSignal(int, str)

    def __init__(
        self, generation: int, client: LibretroCheatsClient, system: str, parent=None
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.client = client
        self.system = system

    def run(self) -> None:
        try:
            self.finished_files.emit(
                self.generation,
                self.system,
                self.client.list_system_cheats(self.system, force_refresh=False),
            )
        except Exception as exc:
            self.error_occurred.emit(self.generation, str(exc))


class _CheatDownloadWorker(QThread):
    finished_dl = pyqtSignal(bool, str)

    def __init__(
        self,
        client: LibretroCheatsClient,
        system: str,
        filename: str,
        dest_dir: Path,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.client = client
        self.system = system
        self.filename = filename
        self.dest_dir = dest_dir

    def run(self) -> None:
        try:
            saved = self.client.download_cheat_file(
                self.system, self.filename, self.dest_dir
            )
            self.finished_dl.emit(True, str(saved))
        except Exception as exc:
            self.finished_dl.emit(False, str(exc))


class CheatDialog(QDialog):
    """Manage local .cht files and download cheats from libretro-database."""

    def __init__(
        self,
        retroarch_dir: Path,
        github_token: str = "",
        cheats_client: LibretroCheatsClient | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.retroarch_dir = Path(retroarch_dir)
        self.cheats_dir = resolve_cheats_dir(self.retroarch_dir)
        self.client = cheats_client or LibretroCheatsClient(github_token=github_token)

        self._local_items: list[tuple[str, Path]] = []
        self._visible_local: list[tuple[str, Path]] = []
        self._current_cht: CheatFile | None = None
        self._current_local_row: int = -1
        self._dirty: bool = False
        self._remote_files: list[str] = []

        self._local_scan_worker: _LocalCheatScanWorker | None = None
        self._sys_worker: _CheatSystemsWorker | None = None
        self._files_worker: _CheatFilesWorker | None = None
        self._orphan_workers: list[_CheatFilesWorker] = []
        self._files_gen: int = 0
        self._dl_worker: _CheatDownloadWorker | None = None
        self._stopping = False

        self.setWindowTitle(tr("Менеджер читов (cheats/)"))
        self.setWindowIcon(fa_icon("bolt", "warning"))
        self.resize(1000, 640)

        self._build_ui()
        self._refresh_local()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_local_tab()
        self._build_remote_tab()

        bottom = QHBoxLayout()
        bottom.addStretch()
        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(self.accept)
        bottom.addWidget(btn_close)
        root.addLayout(bottom)

    def _build_local_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left = QWidget()
        lv = QVBoxLayout(left)
        f_row = QHBoxLayout()
        self.sys_filter = SearchableComboBox()
        self.sys_filter.currentIndexChanged.connect(self._rebuild_local_list)
        f_row.addWidget(self.sys_filter, 1)

        self.local_search = QLineEdit()
        self.local_search.setPlaceholderText(tr("Поиск игры..."))
        self.local_search.textChanged.connect(self._rebuild_local_list)
        f_row.addWidget(self.local_search, 1)
        lv.addLayout(f_row)

        self.local_list = QListWidget()
        self.local_list.currentRowChanged.connect(self._on_local_selected)
        lv.addWidget(self.local_list, 1)

        l_btns = QHBoxLayout()
        self.btn_del_cht = QPushButton(tr("Удалить .cht"))
        self.btn_del_cht.setIcon(fa_icon("trash", "danger"))
        self.btn_del_cht.setEnabled(False)
        self.btn_del_cht.clicked.connect(self._delete_local_cht)
        l_btns.addWidget(self.btn_del_cht)

        btn_open = QPushButton(tr("Папка cheats"))
        btn_open.setIcon(fa_icon("folder-open", "folder"))
        btn_open.clicked.connect(self._open_cheats_dir)
        l_btns.addWidget(btn_open)
        lv.addLayout(l_btns)
        splitter.addWidget(left)

        right = QWidget()
        rv = QVBoxLayout(right)
        self.cht_lbl = QLabel(tr("Выберите .cht файл слева."))
        rv.addWidget(self.cht_lbl)

        self.code_table = QTableWidget(0, 3)
        self.code_table.setHorizontalHeaderLabels(
            [tr("Вкл"), tr("Описание"), tr("Код")]
        )
        configure_resizable_table(self.code_table, [50, 340, 180])
        self.code_table.itemChanged.connect(lambda _it: setattr(self, "_dirty", True))
        rv.addWidget(self.code_table, 1)

        r_btns = QHBoxLayout()
        self.btn_en_all = QPushButton(tr("Включить все"))
        self.btn_en_all.setIcon(fa_icon("check", "success"))
        self.btn_en_all.setEnabled(False)
        self.btn_en_all.clicked.connect(lambda: self._set_all_enabled(True))
        r_btns.addWidget(self.btn_en_all)

        self.btn_dis_all = QPushButton(tr("Отключить все"))
        self.btn_dis_all.setIcon(fa_icon("ban", "warning"))
        self.btn_dis_all.setEnabled(False)
        self.btn_dis_all.clicked.connect(lambda: self._set_all_enabled(False))
        r_btns.addWidget(self.btn_dis_all)

        self.btn_add_code = QPushButton(tr("Добавить чит"))
        self.btn_add_code.setIcon(fa_icon("plus", "success"))
        self.btn_add_code.setEnabled(False)
        self.btn_add_code.clicked.connect(self._add_cheat_row)
        r_btns.addWidget(self.btn_add_code)

        self.btn_del_code = QPushButton(tr("Удалить чит"))
        self.btn_del_code.setIcon(fa_icon("minus", "danger"))
        self.btn_del_code.setEnabled(False)
        self.btn_del_code.clicked.connect(self._del_cheat_row)
        r_btns.addWidget(self.btn_del_code)

        r_btns.addStretch()
        self.btn_save_cht = QPushButton(tr("Сохранить .cht"))
        self.btn_save_cht.setIcon(fa_icon("floppy-disk", "success"))
        self.btn_save_cht.setEnabled(False)
        self.btn_save_cht.clicked.connect(self._save_local_cht)
        r_btns.addWidget(self.btn_save_cht)
        rv.addLayout(r_btns)

        splitter.addWidget(right)
        splitter.setSizes([360, 620])
        layout.addWidget(splitter, 1)
        self.tabs.addTab(tab, fa_icon("bolt", "warning"), tr("Локальные читы"))

    def _build_remote_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        top = QHBoxLayout()
        top.addWidget(QLabel(tr("Система:")))
        self.remote_sys_combo = SearchableComboBox()
        self.remote_sys_combo.currentIndexChanged.connect(self._load_remote_files)
        top.addWidget(self.remote_sys_combo, 1)

        self.btn_load_systems = QPushButton(tr("Загрузить список систем (GitHub)"))
        self.btn_load_systems.setIcon(fa_icon("cloud-arrow-down", "primary"))
        self.btn_load_systems.clicked.connect(self._load_remote_systems)
        top.addWidget(self.btn_load_systems)
        layout.addLayout(top)

        self.remote_search = QLineEdit()
        self.remote_search.setPlaceholderText(tr("Фильтр по названию игры..."))
        self.remote_search.textChanged.connect(self._rebuild_remote_list)
        layout.addWidget(self.remote_search)

        self.remote_list = QListWidget()
        layout.addWidget(self.remote_list, 1)

        bot = QHBoxLayout()
        self.remote_status = QLabel("libretro/libretro-database")
        bot.addWidget(self.remote_status, 1)
        self.remote_progress = QProgressBar()
        self.remote_progress.setRange(0, 0)  # indeterminate
        self.remote_progress.setMaximumWidth(220)
        self.remote_progress.setTextVisible(False)
        self.remote_progress.hide()
        bot.addWidget(self.remote_progress)
        self.btn_remote_cancel = QPushButton(tr("Отмена"))
        self.btn_remote_cancel.setIcon(fa_icon("ban", "danger"))
        self.btn_remote_cancel.clicked.connect(self._cancel_remote_load)
        self.btn_remote_cancel.hide()
        bot.addWidget(self.btn_remote_cancel)
        self.btn_dl_cht = QPushButton(tr("Скачать выбранный .cht"))
        self.btn_dl_cht.setIcon(fa_icon("download", "success"))
        self.btn_dl_cht.setEnabled(False)
        self.btn_dl_cht.clicked.connect(self._download_selected_cht)
        bot.addWidget(self.btn_dl_cht)
        layout.addLayout(bot)

        self.tabs.addTab(tab, fa_icon("globe", "primary"), tr("Скачать из libretro-database"))

    def _confirm_discard_dirty(self) -> bool:
        if not self._dirty or self._current_cht is None:
            return True
        if confirm_destructive(
            self,
            tr("Несохранённые изменения"),
            tr(
                "В файле читов «{name}» есть несохранённые изменения. Отменить их?",
                name=self._current_cht.name,
            ),
        ):
            self._dirty = False
            return True
        return False

    def _refresh_local(self) -> None:
        if self._local_scan_worker is not None and self._local_scan_worker.isRunning():
            return
        w = _LocalCheatScanWorker(self.retroarch_dir, parent=self)
        w.finished_scan.connect(self._on_local_scanned)
        w.finished.connect(self._on_local_scan_done)
        self._local_scan_worker = w
        w.start()

    def _on_local_scan_done(self) -> None:
        if self._local_scan_worker is not None:
            self._local_scan_worker.deleteLater()
            self._local_scan_worker = None

    def _on_local_scanned(self, items: object) -> None:
        if self._stopping or not isinstance(items, list):
            return
        self._local_items = items
        prev = str(self.sys_filter.currentData() or "")
        systems = sorted({s for s, _p in self._local_items}, key=str.casefold)
        self.sys_filter.blockSignals(True)
        self.sys_filter.clear()
        self.sys_filter.addItem(tr("Все"), "")
        for s in systems:
            self.sys_filter.addItem(s, s)
        idx = self.sys_filter.findData(prev)
        if idx >= 0:
            self.sys_filter.setCurrentIndex(idx)
        self.sys_filter.blockSignals(False)
        self._rebuild_local_list()

    def _rebuild_local_list(self) -> None:
        if not self._confirm_discard_dirty():
            return
        sys_f = str(self.sys_filter.currentData() or "")
        q = self.local_search.text().strip().casefold()
        vis = [
            (s, p)
            for s, p in self._local_items
            if (not sys_f or s == sys_f)
            and (not q or q in p.stem.casefold() or q in s.casefold())
        ]
        self._visible_local = vis
        self.local_list.blockSignals(True)
        self.local_list.clear()
        for s, p in vis:
            self.local_list.addItem(f"[{s}] {p.stem}")
        self.local_list.blockSignals(False)
        if vis:
            self.local_list.setCurrentRow(0)
            self._on_local_selected(0)
        else:
            self._on_local_selected(-1)

    def _on_local_selected(self, row: int) -> None:
        if row != self._current_local_row and self._dirty:
            if not self._confirm_discard_dirty():
                self.local_list.blockSignals(True)
                if 0 <= self._current_local_row < self.local_list.count():
                    self.local_list.setCurrentRow(self._current_local_row)
                self.local_list.blockSignals(False)
                return
        self._current_local_row = row
        has = 0 <= row < len(self._visible_local)
        for b in (
            self.btn_del_cht,
            self.btn_en_all,
            self.btn_dis_all,
            self.btn_add_code,
            self.btn_del_code,
            self.btn_save_cht,
        ):
            b.setEnabled(has)
        if not has:
            self._current_cht = None
            self._dirty = False
            self.cht_lbl.setText(tr("Выберите .cht файл слева."))
            self.code_table.setRowCount(0)
            return

        _sys, p = self._visible_local[row]
        try:
            cht = parse_cht(p)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self._current_cht = cht
        self._dirty = False
        self.cht_lbl.setText(str(p))

        self.code_table.blockSignals(True)
        self.code_table.setRowCount(len(cht.cheats))
        for r_idx, ch in enumerate(cht.cheats):
            en_item = QTableWidgetItem()
            en_item.setFlags(
                (en_item.flags() | Qt.ItemFlag.ItemIsUserCheckable) & ~Qt.ItemFlag.ItemIsEditable
            )
            en_item.setCheckState(Qt.CheckState.Checked if ch.enable else Qt.CheckState.Unchecked)
            desc_item = QTableWidgetItem(ch.desc)
            desc_item.setData(Qt.ItemDataRole.UserRole, dict(ch.extra_fields))
            self.code_table.setItem(r_idx, 0, en_item)
            self.code_table.setItem(r_idx, 1, desc_item)
            self.code_table.setItem(r_idx, 2, QTableWidgetItem(ch.code))
        self.code_table.blockSignals(False)

    def _set_all_enabled(self, enable: bool) -> None:
        state = Qt.CheckState.Checked if enable else Qt.CheckState.Unchecked
        for r in range(self.code_table.rowCount()):
            it = self.code_table.item(r, 0)
            if it is not None:
                it.setCheckState(state)
        self._dirty = True

    def _add_cheat_row(self) -> None:
        if self._current_cht is None:
            return
        desc, ok = QInputDialog.getText(self, tr("Новый чит"), tr("Описание чита:"))
        if not ok or not desc.strip():
            return
        code, ok2 = QInputDialog.getText(self, tr("Новый чит"), tr("Код:"))
        if not ok2:
            return
        row = self.code_table.rowCount()
        self.code_table.insertRow(row)
        en_item = QTableWidgetItem()
        en_item.setFlags(
            (en_item.flags() | Qt.ItemFlag.ItemIsUserCheckable) & ~Qt.ItemFlag.ItemIsEditable
        )
        en_item.setCheckState(Qt.CheckState.Checked)
        desc_item = QTableWidgetItem(desc.strip())
        desc_item.setData(Qt.ItemDataRole.UserRole, {})
        self.code_table.setItem(row, 0, en_item)
        self.code_table.setItem(row, 1, desc_item)
        self.code_table.setItem(row, 2, QTableWidgetItem(code.strip()))
        self._dirty = True

    def _del_cheat_row(self) -> None:
        row = self.code_table.currentRow()
        if row < 0:
            return
        it = self.code_table.item(row, 1)
        desc = it.text() if it is not None else str(row + 1)
        if not confirm_destructive(
            self,
            tr("Удалить чит"),
            tr("Удалить чит «{name}» из файла?", name=desc),
        ):
            return
        self.code_table.removeRow(row)
        self._dirty = True

    def _save_local_cht(self) -> None:
        if self._current_cht is None:
            return
        codes: list[CheatCode] = []
        for r in range(self.code_table.rowCount()):
            en_it = self.code_table.item(r, 0)
            d_it = self.code_table.item(r, 1)
            c_it = self.code_table.item(r, 2)
            extras = d_it.data(Qt.ItemDataRole.UserRole) if d_it else None
            codes.append(
                CheatCode(
                    desc=d_it.text().strip() if d_it else "",
                    code=c_it.text().strip() if c_it else "",
                    enable=bool(en_it and en_it.checkState() == Qt.CheckState.Checked),
                    extra_fields=dict(extras) if isinstance(extras, dict) else {},
                )
            )
        self._current_cht.cheats = codes
        try:
            save_cht(self._current_cht)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self._dirty = False
        QMessageBox.information(
            self, tr("Сохранено"), tr("Файл сохранён:\n{path}", path=self._current_cht.file_path)
        )

    def _delete_local_cht(self) -> None:
        if self._current_cht is None:
            return
        if not confirm_destructive(
            self,
            tr("Удалить файл читов"),
            tr("Удалить файл читов?\n{path}", path=self._current_cht.file_path),
        ):
            return
        try:
            self._current_cht.file_path.unlink(missing_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self._dirty = False
        self._refresh_local()

    def _open_cheats_dir(self) -> None:
        if self.cheats_dir.is_dir():
            open_local_path(self.cheats_dir)
        else:
            QMessageBox.warning(
                self,
                tr("Папка не найдена"),
                tr("Директория не существует:\n{path}", path=self.cheats_dir),
            )

    def _load_remote_systems(self) -> None:
        if self._sys_worker is not None and self._sys_worker.isRunning():
            return
        self.btn_load_systems.setEnabled(False)
        self._refresh_remote_busy(True)
        self.remote_status.setText(tr("Загрузка списка систем..."))
        w = _CheatSystemsWorker(self.client, parent=self)
        w.finished_systems.connect(self._on_systems_loaded)
        w.error_occurred.connect(self._on_remote_error)
        w.finished.connect(self._on_sys_worker_done)
        self._sys_worker = w
        w.start()

    def _on_sys_worker_done(self) -> None:
        sender = self.sender()
        if sender is self._sys_worker:
            self._sys_worker = None
        if sender is not None:
            try:
                sender.deleteLater()
            except RuntimeError:
                pass
        if not self._stopping:
            self.btn_load_systems.setEnabled(True)
            self._refresh_remote_busy()

    def _on_systems_loaded(self, systems: object) -> None:
        if self._stopping or self.sender() is not self._sys_worker or not isinstance(systems, list):
            return
        self.remote_sys_combo.blockSignals(True)
        self.remote_sys_combo.clear()
        for s in systems:
            self.remote_sys_combo.addItem(str(s), str(s))
        self.remote_sys_combo.blockSignals(False)
        self.remote_status.setText(tr("Загружено систем: {count}", count=len(systems)))
        self._load_remote_files()

    def _load_remote_files(self) -> None:
        sys_name = str(self.remote_sys_combo.currentData() or "")
        if not sys_name:
            return
        self._files_gen += 1
        gen = self._files_gen
        if self._files_worker is not None and self._files_worker.isRunning():
            self._orphan_workers.append(self._files_worker)  # finishes in background
        self._files_worker = None
        self._remote_files = []
        self.remote_list.clear()
        self.btn_dl_cht.setEnabled(False)
        self._refresh_remote_busy(True)
        self.remote_status.setText(tr("Загрузка списка читов для {sys}...", sys=sys_name))
        w = _CheatFilesWorker(gen, self.client, sys_name, parent=self)
        w.finished_files.connect(self._on_files_loaded)
        w.error_occurred.connect(self._on_files_error)
        w.finished.connect(lambda w=w: self._on_files_worker_done(w))
        self._files_worker = w
        w.start()

    def _on_files_worker_done(self, worker) -> None:
        if worker in self._orphan_workers:
            self._orphan_workers.remove(worker)
        if worker is self._files_worker:
            self._files_worker = None
            self._refresh_remote_busy()
        worker.deleteLater()

    def _refresh_remote_busy(self, force: bool = False) -> None:
        busy = force or any(
            w is not None and w.isRunning() for w in (self._sys_worker, self._files_worker)
        )
        self.remote_progress.setVisible(busy)
        self.btn_remote_cancel.setVisible(busy)

    def _cancel_remote_load(self) -> None:
        """Abandon the in-flight list request; its late result is ignored."""
        self._files_gen += 1
        if self._sys_worker is not None and self._sys_worker.isRunning():
            self._orphan_workers.append(self._sys_worker)
        self._sys_worker = None
        if self._files_worker is not None and self._files_worker.isRunning():
            self._orphan_workers.append(self._files_worker)
        self._files_worker = None
        self.btn_load_systems.setEnabled(True)
        self._refresh_remote_busy()
        self.remote_status.setText(tr("Отменено"))

    def _on_files_loaded(self, gen: int, sys_name: str, files: object) -> None:
        if (
            self._stopping
            or gen != self._files_gen
            or sys_name != str(self.remote_sys_combo.currentData() or "")
            or not isinstance(files, list)
        ):
            return
        self._remote_files = [str(f) for f in files]
        self.remote_status.setText(f"{sys_name}: {len(self._remote_files)}")
        self._rebuild_remote_list()

    def _on_files_error(self, gen: int, message: str) -> None:
        if self._stopping or gen != self._files_gen:
            return
        self._refresh_remote_busy()
        self.remote_status.setText(f"{tr('Ошибка')}: {message}")

    def _rebuild_remote_list(self) -> None:
        q = self.remote_search.text().strip().casefold()
        self.remote_list.clear()
        for fname in self._remote_files:
            if not q or q in fname.casefold():
                self.remote_list.addItem(fname)
        self.btn_dl_cht.setEnabled(self.remote_list.count() > 0)

    def _download_selected_cht(self) -> None:
        sys_name = str(self.remote_sys_combo.currentData() or "")
        item = self.remote_list.currentItem()
        if not sys_name or item is None or (self._dl_worker is not None and self._dl_worker.isRunning()):
            return
        fname = item.text()
        try:
            safe_sys = _validate_safe_name(sys_name, "system")
            safe_file = _validate_safe_name(fname, "filename")
        except ValueError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        dest = self.cheats_dir / safe_sys / safe_file
        if dest.exists() and not confirm_destructive(
            self,
            tr("Перезаписать файл"),
            tr("Файл уже существует:\n{path}\nПерезаписать?", path=dest),
        ):
            return
        self.btn_dl_cht.setEnabled(False)
        w = _CheatDownloadWorker(
            self.client, safe_sys, safe_file, self.cheats_dir, parent=self
        )
        w.finished_dl.connect(self._on_dl_finished)
        w.finished.connect(self._on_dl_worker_done)
        self._dl_worker = w
        w.start()

    def _on_dl_worker_done(self) -> None:
        if self._dl_worker is not None:
            self._dl_worker.deleteLater()
            self._dl_worker = None
        self.btn_dl_cht.setEnabled(self.remote_list.count() > 0)

    def _on_dl_finished(self, ok: bool, detail: str) -> None:
        if self._stopping:
            return
        if ok:
            self.remote_status.setText(tr("Файл сохранён:\n{path}", path=detail))
            self._refresh_local()
        else:
            QMessageBox.warning(self, tr("Ошибка"), detail)

    def _on_remote_error(self, message: str) -> None:
        self.remote_status.setText(f"{tr('Ошибка')}: {message}")

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        self._files_gen += 1
        for w in (
            self._local_scan_worker,
            self._sys_worker,
            self._files_worker,
            self._dl_worker,
            *self._orphan_workers,
        ):
            stop_worker_safely(w, timeout_ms=2000)
        self._local_scan_worker = None
        self._sys_worker = None
        self._files_worker = None
        self._dl_worker = None
        self._orphan_workers.clear()

    def done(self, result: int) -> None:
        if not self._stopping and self._dirty and not self._confirm_discard_dirty():
            return
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        if not self._stopping and self._dirty and not self._confirm_discard_dirty():
            event.ignore()
            return
        self._stop_workers()
        super().closeEvent(event)
