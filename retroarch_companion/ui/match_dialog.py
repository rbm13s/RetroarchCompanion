"""Manual game matching dialog with platform switcher, ScreenScraper, and SteamGridDB tabs."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlencode

from PyQt6.QtCore import Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QCompleter,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..i18n import tr
from ..libretro_client import PNG_MAGIC, LibretroClient, RepoIndex, write_bytes_atomic
from ..matcher import PARENS_BRACKETS_RE, GameMatcher, extract_region
from ..models import THUMB_TYPES, GameEntry, MatchCandidate, ThumbStatus, get_thumb_label
from ..screenscraper_client import (
    SCREENSCRAPER_SYSTEMS,
    ScreenScraperClient,
    ScreenScraperGame,
    convert_to_png_bytes,
    guess_screenscraper_system_id,
)
from ..steamgriddb_client import SteamGridDBClient, SteamGridDBGame
from ..workers import IndexWorker, OrgReposWorker
from .icons import fa_icon
from .qt_utils import (
    configure_resizable_table,
    escape_html,
    reorder_list_inplace,
    stop_worker_safely,
)
from .searchable_combo import SearchableComboBox

CURATED_FALLBACK_REPOS: tuple[str, ...] = (
    "MAME",
    "FBNeo_-_Arcade_Games",
    "Atomiswave",
    "Sega_-_Naomi",
    "Sega_-_Dreamcast",
    "Sony_-_PlayStation",
)


def build_online_thumbnail_search_url(
    game_label: str,
    platform_name: str = "",
    custom_query: str = "",
) -> str:
    """Build a Google Images search URL for finding game artwork online."""
    base_query = custom_query.strip()
    if not base_query:
        base_query = " ".join(PARENS_BRACKETS_RE.sub(" ", game_label).split()) or game_label.strip()

    clean_platform = " ".join(
        platform_name.replace("_-_", " ").replace("_", " ").replace(" - ", " ").split()
    )
    if clean_platform and clean_platform.casefold() not in base_query.casefold():
        query = f"{base_query} {clean_platform}".strip()
    else:
        query = base_query

    return "https://www.google.com/search?" + urlencode({"tbm": "isch", "q": query})


class _PreviewWorker(QThread):
    """Background worker to fetch remote Snap, Title, and Boxart preview bytes."""

    loaded = pyqtSignal(str, str, object, object, object)  # repo, remote_name, snap, title, boxart

    def __init__(
        self,
        client: LibretroClient,
        index: RepoIndex,
        candidate: MatchCandidate,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.client = client
        self.index = index
        self.candidate = candidate

    def _fetch_type(self, thumb_type: str, available: bool) -> bytes | None:
        if not available:
            return None
        try:
            return self.client.download_preview_bytes(
                self.index.repo_name,
                thumb_type,
                self.candidate.remote_name,
                branch=self.index.branch,
            )
        except Exception:
            return None

    def run(self) -> None:
        snap_bytes = self._fetch_type("Named_Snaps", self.candidate.has_snap)
        title_bytes = self._fetch_type("Named_Titles", self.candidate.has_title)
        boxart_bytes = self._fetch_type("Named_Boxarts", self.candidate.has_boxart)
        self.loaded.emit(
            self.index.repo_name,
            self.candidate.remote_name,
            snap_bytes,
            title_bytes,
            boxart_bytes,
        )


class _DirectDownloadWorker(QThread):
    """Background worker to download/save a single thumbnail type without saving a match."""

    finished_download = pyqtSignal(str, str, bool, str)  # thumb_type, remote_name, ok, error_msg

    def __init__(
        self,
        client: LibretroClient,
        repo_name: str,
        thumb_type: str,
        remote_name: str,
        dest_path: Path,
        branch: str,
        cached_bytes: bytes | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.client = client
        self.repo_name = repo_name
        self.thumb_type = thumb_type
        self.remote_name = remote_name
        self.dest_path = dest_path
        self.branch = branch
        self.cached_bytes = cached_bytes

    def run(self) -> None:
        try:
            if self.cached_bytes and self.cached_bytes.startswith(PNG_MAGIC):
                write_bytes_atomic(self.dest_path, self.cached_bytes)
                self.finished_download.emit(self.thumb_type, self.remote_name, True, "")
                return
            ok = self.client.download_thumbnail(
                self.repo_name,
                self.thumb_type,
                self.remote_name,
                self.dest_path,
                branch=self.branch,
            )
            err = "" if ok else tr("Файл не найден на сервере (404)")
            self.finished_download.emit(self.thumb_type, self.remote_name, ok, err)
        except Exception as exc:
            self.finished_download.emit(self.thumb_type, self.remote_name, False, str(exc))


class _SSSearchWorker(QThread):
    """Background worker to search games on ScreenScraper API v2."""

    finished_results = pyqtSignal(int, object)  # generation, list[ScreenScraperGame]
    error_occurred = pyqtSignal(int, str)  # generation, error_message

    def __init__(
        self,
        generation: int,
        ss_client: ScreenScraperClient,
        query: str,
        system_id: str,
        preferred_region: str | None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.ss_client = ss_client
        self.query = query
        self.system_id = system_id
        self.preferred_region = preferred_region

    def run(self) -> None:
        try:
            games = self.ss_client.search_games(
                self.query,
                system_id=self.system_id,
                preferred_region=self.preferred_region,
            )
            self.finished_results.emit(self.generation, games)
        except Exception as exc:
            self.error_occurred.emit(self.generation, str(exc))


class _SSPreviewWorker(QThread):
    """Background worker to fetch ScreenScraper preview image bytes."""

    loaded = pyqtSignal(str, object, object, object)  # game_id, snap_bytes, title_bytes, boxart_bytes

    def __init__(
        self,
        ss_client: ScreenScraperClient,
        ss_game: ScreenScraperGame,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.ss_client = ss_client
        self.ss_game = ss_game

    def _fetch(self, url: str | None) -> bytes | None:
        if not url:
            return None
        try:
            return self.ss_client.download_image_bytes(url)
        except Exception:
            return None

    def run(self) -> None:
        snap_bytes = self._fetch(self.ss_game.snap_url)
        title_bytes = self._fetch(self.ss_game.title_url)
        boxart_bytes = self._fetch(self.ss_game.boxart_url)
        self.loaded.emit(self.ss_game.game_id, snap_bytes, title_bytes, boxart_bytes)


class _SSDownloadWorker(QThread):
    """Background worker to convert and save ScreenScraper images as PNGs."""

    item_finished = pyqtSignal(str, str, bool, str)  # thumb_type, title, ok, error_msg

    def __init__(
        self,
        ss_client: ScreenScraperClient,
        title: str,
        jobs: list[tuple[str, str, Path, bytes | None]],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.ss_client = ss_client
        self.title = title
        self.jobs = jobs

    def run(self) -> None:
        for thumb_type, url, dest_path, cached_raw in self.jobs:
            try:
                if cached_raw:
                    png_bytes = convert_to_png_bytes(cached_raw)
                    write_bytes_atomic(dest_path, png_bytes)
                else:
                    self.ss_client.download_thumbnail_as_png(url, dest_path)
                self.item_finished.emit(thumb_type, self.title, True, "")
            except Exception as exc:
                self.item_finished.emit(thumb_type, self.title, False, str(exc))


class _SGDBSearchWorker(QThread):
    finished_results = pyqtSignal(int, object)
    error_occurred = pyqtSignal(int, str)

    def __init__(
        self, generation: int, sgdb_client: SteamGridDBClient, query: str, parent=None
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.sgdb_client = sgdb_client
        self.query = query

    def run(self) -> None:
        try:
            games = self.sgdb_client.search_games(self.query, limit=20)
            self.finished_results.emit(self.generation, games)
        except Exception as exc:
            self.error_occurred.emit(self.generation, str(exc))


class _SGDBPreviewWorker(QThread):
    # game_id, box_url, title_url, snap_url, snap_b, title_b, boxart_b
    loaded = pyqtSignal(int, object, object, object, object, object, object)

    def __init__(
        self,
        sgdb_client: SteamGridDBClient,
        game_id: int,
        boxart_url: str | None,
        title_url: str | None,
        snap_url: str | None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.sgdb_client = sgdb_client
        self.game_id = game_id
        self.boxart_url = boxart_url
        self.title_url = title_url
        self.snap_url = snap_url

    def _fetch(self, url: str | None) -> bytes | None:
        if not url:
            return None
        try:
            resp = self.sgdb_client._get_session().get(
                url,
                timeout=self.sgdb_client.timeout,
                headers={"Authorization": None},
            )
            resp.raise_for_status()
            return resp.content or None
        except Exception:
            return None

    def run(self) -> None:
        box_u, tit_u, snp_u = self.boxart_url, self.title_url, self.snap_url
        if box_u is None and tit_u is None and snp_u is None:
            try:
                box_u, tit_u, snp_u = self.sgdb_client.fetch_media_urls(self.game_id)
            except Exception:
                pass
        snap_b = self._fetch(snp_u)
        title_b = self._fetch(tit_u)
        box_b = self._fetch(box_u)
        self.loaded.emit(self.game_id, box_u, tit_u, snp_u, snap_b, title_b, box_b)


class _SGDBDownloadWorker(QThread):
    item_finished = pyqtSignal(str, str, bool, str)

    def __init__(
        self,
        sgdb_client: SteamGridDBClient,
        title: str,
        jobs: list[tuple[str, str, Path, bytes | None]],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.sgdb_client = sgdb_client
        self.title = title
        self.jobs = jobs

    def run(self) -> None:
        for thumb_type, url, dest_path, cached_raw in self.jobs:
            try:
                png_bytes = (
                    convert_to_png_bytes(cached_raw)
                    if cached_raw
                    else self.sgdb_client.download_media_png(url)
                )
                write_bytes_atomic(dest_path, png_bytes)
                self.item_finished.emit(thumb_type, self.title, True, "")
            except Exception as exc:
                self.item_finished.emit(thumb_type, self.title, False, str(exc))


class MatchDialog(QDialog):
    """Interactive dialog for choosing a remote match across platforms, ScreenScraper, or SteamGridDB."""

    thumbnail_downloaded = pyqtSignal(str, str)  # thumb_type, remote_name
    matcher_loaded = pyqtSignal(str, object)  # repo_name, GameMatcher

    def __init__(
        self,
        game: GameEntry,
        index: RepoIndex | None,
        matcher: GameMatcher | None,
        client: LibretroClient,
        initial_remote: str | None = None,
        status: ThumbStatus | None = None,
        matchers_cache: dict[str, GameMatcher] | None = None,
        ss_client: ScreenScraperClient | None = None,
        initial_repo: str | None = None,
        sgdb_client: SteamGridDBClient | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.game = game
        self.index = index
        self.matcher = matcher
        self.client = client
        self.status = status
        self._matchers_cache = matchers_cache if matchers_cache is not None else {}
        if index is not None and matcher is not None:
            self._matchers_cache.setdefault(index.repo_name, matcher)
        self.ss_client = ss_client
        self.sgdb_client = sgdb_client

        self.selected_remote: str | None = None
        self.selected_repo: str | None = index.repo_name if index else initial_repo
        self.download_now: bool = False
        self.save_match: bool = True

        self._stopping = False
        self._candidates: list[MatchCandidate] = []
        self._preview_worker: _PreviewWorker | None = None
        self._direct_dl_worker: _DirectDownloadWorker | None = None
        self._index_worker: IndexWorker | None = None
        self._org_repos_worker: OrgReposWorker | None = None
        self._pending_repo_name: str | None = None
        self._current_preview_target: tuple[str, str] | None = None
        self._preview_bytes: dict[str, bytes] = {}

        # ScreenScraper state
        self._ss_games: list[ScreenScraperGame] = []
        self._ss_search_gen: int = 0
        self._ss_search_worker: _SSSearchWorker | None = None
        self._ss_preview_worker: _SSPreviewWorker | None = None
        self._ss_dl_worker: _SSDownloadWorker | None = None
        self._ss_preview_target_id: str | None = None
        self._ss_preview_bytes: dict[str, bytes] = {}

        # SteamGridDB state
        self._sgdb_games: list[SteamGridDBGame] = []
        self._sgdb_search_gen: int = 0
        self._sgdb_search_worker: _SGDBSearchWorker | None = None
        self._sgdb_preview_worker: _SGDBPreviewWorker | None = None
        self._sgdb_dl_worker: _SGDBDownloadWorker | None = None
        self._sgdb_preview_target_id: int | None = None
        self._sgdb_preview_bytes: dict[str, bytes] = {}

        self.setWindowTitle(tr("Подбор сопоставления — {label}", label=game.label))
        self.setWindowIcon(fa_icon("images", "primary"))
        target_h = 920
        screen = (parent.screen() if parent is not None else None) or QApplication.primaryScreen()
        if screen is not None:
            avail_h = screen.availableGeometry().height()
            if avail_h > 0:
                target_h = min(target_h, max(680, avail_h - 40))
        self.resize(1100, target_h)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(120)
        self._search_timer.timeout.connect(
            lambda: self._apply_search_text(self.search_edit.text())
        )

        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(250)
        self._preview_timer.timeout.connect(self._fetch_current_preview)

        self._ss_preview_timer = QTimer(self)
        self._ss_preview_timer.setSingleShot(True)
        self._ss_preview_timer.setInterval(250)
        self._ss_preview_timer.timeout.connect(self._fetch_ss_preview)

        self._sgdb_preview_timer = QTimer(self)
        self._sgdb_preview_timer.setSingleShot(True)
        self._sgdb_preview_timer.setInterval(250)
        self._sgdb_preview_timer.timeout.connect(self._fetch_sgdb_preview)

        self._build_ui()
        self._populate_repo_combo(select_repo=self.selected_repo)

        if self.matcher is not None and self.index is not None:
            self._populate_initial(initial_remote)
        elif self.selected_repo and self.selected_repo in self._matchers_cache:
            self._apply_loaded_matcher(self._matchers_cache[self.selected_repo], initial_remote)
        else:
            self._update_repo_info_label()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        info_lbl = QLabel(
            f"<b>{escape_html(tr('Игра:'))}</b> {escape_html(self.game.label)}<br>"
            f"<b>{escape_html(tr('Путь к ROM:'))}</b> <code>{escape_html(self.game.path)}</code>"
        )
        info_lbl.setWordWrap(True)
        root.addWidget(info_lbl)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_libretro_tab()
        self._build_screenscraper_tab()
        self._build_steamgriddb_tab()
        ss_ok = self.ss_client is not None and self.ss_client.is_configured()
        sgdb_ok = self.sgdb_client is not None and self.sgdb_client.is_configured()
        self.tabs.tabBar().setVisible(ss_ok or sgdb_ok)

    def _build_libretro_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        # Platform switcher row
        platform_row = QHBoxLayout()
        platform_row.addWidget(QLabel(tr("Платформа:")))
        self.repo_combo = SearchableComboBox()
        self.repo_combo.setEditable(True)
        self.repo_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        completer = QCompleter(self.repo_combo.model(), self.repo_combo)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.repo_combo.setCompleter(completer)
        self.repo_combo.activated.connect(self._on_repo_combo_activated)
        if self.repo_combo.lineEdit() is not None:
            self.repo_combo.lineEdit().returnPressed.connect(self._on_repo_load_clicked)
        platform_row.addWidget(self.repo_combo, 1)

        self.btn_load_repo = QPushButton(tr("Загрузить платформу"))
        self.btn_load_repo.setIcon(fa_icon("cloud-arrow-down", "primary"))
        self.btn_load_repo.clicked.connect(self._on_repo_load_clicked)
        platform_row.addWidget(self.btn_load_repo)

        self.btn_refresh_repos = QPushButton(tr("Обновить список платформ"))
        self.btn_refresh_repos.setIcon(fa_icon("arrows-rotate", "primary"))
        self.btn_refresh_repos.clicked.connect(lambda: self._refresh_org_repos(force_refresh=True))
        platform_row.addWidget(self.btn_refresh_repos)
        layout.addLayout(platform_row)

        self.repo_info_lbl = QLabel("")
        self.repo_info_lbl.setStyleSheet("color: #aaa;")
        self.repo_info_lbl.setWordWrap(True)
        layout.addWidget(self.repo_info_lbl)

        search_row = QHBoxLayout()
        search_row.addWidget(QLabel(tr("Поиск в репозитории:")))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            tr("Введите название игры, часть слова или регион...")
        )
        self.search_edit.textChanged.connect(self._on_search_changed)
        search_row.addWidget(self.search_edit)

        self.reset_search_btn = QPushButton(tr("Автоподбор"))
        self.reset_search_btn.setIcon(fa_icon("wand-magic-sparkles", "accent"))
        self.reset_search_btn.clicked.connect(lambda: self._populate_initial(None))
        search_row.addWidget(self.reset_search_btn)
        layout.addLayout(search_row)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left: candidate table
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            [tr("Название в libretro-thumbnails"), tr("Сходство"), "Snaps", "Titles", "Boxarts"]
        )
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.table,
            [330, 80, 56, 56, 56],
            on_sort=lambda perm: reorder_list_inplace(self._candidates, perm),
        )
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.doubleClicked.connect(self._on_choose_and_download)
        splitter.addWidget(self.table)

        # Right: scrollable preview + direct per-type download panel
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        preview_widget = QWidget()
        pv_layout = QVBoxLayout(preview_widget)

        self.preview_title_lbl = QLabel(tr("Выберите вариант слева для предпросмотра"))
        self.preview_title_lbl.setWordWrap(True)
        pv_layout.addWidget(self.preview_title_lbl)

        self.direct_dl_status = QLabel("")
        self.direct_dl_status.setWordWrap(True)
        self.direct_dl_status.setStyleSheet("color: #7bd88f; font-size: 12px;")
        pv_layout.addWidget(self.direct_dl_status)

        self.snap_preview, self.btn_dl_snap = self._make_preview_block(
            f"{get_thumb_label('Named_Snaps')}:",
            tr("Скачать скриншот"),
            lambda: self._download_single_type("Named_Snaps"),
            pv_layout,
        )
        self.title_preview, self.btn_dl_title = self._make_preview_block(
            f"{get_thumb_label('Named_Titles')}:",
            tr("Скачать титульник"),
            lambda: self._download_single_type("Named_Titles"),
            pv_layout,
        )
        self.boxart_preview, self.btn_dl_boxart = self._make_preview_block(
            f"{get_thumb_label('Named_Boxarts')}:",
            tr("Скачать обложку"),
            lambda: self._download_single_type("Named_Boxarts"),
            pv_layout,
        )
        pv_layout.addStretch()

        scroll_area.setWidget(preview_widget)
        splitter.addWidget(scroll_area)
        splitter.setSizes([630, 420])
        layout.addWidget(splitter, 1)

        btn_row = QHBoxLayout()
        self.btn_search_online = self._make_search_online_button()
        btn_row.addWidget(self.btn_search_online)
        btn_row.addStretch()

        self.btn_dl_no_match = QPushButton(tr("Скачать без сопоставления"))
        self.btn_dl_no_match.setIcon(fa_icon("download", "primary"))
        self.btn_dl_no_match.setToolTip(
            tr(
                "Скачать выбранные в главном окне типы эскизов из этого пункта без сохранения ручной привязки"
            )
        )
        self.btn_dl_no_match.clicked.connect(self._on_download_without_match)
        self.btn_dl_no_match.setEnabled(False)
        btn_row.addWidget(self.btn_dl_no_match)

        self.btn_save_only = QPushButton(tr("Только запомнить выбор"))
        self.btn_save_only.setIcon(fa_icon("check", "accent"))
        self.btn_save_only.clicked.connect(self._on_choose_only)
        self.btn_save_only.setEnabled(False)
        btn_row.addWidget(self.btn_save_only)

        self.btn_save_dl = QPushButton(tr("Выбрать и скачать"))
        self.btn_save_dl.setIcon(fa_icon("cloud-arrow-down", "success"))
        self.btn_save_dl.setDefault(True)
        self.btn_save_dl.clicked.connect(self._on_choose_and_download)
        self.btn_save_dl.setEnabled(False)
        btn_row.addWidget(self.btn_save_dl)

        btn_cancel = QPushButton(tr("Закрыть"))
        btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(btn_cancel)
        layout.addLayout(btn_row)

        self.tabs.addTab(tab, fa_icon("images", "primary"), "libretro-thumbnails (GitHub)")

    def _build_screenscraper_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        configured = self.ss_client is not None and self.ss_client.is_configured()
        self.ss_notice_lbl = QLabel(
            tr(
                "Для поиска на ScreenScraper укажите Dev ID, Dev Password и аккаунт screenscraper.fr "
                "в разделе «Настройки»."
            )
        )
        self.ss_notice_lbl.setWordWrap(True)
        self.ss_notice_lbl.setStyleSheet(
            "color: #e0b46b; background: #2d2619; border: 1px solid #665029; padding: 6px; border-radius: 4px;"
        )
        self.ss_notice_lbl.setVisible(not configured)
        layout.addWidget(self.ss_notice_lbl)

        search_row = QHBoxLayout()
        search_row.addWidget(QLabel(tr("Запрос:")))
        self.ss_search_edit = QLineEdit(self._cleaned_query_for_game())
        self.ss_search_edit.setPlaceholderText(
            tr("Название игры для поиска на ScreenScraper...")
        )
        self.ss_search_edit.returnPressed.connect(self._on_ss_search)
        search_row.addWidget(self.ss_search_edit, 1)

        search_row.addWidget(QLabel(tr("Платформа:")))
        self.ss_system_combo = SearchableComboBox()
        for sys_id, sys_label in SCREENSCRAPER_SYSTEMS:
            lbl = tr(sys_label) if sys_id == "" else sys_label
            self.ss_system_combo.addItem(lbl, sys_id)
        guessed_sys = guess_screenscraper_system_id(self.game.playlist_name)
        idx = self.ss_system_combo.findData(guessed_sys)
        if idx >= 0:
            self.ss_system_combo.setCurrentIndex(idx)
        search_row.addWidget(self.ss_system_combo)

        self.btn_ss_search = QPushButton(tr("Найти"))
        self.btn_ss_search.setIcon(fa_icon("magnifying-glass", "primary"))
        self.btn_ss_search.setEnabled(configured)
        self.btn_ss_search.clicked.connect(self._on_ss_search)
        search_row.addWidget(self.btn_ss_search)
        layout.addLayout(search_row)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.ss_table = QTableWidget(0, 5)
        self.ss_table.setHorizontalHeaderLabels(
            [tr("Название"), tr("Платформа"), "Snaps", "Titles", "Boxarts"]
        )
        self.ss_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.ss_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.ss_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.ss_table,
            [280, 130, 56, 56, 56],
            on_sort=lambda perm: reorder_list_inplace(self._ss_games, perm),
        )
        self.ss_table.itemSelectionChanged.connect(self._on_ss_selection_changed)
        splitter.addWidget(self.ss_table)

        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        preview_widget = QWidget()
        pv_layout = QVBoxLayout(preview_widget)

        self.ss_preview_title_lbl = QLabel(
            tr("Нажмите «Найти», чтобы искать на ScreenScraper")
        )
        self.ss_preview_title_lbl.setWordWrap(True)
        pv_layout.addWidget(self.ss_preview_title_lbl)

        self.ss_status_lbl = QLabel("")
        self.ss_status_lbl.setWordWrap(True)
        self.ss_status_lbl.setStyleSheet("color: #7bd88f; font-size: 12px;")
        pv_layout.addWidget(self.ss_status_lbl)

        self.ss_snap_preview, self.btn_ss_dl_snap = self._make_preview_block(
            f"{get_thumb_label('Named_Snaps')}:",
            tr("Скачать скриншот"),
            lambda: self._download_ss_types(["Named_Snaps"]),
            pv_layout,
        )
        self.ss_title_preview, self.btn_ss_dl_title = self._make_preview_block(
            f"{get_thumb_label('Named_Titles')}:",
            tr("Скачать титульник"),
            lambda: self._download_ss_types(["Named_Titles"]),
            pv_layout,
        )
        self.ss_boxart_preview, self.btn_ss_dl_boxart = self._make_preview_block(
            f"{get_thumb_label('Named_Boxarts')}:",
            tr("Скачать обложку"),
            lambda: self._download_ss_types(["Named_Boxarts"]),
            pv_layout,
        )
        pv_layout.addStretch()

        scroll_area.setWidget(preview_widget)
        splitter.addWidget(scroll_area)
        splitter.setSizes([630, 420])
        layout.addWidget(splitter, 1)

        btn_row = QHBoxLayout()
        self.btn_ss_search_online = self._make_search_online_button()
        btn_row.addWidget(self.btn_ss_search_online)
        btn_row.addStretch()
        self.btn_ss_dl_all = QPushButton(tr("Скачать все доступные"))
        self.btn_ss_dl_all.setIcon(fa_icon("download", "success"))
        self.btn_ss_dl_all.setEnabled(False)
        self.btn_ss_dl_all.clicked.connect(
            lambda: self._download_ss_types(list(THUMB_TYPES))
        )
        btn_row.addWidget(self.btn_ss_dl_all)

        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(self.reject)
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

        ss_tab_idx = self.tabs.addTab(tab, fa_icon("globe", "accent"), "ScreenScraper")
        self.tabs.setTabVisible(ss_tab_idx, False)
        self.tabs.setTabVisible(ss_tab_idx, configured)

    def _cleaned_query_for_game(self) -> str:
        cleaned_query = " ".join(PARENS_BRACKETS_RE.sub(" ", self.game.label).split())
        return cleaned_query or self.game.label

    def _build_steamgriddb_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        configured = self.sgdb_client is not None and self.sgdb_client.is_configured()

        top = QHBoxLayout()
        top.addWidget(QLabel(tr("Запрос (название):")))
        self.sgdb_search_edit = QLineEdit(self._cleaned_query_for_game())
        self.sgdb_search_edit.returnPressed.connect(self._on_sgdb_search)
        top.addWidget(self.sgdb_search_edit, 1)

        self.btn_sgdb_search = QPushButton(tr("Найти"))
        self.btn_sgdb_search.setIcon(fa_icon("magnifying-glass", "primary"))
        self.btn_sgdb_search.setEnabled(configured)
        self.btn_sgdb_search.clicked.connect(self._on_sgdb_search)
        top.addWidget(self.btn_sgdb_search)
        layout.addLayout(top)

        self.sgdb_status_lbl = QLabel(
            tr("Нажмите «Найти» для поиска на SteamGridDB.")
            if configured
            else tr("Укажите API Key SteamGridDB в «Настройки».")
        )
        self.sgdb_status_lbl.setWordWrap(True)
        self.sgdb_status_lbl.setStyleSheet("color: #aaa; font-size: 12px;")
        layout.addWidget(self.sgdb_status_lbl)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.sgdb_table = QTableWidget(0, 2)
        self.sgdb_table.setHorizontalHeaderLabels(
            [tr("Название (SteamGridDB)"), tr("Типы")]
        )
        self.sgdb_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.sgdb_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.sgdb_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.sgdb_table,
            [360, 120],
            on_sort=lambda perm: reorder_list_inplace(self._sgdb_games, perm),
        )
        self.sgdb_table.itemSelectionChanged.connect(self._on_sgdb_selection_changed)
        splitter.addWidget(self.sgdb_table)

        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        preview_widget = QWidget()
        pv_layout = QVBoxLayout(preview_widget)

        self.sgdb_preview_title_lbl = QLabel(
            tr("Выберите игру слева для предпросмотра")
        )
        self.sgdb_preview_title_lbl.setWordWrap(True)
        pv_layout.addWidget(self.sgdb_preview_title_lbl)

        self.sgdb_snap_preview, self.btn_sgdb_dl_snap = self._make_preview_block(
            tr("Snaps (Hero / Баннер):"),
            tr("Скачать как Snap"),
            lambda: self._download_sgdb_types(["Named_Snaps"]),
            pv_layout,
        )
        self.sgdb_title_preview, self.btn_sgdb_dl_title = self._make_preview_block(
            tr("Titles (Логотип):"),
            tr("Скачать как Title"),
            lambda: self._download_sgdb_types(["Named_Titles"]),
            pv_layout,
        )
        self.sgdb_boxart_preview, self.btn_sgdb_dl_boxart = self._make_preview_block(
            tr("Boxarts (Обложка / Grid):"),
            tr("Скачать как Boxart"),
            lambda: self._download_sgdb_types(["Named_Boxarts"]),
            pv_layout,
        )
        pv_layout.addStretch()

        scroll_area.setWidget(preview_widget)
        splitter.addWidget(scroll_area)
        splitter.setSizes([630, 420])
        layout.addWidget(splitter, 1)

        btn_row = QHBoxLayout()
        self.btn_sgdb_search_online = self._make_search_online_button()
        btn_row.addWidget(self.btn_sgdb_search_online)
        btn_row.addStretch()
        self.btn_sgdb_dl_all = QPushButton(tr("Скачать все доступные"))
        self.btn_sgdb_dl_all.setIcon(fa_icon("download", "success"))
        self.btn_sgdb_dl_all.setEnabled(False)
        self.btn_sgdb_dl_all.clicked.connect(
            lambda: self._download_sgdb_types(list(THUMB_TYPES))
        )
        btn_row.addWidget(self.btn_sgdb_dl_all)

        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(self.reject)
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

        sgdb_tab_idx = self.tabs.addTab(tab, fa_icon("image", "accent"), "SteamGridDB")
        self.tabs.setTabVisible(sgdb_tab_idx, configured)

    @staticmethod
    def _make_preview_block(
        heading: str,
        button_text: str,
        on_click,
        parent_layout: QVBoxLayout,
    ) -> tuple[QLabel, QPushButton]:
        row_hdr = QHBoxLayout()
        row_hdr.addWidget(QLabel(f"<b>{escape_html(heading)}</b>"))
        row_hdr.addStretch()
        btn = QPushButton(button_text)
        btn.setIcon(fa_icon("download", "primary"))
        btn.setEnabled(False)
        btn.clicked.connect(on_click)
        row_hdr.addWidget(btn)
        parent_layout.addLayout(row_hdr)

        preview = QLabel(tr("Нет превью"))
        preview.setProperty("preview_state", "empty")
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setMinimumSize(280, 135)
        preview.setStyleSheet(
            "border: 1px solid #555; background: #1e1e1e; color: #aaa;"
        )
        parent_layout.addWidget(preview)
        return preview, btn

    # ------------------------------------------------------------------
    # Platform Switcher (libretro-thumbnails)
    # ------------------------------------------------------------------

    def _populate_repo_combo(
        self,
        extra_repos: list[str] | None = None,
        select_repo: str | None = None,
    ) -> None:
        repos: set[str] = set(CURATED_FALLBACK_REPOS)
        repos.update(self._matchers_cache.keys())
        repos.update(self.client.list_cached_repos())
        repos.update(self.client.get_cached_org_repos())
        if self.index is not None:
            repos.add(self.index.repo_name)
        if select_repo:
            repos.add(select_repo)
        if extra_repos:
            repos.update(r for r in extra_repos if r)

        sorted_repos = sorted(repos, key=str.casefold)
        target = select_repo if select_repo is not None else self.repo_combo.currentText().strip()
        self.repo_combo.blockSignals(True)
        self.repo_combo.clear()
        self.repo_combo.addItems(sorted_repos)
        if target:
            idx = self.repo_combo.findText(target, Qt.MatchFlag.MatchFixedString)
            if idx >= 0:
                self.repo_combo.setCurrentIndex(idx)
            else:
                self.repo_combo.setEditText(target)
        self.repo_combo.blockSignals(False)

    def _update_repo_info_label(self, override_text: str = "") -> None:
        if override_text:
            self.repo_info_lbl.setText(override_text)
            return
        if self.index is not None and self.matcher is not None:
            self.repo_info_lbl.setText(
                f"<b>{escape_html(tr('Текущий репозиторий:'))}</b> {escape_html(self.index.repo_name)} "
                f"({escape_html(tr('всего записей: {count}', count=len(self.index.all_names)))})"
            )
        else:
            self.repo_info_lbl.setText(
                tr(
                    "Репозиторий не загружен — выберите платформу в списке выше и нажмите «Загрузить платформу»."
                )
            )

    def _on_repo_combo_activated(self, _index: int) -> None:
        repo_name = self.repo_combo.currentText().strip()
        if repo_name:
            self._switch_repo(repo_name)

    def _on_repo_load_clicked(self) -> None:
        repo_name = self.repo_combo.currentText().strip()
        if repo_name:
            self._switch_repo(repo_name)

    def _refresh_org_repos(self, force_refresh: bool = False) -> None:
        if self._org_repos_worker is not None:
            return
        self.btn_refresh_repos.setEnabled(False)
        self._update_repo_info_label(tr("Обновление списка платформ с GitHub..."))
        worker = OrgReposWorker(self.client, force_refresh=force_refresh, parent=self)
        worker.finished_repos.connect(self._on_org_repos_loaded)
        worker.error_occurred.connect(self._on_org_repos_error)
        worker.finished.connect(self._on_org_repos_worker_done)
        self._org_repos_worker = worker
        worker.start()

    def _on_org_repos_worker_done(self) -> None:
        if self._org_repos_worker is not None:
            self._org_repos_worker.deleteLater()
            self._org_repos_worker = None
        self.btn_refresh_repos.setEnabled(True)

    def _on_org_repos_loaded(self, repos: object) -> None:
        if isinstance(repos, list):
            self._populate_repo_combo(extra_repos=[str(r) for r in repos])
        self._update_repo_info_label()

    def _on_org_repos_error(self, message: str) -> None:
        self._update_repo_info_label(
            tr("Не удалось обновить список платформ: {error}", error=message)
        )

    def _switch_repo(self, repo_name: str) -> None:
        if not repo_name:
            return
        if self.index is not None and self.matcher is not None and self.index.repo_name == repo_name:
            return
        self._pending_repo_name = repo_name
        cached = self._matchers_cache.get(repo_name)
        if cached is not None:
            self._apply_loaded_matcher(cached, None)
            return

        if self._index_worker is not None:
            self._update_repo_info_label(
                tr("Ожидание загрузки, затем {repo}...", repo=repo_name)
            )
            return
        self._start_repo_index_worker(repo_name)

    def _start_repo_index_worker(self, repo_name: str) -> None:
        self.btn_load_repo.setEnabled(False)
        self._update_repo_info_label(tr("Загрузка индекса {repo}...", repo=repo_name))
        worker = IndexWorker(self.client, repo_name, force_refresh=False, parent=self)
        worker.finished_index.connect(self._on_repo_index_loaded)
        worker.error_occurred.connect(self._on_repo_index_error)
        worker.finished.connect(self._on_repo_index_worker_done)
        self._index_worker = worker
        worker.start()

    def _on_repo_index_worker_done(self) -> None:
        if self._index_worker is not None:
            self._index_worker.deleteLater()
            self._index_worker = None
        self.btn_load_repo.setEnabled(True)
        if (
            self._pending_repo_name
            and (self.index is None or self._pending_repo_name != self.index.repo_name)
            and self._pending_repo_name not in self._matchers_cache
            and not self._stopping
        ):
            self._start_repo_index_worker(self._pending_repo_name)

    def _on_repo_index_loaded(self, repo_name: str, index: RepoIndex) -> None:
        matcher = GameMatcher(index)
        self._matchers_cache[repo_name] = matcher
        self.matcher_loaded.emit(repo_name, matcher)

        if self._pending_repo_name in (None, repo_name):
            self._apply_loaded_matcher(matcher, None)

    def _on_repo_index_error(self, repo_name: str, message: str) -> None:
        if self._pending_repo_name and self._pending_repo_name != repo_name:
            return
        self._pending_repo_name = None
        self._update_repo_info_label(
            tr("Ошибка загрузки {repo}: {error}", repo=repo_name, error=message)
        )

    def _apply_loaded_matcher(
        self, matcher: GameMatcher, initial_remote: str | None
    ) -> None:
        self.matcher = matcher
        self.index = matcher.index
        self.selected_repo = matcher.index.repo_name
        self._pending_repo_name = None
        self._populate_repo_combo(select_repo=matcher.index.repo_name)
        self._update_repo_info_label()

        query = self.search_edit.text().strip()
        if initial_remote or not query:
            self._populate_initial(initial_remote)
        else:
            self._apply_search_text(query)

    # ------------------------------------------------------------------
    # Candidate Matching & Preview (libretro-thumbnails)
    # ------------------------------------------------------------------

    def _populate_initial(self, initial_remote: str | None) -> None:
        self._search_timer.stop()
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)

        if self.matcher is None or self.index is None:
            self._set_candidates([])
            return

        candidates = self.matcher.match(self.game, top_n=40)
        if initial_remote and not any(c.remote_name == initial_remote for c in candidates):
            candidates.insert(
                0,
                MatchCandidate(
                    remote_name=initial_remote,
                    score=1.0,
                    reason=tr("Текущий ручной выбор"),
                    has_snap=initial_remote in self.index.snaps,
                    has_title=initial_remote in self.index.titles,
                    has_boxart=initial_remote in self.index.boxarts,
                ),
            )
        self._set_candidates(candidates)
        if initial_remote:
            for row, c in enumerate(self._candidates):
                if c.remote_name == initial_remote:
                    self.table.selectRow(row)
                    break
        elif self._candidates:
            self.table.selectRow(0)

    def _on_search_changed(self, _text: str) -> None:
        self._search_timer.start()

    def _apply_search_text(self, text: str) -> None:
        if self.matcher is None:
            self._set_candidates([])
            return
        if not text.strip():
            self._set_candidates(self.matcher.match(self.game, top_n=40))
        else:
            self._set_candidates(self.matcher.search(text, limit=80))
        if self._candidates:
            self.table.selectRow(0)

    def _set_candidates(self, candidates: list[MatchCandidate]) -> None:
        self._candidates = candidates
        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(candidates))
            for row, cand in enumerate(candidates):
                name_item = QTableWidgetItem(cand.remote_name)
                name_item.setToolTip(cand.reason)
                score_item = QTableWidgetItem(f"{cand.score:.0%}")
                score_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                self.table.setItem(row, 0, name_item)
                self.table.setItem(row, 1, score_item)
                for col, flag in enumerate((cand.has_snap, cand.has_title, cand.has_boxart), start=2):
                    item = QTableWidgetItem("✓" if flag else "✗")
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.table.setItem(row, col, item)
        finally:
            self.table.setUpdatesEnabled(True)
            self.table.blockSignals(False)
        if not candidates:
            self._on_selection_changed()

    def _selected_candidate(self) -> MatchCandidate | None:
        row = self.table.currentRow()
        if 0 <= row < len(self._candidates):
            return self._candidates[row]
        return None

    def _update_per_type_buttons(self, cand: MatchCandidate | None) -> None:
        dl_busy = self._direct_dl_worker is not None
        can_save = self.status is not None and cand is not None and not dl_busy
        self.btn_dl_snap.setEnabled(bool(can_save and cand.has_snap))
        self.btn_dl_title.setEnabled(bool(can_save and cand.has_title))
        self.btn_dl_boxart.setEnabled(bool(can_save and cand.has_boxart))

    def _on_selection_changed(self) -> None:
        cand = self._selected_candidate()
        has_sel = cand is not None and self.index is not None
        self.btn_save_dl.setEnabled(has_sel)
        self.btn_save_only.setEnabled(has_sel)
        self.btn_dl_no_match.setEnabled(has_sel)
        self._current_preview_target = None
        self._preview_bytes.clear()
        self._update_per_type_buttons(cand)
        if not cand or self.index is None:
            self._current_preview_target = None
            if self.index is not None and not self._candidates:
                self.preview_title_lbl.setText(
                    tr(
                        "В базе ничего не найдено — попробуйте другой запрос, "
                        "другую платформу или «Поиск в интернете»"
                    )
                )
            else:
                self.preview_title_lbl.setText(tr("Выберите вариант слева для предпросмотра"))
            for lbl in (self.snap_preview, self.title_preview, self.boxart_preview):
                lbl.setPixmap(QPixmap())
                lbl.setProperty("preview_state", "empty")
                lbl.setText(tr("Нет превью"))
            return
        self.preview_title_lbl.setText(
            f"<b>{escape_html(cand.remote_name)}</b><br>{escape_html(cand.reason)}"
        )
        for lbl, avail in (
            (self.snap_preview, cand.has_snap),
            (self.title_preview, cand.has_title),
            (self.boxart_preview, cand.has_boxart),
        ):
            lbl.setPixmap(QPixmap())
            lbl.setProperty("preview_state", "loading" if avail else "missing")
            lbl.setText(tr("Загрузка...") if avail else tr("Отсутствует на сервере"))
        self._preview_timer.start()

    def _make_search_online_button(self) -> QPushButton:
        btn = QPushButton(tr("Поиск в интернете"))
        btn.setIcon(fa_icon("globe", "primary"))
        btn.setToolTip(
            tr(
                "Открыть поиск изображений игры в Google "
                "(можно перетащить найденную картинку на карточку эскиза)"
            )
        )
        btn.clicked.connect(self._on_search_online)
        return btn

    def _on_search_online(self) -> None:
        tab_idx = self.tabs.currentIndex()
        if tab_idx == 1:
            custom_query = self.ss_search_edit.text()
        elif tab_idx == 2:
            custom_query = self.sgdb_search_edit.text()
        else:
            custom_query = self.search_edit.text()
        platform = self.repo_combo.currentText().strip() or self.game.playlist_name
        url = build_online_thumbnail_search_url(
            self.game.label,
            platform_name=platform,
            custom_query=custom_query,
        )
        QDesktopServices.openUrl(QUrl(url))

    def _fetch_current_preview(self) -> None:
        cand = self._selected_candidate()
        if not cand or self.index is None:
            return
        self._current_preview_target = (self.index.repo_name, cand.remote_name)
        if self._preview_worker is not None:
            return
        self._start_preview_worker(cand)

    def _start_preview_worker(self, cand: MatchCandidate) -> None:
        if self.index is None:
            return
        worker = _PreviewWorker(self.client, self.index, cand, parent=self)
        worker.loaded.connect(self._on_preview_loaded)
        worker.finished.connect(self._on_preview_worker_done)
        self._preview_worker = worker
        worker.start()

    def _on_preview_worker_done(self) -> None:
        if self._preview_worker is not None:
            self._preview_worker.deleteLater()
            self._preview_worker = None
        if not self._stopping and self.index is not None and self._current_preview_target is not None:
            cand = self._selected_candidate()
            if (
                cand is not None
                and (self.index.repo_name, cand.remote_name) == self._current_preview_target
                and not self._preview_bytes
                and any(
                    lbl.property("preview_state") == "loading"
                    for lbl in (self.snap_preview, self.title_preview, self.boxart_preview)
                )
            ):
                self._start_preview_worker(cand)

    def _on_preview_loaded(
        self,
        repo_name: str,
        remote_name: str,
        snap_bytes: object,
        title_bytes: object,
        boxart_bytes: object,
    ) -> None:
        if (repo_name, remote_name) != self._current_preview_target:
            return

        self._cache_and_apply("Named_Snaps", self.snap_preview, snap_bytes)
        self._cache_and_apply("Named_Titles", self.title_preview, title_bytes)
        self._cache_and_apply("Named_Boxarts", self.boxart_preview, boxart_bytes)

    def _cache_and_apply(self, thumb_type: str, label: QLabel, raw: object) -> None:
        if isinstance(raw, (bytes, bytearray)) and raw:
            data = bytes(raw)
            if data.startswith(PNG_MAGIC):
                self._preview_bytes[thumb_type] = data
            self._apply_preview(label, data)
        else:
            self._apply_preview(label, None)

    @staticmethod
    def _apply_preview(label: QLabel, raw: object) -> None:
        if isinstance(raw, (bytes, bytearray)) and raw:
            pix = QPixmap()
            if pix.loadFromData(bytes(raw)):
                scaled = pix.scaled(
                    label.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                label.setProperty("preview_state", "loaded")
                label.setPixmap(scaled)
                return
        label.setPixmap(QPixmap())
        if label.property("preview_state") == "loading":
            label.setProperty("preview_state", "failed")
            label.setText(tr("Не удалось загрузить"))

    def _download_single_type(self, thumb_type: str) -> None:
        cand = self._selected_candidate()
        if not cand or self.status is None or self.index is None:
            return
        if self._direct_dl_worker is not None:
            return

        dest_path = self.status.path_for(thumb_type)
        cached = self._preview_bytes.get(thumb_type)
        cached_png = cached if (cached and cached.startswith(PNG_MAGIC)) else None

        self.direct_dl_status.setStyleSheet("color: #aaa; font-size: 12px;")
        lbl = get_thumb_label(thumb_type)
        self.direct_dl_status.setText(
            tr("Сохранение {label}...", label=lbl)
            if cached_png
            else tr("Скачивание {label}...", label=lbl)
        )
        worker = _DirectDownloadWorker(
            client=self.client,
            repo_name=self.index.repo_name,
            thumb_type=thumb_type,
            remote_name=cand.remote_name,
            dest_path=dest_path,
            branch=self.index.branch,
            cached_bytes=cached_png,
            parent=self,
        )
        worker.finished_download.connect(self._on_direct_download_finished)
        worker.finished.connect(self._on_direct_dl_worker_done)
        self._direct_dl_worker = worker
        self._update_per_type_buttons(cand)
        worker.start()

    def _on_direct_dl_worker_done(self) -> None:
        if self._direct_dl_worker is not None:
            self._direct_dl_worker.deleteLater()
            self._direct_dl_worker = None
        self._update_per_type_buttons(self._selected_candidate())

    def _on_direct_download_finished(
        self, thumb_type: str, remote_name: str, ok: bool, error_msg: str
    ) -> None:
        label = get_thumb_label(thumb_type)
        if ok:
            self.direct_dl_status.setStyleSheet("color: #7bd88f; font-size: 12px;")
            self.direct_dl_status.setText(
                tr(
                    "Скачано без сопоставления: {label} (источник: {source}) ✓",
                    label=label,
                    source=remote_name,
                )
            )
            self.thumbnail_downloaded.emit(thumb_type, remote_name)
        else:
            self.direct_dl_status.setStyleSheet("color: #d97777; font-size: 12px;")
            self.direct_dl_status.setText(
                tr("Не удалось скачать {label}: {error}", label=label, error=error_msg)
            )

    def _on_download_without_match(self) -> None:
        cand = self._selected_candidate()
        if not cand or self.index is None:
            return
        self.selected_remote = cand.remote_name
        self.selected_repo = self.index.repo_name
        self.save_match = False
        self.download_now = True
        self.accept()

    def _on_choose_only(self) -> None:
        cand = self._selected_candidate()
        if not cand or self.index is None:
            return
        self.selected_remote = cand.remote_name
        self.selected_repo = self.index.repo_name
        self.save_match = True
        self.download_now = False
        self.accept()

    def _on_choose_and_download(self) -> None:
        cand = self._selected_candidate()
        if not cand or self.index is None:
            return
        self.selected_remote = cand.remote_name
        self.selected_repo = self.index.repo_name
        self.save_match = True
        self.download_now = True
        self.accept()

    # ------------------------------------------------------------------
    # ScreenScraper Tab
    # ------------------------------------------------------------------

    def _on_ss_search(self) -> None:
        if self.ss_client is None or not self.ss_client.is_configured():
            self.ss_notice_lbl.setVisible(True)
            return
        if self._ss_search_worker is not None:
            return
        query = self.ss_search_edit.text().strip()
        if not query:
            return

        self._ss_search_gen += 1
        gen = self._ss_search_gen
        system_id = str(self.ss_system_combo.currentData() or "")
        pref_region = extract_region(self.game.label) or extract_region(self.game.path)

        self.btn_ss_search.setEnabled(False)
        self.ss_status_lbl.setStyleSheet("color: #aaa; font-size: 12px;")
        self.ss_status_lbl.setText(tr("Поиск «{query}» на ScreenScraper...", query=query))

        worker = _SSSearchWorker(
            generation=gen,
            ss_client=self.ss_client,
            query=query,
            system_id=system_id,
            preferred_region=pref_region,
            parent=self,
        )
        worker.finished_results.connect(self._on_ss_search_finished)
        worker.error_occurred.connect(self._on_ss_search_error)
        worker.finished.connect(self._on_ss_search_worker_done)
        self._ss_search_worker = worker
        worker.start()

    def _on_ss_search_worker_done(self) -> None:
        if self._ss_search_worker is not None:
            self._ss_search_worker.deleteLater()
            self._ss_search_worker = None
        self.btn_ss_search.setEnabled(
            self.ss_client is not None and self.ss_client.is_configured()
        )

    def _on_ss_search_finished(self, generation: int, games: object) -> None:
        if generation != self._ss_search_gen or not isinstance(games, list):
            return
        self._ss_games = games
        self.ss_table.blockSignals(True)
        self.ss_table.setUpdatesEnabled(False)
        try:
            self.ss_table.setRowCount(len(games))
            for row, g in enumerate(games):
                title_item = QTableWidgetItem(g.title)
                sys_item = QTableWidgetItem(g.system_name or g.system_id or "—")
                self.ss_table.setItem(row, 0, title_item)
                self.ss_table.setItem(row, 1, sys_item)
                for col, flag in enumerate((g.has_snap, g.has_title, g.has_boxart), start=2):
                    item = QTableWidgetItem("✓" if flag else "✗")
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.ss_table.setItem(row, col, item)
        finally:
            self.ss_table.setUpdatesEnabled(True)
            self.ss_table.blockSignals(False)

        if games:
            self.ss_status_lbl.setStyleSheet("color: #7bd88f; font-size: 12px;")
            self.ss_status_lbl.setText(tr("Найдено результатов: {count}", count=len(games)))
            self.ss_table.selectRow(0)
        else:
            self.ss_status_lbl.setStyleSheet("color: #e0b46b; font-size: 12px;")
            self.ss_status_lbl.setText(
                tr("Ничего не найдено. Попробуйте изменить запрос или выбрать «Все платформы».")
            )
            self._on_ss_selection_changed()

    def _on_ss_search_error(self, generation: int, message: str) -> None:
        if generation != self._ss_search_gen:
            return
        self.ss_status_lbl.setStyleSheet("color: #d97777; font-size: 12px;")
        self.ss_status_lbl.setText(message)

    def _selected_ss_game(self) -> ScreenScraperGame | None:
        row = self.ss_table.currentRow()
        if 0 <= row < len(self._ss_games):
            return self._ss_games[row]
        return None

    def _update_ss_buttons(self, ss_game: ScreenScraperGame | None) -> None:
        dl_busy = self._ss_dl_worker is not None
        can_save = self.status is not None and ss_game is not None and not dl_busy
        self.btn_ss_dl_snap.setEnabled(bool(can_save and ss_game.has_snap))
        self.btn_ss_dl_title.setEnabled(bool(can_save and ss_game.has_title))
        self.btn_ss_dl_boxart.setEnabled(bool(can_save and ss_game.has_boxart))
        any_avail = bool(
            ss_game and (ss_game.has_snap or ss_game.has_title or ss_game.has_boxart)
        )
        self.btn_ss_dl_all.setEnabled(bool(can_save and any_avail))

    def _on_ss_selection_changed(self) -> None:
        ss_game = self._selected_ss_game()
        self._ss_preview_target_id = None
        self._ss_preview_bytes.clear()
        self._update_ss_buttons(ss_game)
        if not ss_game:
            self._ss_preview_target_id = None
            self.ss_preview_title_lbl.setText(tr("Выберите игру слева для предпросмотра"))
            for lbl in (self.ss_snap_preview, self.ss_title_preview, self.ss_boxart_preview):
                lbl.setPixmap(QPixmap())
                lbl.setProperty("preview_state", "empty")
                lbl.setText(tr("Нет превью"))
            return

        sys_text = ss_game.system_name or ss_game.system_id or "—"
        self.ss_preview_title_lbl.setText(
            f"<b>{escape_html(ss_game.title)}</b><br>"
            f"{escape_html(tr('Платформа:'))} {escape_html(sys_text)}"
        )
        for lbl, avail in (
            (self.ss_snap_preview, ss_game.has_snap),
            (self.ss_title_preview, ss_game.has_title),
            (self.ss_boxart_preview, ss_game.has_boxart),
        ):
            lbl.setPixmap(QPixmap())
            lbl.setProperty("preview_state", "loading" if avail else "missing")
            lbl.setText(tr("Загрузка...") if avail else tr("Отсутствует"))
        self._ss_preview_timer.start()

    def _fetch_ss_preview(self) -> None:
        ss_game = self._selected_ss_game()
        if not ss_game or self.ss_client is None:
            return
        self._ss_preview_target_id = ss_game.game_id
        if self._ss_preview_worker is not None:
            return
        self._start_ss_preview_worker(ss_game)

    def _start_ss_preview_worker(self, ss_game: ScreenScraperGame) -> None:
        if self.ss_client is None:
            return
        worker = _SSPreviewWorker(self.ss_client, ss_game, parent=self)
        worker.loaded.connect(self._on_ss_preview_loaded)
        worker.finished.connect(self._on_ss_preview_worker_done)
        self._ss_preview_worker = worker
        worker.start()

    def _on_ss_preview_worker_done(self) -> None:
        if self._ss_preview_worker is not None:
            self._ss_preview_worker.deleteLater()
            self._ss_preview_worker = None
        if not self._stopping and self._ss_preview_target_id is not None:
            ss_game = self._selected_ss_game()
            if (
                ss_game is not None
                and ss_game.game_id == self._ss_preview_target_id
                and not self._ss_preview_bytes
                and any(
                    lbl.property("preview_state") == "loading"
                    for lbl in (
                        self.ss_snap_preview,
                        self.ss_title_preview,
                        self.ss_boxart_preview,
                    )
                )
            ):
                self._start_ss_preview_worker(ss_game)

    def _on_ss_preview_loaded(
        self,
        game_id: str,
        snap_bytes: object,
        title_bytes: object,
        boxart_bytes: object,
    ) -> None:
        if game_id != self._ss_preview_target_id:
            return

        self._cache_and_apply_ss("Named_Snaps", self.ss_snap_preview, snap_bytes)
        self._cache_and_apply_ss("Named_Titles", self.ss_title_preview, title_bytes)
        self._cache_and_apply_ss("Named_Boxarts", self.ss_boxart_preview, boxart_bytes)

    def _cache_and_apply_ss(self, thumb_type: str, label: QLabel, raw: object) -> None:
        if isinstance(raw, (bytes, bytearray)) and raw:
            data = bytes(raw)
            self._ss_preview_bytes[thumb_type] = data
            self._apply_preview(label, data)
        else:
            self._apply_preview(label, None)

    def _download_ss_types(self, thumb_types: list[str]) -> None:
        ss_game = self._selected_ss_game()
        if not ss_game or self.status is None or self.ss_client is None:
            return
        if self._ss_dl_worker is not None:
            return

        jobs: list[tuple[str, str, Path, bytes | None]] = []
        for t_type in thumb_types:
            url = ss_game.url_for(t_type)
            if not url:
                continue
            dest_path = self.status.path_for(t_type)
            cached = self._ss_preview_bytes.get(t_type)
            jobs.append((t_type, url, dest_path, cached))

        if not jobs:
            return

        self.ss_status_lbl.setStyleSheet("color: #aaa; font-size: 12px;")
        self.ss_status_lbl.setText(
            tr("Скачивание из ScreenScraper ({count} файл(ов))...", count=len(jobs))
        )
        worker = _SSDownloadWorker(
            ss_client=self.ss_client,
            title=ss_game.title,
            jobs=jobs,
            parent=self,
        )
        worker.item_finished.connect(self._on_ss_download_item_finished)
        worker.finished.connect(self._on_ss_download_all_finished)
        self._ss_dl_worker = worker
        self._update_ss_buttons(ss_game)
        worker.start()

    def _on_ss_download_item_finished(
        self, thumb_type: str, title: str, ok: bool, error_msg: str
    ) -> None:
        label = get_thumb_label(thumb_type)
        if ok:
            self.ss_status_lbl.setStyleSheet("color: #7bd88f; font-size: 12px;")
            self.ss_status_lbl.setText(
                tr("Скачано из ScreenScraper: {label} ({title}) ✓", label=label, title=title)
            )
            self.thumbnail_downloaded.emit(thumb_type, f"ScreenScraper: {title}")
        else:
            self.ss_status_lbl.setStyleSheet("color: #d97777; font-size: 12px;")
            self.ss_status_lbl.setText(
                tr("Ошибка скачивания {label}: {error}", label=label, error=error_msg)
            )

    def _on_ss_download_all_finished(self) -> None:
        if self._ss_dl_worker is not None:
            self._ss_dl_worker.deleteLater()
            self._ss_dl_worker = None
        self._update_ss_buttons(self._selected_ss_game())

    # ------------------------------------------------------------------
    # SteamGridDB Tab Logic
    # ------------------------------------------------------------------

    def _on_sgdb_search(self) -> None:
        if self.sgdb_client is None or not self.sgdb_client.is_configured():
            return
        if self._sgdb_search_worker is not None:
            return
        query = self.sgdb_search_edit.text().strip()
        if not query:
            return
        self._sgdb_search_gen += 1
        gen = self._sgdb_search_gen
        self.btn_sgdb_search.setEnabled(False)
        self.sgdb_status_lbl.setStyleSheet("color: #aaa; font-size: 12px;")
        self.sgdb_status_lbl.setText(tr("Поиск «{query}» на SteamGridDB...", query=query))
        worker = _SGDBSearchWorker(gen, self.sgdb_client, query, parent=self)
        worker.finished_results.connect(self._on_sgdb_search_finished)
        worker.error_occurred.connect(self._on_sgdb_search_error)
        worker.finished.connect(self._on_sgdb_search_worker_done)
        self._sgdb_search_worker = worker
        worker.start()

    def _on_sgdb_search_worker_done(self) -> None:
        if self._sgdb_search_worker is not None:
            self._sgdb_search_worker.deleteLater()
            self._sgdb_search_worker = None
        self.btn_sgdb_search.setEnabled(
            self.sgdb_client is not None and self.sgdb_client.is_configured()
        )

    def _on_sgdb_search_finished(self, generation: int, games: object) -> None:
        if generation != self._sgdb_search_gen or not isinstance(games, list):
            return
        self._sgdb_games = games
        self.sgdb_table.blockSignals(True)
        self.sgdb_table.setUpdatesEnabled(False)
        try:
            self.sgdb_table.setRowCount(len(games))
            for row, g in enumerate(games):
                self.sgdb_table.setItem(row, 0, QTableWidgetItem(g.name))
                self.sgdb_table.setItem(row, 1, QTableWidgetItem(", ".join(g.types) or "—"))
        finally:
            self.sgdb_table.setUpdatesEnabled(True)
            self.sgdb_table.blockSignals(False)
        if games:
            self.sgdb_status_lbl.setStyleSheet("color: #7bd88f; font-size: 12px;")
            self.sgdb_status_lbl.setText(tr("Найдено результатов: {count}", count=len(games)))
            self.sgdb_table.selectRow(0)
        else:
            self.sgdb_status_lbl.setStyleSheet("color: #e0b46b; font-size: 12px;")
            self.sgdb_status_lbl.setText(tr("На SteamGridDB ничего не найдено."))
            self._on_sgdb_selection_changed()

    def _on_sgdb_search_error(self, generation: int, message: str) -> None:
        if generation != self._sgdb_search_gen:
            return
        self.sgdb_status_lbl.setStyleSheet("color: #d97777; font-size: 12px;")
        self.sgdb_status_lbl.setText(message)

    def _selected_sgdb_game(self) -> SteamGridDBGame | None:
        row = self.sgdb_table.currentRow()
        if 0 <= row < len(self._sgdb_games):
            return self._sgdb_games[row]
        return None

    def _update_sgdb_buttons(self, g: SteamGridDBGame | None) -> None:
        dl_busy = self._sgdb_dl_worker is not None
        can_save = self.status is not None and g is not None and not dl_busy
        self.btn_sgdb_dl_snap.setEnabled(bool(can_save and g.has_snap))
        self.btn_sgdb_dl_title.setEnabled(bool(can_save and g.has_title))
        self.btn_sgdb_dl_boxart.setEnabled(bool(can_save and g.has_boxart))
        any_avail = bool(g and (g.has_snap or g.has_title or g.has_boxart))
        self.btn_sgdb_dl_all.setEnabled(bool(can_save and any_avail))

    def _on_sgdb_selection_changed(self) -> None:
        g = self._selected_sgdb_game()
        self._sgdb_preview_target_id = None
        self._sgdb_preview_bytes.clear()
        self._update_sgdb_buttons(g)
        if not g:
            self._sgdb_preview_target_id = None
            self.sgdb_preview_title_lbl.setText(tr("Выберите игру слева для предпросмотра"))
            for lbl in (self.sgdb_snap_preview, self.sgdb_title_preview, self.sgdb_boxart_preview):
                lbl.setPixmap(QPixmap())
                lbl.setProperty("preview_state", "empty")
                lbl.setText(tr("Нет превью"))
            return
        self.sgdb_preview_title_lbl.setText(
            f"<b>{escape_html(g.name)}</b> (ID: {g.game_id})"
        )
        for lbl in (self.sgdb_snap_preview, self.sgdb_title_preview, self.sgdb_boxart_preview):
            lbl.setPixmap(QPixmap())
            lbl.setProperty("preview_state", "loading")
            lbl.setText(tr("Загрузка..."))
        self._sgdb_preview_timer.start()

    def _fetch_sgdb_preview(self) -> None:
        g = self._selected_sgdb_game()
        if not g or self.sgdb_client is None:
            return
        self._sgdb_preview_target_id = g.game_id
        if self._sgdb_preview_worker is not None:
            return
        worker = _SGDBPreviewWorker(
            self.sgdb_client,
            g.game_id,
            g.boxart_url,
            g.title_url,
            g.snap_url,
            parent=self,
        )
        worker.loaded.connect(self._on_sgdb_preview_loaded)
        worker.finished.connect(self._on_sgdb_preview_worker_done)
        self._sgdb_preview_worker = worker
        worker.start()

    def _on_sgdb_preview_worker_done(self) -> None:
        if self._sgdb_preview_worker is not None:
            self._sgdb_preview_worker.deleteLater()
            self._sgdb_preview_worker = None
        if not self._stopping and self._sgdb_preview_target_id is not None:
            g = self._selected_sgdb_game()
            if (
                g is not None
                and g.game_id == self._sgdb_preview_target_id
                and not self._sgdb_preview_bytes
                and any(
                    lbl.property("preview_state") == "loading"
                    for lbl in (
                        self.sgdb_snap_preview,
                        self.sgdb_title_preview,
                        self.sgdb_boxart_preview,
                    )
                )
            ):
                self._fetch_sgdb_preview()

    def _on_sgdb_preview_loaded(
        self,
        game_id: int,
        box_u: object,
        tit_u: object,
        snp_u: object,
        snap_b: object,
        title_b: object,
        boxart_b: object,
    ) -> None:
        for game_obj in self._sgdb_games:
            if game_obj.game_id == game_id:
                game_obj.boxart_url = box_u if isinstance(box_u, str) else None
                game_obj.title_url = tit_u if isinstance(tit_u, str) else None
                game_obj.snap_url = snp_u if isinstance(snp_u, str) else None
                break
        if game_id != self._sgdb_preview_target_id:
            return
        self._update_sgdb_buttons(self._selected_sgdb_game())
        for t_type, lbl, raw in (
            ("Named_Snaps", self.sgdb_snap_preview, snap_b),
            ("Named_Titles", self.sgdb_title_preview, title_b),
            ("Named_Boxarts", self.sgdb_boxart_preview, boxart_b),
        ):
            if isinstance(raw, (bytes, bytearray)) and raw:
                data = bytes(raw)
                self._sgdb_preview_bytes[t_type] = data
                self._apply_preview(lbl, data)
            else:
                self._apply_preview(lbl, None)

    def _download_sgdb_types(self, thumb_types: list[str]) -> None:
        g = self._selected_sgdb_game()
        if not g or self.status is None or self.sgdb_client is None:
            return
        if self._sgdb_dl_worker is not None:
            return
        jobs: list[tuple[str, str, Path, bytes | None]] = []
        for t_type in thumb_types:
            url = g.url_for(t_type)
            if url:
                jobs.append(
                    (
                        t_type,
                        url,
                        self.status.path_for(t_type),
                        self._sgdb_preview_bytes.get(t_type),
                    )
                )
        if not jobs:
            return
        self.sgdb_status_lbl.setStyleSheet("color: #aaa; font-size: 12px;")
        self.sgdb_status_lbl.setText(
            tr("Скачивание из SteamGridDB ({count} файл(ов))...", count=len(jobs))
        )
        worker = _SGDBDownloadWorker(self.sgdb_client, g.name, jobs, parent=self)
        worker.item_finished.connect(self._on_sgdb_download_item_finished)
        worker.finished.connect(self._on_sgdb_dl_worker_done)
        self._sgdb_dl_worker = worker
        self._update_sgdb_buttons(g)
        worker.start()

    def _on_sgdb_dl_worker_done(self) -> None:
        if self._sgdb_dl_worker is not None:
            self._sgdb_dl_worker.deleteLater()
            self._sgdb_dl_worker = None
        self._update_sgdb_buttons(self._selected_sgdb_game())

    def _on_sgdb_download_item_finished(
        self, thumb_type: str, title: str, ok: bool, error_msg: str
    ) -> None:
        label = get_thumb_label(thumb_type)
        if ok:
            self.sgdb_status_lbl.setStyleSheet("color: #7bd88f; font-size: 12px;")
            self.sgdb_status_lbl.setText(
                tr("Скачано из SteamGridDB: {label} ({title}) ✓", label=label, title=title)
            )
            self.thumbnail_downloaded.emit(thumb_type, f"SteamGridDB: {title}")
        else:
            self.sgdb_status_lbl.setStyleSheet("color: #d97777; font-size: 12px;")
            self.sgdb_status_lbl.setText(
                tr("Ошибка скачивания {label}: {error}", label=label, error=error_msg)
            )

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        self._search_timer.stop()
        self._preview_timer.stop()
        self._ss_preview_timer.stop()
        self._sgdb_preview_timer.stop()
        for attr, timeout_ms in (
            ("_preview_worker", 1500),
            ("_direct_dl_worker", 3000),
            ("_index_worker", 2000),
            ("_org_repos_worker", 1500),
            ("_ss_search_worker", 2000),
            ("_ss_preview_worker", 1500),
            ("_ss_dl_worker", 3000),
            ("_sgdb_search_worker", 2000),
            ("_sgdb_preview_worker", 1500),
            ("_sgdb_dl_worker", 3000),
        ):
            stop_worker_safely(getattr(self, attr, None), timeout_ms=timeout_ms)
            setattr(self, attr, None)

    def done(self, result: int) -> None:
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._stop_workers()
        super().closeEvent(event)
