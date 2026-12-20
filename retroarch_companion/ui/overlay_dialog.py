"""Dialog for selecting, renaming, duplicating, downloading, or creating RetroArch overlays."""

from __future__ import annotations

import urllib.parse
import webbrowser
from pathlib import Path

import requests
from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import USER_AGENT
from ..i18n import tr
from ..matcher import PARENS_BRACKETS_RE, extract_region
from ..overlay_manager import (
    BezelProjectClient,
    OverlayCandidate,
    OverlayGameItem,
    OverlayManager,
    create_config_for_bezel,
    create_new_overlay_from_image,
    duplicate_config,
    get_platform_profile,
    is_vertical_game,
    list_local_system_overlays,
    parse_overlay_png_path,
    rename_config,
    resolve_overlays_dir,
)
from ..screenscraper_client import (
    SCREENSCRAPER_SYSTEMS,
    ScreenScraperClient,
    ScreenScraperGame,
    _redact_secrets,
    convert_to_png_bytes,
)
from .icons import fa_icon
from .qt_utils import (
    configure_resizable_table,
    escape_html,
    reorder_list_inplace,
    stop_worker_safely,
)
from .searchable_combo import SearchableComboBox


class _LocalOverlayPreviewWorker(QThread):
    loaded = pyqtSignal(str, str, object, object)  # kind, name, QImage | None, png_path | None

    def __init__(
        self,
        manager: OverlayManager,
        candidate: OverlayCandidate,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.manager = manager
        self.candidate = candidate

    def run(self) -> None:
        png_path = self.manager.resolve_candidate_png(self.candidate)
        img: QImage | None = None
        if png_path and png_path.is_file():
            try:
                raw = png_path.read_bytes()
                if raw:
                    loaded_img = QImage()
                    if loaded_img.loadFromData(raw) and not loaded_img.isNull():
                        img = loaded_img
            except OSError:
                img = None
        self.loaded.emit(self.candidate.source_kind, self.candidate.name, img, png_path)


class _ApplyLocalWorker(QThread):
    finished_apply = pyqtSignal(bool, str, object)  # ok, msg, renamed_from_stem | None

    def __init__(
        self,
        manager: OverlayManager,
        candidate: OverlayCandidate,
        dest_cfg: Path,
        do_rename: bool = False,
        enable_overlay: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.manager = manager
        self.candidate = candidate
        self.dest_cfg = dest_cfg
        self.do_rename = do_rename
        self.enable_overlay = enable_overlay

    def run(self) -> None:
        try:
            if (
                self.candidate.source_kind == "config"
                and self.candidate.config_path is not None
                and self.candidate.config_path.is_file()
            ):
                if self.do_rename:
                    rename_config(self.candidate.config_path, self.dest_cfg)
                    self.finished_apply.emit(
                        True,
                        tr(
                            "Конфиг «{src}» переименован в «{dest}»",
                            src=self.candidate.name,
                            dest=self.dest_cfg.stem,
                        ),
                        self.candidate.name,
                    )
                else:
                    duplicate_config(self.candidate.config_path, self.dest_cfg)
                    self.finished_apply.emit(
                        True,
                        tr("Продублирован конфиг из «{src}»", src=self.candidate.name),
                        None,
                    )
            elif (
                self.candidate.bezel_cfg_path is not None
                and self.candidate.bezel_cfg_path.is_file()
            ):
                create_config_for_bezel(
                    self.candidate.bezel_cfg_path,
                    self.dest_cfg,
                    self.manager.retroarch_dir,
                    enable_overlay=self.enable_overlay,
                )
                self.finished_apply.emit(
                    True,
                    tr("Создан конфиг для GameBezel «{name}»", name=self.candidate.name),
                    None,
                )
            else:
                self.finished_apply.emit(
                    False, tr("Файл источника не найден на диске"), None
                )
        except Exception as exc:
            self.finished_apply.emit(False, str(exc), None)


class _BezelIndexWorker(QThread):
    finished_names = pyqtSignal(str, object)  # repo_name, list[str]
    error_occurred = pyqtSignal(str, str)

    def __init__(
        self,
        bezel_client: BezelProjectClient,
        repo_name: str,
        force_refresh: bool,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.bezel_client = bezel_client
        self.repo_name = repo_name
        self.force_refresh = force_refresh

    def run(self) -> None:
        try:
            names = self.bezel_client.get_bezel_names(
                force_refresh=self.force_refresh, repo_name=self.repo_name
            )
            try:
                self.bezel_client.get_system_bezels(
                    force_refresh=False, repo_name=self.repo_name
                )
            except Exception:
                pass
            self.finished_names.emit(self.repo_name, names)
        except Exception as exc:
            self.error_occurred.emit(self.repo_name, str(exc))


class _SystemBezelsWorker(QThread):
    finished_system_bezels = pyqtSignal(str, object)  # repo_name, list[str]
    error_occurred = pyqtSignal(str, str)

    def __init__(
        self,
        bezel_client: BezelProjectClient,
        repo_name: str,
        force_refresh: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.bezel_client = bezel_client
        self.repo_name = repo_name
        self.force_refresh = force_refresh

    def run(self) -> None:
        try:
            stems = self.bezel_client.get_system_bezels(
                force_refresh=self.force_refresh, repo_name=self.repo_name
            )
            self.finished_system_bezels.emit(self.repo_name, stems)
        except Exception as exc:
            self.error_occurred.emit(self.repo_name, str(exc))


class _BezelPreviewWorker(QThread):
    loaded = pyqtSignal(str, str, object)  # repo_name, bezel_stem, bytes | None

    def __init__(
        self,
        bezel_client: BezelProjectClient,
        repo_name: str,
        bezel_stem: str,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.bezel_client = bezel_client
        self.repo_name = repo_name
        self.bezel_stem = bezel_stem

    def run(self) -> None:
        try:
            data = self.bezel_client.download_bezel_png(
                self.bezel_stem, repo_name=self.repo_name
            )
            self.loaded.emit(self.repo_name, self.bezel_stem, data)
        except Exception:
            self.loaded.emit(self.repo_name, self.bezel_stem, None)


class _SSBezelSearchWorker(QThread):
    finished_results = pyqtSignal(int, object)
    error_occurred = pyqtSignal(int, str)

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


_MAX_IMAGE_DOWNLOAD_BYTES = 32 * 1024 * 1024


def _download_url_bytes(
    url: str,
    *,
    timeout: int = 25,
    max_bytes: int = _MAX_IMAGE_DOWNLOAD_BYTES,
) -> bytes:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError(tr("Недопустимый URL изображения"))
    resp = requests.get(
        url,
        headers={"User-Agent": USER_AGENT},
        timeout=timeout,
        stream=True,
    )
    try:
        resp.raise_for_status()
        chunks: list[bytes] = []
        total = 0
        for chunk in resp.iter_content(chunk_size=64 * 1024):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(tr("Файл изображения превышает допустимый размер"))
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        resp.close()


class _UrlImageWorker(QThread):
    loaded = pyqtSignal(str, object, str)  # key, bytes | None, error

    def __init__(self, key: str, url: str, timeout: int = 25, parent=None) -> None:
        super().__init__(parent)
        self.key = key
        self.url = url
        self.timeout = timeout

    def run(self) -> None:
        try:
            data = _download_url_bytes(self.url, timeout=self.timeout)
            if not data:
                self.loaded.emit(self.key, None, tr("Сервер вернул пустой файл"))
                return
            self.loaded.emit(self.key, data, "")
        except Exception as exc:
            self.loaded.emit(self.key, None, _redact_secrets(str(exc)))


class _CreateOverlayWorker(QThread):
    finished_create = pyqtSignal(bool, str)

    def __init__(
        self,
        *,
        retroarch_dir: Path,
        core_dir: str,
        bezels_subdir: str,
        rom_stem: str,
        bezel_name: str,
        enable_overlay: bool = True,
        raw_bytes: bytes | None = None,
        bezel_client: BezelProjectClient | None = None,
        bezel_repo: str | None = None,
        bezel_stem: str | None = None,
        download_url: str | None = None,
        local_bezel_cfg: Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.retroarch_dir = retroarch_dir
        self.core_dir = core_dir
        self.bezels_subdir = bezels_subdir
        self.rom_stem = rom_stem
        self.bezel_name = bezel_name
        self.enable_overlay = enable_overlay
        self.raw_bytes = raw_bytes
        self.bezel_client = bezel_client
        self.bezel_repo = bezel_repo
        self.bezel_stem = bezel_stem
        self.download_url = download_url
        self.local_bezel_cfg = local_bezel_cfg

    def run(self) -> None:
        try:
            if self.local_bezel_cfg is not None and self.local_bezel_cfg.is_file():
                config_root = (self.retroarch_dir / "config").resolve()
                dest_cfg = self.retroarch_dir / "config" / self.core_dir / f"{self.rom_stem}.cfg"
                if not dest_cfg.resolve().is_relative_to(config_root):
                    raise ValueError(f"Config path escapes config root: {dest_cfg}")
                create_config_for_bezel(
                    self.local_bezel_cfg,
                    dest_cfg,
                    self.retroarch_dir,
                    enable_overlay=self.enable_overlay,
                )
                self.finished_create.emit(
                    True,
                    tr(
                        "Привязан оверлей ({bezel}) к конфигу ({cfg})",
                        bezel=self.local_bezel_cfg.name,
                        cfg=dest_cfg.name,
                    ),
                )
                return

            data = self.raw_bytes
            if data is None and self.bezel_client is not None and self.bezel_stem:
                data = self.bezel_client.download_bezel_png(
                    self.bezel_stem, repo_name=self.bezel_repo
                )
            elif data is None and self.download_url:
                data = _download_url_bytes(self.download_url, timeout=25)

            if not data:
                self.finished_create.emit(
                    False, tr("Не удалось получить изображение оверлея")
                )
                return

            cfg_path, bezel_cfg, _ = create_new_overlay_from_image(
                image_bytes=data,
                rom_stem=self.rom_stem,
                retroarch_dir=self.retroarch_dir,
                core_dir=self.core_dir,
                bezels_subdir=self.bezels_subdir,
                bezel_name=self.bezel_name,
                enable_overlay=self.enable_overlay,
            )
            self.finished_create.emit(
                True,
                tr(
                    "Созданы оверлей ({bezel}) и конфиг ({cfg})",
                    bezel=bezel_cfg.name,
                    cfg=cfg_path.name,
                ),
            )
        except Exception as exc:
            self.finished_create.emit(False, _redact_secrets(str(exc)))


class OverlayDialog(QDialog):
    """Modal dialog for picking, renaming, duplicating, downloading, or creating an overlay."""

    overlay_applied = pyqtSignal()

    def __init__(
        self,
        item: OverlayGameItem,
        manager: OverlayManager,
        bezel_client: BezelProjectClient,
        ss_client: ScreenScraperClient | None = None,
        fuzzy_threshold: float = 0.85,
        bezel_repo: str = "bezelproject-PSX",
        ss_system_id: str = "57",
        prefer_rename: bool = True,
        protected_cfg_stems: set[str] | None = None,
        enable_overlay_flag: bool = True,
        is_platform_mode: bool = False,
        protected_cfg_keys: set[tuple[str, str]] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.item = item
        self.manager = manager
        self.bezel_client = bezel_client
        self.ss_client = ss_client
        self.fuzzy_threshold = fuzzy_threshold
        self.prefer_rename = prefer_rename
        self.target_core_dir = item.core_dir or manager.core_dir
        self.protected_cfg_stems = {s.casefold() for s in (protected_cfg_stems or set())}
        self.protected_cfg_keys = {
            (c.casefold(), s.casefold()) for c, s in (protected_cfg_keys or set())
        }
        self.enable_overlay_flag = enable_overlay_flag
        self.is_platform_mode = is_platform_mode
        self.ss_system_id = ss_system_id

        self.applied = False
        self.renamed_from_stem: str | None = None
        self._stopping = False

        self._local_candidates: list[OverlayCandidate] = []
        self._local_preview_worker: _LocalOverlayPreviewWorker | None = None
        self._local_preview_target: tuple[str, str] | None = None
        self._apply_local_worker: _ApplyLocalWorker | None = None

        self._bezel_items: list[tuple[str, float | None]] = []
        self._bezel_index_worker: _BezelIndexWorker | None = None
        self._bezel_preview_worker: _BezelPreviewWorker | None = None
        self._bezel_preview_target: tuple[str, str] | None = None
        self._bezel_preview_bytes: dict[tuple[str, str], bytes] = {}
        self._sys_bezels_worker: _SystemBezelsWorker | None = None
        self._sys_bezel_choices: list[tuple[str, str, str | Path]] = []
        self._active_sys_preview_stem: str | None = None

        self._ss_games: list[ScreenScraperGame] = []
        self._ss_search_gen: int = 0
        self._ss_search_worker: _SSBezelSearchWorker | None = None
        self._ss_preview_worker: _UrlImageWorker | None = None
        self._ss_preview_target: str | None = None
        self._ss_preview_bytes: dict[str, bytes] = {}

        self._custom_bytes: bytes | None = None
        self._url_worker: _UrlImageWorker | None = None
        self._create_worker: _CreateOverlayWorker | None = None

        self._initial_bezel_repo = bezel_repo.strip() or "bezelproject-PSX"
        self.bezel_client.set_repo(self._initial_bezel_repo)

        self.setWindowTitle(tr("Подбор оверлея — {label}", label=item.label))
        self.setWindowIcon(fa_icon("tv", "primary"))
        self.resize(1080, 740)

        self._local_search_timer = QTimer(self)
        self._local_search_timer.setSingleShot(True)
        self._local_search_timer.setInterval(120)
        self._local_search_timer.timeout.connect(
            lambda: self._apply_local_search(self.local_search_edit.text())
        )

        self._bezel_search_timer = QTimer(self)
        self._bezel_search_timer.setSingleShot(True)
        self._bezel_search_timer.setInterval(120)
        self._bezel_search_timer.timeout.connect(
            lambda: self._apply_bezel_search(self.bezel_search_edit.text())
        )

        self._local_timer = QTimer(self)
        self._local_timer.setSingleShot(True)
        self._local_timer.setInterval(180)
        self._local_timer.timeout.connect(self._fetch_local_preview)

        self._bezel_timer = QTimer(self)
        self._bezel_timer.setSingleShot(True)
        self._bezel_timer.setInterval(220)
        self._bezel_timer.timeout.connect(self._fetch_bezel_preview)

        self._ss_timer = QTimer(self)
        self._ss_timer.setSingleShot(True)
        self._ss_timer.setInterval(220)
        self._ss_timer.timeout.connect(self._fetch_ss_preview)

        self._build_ui()
        self._populate_local_initial()
        self._refresh_sys_bezel_combo()

        if self.bezel_client.has_cached_names(self._initial_bezel_repo):
            self._populate_bezel_initial()
            if not self.bezel_client.has_cached_system_bezels(self._initial_bezel_repo):
                self._load_system_bezels(force_refresh=False)

        if (item.suggestion is None or item.suggestion.score < self.fuzzy_threshold) and self._initial_bezel_repo:
            self.tabs.setCurrentIndex(1)

    def _cleaned_title(self) -> str:
        base = " ".join(PARENS_BRACKETS_RE.sub(" ", self.item.rom_stem or self.item.label).split())
        return base or self.item.label

    def _can_rename_candidate(self, cand: OverlayCandidate | None) -> bool:
        if not self.prefer_rename or cand is None:
            return False
        if cand.source_kind != "config" or cand.config_path is None:
            return False
        cand_key = (cand.config_path.parent.name.casefold(), cand.name.casefold())
        item_key = (self.target_core_dir.casefold(), self.item.rom_stem.casefold())
        if cand_key == item_key:
            return False
        if self.protected_cfg_keys:
            return cand_key not in self.protected_cfg_keys
        if cand.config_path.parent.name.casefold() == self.target_core_dir.casefold():
            return cand.name.casefold() not in self.protected_cfg_stems
        return True

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        hdr = QLabel(
            f"<b>{escape_html(tr('Игра / Цель:'))}</b> {escape_html(self.item.label)} &nbsp;|&nbsp; "
            f"<b>{escape_html(tr('Ядро:'))}</b> <code>{escape_html(self.target_core_dir)}</code> &nbsp;|&nbsp; "
            f"<b>{escape_html(tr('Имя конфига:'))}</b> <code>{escape_html(self.item.rom_stem)}.cfg</code><br>"
            f"<b>{escape_html(tr('Путь к конфигу:'))}</b> <code>{escape_html(str(self.item.config_path))}</code>"
        )
        hdr.setWordWrap(True)
        root.addWidget(hdr)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_local_tab()
        self._build_bezel_project_tab()
        self._build_screenscraper_tab()
        self._build_custom_tab()

        bottom = QHBoxLayout()
        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        bottom.addWidget(self.status_lbl, 1)

        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(self.reject)
        bottom.addWidget(btn_close)
        root.addLayout(bottom)

    @staticmethod
    def _make_preview_label(placeholder: str) -> QLabel:
        lbl = QLabel(placeholder)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setMinimumSize(360, 203)
        lbl.setStyleSheet("border: 1px solid #555; background: #181818; color: #aaa;")
        return lbl

    @staticmethod
    def _render_image_to_label(label: QLabel, data: bytes | QImage | None, fallback: str) -> None:
        pix = QPixmap()
        if isinstance(data, QImage) and not data.isNull():
            pix = QPixmap.fromImage(data)
        elif isinstance(data, (bytes, bytearray)) and data:
            pix.loadFromData(bytes(data))
        if not pix.isNull():
            scaled = pix.scaled(
                max(340, label.width() - 6),
                max(190, label.height() - 6),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            label.setPixmap(scaled)
            label.setText("")
            return
        label.setPixmap(QPixmap())
        label.setText(fallback)

    def _set_status(self, text: str, color: str = "#aaa") -> None:
        self.status_lbl.setStyleSheet(f"color: {color};")
        self.status_lbl.setText(text)

    # ------------------------------------------------------------------
    # Tab 0: Local GameBezels / Core configs
    # ------------------------------------------------------------------

    def _build_local_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        search_row = QHBoxLayout()
        search_row.addWidget(QLabel(tr("Поиск среди локальных:")))
        self.local_search_edit = QLineEdit()
        self.local_search_edit.setPlaceholderText(tr("Название игры или региона..."))
        self.local_search_edit.textChanged.connect(lambda: self._local_search_timer.start())
        search_row.addWidget(self.local_search_edit, 1)

        btn_auto = QPushButton(tr("Автоподбор"))
        btn_auto.setIcon(fa_icon("wand-magic-sparkles", "accent"))
        btn_auto.clicked.connect(self._populate_local_initial)
        search_row.addWidget(btn_auto)
        layout.addLayout(search_row)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.local_table = QTableWidget(0, 3)
        self.local_table.setHorizontalHeaderLabels(
            [tr("Название"), tr("Источник"), tr("Сходство")]
        )
        self.local_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.local_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.local_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.local_table,
            [310, 150, 85],
            on_sort=lambda perm: reorder_list_inplace(self._local_candidates, perm),
        )
        self.local_table.itemSelectionChanged.connect(self._on_local_selection_changed)
        self.local_table.doubleClicked.connect(self._apply_selected_local)
        splitter.addWidget(self.local_table)

        right = QWidget()
        rv = QVBoxLayout(right)
        self.local_info_lbl = QLabel(tr("Выберите вариант слева для предпросмотра"))
        self.local_info_lbl.setWordWrap(True)
        rv.addWidget(self.local_info_lbl)

        self.local_preview_lbl = self._make_preview_label(tr("Нет превью"))
        rv.addWidget(self.local_preview_lbl, 1)

        self.btn_apply_local = QPushButton(tr("Привязать / Продублировать конфиг"))
        self.btn_apply_local.setIcon(fa_icon("check", "success"))
        self.btn_apply_local.setEnabled(False)
        self.btn_apply_local.clicked.connect(self._apply_selected_local)
        rv.addWidget(self.btn_apply_local)
        splitter.addWidget(right)
        splitter.setSizes([580, 420])

        layout.addWidget(splitter, 1)
        self.tabs.addTab(
            tab,
            fa_icon("folder-open", "folder"),
            f"{tr('Локальные')} ({self.manager.bezels_subdir} / {self.manager.core_dir})",
        )

    def _populate_local_initial(self) -> None:
        self._local_search_timer.stop()
        self.local_search_edit.blockSignals(True)
        self.local_search_edit.clear()
        self.local_search_edit.blockSignals(False)
        cands = self.manager.match_overlay(self.item.label, self.item.rom_path, top_n=50)
        self._set_local_candidates(cands)

    def _apply_local_search(self, text: str) -> None:
        if not text.strip():
            self._set_local_candidates(
                self.manager.match_overlay(self.item.label, self.item.rom_path, top_n=50)
            )
        else:
            self._set_local_candidates(self.manager.search_local(text, limit=80))

    def _set_local_candidates(self, candidates: list[OverlayCandidate]) -> None:
        self._local_candidates = candidates
        self.local_table.blockSignals(True)
        self.local_table.setUpdatesEnabled(False)
        try:
            self.local_table.setRowCount(len(candidates))
            for row, c in enumerate(candidates):
                name_item = QTableWidgetItem(c.name)
                name_item.setToolTip(c.reason)
                kind_item = QTableWidgetItem(
                    tr(
                        "Конфиг {core}",
                        core=c.config_path.parent.name
                        if c.config_path is not None
                        else self.target_core_dir,
                    )
                    if c.source_kind == "config"
                    else "GameBezel"
                )
                kind_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                score_item = QTableWidgetItem(f"{c.score:.0%}")
                score_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.local_table.setItem(row, 0, name_item)
                self.local_table.setItem(row, 1, kind_item)
                self.local_table.setItem(row, 2, score_item)
            if candidates:
                self.local_table.selectRow(0)
        finally:
            self.local_table.setUpdatesEnabled(True)
            self.local_table.blockSignals(False)
        self._on_local_selection_changed()

    def _selected_local_candidate(self) -> OverlayCandidate | None:
        row = self.local_table.currentRow()
        if 0 <= row < len(self._local_candidates):
            return self._local_candidates[row]
        return None

    def _on_local_selection_changed(self) -> None:
        cand = self._selected_local_candidate()
        self.btn_apply_local.setEnabled(cand is not None)
        if not cand:
            self._local_preview_target = None
            self.local_info_lbl.setText(tr("Нет совпадений"))
            self.btn_apply_local.setText(tr("Привязать / Продублировать конфиг"))
            self._render_image_to_label(self.local_preview_lbl, None, tr("Нет превью"))
            return

        will_rename = self._can_rename_candidate(cand)
        self.btn_apply_local.setText(
            tr("Переименовать конфиг")
            if will_rename
            else tr("Продублировать / Привязать конфиг")
        )
        kind_text = (
            tr("существующий .cfg")
            if cand.source_kind == "config"
            else "GameBezel .cfg"
        )
        self.local_info_lbl.setText(
            f"<b>{escape_html(cand.name)}</b><br>{escape_html(kind_text)} • {escape_html(cand.reason)}"
        )
        self.local_preview_lbl.setPixmap(QPixmap())
        self.local_preview_lbl.setText(tr("Загрузка превью..."))
        self._local_timer.start()

    def _fetch_local_preview(self) -> None:
        cand = self._selected_local_candidate()
        if not cand:
            return
        self._local_preview_target = (cand.source_kind, cand.name)
        if self._local_preview_worker is not None:
            return
        worker = _LocalOverlayPreviewWorker(self.manager, cand, parent=self)
        worker.loaded.connect(self._on_local_preview_loaded)
        worker.finished.connect(self._on_local_preview_worker_done)
        self._local_preview_worker = worker
        worker.start()

    def _on_local_preview_worker_done(self) -> None:
        if self._local_preview_worker is not None:
            self._local_preview_worker.deleteLater()
            self._local_preview_worker = None
        if not self._stopping and self._local_preview_target is not None:
            cand = self._selected_local_candidate()
            if (
                cand is not None
                and (cand.source_kind, cand.name) == self._local_preview_target
                and self.local_preview_lbl.pixmap().isNull()
                and self.local_preview_lbl.text() == tr("Загрузка превью...")
            ):
                self._fetch_local_preview()

    def _on_local_preview_loaded(
        self, kind: str, name: str, img: object, _png_path: object
    ) -> None:
        if (kind, name) != self._local_preview_target:
            return
        self._render_image_to_label(
            self.local_preview_lbl,
            img if isinstance(img, QImage) else None,
            tr("PNG оверлея не найден на диске"),
        )

    def _apply_selected_local(self) -> None:
        cand = self._selected_local_candidate()
        if not cand or self._apply_local_worker is not None:
            return
        self.btn_apply_local.setEnabled(False)
        do_rename = self._can_rename_candidate(cand)
        self._set_status(
            tr("Переименование конфига...") if do_rename else tr("Сохранение конфига...")
        )
        worker = _ApplyLocalWorker(
            self.manager,
            cand,
            self.item.config_path,
            do_rename=do_rename,
            enable_overlay=self.enable_overlay_flag,
            parent=self,
        )
        worker.finished_apply.connect(self._on_local_apply_finished)
        worker.finished.connect(self._on_local_apply_worker_done)
        self._apply_local_worker = worker
        worker.start()

    def _on_local_apply_worker_done(self) -> None:
        if self._apply_local_worker is not None:
            self._apply_local_worker.deleteLater()
            self._apply_local_worker = None

    def _on_local_apply_finished(
        self, ok: bool, message: str, renamed_from: object
    ) -> None:
        if ok and isinstance(renamed_from, str) and renamed_from:
            self.renamed_from_stem = renamed_from
        self._on_apply_finished(ok, message)

    # ------------------------------------------------------------------
    # Tab 1: The Bezel Project (GitHub)
    # ------------------------------------------------------------------

    def _build_bezel_project_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        repo_row = QHBoxLayout()
        repo_row.addWidget(QLabel(tr("Репозиторий BezelProject:")))
        self.bezel_repo_combo = SearchableComboBox()
        self.bezel_repo_combo.setEditable(True)
        self.bezel_repo_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        completer = QCompleter(self.bezel_repo_combo.model(), self.bezel_repo_combo)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.bezel_repo_combo.setCompleter(completer)

        prof = get_platform_profile(self.item.playlist_name)
        repos = set(self.bezel_client.list_available_repos(force_refresh=False))
        for r in (
            self._initial_bezel_repo,
            prof.theme_repo,
            prof.sa_repo,
            "bezelproject-PSX",
            "bezelproject-MAME",
            "bezelproject-Atomiswave",
            "bezelproject-Naomi",
        ):
            if r:
                repos.add(r)
        self.bezel_repo_combo.addItems(sorted(repos, key=str.casefold))
        idx = self.bezel_repo_combo.findText(self._initial_bezel_repo, Qt.MatchFlag.MatchFixedString)
        if idx >= 0:
            self.bezel_repo_combo.setCurrentIndex(idx)
        else:
            self.bezel_repo_combo.setEditText(self._initial_bezel_repo)
        self.bezel_repo_combo.activated.connect(self._on_bezel_repo_changed)
        repo_row.addWidget(self.bezel_repo_combo, 1)

        has_cached = self.bezel_client.has_cached_names(self._initial_bezel_repo)
        self.btn_bezel_catalog = QPushButton(
            tr("Обновить каталог") if has_cached else tr("Загрузить каталог GitHub")
        )
        self.btn_bezel_catalog.setIcon(fa_icon("cloud-arrow-down", "primary"))
        self.btn_bezel_catalog.clicked.connect(
            lambda: self._load_bezel_catalog(
                force_refresh=self.bezel_client.has_cached_names(self._current_bezel_repo())
            )
        )
        repo_row.addWidget(self.btn_bezel_catalog)
        layout.addLayout(repo_row)

        sys_row = QHBoxLayout()
        sys_row.addWidget(QLabel(tr("Универсальный оверлей системы:")))
        self.sys_bezel_combo = SearchableComboBox()
        self.sys_bezel_combo.setToolTip(
            tr("Общий оверлей платформы — удобно применять, если для игры нет отдельной обложки")
        )
        sys_row.addWidget(self.sys_bezel_combo, 1)

        self.btn_sys_bezel_load = QPushButton(tr("Найти"))
        self.btn_sys_bezel_load.setIcon(fa_icon("magnifying-glass", "primary"))
        self.btn_sys_bezel_load.setToolTip(
            tr("Загрузить список универсальных оверлеев для выбранного репозитория с GitHub")
        )
        self.btn_sys_bezel_load.clicked.connect(
            lambda: self._load_system_bezels(
                force_refresh=self.bezel_client.has_cached_system_bezels(
                    self._current_bezel_repo()
                )
            )
        )
        sys_row.addWidget(self.btn_sys_bezel_load)

        self.btn_sys_bezel_preview = QPushButton(tr("Превью"))
        self.btn_sys_bezel_preview.setIcon(fa_icon("image", "primary"))
        self.btn_sys_bezel_preview.setEnabled(False)
        self.btn_sys_bezel_preview.clicked.connect(self._preview_selected_sys_bezel)
        sys_row.addWidget(self.btn_sys_bezel_preview)

        self.btn_sys_bezel_apply = QPushButton(tr("Применить универсальный"))
        self.btn_sys_bezel_apply.setIcon(fa_icon("check", "success"))
        self.btn_sys_bezel_apply.setEnabled(False)
        self.btn_sys_bezel_apply.clicked.connect(self._apply_selected_sys_bezel)
        sys_row.addWidget(self.btn_sys_bezel_apply)
        layout.addLayout(sys_row)

        top = QHBoxLayout()
        top.addWidget(QLabel(tr("Поиск оверлея:")))
        self.bezel_search_edit = QLineEdit(self._cleaned_title())
        self.bezel_search_edit.setPlaceholderText(tr("Название игры..."))
        self.bezel_search_edit.textChanged.connect(lambda: self._bezel_search_timer.start())
        top.addWidget(self.bezel_search_edit, 1)
        layout.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.bezel_table = QTableWidget(0, 2)
        self.bezel_table.setHorizontalHeaderLabels(
            [tr("Оверлей (thebezelproject)"), tr("Сходство")]
        )
        self.bezel_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.bezel_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.bezel_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.bezel_table,
            [440, 90],
            on_sort=lambda perm: reorder_list_inplace(self._bezel_items, perm),
        )
        self.bezel_table.itemSelectionChanged.connect(self._on_bezel_selection_changed)
        splitter.addWidget(self.bezel_table)

        right = QWidget()
        rv = QVBoxLayout(right)
        self.bezel_info_lbl = QLabel(
            tr(
                "Нажмите «Загрузить каталог GitHub», чтобы загрузить {repo}",
                repo=self._initial_bezel_repo,
            )
            if not has_cached
            else tr("Выберите оверлей слева")
        )
        self.bezel_info_lbl.setWordWrap(True)
        rv.addWidget(self.bezel_info_lbl)

        self.bezel_preview_lbl = self._make_preview_label(tr("Нет превью"))
        rv.addWidget(self.bezel_preview_lbl, 1)

        self.btn_bezel_download = QPushButton(tr("Скачать оверлей и создать конфиг"))
        self.btn_bezel_download.setIcon(fa_icon("download", "success"))
        self.btn_bezel_download.setEnabled(False)
        self.btn_bezel_download.clicked.connect(self._download_selected_bezel)
        rv.addWidget(self.btn_bezel_download)
        splitter.addWidget(right)
        splitter.setSizes([580, 420])

        layout.addWidget(splitter, 1)
        self.tabs.addTab(tab, fa_icon("tv", "primary"), "The Bezel Project (GitHub)")

    def _current_bezel_repo(self) -> str:
        return self.bezel_repo_combo.currentText().strip() or self._initial_bezel_repo

    def _on_bezel_repo_changed(self, _index: int) -> None:
        repo = self._current_bezel_repo()
        self.bezel_client.set_repo(repo)
        self._refresh_sys_bezel_combo()
        if self.bezel_client.has_cached_names(repo):
            self.btn_bezel_catalog.setText(tr("Обновить каталог"))
            self._populate_bezel_initial()
            if not self.bezel_client.has_cached_system_bezels(repo):
                self._load_system_bezels(force_refresh=False)
        else:
            self.btn_bezel_catalog.setText(tr("Загрузить каталог GitHub"))
            self._set_bezel_rows([])
            self._load_bezel_catalog(force_refresh=False)

    def _refresh_sys_bezel_combo(self) -> None:
        repo = self._current_bezel_repo()
        remote_stems = self.bezel_client.get_cached_system_bezels(repo)
        local_items = list_local_system_overlays(
            self.manager.retroarch_dir,
            self.manager.bezels_subdir,
            known_system_stems=set(remote_stems),
        )
        choices: list[tuple[str, str, str | Path]] = []
        for stem in remote_stems:
            choices.append(("remote", f"{stem} (GitHub: {repo})", stem))
        for stem, cfg_path in local_items:
            choices.append(("local_cfg", f"{stem} ({tr('локальный .cfg')})", cfg_path))

        prev_idx = self.sys_bezel_combo.currentIndex()
        prev_val = (
            self._sys_bezel_choices[prev_idx][2]
            if 0 <= prev_idx < len(self._sys_bezel_choices)
            else None
        )
        self._sys_bezel_choices = choices
        self.sys_bezel_combo.blockSignals(True)
        self.sys_bezel_combo.clear()
        if choices:
            for _kind, label, _val in choices:
                self.sys_bezel_combo.addItem(label)
            if prev_val is not None:
                for i, (_kind, _label, val) in enumerate(choices):
                    if val == prev_val:
                        self.sys_bezel_combo.setCurrentIndex(i)
                        break
            else:
                is_vert = (
                    False
                    if self.is_platform_mode
                    else is_vertical_game(
                        self.manager.retroarch_dir,
                        self.item.playlist_name,
                        self.item.label,
                        getattr(self.item, "sanitized_name", ""),
                    )
                )
                target_kw = "vertical" if is_vert else "horizontal"
                chosen_idx = -1
                for i, (_kind, label, _val) in enumerate(choices):
                    if target_kw in label.casefold():
                        chosen_idx = i
                        break
                if chosen_idx < 0 and not is_vert:
                    for i, (_kind, label, _val) in enumerate(choices):
                        if "vertical" not in label.casefold():
                            chosen_idx = i
                            break
                if chosen_idx >= 0:
                    self.sys_bezel_combo.setCurrentIndex(chosen_idx)
        else:
            self.sys_bezel_combo.addItem(tr("Не загружено — нажмите «Найти»"))
        self.sys_bezel_combo.blockSignals(False)

        has_choices = bool(choices)
        self.btn_sys_bezel_preview.setEnabled(has_choices)
        self.btn_sys_bezel_apply.setEnabled(has_choices)

    def _selected_sys_bezel(self) -> tuple[str, str, str | Path] | None:
        idx = self.sys_bezel_combo.currentIndex()
        if 0 <= idx < len(self._sys_bezel_choices):
            return self._sys_bezel_choices[idx]
        return None

    def _load_system_bezels(self, force_refresh: bool) -> None:
        if self._sys_bezels_worker is not None:
            return
        repo = self._current_bezel_repo()
        self.btn_sys_bezel_load.setEnabled(False)
        self._set_status(tr("Поиск универсальных оверлеев в {repo}...", repo=repo))
        worker = _SystemBezelsWorker(
            self.bezel_client, repo_name=repo, force_refresh=force_refresh, parent=self
        )
        worker.finished_system_bezels.connect(self._on_system_bezels_loaded)
        worker.error_occurred.connect(self._on_system_bezels_error)
        worker.finished.connect(self._on_sys_bezels_worker_done)
        self._sys_bezels_worker = worker
        worker.start()

    def _on_sys_bezels_worker_done(self) -> None:
        if self._sys_bezels_worker is not None:
            self._sys_bezels_worker.deleteLater()
            self._sys_bezels_worker = None
        self.btn_sys_bezel_load.setEnabled(True)

    def _on_system_bezels_loaded(self, repo_name: str, stems: object) -> None:
        if repo_name != self._current_bezel_repo():
            return
        count = len(stems) if isinstance(stems, list) else 0
        self._refresh_sys_bezel_combo()
        if count:
            self._set_status(
                tr("Найдено универсальных оверлеев в {repo}: {count}.", repo=repo_name, count=count),
                "#7bd88f",
            )
            if self.bezel_client.has_cached_names(repo_name):
                self._populate_bezel_initial()
        else:
            self._set_status(
                tr("В {repo} универсальные оверлеи не найдены.", repo=repo_name),
                "#e0b46b",
            )

    def _on_system_bezels_error(self, repo_name: str, message: str) -> None:
        self._set_status(
            tr(
                "Ошибка поиска универсальных оверлеев ({repo}): {error}",
                repo=repo_name,
                error=message,
            ),
            "#d97777",
        )

    def _preview_selected_sys_bezel(self) -> None:
        sel = self._selected_sys_bezel()
        if not sel:
            return
        kind, label, value = sel
        if kind == "local_cfg":
            self._active_sys_preview_stem = None
            cfg_path = Path(value)
            png_path = parse_overlay_png_path(cfg_path)
            self.bezel_info_lbl.setText(
                f"<b>{escape_html(tr('Универсальный оверлей:'))}</b> {escape_html(label)}"
            )
            raw: bytes | None = None
            if png_path is not None and png_path.is_file():
                try:
                    raw = png_path.read_bytes()
                except OSError:
                    raw = None
            self._render_image_to_label(
                self.bezel_preview_lbl, raw, tr("PNG локального оверлея не найден")
            )
            return

        stem = str(value)
        repo = self._current_bezel_repo()
        self._active_sys_preview_stem = stem
        self.bezel_info_lbl.setText(
            f"<b>{escape_html(tr('Универсальный оверлей:'))} {escape_html(stem)}.png</b> ({escape_html(repo)})"
        )
        cached = self._bezel_preview_bytes.get((repo, stem))
        if cached:
            self._render_image_to_label(self.bezel_preview_lbl, cached, tr("Ошибка изображения"))
            return
        self.bezel_preview_lbl.setPixmap(QPixmap())
        self.bezel_preview_lbl.setText(tr("Загрузка превью с GitHub..."))
        self._fetch_bezel_preview()

    def _apply_selected_sys_bezel(self) -> None:
        sel = self._selected_sys_bezel()
        if not sel or self._create_worker is not None:
            return
        kind, _label, value = sel
        self.btn_sys_bezel_apply.setEnabled(False)
        self.btn_bezel_download.setEnabled(False)

        if kind == "local_cfg":
            cfg_path = Path(value)
            self._set_status(tr("Привязка универсального оверлея {name}...", name=cfg_path.name))
            worker = _CreateOverlayWorker(
                retroarch_dir=self.manager.retroarch_dir,
                core_dir=self.target_core_dir,
                bezels_subdir=self.manager.bezels_subdir,
                rom_stem=self.item.rom_stem,
                bezel_name=cfg_path.stem,
                enable_overlay=self.enable_overlay_flag,
                local_bezel_cfg=cfg_path,
                parent=self,
            )
        else:
            stem = str(value)
            repo = self._current_bezel_repo()
            cached = self._bezel_preview_bytes.get((repo, stem))
            self._set_status(tr("Скачивание универсального оверлея {name}.png...", name=stem))
            worker = _CreateOverlayWorker(
                retroarch_dir=self.manager.retroarch_dir,
                core_dir=self.target_core_dir,
                bezels_subdir=self.manager.bezels_subdir,
                rom_stem=self.item.rom_stem,
                bezel_name=stem.replace("_", " "),
                enable_overlay=self.enable_overlay_flag,
                raw_bytes=cached,
                bezel_client=self.bezel_client if cached is None else None,
                bezel_repo=repo,
                bezel_stem=stem,
                parent=self,
            )
        worker.finished_create.connect(self._on_apply_finished)
        worker.finished.connect(self._on_create_worker_done)
        self._create_worker = worker
        worker.start()

    def _on_create_worker_done(self) -> None:
        if self._create_worker is not None:
            self._create_worker.deleteLater()
            self._create_worker = None

    def _load_bezel_catalog(self, force_refresh: bool) -> None:
        if self._bezel_index_worker is not None:
            return
        repo = self._current_bezel_repo()
        self.btn_bezel_catalog.setEnabled(False)
        self._set_status(tr("Загрузка каталога {repo} с GitHub...", repo=repo))
        worker = _BezelIndexWorker(
            self.bezel_client, repo_name=repo, force_refresh=force_refresh, parent=self
        )
        worker.finished_names.connect(self._on_bezel_catalog_loaded)
        worker.error_occurred.connect(self._on_bezel_catalog_error)
        worker.finished.connect(self._on_bezel_catalog_worker_done)
        self._bezel_index_worker = worker
        worker.start()

    def _on_bezel_catalog_worker_done(self) -> None:
        if self._bezel_index_worker is not None:
            self._bezel_index_worker.deleteLater()
            self._bezel_index_worker = None
        self.btn_bezel_catalog.setEnabled(True)

    def _on_bezel_catalog_loaded(self, repo_name: str, names: object) -> None:
        self.btn_bezel_catalog.setText(tr("Обновить каталог"))
        if repo_name != self._current_bezel_repo():
            return
        count = len(names) if isinstance(names, list) else 0
        self._refresh_sys_bezel_combo()
        self._set_status(
            tr("Каталог {repo} загружен ({count} оверлеев).", repo=repo_name, count=count),
            "#7bd88f",
        )
        self._populate_bezel_initial()

    def _on_bezel_catalog_error(self, repo_name: str, message: str) -> None:
        self._set_status(
            tr("Ошибка загрузки {repo}: {error}", repo=repo_name, error=message),
            "#d97777",
        )

    def _populate_bezel_initial(self) -> None:
        repo = self._current_bezel_repo()
        if not self.bezel_client.has_cached_names(repo):
            return
        sys_stems = self.bezel_client.get_cached_system_bezels(repo)
        sys_set = set(sys_stems)
        ranked = self.bezel_client.match_bezel(
            self.item.label, self.item.rom_path, top_n=40, repo_name=repo
        )
        needs_sys_top = (
            self.is_platform_mode
            or not ranked
            or ranked[0][1] < self.fuzzy_threshold
        )
        rows: list[tuple[str, float | None]] = []
        if needs_sys_top and sys_stems:
            prefer_vert = (
                False
                if self.is_platform_mode
                else is_vertical_game(
                    self.manager.retroarch_dir,
                    self.item.playlist_name,
                    self.item.label,
                )
            )
            if prefer_vert:
                ordered_sys = sorted(
                    sys_stems,
                    key=lambda s: (0 if "vertical" in s.casefold() else 1, s.casefold()),
                )
            else:
                ordered_sys = sorted(
                    sys_stems,
                    key=lambda s: (
                        0 if "horizontal" in s.casefold() else (1 if "vertical" not in s.casefold() else 2),
                        s.casefold(),
                    ),
                )
            rows.extend((s, -1.0) for s in ordered_sys)

        if ranked:
            rows.extend((name, score) for name, score in ranked if name not in sys_set)
        else:
            q = self.bezel_search_edit.text().strip()
            names = (
                self.bezel_client.search(q, limit=60, repo_name=repo)
                if q
                else self.bezel_client.get_bezel_names(repo_name=repo)[:60]
            )
            rows.extend((n, None) for n in names if n not in sys_set)

        self._set_bezel_rows(rows)

    def _apply_bezel_search(self, text: str) -> None:
        repo = self._current_bezel_repo()
        if not self.bezel_client.has_cached_names(repo):
            return
        q = text.strip()
        if not q:
            self._populate_bezel_initial()
            return
        names = self.bezel_client.search(q, limit=80, repo_name=repo)
        self._set_bezel_rows([(n, None) for n in names])

    def _set_bezel_rows(self, items: list[tuple[str, float | None]]) -> None:
        self._bezel_items = items
        self.bezel_table.blockSignals(True)
        self.bezel_table.setUpdatesEnabled(False)
        try:
            self.bezel_table.setRowCount(len(items))
            for row, (stem, score) in enumerate(items):
                self.bezel_table.setItem(row, 0, QTableWidgetItem(stem))
                if score is not None and score < 0:
                    sc_text = tr("Система")
                elif score is not None:
                    sc_text = f"{score:.0%}"
                else:
                    sc_text = "—"
                sc_item = QTableWidgetItem(sc_text)
                sc_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.bezel_table.setItem(row, 1, sc_item)
            if items:
                self.bezel_table.selectRow(0)
        finally:
            self.bezel_table.setUpdatesEnabled(True)
            self.bezel_table.blockSignals(False)
        self._on_bezel_selection_changed()

    def _selected_bezel_stem(self) -> str | None:
        row = self.bezel_table.currentRow()
        if 0 <= row < len(self._bezel_items):
            return self._bezel_items[row][0]
        return None

    def _on_bezel_selection_changed(self) -> None:
        self._active_sys_preview_stem = None
        stem = self._selected_bezel_stem()
        self.btn_bezel_download.setEnabled(stem is not None)
        if not stem:
            self._bezel_preview_target = None
            self.bezel_info_lbl.setText(tr("Ничего не выбрано"))
            self._render_image_to_label(self.bezel_preview_lbl, None, tr("Нет превью"))
            return
        repo = self._current_bezel_repo()
        self.bezel_info_lbl.setText(f"<b>{escape_html(stem)}.png</b> ({escape_html(repo)})")
        cached = self._bezel_preview_bytes.get((repo, stem))
        if cached:
            self._render_image_to_label(self.bezel_preview_lbl, cached, tr("Ошибка изображения"))
            return
        self.bezel_preview_lbl.setPixmap(QPixmap())
        self.bezel_preview_lbl.setText(tr("Загрузка превью с GitHub..."))
        self._bezel_timer.start()

    def _fetch_bezel_preview(self) -> None:
        stem = self._active_sys_preview_stem or self._selected_bezel_stem()
        if not stem:
            return
        repo = self._current_bezel_repo()
        self._bezel_preview_target = (repo, stem)
        if self._bezel_preview_worker is not None:
            return
        worker = _BezelPreviewWorker(self.bezel_client, repo, stem, parent=self)
        worker.loaded.connect(self._on_bezel_preview_loaded)
        worker.finished.connect(self._on_bezel_preview_worker_done)
        self._bezel_preview_worker = worker
        worker.start()

    def _on_bezel_preview_worker_done(self) -> None:
        if self._bezel_preview_worker is not None:
            self._bezel_preview_worker.deleteLater()
            self._bezel_preview_worker = None
        if not self._stopping and self._bezel_preview_target is not None:
            cur_stem = self._active_sys_preview_stem or self._selected_bezel_stem()
            cur_repo = self._current_bezel_repo()
            if (
                cur_stem
                and (cur_repo, cur_stem) == self._bezel_preview_target
                and (cur_repo, cur_stem) not in self._bezel_preview_bytes
                and self.bezel_preview_lbl.text() == tr("Загрузка превью с GitHub...")
            ):
                self._fetch_bezel_preview()

    def _on_bezel_preview_loaded(self, repo: str, stem: str, raw: object) -> None:
        if isinstance(raw, (bytes, bytearray)) and raw:
            self._bezel_preview_bytes[(repo, stem)] = bytes(raw)
        if (repo, stem) != self._bezel_preview_target:
            return
        self._render_image_to_label(
            self.bezel_preview_lbl,
            bytes(raw) if isinstance(raw, (bytes, bytearray)) else None,
            tr("Не удалось загрузить превью"),
        )

    def _download_selected_bezel(self) -> None:
        stem = self._selected_bezel_stem()
        if not stem or self._create_worker is not None:
            return
        repo = self._current_bezel_repo()
        self.btn_bezel_download.setEnabled(False)
        self._set_status(tr("Скачивание оверлея {name}.png...", name=stem))
        cached = self._bezel_preview_bytes.get((repo, stem))
        worker = _CreateOverlayWorker(
            retroarch_dir=self.manager.retroarch_dir,
            core_dir=self.target_core_dir,
            bezels_subdir=self.manager.bezels_subdir,
            rom_stem=self.item.rom_stem,
            bezel_name=stem.replace("_", " "),
            enable_overlay=self.enable_overlay_flag,
            raw_bytes=cached,
            bezel_client=self.bezel_client if cached is None else None,
            bezel_repo=repo,
            bezel_stem=stem,
            parent=self,
        )
        worker.finished_create.connect(self._on_apply_finished)
        worker.finished.connect(self._on_create_worker_done)
        self._create_worker = worker
        worker.start()

    # ------------------------------------------------------------------
    # Tab 2: ScreenScraper (Bezel 16:9)
    # ------------------------------------------------------------------

    def _build_screenscraper_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        configured = self.ss_client is not None and self.ss_client.is_configured()
        notice = QLabel(
            tr(
                "Для поиска на ScreenScraper укажите Dev ID, Dev Password и аккаунт screenscraper.fr в «Настройки»."
            )
        )
        notice.setWordWrap(True)
        notice.setStyleSheet(
            "color: #e0b46b; background: #2d2619; border: 1px solid #665029; padding: 6px; border-radius: 4px;"
        )
        notice.setVisible(not configured)
        layout.addWidget(notice)

        top = QHBoxLayout()
        top.addWidget(QLabel(tr("Запрос:")))
        self.ss_search_edit = QLineEdit(self._cleaned_title())
        self.ss_search_edit.returnPressed.connect(self._on_ss_search)
        top.addWidget(self.ss_search_edit, 1)

        self.ss_sys_combo = SearchableComboBox()
        for sys_id, sys_label in SCREENSCRAPER_SYSTEMS:
            lbl = tr(sys_label) if sys_id == "" else sys_label
            self.ss_sys_combo.addItem(lbl, sys_id)
        sys_idx = self.ss_sys_combo.findData(self.ss_system_id)
        if sys_idx >= 0:
            self.ss_sys_combo.setCurrentIndex(sys_idx)
        top.addWidget(self.ss_sys_combo)

        self.btn_ss_search = QPushButton(tr("Найти"))
        self.btn_ss_search.setIcon(fa_icon("magnifying-glass", "primary"))
        self.btn_ss_search.setEnabled(configured)
        self.btn_ss_search.clicked.connect(self._on_ss_search)
        top.addWidget(self.btn_ss_search)
        layout.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.ss_table = QTableWidget(0, 3)
        self.ss_table.setHorizontalHeaderLabels([tr("Название"), tr("Платформа"), "Bezel"])
        self.ss_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.ss_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.ss_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.ss_table,
            [290, 160, 90],
            on_sort=lambda perm: reorder_list_inplace(self._ss_games, perm),
        )
        self.ss_table.itemSelectionChanged.connect(self._on_ss_selection_changed)
        splitter.addWidget(self.ss_table)

        right = QWidget()
        rv = QVBoxLayout(right)
        self.ss_info_lbl = QLabel(
            tr("Нажмите «Найти» для поиска оверлея (bezel-16-9)")
        )
        self.ss_info_lbl.setWordWrap(True)
        rv.addWidget(self.ss_info_lbl)

        self.ss_preview_lbl = self._make_preview_label(tr("Нет превью"))
        rv.addWidget(self.ss_preview_lbl, 1)

        self.btn_ss_download = QPushButton(tr("Скачать и создать конфиг"))
        self.btn_ss_download.setIcon(fa_icon("download", "success"))
        self.btn_ss_download.setEnabled(False)
        self.btn_ss_download.clicked.connect(self._download_selected_ss_bezel)
        rv.addWidget(self.btn_ss_download)
        splitter.addWidget(right)
        splitter.setSizes([580, 420])

        layout.addWidget(splitter, 1)
        ss_tab_idx = self.tabs.addTab(tab, fa_icon("globe", "accent"), "ScreenScraper (Bezel)")
        self.tabs.setTabVisible(ss_tab_idx, configured)

    def _on_ss_search(self) -> None:
        if self.ss_client is None or not self.ss_client.is_configured():
            return
        if self._ss_search_worker is not None:
            return
        q = self.ss_search_edit.text().strip()
        if not q:
            return
        self._ss_search_gen += 1
        gen = self._ss_search_gen
        sys_id = str(self.ss_sys_combo.currentData() or "")
        pref = extract_region(self.item.rom_stem) or extract_region(self.item.label)
        self.btn_ss_search.setEnabled(False)
        self._set_status(tr("Поиск «{query}» на ScreenScraper...", query=q))
        worker = _SSBezelSearchWorker(gen, self.ss_client, q, sys_id, pref, parent=self)
        worker.finished_results.connect(self._on_ss_results)
        worker.error_occurred.connect(self._on_ss_error)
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

    def _on_ss_results(self, gen: int, games: object) -> None:
        if gen != self._ss_search_gen or not isinstance(games, list):
            return
        self._ss_games = games
        self.ss_table.blockSignals(True)
        self.ss_table.setUpdatesEnabled(False)
        try:
            self.ss_table.setRowCount(len(games))
            for row, g in enumerate(games):
                self.ss_table.setItem(row, 0, QTableWidgetItem(g.title))
                self.ss_table.setItem(row, 1, QTableWidgetItem(g.system_name or g.system_id or "—"))
                bz = QTableWidgetItem("✓" if g.has_bezel else "✗")
                bz.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.ss_table.setItem(row, 2, bz)
            if games:
                self.ss_table.selectRow(0)
        finally:
            self.ss_table.setUpdatesEnabled(True)
            self.ss_table.blockSignals(False)
        if games:
            self._set_status(tr("Найдено на ScreenScraper: {count}", count=len(games)), "#7bd88f")
        else:
            self._set_status(tr("На ScreenScraper ничего не найдено."), "#e0b46b")
        self._on_ss_selection_changed()

    def _on_ss_error(self, gen: int, message: str) -> None:
        if gen == self._ss_search_gen:
            self._set_status(message, "#d97777")

    def _selected_ss_game(self) -> ScreenScraperGame | None:
        row = self.ss_table.currentRow()
        if 0 <= row < len(self._ss_games):
            return self._ss_games[row]
        return None

    def _on_ss_selection_changed(self) -> None:
        g = self._selected_ss_game()
        self.btn_ss_download.setEnabled(bool(g and g.has_bezel))
        if not g:
            self._ss_preview_target = None
            self.ss_info_lbl.setText(tr("Ничего не выбрано"))
            self._render_image_to_label(self.ss_preview_lbl, None, tr("Нет превью"))
            return
        self.ss_info_lbl.setText(
            f"<b>{escape_html(g.title)}</b> ({escape_html(g.system_name or '—')})"
        )
        if not g.bezel_url:
            self._ss_preview_target = None
            self._render_image_to_label(self.ss_preview_lbl, None, tr("Bezel отсутствует"))
            return
        cached = self._ss_preview_bytes.get(g.game_id)
        if cached:
            self._render_image_to_label(self.ss_preview_lbl, cached, tr("Ошибка изображения"))
            return
        self.ss_preview_lbl.setPixmap(QPixmap())
        self.ss_preview_lbl.setText(tr("Загрузка превью..."))
        self._ss_timer.start()

    def _fetch_ss_preview(self) -> None:
        g = self._selected_ss_game()
        if not g or not g.bezel_url:
            return
        self._ss_preview_target = g.game_id
        if self._ss_preview_worker is not None:
            return
        worker = _UrlImageWorker(g.game_id, g.bezel_url, parent=self)
        worker.loaded.connect(self._on_ss_preview_loaded)
        worker.finished.connect(self._on_ss_preview_worker_done)
        self._ss_preview_worker = worker
        worker.start()

    def _on_ss_preview_worker_done(self) -> None:
        if self._ss_preview_worker is not None:
            self._ss_preview_worker.deleteLater()
            self._ss_preview_worker = None
        if not self._stopping and self._ss_preview_target is not None:
            g = self._selected_ss_game()
            if (
                g is not None
                and g.game_id == self._ss_preview_target
                and g.game_id not in self._ss_preview_bytes
                and self.ss_preview_lbl.text() == tr("Загрузка превью...")
            ):
                self._fetch_ss_preview()

    def _on_ss_preview_loaded(self, game_id: str, raw: object, _err: str) -> None:
        if isinstance(raw, (bytes, bytearray)) and raw:
            self._ss_preview_bytes[game_id] = bytes(raw)
        if game_id != self._ss_preview_target:
            return
        self._render_image_to_label(
            self.ss_preview_lbl,
            bytes(raw) if isinstance(raw, (bytes, bytearray)) else None,
            tr("Не удалось загрузить превью"),
        )

    def _download_selected_ss_bezel(self) -> None:
        g = self._selected_ss_game()
        if not g or not g.bezel_url or self._create_worker is not None:
            return
        self.btn_ss_download.setEnabled(False)
        self._set_status(tr("Скачивание оверлея для «{title}»...", title=g.title))
        cached = self._ss_preview_bytes.get(g.game_id)
        worker = _CreateOverlayWorker(
            retroarch_dir=self.manager.retroarch_dir,
            core_dir=self.target_core_dir,
            bezels_subdir=self.manager.bezels_subdir,
            rom_stem=self.item.rom_stem,
            bezel_name=self.item.rom_stem,
            enable_overlay=self.enable_overlay_flag,
            raw_bytes=cached,
            download_url=g.bezel_url if cached is None else None,
            parent=self,
        )
        worker.finished_create.connect(self._on_apply_finished)
        worker.finished.connect(self._on_create_worker_done)
        self._create_worker = worker
        worker.start()

    # ------------------------------------------------------------------
    # Tab 3: File / URL / Web Search
    # ------------------------------------------------------------------

    def _build_custom_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        form = QFormLayout()

        name_row = QHBoxLayout()
        self.custom_name_edit = QLineEdit(self.item.rom_stem)
        name_row.addWidget(self.custom_name_edit, 1)
        btn_google = QPushButton(tr("Открыть поиск в Google (браузер)"))
        btn_google.setIcon(fa_icon("globe", "primary"))
        btn_google.clicked.connect(self._open_google_search)
        name_row.addWidget(btn_google)
        form.addRow(tr("Имя оверлея:"), name_row)

        url_row = QHBoxLayout()
        self.custom_url_edit = QLineEdit()
        self.custom_url_edit.setPlaceholderText("https://.../bezel.png (.jpg)")
        url_row.addWidget(self.custom_url_edit, 1)
        btn_fetch_url = QPushButton(tr("Загрузить превью по URL"))
        btn_fetch_url.setIcon(fa_icon("cloud-arrow-down", "primary"))
        btn_fetch_url.clicked.connect(self._fetch_custom_url)
        url_row.addWidget(btn_fetch_url)

        btn_browse_img = QPushButton(tr("Выбрать PNG/JPG с диска..."))
        btn_browse_img.setIcon(fa_icon("folder-open", "folder"))
        btn_browse_img.clicked.connect(self._choose_local_image)
        url_row.addWidget(btn_browse_img)
        form.addRow(tr("Изображение:"), url_row)

        layout.addLayout(form)

        self.custom_preview_lbl = self._make_preview_label(
            tr("Загрузите картинку по URL или выберите PNG/JPG файл с диска")
        )
        layout.addWidget(self.custom_preview_lbl, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_create_custom = QPushButton(tr("Создать оверлей и конфиг"))
        self.btn_create_custom.setIcon(fa_icon("check", "success"))
        self.btn_create_custom.setEnabled(False)
        self.btn_create_custom.clicked.connect(self._create_custom_overlay)
        btn_row.addWidget(self.btn_create_custom)
        layout.addLayout(btn_row)

        self.tabs.addTab(tab, fa_icon("upload", "accent"), tr("Файл / URL / Поиск в интернете"))

    def _open_google_search(self) -> None:
        platform_hint = self.item.playlist_name or self.manager.bezels_subdir
        q = urllib.parse.quote_plus(
            f"{self._cleaned_title()} {platform_hint} retroarch bezel overlay png"
        )
        webbrowser.open(f"https://www.google.com/search?tbm=isch&q={q}")

    def _fetch_custom_url(self) -> None:
        url = self.custom_url_edit.text().strip()
        if not url or self._url_worker is not None:
            return
        self._set_status(tr("Загрузка изображения по URL..."))
        worker = _UrlImageWorker("custom", url, parent=self)
        worker.loaded.connect(self._on_custom_url_loaded)
        worker.finished.connect(self._on_custom_url_worker_done)
        self._url_worker = worker
        worker.start()

    def _on_custom_url_worker_done(self) -> None:
        if self._url_worker is not None:
            self._url_worker.deleteLater()
            self._url_worker = None

    def _on_custom_url_loaded(self, _key: str, raw: object, err: str) -> None:
        if err or not isinstance(raw, (bytes, bytearray)):
            self._set_status(
                tr("Ошибка загрузки URL: {error}", error=err or tr("пустой ответ")),
                "#d97777",
            )
            return
        try:
            png_bytes = convert_to_png_bytes(bytes(raw))
        except Exception as exc:
            self._set_status(
                tr("Файл по URL не является изображением: {error}", error=exc), "#d97777"
            )
            return
        self._custom_bytes = png_bytes
        self._render_image_to_label(self.custom_preview_lbl, png_bytes, tr("Ошибка"))
        self.btn_create_custom.setEnabled(True)
        self._set_status(
            tr("Изображение загружено. Нажмите «Создать оверлей и конфиг»."), "#7bd88f"
        )

    def _choose_local_image(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            tr("Выберите изображение оверлея"),
            "",
            tr("Изображения (*.png *.jpg *.jpeg *.webp *.bmp);;Все файлы (*)"),
        )
        if not path_str:
            return
        try:
            raw = Path(path_str).read_bytes()
            png_bytes = convert_to_png_bytes(raw)
        except Exception as exc:
            self._set_status(
                tr("Не удалось прочитать изображение: {error}", error=exc), "#d97777"
            )
            return
        self._custom_bytes = png_bytes
        self._render_image_to_label(self.custom_preview_lbl, png_bytes, tr("Ошибка"))
        self.btn_create_custom.setEnabled(True)
        self._set_status(tr("Выбран файл: {name}", name=Path(path_str).name), "#7bd88f")

    def _create_custom_overlay(self) -> None:
        if not self._custom_bytes or self._create_worker is not None:
            return
        bezel_name = self.custom_name_edit.text().strip() or self.item.rom_stem
        self.btn_create_custom.setEnabled(False)
        self._set_status(tr("Создание оверлея и конфига..."))
        worker = _CreateOverlayWorker(
            retroarch_dir=self.manager.retroarch_dir,
            core_dir=self.target_core_dir,
            bezels_subdir=self.manager.bezels_subdir,
            rom_stem=self.item.rom_stem,
            bezel_name=bezel_name,
            enable_overlay=self.enable_overlay_flag,
            raw_bytes=self._custom_bytes,
            parent=self,
        )
        worker.finished_create.connect(self._on_apply_finished)
        worker.finished.connect(self._on_create_worker_done)
        self._create_worker = worker
        worker.start()

    # ------------------------------------------------------------------
    # Completion & Lifecycle
    # ------------------------------------------------------------------

    def _on_apply_finished(self, ok: bool, message: str) -> None:
        self.btn_apply_local.setEnabled(self._selected_local_candidate() is not None)
        self.btn_bezel_download.setEnabled(self._selected_bezel_stem() is not None)
        self.btn_sys_bezel_apply.setEnabled(bool(self._sys_bezel_choices))
        g = self._selected_ss_game()
        self.btn_ss_download.setEnabled(bool(g and g.has_bezel))
        self.btn_create_custom.setEnabled(self._custom_bytes is not None)

        if ok:
            self.applied = True
            self._set_status(message + " ✓", "#7bd88f")
            self.overlay_applied.emit()
            self.accept()
        else:
            self._set_status(f"{tr('Ошибка')}: {message}", "#d97777")

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        self._local_search_timer.stop()
        self._bezel_search_timer.stop()
        self._local_timer.stop()
        self._bezel_timer.stop()
        self._ss_timer.stop()
        for attr, timeout_ms in (
            ("_local_preview_worker", 1500),
            ("_apply_local_worker", 2500),
            ("_bezel_index_worker", 2000),
            ("_bezel_preview_worker", 2000),
            ("_sys_bezels_worker", 2000),
            ("_ss_search_worker", 2000),
            ("_ss_preview_worker", 2000),
            ("_url_worker", 2000),
            ("_create_worker", 3000),
        ):
            stop_worker_safely(getattr(self, attr, None), timeout_ms=timeout_ms)
            setattr(self, attr, None)

    def done(self, result: int) -> None:
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._stop_workers()
        super().closeEvent(event)


class BulkBezelDownloadDialog(QDialog):
    """Confirmation dialog for bulk Bezel Project download with optional universal system fallback."""

    def __init__(
        self,
        repo_name: str,
        missing_count: int,
        retroarch_dir: Path,
        bezels_subdir: str,
        bezel_client: BezelProjectClient,
        auto_fetch_remote: bool = True,
        available_repos: list[tuple[str, str]] | None = None,
        total_count: int | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.repo_name = repo_name.strip() or "bezelproject-PSX"
        self._available_repos: list[tuple[str, str]] = list(available_repos or [])
        self.missing_count = max(0, int(missing_count))
        self.total_count = (
            self.missing_count
            if total_count is None
            else max(self.missing_count, int(total_count))
        )
        self.retroarch_dir = Path(retroarch_dir)
        self.bezels_subdir = bezels_subdir
        self.bezel_client = bezel_client
        self.bezel_client.set_repo(self.repo_name)
        self._stopping = False
        self._pending_repo_fetch = False

        self._choices: list[tuple[str, str, str | Path]] = []
        self._vertical_choices: list[tuple[str, str, str | Path]] = []
        self._custom_choices: list[tuple[str, str, Path]] = []
        self._user_toggled_vertical = False
        self._preview_bytes: dict[tuple[str, str], bytes] = {}
        self._preview_target: tuple[str, str] | None = None
        self._sys_worker: _SystemBezelsWorker | None = None
        self._preview_worker: _BezelPreviewWorker | None = None

        self.setWindowTitle(tr("Скачать с The Bezel Project"))
        self.setWindowIcon(fa_icon("cloud-arrow-down", "primary"))
        self.resize(560, 420)

        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(150)
        self._preview_timer.timeout.connect(self._load_preview_for_selection)

        self._build_ui()
        self._refresh_choices()
        self._update_ui_state()

        if auto_fetch_remote and not self.bezel_client.has_cached_system_bezels(self.repo_name):
            self._start_fetch_system_bezels()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        self.info_lbl = QLabel()
        self.info_lbl.setWordWrap(True)
        self._update_info_label()
        root.addWidget(self.info_lbl)

        self.repo_combo: SearchableComboBox | None = None
        if len(self._available_repos) > 1:
            repo_row = QHBoxLayout()
            repo_row.addWidget(QLabel(tr("Bezel Project:")))
            self.repo_combo = SearchableComboBox()
            for lbl, r_name in self._available_repos:
                self.repo_combo.addItem(lbl, r_name)
            cur_idx = self.repo_combo.findData(self.repo_name)
            if cur_idx >= 0:
                self.repo_combo.setCurrentIndex(cur_idx)
            self.repo_combo.currentIndexChanged.connect(self._on_repo_changed)
            repo_row.addWidget(self.repo_combo, 1)
            root.addLayout(repo_row)

        self.chk_overwrite = QCheckBox(tr("Заменять существующие оверлеи и конфиги"))
        self.chk_overwrite.setToolTip(
            tr(
                "Перезаписать уже установленные оверлеи и конфиги выбранным репозиторием, "
                "чтобы все игры плейлиста были в единой теме."
            )
        )
        self.chk_overwrite.setChecked(self.missing_count == 0 and self.total_count > 0)
        self.chk_overwrite.stateChanged.connect(self._on_overwrite_toggled)
        root.addWidget(self.chk_overwrite)

        self.chk_use_fallback = QCheckBox(
            tr("Использовать универсальный оверлей системы, если обложка для игры не найдена")
        )
        self.chk_use_fallback.setChecked(False)
        self.chk_use_fallback.stateChanged.connect(self._on_fallback_toggled)
        root.addWidget(self.chk_use_fallback)

        sel_row = QHBoxLayout()
        sel_row.addWidget(QLabel(tr("Универсальный оверлей:")))
        self.fallback_combo = SearchableComboBox()
        self.fallback_combo.currentIndexChanged.connect(self._on_combo_changed)
        sel_row.addWidget(self.fallback_combo, 1)

        self.btn_browse_fallback = QPushButton(tr("Файл PNG/CFG..."))
        self.btn_browse_fallback.setIcon(fa_icon("folder-open", "folder"))
        self.btn_browse_fallback.clicked.connect(self._browse_custom_file)
        sel_row.addWidget(self.btn_browse_fallback)
        root.addLayout(sel_row)

        self.vertical_row_widget = QWidget()
        vert_row = QHBoxLayout(self.vertical_row_widget)
        vert_row.setContentsMargins(0, 0, 0, 0)
        self.chk_auto_vertical = QCheckBox(
            tr("Для вертикальных игр (по скриншотам) использовать вертикальный оверлей:")
        )
        self.chk_auto_vertical.setToolTip(
            tr(
                "Определяет вертикальные игры по размерам скачанных скриншотов (высота > ширины) "
                "и назначает им выбранный вертикальный оверлей"
            )
        )
        self.chk_auto_vertical.clicked.connect(self._on_vertical_toggled)
        vert_row.addWidget(self.chk_auto_vertical)
        self.vertical_fallback_combo = SearchableComboBox()
        vert_row.addWidget(self.vertical_fallback_combo, 1)
        self.vertical_row_widget.setVisible(False)
        root.addWidget(self.vertical_row_widget)

        self.preview_lbl = OverlayDialog._make_preview_label(
            tr("Универсальный оверлей отключён (игры без совпадения будут пропущены)")
        )
        root.addWidget(self.preview_lbl, 1)

        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("color: #aaa; font-size: 11px;")
        root.addWidget(self.status_lbl)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_ok = QPushButton(tr("Скачать"))
        self.btn_ok.setIcon(fa_icon("download", "success"))
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_ok)

        btn_cancel = QPushButton(tr("Отмена"))
        btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(btn_cancel)
        root.addLayout(btn_row)

    def _refresh_choices(self, select_value: str | Path | None = None) -> None:
        prev = self._current_choice()
        target_val = select_value if select_value is not None else (prev[2] if prev else None)
        prev_v = self._current_vertical_choice()
        prev_v_val = prev_v[2] if prev_v else None

        remote_stems = self.bezel_client.get_cached_system_bezels(self.repo_name)
        local_items = list_local_system_overlays(
            self.retroarch_dir,
            self.bezels_subdir,
            known_system_stems=set(remote_stems),
        )

        choices: list[tuple[str, str, str | Path]] = []
        for stem in remote_stems:
            choices.append(("remote", f"{stem} (GitHub: {self.repo_name})", stem))
        for stem, cfg_path in local_items:
            choices.append(("local_cfg", f"{stem} ({tr('локальный .cfg')})", cfg_path))
        for kind, label, path in self._custom_choices:
            choices.append((kind, label, path))

        self._choices = choices
        self.fallback_combo.blockSignals(True)
        self.fallback_combo.clear()
        if choices:
            for _kind, label, _val in choices:
                self.fallback_combo.addItem(label)
            if target_val is not None:
                for i, (_kind, _label, val) in enumerate(choices):
                    if val == target_val:
                        self.fallback_combo.setCurrentIndex(i)
                        break
            else:
                chosen_idx = -1
                for i, (_kind, label, _val) in enumerate(choices):
                    if "horizontal" in label.casefold():
                        chosen_idx = i
                        break
                if chosen_idx < 0:
                    for i, (_kind, label, _val) in enumerate(choices):
                        if "vertical" not in label.casefold():
                            chosen_idx = i
                            break
                if chosen_idx >= 0:
                    self.fallback_combo.setCurrentIndex(chosen_idx)
        else:
            self.fallback_combo.addItem(tr("Нет доступных универсальных оверлеев"))
        self.fallback_combo.blockSignals(False)

        vert_only = [c for c in choices if "vertical" in c[1].casefold()]
        non_vert = [c for c in choices if "vertical" not in c[1].casefold()]
        vert_choices = vert_only + non_vert
        self._vertical_choices = vert_choices

        self.vertical_fallback_combo.blockSignals(True)
        self.vertical_fallback_combo.clear()
        if vert_choices:
            for _kind, label, _val in vert_choices:
                self.vertical_fallback_combo.addItem(label)
            if prev_v_val is not None:
                for i, (_kind, _label, val) in enumerate(vert_choices):
                    if val == prev_v_val:
                        self.vertical_fallback_combo.setCurrentIndex(i)
                        break
        self.vertical_fallback_combo.blockSignals(False)

        self.vertical_row_widget.setVisible(bool(vert_only))
        if not self._user_toggled_vertical:
            self.chk_auto_vertical.blockSignals(True)
            self.chk_auto_vertical.setChecked(bool(vert_only))
            self.chk_auto_vertical.blockSignals(False)

    def _current_choice(self) -> tuple[str, str, str | Path] | None:
        idx = self.fallback_combo.currentIndex()
        if 0 <= idx < len(self._choices):
            return self._choices[idx]
        return None

    def _current_vertical_choice(self) -> tuple[str, str, str | Path] | None:
        idx = self.vertical_fallback_combo.currentIndex()
        if 0 <= idx < len(self._vertical_choices):
            return self._vertical_choices[idx]
        return None

    def _on_vertical_toggled(self) -> None:
        self._user_toggled_vertical = True
        self._update_ui_state()

    def should_overwrite(self) -> bool:
        return self.chk_overwrite.isChecked()

    def _on_overwrite_toggled(self) -> None:
        self._update_info_label()
        self._update_ui_state()

    def _update_info_label(self) -> None:
        if hasattr(self, "chk_overwrite") and self.chk_overwrite.isChecked():
            self.info_lbl.setText(
                tr(
                    "Найти и скачать оверлеи из GitHub "
                    "(<b>{repo}</b>) для всех <b>{count}</b> игр (существующие будут заменены).",
                    repo=f"thebezelproject/{escape_html(self.repo_name)}",
                    count=self.total_count,
                )
            )
            return
        self.info_lbl.setText(
            tr(
                "Найти и скачать недостающие оверлеи из GitHub "
                "(<b>{repo}</b>) для <b>{count}</b> игр без конфига.",
                repo=f"thebezelproject/{escape_html(self.repo_name)}",
                count=self.missing_count,
            )
        )

    def _on_repo_changed(self) -> None:
        if self.repo_combo is None:
            return
        new_repo = str(self.repo_combo.currentData() or "").strip()
        if not new_repo or new_repo == self.repo_name:
            return
        self.repo_name = new_repo
        self.bezel_client.set_repo(self.repo_name)
        self._update_info_label()
        self._preview_target = None
        self._refresh_choices()
        self._update_ui_state()
        if not self.bezel_client.has_cached_system_bezels(self.repo_name):
            self._start_fetch_system_bezels()

    def _start_fetch_system_bezels(self) -> None:
        if self._sys_worker is not None:
            self._pending_repo_fetch = True
            return
        self._pending_repo_fetch = False
        self.status_lbl.setText(
            tr("Поиск универсальных оверлеев в {repo}...", repo=self.repo_name)
        )
        worker = _SystemBezelsWorker(
            self.bezel_client, repo_name=self.repo_name, force_refresh=False, parent=self
        )
        worker.finished_system_bezels.connect(self._on_system_bezels_loaded)
        worker.error_occurred.connect(self._on_system_bezels_error)
        worker.finished.connect(self._on_sys_worker_done)
        self._sys_worker = worker
        worker.start()

    def _on_sys_worker_done(self) -> None:
        if self._sys_worker is not None:
            self._sys_worker.deleteLater()
            self._sys_worker = None
        if (
            self._pending_repo_fetch
            and not self._stopping
            and not self.bezel_client.has_cached_system_bezels(self.repo_name)
        ):
            self._start_fetch_system_bezels()

    def _on_system_bezels_loaded(self, repo_name: str, stems: object) -> None:
        if repo_name != self.repo_name:
            return
        self._refresh_choices()
        count = len(stems) if isinstance(stems, list) else 0
        if count:
            self.status_lbl.setText(
                tr("Найдено универсальных оверлеев: {count}.", count=count)
            )
        else:
            self.status_lbl.setText(
                tr(
                    "В {repo} нет универсального оверлея — можно выбрать локальный файл PNG/CFG.",
                    repo=self.repo_name,
                )
            )
        self._update_ui_state()

    def _on_system_bezels_error(self, _repo_name: str, message: str) -> None:
        self.status_lbl.setText(
            tr("Не удалось загрузить список универсальных оверлеев: {error}", error=message)
        )
        self._update_ui_state()

    def _on_fallback_toggled(self, _state: int) -> None:
        self._update_ui_state()

    def _on_combo_changed(self, _index: int) -> None:
        self._update_ui_state()

    def _update_ui_state(self) -> None:
        enabled = self.chk_use_fallback.isChecked()
        self.fallback_combo.setEnabled(enabled)
        self.btn_browse_fallback.setEnabled(enabled)
        has_vert = bool(self._vertical_choices)
        self.chk_auto_vertical.setEnabled(enabled and has_vert)
        self.vertical_fallback_combo.setEnabled(
            enabled and has_vert and self.chk_auto_vertical.isChecked()
        )
        choice = self._current_choice()
        has_targets = (
            self.total_count > 0 if self.chk_overwrite.isChecked() else self.missing_count > 0
        )
        self.btn_ok.setEnabled(has_targets and ((not enabled) or (choice is not None)))

        if not enabled:
            self._preview_timer.stop()
            self._preview_target = None
            OverlayDialog._render_image_to_label(
                self.preview_lbl,
                None,
                tr("Универсальный оверлей отключён (игры без совпадения будут пропущены)"),
            )
            return

        if choice is None:
            self._preview_target = None
            OverlayDialog._render_image_to_label(
                self.preview_lbl,
                None,
                tr("Выберите универсальный оверлей или укажите локальный файл PNG/CFG"),
            )
            return

        self._preview_timer.start()

    def _load_preview_for_selection(self) -> None:
        if not self.chk_use_fallback.isChecked():
            return
        choice = self._current_choice()
        if not choice:
            return
        kind, _label, value = choice
        if kind == "local_cfg":
            png_path = parse_overlay_png_path(Path(value))
            raw: bytes | None = None
            if png_path is not None and png_path.is_file():
                try:
                    raw = png_path.read_bytes()
                except OSError:
                    raw = None
            OverlayDialog._render_image_to_label(
                self.preview_lbl, raw, tr("PNG локального оверлея не найден")
            )
            return

        if kind == "local_image":
            try:
                raw = Path(value).read_bytes()
            except OSError:
                raw = None
            OverlayDialog._render_image_to_label(
                self.preview_lbl, raw, tr("Не удалось прочитать изображение")
            )
            return

        stem = str(value)
        cached = self._preview_bytes.get((self.repo_name, stem))
        if cached:
            OverlayDialog._render_image_to_label(self.preview_lbl, cached, tr("Ошибка изображения"))
            return
        self._preview_target = (self.repo_name, stem)
        self.preview_lbl.setPixmap(QPixmap())
        self.preview_lbl.setText(tr("Загрузка превью с GitHub..."))
        if self._preview_worker is not None:
            return
        worker = _BezelPreviewWorker(self.bezel_client, self.repo_name, stem, parent=self)
        worker.loaded.connect(self._on_remote_preview_loaded)
        worker.finished.connect(self._on_remote_preview_worker_done)
        self._preview_worker = worker
        worker.start()

    def _on_remote_preview_worker_done(self) -> None:
        if self._preview_worker is not None:
            self._preview_worker.deleteLater()
            self._preview_worker = None
        if (
            not self._stopping
            and self.chk_use_fallback.isChecked()
            and self._preview_target is not None
        ):
            choice = self._current_choice()
            if (
                choice is not None
                and choice[0] == "remote"
                and (self.repo_name, str(choice[2])) == self._preview_target
                and (self.repo_name, str(choice[2])) not in self._preview_bytes
                and self.preview_lbl.text() == tr("Загрузка превью с GitHub...")
            ):
                self._load_preview_for_selection()

    def _on_remote_preview_loaded(self, repo: str, stem: str, raw: object) -> None:
        if isinstance(raw, (bytes, bytearray)) and raw:
            self._preview_bytes[(repo, stem)] = bytes(raw)
        if (repo, stem) != self._preview_target:
            return
        if not self.chk_use_fallback.isChecked():
            return
        OverlayDialog._render_image_to_label(
            self.preview_lbl,
            bytes(raw) if isinstance(raw, (bytes, bytearray)) else None,
            tr("Не удалось загрузить превью"),
        )

    def _browse_custom_file(self) -> None:
        start_dir = resolve_overlays_dir(self.retroarch_dir)
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            tr("Выберите универсальный оверлей (PNG/JPG или .cfg)"),
            str(start_dir),
            tr("Оверлеи (*.png *.jpg *.jpeg *.webp *.bmp *.cfg);;Все файлы (*)"),
        )
        if not path_str:
            return
        p = Path(path_str)
        kind = "local_cfg" if p.suffix.lower() == ".cfg" else "local_image"
        entry = (kind, f"{p.name} ({tr('выбранный файл')})", p)
        if not any(existing[2] == p for existing in self._custom_choices):
            self._custom_choices.append(entry)
        self._refresh_choices(select_value=p)
        self._update_ui_state()

    def get_fallback_selection(self) -> dict:
        """Return selected universal fallback configuration."""
        vert_payload: dict = {
            "auto_vertical": False,
            "vertical_source": "",
            "vertical_bezel_stem": "",
            "vertical_bezel_repo": "",
            "vertical_local_path": None,
            "vertical_cached_bytes": None,
        }
        if not self.chk_use_fallback.isChecked():
            return {
                "enabled": False,
                "source": "",
                "bezel_stem": "",
                "bezel_repo": "",
                "local_path": None,
                "cached_bytes": None,
                **vert_payload,
            }
        choice = self._current_choice()
        if not choice:
            return {
                "enabled": False,
                "source": "",
                "bezel_stem": "",
                "bezel_repo": "",
                "local_path": None,
                "cached_bytes": None,
                **vert_payload,
            }
        if self.chk_auto_vertical.isChecked():
            v_choice = self._current_vertical_choice()
            vert_payload["auto_vertical"] = True
            if v_choice is not None:
                v_kind, _v_lbl, v_val = v_choice
                if v_kind == "remote":
                    v_stem = str(v_val)
                    vert_payload.update(
                        {
                            "vertical_source": "remote",
                            "vertical_bezel_stem": v_stem,
                            "vertical_bezel_repo": self.repo_name,
                            "vertical_local_path": None,
                            "vertical_cached_bytes": self._preview_bytes.get(
                                (self.repo_name, v_stem)
                            ),
                        }
                    )
                else:
                    vert_payload.update(
                        {
                            "vertical_source": v_kind,
                            "vertical_bezel_stem": "",
                            "vertical_bezel_repo": "",
                            "vertical_local_path": Path(v_val),
                            "vertical_cached_bytes": None,
                        }
                    )

        kind, _label, value = choice
        if kind == "remote":
            stem = str(value)
            return {
                "enabled": True,
                "source": "remote",
                "bezel_stem": stem,
                "bezel_repo": self.repo_name,
                "local_path": None,
                "cached_bytes": self._preview_bytes.get((self.repo_name, stem)),
                **vert_payload,
            }
        return {
            "enabled": True,
            "source": kind,
            "bezel_stem": "",
            "bezel_repo": "",
            "local_path": Path(value),
            "cached_bytes": None,
            **vert_payload,
        }

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        self._preview_timer.stop()
        for attr, timeout_ms in (
            ("_sys_worker", 2000),
            ("_preview_worker", 2000),
        ):
            stop_worker_safely(getattr(self, attr, None), timeout_ms=timeout_ms)
            setattr(self, attr, None)

    def done(self, result: int) -> None:
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._stop_workers()
        super().closeEvent(event)


class BulkAllPlaylistsBezelDialog(QDialog):
    """Confirmation dialog for downloading overlays across all playlists."""

    def __init__(
        self,
        playlists_count: int,
        missing_games_count: int,
        style_label: str,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Скачать оверлеи для всех плейлистов"))
        self.setWindowIcon(fa_icon("cloud-arrow-down", "primary"))
        self.resize(480, 170)

        root = QVBoxLayout(self)

        info = QLabel(
            tr(
                "Будет выполнен поиск и скачивание недостающих оверлеев для "
                "<b>{pl_count}</b> плейлистов (игр без конфига: <b>{games_count}</b>).<br>"
                "Стиль Bezel Project: <b>{style}</b>.",
                pl_count=playlists_count,
                games_count=missing_games_count,
                style=escape_html(style_label),
            )
        )
        info.setWordWrap(True)
        root.addWidget(info)

        self.chk_overwrite = QCheckBox(tr("Заменять существующие оверлеи и конфиги"))
        self.chk_overwrite.setChecked(False)
        self.chk_overwrite.setToolTip(
            tr(
                "Перезаписать уже установленные оверлеи и конфиги выбранным стилем Bezel Project, "
                "чтобы все игры были в единой теме."
            )
        )
        root.addWidget(self.chk_overwrite)

        self.chk_auto_system_fallback = QCheckBox(
            tr("Использовать универсальный оверлей системы, если обложка для игры не найдена")
        )
        self.chk_auto_system_fallback.setChecked(False)
        self.chk_auto_system_fallback.setToolTip(
            tr(
                "Для каждой платформы без совпадения игры будет один раз скачан общий "
                "оверлей системы из её репозитория Bezel Project и привязан ко всем ненайденным играм."
            )
        )
        root.addWidget(self.chk_auto_system_fallback)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_ok = QPushButton(tr("Скачать всё"))
        self.btn_ok.setIcon(fa_icon("cloud-arrow-down", "success"))
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_ok)

        btn_cancel = QPushButton(tr("Отмена"))
        btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(btn_cancel)
        root.addLayout(btn_row)
