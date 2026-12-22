"""Dialog for optimizing thumbnail PNG size and converting BIN/CUE images to CHD."""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QFontDatabase, QTextCursor
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..bin_downloader import BIN_DIR, BinDownloadCancelled, download_chdman_to_bin
from ..config import DEFAULT_CACHE_DIR
from ..i18n import tr
from ..models import PlaylistInfo, format_bytes
from ..storage_optimizer import (
    ConvertibleDiscEntry,
    HeavyImageEntry,
    convert_disc_to_chd,
    find_chdman_executable,
    optimize_png_file,
    scan_convertible_disc_images,
    scan_heavy_thumbnails,
)
from .icons import fa_icon
from .qt_utils import (
    configure_resizable_table,
    confirm_destructive,
    reorder_list_inplace,
    stop_worker_safely,
)


class _PngScanWorker(QThread):
    progress = pyqtSignal(int, int, int, str)  # cur, total, found, detail
    finished_scan = pyqtSignal(object)  # list[HeavyImageEntry] | None
    error_occurred = pyqtSignal(str)

    def __init__(
        self,
        retroarch_dir: Path,
        min_size_kb: int,
        max_dim: int,
        *,
        size_only: bool = False,
        cache_dir: Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.retroarch_dir = retroarch_dir
        self.min_size_kb = min_size_kb
        self.max_dim = max_dim
        self.size_only = size_only
        self.cache_dir = cache_dir
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            entries = scan_heavy_thumbnails(
                self.retroarch_dir,
                min_size_kb=self.min_size_kb,
                max_dim=self.max_dim,
                size_only=self.size_only,
                cache_dir=self.cache_dir,
                progress_cb=lambda cur, tot, found, detail: self.progress.emit(
                    cur, tot, found, detail
                ),
                cancel_event=self._cancel_event,
            )
            if self._cancel_event.is_set():
                self.finished_scan.emit(None)
            else:
                self.finished_scan.emit(entries)
        except Exception as exc:
            if not self._cancel_event.is_set():
                self.error_occurred.emit(str(exc))


class _CueScanWorker(QThread):
    progress = pyqtSignal(int, int, int, str)  # cur, total, found, pl_name
    finished_scan = pyqtSignal(object)  # list[ConvertibleDiscEntry] | None
    error_occurred = pyqtSignal(str)

    def __init__(self, retroarch_dir: Path, playlists: list[PlaylistInfo], parent=None) -> None:
        super().__init__(parent)
        self.retroarch_dir = retroarch_dir
        self.playlists = list(playlists)
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            entries = scan_convertible_disc_images(
                self.retroarch_dir,
                self.playlists,
                progress_cb=lambda cur, tot, found, name: self.progress.emit(
                    cur, tot, found, name
                ),
                cancel_event=self._cancel_event,
            )
            if self._cancel_event.is_set():
                self.finished_scan.emit(None)
            else:
                self.finished_scan.emit(entries)
        except Exception as exc:
            if not self._cancel_event.is_set():
                self.error_occurred.emit(str(exc))


class _PngOptimizeWorker(QThread):
    progress = pyqtSignal(int, int, str)
    finished_opt = pyqtSignal(int, int, object)  # processed, saved_bytes, errors

    def __init__(
        self, entries: list[HeavyImageEntry], max_dim: int, parent=None
    ) -> None:
        super().__init__(parent)
        self.entries = list(entries)
        self.max_dim = max_dim
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        saved = 0
        done = 0
        errors: list[str] = []
        total = len(self.entries)
        for idx, e in enumerate(self.entries, start=1):
            if self._cancelled:
                break
            self.progress.emit(idx, total, e.rel_path)
            try:
                saved += optimize_png_file(e.abs_path, max_dim=self.max_dim)
                done += 1
            except Exception as exc:
                errors.append(f"{e.rel_path}: {exc}")
        self.finished_opt.emit(done, saved, errors)


_CHD_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)%")


def _format_compact_errors(
    err_list: list[str],
    *,
    max_items: int = 5,
    max_line_chars: int = 140,
) -> str:
    """Format error items into single-line, length-capped bullets for screen-safe QMessageBox."""
    compact_lines: list[str] = []
    for raw in err_list[:max_items]:
        flat = re.sub(r"\s+", " ", str(raw).replace("\r", " ").replace("\n", " ")).strip()
        if len(flat) > max_line_chars:
            flat = flat[: max_line_chars - 3].rstrip() + "..."
        if flat:
            compact_lines.append(flat)
    if len(err_list) > max_items:
        compact_lines.append(tr("... и ещё {n} ошибок.", n=len(err_list) - max_items))
    return "\n".join(compact_lines)


