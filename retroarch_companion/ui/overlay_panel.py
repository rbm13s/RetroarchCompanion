"""Multi-platform RetroArch overlay (GameBezels) inspection and management panel."""

from __future__ import annotations

import logging
import os
import re
import threading
from collections import Counter, OrderedDict
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QImage, QPainter, QPixmap, qAlpha
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..config import AppConfig
from ..i18n import tr
from ..libretro_client import LibretroClient, RateLimitError
from ..models import OverlayTotalDiskStats, PlaylistInfo, format_bytes
from ..profile_manager import LEGACY_CONFIG_NAMES_TOOLTIP, is_ps_classic_profile
from ..overlay_manager import (
    BezelProjectClient,
    OverlayCandidate,
    OverlayGameItem,
    OverlayManager,
    apply_default_horizontal_arcade_overlays,
    collect_sync_target_core_dirs,
    compute_overlay_overview_stats,
    create_config_for_bezel,
    create_new_overlay_from_image,
    detect_content_dir_name,
    detect_core_dir_for_game,
    detect_core_dir_for_playlist,
    duplicate_config,
    ensure_shared_bezel_files,
    find_arcade_core_dirs,
    find_game_screenshot,
    find_horizontal_local_cfg,
    find_vertical_local_cfg,
    get_overlay_config_stem,
    get_platform_profile,
    is_ps1_playlist,
    is_vertical_game,
    list_config_core_dirs,
    list_local_system_overlays,
    parse_overlay_png_path,
    rename_config,
    resolve_overlays_dir,
    select_system_bezel_for_orientation,
    sync_playlist_overlays_across_cores,
)
from ..playlist_parser import sanitize_thumbnail_name
from ..screenscraper_client import ScreenScraperClient
from ..shader_manager import inspect_global_shader
from .glsl_renderer import get_glsl_renderer
from .icons import fa_icon
from .overlay_dialog import (
    BulkAllPlaylistsBezelDialog,
    BulkBezelDownloadDialog,
    OverlayDialog,
)
from .qt_utils import (
    configure_resizable_table,
    confirm_destructive,
    escape_html,
    open_local_path,
    reorder_list_inplace,
    stop_worker_safely,
)
from .searchable_combo import SearchableComboBox

logger = logging.getLogger(__name__)

MAX_OVERLAY_PREVIEW_CACHE = 80
ALL_PS1_KEY = "__ps1__"


_DROP_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


class _DroppableOverlayLabel(QLabel):
    """QLabel accepting local image file drops for quick overlay creation."""

    image_dropped = pyqtSignal(object)  # Path

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(text, parent)
        self.setAcceptDrops(True)

    @staticmethod
    def _extract_image_path(mime) -> Path | None:
        if mime and mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():
                    p = Path(url.toLocalFile())
                    if p.is_file() and p.suffix.lower() in _DROP_IMAGE_EXTS:
                        return p
        return None

    def dragEnterEvent(self, event) -> None:
        if self._extract_image_path(event.mimeData()) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        p = self._extract_image_path(event.mimeData())
        if p is not None:
            event.acceptProposedAction()
            self.image_dropped.emit(p)
        else:
            event.ignore()


