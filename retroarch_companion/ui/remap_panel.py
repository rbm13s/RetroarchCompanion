"""Steam-Input style interactive tab panel for RetroArch control remaps (.rmp) across devices, players, and games."""

from __future__ import annotations

import logging
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..config import AppConfig, PROJECT_ROOT
from ..controller_profiles import (
    ControllerProfile,
    MAX_PLAYERS,
    PHYSICAL_GAMEPADS,
    PhysicalGamepad,
    apply_preset_for_player,
    classify_device_kind,
    copy_player_remap,
    detect_controller_profile_id,
    device_prefers_port2,
    discover_autoconfig_gamepads,
    get_controller_profile,
    get_core_gun_input_option,
    get_device_types_for_profile,
    get_physical_gamepad,
    get_physical_profile_id,
    get_player_overrides,
    get_presets_for_profile,
    player_analog_key,
    player_device_type_key,
    player_has_overrides,
    player_remap_port_key,
    resolve_emulated_profile_for_device,
    set_player_remap_key,
    summarize_rmp_multilayer,
)
from ..i18n import tr
from ..libretro_client import write_bytes_atomic
from ..models import PlaylistInfo
from ..operation_history import OperationHistory
from ..overlay_manager import list_config_core_dirs
from ..remap_manager import (
    RemapFileEntry,
    RemapGameStatus,
    content_dir_remap_path,
    core_remap_path,
    delete_remap_files,
    detect_playlist_content_dir,
    inspect_playlist_remaps,
    is_safe_filename_stem,
    list_remap_files,
    parse_rmp,
    read_core_opt_value,
    resolve_core_opt_path,
    resolve_remaps_dir,
    save_remap_to_stems,
    update_autoconfig_from_libretro,
    write_core_opt_value,
)
from .controller_diagram import ControllerDiagramWidget
from .icons import fa_icon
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


def _history() -> OperationHistory:
    return OperationHistory(PROJECT_ROOT / "cache" / "operation_history.json")


def _preset_label(preset_id: str) -> str:
    labels = {
        "default": tr("По умолчанию (сбросить игрока)"),
        "ps_swap_xo": tr("Поменять ×↔○ (Япония ↔ США/Европа)"),
        "swap_ab_xy": tr("Поменять A↔B и X↔Y (Nintendo ↔ PS)"),
        "swap_ab": tr("Поменять A↔B"),
        "swap_lr_triggers": tr("Поменять L1/R1 ↔ L2/R2"),
        "left_analog_dpad": tr("Левый стик как D-Pad"),
        "arcade_shift_123_456": tr("Аркадный сдвиг кнопок 1–6"),
        "genesis_abc_row": tr("Sega Genesis: ряд A / B / C"),
        "sixbtn_m30_l1r1": tr("6-кнопочный (M30 / XInput): A-B-C (B/A/R1), X-Y-Z (Y/X/L1)"),
        "sixbtn_m30_r1r2": tr("6-кнопочный (M30 / триггер): A-B-C (B/A/R2), X-Y-Z (Y/X/R1)"),
    }
    return labels.get(preset_id, preset_id)


class _RawRmpEditorDialog(QDialog):
    """Edit raw RetroArch .rmp file text (Pro mode)."""

    def __init__(self, rmp_path: Path, text: str, parent=None) -> None:
        super().__init__(parent)
        self.rmp_path = rmp_path
        self.setWindowTitle(tr("Редактирование ремапа: {name}", name=rmp_path.name))
        self.resize(680, 480)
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


