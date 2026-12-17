"""Dialog for editing RetroArch .rmp control remaps and copying them to playlist games."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..i18n import tr
from ..models import PlaylistInfo
from ..overlay_manager import extract_rom_stem, list_config_core_dirs
from ..remap_manager import (
    COMMON_REMAP_KEYS,
    RETRO_BUTTON_NAMES,
    RemapFileEntry,
    copy_remap_to_stems,
    is_safe_filename_stem,
    list_remap_files,
    parse_rmp,
    resolve_remaps_dir,
    save_rmp,
)
from .icons import fa_icon
from .qt_utils import (
    configure_resizable_table,
    confirm_destructive,
    open_local_path,
    stop_worker_safely,
)
from .searchable_combo import SearchableComboBox


class _CopyRemapWorker(QThread):
    finished_copy = pyqtSignal(bool, object)  # ok, copied count or error str

    def __init__(
        self,
        src_rmp: Path,
        remaps_dir: Path,
        core_dir: str,
        stems: list[str],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.src_rmp = src_rmp
        self.remaps_dir = remaps_dir
        self.core_dir = core_dir
        self.stems = list(stems)

    def run(self) -> None:
        try:
            copied = copy_remap_to_stems(
                self.src_rmp, self.remaps_dir, self.core_dir, self.stems
            )
            self.finished_copy.emit(True, copied)
        except Exception as exc:
            self.finished_copy.emit(False, str(exc))


def _button_label(raw_val: str) -> str:
    try:
        num = int(raw_val.strip())
    except ValueError:
        return "—"
    return RETRO_BUTTON_NAMES.get(num, str(num))


class _PickGamesDialog(QDialog):
    """Multi-select dialog for copying a remap to games in a playlist."""

    def __init__(self, playlists: list[PlaylistInfo], parent=None) -> None:
        super().__init__(parent)
        self.playlists = playlists
        self.setWindowTitle(tr("Копировать ремап на игры"))
        self.resize(520, 480)

        root = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel(tr("Плейлист:")))
        self.pl_combo = SearchableComboBox()
        for pl in playlists:
            self.pl_combo.addItem(f"{pl.name} ({len(pl.games)})", pl)
        self.pl_combo.currentIndexChanged.connect(self._populate_games)
        top.addWidget(self.pl_combo, 1)
        root.addLayout(top)

        self.games_list = QListWidget()
        root.addWidget(self.games_list, 1)

        btns = QHBoxLayout()
        btn_all = QPushButton(tr("Выбрать все"))
        btn_all.clicked.connect(lambda: self._set_all(Qt.CheckState.Checked))
        btns.addWidget(btn_all)
        btn_none = QPushButton(tr("Снять все"))
        btn_none.clicked.connect(lambda: self._set_all(Qt.CheckState.Unchecked))
        btns.addWidget(btn_none)
        btns.addStretch()
        btn_ok = QPushButton(tr("Копировать"))
        btn_ok.clicked.connect(self.accept)
        btns.addWidget(btn_ok)
        btn_cancel = QPushButton(tr("Отмена"))
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_cancel)
        root.addLayout(btns)
        self._populate_games()

    def _populate_games(self) -> None:
        self.games_list.clear()
        pl = self.pl_combo.currentData()
        if not isinstance(pl, PlaylistInfo):
            return
        for g in pl.games:
            stem = extract_rom_stem(g.path) or g.sanitized_name
            it = QListWidgetItem(f"{g.label} ({stem})")
            it.setData(Qt.ItemDataRole.UserRole, stem)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Unchecked)
            self.games_list.addItem(it)

    def _set_all(self, state: Qt.CheckState) -> None:
        for i in range(self.games_list.count()):
            self.games_list.item(i).setCheckState(state)

    def selected_stems(self) -> list[str]:
        out: list[str] = []
        for i in range(self.games_list.count()):
            it = self.games_list.item(i)
            if it.checkState() == Qt.CheckState.Checked:
                val = str(it.data(Qt.ItemDataRole.UserRole) or "")
                if val:
                    out.append(val)
        return out


class RemapDialog(QDialog):
    """Browse, edit, create, and copy RetroArch control remap (.rmp) files."""

    def __init__(
        self,
        retroarch_dir: Path,
        playlists: list[PlaylistInfo],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.retroarch_dir = Path(retroarch_dir)
        self.playlists = list(playlists)
        self.remaps_dir = resolve_remaps_dir(self.retroarch_dir)

        self._all_remaps: list[RemapFileEntry] = []
        self._visible_remaps: list[RemapFileEntry] = []
        self._current_entry: RemapFileEntry | None = None
        self._current_row: int = -1
        self._dirty: bool = False
        self._copy_worker: _CopyRemapWorker | None = None
        self._stopping: bool = False

        self.setWindowTitle(tr("Редактор ремапов управления (config/remaps/)"))
        self.setWindowIcon(fa_icon("gamepad", "primary"))
        self.resize(980, 620)

        self._build_ui()
        self._refresh_list()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left = QWidget()
        lv = QVBoxLayout(left)
        top_l = QHBoxLayout()
        top_l.addWidget(QLabel(tr("Ядро:")))
        self.core_filter = SearchableComboBox()
        self.core_filter.currentIndexChanged.connect(self._rebuild_list)
        top_l.addWidget(self.core_filter, 1)
        lv.addLayout(top_l)

        self.file_list = QListWidget()
        self.file_list.currentRowChanged.connect(self._on_file_selected)
        lv.addWidget(self.file_list, 1)

        l_btns = QHBoxLayout()
        btn_new = QPushButton(tr("Новый ремап..."))
        btn_new.setIcon(fa_icon("plus", "success"))
        btn_new.clicked.connect(self._new_remap)
        l_btns.addWidget(btn_new)

        self.btn_del_file = QPushButton(tr("Удалить"))
        self.btn_del_file.setIcon(fa_icon("trash", "danger"))
        self.btn_del_file.setEnabled(False)
        self.btn_del_file.clicked.connect(self._delete_remap_file)
        l_btns.addWidget(self.btn_del_file)

        btn_open = QPushButton(tr("Папка remaps"))
        btn_open.setIcon(fa_icon("folder-open", "folder"))
        btn_open.clicked.connect(self._open_remaps_dir)
        l_btns.addWidget(btn_open)
        lv.addLayout(l_btns)
        splitter.addWidget(left)

        right = QWidget()
        rv = QVBoxLayout(right)
        self.file_lbl = QLabel(tr("Выберите .rmp файл слева или создайте новый."))
        rv.addWidget(self.file_lbl)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(
            [tr("Параметр"), tr("Код RetroPad"), tr("Кнопка")]
        )
        configure_resizable_table(self.table, [290, 120, 150])
        self.table.itemChanged.connect(self._on_cell_changed)
        rv.addWidget(self.table, 1)

        r_btns = QHBoxLayout()
        self.btn_add_row = QPushButton(tr("Добавить параметр"))
        self.btn_add_row.setIcon(fa_icon("plus", "success"))
        self.btn_add_row.setEnabled(False)
        self.btn_add_row.clicked.connect(self._add_param_row)
        r_btns.addWidget(self.btn_add_row)

        self.btn_del_row = QPushButton(tr("Удалить строку"))
        self.btn_del_row.setIcon(fa_icon("minus", "danger"))
        self.btn_del_row.setEnabled(False)
        self.btn_del_row.clicked.connect(self._delete_param_row)
        r_btns.addWidget(self.btn_del_row)

        r_btns.addStretch()

        self.btn_copy_games = QPushButton(tr("Копировать на игры..."))
        self.btn_copy_games.setIcon(fa_icon("copy", "accent"))
        self.btn_copy_games.setEnabled(False)
        self.btn_copy_games.clicked.connect(self._copy_to_games)
        r_btns.addWidget(self.btn_copy_games)

        self.btn_save = QPushButton(tr("Сохранить .rmp"))
        self.btn_save.setIcon(fa_icon("floppy-disk", "success"))
        self.btn_save.setEnabled(False)
        self.btn_save.clicked.connect(self._save_current)
        r_btns.addWidget(self.btn_save)
        rv.addLayout(r_btns)

        splitter.addWidget(right)
        splitter.setSizes([340, 620])
        root.addWidget(splitter, 1)

        bottom = QHBoxLayout()
        bottom.addStretch()
        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(self.accept)
        bottom.addWidget(btn_close)
        root.addLayout(bottom)

    def _refresh_list(self) -> None:
        self._all_remaps = list_remap_files(self.retroarch_dir)
        prev = str(self.core_filter.currentData() or "")
        cores = sorted({e.core_dir for e in self._all_remaps}, key=str.casefold)
        self.core_filter.blockSignals(True)
        self.core_filter.clear()
        self.core_filter.addItem(tr("Все"), "")
        for c in cores:
            self.core_filter.addItem(c, c)
        idx = self.core_filter.findData(prev)
        if idx >= 0:
            self.core_filter.setCurrentIndex(idx)
        self.core_filter.blockSignals(False)
        self._rebuild_list()

    def _confirm_discard_dirty(self) -> bool:
        if not self._dirty or self._current_entry is None:
            return True
        if confirm_destructive(
            self,
            tr("Несохранённые изменения"),
            tr(
                "В ремапе «{name}» есть несохранённые изменения. Отменить их?",
                name=self._current_entry.name,
            ),
        ):
            self._dirty = False
            return True
        return False

    def _rebuild_list(self) -> None:
        if not self._confirm_discard_dirty():
            return
        c_filter = str(self.core_filter.currentData() or "")
        vis = [e for e in self._all_remaps if not c_filter or e.core_dir == c_filter]
        self._visible_remaps = vis
        self.file_list.blockSignals(True)
        self.file_list.clear()
        for e in vis:
            tag = "★ " if e.is_core_remap else ""
            self.file_list.addItem(f"[{e.core_dir}] {tag}{e.name}.rmp")
        self.file_list.blockSignals(False)
        if vis:
            self.file_list.setCurrentRow(0)
            self._on_file_selected(0)
        else:
            self._on_file_selected(-1)

    def _on_file_selected(self, row: int) -> None:
        if row != self._current_row and self._dirty:
            if not self._confirm_discard_dirty():
                self.file_list.blockSignals(True)
                if 0 <= self._current_row < self.file_list.count():
                    self.file_list.setCurrentRow(self._current_row)
                self.file_list.blockSignals(False)
                return
        self._current_row = row
        has = 0 <= row < len(self._visible_remaps)
        self.btn_del_file.setEnabled(has)
        self.btn_add_row.setEnabled(has)
        self.btn_del_row.setEnabled(has)
        self.btn_copy_games.setEnabled(has and bool(self.playlists))
        self.btn_save.setEnabled(has)
        if not has:
            self._current_entry = None
            self._dirty = False
            self.file_lbl.setText(tr("Выберите .rmp файл слева или создайте новый."))
            self.table.setRowCount(0)
            return

        entry = self._visible_remaps[row]
        self._current_entry = entry
        self._dirty = False
        self.file_lbl.setText(str(entry.file_path))
        try:
            data = parse_rmp(entry.file_path)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            data = {}
        self.table.blockSignals(True)
        self.table.setRowCount(len(data))
        for r_idx, (k, v) in enumerate(data.items()):
            self.table.setItem(r_idx, 0, QTableWidgetItem(k))
            self.table.setItem(r_idx, 1, QTableWidgetItem(v))
            hint = QTableWidgetItem(_button_label(v))
            hint.setFlags(hint.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(r_idx, 2, hint)
        self.table.blockSignals(False)

    def _on_cell_changed(self, item: QTableWidgetItem) -> None:
        self._dirty = True
        if item.column() == 1:
            row = item.row()
            hint = self.table.item(row, 2)
            if hint is not None:
                self.table.blockSignals(True)
                hint.setText(_button_label(item.text()))
                self.table.blockSignals(False)

    def _add_param_row(self) -> None:
        if self._current_entry is None:
            return
        key, ok = QInputDialog.getItem(
            self,
            tr("Добавить параметр ремапа"),
            tr("Параметр:"),
            list(COMMON_REMAP_KEYS),
            0,
            True,
        )
        if not ok or not key.strip():
            return
        self.table.blockSignals(True)
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(key.strip()))
        self.table.setItem(row, 1, QTableWidgetItem("-1"))
        hint = QTableWidgetItem(_button_label("-1"))
        hint.setFlags(hint.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.table.setItem(row, 2, hint)
        self.table.blockSignals(False)
        self._dirty = True

    def _delete_param_row(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        it = self.table.item(row, 0)
        key_name = it.text() if it is not None else str(row + 1)
        if not confirm_destructive(
            self,
            tr("Удалить строку"),
            tr("Удалить параметр «{name}» из ремапа?", name=key_name),
        ):
            return
        self.table.removeRow(row)
        self._dirty = True

    def _save_current(self) -> None:
        if self._current_entry is None:
            return
        data: dict[str, str] = {}
        for r in range(self.table.rowCount()):
            k_it = self.table.item(r, 0)
            v_it = self.table.item(r, 1)
            k = k_it.text().strip() if k_it else ""
            v = v_it.text().strip() if v_it else ""
            if k:
                data[k] = v
        try:
            save_rmp(self._current_entry.file_path, data)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self._dirty = False
        QMessageBox.information(
            self, tr("Сохранено"), tr("Ремап сохранён:\n{path}", path=self._current_entry.file_path)
        )

    def _new_remap(self) -> None:
        if not self._confirm_discard_dirty():
            return
        cores = sorted(
            set(list_config_core_dirs(self.retroarch_dir))
            | {e.core_dir for e in self._all_remaps},
            key=str.casefold,
        ) or ["FinalBurn Neo", "PCSX-ReARMed"]
        core, ok = QInputDialog.getItem(
            self, tr("Новый ремап"), tr("Папка ядра:"), cores, 0, True
        )
        if not ok or not core.strip():
            return
        core_clean = core.strip()
        if not is_safe_filename_stem(core_clean):
            QMessageBox.warning(
                self, tr("Ошибка"), tr("Недопустимое имя папки ядра: {name}", name=core_clean)
            )
            return
        name, ok2 = QInputDialog.getText(
            self, tr("Новый ремап"), tr("Имя .rmp (без расширения):"), text=core_clean
        )
        if not ok2 or not name.strip():
            return
        name_clean = name.strip()
        if not is_safe_filename_stem(name_clean):
            QMessageBox.warning(
                self, tr("Ошибка"), tr("Недопустимое имя файла: {name}", name=name_clean)
            )
            return
        dest = self.remaps_dir / core_clean / f"{name_clean}.rmp"
        if dest.exists() and not confirm_destructive(
            self,
            tr("Перезаписать файл"),
            tr("Файл уже существует:\n{path}\nПерезаписать?", path=dest),
        ):
            return
        try:
            save_rmp(dest, {"input_player1_btn_b": "0"})
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self._dirty = False
        self._refresh_list()

    def _delete_remap_file(self) -> None:
        if self._current_entry is None:
            return
        if not confirm_destructive(
            self,
            tr("Удалить ремап"),
            tr("Удалить файл ремапа?\n{path}", path=self._current_entry.file_path),
        ):
            return
        try:
            self._current_entry.file_path.unlink(missing_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self._dirty = False
        self._refresh_list()

    def _copy_to_games(self) -> None:
        if self._current_entry is None or (self._copy_worker and self._copy_worker.isRunning()):
            return
        if self._dirty and not self._confirm_discard_dirty():
            return
        dlg = _PickGamesDialog(self.playlists, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        stems = [s for s in dlg.selected_stems() if is_safe_filename_stem(s)]
        if not stems:
            return
        existing_cnt = sum(
            1
            for st in stems
            if (self.remaps_dir / self._current_entry.core_dir / f"{st}.rmp").exists()
            and (self.remaps_dir / self._current_entry.core_dir / f"{st}.rmp").resolve()
            != self._current_entry.file_path.resolve()
        )
        if existing_cnt > 0 and not confirm_destructive(
            self,
            tr("Перезаписать файлы ремапов"),
            tr("Найдено существующих ремапов: {count}. Перезаписать их?", count=existing_cnt),
        ):
            return

        self.btn_copy_games.setEnabled(False)
        w = _CopyRemapWorker(
            self._current_entry.file_path,
            self.remaps_dir,
            self._current_entry.core_dir,
            stems,
            parent=self,
        )
        w.finished_copy.connect(self._on_copy_finished)
        w.finished.connect(self._on_copy_worker_done)
        self._copy_worker = w
        w.start()

    def _on_copy_worker_done(self) -> None:
        if self._copy_worker is not None:
            self._copy_worker.deleteLater()
            self._copy_worker = None
        if not self._stopping:
            self.btn_copy_games.setEnabled(
                self._current_entry is not None and bool(self.playlists)
            )

    def _on_copy_finished(self, ok: bool, payload: object) -> None:
        if self._stopping:
            return
        if not ok:
            QMessageBox.warning(self, tr("Ошибка"), str(payload))
            return
        QMessageBox.information(
            self, tr("Готово"), tr("Скопировано файлов ремапа: {count}.", count=int(payload))
        )
        self._refresh_list()

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        stop_worker_safely(self._copy_worker, timeout_ms=2000)
        self._copy_worker = None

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

    def _open_remaps_dir(self) -> None:
        if self.remaps_dir.is_dir():
            open_local_path(self.remaps_dir)
        else:
            QMessageBox.warning(
                self,
                tr("Папка не найдена"),
                tr("Директория не существует:\n{path}", path=self.remaps_dir),
            )
