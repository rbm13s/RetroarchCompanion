"""Dialog for creating a 7z backup of RetroArch saves, configs, and assets."""

from __future__ import annotations

import threading
from datetime import date
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .. import APP_SHORT_NAME
from ..backup_manager import (
    BackupCategory,
    BackupRestoreCategory,
    BackupRestoreSummary,
    create_7z_backup,
    discover_backup_categories,
    find_7z_executable,
    inspect_7z_backup,
    restore_7z_backup,
)
from ..bin_downloader import BinDownloadCancelled, download_7z_to_bin
from ..config import PROJECT_ROOT
from ..i18n import tr
from ..models import format_bytes
from .icons import fa_icon
from .qt_utils import (
    configure_resizable_table,
    confirm_destructive,
    escape_html,
    reorder_list_inplace,
    stop_worker_safely,
)


class _BackupScanWorker(QThread):
    finished_scan = pyqtSignal(object)  # list[BackupCategory]
    error_occurred = pyqtSignal(str)

    def __init__(self, retroarch_dir: Path, parent=None) -> None:
        super().__init__(parent)
        self.retroarch_dir = retroarch_dir
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            cats = discover_backup_categories(
                self.retroarch_dir,
                is_cancelled=lambda: self._cancelled,
            )
            if not self._cancelled:
                self.finished_scan.emit(cats)
        except InterruptedError:
            pass
        except Exception as exc:
            if not self._cancelled:
                self.error_occurred.emit(str(exc))


