"""Panel for managing RetroArch global and per-core shader presets."""

from __future__ import annotations

import logging
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..config import AppConfig, PROJECT_ROOT
from ..i18n import tr
from ..libretro_client import write_bytes_atomic
from ..operation_history import OperationHistory
from ..shader_manager import (
    CoreShaderRow,
    GlobalShaderState,
    SHADER_CATEGORIES,
    ShaderHardwareEstimate,
    ShaderPresetInspection,
    ShaderStaticMetrics,
    analyze_shader_static_metrics,
    apply_core_shader_preset,
    apply_global_shader_preset,
    classify_shader_preset,
    estimate_shader_hardware_load,
    inspect_core_shaders,
    inspect_global_shader,
    inspect_shader_preset,
    is_lightweight_platform,
    list_available_shader_presets,
    preferred_preset_ext_for_driver,
    recommend_shader_for_core,
    remove_core_shader_preset,
    save_shader_preset_parameters,
    set_core_shader_override,
    set_global_shader_enabled,
)
from .icons import fa_icon
from .qt_utils import (
    configure_resizable_table,
    confirm_destructive,
    escape_html,
    reorder_list_inplace,
    stop_worker_safely,
)
from .searchable_combo import SearchableComboBox
from .shader_preview import ShaderPreviewWidget

logger = logging.getLogger(__name__)


def _history() -> OperationHistory:
    return OperationHistory(PROJECT_ROOT / "cache" / "operation_history.json")


def _category_label(category: str) -> str:
    labels = {
        "all": tr("Все категории"),
        "crt": tr("CRT (ЭЛТ-телевизор)"),
        "handheld": tr("Портативные (LCD-сетка)"),
        "sharp": tr("Чёткие пиксели (Sharp)"),
        "smoothing": tr("Сглаживание (Upscale)"),
        "scanlines": tr("Сканлайны"),
        "other": tr("Другие"),
    }
    return labels.get(category, tr("Другие"))


def _category_short_label(category: str) -> str:
    labels = {
        "crt": "CRT",
        "handheld": "LCD",
        "sharp": tr("Чёткий"),
        "smoothing": tr("Сглаж."),
        "scanlines": tr("Сканл."),
        "other": tr("Другой"),
    }
    return labels.get(category, "—")


def _category_description(category: str) -> str:
    descs = {
        "crt": tr("Имитация ЭЛТ-экрана: сканлайны, маска люминофора, мягкое свечение."),
        "handheld": tr("Пиксельная сетка LCD-экрана для портативных консолей (GB/GBA/NDS)."),
        "sharp": tr("Чёткие пиксели без мыла при сохранении правильных пропорций."),
        "smoothing": tr("Сглаживание и апскейл пиксельной графики (xBR/HQx/ScaleFX)."),
        "scanlines": tr("Лёгкие горизонтальные линии развёртки без тяжёлой эмуляции ЭЛТ."),
        "other": tr("Специальный или пользовательский пресет шейдера."),
    }
    return descs.get(category, "")


def _perf_tier_label(perf_tier: str) -> str:
    labels = {
        "light": tr("Лёгкий"),
        "medium": tr("Средний"),
        "heavy": tr("Тяжёлый"),
    }
    return labels.get(perf_tier, perf_tier)


def _reason_label(reason_code: str) -> str:
    labels = {
        "handheld_lcd": tr("LCD-сетка для портативной консоли"),
        "console_crt": tr("CRT для 2D-консоли / аркады"),
        "3d_sharp": tr("Чёткое масштабирование для 3D-ядра"),
        "3d_disable": tr("Отключить шейдер для 3D-ядра (макс. скорость)"),
        "no_compatible_preset": tr("Нет совместимого пресета в папке shaders/"),
    }
    return labels.get(reason_code, reason_code)


def _hw_target_label(target_id: str) -> str:
    labels = {
        "switch_720p": "Switch 720p",
        "switch_1080p": "Switch 1080p",
        "ps_vita": "PS Vita 544p",
        "ps_classic": "PS Classic 720p",
        "pc": "PC",
    }
    return labels.get(target_id, target_id)


def _hw_verdict_html(est: ShaderHardwareEstimate) -> str:
    colors = {
        "ok": "#5ac878",
        "warn": "#e6b45a",
        "heavy": "#eb6464",
        "incompatible": "#eb6464",
    }
    texts = {
        "ok": tr("✓ Потянет (~60 FPS)"),
        "warn": tr("⚠ На грани (возможны просадки)"),
        "heavy": tr("✗ Тяжёлый для железа"),
        "incompatible": tr("✗ Несовместим формат"),
    }
    reason_map = {
        "many_passes": tr("много проходов"),
        "float_fb": "float_framebuffer",
        "many_fetches": tr("много выборок текстур"),
        "has_loops": tr("циклы в шейдере"),
        "heavy_3d_core": tr("3D-ядро"),
        "vita_needs_cgp": tr("Vita требует .cgp"),
        "switch_needs_glslp": tr("Switch требует .glslp"),
        "psc_needs_glslp": tr("PS Classic требует .glslp"),
    }
    col = colors.get(est.verdict, "#cccccc")
    txt = escape_html(texts.get(est.verdict, est.verdict))
    suffix = ""
    if est.reasons:
        r_str = ", ".join(escape_html(reason_map.get(r, r)) for r in est.reasons[:3])
        suffix = f" <span style='color:#9aa0a6'>({r_str})</span>"
    return (
        f"<b>{escape_html(_hw_target_label(est.target_id))}:</b> "
        f"<span style='color:{col}'>{txt}</span>{suffix}"
    )


