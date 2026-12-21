"""Dedicated interactive tab panel for RetroArch cheats (.cht) and libretro-database downloads."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from PyQt6.QtCore import QEvent, Qt, QThread, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..cheat_manager import (
    CheatCode,
    CheatFile,
    CwCheatDatabaseClient,
    CwCheatGame,
    DuckStationCheatEntry,
    DuckStationCheatsClient,
    ExternalCheatImportResult,
    GameCheatStatus,
    LibretroCheatsClient,
    _count_cht_quick,
    _validate_safe_name,
    build_gamehacking_search_url,
    inspect_playlist_cheats,
    list_local_cheat_files,
    match_remote_cheat_filename,
    merge_cheat_codes,
    parse_cht,
    parse_external_cheat_text,
    resolve_cheat_system_name,
    resolve_cheats_dir,
    save_cht,
    score_cheat_search_match,
)
from ..config import AppConfig, PROJECT_ROOT
from ..i18n import tr
from ..libretro_client import RateLimitError
from ..models import GameEntry, PlaylistInfo
from ..operation_history import OperationHistory
from .icons import fa_icon
from .qt_utils import (
    configure_resizable_table,
    confirm_destructive,
    escape_html,
    open_local_path,
    stop_worker_safely,
)
from .searchable_combo import SearchableComboBox

logger = logging.getLogger(__name__)

_ALL_LOCAL_KEY = "__all_local__"


def _history() -> OperationHistory:
    return OperationHistory(PROJECT_ROOT / "cache" / "operation_history.json")


# ------------------------------------------------------------------
# Background Workers
# ------------------------------------------------------------------


class _PlaylistCheatsScanWorker(QThread):
    finished_scan = pyqtSignal(int, str, object)  # gen, system_dir, list[GameCheatStatus]
    error_occurred = pyqtSignal(int, str)

    def __init__(
        self,
        gen: int,
        retroarch_dir: Path,
        playlist: PlaylistInfo | None,
        all_local: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.gen = gen
        self.retroarch_dir = retroarch_dir
        self.playlist = playlist
        self.all_local = all_local

    def run(self) -> None:
        try:
            if self.all_local or self.playlist is None:
                pairs = list_local_cheat_files(self.retroarch_dir)
                items: list[GameCheatStatus] = []
                for sys_name, path in pairs:
                    total, enabled = _count_cht_quick(path)
                    fake_game = GameEntry(
                        label=f"[{sys_name}] {path.stem}",
                        path=str(path),
                        sanitized_name=path.stem,
                        playlist_name=sys_name,
                    )
                    items.append(
                        GameCheatStatus(
                            game=fake_game,
                            system_dir=sys_name,
                            cht_path=path,
                            total_cheats=total,
                            enabled_cheats=enabled,
                        )
                    )
                self.finished_scan.emit(self.gen, "", items)
            else:
                sys_dir, statuses = inspect_playlist_cheats(self.retroarch_dir, self.playlist)
                self.finished_scan.emit(self.gen, sys_dir, statuses)
        except Exception as exc:
            self.error_occurred.emit(self.gen, str(exc))


class _BatchCheatDownloadWorker(QThread):
    progress_updated = pyqtSignal(int, int, str)  # done, total, current_label
    finished_batch = pyqtSignal(int, int, int, int, str)  # gen, downloaded, not_found, skipped, error

    def __init__(
        self,
        gen: int,
        client: LibretroCheatsClient,
        retroarch_dir: Path,
        playlist_name: str,
        games: list[GameEntry],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.gen = gen
        self.client = client
        self.retroarch_dir = retroarch_dir
        self.playlist_name = playlist_name
        self.games = list(games)
        self._cancel = threading.Event()

    def request_cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        downloaded = 0
        not_found = 0
        skipped = 0
        try:
            systems = self.client.list_systems(force_refresh=False)
            if self._cancel.is_set():
                self.finished_batch.emit(self.gen, downloaded, not_found, skipped, "")
                return
            sys_name = resolve_cheat_system_name(self.playlist_name, systems)
            if not sys_name or sys_name not in systems:
                self.finished_batch.emit(
                    self.gen,
                    0,
                    len(self.games),
                    0,
                    tr(
                        "Система «{name}» не найдена в libretro-database. Попробуйте «Каталог читов...».",
                        name=self.playlist_name,
                    ),
                )
                return

            remote_files = self.client.list_system_cheats(sys_name, force_refresh=False)
            if self._cancel.is_set():
                self.finished_batch.emit(self.gen, downloaded, not_found, skipped, "")
                return

            cheats_dir = resolve_cheats_dir(self.retroarch_dir)
            total = len(self.games)
            for idx, game in enumerate(self.games):
                if self._cancel.is_set():
                    break
                self.progress_updated.emit(idx, total, game.label)
                matched = match_remote_cheat_filename(game, remote_files)
                if not matched:
                    not_found += 1
                    continue
                dest = cheats_dir / sys_name / matched
                if dest.is_file():
                    skipped += 1
                    continue
                self.client.download_cheat_file(sys_name, matched, cheats_dir)
                downloaded += 1
            self.progress_updated.emit(total, total, "")
            self.finished_batch.emit(self.gen, downloaded, not_found, skipped, "")
        except RateLimitError as exc:
            self.finished_batch.emit(self.gen, downloaded, not_found, skipped, str(exc))
        except Exception as exc:
            self.finished_batch.emit(self.gen, downloaded, not_found, skipped, str(exc))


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


class _DuckStationListWorker(QThread):
    finished_entries = pyqtSignal(int, object)  # gen, list[DuckStationCheatEntry]
    error_occurred = pyqtSignal(int, str)

    def __init__(
        self,
        gen: int,
        client: DuckStationCheatsClient,
        include_patches: bool,
        force_refresh: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.gen = gen
        self.client = client
        self.include_patches = include_patches
        self.force_refresh = force_refresh

    def run(self) -> None:
        try:
            entries = self.client.list_entries(
                include_patches=self.include_patches,
                force_refresh=self.force_refresh,
            )
            self.finished_entries.emit(self.gen, entries)
        except Exception as exc:
            self.error_occurred.emit(self.gen, str(exc))


class _DuckStationDownloadWorker(QThread):
    finished_dl = pyqtSignal(bool, str, int, int)  # ok, path_or_err, imported, skipped

    def __init__(
        self,
        client: DuckStationCheatsClient,
        entry: DuckStationCheatEntry,
        dest_dir: Path,
        system_dir: str = "Sony - PlayStation",
        local_filename: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.client = client
        self.entry = entry
        self.dest_dir = dest_dir
        self.system_dir = system_dir
        self.local_filename = local_filename

    def run(self) -> None:
        try:
            saved, imported, skipped = self.client.download_and_convert(
                self.entry,
                self.dest_dir,
                system_dir=self.system_dir,
                local_filename=self.local_filename,
            )
            self.finished_dl.emit(True, str(saved), imported, skipped)
        except Exception as exc:
            self.finished_dl.emit(False, str(exc), 0, 0)


class _CwCheatListWorker(QThread):
    finished_games = pyqtSignal(int, object)  # gen, list[CwCheatGame]
    error_occurred = pyqtSignal(int, str)

    def __init__(
        self,
        gen: int,
        client: CwCheatDatabaseClient,
        force_refresh: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.gen = gen
        self.client = client
        self.force_refresh = force_refresh

    def run(self) -> None:
        try:
            games = self.client.list_games(force_refresh=self.force_refresh)
            self.finished_games.emit(self.gen, games)
        except Exception as exc:
            self.error_occurred.emit(self.gen, str(exc))


# ------------------------------------------------------------------
# External Cheat Import Dialog (Pro Mode)
# ------------------------------------------------------------------


_IMPORT_FORMAT_LABELS = {
    "libretro": "RetroArch / libretro (.cht)",
    "duckstation": "DuckStation (.cht)",
    "cwcheat": "CWCheat / PPSSPP (.db / .ini)",
    "raw_text": "GameShark / Action Replay / Game Genie",
}


class _CheatDropTextEdit(QPlainTextEdit):
    """QPlainTextEdit that loads dropped local cheat files instead of inserting file:/// URLs."""

    file_dropped = pyqtSignal(object)  # Path

    def _first_local_file(self, mime_data) -> Path | None:
        if mime_data is None or not mime_data.hasUrls():
            return None
        for u in mime_data.urls():
            if u.isLocalFile():
                p = Path(u.toLocalFile())
                if p.is_file():
                    return p
        return None

    def dragEnterEvent(self, event) -> None:
        if self._first_local_file(event.mimeData()) is not None:
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if self._first_local_file(event.mimeData()) is not None:
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        p = self._first_local_file(event.mimeData())
        if p is not None:
            event.acceptProposedAction()
            self.file_dropped.emit(p)
            return
        super().dropEvent(event)