class _BackupCreateWorker(QThread):
    progress = pyqtSignal(int, str)
    finished_backup = pyqtSignal(bool, str)  # ok, message

    def __init__(
        self,
        retroarch_dir: Path,
        rel_paths: list[str],
        dest_archive: Path,
        seven_zip_exe: Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.retroarch_dir = retroarch_dir
        self.rel_paths = rel_paths
        self.dest_archive = dest_archive
        self.seven_zip_exe = seven_zip_exe
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            archive = create_7z_backup(
                retroarch_dir=self.retroarch_dir,
                rel_paths=self.rel_paths,
                dest_archive=self.dest_archive,
                seven_zip_exe=self.seven_zip_exe,
                on_progress=lambda pct, msg: self.progress.emit(pct, msg),
                is_cancelled=lambda: self._cancelled,
            )
            size_str = format_bytes(archive.stat().st_size) if archive.is_file() else "—"
            self.finished_backup.emit(
                True,
                tr("Бэкап создан: {path} ({size})", path=archive, size=size_str),
            )
        except InterruptedError as exc:
            self.finished_backup.emit(False, str(exc))
        except Exception as exc:
            self.finished_backup.emit(False, str(exc))


class BackupDialog(QDialog):
    """Interactive 7z backup builder with per-category disk size breakdown."""

    def __init__(self, retroarch_dir: Path, parent=None) -> None:
        super().__init__(parent)
        self.retroarch_dir = Path(retroarch_dir)
        self._seven_zip_exe = find_7z_executable()
        self._categories: list[BackupCategory] = []
        self._scan_worker: _BackupScanWorker | None = None
        self._create_worker: _BackupCreateWorker | None = None
        self._dl_7z_worker: _SevenZipDownloadWorker | None = None
        self._stopping = False

        self.setWindowTitle(tr("Создать бэкап RetroArch (.7z)"))
        self.setWindowIcon(fa_icon("file-zipper", "primary"))
        self.resize(780, 520)

        self._build_ui()
        self._start_scan()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        hdr_row = QHBoxLayout()
        self.hdr_lbl = QLabel()
        self.hdr_lbl.setWordWrap(True)
        hdr_row.addWidget(self.hdr_lbl, 1)
        self.btn_download_7z = QPushButton(tr("Скачать 7-Zip"))
        self.btn_download_7z.setIcon(fa_icon("download", "primary"))
        self.btn_download_7z.setToolTip(tr("Скачать официальный автономный 7za.exe (ip7z/7zip) в папку bin/"))
        self.btn_download_7z.clicked.connect(self._start_download_7z)
        hdr_row.addWidget(self.btn_download_7z)
        root.addLayout(hdr_row)
        self._refresh_7z_header()

        presets_row = QHBoxLayout()
        self.btn_select_important = QPushButton(tr("Выбрать важные (сохранения + конфиги)"))
        self.btn_select_important.setIcon(fa_icon("shield-halved", "success"))
        self.btn_select_important.clicked.connect(lambda: self._apply_preset("important"))
        presets_row.addWidget(self.btn_select_important)

        self.btn_select_all = QPushButton(tr("Выбрать всё"))
        self.btn_select_all.setIcon(fa_icon("check", "primary"))
        self.btn_select_all.clicked.connect(lambda: self._apply_preset("all"))
        presets_row.addWidget(self.btn_select_all)

        self.btn_select_none = QPushButton(tr("Снять всё"))
        self.btn_select_none.setIcon(fa_icon("ban", "warning"))
        self.btn_select_none.clicked.connect(lambda: self._apply_preset("none"))
        presets_row.addWidget(self.btn_select_none)
        presets_row.addStretch()
        root.addLayout(presets_row)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            [tr("Раздел"), tr("Пути"), tr("Файлов"), tr("Размер")]
        )
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.table,
            [260, 220, 90, 110],
            on_sort=lambda perm: reorder_list_inplace(self._categories, perm),
        )
        self.table.itemChanged.connect(lambda _it: self._update_selected_summary())
        root.addWidget(self.table, 1)

        self.summary_lbl = QLabel(tr("Подсчёт размеров..."))
        root.addWidget(self.summary_lbl)

        dest_row = QHBoxLayout()
        dest_row.addWidget(QLabel(tr("Архив .7z:")))
        default_name = f"{APP_SHORT_NAME}_backup_{date.today():%Y-%m-%d}.7z"
        default_path = PROJECT_ROOT / "backups" / default_name
        self.dest_edit = QLineEdit(str(default_path))
        dest_row.addWidget(self.dest_edit, 1)

        self.btn_browse_dest = QPushButton(tr("Обзор..."))
        self.btn_browse_dest.setIcon(fa_icon("folder-open", "folder"))
        self.btn_browse_dest.clicked.connect(self._browse_dest)
        dest_row.addWidget(self.btn_browse_dest)
        root.addLayout(dest_row)

        prog_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        prog_row.addWidget(self.progress_bar, 1)

        self.status_lbl = QLabel(tr("Сканирование..."))
        self.status_lbl.setMinimumWidth(240)
        prog_row.addWidget(self.status_lbl)
        root.addLayout(prog_row)

        btn_row = QHBoxLayout()
        self.btn_restore = QPushButton(tr("Восстановить из .7z..."))
        self.btn_restore.setIcon(fa_icon("rotate-left", "accent"))
        self.btn_restore.clicked.connect(self._open_restore_dialog)
        btn_row.addWidget(self.btn_restore)
        btn_row.addStretch()
        self.btn_create = QPushButton(tr("Создать бэкап"))
        self.btn_create.setIcon(fa_icon("file-zipper", "success"))
        self.btn_create.setEnabled(False)
        self.btn_create.clicked.connect(self._start_backup)
        btn_row.addWidget(self.btn_create)

        self.btn_cancel_backup = QPushButton(tr("Отменить"))
        self.btn_cancel_backup.setIcon(fa_icon("ban", "danger"))
        self.btn_cancel_backup.setEnabled(False)
        self.btn_cancel_backup.clicked.connect(self._cancel_backup)
        btn_row.addWidget(self.btn_cancel_backup)

        self.btn_close = QPushButton(tr("Закрыть"))
        self.btn_close.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_close)
        root.addLayout(btn_row)

    def _open_restore_dialog(self) -> None:
        RestoreBackupDialog(
            self.retroarch_dir,
            seven_zip_exe=self._seven_zip_exe,
            parent=self,
        ).exec()

    def _start_scan(self) -> None:
        self.status_lbl.setText(tr("Подсчёт размеров..."))
        worker = _BackupScanWorker(self.retroarch_dir, parent=self)
        worker.finished_scan.connect(self._on_scan_finished)
        worker.error_occurred.connect(self._on_scan_error)
        worker.finished.connect(self._on_scan_worker_done)
        self._scan_worker = worker
        worker.start()

    def _on_scan_worker_done(self) -> None:
        if self._scan_worker is not None and not self._scan_worker.isRunning():
            self._scan_worker.deleteLater()
            self._scan_worker = None

    def _on_scan_finished(self, categories: object) -> None:
        if not isinstance(categories, list):
            return
        self.populate_categories(categories)
        self.status_lbl.setText(
            tr("Готово к архивации") if categories else tr("Нет данных для бэкапа")
        )

    def _on_scan_error(self, message: str) -> None:
        self.status_lbl.setText(tr("Ошибка сканирования: {error}", error=message))

    def populate_categories(self, categories: list[BackupCategory]) -> None:
        """Populate table rows with discovered backup categories."""
        self._categories = categories
        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(categories))
            for row, cat in enumerate(categories):
                chk_item = QTableWidgetItem(cat.label)
                chk_item.setToolTip(cat.description)
                chk_item.setFlags(
                    Qt.ItemFlag.ItemIsUserCheckable
                    | Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                )
                chk_item.setCheckState(
                    Qt.CheckState.Checked if cat.default_checked else Qt.CheckState.Unchecked
                )

                paths_item = QTableWidgetItem(", ".join(cat.rel_paths))
                files_item = QTableWidgetItem(str(cat.file_count))
                files_item.setTextAlignment(
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                )
                size_item = QTableWidgetItem(format_bytes(cat.total_bytes))
                size_item.setTextAlignment(
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                )

                self.table.setItem(row, 0, chk_item)
                self.table.setItem(row, 1, paths_item)
                self.table.setItem(row, 2, files_item)
                self.table.setItem(row, 3, size_item)
        finally:
            self.table.setUpdatesEnabled(True)
            self.table.blockSignals(False)
        self._update_selected_summary()

    def _apply_preset(self, mode: str) -> None:
        self.table.blockSignals(True)
        for row, cat in enumerate(self._categories):
            item = self.table.item(row, 0)
            if item is None:
                continue
            if mode == "all":
                checked = True
            elif mode == "none":
                checked = False
            else:
                checked = cat.default_checked
            item.setCheckState(
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )
        self.table.blockSignals(False)
        self._update_selected_summary()

    def selected_categories(self) -> list[BackupCategory]:
        selected: list[BackupCategory] = []
        for row, cat in enumerate(self._categories):
            item = self.table.item(row, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                selected.append(cat)
        return selected

    def _update_selected_summary(self) -> None:
        sel = self.selected_categories()
        tot_files = sum(c.file_count for c in sel)
        tot_bytes = sum(c.total_bytes for c in sel)
        self.summary_lbl.setText(
            tr(
                "Выбрано разделов: {sel} из {total} | Файлов: {files} | Размер до сжатия: {size}",
                sel=len(sel),
                total=len(self._categories),
                files=tot_files,
                size=format_bytes(tot_bytes),
            )
        )
        busy = self._create_worker is not None
        self.btn_create.setEnabled(bool(sel) and not busy and self._seven_zip_exe is not None)

    def _browse_dest(self) -> None:
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            tr("Сохранить бэкап как"),
            self.dest_edit.text().strip() or str(PROJECT_ROOT),
            tr("7-Zip архивы (*.7z);;Все файлы (*)"),
        )
        if chosen:
            if not chosen.lower().endswith(".7z"):
                chosen += ".7z"
            self.dest_edit.setText(chosen)

    def _start_backup(self) -> None:
        if self._create_worker is not None:
            return
        sel = self.selected_categories()
        if not sel:
            return
        dest_text = self.dest_edit.text().strip()
        if not dest_text:
            QMessageBox.warning(
                self, tr("Нет пути"), tr("Укажите путь для сохранения архива .7z.")
            )
            return
        dest = Path(dest_text)
        if dest.suffix.lower() != ".7z":
            dest = dest.with_suffix(".7z")
            self.dest_edit.setText(str(dest))

        if dest.exists() and not confirm_destructive(
            self,
            tr("Перезаписать архив"),
            tr("Файл уже существует:\n{path}\nПерезаписать его?", path=dest),
        ):
            return

        rel_paths: list[str] = []
        for cat in sel:
            rel_paths.extend(cat.rel_paths)

        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.status_lbl.setText(tr("Архивация 7-Zip..."))
        self.btn_create.setEnabled(False)
        self.btn_cancel_backup.setEnabled(True)
        self.btn_close.setEnabled(False)

        worker = _BackupCreateWorker(
            self.retroarch_dir,
            rel_paths,
            dest,
            seven_zip_exe=self._seven_zip_exe,
            parent=self,
        )
        worker.progress.connect(self._on_backup_progress)
        worker.finished_backup.connect(self._on_backup_finished)
        worker.finished.connect(self._on_create_worker_done)
        self._create_worker = worker
        worker.start()

    def _cancel_backup(self) -> None:
        if self._create_worker is not None:
            self._create_worker.cancel()
            self.btn_cancel_backup.setEnabled(False)
            self.status_lbl.setText(tr("Отмена архивации..."))

    def _on_backup_progress(self, pct: int, line: str) -> None:
        self.progress_bar.setValue(pct)
        self.status_lbl.setText(line[:60])

    def _on_backup_finished(self, ok: bool, message: str) -> None:
        self.btn_cancel_backup.setEnabled(False)
        self.btn_close.setEnabled(True)
        self.status_lbl.setText(message)
        if ok:
            QMessageBox.information(self, tr("Бэкап готов"), message)
        else:
            QMessageBox.warning(self, tr("Бэкап не завершён"), message)

    def _on_create_worker_done(self) -> None:
        if self._create_worker is not None:
            self._create_worker.deleteLater()
            self._create_worker = None
        self._update_selected_summary()

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        stop_worker_safely(self._create_worker, timeout_ms=3000)
        self._create_worker = None
        stop_worker_safely(self._scan_worker, timeout_ms=2000)
        self._scan_worker = None
        if self._dl_7z_worker is not None:
            self._dl_7z_worker.cancel()
        stop_worker_safely(self._dl_7z_worker, timeout_ms=2000)
        self._dl_7z_worker = None

    def _refresh_7z_header(self) -> None:
        exe_text = escape_html(str(self._seven_zip_exe)) if self._seven_zip_exe else escape_html(tr("не найден"))
        self.hdr_lbl.setText(
            f"<b>{escape_html(tr('Источник:'))}</b> <code>{escape_html(str(self.retroarch_dir))}</code> &nbsp;|&nbsp; "
            f"<b>7-Zip:</b> <code>{exe_text}</code>"
        )
        in_bin = self._seven_zip_exe is not None and self._seven_zip_exe.parent == (PROJECT_ROOT / "bin")
        self.btn_download_7z.setVisible(not in_bin)

    def _start_download_7z(self) -> None:
        if self._dl_7z_worker is not None and self._dl_7z_worker.isRunning():
            return
        self.btn_download_7z.setEnabled(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.status_lbl.setText(tr("Загрузка 7-Zip в bin/..."))
        worker = _SevenZipDownloadWorker(parent=self)
        worker.progress.connect(self._on_dl_7z_progress)
        worker.finished_dl.connect(self._on_dl_7z_finished)
        worker.finished.connect(self._on_dl_7z_worker_done)
        self._dl_7z_worker = worker
        worker.start()

    def _on_dl_7z_progress(self, pct: int, text: str) -> None:
        self.progress_bar.setValue(pct)
        self.status_lbl.setText(text)

    def _on_dl_7z_finished(self, ok: bool, result: str) -> None:
        self.btn_download_7z.setEnabled(True)
        if ok:
            self._seven_zip_exe = Path(result)
            self._refresh_7z_header()
            self._update_selected_summary()
            self.progress_bar.setValue(100)
            self.status_lbl.setText(tr("7-Zip загружен: {path}", path=result))
        else:
            self.status_lbl.setText(result)
            QMessageBox.warning(self, tr("Ошибка загрузки 7-Zip"), result)

    def _on_dl_7z_worker_done(self) -> None:
        if self._dl_7z_worker is not None and not self._dl_7z_worker.isRunning():
            self._dl_7z_worker.deleteLater()
            self._dl_7z_worker = None

    def _confirm_close_if_running(self) -> bool:
        if (
            not self._stopping
            and self._create_worker is not None
            and self._create_worker.isRunning()
        ):
            return confirm_destructive(
                self,
                tr("Прервать создание бэкапа"),
                tr("Создание архива ещё выполняется. Прервать его и закрыть окно?"),
            )
        return True

    def done(self, result: int) -> None:
        if not self._confirm_close_if_running():
            return
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        if not self._confirm_close_if_running():
            event.ignore()
            return
        self._stop_workers()
        super().closeEvent(event)


class _SevenZipDownloadWorker(QThread):
    progress = pyqtSignal(int, str)
    finished_dl = pyqtSignal(bool, str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._cancelled = threading.Event()

    def cancel(self) -> None:
        self._cancelled.set()

    def run(self) -> None:
        try:
            def _on_prog(cur: int, tot: int, label: str) -> None:
                pct = int(cur * 100 / tot) if tot > 0 else 0
                self.progress.emit(max(0, min(100, pct)), label)

            exe = download_7z_to_bin(
                progress_cb=_on_prog,
                is_cancelled=self._cancelled.is_set,
            )
            self.finished_dl.emit(True, str(exe))
        except BinDownloadCancelled as exc:
            self.finished_dl.emit(False, str(exc))
        except Exception as exc:
            self.finished_dl.emit(False, str(exc))


class _BackupRestoreWorker(QThread):
    progress = pyqtSignal(int, str)
    finished_restore = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(
        self,
        archive_path: Path,
        retroarch_dir: Path,
        members: list[str],
        seven_zip_exe: Path | None,
        create_safety_backup: bool,
        overwrite: bool,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._archive_path = archive_path
        self._retroarch_dir = retroarch_dir
        self._members = members
        self._seven_zip_exe = seven_zip_exe
        self._create_safety_backup = create_safety_backup
        self._overwrite = overwrite
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            summary = restore_7z_backup(
                self._archive_path,
                self._retroarch_dir,
                self._members,
                seven_zip_exe=self._seven_zip_exe,
                create_safety_backup=self._create_safety_backup,
                overwrite=self._overwrite,
                on_progress=lambda pct, msg: self.progress.emit(pct, msg),
                is_cancelled=lambda: self._cancelled,
            )
            self.finished_restore.emit(summary)
        except Exception as exc:
            self.failed.emit(str(exc))


class _BackupInspectWorker(QThread):
    finished_inspect = pyqtSignal(object)  # list[BackupRestoreCategory]
    failed = pyqtSignal(str)

    def __init__(self, archive_path: Path, seven_zip_exe: Path | None, parent=None) -> None:
        super().__init__(parent)
        self._archive_path = archive_path
        self._seven_zip_exe = seven_zip_exe

    def run(self) -> None:
        try:
            cats = inspect_7z_backup(self._archive_path, self._seven_zip_exe)
            self.finished_inspect.emit(cats)
        except Exception as exc:
            self.failed.emit(str(exc))


class RestoreBackupDialog(QDialog):
    """Inspect a .7z/.zip RetroArch backup archive and selectively restore categories."""

    def __init__(
        self,
        retroarch_dir: Path,
        *,
        seven_zip_exe: Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._retroarch_dir = Path(retroarch_dir)
        self._seven_zip_exe = seven_zip_exe or find_7z_executable()
        self._categories: list[BackupRestoreCategory] = []
        self._worker: _BackupRestoreWorker | None = None
        self._inspect_worker: _BackupInspectWorker | None = None
        self._stopping = False

        self.setWindowTitle(tr("Восстановление RetroArch из бэкапа (.7z / .zip)"))
        self.setWindowIcon(fa_icon("rotate-left", "accent"))
        self.resize(740, 480)

        root = QVBoxLayout(self)

        arch_row = QHBoxLayout()
        arch_row.addWidget(QLabel(tr("Архив бэкапа:")))
        self.archive_edit = QLineEdit()
        self.archive_edit.setPlaceholderText(tr("Выберите .7z или .zip архив..."))
        arch_row.addWidget(self.archive_edit, 1)
        btn_browse = QPushButton(tr("Обзор..."))
        btn_browse.setIcon(fa_icon("folder-open", "folder"))
        btn_browse.clicked.connect(self._on_browse)
        arch_row.addWidget(btn_browse)
        root.addLayout(arch_row)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([tr("Категория"), tr("Файлов"), tr("Размер")])
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.table,
            [420, 100, 140],
            on_sort=lambda perm: reorder_list_inplace(self._categories, perm),
        )
        root.addWidget(self.table, 1)

        self.chk_safety_backup = QCheckBox(
            tr("Создать резервную копию перезаписываемых файлов (_restore_backup_...)")
        )
        self.chk_safety_backup.setChecked(True)
        root.addWidget(self.chk_safety_backup)

        self.chk_overwrite = QCheckBox(tr("Перезаписывать существующие файлы"))
        self.chk_overwrite.setChecked(True)
        root.addWidget(self.chk_overwrite)

        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        root.addWidget(self.progress_bar)

        btns = QHBoxLayout()
        btns.addStretch()
        self.btn_restore = QPushButton(tr("Восстановить выбранное"))
        self.btn_restore.setIcon(fa_icon("rotate-left", "success"))
        self.btn_restore.setEnabled(False)
        self.btn_restore.clicked.connect(self._on_restore)
        btns.addWidget(self.btn_restore)

        self.btn_cancel_op = QPushButton(tr("Отменить операцию"))
        self.btn_cancel_op.setVisible(False)
        self.btn_cancel_op.clicked.connect(self._on_cancel)
        btns.addWidget(self.btn_cancel_op)

        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_close)
        root.addLayout(btns)

    def _on_browse(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            tr("Выберите архив бэкапа"),
            str(PROJECT_ROOT),
            "Backup archives (*.7z *.zip);;All files (*)",
        )
        if not chosen:
            return
        self.archive_edit.setText(chosen)
        self._inspect_archive(Path(chosen))

    def _inspect_archive(self, archive_path: Path) -> None:
        if self._inspect_worker is not None:
            stop_worker_safely(self._inspect_worker, timeout_ms=1000)
            self._inspect_worker = None
        self.btn_restore.setEnabled(False)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        w = _BackupInspectWorker(archive_path, self._seven_zip_exe, parent=self)
        w.finished_inspect.connect(self._on_inspect_done)
        w.failed.connect(self._on_inspect_failed)
        w.finished.connect(w.deleteLater)
        self._inspect_worker = w
        w.start()

    def _on_inspect_done(self, categories: list[BackupRestoreCategory]) -> None:
        self._inspect_worker = None
        if self._stopping:
            return
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setVisible(False)
        self._categories = categories
        self.table.setRowCount(len(self._categories))
        for row, cat in enumerate(self._categories):
            it0 = QTableWidgetItem(cat.label)
            it0.setFlags(it0.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it0.setCheckState(Qt.CheckState.Checked)
            self.table.setItem(row, 0, it0)
            self.table.setItem(row, 1, QTableWidgetItem(str(cat.file_count)))
            self.table.setItem(row, 2, QTableWidgetItem(format_bytes(cat.total_bytes)))
        self.btn_restore.setEnabled(bool(self._categories))

    def _on_inspect_failed(self, err: str) -> None:
        self._inspect_worker = None
        if self._stopping:
            return
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setVisible(False)
        QMessageBox.warning(self, tr("Ошибка чтения архива"), err)

    def _selected_members(self) -> list[str]:
        members: list[str] = []
        for row, cat in enumerate(self._categories):
            it = self.table.item(row, 0)
            if it is not None and it.checkState() == Qt.CheckState.Checked:
                members.extend(cat.members)
        return members

    def _on_restore(self) -> None:
        raw = self.archive_edit.text().strip()
        if not raw or not Path(raw).is_file():
            return
        members = self._selected_members()
        if not members:
            QMessageBox.warning(
                self,
                tr("Ничего не выбрано"),
                tr("Отметьте хотя бы одну категорию для восстановления."),
            )
            return
        if not confirm_destructive(
            self,
            tr("Подтверждение восстановления"),
            tr(
                "Восстановить файлов: {count} в {dest}?",
                count=len(members),
                dest=self._retroarch_dir,
            ),
        ):
            return

        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self.btn_restore.setEnabled(False)
        self.btn_cancel_op.setVisible(True)

        self._worker = _BackupRestoreWorker(
            Path(raw),
            self._retroarch_dir,
            members,
            self._seven_zip_exe,
            self.chk_safety_backup.isChecked(),
            self.chk_overwrite.isChecked(),
            parent=self,
        )
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_restore.connect(self._on_done)
        self._worker.failed.connect(self._on_failed)
        self._worker.finished.connect(self._worker.deleteLater)
        self._worker.start()

    def _on_progress(self, pct: int, text: str) -> None:
        if self._stopping:
            return
        self.progress_bar.setValue(pct)
        self.progress_bar.setFormat(f"{pct}% — {text}")

    def _on_cancel(self) -> None:
        if self._worker is not None:
            self._worker.cancel()

    def _reset_ui(self) -> None:
        self.btn_cancel_op.setVisible(False)
        self.btn_restore.setEnabled(bool(self._categories))
        self._worker = None

    def _on_done(self, summary: BackupRestoreSummary) -> None:
        if self._stopping:
            return
        self._reset_ui()
        msg = tr(
            "Восстановлено файлов: {restored}\nСохранено в резерв перед перезаписью: {bak}\nПропущено: {skip}",
            restored=summary.restored_files,
            bak=summary.backed_up_files,
            skip=summary.skipped_files,
        )
        if summary.safety_backup_dir is not None:
            msg += "\n" + tr("Резервная копия: {path}", path=summary.safety_backup_dir)
        if summary.cancelled:
            msg = tr("Операция отменена.\n") + msg
        if summary.errors:
            msg += "\n\n" + tr("Ошибки ({count}):", count=len(summary.errors)) + "\n" + "\n".join(summary.errors[:10])
        QMessageBox.information(self, tr("Восстановление бэкапа"), msg)

    def _on_failed(self, err: str) -> None:
        if self._stopping:
            return
        self._reset_ui()
        QMessageBox.warning(self, tr("Ошибка восстановления"), err)

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        if self._inspect_worker is not None:
            stop_worker_safely(self._inspect_worker, timeout_ms=1500)
            self._inspect_worker = None
        if self._worker is not None:
            stop_worker_safely(self._worker, timeout_ms=2000)
            self._worker = None

    def done(self, result: int) -> None:
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._stop_workers()
        super().closeEvent(event)