class _ShaderPresetEditorDialog(QDialog):
    """Edit a shader preset while preserving its native RetroArch text format."""

    def __init__(self, preset_path: Path, text: str, parent=None) -> None:
        super().__init__(parent)
        self.preset_path = preset_path
        self.setWindowTitle(tr("Редактирование шейдера: {name}", name=preset_path.name))
        self.resize(760, 560)
        layout = QVBoxLayout(self)
        self.editor = QPlainTextEdit(self)
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.setPlainText(text)
        layout.addWidget(self.editor, 1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class _AutoRecommendDialog(QDialog):
    """Preview and apply automatic per-core shader recommendations."""

    def __init__(
        self,
        core_rows: list[CoreShaderRow],
        presets: list[tuple[str, Path]],
        preferred_ext: str,
        default_lightweight: bool,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._core_rows = core_rows
        self._presets = presets
        self._preferred_ext = preferred_ext
        self.plan: list[tuple[str, Path | None, str]] = []

        self.setWindowTitle(tr("Подобрать оптимальные шейдеры"))
        self.resize(680, 440)

        layout = QVBoxLayout(self)
        info = QLabel(
            tr(
                "Автоподбор выбирает совместимые пресеты ({ext}) по типу каждого ядра: "
                "CRT для 2D-консолей, LCD для портативных, чёткий или выкл. для 3D.",
                ext=preferred_ext,
            )
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        self.chk_lightweight = QCheckBox(
            tr("Только лёгкие шейдеры (рекомендуется для Switch / PS Classic / Vita)")
        )
        self.chk_lightweight.setChecked(default_lightweight)
        self.chk_lightweight.toggled.connect(self._rebuild_plan)
        layout.addWidget(self.chk_lightweight)

        self.preview_list = QListWidget()
        layout.addWidget(self.preview_list, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        apply_btn = buttons.button(QDialogButtonBox.StandardButton.Apply)
        if apply_btn is not None:
            apply_btn.clicked.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._rebuild_plan()

    def _rebuild_plan(self) -> None:
        lightweight = self.chk_lightweight.isChecked()
        self.plan = []
        self.preview_list.clear()
        for row in self._core_rows:
            preset, _cat, reason = recommend_shader_for_core(
                row.core_dir,
                self._presets,
                preferred_ext=self._preferred_ext,
                lightweight_only=lightweight,
            )
            self.plan.append((row.core_dir, preset, reason))
            if preset is not None:
                text = f"{row.core_dir} → {preset.name}  ({_reason_label(reason)})"
                item = QListWidgetItem(text)
                item.setForeground(QColor(90, 200, 120))
            elif reason == "3d_disable":
                text = f"{row.core_dir} → {tr('Отключить шейдер')}  ({_reason_label(reason)})"
                item = QListWidgetItem(text)
                item.setForeground(QColor(230, 180, 90))
            else:
                text = f"{row.core_dir} → {tr('Пропустить')}  ({_reason_label(reason)})"
                item = QListWidgetItem(text)
                item.setForeground(QColor(150, 150, 150))
            self.preview_list.addItem(item)


class _ShaderScanWorker(QThread):
    finished_scan = pyqtSignal(int, object, object, object)
    error_occurred = pyqtSignal(int, str)

    def __init__(
        self,
        generation: int,
        retroarch_dir: Path,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.retroarch_dir = retroarch_dir
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            g_state = inspect_global_shader(self.retroarch_dir)
            if self._cancelled:
                return
            core_rows = inspect_core_shaders(self.retroarch_dir)
            if self._cancelled:
                return
            presets = list_available_shader_presets(self.retroarch_dir)
            if not self._cancelled:
                self.finished_scan.emit(
                    self.generation, g_state, core_rows, presets
                )
        except Exception as exc:
            logger.exception("ShaderScanWorker failed")
            if not self._cancelled:
                self.error_occurred.emit(self.generation, str(exc))


class ShaderPanel(QWidget):
    """Tab widget for configuring global and per-core shaders."""

    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        self._has_loaded = False
        self._scan_gen = 0
        self._scan_worker: _ShaderScanWorker | None = None
        self._pending_refresh = False

        self._global_state: GlobalShaderState | None = None
        self._core_rows: list[CoreShaderRow] = []
        self._presets: list[tuple[str, Path]] = []
        self._inspected_preset: Path | None = None
        self._inspected_category: str = "other"
        self._inspected_is_candidate: bool = False
        self._preview_candidate: tuple[Path, str, bool] | None = None
        self._param_inputs: dict[str, QLineEdit] = {}

        self._build_ui()
        self.retranslate_ui()
        self._update_write_controls_enabled()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        # Row 1: Top Context & Refresh bar
        top_row = QHBoxLayout()
        self.global_info_lbl = QLabel()
        self.global_info_lbl.setWordWrap(True)
        top_row.addWidget(self.global_info_lbl, 1)

        self.chk_global_enable = QCheckBox()
        top_row.addWidget(self.chk_global_enable)

        self.btn_global_toggle = QPushButton()
        self.btn_global_toggle.setIcon(fa_icon("floppy-disk", "success"))
        self.btn_global_toggle.clicked.connect(self._on_save_global_toggle)
        top_row.addWidget(self.btn_global_toggle)

        self.btn_reset_preview = QPushButton()
        self.btn_reset_preview.setIcon(fa_icon("rotate-left", "warning"))
        self.btn_reset_preview.clicked.connect(self._on_reset_unsaved)
        top_row.addWidget(self.btn_reset_preview)

        self.btn_auto_recommend = QPushButton()
        self.btn_auto_recommend.setIcon(fa_icon("wand-magic-sparkles", "accent"))
        self.btn_auto_recommend.clicked.connect(self._on_auto_recommend)
        top_row.addWidget(self.btn_auto_recommend)

        self.btn_refresh = QPushButton()
        self.btn_refresh.setIcon(fa_icon("arrows-rotate", "primary"))
        self.btn_refresh.clicked.connect(self.refresh_shaders)
        top_row.addWidget(self.btn_refresh)
        root.addLayout(top_row)

        # Row 2: Global shader & preset filter box
        self.global_box = QGroupBox()
        gv = QVBoxLayout(self.global_box)

        filter_row = QHBoxLayout()
        self.lbl_category = QLabel()
        filter_row.addWidget(self.lbl_category)
        self.category_combo = SearchableComboBox()
        self.category_combo.setMinimumWidth(190)
        self.category_combo.setMaximumWidth(320)
        self.category_combo.currentIndexChanged.connect(self._on_preset_filter_changed)
        filter_row.addWidget(self.category_combo)

        self.chk_compatible_only = QCheckBox()
        self.chk_compatible_only.setChecked(True)
        self.chk_compatible_only.toggled.connect(self._on_preset_filter_changed)
        filter_row.addWidget(self.chk_compatible_only)
        filter_row.addStretch(1)

        self.btn_copy_core_global = QPushButton()
        self.btn_copy_core_global.setIcon(fa_icon("copy", "primary"))
        self.btn_copy_core_global.clicked.connect(self._on_copy_selected_core_globally)
        filter_row.addWidget(self.btn_copy_core_global)
        gv.addLayout(filter_row)

        g_preset_row = QHBoxLayout()
        self.lbl_preset = QLabel()
        g_preset_row.addWidget(self.lbl_preset)
        self.global_preset_combo = SearchableComboBox()
        self.global_preset_combo.setMinimumWidth(280)
        self.global_preset_combo.setMaximumWidth(560)
        self.global_preset_combo.setMaxVisibleItems(16)
        self.global_preset_combo.currentIndexChanged.connect(
            lambda _i: self._on_candidate_preset_selected(
                self.global_preset_combo, for_global=True
            )
        )
        self.global_preset_combo.activated.connect(
            lambda _i: self._on_candidate_preset_selected(
                self.global_preset_combo, for_global=True
            )
        )
        g_preset_row.addWidget(self.global_preset_combo)

        self.btn_apply_global_preset = QPushButton()
        self.btn_apply_global_preset.setIcon(fa_icon("check", "success"))
        self.btn_apply_global_preset.clicked.connect(self._on_apply_global_preset)
        g_preset_row.addWidget(self.btn_apply_global_preset)
        g_preset_row.addStretch(1)
        gv.addLayout(g_preset_row)

        root.addWidget(self.global_box)

        # Row 3: Two-column splitter (Left: Cores table + actions, Right: Shader Inspector)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left pane: Per-core shaders
        self.cores_box = QGroupBox()
        cv = QVBoxLayout(self.cores_box)

        self.cores_table = QTableWidget(0, 4)
        self.cores_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.cores_table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.cores_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.cores_table,
            [180, 130, 260, 85],
            on_sort=lambda perm: reorder_list_inplace(self._core_rows, perm),
        )
        self.cores_table.cellDoubleClicked.connect(self._on_core_shader_double_clicked)
        self.cores_table.itemSelectionChanged.connect(self._on_core_selection_changed)
        cv.addWidget(self.cores_table, 1)

        c_preset_row = QHBoxLayout()
        self.core_preset_combo = SearchableComboBox()
        self.core_preset_combo.setMaxVisibleItems(16)
        self.core_preset_combo.currentIndexChanged.connect(
            lambda _i: self._on_candidate_preset_selected(
                self.core_preset_combo, for_global=False
            )
        )
        self.core_preset_combo.activated.connect(
            lambda _i: self._on_candidate_preset_selected(
                self.core_preset_combo, for_global=False
            )
        )
        c_preset_row.addWidget(self.core_preset_combo, 1)
        cv.addLayout(c_preset_row)

        c_toggle_row = QHBoxLayout()
        self.btn_core_enable = QPushButton()
        self.btn_core_enable.setIcon(fa_icon("check", "success"))
        self.btn_core_enable.clicked.connect(lambda: self._on_set_core_override(True))
        c_toggle_row.addWidget(self.btn_core_enable)

        self.btn_core_disable = QPushButton()
        self.btn_core_disable.setIcon(fa_icon("ban", "warning"))
        self.btn_core_disable.clicked.connect(lambda: self._on_set_core_override(False))
        c_toggle_row.addWidget(self.btn_core_disable)

        self.btn_core_set_preset = QPushButton()
        self.btn_core_set_preset.setIcon(fa_icon("wand-magic-sparkles", "accent"))
        self.btn_core_set_preset.clicked.connect(self._on_apply_core_preset)
        c_toggle_row.addWidget(self.btn_core_set_preset)

        c_toggle_row.addStretch(1)

        self.btn_core_reset = QPushButton()
        self.btn_core_reset.setIcon(fa_icon("rotate-left", "danger"))
        self.btn_core_reset.clicked.connect(lambda: self._on_set_core_override(None))
        c_toggle_row.addWidget(self.btn_core_reset)

        self.btn_core_del_preset = QPushButton()
        self.btn_core_del_preset.setIcon(fa_icon("trash", "danger"))
        self.btn_core_del_preset.clicked.connect(self._on_remove_core_preset)
        c_toggle_row.addWidget(self.btn_core_del_preset)
        cv.addLayout(c_toggle_row)

        self.splitter.addWidget(self.cores_box)

        # Right pane: Shader Inspector (integrity check + inline parameters)
        self.inspector_box = QGroupBox()
        iv = QVBoxLayout(self.inspector_box)
        self._inspector_layout = iv

        self.inspector_title_lbl = QLabel()
        self.inspector_title_lbl.setWordWrap(True)
        iv.addWidget(self.inspector_title_lbl)

        self.inspector_meta_lbl = QLabel()
        self.inspector_meta_lbl.setWordWrap(True)
        iv.addWidget(self.inspector_meta_lbl)

        self.inspector_hw_lbl = QLabel()
        self.inspector_hw_lbl.setWordWrap(True)
        iv.addWidget(self.inspector_hw_lbl)

        self.preview_widget = ShaderPreviewWidget(self)
        self.preview_widget.set_custom_image_path(
            self.config.get_shader_preview_image(), rerender=False
        )
        self.preview_widget.custom_image_changed.connect(
            self._on_preview_screenshot_changed
        )
        iv.addWidget(self.preview_widget)

        self.lbl_passes_header = QLabel()
        iv.addWidget(self.lbl_passes_header)

        self.passes_list = QListWidget()
        self.passes_list.setMaximumHeight(90)
        iv.addWidget(self.passes_list)

        self.lbl_params_header = QLabel()
        iv.addWidget(self.lbl_params_header)

        self.params_scroll = QScrollArea()
        self.params_scroll.setWidgetResizable(True)
        self._params_container = QWidget()
        self._params_form = QFormLayout(self._params_container)
        self._params_form.setContentsMargins(6, 6, 6, 6)
        self.params_scroll.setWidget(self._params_container)
        iv.addWidget(self.params_scroll, 1)

        insp_actions = QHBoxLayout()
        self.btn_save_params = QPushButton()
        self.btn_save_params.setIcon(fa_icon("floppy-disk", "success"))
        self.btn_save_params.clicked.connect(self._on_save_inspector_params)
        insp_actions.addWidget(self.btn_save_params)

        self.btn_edit_raw = QPushButton()
        self.btn_edit_raw.setIcon(fa_icon("pen-to-square", "primary"))
        self.btn_edit_raw.clicked.connect(self._on_edit_inspected_raw)
        insp_actions.addWidget(self.btn_edit_raw)
        iv.addLayout(insp_actions)

        self.splitter.addWidget(self.inspector_box)
        self.splitter.setStretchFactor(0, 5)
        self.splitter.setStretchFactor(1, 4)
        root.addWidget(self.splitter, 1)

        self.status_lbl = QLabel()
        root.addWidget(self.status_lbl)

    def _populate_category_combo(self) -> None:
        prev = self.category_combo.currentData() or "all"
        self.category_combo.blockSignals(True)
        self.category_combo.clear()
        self.category_combo.addItem(_category_label("all"), "all")
        for cat in SHADER_CATEGORIES:
            self.category_combo.addItem(_category_label(cat), cat)
        idx = self.category_combo.findData(prev)
        self.category_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.category_combo.blockSignals(False)

    def retranslate_ui(self) -> None:
        self.global_box.setTitle(tr("Глобальный шейдер и фильтр пресетов"))
        if self._global_state is None:
            self.global_info_lbl.setText(tr("Статус: не загружено"))
        self.chk_global_enable.setText(tr("Включить шейдеры глобально"))
        self.btn_global_toggle.setText(tr("Сохранить"))
        self.btn_reset_preview.setText(tr("Сбросить"))
        self.btn_reset_preview.setToolTip(
            tr("Сбросить все несохранённые выборы, фильтры и предпросмотр к текущему состоянию на диске")
        )
        self.btn_auto_recommend.setText(tr("Подобрать оптимальные..."))
        self.btn_refresh.setText(tr("Обновить"))

        self.lbl_category.setText(tr("Категория:"))
        self._populate_category_combo()
        self.chk_compatible_only.setText(tr("Только совместимые с драйвером"))
        self.btn_copy_core_global.setText(tr("Скопировать шейдер ядра глобально"))

        self.lbl_preset.setText(tr("Глобальный пресет:"))
        self.btn_apply_global_preset.setText(tr("Назначить глобально"))

        self.cores_box.setTitle(tr("Шейдеры по ядрам (можно выбрать несколько)"))
        self.cores_table.setHorizontalHeaderLabels(
            [tr("Ядро"), tr("Статус"), tr("Пресет"), tr("Тип")]
        )
        self.btn_core_enable.setText(tr("Включить"))
        self.btn_core_disable.setText(tr("Отключить"))
        self.btn_core_reset.setText(tr("Как глобальный"))
        self.btn_core_set_preset.setText(tr("Назначить пресет"))
        self.btn_core_del_preset.setText(tr("Удалить пресет"))

        self.inspector_box.setTitle(tr("Инспектор пресета"))
        self.lbl_passes_header.setText(tr("Проверка файлов и проходов:"))
        self.lbl_params_header.setText(tr("Параметры шейдера:"))
        self.btn_save_params.setText(tr("Сохранить параметры"))
        self.btn_edit_raw.setText(tr("Редактировать текст..."))
        self.preview_widget.retranslate_ui()

        if not self._has_loaded:
            self.status_lbl.setText(tr("Готово"))
            self._clear_inspector()
        else:
            self._refresh_inspector()

    def reset_for_new_dir(self, refresh_if_visible: bool = False) -> None:
        """Clear cached shader state after RetroArch directory changes."""
        self._scan_gen += 1
        self._has_loaded = False
        self._pending_refresh = False
        self._global_state = None
        self._core_rows = []
        self._presets = []
        self._preview_candidate = None
        self.cores_table.setRowCount(0)
        self.global_preset_combo.clear()
        self.core_preset_combo.clear()
        self.global_info_lbl.setText(tr("Статус: не загружено"))
        self.status_lbl.setText(tr("Готово"))
        self.preview_widget.set_custom_image_path(
            self.config.get_shader_preview_image(), rerender=False
        )
        self._clear_inspector()
        self._update_write_controls_enabled()
        if refresh_if_visible and self.config.is_valid_retroarch_dir():
            self.refresh_shaders()

    def _on_preview_screenshot_changed(self, image_path: str) -> None:
        self.config.set_shader_preview_image(image_path)
        try:
            self.config.save()
        except OSError as exc:
            logger.warning("Failed to save shader_preview_image: %s", exc)

    def _active_platform_id(self) -> str:
        active = (self.config.active_profile or "").strip()
        for prof in self.config.device_profiles:
            if prof.get("name") == active:
                return str(prof.get("platform", "") or "")
        return ""

    def _preferred_ext(self) -> str:
        if self._global_state is not None:
            return preferred_preset_ext_for_driver(self._global_state.video_driver)
        return ".glslp"

    def _update_write_controls_enabled(self) -> None:
        valid = self.config.is_valid_retroarch_dir()
        for w in (
            self.btn_global_toggle,
            self.btn_reset_preview,
            self.btn_auto_recommend,
            self.btn_refresh,
            self.btn_apply_global_preset,
            self.btn_core_enable,
            self.btn_core_disable,
            self.btn_core_reset,
            self.btn_core_set_preset,
            self.btn_core_del_preset,
        ):
            w.setEnabled(valid)
        self._update_selection_dependent_buttons()

    def _update_selection_dependent_buttons(self) -> None:
        valid = self.config.is_valid_retroarch_dir()
        selected = self._selected_core_rows()
        can_copy = valid and len(selected) == 1 and selected[0].preset_exists
        self.btn_copy_core_global.setEnabled(can_copy)
        has_inspected = (
            valid
            and self._inspected_preset is not None
            and self._inspected_preset.is_file()
        )
        self.btn_edit_raw.setEnabled(has_inspected and not self._inspected_is_candidate)
        self.btn_save_params.setEnabled(
            has_inspected and bool(self._param_inputs) and not self._inspected_is_candidate
        )
        if self._inspected_is_candidate:
            tip = tr(
                "Сначала назначьте пресет ядру или глобально, чтобы сохранить параметры"
            )
            self.btn_save_params.setToolTip(tip)
            self.btn_edit_raw.setToolTip(tip)
        else:
            self.btn_save_params.setToolTip("")
            self.btn_edit_raw.setToolTip("")

    def ensure_loaded(self) -> None:
        if not self._has_loaded and self.config.is_valid_retroarch_dir():
            self.refresh_shaders()

    def refresh_shaders(self) -> None:
        self._update_write_controls_enabled()
        if not self.config.is_valid_retroarch_dir():
            self.status_lbl.setText(tr("Папка RetroArch не найдена"))
            return
        if self._scan_worker is not None:
            self._pending_refresh = True
            self._scan_worker.cancel()
            return
        self._has_loaded = True
        self._pending_refresh = False
        self._scan_gen += 1
        gen = self._scan_gen
        self.status_lbl.setText(tr("Чтение шейдеров..."))
        worker = _ShaderScanWorker(gen, Path(self.config.retroarch_dir), parent=self)
        worker.finished_scan.connect(self._on_scan_finished)
        worker.error_occurred.connect(self._on_scan_error)
        worker.finished.connect(self._on_scan_worker_done)
        self._scan_worker = worker
        worker.start()

    def _on_scan_worker_done(self) -> None:
        if self._scan_worker is not None:
            self._scan_worker.deleteLater()
            self._scan_worker = None
        if self._pending_refresh:
            self.refresh_shaders()

    def _on_scan_error(self, gen: int, message: str) -> None:
        if gen == self._scan_gen:
            self.status_lbl.setText(tr("Ошибка сканирования: {error}", error=message))

    def _filtered_presets(self) -> list[tuple[str, Path]]:
        cat_filter = self.category_combo.currentData() or "all"
        compat_only = self.chk_compatible_only.isChecked()
        pref_ext = self._preferred_ext().lower()
        result: list[tuple[str, Path]] = []
        for lbl, path in self._presets:
            if compat_only and path.suffix.lower() != pref_ext:
                continue
            if cat_filter != "all":
                pcat, _perf = classify_shader_preset(lbl)
                if pcat != cat_filter:
                    continue
            result.append((lbl, path))
        return result

    def _rebuild_preset_combos(self) -> None:
        filtered = self._filtered_presets()
        for combo in (self.global_preset_combo, self.core_preset_combo):
            prev = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            for lbl, path in filtered:
                combo.addItem(lbl, path)
            idx = combo.findText(prev)
            if idx >= 0:
                combo.setCurrentIndex(idx)
            combo.blockSignals(False)

    def _sync_preset_combo_to_path(
        self, combo: SearchableComboBox, target_path: Path | None
    ) -> None:
        combo.blockSignals(True)
        try:
            if target_path is not None:
                for i in range(combo.count()):
                    data = combo.itemData(i)
                    if isinstance(data, Path) and data == target_path:
                        combo.setCurrentIndex(i)
                        return
            if combo.count() > 0:
                combo.setCurrentIndex(0)
        finally:
            combo.blockSignals(False)

    def _on_reset_unsaved(self) -> None:
        """Discard uncommitted UI selections, parameter edits, and candidate preview."""
        self._preview_candidate = None
        if self._global_state is not None:
            self.chk_global_enable.blockSignals(True)
            self.chk_global_enable.setChecked(self._global_state.shader_enable)
            self.chk_global_enable.blockSignals(False)
        all_idx = self.category_combo.findData("all")
        if all_idx >= 0 and self.category_combo.currentIndex() != all_idx:
            self.category_combo.blockSignals(True)
            self.category_combo.setCurrentIndex(all_idx)
            self.category_combo.blockSignals(False)
        self._rebuild_preset_combos()
        global_path = (
            self._global_state.global_preset_path
            if self._global_state is not None and self._global_state.global_preset_exists
            else None
        )
        self._sync_preset_combo_to_path(self.global_preset_combo, global_path)
        selected = self._selected_core_row()
        core_path = selected.preset_path if selected is not None and selected.preset_exists else None
        self._sync_preset_combo_to_path(self.core_preset_combo, core_path)
        self._refresh_inspector()
        self.status_lbl.setText(tr("Несохранённые изменения сброшены."))

    def _on_preset_filter_changed(self) -> None:
        self._rebuild_preset_combos()

    def _on_scan_finished(
        self,
        gen: int,
        global_state: object,
        core_rows: object,
        presets: object,
    ) -> None:
        if gen != self._scan_gen:
            return
        if isinstance(global_state, GlobalShaderState):
            self._global_state = global_state
            self.chk_global_enable.setChecked(global_state.shader_enable)
            pref_ext = preferred_preset_ext_for_driver(global_state.video_driver)
            preset_name = escape_html(global_state.global_preset_path.name)
            shader_val = escape_html(global_state.global_shader0 or tr("(не задан)"))
            preset_note = (
                f"{preset_name} → {shader_val}"
                if global_state.global_preset_exists
                else tr("{name} отсутствует", name=preset_name)
            )
            self.global_info_lbl.setText(
                f"<b>{escape_html(tr('Видеодрайвер:'))}</b> "
                f"{escape_html(global_state.video_driver)} ({escape_html(pref_ext)}) | "
                f"<b>auto_shaders:</b> {'ON' if global_state.auto_shaders_enable else 'OFF'} | "
                f"<b>global:</b> {preset_note}"
            )

        if isinstance(presets, list):
            self._presets = presets
            self._rebuild_preset_combos()

        if isinstance(core_rows, list):
            prev_core = self._selected_core_row().core_dir if self._selected_core_row() else None
            self._core_rows = core_rows
            self.cores_table.blockSignals(True)
            self.cores_table.setUpdatesEnabled(False)
            try:
                self.cores_table.setRowCount(len(core_rows))
                green = QColor(90, 200, 120)
                amber = QColor(230, 180, 90)
                red = QColor(235, 100, 100)
                muted = QColor(160, 160, 160)
                reselect_row = -1
                for row, c in enumerate(core_rows):
                    if prev_core and c.core_dir == prev_core:
                        reselect_row = row
                    self.cores_table.setItem(row, 0, QTableWidgetItem(c.core_dir))

                    if c.shader_enable_override is True:
                        en_txt, en_col = tr("✓ Включён"), green
                    elif c.shader_enable_override is False:
                        en_txt, en_col = tr("✗ Отключён"), amber
                    else:
                        en_txt, en_col = tr("↳ Как глобальный"), muted
                    en_item = QTableWidgetItem(en_txt)
                    en_item.setForeground(en_col)
                    self.cores_table.setItem(row, 1, en_item)

                    if c.preset_exists:
                        if c.broken_refs_count > 0:
                            p_txt = tr(
                                "⚠ {name} (битых: {n})",
                                name=c.preset_path.name,
                                n=c.broken_refs_count,
                            )
                            p_item = QTableWidgetItem(p_txt)
                            p_item.setForeground(red)
                        else:
                            p_txt = f"{c.preset_path.name} ({c.preset_shader0})"
                            p_item = QTableWidgetItem(p_txt)
                    else:
                        p_item = QTableWidgetItem(f"— ({tr('глобальный')})")
                        p_item.setForeground(muted)
                    self.cores_table.setItem(row, 2, p_item)

                    if c.preset_exists:
                        cat, _perf = classify_shader_preset(
                            f"{c.preset_path.name} {c.preset_shader0}"
                        )
                        type_txt = _category_short_label(cat)
                    else:
                        type_txt = "—"
                    type_item = QTableWidgetItem(type_txt)
                    type_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.cores_table.setItem(row, 3, type_item)
            finally:
                self.cores_table.setUpdatesEnabled(True)
                self.cores_table.blockSignals(False)

            if reselect_row >= 0:
                self.cores_table.selectRow(reselect_row)

        self._refresh_inspector()
        self._update_selection_dependent_buttons()

        self.status_lbl.setText(
            tr(
                "Загружено ядер: {cores}, пресетов: {presets}",
                cores=len(self._core_rows),
                presets=len(self._presets),
            )
        )

    def _selected_core_rows(self) -> list[CoreShaderRow]:
        sel_model = self.cores_table.selectionModel()
        if sel_model is None:
            row = self.cores_table.currentRow()
            if 0 <= row < len(self._core_rows):
                return [self._core_rows[row]]
            return []
        indices = sorted({idx.row() for idx in sel_model.selectedRows()})
        return [self._core_rows[r] for r in indices if 0 <= r < len(self._core_rows)]

    def _selected_core_row(self) -> CoreShaderRow | None:
        rows = self._selected_core_rows()
        if rows:
            return rows[0]
        row = self.cores_table.currentRow()
        if 0 <= row < len(self._core_rows):
            return self._core_rows[row]
        return None

    def _on_candidate_preset_selected(
        self, combo: SearchableComboBox, *, for_global: bool
    ) -> None:
        preset_path = combo.currentData()
        if not isinstance(preset_path, Path) or not preset_path.is_file():
            return
        scope = (
            tr("Предпросмотр (глобально)")
            if for_global
            else tr("Предпросмотр (для ядра)")
        )
        self._preview_candidate = (preset_path, scope, for_global)
        self._refresh_inspector()

    def _on_core_selection_changed(self) -> None:
        self._preview_candidate = None
        self._refresh_inspector()
        self._update_selection_dependent_buttons()

    def _clear_params_form(self) -> None:
        self._param_inputs.clear()
        while self._params_form.rowCount() > 0:
            self._params_form.removeRow(0)

    def _clear_inspector(self) -> None:
        self._inspected_preset = None
        self._inspected_category = "other"
        self._inspected_is_candidate = False
        self.inspector_title_lbl.setText(
            f"<b>{escape_html(tr('Выберите ядро слева для просмотра пресета'))}</b>"
        )
        self.inspector_meta_lbl.setText("")
        self.inspector_hw_lbl.setText("")
        self.preview_widget.clear_preview()
        self.passes_list.clear()
        self._clear_params_form()
        self._update_selection_dependent_buttons()

    def _on_inline_param_edited(self) -> None:
        if self._inspected_preset is None:
            return
        live_params = {k: ed.text().strip() for k, ed in self._param_inputs.items()}
        ra_dir = Path(self.config.retroarch_dir) if self.config.is_valid_retroarch_dir() else None
        self.preview_widget.update_preview(
            self._inspected_preset,
            self._inspected_category,
            live_params,
            retroarch_dir=ra_dir,
            auto_scene=False,
        )

    def _refresh_inspector(self) -> None:
        core_row = self._selected_core_row()
        preset_path: Path | None = None
        scope_label = ""
        is_candidate = False
        hw_core_dir = core_row.core_dir if core_row is not None else ""

        if (
            self._preview_candidate is not None
            and self._preview_candidate[0].is_file()
        ):
            preset_path, scope_label, for_global = self._preview_candidate
            is_candidate = True
            if for_global:
                hw_core_dir = ""
        elif core_row is not None and core_row.preset_exists:
            preset_path = core_row.preset_path
            scope_label = core_row.core_dir
        elif self._global_state is not None and self._global_state.global_preset_exists:
            preset_path = self._global_state.global_preset_path
            scope_label = (
                f"{core_row.core_dir} ({tr('глобальный')})"
                if core_row is not None
                else tr("Глобальный")
            )
        else:
            cand = self.global_preset_combo.currentData()
            if isinstance(cand, Path) and cand.is_file():
                preset_path = cand
                scope_label = tr("Предпросмотр (глобально)")
                is_candidate = True
                hw_core_dir = ""

        if preset_path is None or not preset_path.is_file():
            self._clear_inspector()
            if core_row is not None:
                self.inspector_title_lbl.setText(
                    f"<b>{escape_html(core_row.core_dir)}</b> — {escape_html(tr('пресет не задан'))}"
                )
            return

        ra_dir = Path(self.config.retroarch_dir) if self.config.is_valid_retroarch_dir() else None
        info: ShaderPresetInspection = inspect_shader_preset(preset_path, ra_dir)
        self._inspected_preset = preset_path
        self._inspected_category = info.category
        self._inspected_is_candidate = is_candidate

        cand_badge = (
            f" <span style='color:#e6b45a'>({escape_html(tr('ещё не применён'))})</span>"
            if is_candidate
            else ""
        )
        self.inspector_title_lbl.setText(
            f"<b>{escape_html(scope_label)}</b> — {escape_html(preset_path.name)}{cand_badge}"
        )
        meta_parts = [
            f"<b>{escape_html(tr('Тип:'))}</b> {escape_html(_category_label(info.category))}",
            f"<b>{escape_html(tr('Нагрузка:'))}</b> {escape_html(_perf_tier_label(info.perf_tier))}",
            f"<b>{escape_html(tr('Проходов:'))}</b> {info.pass_count}",
        ]
        desc = _category_description(info.category)
        self.inspector_meta_lbl.setText(
            " | ".join(meta_parts) + (f"<br>{escape_html(desc)}" if desc else "")
        )

        # Static hardware load estimate for Switch / PS Vita / PS Classic
        metrics: ShaderStaticMetrics = analyze_shader_static_metrics(preset_path, ra_dir)
        estimates = estimate_shader_hardware_load(
            preset_path,
            metrics,
            platform_id=self._active_platform_id(),
            core_dir=hw_core_dir,
        )
        hw_lines = [_hw_verdict_html(est) for est in estimates]
        if metrics.analyzed_files > 0:
            hw_lines.append(
                f"<span style='color:#9aa0a6'>"
                + escape_html(
                    tr(
                        "Анализ кода: выборок текстур — {tex}, циклов — {loops}, мат. операций — {math}",
                        tex=metrics.texture_fetches,
                        loops=metrics.loop_count,
                        math=metrics.math_ops,
                    )
                )
                + "</span>"
            )
        self.inspector_hw_lbl.setText("<br>".join(hw_lines))

        # Update real GPU shader preview
        self.preview_widget.update_preview(
            preset_path,
            info.category,
            dict(info.parameters),
            retroarch_dir=ra_dir,
            auto_scene=True,
            preset_name=preset_path.name,
        )

        # Populate passes & integrity list
        self.passes_list.clear()
        green = QColor(90, 200, 120)
        red = QColor(235, 100, 100)
        muted = QColor(160, 160, 160)
        if not info.references:
            item = QListWidgetItem(tr("(нет ссылок на файлы шейдеров)"))
            item.setForeground(muted)
            self.passes_list.addItem(item)
        else:
            for ref in info.references:
                if ref.is_external:
                    item = QListWidgetItem(f"• {ref.key}: {ref.raw_path} ({tr('внешний путь')})")
                    item.setForeground(muted)
                elif ref.exists:
                    item = QListWidgetItem(f"✓ {ref.key}: {ref.raw_path}")
                    item.setForeground(green)
                else:
                    item = QListWidgetItem(f"✗ {ref.key}: {ref.raw_path} ({tr('не найден')})")
                    item.setForeground(red)
                self.passes_list.addItem(item)

        # Populate inline parameter editor
        self._clear_params_form()
        if not info.parameters:
            hint = QLabel(tr("В этом пресете нет переопределённых параметров."))
            hint.setWordWrap(True)
            self._params_form.addRow(hint)
        else:
            for key, val in info.parameters:
                edit = QLineEdit(val)
                edit.textEdited.connect(self._on_inline_param_edited)
                self._param_inputs[key] = edit
                self._params_form.addRow(f"{key}:", edit)

        self._update_selection_dependent_buttons()

    def _on_save_inspector_params(self) -> None:
        if (
            not self.config.is_valid_retroarch_dir()
            or self._inspected_preset is None
            or not self._inspected_preset.is_file()
            or not self._param_inputs
        ):
            return
        updates = {k: ed.text().strip() for k, ed in self._param_inputs.items()}
        try:
            with _history().capture(
                tr("Редактирование параметров шейдера"), [self._inspected_preset]
            ):
                save_shader_preset_parameters(self._inspected_preset, updates)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка сохранения"), str(exc))
            return
        self.status_lbl.setText(
            tr("Параметры сохранены: {name}", name=self._inspected_preset.name)
        )
        self.refresh_shaders()

    def _on_edit_inspected_raw(self) -> None:
        if self._inspected_preset is not None and self._inspected_preset.is_file():
            self._edit_shader_preset(self._inspected_preset)

    def apply_ui_mode(self, mode: str) -> None:
        """Show/hide advanced shader controls for Simple vs Pro interface mode."""
        is_pro = (mode or "pro").strip().lower() == "pro"
        for w in (
            self.btn_copy_core_global,
            self.btn_core_del_preset,
            self.lbl_passes_header,
            self.passes_list,
            self.lbl_params_header,
            self.params_scroll,
            self.btn_save_params,
            self.btn_edit_raw,
        ):
            w.setVisible(is_pro)
        self._inspector_layout.setStretchFactor(self.preview_widget, 0 if is_pro else 1)
        self._inspector_layout.setStretchFactor(self.params_scroll, 1 if is_pro else 0)
        self.preview_widget.set_expanded_mode(not is_pro)
        QTimer.singleShot(0, self.preview_widget._apply_scaled_pixmap)

    def _on_core_shader_double_clicked(self, row: int, _column: int) -> None:
        if not (0 <= row < len(self._core_rows)):
            return
        self.cores_table.selectRow(row)
        if (self.config.ui_mode or "pro").strip().lower() != "pro":
            return
        core_row = self._core_rows[row]
        preset_path = core_row.preset_path if core_row.preset_exists else None
        if preset_path is None and self._global_state and self._global_state.global_preset_exists:
            preset_path = self._global_state.global_preset_path
        if preset_path is None:
            QMessageBox.information(
                self,
                tr("Пресет шейдера не найден"),
                tr("Для выбранного ядра и глобального профиля нет пресета для редактирования."),
            )
            return
        self._edit_shader_preset(preset_path)

    def _edit_shader_preset(self, preset_path: Path) -> None:
        try:
            text = preset_path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError as exc:
            QMessageBox.warning(
                self,
                tr("Ошибка"),
                tr("Ошибка чтения {name}: {error}", name=preset_path.name, error=exc),
            )
            return
        dlg = _ShaderPresetEditorDialog(preset_path, text, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            with _history().capture(tr("Редактирование пресета шейдера"), [preset_path]):
                write_bytes_atomic(preset_path, dlg.editor.toPlainText().encode("utf-8"))
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка сохранения"), str(exc))
            return
        self.refresh_shaders()

    def _on_save_global_toggle(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        try:
            ra_dir = Path(self.config.retroarch_dir)
            with _history().capture(
                tr("Изменение глобальных настроек шейдера"), [ra_dir / "retroarch.cfg"]
            ):
                set_global_shader_enabled(ra_dir, self.chk_global_enable.isChecked())
        except Exception as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self.refresh_shaders()

    def _on_apply_global_preset(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        preset_path = self.global_preset_combo.currentData()
        if not isinstance(preset_path, Path):
            return
        try:
            ra_dir = Path(self.config.retroarch_dir)
            dest = ra_dir / "config" / f"global{preset_path.suffix}"
            with _history().capture(
                tr("Назначение глобального пресета шейдера"),
                [dest, ra_dir / "retroarch.cfg"],
            ):
                apply_global_shader_preset(ra_dir, preset_path, enable_global=True)
        except Exception as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self._preview_candidate = None
        self.status_lbl.setText(
            tr("Назначен глобальный пресет: {name}", name=preset_path.name)
        )
        self.refresh_shaders()

    def _on_copy_selected_core_globally(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        c = self._selected_core_row()
        if c is None or not c.preset_exists:
            QMessageBox.information(
                self,
                tr("Не найдено"),
                tr("Выберите ядро с назначенным пресетом шейдера."),
            )
            return
        ra_dir = Path(self.config.retroarch_dir)
        try:
            dest_path = ra_dir / "config" / f"global{c.preset_path.suffix}"
            with _history().capture(
                tr("Назначение глобального пресета шейдера"),
                [dest_path, ra_dir / "retroarch.cfg"],
            ):
                dest = apply_global_shader_preset(ra_dir, c.preset_path, enable_global=True)
        except Exception as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self.status_lbl.setText(
            tr(
                "Шейдер ядра {core} ({src}) скопирован в {dest} и включён глобально.",
                core=c.core_dir,
                src=c.preset_path.name,
                dest=f"config/{dest.name}",
            )
        )
        self.refresh_shaders()

    def _on_auto_recommend(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        if not self._core_rows:
            QMessageBox.information(
                self,
                tr("Подобрать оптимальные шейдеры"),
                tr("Нет ядер в папке config/ для подбора шейдеров."),
            )
            return
        default_lw = is_lightweight_platform(self._active_platform_id())
        dlg = _AutoRecommendDialog(
            self._core_rows,
            self._presets,
            preferred_ext=self._preferred_ext(),
            default_lightweight=default_lw,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        ra_dir = Path(self.config.retroarch_dir)
        affected: list[Path] = []
        for core_dir, preset, reason in dlg.plan:
            cfg = ra_dir / "config" / core_dir / f"{core_dir}.cfg"
            if preset is not None:
                affected.append(cfg)
                affected.append(ra_dir / "config" / core_dir / f"{core_dir}{preset.suffix}")
            elif reason == "3d_disable":
                affected.append(cfg)
        if not affected:
            return
        applied_count = 0
        try:
            with _history().capture(tr("Автоподбор шейдеров по ядрам"), affected):
                for core_dir, preset, reason in dlg.plan:
                    if preset is not None:
                        apply_core_shader_preset(ra_dir, core_dir, preset, enable_for_core=True)
                        applied_count += 1
                    elif reason == "3d_disable":
                        set_core_shader_override(ra_dir, core_dir, False)
                        applied_count += 1
        except Exception as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self.status_lbl.setText(
            tr("Автоподбор применён к ядрам: {n}", n=applied_count)
        )
        self.refresh_shaders()

    def _on_set_core_override(self, enabled: bool | None) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        rows = self._selected_core_rows()
        if not rows:
            QMessageBox.information(
                self, tr("Выберите ядро"), tr("Выберите ядро в таблице.")
            )
            return
        if enabled is None:
            msg = (
                tr(
                    "Удалить переопределение шейдеров из конфига ядра «{core}»?",
                    core=rows[0].core_dir,
                )
                if len(rows) == 1
                else tr(
                    "Удалить переопределение шейдеров для выбранных ядер ({n})?",
                    n=len(rows),
                )
            )
            if not confirm_destructive(self, tr("Сбросить настройку шейдеров"), msg):
                return
        try:
            ra_dir = Path(self.config.retroarch_dir)
            cfgs = [ra_dir / "config" / c.core_dir / f"{c.core_dir}.cfg" for c in rows]
            with _history().capture(tr("Изменение переопределения шейдера ядра"), cfgs):
                for c in rows:
                    set_core_shader_override(ra_dir, c.core_dir, enabled)
        except Exception as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self.refresh_shaders()

    def _on_apply_core_preset(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        rows = self._selected_core_rows()
        if not rows:
            QMessageBox.information(
                self, tr("Выберите ядро"), tr("Выберите ядро в таблице.")
            )
            return
        preset_path = self.core_preset_combo.currentData()
        if not isinstance(preset_path, Path):
            return
        try:
            ra_dir = Path(self.config.retroarch_dir)
            affected: list[Path] = []
            for c in rows:
                affected.append(
                    ra_dir / "config" / c.core_dir / f"{c.core_dir}{preset_path.suffix}"
                )
                affected.append(ra_dir / "config" / c.core_dir / f"{c.core_dir}.cfg")
            with _history().capture(tr("Назначение пресета шейдера ядру"), affected):
                for c in rows:
                    apply_core_shader_preset(
                        ra_dir, c.core_dir, preset_path, enable_for_core=True
                    )
        except Exception as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self._preview_candidate = None
        self.refresh_shaders()

    def _on_remove_core_preset(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        rows = self._selected_core_rows()
        if not rows:
            QMessageBox.information(
                self, tr("Выберите ядро"), tr("Выберите ядро в таблице.")
            )
            return
        msg = (
            tr(
                "Удалить файл пресета шейдеров для ядра «{core}»?",
                core=rows[0].core_dir,
            )
            if len(rows) == 1
            else tr(
                "Удалить файлы пресетов шейдеров для выбранных ядер ({n})?",
                n=len(rows),
            )
        )
        if not confirm_destructive(self, tr("Удалить пресет ядра"), msg):
            return
        try:
            ra_dir = Path(self.config.retroarch_dir)
            preset_paths: list[Path] = []
            for c in rows:
                for ext in (".glslp", ".slangp", ".cgp"):
                    preset_paths.append(ra_dir / "config" / c.core_dir / f"{c.core_dir}{ext}")
            with _history().capture(tr("Удаление пресета шейдера ядра"), preset_paths):
                for c in rows:
                    remove_core_shader_preset(ra_dir, c.core_dir)
        except Exception as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self.refresh_shaders()

    def shutdown_workers(self) -> None:
        self._pending_refresh = False
        stop_worker_safely(self._scan_worker, timeout_ms=2000)
        self._scan_worker = None
