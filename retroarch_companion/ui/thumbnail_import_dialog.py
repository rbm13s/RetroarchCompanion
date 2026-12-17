"""Dialog for importing thumbnails for the current playlist from a local folder or ZIP pack."""

from __future__ import annotations

import threading
from pathlib import Path

from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from ..i18n import tr
from ..models import THUMB_TYPES, PlaylistInfo
from ..thumbnail_importer import ThumbnailImportSummary, import_thumbnails_from_pack
from .icons import fa_icon
from .qt_utils import stop_worker_safely
from .searchable_combo import SearchableComboBox

_THUMB_TYPE_LABELS: dict[str, str] = {
    "Named_Snaps": "Snaps",
    "Named_Titles": "Titles",
    "Named_Boxarts": "Boxarts",
}


class _ThumbnailImportWorker(QThread):
    progress = pyqtSignal(int, int, str)
    finished_summary = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(
        self,
        source_path: Path,
        playlist: PlaylistInfo,
        retroarch_dir: Path,
        enabled_types: list[str],
        single_type: str | None,
        overwrite: bool,
        allow_fuzzy: bool,
    ) -> None:
        super().__init__()
        self._source_path = source_path
        self._playlist = playlist
        self._retroarch_dir = retroarch_dir
        self._enabled_types = enabled_types
        self._single_type = single_type
        self._overwrite = overwrite
        self._allow_fuzzy = allow_fuzzy
        self._cancel = threading.Event()

    def request_cancel(self) -> None:
        self._cancel.set()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            summary = import_thumbnails_from_pack(
                self._source_path,
                self._playlist,
                self._retroarch_dir,
                enabled_types=self._enabled_types,
                single_type=self._single_type,
                overwrite=self._overwrite,
                allow_fuzzy=self._allow_fuzzy,
                progress_cb=lambda cur, tot, text: self.progress.emit(cur, tot, text),
                cancel_event=self._cancel,
            )
            self.finished_summary.emit(summary)
        except Exception as exc:
            self.failed.emit(str(exc))


