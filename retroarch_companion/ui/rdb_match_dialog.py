"""Dialog for inspecting and renaming playlist entries against a RetroArch .rdb database."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..i18n import tr
from ..playlist_manager import PlaylistDocument
from ..rdb_manager import (
    RdbIndex,
    RdbMatchProposal,
    list_available_rdb_files,
    load_rdb_file,
    match_playlist_to_rdb,
    resolve_rdb_dir,
    resolve_rdb_for_playlist,
)
from .icons import fa_icon
from .qt_utils import configure_resizable_table, reorder_list_inplace
from .searchable_combo import SearchableComboBox


class _ManualRdbPickDialog(QDialog):
    """Subdialog allowing manual selection of any title from the active .rdb index."""

    def __init__(
        self,
        current_label: str,
        rdb_index: RdbIndex,
        candidates: list[tuple[str, float, str]],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Выбор названия из базы RDB"))
        self.setWindowIcon(fa_icon("database", "accent"))
        self.resize(640, 175)

        root = QVBoxLayout(self)
        root.addWidget(QLabel(tr("Игра в плейлисте: {label}", label=current_label)))

        self.combo = SearchableComboBox()
        self.combo.setMaxVisibleItems(20)
        self.combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.combo.setMinimumContentsLength(40)

        seen: set[str] = set()
        for nm, sc, reason in candidates:
            if nm in seen:
                continue
            seen.add(nm)
            self.combo.addItem(f"{nm}  [{int(round(sc * 100))}% — {reason}]", nm)
        for nm in sorted(rdb_index.names_set, key=str.casefold):
            if nm in seen:
                continue
            self.combo.addItem(nm, nm)
        root.addWidget(self.combo)
        root.addStretch()

        btns = QHBoxLayout()
        btns.addStretch()
        btn_ok = QPushButton(tr("Выбрать"))
        btn_ok.setIcon(fa_icon("check", "success"))
        btn_ok.setDefault(True)
        btn_ok.clicked.connect(self.accept)
        btn_cancel = QPushButton(tr("Отмена"))
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_ok)
        btns.addWidget(btn_cancel)
        root.addLayout(btns)

    def selected_name(self) -> str:
        val = self.combo.currentData()
        return str(val or "").strip()


class RdbMatchDialog(QDialog):
    """Match playlist items missing from a RetroArch .rdb database and batch-rename labels."""

    def __init__(
        self,
        doc: PlaylistDocument,
        retroarch_dir: Path,
        *,
        repo_overrides: dict[str, str] | None = None,
        initial_rdb_path: Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.doc = doc
        self.retroarch_dir = Path(retroarch_dir)
        self.repo_overrides = dict(repo_overrides) if repo_overrides else None

        self._rdb_index: RdbIndex | None = None
        self._proposals: list[RdbMatchProposal] = []
        self._visible_proposals: list[RdbMatchProposal] = []
        self._checked_map: dict[int, bool] = {}

        self.setWindowTitle(tr("Сопоставление плейлиста с базой (RDB)"))
        self.setWindowIcon(fa_icon("database", "accent"))
        self.resize(980, 620)

        self._build_ui()
        self._populate_rdb_combo(initial_rdb_path=initial_rdb_path)
        self._on_rdb_selection_changed()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        # Row 1: RDB file selector
        db_row = QHBoxLayout()
        db_row.addWidget(QLabel(tr("База RDB:")))
        self.rdb_combo = SearchableComboBox()
        self.rdb_combo.setMaxVisibleItems(20)
        self.rdb_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.rdb_combo.setMinimumContentsLength(32)
        self.rdb_combo.currentIndexChanged.connect(self._on_rdb_selection_changed)
        db_row.addWidget(self.rdb_combo, 1)

        self.btn_browse_rdb = QPushButton(tr("Обзор .rdb..."))
        self.btn_browse_rdb.setIcon(fa_icon("folder-open", "folder"))
        self.btn_browse_rdb.clicked.connect(self._on_browse_rdb)
        db_row.addWidget(self.btn_browse_rdb)
        root.addLayout(db_row)

        # Row 2: Select all (left above checkboxes) + summary + only matched filter
        ctrl_row = QHBoxLayout()
        self.chk_select_all = QCheckBox(tr("Выделить всё / снять выделение"))
        self.chk_select_all.setEnabled(False)
        self.chk_select_all.clicked.connect(self._on_select_all_clicked)
        ctrl_row.addWidget(self.chk_select_all)

        ctrl_row.addSpacing(12)
        self.summary_lbl = QLabel()
        ctrl_row.addWidget(self.summary_lbl, 1)

        self.chk_only_matched = QCheckBox(tr("Только найденные совпадения"))
        self.chk_only_matched.setChecked(True)
        self.chk_only_matched.toggled.connect(lambda _chk: self._rebuild_table())
        ctrl_row.addWidget(self.chk_only_matched)
        root.addLayout(ctrl_row)

        # Row 3: Proposals table
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            [
                tr("Текущее название (label)"),
                tr("Название в базе (RDB)"),
                tr("Совпадение"),
                tr("Путь к ROM"),
            ]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        configure_resizable_table(
            self.table,
            [260, 290, 160, 220],
            on_sort=lambda perm: reorder_list_inplace(self._visible_proposals, perm),
        )
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.doubleClicked.connect(self._on_pick_manual)
        self.table.itemSelectionChanged.connect(self._sync_manual_button)
        root.addWidget(self.table, 1)

        # Row 4: Options
        opts_row = QHBoxLayout()
        self.chk_sync_thumbs = QCheckBox(
            tr("Переименовать совпадающие локальные миниатюры (Snaps/Titles/Boxarts)")
        )
        self.chk_sync_thumbs.setChecked(True)
        opts_row.addWidget(self.chk_sync_thumbs)

        self.chk_update_db_name = QCheckBox(
            tr("Обновить db_name по выбранной базе RDB")
        )
        self.chk_update_db_name.setChecked(True)
        opts_row.addWidget(self.chk_update_db_name)
        opts_row.addStretch()
        root.addLayout(opts_row)

        # Row 5: Dialog buttons
        btn_row = QHBoxLayout()
        self.btn_pick_manual = QPushButton(tr("Выбрать вручную..."))
        self.btn_pick_manual.setIcon(fa_icon("magnifying-glass", "primary"))
        self.btn_pick_manual.setEnabled(False)
        self.btn_pick_manual.clicked.connect(self._on_pick_manual)
        btn_row.addWidget(self.btn_pick_manual)

        btn_row.addStretch()

        self.btn_apply = QPushButton(tr("Применить переименование"))
        self.btn_apply.setIcon(fa_icon("check", "success"))
        self.btn_apply.setEnabled(False)
        self.btn_apply.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_apply)

        btn_cancel = QPushButton(tr("Отмена"))
        btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(btn_cancel)
        root.addLayout(btn_row)

    def _populate_rdb_combo(self, initial_rdb_path: Path | None = None) -> None:
        files = list_available_rdb_files(self.retroarch_dir)
        resolved = resolve_rdb_for_playlist(
            self.retroarch_dir,
            self.doc,
            repo_overrides=self.repo_overrides,
            custom_rdb=initial_rdb_path,
        )

        self.rdb_combo.blockSignals(True)
        try:
            self.rdb_combo.clear()
            for p in files:
                self.rdb_combo.addItem(p.stem, str(p))
            if resolved is not None:
                idx = self.rdb_combo.findData(str(resolved))
                if idx < 0:
                    self.rdb_combo.insertItem(0, f"{resolved.stem} ({resolved.name})", str(resolved))
                    idx = 0
                self.rdb_combo.setCurrentIndex(idx)
            elif self.rdb_combo.count() == 0:
                self.rdb_combo.addItem(tr("Файлы .rdb не найдены (выберите вручную)"), "")
        finally:
            self.rdb_combo.blockSignals(False)

    def _on_browse_rdb(self) -> None:
        start_dir = resolve_rdb_dir(self.retroarch_dir) or self.retroarch_dir
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            tr("Выберите файл базы RetroArch (.rdb)"),
            str(start_dir),
            "RetroArch Database (*.rdb)",
        )
        if not chosen:
            return
        p = Path(chosen)
        idx = self.rdb_combo.findData(str(p))
        if idx < 0:
            self.rdb_combo.blockSignals(True)
            self.rdb_combo.insertItem(0, p.stem, str(p))
            self.rdb_combo.blockSignals(False)
            idx = 0
        self.rdb_combo.setCurrentIndex(idx)

    def _on_rdb_selection_changed(self) -> None:
        raw = str(self.rdb_combo.currentData() or "").strip()
        if not raw:
            self._rdb_index = None
            self._proposals = []
            self._checked_map.clear()
            self._rebuild_table()
            return

        rdb_path = Path(raw)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self._rdb_index = load_rdb_file(rdb_path)
            self._proposals = match_playlist_to_rdb(self.doc, self._rdb_index)
            self._checked_map = {p.doc_index: p.auto_selected for p in self._proposals}
        except Exception as exc:
            QMessageBox.warning(
                self,
                tr("Ошибка чтения RDB"),
                tr("Не удалось прочитать файл базы «{name}»:\n{error}", name=rdb_path.name, error=exc),
            )
            self._rdb_index = None
            self._proposals = []
            self._checked_map.clear()
        finally:
            QApplication.restoreOverrideCursor()

        self._rebuild_table()

    def _rebuild_table(self) -> None:
        only_matched = self.chk_only_matched.isChecked()
        self._visible_proposals = [
            p for p in self._proposals if (not only_matched or bool(p.matched_name))
        ]

        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(self._visible_proposals))
            for row, p in enumerate(self._visible_proposals):
                it_cur = QTableWidgetItem(p.current_label)
                it_cur.setData(Qt.ItemDataRole.UserRole, p.doc_index)
                if p.matched_name:
                    it_cur.setFlags(it_cur.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    checked = self._checked_map.get(p.doc_index, False)
                    it_cur.setCheckState(
                        Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
                    )
                else:
                    it_cur.setFlags(it_cur.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)

                it_target = QTableWidgetItem(p.matched_name if p.matched_name else "—")
                if p.matched_name:
                    score_txt = f"{int(round(p.score * 100))}% ({p.reason})"
                    it_score = QTableWidgetItem(score_txt)
                    it_score.setForeground(
                        QColor("#7ce38b") if p.score >= 0.85 else QColor("#ffcf66")
                    )
                else:
                    it_score = QTableWidgetItem(tr("Не найдено"))
                    it_score.setForeground(QColor("#ff7b72"))

                it_rom = QTableWidgetItem(p.rom_path)
                self.table.setItem(row, 0, it_cur)
                self.table.setItem(row, 1, it_target)
                self.table.setItem(row, 2, it_score)
                self.table.setItem(row, 3, it_rom)
        finally:
            self.table.setUpdatesEnabled(True)
            self.table.blockSignals(False)

        self._update_summary()
        self._sync_select_all()
        self._sync_manual_button()

    def _update_summary(self) -> None:
        if self._rdb_index is None:
            self.summary_lbl.setText(tr("База RDB не выбрана"))
            return
        total = len(self.doc.items)
        missing = len(self._proposals)
        matched = sum(1 for p in self._proposals if p.matched_name)
        in_db = max(0, total - missing)
        self.summary_lbl.setText(
            tr(
                "В базе: {in_db}/{total} | Отсутствуют: {missing} | Найдены совпадения: {matched}",
                in_db=in_db,
                total=total,
                missing=missing,
                matched=matched,
            )
        )

    def _sync_manual_button(self) -> None:
        has_sel = self._rdb_index is not None and bool(self.table.selectionModel().selectedRows())
        self.btn_pick_manual.setEnabled(has_sel)

    def _sync_select_all(self) -> None:
        checkable_rows = [
            row
            for row, p in enumerate(self._visible_proposals)
            if p.matched_name
        ]
        checked_visible = sum(
            1
            for row in checkable_rows
            if (it := self.table.item(row, 0)) is not None
            and it.checkState() == Qt.CheckState.Checked
        )
        self.chk_select_all.blockSignals(True)
        try:
            if not checkable_rows:
                self.chk_select_all.setEnabled(False)
                self.chk_select_all.setCheckState(Qt.CheckState.Unchecked)
            else:
                self.chk_select_all.setEnabled(True)
                if checked_visible == len(checkable_rows):
                    self.chk_select_all.setCheckState(Qt.CheckState.Checked)
                elif checked_visible == 0:
                    self.chk_select_all.setCheckState(Qt.CheckState.Unchecked)
                else:
                    self.chk_select_all.setCheckState(Qt.CheckState.PartiallyChecked)
        finally:
            self.chk_select_all.blockSignals(False)

        total_selected = sum(
            1
            for p in self._proposals
            if p.matched_name and self._checked_map.get(p.doc_index, False)
        )
        self.btn_apply.setEnabled(total_selected > 0)

    def _on_select_all_clicked(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self.table.blockSignals(True)
        try:
            for row, p in enumerate(self._visible_proposals):
                if not p.matched_name:
                    continue
                self._checked_map[p.doc_index] = checked
                it = self.table.item(row, 0)
                if it is not None:
                    it.setCheckState(state)
        finally:
            self.table.blockSignals(False)
        self._sync_select_all()

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        doc_idx = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(doc_idx, int):
            self._checked_map[doc_idx] = item.checkState() == Qt.CheckState.Checked
        self._sync_select_all()

    def _on_pick_manual(self) -> None:
        if self._rdb_index is None:
            return
        rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        if not rows:
            return
        row = rows[0]
        if not (0 <= row < len(self._visible_proposals)):
            return
        prop = self._visible_proposals[row]
        dlg = _ManualRdbPickDialog(
            prop.current_label,
            self._rdb_index,
            prop.candidates,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        chosen = dlg.selected_name()
        if not chosen:
            return
        prop.matched_name = chosen
        prop.score = 1.0
        prop.reason = tr("Выбор вручную")
        prop.auto_selected = True
        self._checked_map[prop.doc_index] = True
        self._rebuild_table()

    def selected_rdb_path(self) -> Path | None:
        if self._rdb_index is not None and self._rdb_index.file_path is not None:
            return self._rdb_index.file_path
        raw = str(self.rdb_combo.currentData() or "").strip()
        return Path(raw) if raw else None

    def selected_renames(self) -> list[tuple[int, str]]:
        return [
            (p.doc_index, p.matched_name)
            for p in self._proposals
            if p.matched_name and self._checked_map.get(p.doc_index, False)
        ]

    def sync_thumbnails_enabled(self) -> bool:
        return self.chk_sync_thumbs.isChecked()

    def update_db_name_enabled(self) -> bool:
        return self.chk_update_db_name.isChecked()