class CheatImportDialog(QDialog):
    """Import cheats from external formats (.cht, DuckStation, CWCheat, or pasted codes)."""

    def __init__(
        self,
        *,
        game_label: str = "",
        has_existing: bool = False,
        initial_file: Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._has_existing = has_existing
        self._last_result = ExternalCheatImportResult("unknown")
        self.imported_codes: list[CheatCode] = []
        self.replace_mode: bool = False
        self.format_name: str = "unknown"
        self.skipped_count: int = 0

        self.setWindowTitle(tr("Импорт читов"))
        self.setWindowIcon(fa_icon("file-import", "primary"))
        self.setAcceptDrops(True)
        self.resize(700, 520)

        self._build_ui(game_label)
        if initial_file is not None and initial_file.is_file():
            self._load_file(initial_file)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            for u in event.mimeData().urls():
                if u.isLocalFile() and Path(u.toLocalFile()).is_file():
                    event.acceptProposedAction()
                    return
        super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            for u in event.mimeData().urls():
                if u.isLocalFile():
                    p = Path(u.toLocalFile())
                    if p.is_file():
                        event.acceptProposedAction()
                        self._load_file(p)
                        return
        super().dropEvent(event)

    def _build_ui(self, game_label: str) -> None:
        layout = QVBoxLayout(self)

        if game_label:
            lbl_g = QLabel(
                f"<b>{escape_html(tr('Целевая игра:'))}</b> {escape_html(game_label)}"
            )
            lbl_g.setWordWrap(True)
            layout.addWidget(lbl_g)

        top = QHBoxLayout()
        self.btn_browse_file = QPushButton(tr("Выбрать файл..."))
        self.btn_browse_file.setIcon(fa_icon("folder-open", "folder"))
        self.btn_browse_file.clicked.connect(self._on_browse_file)
        top.addWidget(self.btn_browse_file)

        self.btn_paste = QPushButton(tr("Вставить из буфера"))
        self.btn_paste.setIcon(fa_icon("paste", "accent"))
        self.btn_paste.clicked.connect(self._on_paste_clipboard)
        top.addWidget(self.btn_paste)

        top.addStretch(1)
        layout.addLayout(top)

        self.text_edit = _CheatDropTextEdit()
        self.text_edit.file_dropped.connect(self._load_file)
        self.text_edit.setPlaceholderText(
            tr(
                "Выберите файл (.cht, DuckStation .cht, CWCheat .db/.ini, .txt) "
                "или вставьте коды GameShark / Action Replay / Game Genie сюда..."
            )
        )
        self.text_edit.textChanged.connect(self._reparse_text)
        layout.addWidget(self.text_edit, 1)

        # CWCheat multi-game selector (shown only when cheat.db has >1 game)
        self.cw_row_widget = QWidget()
        cw_row = QHBoxLayout(self.cw_row_widget)
        cw_row.setContentsMargins(0, 0, 0, 0)
        cw_row.addWidget(QLabel(tr("Игра в CWCheat:")))
        self.cw_game_combo = SearchableComboBox()
        self.cw_game_combo.currentIndexChanged.connect(self._on_cw_game_changed)
        cw_row.addWidget(self.cw_game_combo, 1)
        self.cw_row_widget.setVisible(False)
        layout.addWidget(self.cw_row_widget)

        self.lbl_detected = QLabel(tr("Ожидание файла или текста..."))
        self.lbl_detected.setWordWrap(True)
        layout.addWidget(self.lbl_detected)

        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel(tr("Режим импорта:")))
        self.mode_combo = SearchableComboBox()
        self.mode_combo.addItem(tr("Добавить к текущим (без дубликатов)"), "merge")
        self.mode_combo.addItem(tr("Заменить текущий файл"), "replace")
        if not self._has_existing:
            self.mode_combo.setCurrentIndex(1)
        mode_row.addWidget(self.mode_combo, 1)
        layout.addLayout(mode_row)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_import = QPushButton(tr("Импортировать"))
        self.btn_import.setIcon(fa_icon("check", "success"))
        self.btn_import.setEnabled(False)
        self.btn_import.clicked.connect(self._on_accept)
        btns.addWidget(self.btn_import)
        btn_cancel = QPushButton(tr("Отмена"))
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_cancel)
        layout.addLayout(btns)

    def _on_browse_file(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            tr("Выберите файл читов"),
            "",
            tr("Файлы читов (*.cht *.db *.ini *.txt);;Все файлы (*.*)"),
        )
        if path_str:
            self._load_file(Path(path_str))

    def _load_file(self, path: Path) -> None:
        try:
            raw = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self.text_edit.setPlainText(raw)

    def _on_paste_clipboard(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            txt = cb.text()
            if txt:
                self.text_edit.setPlainText(txt)

    def _reparse_text(self) -> None:
        raw = self.text_edit.toPlainText()
        try:
            res = parse_external_cheat_text(raw)
        except Exception as exc:
            logger.warning("Failed to parse imported cheat text: %s", exc)
            res = ExternalCheatImportResult("unknown")
        self._last_result = res

        if res.format_name == "cwcheat" and len(res.cwcheat_games) > 1:
            self.cw_game_combo.blockSignals(True)
            self.cw_game_combo.clear()
            for idx, g in enumerate(res.cwcheat_games):
                lbl = f"{g.title or g.serial} [{g.serial}] ({len(g.cheats)})" if g.serial else f"{g.title} ({len(g.cheats)})"
                self.cw_game_combo.addItem(lbl, idx)
            self.cw_game_combo.setCurrentIndex(0)
            self.cw_game_combo.blockSignals(False)
            self.cw_row_widget.setVisible(True)
        else:
            self.cw_row_widget.setVisible(False)
        self._update_preview_label()

    def _on_cw_game_changed(self) -> None:
        self._update_preview_label()

    def _selected_codes(self) -> list[CheatCode]:
        res = self._last_result
        if res.format_name == "cwcheat" and len(res.cwcheat_games) > 1:
            idx = self.cw_game_combo.currentData()
            if isinstance(idx, int) and 0 <= idx < len(res.cwcheat_games):
                return list(res.cwcheat_games[idx].cheats)
        return list(res.cheats)

    def _update_preview_label(self) -> None:
        res = self._last_result
        codes = self._selected_codes()
        if res.format_name == "unknown" or not codes:
            if res.skipped_count > 0:
                self.lbl_detected.setText(
                    tr(
                        "Формат: {fmt} — совместимых читов: 0 (пропущено несовместимых блоков: {skipped}).",
                        fmt=_IMPORT_FORMAT_LABELS.get(res.format_name, res.format_name),
                        skipped=res.skipped_count,
                    )
                )
            else:
                self.lbl_detected.setText(tr("Читы не распознаны. Проверьте формат файла или текста."))
            self.btn_import.setEnabled(False)
            return

        fmt_label = _IMPORT_FORMAT_LABELS.get(res.format_name, res.format_name)
        if res.skipped_count > 0:
            self.lbl_detected.setText(
                tr(
                    "Распознан формат: {fmt} | Найдено читов: {count} (пропущено несовместимых блоков/Assembly: {skipped})",
                    fmt=fmt_label,
                    count=len(codes),
                    skipped=res.skipped_count,
                )
            )
        else:
            self.lbl_detected.setText(
                tr(
                    "Распознан формат: {fmt} | Найдено читов: {count}",
                    fmt=fmt_label,
                    count=len(codes),
                )
            )
        self.btn_import.setEnabled(True)

    def _on_accept(self) -> None:
        self.imported_codes = self._selected_codes()
        if not self.imported_codes:
            return
        self.replace_mode = str(self.mode_combo.currentData() or "merge") == "replace"
        self.format_name = self._last_result.format_name
        self.skipped_count = self._last_result.skipped_count
        self.accept()


# ------------------------------------------------------------------
# Manual Multi-Source Cheat Catalog Dialog
# ------------------------------------------------------------------


class CheatCatalogDialog(QDialog):
    """Manual browser and downloader for cheats from libretro-database, DuckStation chtdb, and CWCheat DB."""

    def __init__(
        self,
        cheats_dir: Path,
        client: LibretroCheatsClient,
        preferred_system: str = "",
        initial_query: str = "",
        ds_client: DuckStationCheatsClient | None = None,
        cw_client: CwCheatDatabaseClient | None = None,
        ui_mode: str = "pro",
        target_local_filename: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.cheats_dir = Path(cheats_dir)
        self.client = client
        self.ds_client = ds_client or DuckStationCheatsClient(
            cache_dir=client.cache_dir.parent,
            github_token=getattr(client, "_github_token", "") or "",
        )
        self._owns_ds_client = ds_client is None
        self.cw_client = cw_client or CwCheatDatabaseClient(
            cache_dir=client.cache_dir.parent
        )
        self._owns_cw_client = cw_client is None
        self._preferred_system = (preferred_system or "").strip()
        self._ui_mode = (ui_mode or "pro").strip().lower()
        self._target_local_filename = (target_local_filename or "").strip()
        self.downloaded_any: bool = False

        self._remote_files: list[str] = []
        self._ds_entries: list[DuckStationCheatEntry] = []
        self._cw_games: list[CwCheatGame] = []
        self._has_loaded_source: bool = False

        self._sys_worker: _CheatSystemsWorker | None = None
        self._files_worker: _CheatFilesWorker | None = None
        self._ds_list_worker: _DuckStationListWorker | None = None
        self._cw_list_worker: _CwCheatListWorker | None = None
        self._orphan_workers: list[QThread] = []
        self._files_gen: int = 0
        self._dl_worker: QThread | None = None
        self._stopping: bool = False

        self.setWindowTitle(tr("Каталог читов"))
        self.setWindowIcon(fa_icon("globe", "primary"))
        self.resize(840, 580)

        self._build_ui(initial_query)
        self._load_remote_systems()

    def _current_source(self) -> str:
        return str(self.source_combo.currentData() or "libretro")

    def _build_ui(self, initial_query: str) -> None:
        layout = QVBoxLayout(self)

        # Source selector row (visible in Pro mode)
        self.source_row_widget = QWidget()
        src_row = QHBoxLayout(self.source_row_widget)
        src_row.setContentsMargins(0, 0, 0, 0)
        src_row.addWidget(QLabel(tr("Источник:")))
        self.source_combo = SearchableComboBox()
        self.source_combo.addItem("libretro-database", "libretro")
        self.source_combo.addItem("DuckStation chtdb (PS1)", "duckstation")
        self.source_combo.addItem("CWCheat-Database-Plus (PSP)", "cwcheat")
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        src_row.addWidget(self.source_combo, 1)

        self.btn_refresh_source = QPushButton(tr("Обновить базу"))
        self.btn_refresh_source.setIcon(fa_icon("rotate", "primary"))
        self.btn_refresh_source.clicked.connect(lambda: self._load_active_source(force_refresh=True))
        self.btn_refresh_source.setVisible(False)
        src_row.addWidget(self.btn_refresh_source)
        self.source_row_widget.setVisible(self._ui_mode == "pro")
        layout.addWidget(self.source_row_widget)

        # DuckStation patches checkbox row
        self.ds_options_widget = QWidget()
        ds_row = QHBoxLayout(self.ds_options_widget)
        ds_row.setContentsMargins(0, 0, 0, 0)
        self.chk_include_patches = QCheckBox(
            tr("Включая патчи (60 FPS, widescreen — экспериментально)")
        )
        self.chk_include_patches.setToolTip(
            tr(
                "Патчи работают в экспериментальном режиме: импортируются только совместимые GameShark-коды, "
                "Assembly-патчи DuckStation пропускаются."
            )
        )
        self.chk_include_patches.toggled.connect(lambda _chk: self._load_ds_entries(force_refresh=False))
        ds_row.addWidget(self.chk_include_patches)
        ds_row.addStretch(1)
        self.ds_options_widget.setVisible(False)
        layout.addWidget(self.ds_options_widget)

        # Libretro system row
        self.sys_row_widget = QWidget()
        top = QHBoxLayout(self.sys_row_widget)
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(QLabel(tr("Система:")))
        self.remote_sys_combo = SearchableComboBox()
        self.remote_sys_combo.currentIndexChanged.connect(self._load_remote_files)
        top.addWidget(self.remote_sys_combo, 1)

        self.btn_load_systems = QPushButton(tr("Обновить список систем"))
        self.btn_load_systems.setIcon(fa_icon("cloud-arrow-down", "primary"))
        self.btn_load_systems.clicked.connect(self._load_remote_systems)
        top.addWidget(self.btn_load_systems)
        layout.addWidget(self.sys_row_widget)

        self.remote_search = QLineEdit()
        self.remote_search.setPlaceholderText(tr("Фильтр по названию игры..."))
        if initial_query:
            self.remote_search.setText(initial_query)
        self.remote_search.textChanged.connect(self._rebuild_remote_list)
        layout.addWidget(self.remote_search)

        # Empty-state banner when filter/source yields 0 items
        self.remote_empty_banner = QFrame()
        self.remote_empty_banner.setFrameShape(QFrame.Shape.StyledPanel)
        eb = QHBoxLayout(self.remote_empty_banner)
        eb.setContentsMargins(10, 8, 10, 8)
        self.remote_empty_lbl = QLabel()
        self.remote_empty_lbl.setWordWrap(True)
        eb.addWidget(self.remote_empty_lbl, 1)
        self.btn_clear_remote_filter = QPushButton(tr("Сбросить фильтр"))
        self.btn_clear_remote_filter.setIcon(fa_icon("xmark", "warning"))
        self.btn_clear_remote_filter.clicked.connect(self.remote_search.clear)
        eb.addWidget(self.btn_clear_remote_filter)
        self.btn_remote_gamehacking = QPushButton("GameHacking.org ↗")
        self.btn_remote_gamehacking.setIcon(fa_icon("arrow-up-right-from-square", "accent"))
        self.btn_remote_gamehacking.clicked.connect(self._open_gamehacking_for_query)
        eb.addWidget(self.btn_remote_gamehacking)
        self.remote_empty_banner.setVisible(False)
        layout.addWidget(self.remote_empty_banner)

        self.remote_list = QListWidget()
        self.remote_list.itemDoubleClicked.connect(lambda _it: self._download_selected_cht())
        layout.addWidget(self.remote_list, 1)

        bot = QHBoxLayout()
        self.remote_status = QLabel("libretro/libretro-database")
        bot.addWidget(self.remote_status, 1)
        self.remote_progress = QProgressBar()
        self.remote_progress.setRange(0, 0)
        self.remote_progress.setMaximumWidth(200)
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
        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(self.accept)
        bot.addWidget(btn_close)
        layout.addLayout(bot)

    def _on_source_changed(self) -> None:
        src = self._current_source()
        is_lr = src == "libretro"
        is_ds = src == "duckstation"
        self.sys_row_widget.setVisible(is_lr)
        self.ds_options_widget.setVisible(is_ds)
        self.btn_refresh_source.setVisible(not is_lr)
        if is_ds:
            self.remote_search.setPlaceholderText(
                tr("Фильтр по серийнику PS1 (например SLUS-00986, SCES)...")
            )
        else:
            self.remote_search.setPlaceholderText(tr("Фильтр по названию игры..."))
        self._load_active_source(force_refresh=False)

    def _load_active_source(self, *, force_refresh: bool = False) -> None:
        src = self._current_source()
        if src == "libretro":
            if self.remote_sys_combo.count() == 0 or force_refresh:
                self._load_remote_systems()
            else:
                self._rebuild_remote_list()
        elif src == "duckstation":
            self._load_ds_entries(force_refresh=force_refresh)
        elif src == "cwcheat":
            self._load_cw_games(force_refresh=force_refresh)

    def _open_gamehacking_for_query(self) -> None:
        query = self.remote_search.text().strip()
        src = self._current_source()
        if src == "duckstation":
            sys_name = "PlayStation"
        elif src == "cwcheat":
            sys_name = "PlayStation Portable"
        else:
            sys_name = str(self.remote_sys_combo.currentData() or self._preferred_system or "")
        url = build_gamehacking_search_url(query, sys_name)
        QDesktopServices.openUrl(QUrl(url))

    def _load_ds_entries(self, *, force_refresh: bool = False) -> None:
        self._files_gen += 1
        gen = self._files_gen
        if self._ds_list_worker is not None and self._ds_list_worker.isRunning():
            self._orphan_workers.append(self._ds_list_worker)
        self._ds_list_worker = None
        self._ds_entries = []
        self._has_loaded_source = False
        self.remote_list.clear()
        self.remote_empty_banner.setVisible(False)
        self.btn_dl_cht.setEnabled(False)
        self._refresh_remote_busy(True)
        self.remote_status.setText(tr("Загрузка списка DuckStation chtdb..."))
        w = _DuckStationListWorker(
            gen,
            self.ds_client,
            include_patches=self.chk_include_patches.isChecked(),
            force_refresh=force_refresh,
            parent=self,
        )
        w.finished_entries.connect(self._on_ds_entries_loaded)
        w.error_occurred.connect(self._on_files_error)
        w.finished.connect(lambda w=w: self._on_aux_list_worker_done(w))
        self._ds_list_worker = w
        w.start()

    def _on_ds_entries_loaded(self, gen: int, entries: object) -> None:
        if (
            self._stopping
            or gen != self._files_gen
            or self._current_source() != "duckstation"
            or not isinstance(entries, list)
        ):
            return
        self._ds_entries = entries
        self._has_loaded_source = True
        self.remote_status.setText(f"duckstation/chtdb: {len(self._ds_entries)}")
        self._rebuild_remote_list()

    def _load_cw_games(self, *, force_refresh: bool = False) -> None:
        self._files_gen += 1
        gen = self._files_gen
        if self._cw_list_worker is not None and self._cw_list_worker.isRunning():
            self._orphan_workers.append(self._cw_list_worker)
        self._cw_list_worker = None
        self._cw_games = []
        self._has_loaded_source = False
        self.remote_list.clear()
        self.remote_empty_banner.setVisible(False)
        self.btn_dl_cht.setEnabled(False)
        self._refresh_remote_busy(True)
        self.remote_status.setText(tr("Загрузка CWCheat-Database-Plus (cheat.db)..."))
        w = _CwCheatListWorker(
            gen,
            self.cw_client,
            force_refresh=force_refresh,
            parent=self,
        )
        w.finished_games.connect(self._on_cw_games_loaded)
        w.error_occurred.connect(self._on_files_error)
        w.finished.connect(lambda w=w: self._on_aux_list_worker_done(w))
        self._cw_list_worker = w
        w.start()

    def _on_cw_games_loaded(self, gen: int, games: object) -> None:
        if (
            self._stopping
            or gen != self._files_gen
            or self._current_source() != "cwcheat"
            or not isinstance(games, list)
        ):
            return
        self._cw_games = games
        self._has_loaded_source = True
        self.remote_status.setText(f"CWCheat-Database-Plus: {len(self._cw_games)}")
        self._rebuild_remote_list()

    def _on_aux_list_worker_done(self, worker) -> None:
        if worker in self._orphan_workers:
            self._orphan_workers.remove(worker)
        if worker is self._ds_list_worker:
            self._ds_list_worker = None
        if worker is self._cw_list_worker:
            self._cw_list_worker = None
        self._refresh_remote_busy()
        worker.deleteLater()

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
        if self._preferred_system:
            resolved = resolve_cheat_system_name(self._preferred_system, systems)
            idx = self.remote_sys_combo.findData(resolved)
            if idx >= 0:
                self.remote_sys_combo.setCurrentIndex(idx)
        self.remote_sys_combo.blockSignals(False)
        self.remote_status.setText(tr("Загружено систем: {count}", count=len(systems)))
        if self._current_source() == "libretro":
            self._load_remote_files()

    def _load_remote_files(self) -> None:
        if self._current_source() != "libretro":
            return
        sys_name = str(self.remote_sys_combo.currentData() or "")
        if not sys_name:
            return
        self._files_gen += 1
        gen = self._files_gen
        if self._files_worker is not None and self._files_worker.isRunning():
            self._orphan_workers.append(self._files_worker)
        self._files_worker = None
        self._remote_files = []
        self._has_loaded_source = False
        self.remote_list.clear()
        self.remote_empty_banner.setVisible(False)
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

    def _is_remote_busy(self) -> bool:
        return any(
            w is not None and w.isRunning()
            for w in (
                self._sys_worker,
                self._files_worker,
                self._ds_list_worker,
                self._cw_list_worker,
            )
        )

    def _refresh_remote_busy(self, force: bool = False) -> None:
        busy = force or self._is_remote_busy()
        self.remote_progress.setVisible(busy)
        self.btn_remote_cancel.setVisible(busy)

    def _cancel_remote_load(self) -> None:
        self._files_gen += 1
        for attr in ("_sys_worker", "_files_worker", "_ds_list_worker", "_cw_list_worker"):
            w = getattr(self, attr, None)
            if w is not None and w.isRunning():
                self._orphan_workers.append(w)
            setattr(self, attr, None)
        self.btn_load_systems.setEnabled(True)
        self._refresh_remote_busy()
        self.remote_status.setText(tr("Отменено"))

    def _on_files_loaded(self, gen: int, sys_name: str, files: object) -> None:
        if (
            self._stopping
            or gen != self._files_gen
            or self._current_source() != "libretro"
            or sys_name != str(self.remote_sys_combo.currentData() or "")
            or not isinstance(files, list)
        ):
            return
        self._remote_files = [str(f) for f in files]
        self._has_loaded_source = True
        self.remote_status.setText(f"{sys_name}: {len(self._remote_files)}")
        self._rebuild_remote_list()

    def _on_files_error(self, gen: int, message: str) -> None:
        if self._stopping or gen != self._files_gen:
            return
        self._refresh_remote_busy()
        self.remote_status.setText(f"{tr('Ошибка')}: {message}")

    def _rebuild_remote_list(self) -> None:
        q_raw = self.remote_search.text().strip()
        src = self._current_source()
        self.remote_list.clear()
        total_in_source = 0
        matched: list[tuple[float, str, object]] = []

        if src == "libretro":
            total_in_source = len(self._remote_files)
            for fname in self._remote_files:
                sc = score_cheat_search_match(q_raw, fname)
                if sc > 0.0:
                    matched.append((sc, fname, fname))
        elif src == "duckstation":
            total_in_source = len(self._ds_entries)
            for entry in self._ds_entries:
                tag = f"[{tr('патч — эксп.')}] " if entry.is_patch else ""
                label = f"{tag}{entry.filename}"
                sc = score_cheat_search_match(q_raw, f"{entry.filename} {entry.serial}")
                if sc > 0.0:
                    matched.append((sc, label, entry))
        elif src == "cwcheat":
            total_in_source = len(self._cw_games)
            for g in self._cw_games:
                hay = f"{g.title} {g.serial}"
                sc = score_cheat_search_match(q_raw, hay)
                if sc > 0.0:
                    lbl = f"{g.title or g.serial} [{g.serial}] ({len(g.cheats)})" if g.serial else f"{g.title} ({len(g.cheats)})"
                    matched.append((sc, lbl, g))

        if q_raw:
            matched.sort(key=lambda row: (-row[0], row[1].casefold()))
        for _sc, label, payload in matched:
            it = QListWidgetItem(label)
            it.setData(Qt.ItemDataRole.UserRole, payload)
            self.remote_list.addItem(it)

        count = self.remote_list.count()
        if count > 0:
            self.remote_list.setCurrentRow(0)
            self.remote_empty_banner.setVisible(False)
        elif not self._is_remote_busy() and (self._has_loaded_source or total_in_source > 0 or bool(q_raw)):
            if q_raw:
                self.remote_empty_lbl.setText(
                    tr(
                        "Ничего не найдено по запросу «{query}» (всего в источнике: {total}). "
                        "Попробуйте изменить фильтр или поискать на GameHacking.org.",
                        query=q_raw,
                        total=total_in_source,
                    )
                )
            else:
                self.remote_empty_lbl.setText(
                    tr("В выбранном источнике читы не найдены. Попробуйте другой источник или GameHacking.org.")
                )
            self.btn_clear_remote_filter.setVisible(bool(q_raw))
            self.remote_empty_banner.setVisible(True)
        else:
            self.remote_empty_banner.setVisible(False)

        self.btn_dl_cht.setEnabled(count > 0)

    def _download_selected_cht(self) -> None:
        item = self.remote_list.currentItem()
        if item is None or (self._dl_worker is not None and self._dl_worker.isRunning()):
            return
        src = self._current_source()

        if src == "libretro":
            sys_name = str(self.remote_sys_combo.currentData() or "")
            if not sys_name:
                return
            fname = str(item.data(Qt.ItemDataRole.UserRole) or item.text())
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
            return

        if src == "duckstation":
            entry = item.data(Qt.ItemDataRole.UserRole)
            if not isinstance(entry, DuckStationCheatEntry):
                return
            target_name = self._target_local_filename or entry.filename
            try:
                safe_file = _validate_safe_name(target_name, "filename")
            except ValueError as exc:
                QMessageBox.warning(self, tr("Ошибка"), str(exc))
                return
            dest = self.cheats_dir / "Sony - PlayStation" / safe_file
            if dest.exists() and not confirm_destructive(
                self,
                tr("Перезаписать файл"),
                tr("Файл уже существует:\n{path}\nПерезаписать?", path=dest),
            ):
                return
            self.btn_dl_cht.setEnabled(False)
            w_ds = _DuckStationDownloadWorker(
                self.ds_client,
                entry,
                self.cheats_dir,
                system_dir="Sony - PlayStation",
                local_filename=safe_file,
                parent=self,
            )
            w_ds.finished_dl.connect(self._on_ds_dl_finished)
            w_ds.finished.connect(self._on_dl_worker_done)
            self._dl_worker = w_ds
            w_ds.start()
            return

        if src == "cwcheat":
            game = item.data(Qt.ItemDataRole.UserRole)
            if not isinstance(game, CwCheatGame):
                return
            target_name = self._target_local_filename or f"{game.title or game.serial}.cht"
            try:
                saved = self.cw_client.export_game_to_cht(
                    game,
                    self.cheats_dir,
                    system_dir="Sony - PlayStation Portable",
                    local_filename=target_name,
                )
            except Exception as exc:
                QMessageBox.warning(self, tr("Ошибка"), str(exc))
                return
            self.downloaded_any = True
            self.remote_status.setText(
                tr(
                    "Импортировано из CWCheat ({count}): {name}",
                    count=len(game.cheats),
                    name=saved.name,
                )
            )

    def _on_dl_worker_done(self) -> None:
        if self._dl_worker is not None:
            self._dl_worker.deleteLater()
            self._dl_worker = None
        self.btn_dl_cht.setEnabled(self.remote_list.count() > 0)

    def _on_dl_finished(self, ok: bool, detail: str) -> None:
        if self._stopping:
            return
        if ok:
            self.downloaded_any = True
            self.remote_status.setText(tr("Файл сохранён: {name}", name=Path(detail).name))
        else:
            QMessageBox.warning(self, tr("Ошибка"), detail)

    def _on_ds_dl_finished(self, ok: bool, detail: str, imported: int, skipped: int) -> None:
        if self._stopping:
            return
        if ok:
            self.downloaded_any = True
            if skipped > 0:
                self.remote_status.setText(
                    tr(
                        "Конвертировано из DuckStation: {name} (кодов: {count}, пропущено Assembly: {skipped})",
                        name=Path(detail).name,
                        count=imported,
                        skipped=skipped,
                    )
                )
            else:
                self.remote_status.setText(
                    tr(
                        "Конвертировано из DuckStation: {name} (кодов: {count})",
                        name=Path(detail).name,
                        count=imported,
                    )
                )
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
            self._sys_worker,
            self._files_worker,
            self._ds_list_worker,
            self._cw_list_worker,
            self._dl_worker,
            *self._orphan_workers,
        ):
            stop_worker_safely(w, timeout_ms=2000)
        self._sys_worker = None
        self._files_worker = None
        self._ds_list_worker = None
        self._cw_list_worker = None
        self._dl_worker = None
        self._orphan_workers.clear()
        if self._owns_ds_client:
            self.ds_client.close()
        if self._owns_cw_client:
            self.cw_client.close()

    def done(self, result: int) -> None:
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._stop_workers()
        super().closeEvent(event)


# ------------------------------------------------------------------
# Main Window Tab: CheatPanel
# ------------------------------------------------------------------


class CheatPanel(QWidget):
    """Dedicated main-window tab for managing RetroArch cheats per playlist and downloading from libretro-database."""

    def __init__(
        self,
        config: AppConfig,
        cheats_client: LibretroCheatsClient | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.client = cheats_client or LibretroCheatsClient(
            github_token=getattr(config, "github_token", "") or ""
        )
        self.ds_client = DuckStationCheatsClient(
            github_token=getattr(config, "github_token", "") or ""
        )
        self.cw_client = CwCheatDatabaseClient()

        self._playlists: list[PlaylistInfo] = []
        self._playlists_by_name: dict[str, PlaylistInfo] = {}
        self._items: list[GameCheatStatus] = []
        self._visible_items: list[GameCheatStatus] = []
        self._detected_system_dir: str = ""

        self._current_status: GameCheatStatus | None = None
        self._current_cht: CheatFile | None = None
        self._dirty: bool = False
        self._guarding_dirty: bool = False
        self._last_selected_row: int = -1
        self._last_playlist_idx: int = -1
        self._ui_mode: str = (config.ui_mode or "pro").strip().lower()

        self._scan_gen: int = 0
        self._dl_gen: int = 0
        self._scan_worker: _PlaylistCheatsScanWorker | None = None
        self._dl_worker: _BatchCheatDownloadWorker | None = None
        self._pending_scan: bool = False
        self._has_loaded: bool = False

        self._build_ui()
        self.retranslate_ui()
        self.apply_ui_mode(self._ui_mode)
        self._update_controls_enabled()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        # Row 1: Context (Playlist + Batch download + Open folder + Refresh)
        top_row = QHBoxLayout()
        self.lbl_playlist = QLabel()
        top_row.addWidget(self.lbl_playlist)
        self.playlist_combo = SearchableComboBox()
        self.playlist_combo.setMinimumWidth(220)
        self.playlist_combo.setMaximumWidth(360)
        self.playlist_combo.setMaxVisibleItems(16)
        self.playlist_combo.currentIndexChanged.connect(self._on_playlist_changed)
        top_row.addWidget(self.playlist_combo)

        self.btn_dl_playlist = QPushButton()
        self.btn_dl_playlist.setIcon(fa_icon("cloud-arrow-down", "primary"))
        self.btn_dl_playlist.clicked.connect(self._on_download_playlist_cheats)
        top_row.addWidget(self.btn_dl_playlist)

        top_row.addStretch(1)

        self.btn_open_dir = QPushButton()
        self.btn_open_dir.setIcon(fa_icon("folder-open", "folder"))
        self.btn_open_dir.clicked.connect(self._open_cheats_dir)
        top_row.addWidget(self.btn_open_dir)

        self.btn_refresh = QPushButton()
        self.btn_refresh.setIcon(fa_icon("arrows-rotate", "primary"))
        self.btn_refresh.clicked.connect(self.refresh_cheats)
        top_row.addWidget(self.btn_refresh)
        root.addLayout(top_row)

        # Main splitter: Left game list | Right cheat code editor
        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left pane
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)

        flt_row = QHBoxLayout()
        self.lbl_search = QLabel()
        flt_row.addWidget(self.lbl_search)
        self.search_edit = QLineEdit()
        self.search_edit.textChanged.connect(self._rebuild_table)
        flt_row.addWidget(self.search_edit, 1)

        self.lbl_filter = QLabel()
        flt_row.addWidget(self.lbl_filter)
        self.filter_combo = SearchableComboBox()
        self.filter_combo.setMinimumWidth(135)
        self.filter_combo.currentIndexChanged.connect(self._rebuild_table)
        flt_row.addWidget(self.filter_combo)
        lv.addLayout(flt_row)

        self.table = QTableWidget(0, 2)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setDefaultSectionSize(26)
        configure_resizable_table(self.table, [290, 120])
        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        lv.addWidget(self.table, 1)

        self.counts_lbl = QLabel()
        self.counts_lbl.setStyleSheet("color: #aaa; font-size: 11px;")
        lv.addWidget(self.counts_lbl)
        self.splitter.addWidget(left)

        # Right pane: Cheat Editor
        self.editor_box = QGroupBox()
        self.editor_box.setAcceptDrops(True)
        self.editor_box.installEventFilter(self)
        rv = QVBoxLayout(self.editor_box)

        self.lbl_target = QLabel()
        self.lbl_target.setWordWrap(True)
        rv.addWidget(self.lbl_target)

        # Empty-state banner shown when selected game has no local .cht file
        self.empty_banner = QFrame()
        self.empty_banner.setFrameShape(QFrame.Shape.StyledPanel)
        eb_l = QHBoxLayout(self.empty_banner)
        eb_l.setContentsMargins(10, 8, 10, 8)
        self.lbl_empty_hint = QLabel()
        self.lbl_empty_hint.setWordWrap(True)
        eb_l.addWidget(self.lbl_empty_hint, 1)
        self.btn_dl_single = QPushButton()
        self.btn_dl_single.setIcon(fa_icon("download", "primary"))
        self.btn_dl_single.clicked.connect(self._on_download_single_game_cheat)
        eb_l.addWidget(self.btn_dl_single)
        self.btn_catalog = QPushButton()
        self.btn_catalog.setIcon(fa_icon("globe", "accent"))
        self.btn_catalog.clicked.connect(self._open_catalog_dialog)
        eb_l.addWidget(self.btn_catalog)
        self.btn_import_empty = QPushButton()
        self.btn_import_empty.setIcon(fa_icon("file-import", "primary"))
        self.btn_import_empty.clicked.connect(lambda: self._on_import_cht(None))
        eb_l.addWidget(self.btn_import_empty)
        self.btn_create_empty = QPushButton()
        self.btn_create_empty.setIcon(fa_icon("file-circle-plus", "success"))
        self.btn_create_empty.clicked.connect(self._on_create_empty_cht)
        eb_l.addWidget(self.btn_create_empty)
        self.empty_banner.setVisible(False)
        rv.addWidget(self.empty_banner)

        # In-file cheat filter row
        code_flt_row = QHBoxLayout()
        self.lbl_code_search = QLabel()
        code_flt_row.addWidget(self.lbl_code_search)
        self.code_search_edit = QLineEdit()
        self.code_search_edit.textChanged.connect(self._apply_code_filter)
        code_flt_row.addWidget(self.code_search_edit, 1)
        rv.addLayout(code_flt_row)

        self.code_table = QTableWidget(0, 3)
        self.code_table.verticalHeader().setDefaultSectionSize(25)
        configure_resizable_table(self.code_table, [54, 410, 210])
        self.code_table.itemChanged.connect(self._on_code_item_changed)
        self.code_table.installEventFilter(self)
        self.code_table.viewport().installEventFilter(self)
        rv.addWidget(self.code_table, 1)

        # Action bar
        act_row = QHBoxLayout()
        self.btn_en_all = QPushButton()
        self.btn_en_all.setIcon(fa_icon("check", "success"))
        self.btn_en_all.clicked.connect(lambda: self._set_all_enabled(True))
        act_row.addWidget(self.btn_en_all)

        self.btn_dis_all = QPushButton()
        self.btn_dis_all.setIcon(fa_icon("ban", "warning"))
        self.btn_dis_all.clicked.connect(lambda: self._set_all_enabled(False))
        act_row.addWidget(self.btn_dis_all)

        self.btn_add_code = QPushButton()
        self.btn_add_code.setIcon(fa_icon("plus", "success"))
        self.btn_add_code.clicked.connect(self._add_cheat_row)
        act_row.addWidget(self.btn_add_code)

        self.btn_del_code = QPushButton()
        self.btn_del_code.setIcon(fa_icon("minus", "danger"))
        self.btn_del_code.clicked.connect(self._del_cheat_row)
        act_row.addWidget(self.btn_del_code)

        self.btn_import_cht = QPushButton()
        self.btn_import_cht.setIcon(fa_icon("file-import", "primary"))
        self.btn_import_cht.clicked.connect(lambda: self._on_import_cht(None))
        act_row.addWidget(self.btn_import_cht)

        act_row.addStretch(1)

        self.btn_save_cht = QPushButton()
        self.btn_save_cht.setIcon(fa_icon("floppy-disk", "success"))
        self.btn_save_cht.clicked.connect(self._on_save_cht)
        act_row.addWidget(self.btn_save_cht)

        self.btn_reset_cht = QPushButton()
        self.btn_reset_cht.setIcon(fa_icon("rotate-left", "warning"))
        self.btn_reset_cht.clicked.connect(self._on_reset_cht)
        act_row.addWidget(self.btn_reset_cht)

        self.btn_del_cht = QPushButton()
        self.btn_del_cht.setIcon(fa_icon("trash", "danger"))
        self.btn_del_cht.clicked.connect(self._on_delete_cht)
        act_row.addWidget(self.btn_del_cht)
        rv.addLayout(act_row)

        self.splitter.addWidget(self.editor_box)
        self.splitter.setStretchFactor(0, 4)
        self.splitter.setStretchFactor(1, 6)
        self.splitter.setSizes([430, 820])
        root.addWidget(self.splitter, 1)

        # Bottom progress + status row
        bot_row = QHBoxLayout()
        self.status_lbl = QLabel()
        bot_row.addWidget(self.status_lbl, 1)
        self.progress_bar = QProgressBar()
        self.progress_bar.setMaximumWidth(240)
        self.progress_bar.setVisible(False)
        bot_row.addWidget(self.progress_bar)
        self.btn_cancel_dl = QPushButton()
        self.btn_cancel_dl.setIcon(fa_icon("ban", "danger"))
        self.btn_cancel_dl.clicked.connect(self._on_cancel_download)
        self.btn_cancel_dl.setVisible(False)
        bot_row.addWidget(self.btn_cancel_dl)
        root.addLayout(bot_row)

    # ------------------------------------------------------------------
    # i18n, UI Mode, Token & Lifecycle
    # ------------------------------------------------------------------

    def update_token(self, github_token: str) -> None:
        self.client.update_token(github_token)
        self.ds_client.update_token(github_token)

    def _populate_filter_combo(self) -> None:
        prev = str(self.filter_combo.currentData() or "all")
        self.filter_combo.blockSignals(True)
        self.filter_combo.clear()
        self.filter_combo.addItem(tr("Все игры"), "all")
        self.filter_combo.addItem(tr("Есть читы"), "has")
        self.filter_combo.addItem(tr("Есть включённые"), "enabled")
        self.filter_combo.addItem(tr("Без читов"), "missing")
        idx = self.filter_combo.findData(prev)
        self.filter_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.filter_combo.blockSignals(False)

    def retranslate_ui(self) -> None:
        self.lbl_playlist.setText(tr("Плейлист:"))
        self.btn_dl_playlist.setText(tr("Скачать читы (плейлист)"))
        self.btn_dl_playlist.setToolTip(
            tr("Найти и скачать недостающие .cht файлы из libretro-database для игр текущего плейлиста")
        )
        self.btn_catalog.setText(tr("Каталог читов..."))
        self.btn_catalog.setToolTip(
            tr("Открыть ручной поиск и загрузку читов из онлайн-баз (libretro-database, DuckStation, CWCheat)")
        )
        self.btn_open_dir.setText(tr("Папка cheats"))
        self.btn_refresh.setText(tr("Обновить"))

        self.lbl_search.setText(tr("Поиск:"))
        self.search_edit.setPlaceholderText(tr("Поиск игры..."))
        self.lbl_filter.setText(tr("Фильтр:"))
        self.table.setHorizontalHeaderLabels([tr("Игра"), tr("Читы")])

        self.editor_box.setTitle(tr("Редактор читов (.cht)"))
        self.lbl_empty_hint.setText(tr("Для этой игры ещё нет локального .cht файла."))
        self.btn_dl_single.setText(tr("Найти и скачать .cht"))
        self.btn_import_empty.setText(tr("Импорт..."))
        self.btn_import_empty.setToolTip(
            tr("Импортировать читы из файла (.cht, DuckStation, CWCheat) или буфера обмена")
        )
        self.btn_create_empty.setText(tr("Создать пустой .cht"))
        self.lbl_code_search.setText(tr("Фильтр читов:"))
        self.code_search_edit.setPlaceholderText(tr("Поиск по описанию или коду..."))
        self.code_table.setHorizontalHeaderLabels([tr("Вкл"), tr("Описание"), tr("Код")])

        self.btn_en_all.setText(tr("Включить все"))
        self.btn_dis_all.setText(tr("Отключить все"))
        self.btn_add_code.setText(tr("Добавить чит"))
        self.btn_del_code.setText(tr("Удалить чит"))
        self.btn_import_cht.setText(tr("Импорт..."))
        self.btn_import_cht.setToolTip(
            tr("Импортировать читы из файла (.cht, DuckStation, CWCheat) или вставить коды текстом")
        )
        self.btn_save_cht.setText(tr("Сохранить .cht"))
        self.btn_reset_cht.setText(tr("Сбросить"))
        self.btn_del_cht.setText(tr("Удалить .cht"))
        self.btn_cancel_dl.setText(tr("Отмена"))

        self._populate_filter_combo()
        self._rebuild_playlist_combo_labels()
        self._update_target_label()
        self._rebuild_counts_label()
        if not self._has_loaded:
            self.status_lbl.setText(tr("Готово"))

    def apply_ui_mode(self, mode: str) -> None:
        self._ui_mode = (mode or "pro").strip().lower()
        is_pro = self._ui_mode == "pro"
        self.btn_open_dir.setVisible(is_pro)
        self.lbl_filter.setVisible(is_pro)
        self.filter_combo.setVisible(is_pro)
        self.btn_add_code.setVisible(is_pro)
        self.btn_del_code.setVisible(is_pro)
        self.btn_import_cht.setVisible(is_pro)
        self.btn_import_empty.setVisible(is_pro)
        self.btn_create_empty.setVisible(is_pro)
        self.editor_box.setAcceptDrops(is_pro)
        self.code_table.setAcceptDrops(is_pro)
        self.code_table.viewport().setAcceptDrops(is_pro)
        if not is_pro and self.filter_combo.currentIndex() != 0:
            self.filter_combo.blockSignals(True)
            self.filter_combo.setCurrentIndex(0)
            self.filter_combo.blockSignals(False)
            self._rebuild_table()
        if self._rebuild_playlist_combo_items() and self._has_loaded:
            self.refresh_cheats()
        self._update_controls_enabled()

    def _rebuild_playlist_combo_labels(self) -> None:
        idx = self.playlist_combo.findData(_ALL_LOCAL_KEY)
        if idx >= 0:
            self.playlist_combo.setItemText(idx, tr("Все локальные .cht (cheats/)"))

    def _rebuild_playlist_combo_items(self, *, prefer_first_playlist: bool = False) -> bool:
        prev = str(self.playlist_combo.currentData() or "")
        is_pro = self._ui_mode == "pro"
        self.playlist_combo.blockSignals(True)
        self.playlist_combo.clear()
        for pl in self._playlists:
            self.playlist_combo.addItem(f"{pl.name} ({len(pl.games)})", pl.name)
        if is_pro:
            self.playlist_combo.addItem(tr("Все локальные .cht (cheats/)"), _ALL_LOCAL_KEY)
        if prefer_first_playlist and self._playlists:
            self.playlist_combo.setCurrentIndex(0)
        else:
            idx = self.playlist_combo.findData(prev)
            if idx >= 0:
                self.playlist_combo.setCurrentIndex(idx)
            elif self.playlist_combo.count() > 0:
                self.playlist_combo.setCurrentIndex(0)
        self._last_playlist_idx = self.playlist_combo.currentIndex()
        new_data = str(self.playlist_combo.currentData() or "")
        self.playlist_combo.blockSignals(False)
        return new_data != prev

    def set_playlists(self, playlists: list[PlaylistInfo]) -> None:
        had_playlists = bool(self._playlists)
        self._playlists = [p for p in playlists if p.name.casefold() != "applications"]
        self._playlists_by_name = {p.name: p for p in self._playlists}
        self._rebuild_playlist_combo_items(prefer_first_playlist=(not had_playlists))
        self._has_loaded = False
        if self.isVisible():
            self.ensure_loaded()

    def ensure_loaded(self) -> None:
        if not self._has_loaded and self.config.is_valid_retroarch_dir():
            self.refresh_cheats()

    def reset_for_new_dir(self, refresh_if_visible: bool = False) -> None:
        self._scan_gen += 1
        self._dl_gen += 1
        self._has_loaded = False
        self._pending_scan = False
        self._items = []
        self._visible_items = []
        self._detected_system_dir = ""
        self._current_status = None
        self._current_cht = None
        self._dirty = False
        self._last_selected_row = -1
        self.table.setRowCount(0)
        self.code_table.setRowCount(0)
        self.empty_banner.setVisible(False)
        self._update_target_label()
        self._rebuild_counts_label()
        self._update_controls_enabled()
        if refresh_if_visible and self.config.is_valid_retroarch_dir():
            self.refresh_cheats()

    def shutdown_workers(self) -> None:
        self._scan_gen += 1
        self._dl_gen += 1
        if self._dl_worker is not None:
            self._dl_worker.request_cancel()
        stop_worker_safely(self._scan_worker, timeout_ms=2000)
        stop_worker_safely(self._dl_worker, timeout_ms=2500)
        self._scan_worker = None
        self._dl_worker = None
        self.client.close()
        self.ds_client.close()
        self.cw_client.close()

    # ------------------------------------------------------------------
    # Scanning & Left Table
    # ------------------------------------------------------------------

    def _is_all_local_mode(self) -> bool:
        return str(self.playlist_combo.currentData() or "") == _ALL_LOCAL_KEY

    def _current_playlist(self) -> PlaylistInfo | None:
        key = str(self.playlist_combo.currentData() or "")
        if key == _ALL_LOCAL_KEY:
            return None
        return self._playlists_by_name.get(key)

    def _on_playlist_changed(self) -> None:
        if self._guarding_dirty:
            return
        res = self._confirm_discard_or_save_dirty()
        if res == "cancel":
            self._guarding_dirty = True
            try:
                self.playlist_combo.blockSignals(True)
                if 0 <= self._last_playlist_idx < self.playlist_combo.count():
                    self.playlist_combo.setCurrentIndex(self._last_playlist_idx)
                self.playlist_combo.blockSignals(False)
            finally:
                self._guarding_dirty = False
            return
        self._last_playlist_idx = self.playlist_combo.currentIndex()
        self._has_loaded = False
        self.refresh_cheats()

    def refresh_cheats(self) -> None:
        self._update_controls_enabled()
        if not self.config.is_valid_retroarch_dir():
            self._items = []
            self._visible_items = []
            self.table.setRowCount(0)
            self._clear_editor()
            self._rebuild_counts_label()
            return
        all_local = self._is_all_local_mode()
        pl = self._current_playlist()
        if not all_local and pl is None:
            self._items = []
            self._visible_items = []
            self.table.setRowCount(0)
            self._clear_editor()
            self._rebuild_counts_label()
            return
        if self._scan_worker is not None and self._scan_worker.isRunning():
            self._pending_scan = True
            return
        self._has_loaded = True
        self._pending_scan = False
        self._scan_gen += 1
        gen = self._scan_gen
        self.status_lbl.setText(tr("Сканирование читов..."))
        w = _PlaylistCheatsScanWorker(
            gen, Path(self.config.retroarch_dir), pl, all_local=all_local, parent=self
        )
        w.finished_scan.connect(self._on_scan_finished)
        w.error_occurred.connect(self._on_scan_error)
        w.finished.connect(self._on_scan_worker_done)
        self._scan_worker = w
        w.start()

    def _on_scan_worker_done(self) -> None:
        if self._scan_worker is not None:
            self._scan_worker.deleteLater()
            self._scan_worker = None
        if self._pending_scan:
            self.refresh_cheats()

    def _on_scan_error(self, gen: int, message: str) -> None:
        if gen == self._scan_gen:
            self.status_lbl.setText(tr("Ошибка: {error}", error=message))

    def _on_scan_finished(self, gen: int, system_dir: str, items: object) -> None:
        if gen != self._scan_gen or not isinstance(items, list):
            return
        self._detected_system_dir = system_dir
        self._items = list(items)
        self._rebuild_table()
        self._update_controls_enabled()
        with_cht = sum(1 for it in self._items if it.has_cheats)
        self.status_lbl.setText(
            tr(
                "Готово: игр {total}, с читами {found}",
                total=len(self._items),
                found=with_cht,
            )
        )

    def _rebuild_table(self) -> None:
        prev_key = (
            (self._current_status.game.label, self._current_status.game.path)
            if self._current_status is not None
            else None
        )
        q = self.search_edit.text().strip().casefold()
        flt = str(self.filter_combo.currentData() or "all")

        vis: list[GameCheatStatus] = []
        for it in self._items:
            if q and q not in it.game.label.casefold() and q not in it.system_dir.casefold():
                continue
            if flt == "has" and not it.has_cheats:
                continue
            if flt == "enabled" and it.enabled_cheats <= 0:
                continue
            if flt == "missing" and it.has_cheats:
                continue
            vis.append(it)
        self._visible_items = vis

        green = QColor(90, 200, 120)
        accent = QColor(110, 180, 250)
        muted = QColor(150, 155, 165)

        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        selected_row = -1
        try:
            self.table.setRowCount(len(vis))
            for r, it in enumerate(vis):
                name_it = QTableWidgetItem(it.game.label)
                if it.has_cheats and it.cht_path is not None:
                    name_it.setToolTip(str(it.cht_path))
                if it.has_cheats:
                    if it.enabled_cheats > 0:
                        st_txt = tr(
                            "● {total} (вкл: {en})",
                            total=it.total_cheats,
                            en=it.enabled_cheats,
                        )
                        st_col = green
                    else:
                        st_txt = f"● {it.total_cheats}"
                        st_col = accent
                else:
                    st_txt = tr("— Нет")
                    st_col = muted
                st_it = QTableWidgetItem(st_txt)
                st_it.setForeground(st_col)
                self.table.setItem(r, 0, name_it)
                self.table.setItem(r, 1, st_it)
                if prev_key is not None and (it.game.label, it.game.path) == prev_key:
                    selected_row = r
            if selected_row < 0 and vis:
                selected_row = 0
            if selected_row >= 0:
                self.table.selectRow(selected_row)
        finally:
            self.table.setUpdatesEnabled(True)
            self.table.blockSignals(False)

        self._last_selected_row = selected_row
        self._rebuild_counts_label()
        self._load_editor_for_row(selected_row)
        self._update_controls_enabled()

    def _rebuild_counts_label(self) -> None:
        total = len(self._items)
        with_cht = sum(1 for i in self._items if i.has_cheats)
        with_en = sum(1 for i in self._items if i.enabled_cheats > 0)
        self.counts_lbl.setText(
            tr(
                "Всего: {total} | С читами: {found} | Активных: {enabled} | Показано: {shown}",
                total=total,
                found=with_cht,
                enabled=with_en,
                shown=len(self._visible_items),
            )
        )

    # ------------------------------------------------------------------
    # Selection, Editor & Unsaved-Changes Guard
    # ------------------------------------------------------------------

    def _confirm_discard_or_save_dirty(self) -> str:
        """Ask user whether to save/discard unsaved cheat edits. Returns 'proceed', 'saved', or 'cancel'."""
        if not self._dirty or self._current_cht is None:
            return "proceed"
        choice = QMessageBox.question(
            self,
            tr("Несохранённые изменения"),
            tr(
                "В файле читов «{name}» есть несохранённые изменения. Сохранить их перед переходом?",
                name=self._current_cht.name,
            ),
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if choice == QMessageBox.StandardButton.Cancel:
            return "cancel"
        if choice == QMessageBox.StandardButton.Save:
            return "saved" if self._save_current_cht_to_disk() else "cancel"
        self._dirty = False
        return "proceed"

    def _on_table_selection_changed(self) -> None:
        if self._guarding_dirty:
            return
        row = self.table.currentRow()
        if row == self._last_selected_row:
            return
        res = self._confirm_discard_or_save_dirty()
        if res == "cancel":
            self._guarding_dirty = True
            try:
                self.table.blockSignals(True)
                if 0 <= self._last_selected_row < self.table.rowCount():
                    self.table.selectRow(self._last_selected_row)
                self.table.blockSignals(False)
            finally:
                self._guarding_dirty = False
            return
        self._last_selected_row = row
        self._load_editor_for_row(row)
        self._update_controls_enabled()
        if res == "saved":
            self.refresh_cheats()

    def _clear_editor(self) -> None:
        self._current_status = None
        self._current_cht = None
        self._dirty = False
        self.empty_banner.setVisible(False)
        self.code_table.blockSignals(True)
        self.code_table.setRowCount(0)
        self.code_table.blockSignals(False)
        self._update_target_label()

    def _load_editor_for_row(self, row: int) -> None:
        if not (0 <= row < len(self._visible_items)):
            self._clear_editor()
            return
        st = self._visible_items[row]
        self._current_status = st
        self._dirty = False
        self.code_search_edit.blockSignals(True)
        self.code_search_edit.clear()
        self.code_search_edit.blockSignals(False)

        if not st.has_cheats or st.cht_path is None:
            self._current_cht = None
            self.empty_banner.setVisible(True)
            self.code_table.blockSignals(True)
            self.code_table.setRowCount(0)
            self.code_table.blockSignals(False)
            self._update_target_label()
            return

        self.empty_banner.setVisible(False)
        try:
            cht = parse_cht(st.cht_path)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            self._current_cht = None
            self.code_table.setRowCount(0)
            self._update_target_label()
            return

        self._current_cht = cht
        self._populate_code_table(cht)
        self._update_target_label()

    def _populate_code_table(self, cht: CheatFile) -> None:
        self.code_table.blockSignals(True)
        self.code_table.setUpdatesEnabled(False)
        try:
            self.code_table.setRowCount(len(cht.cheats))
            for r_idx, ch in enumerate(cht.cheats):
                en_item = QTableWidgetItem()
                en_item.setFlags(
                    (en_item.flags() | Qt.ItemFlag.ItemIsUserCheckable) & ~Qt.ItemFlag.ItemIsEditable
                )
                en_item.setCheckState(
                    Qt.CheckState.Checked if ch.enable else Qt.CheckState.Unchecked
                )
                desc_item = QTableWidgetItem(ch.desc)
                desc_item.setData(Qt.ItemDataRole.UserRole, dict(ch.extra_fields))
                self.code_table.setItem(r_idx, 0, en_item)
                self.code_table.setItem(r_idx, 1, desc_item)
                self.code_table.setItem(r_idx, 2, QTableWidgetItem(ch.code))
        finally:
            self.code_table.setUpdatesEnabled(True)
            self.code_table.blockSignals(False)

    def _apply_code_filter(self) -> None:
        q = self.code_search_edit.text().strip().casefold()
        for r in range(self.code_table.rowCount()):
            if not q:
                self.code_table.setRowHidden(r, False)
                continue
            d_it = self.code_table.item(r, 1)
            c_it = self.code_table.item(r, 2)
            hay = ((d_it.text() if d_it else "") + " " + (c_it.text() if c_it else "")).casefold()
            self.code_table.setRowHidden(r, q not in hay)

    def _on_code_item_changed(self, _item: QTableWidgetItem) -> None:
        self._dirty = True
        self._update_target_label()

    def _count_editor_enabled(self) -> tuple[int, int]:
        total = self.code_table.rowCount()
        enabled = 0
        for r in range(total):
            it = self.code_table.item(r, 0)
            if it is not None and it.checkState() == Qt.CheckState.Checked:
                enabled += 1
        return total, enabled

    def _update_target_label(self) -> None:
        dirty_tag = (
            f" <span style='color:#e6b45a'>({escape_html(tr('не сохранено'))})</span>"
            if self._dirty
            else ""
        )
        if self._current_status is None:
            self.lbl_target.setText(
                f"<span style='color:#9aa0a6'>{escape_html(tr('Выберите игру слева.'))}</span>"
            )
            return
        if self._current_cht is None:
            self.lbl_target.setText(
                f"<b>{escape_html(self._current_status.game.label)}</b> — "
                f"<span style='color:#9aa0a6'>{escape_html(tr('нет локального .cht файла'))}</span>"
            )
            return
        total, enabled = self._count_editor_enabled()
        self.lbl_target.setText(
            f"<b>{escape_html(self._current_cht.name)}.cht</b> "
            f"<span style='color:#9aa0a6'>[{escape_html(self._current_cht.system_dir)}]</span> — "
            + escape_html(tr("читов: {total}, включено: {en}", total=total, en=enabled))
            + dirty_tag
        )

    def _update_controls_enabled(self) -> None:
        valid = self.config.is_valid_retroarch_dir()
        dl_busy = self._dl_worker is not None and self._dl_worker.isRunning()
        has_pl = valid and self._current_playlist() is not None
        has_cht = self._current_cht is not None
        has_sel = self._current_status is not None

        self.btn_open_dir.setEnabled(valid)
        self.btn_refresh.setEnabled(valid and not dl_busy)
        self.btn_catalog.setEnabled(valid and not dl_busy)
        self.btn_dl_playlist.setEnabled(has_pl and bool(self._items) and not dl_busy)
        self.btn_dl_single.setEnabled(has_sel and valid and not dl_busy)
        self.btn_import_empty.setEnabled(has_sel and valid and not dl_busy)
        self.btn_import_cht.setEnabled(has_sel and valid and not dl_busy)
        self.btn_create_empty.setEnabled(has_sel and valid and not dl_busy)

        for btn in (
            self.btn_en_all,
            self.btn_dis_all,
            self.btn_add_code,
            self.btn_del_code,
            self.btn_save_cht,
            self.btn_reset_cht,
            self.btn_del_cht,
        ):
            btn.setEnabled(has_cht and not dl_busy)
        self.code_search_edit.setEnabled(has_cht)

    # ------------------------------------------------------------------
    # Editor Actions (Toggle / Add / Remove / Save / Reset / Delete)
    # ------------------------------------------------------------------

    def _set_all_enabled(self, enable: bool) -> None:
        if self._current_cht is None:
            return
        state = Qt.CheckState.Checked if enable else Qt.CheckState.Unchecked
        self.code_table.blockSignals(True)
        for r in range(self.code_table.rowCount()):
            if self.code_table.isRowHidden(r):
                continue
            it = self.code_table.item(r, 0)
            if it is not None:
                it.setCheckState(state)
        self.code_table.blockSignals(False)
        self._dirty = True
        self._update_target_label()

    def _add_cheat_row(self) -> None:
        if self._current_cht is None:
            return
        desc, ok = QInputDialog.getText(self, tr("Новый чит"), tr("Описание чита:"))
        if not ok or not desc.strip():
            return
        code, ok2 = QInputDialog.getText(self, tr("Новый чит"), tr("Код:"))
        if not ok2:
            return
        self.code_table.blockSignals(True)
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
        self.code_table.blockSignals(False)
        self._dirty = True
        self._update_target_label()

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
        self._update_target_label()

    def _save_current_cht_to_disk(self) -> bool:
        if self._current_cht is None:
            return False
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
            with _history().capture(tr("Сохранение файла читов"), [self._current_cht.file_path]):
                save_cht(self._current_cht)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка сохранения"), str(exc))
            return False
        self._dirty = False
        self._update_target_label()
        self.status_lbl.setText(
            tr("Файл читов сохранён: {name}", name=self._current_cht.file_path.name)
        )
        return True

    def _on_save_cht(self) -> None:
        if self._save_current_cht_to_disk():
            self.refresh_cheats()

    def _on_reset_cht(self) -> None:
        self._load_editor_for_row(self.table.currentRow())
        self.status_lbl.setText(tr("Несохранённые изменения сброшены."))

    def _on_delete_cht(self) -> None:
        if self._current_cht is None:
            return
        target = self._current_cht.file_path
        if not confirm_destructive(
            self,
            tr("Удалить файл читов"),
            tr("Удалить файл читов?\n{path}", path=target),
        ):
            return
        try:
            with _history().capture(tr("Удаление файла читов"), [target]):
                target.unlink(missing_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self._dirty = False
        self.status_lbl.setText(tr("Удалён файл читов: {name}", name=target.name))
        self.refresh_cheats()

    def _on_create_empty_cht(self) -> None:
        if self._current_status is None or not self.config.is_valid_retroarch_dir():
            return
        st = self._current_status
        sys_dir = st.system_dir or resolve_cheat_system_name(st.game.playlist_name) or "Custom"
        stem = st.game.sanitized_name or st.game.label
        try:
            safe_sys = _validate_safe_name(sys_dir, "system")
            safe_file = _validate_safe_name(f"{stem}.cht", "filename")
        except ValueError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        cheats_root = resolve_cheats_dir(Path(self.config.retroarch_dir))
        dest = cheats_root / safe_sys / safe_file
        if not dest.resolve().is_relative_to(cheats_root.resolve()):
            return
        new_cf = CheatFile(file_path=dest, system_dir=safe_sys, name=dest.stem, cheats=[])
        try:
            with _history().capture(tr("Создание файла читов"), [dest]):
                save_cht(new_cf)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка сохранения"), str(exc))
            return
        st.cht_path = dest
        self._load_editor_for_row(self.table.currentRow())
        self.status_lbl.setText(tr("Создан файл читов: {name}", name=dest.name))
        self.refresh_cheats()

    # ------------------------------------------------------------------
    # Downloads (Single Game, Whole Playlist, Manual Catalog)
    # ------------------------------------------------------------------

    def _start_batch_download(self, playlist_name: str, games: list[GameEntry]) -> None:
        if not self.config.is_valid_retroarch_dir() or not games:
            return
        if self._dl_worker is not None and self._dl_worker.isRunning():
            return
        self._dl_gen += 1
        gen = self._dl_gen
        self.progress_bar.setRange(0, len(games))
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(True)
        self.btn_cancel_dl.setVisible(True)
        self.status_lbl.setText(tr("Поиск и скачивание читов ({count})...", count=len(games)))
        w = _BatchCheatDownloadWorker(
            gen,
            self.client,
            Path(self.config.retroarch_dir),
            playlist_name,
            games,
            parent=self,
        )
        w.progress_updated.connect(self._on_dl_progress)
        w.finished_batch.connect(self._on_dl_batch_finished)
        w.finished.connect(self._on_dl_worker_done)
        self._dl_worker = w
        self._update_controls_enabled()
        w.start()

    def _on_download_playlist_cheats(self) -> None:
        pl = self._current_playlist()
        if pl is None:
            return
        missing_games = [it.game for it in self._items if not it.has_cheats]
        if not missing_games:
            self.status_lbl.setText(tr("Для всех игр плейлиста уже есть локальные читы."))
            return
        self._start_batch_download(pl.name, missing_games)

    def _on_download_single_game_cheat(self) -> None:
        if self._current_status is None:
            return
        pl = self._current_playlist()
        pl_name = pl.name if pl is not None else self._current_status.system_dir
        self._start_batch_download(pl_name, [self._current_status.game])

    def _on_cancel_download(self) -> None:
        if self._dl_worker is not None and self._dl_worker.isRunning():
            self._dl_worker.request_cancel()
            self.status_lbl.setText(tr("Отмена загрузки читов..."))

    def _on_dl_progress(self, done: int, total: int, label: str) -> None:
        self.progress_bar.setRange(0, max(1, total))
        self.progress_bar.setValue(done)
        if label:
            self.status_lbl.setText(
                tr("Скачивание читов ({done}/{total}): {game}", done=done + 1, total=total, game=label)
            )

    def _on_dl_worker_done(self) -> None:
        if self._dl_worker is not None:
            self._dl_worker.deleteLater()
            self._dl_worker = None
        self.progress_bar.setVisible(False)
        self.btn_cancel_dl.setVisible(False)
        self._update_controls_enabled()

    def _on_dl_batch_finished(
        self, gen: int, downloaded: int, not_found: int, skipped: int, err: str
    ) -> None:
        if gen != self._dl_gen:
            return
        if err:
            QMessageBox.warning(self, tr("Загрузка читов"), err)
            self.status_lbl.setText(tr("Ошибка: {error}", error=err))
        else:
            self.status_lbl.setText(
                tr(
                    "Читы: скачано {dl}, не найдено {nf}, уже были {skip}",
                    dl=downloaded,
                    nf=not_found,
                    skip=skipped,
                )
            )
        if downloaded > 0:
            self.refresh_cheats()

    def eventFilter(self, watched, event) -> bool:
        ev_type = event.type()
        if ev_type not in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            return super().eventFilter(watched, event)
        if self._ui_mode != "pro":
            return super().eventFilter(watched, event)
        code_tbl = getattr(self, "code_table", None)
        targets = (self.editor_box, code_tbl, code_tbl.viewport() if code_tbl is not None else None)
        if watched in targets:
            if ev_type in (QEvent.Type.DragEnter, QEvent.Type.DragMove):
                if event.mimeData().hasUrls():
                    for u in event.mimeData().urls():
                        if u.isLocalFile() and Path(u.toLocalFile()).suffix.lower() in {
                            ".cht",
                            ".db",
                            ".ini",
                            ".txt",
                        }:
                            event.acceptProposedAction()
                            return True
            elif ev_type == QEvent.Type.Drop:
                if event.mimeData().hasUrls():
                    for u in event.mimeData().urls():
                        if u.isLocalFile():
                            p = Path(u.toLocalFile())
                            if p.is_file() and p.suffix.lower() in {".cht", ".db", ".ini", ".txt"}:
                                event.acceptProposedAction()
                                self._on_import_cht(p)
                                return True
        return super().eventFilter(watched, event)

    def _on_import_cht(self, initial_file: Path | None = None) -> None:
        if self._current_status is None or not self.config.is_valid_retroarch_dir():
            return
        st = self._current_status
        has_existing = self._current_cht is not None
        dlg = CheatImportDialog(
            game_label=st.game.label,
            has_existing=has_existing,
            initial_file=initial_file,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.imported_codes:
            return

        if self._current_cht is not None:
            target_cf = self._current_cht
            existing_codes = list(target_cf.cheats)
        else:
            sys_dir = st.system_dir or resolve_cheat_system_name(st.game.playlist_name) or "Custom"
            stem = st.game.sanitized_name or st.game.label
            try:
                safe_sys = _validate_safe_name(sys_dir, "system")
                safe_file = _validate_safe_name(f"{stem}.cht", "filename")
            except ValueError as exc:
                QMessageBox.warning(self, tr("Ошибка"), str(exc))
                return
            cheats_root = resolve_cheats_dir(Path(self.config.retroarch_dir))
            dest = cheats_root / safe_sys / safe_file
            if not dest.resolve().is_relative_to(cheats_root.resolve()):
                return
            target_cf = CheatFile(file_path=dest, system_dir=safe_sys, name=dest.stem, cheats=[])
            existing_codes = []

        merged, added = merge_cheat_codes(
            existing_codes, dlg.imported_codes, replace=dlg.replace_mode
        )
        target_cf.cheats = merged
        try:
            with _history().capture(tr("Импорт читов"), [target_cf.file_path]):
                save_cht(target_cf)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка сохранения"), str(exc))
            return

        st.cht_path = target_cf.file_path
        self._dirty = False
        self._load_editor_for_row(self.table.currentRow())
        self.status_lbl.setText(
            tr(
                "Импортировано читов: {added} → {name}",
                added=added,
                name=target_cf.file_path.name,
            )
        )
        self.refresh_cheats()

    def _open_catalog_dialog(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        cheats_dir = resolve_cheats_dir(Path(self.config.retroarch_dir))
        pl = self._current_playlist()
        pref_sys = self._detected_system_dir or (pl.name if pl is not None else "")
        init_q = ""
        target_local = ""
        if self._current_status is not None:
            if not self._current_status.has_cheats:
                init_q = self._current_status.game.label.split(" (")[0].strip()
            stem = self._current_status.game.sanitized_name or self._current_status.game.label
            if stem:
                target_local = f"{stem}.cht"
        dlg = CheatCatalogDialog(
            cheats_dir,
            self.client,
            preferred_system=pref_sys,
            initial_query=init_q,
            ds_client=self.ds_client,
            cw_client=self.cw_client,
            ui_mode=self._ui_mode,
            target_local_filename=target_local,
            parent=self,
        )
        dlg.exec()
        if dlg.downloaded_any:
            self.refresh_cheats()

    def _open_cheats_dir(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        c_dir = resolve_cheats_dir(Path(self.config.retroarch_dir))
        c_dir.mkdir(parents=True, exist_ok=True)
        open_local_path(c_dir)