class ThumbnailImportDialog(QDialog):
    """Import matching PNG thumbnails from an offline folder or libretro-thumbnails ZIP archive."""

    def __init__(
        self,
        playlist: PlaylistInfo,
        retroarch_dir: Path,
        *,
        default_enabled_types: list[str] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._playlist = playlist
        self._retroarch_dir = Path(retroarch_dir)
        self._worker: _ThumbnailImportWorker | None = None
        self._stopping = False
        self.imported_count: int = 0

        self.setWindowTitle(tr("Импорт эскизов из локального пака"))
        self.setWindowIcon(fa_icon("file-zipper", "accent"))
        self.resize(620, 340)

        root = QVBoxLayout(self)
        root.addWidget(
            QLabel(
                tr(
                    "Плейлист: {name} ({count} игр). Выберите папку с Named_Snaps/Named_Titles/Named_Boxarts или ZIP-архив пака эскизов.",
                    name=playlist.name,
                    count=len(playlist.games),
                )
            )
        )

        form = QFormLayout()
        src_row = QHBoxLayout()
        self.source_edit = QLineEdit()
        self.source_edit.setPlaceholderText(tr("Путь к папке или .zip архиву с эскизами..."))
        src_row.addWidget(self.source_edit, 1)

        btn_folder = QPushButton(tr("Папка..."))
        btn_folder.setIcon(fa_icon("folder-open", "folder"))
        btn_folder.clicked.connect(self._on_browse_folder)
        src_row.addWidget(btn_folder)

        btn_zip = QPushButton(tr("ZIP..."))
        btn_zip.setIcon(fa_icon("file-zipper", "accent"))
        btn_zip.clicked.connect(self._on_browse_zip)
        src_row.addWidget(btn_zip)
        form.addRow(tr("Источник:"), src_row)

        types_row = QHBoxLayout()
        active_set = set(default_enabled_types or THUMB_TYPES)
        self.type_checks: dict[str, QCheckBox] = {}
        for ttype in THUMB_TYPES:
            chk = QCheckBox(_THUMB_TYPE_LABELS.get(ttype, ttype))
            chk.setChecked(ttype in active_set)
            self.type_checks[ttype] = chk
            types_row.addWidget(chk)
        types_row.addStretch()
        form.addRow(tr("Типы эскизов:"), types_row)

        self.flat_type_combo = SearchableComboBox()
        self.flat_type_combo.addItem(tr("Авто (по папкам Named_*)"), "")
        for ttype in THUMB_TYPES:
            self.flat_type_combo.addItem(
                tr("Плоская папка → {label}", label=_THUMB_TYPE_LABELS.get(ttype, ttype)),
                ttype,
            )
        form.addRow(tr("Если нет подпапок Named_*:"), self.flat_type_combo)
        root.addLayout(form)

        self.chk_fuzzy = QCheckBox(
            tr("Использовать нечёткий подбор (если точного совпадения имени нет)")
        )
        self.chk_fuzzy.setChecked(True)
        root.addWidget(self.chk_fuzzy)

        self.chk_overwrite = QCheckBox(tr("Перезаписывать уже существующие эскизы"))
        self.chk_overwrite.setChecked(False)
        root.addWidget(self.chk_overwrite)

        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        root.addWidget(self.progress_bar)

        root.addStretch()

        btns = QHBoxLayout()
        btns.addStretch()
        self.btn_import = QPushButton(tr("Импортировать"))
        self.btn_import.setIcon(fa_icon("download", "success"))
        self.btn_import.setDefault(True)
        self.btn_import.clicked.connect(self._on_start_import)
        btns.addWidget(self.btn_import)

        self.btn_cancel_op = QPushButton(tr("Отменить операцию"))
        self.btn_cancel_op.setVisible(False)
        self.btn_cancel_op.clicked.connect(self._on_cancel_worker)
        btns.addWidget(self.btn_cancel_op)

        self.btn_close = QPushButton(tr("Закрыть"))
        self.btn_close.clicked.connect(self.accept)
        btns.addWidget(self.btn_close)
        root.addLayout(btns)

    def _on_browse_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, tr("Выберите папку с паком эскизов"), self.source_edit.text() or ""
        )
        if chosen:
            self.source_edit.setText(chosen)

    def _on_browse_zip(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            tr("Выберите ZIP-архив с эскизами"),
            self.source_edit.text() or "",
            "ZIP archives (*.zip);;All files (*)",
        )
        if chosen:
            self.source_edit.setText(chosen)

    def _on_start_import(self) -> None:
        raw = self.source_edit.text().strip()
        src = Path(raw) if raw else None
        if src is None or not (src.is_dir() or (src.is_file() and src.suffix.lower() == ".zip")):
            QMessageBox.warning(
                self,
                tr("Источник не выбран"),
                tr("Выберите существующую папку или .zip архив с PNG-эскизами."),
            )
            return

        enabled = [t for t, chk in self.type_checks.items() if chk.isChecked()]
        if not enabled:
            QMessageBox.warning(
                self,
                tr("Типы не выбраны"),
                tr("Выберите хотя бы один тип эскизов для импорта."),
            )
            return

        single_type = str(self.flat_type_combo.currentData() or "") or None

        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self.btn_import.setEnabled(False)
        self.btn_cancel_op.setVisible(True)

        self._worker = _ThumbnailImportWorker(
            source_path=src,
            playlist=self._playlist,
            retroarch_dir=self._retroarch_dir,
            enabled_types=enabled,
            single_type=single_type,
            overwrite=self.chk_overwrite.isChecked(),
            allow_fuzzy=self.chk_fuzzy.isChecked(),
        )
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_summary.connect(self._on_done)
        self._worker.failed.connect(self._on_failed)
        self._worker.finished.connect(self._worker.deleteLater)
        self._worker.start()

    def _on_progress(self, current: int, total: int, label: str) -> None:
        if self._stopping:
            return
        self.progress_bar.setMaximum(max(1, total))
        self.progress_bar.setValue(current)
        self.progress_bar.setFormat(f"{current}/{total} — {label}")

    def _on_cancel_worker(self) -> None:
        if self._worker is not None:
            self._worker.cancel()

    def _reset_ui(self) -> None:
        self.btn_import.setEnabled(True)
        self.btn_cancel_op.setVisible(False)
        self._worker = None

    def _on_done(self, summary: ThumbnailImportSummary) -> None:
        if self._stopping:
            return
        self._reset_ui()
        self.imported_count += summary.imported
        msg = tr(
            "Импорт завершён.\nИмпортировано PNG: {imp}\nПропущено существующих: {skip}\nИгр без совпадений: {nf}\nПовреждённых/не-PNG: {inv}",
            imp=summary.imported,
            skip=summary.skipped_existing,
            nf=summary.not_found,
            inv=summary.invalid_png,
        )
        if summary.cancelled:
            msg = tr("Операция отменена.\n") + msg
        if summary.errors:
            msg += "\n\n" + tr("Ошибки ({count}):", count=len(summary.errors)) + "\n" + "\n".join(summary.errors[:10])
        QMessageBox.information(self, tr("Импорт эскизов"), msg)

    def _on_failed(self, err: str) -> None:
        if self._stopping:
            return
        self._reset_ui()
        QMessageBox.warning(self, tr("Ошибка импорта эскизов"), err)

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        if self._worker is not None:
            stop_worker_safely(self._worker, timeout_ms=2000)
            self._worker = None

    def done(self, result: int) -> None:
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._stop_workers()
        super().closeEvent(event)
