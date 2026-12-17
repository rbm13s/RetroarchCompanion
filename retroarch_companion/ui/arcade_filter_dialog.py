"""Arcade Multifilter dialog: filter MAME/FBNeo sets by DAT, catver.ini, nplayers.ini, split by genre, and export."""

from __future__ import annotations

import threading
from pathlib import Path

from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..arcade_multifilter import (
    ArcadeExportSummary,
    ArcadeFilterResult,
    ArcadeMultifilterOptions,
    CatverEntry,
    export_arcade_filter_result,
    parse_catver_ini,
    parse_nplayers_ini,
    plan_arcade_filter,
)
from ..config import AppConfig
from ..i18n import tr
from ..playlist_manager import ArcadeDatEntry, parse_arcade_dat_entries
from .icons import fa_icon
from .qt_utils import configure_resizable_table, stop_worker_safely


class _ArcadeExportWorker(QThread):
    progress = pyqtSignal(int, int, str)
    finished_summary = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(
        self,
        result: ArcadeFilterResult,
        dest_dir: Path | None,
        playlists_dir: Path | None,
        playlist_name: str,
        path_prefix: str,
        core_path: str,
        core_name: str,
        split_by_genre: bool,
        overwrite: bool,
    ) -> None:
        super().__init__()
        self._result = result
        self._dest_dir = dest_dir
        self._playlists_dir = playlists_dir
        self._playlist_name = playlist_name
        self._path_prefix = path_prefix
        self._core_path = core_path
        self._core_name = core_name
        self._split_by_genre = split_by_genre
        self._overwrite = overwrite
        self._cancel = threading.Event()

    def request_cancel(self) -> None:
        self._cancel.set()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            summary = export_arcade_filter_result(
                self._result,
                self._dest_dir,
                playlists_dir=self._playlists_dir,
                playlist_name=self._playlist_name,
                path_prefix=self._path_prefix,
                core_path=self._core_path,
                core_name=self._core_name,
                split_by_genre=self._split_by_genre,
                overwrite=self._overwrite,
                progress_cb=lambda cur, tot, text: self.progress.emit(cur, tot, text),
                cancel_event=self._cancel,
            )
            self.finished_summary.emit(summary)
        except Exception as exc:
            self.failed.emit(str(exc))