class _RemapScanWorker(QThread):
    finished_scan = pyqtSignal(int, str, object, object, object)  # gen, core_dir, items, rmp_templates, autoconfig_gps
    error_occurred = pyqtSignal(int, str)

    def __init__(
        self,
        generation: int,
        retroarch_dir: Path,
        playlist: PlaylistInfo,
        core_override: str,
        scan_extras: bool = True,
        platform_id: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.retroarch_dir = retroarch_dir
        self.playlist = playlist
        self.core_override = core_override
        self.scan_extras = scan_extras
        self.platform_id = platform_id

    def run(self) -> None:
        try:
            core_dir, items = inspect_playlist_remaps(
                self.retroarch_dir, self.playlist, core_dir_override=self.core_override
            )
            rmp_files = list_remap_files(self.retroarch_dir) if self.scan_extras else None
            ac_gps = (
                discover_autoconfig_gamepads(self.retroarch_dir, self.platform_id)
                if self.scan_extras
                else None
            )
            self.finished_scan.emit(self.generation, core_dir, items, rmp_files, ac_gps)
        except Exception as exc:
            logger.exception("RemapScanWorker failed")
            self.error_occurred.emit(self.generation, str(exc))


class _AutoconfigUpdateWorker(QThread):
    finished_update = pyqtSignal(int, object, str)  # written_count, drivers_tuple, error_msg

    def __init__(self, retroarch_dir: Path, platform_id: str, parent=None) -> None:
        super().__init__(parent)
        self.retroarch_dir = retroarch_dir
        self.platform_id = platform_id

    def run(self) -> None:
        try:
            count, drivers = update_autoconfig_from_libretro(
                self.retroarch_dir, self.platform_id
            )
            self.finished_update.emit(count, drivers, "")
        except Exception as exc:
            logger.exception("AutoconfigUpdateWorker failed")
            self.finished_update.emit(0, (), str(exc))


class _BulkSaveRemapWorker(QThread):
    finished_save = pyqtSignal(int, object, str)  # gen, written_count, error_msg

    def __init__(
        self,
        generation: int,
        data: dict[str, str],
        remaps_dir: Path,
        core_targets: dict[str, list[str]],
        history_label: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.data = dict(data)
        self.remaps_dir = remaps_dir
        self.core_targets = {k: list(v) for k, v in core_targets.items()}
        self.history_label = history_label

    def run(self) -> None:
        try:
            affected = [
                self.remaps_dir / c / f"{s}.rmp"
                for c, stems in self.core_targets.items()
                for s in stems
                if is_safe_filename_stem(c) and is_safe_filename_stem(s)
            ]
            total_written = 0
            if affected and self.history_label:
                with _history().capture(self.history_label, affected):
                    for core_dir, stems in self.core_targets.items():
                        written = save_remap_to_stems(self.data, self.remaps_dir, core_dir, stems)
                        total_written += len(written)
            else:
                for core_dir, stems in self.core_targets.items():
                    written = save_remap_to_stems(self.data, self.remaps_dir, core_dir, stems)
                    total_written += len(written)
            self.finished_save.emit(self.generation, total_written, "")
        except Exception as exc:
            logger.exception("BulkSaveRemapWorker failed")
            self.finished_save.emit(self.generation, 0, str(exc))


class RemapPanel(QWidget):
    """Steam-Input style control remap studio: physical gamepad -> emulated console buttons."""

    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        self._playlists: list[PlaylistInfo] = []
        self._playlists_by_name: dict[str, PlaylistInfo] = {}
        self._items: list[RemapGameStatus] = []
        # Entries: ("core", core_dir) | ("content_dir", dir_name) | ("game", RemapGameStatus)
        self._row_entries: list[tuple[str, object]] = []
        self._detected_core_dir: str = ""
        self._playlist_content_dir: str = ""
        self._scan_gen: int = 0
        self._save_gen: int = 0
        self._scan_worker: _RemapScanWorker | None = None
        self._save_worker: _BulkSaveRemapWorker | None = None
        self._autoconfig_worker: _AutoconfigUpdateWorker | None = None
        self._pending_scan: bool = False
        self._has_loaded: bool = False

        self._active_player: int = 1
        self._selected_slot: str = ""
        self._full_data: dict[str, str] = {}
        self._editor_target_path: Path | None = None
        self._dirty: bool = False
        self._guarding_dirty: bool = False
        self._editing_scope: str = "core"
        self._editing_core_dir: str = ""
        self._editing_content_dir: str = ""
        self._editing_games: list[RemapGameStatus] = []
        self._last_selected_rows: list[int] = []
        self._last_playlist_idx: int = -1
        self._last_core_idx: int = 0
        self._ui_mode: str = (config.ui_mode or "pro").strip().lower()
        self._physical_override: str = self.config.get_remap_gamepad()
        self._physical_gamepad: PhysicalGamepad = get_physical_gamepad("xbox")
        self._emulated_profile: ControllerProfile = get_controller_profile("retropad")
        self._rmp_templates: list[RemapFileEntry] = []
        self._autoconfig_gamepads: dict[str, PhysicalGamepad] = {}
        self._extras_dir: str = ""

        self._player_btns: dict[int, QPushButton] = {}

        self._build_ui()
        self.retranslate_ui()
        self.apply_ui_mode(self._ui_mode)
        self._update_controls_enabled()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        # Row 1: Context (Playlist + Core + My Physical Gamepad + Open folder + Refresh)
        top_row = QHBoxLayout()
        self.lbl_playlist = QLabel()
        top_row.addWidget(self.lbl_playlist)
        self.playlist_combo = SearchableComboBox()
        self.playlist_combo.setMinimumWidth(210)
        self.playlist_combo.setMaximumWidth(340)
        self.playlist_combo.setMaxVisibleItems(16)
        self.playlist_combo.currentIndexChanged.connect(self._on_playlist_changed)
        top_row.addWidget(self.playlist_combo)

        self.lbl_core = QLabel()
        top_row.addWidget(self.lbl_core)
        self.core_combo = SearchableComboBox()
        self.core_combo.setMinimumWidth(150)
        self.core_combo.setMaximumWidth(230)
        self.core_combo.currentIndexChanged.connect(self._on_core_changed)
        top_row.addWidget(self.core_combo)

        self.lbl_gamepad = QLabel()
        top_row.addWidget(self.lbl_gamepad)
        self.gamepad_combo = SearchableComboBox()
        self.gamepad_combo.setMinimumWidth(185)
        self.gamepad_combo.setMaximumWidth(260)
        self.gamepad_combo.currentIndexChanged.connect(self._on_physical_gamepad_changed)
        top_row.addWidget(self.gamepad_combo)

        top_row.addStretch(1)

        self.btn_update_autoconfig = QPushButton()
        self.btn_update_autoconfig.setIcon(fa_icon("cloud-arrow-down", "accent"))
        self.btn_update_autoconfig.clicked.connect(self._on_update_autoconfig)
        top_row.addWidget(self.btn_update_autoconfig)

        self.btn_open_dir = QPushButton()
        self.btn_open_dir.setIcon(fa_icon("folder-open", "folder"))
        self.btn_open_dir.clicked.connect(self._open_remaps_dir)
        top_row.addWidget(self.btn_open_dir)

        self.btn_refresh = QPushButton()
        self.btn_refresh.setIcon(fa_icon("arrows-rotate", "primary"))
        self.btn_refresh.clicked.connect(self.refresh_remaps)
        top_row.addWidget(self.btn_refresh)
        root.addLayout(top_row)

        # Main horizontal splitter (compact left target list : generous right controller canvas)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left pane: Pinned ★ Platform row + Playlist games
        left = QWidget()
        left.setMinimumWidth(360)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)

        filter_row = QHBoxLayout()
        self.lbl_search = QLabel()
        filter_row.addWidget(self.lbl_search)
        self.search_edit = QLineEdit()
        self.search_edit.textChanged.connect(self._rebuild_table)
        filter_row.addWidget(self.search_edit, 1)

        self.lbl_filter = QLabel()
        filter_row.addWidget(self.lbl_filter)
        self.filter_combo = SearchableComboBox()
        self.filter_combo.setMinimumWidth(125)
        self.filter_combo.currentIndexChanged.connect(self._rebuild_table)
        filter_row.addWidget(self.filter_combo)
        lv.addLayout(filter_row)

        self.table = QTableWidget(0, 2)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.table,
            [310, 120],
            on_sort=lambda perm: reorder_list_inplace(self._row_entries, perm),
        )
        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        lv.addWidget(self.table, 1)

        self.counts_lbl = QLabel()
        self.counts_lbl.setStyleSheet("color: #aaa;")
        lv.addWidget(self.counts_lbl)

        self.splitter.addWidget(left)

        # Right pane: Steam-Input style Interactive Controller Editor
        self.editor_box = QGroupBox()
        rv = QVBoxLayout(self.editor_box)

        self.lbl_target = QLabel()
        self.lbl_target.setWordWrap(True)
        rv.addWidget(self.lbl_target)

        # Player Tabs (P1..P4) + Quick Preset Row
        player_preset_row = QHBoxLayout()
        self.lbl_player = QLabel()
        player_preset_row.addWidget(self.lbl_player)

        self._player_group = QButtonGroup(self)
        self._player_group.setExclusive(True)
        for p_num in range(1, MAX_PLAYERS + 1):
            p_btn = QPushButton(f"P{p_num}")
            p_btn.setCheckable(True)
            p_btn.setMinimumWidth(44)
            p_btn.setChecked(p_num == 1)
            p_btn.clicked.connect(lambda _c=False, n=p_num: self._set_active_player(n))
            self._player_group.addButton(p_btn)
            self._player_btns[p_num] = p_btn
            player_preset_row.addWidget(p_btn)

        self.btn_copy_player = QPushButton()
        self.btn_copy_player.setIcon(fa_icon("clone", "primary"))
        self.btn_copy_player.clicked.connect(self._on_copy_player_menu)
        player_preset_row.addWidget(self.btn_copy_player)

        player_preset_row.addSpacing(12)
        self.lbl_preset = QLabel()
        player_preset_row.addWidget(self.lbl_preset)
        self.preset_combo = SearchableComboBox()
        self.preset_combo.setMinimumWidth(200)
        self.preset_combo.setMaximumWidth(310)
        player_preset_row.addWidget(self.preset_combo)

        self.btn_apply_preset = QPushButton()
        self.btn_apply_preset.setIcon(fa_icon("wand-magic-sparkles", "accent"))
        self.btn_apply_preset.clicked.connect(self._on_load_preset)
        player_preset_row.addWidget(self.btn_apply_preset)
        player_preset_row.addStretch(1)
        rv.addLayout(player_preset_row)

        # Interactive SVG/PNG Controller + Callout Diagram
        self.diagram = ControllerDiagramWidget(self)
        self.diagram.button_selected.connect(self._on_diagram_button_selected)
        self.diagram.button_remapped.connect(self._on_diagram_button_remapped)
        self.diagram.analog_mode_changed.connect(self._on_analog_changed)
        rv.addWidget(self.diagram, 1)

        # Analog-to-D-Pad + Device Type & Mapped Port row (RetroArch Quick Menu -> Controls -> Port N)
        port_row = QHBoxLayout()
        self.lbl_analog_mode = QLabel()
        port_row.addWidget(self.lbl_analog_mode)
        self.analog_mode_combo = SearchableComboBox()
        self.analog_mode_combo.setMinimumWidth(165)
        self.analog_mode_combo.setMaximumWidth(235)
        self.analog_mode_combo.currentIndexChanged.connect(
            lambda _i: self._on_analog_changed(str(self.analog_mode_combo.currentData() or "0"))
        )
        port_row.addWidget(self.analog_mode_combo)

        port_row.addSpacing(10)
        self.lbl_device_type = QLabel()
        port_row.addWidget(self.lbl_device_type)
        self.device_type_combo = SearchableComboBox()
        self.device_type_combo.setMinimumWidth(190)
        self.device_type_combo.setMaximumWidth(270)
        self.device_type_combo.currentIndexChanged.connect(self._on_device_type_changed)
        port_row.addWidget(self.device_type_combo)

        port_row.addSpacing(12)
        self.lbl_mapped_port = QLabel()
        port_row.addWidget(self.lbl_mapped_port)
        self.mapped_port_combo = SearchableComboBox()
        self.mapped_port_combo.setMinimumWidth(135)
        self.mapped_port_combo.setMaximumWidth(190)
        self.mapped_port_combo.currentIndexChanged.connect(self._on_mapped_port_changed)
        port_row.addWidget(self.mapped_port_combo)

        port_row.addSpacing(12)
        self.lbl_gun_input = QLabel()
        port_row.addWidget(self.lbl_gun_input)
        self.gun_input_combo = SearchableComboBox()
        self.gun_input_combo.setMinimumWidth(175)
        self.gun_input_combo.setMaximumWidth(250)
        self.gun_input_combo.currentIndexChanged.connect(self._on_gun_input_changed)
        port_row.addWidget(self.gun_input_combo)
        self.lbl_gun_input.setVisible(False)
        self.gun_input_combo.setVisible(False)

        port_row.addStretch(1)
        rv.addLayout(port_row)

        # Contextual hint for Light Gun / Mouse (Port 2 reminder, PC mouse vs Vita/Switch touchscreen)
        self.lbl_device_hint = QLabel()
        self.lbl_device_hint.setWordWrap(True)
        self.lbl_device_hint.setStyleSheet("font-size: 11.5px; color: #8ab4f8;")
        self.lbl_device_hint.setVisible(False)
        rv.addWidget(self.lbl_device_hint)

        # Active overrides summary across ALL players
        self.lbl_summary = QLabel()
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setStyleSheet("font-size: 12px;")
        rv.addWidget(self.lbl_summary)

        # Single unified bottom action bar
        ed_btns = QHBoxLayout()
        self.btn_save_target = QPushButton()
        self.btn_save_target.setIcon(fa_icon("floppy-disk", "success"))
        self.btn_save_target.clicked.connect(self._on_save_current_target)
        ed_btns.addWidget(self.btn_save_target)

        self.btn_reset_editor = QPushButton()
        self.btn_reset_editor.setIcon(fa_icon("rotate-left", "warning"))
        self.btn_reset_editor.clicked.connect(self._on_reset_editor)
        ed_btns.addWidget(self.btn_reset_editor)

        self.btn_delete_target = QPushButton()
        self.btn_delete_target.setIcon(fa_icon("trash", "danger"))
        self.btn_delete_target.clicked.connect(self._on_delete_current_target)
        ed_btns.addWidget(self.btn_delete_target)

        ed_btns.addStretch(1)

        self.btn_apply_all_games = QPushButton()
        self.btn_apply_all_games.setIcon(fa_icon("copy", "accent"))
        self.btn_apply_all_games.clicked.connect(self._on_apply_to_all_games)
        ed_btns.addWidget(self.btn_apply_all_games)

        self.btn_edit_raw = QPushButton()
        self.btn_edit_raw.setIcon(fa_icon("pen-to-square", "primary"))
        self.btn_edit_raw.clicked.connect(self._on_edit_raw)
        ed_btns.addWidget(self.btn_edit_raw)
        rv.addLayout(ed_btns)

        self.splitter.addWidget(self.editor_box)
        self.splitter.setStretchFactor(0, 4)
        self.splitter.setStretchFactor(1, 6)
        self.splitter.setSizes([450, 880])
        root.addWidget(self.splitter, 1)

        self.status_lbl = QLabel()
        root.addWidget(self.status_lbl)

    # ------------------------------------------------------------------
    # i18n & UI Mode
    # ------------------------------------------------------------------

    def _active_device_platform_id(self) -> str:
        active = (self.config.active_profile or "").strip()
        for prof in self.config.device_profiles:
            if prof.get("name") == active:
                return str(prof.get("platform", "") or "")
        return ""

    def _populate_static_combos(self) -> None:
        # Filter combo
        prev_filter = self.filter_combo.currentData() or "all"
        self.filter_combo.blockSignals(True)
        self.filter_combo.clear()
        self.filter_combo.addItem(tr("Все игры"), "all")
        self.filter_combo.addItem(tr("С ремапом игры"), "game")
        self.filter_combo.addItem(tr("С ремапом папки"), "content_dir")
        self.filter_combo.addItem(tr("С ремапом ядра"), "core")
        self.filter_combo.addItem(tr("По умолчанию"), "default")
        f_idx = self.filter_combo.findData(prev_filter)
        self.filter_combo.setCurrentIndex(f_idx if f_idx >= 0 else 0)
        self.filter_combo.blockSignals(False)

        # Physical gamepad selector (auto + built-in + RetroArch autoconfig/*.cfg)
        saved_gp = self._physical_override
        auto_gp = get_physical_gamepad(get_physical_profile_id(self._active_device_platform_id()))
        self.gamepad_combo.blockSignals(True)
        self.gamepad_combo.clear()
        self.gamepad_combo.addItem(
            tr("Авто ({name})", name=auto_gp.display_name.split(" (")[0]),
            "",
        )
        for gid, gp in PHYSICAL_GAMEPADS.items():
            self.gamepad_combo.addItem(gp.display_name, gid)
        for gid, gp in self._autoconfig_gamepads.items():
            self.gamepad_combo.addItem(gp.display_name, gid)
            if gp.source_path:
                self.gamepad_combo.setItemData(
                    self.gamepad_combo.count() - 1,
                    gp.source_path,
                    Qt.ItemDataRole.ToolTipRole,
                )
        g_idx = self.gamepad_combo.findData(saved_gp)
        self.gamepad_combo.setCurrentIndex(g_idx if g_idx >= 0 else 0)
        self.gamepad_combo.blockSignals(False)

        self._rebuild_preset_combo()

    def _rebuild_preset_combo(self) -> None:
        prev_preset = self.preset_combo.currentData()
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        for preset_id, _mapping in get_presets_for_profile(self._emulated_profile.profile_id):
            self.preset_combo.addItem(_preset_label(preset_id), f"preset:{preset_id}")
        for entry in self._rmp_templates:
            tag = "★ " if entry.is_core_remap else ""
            self.preset_combo.addItem(
                f"📄 [{entry.core_dir}] {tag}{entry.name}.rmp",
                f"file:{entry.file_path}",
            )
        idx = self.preset_combo.findData(prev_preset)
        self.preset_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.preset_combo.blockSignals(False)

    def retranslate_ui(self) -> None:
        self.lbl_playlist.setText(tr("Плейлист:"))
        self.lbl_core.setText(tr("Ядро:"))
        self.lbl_gamepad.setText(tr("Мой геймпад:"))
        self.btn_update_autoconfig.setText(tr("Обновить autoconfig"))
        self.btn_update_autoconfig.setToolTip(
            tr("Скачать свежие профили геймпадов с libretro только для драйверов текущей платформы")
        )
        self.btn_open_dir.setText(tr("Папка remaps"))
        self.btn_refresh.setText(tr("Обновить"))

        self.lbl_search.setText(tr("Поиск:"))
        self.search_edit.setPlaceholderText(tr("Поиск игры..."))
        self.lbl_filter.setText(tr("Фильтр:"))
        self.table.setHorizontalHeaderLabels([tr("Цель / Игра"), tr("Статус")])

        self.editor_box.setTitle(tr("Настройка управления"))
        self.lbl_player.setText(tr("Игрок:"))
        self.btn_copy_player.setText(tr("Копировать..."))
        self.btn_copy_player.setToolTip(
            tr("Скопировать раскладку текущего игрока другим игрокам")
        )
        self.lbl_preset.setText(tr("Пресет:"))
        self.btn_apply_preset.setText(tr("Подставить"))
        self.lbl_analog_mode.setText(tr("Стик → D-Pad:"))
        self._rebuild_analog_mode_combo()
        self.lbl_device_type.setText(tr("Тип контроллера:"))
        self.lbl_mapped_port.setText(tr("Порт игрока:"))
        self.lbl_gun_input.setText(tr("Прицеливание:"))
        self.gun_input_combo.setToolTip(
            tr("Записывается в файл опций ядра (.opt) — переключает мышь и тачскрин (Vita / Switch)")
        )

        self.btn_save_target.setText(tr("Сохранить ремап"))
        self.btn_reset_editor.setText(tr("Сбросить"))
        self.btn_delete_target.setText(tr("Удалить ремап"))
        self.btn_apply_all_games.setText(tr("Записать для всех игр"))
        self.btn_apply_all_games.setToolTip(
            tr("Создать или перезаписать персональный .rmp для каждой игры текущего плейлиста")
        )
        self.btn_edit_raw.setText(tr("Текст .rmp..."))

        self._populate_static_combos()
        self._update_profiles()
        self._rebuild_counts_label()
        sm = self.table.selectionModel()
        self._last_selected_rows = (
            sorted({idx.row() for idx in sm.selectedRows()}) if sm is not None else []
        )
        if not self._has_loaded:
            self.status_lbl.setText(tr("Готово"))

    def apply_ui_mode(self, mode: str) -> None:
        self._ui_mode = (mode or "pro").strip().lower()
        is_pro = self._ui_mode == "pro"
        self.lbl_core.setVisible(is_pro)
        self.core_combo.setVisible(is_pro)
        self.btn_open_dir.setVisible(is_pro)
        self.btn_update_autoconfig.setVisible(is_pro)
        self.lbl_filter.setVisible(is_pro)
        self.filter_combo.setVisible(is_pro)
        self.lbl_device_type.setVisible(is_pro)
        self.device_type_combo.setVisible(is_pro)
        self.lbl_mapped_port.setVisible(is_pro)
        self.mapped_port_combo.setVisible(is_pro)
        self.btn_edit_raw.setVisible(is_pro)
        self.btn_apply_all_games.setVisible(is_pro)
        if not is_pro and self.filter_combo.currentIndex() != 0:
            self.filter_combo.blockSignals(True)
            self.filter_combo.setCurrentIndex(0)
            self.filter_combo.blockSignals(False)
        dev_val = str(self._full_data.get(player_device_type_key(self._active_player), "")).strip()
        self._sync_device_hint_and_gun_input(dev_val)
        if self._row_entries or self._items:
            was_cd = self._selected_scope_kind() == "content_dir"
            self._rebuild_table()
            if was_cd and not is_pro:
                self._load_editor_from_selection()
                self._update_controls_enabled()

    # ------------------------------------------------------------------
    # Playlists / Core / Physical & Emulated Profiles
    # ------------------------------------------------------------------

    def set_playlists(self, playlists: list[PlaylistInfo]) -> None:
        self._playlists = [p for p in playlists if p.name.casefold() != "applications"]
        self._playlists_by_name = {p.name: p for p in self._playlists}
        prev = str(self.playlist_combo.currentData() or "")
        self.playlist_combo.blockSignals(True)
        self.playlist_combo.clear()
        for pl in self._playlists:
            self.playlist_combo.addItem(f"{pl.name} ({len(pl.games)})", pl.name)
        idx = self.playlist_combo.findData(prev)
        if idx >= 0:
            self.playlist_combo.setCurrentIndex(idx)
        self._last_playlist_idx = self.playlist_combo.currentIndex()
        self.playlist_combo.blockSignals(False)
        self._has_loaded = False
        self._refresh_core_combo_items("")
        self._populate_static_combos()
        self._update_profiles()
        if self.isVisible():
            self.ensure_loaded()

    def _refresh_core_combo_items(self, detected_core: str) -> None:
        prev = str(self.core_combo.currentData() or "")
        ra_cores: list[str] = []
        if self.config.is_valid_retroarch_dir():
            ra_cores = list_config_core_dirs(Path(self.config.retroarch_dir))
        names = set(ra_cores)
        if detected_core:
            names.add(detected_core)
        sorted_cores = sorted(names, key=str.casefold)

        self.core_combo.blockSignals(True)
        self.core_combo.clear()
        auto_label = (
            tr("Авто ({core})", core=detected_core)
            if detected_core
            else tr("Авто (по плейлисту)")
        )
        self.core_combo.addItem(auto_label, "")
        for c in sorted_cores:
            self.core_combo.addItem(c, c)
        idx = self.core_combo.findData(prev)
        self.core_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._last_core_idx = self.core_combo.currentIndex()
        self.core_combo.blockSignals(False)

    def _update_profiles(self) -> None:
        phys_id = self._physical_override or get_physical_profile_id(self._active_device_platform_id())
        if phys_id in self._autoconfig_gamepads:
            self._physical_gamepad = self._autoconfig_gamepads[phys_id]
        else:
            self._physical_gamepad = get_physical_gamepad(phys_id)
        if self._physical_gamepad.source_path:
            self.gamepad_combo.setToolTip(
                tr("Файл autoconfig: {path}", path=self._physical_gamepad.source_path)
            )
        else:
            self.gamepad_combo.setToolTip("")

        pl = self._current_playlist()
        pl_name = pl.name if pl is not None else ""
        emu_id = detect_controller_profile_id(pl_name, self._active_core_dir())
        self._emulated_profile = get_controller_profile(emu_id)
        self._rebuild_preset_combo()
        self._sync_editor_widgets()

    def _on_physical_gamepad_changed(self) -> None:
        self._physical_override = str(self.gamepad_combo.currentData() or "").strip().lower()
        self.config.set_remap_gamepad(self._physical_override)
        try:
            self.config.save()
        except OSError as exc:
            logger.warning("Failed to save remap_gamepad: %s", exc)
        self._update_profiles()

    def ensure_loaded(self) -> None:
        if not self._has_loaded and self.config.is_valid_retroarch_dir() and self._playlists:
            self.refresh_remaps()

    def reset_for_new_dir(self, refresh_if_visible: bool = False) -> None:
        self._scan_gen += 1
        self._has_loaded = False
        self._pending_scan = False
        self._items = []
        self._row_entries = []
        self._detected_core_dir = ""
        self._editor_target_path = None
        self._full_data = {}
        self._dirty = False
        self._physical_override = self.config.get_remap_gamepad()
        self._rmp_templates = []
        self._autoconfig_gamepads = {}
        self._extras_dir = ""
        self.table.setRowCount(0)
        self._refresh_core_combo_items("")
        self._populate_static_combos()
        self._update_profiles()
        self._rebuild_counts_label()
        sm = self.table.selectionModel()
        self._last_selected_rows = (
            sorted({idx.row() for idx in sm.selectedRows()}) if sm is not None else []
        )
        self._update_controls_enabled()
        if refresh_if_visible and self.config.is_valid_retroarch_dir() and self._playlists:
            self.refresh_remaps()

    def _current_playlist(self) -> PlaylistInfo | None:
        name = str(self.playlist_combo.currentData() or "")
        return self._playlists_by_name.get(name)

    def _active_core_dir(self) -> str:
        override = str(self.core_combo.currentData() or "").strip()
        return override or self._detected_core_dir

    def _on_playlist_changed(self) -> None:
        if self._guarding_dirty:
            return
        if self._confirm_discard_or_save_dirty() == "cancel":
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
        self.core_combo.blockSignals(True)
        self.core_combo.setCurrentIndex(0)
        self._last_core_idx = 0
        self.core_combo.blockSignals(False)
        self._has_loaded = False
        self.refresh_remaps()

    def _on_core_changed(self) -> None:
        if self._guarding_dirty:
            return
        if self._confirm_discard_or_save_dirty() == "cancel":
            self._guarding_dirty = True
            try:
                self.core_combo.blockSignals(True)
                if 0 <= self._last_core_idx < self.core_combo.count():
                    self.core_combo.setCurrentIndex(self._last_core_idx)
                self.core_combo.blockSignals(False)
            finally:
                self._guarding_dirty = False
            return
        self._last_core_idx = self.core_combo.currentIndex()
        self._has_loaded = False
        self.refresh_remaps()

    # ------------------------------------------------------------------
    # Scanning & Left Target Table (Pinned Row 0 = Entire Platform)
    # ------------------------------------------------------------------

    def refresh_remaps(self) -> None:
        self._update_controls_enabled()
        pl = self._current_playlist()
        if not self.config.is_valid_retroarch_dir() or pl is None:
            self._items = []
            self._row_entries = []
            self.table.setRowCount(0)
            self._rebuild_counts_label()
            self._last_selected_rows = []
            self._update_profiles()
            return
        if self._scan_worker is not None:
            self._pending_scan = True
            return
        self._has_loaded = True
        self._pending_scan = False
        self._scan_gen += 1
        gen = self._scan_gen
        core_override = str(self.core_combo.currentData() or "").strip()
        ra_dir = Path(self.config.retroarch_dir)
        scan_extras = str(ra_dir) != self._extras_dir
        self.status_lbl.setText(tr("Сканирование ремапов..."))
        worker = _RemapScanWorker(
            gen,
            ra_dir,
            pl,
            core_override,
            scan_extras=scan_extras,
            platform_id=self._active_device_platform_id(),
            parent=self,
        )
        worker.finished_scan.connect(self._on_scan_finished)
        worker.error_occurred.connect(self._on_scan_error)
        worker.finished.connect(self._on_scan_worker_done)
        self._scan_worker = worker
        worker.start()

    def _on_scan_worker_done(self) -> None:
        if self._scan_worker is not None:
            self._scan_worker.deleteLater()
            self._scan_worker = None
        if self._pending_scan:
            self.refresh_remaps()

    def _on_scan_error(self, gen: int, message: str) -> None:
        if gen == self._scan_gen:
            self.status_lbl.setText(tr("Ошибка: {error}", error=message))

    def _on_scan_finished(
        self,
        gen: int,
        core_dir: str,
        items: object,
        rmp_files: object = None,
        ac_gps: object = None,
    ) -> None:
        if gen != self._scan_gen:
            return
        self._detected_core_dir = core_dir
        self._refresh_core_combo_items(core_dir)
        self._items = list(items) if isinstance(items, list) else []
        pl = self._current_playlist()
        self._playlist_content_dir = (
            detect_playlist_content_dir(pl, core_dir) if pl is not None else ""
        )
        if isinstance(rmp_files, list):
            self._rmp_templates = rmp_files
        if isinstance(ac_gps, list):
            self._autoconfig_gamepads = {gp.gamepad_id: gp for gp in ac_gps}
            self._extras_dir = str(Path(self.config.retroarch_dir))
            self._populate_static_combos()
        self._update_profiles()
        self._rebuild_table()
        self._load_editor_from_selection()
        self._update_controls_enabled()
        self.status_lbl.setText(
            tr("Готово: игр {count}, ядро {core}", count=len(self._items), core=core_dir or "—")
        )

    def _selected_entries(self) -> list[tuple[str, object]]:
        sm = self.table.selectionModel()
        if sm is None:
            return []
        rows = sorted({idx.row() for idx in sm.selectedRows()})
        return [self._row_entries[r] for r in rows if 0 <= r < len(self._row_entries)]

    def _selected_scope_kind(self) -> str:
        entries = self._selected_entries()
        if not entries or any(k == "core" for k, _v in entries):
            return "core"
        if any(k == "content_dir" for k, _v in entries):
            return "content_dir"
        return "game"

    def _is_platform_row_selected(self) -> bool:
        return self._selected_scope_kind() == "core"

    def _selected_games(self) -> list[RemapGameStatus]:
        return [v for k, v in self._selected_entries() if k == "game" and isinstance(v, RemapGameStatus)]

    def _rebuild_table(self) -> None:
        prev_entries = self._selected_entries()
        prev_was_core = any(k == "core" for k, _v in prev_entries)
        prev_was_cd = any(k == "content_dir" for k, _v in prev_entries)
        prev_game_keys = {
            (v.core_dir, v.rom_stem)
            for k, v in prev_entries
            if k == "game" and isinstance(v, RemapGameStatus)
        }

        q = self.search_edit.text().strip().casefold()
        flt = str(self.filter_combo.currentData() or "all")

        vis_games: list[RemapGameStatus] = []
        for it in self._items:
            if q and q not in it.label.casefold() and q not in it.rom_stem.casefold():
                continue
            if flt == "game" and not it.has_game_remap:
                continue
            if flt == "content_dir" and (it.has_game_remap or not it.has_content_dir_remap):
                continue
            if flt == "core" and (it.has_game_remap or it.has_content_dir_remap or not it.has_core_remap):
                continue
            if flt == "default" and (it.has_game_remap or it.has_content_dir_remap or it.has_core_remap):
                continue
            vis_games.append(it)

        core_dir = self._active_core_dir()
        cd_name = self._playlist_content_dir
        has_core_rmp = False
        has_cd_rmp = False
        if self.config.is_valid_retroarch_dir() and core_dir:
            remaps_dir = resolve_remaps_dir(Path(self.config.retroarch_dir))
            has_core_rmp = core_remap_path(remaps_dir, core_dir).is_file()
            if cd_name:
                has_cd_rmp = content_dir_remap_path(remaps_dir, core_dir, cd_name).is_file()

        entries: list[tuple[str, object]] = []
        if core_dir:
            entries.append(("core", core_dir))
            if cd_name and self._ui_mode == "pro":
                entries.append(("content_dir", cd_name))
        for g in vis_games:
            entries.append(("game", g))
        self._row_entries = entries

        gold = QColor(235, 185, 85)
        teal = QColor(88, 206, 200)
        green = QColor(90, 200, 120)
        accent = QColor(110, 180, 250)
        muted = QColor(150, 155, 165)

        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(entries))
            reselected = False
            for r, (kind, payload) in enumerate(entries):
                if kind == "core":
                    title_it = QTableWidgetItem(tr("★ Вся платформа ({core})", core=core_dir))
                    bold_f = QFont(self.table.font())
                    bold_f.setBold(True)
                    title_it.setFont(bold_f)
                    title_it.setForeground(gold)
                    st_txt = tr("● Настроен") if has_core_rmp else tr("— Стандарт")
                    st_it = QTableWidgetItem(st_txt)
                    st_it.setForeground(gold if has_core_rmp else muted)
                    self.table.setItem(r, 0, title_it)
                    self.table.setItem(r, 1, st_it)
                    if prev_was_core:
                        self.table.selectRow(r)
                        reselected = True
                elif kind == "content_dir":
                    title_it = QTableWidgetItem(tr("📁 Папка ROM ({folder})", folder=str(payload)))
                    bold_f = QFont(self.table.font())
                    bold_f.setBold(True)
                    title_it.setFont(bold_f)
                    title_it.setForeground(teal)
                    st_txt = tr("● Настроен") if has_cd_rmp else tr("— Стандарт")
                    st_it = QTableWidgetItem(st_txt)
                    st_it.setForeground(teal if has_cd_rmp else muted)
                    self.table.setItem(r, 0, title_it)
                    self.table.setItem(r, 1, st_it)
                    if prev_was_cd:
                        self.table.selectRow(r)
                        reselected = True
                else:
                    assert isinstance(payload, RemapGameStatus)
                    name_it = QTableWidgetItem(payload.label)
                    tip = f"{payload.core_dir}"
                    if payload.summary:
                        tip += f" — {payload.summary}"
                    name_it.setToolTip(tip)
                    if payload.has_game_remap:
                        st_txt, st_col = tr("● Свой ремап"), green
                    elif payload.has_content_dir_remap:
                        st_txt, st_col = tr("↳ От папки"), teal
                    elif payload.has_core_remap:
                        st_txt, st_col = tr("↳ От ядра"), accent
                    else:
                        st_txt, st_col = tr("— Стандарт"), muted
                    st_it = QTableWidgetItem(st_txt)
                    st_it.setForeground(st_col)
                    st_it.setToolTip(tip)
                    self.table.setItem(r, 0, name_it)
                    self.table.setItem(r, 1, st_it)
                    if (payload.core_dir, payload.rom_stem) in prev_game_keys:
                        self.table.selectRow(r)
                        reselected = True
            if not reselected and entries:
                self.table.selectRow(0)
        finally:
            self.table.setUpdatesEnabled(True)
            self.table.blockSignals(False)
        self._rebuild_counts_label()
        sm = self.table.selectionModel()
        self._last_selected_rows = (
            sorted({idx.row() for idx in sm.selectedRows()}) if sm is not None else []
        )

    def _rebuild_counts_label(self) -> None:
        total = len(self._items)
        game_cnt = sum(1 for i in self._items if i.has_game_remap)
        core_cnt = sum(
            1
            for i in self._items
            if not i.has_game_remap and (i.has_content_dir_remap or i.has_core_remap)
        )
        shown_games = sum(1 for k, _v in self._row_entries if k == "game")
        self.counts_lbl.setText(
            tr(
                "Всего игр: {total} | С ремапом игры: {game} | От ядра: {core} | Показано: {shown}",
                total=total,
                game=game_cnt,
                core=core_cnt,
                shown=shown_games,
            )
        )

    # ------------------------------------------------------------------
    # Selection, Player Switching & Diagram Synchronization
    # ------------------------------------------------------------------

    def _set_active_player(self, player: int) -> None:
        self._active_player = max(1, min(MAX_PLAYERS, int(player)))
        btn = self._player_btns.get(self._active_player)
        if btn is not None and not btn.isChecked():
            btn.setChecked(True)
        self._sync_editor_widgets()

    def _on_copy_player_menu(self) -> None:
        src = self._active_player
        menu = QMenu(self)
        others = [p for p in range(1, MAX_PLAYERS + 1) if p != src]
        for dst in others:
            mark = " •" if player_has_overrides(self._full_data, dst) else ""
            act = menu.addAction(f"P{src} → P{dst}{mark}")
            act.triggered.connect(lambda _c=False, d=dst: self._copy_active_player_to([d]))
        menu.addSeparator()
        act_all = menu.addAction(tr("P{src} → Всем (P1–P{max})", src=src, max=MAX_PLAYERS))
        act_all.triggered.connect(lambda _c=False: self._copy_active_player_to(others))
        menu.exec(self.btn_copy_player.mapToGlobal(self.btn_copy_player.rect().bottomLeft()))

    def _copy_active_player_to(self, dst_players: list[int]) -> None:
        src = self._active_player
        targets = [p for p in dst_players if 1 <= p <= MAX_PLAYERS and p != src]
        if not targets:
            return
        self._full_data = copy_player_remap(self._full_data, src, targets)
        self._dirty = True
        self._sync_editor_widgets()
        tgt_str = ", ".join(f"P{p}" for p in targets)
        self.status_lbl.setText(
            tr("Раскладка P{src} скопирована в {targets} (не сохранено).", src=src, targets=tgt_str)
        )

    def _save_editing_target_sync(self) -> bool:
        """Synchronously save the previously edited target before switching away."""
        if not self.config.is_valid_retroarch_dir():
            return False
        remaps_dir = resolve_remaps_dir(Path(self.config.retroarch_dir))
        scope = self._editing_scope
        core_dir = self._editing_core_dir
        cd_name = self._editing_content_dir

        if scope == "core":
            if not core_dir or not is_safe_filename_stem(core_dir):
                return False
            if not self._full_data:
                c_path = core_remap_path(remaps_dir, core_dir)
                if c_path.is_file():
                    with _history().capture(tr("Удаление ремапа ядра"), [c_path]):
                        delete_remap_files([c_path], remaps_dir)
                self._dirty = False
                return True
            core_targets = {core_dir: [core_dir]}
        elif scope == "content_dir":
            if not core_dir or not cd_name or not is_safe_filename_stem(cd_name):
                return False
            if not self._full_data:
                cd_path = content_dir_remap_path(remaps_dir, core_dir, cd_name)
                if cd_path.is_file():
                    with _history().capture(tr("Удаление ремапа папки"), [cd_path]):
                        delete_remap_files([cd_path], remaps_dir)
                self._dirty = False
                return True
            core_targets = {core_dir: [cd_name]}
        else:
            games = list(self._editing_games)
            if not games or not self._full_data:
                return False
            core_targets = {}
            for it in games:
                core_targets.setdefault(it.core_dir, []).append(it.rom_stem)

        target_paths = [
            remaps_dir / c_dir / f"{stem}.rmp"
            for c_dir, stems in core_targets.items()
            for stem in stems
        ]
        try:
            with _history().capture(tr("Сохранение ремапов управления"), target_paths):
                for c_dir, stems in core_targets.items():
                    save_remap_to_stems(self._full_data, remaps_dir, c_dir, stems)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка сохранения"), str(exc))
            return False
        self._dirty = False
        return True

    def _confirm_discard_or_save_dirty(self) -> str:
        """Ask user whether to save/discard unsaved changes before switching target.

        Returns 'proceed', 'saved', or 'cancel'.
        """
        if not self._dirty:
            return "proceed"
        choice = QMessageBox.question(
            self,
            tr("Несохранённые изменения"),
            tr("В текущем ремапе есть несохранённые изменения. Сохранить их перед переходом?"),
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if choice == QMessageBox.StandardButton.Cancel:
            return "cancel"
        if choice == QMessageBox.StandardButton.Save:
            return "saved" if self._save_editing_target_sync() else "cancel"
        self._dirty = False
        return "proceed"

    def _restore_table_selection(self, rows: list[int]) -> None:
        self.table.blockSignals(True)
        try:
            self.table.clearSelection()
            for r in rows:
                if 0 <= r < self.table.rowCount():
                    self.table.selectRow(r)
        finally:
            self.table.blockSignals(False)

    def _on_table_selection_changed(self) -> None:
        if self._guarding_dirty:
            return
        res = self._confirm_discard_or_save_dirty()
        if res == "cancel":
            self._guarding_dirty = True
            try:
                self._restore_table_selection(self._last_selected_rows)
            finally:
                self._guarding_dirty = False
            return
        sm = self.table.selectionModel()
        self._last_selected_rows = (
            sorted({idx.row() for idx in sm.selectedRows()}) if sm is not None else []
        )
        self._load_editor_from_selection()
        self._update_controls_enabled()
        if res == "saved":
            self.refresh_remaps()

    @staticmethod
    def _safe_parse(path: Path) -> dict[str, str]:
        try:
            return parse_rmp(path)
        except OSError:
            return {}

    def _load_editor_from_selection(self) -> None:
        scope = self._selected_scope_kind()
        core_dir = self._active_core_dir()
        self._editing_scope = scope
        self._editing_core_dir = core_dir
        self._editing_content_dir = self._playlist_content_dir
        self._editing_games = self._selected_games() if scope == "game" else []
        if scope == "core":
            if self.config.is_valid_retroarch_dir() and core_dir:
                c_path = core_remap_path(resolve_remaps_dir(Path(self.config.retroarch_dir)), core_dir)
                self._editor_target_path = c_path
                self._full_data = self._safe_parse(c_path) if c_path.is_file() else {}
            else:
                self._editor_target_path = None
                self._full_data = {}
        elif scope == "content_dir":
            cd_name = self._playlist_content_dir
            if self.config.is_valid_retroarch_dir() and core_dir and cd_name:
                cd_path = content_dir_remap_path(
                    resolve_remaps_dir(Path(self.config.retroarch_dir)), core_dir, cd_name
                )
                self._editor_target_path = cd_path
                self._full_data = self._safe_parse(cd_path) if cd_path.is_file() else {}
            else:
                self._editor_target_path = None
                self._full_data = {}
        else:
            games = self._selected_games()
            if len(games) == 1:
                it = games[0]
                self._editor_target_path = it.game_rmp_path
                if it.has_game_remap:
                    self._full_data = self._safe_parse(it.game_rmp_path)
                elif it.has_content_dir_remap and it.content_dir_rmp_path is not None:
                    self._full_data = self._safe_parse(it.content_dir_rmp_path)
                elif it.has_core_remap:
                    self._full_data = self._safe_parse(it.core_rmp_path)
                else:
                    self._full_data = {}
            else:
                self._editor_target_path = None
        self._dirty = False
        self._sync_editor_widgets()

    def _current_player_overrides(self) -> dict[str, str]:
        return get_player_overrides(self._full_data, self._active_player)

    def _sync_editor_widgets(self) -> None:
        for p_num, p_btn in self._player_btns.items():
            has_ov = player_has_overrides(self._full_data, p_num)
            p_btn.setText(f"P{p_num} •" if has_ov else f"P{p_num}")
            if has_ov:
                p_btn.setStyleSheet("QPushButton { color: #e6b45a; font-weight: bold; }")
            else:
                p_btn.setStyleSheet("")

        p_overrides = self._current_player_overrides()
        analog_val = str(self._full_data.get(player_analog_key(self._active_player), "0")).strip()
        dev_val = str(self._full_data.get(player_device_type_key(self._active_player), "")).strip()
        effective_emulated = resolve_emulated_profile_for_device(
            self._emulated_profile, dev_val, self._active_core_dir()
        )
        self.diagram.set_state(
            effective_emulated,
            self._active_player,
            p_overrides,
            analog_mode=analog_val,
            selected_suffix=self._selected_slot,
            physical_gamepad=self._physical_gamepad,
        )

        # Sync Analog-to-D-Pad combo (visible whenever the physical gamepad has sticks)
        show_analog = self._physical_gamepad.has_sticks
        self.lbl_analog_mode.setVisible(show_analog)
        self.analog_mode_combo.setVisible(show_analog)
        if self.analog_mode_combo.count() == 0:
            self._rebuild_analog_mode_combo()
        a_idx = self.analog_mode_combo.findData(analog_val if analog_val in ("0", "1", "2", "3") else "0")
        target_a_idx = a_idx if a_idx >= 0 else 0
        if self.analog_mode_combo.currentIndex() != target_a_idx:
            self.analog_mode_combo.blockSignals(True)
            self.analog_mode_combo.setCurrentIndex(target_a_idx)
            self.analog_mode_combo.blockSignals(False)

        # Sync Device Type combo for active player (avoid .clear() if items are unchanged)
        expected_devs = get_device_types_for_profile(
            self._emulated_profile.profile_id, self._active_core_dir()
        )
        if dev_val and all(did != dev_val for did, _dlbl in expected_devs):
            expected_devs = list(expected_devs) + [(dev_val, f"Custom ({dev_val})")]
        cur_devs = [
            (str(self.device_type_combo.itemData(i) or ""), self.device_type_combo.itemText(i))
            for i in range(self.device_type_combo.count())
        ]
        self.device_type_combo.blockSignals(True)
        if cur_devs != expected_devs:
            self.device_type_combo.clear()
            for did, dlbl in expected_devs:
                self.device_type_combo.addItem(dlbl, did)
        d_idx = self.device_type_combo.findData(dev_val)
        target_d_idx = d_idx if d_idx >= 0 else 0
        if self.device_type_combo.currentIndex() != target_d_idx:
            self.device_type_combo.setCurrentIndex(target_d_idx)
        self.device_type_combo.blockSignals(False)

        # Sync Mapped Port combo for active player (update item 0 text in place, no .clear())
        port_val = str(self._full_data.get(player_remap_port_key(self._active_player), "")).strip()
        self.mapped_port_combo.blockSignals(True)
        def_port_lbl = tr("По умолчанию (P{p})", p=self._active_player)
        if self.mapped_port_combo.count() != MAX_PLAYERS + 1:
            self.mapped_port_combo.clear()
            self.mapped_port_combo.addItem(def_port_lbl, "")
            for port_i in range(MAX_PLAYERS):
                self.mapped_port_combo.addItem(tr("Порт {p}", p=port_i + 1), str(port_i))
        else:
            if self.mapped_port_combo.itemText(0) != def_port_lbl:
                self.mapped_port_combo.setItemText(0, def_port_lbl)
        p_idx = self.mapped_port_combo.findData(
            port_val if port_val and port_val != str(self._active_player - 1) else ""
        )
        target_p_idx = p_idx if p_idx >= 0 else 0
        if self.mapped_port_combo.currentIndex() != target_p_idx:
            self.mapped_port_combo.setCurrentIndex(target_p_idx)
        self.mapped_port_combo.blockSignals(False)

        self._sync_device_hint_and_gun_input(dev_val)

        summary = summarize_rmp_multilayer(
            self._full_data,
            self._emulated_profile,
            max_items=10,
            physical=self._physical_gamepad,
        )
        if summary:
            self.lbl_summary.setText(
                f"<b>{escape_html(tr('Активные изменения:'))}</b> {escape_html(summary)}"
            )
        else:
            self.lbl_summary.setText(
                f"<span style='color:#9aa0a6'>{escape_html(tr('Изменений нет — используются стандартные кнопки платформы.'))}</span>"
            )

        self._update_target_label()

    def _on_diagram_button_selected(self, slot_id: str) -> None:
        self._selected_slot = slot_id

    def _on_diagram_button_remapped(self, suffix: str, target_val: str) -> None:
        set_player_remap_key(self._full_data, self._active_player, suffix, target_val)
        self._dirty = True
        self._sync_editor_widgets()

    def _rebuild_analog_mode_combo(self) -> None:
        prev = str(self.analog_mode_combo.currentData() or "0")
        self.analog_mode_combo.blockSignals(True)
        self.analog_mode_combo.clear()
        self.analog_mode_combo.addItem(tr("Выкл."), "0")
        self.analog_mode_combo.addItem(tr("Левый стик как D-Pad"), "1")
        self.analog_mode_combo.addItem(tr("Правый стик как D-Pad"), "2")
        self.analog_mode_combo.addItem(tr("Левый стик как D-Pad (принудительно)"), "3")
        idx = self.analog_mode_combo.findData(prev)
        self.analog_mode_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.analog_mode_combo.blockSignals(False)

    def _on_analog_changed(self, mode_val: str) -> None:
        key = player_analog_key(self._active_player)
        val = str(mode_val or "").strip()
        if val and val != "0":
            self._full_data[key] = val
        else:
            self._full_data.pop(key, None)
        self._dirty = True
        self._sync_editor_widgets()

    def _on_device_type_changed(self) -> None:
        key = player_device_type_key(self._active_player)
        val = str(self.device_type_combo.currentData() or "").strip()
        if val:
            self._full_data[key] = val
        else:
            self._full_data.pop(key, None)
        self._dirty = True
        self._sync_editor_widgets()

    def _active_opt_path(self) -> Path | None:
        if not self.config.is_valid_retroarch_dir():
            return None
        ra_dir = Path(self.config.retroarch_dir)
        core_dir = self._active_core_dir()
        if not core_dir:
            return None
        scope = self._selected_scope_kind()
        if scope == "game":
            games = self._selected_games()
            if len(games) == 1:
                return resolve_core_opt_path(ra_dir, games[0].core_dir, games[0].rom_stem)
        return resolve_core_opt_path(ra_dir, core_dir)

    def _sync_device_hint_and_gun_input(self, dev_val: str) -> None:
        if self._ui_mode != "pro":
            self.lbl_gun_input.setVisible(False)
            self.gun_input_combo.setVisible(False)
            self.lbl_device_hint.setVisible(False)
            return
        core_dir = self._active_core_dir()
        kind = classify_device_kind(self._emulated_profile.profile_id, dev_val, core_dir)
        gun_opt = get_core_gun_input_option(core_dir) if kind == "lightgun" else None
        show_gun = gun_opt is not None and self.config.is_valid_retroarch_dir()

        self.lbl_gun_input.setVisible(show_gun)
        self.gun_input_combo.setVisible(show_gun)
        cur_gun_val = ""
        if show_gun and gun_opt is not None:
            opt_key, opt_items = gun_opt
            opt_path = self._active_opt_path()
            cur_gun_val = read_core_opt_value(opt_path, opt_key)
            if not cur_gun_val and opt_path is not None and self._selected_scope_kind() == "game":
                core_opt = resolve_core_opt_path(Path(self.config.retroarch_dir), core_dir)
                cur_gun_val = read_core_opt_value(core_opt, opt_key)
            cur_items = [
                (str(self.gun_input_combo.itemData(i) or ""), self.gun_input_combo.itemText(i))
                for i in range(self.gun_input_combo.count())
            ]
            self.gun_input_combo.blockSignals(True)
            if cur_items != opt_items:
                self.gun_input_combo.clear()
                for v, lbl in opt_items:
                    self.gun_input_combo.addItem(lbl, v)
            g_idx = self.gun_input_combo.findData(cur_gun_val)
            target_g_idx = g_idx if g_idx >= 0 else 0
            if self.gun_input_combo.currentIndex() != target_g_idx:
                self.gun_input_combo.setCurrentIndex(target_g_idx)
            self.gun_input_combo.blockSignals(False)

        if kind == "lightgun":
            plat = self._active_device_platform_id().lower()
            is_handheld = plat in ("vita", "switch")
            if device_prefers_port2(self._emulated_profile.profile_id, dev_val, core_dir) and self._active_player == 1:
                self.lbl_device_hint.setStyleSheet("font-size: 11.5px; color: #e6b45a;")
                self.lbl_device_hint.setText(
                    tr(
                        "ℹ Для SNES (Super Scope / Justifier) и NES (Zapper) световой пистолет обычно подключается в порт P2 — переключитесь на P2."
                    )
                )
            elif is_handheld and show_gun and "touch" not in cur_gun_val.casefold():
                self.lbl_device_hint.setStyleSheet("font-size: 11.5px; color: #e6b45a;")
                self.lbl_device_hint.setText(
                    tr(
                        "ℹ Для сенсорного экрана Switch / PS Vita выберите «Touchscreen» в поле «Прицеливание»."
                    )
                )
            else:
                self.lbl_device_hint.setStyleSheet("font-size: 11.5px; color: #8ab4f8;")
                self.lbl_device_hint.setText(
                    tr(
                        "ℹ На ПК прицеливание работает системной мышью автоматически; на Switch / PS Vita используйте режим Touchscreen в опциях ядра."
                    )
                )
            self.lbl_device_hint.setVisible(True)
        elif kind == "mouse":
            self.lbl_device_hint.setStyleSheet("font-size: 11.5px; color: #8ab4f8;")
            self.lbl_device_hint.setText(
                tr("ℹ На ПК мышь работает автоматически; на Switch / PS Vita используется сенсорный экран.")
            )
            self.lbl_device_hint.setVisible(True)
        else:
            self.lbl_device_hint.setVisible(False)

    def _on_gun_input_changed(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        gun_opt = get_core_gun_input_option(self._active_core_dir())
        if gun_opt is None:
            return
        opt_key, _items = gun_opt
        opt_path = self._active_opt_path()
        if opt_path is None:
            return
        val = str(self.gun_input_combo.currentData() or "").strip()
        try:
            with _history().capture(tr("Настройка прицеливания (.opt)"), [opt_path]):
                changed = write_core_opt_value(
                    opt_path, opt_key, val, Path(self.config.retroarch_dir)
                )
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка сохранения"), str(exc))
            return
        if changed:
            self.status_lbl.setText(
                tr("Прицеливание сохранено в {name}", name=opt_path.name)
            )
        dev_val = str(self._full_data.get(player_device_type_key(self._active_player), "")).strip()
        self._sync_device_hint_and_gun_input(dev_val)

    def _on_mapped_port_changed(self) -> None:
        key = player_remap_port_key(self._active_player)
        val = str(self.mapped_port_combo.currentData() or "").strip()
        if val and val != str(self._active_player - 1):
            self._full_data[key] = val
        else:
            self._full_data.pop(key, None)
        self._dirty = True
        self._sync_editor_widgets()

    def _update_target_label(self) -> None:
        dirty_tag = (
            f" <span style='color:#e6b45a'>({escape_html(tr('не сохранено'))})</span>"
            if self._dirty
            else ""
        )
        pl = self._current_playlist()
        pl_name = pl.name if pl is not None else "—"
        core_dir = self._active_core_dir()

        scope = self._selected_scope_kind()
        if scope == "core":
            if core_dir:
                self.lbl_target.setText(
                    f"<b>★ {escape_html(tr('Общий ремап платформы: {core}.rmp', core=core_dir))}</b> — "
                    + escape_html(tr("действует для ВСЕХ игр «{playlist}» без своего .rmp.", playlist=pl_name))
                    + dirty_tag
                )
            else:
                self.lbl_target.setText(escape_html(tr("Выберите плейлист или игру слева.")))
            return

        if scope == "content_dir":
            cd_name = self._playlist_content_dir
            self.lbl_target.setText(
                f"<b>📁 {escape_html(tr('Ремап папки ROM: {folder}.rmp', folder=cd_name))}</b> — "
                + escape_html(
                    tr("переопределяет ремап ядра только для игр из папки «{folder}».", folder=cd_name)
                )
                + dirty_tag
            )
            return

        games = self._selected_games()
        if len(games) > 1:
            self.lbl_target.setText(
                f"<b>{escape_html(tr('Выбрано игр: {n}', n=len(games)))}</b> — "
                + escape_html(tr("сохранение создаст/обновит .rmp для каждой выбранной игры."))
                + dirty_tag
            )
            return
        if len(games) == 1:
            it = games[0]
            if it.has_game_remap:
                txt = tr("Индивидуальный ремап игры: {name}", name=it.game_rmp_path.name)
            elif it.has_content_dir_remap and it.content_dir_rmp_path is not None:
                txt = tr(
                    "Игра наследует ремап папки ({folder}) — сохранение создаст отдельный .rmp для «{game}»",
                    folder=it.content_dir_rmp_path.name,
                    game=it.label,
                )
            elif it.has_core_remap:
                txt = tr(
                    "Игра наследует ремап ядра ({core}) — сохранение создаст отдельный .rmp для «{game}»",
                    core=it.core_rmp_path.name,
                    game=it.label,
                )
            else:
                txt = tr("Новый ремап для игры: {name}", name=it.label)
            self.lbl_target.setText(f"<b>{escape_html(txt)}</b>{dirty_tag}")

    def _update_controls_enabled(self) -> None:
        valid = self.config.is_valid_retroarch_dir()
        busy = self._save_worker is not None and self._save_worker.isRunning()
        has_pl = valid and self._current_playlist() is not None
        has_core = valid and bool(self._active_core_dir())
        scope = self._selected_scope_kind()
        games = self._selected_games()

        can_delete = False
        if scope == "core" and has_core:
            c_path = core_remap_path(
                resolve_remaps_dir(Path(self.config.retroarch_dir)), self._active_core_dir()
            )
            can_delete = c_path.is_file()
        elif scope == "content_dir" and has_core and self._playlist_content_dir:
            cd_path = content_dir_remap_path(
                resolve_remaps_dir(Path(self.config.retroarch_dir)),
                self._active_core_dir(),
                self._playlist_content_dir,
            )
            can_delete = cd_path.is_file()
        elif scope == "game":
            can_delete = any(g.has_game_remap for g in games)

        can_save = (
            (scope == "core" and has_core)
            or (scope == "content_dir" and has_core and bool(self._playlist_content_dir))
            or (scope == "game" and bool(games))
        )
        self.btn_open_dir.setEnabled(valid)
        self.btn_update_autoconfig.setEnabled(valid and self._autoconfig_worker is None)
        self.btn_refresh.setEnabled(has_pl and not busy)
        self.btn_save_target.setEnabled(can_save and not busy)
        self.btn_reset_editor.setEnabled(can_save and not busy)
        self.btn_delete_target.setEnabled(can_delete and not busy)
        self.btn_apply_all_games.setEnabled(has_pl and bool(self._items) and not busy)
        self.btn_edit_raw.setEnabled(
            self._editor_target_path is not None
            and self._editor_target_path.is_file()
            and not busy
        )

    # ------------------------------------------------------------------
    # Unified Save / Reset / Delete / Bulk / Raw Actions
    # ------------------------------------------------------------------

    def _on_load_preset(self) -> None:
        raw_payload = str(self.preset_combo.currentData() or "")
        if raw_payload.startswith("file:"):
            rmp_path = Path(raw_payload[5:])
            if not rmp_path.is_file():
                return
            self._full_data = self._safe_parse(rmp_path)
            self._dirty = True
            self._sync_editor_widgets()
            self.status_lbl.setText(
                tr("Загружен шаблон «{name}» (не сохранён).", name=rmp_path.name)
            )
            return

        preset_id = raw_payload[7:] if raw_payload.startswith("preset:") else raw_payload
        mapping = dict(get_presets_for_profile(self._emulated_profile.profile_id)).get(preset_id, {})
        self._full_data = apply_preset_for_player(self._full_data, self._active_player, mapping)
        self._dirty = True
        self._sync_editor_widgets()
        self.status_lbl.setText(
            tr(
                "Подставлен пресет «{name}» для P{player} (не сохранён).",
                name=_preset_label(preset_id),
                player=self._active_player,
            )
        )

    def _on_reset_editor(self) -> None:
        self._load_editor_from_selection()
        self.status_lbl.setText(tr("Несохранённые изменения сброшены."))

    def _on_save_current_target(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        scope = self._selected_scope_kind()
        if scope == "core":
            core_dir = self._active_core_dir()
            if not core_dir or not is_safe_filename_stem(core_dir):
                return
            if not self._full_data:
                if not confirm_destructive(
                    self,
                    tr("Пустой ремап"),
                    tr(
                        "Все кнопки выставлены по умолчанию. Удалить общий ремап ядра {core}.rmp?",
                        core=core_dir,
                    ),
                ):
                    return
                self._delete_paths(
                    [core_remap_path(resolve_remaps_dir(Path(self.config.retroarch_dir)), core_dir)],
                    action_label=tr("Удаление ремапа ядра"),
                )
                return
            self._save_to_paths_map({core_dir: [core_dir]}, label=f"{core_dir}.rmp")
            return

        if scope == "content_dir":
            core_dir = self._active_core_dir()
            cd_name = self._playlist_content_dir
            if not core_dir or not cd_name or not is_safe_filename_stem(cd_name):
                return
            if not self._full_data:
                if not confirm_destructive(
                    self,
                    tr("Пустой ремап"),
                    tr("Удалить ремап папки ROM {folder}.rmp?", folder=cd_name),
                ):
                    return
                self._delete_paths(
                    [
                        content_dir_remap_path(
                            resolve_remaps_dir(Path(self.config.retroarch_dir)), core_dir, cd_name
                        )
                    ],
                    action_label=tr("Удаление ремапа папки"),
                )
                return
            self._save_to_paths_map({core_dir: [cd_name]}, label=f"{cd_name}.rmp")
            return

        games = self._selected_games()
        if not games:
            return
        if not self._full_data:
            QMessageBox.information(
                self,
                tr("Пустая раскладка"),
                tr("Сначала измените хотя бы одну кнопку или выберите пресет."),
            )
            return
        by_core: dict[str, list[str]] = {}
        for it in games:
            by_core.setdefault(it.core_dir, []).append(it.rom_stem)
        label = games[0].label if len(games) == 1 else tr("выбранных игр: {n}", n=len(games))
        self._save_to_paths_map(by_core, label=label)

    def _on_delete_current_target(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        scope = self._selected_scope_kind()
        if scope == "core":
            core_dir = self._active_core_dir()
            if not core_dir:
                return
            c_path = core_remap_path(resolve_remaps_dir(Path(self.config.retroarch_dir)), core_dir)
            if not c_path.is_file():
                return
            if not confirm_destructive(
                self,
                tr("Удалить ремап ядра"),
                tr("Удалить общий ремап ядра?\n{path}", path=c_path),
            ):
                return
            self._delete_paths([c_path], action_label=tr("Удаление ремапа ядра"))
            return

        if scope == "content_dir":
            core_dir = self._active_core_dir()
            cd_name = self._playlist_content_dir
            if not core_dir or not cd_name:
                return
            cd_path = content_dir_remap_path(
                resolve_remaps_dir(Path(self.config.retroarch_dir)), core_dir, cd_name
            )
            if not cd_path.is_file():
                return
            if not confirm_destructive(
                self,
                tr("Удалить ремап папки"),
                tr("Удалить ремап папки ROM?\n{path}", path=cd_path),
            ):
                return
            self._delete_paths([cd_path], action_label=tr("Удаление ремапа папки"))
            return

        paths = [g.game_rmp_path for g in self._selected_games() if g.has_game_remap]
        if not paths:
            return
        if not confirm_destructive(
            self,
            tr("Сбросить ремапы игр"),
            tr("Удалить персональные файлы ремапа для выбранных игр ({count})?", count=len(paths)),
        ):
            return
        self._delete_paths(paths, action_label=tr("Удаление ремапов игр"))

    def _on_apply_to_all_games(self) -> None:
        if not self._items or not self.config.is_valid_retroarch_dir():
            return
        if not self._full_data:
            QMessageBox.information(
                self,
                tr("Пустая раскладка"),
                tr("Сначала измените хотя бы одну кнопку или выберите пресет."),
            )
            return
        summary = summarize_rmp_multilayer(
            self._full_data, self._emulated_profile, physical=self._physical_gamepad
        ) or "—"
        if not confirm_destructive(
            self,
            tr("Применить ко всем играм плейлиста"),
            tr(
                "Записать раскладку ({summary}) в персональный .rmp для всех {count} игр плейлиста?",
                summary=summary,
                count=len(self._items),
            ),
        ):
            return
        by_core: dict[str, list[str]] = {}
        for it in self._items:
            by_core.setdefault(it.core_dir, []).append(it.rom_stem)
        self._save_to_paths_map(by_core, label=tr("всех игр плейлиста: {n}", n=len(self._items)))

    def _save_to_paths_map(self, core_targets: dict[str, list[str]], *, label: str) -> None:
        if self._save_worker is not None and self._save_worker.isRunning():
            return
        remaps_dir = resolve_remaps_dir(Path(self.config.retroarch_dir))
        self._save_gen += 1
        gen = self._save_gen
        self.status_lbl.setText(tr("Сохранение ремапов ({target})...", target=label))
        worker = _BulkSaveRemapWorker(
            gen,
            self._full_data,
            remaps_dir,
            core_targets,
            history_label=tr("Сохранение ремапов управления"),
            parent=self,
        )
        worker.finished_save.connect(self._on_save_finished)
        worker.finished.connect(self._on_save_worker_done)
        self._save_worker = worker
        self._update_controls_enabled()
        worker.start()

    def _on_save_worker_done(self) -> None:
        if self._save_worker is not None:
            self._save_worker.deleteLater()
            self._save_worker = None
        self._update_controls_enabled()

    def _on_save_finished(self, gen: int, written_count: object, err: str) -> None:
        if gen != self._save_gen:
            return
        if err:
            QMessageBox.warning(self, tr("Ошибка сохранения"), err)
            self.status_lbl.setText(tr("Ошибка: {error}", error=err))
            return
        self._dirty = False
        self.status_lbl.setText(tr("Сохранено файлов ремапа: {count}", count=int(written_count)))
        self.refresh_remaps()

    def _delete_paths(self, paths: list[Path], *, action_label: str) -> None:
        remaps_dir = resolve_remaps_dir(Path(self.config.retroarch_dir))
        try:
            with _history().capture(action_label, paths):
                removed = delete_remap_files(paths, remaps_dir)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self._dirty = False
        self.status_lbl.setText(tr("Удалено файлов ремапа: {count}", count=removed))
        self.refresh_remaps()

    def _on_edit_raw(self) -> None:
        if self._editor_target_path is None or not self._editor_target_path.is_file():
            return
        try:
            raw_text = self._editor_target_path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        dlg = _RawRmpEditorDialog(self._editor_target_path, raw_text, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        new_text = dlg.editor.toPlainText()
        try:
            with _history().capture(tr("Редактирование .rmp файла"), [self._editor_target_path]):
                write_bytes_atomic(self._editor_target_path, new_text.encode("utf-8"))
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка сохранения"), str(exc))
            return
        self._dirty = False
        self.status_lbl.setText(
            tr("Ремап сохранён: {name}", name=self._editor_target_path.name)
        )
        self.refresh_remaps()

    def _on_update_autoconfig(self) -> None:
        if not self.config.is_valid_retroarch_dir() or self._autoconfig_worker is not None:
            return
        ra_dir = Path(self.config.retroarch_dir)
        plat = self._active_device_platform_id()
        self.btn_update_autoconfig.setEnabled(False)
        self.status_lbl.setText(tr("Обновление autoconfig с libretro..."))
        worker = _AutoconfigUpdateWorker(ra_dir, plat, parent=self)
        worker.finished_update.connect(self._on_autoconfig_update_finished)
        worker.finished.connect(self._on_autoconfig_worker_done)
        self._autoconfig_worker = worker
        worker.start()

    def _on_autoconfig_worker_done(self) -> None:
        if self._autoconfig_worker is not None:
            self._autoconfig_worker.deleteLater()
            self._autoconfig_worker = None
        self._update_controls_enabled()

    def _on_autoconfig_update_finished(self, count: int, drivers: object, error_msg: str) -> None:
        if error_msg:
            self.status_lbl.setText(tr("Ошибка: {error}", error=error_msg))
            QMessageBox.warning(self, tr("Ошибка"), error_msg)
            return
        drv_str = ", ".join(drivers) if isinstance(drivers, tuple) else ""
        self.status_lbl.setText(
            tr("Обновлено autoconfig: {count} ({drivers})", count=count, drivers=drv_str)
        )
        self._extras_dir = ""
        self.refresh_remaps()

    def _open_remaps_dir(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        r_dir = resolve_remaps_dir(Path(self.config.retroarch_dir))
        r_dir.mkdir(parents=True, exist_ok=True)
        open_local_path(r_dir)

    def shutdown_workers(self) -> None:
        self._pending_scan = False
        stop_worker_safely(self._scan_worker, timeout_ms=2000)
        stop_worker_safely(self._save_worker, timeout_ms=2000)
        stop_worker_safely(self._autoconfig_worker, timeout_ms=2000)
        self._scan_worker = None
        self._save_worker = None
        self._autoconfig_worker = None
