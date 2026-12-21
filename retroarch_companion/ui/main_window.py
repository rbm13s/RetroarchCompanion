"""Main application window for RetroArch Companion."""

from __future__ import annotations

from collections import OrderedDict
import logging
import os
from pathlib import Path
import re
from urllib.parse import unquote

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QBrush, QColor, QImage, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME, APP_TITLE
from ..config import AppConfig, PROJECT_ROOT, encode_manual_match, parse_manual_match
from ..i18n import tr
from ..libretro_client import LibretroClient, RepoIndex, write_bytes_atomic
from ..matcher import GameMatcher
from ..models import (
    THUMB_TYPES,
    DownloadSummary,
    GameEntry,
    MissingReportEntry,
    PlaylistInfo,
    PlaylistThumbDiskStats,
    format_bytes,
    get_thumb_label,
)
from ..mtp_manager import (
    MtpStorage,
    clear_mtp_mirror,
    find_changed_local_files,
    is_mtp_supported,
    load_manifest,
    load_pulled_categories,
    manifest_path_for_mirror,
)
from ..operation_history import OperationHistory
from ..playlist_parser import discover_playlists, parse_playlist
from ..profile_manager import DeviceProfile, get_active_profile, profiles_from_config
from ..screenscraper_client import ScreenScraperClient, convert_to_png_bytes
from ..steamgriddb_client import SteamGridDBClient
from ..thumbnail_checker import (
    check_playlist_thumbnails_with_stats,
    compute_playlist_thumb_disk_stats,
)
from ..workers import (
    CdnProbeWorker,
    DownloadWorker,
    IndexWorker,
    LocalPreviewWorker,
    MatchWorker,
)
from .about_dialog import AboutDialog
from .backup_dialog import BackupDialog
from .bios_dialog import BiosDialog
from .cheat_panel import CheatPanel
from .cleanup_dialog import CleanupDialog
from .disk_stats_dialog import DiskStatsDialog
from .icons import fa_icon
from .match_dialog import MatchDialog
from .mtp_dialog import MtpSyncDialog, _MtpPullWorker
from .history_dialog import HistoryDialog
from .optimizer_dialog import OptimizerDialog
from .overlay_panel import OverlayPanel
from .playlist_panel import PlaylistPanel
from .profiles_dialog import ProfilesDialog
from .qt_utils import (
    confirm_destructive,
    configure_resizable_table,
    escape_html,
    open_local_path,
    stop_worker_safely,
)
from .remap_panel import RemapPanel
from .retroarch_config_dialog import RetroArchConfigDialog, _VersionDetectWorker
from .report_dialog import ReportDialog
from .saves_dialog import SavesDialog
from .searchable_combo import SearchableComboBox
from .settings_dialog import SettingsDialog
from .shader_panel import ShaderPanel
from .status_panel import StatusPanel
from .style import apply_app_style, apply_app_theme, is_dark_theme, muted_text_hex
from .thumbnail_import_dialog import ThumbnailImportDialog

logger = logging.getLogger(__name__)

LIBRETRO_TORRENT_URL = (
    "https://github.com/hunterk/libretro_builds/raw/refs/heads/master/"
    "libretro-thumbnails.torrent.7z"
)


_CARD_DROP_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