class _ArcadePreviewWorker(QThread):
    finished_preview = pyqtSignal(object, object, object)  # dat_entries, nplayers, plan
    failed = pyqtSignal(str, str)  # title, err

    def __init__(
        self,
        rom_dir: Path,
        dat_path: Path | None,
        catver: dict[str, CatverEntry] | None,
        nplayers_path: Path | None,
        opts: ArcadeFilterOptions,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._rom_dir = rom_dir
        self._dat_path = dat_path
        self._catver = catver
        self._nplayers_path = nplayers_path
        self._opts = opts

    def run(self) -> None:
        dat_entries = None
        if self._dat_path is not None:
            try:
                dat_entries = parse_arcade_dat_entries(self._dat_path)
            except Exception as exc:
                self.failed.emit(tr("Ошибка чтения DAT"), str(exc))
                return
        nplayers = None
        if self._nplayers_path is not None:
            try:
                nplayers = parse_nplayers_ini(self._nplayers_path)
            except Exception as exc:
                self.failed.emit(tr("Ошибка чтения nplayers.ini"), str(exc))
                return
        try:
            plan = plan_arcade_filter(
                self._rom_dir, dat_entries, self._catver, nplayers, self._opts
            )
            self.finished_preview.emit(dat_entries, nplayers, plan)
        except Exception as exc:
            self.failed.emit(tr("Ошибка экспорта"), str(exc))


class ArcadeFilterDialog(QDialog):
    """Curate MAME/FBNeo arcade sets using XML/CMP DAT, catver.ini, and nplayers.ini."""

    def __init__(
        self,
        config: AppConfig,
        *,
        default_core_path: str = "DETECT",
        default_core_name: str = "DETECT",
        default_playlist_name: str = "MAME",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self._default_core_path = default_core_path or "DETECT"
        self._default_core_name = default_core_name or "DETECT"
        self._dat_entries: dict[str, ArcadeDatEntry] | None = None
        self._catver: dict[str, CatverEntry] | None = None
        self._nplayers: dict[str, str] | None = None
        self._plan: ArcadeFilterResult | None = None
        self._worker: _ArcadeExportWorker | None = None
        self._preview_worker: _ArcadePreviewWorker | None = None
        self._stopping = False
        self.playlists_modified: bool = False

        self.setWindowTitle(tr("Аркадный мультифильтр (MAME / FBNeo)"))
        self.setWindowIcon(fa_icon("filter", "accent"))
        self.resize(980, 720)
        self._build_ui(default_playlist_name)

    def _build_ui(self, default_playlist_name: str) -> None:
        root = QVBoxLayout(self)

        # Sources group
        src_box = QGroupBox(tr("Источники (папка ROM, DAT, catver.ini, nplayers.ini)"))
        src_form = QFormLayout(src_box)

        self.rom_dir_edit = QLineEdit()
        self.rom_dir_edit.setPlaceholderText(tr("Папка с аркадными ROM (.zip / .7z)..."))
        src_form.addRow(
            tr("Папка ROM:"),
            self._path_row(self.rom_dir_edit, self._on_browse_rom_dir),
        )

        self.dat_edit = QLineEdit(self.config.arcade_dat_path.strip())
        self.dat_edit.setPlaceholderText(tr("Необязательно: MAME / FBNeo .dat (.xml)..."))
        src_form.addRow(
            tr("Arcade DAT:"),
            self._path_row(self.dat_edit, self._on_browse_dat),
        )

        self.catver_edit = QLineEdit()
        self.catver_edit.setPlaceholderText(tr("Необязательно: catver.ini (жанры и Mature)..."))
        src_form.addRow(
            "catver.ini:",
            self._path_row(self.catver_edit, self._on_browse_catver),
        )

        self.nplayers_edit = QLineEdit()
        self.nplayers_edit.setPlaceholderText(tr("Необязательно: nplayers.ini (число игроков)..."))
        src_form.addRow(
            "nplayers.ini:",
            self._path_row(self.nplayers_edit, self._on_browse_nplayers),
        )
        root.addWidget(src_box)

        # Middle splitter: left filters, right preview table
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left = QWidget()
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)

        self.chk_no_bios = QCheckBox(tr("Исключить BIOS и системные устройства"))
        self.chk_no_bios.setChecked(True)
        left_lay.addWidget(self.chk_no_bios)

        self.chk_no_clones = QCheckBox(tr("Исключить клоны (только parent-игры)"))
        self.chk_no_clones.setChecked(True)
        left_lay.addWidget(self.chk_no_clones)

        self.chk_no_prelim = QCheckBox(tr("Исключить нерабочие (preliminary)"))
        self.chk_no_prelim.setChecked(True)
        left_lay.addWidget(self.chk_no_prelim)

        self.chk_no_mature = QCheckBox(tr("Исключить Mature / Adult (из catver.ini)"))
        self.chk_no_mature.setChecked(True)
        left_lay.addWidget(self.chk_no_mature)

        cat_hdr = QHBoxLayout()
        cat_hdr.addWidget(QLabel(tr("Жанры (catver.ini):")))
        cat_hdr.addStretch()
        btn_cat_all = QPushButton(tr("Все"))
        btn_cat_all.clicked.connect(lambda: self._set_cat_checks(True))
        cat_hdr.addWidget(btn_cat_all)
        btn_cat_none = QPushButton(tr("Ничего"))
        btn_cat_none.clicked.connect(lambda: self._set_cat_checks(False))
        cat_hdr.addWidget(btn_cat_none)
        left_lay.addLayout(cat_hdr)

        self.cat_list = QListWidget()
        left_lay.addWidget(self.cat_list, 1)

        manual_form = QFormLayout()
        self.manual_inc_edit = QLineEdit()
        self.manual_inc_edit.setPlaceholderText("Shooter|Fighter|Platform")
        manual_form.addRow(tr("Включить (через |):"), self.manual_inc_edit)

        self.manual_exc_edit = QLineEdit("Mahjong|Casino|Quiz|Gambling")
        self.manual_exc_edit.setPlaceholderText("Mahjong|Casino|Quiz")
        manual_form.addRow(tr("Исключить (через |):"), self.manual_exc_edit)
        left_lay.addLayout(manual_form)

        self.btn_preview = QPushButton(tr("Просканировать и показать результат"))
        self.btn_preview.setIcon(fa_icon("magnifying-glass", "primary"))
        self.btn_preview.clicked.connect(self._on_scan_preview)
        left_lay.addWidget(self.btn_preview)

        splitter.addWidget(left)

        right = QWidget()
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(0, 0, 0, 0)

        self.summary_lbl = QLabel(tr("Выберите папку ROM и нажмите «Просканировать»."))
        self.summary_lbl.setWordWrap(True)
        right_lay.addWidget(self.summary_lbl)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            [tr("ROM"), tr("Название"), tr("Жанр"), tr("Игроки")]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(self.table, [110, 300, 170, 90])
        right_lay.addWidget(self.table, 1)

        splitter.addWidget(right)
        splitter.setSizes([340, 620])
        root.addWidget(splitter, 1)

        # Output / Export group
        out_box = QGroupBox(tr("Экспорт плейлистов и ROM-файлов"))
        out_form = QFormLayout(out_box)

        pl_opts = QHBoxLayout()
        self.chk_write_playlists = QCheckBox(tr("Создать плейлист(ы) .lpl в RetroArch"))
        self.chk_write_playlists.setChecked(True)
        pl_opts.addWidget(self.chk_write_playlists)

        self.chk_split_genre = QCheckBox(tr("Разбить по жанрам (отдельный .lpl на жанр)"))
        self.chk_split_genre.setChecked(False)
        pl_opts.addWidget(self.chk_split_genre)
        pl_opts.addStretch()
        out_form.addRow(pl_opts)

        name_row = QHBoxLayout()
        self.pl_name_edit = QLineEdit(default_playlist_name or "MAME")
        name_row.addWidget(self.pl_name_edit, 1)
        name_row.addWidget(QLabel(tr("Префикс пути ROM:")))
        self.prefix_edit = QLineEdit()
        self.prefix_edit.setPlaceholderText("/media/roms/mame")
        name_row.addWidget(self.prefix_edit, 1)
        out_form.addRow(tr("Базовое имя плейлиста:"), name_row)

        self.chk_copy_roms = QCheckBox(
            tr("Копировать отфильтрованные ROM + BIOS/parent + CHD в папку:")
        )
        self.chk_copy_roms.setChecked(False)
        out_form.addRow(self.chk_copy_roms)

        self.dest_dir_edit = QLineEdit()
        self.dest_dir_edit.setEnabled(False)
        self.dest_dir_edit.setPlaceholderText(tr("Целевая папка для экспорта ROM..."))
        dest_row = self._path_row(self.dest_dir_edit, self._on_browse_dest_dir)
        out_form.addRow(tr("Папка экспорта:"), dest_row)
        self.chk_copy_roms.toggled.connect(self.dest_dir_edit.setEnabled)

        deps_row = QHBoxLayout()
        self.chk_inc_deps = QCheckBox(tr("Подтянуть BIOS / parent-зависимости из DAT"))
        self.chk_inc_deps.setChecked(True)
        deps_row.addWidget(self.chk_inc_deps)
        self.chk_inc_chd = QCheckBox(tr("Копировать папки/файлы CHD"))
        self.chk_inc_chd.setChecked(True)
        deps_row.addWidget(self.chk_inc_chd)
        deps_row.addStretch()
        out_form.addRow(deps_row)

        root.addWidget(out_box)

        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        root.addWidget(self.progress_bar)

        btns = QHBoxLayout()
        btns.addStretch()
        self.btn_export = QPushButton(tr("Выполнить экспорт"))
        self.btn_export.setIcon(fa_icon("check", "success"))
        self.btn_export.setEnabled(False)
        self.btn_export.clicked.connect(self._on_export)
        btns.addWidget(self.btn_export)

        self.btn_cancel_op = QPushButton(tr("Отменить операцию"))
        self.btn_cancel_op.setVisible(False)
        self.btn_cancel_op.clicked.connect(self._on_cancel_worker)
        btns.addWidget(self.btn_cancel_op)

        self.btn_close = QPushButton(tr("Закрыть"))
        self.btn_close.clicked.connect(self.accept)
        btns.addWidget(self.btn_close)
        root.addLayout(btns)

    def _path_row(self, edit: QLineEdit, browse_cb) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(edit, 1)
        btn = QPushButton(tr("Обзор..."))
        btn.setIcon(fa_icon("folder-open", "folder"))
        btn.clicked.connect(browse_cb)
        lay.addWidget(btn)
        return w

    def _set_cat_checks(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for i in range(self.cat_list.count()):
            self.cat_list.item(i).setCheckState(state)

    def _on_browse_rom_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, tr("Выберите папку с аркадными ROM"), self.rom_dir_edit.text() or self.config.retroarch_dir
        )
        if chosen:
            self.rom_dir_edit.setText(chosen)

    def _on_browse_dat(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            tr("Выберите Arcade DAT-файл (MAME / FBNeo)"),
            self.dat_edit.text() or self.config.retroarch_dir,
            "Arcade DAT (*.dat *.xml);;All files (*)",
        )
        if chosen:
            self.dat_edit.setText(chosen)

    def _on_browse_catver(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            tr("Выберите catver.ini"),
            self.catver_edit.text() or self.config.retroarch_dir,
            "INI files (*.ini);;All files (*)",
        )
        if chosen:
            self.catver_edit.setText(chosen)
            self._load_catver_categories(Path(chosen))

    def _on_browse_nplayers(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            tr("Выберите nplayers.ini"),
            self.nplayers_edit.text() or self.config.retroarch_dir,
            "INI files (*.ini);;All files (*)",
        )
        if chosen:
            self.nplayers_edit.setText(chosen)

    def _on_browse_dest_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, tr("Выберите целевую папку для экспорта ROM"), self.dest_dir_edit.text() or ""
        )
        if chosen:
            self.dest_dir_edit.setText(chosen)
            self.chk_copy_roms.setChecked(True)

    def _load_catver_categories(self, path: Path) -> None:
        try:
            self._catver = parse_catver_ini(path)
        except Exception as exc:
            QMessageBox.warning(self, tr("Ошибка чтения catver.ini"), str(exc))
            return
        cats = sorted({e.category for e in self._catver.values() if e.category}, key=str.casefold)
        self.cat_list.clear()
        for cat in cats:
            item = QListWidgetItem(cat)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.cat_list.addItem(item)

    def _build_options(self) -> ArcadeMultifilterOptions:
        inc_cats: set[str] = set()
        if self.cat_list.count() > 0:
            checked = {
                self.cat_list.item(i).text()
                for i in range(self.cat_list.count())
                if self.cat_list.item(i).checkState() == Qt.CheckState.Checked
            }
            if len(checked) < self.cat_list.count():
                inc_cats = checked
        return ArcadeMultifilterOptions(
            exclude_bios_device=self.chk_no_bios.isChecked(),
            exclude_clones=self.chk_no_clones.isChecked(),
            exclude_preliminary=self.chk_no_prelim.isChecked(),
            exclude_mature=self.chk_no_mature.isChecked(),
            include_categories=frozenset(inc_cats),
            manual_include=self.manual_inc_edit.text().strip(),
            manual_exclude=self.manual_exc_edit.text().strip(),
            include_bios_dependencies=self.chk_inc_deps.isChecked(),
            include_chd=self.chk_inc_chd.isChecked(),
        )

    def _on_scan_preview(self) -> None:
        rom_raw = self.rom_dir_edit.text().strip()
        if not rom_raw or not Path(rom_raw).is_dir():
            QMessageBox.warning(
                self,
                tr("Папка ROM не выбрана"),
                tr("Укажите существующую папку с аркадными ROM-файлами."),
            )
            return

        dat_raw = self.dat_edit.text().strip()
        cat_raw = self.catver_edit.text().strip()
        if cat_raw:
            if self._catver is None or self.cat_list.count() == 0:
                self._load_catver_categories(Path(cat_raw))
        else:
            self._catver = None
        np_raw = self.nplayers_edit.text().strip()
        opts = self._build_options()

        if self._preview_worker is not None:
            stop_worker_safely(self._preview_worker, timeout_ms=1000)
            self._preview_worker = None
        self.btn_preview.setEnabled(False)
        self.btn_export.setEnabled(False)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        w = _ArcadePreviewWorker(
            Path(rom_raw),
            Path(dat_raw) if dat_raw else None,
            self._catver,
            Path(np_raw) if np_raw else None,
            opts,
            parent=self,
        )
        w.finished_preview.connect(self._on_preview_ready)
        w.failed.connect(self._on_preview_failed)
        w.finished.connect(w.deleteLater)
        self._preview_worker = w
        w.start()

    def _on_preview_failed(self, title: str, err: str) -> None:
        self._preview_worker = None
        if self._stopping:
            return
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setVisible(False)
        self.btn_preview.setEnabled(True)
        QMessageBox.warning(self, title, err)

    def _on_preview_ready(self, dat_entries, nplayers, plan: ArcadeFilterResult) -> None:
        self._preview_worker = None
        if self._stopping:
            return
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setVisible(False)
        self.btn_preview.setEnabled(True)
        self._dat_entries = dat_entries
        self._nplayers = nplayers
        self._plan = plan

        self.table.setRowCount(len(self._plan.matched))
        for row, game in enumerate(self._plan.matched):
            self.table.setItem(row, 0, QTableWidgetItem(game.short_name))
            self.table.setItem(row, 1, QTableWidgetItem(game.label))
            self.table.setItem(row, 2, QTableWidgetItem(game.full_category or "—"))
            self.table.setItem(row, 3, QTableWidgetItem(game.nplayers or "—"))

        self.summary_lbl.setText(
            tr(
                "Всего ROM: {total} | Отобрано: {matched} | Зависимости BIOS/parent: {deps} | CHD: {chds} | Пропущено (BIOS: {sb}, клоны: {sc}, нерабочие: {sp}, Mature: {sm}, жанр: {sg})",
                total=self._plan.total_scanned,
                matched=len(self._plan.matched),
                deps=len(self._plan.dependency_roms),
                chds=len(self._plan.chd_paths),
                sb=self._plan.skipped_bios,
                sc=self._plan.skipped_clones,
                sp=self._plan.skipped_preliminary,
                sm=self._plan.skipped_mature,
                sg=self._plan.skipped_category,
            )
        )
        self.btn_export.setEnabled(bool(self._plan.matched))

    def _on_export(self) -> None:
        if self._plan is None or not self._plan.matched:
            return
        copy_roms = self.chk_copy_roms.isChecked()
        write_pl = self.chk_write_playlists.isChecked()
        if not copy_roms and not write_pl:
            QMessageBox.warning(
                self,
                tr("Не выбрано действие"),
                tr("Включите создание плейлиста .lpl и/или копирование ROM-файлов."),
            )
            return

        dest_dir: Path | None = None
        if copy_roms:
            raw_dest = self.dest_dir_edit.text().strip()
            if not raw_dest:
                QMessageBox.warning(
                    self,
                    tr("Папка экспорта не указана"),
                    tr("Укажите целевую папку для копирования ROM-файлов."),
                )
                return
            dest_dir = Path(raw_dest)

        playlists_dir = (
            Path(self.config.retroarch_dir) / "playlists"
            if write_pl and self.config.is_valid_retroarch_dir()
            else None
        )

        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self.btn_export.setEnabled(False)
        self.btn_preview.setEnabled(False)
        self.btn_cancel_op.setVisible(True)

        self._worker = _ArcadeExportWorker(
            result=self._plan,
            dest_dir=dest_dir,
            playlists_dir=playlists_dir,
            playlist_name=self.pl_name_edit.text().strip() or "MAME",
            path_prefix=self.prefix_edit.text().strip(),
            core_path=self._default_core_path,
            core_name=self._default_core_name,
            split_by_genre=self.chk_split_genre.isChecked(),
            overwrite=False,
        )
        self._worker.progress.connect(self._on_worker_progress)
        self._worker.finished_summary.connect(self._on_worker_done)
        self._worker.failed.connect(self._on_worker_failed)
        self._worker.finished.connect(self._worker.deleteLater)
        self._worker.start()

    def _on_worker_progress(self, current: int, total: int, label: str) -> None:
        if self._stopping:
            return
        self.progress_bar.setMaximum(max(1, total))
        self.progress_bar.setValue(current)
        self.progress_bar.setFormat(f"{current}/{total} — {label}")

    def _on_cancel_worker(self) -> None:
        if self._worker is not None:
            self._worker.cancel()

    def _reset_worker_ui(self) -> None:
        self.btn_cancel_op.setVisible(False)
        self.btn_preview.setEnabled(True)
        self.btn_export.setEnabled(bool(self._plan and self._plan.matched))
        self._worker = None

    def _on_worker_done(self, summary: ArcadeExportSummary) -> None:
        if self._stopping:
            return
        self._reset_worker_ui()
        if summary.playlists_written:
            self.playlists_modified = True
        msg = tr(
            "Готово!\nСкопировано ROM: {roms} (пропущено существующих: {skip})\nЗависимостей BIOS/parent: {deps}\nCHD: {chds}\nСоздано плейлистов: {pls}",
            roms=summary.copied_roms,
            skip=summary.skipped_existing_roms,
            deps=summary.copied_deps,
            chds=summary.copied_chds,
            pls=len(summary.playlists_written),
        )
        if summary.cancelled:
            msg = tr("Операция отменена.\n") + msg
        if summary.errors:
            msg += "\n\n" + tr("Ошибки ({count}):", count=len(summary.errors)) + "\n" + "\n".join(summary.errors[:10])
        QMessageBox.information(self, tr("Аркадный мультифильтр"), msg)

    def _on_worker_failed(self, err: str) -> None:
        if self._stopping:
            return
        self._reset_worker_ui()
        QMessageBox.warning(self, tr("Ошибка экспорта"), err)

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        if self._preview_worker is not None:
            stop_worker_safely(self._preview_worker, timeout_ms=1500)
            self._preview_worker = None
        if self._worker is not None:
            stop_worker_safely(self._worker, timeout_ms=2000)
            self._worker = None

    def done(self, result: int) -> None:
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._stop_workers()
        super().closeEvent(event)