class _DropOverlayWorker(QThread):
    finished_drop = pyqtSignal(bool, str, str, int)  # ok, msg, playlist_name, game_index

    def __init__(
        self,
        *,
        image_path: Path,
        retroarch_dir: Path,
        core_dir: str,
        bezels_subdir: str,
        item: OverlayGameItem,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.image_path = image_path
        self.retroarch_dir = retroarch_dir
        self.core_dir = core_dir
        self.bezels_subdir = bezels_subdir
        self.item = item

    def run(self) -> None:
        try:
            raw = self.image_path.read_bytes()
            create_new_overlay_from_image(
                image_bytes=raw,
                rom_stem=self.item.rom_stem,
                retroarch_dir=self.retroarch_dir,
                core_dir=self.core_dir,
                bezels_subdir=self.bezels_subdir,
                bezel_name=self.item.rom_stem,
            )
            self.finished_drop.emit(
                True,
                tr("Оверлей создан из {name}", name=self.image_path.name),
                self.item.playlist_name,
                self.item.game_index,
            )
        except Exception as exc:
            self.finished_drop.emit(False, str(exc), self.item.playlist_name, self.item.game_index)


class _OverlayOverviewWorker(QThread):
    finished_overview = pyqtSignal(int, object)  # gen, OverlayTotalDiskStats

    def __init__(
        self,
        generation: int,
        retroarch_dir: Path,
        playlists: list[PlaylistInfo],
        legacy_arcade_names: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.retroarch_dir = retroarch_dir
        self.playlists = list(playlists)
        self.legacy_arcade_names = legacy_arcade_names

    def run(self) -> None:
        try:
            stats = compute_overlay_overview_stats(
                self.retroarch_dir,
                self.playlists,
                legacy_arcade_names=self.legacy_arcade_names,
            )
            self.finished_overview.emit(self.generation, stats)
        except Exception:
            logger.exception("OverlayOverviewWorker failed")


class _OverlayScanWorker(QThread):
    finished_scan = pyqtSignal(int, object, object)  # gen, OverlayManager, list[OverlayGameItem]
    error_occurred = pyqtSignal(int, str)

    def __init__(
        self,
        generation: int,
        retroarch_dir: Path,
        core_dir: str,
        bezels_subdir: str,
        playlists: list[PlaylistInfo],
        ps1_only: bool,
        legacy_arcade_names: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.retroarch_dir = retroarch_dir
        self.core_dir = core_dir
        self.bezels_subdir = bezels_subdir
        self.playlists = list(playlists)
        self.ps1_only = ps1_only
        self.legacy_arcade_names = legacy_arcade_names

    def run(self) -> None:
        try:
            mgr = OverlayManager(
                self.retroarch_dir,
                core_dir=self.core_dir,
                bezels_subdir=self.bezels_subdir,
            )
            items = mgr.inspect_playlists(
                self.playlists,
                ps1_only=self.ps1_only,
                legacy_arcade_names=self.legacy_arcade_names,
            )
            self.finished_scan.emit(self.generation, mgr, items)
        except Exception as exc:
            logger.exception("OverlayScanWorker failed")
            self.error_occurred.emit(self.generation, str(exc))


class _ArcadeHorizontalWorker(QThread):
    finished_result = pyqtSignal(int, bool, object)  # gen, ok, result dict or error str

    def __init__(
        self,
        generation: int,
        retroarch_dir: Path,
        playlists: list[PlaylistInfo],
        bezel_client: BezelProjectClient | None,
        horizontal_cfg: Path | None = None,
        legacy_arcade_names: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.retroarch_dir = retroarch_dir
        self.playlists = list(playlists)
        self.bezel_client = bezel_client
        self.horizontal_cfg = horizontal_cfg
        self.legacy_arcade_names = legacy_arcade_names

    def run(self) -> None:
        try:
            hz_cfg = self.horizontal_cfg or find_horizontal_local_cfg(
                self.retroarch_dir, "MAME"
            )
            if hz_cfg is None or not hz_cfg.is_file():
                if self.bezel_client is None:
                    raise FileNotFoundError(
                        tr("Не найден горизонтальный системный оверлей MAME-Horizontal.")
                    )
                stems = self.bezel_client.get_system_bezels(
                    force_refresh=False, repo_name="bezelproject-MAME"
                )
                h_stem = select_system_bezel_for_orientation(stems, vertical=False)
                if not h_stem:
                    raise FileNotFoundError(
                        tr("В bezelproject-MAME не найден горизонтальный системный оверлей.")
                    )
                raw = self.bezel_client.download_bezel_png(
                    h_stem, repo_name="bezelproject-MAME"
                )
                hz_cfg, _ = ensure_shared_bezel_files(
                    image_bytes=raw,
                    retroarch_dir=self.retroarch_dir,
                    bezels_subdir="MAME",
                    bezel_name=h_stem.replace("_", " "),
                )
            res = apply_default_horizontal_arcade_overlays(
                self.retroarch_dir,
                hz_cfg,
                self.playlists,
                legacy_arcade_names=self.legacy_arcade_names,
            )
            self.finished_result.emit(self.generation, True, res)
        except Exception as exc:
            logger.exception("ArcadeHorizontalWorker failed")
            self.finished_result.emit(self.generation, False, str(exc))


class _SyncCoresWorker(QThread):
    progress = pyqtSignal(int, int, str)
    finished_sync = pyqtSignal(int, bool, object)  # gen, ok, result dict or error str

    def __init__(
        self,
        generation: int,
        retroarch_dir: Path,
        playlist,
        targets: list[str],
        legacy_arcade_names: bool,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.retroarch_dir = retroarch_dir
        self.playlist = playlist
        self.targets = list(targets)
        self.legacy_arcade_names = legacy_arcade_names
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            res = sync_playlist_overlays_across_cores(
                self.retroarch_dir,
                self.playlist,
                self.targets,
                legacy_arcade_names=self.legacy_arcade_names,
                overwrite_existing=True,
                progress_cb=lambda i, n, t: self.progress.emit(i, n, t),
                cancel_cb=self._cancel.is_set,
            )
        except Exception as exc:  # noqa: BLE001
            self.finished_sync.emit(self.generation, False, str(exc))
            return
        self.finished_sync.emit(self.generation, True, res)


class _FixVerticalWorker(QThread):
    finished_fix = pyqtSignal(int, bool, object)  # gen, ok, updated_records list or error str

    def __init__(
        self,
        generation: int,
        retroarch_dir: Path,
        bezels_subdir: str,
        bezel_repo: str,
        targets: list[OverlayGameItem],
        vert_cfg: Path | None,
        bezel_client: BezelProjectClient | None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.retroarch_dir = retroarch_dir
        self.bezels_subdir = bezels_subdir
        self.bezel_repo = bezel_repo
        self.targets = list(targets)
        self.vert_cfg = vert_cfg
        self.bezel_client = bezel_client

    def run(self) -> None:
        try:
            vert_cfg = self.vert_cfg
            if vert_cfg is None or not vert_cfg.is_file():
                if self.bezel_client is None:
                    raise FileNotFoundError(
                        tr(
                            "Не найден вертикальный системный оверлей (например MAME-Vertical) для {subdir}.",
                            subdir=self.bezels_subdir,
                        )
                    )
                stems = self.bezel_client.get_system_bezels(
                    force_refresh=False, repo_name=self.bezel_repo
                )
                v_stem = select_system_bezel_for_orientation(stems, vertical=True)
                if not v_stem:
                    raise FileNotFoundError(
                        tr(
                            "Не найден вертикальный системный оверлей (например MAME-Vertical) для {subdir}.",
                            subdir=self.bezels_subdir,
                        )
                    )
                raw = self.bezel_client.download_bezel_png(
                    v_stem, repo_name=self.bezel_repo
                )
                vert_cfg, _ = ensure_shared_bezel_files(
                    image_bytes=raw,
                    retroarch_dir=self.retroarch_dir,
                    bezels_subdir=self.bezels_subdir,
                    bezel_name=v_stem.replace("_", " "),
                )

            updated: list[tuple[str, int, str | None]] = []
            for it in self.targets:
                create_config_for_bezel(vert_cfg, it.config_path, self.retroarch_dir)
                updated.append((it.playlist_name, it.game_index, None))
            self.finished_fix.emit(self.generation, True, updated)
        except Exception as exc:
            logger.exception("FixVerticalWorker failed")
            self.finished_fix.emit(self.generation, False, str(exc))


def composite_screenshot_into_overlay(
    overlay_img: QImage, screenshot_img: QImage
) -> QImage:
    """Composite a game screenshot inside the transparent center cutout of a bezel."""
    if overlay_img.isNull() or screenshot_img.isNull():
        return overlay_img

    work = overlay_img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    if work.width() > 960 or work.height() > 540:
        work = work.scaled(
            960,
            540,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

    w, h = work.width(), work.height()
    if w < 16 or h < 16:
        return overlay_img

    pw = min(w, 240)
    ph = max(1, round(h * pw / w))
    probe = work.scaled(
        pw,
        ph,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.FastTransformation,
    ).convertToFormat(QImage.Format.Format_ARGB32)

    cx, cy = pw // 2, ph // 2
    alpha_thresh = 180
    if qAlpha(probe.pixel(cx, cy)) >= 200:
        return overlay_img

    left, right = cx, cx
    for y in range(max(0, cy - 2), min(ph, cy + 3)):
        if qAlpha(probe.pixel(cx, y)) >= alpha_thresh:
            continue
        lx = cx
        while lx > 0 and qAlpha(probe.pixel(lx - 1, y)) < alpha_thresh:
            lx -= 1
        rx = cx
        while rx + 1 < pw and qAlpha(probe.pixel(rx + 1, y)) < alpha_thresh:
            rx += 1
        left = min(left, lx)
        right = max(right, rx)

    top, bottom = cy, cy
    for x in range(max(0, cx - 2), min(pw, cx + 3)):
        if qAlpha(probe.pixel(x, cy)) >= alpha_thresh:
            continue
        ty = cy
        while ty > 0 and qAlpha(probe.pixel(x, ty - 1)) < alpha_thresh:
            ty -= 1
        by = cy
        while by + 1 < ph and qAlpha(probe.pixel(x, by + 1)) < alpha_thresh:
            by += 1
        top = min(top, ty)
        bottom = max(bottom, by)

    rect_x = int(left * w / pw)
    rect_y = int(top * h / ph)
    rect_w = max(1, int((right + 1) * w / pw) - rect_x)
    rect_h = max(1, int((bottom + 1) * h / ph) - rect_y)
    if rect_w < int(w * 0.15) or rect_h < int(h * 0.15):
        return overlay_img

    canvas = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(canvas)
    try:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.fillRect(rect_x, rect_y, rect_w, rect_h, QColor(0, 0, 0, 255))
        scaled_shot = screenshot_img.scaled(
            rect_w,
            rect_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        draw_x = rect_x + (rect_w - scaled_shot.width()) // 2
        draw_y = rect_y + (rect_h - scaled_shot.height()) // 2
        painter.drawImage(draw_x, draw_y, scaled_shot)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.drawImage(0, 0, work)
    finally:
        painter.end()
    return canvas


def _resolve_active_glsl_preset(ra_dir: Path, core_dir: str) -> Path | None:
    """Return the active .glslp preset for core_dir (core preset or enabled global preset)."""
    cleaned = (core_dir or "").strip()
    if cleaned:
        folder = ra_dir / "config" / cleaned
        cfg_path = folder / f"{cleaned}.cfg"
        if cfg_path.is_file():
            try:
                text = cfg_path.read_text(encoding="utf-8-sig", errors="replace")
                if re.search(
                    r'^\s*video_shader_enable\s*=\s*"?false"?\s*$',
                    text,
                    re.MULTILINE | re.IGNORECASE,
                ):
                    return None
            except OSError:
                pass
        core_preset = folder / f"{cleaned}.glslp"
        if core_preset.is_file():
            return core_preset
    g_state = inspect_global_shader(ra_dir)
    if (
        g_state.shader_enable
        and g_state.global_preset_exists
        and g_state.global_preset_path.suffix.lower() == ".glslp"
    ):
        return g_state.global_preset_path
    return None


class _OverlayPreviewWorker(QThread):
    loaded = pyqtSignal(int, str, object, object)  # gen, cache_key, QImage | None, Path | None

    def __init__(
        self,
        generation: int,
        cache_key: str,
        manager: OverlayManager,
        png_path: Path | None,
        candidate: OverlayCandidate | None,
        screenshot_path: Path | None = None,
        pre_rendered_shot: QImage | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.cache_key = cache_key
        self.manager = manager
        self.png_path = png_path
        self.candidate = candidate
        self.screenshot_path = screenshot_path
        self.pre_rendered_shot = pre_rendered_shot

    def run(self) -> None:
        target = self.png_path
        if target is None and self.candidate is not None:
            target = self.manager.resolve_candidate_png(self.candidate)

        img: QImage | None = None
        if target is not None and target.is_file():
            try:
                raw = target.read_bytes()
                if raw:
                    loaded = QImage()
                    if loaded.loadFromData(raw) and not loaded.isNull():
                        img = loaded
            except OSError:
                img = None

        if img is not None:
            if self.pre_rendered_shot is not None and not self.pre_rendered_shot.isNull():
                img = composite_screenshot_into_overlay(img, self.pre_rendered_shot)
            elif self.screenshot_path is not None and self.screenshot_path.is_file():
                try:
                    shot_raw = self.screenshot_path.read_bytes()
                    if shot_raw:
                        shot_img = QImage()
                        if shot_img.loadFromData(shot_raw) and not shot_img.isNull():
                            img = composite_screenshot_into_overlay(img, shot_img)
                except OSError:
                    pass

        self.loaded.emit(self.generation, self.cache_key, img, target)


class _OverlayApplyWorker(QThread):
    progress = pyqtSignal(int, int, str)
    finished_apply = pyqtSignal(int, int, object, bool, object)  # applied, skipped, errors, cancelled, updated_records

    def __init__(
        self,
        mode: str,
        retroarch_dir: Path,
        core_dir: str,
        bezels_subdir: str = "PSX",
        prefer_rename: bool = True,
        used_stems: set[str] | None = None,
        local_jobs: list[tuple[OverlayGameItem, OverlayCandidate]] | None = None,
        bezel_items: list[OverlayGameItem] | None = None,
        bezel_client: BezelProjectClient | None = None,
        bezel_repo: str = "bezelproject-PSX",
        fuzzy_threshold: float = 0.85,
        fallback_source: str = "",
        fallback_bezel_stem: str = "",
        fallback_bezel_repo: str = "",
        fallback_local_path: Path | None = None,
        fallback_image_bytes: bytes | None = None,
        all_playlists: list[PlaylistInfo] | None = None,
        bezel_style: str = "theme",
        auto_system_fallback: bool = False,
        legacy_arcade_names: bool = False,
        used_cfg_keys: set[tuple[str, str]] | None = None,
        auto_vertical_fallback: bool = False,
        vertical_fallback_source: str = "",
        vertical_fallback_bezel_stem: str = "",
        vertical_fallback_bezel_repo: str = "",
        vertical_fallback_local_path: Path | None = None,
        vertical_fallback_image_bytes: bytes | None = None,
        overwrite_existing: bool = False,
        generation: int = 0,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.mode = mode
        self.retroarch_dir = retroarch_dir
        self.core_dir = core_dir
        self.bezels_subdir = bezels_subdir
        self.prefer_rename = prefer_rename
        self.used_stems = {s.casefold() for s in (used_stems or set())}
        self.used_cfg_keys = {(c.casefold(), s.casefold()) for c, s in (used_cfg_keys or set())}
        self.local_jobs = local_jobs or []
        self.bezel_items = bezel_items or []
        self.bezel_client = bezel_client
        self.bezel_repo = bezel_repo
        self.fuzzy_threshold = fuzzy_threshold
        self.fallback_source = fallback_source
        self.fallback_bezel_stem = fallback_bezel_stem
        self.fallback_bezel_repo = fallback_bezel_repo
        self.fallback_local_path = fallback_local_path
        self.fallback_image_bytes = fallback_image_bytes
        self.all_playlists = list(all_playlists or [])
        self.bezel_style = bezel_style
        self.auto_system_fallback = auto_system_fallback
        self.legacy_arcade_names = legacy_arcade_names
        self.auto_vertical_fallback = auto_vertical_fallback
        self.vertical_fallback_source = vertical_fallback_source
        self.vertical_fallback_bezel_stem = vertical_fallback_bezel_stem
        self.vertical_fallback_bezel_repo = vertical_fallback_bezel_repo
        self.vertical_fallback_local_path = vertical_fallback_local_path
        self.vertical_fallback_image_bytes = vertical_fallback_image_bytes
        self.overwrite_existing = bool(overwrite_existing)
        self.fallback_applied: int = 0
        self._resolved_fallback_cfg: Path | None = None
        self._resolved_vertical_fallback_cfg: Path | None = None
        self._vertical_fallback_checked: bool = False
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def _download_bezel_png(self, stem: str, repo: str) -> bytes:
        assert self.bezel_client is not None
        try:
            return self.bezel_client.download_bezel_png(stem, repo_name=repo)
        except TypeError:
            lock = getattr(self.bezel_client, "_lock", None)
            if lock is not None:
                with lock:
                    prev = self.bezel_client.repo_name
                    if repo:
                        self.bezel_client.repo_name = repo
                    try:
                        return self.bezel_client.download_bezel_png(stem)
                    finally:
                        self.bezel_client.repo_name = prev
            prev = self.bezel_client.repo_name
            if repo:
                self.bezel_client.repo_name = repo
            try:
                return self.bezel_client.download_bezel_png(stem)
            finally:
                self.bezel_client.repo_name = prev

    def _resolve_system_cfg(
        self,
        source: str,
        bezel_stem: str,
        bezel_repo: str,
        local_path: Path | None,
        image_bytes: bytes | None,
    ) -> Path | None:
        """Resolve or create once a shared system overlay .cfg for fallback."""
        if not source:
            return None

        if source == "local_cfg":
            if local_path is None or not local_path.is_file():
                raise FileNotFoundError(
                    tr("Файл универсального оверлея не найден: {path}", path=local_path)
                )
            return local_path

        if source == "local_image":
            raw = image_bytes
            if raw is None and local_path is not None:
                raw = local_path.read_bytes()
            if not raw:
                raise ValueError(tr("Не удалось прочитать изображение универсального оверлея"))
            bezel_name = (
                local_path.stem
                if local_path is not None
                else f"{self.bezels_subdir}_System"
            )
            cfg_path, _ = ensure_shared_bezel_files(
                image_bytes=raw,
                retroarch_dir=self.retroarch_dir,
                bezels_subdir=self.bezels_subdir,
                bezel_name=bezel_name,
            )
            return cfg_path

        if source == "remote":
            if not bezel_stem:
                return None
            bezel_name = bezel_stem.replace("_", " ")
            base_name = sanitize_thumbnail_name(bezel_name.strip()) or "overlay"
            candidate_cfg = (
                resolve_overlays_dir(self.retroarch_dir)
                / "GameBezels"
                / self.bezels_subdir
                / f"{base_name}.cfg"
            )
            if candidate_cfg.is_file() and not self.overwrite_existing:
                png_p = parse_overlay_png_path(candidate_cfg)
                if png_p is not None and png_p.is_file():
                    return candidate_cfg

            raw = image_bytes
            if raw is None:
                if self.bezel_client is None:
                    raise ValueError(tr("Клиент Bezel Project недоступен"))
                target_repo = bezel_repo or self.bezel_repo
                raw = self._download_bezel_png(bezel_stem, target_repo)

            cfg_path, _ = ensure_shared_bezel_files(
                image_bytes=raw,
                retroarch_dir=self.retroarch_dir,
                bezels_subdir=self.bezels_subdir,
                bezel_name=bezel_name,
            )
            return cfg_path

        return None

    def _resolve_fallback_cfg(self) -> Path | None:
        if self._resolved_fallback_cfg is not None:
            return self._resolved_fallback_cfg
        self._resolved_fallback_cfg = self._resolve_system_cfg(
            self.fallback_source,
            self.fallback_bezel_stem,
            self.fallback_bezel_repo,
            self.fallback_local_path,
            self.fallback_image_bytes,
        )
        return self._resolved_fallback_cfg

    def _resolve_vertical_fallback_cfg(self) -> Path | None:
        if self._vertical_fallback_checked:
            return self._resolved_vertical_fallback_cfg
        self._vertical_fallback_checked = True
        if self.vertical_fallback_source:
            self._resolved_vertical_fallback_cfg = self._resolve_system_cfg(
                self.vertical_fallback_source,
                self.vertical_fallback_bezel_stem,
                self.vertical_fallback_bezel_repo,
                self.vertical_fallback_local_path,
                self.vertical_fallback_image_bytes,
            )
            return self._resolved_vertical_fallback_cfg

        if self.fallback_source == "local_cfg" and self.fallback_local_path is not None:
            local_v = find_vertical_local_cfg(
                self.fallback_local_path, self.retroarch_dir, self.bezels_subdir
            )
            if local_v is not None:
                self._resolved_vertical_fallback_cfg = local_v
                return local_v

        if self.bezel_client is not None:
            target_repo = self.fallback_bezel_repo or self.bezel_repo
            try:
                stems = self.bezel_client.get_system_bezels(
                    force_refresh=False, repo_name=target_repo
                )
            except Exception:
                stems = []
            v_stem = select_system_bezel_for_orientation(stems, vertical=True)
            if v_stem:
                self._resolved_vertical_fallback_cfg = self._resolve_system_cfg(
                    "remote", v_stem, target_repo, None, None
                )
                return self._resolved_vertical_fallback_cfg

        return None

    def run(self) -> None:
        applied = 0
        skipped = 0
        errors: list[str] = []
        updated_records: list[tuple[str, int, str | None]] = []

        if self.mode == "local":
            total = len(self.local_jobs)
            src_counts: Counter[Path] = Counter()
            for _, cand in self.local_jobs:
                if cand.source_kind == "config" and cand.config_path is not None:
                    src_counts[cand.config_path] += 1

            for idx, (item, cand) in enumerate(self.local_jobs, start=1):
                if self._cancelled:
                    self.finished_apply.emit(applied, skipped, errors, True, updated_records)
                    return
                self.progress.emit(idx, total, item.label)
                try:
                    if (
                        cand.source_kind == "config"
                        and cand.config_path is not None
                        and cand.config_path.is_file()
                    ):
                        src_counts[cand.config_path] -= 1
                        remaining = src_counts[cand.config_path]
                        item_core_cf = (item.core_dir or self.core_dir).casefold()
                        cand_core_cf = cand.config_path.parent.name.casefold()
                        cand_key = (cand_core_cf, cand.name.casefold())
                        item_key = (item_core_cf, item.rom_stem.casefold())
                        same_target = cand_key == item_key
                        is_used = (cand_key in self.used_cfg_keys) or (
                            not self.used_cfg_keys
                            and cand.name.casefold() in self.used_stems
                            and cand_core_cf == self.core_dir.casefold()
                        )
                        can_rename = (
                            self.prefer_rename
                            and not is_used
                            and not same_target
                            and remaining == 0
                        )
                        if can_rename:
                            rename_config(cand.config_path, item.config_path)
                            removed_stem: str | None = cand.name
                        else:
                            duplicate_config(cand.config_path, item.config_path)
                            removed_stem = None
                        self.used_stems.add(item.rom_stem.casefold())
                        self.used_cfg_keys.add(item_key)
                        updated_records.append((item.playlist_name, item.game_index, removed_stem))
                        applied += 1
                    elif (
                        cand.bezel_cfg_path is not None
                        and cand.bezel_cfg_path.is_file()
                    ):
                        create_config_for_bezel(
                            cand.bezel_cfg_path, item.config_path, self.retroarch_dir
                        )
                        item_core_cf = (item.core_dir or self.core_dir).casefold()
                        self.used_stems.add(item.rom_stem.casefold())
                        self.used_cfg_keys.add((item_core_cf, item.rom_stem.casefold()))
                        updated_records.append((item.playlist_name, item.game_index, None))
                        applied += 1
                    else:
                        skipped += 1
                except Exception as exc:
                    errors.append(f"{item.label}: {exc}")
            self.finished_apply.emit(applied, skipped, errors, False, updated_records)
            return

        if self.mode == "bezel_project" and self.bezel_client is not None:
            try:
                self.progress.emit(
                    0,
                    max(1, len(self.bezel_items)),
                    tr("Загрузка каталога {repo}...", repo=self.bezel_repo),
                )
                self.bezel_client.get_bezel_names(
                    force_refresh=False, repo_name=self.bezel_repo
                )
            except Exception as exc:
                errors.append(tr("Каталог {repo}: {error}", repo=self.bezel_repo, error=exc))
                self.finished_apply.emit(0, len(self.bezel_items), errors, False, updated_records)
                return

            total = len(self.bezel_items)
            for idx, item in enumerate(self.bezel_items, start=1):
                if self._cancelled:
                    self.finished_apply.emit(applied, skipped, errors, True, updated_records)
                    return
                self.progress.emit(idx, total, item.label)
                try:
                    hits = self.bezel_client.match_bezel(
                        item.label, item.rom_path, top_n=1, repo_name=self.bezel_repo
                    )
                    if not hits or hits[0][1] < self.fuzzy_threshold:
                        if self.fallback_source:
                            fb_cfg: Path | None = None
                            if (
                                self.auto_vertical_fallback
                                and is_vertical_game(
                                    self.retroarch_dir, item.playlist_name, item.label
                                )
                            ):
                                fb_cfg = self._resolve_vertical_fallback_cfg()
                            if fb_cfg is None:
                                fb_cfg = self._resolve_fallback_cfg()
                            if fb_cfg is not None:
                                create_config_for_bezel(
                                    fb_cfg, item.config_path, self.retroarch_dir
                                )
                                updated_records.append(
                                    (item.playlist_name, item.game_index, None)
                                )
                                applied += 1
                                self.fallback_applied += 1
                                continue
                        skipped += 1
                        continue
                    stem = hits[0][0]
                    png_bytes = self._download_bezel_png(stem, self.bezel_repo)
                    create_new_overlay_from_image(
                        image_bytes=png_bytes,
                        rom_stem=item.rom_stem,
                        retroarch_dir=self.retroarch_dir,
                        core_dir=item.core_dir or self.core_dir,
                        bezels_subdir=self.bezels_subdir,
                        bezel_name=stem.replace("_", " "),
                    )
                    updated_records.append((item.playlist_name, item.game_index, None))
                    applied += 1
                except Exception as exc:
                    errors.append(f"{item.label}: {exc}")
            self.finished_apply.emit(applied, skipped, errors, False, updated_records)
            return

        if self.mode == "bezel_project_all" and self.bezel_client is not None:
            self._run_bezel_project_all()
            return

        self.finished_apply.emit(0, 0, errors, False, updated_records)

    def _run_bezel_project_all(self) -> None:
        assert self.bezel_client is not None
        applied = 0
        skipped = 0
        errors: list[str] = []
        updated_records: list[tuple[str, int, str | None]] = []

        existing_cfgs_by_core: dict[str, set[str]] = {}
        existing_cf = {d.casefold(): d for d in list_config_core_dirs(self.retroarch_dir)}
        info_cache: dict[str, str] = {}
        plan_groups: list[
            tuple[PlaylistInfo, str, str, list[tuple[int, object, str, str]]]
        ] = []

        def get_existing_for_core(c_dir: str) -> set[str]:
            c_cf = c_dir.casefold()
            if c_cf not in existing_cfgs_by_core:
                stems: set[str] = set()
                cfg_dir = self.retroarch_dir / "config" / c_dir
                if cfg_dir.is_dir():
                    try:
                        with os.scandir(cfg_dir) as it:
                            for entry in it:
                                if entry.is_file() and entry.name.lower().endswith(".cfg"):
                                    stems.add(entry.name[:-4].casefold())
                    except OSError:
                        pass
                existing_cfgs_by_core[c_cf] = stems
            return existing_cfgs_by_core[c_cf]

        for pl in self.all_playlists:
            if pl.name.casefold() == "applications":
                continue
            prof = get_platform_profile(pl.name)
            pl_core_dir = detect_core_dir_for_playlist(self.retroarch_dir, pl)
            repo = (
                (prof.sa_repo or prof.theme_repo)
                if self.bezel_style == "sa"
                else (prof.theme_repo or prof.sa_repo)
            )
            if not repo:
                continue

            missing_games: list[tuple[int, object, str, str]] = []
            for idx, game in enumerate(pl.games):
                g_core = detect_core_dir_for_game(
                    self.retroarch_dir,
                    pl,
                    game,
                    pl_core_dir,
                    existing_cf=existing_cf,
                    info_cache=info_cache,
                    playlist_default_core_dir=pl_core_dir,
                )
                rom_stem = get_overlay_config_stem(
                    game.label,
                    game.path,
                    pl.name,
                    legacy_arcade_names=self.legacy_arcade_names,
                    core_dir=g_core,
                    sanitized_label=game.sanitized_name,
                )
                if self.overwrite_existing or rom_stem.casefold() not in get_existing_for_core(g_core):
                    missing_games.append((idx, game, rom_stem, g_core))
            if missing_games:
                plan_groups.append((pl, prof.bezels_subdir, repo, missing_games))

        total = sum(len(mg) for *_, mg in plan_groups)
        done_cnt = 0
        if total == 0:
            self.finished_apply.emit(0, 0, errors, False, updated_records)
            return

        repo_system_cfg: dict[tuple[str, str, bool], Path | None] = {}
        repo_sys_stems: dict[str, list[str]] = {}
        overwritten_keys: set[tuple[str, str]] = set()

        for pl, bezels_subdir, repo, missing_games in plan_groups:
            if self._cancelled:
                self.finished_apply.emit(applied, skipped, errors, True, updated_records)
                return

            self.progress.emit(
                done_cnt,
                total,
                tr("[{playlist}] Загрузка каталога {repo}...", playlist=pl.name, repo=repo),
            )
            try:
                self.bezel_client.get_bezel_names(force_refresh=False, repo_name=repo)
            except RateLimitError as exc:
                errors.append(f"{pl.name} ({repo}): {exc}")
                self.finished_apply.emit(applied, skipped, errors, False, updated_records)
                return
            except Exception as exc:
                errors.append(f"{pl.name} ({repo}): {exc}")
                done_cnt += len(missing_games)
                continue

            for g_idx, game, rom_stem, g_core in missing_games:
                if self._cancelled:
                    self.finished_apply.emit(applied, skipped, errors, True, updated_records)
                    return

                done_cnt += 1
                self.progress.emit(done_cnt, total, f"[{pl.name}] {game.label}")

                existing = get_existing_for_core(g_core)
                game_key = (g_core.casefold(), rom_stem.casefold())
                if self.overwrite_existing:
                    if game_key in overwritten_keys:
                        skipped += 1
                        continue
                elif rom_stem.casefold() in existing:
                    skipped += 1
                    continue

                try:
                    hits = self.bezel_client.match_bezel(
                        game.label, game.path, top_n=1, repo_name=repo
                    )
                    if hits and hits[0][1] >= self.fuzzy_threshold:
                        stem = hits[0][0]
                        png_bytes = self._download_bezel_png(stem, repo)
                        create_new_overlay_from_image(
                            image_bytes=png_bytes,
                            rom_stem=rom_stem,
                            retroarch_dir=self.retroarch_dir,
                            core_dir=g_core,
                            bezels_subdir=bezels_subdir,
                            bezel_name=stem.replace("_", " "),
                        )
                        existing.add(rom_stem.casefold())
                        overwritten_keys.add(game_key)
                        updated_records.append((pl.name, g_idx, None))
                        applied += 1
                        continue

                    if self.auto_system_fallback:
                        is_vert = is_vertical_game(
                            self.retroarch_dir,
                            pl.name,
                            game.label,
                            getattr(game, "sanitized_name", ""),
                        )
                        fb_key = (repo, bezels_subdir, is_vert)
                        if fb_key not in repo_system_cfg:
                            fb_cfg: Path | None = None
                            if repo not in repo_sys_stems:
                                repo_sys_stems[repo] = list(
                                    self.bezel_client.get_system_bezels(
                                        force_refresh=False, repo_name=repo
                                    )
                                )
                            sys_stems = repo_sys_stems[repo]
                            if sys_stems:
                                preferred = (
                                    select_system_bezel_for_orientation(sys_stems, vertical=is_vert)
                                    or select_system_bezel_for_orientation(sys_stems, vertical=False)
                                )
                                if preferred:
                                    bezel_name = preferred.replace("_", " ")
                                    base_name = sanitize_thumbnail_name(bezel_name.strip()) or "overlay"
                                    candidate_cfg = (
                                        resolve_overlays_dir(self.retroarch_dir)
                                        / "GameBezels"
                                        / bezels_subdir
                                        / f"{base_name}.cfg"
                                    )
                                    if candidate_cfg.is_file() and not self.overwrite_existing:
                                        png_p = parse_overlay_png_path(candidate_cfg)
                                        if png_p is not None and png_p.is_file():
                                            fb_cfg = candidate_cfg
                                    if fb_cfg is None:
                                        sys_png = self._download_bezel_png(preferred, repo)
                                        fb_cfg, _ = ensure_shared_bezel_files(
                                            image_bytes=sys_png,
                                            retroarch_dir=self.retroarch_dir,
                                            bezels_subdir=bezels_subdir,
                                            bezel_name=bezel_name,
                                        )
                            repo_system_cfg[fb_key] = fb_cfg

                        fb_cfg = repo_system_cfg[fb_key]
                        if fb_cfg is not None:
                            game_cfg_path = self.retroarch_dir / "config" / g_core / f"{rom_stem}.cfg"
                            create_config_for_bezel(fb_cfg, game_cfg_path, self.retroarch_dir)
                            existing.add(rom_stem.casefold())
                            overwritten_keys.add(game_key)
                            updated_records.append((pl.name, g_idx, None))
                            applied += 1
                            self.fallback_applied += 1
                            continue

                    skipped += 1
                except Exception as exc:
                    errors.append(f"[{pl.name}] {game.label}: {exc}")

        self.finished_apply.emit(applied, skipped, errors, False, updated_records)


class OverlayPanel(QWidget):
    """Multi-platform widget for inspecting overlays, renaming/duplicating configs, and fetching bezels."""

    disk_stats_requested = pyqtSignal()

    def __init__(
        self,
        config: AppConfig,
        client: LibretroClient,
        ss_client: ScreenScraperClient | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.client = client
        self.ss_client = ss_client
        self.bezel_client = BezelProjectClient(github_token=config.github_token)

        self._playlists: list[PlaylistInfo] = []
        self._playlists_by_name: dict[str, PlaylistInfo] = {}
        self._manager: OverlayManager | None = None
        self._items: list[OverlayGameItem] = []
        self._items_by_key: dict[tuple[str, int], OverlayGameItem] = {}
        self._visible_items: list[OverlayGameItem] = []
        self._row_by_key: dict[tuple[str, int], int] = {}
        self._current_bezels_subdir: str = "PSX"
        self._has_scanned: bool = False

        self._overview_stats: OverlayTotalDiskStats | None = None
        self._overview_gen: int = 0
        self._overview_worker: _OverlayOverviewWorker | None = None
        self._missing_by_playlist: dict[str, tuple[int, int]] = {}
        self._last_apply_mode: str = ""

        self._scan_gen: int = 0
        self._scan_worker: _OverlayScanWorker | None = None
        self._pending_scan: bool = False

        self._preview_gen: int = 0
        self._preview_worker: _OverlayPreviewWorker | None = None
        self._pending_preview: tuple[int, str, OverlayManager, Path | None, OverlayCandidate | None, Path | None] | None = None
        self._preview_cache: OrderedDict[str, tuple[QImage, Path]] = OrderedDict()
        self._last_preview_img: QImage | None = None
        self._shot_path_cache: dict[tuple[str, str], Path | None] = {}

        self._apply_gen: int = 0
        self._apply_worker: _OverlayApplyWorker | None = None
        self._drop_gen: int = 0
        self._drop_worker: _DropOverlayWorker | None = None
        self._arcade_horiz_gen: int = 0
        self._arcade_horiz_worker: _ArcadeHorizontalWorker | None = None
        self._fix_vert_gen: int = 0
        self._sync_cores_gen: int = 0
        self._sync_cores_worker: _SyncCoresWorker | None = None
        self._fix_vert_worker: _FixVerticalWorker | None = None
        self._stopping: bool = False

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(120)
        self._search_timer.timeout.connect(self._rebuild_table)

        self._build_ui()

    def get_overview_stats(self) -> OverlayTotalDiskStats | None:
        """Return latest computed per-playlist and total overlay disk stats."""
        return self._overview_stats

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        # Row 1: Context (Platform, Core, Style, toggles) + right-aligned utilities
        top_row = QHBoxLayout()
        self.lbl_playlist = QLabel()
        top_row.addWidget(self.lbl_playlist)
        self.playlist_combo = SearchableComboBox()
        self.playlist_combo.setMinimumWidth(220)
        self.playlist_combo.setMaxVisibleItems(16)
        self.playlist_combo.currentIndexChanged.connect(self._on_playlist_changed)
        top_row.addWidget(self.playlist_combo)

        self.lbl_core = QLabel()
        top_row.addWidget(self.lbl_core)
        self.core_combo = SearchableComboBox()
        self.core_combo.setMaxVisibleItems(16)
        self.core_combo.setEditable(True)
        self.core_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.core_combo.addItems(["PCSX-ReARMed", "SwanStation"])
        self.core_combo.activated.connect(lambda _i: self.refresh_overlays())
        top_row.addWidget(self.core_combo)

        self.lbl_bezel_project = QLabel()
        top_row.addWidget(self.lbl_bezel_project)
        self.style_combo = SearchableComboBox()
        self.style_combo.addItem("", "theme")
        self.style_combo.addItem("", "sa")
        self.style_combo.currentIndexChanged.connect(self._on_style_changed)
        top_row.addWidget(self.style_combo)

        self.chk_rename = QCheckBox()
        self.chk_rename.setChecked(True)
        self.chk_rename.stateChanged.connect(
            lambda _s: self._update_action_buttons(self._selected_item())
        )
        top_row.addWidget(self.chk_rename)

        self.chk_legacy_arcade_cfg = QCheckBox()
        self.chk_legacy_arcade_cfg.setChecked(self.config.legacy_arcade_config_names)
        self.chk_legacy_arcade_cfg.stateChanged.connect(self._on_legacy_arcade_names_changed)
        top_row.addWidget(self.chk_legacy_arcade_cfg)
        top_row.addStretch()

        self.btn_disk_stats = QPushButton()
        self.btn_disk_stats.setIcon(fa_icon("chart-pie", "accent"))
        self.btn_disk_stats.clicked.connect(self.disk_stats_requested.emit)
        top_row.addWidget(self.btn_disk_stats)

        self.btn_refresh = QPushButton()
        self.btn_refresh.setIcon(fa_icon("arrows-rotate", "primary"))
        self.btn_refresh.clicked.connect(self.refresh_overlays)
        top_row.addWidget(self.btn_refresh)
        root.addLayout(top_row)

        # Row 2: Bulk / Playlist actions
        bulk_row = QHBoxLayout()
        self.btn_bulk_bezel = QPushButton()
        self.btn_bulk_bezel.setIcon(fa_icon("download", "primary"))
        self.btn_bulk_bezel.clicked.connect(self._bulk_download_bezel_project)
        bulk_row.addWidget(self.btn_bulk_bezel)

        self.btn_bulk_bezel_all = QPushButton()
        self.btn_bulk_bezel_all.setIcon(fa_icon("cloud-arrow-down", "primary"))
        self.btn_bulk_bezel_all.clicked.connect(self._bulk_download_bezel_project_all)
        bulk_row.addWidget(self.btn_bulk_bezel_all)

        self.btn_bulk_dup = QPushButton()
        self.btn_bulk_dup.setIcon(fa_icon("clone", "primary"))
        self.btn_bulk_dup.clicked.connect(self._bulk_apply_local_matches)
        bulk_row.addWidget(self.btn_bulk_dup)

        self.btn_platform_bezel = QPushButton()
        self.btn_platform_bezel.setIcon(fa_icon("tv", "accent"))
        self.btn_platform_bezel.clicked.connect(self._open_platform_overlay_dialog)
        bulk_row.addWidget(self.btn_platform_bezel)

        self.btn_arcade_horizontal = QPushButton()
        self.btn_arcade_horizontal.setIcon(fa_icon("arrows-left-right", "success"))
        self.btn_arcade_horizontal.clicked.connect(self._apply_default_arcade_horizontal)
        bulk_row.addWidget(self.btn_arcade_horizontal)

        self.btn_fix_vertical = QPushButton()
        self.btn_fix_vertical.setIcon(fa_icon("arrows-up-down", "warning"))
        self.btn_fix_vertical.clicked.connect(self._fix_vertical_overlays)
        bulk_row.addWidget(self.btn_fix_vertical)

        self.btn_sync_cores = QPushButton()
        self.btn_sync_cores.setIcon(fa_icon("right-left", "primary"))
        self.btn_sync_cores.clicked.connect(self._sync_overlays_across_cores)
        bulk_row.addWidget(self.btn_sync_cores)
        bulk_row.addStretch()
        root.addLayout(bulk_row)

        # Center splitter
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)

        # Search -> Filter directly above the table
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
        self.filter_combo.addItem("", "missing_match")
        self.filter_combo.addItem("", "missing_nomatch")
        self.filter_combo.addItem("", "has_cfg")
        self.filter_combo.addItem("", "broken_cfg")
        self.filter_combo.addItem("", "orientation_mismatch")
        self.filter_combo.currentIndexChanged.connect(self._rebuild_table)
        filter_row.addWidget(self.filter_combo)
        left_layout.addLayout(filter_row)

        self.table = QTableWidget(0, 5)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.table,
            [90, 210, 170, 140, 180],
            on_sort=self._on_table_sorted,
        )
        self.table.itemSelectionChanged.connect(self._on_row_selected)
        self.table.doubleClicked.connect(self._open_overlay_dialog)
        left_layout.addWidget(self.table, 1)

        self.summary_label = QLabel()
        left_layout.addWidget(self.summary_label)

        self.disk_stats_label = QLabel()
        self.disk_stats_label.setWordWrap(True)
        self.disk_stats_label.setStyleSheet("color: #aaa; font-size: 11px;")
        left_layout.addWidget(self.disk_stats_label)
        splitter.addWidget(left)

        # Right details + preview
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)

        self.info_box = QGroupBox()
        form = QFormLayout(self.info_box)

        self.info_game_lbl = QLabel("—")
        self.info_game_lbl.setWordWrap(True)
        self.info_game_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_info_game = QLabel()
        form.addRow(self.lbl_info_game, self.info_game_lbl)

        self.info_cfg_name_lbl = QLabel("—")
        self.info_cfg_name_lbl.setWordWrap(True)
        self.info_cfg_name_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_info_cfg_name = QLabel()
        form.addRow(self.lbl_info_cfg_name, self.info_cfg_name_lbl)

        self.info_cfg_path_lbl = QLabel("—")
        self.info_cfg_path_lbl.setWordWrap(True)
        self.info_cfg_path_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_info_cfg_path = QLabel()
        form.addRow(self.lbl_info_cfg_path, self.info_cfg_path_lbl)

        self.info_overlay_lbl = QLabel("—")
        self.info_overlay_lbl.setWordWrap(True)
        self.info_overlay_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_info_overlay = QLabel()
        form.addRow(self.lbl_info_overlay, self.info_overlay_lbl)

        self.info_suggest_lbl = QLabel("—")
        self.info_suggest_lbl.setWordWrap(True)
        self.lbl_info_suggest = QLabel()
        form.addRow(self.lbl_info_suggest, self.info_suggest_lbl)
        right_layout.addWidget(self.info_box)

        self.preview_box = QGroupBox()
        pv_layout = QVBoxLayout(self.preview_box)
        pv_hdr_row = QHBoxLayout()
        self.preview_caption_lbl = QLabel()
        self.preview_caption_lbl.setStyleSheet("color: #aaa; font-size: 11px;")
        pv_hdr_row.addWidget(self.preview_caption_lbl, 1)

        self.chk_show_screenshot = QCheckBox()
        self.chk_show_screenshot.setChecked(self.config.show_screenshot_in_overlay)
        self.chk_show_screenshot.stateChanged.connect(self._on_show_screenshot_changed)
        pv_hdr_row.addWidget(self.chk_show_screenshot)

        self.chk_show_shader = QCheckBox()
        self.chk_show_shader.setChecked(self.config.show_shader_in_overlay)
        self.chk_show_shader.setEnabled(self.chk_show_screenshot.isChecked())
        self.chk_show_shader.stateChanged.connect(self._on_show_shader_changed)
        pv_hdr_row.addWidget(self.chk_show_shader)
        pv_layout.addLayout(pv_hdr_row)

        self.preview_img_lbl = _DroppableOverlayLabel()
        self.preview_img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_img_lbl.setMinimumSize(320, 180)
        self.preview_img_lbl.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored
        )
        self.preview_img_lbl.setStyleSheet(
            "border: 1px solid #444; border-radius: 4px; background: #181818; color: #999;"
        )
        self.preview_img_lbl.image_dropped.connect(self._on_overlay_image_dropped)
        pv_layout.addWidget(self.preview_img_lbl, 1)
        right_layout.addWidget(self.preview_box, 1)

        actions_row = QHBoxLayout()
        self.btn_dup_one = QPushButton()
        self.btn_dup_one.setIcon(fa_icon("copy", "primary"))
        self.btn_dup_one.clicked.connect(self._apply_selected_suggestion)
        actions_row.addWidget(self.btn_dup_one)

        self.btn_pick_create = QPushButton()
        self.btn_pick_create.setIcon(fa_icon("magnifying-glass", "primary"))
        self.btn_pick_create.clicked.connect(self._open_overlay_dialog)
        actions_row.addWidget(self.btn_pick_create)

        actions_row.addStretch()

        self.btn_delete_cfg = QPushButton()
        self.btn_delete_cfg.setIcon(fa_icon("trash", "danger"))
        self.btn_delete_cfg.clicked.connect(self._delete_selected_config)
        actions_row.addWidget(self.btn_delete_cfg)
        right_layout.addLayout(actions_row)

        folders_row = QHBoxLayout()
        folders_row.addStretch()
        self.btn_open_cfg = QPushButton()
        self.btn_open_cfg.setIcon(fa_icon("folder-open", "folder"))
        self.btn_open_cfg.clicked.connect(self._open_configs_folder)
        folders_row.addWidget(self.btn_open_cfg)

        self.btn_open_bezels = QPushButton()
        self.btn_open_bezels.setIcon(fa_icon("folder-open", "folder"))
        self.btn_open_bezels.clicked.connect(self._open_bezels_folder)
        folders_row.addWidget(self.btn_open_bezels)
        right_layout.addLayout(folders_row)

        splitter.addWidget(right)
        splitter.setSizes([560, 720])
        root.addWidget(splitter, 1)

        # Progress row
        prog_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        prog_row.addWidget(self.progress_bar, 1)

        self.status_label = QLabel()
        self.status_label.setMinimumWidth(260)
        prog_row.addWidget(self.status_label)

        self.btn_cancel = QPushButton()
        self.btn_cancel.setIcon(fa_icon("ban", "white"))
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.setStyleSheet(
            "QPushButton:enabled { background-color: #8a2c2c; color: #ffffff; font-weight: bold; }"
        )
        self.btn_cancel.clicked.connect(self._cancel_apply_worker)
        prog_row.addWidget(self.btn_cancel)
        root.addLayout(prog_row)

        # Log panel (hidden in Simple mode, mirrors Thumbnails tab)
        self.log_group = QGroupBox()
        log_layout = QVBoxLayout(self.log_group)
        log_layout.setContentsMargins(6, 4, 6, 6)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(130)
        log_layout.addWidget(self.log_view)
        root.addWidget(self.log_group)

        self.retranslate_ui()
        self._update_action_buttons(None)

    def retranslate_ui(self) -> None:
        self.lbl_playlist.setText(tr("Плейлист:"))
        self.lbl_core.setText(tr("Ядро (папка config):"))
        self.lbl_bezel_project.setText(tr("Bezel Project:"))

        style_texts = [tr("Theme (bezelproject-*)"), tr("System Art (bezelprojectSA-*)")]
        for i, txt in enumerate(style_texts):
            if i < self.style_combo.count():
                self.style_combo.setItemText(i, txt)

        self.chk_rename.setText(tr("Переименовывать .cfg (если не занят)"))
        self.chk_rename.setToolTip(
            tr(
                "Если исходный .cfg больше не используется другой игрой, он будет переименован вместо дублирования"
            )
        )
        self.chk_legacy_arcade_cfg.setText(tr("Использовать старые имена конфигов"))
        self.chk_legacy_arcade_cfg.setToolTip(tr(LEGACY_CONFIG_NAMES_TOOLTIP))
        self.chk_show_screenshot.setText(tr("Показывать скриншот в оверлее"))
        self.chk_show_screenshot.setToolTip(
            tr(
                "Если для игры уже скачан скриншот (Named_Snaps / Named_Titles), подставлять его внутрь прозрачного окна оверлея на предпросмотре"
            )
        )
        self.chk_show_shader.setText(tr("Показывать шейдер"))
        self.chk_show_shader.setToolTip(
            tr(
                "Применять активный GLSL-шейдер выбранного ядра (или глобальный) к скриншоту внутри оверлея"
            )
        )

        self.lbl_search.setText(tr("Поиск:"))
        self.search_edit.setPlaceholderText(tr("Поиск игры или имени .cfg..."))
        self.lbl_filter.setText(tr("Фильтр:"))
        filter_texts = [
            tr("Все игры"),
            tr("Без конфига"),
            tr("Без конфига (есть автоподбор)"),
            tr("Без конфига (нет совпадений)"),
            tr("Конфиг есть"),
            tr("Битые конфиги (нет PNG)"),
            tr("Несоответствие ориентации (↕/↔)"),
        ]
        for i, txt in enumerate(filter_texts):
            if i < self.filter_combo.count():
                self.filter_combo.setItemText(i, txt)

        self.btn_refresh.setText(tr("Обновить оверлеи"))
        self.btn_bulk_dup.setText(tr("Переименовать / Продублировать все"))
        self.btn_bulk_bezel.setText(tr("Скачать (плейлист)"))
        self.btn_bulk_bezel.setToolTip(
            tr(
                "Скачать недостающие оверлеи и конфиги из репозитория thebezelproject для текущего плейлиста"
            )
        )
        self.btn_bulk_bezel_all.setText(tr("Скачать (все плейлисты)"))
        self.btn_bulk_bezel_all.setToolTip(
            tr("Скачать недостающие оверлеи с The Bezel Project для всех плейлистов сразу")
        )
        self.btn_platform_bezel.setText(tr("Общий оверлей платформы..."))
        self.btn_platform_bezel.setToolTip(
            tr("Установить единый оверлей на папку ROM или на всё ядро выбранной платформы")
        )
        self.btn_arcade_horizontal.setText(tr("Аркады: Horizontal по умолч."))
        self.btn_arcade_horizontal.setToolTip(
            tr(
                "Назначить горизонтальный оверлей по умолчанию (MAME-Horizontal) для всех аркадных "
                "эмуляторов/папок и исправить горизонтальные игры, у которых стоит вертикальный оверлей"
            )
        )
        self.btn_disk_stats.setText(tr("Статистика диска..."))
        self.btn_disk_stats.setToolTip(
            tr("Показать объём на диске по каждому плейлисту и итого")
        )

        self.table.setHorizontalHeaderLabels(
            [
                tr("Плейлист"),
                tr("Игра"),
                tr("Имя ROM (.cfg)"),
                tr("Статус"),
                tr("Оверлей / Предложение"),
            ]
        )
        self.info_box.setTitle(tr("Информация об оверлее"))
        self.lbl_info_game.setText(tr("Игра:"))
        self.lbl_info_cfg_name.setText(tr("Имя .cfg:"))
        self.lbl_info_cfg_path.setText(tr("Путь конфига:"))
        self.lbl_info_overlay.setText(tr("Текущий оверлей:"))
        self.lbl_info_suggest.setText(tr("Автоподбор:"))

        self.preview_box.setTitle(tr("Предпросмотр оверлея (16:9)"))
        self.preview_img_lbl.setToolTip(
            tr("Можно перетащить сюда PNG/JPG/WebP файл для создания оверлея")
        )

        self.btn_pick_create.setText(tr("Подобрать / Скачать / Создать..."))
        self.btn_delete_cfg.setText(tr("Удалить конфиг"))
        self.btn_fix_vertical.setText(tr("Исправить верт. оверлеи"))
        self.btn_fix_vertical.setToolTip(
            tr("Перевести вертикальные игры (по скриншотам) с горизонтального на вертикальный оверлей")
        )
        self.btn_sync_cores.setText(tr("Синхр. между ядрами"))
        self.btn_sync_cores.setToolTip(
            tr(
                "Скопировать игровые оверлеи (.cfg) текущего плейлиста во все его папки ядер, чтобы оверлеи сохранялись при смене ядра в RetroArch"
            )
        )
        self.btn_open_cfg.setText(tr("Папка конфигов"))
        self.btn_open_bezels.setText(tr("Папка GameBezels"))
        self.btn_cancel.setText(tr("Отменить скачивание"))
        self.log_group.setTitle(tr("Журнал"))

        busy = self._has_active_mutation_worker()
        if not busy:
            self.status_label.setText(tr("Готово"))

        self._update_playlist_combo_labels()
        self._update_summary_label()
        self._update_disk_stats_label()
        for it in self._visible_items:
            self._update_row_for_item(it)
        sel = self._selected_item()
        if sel is not None:
            self._on_row_selected()
        else:
            self._clear_details()

    def reset_for_new_dir(self) -> None:
        """Clear all stale overlay scan state and UI tables for a directory change."""
        self._scan_gen += 1
        self._overview_gen += 1
        self._preview_gen += 1
        self._apply_gen += 1
        self._drop_gen += 1
        self._arcade_horiz_gen += 1
        self._fix_vert_gen += 1
        self._sync_cores_gen += 1
        if self._apply_worker:
            self._apply_worker.cancel()
        if self._sync_cores_worker:
            self._sync_cores_worker.cancel()
        stop_worker_safely(self._sync_cores_worker, 1500)
        self._sync_cores_worker = None
        stop_worker_safely(self._apply_worker, 1500)
        stop_worker_safely(self._scan_worker, 1500)
        stop_worker_safely(self._overview_worker, 1500)
        stop_worker_safely(self._preview_worker, 1200)
        stop_worker_safely(self._drop_worker, 1500)
        stop_worker_safely(self._arcade_horiz_worker, 1500)
        stop_worker_safely(self._fix_vert_worker, 1500)
        self._apply_worker = None
        self._scan_worker = None
        self._overview_worker = None
        self._preview_worker = None
        self._drop_worker = None
        self._arcade_horiz_worker = None
        self._fix_vert_worker = None
        self._pending_scan = False
        self._pending_preview = None
        self._preview_cache.clear()
        self._shot_path_cache.clear()
        self._missing_by_playlist.clear()
        self._overview_stats = None
        self._manager = None
        self._items = []
        self._items_by_key.clear()
        self._visible_items = []
        self._row_by_key.clear()
        self._has_scanned = False

        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.table.blockSignals(False)
        self._clear_details()
        self._update_summary_label()
        self._update_disk_stats_label()

    # ------------------------------------------------------------------
    # Platform & Core Selection
    # ------------------------------------------------------------------

    def set_playlists(
        self, playlists: list[PlaylistInfo], trigger_scan: bool = False
    ) -> None:
        self.reset_for_new_dir()
        self._playlists = [
            pl for pl in playlists if pl.name.casefold() != "applications"
        ]
        self._playlists_by_name = {pl.name: pl for pl in self._playlists}
        self.bezel_client.update_token(self.config.github_token)

        if not self.config.is_valid_retroarch_dir() or not self._playlists:
            self.core_combo.blockSignals(True)
            self.core_combo.clear()
            self.core_combo.addItems(["PCSX-ReARMed", "SwanStation"])
            self.core_combo.blockSignals(False)

            self.playlist_combo.blockSignals(True)
            self.playlist_combo.clear()
            self.playlist_combo.blockSignals(False)
            self._update_action_buttons(None)
            self._update_disk_stats_label()
            return

        # Populate core combo with existing RetroArch config directories
        ra_dir = Path(self.config.retroarch_dir)
        core_dirs = set(list_config_core_dirs(ra_dir))
        core_dirs.update({"PCSX-ReARMed", "SwanStation"})
        self.core_combo.blockSignals(True)
        self.core_combo.clear()
        self.core_combo.addItems(sorted(core_dirs, key=str.casefold))
        self.core_combo.blockSignals(False)

        ps1_pls = [pl for pl in self._playlists if is_ps1_playlist(pl)]
        prev = self.playlist_combo.currentData()

        self.playlist_combo.blockSignals(True)
        self.playlist_combo.clear()
        if ps1_pls and is_ps_classic_profile(self.config):
            self.playlist_combo.addItem(tr("Все PS1 плейлисты"), ALL_PS1_KEY)
        for pl in self._playlists:
            self.playlist_combo.addItem(f"{pl.name} ({len(pl.games)})", pl.name)
        idx = self.playlist_combo.findData(prev)
        self.playlist_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.playlist_combo.blockSignals(False)

        self._sync_core_and_repo_for_selection()
        self._update_playlist_combo_labels()
        self._update_disk_stats_label()
        self._refresh_overview_stats()
        if trigger_scan:
            self.refresh_overlays()

    def _has_active_mutation_worker(self) -> bool:
        return any(
            w is not None and w.isRunning()
            for w in (
                self._scan_worker,
                self._apply_worker,
                self._sync_cores_worker,
                self._arcade_horiz_worker,
                self._fix_vert_worker,
                self._drop_worker,
            )
        )

    def _refresh_overview_stats(self) -> None:
        if self._stopping or not self._playlists or not self.config.is_valid_retroarch_dir():
            return
        self._overview_gen += 1
        gen = self._overview_gen
        if self._overview_worker and self._overview_worker.isRunning():
            stop_worker_safely(self._overview_worker, timeout_ms=1000)
            self._overview_worker = None
        worker = _OverlayOverviewWorker(
            generation=gen,
            retroarch_dir=Path(self.config.retroarch_dir),
            playlists=self._playlists,
            legacy_arcade_names=self.chk_legacy_arcade_cfg.isChecked(),
            parent=self,
        )
        worker.finished_overview.connect(self._on_overview_stats_ready)
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(self._on_overview_thread_finished)
        self._overview_worker = worker
        worker.start()

    def _on_overview_thread_finished(self) -> None:
        if self.sender() is self._overview_worker:
            self._overview_worker = None

    def _on_overview_stats_ready(self, gen: int, stats: object) -> None:
        if gen != self._overview_gen or not isinstance(stats, OverlayTotalDiskStats):
            return
        self._overview_stats = stats
        for pl_name, st in stats.per_playlist.items():
            self._missing_by_playlist[pl_name] = (st.missing_configs, st.total_games)
        self._update_playlist_combo_labels()
        self._update_disk_stats_label()

    def _update_playlist_combo_labels(self) -> None:
        for i in range(self.playlist_combo.count()):
            key = self.playlist_combo.itemData(i)
            if key == ALL_PS1_KEY:
                ps1_pls = [pl for pl in self._playlists if is_ps1_playlist(pl)]
                if ps1_pls and all(pl.name in self._missing_by_playlist for pl in ps1_pls):
                    miss = sum(self._missing_by_playlist[pl.name][0] for pl in ps1_pls)
                    tot = sum(self._missing_by_playlist[pl.name][1] for pl in ps1_pls)
                    self.playlist_combo.setItemText(
                        i,
                        tr(
                            "Все PS1 плейлисты — не хватает: {miss} / {tot}",
                            miss=miss,
                            tot=tot,
                        ),
                    )
                else:
                    self.playlist_combo.setItemText(i, tr("Все PS1 плейлисты"))
                continue

            pl = self._playlists_by_name.get(str(key))
            if pl is None:
                continue
            counts = self._missing_by_playlist.get(pl.name)
            if counts is not None:
                miss, tot = counts
                self.playlist_combo.setItemText(
                    i, tr("{name} — не хватает: {miss} / {tot}", name=pl.name, miss=miss, tot=tot)
                )
            else:
                self.playlist_combo.setItemText(i, f"{pl.name} ({len(pl.games)})")

    def _update_disk_stats_label(self) -> None:
        stats = self._overview_stats
        if stats is None:
            self.disk_stats_label.setText(
                tr("Место на диске: подсчёт...") if self._playlists else tr("Место на диске: —")
            )
            return

        key = self.playlist_combo.currentData()
        total_note = tr(
            "Все платформы: {total} (оверлеи: {bezels} [{b_files}], конфиги: {configs} [{c_files}])",
            total=format_bytes(stats.total_bytes),
            bezels=format_bytes(stats.total_bezels_bytes),
            b_files=stats.total_bezels_files,
            configs=format_bytes(stats.total_configs_bytes),
            c_files=stats.total_configs_files,
        )
        if key == ALL_PS1_KEY:
            ps1_pls = [pl for pl in self._playlists if is_ps1_playlist(pl)]
            st = next((stats.per_playlist.get(pl.name) for pl in ps1_pls if pl.name in stats.per_playlist), None)
        else:
            st = stats.per_playlist.get(str(key))

        if st is not None:
            self.disk_stats_label.setText(
                tr(
                    "Место ({subdir}): {total} (оверлеи: {bezels} [{b_files}] • конфиги: {configs} [{c_files}]) | {total_note}",
                    subdir=st.bezels_subdir,
                    total=format_bytes(st.total_bytes),
                    bezels=format_bytes(st.bezels_bytes),
                    b_files=st.bezels_files,
                    configs=format_bytes(st.configs_bytes),
                    c_files=st.configs_files,
                    total_note=total_note,
                )
            )
        else:
            self.disk_stats_label.setText(tr("Место на диске: {total_note}", total_note=total_note))

    def _active_selection_context(self) -> tuple[list[PlaylistInfo], bool, str, str, str]:
        """Return (target_playlists, ps1_only, default_core_dir, bezels_subdir, ss_system_id)."""
        key = self.playlist_combo.currentData()
        ra_dir = Path(self.config.retroarch_dir)
        if key == ALL_PS1_KEY:
            ps1_pls = [pl for pl in self._playlists if is_ps1_playlist(pl)]
            prof = get_platform_profile("Sony - PlayStation")
            core_dir = detect_core_dir_for_playlist(ra_dir, ps1_pls[0]) if ps1_pls else prof.default_core_dir
            return ps1_pls, True, core_dir, prof.bezels_subdir, prof.ss_system_id

        pl = self._playlists_by_name.get(str(key))
        if pl is not None:
            prof = get_platform_profile(pl.name)
            core_dir = detect_core_dir_for_playlist(ra_dir, pl)
            return [pl], False, core_dir, prof.bezels_subdir, prof.ss_system_id

        prof = get_platform_profile("Sony - PlayStation")
        return [], False, prof.default_core_dir, prof.bezels_subdir, prof.ss_system_id

    def _current_bezel_repo(self) -> str:
        key = self.playlist_combo.currentData()
        if key == ALL_PS1_KEY:
            prof = get_platform_profile("Sony - PlayStation")
        elif key and str(key) in self._playlists_by_name:
            prof = get_platform_profile(str(key))
        else:
            prof = get_platform_profile("Sony - PlayStation")

        style = self.style_combo.currentData()
        if style == "sa":
            return prof.sa_repo or prof.theme_repo or "bezelproject-PSX"
        return prof.theme_repo or prof.sa_repo or "bezelproject-PSX"

    def _sync_core_and_repo_for_selection(self) -> None:
        _, _, core_dir, bezels_subdir, _ = self._active_selection_context()
        self._current_bezels_subdir = bezels_subdir

        self.core_combo.blockSignals(True)
        idx = self.core_combo.findText(core_dir, Qt.MatchFlag.MatchFixedString)
        if idx >= 0:
            self.core_combo.setCurrentIndex(idx)
        else:
            self.core_combo.addItem(core_dir)
            self.core_combo.setCurrentIndex(self.core_combo.count() - 1)
        self.core_combo.blockSignals(False)

        self.bezel_client.set_repo(self._current_bezel_repo())

    def _on_playlist_changed(self) -> None:
        self._sync_core_and_repo_for_selection()
        if self._has_scanned or self.isVisible():
            self.refresh_overlays()

    def _on_style_changed(self) -> None:
        self.bezel_client.set_repo(self._current_bezel_repo())

    def ensure_scanned(self) -> None:
        """Run initial scan lazily when the Overlays tab becomes active."""
        if not self._has_scanned:
            self.refresh_overlays()

    # ------------------------------------------------------------------
    # Scanning
    # ------------------------------------------------------------------

    def refresh_overlays(self) -> None:
        if self._stopping or not self.config.is_valid_retroarch_dir() or not self._playlists:
            self.reset_for_new_dir()
            return
        self._preview_cache.clear()
        self._shot_path_cache.clear()
        self._has_scanned = True
        self._scan_gen += 1
        gen = self._scan_gen

        if self._scan_worker and self._scan_worker.isRunning():
            self._pending_scan = True
            return
        self._launch_scan_worker(gen)

    def apply_ui_mode(self, mode: str) -> None:
        """Show/hide advanced overlay controls for Simple vs Pro interface mode."""
        is_pro = (mode or "pro").strip().lower() == "pro"
        for w in (
            self.chk_rename,
            self.chk_legacy_arcade_cfg,
            self.btn_disk_stats,
            self.btn_bulk_dup,
            self.btn_arcade_horizontal,
            self.btn_fix_vertical,
            self.btn_sync_cores,
            self.btn_dup_one,
            self.btn_open_cfg,
            self.btn_open_bezels,
            self.info_box,
            self.log_group,
        ):
            w.setVisible(is_pro)
        QTimer.singleShot(0, self._rescale_current_preview)

    def _append_log(self, level: str, message: str) -> None:
        self.log_view.appendPlainText(f"[{level}] {message}")
        if level == "ERROR":
            logger.error(message)
        elif level == "WARNING":
            logger.warning(message)
        else:
            logger.info(message)

    def _on_show_screenshot_changed(self) -> None:
        self.config.show_screenshot_in_overlay = self.chk_show_screenshot.isChecked()
        self.chk_show_shader.setEnabled(self.chk_show_screenshot.isChecked())
        try:
            self.config.save()
        except OSError as exc:
            logger.warning("Failed to save show_screenshot_in_overlay: %s", exc)
        sel = self._selected_item()
        if sel is not None:
            self._request_preview(sel)

    def _on_show_shader_changed(self) -> None:
        self.config.show_shader_in_overlay = self.chk_show_shader.isChecked()
        try:
            self.config.save()
        except OSError as exc:
            logger.warning("Failed to save show_shader_in_overlay: %s", exc)
        sel = self._selected_item()
        if sel is not None:
            self._request_preview(sel)

    def _on_legacy_arcade_names_changed(self) -> None:
        self.config.legacy_arcade_config_names = self.chk_legacy_arcade_cfg.isChecked()
        try:
            self.config.save()
        except OSError as exc:
            logger.warning("Failed to save legacy_arcade_config_names: %s", exc)
        if self._playlists and self.config.is_valid_retroarch_dir():
            self._refresh_overview_stats()
            if self._has_scanned or self.isVisible():
                self.refresh_overlays()

    def _launch_scan_worker(self, gen: int) -> None:
        if self._stopping or not self.config.is_valid_retroarch_dir():
            return
        target_pls, ps1_only, _, bezels_subdir, _ = self._active_selection_context()
        core_dir = self.core_combo.currentText().strip() or "PCSX-ReARMed"
        self._current_bezels_subdir = bezels_subdir
        self._set_busy(
            True,
            tr(
                "Сканирование {core_dir} и GameBezels/{subdir}...",
                core_dir=core_dir,
                subdir=bezels_subdir,
            ),
        )
        worker = _OverlayScanWorker(
            generation=gen,
            retroarch_dir=Path(self.config.retroarch_dir),
            core_dir=core_dir,
            bezels_subdir=bezels_subdir,
            playlists=target_pls,
            ps1_only=ps1_only,
            legacy_arcade_names=self.chk_legacy_arcade_cfg.isChecked(),
            parent=self,
        )
        worker.finished_scan.connect(self._on_scan_finished)
        worker.error_occurred.connect(self._on_scan_error)
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(self._on_scan_thread_finished)
        self._scan_worker = worker
        worker.start()

    def _on_scan_thread_finished(self) -> None:
        if self.sender() is self._scan_worker:
            self._scan_worker = None

    def _on_scan_finished(self, gen: int, manager: object, items: object) -> None:
        if self._stopping:
            return
        if self._pending_scan:
            self._pending_scan = False
            self._launch_scan_worker(self._scan_gen)
            return

        self._set_busy(False, tr("Готово"))
        if gen != self._scan_gen:
            return
        if isinstance(manager, OverlayManager) and isinstance(items, list):
            self._manager = manager
            self._items = items
            self._items_by_key = {(it.playlist_name, it.game_index): it for it in items}
            self._sync_missing_counts_from_items()
            self._update_playlist_combo_labels()
            self._update_disk_stats_label()
            self._rebuild_table()

    def _sync_missing_counts_from_items(self) -> None:
        key = self.playlist_combo.currentData()
        by_pl: dict[str, list[OverlayGameItem]] = {}
        for it in self._items:
            by_pl.setdefault(it.playlist_name, []).append(it)
        if key == ALL_PS1_KEY:
            for pl in self._playlists:
                if is_ps1_playlist(pl):
                    group = by_pl.get(pl.name, [])
                    self._missing_by_playlist[pl.name] = (
                        sum(1 for it in group if not it.has_config),
                        len(group),
                    )
        elif key and str(key) in self._playlists_by_name:
            pl_name = str(key)
            group = by_pl.get(pl_name, [])
            self._missing_by_playlist[pl_name] = (
                sum(1 for it in group if not it.has_config),
                len(group),
            )

    def _on_scan_error(self, gen: int, message: str) -> None:
        if self.sender() is self._scan_worker:
            self._scan_worker = None
        if self._stopping:
            return
        if self._pending_scan:
            self._pending_scan = False
            self._launch_scan_worker(self._scan_gen)
            return
        self._set_busy(False, tr("Ошибка сканирования: {error}", error=message))

    def _set_busy(self, busy: bool, status: str = "") -> None:
        self.btn_refresh.setEnabled(not busy)
        self.btn_bulk_dup.setEnabled(not busy)
        self.btn_bulk_bezel.setEnabled(not busy)
        self.btn_bulk_bezel_all.setEnabled(not busy)
        self.btn_platform_bezel.setEnabled(not busy)
        self.btn_arcade_horizontal.setEnabled(not busy)
        self.btn_sync_cores.setEnabled(not busy and bool(self._playlists))
        self.core_combo.setEnabled(not busy)
        self.playlist_combo.setEnabled(not busy)
        self.style_combo.setEnabled(not busy)
        self.chk_legacy_arcade_cfg.setEnabled(not busy)
        has_apply = (self._apply_worker is not None) or (
            self._sync_cores_worker is not None
        )
        self.btn_cancel.setEnabled(busy and has_apply)
        self._update_action_buttons(None if busy else self._selected_item(), busy_override=busy)
        if status:
            self.status_label.setText(status)

    # ------------------------------------------------------------------
    # Table, In-Place Row Updates, & Preview
    # ------------------------------------------------------------------

    def _used_config_stems(self) -> set[str]:
        return {it.rom_stem.casefold() for it in self._items if it.has_config}

    def _used_config_keys(self) -> set[tuple[str, str]]:
        default_core = self._manager.core_dir if self._manager is not None else ""
        return {
            ((it.core_dir or default_core).casefold(), it.rom_stem.casefold())
            for it in self._items
            if it.has_config
        }

    def _can_rename_suggestion(self, item: OverlayGameItem | None) -> bool:
        if not self.chk_rename.isChecked() or item is None or item.has_config:
            return False
        sugg = item.suggestion
        if sugg is None or sugg.source_kind != "config" or sugg.config_path is None:
            return False
        default_core = self._manager.core_dir if self._manager is not None else ""
        cand_key = (sugg.config_path.parent.name.casefold(), sugg.name.casefold())
        item_key = ((item.core_dir or default_core).casefold(), item.rom_stem.casefold())
        if cand_key == item_key:
            return False
        return cand_key not in self._used_config_keys()

    def _format_row_cells(
        self, item: OverlayGameItem
    ) -> tuple[str, QColor, str, QColor | None]:
        threshold = self.config.fuzzy_threshold
        green = QColor(90, 200, 120)
        amber = QColor(230, 180, 90)
        red = QColor(225, 95, 95)
        tint_amber = QColor(110, 80, 30, 75)
        tint_red = QColor(95, 40, 40, 75)

        if item.has_config:
            if item.orientation_mismatch:
                st_text, st_color = tr("⚠ Ориентация"), amber
                bg_opt: QColor | None = tint_amber
            elif item.overlay_valid:
                st_text, st_color = tr("✓ Конфиг"), green
                bg_opt = None
            elif item.overlay_ref:
                st_text, st_color = tr("⚠ Нет PNG"), amber
                bg_opt = None
            else:
                st_text, st_color = tr("⚠ Без overlay"), amber
                bg_opt = None
            detail = item.overlay_cfg_path.name if item.overlay_cfg_path else (item.overlay_ref or "—")
            return st_text, st_color, detail, bg_opt

        sugg = item.suggestion
        if sugg and sugg.score >= threshold:
            return tr("Авто ({score:.0%})", score=sugg.score), amber, f"→ {sugg.name}", tint_amber
        if sugg:
            return tr("Низкое ({score:.0%})", score=sugg.score), red, f"? {sugg.name}", tint_red
        return tr("✗ Нет конфига"), red, tr("Нет локального оверлея"), tint_red

    def _update_summary_label(self) -> None:
        threshold = self.config.fuzzy_threshold
        total = len(self._items)
        with_cfg = sum(1 for it in self._items if it.has_config)
        without_cfg = total - with_cfg
        with_auto = sum(
            1
            for it in self._items
            if not it.has_config and it.suggestion and it.suggestion.score >= threshold
        )
        self.summary_label.setText(
            tr(
                "Всего: {total} | С конфигом: {with_cfg} | Без конфига: {without_cfg} (автоподбор: {with_auto}) | Показано: {shown}",
                total=total,
                with_cfg=with_cfg,
                without_cfg=without_cfg,
                with_auto=with_auto,
                shown=len(self._visible_items),
            )
        )

    def _update_row_for_item(self, item: OverlayGameItem) -> None:
        key = (item.playlist_name, item.game_index)
        row = self._row_by_key.get(key)
        if row is None or not (0 <= row < self.table.rowCount()):
            return
        st_text, st_color, detail, row_bg = self._format_row_cells(item)
        st_item = self.table.item(row, 3)
        if st_item is not None:
            st_item.setText(st_text)
            st_item.setForeground(st_color)
        det_item = self.table.item(row, 4)
        if det_item is not None:
            det_item.setText(detail)
        bg_brush: QColor | QBrush = row_bg if row_bg is not None else QBrush()
        for col in range(5):
            cell = self.table.item(row, col)
            if cell is not None:
                cell.setBackground(bg_brush)

    def _rebuild_table(self) -> None:
        mode = self.filter_combo.currentData() or "all"
        query = self.search_edit.text().strip().casefold()
        threshold = self.config.fuzzy_threshold

        prev_item = self._selected_item()
        prev_key = (prev_item.playlist_name, prev_item.game_index) if prev_item else None

        visible: list[OverlayGameItem] = []
        for item in self._items:
            has_auto = bool(item.suggestion and item.suggestion.score >= threshold)
            if query and query not in item.label.casefold() and query not in item.rom_stem.casefold():
                continue
            if mode == "missing" and item.has_config:
                continue
            if mode == "missing_match" and (item.has_config or not has_auto):
                continue
            if mode == "missing_nomatch" and (item.has_config or has_auto):
                continue
            if mode == "has_cfg" and not item.has_config:
                continue
            if mode == "broken_cfg" and (not item.has_config or item.overlay_valid):
                continue
            if mode == "orientation_mismatch" and not (
                item.has_config and item.orientation_mismatch
            ):
                continue
            visible.append(item)

        self._visible_items = visible
        self._row_by_key.clear()
        self._update_summary_label()

        row_to_select = 0 if visible else -1
        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(visible))
            for row, item in enumerate(visible):
                key = (item.playlist_name, item.game_index)
                self._row_by_key[key] = row
                self.table.setItem(row, 0, QTableWidgetItem(item.playlist_name))
                self.table.setItem(row, 1, QTableWidgetItem(item.label))
                self.table.setItem(row, 2, QTableWidgetItem(item.rom_stem))

                st_text, st_color, detail, row_bg = self._format_row_cells(item)
                st_item = QTableWidgetItem(st_text)
                st_item.setForeground(st_color)
                self.table.setItem(row, 3, st_item)
                self.table.setItem(row, 4, QTableWidgetItem(detail))

                if row_bg is not None:
                    for col in range(5):
                        self.table.item(row, col).setBackground(row_bg)

                if prev_key == key:
                    row_to_select = row
        finally:
            self.table.setUpdatesEnabled(True)
            self.table.blockSignals(False)

        if row_to_select >= 0:
            self.table.blockSignals(True)
            self.table.selectRow(row_to_select)
            self.table.blockSignals(False)
            self._on_row_selected()
        else:
            self._clear_details()

    def _on_table_sorted(self, perm: list[int]) -> None:
        reorder_list_inplace(self._visible_items, perm)
        self._row_by_key.clear()
        for row, item in enumerate(self._visible_items):
            self._row_by_key[(item.playlist_name, item.game_index)] = row

    def _selected_item(self) -> OverlayGameItem | None:
        row = self.table.currentRow()
        if 0 <= row < len(self._visible_items):
            return self._visible_items[row]
        return None

    def _clear_details(self) -> None:
        self._preview_gen += 1
        self._pending_preview = None
        self.info_game_lbl.setText("—")
        self.info_cfg_name_lbl.setText("—")
        self.info_cfg_path_lbl.setText("—")
        self.info_overlay_lbl.setText("—")
        self.info_suggest_lbl.setText("—")
        self.preview_caption_lbl.setText(tr("Нет данных"))
        self.preview_img_lbl.setPixmap(QPixmap())
        self.preview_img_lbl.setText(tr("Нет оверлея"))
        self._update_action_buttons(None)

    def _update_action_buttons(
        self,
        item: OverlayGameItem | None,
        *,
        busy_override: bool | None = None,
    ) -> None:
        if busy_override is not None:
            busy = busy_override
        else:
            busy = self._has_active_mutation_worker()
        can_act = item is not None and self._manager is not None and not busy
        self.btn_pick_create.setEnabled(can_act)
        self.btn_dup_one.setEnabled(
            bool(can_act and item and not item.has_config and item.suggestion is not None)
        )
        self.btn_dup_one.setText(
            tr("Переименовать конфиг")
            if self._can_rename_suggestion(item)
            else tr("Продублировать конфиг")
        )
        self.btn_delete_cfg.setEnabled(bool(can_act and item and item.has_config))
        has_vert_mismatch = any(
            it.has_config and it.orientation_mismatch and it.orientation == "vertical"
            for it in self._items
        )
        self.btn_fix_vertical.setEnabled(bool(not busy and has_vert_mismatch))

    def _on_row_selected(self) -> None:
        item = self._selected_item()
        if not item:
            self._clear_details()
            return

        orient_badge = (
            " ↕"
            if item.orientation == "vertical"
            else (" ↔" if item.orientation == "horizontal" else "")
        )
        self.info_game_lbl.setText(f"{item.label}{orient_badge}")
        self.info_cfg_name_lbl.setText(f"{item.rom_stem}.cfg")
        self.info_cfg_path_lbl.setText(str(item.config_path))

        if item.has_config:
            self.info_overlay_lbl.setText(item.overlay_ref or tr("Не указан в .cfg"))
            self.info_suggest_lbl.setText(tr("Конфиг уже существует"))
        else:
            self.info_overlay_lbl.setText(tr("Конфиг отсутствует"))
            if item.suggestion:
                kind = (
                    tr("конфиг")
                    if item.suggestion.source_kind == "config"
                    else tr("GameBezel")
                )
                self.info_suggest_lbl.setText(
                    f"<b>{escape_html(item.suggestion.name)}</b> ({kind}, {item.suggestion.reason}, {item.suggestion.score:.0%})"
                )
            else:
                self.info_suggest_lbl.setText(tr("Локальное совпадение не найдено"))

        self._update_action_buttons(item)
        self._request_preview(item)

    def _request_preview(self, item: OverlayGameItem) -> None:
        self._preview_gen += 1
        gen = self._preview_gen
        if self._manager is None:
            return

        shot_path: Path | None = None
        if self.chk_show_screenshot.isChecked() and self.config.is_valid_retroarch_dir():
            shot_key = (item.playlist_name, item.label)
            if shot_key in self._shot_path_cache:
                shot_path = self._shot_path_cache[shot_key]
            else:
                shot_path = find_game_screenshot(
                    Path(self.config.retroarch_dir), item.playlist_name, item.label
                )
                self._shot_path_cache[shot_key] = shot_path

        shader_preset: Path | None = None
        if (
            shot_path is not None
            and self.chk_show_shader.isChecked()
            and self.config.is_valid_retroarch_dir()
        ):
            core_dir = (self.core_combo.currentText() or "").strip()
            shader_preset = _resolve_active_glsl_preset(
                Path(self.config.retroarch_dir), core_dir
            )

        if item.has_config:
            if not item.overlay_valid or item.overlay_png_path is None:
                self.preview_caption_lbl.setText(tr("PNG оверлея не найден"))
                self.preview_img_lbl.setPixmap(QPixmap())
                self.preview_img_lbl.setText(tr("Нет PNG файла"))
                return
            cache_key = f"path:{item.overlay_png_path}"
            if shot_path is not None:
                cache_key += f"|shot:{shot_path}"
                if shader_preset is not None:
                    cache_key += f"|shader:{shader_preset}"
            self.preview_caption_lbl.setText(
                tr("Активный оверлей: {name}", name=item.overlay_png_path.name)
            )
            png_arg: Path | None = item.overlay_png_path
            cand_arg: OverlayCandidate | None = None
        else:
            sugg = item.suggestion
            if sugg is None:
                self.preview_caption_lbl.setText(tr("Локальное совпадение не найдено"))
                self.preview_img_lbl.setPixmap(QPixmap())
                self.preview_img_lbl.setText(tr("Нет локального оверлея"))
                return
            cache_key = f"sugg:{sugg.source_kind}:{sugg.name}"
            if shot_path is not None:
                cache_key += f"|shot:{shot_path}"
                if shader_preset is not None:
                    cache_key += f"|shader:{shader_preset}"
            self.preview_caption_lbl.setText(
                tr("Предпросмотр предлагаемого оверлея: {name}", name=sugg.name)
            )
            png_arg = sugg.png_path
            cand_arg = sugg

        cached = self._preview_cache.get(cache_key)
        if cached is not None:
            self._preview_cache.move_to_end(cache_key)
            self._apply_preview_image(cached[0])
            return

        pre_rendered_shot: QImage | None = None
        if shot_path is not None and shader_preset is not None and shot_path.is_file():
            shot_img = QImage(str(shot_path))
            if not shot_img.isNull():
                rendered, _err = get_glsl_renderer().render_preset(
                    shader_preset,
                    shot_img,
                    retroarch_dir=Path(self.config.retroarch_dir),
                    out_width=640,
                    out_height=480,
                )
                if rendered is not None and not rendered.isNull():
                    pre_rendered_shot = rendered

        self.preview_img_lbl.setPixmap(QPixmap())
        self.preview_img_lbl.setText(tr("Загрузка оверлея..."))
        job = (gen, cache_key, self._manager, png_arg, cand_arg, shot_path, pre_rendered_shot)
        if self._preview_worker and self._preview_worker.isRunning():
            self._pending_preview = job
            return
        self._launch_preview_worker(job)

    def _launch_preview_worker(
        self,
        job: tuple[
            int,
            str,
            OverlayManager,
            Path | None,
            OverlayCandidate | None,
            Path | None,
            QImage | None,
        ],
    ) -> None:
        gen, key, mgr, png_path, cand, shot_path, pre_rendered_shot = job
        worker = _OverlayPreviewWorker(
            gen,
            key,
            mgr,
            png_path,
            cand,
            screenshot_path=shot_path,
            pre_rendered_shot=pre_rendered_shot,
            parent=self,
        )
        worker.loaded.connect(self._on_preview_loaded)
        worker.finished.connect(self._on_preview_worker_finished)
        worker.finished.connect(worker.deleteLater)
        self._preview_worker = worker
        worker.start()

    def _on_preview_worker_finished(self) -> None:
        if self.sender() is self._preview_worker:
            self._preview_worker = None
        if self._stopping:
            return
        if self._pending_preview is not None:
            job = self._pending_preview
            self._pending_preview = None
            if job[0] == self._preview_gen:
                self._launch_preview_worker(job)

    def _on_preview_loaded(
        self, gen: int, cache_key: str, img: object, resolved_path: object
    ) -> None:
        if isinstance(img, QImage) and not img.isNull() and isinstance(resolved_path, Path):
            self._preview_cache[cache_key] = (img, resolved_path)
            self._preview_cache.move_to_end(cache_key)
            while len(self._preview_cache) > MAX_OVERLAY_PREVIEW_CACHE:
                self._preview_cache.popitem(last=False)

        if gen != self._preview_gen:
            return
        self._apply_preview_image(img if isinstance(img, QImage) else None)

    def _rescale_current_preview(self) -> None:
        if self._last_preview_img is not None and not self._last_preview_img.isNull():
            self._apply_preview_image(self._last_preview_img)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._rescale_current_preview()

    def _apply_preview_image(self, img: QImage | None) -> None:
        self._last_preview_img = img if (img is not None and not img.isNull()) else None
        if img is not None and not img.isNull():
            pix = QPixmap.fromImage(img)
            if not pix.isNull():
                w = max(120, self.preview_img_lbl.width() - 6)
                h = max(90, self.preview_img_lbl.height() - 6)
                scaled = pix.scaled(
                    w,
                    h,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self.preview_img_lbl.setPixmap(scaled)
                self.preview_img_lbl.setText("")
                return
        self.preview_img_lbl.setPixmap(QPixmap())
        self.preview_img_lbl.setText(tr("Не удалось загрузить оверлей"))

    # ------------------------------------------------------------------
    # Actions (Rename/Duplicate, Bulk, Bezel Project, System-Wide, Delete)
    # ------------------------------------------------------------------

    def _refresh_items_in_place(
        self,
        records: list[tuple[str, int, str | None]],
    ) -> None:
        if self._manager is None or not records:
            return

        default_core = self._manager.core_dir
        by_key: dict[tuple[str, str], list[OverlayGameItem]] = {}
        by_stem: dict[str, list[OverlayGameItem]] = {}
        for it in self._items:
            by_key.setdefault(
                ((it.core_dir or default_core).casefold(), it.rom_stem.casefold()), []
            ).append(it)
            by_stem.setdefault(it.rom_stem.casefold(), []).append(it)

        affected_items: list[OverlayGameItem] = []
        seen_keys: set[tuple[str, int]] = set()
        for pl_name, g_idx, removed_stem in records:
            item = self._items_by_key.get((pl_name, g_idx))
            if item is None:
                continue
            self._manager.refresh_single_item(item, removed_cfg_stem=removed_stem)
            item_cfg_key = (
                (item.core_dir or default_core).casefold(),
                item.rom_stem.casefold(),
            )
            for sib in by_key.get(item_cfg_key, []):
                if sib is not item:
                    self._manager.refresh_single_item(sib)
                sk = (sib.playlist_name, sib.game_index)
                if sk not in seen_keys:
                    seen_keys.add(sk)
                    affected_items.append(sib)
            if removed_stem:
                self._preview_cache.pop(f"sugg:config:{removed_stem}", None)
                for it in by_stem.get(removed_stem.casefold(), []):
                    it_key = (it.playlist_name, it.game_index)
                    if it_key not in seen_keys:
                        self._manager.refresh_single_item(it)
                        seen_keys.add(it_key)
                        affected_items.append(it)

        for it in affected_items:
            if it.overlay_png_path:
                prefix = f"path:{it.overlay_png_path}"
                for ck in [k for k in self._preview_cache if k == prefix or k.startswith(prefix + "|")]:
                    self._preview_cache.pop(ck, None)

        self._sync_missing_counts_from_items()
        self._update_playlist_combo_labels()

        mode = self.filter_combo.currentData() or "all"
        if mode == "all":
            for it in affected_items:
                self._update_row_for_item(it)
            self._update_summary_label()
            sel = self._selected_item()
            if sel and (sel.playlist_name, sel.game_index) in seen_keys:
                self._on_row_selected()
        else:
            self._rebuild_table()

    def _apply_selected_suggestion(self) -> None:
        item = self._selected_item()
        if not item or not item.suggestion or self._manager is None:
            return
        if self._apply_worker and self._apply_worker.isRunning():
            return
        status_text = (
            tr("Переименование конфига для {rom_stem}...", rom_stem=item.rom_stem)
            if self._can_rename_suggestion(item)
            else tr("Создание конфига для {rom_stem}...", rom_stem=item.rom_stem)
        )
        self._start_apply_worker(
            mode="local",
            local_jobs=[(item, item.suggestion)],
            total=1,
            status_text=status_text,
        )

    def _bulk_apply_local_matches(self) -> None:
        if self._manager is None or (self._apply_worker and self._apply_worker.isRunning()):
            return
        threshold = self.config.fuzzy_threshold
        jobs: list[tuple[OverlayGameItem, OverlayCandidate]] = [
            (item, item.suggestion)
            for item in self._items
            if not item.has_config and item.suggestion and item.suggestion.score >= threshold
        ]

        if not jobs:
            QMessageBox.information(
                self,
                tr("Нет совпадений"),
                tr(
                    "Не найдено игр без конфига с локальным совпадением ≥ {pct}.",
                    pct=f"{threshold:.0%}",
                ),
            )
            return

        confirm_text = (
            tr("Переименовать/продублировать конфиги оверлеев для {count} игр?", count=len(jobs))
            if self.chk_rename.isChecked()
            else tr("Продублировать конфиги оверлеев для {count} игр?", count=len(jobs))
        )
        if not confirm_destructive(
            self,
            tr("Подтверждение"),
            confirm_text,
        ):
            return

        self._start_apply_worker(
            mode="local",
            local_jobs=jobs,
            total=len(jobs),
            status_text=tr("Применение конфигов..."),
        )

    def _bulk_download_bezel_project(self) -> None:
        if self._manager is None or (self._apply_worker and self._apply_worker.isRunning()):
            return
        if not self._items:
            QMessageBox.information(
                self,
                tr("Нет игр"),
                tr("В выбранном плейлисте нет игр."),
            )
            return
        missing_items = [item for item in self._items if not item.has_config]

        repo = self._current_bezel_repo()
        key = self.playlist_combo.currentData()
        if key == ALL_PS1_KEY:
            prof = get_platform_profile("Sony - PlayStation")
        elif key and str(key) in self._playlists_by_name:
            prof = get_platform_profile(str(key))
        else:
            prof = get_platform_profile("Sony - PlayStation")
        available_repos: list[tuple[str, str]] = []
        if prof.theme_repo:
            available_repos.append((f"Theme ({prof.theme_repo})", prof.theme_repo))
        if prof.sa_repo and prof.sa_repo != prof.theme_repo:
            available_repos.append((f"System Art ({prof.sa_repo})", prof.sa_repo))

        dlg = BulkBezelDownloadDialog(
            repo_name=repo,
            missing_count=len(missing_items),
            total_count=len(self._items),
            retroarch_dir=Path(self.config.retroarch_dir),
            bezels_subdir=self._current_bezels_subdir,
            bezel_client=self.bezel_client,
            available_repos=available_repos,
            parent=self,
        )
        if dlg.exec() != BulkBezelDownloadDialog.DialogCode.Accepted:
            return
        overwrite = dlg.should_overwrite()
        target_items = list(self._items) if overwrite else missing_items
        if not target_items:
            return
        chosen_repo = dlg.repo_name
        target_style = (
            "sa"
            if prof.sa_repo and chosen_repo == prof.sa_repo and prof.sa_repo != prof.theme_repo
            else "theme"
        )
        style_idx = self.style_combo.findData(target_style)
        if style_idx >= 0 and self.style_combo.currentIndex() != style_idx:
            self.style_combo.blockSignals(True)
            self.style_combo.setCurrentIndex(style_idx)
            self.style_combo.blockSignals(False)
        fb = dlg.get_fallback_selection()

        self._start_apply_worker(
            mode="bezel_project",
            bezel_items=target_items,
            bezel_repo=chosen_repo,
            total=len(target_items),
            status_text=tr("Скачивание оверлеев из {repo}...", repo=chosen_repo),
            fallback_source=fb["source"] if fb["enabled"] else "",
            fallback_bezel_stem=fb["bezel_stem"],
            fallback_bezel_repo=fb["bezel_repo"],
            fallback_local_path=fb["local_path"],
            fallback_image_bytes=fb["cached_bytes"],
            auto_vertical_fallback=bool(fb.get("auto_vertical")) if fb["enabled"] else False,
            vertical_fallback_source=str(fb.get("vertical_source") or "") if fb["enabled"] else "",
            vertical_fallback_bezel_stem=str(fb.get("vertical_bezel_stem") or "") if fb["enabled"] else "",
            vertical_fallback_bezel_repo=str(fb.get("vertical_bezel_repo") or "") if fb["enabled"] else "",
            vertical_fallback_local_path=fb.get("vertical_local_path") if fb["enabled"] else None,
            vertical_fallback_image_bytes=fb.get("vertical_cached_bytes") if fb["enabled"] else None,
            overwrite_existing=overwrite,
        )

    def _bulk_download_bezel_project_all(self) -> None:
        if self._apply_worker and self._apply_worker.isRunning():
            return
        if not self._playlists:
            QMessageBox.information(self, tr("Нет плейлистов"), tr("Сначала загрузите плейлисты."))
            return

        bezel_style = str(self.style_combo.currentData() or "theme")
        target_pls = []
        missing_est = 0
        for pl in self._playlists:
            prof = get_platform_profile(pl.name)
            repo = (
                (prof.sa_repo or prof.theme_repo)
                if bezel_style == "sa"
                else (prof.theme_repo or prof.sa_repo)
            )
            if not repo:
                continue
            target_pls.append(pl)
            if pl.name in self._missing_by_playlist:
                missing_est += self._missing_by_playlist[pl.name][0]
            else:
                missing_est += len(pl.games)

        if not target_pls:
            QMessageBox.information(
                self,
                tr("Нет репозиториев"),
                tr("Для загруженных плейлистов не заданы репозитории Bezel Project."),
            )
            return

        dlg = BulkAllPlaylistsBezelDialog(
            playlists_count=len(target_pls),
            missing_games_count=missing_est,
            style_label=self.style_combo.currentText(),
            parent=self,
        )
        if dlg.exec() != BulkAllPlaylistsBezelDialog.DialogCode.Accepted:
            return

        overwrite_all = dlg.chk_overwrite.isChecked()
        total_games_est = sum(len(pl.games) for pl in target_pls)
        self._start_apply_worker(
            mode="bezel_project_all",
            total=max(1, total_games_est if overwrite_all else missing_est),
            status_text=tr("Скачивание оверлеев для всех плейлистов ({count})...", count=len(target_pls)),
            all_playlists=target_pls,
            bezel_style=bezel_style,
            auto_system_fallback=dlg.chk_auto_system_fallback.isChecked(),
            overwrite_existing=overwrite_all,
        )

    def _start_apply_worker(
        self,
        *,
        mode: str,
        total: int,
        status_text: str,
        local_jobs: list[tuple[OverlayGameItem, OverlayCandidate]] | None = None,
        bezel_items: list[OverlayGameItem] | None = None,
        bezel_repo: str = "",
        fallback_source: str = "",
        fallback_bezel_stem: str = "",
        fallback_bezel_repo: str = "",
        fallback_local_path: Path | None = None,
        fallback_image_bytes: bytes | None = None,
        all_playlists: list[PlaylistInfo] | None = None,
        bezel_style: str = "theme",
        auto_system_fallback: bool = False,
        auto_vertical_fallback: bool = False,
        vertical_fallback_source: str = "",
        vertical_fallback_bezel_stem: str = "",
        vertical_fallback_bezel_repo: str = "",
        vertical_fallback_local_path: Path | None = None,
        vertical_fallback_image_bytes: bytes | None = None,
        overwrite_existing: bool = False,
    ) -> None:
        core_dir = self.core_combo.currentText().strip() or "PCSX-ReARMed"
        self.progress_bar.setRange(0, max(1, total))
        self.progress_bar.setValue(0)
        self._apply_gen += 1
        gen = self._apply_gen
        worker = _OverlayApplyWorker(
            mode=mode,
            retroarch_dir=Path(self.config.retroarch_dir),
            core_dir=core_dir,
            bezels_subdir=self._current_bezel_subdir if hasattr(self, "_current_bezel_subdir") else self._current_bezels_subdir,
            prefer_rename=self.chk_rename.isChecked(),
            used_stems=self._used_config_stems(),
            local_jobs=local_jobs,
            bezel_items=bezel_items,
            bezel_client=self.bezel_client,
            bezel_repo=bezel_repo or self._current_bezel_repo(),
            fuzzy_threshold=self.config.fuzzy_threshold,
            fallback_source=fallback_source,
            fallback_bezel_stem=fallback_bezel_stem,
            fallback_bezel_repo=fallback_bezel_repo,
            fallback_local_path=fallback_local_path,
            fallback_image_bytes=fallback_image_bytes,
            all_playlists=all_playlists,
            bezel_style=bezel_style,
            auto_system_fallback=auto_system_fallback,
            legacy_arcade_names=self.chk_legacy_arcade_cfg.isChecked(),
            used_cfg_keys=self._used_config_keys(),
            auto_vertical_fallback=auto_vertical_fallback,
            vertical_fallback_source=vertical_fallback_source,
            vertical_fallback_bezel_stem=vertical_fallback_bezel_stem,
            vertical_fallback_bezel_repo=vertical_fallback_bezel_repo,
            vertical_fallback_local_path=vertical_fallback_local_path,
            vertical_fallback_image_bytes=vertical_fallback_image_bytes,
            overwrite_existing=overwrite_existing,
            generation=gen,
            parent=self,
        )
        worker.progress.connect(self._on_apply_progress)
        worker.finished_apply.connect(self._on_apply_finished)
        worker.finished.connect(worker.deleteLater)
        self._apply_worker = worker
        self._last_apply_mode = mode
        worker.start()
        self._set_busy(True, status_text)

    def _cancel_apply_worker(self) -> None:
        cancelled = False
        for worker in (self._apply_worker, self._sync_cores_worker):
            if worker is not None and worker.isRunning():
                worker.cancel()
                cancelled = True
        if cancelled:
            self.status_label.setText(tr("Отмена..."))
            self.btn_cancel.setEnabled(False)

    def _on_apply_progress(self, current: int, total: int, text: str) -> None:
        self.progress_bar.setRange(0, max(1, total))
        self.progress_bar.setValue(current)
        self.status_label.setText(f"{current}/{total}: {text}")

    def _on_apply_finished(
        self,
        applied: int,
        skipped: int,
        errors: object,
        cancelled: bool,
        updated_records: object,
    ) -> None:
        sender = self.sender()
        fb_count = (
            sender.fallback_applied
            if isinstance(sender, _OverlayApplyWorker)
            else (self._apply_worker.fallback_applied if self._apply_worker else 0)
        )
        was_all = self._last_apply_mode == "bezel_project_all"
        if sender is self._apply_worker or sender is None:
            self._apply_worker = None
        if self._stopping or (
            isinstance(sender, _OverlayApplyWorker) and sender.generation != self._apply_gen
        ):
            return
        err_list = errors if isinstance(errors, list) else []
        self._set_busy(False, tr("Отменено") if cancelled else tr("Готово"))

        if was_all:
            self.refresh_overlays()
        elif isinstance(updated_records, list) and updated_records:
            self._refresh_items_in_place(updated_records)
        else:
            self._update_action_buttons(self._selected_item())

        self._refresh_overview_stats()

        fb_note = tr(" (из них универсальных: {count})", count=fb_count) if fb_count > 0 else ""
        msg = tr(
            "Обновлено конфигов: {applied}{fb_note}, пропущено: {skipped}",
            applied=applied,
            fb_note=fb_note,
            skipped=skipped,
        )
        if cancelled:
            msg = tr("Операция отменена. ") + msg
        if err_list:
            msg += tr(", ошибок: {count}", count=len(err_list))
            self._append_log("ERROR", msg)
            for err in err_list:
                self._append_log("ERROR", str(err))
            QMessageBox.warning(
                self,
                tr("Результат операции с оверлеями"),
                msg
                + "\n\n"
                + tr("Первые ошибки:")
                + "\n"
                + "\n".join(str(e) for e in err_list[:5]),
            )
        else:
            self.status_label.setText(msg)
            self._append_log("INFO", msg)

    def _open_overlay_dialog(self) -> None:
        item = self._selected_item()
        if not item or self._manager is None:
            return
        _, _, _, _, ss_sys = self._active_selection_context()
        dlg = OverlayDialog(
            item=item,
            manager=self._manager,
            bezel_client=self.bezel_client,
            ss_client=self.ss_client,
            fuzzy_threshold=self.config.fuzzy_threshold,
            bezel_repo=self._current_bezel_repo(),
            ss_system_id=ss_sys,
            prefer_rename=self.chk_rename.isChecked(),
            protected_cfg_stems=self._used_config_stems(),
            protected_cfg_keys=self._used_config_keys(),
            parent=self,
        )
        if dlg.exec() == OverlayDialog.DialogCode.Accepted or dlg.applied:
            self._refresh_items_in_place(
                [(item.playlist_name, item.game_index, dlg.renamed_from_stem)]
            )

    def _open_platform_overlay_dialog(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        pls, _, core_dir_default, bezels_subdir, ss_sys = self._active_selection_context()
        pl = pls[0] if pls else None
        if pl is None:
            QMessageBox.information(
                self, tr("Нет плейлиста"), tr("Выберите плейлист платформы.")
            )
            return

        core_dir = self.core_combo.currentText().strip() or core_dir_default
        content_dir = detect_content_dir_name(pl)
        if content_dir:
            override_stem = content_dir
            kind_note = tr("папка ROM '{name}'", name=content_dir)
        else:
            override_stem = core_dir
            kind_note = tr("ядро '{name}'", name=core_dir)

        ra_dir = Path(self.config.retroarch_dir)
        cfg_path = ra_dir / "config" / core_dir / f"{override_stem}.cfg"
        synthetic_item = OverlayGameItem(
            playlist_name=pl.name,
            game_index=-1,
            label=tr("{playlist} — общий оверлей ({kind})", playlist=pl.name, kind=kind_note),
            rom_path=pl.games[0].path if pl.games else "",
            rom_stem=override_stem,
            config_path=cfg_path,
            has_config=cfg_path.is_file(),
        )
        prof = get_platform_profile(pl.name)
        repo = prof.sa_repo or prof.theme_repo or self._current_bezel_repo()

        mgr = self._manager
        if mgr is None or mgr.core_dir != core_dir or mgr.bezels_subdir != bezels_subdir:
            mgr = OverlayManager(ra_dir, core_dir=core_dir, bezels_subdir=bezels_subdir)
            mgr.scan_local_index()

        dlg = OverlayDialog(
            item=synthetic_item,
            manager=mgr,
            bezel_client=self.bezel_client,
            ss_client=self.ss_client,
            fuzzy_threshold=self.config.fuzzy_threshold,
            bezel_repo=repo,
            ss_system_id=ss_sys,
            prefer_rename=False,
            enable_overlay_flag=True,
            is_platform_mode=True,
            parent=self,
        )
        if dlg.exec() == OverlayDialog.DialogCode.Accepted or dlg.applied:
            msg = tr("Установлен общий оверлей: {name}", name=cfg_path.name)
            self.status_label.setText(msg)
            self._append_log("INFO", msg)

    def _delete_selected_config(self) -> None:
        item = self._selected_item()
        if not item or not item.has_config:
            return
        if not confirm_destructive(
            self,
            tr("Удалить конфиг"),
            tr(
                "Удалить файл конфига?\n{path}\n(Сам PNG оверлея в GameBezels затронут не будет.)",
                path=item.config_path,
            ),
        ):
            return
        try:
            config_root = (self.config.retroarch_dir / "config").resolve()
            cfg_resolved = item.config_path.resolve()
            if not cfg_resolved.is_relative_to(config_root):
                raise ValueError(f"Config path escapes config root: {item.config_path}")
            cfg_resolved.unlink(missing_ok=True)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(
                self, tr("Ошибка"), tr("Не удалось удалить файл:\n{error}", error=exc)
            )
            return
        self._refresh_items_in_place([(item.playlist_name, item.game_index, item.rom_stem)])

    def _fix_vertical_overlays(self) -> None:
        if not self.config.is_valid_retroarch_dir() or self._manager is None:
            return
        if self._fix_vert_worker and self._fix_vert_worker.isRunning():
            return
        targets = [
            it
            for it in self._items
            if it.has_config and it.orientation_mismatch and it.orientation == "vertical"
        ]
        if not targets:
            return

        ra_dir = Path(self.config.retroarch_dir)
        subdir = self._current_bezels_subdir
        vert_cfg: Path | None = None
        for _stem, cfg_p in list_local_system_overlays(ra_dir, subdir):
            if "vertical" in cfg_p.stem.casefold():
                vert_cfg = cfg_p
                break
        if vert_cfg is None:
            vert_cfg = find_vertical_local_cfg(
                resolve_overlays_dir(ra_dir) / "GameBezels" / subdir / f"{subdir}-Horizontal.cfg",
                ra_dir,
                subdir,
            )

        repo = self._current_bezel_repo()
        name_note = (
            vert_cfg.name
            if vert_cfg is not None
            else tr("{subdir}-Vertical (будет скачан из {repo})", subdir=subdir, repo=repo)
        )
        if not confirm_destructive(
            self,
            tr("Исправить верт. оверлеи"),
            tr(
                "Назначить вертикальный оверлей ({name}) для {count} вертикальных игр?",
                name=name_note,
                count=len(targets),
            ),
        ):
            return

        self._fix_vert_gen += 1
        gen = self._fix_vert_gen
        worker = _FixVerticalWorker(
            generation=gen,
            retroarch_dir=ra_dir,
            bezels_subdir=subdir,
            bezel_repo=repo,
            targets=targets,
            vert_cfg=vert_cfg,
            bezel_client=self.bezel_client,
            parent=self,
        )
        worker.finished_fix.connect(self._on_fix_vertical_finished)
        worker.finished.connect(worker.deleteLater)
        self._fix_vert_worker = worker
        worker.start()
        self._set_busy(True, tr("Назначение вертикального оверлея..."))

    def _on_fix_vertical_finished(self, gen: int, ok: bool, payload: object) -> None:
        if self.sender() is self._fix_vert_worker:
            self._fix_vert_worker = None
        if self._stopping or gen != self._fix_vert_gen:
            return
        self._set_busy(False, tr("Готово") if ok else tr("Ошибка"))
        if not ok:
            QMessageBox.warning(self, tr("Нет оверлея"), str(payload))
            return
        updated = payload if isinstance(payload, list) else []
        if updated:
            self._refresh_items_in_place(updated)
            self._refresh_overview_stats()

    def _apply_default_arcade_horizontal(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        if (
            (self._apply_worker and self._apply_worker.isRunning())
            or (self._arcade_horiz_worker and self._arcade_horiz_worker.isRunning())
        ):
            return
        ra_dir = Path(self.config.retroarch_dir)
        hz_cfg = find_horizontal_local_cfg(ra_dir, "MAME")
        arcade_cores = find_arcade_core_dirs(ra_dir, self._playlists)
        src_note = (
            hz_cfg.name
            if hz_cfg is not None
            else tr("MAME-Horizontal (будет скачан из bezelproject-MAME)")
        )
        cores_note = ", ".join(arcade_cores) if arcade_cores else "—"
        if not confirm_destructive(
            self,
            tr("Горизонтальный оверлей для аркад"),
            tr(
                "Назначить горизонтальный оверлей по умолчанию ({overlay}) для всех аркадных "
                "эмуляторов и плейлистов?\n\n"
                "Аркадные ядра: {cores}\n"
                "Также будут обновлены папки аркадных плейлистов (например Naomi), вертикальный "
                "глобальный конфиг (если задан) и горизонтальные игры с вертикальным оверлеем.",
                overlay=src_note,
                cores=cores_note,
            ),
        ):
            return

        self._arcade_horiz_gen += 1
        gen = self._arcade_horiz_gen
        worker = _ArcadeHorizontalWorker(
            generation=gen,
            retroarch_dir=ra_dir,
            playlists=list(self._playlists),
            bezel_client=self.bezel_client,
            horizontal_cfg=hz_cfg,
            legacy_arcade_names=self.chk_legacy_arcade_cfg.isChecked(),
            parent=self,
        )
        worker.finished_result.connect(self._on_arcade_horizontal_finished)
        worker.finished.connect(worker.deleteLater)
        self._arcade_horiz_worker = worker
        worker.start()
        self._set_busy(True, tr("Назначение горизонтального оверлея для аркад..."))

    def _on_arcade_horizontal_finished(
        self, gen: int, ok: bool, payload: object
    ) -> None:
        if self.sender() is self._arcade_horiz_worker:
            self._arcade_horiz_worker = None
        if self._stopping or gen != self._arcade_horiz_gen:
            return
        self._set_busy(False, tr("Готово") if ok else tr("Ошибка"))
        if not ok:
            QMessageBox.warning(
                self,
                tr("Горизонтальный оверлей для аркад"),
                str(payload),
            )
            return
        res = payload if isinstance(payload, dict) else {}
        cores_cnt = len(res.get("core_overrides", []))
        dirs_cnt = len(res.get("dir_overrides", []))
        games_cnt = len(res.get("game_cfgs", []))
        ra_cnt = len(res.get("retroarch_cfg", []))
        self.status_label.setText(
            tr(
                "Назначен Horizontal по умолчанию: ядер — {cores}, папок — {dirs}, игр — {games}, retroarch.cfg — {ra}.",
                cores=cores_cnt,
                dirs=dirs_cnt,
                games=games_cnt,
                ra=ra_cnt,
            )
        )
        self.refresh_overlays()
        self._refresh_overview_stats()

    def _sync_overlays_across_cores(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        pls, is_all_ps1, _, _, _ = self._active_selection_context()
        if is_all_ps1 or len(pls) != 1:
            QMessageBox.information(
                self,
                tr("Синхронизация оверлеев между ядрами"),
                tr("Выберите конкретный плейлист для синхронизации оверлеев между ядрами."),
            )
            return
        pl = pls[0]
        ra_dir = Path(self.config.retroarch_dir)
        targets = collect_sync_target_core_dirs(ra_dir, pl)
        if len(targets) < 2:
            QMessageBox.information(
                self,
                tr("Синхронизация оверлеев между ядрами"),
                tr("У выбранного плейлиста найдена только одна папка ядра — синхронизация не требуется."),
            )
            return
        reply = QMessageBox.question(
            self,
            tr("Синхронизация оверлеев между ядрами"),
            tr(
                "Скопировать игровые оверлеи (.cfg) плейлиста «{playlist}» во все целевые папки ядер ({cores})?\n\nПапки:\n{dirs}",
                playlist=pl.name,
                cores=len(targets),
                dirs=", ".join(targets),
            ),
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        if self._sync_cores_worker and self._sync_cores_worker.isRunning():
            return
        self._sync_cores_gen += 1
        worker = _SyncCoresWorker(
            self._sync_cores_gen,
            ra_dir,
            pl,
            targets,
            self.chk_legacy_arcade_cfg.isChecked(),
            parent=self,
        )
        worker.progress.connect(self._on_apply_progress)
        worker.finished_sync.connect(self._on_sync_cores_finished)
        worker.finished.connect(lambda w=worker: self._clear_sync_worker(w))
        worker.finished.connect(worker.deleteLater)
        self._sync_cores_worker = worker
        self.progress_bar.setRange(0, max(1, len(pl.games)))
        self.progress_bar.setValue(0)
        worker.start()
        self._set_busy(True, tr("Синхронизация оверлеев между ядрами..."))

    def _clear_sync_worker(self, worker) -> None:
        if self._sync_cores_worker is worker:
            self._sync_cores_worker = None

    def _on_sync_cores_finished(self, gen: int, ok: bool, payload: object) -> None:
        if self._stopping or gen != self._sync_cores_gen:
            return
        title = tr("Синхронизация оверлеев между ядрами")
        if not ok:
            self._set_busy(False, tr("Ошибка"))
            QMessageBox.warning(self, title, str(payload))
            return
        res = payload if isinstance(payload, dict) else {}
        msg = tr(
            "Синхронизировано конфигов оверлеев: {copied} (игр: {games}, папок ядер: {cores}).",
            copied=res.get("copied", 0),
            games=res.get("games", 0),
            cores=res.get("cores", 0),
        )
        if res.get("cancelled"):
            msg = tr("Отменено") + ": " + msg
        self.progress_bar.setValue(self.progress_bar.maximum())
        self._set_busy(False, msg)
        QMessageBox.information(self, title, msg)
        self.refresh_overlays()
        self._refresh_overview_stats()

    def _open_configs_folder(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        sel = self._selected_item()
        if sel is not None and sel.config_path.parent.is_dir():
            open_local_path(sel.config_path.parent)
            return
        core_dir = (
            (sel.core_dir if sel is not None and sel.core_dir else "")
            or self.core_combo.currentText().strip()
            or "PCSX-ReARMed"
        )
        folder = Path(self.config.retroarch_dir) / "config" / core_dir
        if folder.is_dir():
            open_local_path(folder)
        else:
            QMessageBox.warning(
                self,
                tr("Папка не найдена"),
                tr("Директория не существует:\n{path}", path=folder),
            )

    def _open_bezels_folder(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        overlays_dir = resolve_overlays_dir(Path(self.config.retroarch_dir))
        folder = overlays_dir / "GameBezels" / self._current_bezels_subdir
        target = folder if folder.is_dir() else overlays_dir
        if target.is_dir():
            open_local_path(target)
        else:
            QMessageBox.warning(
                self,
                tr("Папка не найдена"),
                tr("Директория не существует:\n{path}", path=target),
            )

    def shutdown_workers(self) -> None:
        """Stop timers and wait cleanly for active background workers."""
        self._stopping = True
        self._search_timer.stop()
        self._pending_scan = False
        self._pending_preview = None
        if self._apply_worker:
            self._apply_worker.cancel()
        if self._sync_cores_worker:
            self._sync_cores_worker.cancel()
        stop_worker_safely(self._sync_cores_worker, 2000)
        self._sync_cores_worker = None
        stop_worker_safely(self._apply_worker, 2000)
        stop_worker_safely(self._scan_worker, 2000)
        stop_worker_safely(self._overview_worker, 2000)
        stop_worker_safely(self._preview_worker, 1500)
        stop_worker_safely(self._drop_worker, 2000)
        stop_worker_safely(self._arcade_horiz_worker, 2000)
        stop_worker_safely(self._fix_vert_worker, 2000)
        self._apply_worker = None
        self._scan_worker = None
        self._overview_worker = None
        self._preview_worker = None
        self._drop_worker = None
        self._arcade_horiz_worker = None
        self._fix_vert_worker = None

    def _on_overlay_image_dropped(self, image_path: object) -> None:
        if not isinstance(image_path, Path) or self._manager is None:
            return
        item = self._selected_item()
        if item is None:
            return
        if self._drop_worker and self._drop_worker.isRunning():
            return
        core_dir = (
            item.core_dir
            or self.core_combo.currentText().strip()
            or self._manager.core_dir
        )
        self.status_label.setText(
            tr("Создание оверлея из {name}...", name=image_path.name)
        )
        worker = _DropOverlayWorker(
            image_path=image_path,
            retroarch_dir=Path(self.config.retroarch_dir),
            core_dir=core_dir,
            bezels_subdir=self._current_bezels_subdir,
            item=item,
            parent=self,
        )
        drop_gen = self._drop_gen
        worker.finished_drop.connect(
            lambda ok, msg, pl_n, g_i, g=drop_gen: self._on_drop_overlay_finished(
                ok, msg, pl_n, g_i, g
            )
        )
        worker.finished.connect(worker.deleteLater)
        self._drop_worker = worker
        worker.start()

    def _on_drop_overlay_finished(
        self, ok: bool, message: str, pl_name: str, g_idx: int, gen: int | None = None
    ) -> None:
        if self.sender() is self._drop_worker:
            self._drop_worker = None
        if self._stopping or (gen is not None and gen != self._drop_gen):
            return
        if ok:
            self._refresh_items_in_place([(pl_name, g_idx, None)])
            self._refresh_overview_stats()
            self.status_label.setText(message)
            self._append_log("INFO", message)
        else:
            err_msg = tr("Ошибка: {error}", error=message)
            self.status_label.setText(err_msg)
            self._append_log("ERROR", err_msg)