class _PreviewCard(QGroupBox):
    """Card displaying a local thumbnail preview, size/resolution info, and download button."""

    def __init__(
        self, thumb_type: str, title: str, on_download, on_drop=None, parent=None
    ) -> None:
        super().__init__(title, parent)
        self.thumb_type = thumb_type
        self._on_drop = on_drop
        self._state = "missing"
        self._last_dims: tuple[int, int, float] | None = None
        self.setAcceptDrops(on_drop is not None)

        layout = QVBoxLayout(self)
        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setMinimumSize(180, 180)
        self.image_label.setMaximumHeight(280)
        self.image_label.setStyleSheet(
            "border: 1px solid #444; border-radius: 4px; background: #1e1e1e; color: #999;"
        )
        layout.addWidget(self.image_label, 1)

        self.meta_label = QLabel()
        self.meta_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.meta_label.setStyleSheet("color: #aaa; font-size: 11px;")
        layout.addWidget(self.meta_label)

        self.download_btn = QPushButton()
        self.download_btn.setIcon(fa_icon("download", "primary"))
        self.download_btn.clicked.connect(lambda: on_download(self.thumb_type))
        layout.addWidget(self.download_btn)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.setTitle(get_thumb_label(self.thumb_type))
        self.image_label.setToolTip(
            tr("Можно перетащить PNG/JPG/WebP файл прямо на карточку")
        )
        self.download_btn.setText(tr("Скачать"))
        if self._state == "loading":
            self.image_label.setText(tr("Загрузка..."))
            self.meta_label.setText(tr("Чтение файла..."))
        elif self._state == "loaded" and self._last_dims is not None:
            w, h, kb = self._last_dims
            self.meta_label.setText(
                tr("{w}×{h} px, {kb:.1f} КБ", w=w, h=h, kb=kb)
            )
        else:
            self.image_label.setText(tr("Отсутствует"))
            self.meta_label.setText(tr("Нет файла"))

    @staticmethod
    def _extract_dropped_image(mime) -> Path | None:
        if mime and mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():
                    p = Path(url.toLocalFile())
                    if p.is_file() and p.suffix.lower() in _CARD_DROP_EXTS:
                        return p
        return None

    def dragEnterEvent(self, event) -> None:
        if self._on_drop is not None and self._extract_dropped_image(event.mimeData()) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        if self._on_drop is None:
            event.ignore()
            return
        p = self._extract_dropped_image(event.mimeData())
        if p is not None:
            event.acceptProposedAction()
            self._on_drop(self.thumb_type, p)
        else:
            event.ignore()

    def set_loading(self) -> None:
        """Display loading placeholder while image is read off the UI thread."""
        self._state = "loading"
        self._last_dims = None
        self.image_label.setPixmap(QPixmap())
        self.image_label.setText(tr("Загрузка..."))
        self.meta_label.setText(tr("Чтение файла..."))
        self.meta_label.setStyleSheet("color: #aaa; font-size: 11px;")

    def set_loaded_image(self, image: QImage | None, size_kb: float) -> None:
        """Update card image and metadata from a decoded QImage."""
        if image is not None and not image.isNull():
            pix = QPixmap.fromImage(image)
            if not pix.isNull():
                target = self.image_label.size()
                w = max(180, target.width() - 6)
                h = max(140, target.height() - 6)
                scaled = pix.scaled(
                    w,
                    h,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self._state = "loaded"
                self._last_dims = (pix.width(), pix.height(), size_kb)
                self.image_label.setPixmap(scaled)
                self.image_label.setText("")
                self.meta_label.setText(
                    tr("{w}×{h} px, {kb:.1f} КБ", w=pix.width(), h=pix.height(), kb=size_kb)
                )
                self.meta_label.setStyleSheet("color: #7bd88f; font-size: 11px;")
                return

        self._state = "missing"
        self._last_dims = None
        self.image_label.setPixmap(QPixmap())
        self.image_label.setText(tr("Отсутствует"))
        self.meta_label.setText(tr("Нет файла"))
        self.meta_label.setStyleSheet("color: #d97777; font-size: 11px;")

    def set_thumbnail(self, exists: bool, path: Path) -> None:
        """Update card image and metadata from a local PNG path."""
        if exists and path.is_file():
            img = QImage(str(path))
            if not img.isNull():
                try:
                    size_kb = path.stat().st_size / 1024.0
                except OSError:
                    size_kb = 0.0
                self.set_loaded_image(img, size_kb)
                return
        self.set_loaded_image(None, 0.0)


MAX_LOCAL_PREVIEW_CACHE = 150


class _ThumbDiskStatsWorker(QThread):
    """Recompute local PNG disk usage for updated playlists off the GUI thread."""

    finished_stats = pyqtSignal(int, object)  # generation, dict[str, PlaylistThumbDiskStats]

    def __init__(
        self,
        generation: int,
        thumbnails_dir: Path,
        playlist_names: list[str],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.thumbnails_dir = thumbnails_dir
        self.playlist_names = list(playlist_names)

    def run(self) -> None:
        res: dict[str, PlaylistThumbDiskStats] = {}
        for name in self.playlist_names:
            res[name] = compute_playlist_thumb_disk_stats(self.thumbnails_dir, name)
        self.finished_stats.emit(self.generation, res)


class MainWindow(QMainWindow):
    """Main window for RetroArch Companion."""

    def __init__(self, config: AppConfig | None = None, parent=None) -> None:
        super().__init__(parent)
        apply_app_style(QApplication.instance())
        self.config = config or AppConfig.load()
        self.client = LibretroClient(github_token=self.config.github_token)
        self.client.thumbnail_source = self.config.thumbnail_source
        self.ss_client = ScreenScraperClient(
            dev_id=self.config.screenscraper_dev_id,
            dev_password=self.config.screenscraper_dev_password,
            user_id=self.config.screenscraper_user,
            user_password=self.config.screenscraper_password,
        )
        self.sgdb_client = SteamGridDBClient(api_key=self.config.steamgriddb_api_key)

        self.playlists: list[PlaylistInfo] = []
        self.playlists_by_name: dict[str, PlaylistInfo] = {}
        self._matchers: dict[str, GameMatcher] = {}
        self._not_found_keys: set[tuple[str, int]] = set()
        self._not_found_report: list[MissingReportEntry] = []

        self._row_by_game_idx: dict[int, int] = {}
        self._download_updated_games: set[tuple[str, int]] = set()
        self._last_download_errors: list[str] = []
        self._stopping: bool = False

        self._download_worker: DownloadWorker | None = None
        self._index_worker: IndexWorker | None = None
        self._thumb_stats_worker: _ThumbDiskStatsWorker | None = None
        self._mtp_pull_worker: _MtpPullWorker | None = None
        self._cdn_probe_worker: CdnProbeWorker | None = None
        self._ra_version_worker: _VersionDetectWorker | None = None
        self._ra_version_gen: int = 0
        self._ra_version_dir: Path | None = None
        self._ra_version_pending_dir: Path | None = None
        self._ra_version_info: object | None = None
        self._thumb_stats_gen: int = 0
        self._thumb_disk_stats: dict[str, PlaylistThumbDiskStats] = {}
        self._match_worker: MatchWorker | None = None
        self._match_generation: int = 0
        self._pending_match_job: (
            tuple[int, str, GameMatcher, list[tuple[int, GameEntry]], tuple[str, ...]]
            | None
        ) = None
        self._preview_worker: LocalPreviewWorker | None = None
        self._preview_generation: int = 0
        self._pending_preview_job: tuple[int, list[tuple[str, Path]]] | None = None
        self._local_preview_cache: OrderedDict[str, tuple[QImage, float]] = OrderedDict()
        self._pending_match_after_index: tuple[str, int] | None = None

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(120)
        self._search_timer.timeout.connect(self._rebuild_games_table)

        app_inst = QApplication.instance()
        if isinstance(app_inst, QApplication):
            apply_app_theme(app_inst, getattr(self.config, "theme", "auto"))
            hints = app_inst.styleHints()
            if hasattr(hints, "colorSchemeChanged"):
                hints.colorSchemeChanged.connect(self._on_system_color_scheme_changed)

        self.setWindowIcon(fa_icon("gamepad", "primary"))
        self.setWindowTitle(APP_TITLE)
        self.resize(1280, 800)

        self._build_ui()
        self._apply_theme_styles()
        self.reload_playlists()
        self._maybe_auto_pull_mtp()
        self._start_startup_cdn_probe()

    def _start_startup_cdn_probe(self) -> None:
        """Probe thumbnails.libretro.com once in the background on app startup."""
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return
        source = (self.config.thumbnail_source or "auto").strip().lower()
        if source == "offline":
            return
        worker = CdnProbeWorker(self.client, parent=self)
        worker.probe_finished.connect(self._on_cdn_probe_finished)
        worker.finished.connect(self._on_cdn_probe_worker_done)
        self._cdn_probe_worker = worker
        worker.start()

    def _on_cdn_probe_finished(self, available: bool) -> None:
        if available:
            self._append_log(
                "INFO",
                tr("thumbnails.libretro.com доступен — используется основной CDN."),
            )
        else:
            self._append_log(
                "INFO",
                tr(
                    "thumbnails.libretro.com недоступен — используется зеркало web.archive.org "
                    "(без лимитов; резерв GitHub ограничен 40 файлами без токена)."
                ),
            )

    def _on_cdn_probe_worker_done(self) -> None:
        if self._cdn_probe_worker is not None:
            self._cdn_probe_worker.deleteLater()
            self._cdn_probe_worker = None

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)

        # Shared top toolbar
        top_bar = QHBoxLayout()
        self.lbl_profile = QLabel()
        top_bar.addWidget(self.lbl_profile)
        self.profile_combo = SearchableComboBox()
        self.profile_combo.setMinimumWidth(140)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_combo_changed)
        top_bar.addWidget(self.profile_combo)

        self.btn_profiles = QPushButton()
        self.btn_profiles.setIcon(fa_icon("hard-drive", "primary"))
        self.btn_profiles.clicked.connect(self._open_profiles_dialog)
        top_bar.addWidget(self.btn_profiles)

        self.btn_mtp_sync = QPushButton()
        self.btn_mtp_sync.setIcon(fa_icon("plug", "accent"))
        self.btn_mtp_sync.clicked.connect(self._open_mtp_dialog)
        self.btn_mtp_sync.setVisible(False)
        top_bar.addWidget(self.btn_mtp_sync)

        self.lbl_ra_dir = QLabel()
        top_bar.addWidget(self.lbl_ra_dir)
        self.retroarch_edit = QLineEdit(self.config.retroarch_dir)
        self.retroarch_edit.setMinimumWidth(240)
        self.retroarch_edit.setMaximumWidth(660)
        self.retroarch_edit.returnPressed.connect(self._on_retroarch_path_edited)
        top_bar.addWidget(self.retroarch_edit, 2)

        self.btn_browse = QPushButton()
        self.btn_browse.setIcon(fa_icon("folder-open", "folder"))
        self.btn_browse.clicked.connect(self._browse_retroarch)
        top_bar.addWidget(self.btn_browse)

        self.btn_refresh = QPushButton()
        self.btn_refresh.setIcon(fa_icon("arrows-rotate", "primary"))
        self.btn_refresh.clicked.connect(self._on_retroarch_path_edited)
        top_bar.addWidget(self.btn_refresh)

        self.ra_version_label = QLabel()
        self.ra_version_label.setVisible(False)
        top_bar.addWidget(self.ra_version_label)

        top_bar.addStretch(1)

        self.btn_settings = QPushButton()
        self.btn_settings.setIcon(fa_icon("gear"))
        self.btn_settings.clicked.connect(self._open_settings_dialog)
        top_bar.addWidget(self.btn_settings)

        self.btn_cleanup = QPushButton()
        self.btn_cleanup.setIcon(fa_icon("broom", "warning"))
        self.btn_cleanup.clicked.connect(self._open_cleanup_dialog)
        top_bar.addWidget(self.btn_cleanup)

        self.btn_bios = QPushButton()
        self.btn_bios.setIcon(fa_icon("microchip", "accent"))
        self.btn_bios.clicked.connect(self._open_bios_dialog)
        top_bar.addWidget(self.btn_bios)

        self.btn_tools = QPushButton()
        self.btn_tools.setIcon(fa_icon("toolbox", "primary"))
        self.tools_menu = QMenu(self)
        self.act_profiles = self.tools_menu.addAction(
            fa_icon("hard-drive", "primary"), "", self._open_profiles_dialog
        )
        self.act_ra_config = self.tools_menu.addAction(
            fa_icon("sliders", "accent"), "", self._open_retroarch_config_dialog
        )
        self.tools_menu.addSeparator()
        self.act_saves = self.tools_menu.addAction(
            fa_icon("floppy-disk", "success"), "", self._open_saves_dialog
        )
        self.act_backup = self.tools_menu.addAction(
            fa_icon("file-zipper", "warning"), "", self._open_backup_dialog
        )
        self.act_optimizer = self.tools_menu.addAction(
            fa_icon("compress", "warning"), "", self._open_optimizer_dialog
        )
        self.tools_menu.addSeparator()
        self.act_history = self.tools_menu.addAction(
            fa_icon("clock-rotate-left", "accent"), "", self._open_history_dialog
        )
        self.btn_tools.setMenu(self.tools_menu)
        top_bar.addWidget(self.btn_tools)

        self.btn_ui_mode = QPushButton()
        self.btn_ui_mode.setCheckable(True)
        self.btn_ui_mode.clicked.connect(self._on_toggle_ui_mode)
        top_bar.addWidget(self.btn_ui_mode)

        self.btn_about = QPushButton()
        self.btn_about.setIcon(fa_icon("circle-question", "primary"))
        self.btn_about.setFixedWidth(32)
        self.btn_about.clicked.connect(self._open_about_dialog)
        top_bar.addWidget(self.btn_about)

        main_layout.addLayout(top_bar)

        self.mode_tabs = QTabWidget()
        main_layout.addWidget(self.mode_tabs, 1)

        # Tab 0: Thumbnails workspace
        thumbs_tab = QWidget()
        thumbs_layout = QVBoxLayout(thumbs_tab)

        # Row 1: Context (Playlist + Thumbnail types + Repo info) & right-aligned utilities
        thumbs_ctx_row = QHBoxLayout()
        self.lbl_playlist = QLabel()
        thumbs_ctx_row.addWidget(self.lbl_playlist)
        self.playlist_combo = SearchableComboBox()
        self.playlist_combo.setMinimumWidth(260)
        self.playlist_combo.setMaximumWidth(420)
        self.playlist_combo.setMaxVisibleItems(16)
        self.playlist_combo.currentIndexChanged.connect(self._on_playlist_changed)
        thumbs_ctx_row.addWidget(self.playlist_combo)

        thumbs_ctx_row.addSpacing(10)
        self.chk_snaps = QCheckBox("Snaps")
        self.chk_titles = QCheckBox("Titles")
        self.chk_boxarts = QCheckBox("Boxarts")
        self.chk_snaps.setChecked("Named_Snaps" in self.config.enabled_types)
        self.chk_titles.setChecked("Named_Titles" in self.config.enabled_types)
        self.chk_boxarts.setChecked("Named_Boxarts" in self.config.enabled_types)
        for chk in (self.chk_snaps, self.chk_titles, self.chk_boxarts):
            chk.stateChanged.connect(self._on_enabled_types_changed)
            thumbs_ctx_row.addWidget(chk)

        thumbs_ctx_row.addSpacing(10)
        self.repo_label = QLabel()
        self.repo_label.setStyleSheet("color: #aaa;")
        thumbs_ctx_row.addWidget(self.repo_label)
        thumbs_ctx_row.addStretch(1)

        self.btn_disk_stats = QPushButton()
        self.btn_disk_stats.setIcon(fa_icon("chart-pie", "accent"))
        self.btn_disk_stats.clicked.connect(lambda: self._open_disk_stats_dialog(initial_tab=0))
        thumbs_ctx_row.addWidget(self.btn_disk_stats)

        self.btn_refresh_index = QPushButton()
        self.btn_refresh_index.setIcon(fa_icon("arrows-rotate", "primary"))
        self.btn_refresh_index.clicked.connect(self._refresh_current_repo_index)
        thumbs_ctx_row.addWidget(self.btn_refresh_index)
        thumbs_layout.addLayout(thumbs_ctx_row)

        # Row 2: Bulk / Playlist actions
        thumbs_bar = QHBoxLayout()
        self.btn_dl_playlist = QPushButton()
        self.btn_dl_playlist.setIcon(fa_icon("download", "primary"))
        self.btn_dl_playlist.clicked.connect(self._download_missing_current_playlist)
        thumbs_bar.addWidget(self.btn_dl_playlist)

        self.btn_dl_all = QPushButton()
        self.btn_dl_all.setIcon(fa_icon("cloud-arrow-down", "primary"))
        self.btn_dl_all.clicked.connect(self._download_missing_all_playlists)
        thumbs_bar.addWidget(self.btn_dl_all)

        self.btn_import_pack = QPushButton()
        self.btn_import_pack.setIcon(fa_icon("file-zipper", "accent"))
        self.btn_import_pack.clicked.connect(self._open_thumbnail_import_dialog)
        thumbs_bar.addWidget(self.btn_import_pack)

        self.btn_report = QPushButton()
        self.btn_report.setIcon(fa_icon("file-lines", "warning"))
        self.btn_report.clicked.connect(self._open_report_dialog)
        thumbs_bar.addWidget(self.btn_report)
        thumbs_bar.addStretch()

        thumbs_layout.addLayout(thumbs_bar)

        # Center splitter
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left pane: search + filter + game list
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)

        filter_row = QHBoxLayout()
        self.lbl_search = QLabel()
        filter_row.addWidget(self.lbl_search)
        self.search_edit = QLineEdit()
        self.search_edit.textChanged.connect(self._search_timer.start)
        filter_row.addWidget(self.search_edit, 1)

        self.lbl_filter = QLabel()
        filter_row.addWidget(self.lbl_filter)
        self.filter_combo = SearchableComboBox()
        self.filter_combo.addItem("", "all")
        self.filter_combo.addItem("", "missing")
        self.filter_combo.addItem("", "complete")
        self.filter_combo.addItem("", "not_found")
        self.filter_combo.currentIndexChanged.connect(self._rebuild_games_table)
        filter_row.addWidget(self.filter_combo)
        left_layout.addLayout(filter_row)

        self.games_table = QTableWidget(0, 5)
        self.games_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.games_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.games_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.games_table,
            [230, 56, 56, 62, 170],
            on_sort=self._rebuild_row_by_game_idx,
        )
        self.games_table.itemSelectionChanged.connect(self._on_game_selected)
        self.games_table.cellDoubleClicked.connect(self._on_game_double_clicked)
        left_layout.addWidget(self.games_table, 1)

        self.summary_label = QLabel()
        left_layout.addWidget(self.summary_label)

        self.disk_stats_label = QLabel()
        self.disk_stats_label.setWordWrap(True)
        self.disk_stats_label.setStyleSheet("color: #aaa; font-size: 11px;")
        left_layout.addWidget(self.disk_stats_label)

        splitter.addWidget(left_widget)

        # Right pane: game info + previews + actions
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(0, 0, 0, 0)

        self.info_group = QGroupBox()
        info_form = QFormLayout(self.info_group)

        self.info_name_lbl = QLabel("—")
        self.info_name_lbl.setWordWrap(True)
        self.info_name_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_info_name = QLabel()
        info_form.addRow(self.lbl_info_name, self.info_name_lbl)

        self.info_file_lbl = QLabel("—")
        self.info_file_lbl.setWordWrap(True)
        self.info_file_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_info_file = QLabel()
        info_form.addRow(self.lbl_info_file, self.info_file_lbl)

        self.info_rom_lbl = QLabel("—")
        self.info_rom_lbl.setWordWrap(True)
        self.info_rom_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_info_rom = QLabel()
        info_form.addRow(self.lbl_info_rom, self.info_rom_lbl)

        self.info_thumb_dir_lbl = QLabel("—")
        self.info_thumb_dir_lbl.setWordWrap(True)
        self.info_thumb_dir_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_info_thumb_dir = QLabel()
        info_form.addRow(self.lbl_info_thumb_dir, self.info_thumb_dir_lbl)

        self.info_match_lbl = QLabel("—")
        self.info_match_lbl.setWordWrap(True)
        self.lbl_info_match = QLabel()
        info_form.addRow(self.lbl_info_match, self.info_match_lbl)

        right_layout.addWidget(self.info_group)

        # Previews row
        previews_row = QHBoxLayout()
        self.preview_cards: dict[str, _PreviewCard] = {}
        for t_type in THUMB_TYPES:
            card = _PreviewCard(
                t_type,
                get_thumb_label(t_type),
                self._download_single_type_for_selected,
                on_drop=self._on_card_image_dropped,
            )
            self.preview_cards[t_type] = card
            previews_row.addWidget(card, 1)
        right_layout.addLayout(previews_row)

        # Game action buttons (Row A: per-game actions, destructive right-aligned)
        game_actions = QHBoxLayout()
        self.btn_dl_game_missing = QPushButton()
        self.btn_dl_game_missing.setIcon(fa_icon("download", "success"))
        self.btn_dl_game_missing.clicked.connect(
            lambda: self._download_for_selected_game(overwrite=False)
        )
        game_actions.addWidget(self.btn_dl_game_missing)

        self.btn_manual_match = QPushButton()
        self.btn_manual_match.setIcon(fa_icon("magnifying-glass", "primary"))
        self.btn_manual_match.clicked.connect(self._open_manual_match_dialog)
        self.btn_manual_match.setEnabled(False)
        game_actions.addWidget(self.btn_manual_match)

        self.btn_dl_game_overwrite = QPushButton()
        self.btn_dl_game_overwrite.setIcon(fa_icon("arrows-rotate", "warning"))
        self.btn_dl_game_overwrite.clicked.connect(
            lambda: self._download_for_selected_game(overwrite=True)
        )
        game_actions.addWidget(self.btn_dl_game_overwrite)

        game_actions.addStretch()

        self.btn_reset_match = QPushButton()
        self.btn_reset_match.setIcon(fa_icon("rotate-left", "danger"))
        self.btn_reset_match.clicked.connect(self._reset_manual_match)
        self.btn_reset_match.setVisible(False)
        game_actions.addWidget(self.btn_reset_match)
        right_layout.addLayout(game_actions)
        right_layout.addStretch(1)

        # Row B: Open folders (right-aligned)
        folders_row = QHBoxLayout()
        folders_row.addStretch()
        self.btn_open_folder = QPushButton()
        self.btn_open_folder.setIcon(fa_icon("folder-open", "folder"))
        self.btn_open_folder.clicked.connect(self._open_thumbnails_folder)
        folders_row.addWidget(self.btn_open_folder)
        right_layout.addLayout(folders_row)

        splitter.addWidget(right_widget)
        splitter.setSizes([560, 720])
        thumbs_layout.addWidget(splitter, 1)

        # Bottom progress + log
        progress_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        progress_row.addWidget(self.progress_bar, 1)

        self.status_label = QLabel()
        self.status_label.setMinimumWidth(220)
        progress_row.addWidget(self.status_label)

        self.btn_download_errors = QPushButton()
        self.btn_download_errors.setIcon(fa_icon("triangle-exclamation", "warning"))
        self.btn_download_errors.setVisible(False)
        self.btn_download_errors.clicked.connect(self._show_download_errors_dialog)
        progress_row.addWidget(self.btn_download_errors)

        self.btn_cancel = QPushButton()
        self.btn_cancel.setIcon(fa_icon("ban", "white"))
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.setStyleSheet(
            "QPushButton:enabled { background-color: #8a2c2c; color: #ffffff; font-weight: bold; }"
        )
        self.btn_cancel.clicked.connect(self._cancel_active_worker)
        progress_row.addWidget(self.btn_cancel)
        thumbs_layout.addLayout(progress_row)

        self.log_group = QGroupBox()
        log_layout = QVBoxLayout(self.log_group)
        log_layout.setContentsMargins(6, 4, 6, 6)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(130)
        log_layout.addWidget(self.log_view)
        thumbs_layout.addWidget(self.log_group)

        self.mode_tabs.addTab(thumbs_tab, fa_icon("images", "primary"), tr("Эскизы (Thumbnails)"))

        # Tab 1: Multi-platform Overlays workspace
        self.overlay_panel = OverlayPanel(
            self.config, self.client, self.ss_client, parent=self
        )
        self.overlay_panel.disk_stats_requested.connect(
            lambda: self._open_disk_stats_dialog(initial_tab=1)
        )
        self.mode_tabs.addTab(self.overlay_panel, fa_icon("tv", "accent"), tr("Оверлеи (GameBezels)"))

        # Tab 2: Shaders workspace
        self.shader_panel = ShaderPanel(self.config, parent=self)
        self.mode_tabs.addTab(self.shader_panel, fa_icon("wand-magic-sparkles", "warning"), tr("Шейдеры"))

        # Tab 3: Playlist Manager workspace
        self.playlist_panel = PlaylistPanel(self.config, parent=self)
        self.playlist_panel.playlists_modified.connect(self.reload_playlists)
        self.mode_tabs.addTab(self.playlist_panel, fa_icon("list-ul", "success"), tr("Плейлисты"))

        # Tab 4: Controls Remap workspace
        self.remap_panel = RemapPanel(self.config, parent=self)
        self.mode_tabs.addTab(self.remap_panel, fa_icon("gamepad", "accent"), tr("Управление"))

        # Tab 5: Cheats Manager workspace
        self.cheat_panel = CheatPanel(self.config, parent=self)
        self.mode_tabs.addTab(self.cheat_panel, fa_icon("bolt", "warning"), tr("Читы"))

        # Tab 6: RetroArch Status dashboard
        self.status_panel = StatusPanel(self)
        self.status_panel.action_requested.connect(self._open_status_finding)
        self.mode_tabs.addTab(self.status_panel, fa_icon("heart-pulse", "success"), tr("Состояние RetroArch"))

        self.mode_tabs.currentChanged.connect(self._on_mode_tab_changed)

        self.retranslate_ui()
        self._refresh_profile_combo()
        self._update_game_action_buttons(False)
        self.apply_ui_mode()

    def _update_ui_mode_button(self) -> None:
        is_pro = (self.config.ui_mode or "pro").strip().lower() == "pro"
        self.btn_ui_mode.blockSignals(True)
        self.btn_ui_mode.setChecked(is_pro)
        self.btn_ui_mode.blockSignals(False)
        if is_pro:
            self.btn_ui_mode.setIcon(fa_icon("toggle-on", "accent"))
            self.btn_ui_mode.setText(tr("Режим: Pro"))
            self.btn_ui_mode.setToolTip(
                tr("Нажмите, чтобы переключиться в упрощённый режим (Simple)")
            )
        else:
            self.btn_ui_mode.setIcon(fa_icon("toggle-off", "muted"))
            self.btn_ui_mode.setText(tr("Режим: Простой"))
            self.btn_ui_mode.setToolTip(
                tr("Нажмите, чтобы включить расширенный режим (Pro) со всеми инструментами")
            )

    def apply_ui_mode(self) -> None:
        """Apply Simple vs Pro interface visibility across tabs, toolbar, and panels."""
        mode = (self.config.ui_mode or "pro").strip().lower()
        is_pro = mode == "pro"
        self._update_ui_mode_button()

        # Top bar & Tools menu (Backup & Check BIOS stay visible in Simple)
        self.btn_cleanup.setVisible(is_pro)
        self.act_ra_config.setVisible(is_pro)
        self.act_profiles.setText(
            tr("Профили устройств и перенос...")
            if is_pro
            else tr("Профили устройств...")
        )
        self.act_optimizer.setVisible(is_pro)
        self.act_history.setVisible(is_pro)

        # Hide Playlists tab completely in Simple mode
        if not is_pro and self.mode_tabs.currentIndex() == 3:
            self.mode_tabs.setCurrentIndex(0)
        self.mode_tabs.setTabVisible(3, is_pro)

        # Tab 0 (Thumbnails) advanced controls
        for w in (
            self.btn_disk_stats,
            self.btn_refresh_index,
            self.btn_report,
            self.btn_dl_game_overwrite,
            self.btn_reset_match,
            self.info_group,
            self.repo_label,
            self.log_group,
        ):
            w.setVisible(is_pro)
        for card in self.preview_cards.values():
            card.meta_label.setVisible(is_pro)

        # Tab 1 (Overlays), Tab 2 (Shaders), Tab 4 (Controls), Tab 5 (Cheats)
        self.overlay_panel.apply_ui_mode(mode)
        self.shader_panel.apply_ui_mode(mode)
        self.remap_panel.apply_ui_mode(mode)
        self.cheat_panel.apply_ui_mode(mode)

    def _on_toggle_ui_mode(self) -> None:
        self.config.ui_mode = "pro" if self.btn_ui_mode.isChecked() else "simple"
        try:
            self.config.save()
        except OSError as exc:
            logger.warning("Failed to save ui_mode: %s", exc)
        self.apply_ui_mode()

    def retranslate_ui(self) -> None:
        self.setWindowTitle(APP_TITLE)
        self.lbl_profile.setText(tr("Профиль:"))
        self.lbl_ra_dir.setText(tr("Папка RetroArch:"))
        self.btn_browse.setText(tr("Обзор..."))
        self.btn_refresh.setText(tr("Обновить"))
        self._update_ra_version_label()
        self.btn_settings.setText(tr("Настройки"))
        self.btn_cleanup.setText(tr("Очистка и ремонт..."))
        self.btn_cleanup.setToolTip(
            tr("Безопасный поиск неиспользуемых файлов (карантин) и ремонт ядер в *.lpl")
        )
        self.btn_bios.setText(tr("Проверка BIOS..."))
        self._update_ui_mode_button()
        self.btn_about.setToolTip(
            tr("О программе, лицензия и проверка обновлений на GitHub")
        )
        self.btn_bios.setToolTip(
            tr("Проверить наличие, регистр имён и MD5-хеши BIOS-файлов в папке system/")
        )
        self.btn_tools.setText(tr("Инструменты ▾"))
        is_pro = (self.config.ui_mode or "pro").strip().lower() == "pro"
        self.act_profiles.setText(
            tr("Профили устройств и перенос...")
            if is_pro
            else tr("Профили устройств...")
        )
        self.btn_mtp_sync.setText(tr("MTP (Pull / Push)"))
        self.btn_mtp_sync.setToolTip(
            tr("Синхронизация активного MTP-профиля с Nintendo Switch по USB")
        )
        self._update_mtp_button_visibility()
        self.act_ra_config.setText(tr("Редактор конфигурации RetroArch..."))
        self.act_saves.setText(tr("Сохранения и синхронизация..."))
        self.act_backup.setText(tr("Бэкап (7z)..."))
        self.act_backup.setToolTip(
            tr("Упаковать сохранения, конфиги и плейлисты в архив .7z")
        )
        self.act_optimizer.setText(tr("Оптимизация места (PNG / CHD)..."))
        self.act_history.setText(tr("История операций..."))
        self.btn_profiles.setToolTip(
            tr("Управление профилями устройств (добавить / изменить / переключить)")
        )
        if self.profile_combo.count() > 0 and self.profile_combo.itemData(0) is None:
            self.profile_combo.setItemText(0, tr("(Вручную)"))
        manage_idx = self.profile_combo.findData("__manage_profiles__")
        if manage_idx >= 0:
            self.profile_combo.setItemText(manage_idx, tr("Настроить / добавить профиль..."))

        self.btn_dl_playlist.setText(tr("Скачать недостающие (плейлист)"))
        self.btn_dl_all.setText(tr("Скачать недостающие (все плейлисты)"))
        self._update_report_button_label()
        self.btn_disk_stats.setText(tr("Статистика диска..."))
        self.btn_disk_stats.setToolTip(
            tr("Показать объём на диске по каждому плейлисту и итого для эскизов и оверлеев")
        )

        self.lbl_playlist.setText(tr("Плейлист:"))
        self.btn_refresh_index.setText(tr("Обновить индекс"))
        self.btn_import_pack.setText(tr("Импорт из пака..."))
        self.btn_import_pack.setToolTip(
            tr("Импортировать подходящие PNG-эскизы из локальной папки или ZIP-архива libretro-thumbnails")
        )
        self.lbl_search.setText(tr("Поиск:"))
        self.search_edit.setPlaceholderText(tr("Поиск игры..."))
        self.lbl_filter.setText(tr("Фильтр:"))

        filter_texts = [
            tr("Все игры"),
            tr("Только с недостающими"),
            tr("Все эскизы есть"),
            tr("Не найдены на сервере"),
        ]
        for i, txt in enumerate(filter_texts):
            if i < self.filter_combo.count():
                self.filter_combo.setItemText(i, txt)

        self.games_table.setHorizontalHeaderLabels(
            [tr("Игра"), "Snaps", "Titles", "Boxarts", tr("Совпадение / Статус")]
        )

        self.info_group.setTitle(tr("Информация об игре"))
        self.lbl_info_name.setText(tr("Название:"))
        self.lbl_info_file.setText(tr("Имя файла:"))
        self.lbl_info_rom.setText(tr("Путь к ROM:"))
        self.lbl_info_thumb_dir.setText(tr("Папка эскизов:"))
        self.lbl_info_match.setText(tr("Сопоставление на сервере:"))
        self.btn_manual_match.setText(tr("Подобрать вручную..."))
        self.btn_reset_match.setText(tr("Сбросить выбор"))

        for card in self.preview_cards.values():
            card.retranslate_ui()

        self.btn_dl_game_missing.setText(tr("Скачать недостающие для игры"))
        self.btn_dl_game_overwrite.setText(tr("Перескачать все для игры"))
        self.btn_open_folder.setText(tr("Открыть папку эскизов"))
        self._update_download_errors_button()
        self.btn_cancel.setText(tr("Отменить скачивание"))
        self.log_group.setTitle(tr("Журнал"))

        tab_titles = [
            tr("Эскизы (Thumbnails)"),
            tr("Оверлеи (GameBezels)"),
            tr("Шейдеры"),
            tr("Плейлисты"),
            tr("Управление"),
            tr("Читы"),
            tr("Состояние RetroArch"),
        ]
        for i, txt in enumerate(tab_titles):
            if i < self.mode_tabs.count():
                self.mode_tabs.setTabText(i, txt)
        self.remap_panel.retranslate_ui()
        self.cheat_panel.retranslate_ui()
        self.status_panel.retranslate_ui()

        busy = (self._download_worker is not None and self._download_worker.isRunning()) or (
            self._index_worker is not None and self._index_worker.isRunning()
        )
        if not busy:
            self.status_label.setText(tr("Готово"))

        self._update_playlist_combo_labels()
        self._update_repo_label(self._current_playlist())
        self._rebuild_games_table()

    def _update_report_button_label(self) -> None:
        if self._not_found_report:
            self.btn_report.setText(
                tr("Отчёт по ненайденным ({count})", count=len(self._not_found_report))
            )
        else:
            self.btn_report.setText(tr("Отчёт по ненайденным"))

    def _ensure_mtp_category_pulled(self, category: str, feature_label: str) -> bool:
        """For active MTP profiles, verify that the required category was pulled; warn if not."""
        prof = get_active_profile(self.config)
        if prof is None or prof.connection_type != "mtp" or not prof.retroarch_dir:
            return True
        pulled = load_pulled_categories(Path(prof.retroarch_dir))
        if category.casefold() in pulled:
            return True
        QMessageBox.warning(
            self,
            tr("Данные не загружены по MTP"),
            tr(
                "Раздел «{feature}» недоступен: категория «{cat}» ещё не загружена с MTP-устройства.\n\n"
                "Нажмите «MTP (Pull / Push)», отметьте «{cat}» и выполните Pull.",
                feature=feature_label,
                cat=category,
            ),
        )
        return False

    def _on_mode_tab_changed(self, index: int) -> None:
        if index == 1:
            if not self._ensure_mtp_category_pulled("overlays", tr("Оверлеи (GameBezels)")):
                return
            self.overlay_panel.ensure_scanned()
        elif index == 2:
            if not self._ensure_mtp_category_pulled("shaders", tr("Шейдеры")):
                return
            self.shader_panel.ensure_loaded()
        elif index == 3:
            self.playlist_panel.ensure_loaded()
        elif index == 4:
            if not self._ensure_mtp_category_pulled("config", tr("Управление")):
                return
            self.remap_panel.ensure_loaded()
        elif index == 5:
            if not self._ensure_mtp_category_pulled("cheats", tr("Читы")):
                return
            self.cheat_panel.ensure_loaded()
        elif index == 6:
            self.status_panel.ensure_scanned()

    def _open_status_finding(self, category: str) -> None:
        if self._download_worker is not None and self._download_worker.isRunning():
            return
        if category == "bios":
            self._open_bios_dialog()
            return
        if category == "cleanup":
            self._open_cleanup_dialog()
            return
        tab_by_category = {"thumbnail": 0, "overlay": 1, "shader": 2, "rom": 3, "core": 3}
        if category in tab_by_category:
            self.mode_tabs.setCurrentIndex(tab_by_category[category])

    # ------------------------------------------------------------------
    # Helpers & State Management
    # ------------------------------------------------------------------

    def _enabled_types(self) -> list[str]:
        types: list[str] = []
        if self.chk_snaps.isChecked():
            types.append("Named_Snaps")
        if self.chk_titles.isChecked():
            types.append("Named_Titles")
        if self.chk_boxarts.isChecked():
            types.append("Named_Boxarts")
        return types

    def _save_config_safe(self) -> None:
        try:
            self.config.save()
        except OSError as exc:
            self._append_log("ERROR", tr("Ошибка сохранения конфигурации: {error}", error=exc))
            QMessageBox.warning(
                self,
                tr("Ошибка сохранения"),
                tr("Не удалось сохранить config.json:\n{error}", error=exc),
            )

    def _on_enabled_types_changed(self) -> None:
        enabled = self._enabled_types()
        if enabled:
            self.config.enabled_types = enabled
            self._save_config_safe()
        self._update_playlist_combo_labels()
        self._rebuild_games_table()
        if hasattr(self, "status_panel"):
            self.status_panel.set_scan_context(
                Path(self.config.retroarch_dir) if self.config.is_valid_retroarch_dir() else None,
                self.playlists,
                enabled,
            )
            self.status_panel.clear_results()
            if self.mode_tabs.currentWidget() is self.status_panel:
                self.status_panel.start_scan()

    def _append_log(self, level: str, message: str) -> None:
        self.log_view.appendPlainText(f"[{level}] {message}")
        if level == "ERROR":
            logger.error(message)
        elif level == "WARNING":
            logger.warning(message)
        else:
            logger.info(message)

    def _update_toolbar_dir_state(self) -> None:
        valid_dir = self.config.is_valid_retroarch_dir()
        busy = (self._download_worker is not None and self._download_worker.isRunning()) or (
            self._index_worker is not None and self._index_worker.isRunning()
        )
        has_pl = valid_dir and bool(self.playlists)
        self.btn_cleanup.setEnabled(valid_dir and not busy)
        self.btn_bios.setEnabled(valid_dir and not busy)
        self.btn_tools.setEnabled(not busy)
        self.profile_combo.setEnabled(not busy)
        self.btn_profiles.setEnabled(not busy)
        for act in (
            self.act_saves,
            self.act_backup,
            self.act_optimizer,
        ):
            act.setEnabled(valid_dir and not busy)
        self.btn_dl_playlist.setEnabled(has_pl and not busy)
        self.btn_dl_all.setEnabled(has_pl and not busy)
        self.btn_import_pack.setEnabled(has_pl and valid_dir and not busy)
        self.btn_refresh_index.setEnabled(has_pl and not busy)
        self.btn_report.setEnabled(not busy and (has_pl or bool(self._not_found_report)))
        self.btn_disk_stats.setEnabled(valid_dir and not busy)

    def _set_busy(self, busy: bool, status: str = "") -> None:
        for w in (
            self.retroarch_edit,
            self.btn_dl_playlist,
            self.btn_dl_all,
            self.btn_import_pack,
            self.btn_refresh,
            self.btn_browse,
            self.btn_refresh_index,
            self.btn_settings,
            self.btn_cleanup,
            self.btn_bios,
            self.btn_tools,
            self.profile_combo,
            self.btn_profiles,
            self.btn_report,
            self.btn_disk_stats,
            self.playlist_combo,
            self.playlist_panel,
            self.remap_panel,
            self.cheat_panel,
            self.status_panel,
            self.chk_snaps,
            self.chk_titles,
            self.chk_boxarts,
        ):
            w.setEnabled(not busy)
        self.btn_cancel.setEnabled(busy and self._download_worker is not None)
        if status:
            self.status_label.setText(status)
        if busy:
            self._update_game_action_buttons(False)
        else:
            self._update_toolbar_dir_state()
            self._update_game_action_buttons(self._current_game_selection() is not None)

    def _update_game_action_buttons(self, enabled: bool) -> None:
        busy = (self._download_worker is not None and self._download_worker.isRunning()) or (
            self._index_worker is not None and self._index_worker.isRunning()
        )
        can_act = enabled and not busy and self.config.is_valid_retroarch_dir()
        self.btn_dl_game_missing.setEnabled(can_act)
        self.btn_dl_game_overwrite.setEnabled(can_act)
        self.btn_manual_match.setEnabled(can_act)
        self.btn_reset_match.setEnabled(can_act)
        self.btn_open_folder.setEnabled(
            not busy and self.config.is_valid_retroarch_dir() and self._current_playlist() is not None
        )
        for card in self.preview_cards.values():
            card.download_btn.setEnabled(can_act)
            card.setAcceptDrops(not busy)

    def _current_playlist(self) -> PlaylistInfo | None:
        name = self.playlist_combo.currentData()
        if not name:
            return None
        return self.playlists_by_name.get(name)

    def _current_game_selection(self) -> tuple[PlaylistInfo, int, GameEntry] | None:
        pl = self._current_playlist()
        if not pl:
            return None
        row = self.games_table.currentRow()
        if row < 0:
            return None
        item = self.games_table.item(row, 0)
        if not item:
            return None
        game_idx = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(game_idx, int) or not (0 <= game_idx < len(pl.games)):
            return None
        return pl, game_idx, pl.games[game_idx]

    def _rebuild_row_by_game_idx(self, _perm: list[int]) -> None:
        self._row_by_game_idx.clear()
        for row in range(self.games_table.rowCount()):
            it = self.games_table.item(row, 0)
            if it is not None:
                data = it.data(Qt.ItemDataRole.UserRole)
                if isinstance(data, int):
                    self._row_by_game_idx[data] = row

    # ------------------------------------------------------------------
    # Playlist Loading & Display
    # ------------------------------------------------------------------

    def _browse_retroarch(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, tr("Выберите корневую папку RetroArch"), self.retroarch_edit.text()
        )
        if chosen:
            self.retroarch_edit.setText(chosen)
            self._on_retroarch_path_edited()

    def _on_retroarch_path_edited(self) -> None:
        active_prof = get_active_profile(self.config)
        if active_prof is not None and active_prof.connection_type == "mtp":
            if active_prof.mtp_device and active_prof.mtp_storage and is_mtp_supported():
                self._start_mtp_quick_pull(active_prof)
            else:
                self.reload_playlists()
            return
        new_dir = self.retroarch_edit.text().strip()
        if new_dir != self.config.retroarch_dir:
            self.config.retroarch_dir = new_dir
            if self.config.active_profile:
                self.config.active_profile = ""
                self._refresh_profile_combo()
            self._save_config_safe()
        self.reload_playlists()

    def reload_playlists(self) -> None:
        """Scan playlists directory and local thumbnails."""
        self._start_ra_version_detect()
        prev_name = self.playlist_combo.currentData()
        self._cancel_match_worker()
        self._thumb_stats_gen += 1
        self._row_by_game_idx.clear()
        self._not_found_keys.clear()
        self._not_found_report.clear()
        self._update_report_button_label()
        self.playlists.clear()
        self.playlists_by_name.clear()
        self._thumb_disk_stats.clear()
        self._local_preview_cache.clear()

        if not self.config.is_valid_retroarch_dir():
            self.playlist_combo.blockSignals(True)
            self.playlist_combo.clear()
            self.playlist_combo.blockSignals(False)
            self.repo_label.setText(tr("Репозиторий: —"))
            self.games_table.setRowCount(0)
            self.summary_label.setText(tr("Папка RetroArch не выбрана или не найдена"))
            self.disk_stats_label.setText(tr("Место на диске: —"))
            self._clear_right_pane()
            self._update_toolbar_dir_state()
            self.overlay_panel.set_playlists([], trigger_scan=False)
            self.shader_panel.reset_for_new_dir(
                refresh_if_visible=(self.mode_tabs.currentIndex() == 2)
            )
            self.playlist_panel.reset_for_new_dir()
            self.remap_panel.set_playlists([])
            self.remap_panel.reset_for_new_dir()
            self.cheat_panel.set_playlists([])
            self.cheat_panel.reset_for_new_dir()
            self.status_panel.set_scan_context(None, [], [])
            self.status_panel.clear_results()
            return

        playlists_dir = self.config.playlists_dir
        thumbs_dir = self.config.thumbnails_dir

        if not playlists_dir.is_dir():
            self._append_log("WARNING", tr("Папка плейлистов не найдена: {path}", path=playlists_dir))
            self.playlist_combo.blockSignals(True)
            self.playlist_combo.clear()
            self.playlist_combo.blockSignals(False)
            self.repo_label.setText(tr("Репозиторий: —"))
            self.games_table.setRowCount(0)
            self.summary_label.setText(tr("Папка плейлистов не найдена"))
            self.disk_stats_label.setText(tr("Место на диске: —"))
            self._clear_right_pane()
            self._update_toolbar_dir_state()
            self.overlay_panel.set_playlists([], trigger_scan=False)
            self.shader_panel.reset_for_new_dir(
                refresh_if_visible=(self.mode_tabs.currentIndex() == 2)
            )
            self.playlist_panel.set_playlists([])
            self.remap_panel.set_playlists([])
            self.remap_panel.reset_for_new_dir()
            self.cheat_panel.set_playlists([])
            self.cheat_panel.reset_for_new_dir()
            self.status_panel.set_scan_context(None, [], [])
            self.status_panel.clear_results()
            return

        lpl_files = discover_playlists(playlists_dir)
        for lpl_path in lpl_files:
            try:
                games = parse_playlist(lpl_path)
            except Exception as exc:
                self._append_log(
                    "ERROR",
                    tr("Ошибка чтения {name}: {error}", name=lpl_path.name, error=exc),
                )
                continue
            pl_name = lpl_path.stem
            statuses, stats = check_playlist_thumbnails_with_stats(thumbs_dir, pl_name, games)
            self._thumb_disk_stats[pl_name] = stats
            repo_name = self.client.resolve_repo_name(
                pl_name, self.config.repo_overrides, allow_network=False
            )

            pl_info = PlaylistInfo(
                name=pl_name,
                file_path=lpl_path,
                games=games,
                statuses=statuses,
                repo_name=repo_name,
            )
            self.playlists.append(pl_info)
            self.playlists_by_name[pl_name] = pl_info

        self._refresh_playlist_combo_labels(select_name=prev_name)
        self._update_toolbar_dir_state()
        self.overlay_panel.set_playlists(
            self.playlists, trigger_scan=(self.mode_tabs.currentIndex() == 1)
        )
        self.shader_panel.reset_for_new_dir(
            refresh_if_visible=(self.mode_tabs.currentIndex() == 2)
        )
        self.playlist_panel.set_playlists(self.playlists)
        self.remap_panel.set_playlists(self.playlists)
        self.remap_panel.reset_for_new_dir(
            refresh_if_visible=(self.mode_tabs.currentIndex() == 4)
        )
        self.cheat_panel.set_playlists(self.playlists)
        self.cheat_panel.reset_for_new_dir(
            refresh_if_visible=(self.mode_tabs.currentIndex() == 5)
        )
        self.status_panel.set_scan_context(
            Path(self.config.retroarch_dir), self.playlists, self._enabled_types()
        )
        self.status_panel.clear_results()
        if self.mode_tabs.currentWidget() is self.status_panel:
            self.status_panel.start_scan()
        self._append_log(
            "INFO",
            tr("Загружено плейлистов: {count} из {path}", count=len(self.playlists), path=playlists_dir),
        )

    def _update_playlist_combo_labels(self) -> None:
        """Update playlist dropdown item labels in place without triggering a reload."""
        enabled = self._enabled_types()
        for i in range(self.playlist_combo.count()):
            pl_name = self.playlist_combo.itemData(i)
            pl = self.playlists_by_name.get(pl_name)
            if not pl:
                continue
            total = len(pl.games)
            missing_games = sum(
                1 for idx in range(total) if pl.statuses[idx].missing_types(enabled)
            )
            self.playlist_combo.setItemText(
                i,
                tr("{name} — не хватает: {missing} / {total}", name=pl.name, missing=missing_games, total=total),
            )

    def _refresh_playlist_combo_labels(self, select_name: str | None = None) -> None:
        current_target = select_name or self.playlist_combo.currentData()
        enabled = self._enabled_types()
        self.playlist_combo.blockSignals(True)
        self.playlist_combo.clear()
        selected_idx = 0
        for i, pl in enumerate(self.playlists):
            total = len(pl.games)
            missing_games = sum(
                1 for idx in range(total) if pl.statuses[idx].missing_types(enabled)
            )
            text = tr(
                "{name} — не хватает: {missing} / {total}",
                name=pl.name,
                missing=missing_games,
                total=total,
            )
            self.playlist_combo.addItem(text, pl.name)
            if pl.name == current_target:
                selected_idx = i
        if self.playlists:
            self.playlist_combo.setCurrentIndex(selected_idx)
        self.playlist_combo.blockSignals(False)
        self._on_playlist_changed()

    def _update_repo_label(self, pl: PlaylistInfo | None) -> None:
        if not pl:
            self.repo_label.setText(tr("Репозиторий: —"))
            return
        if not pl.repo_name:
            pl.repo_name = self.client.resolve_repo_name(
                pl.name, self.config.repo_overrides, allow_network=False
            )
        if pl.repo_name:
            if pl.repo_name not in self._matchers and self.client.has_cached_index(pl.repo_name):
                try:
                    idx = self.client.get_repo_index(pl.repo_name)
                    self._matchers[pl.repo_name] = GameMatcher(idx)
                except Exception:
                    pass
            state_note = (
                tr("(индекс в кэше)")
                if pl.repo_name in self._matchers
                else tr("(индекс не загружен)")
            )
            self.repo_label.setText(
                tr("Репозиторий: {repo} {state}", repo=pl.repo_name, state=state_note)
            )
        else:
            self.repo_label.setText(
                tr("Репозиторий: не задан (настраивается в Настройках)")
            )

    def _on_playlist_changed(self) -> None:
        pl = self._current_playlist()
        if not pl:
            self.repo_label.setText(tr("Репозиторий: —"))
            self.games_table.setRowCount(0)
            self._clear_right_pane()
            self._update_disk_stats_label(None)
            return

        self._update_repo_label(pl)
        self._rebuild_games_table()

    def _compute_match_summary(
        self, pl: PlaylistInfo, game_idx: int, allow_fuzzy: bool = False
    ) -> tuple[str, str, bool]:
        """Return (short_status_text, detailed_text, needs_fuzzy) for a game row."""
        game = pl.games[game_idx]
        manual = self.config.get_manual_match(pl.name, game.label)
        if manual:
            manual_repo, manual_remote = parse_manual_match(manual, pl.repo_name)
            esc_remote = escape_html(manual_remote)
            if manual_repo and pl.repo_name and manual_repo != pl.repo_name:
                esc_repo = escape_html(manual_repo)
                return (
                    tr("Ручной ({repo}): {name}", repo=manual_repo, name=manual_remote),
                    tr("<b>{name}</b> (ручной выбор из {repo})", name=esc_remote, repo=esc_repo),
                    False,
                )
            return (
                tr("Ручной: {name}", name=manual_remote),
                tr("<b>{name}</b> (ручной выбор)", name=esc_remote),
                False,
            )

        if (pl.name, game_idx) in self._not_found_keys:
            return (
                tr("Не найдено на сервере"),
                tr("Не найдено на сервере (можно подобрать вручную)"),
                False,
            )

        matcher = self._matchers.get(pl.repo_name or "")
        if matcher is None:
            return tr("Индекс не загружен"), tr("Индекс репозитория ещё не загружен"), False

        enabled = self._enabled_types() or list(THUMB_TYPES)
        cands = matcher.match(game, required_types=enabled, top_n=1, allow_fuzzy=allow_fuzzy)
        if not cands:
            if not allow_fuzzy and not matcher.has_cached_full_match(game, enabled, top_n=1):
                return tr("Поиск..."), tr("Идёт подбор совпадения..."), True
            return tr("Нет совпадений"), tr("Нет подходящих совпадений"), False
        best = cands[0]
        if best.score >= self.config.fuzzy_threshold:
            return (
                f"{best.score:.0%}: {best.remote_name}",
                f"<b>{escape_html(best.remote_name)}</b> ({escape_html(best.reason)}, {best.score:.0%})",
                False,
            )
        return (
            tr("Низкое ({score:.0%})", score=best.score),
            tr(
                "Лучший кандидат ниже порога: {name} ({score:.0%})",
                name=best.remote_name,
                score=best.score,
            ),
            False,
        )

    def _update_summary_label(self, pl: PlaylistInfo) -> None:
        enabled = self._enabled_types()
        total = len(pl.games)
        missing_count = sum(
            1 for idx in range(total) if pl.statuses[idx].missing_types(enabled)
        )
        complete_count = total - missing_count
        self.summary_label.setText(
            tr(
                "Всего игр: {total} | Полных: {complete} | Не хватает: {missing} | Показано: {shown}",
                total=total,
                complete=complete_count,
                missing=missing_count,
                shown=self.games_table.rowCount(),
            )
        )
        self._update_disk_stats_label(pl)

    def _update_disk_stats_label(self, pl: PlaylistInfo | None) -> None:
        all_bytes = sum(s.total_bytes for s in self._thumb_disk_stats.values())
        if pl is None:
            self.disk_stats_label.setText(
                tr("Место на диске (всего): {size}", size=format_bytes(all_bytes))
                if self._thumb_disk_stats
                else tr("Место на диске: —")
            )
            return
        st = self._thumb_disk_stats.get(pl.name) or PlaylistThumbDiskStats(pl.name)
        self.disk_stats_label.setText(
            tr(
                "Место: {total} (Snaps: {snaps} • Titles: {titles} • Boxarts: {boxarts}) | Все плейлисты: {all_total}",
                total=format_bytes(st.total_bytes),
                snaps=format_bytes(st.snaps_bytes),
                titles=format_bytes(st.titles_bytes),
                boxarts=format_bytes(st.boxarts_bytes),
                all_total=format_bytes(all_bytes),
            )
        )

    def _refresh_thumb_disk_stats_async(self, playlist_names: list[str]) -> None:
        if self._stopping or not playlist_names or not self.config.is_valid_retroarch_dir():
            return
        self._thumb_stats_gen += 1
        gen = self._thumb_stats_gen
        if self._thumb_stats_worker and self._thumb_stats_worker.isRunning():
            stop_worker_safely(self._thumb_stats_worker, 1000)
            self._thumb_stats_worker = None
        worker = _ThumbDiskStatsWorker(
            gen, self.config.thumbnails_dir, playlist_names, parent=self
        )
        worker.finished_stats.connect(self._on_thumb_disk_stats_ready)
        worker.finished.connect(self._on_thumb_stats_thread_finished)
        worker.finished.connect(worker.deleteLater)
        self._thumb_stats_worker = worker
        worker.start()

    def _on_thumb_stats_thread_finished(self) -> None:
        if self.sender() is self._thumb_stats_worker:
            self._thumb_stats_worker = None

    def _on_thumb_disk_stats_ready(self, gen: int, stats_map: object) -> None:
        if self._stopping or gen != self._thumb_stats_gen:
            return
        if isinstance(stats_map, dict):
            self._thumb_disk_stats.update(stats_map)
        self._update_disk_stats_label(self._current_playlist())

    def _update_game_row(
        self, pl: PlaylistInfo, game_idx: int, refresh_summary: bool = True
    ) -> None:
        """Update badges, match text, and tint for a single visible row without rebuilding the table."""
        row = self._row_by_game_idx.get(game_idx)
        if row is not None and 0 <= row < self.games_table.rowCount():
            enabled = self._enabled_types()
            status = pl.statuses[game_idx]
            is_missing = bool(status.missing_types(enabled))
            is_not_found = (pl.name, game_idx) in self._not_found_keys

            green = QColor(90, 200, 120)
            red = QColor(225, 95, 95)
            tint_missing = QColor(80, 45, 45, 55)
            tint_not_found = QColor(110, 80, 30, 75)

            for col, flag in enumerate((status.snaps, status.titles, status.boxarts), start=1):
                badge = self.games_table.item(row, col)
                if badge is None:
                    badge = QTableWidgetItem()
                    badge.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.games_table.setItem(row, col, badge)
                badge.setText("✓" if flag else "✗")
                badge.setForeground(green if flag else red)

            short_match, _, _ = self._compute_match_summary(pl, game_idx, allow_fuzzy=False)
            match_item = self.games_table.item(row, 4)
            if match_item is None:
                match_item = QTableWidgetItem()
                self.games_table.setItem(row, 4, match_item)
            match_item.setText(short_match)

            row_bg: QColor | QBrush = (
                tint_not_found
                if is_not_found
                else (tint_missing if is_missing else QBrush())
            )
            for col in range(5):
                cell = self.games_table.item(row, col)
                if cell is not None:
                    cell.setBackground(row_bg)

        if refresh_summary:
            self._update_summary_label(pl)

    def _cancel_match_worker(self) -> None:
        self._match_generation += 1
        self._pending_match_job = None
        if self._match_worker and self._match_worker.isRunning():
            self._match_worker.cancel()

    def _start_or_queue_match_worker(
        self,
        generation: int,
        playlist_name: str,
        matcher: GameMatcher,
        items: list[tuple[int, GameEntry]],
        required_types: tuple[str, ...],
    ) -> None:
        job = (generation, playlist_name, matcher, items, required_types)
        if self._match_worker and self._match_worker.isRunning():
            self._pending_match_job = job
            self._match_worker.cancel()
            return
        self._launch_match_worker(job)

    def _launch_match_worker(
        self,
        job: tuple[int, str, GameMatcher, list[tuple[int, GameEntry]], tuple[str, ...]],
    ) -> None:
        if self._stopping:
            return
        generation, playlist_name, matcher, items, required_types = job
        worker = MatchWorker(
            generation=generation,
            playlist_name=playlist_name,
            matcher=matcher,
            items=items,
            required_types=required_types,
            parent=self,
        )
        worker.batch_ready.connect(self._on_match_batch_ready)
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(self._on_match_worker_finished)
        self._match_worker = worker
        worker.start()

    def _on_match_worker_finished(self) -> None:
        if self.sender() is self._match_worker:
            self._match_worker = None
        if self._stopping:
            return
        if self._pending_match_job is not None:
            job = self._pending_match_job
            self._pending_match_job = None
            if job[0] == self._match_generation:
                self._launch_match_worker(job)

    def _on_match_batch_ready(
        self, generation: int, playlist_name: str, updated_indices: object
    ) -> None:
        if self._stopping or generation != self._match_generation:
            return
        pl = self._current_playlist()
        if not pl or pl.name != playlist_name or not isinstance(updated_indices, list):
            return
        sel = self._current_game_selection()
        selected_idx = sel[1] if sel and sel[0].name == playlist_name else None

        for g_idx in updated_indices:
            if not (0 <= g_idx < len(pl.games)):
                continue
            short_match, detailed_match, _ = self._compute_match_summary(
                pl, g_idx, allow_fuzzy=False
            )
            row = self._row_by_game_idx.get(g_idx)
            if row is not None and 0 <= row < self.games_table.rowCount():
                item = self.games_table.item(row, 4)
                if item is not None:
                    item.setText(short_match)
            if selected_idx is not None and g_idx == selected_idx:
                self.info_match_lbl.setText(detailed_match)

    def _rebuild_games_table(self) -> None:
        pl = self._current_playlist()
        if not pl:
            self._cancel_match_worker()
            self._row_by_game_idx.clear()
            self.games_table.blockSignals(True)
            self.games_table.setRowCount(0)
            self.games_table.blockSignals(False)
            if self.config.is_valid_retroarch_dir():
                self.summary_label.setText(
                    tr("Всего игр: {total} | Полных: {complete} | Не хватает: {missing}", total=0, complete=0, missing=0)
                )
            else:
                self.summary_label.setText(tr("Папка RetroArch не выбрана или не найдена"))
            self._update_disk_stats_label(None)
            self._clear_right_pane()
            return

        enabled = self._enabled_types()
        query = self.search_edit.text().strip().casefold()
        mode = self.filter_combo.currentData() or "all"

        total = len(pl.games)
        complete_count = 0
        missing_count = 0
        visible_indices: list[int] = []

        for idx, game in enumerate(pl.games):
            status = pl.statuses[idx]
            has_missing = bool(status.missing_types(enabled))
            if has_missing:
                missing_count += 1
            else:
                complete_count += 1

            if query and query not in game.label.casefold() and query not in game.path.casefold():
                continue
            if mode == "missing" and not has_missing:
                continue
            if mode == "complete" and has_missing:
                continue
            if mode == "not_found" and (pl.name, idx) not in self._not_found_keys:
                continue
            visible_indices.append(idx)

        self.summary_label.setText(
            tr(
                "Всего игр: {total} | Полных: {complete} | Не хватает: {missing} | Показано: {shown}",
                total=total,
                complete=complete_count,
                missing=missing_count,
                shown=len(visible_indices),
            )
        )
        self._update_disk_stats_label(pl)

        prev_sel = self._current_game_selection()
        prev_idx = prev_sel[1] if prev_sel and prev_sel[0].name == pl.name else None

        self._row_by_game_idx.clear()
        fuzzy_queue: list[tuple[int, GameEntry]] = []
        row_to_select = 0 if visible_indices else -1

        green = QColor(90, 200, 120)
        red = QColor(225, 95, 95)
        tint_missing = QColor(80, 45, 45, 55)
        tint_not_found = QColor(110, 80, 30, 75)

        self.games_table.blockSignals(True)
        self.games_table.setUpdatesEnabled(False)
        try:
            self.games_table.setRowCount(len(visible_indices))
            for row, game_idx in enumerate(visible_indices):
                self._row_by_game_idx[game_idx] = row
                game = pl.games[game_idx]
                status = pl.statuses[game_idx]
                is_missing = bool(status.missing_types(enabled))
                is_not_found = (pl.name, game_idx) in self._not_found_keys

                name_item = QTableWidgetItem(game.label)
                name_item.setData(Qt.ItemDataRole.UserRole, game_idx)
                self.games_table.setItem(row, 0, name_item)

                for col, flag in enumerate((status.snaps, status.titles, status.boxarts), start=1):
                    badge = QTableWidgetItem("✓" if flag else "✗")
                    badge.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    badge.setForeground(green if flag else red)
                    self.games_table.setItem(row, col, badge)

                short_match, _, needs_fuzzy = self._compute_match_summary(
                    pl, game_idx, allow_fuzzy=False
                )
                if needs_fuzzy:
                    fuzzy_queue.append((game_idx, game))
                match_item = QTableWidgetItem(short_match)
                self.games_table.setItem(row, 4, match_item)

                row_bg = tint_not_found if is_not_found else (tint_missing if is_missing else None)
                if row_bg is not None:
                    for col in range(5):
                        self.games_table.item(row, col).setBackground(row_bg)

                if prev_idx is not None and game_idx == prev_idx:
                    row_to_select = row
        finally:
            self.games_table.setUpdatesEnabled(True)
            self.games_table.blockSignals(False)

        matcher = self._matchers.get(pl.repo_name or "")
        if fuzzy_queue and matcher is not None:
            if prev_idx is not None:
                for pos, (g_idx, _) in enumerate(fuzzy_queue):
                    if g_idx == prev_idx:
                        if pos > 0:
                            fuzzy_queue.insert(0, fuzzy_queue.pop(pos))
                        break
            self._match_generation += 1
            self._pending_match_job = None
            req_types = tuple(enabled or list(THUMB_TYPES))
            self._start_or_queue_match_worker(
                self._match_generation, pl.name, matcher, fuzzy_queue, req_types
            )
        else:
            self._cancel_match_worker()

        if row_to_select >= 0:
            self.games_table.blockSignals(True)
            self.games_table.selectRow(row_to_select)
            self.games_table.blockSignals(False)
            self._on_game_selected()
        else:
            self._clear_right_pane()

    def _clear_right_pane(self) -> None:
        self._preview_generation += 1
        self._pending_preview_job = None
        self.info_name_lbl.setText("—")
        self.info_file_lbl.setText("—")
        self.info_rom_lbl.setText("—")
        self.info_thumb_dir_lbl.setText("—")
        self.info_match_lbl.setText("—")
        self.btn_reset_match.setVisible(False)
        for card in self.preview_cards.values():
            card.set_loaded_image(None, 0.0)
        self._update_game_action_buttons(False)

    def _request_local_previews(self, pl: PlaylistInfo, game_idx: int) -> None:
        self._preview_generation += 1
        gen = self._preview_generation
        status = pl.statuses[game_idx]
        to_load: list[tuple[str, Path]] = []

        for t_type, card in self.preview_cards.items():
            if not status.has(t_type):
                card.set_loaded_image(None, 0.0)
                continue
            path = status.path_for(t_type)
            key = str(path)
            cached = self._local_preview_cache.get(key)
            if cached is not None:
                self._local_preview_cache.move_to_end(key)
                img, size_kb = cached
                card.set_loaded_image(img, size_kb)
            else:
                card.set_loading()
                to_load.append((t_type, path))

        if not to_load:
            self._pending_preview_job = None
            return

        job = (gen, to_load)
        if self._preview_worker and self._preview_worker.isRunning():
            self._pending_preview_job = job
            return
        self._launch_preview_worker(job)

    def _launch_preview_worker(self, job: tuple[int, list[tuple[str, Path]]]) -> None:
        gen, to_load = job
        worker = LocalPreviewWorker(gen, to_load, parent=self)
        worker.loaded.connect(self._on_local_preview_loaded)
        worker.finished.connect(self._on_preview_worker_finished)
        worker.finished.connect(worker.deleteLater)
        self._preview_worker = worker
        worker.start()

    def _on_preview_worker_finished(self) -> None:
        if self.sender() is self._preview_worker:
            self._preview_worker = None
        if self._stopping:
            return
        if self._pending_preview_job is not None:
            job = self._pending_preview_job
            self._pending_preview_job = None
            if job[0] == self._preview_generation:
                self._launch_preview_worker(job)

    def _on_local_preview_loaded(self, generation: int, results: object) -> None:
        if not isinstance(results, list):
            return
        for t_type, path, img, size_kb in results:
            if isinstance(img, QImage) and not img.isNull():
                key = str(path)
                self._local_preview_cache[key] = (img, float(size_kb))
                self._local_preview_cache.move_to_end(key)
                while len(self._local_preview_cache) > MAX_LOCAL_PREVIEW_CACHE:
                    self._local_preview_cache.popitem(last=False)

        if generation != self._preview_generation:
            return
        for t_type, _path, img, size_kb in results:
            card = self.preview_cards.get(t_type)
            if card is not None:
                card.set_loaded_image(img, float(size_kb))

    def _on_game_selected(self) -> None:
        sel = self._current_game_selection()
        if not sel:
            self._clear_right_pane()
            return
        pl, game_idx, game = sel

        self.info_name_lbl.setText(game.label)
        self.info_file_lbl.setText(f"{game.sanitized_name}.png")
        self.info_rom_lbl.setText(game.path or "—")
        self.info_thumb_dir_lbl.setText(str(self.config.thumbnails_dir / pl.name))

        _, detailed_match, _ = self._compute_match_summary(pl, game_idx, allow_fuzzy=False)
        self.info_match_lbl.setText(detailed_match)
        has_manual = self.config.get_manual_match(pl.name, game.label) is not None
        self.btn_reset_match.setVisible(has_manual)

        self._request_local_previews(pl, game_idx)
        self._update_game_action_buttons(True)

    # ------------------------------------------------------------------
    # Indexing & Manual Match
    # ------------------------------------------------------------------

    def _mark_game_resolved(self, pl_name: str, game_idx: int) -> None:
        key = (pl_name, game_idx)
        self._not_found_keys.discard(key)
        self._not_found_report = [
            e for e in self._not_found_report if (e.playlist_name, e.game_index) != key
        ]
        self._update_report_button_label()

    def _refresh_current_repo_index(self) -> None:
        pl = self._current_playlist()
        if not pl:
            return
        repo_name = pl.repo_name or self.client.resolve_repo_name(
            pl.name, self.config.repo_overrides, allow_network=False
        )
        if not repo_name:
            QMessageBox.warning(
                self,
                tr("Репозиторий не задан"),
                tr(
                    "Для плейлиста '{name}' не задан репозиторий libretro-thumbnails.\nВы можете добавить сопоставление в Настройках.",
                    name=pl.name,
                ),
            )
            return
        pl.repo_name = repo_name
        self._start_index_worker(repo_name, force_refresh=True)

    def _start_index_worker(self, repo_name: str, force_refresh: bool) -> None:
        if self._stopping or (self._index_worker and self._index_worker.isRunning()):
            return
        worker = IndexWorker(
            self.client, repo_name, force_refresh=force_refresh, parent=self
        )
        worker.finished_index.connect(self._on_index_loaded)
        worker.error_occurred.connect(self._on_index_error)
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(self._on_index_thread_finished)
        self._index_worker = worker
        self._set_busy(True, tr("Загрузка индекса {repo}...", repo=repo_name))
        worker.start()

    def _on_index_thread_finished(self) -> None:
        if self.sender() is self._index_worker:
            self._index_worker = None

    def _on_index_loaded(self, repo_name: str, index: RepoIndex) -> None:
        if self._stopping:
            return
        self._matchers[repo_name] = GameMatcher(index)
        self._append_log(
            "INFO",
            tr("Индекс {repo} загружен ({count} записей).", repo=repo_name, count=len(index.all_names)),
        )
        self._set_busy(False, tr("Готово"))
        self._on_playlist_changed()

        if self._pending_match_after_index:
            pl_name, game_idx = self._pending_match_after_index
            self._pending_match_after_index = None
            self._jump_to_game(pl_name, game_idx)
            self._open_manual_match_dialog()

    def _on_index_error(self, repo_name: str, message: str) -> None:
        if self._stopping:
            return
        self._pending_match_after_index = None
        self._append_log(
            "ERROR",
            tr("Ошибка загрузки индекса {repo}: {error}", repo=repo_name, error=message),
        )
        self._set_busy(False, tr("Ошибка загрузки индекса"))
        QMessageBox.warning(
            self,
            tr("Ошибка загрузки индекса"),
            tr("Не удалось загрузить индекс для {repo}:\n{error}", repo=repo_name, error=message),
        )

    def _on_game_double_clicked(self, row: int, _column: int) -> None:
        """Select the activated game and open its manual thumbnail matcher."""
        if row < 0 or row >= self.games_table.rowCount():
            return
        self.games_table.selectRow(row)
        self._open_manual_match_dialog()

    def _open_manual_match_dialog(self) -> None:
        sel = self._current_game_selection()
        if not sel:
            return
        pl, game_idx, game = sel
        default_repo = pl.repo_name or self.client.resolve_repo_name(
            pl.name, self.config.repo_overrides, allow_network=False
        )
        if default_repo and not pl.repo_name:
            pl.repo_name = default_repo

        manual_raw = self.config.get_manual_match(pl.name, game.label)
        initial_repo, initial_name = (
            parse_manual_match(manual_raw, default_repo)
            if manual_raw
            else (default_repo, None)
        )
        target_repo = initial_repo or default_repo
        matcher = self._matchers.get(target_repo) if target_repo else None
        if target_repo and matcher is None:
            self._pending_match_after_index = (pl.name, game_idx)
            self._start_index_worker(target_repo, force_refresh=False)
            return

        dlg = MatchDialog(
            game=game,
            index=matcher.index if matcher is not None else None,
            matcher=matcher,
            client=self.client,
            initial_remote=initial_name,
            status=pl.statuses[game_idx],
            matchers_cache=self._matchers,
            ss_client=self.ss_client,
            initial_repo=target_repo,
            sgdb_client=self.sgdb_client,
            parent=self,
        )
        any_direct_downloaded = False

        def _on_direct_downloaded(thumb_type: str, remote_name: str) -> None:
            nonlocal any_direct_downloaded
            any_direct_downloaded = True
            status_obj = pl.statuses[game_idx]
            status_obj.set_has(thumb_type, True)
            self._local_preview_cache.pop(str(status_obj.path_for(thumb_type)), None)
            enabled = self._enabled_types()
            if not status_obj.missing_types(enabled):
                self._mark_game_resolved(pl.name, game_idx)
            self._append_log(
                "INFO",
                tr(
                    "[{playlist}] Скачано без сопоставления ({thumb_type}): '{game}' ← '{remote}'",
                    playlist=pl.name,
                    thumb_type=thumb_type,
                    game=game.label,
                    remote=remote_name,
                ),
            )
            self._update_game_row(pl, game_idx)
            sel_now = self._current_game_selection()
            if sel_now and sel_now[0].name == pl.name and sel_now[1] == game_idx:
                self._on_game_selected()

        dlg.thumbnail_downloaded.connect(_on_direct_downloaded)
        dlg.matcher_loaded.connect(self._on_worker_matcher_ready)
        result = dlg.exec()

        if any_direct_downloaded:
            self._update_playlist_combo_labels()
            self._refresh_thumb_disk_stats_async([pl.name])
            if (self.filter_combo.currentData() or "all") != "all":
                self._rebuild_games_table()

        if result == MatchDialog.DialogCode.Accepted and dlg.selected_remote:
            if dlg.save_match:
                encoded = encode_manual_match(
                    dlg.selected_remote, dlg.selected_repo, pl.repo_name
                )
                self.config.set_manual_match(pl.name, game.label, encoded)
                self._save_config_safe()
                self._mark_game_resolved(pl.name, game_idx)
                repo_note = (
                    f" ({dlg.selected_repo})"
                    if dlg.selected_repo and dlg.selected_repo != pl.repo_name
                    else ""
                )
                self._append_log(
                    "INFO",
                    tr(
                        "[{playlist}] Ручное сопоставление{repo_note}: '{game}' → '{remote}'",
                        playlist=pl.name,
                        repo_note=repo_note,
                        game=game.label,
                        remote=dlg.selected_remote,
                    ),
                )
                self._update_game_row(pl, game_idx)
                sel_now = self._current_game_selection()
                if sel_now and sel_now[0].name == pl.name and sel_now[1] == game_idx:
                    _, detailed_match, _ = self._compute_match_summary(
                        pl, game_idx, allow_fuzzy=False
                    )
                    self.info_match_lbl.setText(detailed_match)
                    self.btn_reset_match.setVisible(True)
            if dlg.download_now:
                enabled = self._enabled_types() or ["Named_Snaps", "Named_Titles"]
                self._start_download_worker(
                    [(pl, [game_idx])],
                    enabled,
                    overwrite=True,
                    explicit_remote_name=dlg.selected_remote,
                    explicit_repo_name=dlg.selected_repo,
                )

    def _reset_manual_match(self) -> None:
        sel = self._current_game_selection()
        if not sel:
            return
        pl, game_idx, game = sel
        if not confirm_destructive(
            self,
            tr("Сбросить ручной выбор"),
            tr("Сбросить ручной выбор миниатюр для «{game}»?", game=game.label),
        ):
            return
        if self.config.clear_manual_match(pl.name, game.label):
            self._save_config_safe()
            self._append_log(
                "INFO",
                tr("[{playlist}] Сброшен ручной выбор для '{game}'.", playlist=pl.name, game=game.label),
            )
            self._update_game_row(pl, game_idx)
            _, detailed_match, needs_fuzzy = self._compute_match_summary(
                pl, game_idx, allow_fuzzy=False
            )
            self.info_match_lbl.setText(detailed_match)
            self.btn_reset_match.setVisible(False)
            matcher = self._matchers.get(pl.repo_name or "")
            if needs_fuzzy and matcher is not None:
                self._match_generation += 1
                self._pending_match_job = None
                req_types = tuple(self._enabled_types() or list(THUMB_TYPES))
                self._start_or_queue_match_worker(
                    self._match_generation, pl.name, matcher, [(game_idx, game)], req_types
                )

    # ------------------------------------------------------------------
    # Downloading
    # ------------------------------------------------------------------

    def _download_for_selected_game(self, overwrite: bool) -> None:
        sel = self._current_game_selection()
        if not sel:
            return
        pl, game_idx, _ = sel
        enabled = self._enabled_types()
        if not enabled:
            QMessageBox.information(
                self,
                tr("Нет типов"),
                tr("Выберите хотя бы один тип эскизов (Snaps, Titles или Boxarts)."),
            )
            return
        self._start_download_worker([(pl, [game_idx])], enabled, overwrite=overwrite)

    def _download_single_type_for_selected(self, thumb_type: str) -> None:
        sel = self._current_game_selection()
        if not sel:
            return
        pl, game_idx, _ = sel
        self._start_download_worker([(pl, [game_idx])], [thumb_type], overwrite=True)

    def _confirm_thumbnail_source_for_batch(self) -> bool:
        """Check selected thumbnail source before starting a batch download."""
        source = (self.config.thumbnail_source or "auto").strip().lower()
        if source == "offline":
            QMessageBox.information(
                self,
                tr("Только офлайн-паки"),
                tr(
                    "В настройках выбран режим «Только офлайн-паки». "
                    "Используйте «Импорт из пака...» или измените источник эскизов в Настройках."
                ),
            )
            return False

        if source == "libretro" and self.client._cdn_available is False:
            QMessageBox.warning(
                self,
                tr("Libretro CDN недоступен"),
                tr(
                    "Официальный сервер thumbnails.libretro.com сейчас недоступен.\n\n"
                    "Выберите режим «Авто (Libretro CDN → Web Archive → GitHub)» или «Только офлайн-паки» в Настройках."
                ),
            )
            return False

        if source == "auto" and self.client._cdn_available is False:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(tr("Используется резервный источник (fallback)"))
            box.setTextFormat(Qt.TextFormat.RichText)
            box.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            box.setText(
                tr(
                    "Официальный сервер <b>thumbnails.libretro.com</b> сейчас недоступен.<br><br>"
                    "Будет использоваться резервный источник (<b>fallback</b>): "
                    "<b>web.archive.org</b> (при отсутствии файла — GitHub с лимитом 40 файлов без токена). "
                    "<b>Это может быть медленно.</b><br><br>"
                    "Для больших коллекций рекомендуем скачать торрент и импортировать эскизы локально "
                    "через «Импорт из пака...»:<br>"
                    '<a href="{url}">{url}</a><br><br>'
                    "Продолжить онлайн-загрузку?",
                    url=LIBRETRO_TORRENT_URL,
                )
            )
            box.setStandardButtons(
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            box.setDefaultButton(QMessageBox.StandardButton.Yes)
            if box.exec() != QMessageBox.StandardButton.Yes:
                return False
            self._append_log(
                "INFO",
                tr(
                    "thumbnails.libretro.com недоступен — загрузка идёт через зеркало web.archive.org "
                    "(резерв: GitHub с лимитом 40 файлов без токена)."
                ),
            )
        elif source == "wayback":
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Information)
            box.setWindowTitle(tr("Используется резервный источник (fallback)"))
            box.setTextFormat(Qt.TextFormat.RichText)
            box.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            box.setText(
                tr(
                    "Выбран резервный источник <b>web.archive.org</b> (Wayback Machine). "
                    "<b>Загрузка может быть медленной.</b><br><br>"
                    "Для больших коллекций рекомендуем скачать торрент и импортировать эскизы локально "
                    "через «Импорт из пака...»:<br>"
                    '<a href="{url}">{url}</a><br><br>'
                    "Продолжить онлайн-загрузку?",
                    url=LIBRETRO_TORRENT_URL,
                )
            )
            box.setStandardButtons(
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            box.setDefaultButton(QMessageBox.StandardButton.Yes)
            if box.exec() != QMessageBox.StandardButton.Yes:
                return False
        elif source == "github":
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(tr("Используется резервный источник (fallback)"))
            box.setTextFormat(Qt.TextFormat.RichText)
            box.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            if self.config.github_token.strip():
                msg = tr(
                    "Выбран источник <b>GitHub</b> (не рекомендуется). "
                    "GitHub Token указан: лимит 40 файлов снят, но действует пауза между запросами "
                    "и остановка при HTTP 403/429.<br><br>"
                    "Для больших коллекций рекомендуем скачать торрент и импортировать эскизы локально "
                    "через «Импорт из пака...»:<br>"
                    '<a href="{url}">{url}</a><br><br>'
                    "Продолжить онлайн-загрузку?",
                    url=LIBRETRO_TORRENT_URL,
                )
            else:
                msg = tr(
                    "Выбран источник <b>GitHub</b> (не рекомендуется). "
                    "Без GitHub Token действуют ограничения: <b>до 40 файлов за запуск</b>, "
                    "пауза между запросами.<br><br>"
                    "Для больших коллекций рекомендуем скачать торрент и импортировать эскизы локально "
                    "через «Импорт из пака...»:<br>"
                    '<a href="{url}">{url}</a><br><br>'
                    "Продолжить онлайн-загрузку?",
                    url=LIBRETRO_TORRENT_URL,
                )
            box.setText(msg)
            box.setStandardButtons(
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            box.setDefaultButton(QMessageBox.StandardButton.Yes)
            if box.exec() != QMessageBox.StandardButton.Yes:
                return False
        return True

    def _download_missing_current_playlist(self) -> None:
        pl = self._current_playlist()
        if not pl:
            return
        enabled = self._enabled_types()
        if not enabled:
            QMessageBox.information(
                self,
                tr("Нет типов"),
                tr("Выберите хотя бы один тип эскизов (Snaps, Titles или Boxarts)."),
            )
            return
        indices = [
            idx for idx in range(len(pl.games)) if pl.statuses[idx].missing_types(enabled)
        ]
        if not indices:
            QMessageBox.information(
                self,
                tr("Всё готово"),
                tr("В плейлисте '{name}' уже есть все выбранные эскизы.", name=pl.name),
            )
            return
        if not self._confirm_thumbnail_source_for_batch():
            return
        self._start_download_worker([(pl, indices)], enabled, overwrite=False)

    def _download_missing_all_playlists(self) -> None:
        enabled = self._enabled_types()
        if not enabled:
            QMessageBox.information(
                self,
                tr("Нет типов"),
                tr("Выберите хотя бы один тип эскизов (Snaps, Titles или Boxarts)."),
            )
            return
        tasks: list[tuple[PlaylistInfo, list[int]]] = []
        for pl in self.playlists:
            indices = [
                idx
                for idx in range(len(pl.games))
                if pl.statuses[idx].missing_types(enabled)
            ]
            if indices:
                tasks.append((pl, indices))
        if not tasks:
            QMessageBox.information(
                self,
                tr("Всё готово"),
                tr("Во всех плейлистах уже присутствуют все выбранные эскизы."),
            )
            return
        if not self._confirm_thumbnail_source_for_batch():
            return
        self._start_download_worker(tasks, enabled, overwrite=False)

    def _start_download_worker(
        self,
        tasks: list[tuple[PlaylistInfo, list[int]]],
        thumb_types: list[str],
        overwrite: bool,
        explicit_remote_name: str | None = None,
        explicit_repo_name: str | None = None,
    ) -> None:
        if self._stopping or (self._download_worker and self._download_worker.isRunning()):
            return

        self._download_updated_games.clear()
        self._last_download_errors.clear()
        self._update_download_errors_button()
        total_games = sum(len(idxs) for _, idxs in tasks)
        self.progress_bar.setRange(0, max(1, total_games))
        self.progress_bar.setValue(0)

        worker = DownloadWorker(
            client=self.client,
            config=self.config,
            tasks=tasks,
            thumb_types=thumb_types,
            overwrite=overwrite,
            explicit_remote_name=explicit_remote_name,
            explicit_repo_name=explicit_repo_name,
            existing_matchers=self._matchers,
            parent=self,
        )
        worker.progress.connect(self._on_download_progress)
        worker.log_message.connect(self._append_log)
        worker.game_updated.connect(self._on_game_updated)
        worker.matcher_ready.connect(self._on_worker_matcher_ready)
        worker.finished_summary.connect(self._on_download_finished)
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(self._on_download_thread_finished)
        self._download_worker = worker
        self._set_busy(True, tr("Подготовка к скачиванию..."))
        worker.start()

    def _on_download_thread_finished(self) -> None:
        if self.sender() is self._download_worker:
            self._download_worker = None

    def _on_worker_matcher_ready(self, repo_name: str, matcher: object) -> None:
        if isinstance(matcher, GameMatcher):
            self._matchers[repo_name] = matcher
            pl = self._current_playlist()
            if pl and pl.repo_name == repo_name:
                self._update_repo_label(pl)

    def _cancel_active_worker(self) -> None:
        if self._download_worker and self._download_worker.isRunning():
            self._download_worker.cancel()
            self.status_label.setText(tr("Отмена..."))
            self.btn_cancel.setEnabled(False)

    def _on_download_progress(self, current: int, total: int, text: str) -> None:
        self.progress_bar.setRange(0, max(1, total))
        self.progress_bar.setValue(current)
        self.status_label.setText(f"{current}/{total}: {text}")

    def _on_game_updated(self, playlist_name: str, game_idx: int) -> None:
        self._download_updated_games.add((playlist_name, game_idx))
        self._not_found_keys.discard((playlist_name, game_idx))
        pl_obj = self.playlists_by_name.get(playlist_name)
        if pl_obj and 0 <= game_idx < len(pl_obj.games):
            status_obj = pl_obj.statuses[game_idx]
            for t_type in THUMB_TYPES:
                self._local_preview_cache.pop(str(status_obj.path_for(t_type)), None)

        pl = self._current_playlist()
        if pl and pl.name == playlist_name:
            self._update_game_row(pl, game_idx)
            sel = self._current_game_selection()
            if sel and sel[1] == game_idx:
                self._on_game_selected()

    def _on_download_finished(self, summary: DownloadSummary) -> None:
        if self._stopping:
            return

        # Update report entries & not-found markers
        new_keys: set[tuple[str, int]] = set()
        if summary.not_found_entries:
            new_keys = {(e.playlist_name, e.game_index) for e in summary.not_found_entries}
            self._not_found_keys |= new_keys
            # Merge into report replacing old entries for same (playlist, game_index)
            merged = [
                e
                for e in self._not_found_report
                if (e.playlist_name, e.game_index) not in new_keys
            ]
            merged.extend(summary.not_found_entries)
            self._not_found_report = merged

        # Remove resolved entries if files now exist
        enabled = self._enabled_types()
        resolved_keys: set[tuple[str, int]] = set()
        for pl_name, g_idx in list(self._not_found_keys):
            pl = self.playlists_by_name.get(pl_name)
            if pl and 0 <= g_idx < len(pl.games):
                if not pl.statuses[g_idx].missing_types(enabled):
                    resolved_keys.add((pl_name, g_idx))
        self._not_found_keys -= resolved_keys
        self._not_found_report = [
            e
            for e in self._not_found_report
            if (e.playlist_name, e.game_index) not in resolved_keys
        ]
        self._update_report_button_label()

        self._last_download_errors = list(summary.errors)
        self._update_download_errors_button()

        if summary.cancelled:
            status_text = tr("Отменено")
        elif summary.aborted:
            status_text = tr("Прервано с ошибкой")
        else:
            self.progress_bar.setValue(self.progress_bar.maximum())
            status_text = (
                tr("Готово (ошибок: {count})", count=len(summary.errors))
                if summary.errors
                else tr("Готово")
            )
        self._set_busy(False, status_text)
        self._update_playlist_combo_labels()

        current_pl = self._current_playlist()
        if current_pl is not None:
            affected = {
                g_idx
                for pl_name, g_idx in (
                    self._download_updated_games | new_keys | resolved_keys
                )
                if pl_name == current_pl.name
            }
            mode = self.filter_combo.currentData() or "all"
            if mode == "all":
                if affected:
                    for g_idx in affected:
                        self._update_game_row(current_pl, g_idx, refresh_summary=False)
                    self._update_summary_label(current_pl)
                    sel = self._current_game_selection()
                    if sel and sel[0].name == current_pl.name and sel[1] in affected:
                        _, detailed_match, _ = self._compute_match_summary(
                            current_pl, sel[1], allow_fuzzy=False
                        )
                        self.info_match_lbl.setText(detailed_match)
            elif affected:
                self._rebuild_games_table()

        affected_pls = sorted({pl_name for pl_name, _ in self._download_updated_games})
        self._download_updated_games.clear()
        if affected_pls:
            self._refresh_thumb_disk_stats_async(affected_pls)

        msg = tr(
            "Завершено. Скачано файлов: {files}, обработано игр: {processed}, не найдено: {not_found}",
            files=summary.downloaded_files,
            processed=summary.games_processed,
            not_found=summary.games_not_found,
        )
        if summary.cancelled:
            msg = tr("Операция отменена пользователем. ") + msg
        elif summary.aborted:
            msg = tr("Операция прервана из-за ошибки. ") + msg
        self._append_log("ERROR" if summary.aborted else "INFO", msg)

        if summary.batch_limit_reached > 0:
            if self.config.thumbnail_source == "github":
                limit_msg = tr(
                    "Скачана небольшая пачка с GitHub (до {limit} файлов), так как выбран источник «Только GitHub» и не указан GitHub Token.\n\n"
                    "Чтобы скачать остальные эскизы, запустите загрузку ещё раз, укажите GitHub Token в Настройках или воспользуйтесь «Импорт из пака...».",
                    limit=summary.batch_limit_reached,
                )
            else:
                limit_msg = tr(
                    "Скачана небольшая пачка с GitHub (до {limit} файлов), так как Libretro CDN и Web Archive не отдали эти эскизы, а GitHub Token не указан.\n\n"
                    "Чтобы скачать остальные эскизы, запустите загрузку ещё раз, укажите GitHub Token в Настройках или воспользуйтесь «Импорт из пака...».",
                    limit=summary.batch_limit_reached,
                )
            QMessageBox.information(
                self,
                tr("Загрузка через GitHub ограничена"),
                limit_msg,
            )
        elif summary.rate_limited:
            QMessageBox.warning(
                self,
                tr("Загрузка через GitHub ограничена"),
                tr("GitHub ограничил загрузку; пакет остановлен."),
            )

        if summary.fs_corruption_error:
            drive = Path(self.config.retroarch_dir).drive or "X:"
            QMessageBox.warning(
                self,
                tr("Повреждение файловой системы"),
                tr(
                    "Обнаружена ошибка чтения/записи накопителя (вероятно, повреждена "
                    "файловая система флешки или SD-карты):\n{error}\n\n"
                    "Загрузка остановлена. Рекомендуется прекратить любые действия с "
                    "накопителем и выполнить проверку файловой системы "
                    "(например, chkdsk {drive} /f) до продолжения работы.",
                    error=summary.fs_corruption_error,
                    drive=drive,
                ),
            )

    def _update_download_errors_button(self) -> None:
        count = len(self._last_download_errors)
        self.btn_download_errors.setText(tr("Ошибки ({count})...", count=count))
        self.btn_download_errors.setToolTip(
            tr("Показать список ошибок последней загрузки")
        )
        self.btn_download_errors.setVisible(count > 0)

    @staticmethod
    def _parse_download_error(raw: str) -> tuple[str, str, str, str, str]:
        """Split a raw download error into (game, thumb_type, reason, readable_detail, raw_url)."""
        text = raw.strip()
        game = "—"
        thumb_type = "—"
        rest = text

        m_hdr = re.match(r"^(.+?)\s+\[(Named_\w+)\]:\s*(.+)$", text)
        if m_hdr:
            game = m_hdr.group(1).strip()
            raw_type = m_hdr.group(2)
            thumb_type = {
                "Named_Snaps": "Snaps",
                "Named_Titles": "Titles",
                "Named_Boxarts": "Boxarts",
            }.get(raw_type, raw_type)
            rest = m_hdr.group(3).strip()

        raw_url = ""
        readable_detail = ""
        reason = rest
        m_url = re.search(r"(https?://\S+)", rest)
        if m_url:
            raw_url = m_url.group(1)
            prefix = rest[: m_url.start()].rstrip(": ").strip()
            if prefix:
                reason = prefix
            decoded = unquote(raw_url)
            libretro_prefix = "https://raw.githubusercontent.com/libretro-thumbnails/"
            if decoded.startswith(libretro_prefix):
                rel = decoded[len(libretro_prefix) :]
                parts = rel.split("/")
                if len(parts) >= 4 and parts[1] in ("HEAD", "master", "main"):
                    repo = parts[0]
                    filename = "/".join(parts[3:])
                    readable_detail = f"{repo} → {filename}"
                else:
                    readable_detail = rel
            else:
                readable_detail = decoded

        return game, thumb_type, reason, readable_detail, raw_url

    def _build_download_errors_dialog(self) -> QDialog:
        count = len(self._last_download_errors)
        dlg = QDialog(self)
        dlg.setWindowTitle(tr("Ошибки загрузки ({count})", count=count))
        dlg.setWindowIcon(fa_icon("triangle-exclamation", "warning"))
        dlg.resize(980, 480)

        layout = QVBoxLayout(dlg)
        summary_lbl = QLabel(
            tr("Во время последней загрузки возникло ошибок: {count}", count=count)
        )
        layout.addWidget(summary_lbl)

        table = QTableWidget(count, 4, dlg)
        table.setHorizontalHeaderLabels([
            tr("Игра"),
            tr("Тип"),
            tr("Причина"),
            tr("Источник / детали"),
        ])
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.setWordWrap(False)

        copy_blocks: list[str] = []
        for row, err in enumerate(self._last_download_errors):
            game, thumb_type, reason, detail, raw_url = self._parse_download_error(err)
            values = (game, thumb_type, reason, detail or "—")
            for col, val in enumerate(values):
                item = QTableWidgetItem(val)
                if col == 3 and raw_url:
                    item.setToolTip(raw_url)
                elif col in (0, 2) and val != "—":
                    item.setToolTip(val)
                if col == 1:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                elif col == 2:
                    item.setForeground(QBrush(QColor("#e57373")))
                table.setItem(row, col, item)
            block = f"{row + 1}. {game} [{thumb_type}] — {reason}" if game != "—" else f"{row + 1}. {reason}"
            if detail:
                block += f"\n   {detail}"
            if raw_url:
                block += f"\n   {raw_url}"
            copy_blocks.append(block)

        configure_resizable_table(table, [260, 75, 220, 360])
        layout.addWidget(table, 1)

        full_text = "\n\n".join(copy_blocks)
        btn_row = QHBoxLayout()
        btn_copy = QPushButton(tr("Копировать"))
        btn_copy.setIcon(fa_icon("copy", "primary"))
        btn_copy.clicked.connect(
            lambda: QApplication.clipboard().setText(full_text)
            if QApplication.clipboard() is not None
            else None
        )
        btn_row.addWidget(btn_copy)
        btn_row.addStretch()
        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(dlg.accept)
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)
        return dlg

    def _show_download_errors_dialog(self) -> None:
        if not self._last_download_errors:
            return
        dlg = self._build_download_errors_dialog()
        dlg.exec()

    # ------------------------------------------------------------------
    # Dialogs & External Actions
    # ------------------------------------------------------------------

    def _collect_local_missing_entries(self) -> list[MissingReportEntry]:
        enabled = self._enabled_types()
        entries: list[MissingReportEntry] = []
        for pl in self.playlists:
            for idx, game in enumerate(pl.games):
                missing = pl.statuses[idx].missing_types(enabled)
                if missing:
                    entries.append(
                        MissingReportEntry(
                            playlist_name=pl.name,
                            game_index=idx,
                            game_label=game.label,
                            rom_path=game.path,
                            missing_types=missing,
                            reason=tr("Файл отсутствует локально"),
                        )
                    )
        return entries

    def _open_thumbnail_import_dialog(self) -> None:
        pl = self._current_playlist()
        if pl is None or not self.config.is_valid_retroarch_dir():
            return
        dlg = ThumbnailImportDialog(
            pl,
            Path(self.config.retroarch_dir),
            default_enabled_types=self._enabled_types(),
            parent=self,
        )
        dlg.exec()
        if dlg.imported_count > 0:
            pl.statuses, _stats = check_playlist_thumbnails_with_stats(
                pl, Path(self.config.retroarch_dir)
            )
            self._local_preview_cache.clear()
            self._rebuild_games_table()
            self._update_playlist_combo_labels()
            self._on_game_selected()
            self._refresh_thumb_disk_stats_async([pl.name])

    def _open_report_dialog(self) -> None:
        local_missing = self._collect_local_missing_entries()
        dlg = ReportDialog(self._not_found_report, local_missing, parent=self)
        dlg.jump_to_game.connect(self._jump_to_game)
        dlg.exec()

    def _open_disk_stats_dialog(self, initial_tab: int = 0) -> None:
        dlg = DiskStatsDialog(
            playlists=self.playlists,
            thumb_stats=self._thumb_disk_stats,
            overlay_stats=self.overlay_panel.get_overview_stats(),
            initial_tab=initial_tab,
            parent=self,
        )
        dlg.exec()

    def _open_backup_dialog(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            QMessageBox.warning(
                self,
                tr("Папка не задана"),
                tr("Укажите существующую папку RetroArch перед созданием бэкапа."),
            )
            return
        dlg = BackupDialog(Path(self.config.retroarch_dir), parent=self)
        dlg.exec()

    def _open_cleanup_dialog(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            QMessageBox.warning(
                self,
                tr("Папка не задана"),
                tr("Укажите существующую папку RetroArch перед очисткой."),
            )
            return
        dlg = CleanupDialog(Path(self.config.retroarch_dir), self.playlists, parent=self)
        dlg.exec()
        if dlg.changed:
            self.reload_playlists()

    def _open_bios_dialog(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            QMessageBox.warning(
                self,
                tr("Папка не задана"),
                tr("Укажите существующую папку RetroArch перед проверкой BIOS."),
            )
            return
        if not self._ensure_mtp_category_pulled("system", tr("Проверка BIOS")):
            return
        dlg = BiosDialog(Path(self.config.retroarch_dir), self.playlists, parent=self)
        dlg.exec()

    def _open_history_dialog(self) -> None:
        history = OperationHistory(PROJECT_ROOT / "cache" / "operation_history.json")
        HistoryDialog(history, parent=self).exec()

    def _refresh_profile_combo(self) -> None:
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        self.profile_combo.addItem(tr("(Вручную)"), None)
        selected_idx = 0
        for p in profiles_from_config(self.config):
            self.profile_combo.addItem(p.name, p)
            if p.name == self.config.active_profile:
                selected_idx = self.profile_combo.count() - 1
        self.profile_combo.insertSeparator(self.profile_combo.count())
        self.profile_combo.addItem(
            fa_icon("plus", "success"),
            tr("Настроить / добавить профиль..."),
            "__manage_profiles__",
        )
        self.profile_combo.setCurrentIndex(selected_idx)
        self.profile_combo.blockSignals(False)
        self._update_mtp_button_visibility()

    def _update_mtp_button_visibility(self) -> None:
        prof = get_active_profile(self.config)
        is_mtp = prof is not None and prof.connection_type == "mtp"
        self.btn_mtp_sync.setVisible(is_mtp)
        self.btn_browse.setVisible(not is_mtp)
        self.retroarch_edit.setReadOnly(is_mtp)
        if is_mtp and prof is not None:
            self.lbl_ra_dir.setText(tr("Устройство MTP:"))
            display = (
                f"MTP: {prof.mtp_device} / {prof.mtp_storage} / {prof.mtp_subpath}"
                if prof.mtp_device and prof.mtp_storage
                else f"MTP: {prof.mtp_subpath}"
            )
            self.retroarch_edit.setText(display)
        else:
            self.lbl_ra_dir.setText(tr("Папка RetroArch:"))
            self.retroarch_edit.setText(self.config.retroarch_dir)

    def _maybe_auto_pull_mtp(self) -> None:
        prof = get_active_profile(self.config)
        if (
            prof is not None
            and prof.connection_type == "mtp"
            and prof.retroarch_dir
            and not (Path(prof.retroarch_dir) / "playlists").is_dir()
            and prof.mtp_device
            and prof.mtp_storage
            and is_mtp_supported()
        ):
            self._start_mtp_quick_pull(prof)

    def _start_mtp_quick_pull(self, prof: DeviceProfile) -> None:
        if self._stopping or not prof.retroarch_dir:
            return
        if self._mtp_pull_worker is not None:
            stop_worker_safely(self._mtp_pull_worker, timeout_ms=1000)
            self._mtp_pull_worker = None
        storage = MtpStorage(
            device_name=prof.mtp_device,
            storage_name=prof.mtp_storage,
            retroarch_subpath=prof.mtp_subpath or "retroarch",
            has_retroarch=True,
        )
        quick_cats = ["retroarch.cfg", "playlists", "config", "info", "database"]
        self.progress_bar.setRange(0, len(quick_cats))
        self.progress_bar.setValue(0)
        self.status_label.setText(
            tr("Загрузка данных с {dev} по MTP...", dev=prof.mtp_device)
        )
        self._append_log(
            "INFO",
            tr(
                "Автозагрузка с MTP ({dev} / {st}): playlists, config, info, database, retroarch.cfg + список ROM",
                dev=prof.mtp_device,
                st=prof.mtp_storage,
            ),
        )
        w = _MtpPullWorker(
            storage,
            Path(prof.retroarch_dir),
            quick_cats,
            roms_root=prof.roms_prefix or "/roms",
            parent=self,
        )
        w.progress.connect(self._on_mtp_quick_progress)
        w.finished_sync.connect(self._on_mtp_quick_done)
        w.failed.connect(self._on_mtp_quick_failed)
        w.finished.connect(w.deleteLater)
        self._mtp_pull_worker = w
        w.start()

    def _on_mtp_quick_progress(self, cur: int, total: int, msg: str) -> None:
        if self._stopping:
            return
        self.progress_bar.setMaximum(max(1, total))
        self.progress_bar.setValue(cur)
        self.status_label.setText(tr("MTP: {item} ({cur}/{tot})", item=msg, cur=cur, tot=total))

    def _on_mtp_quick_done(self, summary) -> None:
        self._mtp_pull_worker = None
        if self._stopping:
            return
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        if summary.errors:
            self._append_log("WARNING", "MTP pull: " + "; ".join(summary.errors[:5]))
            self.status_label.setText(tr("Ошибка MTP: {err}", err=summary.errors[0]))
        else:
            self.status_label.setText(tr("Готово"))
            self._append_log(
                "INFO",
                tr("Данные с MTP загружены ({count}).", count=summary.items_transferred),
            )
        self.reload_playlists()

    def _on_mtp_quick_failed(self, err: str) -> None:
        self._mtp_pull_worker = None
        if self._stopping:
            return
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.status_label.setText(tr("Ошибка MTP: {err}", err=err))
        self._append_log("WARNING", f"MTP pull failed: {err}")

    def _apply_profile_selection(self, prof: DeviceProfile) -> None:
        self.config.active_profile = prof.name
        if prof.connection_type == "mtp" and prof.retroarch_dir:
            try:
                Path(prof.retroarch_dir).mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
        if prof.retroarch_dir:
            self.config.retroarch_dir = prof.retroarch_dir
        self.config.legacy_arcade_config_names = prof.legacy_arcade_config_names
        self.overlay_panel.chk_legacy_arcade_cfg.blockSignals(True)
        self.overlay_panel.chk_legacy_arcade_cfg.setChecked(prof.legacy_arcade_config_names)
        self.overlay_panel.chk_legacy_arcade_cfg.blockSignals(False)
        self._update_mtp_button_visibility()
        self._save_config_safe()
        self.reload_playlists()
        self._maybe_auto_pull_mtp()

    def _confirm_leave_mtp_profile(self) -> bool:
        """Before leaving an active MTP profile (switch/close), check unpushed changes and offer cache cleanup."""
        prof = get_active_profile(self.config)
        if prof is None or prof.connection_type != "mtp" or not prof.retroarch_dir:
            return True
        mirror = Path(prof.retroarch_dir)
        if not mirror.is_dir():
            return True
        has_any_file = any(p.is_file() for p in mirror.rglob("*"))
        if not has_any_file:
            return True

        manifest = load_manifest(manifest_path_for_mirror(mirror))
        changed = find_changed_local_files(mirror, manifest)
        if changed:
            ans = QMessageBox.question(
                self,
                tr("Неотправленные изменения MTP"),
                tr(
                    "В кэше MTP-профиля «{name}» есть неотправленные изменения ({count} файл(ов)).\n\n"
                    "Открыть синхронизацию MTP для отправки на устройство?",
                    name=prof.name,
                    count=len(changed),
                ),
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Yes,
            )
            if ans == QMessageBox.StandardButton.Cancel:
                return False
            if ans == QMessageBox.StandardButton.Yes:
                dlg = MtpSyncDialog(self.config, profile=prof, parent=self)
                dlg.exec()

        if mirror.is_dir() and any(p.is_file() for p in mirror.rglob("*")):
            clear_ans = QMessageBox.question(
                self,
                tr("Очистить кэш MTP?"),
                tr(
                    "Очистить локальный кэш MTP-профиля «{name}»?\n\n"
                    "Если оставить кэш, при следующем открытии не придётся заново скачивать файлы с устройства.",
                    name=prof.name,
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if clear_ans == QMessageBox.StandardButton.Yes:
                clear_mtp_mirror(mirror)
        return True

    def _on_profile_combo_changed(self) -> None:
        data = self.profile_combo.currentData()
        if data == "__manage_profiles__":
            self._refresh_profile_combo()
            self._open_profiles_dialog()
            return
        cur_prof = get_active_profile(self.config)
        switching_away = cur_prof is not None and (
            not isinstance(data, DeviceProfile)
            or data.name.casefold() != cur_prof.name.casefold()
        )
        if switching_away and cur_prof.connection_type == "mtp":
            if not self._confirm_leave_mtp_profile():
                self._refresh_profile_combo()
                return
        if isinstance(data, DeviceProfile):
            self._apply_profile_selection(data)
        elif self.config.active_profile:
            self.config.active_profile = ""
            self._update_mtp_button_visibility()
            self._save_config_safe()
            self.overlay_panel.set_playlists(self.playlists, trigger_scan=False)

    def _open_profiles_dialog(self) -> None:
        old_dir = self.config.retroarch_dir
        dlg = ProfilesDialog(self.config, parent=self)
        dlg.exec()
        self._refresh_profile_combo()
        if dlg.activated_profile is not None:
            self._apply_profile_selection(dlg.activated_profile)
        elif dlg.active_profile_modified:
            active_prof = next(
                (
                    p
                    for p in profiles_from_config(self.config)
                    if p.name.casefold() == self.config.active_profile.casefold()
                ),
                None,
            )
            if active_prof is not None:
                self._apply_profile_selection(active_prof)
        elif self.config.retroarch_dir != old_dir:
            self.retroarch_edit.setText(self.config.retroarch_dir)
            self.reload_playlists()

    def _open_mtp_dialog(self) -> None:
        active_prof = get_active_profile(self.config)
        dlg = MtpSyncDialog(
            self.config,
            profile=active_prof if active_prof and active_prof.connection_type == "mtp" else None,
            parent=self,
        )
        dlg.exec()
        self._refresh_profile_combo()
        if dlg.activated_profile is not None:
            self._apply_profile_selection(dlg.activated_profile)
        elif dlg.synced_pull:
            self.reload_playlists()

    def _start_ra_version_detect(self) -> None:
        if self._stopping:
            return
        if not self.config.is_valid_retroarch_dir():
            self._ra_version_gen += 1
            self._ra_version_dir = None
            self._ra_version_pending_dir = None
            self._ra_version_info = None
            self._update_ra_version_label()
            return
        target_dir = Path(self.config.retroarch_dir)
        if self._ra_version_dir != target_dir:
            self._ra_version_info = None
            self._update_ra_version_label()
        if self._ra_version_worker is not None and self._ra_version_worker.isRunning():
            self._ra_version_pending_dir = target_dir
            return
        self._ra_version_gen += 1
        self._ra_version_dir = target_dir
        self._ra_version_pending_dir = None
        gen = self._ra_version_gen
        worker = _VersionDetectWorker(target_dir, parent=self)
        worker.detected.connect(lambda info, g=gen: self._on_ra_version_detected(g, info))
        worker.finished.connect(self._on_ra_version_worker_done)
        self._ra_version_worker = worker
        worker.start()

    def _on_ra_version_detected(self, gen: int, info: object) -> None:
        if self._stopping or gen != self._ra_version_gen:
            return
        self._ra_version_info = info
        self._update_ra_version_label()

    def _on_ra_version_worker_done(self) -> None:
        if self._ra_version_worker is not None:
            self._ra_version_worker.deleteLater()
            self._ra_version_worker = None
        if self._ra_version_pending_dir is not None and not self._stopping:
            pending = self._ra_version_pending_dir
            self._ra_version_pending_dir = None
            if self.config.is_valid_retroarch_dir() and Path(self.config.retroarch_dir) == pending:
                self._start_ra_version_detect()

    def _update_ra_version_label(self) -> None:
        info = self._ra_version_info
        ver = getattr(info, "version", None) if info is not None else None
        if not ver:
            self.ra_version_label.clear()
            self.ra_version_label.setToolTip("")
            self.ra_version_label.setVisible(False)
            return
        source = str(getattr(info, "source", "") or "unknown")
        self.ra_version_label.setText(f"RetroArch v{ver}")
        self.ra_version_label.setToolTip(
            tr(
                "Версия RetroArch: {version} (источник: {source})",
                version=ver,
                source=source,
            )
        )
        self.ra_version_label.setVisible(True)

    def _open_retroarch_config_dialog(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            QMessageBox.warning(self, tr("RetroArch не найден"), tr("Сначала укажите папку RetroArch."))
            return
        if not self._ensure_mtp_category_pulled("retroarch.cfg", tr("Редактор конфигурации RetroArch")):
            return
        history = OperationHistory(PROJECT_ROOT / "cache" / "operation_history.json")
        RetroArchConfigDialog(Path(self.config.retroarch_dir) / "retroarch.cfg", history, self).exec()

    def _open_saves_dialog(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        if not self._ensure_mtp_category_pulled("saves", tr("Сохранения и синхронизация")):
            return
        SavesDialog(self.config, parent=self).exec()

    def _open_optimizer_dialog(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return

        def _save_chdman_path(new_path: str) -> None:
            if new_path != self.config.chdman_path:
                self.config.chdman_path = new_path
                self.config.save()

        dlg = OptimizerDialog(
            Path(self.config.retroarch_dir),
            self.playlists,
            parent=self,
            chdman_path=self.config.chdman_path,
            on_chdman_path_changed=_save_chdman_path,
        )
        dlg.exec()
        if dlg.playlists_modified:
            self.reload_playlists()

    def _on_card_image_dropped(self, thumb_type: str, image_path: Path) -> None:
        sel = self._current_game_selection()
        if not sel:
            return
        pl, game_idx, game = sel
        status_obj = pl.statuses[game_idx]
        dest_path = status_obj.path_for(thumb_type)
        try:
            png_bytes = convert_to_png_bytes(image_path.read_bytes())
            write_bytes_atomic(dest_path, png_bytes)
        except Exception as exc:
            QMessageBox.warning(
                self,
                tr("Ошибка изображения"),
                tr("Не удалось сохранить эскиз:\n{error}", error=exc),
            )
            return
        status_obj.set_has(thumb_type, True)
        self._local_preview_cache.pop(str(dest_path), None)
        enabled = self._enabled_types()
        if not status_obj.missing_types(enabled):
            self._mark_game_resolved(pl.name, game_idx)
        self._append_log(
            "INFO",
            tr(
                "[{playlist}] Drag&Drop ({thumb_type}): '{game}' ← {file}",
                playlist=pl.name,
                thumb_type=thumb_type,
                game=game.label,
                file=image_path.name,
            ),
        )
        self._update_game_row(pl, game_idx)
        self._update_playlist_combo_labels()
        self._on_game_selected()
        self._refresh_thumb_disk_stats_async([pl.name])

    def _jump_to_game(self, playlist_name: str, game_idx: int) -> None:
        self.mode_tabs.setCurrentIndex(0)
        # Select playlist
        for i in range(self.playlist_combo.count()):
            if self.playlist_combo.itemData(i) == playlist_name:
                self.playlist_combo.setCurrentIndex(i)
                break
        # Reset filters so target game is visible
        self._search_timer.stop()
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self.filter_combo.blockSignals(True)
        self.filter_combo.setCurrentIndex(0)
        self.filter_combo.blockSignals(False)
        self._rebuild_games_table()

        row = self._row_by_game_idx.get(game_idx)
        if row is not None and 0 <= row < self.games_table.rowCount():
            item = self.games_table.item(row, 0)
            self.games_table.selectRow(row)
            if item is not None:
                self.games_table.scrollToItem(item)

    def _on_system_color_scheme_changed(self, _scheme) -> None:
        if (getattr(self.config, "theme", "auto") or "auto").strip().lower() == "auto":
            apply_app_theme(QApplication.instance(), "auto")
            self._apply_theme_styles()

    def _apply_theme_styles(self) -> None:
        """Refresh theme-dependent inline styles and neutral icons."""
        muted = muted_text_hex()
        if is_dark_theme():
            self.ra_version_label.setStyleSheet(
                f"QLabel {{ color: {muted}; background: rgba(255,255,255,0.06); "
                "border: 1px solid #353945; border-radius: 4px; padding: 2px 7px; font-size: 11px; }}"
            )
        else:
            self.ra_version_label.setStyleSheet(
                f"QLabel {{ color: {muted}; background: rgba(0,0,0,0.04); "
                "border: 1px solid #cbd5e1; border-radius: 4px; padding: 2px 7px; font-size: 11px; }}"
            )
        self.repo_label.setStyleSheet(f"color: {muted};")
        self.disk_stats_label.setStyleSheet(f"color: {muted}; font-size: 11px;")
        self.btn_settings.setIcon(fa_icon("gear"))
        self.btn_tools.setIcon(fa_icon("wrench"))
        self._update_ui_mode_button()
        self.overlay_panel.disk_stats_label.setStyleSheet(f"color: {muted}; font-size: 11px;")
        self.overlay_panel.preview_caption_lbl.setStyleSheet(f"color: {muted}; font-size: 11px;")
        self.cheat_panel.counts_lbl.setStyleSheet(f"color: {muted}; font-size: 11px;")
        self.remap_panel.counts_lbl.setStyleSheet(f"color: {muted};")

    def _open_about_dialog(self) -> None:
        AboutDialog(
            github_token=self.config.github_token,
            parent=self,
        ).exec()

    def _open_settings_dialog(self) -> None:
        old_dir = self.config.retroarch_dir
        old_overrides = dict(self.config.repo_overrides)
        dlg = SettingsDialog(
            self.config,
            self.client,
            ss_client=self.ss_client,
            sgdb_client=self.sgdb_client,
            parent=self,
        )
        if dlg.exec() == SettingsDialog.DialogCode.Accepted:
            self.retroarch_edit.setText(self.config.retroarch_dir)
            self.overlay_panel.bezel_client.update_token(self.config.github_token)
            self.cheat_panel.update_token(self.config.github_token)
            self.apply_ui_mode()

            if dlg.cache_cleared:
                self._matchers.clear()
                self.overlay_panel.bezel_client.clear_cache()

            if dlg.language_changed:
                self.retranslate_ui()
                self.overlay_panel.retranslate_ui()
                self.shader_panel.retranslate_ui()
                self.playlist_panel.retranslate_ui()
                self.remap_panel.retranslate_ui()
                self.cheat_panel.retranslate_ui()
                self.status_panel.retranslate_ui()

            if dlg.theme_changed:
                self._apply_theme_styles()

            if (
                self.config.retroarch_dir != old_dir
                or self.config.repo_overrides != old_overrides
                or dlg.cache_cleared
            ):
                self.reload_playlists()
            elif not dlg.language_changed:
                self._rebuild_games_table()
                self.overlay_panel._rebuild_table()

    def _open_thumbnails_folder(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        pl = self._current_playlist()
        if not pl:
            return
        folder = self.config.thumbnails_dir / pl.name
        target = folder if folder.is_dir() else self.config.thumbnails_dir
        if target.is_dir():
            open_local_path(target)
        else:
            QMessageBox.warning(
                self,
                tr("Папка не найдена"),
                tr("Директория не существует:\n{path}", path=target),
            )

    def closeEvent(self, event) -> None:
        if getattr(self.playlist_panel, "_dirty", False):
            ans = QMessageBox.question(
                self,
                tr("Несохранённые изменения"),
                tr("Есть несохранённые изменения в плейлисте. Закрыть окно без сохранения?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        if not self._confirm_leave_mtp_profile():
            event.ignore()
            return
        self._stopping = True
        self._search_timer.stop()
        self._pending_match_job = None
        self._pending_preview_job = None
        self.overlay_panel.shutdown_workers()
        self.shader_panel.shutdown_workers()
        self.playlist_panel.shutdown_workers()
        self.remap_panel.shutdown_workers()
        self.cheat_panel.shutdown_workers()
        self.status_panel.shutdown_worker()
        if self._match_worker:
            self._match_worker.cancel()
        if self._download_worker:
            self._download_worker.cancel()
        stop_worker_safely(self._match_worker, 1500)
        stop_worker_safely(self._preview_worker, 1500)
        stop_worker_safely(self._download_worker, 2000)
        stop_worker_safely(self._index_worker, 1500)
        stop_worker_safely(self._thumb_stats_worker, 1500)
        stop_worker_safely(self._mtp_pull_worker, 1500)
        stop_worker_safely(self._cdn_probe_worker, 1500)
        stop_worker_safely(self._ra_version_worker, 1500)
        self._match_worker = None
        self._preview_worker = None
        self._download_worker = None
        self._index_worker = None
        self._thumb_stats_worker = None
        self._mtp_pull_worker = None
        self._cdn_probe_worker = None
        self._ra_version_worker = None
        for client in (
            getattr(self, "client", None),
            getattr(self, "ss_client", None),
            getattr(self, "sgdb_client", None),
            getattr(self, "bezel_client", None),
        ):
            if client is not None and hasattr(client, "close"):
                client.close()
        super().closeEvent(event)