class _ChdConvertWorker(QThread):
    progress = pyqtSignal(int, int, str)
    log_line = pyqtSignal(str, bool)  # text, replace_last
    finished_conv = pyqtSignal(int, int, object)  # converted, saved_bytes, errors

    def __init__(
        self,
        entries: list[ConvertibleDiscEntry],
        retroarch_dir: Path,
        chdman_exe: Path,
        remove_sources: bool,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.entries = list(entries)
        self.retroarch_dir = retroarch_dir
        self.chdman_exe = chdman_exe
        self.remove_sources = remove_sources
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        saved = 0
        done = 0
        errors: list[str] = []
        total = len(self.entries)
        for idx, e in enumerate(self.entries, start=1):
            if self._cancel_event.is_set():
                break
            base_pct = (idx - 1) * 100
            total_pct = max(1, total * 100)
            self.progress.emit(base_pct, total_pct, f"[{idx}/{total}] {e.game_label}")
            self.log_line.emit(
                f"=== [{idx}/{total}] {e.game_label} ({e.local_cue_path.name}) ===",
                False,
            )

            def _on_log(line: str, replace_last: bool, _idx=idx, _label=e.game_label) -> None:
                self.log_line.emit(line, replace_last)
                m = _CHD_PCT_RE.search(line)
                if m:
                    try:
                        pct = min(100.0, max(0.0, float(m.group(1))))
                        self.progress.emit(
                            (_idx - 1) * 100 + int(pct),
                            total_pct,
                            f"[{_idx}/{total}] {_label} — {pct:.1f}%",
                        )
                    except ValueError:
                        pass

            try:
                _chd, diff = convert_disc_to_chd(
                    e,
                    self.retroarch_dir,
                    self.chdman_exe,
                    remove_sources=self.remove_sources,
                    cancel_event=self._cancel_event,
                    log_cb=_on_log,
                )
                saved += diff
                done += 1
                self.progress.emit(idx * 100, total_pct, f"[{idx}/{total}] {e.game_label}")
                self.log_line.emit(f"OK: {_chd.name} ({format_bytes(diff)})", False)
            except Exception as exc:
                if self._cancel_event.is_set():
                    break
                err_msg = f"{e.game_label}: {exc}"
                self.log_line.emit(f"ERROR: {err_msg}", False)
                errors.append(err_msg)
        self.finished_conv.emit(done, saved, errors)


class _ChdmanDownloadWorker(QThread):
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

            exe = download_chdman_to_bin(
                progress_cb=_on_prog,
                is_cancelled=self._cancelled.is_set,
            )
            self.finished_dl.emit(True, str(exe))
        except BinDownloadCancelled as exc:
            self.finished_dl.emit(False, str(exc))
        except Exception as exc:
            self.finished_dl.emit(False, str(exc))


class OptimizerDialog(QDialog):
    """Disk space optimizer: PNG thumbnail resize/compression and BIN/CUE -> CHD converter."""

    def __init__(
        self,
        retroarch_dir: Path,
        playlists: list[PlaylistInfo],
        parent=None,
        *,
        chdman_path: str = "",
        on_chdman_path_changed: Callable[[str], None] | None = None,
        cache_dir: Path | None = DEFAULT_CACHE_DIR,
    ) -> None:
        super().__init__(parent)
        self.retroarch_dir = Path(retroarch_dir)
        self.playlists = list(playlists)
        self.playlists_modified = False
        self._initial_chdman_path = chdman_path.strip()
        self._on_chdman_path_changed = on_chdman_path_changed
        self._cache_dir = cache_dir

        self._png_entries: list[HeavyImageEntry] = []
        self._chd_entries: list[ConvertibleDiscEntry] = []
        self._png_scan_worker: _PngScanWorker | None = None
        self._cue_scan_worker: _CueScanWorker | None = None
        self._png_worker: _PngOptimizeWorker | None = None
        self._chd_worker: _ChdConvertWorker | None = None
        self._chdman_dl_worker: _ChdmanDownloadWorker | None = None
        self._chd_log_last_replaceable = False
        self._stopping = False

        self.setWindowTitle(tr("Оптимизация места на флешке / SD-карте"))
        self.setWindowIcon(fa_icon("compress", "accent"))
        self.resize(980, 640)

        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_png_tab()
        self._build_chd_tab()

        bottom = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        bottom.addWidget(self.progress, 1)

        self.status_lbl = QLabel(tr("Готово"))
        bottom.addWidget(self.status_lbl)

        self.btn_cancel = QPushButton(tr("Отменить"))
        self.btn_cancel.setIcon(fa_icon("ban", "danger"))
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel_active_operation)
        bottom.addWidget(self.btn_cancel)

        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(self.accept)
        bottom.addWidget(btn_close)
        root.addLayout(bottom)

    def _build_png_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Макс. размер (px):")))
        self.spin_max_dim = QSpinBox()
        self.spin_max_dim.setRange(128, 2048)
        self.spin_max_dim.setSingleStep(64)
        self.spin_max_dim.setValue(512)
        row.addWidget(self.spin_max_dim)

        row.addWidget(QLabel(tr("Мин. вес (КБ):")))
        self.spin_min_kb = QSpinBox()
        self.spin_min_kb.setRange(10, 5000)
        self.spin_min_kb.setSingleStep(50)
        self.spin_min_kb.setValue(150)
        row.addWidget(self.spin_min_kb)

        self.chk_size_only = QCheckBox(tr("Только по размеру (быстро)"))
        self.chk_size_only.setToolTip(
            tr("Искать только PNG тяжелее указанного веса, не открывая остальные файлы для чтения разрешения (намного быстрее на USB/SD)")
        )
        row.addWidget(self.chk_size_only)

        self.btn_scan_png = QPushButton(tr("Найти тяжёлые PNG"))
        self.btn_scan_png.setIcon(fa_icon("magnifying-glass", "primary"))
        self.btn_scan_png.clicked.connect(self._scan_pngs)
        row.addWidget(self.btn_scan_png)

        row.addStretch()

        self.btn_opt_png = QPushButton(tr("Оптимизировать выбранные"))
        self.btn_opt_png.setIcon(fa_icon("compress", "success"))
        self.btn_opt_png.setEnabled(False)
        self.btn_opt_png.clicked.connect(self._run_png_optimize)
        row.addWidget(self.btn_opt_png)
        layout.addLayout(row)

        self.png_summary_lbl = QLabel(
            tr("Нажмите «Найти тяжёлые PNG», чтобы найти крупные эскизы для сжатия.")
        )
        png_sel_row = QHBoxLayout()
        self.chk_select_all_png = QCheckBox(tr("Выделить всё / снять выделение"))
        self.chk_select_all_png.setEnabled(False)
        self.chk_select_all_png.clicked.connect(self._on_png_select_all_clicked)
        png_sel_row.addWidget(self.chk_select_all_png)
        png_sel_row.addSpacing(16)
        png_sel_row.addWidget(self.png_summary_lbl, 1)
        layout.addLayout(png_sel_row)

        self.png_table = QTableWidget(0, 3)
        self.png_table.setHorizontalHeaderLabels(
            [tr("Файл эскиза"), tr("Разрешение"), tr("Размер")]
        )
        self.png_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.png_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.png_table,
            [540, 130, 120],
            on_sort=lambda perm: reorder_list_inplace(self._png_entries, perm),
        )
        self.png_table.itemChanged.connect(lambda _it: self._sync_png_select_all())
        layout.addWidget(self.png_table, 1)

        self.tabs.addTab(tab, fa_icon("images", "primary"), tr("Сжатие миниатюр (PNG)"))

    def _build_chd_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        exe_row = QHBoxLayout()
        exe_row.addWidget(QLabel("chdman:"))
        detected = find_chdman_executable(self._initial_chdman_path)
        initial_chdman = str(detected) if detected else self._initial_chdman_path
        self.chdman_edit = QLineEdit(initial_chdman)
        self.chdman_edit.setPlaceholderText(tr("Путь к chdman.exe..."))
        self.chdman_edit.editingFinished.connect(self._on_chdman_editing_finished)
        exe_row.addWidget(self.chdman_edit, 1)

        btn_browse = QPushButton(tr("Обзор..."))
        btn_browse.setIcon(fa_icon("folder-open", "folder"))
        btn_browse.clicked.connect(self._browse_chdman)
        exe_row.addWidget(btn_browse)

        self.btn_download_chdman = QPushButton(tr("Скачать chdman"))
        self.btn_download_chdman.setIcon(fa_icon("download", "primary"))
        self.btn_download_chdman.setToolTip(
            tr("Скачать официальный релиз MAME (~90 МБ во временную папку) и извлечь chdman.exe в bin/")
        )
        self.btn_download_chdman.clicked.connect(self._start_download_chdman)
        exe_row.addWidget(self.btn_download_chdman)
        self._refresh_download_chdman_button()

        self.btn_scan_cue = QPushButton(tr("Сканировать BIN/CUE"))
        self.btn_scan_cue.setIcon(fa_icon("magnifying-glass", "primary"))
        self.btn_scan_cue.clicked.connect(self._scan_cues)
        exe_row.addWidget(self.btn_scan_cue)
        layout.addLayout(exe_row)

        sel_row = QHBoxLayout()
        self.chk_select_all_chd = QCheckBox(tr("Выделить всё / снять выделение"))
        self.chk_select_all_chd.setEnabled(False)
        self.chk_select_all_chd.clicked.connect(self._on_chd_select_all_clicked)
        sel_row.addWidget(self.chk_select_all_chd)
        sel_row.addStretch()
        layout.addLayout(sel_row)

        self.chd_table = QTableWidget(0, 4)
        self.chd_table.setHorizontalHeaderLabels(
            [tr("Плейлист"), tr("Игра"), tr("Файл .cue"), tr("Размер набора")]
        )
        self.chd_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.chd_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.chd_table,
            [160, 210, 380, 120],
            on_sort=lambda perm: reorder_list_inplace(self._chd_entries, perm),
        )
        self.chd_table.itemChanged.connect(lambda _it: self._sync_chd_select_all())
        layout.addWidget(self.chd_table, 1)

        act_row = QHBoxLayout()
        self.chk_del_cue = QCheckBox(
            tr("Удалить исходные BIN/CUE после успешной конвертации в CHD")
        )
        self.chk_del_cue.setChecked(False)
        act_row.addWidget(self.chk_del_cue, 1)

        self.btn_convert_chd = QPushButton(tr("Конвертировать выбранные в CHD"))
        self.btn_convert_chd.setIcon(fa_icon("compress", "success"))
        self.btn_convert_chd.setEnabled(False)
        self.btn_convert_chd.clicked.connect(self._run_chd_convert)
        act_row.addWidget(self.btn_convert_chd)
        layout.addLayout(act_row)

        log_hdr = QHBoxLayout()
        log_hdr.addWidget(QLabel(tr("Лог chdman:")))
        log_hdr.addStretch()
        self.btn_clear_chd_log = QPushButton(tr("Очистить"))
        self.btn_clear_chd_log.setIcon(fa_icon("eraser", "muted"))
        self.btn_clear_chd_log.clicked.connect(self._clear_chd_log)
        log_hdr.addWidget(self.btn_clear_chd_log)
        layout.addLayout(log_hdr)

        self.chd_log = QPlainTextEdit()
        self.chd_log.setReadOnly(True)
        self.chd_log.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.chd_log.setMaximumBlockCount(1000)
        self.chd_log.setMinimumHeight(80)
        self.chd_log.setMaximumHeight(130)
        self.chd_log.setPlaceholderText(
            tr("Вывод chdman будет отображаться здесь во время конвертации...")
        )
        layout.addWidget(self.chd_log, 0)

        self.tabs.addTab(tab, fa_icon("file-zipper", "accent"), tr("Конвертер BIN/CUE → CHD"))

    @staticmethod
    def _set_table_all_checked(table: QTableWidget, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        was_blocked = table.signalsBlocked()
        table.blockSignals(True)
        try:
            for row in range(table.rowCount()):
                it = table.item(row, 0)
                if it is not None:
                    it.setCheckState(state)
        finally:
            table.blockSignals(was_blocked)

    @staticmethod
    def _sync_select_all_state(
        table: QTableWidget,
        checkbox: QCheckBox,
        action_btn: QPushButton,
        busy: bool,
    ) -> None:
        total = table.rowCount()
        checked = sum(
            1
            for r in range(total)
            if (it := table.item(r, 0)) is not None and it.checkState() == Qt.CheckState.Checked
        )
        checkbox.blockSignals(True)
        try:
            if total == 0:
                checkbox.setEnabled(False)
                checkbox.setCheckState(Qt.CheckState.Unchecked)
            else:
                checkbox.setEnabled(not busy)
                if checked == total:
                    checkbox.setCheckState(Qt.CheckState.Checked)
                elif checked == 0:
                    checkbox.setCheckState(Qt.CheckState.Unchecked)
                else:
                    checkbox.setCheckState(Qt.CheckState.PartiallyChecked)
        finally:
            checkbox.blockSignals(False)
        action_btn.setEnabled(checked > 0 and not busy)

    def _sync_png_select_all(self) -> None:
        busy = (
            (self._png_scan_worker is not None and self._png_scan_worker.isRunning())
            or (self._png_worker is not None and self._png_worker.isRunning())
        )
        self._sync_select_all_state(
            self.png_table, self.chk_select_all_png, self.btn_opt_png, busy
        )

    def _sync_chd_select_all(self) -> None:
        busy = (
            (self._cue_scan_worker is not None and self._cue_scan_worker.isRunning())
            or (self._chd_worker is not None and self._chd_worker.isRunning())
        )
        self._sync_select_all_state(
            self.chd_table, self.chk_select_all_chd, self.btn_convert_chd, busy
        )

    def _on_png_select_all_clicked(self, checked: bool) -> None:
        self._set_table_all_checked(self.png_table, checked)
        self._sync_png_select_all()

    def _on_chd_select_all_clicked(self, checked: bool) -> None:
        self._set_table_all_checked(self.chd_table, checked)
        self._sync_chd_select_all()

    def _scan_pngs(self) -> None:
        if self._stopping or (
            (self._png_scan_worker is not None and self._png_scan_worker.isRunning())
            or (self._png_worker is not None and self._png_worker.isRunning())
        ):
            return
        self.btn_scan_png.setEnabled(False)
        self.btn_opt_png.setEnabled(False)
        self.chk_select_all_png.setEnabled(False)
        self.chk_size_only.setEnabled(False)
        self.progress.setRange(0, 0)
        msg = tr("Подсчёт файлов PNG: {count}...", count=0)
        self.status_lbl.setText(msg)
        self.png_summary_lbl.setText(msg)
        w = _PngScanWorker(
            self.retroarch_dir,
            self.spin_min_kb.value(),
            self.spin_max_dim.value(),
            size_only=self.chk_size_only.isChecked(),
            cache_dir=self._cache_dir,
            parent=self,
        )
        w.started.connect(self._update_cancel_button)
        w.progress.connect(self._on_png_scan_progress)
        w.finished_scan.connect(self._on_png_scan_finished)
        w.error_occurred.connect(self._on_scan_error)
        w.finished.connect(self._on_png_scan_done)
        self._png_scan_worker = w
        w.start()
        self._update_cancel_button()

    def _on_png_scan_progress(self, cur: int, tot: int, found: int, _detail: str) -> None:
        if self._stopping:
            return
        if tot <= 0:
            self.progress.setRange(0, 0)
            msg = tr("Подсчёт файлов PNG: {count}...", count=found)
        else:
            if self.progress.maximum() != tot or self.progress.minimum() != 0:
                self.progress.setRange(0, tot)
            self.progress.setValue(cur)
            msg = tr("Проверено PNG: {cur} / {total} (найдено: {found})", cur=cur, total=tot, found=found)
        self.status_lbl.setText(msg)
        self.png_summary_lbl.setText(msg)

    def _on_png_scan_done(self) -> None:
        if self._png_scan_worker is not None:
            self._png_scan_worker.deleteLater()
            self._png_scan_worker = None
        if not self._stopping:
            if self.progress.maximum() == 0:
                self.progress.setRange(0, 100)
                self.progress.setValue(0)
            self.btn_scan_png.setEnabled(self._png_worker is None)
            self.chk_size_only.setEnabled(self._png_worker is None)
            self._sync_png_select_all()
            self._update_cancel_button()

    def _on_png_scan_finished(self, entries_obj: object) -> None:
        if self._stopping:
            return
        self.progress.setRange(0, 100)
        if entries_obj is None:
            self.progress.setValue(0)
            self.status_lbl.setText(tr("Сканирование отменено"))
            if self._png_entries:
                tot = sum(e.size_bytes for e in self._png_entries)
                self.png_summary_lbl.setText(
                    tr("Найдено эскизов: {count} (общий размер: {size})", count=len(self._png_entries), size=format_bytes(tot))
                )
            else:
                self.png_summary_lbl.setText(tr("Сканирование отменено"))
            return
        if not isinstance(entries_obj, list):
            return
        entries = entries_obj
        self._png_entries = entries
        self.png_table.setUpdatesEnabled(False)
        self.png_table.blockSignals(True)
        try:
            self.png_table.setRowCount(len(entries))
            for row, e in enumerate(entries):
                it = QTableWidgetItem(e.rel_path)
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Checked)
                self.png_table.setItem(row, 0, it)
                dims = f"{e.width}×{e.height}" if e.width > 0 else "?"
                self.png_table.setItem(row, 1, QTableWidgetItem(dims))
                self.png_table.setItem(row, 2, QTableWidgetItem(format_bytes(e.size_bytes)))
        finally:
            self.png_table.blockSignals(False)
            self.png_table.setUpdatesEnabled(True)

        tot = sum(e.size_bytes for e in entries)
        self.png_summary_lbl.setText(
            tr("Найдено эскизов: {count} (общий размер: {size})", count=len(entries), size=format_bytes(tot))
        )
        self._sync_png_select_all()
        self.progress.setValue(100)
        self.status_lbl.setText(tr("Готово"))

    def _on_scan_error(self, message: str) -> None:
        if self._stopping:
            return
        if self.progress.maximum() == 0:
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
        self.status_lbl.setText(f"{tr('Ошибка')}: {message}")
        QMessageBox.warning(self, tr("Ошибка"), message)

    def _run_png_optimize(self) -> None:
        if (
            (self._png_worker is not None and self._png_worker.isRunning())
            or (self._png_scan_worker is not None and self._png_scan_worker.isRunning())
        ):
            return
        selected = [
            self._png_entries[r]
            for r in range(len(self._png_entries))
            if self.png_table.item(r, 0)
            and self.png_table.item(r, 0).checkState() == Qt.CheckState.Checked
        ]
        if not selected:
            return
        if not confirm_destructive(
            self,
            tr("Оптимизация миниатюр"),
            tr("Перезаписать и сжать выбранные PNG-файлы ({count})?", count=len(selected)),
        ):
            return
        self.btn_opt_png.setEnabled(False)
        self.btn_scan_png.setEnabled(False)
        self.chk_select_all_png.setEnabled(False)
        worker = _PngOptimizeWorker(selected, self.spin_max_dim.value(), parent=self)
        worker.started.connect(self._update_cancel_button)
        worker.progress.connect(self._on_progress)
        worker.finished_opt.connect(self._on_png_finished)
        worker.finished.connect(self._on_png_worker_done)
        self._png_worker = worker
        worker.start()
        self._update_cancel_button()

    def _on_png_worker_done(self) -> None:
        if self._png_worker is not None:
            self._png_worker.deleteLater()
            self._png_worker = None
        if not self._stopping:
            self.btn_scan_png.setEnabled(True)
            self._sync_png_select_all()
            self._update_cancel_button()

    def _on_png_finished(self, done: int, saved: int, errors: object) -> None:
        if self._stopping:
            return
        self.progress.setValue(100)
        self.status_lbl.setText(tr("Готово"))
        err_list = errors if isinstance(errors, list) else []
        msg = tr("Обработано PNG: {count}\nОсвобождено места: {size}", count=done, size=format_bytes(saved))
        if err_list:
            msg += "\n\n" + _format_compact_errors([str(x) for x in err_list])
            QMessageBox.warning(self, tr("Оптимизация завершена"), msg)
        else:
            QMessageBox.information(self, tr("Оптимизация завершена"), msg)
        if self._stopping:
            return
        self._scan_pngs()

    def _persist_chdman_path(self, raw_path: str) -> None:
        cleaned = raw_path.strip()
        if self._on_chdman_path_changed is not None:
            self._on_chdman_path_changed(cleaned)

    def _on_chdman_editing_finished(self) -> None:
        cleaned = self.chdman_edit.text().strip()
        if not cleaned or Path(cleaned).is_file():
            self._persist_chdman_path(cleaned)

    def _browse_chdman(self) -> None:
        p_str, _ = QFileDialog.getOpenFileName(
            self, tr("Указать chdman"), self.chdman_edit.text(), "chdman (*)"
        )
        if p_str:
            self.chdman_edit.setText(p_str)
            self._persist_chdman_path(p_str)

    def _scan_cues(self) -> None:
        if self._stopping or (
            (self._cue_scan_worker is not None and self._cue_scan_worker.isRunning())
            or (self._chd_worker is not None and self._chd_worker.isRunning())
        ):
            return
        self.btn_scan_cue.setEnabled(False)
        self.btn_convert_chd.setEnabled(False)
        self.chk_select_all_chd.setEnabled(False)
        self.progress.setRange(0, 0)
        self.status_lbl.setText(tr("Поиск BIN/CUE в плейлистах..."))
        w = _CueScanWorker(self.retroarch_dir, self.playlists, parent=self)
        w.started.connect(self._update_cancel_button)
        w.progress.connect(self._on_cue_scan_progress)
        w.finished_scan.connect(self._on_cue_scan_finished)
        w.error_occurred.connect(self._on_scan_error)
        w.finished.connect(self._on_cue_scan_done)
        self._cue_scan_worker = w
        w.start()
        self._update_cancel_button()

    def _on_cue_scan_progress(self, cur: int, tot: int, _found: int, pl_name: str) -> None:
        if self._stopping:
            return
        if tot > 0:
            if self.progress.maximum() != tot or self.progress.minimum() != 0:
                self.progress.setRange(0, tot)
            self.progress.setValue(cur)
            self.status_lbl.setText(
                tr("Сканирование плейлистов: {cur} / {total} ({name})", cur=cur, total=tot, name=pl_name)
            )

    def _on_cue_scan_done(self) -> None:
        if self._cue_scan_worker is not None:
            self._cue_scan_worker.deleteLater()
            self._cue_scan_worker = None
        if not self._stopping:
            if self.progress.maximum() == 0:
                self.progress.setRange(0, 100)
                self.progress.setValue(0)
            self.btn_scan_cue.setEnabled(self._chd_worker is None)
            self._sync_chd_select_all()
            self._update_cancel_button()

    def _on_cue_scan_finished(self, entries_obj: object) -> None:
        if self._stopping:
            return
        self.progress.setRange(0, 100)
        if entries_obj is None:
            self.progress.setValue(0)
            self.status_lbl.setText(tr("Сканирование отменено"))
            return
        if not isinstance(entries_obj, list):
            return
        entries = entries_obj
        self._chd_entries = entries
        self.chd_table.blockSignals(True)
        self.chd_table.setRowCount(len(entries))
        for row, e in enumerate(entries):
            it = QTableWidgetItem(e.playlist_name)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked)
            self.chd_table.setItem(row, 0, it)
            self.chd_table.setItem(row, 1, QTableWidgetItem(e.game_label))
            self.chd_table.setItem(row, 2, QTableWidgetItem(str(e.local_cue_path)))
            self.chd_table.setItem(row, 3, QTableWidgetItem(format_bytes(e.total_bytes)))
        self.chd_table.blockSignals(False)
        self._sync_chd_select_all()
        self.progress.setValue(100)
        self.status_lbl.setText(tr("Готово"))

    def _run_chd_convert(self) -> None:
        if (
            (self._chd_worker is not None and self._chd_worker.isRunning())
            or (self._cue_scan_worker is not None and self._cue_scan_worker.isRunning())
        ):
            return
        exe = find_chdman_executable(self.chdman_edit.text())
        if exe is None:
            QMessageBox.warning(
                self,
                tr("chdman не найден"),
                tr("Укажите существующий исполняемый файл chdman."),
            )
            return
        if self.chdman_edit.text().strip() != str(exe):
            self.chdman_edit.setText(str(exe))
        self._persist_chdman_path(str(exe))
        selected = [
            self._chd_entries[r]
            for r in range(len(self._chd_entries))
            if self.chd_table.item(r, 0)
            and self.chd_table.item(r, 0).checkState() == Qt.CheckState.Checked
        ]
        if not selected:
            return
        if self.chk_del_cue.isChecked():
            if not confirm_destructive(
                self,
                tr("Подтверждение"),
                tr(
                    "После конвертации в CHD исходные файлы BIN/CUE ({count} игр) будут удалены и плейлисты обновлены. Продолжить?",
                    count=len(selected),
                ),
            ):
                return
        self.btn_convert_chd.setEnabled(False)
        self.btn_scan_cue.setEnabled(False)
        self.chk_select_all_chd.setEnabled(False)
        self._clear_chd_log()
        worker = _ChdConvertWorker(
            selected, self.retroarch_dir, exe, self.chk_del_cue.isChecked(), parent=self
        )
        worker.started.connect(self._update_cancel_button)
        worker.progress.connect(self._on_chd_progress)
        worker.log_line.connect(self._append_chd_log)
        worker.finished_conv.connect(self._on_chd_finished)
        worker.finished.connect(self._on_chd_worker_done)
        self._chd_worker = worker
        worker.start()
        self._update_cancel_button()

    def _refresh_download_chdman_button(self) -> None:
        in_bin = (BIN_DIR / "chdman.exe").is_file() or (BIN_DIR / "chdman").is_file()
        self.btn_download_chdman.setVisible(not in_bin)

    def _start_download_chdman(self) -> None:
        if (
            (self._chdman_dl_worker is not None and self._chdman_dl_worker.isRunning())
            or (self._chd_worker is not None and self._chd_worker.isRunning())
        ):
            return
        self.btn_download_chdman.setEnabled(False)
        self.btn_convert_chd.setEnabled(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.status_lbl.setText(tr("Загрузка chdman.exe в bin/..."))
        worker = _ChdmanDownloadWorker(parent=self)
        worker.started.connect(self._update_cancel_button)
        worker.progress.connect(self._on_dl_chdman_progress)
        worker.finished_dl.connect(self._on_dl_chdman_finished)
        worker.finished.connect(self._on_dl_chdman_worker_done)
        self._chdman_dl_worker = worker
        worker.start()
        self._update_cancel_button()

    def _on_dl_chdman_progress(self, pct: int, text: str) -> None:
        self.progress.setValue(pct)
        self.status_lbl.setText(text)

    def _on_dl_chdman_finished(self, ok: bool, result: str) -> None:
        self.btn_download_chdman.setEnabled(True)
        self.btn_convert_chd.setEnabled(bool(self._chd_entries))
        if ok:
            self.chdman_edit.setText(result)
            self._persist_chdman_path(result)
            self._refresh_download_chdman_button()
            self.progress.setValue(100)
            self.status_lbl.setText(tr("chdman загружен: {path}", path=result))
        else:
            self.status_lbl.setText(result)
            QMessageBox.warning(self, tr("Ошибка загрузки chdman"), result)

    def _on_dl_chdman_worker_done(self) -> None:
        if self._chdman_dl_worker is not None and not self._chdman_dl_worker.isRunning():
            self._chdman_dl_worker.deleteLater()
            self._chdman_dl_worker = None
        self._update_cancel_button()

    def _clear_chd_log(self) -> None:
        self.chd_log.clear()
        self._chd_log_last_replaceable = False

    def _append_chd_log(self, text: str, replace_last: bool = False) -> None:
        if (
            replace_last
            and self._chd_log_last_replaceable
            and self.chd_log.document().characterCount() > 1
        ):
            cursor = self.chd_log.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            cursor.movePosition(
                QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor
            )
            cursor.insertText(text)
        else:
            self.chd_log.appendPlainText(text)
        self._chd_log_last_replaceable = replace_last
        sb = self.chd_log.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def _on_chd_progress(self, cur: int, tot: int, text: str) -> None:
        self.progress.setRange(0, max(1, tot))
        self.progress.setValue(cur)
        self.status_lbl.setText(text)

    def _on_chd_worker_done(self) -> None:
        if self._chd_worker is not None:
            self._chd_worker.deleteLater()
            self._chd_worker = None
        if not self._stopping:
            self.btn_scan_cue.setEnabled(True)
            self._sync_chd_select_all()
            self._update_cancel_button()

    def _on_chd_finished(self, done: int, saved: int, errors: object) -> None:
        if self._stopping:
            return
        if done > 0:
            self.playlists_modified = True
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self.status_lbl.setText(tr("Готово"))
        err_list = errors if isinstance(errors, list) else []
        msg = tr("Конвертировано игр в CHD: {count}\nЭкономия: {size}", count=done, size=format_bytes(saved))
        if err_list:
            msg += "\n\n" + _format_compact_errors([str(x) for x in err_list])
            msg += "\n\n" + tr("Подробности см. в логе chdman ниже.")
            QMessageBox.warning(self, tr("Конвертация CHD"), msg)
        else:
            QMessageBox.information(self, tr("Конвертация CHD"), msg)
        if self._stopping:
            return
        self._scan_cues()

    def _on_progress(self, cur: int, tot: int, text: str) -> None:
        self.progress.setRange(0, max(1, tot))
        self.progress.setValue(cur)
        self.status_lbl.setText(f"{cur}/{tot}: {text}")

    def _update_cancel_button(self) -> None:
        running = any(
            w is not None and w.isRunning()
            for w in (
                self._png_scan_worker,
                self._cue_scan_worker,
                self._png_worker,
                self._chd_worker,
                self._chdman_dl_worker,
            )
        )
        self.btn_cancel.setEnabled(running)

    def _cancel_active_operation(self) -> None:
        self.btn_cancel.setEnabled(False)
        self.status_lbl.setText(tr("Отмена..."))
        for w in (
            self._png_scan_worker,
            self._cue_scan_worker,
            self._png_worker,
            self._chd_worker,
            self._chdman_dl_worker,
        ):
            if w is not None:
                w.cancel()

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        for w in (
            self._png_worker,
            self._chd_worker,
            self._png_scan_worker,
            self._cue_scan_worker,
            self._chdman_dl_worker,
        ):
            if w is not None:
                w.cancel()
        for w in (
            self._png_worker,
            self._chd_worker,
            self._png_scan_worker,
            self._cue_scan_worker,
            self._chdman_dl_worker,
        ):
            stop_worker_safely(w, timeout_ms=3000)
        self._png_worker = None
        self._chd_worker = None
        self._png_scan_worker = None
        self._cue_scan_worker = None
        self._chdman_dl_worker = None

    def done(self, result: int) -> None:
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._stop_workers()
        super().closeEvent(event)
