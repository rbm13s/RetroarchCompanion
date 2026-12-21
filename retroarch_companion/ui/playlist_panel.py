"""Playlist Manager tab UI for editing, scanning, migrating, and validating RetroArch .lpl files."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
import posixpath

from PyQt6.QtCore import QItemSelectionModel, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..config import AppConfig
from ..i18n import tr
from ..matcher import split_archive_rom_path
from ..models import PlaylistInfo
from ..overlay_manager import (
    detect_core_dir_for_playlist,
    resolve_core_dir_for_core_spec,
    sync_game_overlay_on_core_change,
)
from ..playlist_curation import apply_1g1r_plan, apply_multidisc_m3u
from ..playlist_manager import (
    ArcadeDatEntry,
    ArcadeScanFilter,
    DEFAULT_ROM_EXTENSIONS,
    InstalledCoreInfo,
    LABEL_DISPLAY_MODES,
    PlaylistDocument,
    PlaylistHealthReport,
    PlaylistItemRecord,
    analyze_playlist_health,
    bulk_replace_path_prefix,
    bulk_set_core,
    create_empty_playlist,
    deduplicate_playlist_items,
    delete_playlist,
    detect_cores_path_prefix,
    discover_folder_extensions,
    discover_installed_cores,
    extract_exclude_key,
    format_core_entry_label,
    infer_local_rom_browse_dir,
    infer_playlist_rom_prefix,
    load_playlist_document,
    map_local_rom_to_playlist_path,
    merge_scanned_playlist_items,
    parse_arcade_dat,
    parse_arcade_dat_entries,
    parse_extension_list,
    rename_playlist_item,
    save_playlist_document,
    scan_rom_directory,
    sort_playlist_items,
    sync_renamed_thumbnails,
)
from ..profile_manager import DeviceProfile, profiles_from_config
from ..rdb_manager import load_rdb_for_playlist
from .arcade_filter_dialog import ArcadeFilterDialog
from .curation_dialogs import MultiDiscM3uDialog, OneG1RDialog
from .icons import fa_icon
from .qt_utils import configure_resizable_table, confirm_destructive, reorder_list_inplace
from .rdb_match_dialog import RdbMatchDialog
from .searchable_combo import SearchableComboBox
from .style import muted_text_hex


def _core_basename(core_path: str) -> str:
    return posixpath.basename((core_path or "").strip().replace("\\", "/"))


def _populate_core_combo(
    combo: QComboBox,
    cores: list[InstalledCoreInfo],
    current_path: str = "",
    current_name: str = "",
) -> None:
    """Populate a unified core selector dropdown with DETECT, installed cores, and any custom current entry."""
    cur_p = (current_path or "").strip()
    cur_n = (current_name or "").strip()
    cur_base = _core_basename(cur_p).casefold()

    combo.blockSignals(True)
    try:
        combo.clear()
        combo.addItem("DETECT", ("DETECT", "DETECT"))

        matched_idx = -1
        for core in cores:
            combo.addItem(format_core_entry_label(core), (core.core_path, core.display_name))
            if matched_idx < 0 and cur_base and core.filename.casefold() == cur_base:
                matched_idx = combo.count() - 1

        if not cur_p or cur_p.upper() == "DETECT":
            combo.setCurrentIndex(0)
        elif matched_idx >= 0:
            combo.setCurrentIndex(matched_idx)
        else:
            label_name = cur_n if (cur_n and cur_n.upper() != "DETECT") else _core_basename(cur_p)
            combo.insertItem(
                1,
                f"{label_name} — {cur_p} ({tr('не установлено')})",
                (cur_p, cur_n or "DETECT"),
            )
            combo.setCurrentIndex(1)
    finally:
        combo.blockSignals(False)


def _selected_core_pair(combo: QComboBox) -> tuple[str, str]:
    data = combo.currentData()
    if isinstance(data, tuple) and len(data) == 2:
        return str(data[0] or "DETECT"), str(data[1] or "DETECT")
    return "DETECT", "DETECT"


class _EditPlaylistItemDialog(QDialog):
    """Dialog to edit a single playlist entry (label, ROM path, unified core selector, sync thumbnails)."""

    def __init__(
        self,
        item: PlaylistItemRecord,
        installed_cores: list[InstalledCoreInfo],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Редактировать запись плейлиста"))
        self.resize(640, 240)

        root = QVBoxLayout(self)
        form = QFormLayout()

        self.label_edit = QLineEdit(item.label)
        form.addRow(tr("Название (label):"), self.label_edit)

        self.sync_thumbs_chk = QCheckBox(
            tr("Переименовать совпадающие локальные миниатюры (Snaps/Titles/Boxarts)")
        )
        self.sync_thumbs_chk.setChecked(True)
        form.addRow("", self.sync_thumbs_chk)

        self.path_edit = QLineEdit(item.path)
        form.addRow(tr("Путь к ROM:"), self.path_edit)

        self.core_combo = SearchableComboBox()
        self.core_combo.setMaxVisibleItems(20)
        self.core_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.core_combo.setMinimumContentsLength(36)
        _populate_core_combo(
            self.core_combo,
            installed_cores,
            item.core_path,
            item.core_name,
        )
        form.addRow(tr("Ядро:"), self.core_combo)

        self.db_edit = QLineEdit(item.db_name)
        form.addRow(tr("База (db_name):"), self.db_edit)

        root.addLayout(form)
        root.addStretch()

        btns = QHBoxLayout()
        btns.addStretch()
        btn_ok = QPushButton(tr("Сохранить"))
        btn_ok.setDefault(True)
        btn_ok.clicked.connect(self.accept)
        btn_cancel = QPushButton(tr("Отмена"))
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_ok)
        btns.addWidget(btn_cancel)
        root.addLayout(btns)

    def selected_core(self) -> tuple[str, str]:
        return _selected_core_pair(self.core_combo)


class _SetCoreDialog(QDialog):
    """Dialog for assigning a RetroArch core to multiple selected playlist items."""

    def __init__(
        self,
        count: int,
        installed_cores: list[InstalledCoreInfo],
        current_path: str = "",
        current_name: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Назначить ядро выбранным играм"))
        self.setWindowIcon(fa_icon("microchip", "primary"))
        self.resize(560, 150)

        root = QVBoxLayout(self)
        root.addWidget(QLabel(tr("Выбрано игр: {count}", count=count)))

        form = QFormLayout()
        self.core_combo = SearchableComboBox()
        self.core_combo.setMaxVisibleItems(20)
        self.core_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.core_combo.setMinimumContentsLength(36)
        _populate_core_combo(
            self.core_combo,
            installed_cores,
            current_path,
            current_name,
        )
        form.addRow(tr("Ядро:"), self.core_combo)
        root.addLayout(form)
        root.addStretch()

        btns = QHBoxLayout()
        btns.addStretch()
        btn_ok = QPushButton(tr("Применить"))
        btn_ok.setIcon(fa_icon("check", "primary"))
        btn_ok.setDefault(True)
        btn_ok.clicked.connect(self.accept)
        btn_cancel = QPushButton(tr("Отмена"))
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_ok)
        btns.addWidget(btn_cancel)
        root.addLayout(btns)

    def selected_core(self) -> tuple[str, str]:
        return _selected_core_pair(self.core_combo)


class _ReplacePrefixDialog(QDialog):
    """Dialog for bulk replacing ROM path prefix and slash style (PC/Retroboot/Vita/Switch)."""

    def __init__(self, sample_prefix: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Массовая замена пути ROM"))
        self.resize(560, 200)

        root = QVBoxLayout(self)
        form = QFormLayout()

        self.old_edit = QLineEdit(sample_prefix)
        self.old_edit.setPlaceholderText("/media/Games/")
        form.addRow(tr("Старый префикс:"), self.old_edit)

        self.new_edit = QLineEdit()
        self.new_edit.setPlaceholderText("ux0:/roms/  |  D:\\RetroArch\\roms\\")
        form.addRow(tr("Новый префикс:"), self.new_edit)

        self.slash_combo = SearchableComboBox()
        self.slash_combo.addItem(tr("Авто (как в новом префиксе)"), "")
        self.slash_combo.addItem(tr("Прямые слэши (Linux / PSC / Vita / Switch)"), "posix")
        self.slash_combo.addItem(tr("Обратные слэши (Windows)"), "windows")
        form.addRow(tr("Разделители пути:"), self.slash_combo)

        root.addLayout(form)
        root.addStretch()

        btns = QHBoxLayout()
        btns.addStretch()
        btn_ok = QPushButton(tr("Применить"))
        btn_ok.setDefault(True)
        btn_ok.clicked.connect(self.accept)
        btn_cancel = QPushButton(tr("Отмена"))
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_ok)
        btns.addWidget(btn_cancel)
        root.addLayout(btns)


class _ScanRomDirDialog(QDialog):
    """Options dialog for ROM folder scanning: prefix, file types, archive inspection, DAT titles, update & prune."""

    def __init__(
        self,
        folder: Path,
        suggested_prefix: str = "",
        *,
        default_scan_archives: bool = False,
        default_dat_path: str = "",
        browse_start_dir: str = "",
        on_dat_path_changed: Callable[[str], None] | None = None,
        excluded_files: Sequence[str] = (),
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._browse_start_dir = browse_start_dir
        self._on_dat_path_changed = on_dat_path_changed
        self.setWindowTitle(tr("Параметры сканирования папки ROM"))
        self.setWindowIcon(fa_icon("folder-open", "folder"))
        self.resize(620, 480)

        root = QVBoxLayout(self)
        form = QFormLayout()

        folder_lbl = QLabel(str(folder))
        folder_lbl.setWordWrap(True)
        form.addRow(tr("Папка:"), folder_lbl)

        self.prefix_edit = QLineEdit(suggested_prefix)
        self.prefix_edit.setPlaceholderText("/media/roms  |  ux0:/roms")
        form.addRow(tr("Префикс пути (необязательно):"), self.prefix_edit)
        root.addLayout(form)

        # File-type (extension) filter discovered in folder
        ext_hdr = QHBoxLayout()
        ext_hdr.addWidget(QLabel(tr("Типы файлов (расширения):")))
        ext_hdr.addStretch()
        self.btn_ext_rom = QPushButton(tr("Только ROM"))
        self.btn_ext_rom.clicked.connect(lambda: self._set_ext_selection("rom"))
        ext_hdr.addWidget(self.btn_ext_rom)
        self.btn_ext_all = QPushButton(tr("Все"))
        self.btn_ext_all.clicked.connect(lambda: self._set_ext_selection("all"))
        ext_hdr.addWidget(self.btn_ext_all)
        self.btn_ext_none = QPushButton(tr("Ничего"))
        self.btn_ext_none.clicked.connect(lambda: self._set_ext_selection("none"))
        ext_hdr.addWidget(self.btn_ext_none)
        root.addLayout(ext_hdr)

        self.ext_list = QListWidget()
        self.ext_list.setMaximumHeight(110)
        for ext, count in discover_folder_extensions(folder):
            item = QListWidgetItem(f"{ext} ({count})")
            item.setData(Qt.ItemDataRole.UserRole, ext)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked
                if ext in DEFAULT_ROM_EXTENSIONS
                else Qt.CheckState.Unchecked
            )
            self.ext_list.addItem(item)
        root.addWidget(self.ext_list)

        self.extra_exts_edit = QLineEdit()
        self.extra_exts_edit.setPlaceholderText(tr("Доп. расширения (напр.: .zip, .chd, .sfc)"))
        root.addWidget(self.extra_exts_edit)

        self.chk_scan_archives = QCheckBox(tr("Смотреть внутри архивов (.zip / .7z)"))
        self.chk_scan_archives.setChecked(default_scan_archives)
        self.chk_scan_archives.setToolTip(
            tr(
                "Прописывать путь вида archive.zip#game.sfc и считывать CRC32 для ROM внутри архивов (для SNES, NES, GBA, MD и др.)"
            )
        )
        root.addWidget(self.chk_scan_archives)

        self.chk_use_dat = QCheckBox(tr("Использовать Arcade DAT-файл"))
        self.chk_use_dat.setChecked(False)
        self.chk_use_dat.setToolTip(
            tr(
                "Подставлять полные названия игр из DAT-файла MAME/FBNeo по имени архива (например, 3wonders.zip → Three Wonders)"
            )
        )
        root.addWidget(self.chk_use_dat)

        dat_row = QHBoxLayout()
        dat_row.setContentsMargins(20, 0, 0, 0)
        self.dat_edit = QLineEdit(default_dat_path.strip())
        self.dat_edit.setClearButtonEnabled(True)
        self.dat_edit.setPlaceholderText(tr("Путь к MAME / FBNeo .dat (.xml)..."))
        self.dat_edit.setEnabled(False)
        self.dat_edit.editingFinished.connect(self._on_dat_editing_finished)
        dat_row.addWidget(self.dat_edit, 1)

        self.btn_browse_dat = QPushButton(tr("Обзор..."))
        self.btn_browse_dat.setIcon(fa_icon("folder-open", "folder"))
        self.btn_browse_dat.clicked.connect(self._on_browse_dat)
        dat_row.addWidget(self.btn_browse_dat)
        root.addLayout(dat_row)

        self.dat_warning_lbl = QLabel()
        self.dat_warning_lbl.setWordWrap(True)
        self.dat_warning_lbl.setContentsMargins(20, 0, 0, 0)
        self.dat_warning_lbl.setStyleSheet("color: #f0ad4e;")
        self.dat_warning_lbl.hide()
        root.addWidget(self.dat_warning_lbl)

        self.dat_edit.textChanged.connect(self._update_dat_warning)
        self._update_dat_warning()

        dat_opts = QVBoxLayout()
        dat_opts.setContentsMargins(20, 0, 0, 0)
        dat_opts.setSpacing(2)
        self.chk_dat_no_bios = QCheckBox(
            tr("Исключить BIOS и системные устройства (isbios / isdevice)")
        )
        self.chk_dat_no_bios.setChecked(True)
        self.chk_dat_no_bios.setEnabled(False)
        dat_opts.addWidget(self.chk_dat_no_bios)

        self.chk_dat_no_clones = QCheckBox(
            tr("Исключить клоны (оставить только parent-игры)")
        )
        self.chk_dat_no_clones.setChecked(False)
        self.chk_dat_no_clones.setEnabled(False)
        dat_opts.addWidget(self.chk_dat_no_clones)

        self.chk_dat_no_prelim = QCheckBox(
            tr("Исключить нерабочие игры (driver status = preliminary)")
        )
        self.chk_dat_no_prelim.setChecked(False)
        self.chk_dat_no_prelim.setEnabled(False)
        dat_opts.addWidget(self.chk_dat_no_prelim)
        root.addLayout(dat_opts)

        def _toggle_dat_controls(enabled: bool) -> None:
            self.dat_edit.setEnabled(enabled)
            self.chk_dat_no_bios.setEnabled(enabled)
            self.chk_dat_no_clones.setEnabled(enabled)
            self.chk_dat_no_prelim.setEnabled(enabled)

        self.chk_use_dat.toggled.connect(_toggle_dat_controls)

        self.chk_update_existing = QCheckBox(tr("Обновить уже существующие записи"))
        self.chk_update_existing.setChecked(False)
        self.chk_update_existing.setToolTip(
            tr(
                "Обновлять пути, внутренние файлы архивов (#) и CRC32 у уже добавленных игр, а также убирать дубликаты без #"
            )
        )
        root.addWidget(self.chk_update_existing)

        self.chk_remove_missing = QCheckBox(tr("Удалить из плейлиста отсутствующие записи"))
        self.chk_remove_missing.setChecked(False)
        self.chk_remove_missing.setToolTip(
            tr(
                "Удалить из плейлиста записи, чьи ROM-файлы (или файлы внутри архивов) больше не найдены на диске"
            )
        )
        root.addWidget(self.chk_remove_missing)

        self.chk_apply_excludes = QCheckBox(
            tr("Пропускать скрытые файлы плейлиста ({count})", count=len(excluded_files))
        )
        self.chk_apply_excludes.setChecked(True)
        self.chk_apply_excludes.setVisible(bool(excluded_files))
        if excluded_files:
            preview = list(excluded_files[:15])
            if len(excluded_files) > 15:
                preview.append("...")
            self.chk_apply_excludes.setToolTip("\n".join(preview))
        root.addWidget(self.chk_apply_excludes)

        root.addStretch()

        btns = QHBoxLayout()
        btns.addStretch()
        btn_ok = QPushButton(tr("Сканировать"))
        btn_ok.setIcon(fa_icon("magnifying-glass", "primary"))
        btn_ok.setDefault(True)
        btn_ok.clicked.connect(self._on_accept)
        btn_cancel = QPushButton(tr("Отмена"))
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_ok)
        btns.addWidget(btn_cancel)
        root.addLayout(btns)

    def _set_ext_selection(self, mode: str) -> None:
        for idx in range(self.ext_list.count()):
            item = self.ext_list.item(idx)
            ext = str(item.data(Qt.ItemDataRole.UserRole) or "")
            checked = mode == "all" or (mode == "rom" and ext in DEFAULT_ROM_EXTENSIONS)
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)

    def selected_extensions(self) -> set[str] | None:
        extra = parse_extension_list(self.extra_exts_edit.text())
        if self.ext_list.count() == 0 and not extra:
            return None
        chosen = set(extra)
        for idx in range(self.ext_list.count()):
            item = self.ext_list.item(idx)
            if item.checkState() == Qt.CheckState.Checked:
                ext = str(item.data(Qt.ItemDataRole.UserRole) or "").strip()
                if ext:
                    chosen.add(ext)
        return chosen

    def _update_dat_warning(self) -> None:
        raw = self.dat_edit.text().strip()
        if raw and not Path(raw).is_file():
            self.dat_warning_lbl.setText(
                tr(
                    "⚠ Указанный DAT-файл не найден на диске: {name}",
                    name=Path(raw).name or raw,
                )
            )
            self.dat_warning_lbl.show()
        else:
            self.dat_warning_lbl.hide()

    def _persist_dat_path(self, raw_path: str) -> None:
        cleaned = raw_path.strip()
        if self._on_dat_path_changed is not None:
            self._on_dat_path_changed(cleaned)

    def _on_dat_editing_finished(self) -> None:
        cleaned = self.dat_edit.text().strip()
        if not cleaned or Path(cleaned).is_file():
            self._persist_dat_path(cleaned)

    def _on_browse_dat(self) -> None:
        cur = self.dat_edit.text().strip()
        start_dir = str(Path(cur).parent) if cur and Path(cur).parent.is_dir() else self._browse_start_dir
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            tr("Выберите Arcade DAT-файл (MAME / FBNeo)"),
            start_dir,
            "Arcade DAT (*.dat *.xml);;All files (*)",
        )
        if chosen:
            self.dat_edit.setText(chosen)
            self.chk_use_dat.setChecked(True)
            self._persist_dat_path(chosen)

    def arcade_filter(self) -> ArcadeScanFilter | None:
        if not self.chk_use_dat.isChecked():
            return None
        flt = ArcadeScanFilter(
            exclude_bios_device=self.chk_dat_no_bios.isChecked(),
            exclude_clones=self.chk_dat_no_clones.isChecked(),
            exclude_preliminary=self.chk_dat_no_prelim.isChecked(),
        )
        return flt if flt.is_active() else None

    def _on_accept(self) -> None:
        if self.selected_extensions() == set():
            QMessageBox.warning(
                self,
                tr("Типы файлов не выбраны"),
                tr("Выберите хотя бы одно расширение файла для сканирования."),
            )
            return
        if self.chk_use_dat.isChecked():
            raw_dat = self.dat_edit.text().strip()
            if not raw_dat or not Path(raw_dat).is_file():
                QMessageBox.warning(
                    self,
                    tr("DAT-файл не найден"),
                    tr("Укажите существующий Arcade DAT-файл или снимите галочку."),
                )
                return
        self.accept()


class _ExcludedFilesDialog(QDialog):
    """Dialog to view, add, remove, or clear excluded filenames for a playlist."""

    def __init__(
        self,
        playlist_name: str,
        excluded_files: Sequence[str],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Скрытые файлы — {name}", name=playlist_name))
        self.setWindowIcon(fa_icon("eye-slash", "warning"))
        self.resize(500, 380)

        root = QVBoxLayout(self)
        info = QLabel(
            tr(
                "Файлы из этого списка скрываются и пропускаются при сканировании папки ROM для текущего плейлиста."
            )
        )
        info.setWordWrap(True)
        root.addWidget(info)

        self.list_widget = QListWidget()
        self.list_widget.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        for name in excluded_files:
            self.list_widget.addItem(name)
        root.addWidget(self.list_widget, 1)

        add_row = QHBoxLayout()
        self.add_edit = QLineEdit()
        self.add_edit.setPlaceholderText(tr("Имя файла (например: neogeo.zip)"))
        self.add_edit.returnPressed.connect(self._on_add)
        add_row.addWidget(self.add_edit, 1)
        self.btn_add = QPushButton(fa_icon("plus", "primary"), tr("Добавить"))
        self.btn_add.clicked.connect(self._on_add)
        add_row.addWidget(self.btn_add)
        root.addLayout(add_row)

        btns = QHBoxLayout()
        self.btn_remove = QPushButton(fa_icon("trash", "danger"), tr("Удалить выбранные"))
        self.btn_remove.clicked.connect(self._on_remove_selected)
        btns.addWidget(self.btn_remove)

        self.btn_clear = QPushButton(fa_icon("broom", "warning"), tr("Очистить всё"))
        self.btn_clear.clicked.connect(self.list_widget.clear)
        btns.addWidget(self.btn_clear)

        btns.addStretch()
        btn_ok = QPushButton("OK")
        btn_ok.setDefault(True)
        btn_ok.clicked.connect(self.accept)
        btn_cancel = QPushButton(tr("Отмена"))
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_ok)
        btns.addWidget(btn_cancel)
        root.addLayout(btns)

    def _on_add(self) -> None:
        raw = self.add_edit.text().strip()
        if not raw:
            return
        existing_cf = {self.list_widget.item(i).text().casefold() for i in range(self.list_widget.count())}
        if raw.casefold() not in existing_cf:
            self.list_widget.addItem(raw)
        self.add_edit.clear()

    def _on_remove_selected(self) -> None:
        rows = sorted({self.list_widget.row(item) for item in self.list_widget.selectedItems()}, reverse=True)
        for row in rows:
            self.list_widget.takeItem(row)

    def excluded_entries(self) -> list[str]:
        return [
            self.list_widget.item(i).text().strip()
            for i in range(self.list_widget.count())
            if self.list_widget.item(i).text().strip()
        ]


class PlaylistPanel(QWidget):
    """Tab widget for inspecting, editing, scanning, and migrating RetroArch playlists."""

    playlists_modified = pyqtSignal()

    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        self._playlists: list[PlaylistInfo] = []
        self._doc: PlaylistDocument | None = None
        self._health: PlaylistHealthReport | None = None
        self._dirty = False
        self._visible_indices: list[int] = []
        self._installed_cores: list[InstalledCoreInfo] = []
        self._pending_thumb_renames: list[tuple[str, str, str]] = []
        self._pending_overlay_migrations: list[tuple[str, str, str, str, str]] = []
        self._rdb_overrides: dict[str, Path] = {}

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(120)
        self._search_timer.timeout.connect(self._rebuild_table)

        self._build_ui()
        self.retranslate_ui()
        self._update_controls_enabled()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        # Row 1: Context (playlist + default core selector)
        top_row = QHBoxLayout()
        self.lbl_playlist = QLabel()
        top_row.addWidget(self.lbl_playlist)

        self.playlist_combo = SearchableComboBox()
        self.playlist_combo.setMinimumWidth(220)
        self.playlist_combo.currentIndexChanged.connect(self._on_playlist_changed)
        top_row.addWidget(self.playlist_combo)

        top_row.addSpacing(10)
        self.lbl_def_core_path = QLabel()
        top_row.addWidget(self.lbl_def_core_path)
        self.def_core_combo = SearchableComboBox()
        self.def_core_combo.setMaxVisibleItems(20)
        self.def_core_combo.setMinimumWidth(360)
        self.def_core_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.def_core_combo.setMinimumContentsLength(28)
        self.def_core_combo.currentIndexChanged.connect(self._on_default_core_changed)
        top_row.addWidget(self.def_core_combo, 1)

        self.btn_apply_core_all = QPushButton()
        self.btn_apply_core_all.setIcon(fa_icon("check", "primary"))
        self.btn_apply_core_all.clicked.connect(self._on_apply_core_all)
        top_row.addWidget(self.btn_apply_core_all)
        root.addLayout(top_row)

        # Row 2: Bulk / Playlist actions (constructive left, revert/destructive right)
        actions_row = QHBoxLayout()
        self.btn_new_pl = QPushButton()
        self.btn_new_pl.setIcon(fa_icon("plus", "success"))
        self.btn_new_pl.clicked.connect(self._on_new_playlist)
        actions_row.addWidget(self.btn_new_pl)

        self.btn_add_files = QPushButton()
        self.btn_add_files.setIcon(fa_icon("plus", "primary"))
        self.btn_add_files.clicked.connect(self._on_add_rom_files)
        actions_row.addWidget(self.btn_add_files)

        self.btn_scan_dir = QPushButton()
        self.btn_scan_dir.setIcon(fa_icon("folder-open", "folder"))
        self.btn_scan_dir.clicked.connect(self._on_scan_rom_dir)
        actions_row.addWidget(self.btn_scan_dir)

        self.btn_arcade_filter = QPushButton()
        self.btn_arcade_filter.setIcon(fa_icon("filter", "accent"))
        self.btn_arcade_filter.clicked.connect(self._on_open_arcade_filter)
        actions_row.addWidget(self.btn_arcade_filter)

        self.btn_1g1r = QPushButton()
        self.btn_1g1r.setIcon(fa_icon("wand-magic-sparkles", "accent"))
        self.btn_1g1r.clicked.connect(self._on_1g1r)
        actions_row.addWidget(self.btn_1g1r)

        self.btn_m3u = QPushButton()
        self.btn_m3u.setIcon(fa_icon("compact-disc", "accent"))
        self.btn_m3u.clicked.connect(self._on_multidisc_m3u)
        actions_row.addWidget(self.btn_m3u)

        self.btn_replace_prefix = QPushButton()
        self.btn_replace_prefix.setIcon(fa_icon("right-left", "accent"))
        self.btn_replace_prefix.clicked.connect(self._on_replace_prefix)
        actions_row.addWidget(self.btn_replace_prefix)

        self.btn_match_rdb = QPushButton()
        self.btn_match_rdb.setIcon(fa_icon("database", "accent"))
        self.btn_match_rdb.clicked.connect(self._on_match_rdb)
        actions_row.addWidget(self.btn_match_rdb)

        self.btn_excludes = QPushButton()
        self.btn_excludes.setIcon(fa_icon("eye-slash", "warning"))
        self.btn_excludes.clicked.connect(self._on_manage_excludes)
        actions_row.addWidget(self.btn_excludes)

        self.btn_convert_json = QPushButton()
        self.btn_convert_json.setIcon(fa_icon("right-left", "warning"))
        self.btn_convert_json.clicked.connect(self._on_save_playlist)
        actions_row.addWidget(self.btn_convert_json)

        self.btn_save = QPushButton()
        self.btn_save.setIcon(fa_icon("floppy-disk", "success"))
        self.btn_save.clicked.connect(self._on_save_playlist)
        actions_row.addWidget(self.btn_save)

        actions_row.addStretch()

        self.btn_revert = QPushButton()
        self.btn_revert.setIcon(fa_icon("rotate-left", "warning"))
        self.btn_revert.clicked.connect(self._on_revert_playlist)
        actions_row.addWidget(self.btn_revert)

        self.btn_delete_pl = QPushButton()
        self.btn_delete_pl.setIcon(fa_icon("trash", "danger"))
        self.btn_delete_pl.clicked.connect(self._on_delete_playlist)
        actions_row.addWidget(self.btn_delete_pl)
        root.addLayout(actions_row)

        # Row 3: Search -> Filter directly above the table
        filter_row = QHBoxLayout()
        self.lbl_search = QLabel()
        filter_row.addWidget(self.lbl_search)
        self.search_edit = QLineEdit()
        self.search_edit.textChanged.connect(lambda: self._search_timer.start())
        filter_row.addWidget(self.search_edit, 1)

        self.lbl_filter = QLabel()
        filter_row.addWidget(self.lbl_filter)
        self.filter_combo = SearchableComboBox()
        self.filter_combo.addItem("", "all")
        self.filter_combo.addItem("", "dup")
        self.filter_combo.addItem("", "broken_core")
        self.filter_combo.addItem("", "missing_rom")
        self.filter_combo.addItem("", "not_in_rdb")
        self.filter_combo.currentIndexChanged.connect(self._rebuild_table)
        filter_row.addWidget(self.filter_combo)

        filter_row.addSpacing(10)
        self.lbl_label_mode = QLabel()
        filter_row.addWidget(self.lbl_label_mode)
        self.label_display_mode_combo = SearchableComboBox()
        for mode_val, _title in LABEL_DISPLAY_MODES:
            self.label_display_mode_combo.addItem("", mode_val)
        self.label_display_mode_combo.currentIndexChanged.connect(
            self._on_label_display_mode_changed
        )
        filter_row.addWidget(self.label_display_mode_combo)
        root.addLayout(filter_row)

        # Row 4: items table
        self.table = QTableWidget(0, 5)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.doubleClicked.connect(self._on_edit_selected)
        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_table_context_menu)

        configure_resizable_table(
            self.table,
            [48, 420, 460, 380, 140],
            on_sort=self._on_table_sorted,
        )
        root.addWidget(self.table, 1)

        # Row 5: item manipulation actions (destructive right-aligned)
        item_row = QHBoxLayout()
        self.btn_edit_item = QPushButton()
        self.btn_edit_item.setIcon(fa_icon("pen-to-square", "primary"))
        self.btn_edit_item.clicked.connect(self._on_edit_selected)
        item_row.addWidget(self.btn_edit_item)

        self.btn_move_up = QPushButton()
        self.btn_move_up.setIcon(fa_icon("arrow-up"))
        self.btn_move_up.clicked.connect(lambda: self._move_selected(-1))
        item_row.addWidget(self.btn_move_up)

        self.btn_move_down = QPushButton()
        self.btn_move_down.setIcon(fa_icon("arrow-down"))
        self.btn_move_down.clicked.connect(lambda: self._move_selected(1))
        item_row.addWidget(self.btn_move_down)

        self.btn_sort = QPushButton()
        self.btn_sort.setIcon(fa_icon("arrow-up-a-z", "primary"))
        self.btn_sort.clicked.connect(self._on_sort_items)
        item_row.addWidget(self.btn_sort)

        self.btn_dedupe = QPushButton()
        self.btn_dedupe.setIcon(fa_icon("broom", "warning"))
        self.btn_dedupe.clicked.connect(self._on_deduplicate)
        item_row.addWidget(self.btn_dedupe)

        item_row.addSpacing(12)
        self.lbl_item_core = QLabel()
        item_row.addWidget(self.lbl_item_core)
        self.item_core_combo = SearchableComboBox()
        self.item_core_combo.setMaxVisibleItems(20)
        self.item_core_combo.setMinimumWidth(340)
        self.item_core_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.item_core_combo.setMinimumContentsLength(28)
        item_row.addWidget(self.item_core_combo, 1)

        self.btn_set_item_core = QPushButton()
        self.btn_set_item_core.setIcon(fa_icon("microchip", "primary"))
        self.btn_set_item_core.clicked.connect(self._on_set_selected_items_core)
        item_row.addWidget(self.btn_set_item_core)

        self.btn_remove_items = QPushButton()
        self.btn_remove_items.setIcon(fa_icon("trash", "danger"))
        self.btn_remove_items.clicked.connect(self._on_remove_selected)
        item_row.addWidget(self.btn_remove_items)
        root.addLayout(item_row)

        # Row 6: Bottom status bar (consistent with Tabs 0, 1, 2)
        self.status_lbl = QLabel()
        self.status_lbl.setStyleSheet(f"color: {muted_text_hex()};")
        root.addWidget(self.status_lbl)

    def retranslate_ui(self) -> None:
        self.lbl_playlist.setText(tr("Плейлист:"))
        self.btn_new_pl.setText(tr("Новый плейлист..."))
        self.btn_add_files.setText(tr("Добавить ROM..."))
        self.btn_scan_dir.setText(tr("Сканировать папку..."))
        self.btn_arcade_filter.setText(tr("Аркадный фильтр..."))
        self.btn_arcade_filter.setToolTip(
            tr("Фильтрация MAME/FBNeo по DAT, catver.ini и nplayers.ini, разбивка по жанрам и экспорт ROM")
        )
        self.btn_1g1r.setText(tr("1G1R..."))
        self.btn_1g1r.setToolTip(
            tr("Оставить по одной лучшей версии каждой игры (приоритет регионов, ревизии, отсев Beta/Proto/Demo)")
        )
        self.btn_m3u.setText(tr("M3U (диски)..."))
        self.btn_m3u.setToolTip(
            tr("Создать файлы .m3u для многодисковых игр (Disc 1, Disc 2...) и объединить записи в плейлисте")
        )
        self.btn_convert_json.setText(tr("Конвертировать в JSON"))
        self.btn_save.setText(tr("Сохранить .lpl"))
        self.btn_revert.setText(tr("Отменить изменения"))
        self.btn_delete_pl.setText(tr("Удалить плейлист"))

        self.lbl_def_core_path.setText(tr("Ядро по умолчанию:"))
        self.btn_apply_core_all.setText(tr("Применить ядро ко всем"))
        self.btn_replace_prefix.setText(tr("Заменить путь ROM..."))
        self.btn_match_rdb.setText(tr("Сопоставить с базой..."))
        self.btn_excludes.setToolTip(
            tr("Управление списком файлов, скрытых при сканировании этого плейлиста")
        )
        self._update_excludes_button()
        self.lbl_item_core.setText(tr("Ядро для выбранных:"))
        self.btn_set_item_core.setText(tr("Назначить играм"))

        self.lbl_search.setText(tr("Поиск:"))
        self.search_edit.setPlaceholderText(tr("Название или путь ROM..."))
        self.lbl_filter.setText(tr("Фильтр:"))
        self.filter_combo.setItemText(0, tr("Все записи"))
        self.filter_combo.setItemText(1, tr("Дубликаты"))
        self.filter_combo.setItemText(2, tr("Битые ядра"))
        self.filter_combo.setItemText(3, tr("Отсутствующие локальные ROM"))
        self.filter_combo.setItemText(4, tr("Нет в базе (RDB)"))

        self.lbl_label_mode.setText(tr("Отображение имён:"))
        self.label_display_mode_combo.setToolTip(
            tr(
                "Режим отображения названий в меню RetroArch (label_display_mode). Скрывает теги региона/версии без переименования файлов и без поломки эскизов."
            )
        )
        for idx, (_mode_val, mode_title) in enumerate(LABEL_DISPLAY_MODES):
            self.label_display_mode_combo.setItemText(idx, tr(mode_title))

        self.table.setHorizontalHeaderLabels(
            [
                "#",
                tr("Название (label)"),
                tr("Путь к ROM"),
                tr("Ядро"),
                tr("Статус"),
            ]
        )

        self.btn_edit_item.setText(tr("Редактировать..."))
        self.btn_move_up.setText(tr("Вверх"))
        self.btn_move_down.setText(tr("Вниз"))
        self.btn_sort.setText(tr("Сортировать A–Z"))
        self.btn_dedupe.setText(tr("Удалить дубликаты"))
        self.btn_remove_items.setText(tr("Удалить выбранные"))

        self._refresh_installed_cores_combo()
        if self._doc is not None:
            self._rebuild_table()
        self._update_status_label()

    def set_playlists(self, playlists: list[PlaylistInfo]) -> None:
        """Populate available playlists from MainWindow."""
        self._playlists = list(playlists)
        self._doc = None
        self._health = None
        self._dirty = False
        self._pending_thumb_renames.clear()
        self._pending_overlay_migrations.clear()
        prev_path = self.playlist_combo.currentData()
        self.playlist_combo.blockSignals(True)
        try:
            self.playlist_combo.clear()
            for pl in self._playlists:
                self.playlist_combo.addItem(f"{pl.name} ({len(pl.games)})", str(pl.file_path))
            if prev_path:
                idx = self.playlist_combo.findData(str(prev_path))
                if idx >= 0:
                    self.playlist_combo.setCurrentIndex(idx)
        finally:
            self.playlist_combo.blockSignals(False)

        self._refresh_installed_cores_combo()
        if self._playlists:
            self._load_selected_playlist()
        else:
            self.reset_for_new_dir()

    def ensure_loaded(self) -> None:
        """Ensure the currently selected playlist is loaded when the tab becomes active."""
        if self._doc is None and self._playlists:
            self._load_selected_playlist()

    def reset_for_new_dir(self) -> None:
        """Clear document and table when RetroArch directory changes or becomes invalid."""
        self._doc = None
        self._health = None
        self._dirty = False
        self._pending_thumb_renames.clear()
        self._pending_overlay_migrations.clear()
        self._rdb_overrides.clear()
        self._visible_indices = []
        self.playlist_combo.blockSignals(True)
        try:
            if not self.config.is_valid_retroarch_dir():
                self.playlist_combo.clear()
        finally:
            self.playlist_combo.blockSignals(False)
        self.def_core_combo.blockSignals(True)
        self.item_core_combo.blockSignals(True)
        try:
            self._installed_cores = []
            self.def_core_combo.clear()
            self.def_core_combo.addItem("DETECT", ("DETECT", "DETECT"))
            self.item_core_combo.clear()
            self.item_core_combo.addItem("DETECT", ("DETECT", "DETECT"))
        finally:
            self.def_core_combo.blockSignals(False)
            self.item_core_combo.blockSignals(False)
        self.table.setRowCount(0)
        self._update_excludes_button()
        self._update_status_label()
        self._update_controls_enabled()

    def shutdown_workers(self) -> None:
        """Stop pending debounce timers on close."""
        self._search_timer.stop()

    def _refresh_installed_cores_combo(self) -> None:
        if self.config.is_valid_retroarch_dir():
            ra_dir = Path(self.config.retroarch_dir)
            prefix = detect_cores_path_prefix(ra_dir, self._doc, self._playlists)
            self._installed_cores = discover_installed_cores(ra_dir, path_prefix=prefix)
        else:
            self._installed_cores = []

        def_path = self._doc.default_core_path if self._doc is not None else ""
        def_name = self._doc.default_core_name if self._doc is not None else ""
        _populate_core_combo(self.def_core_combo, self._installed_cores, def_path, def_name)
        self._sync_item_core_combo()

    def _sync_item_core_combo(self) -> None:
        cur_p, cur_n = "", ""
        if self._doc is not None:
            sel = self._selected_doc_indices()
            if sel and 0 <= sel[0] < len(self._doc.items):
                it = self._doc.items[sel[0]]
                cur_p = it.core_path
                cur_n = it.core_name
        _populate_core_combo(self.item_core_combo, self._installed_cores, cur_p, cur_n)

    def _on_table_selection_changed(self) -> None:
        self._sync_item_core_combo()
        self._update_controls_enabled()

    def _mark_dirty(self, dirty: bool = True) -> None:
        self._dirty = dirty
        self._recompute_health()
        self._update_status_label()
        self._update_controls_enabled()

    def _recompute_health(self) -> None:
        if self._doc is None or not self.config.is_valid_retroarch_dir():
            self._health = None
            return
        ra_dir = Path(self.config.retroarch_dir)
        rdb_idx = load_rdb_for_playlist(
            ra_dir,
            self._doc,
            repo_overrides=self.config.repo_overrides,
            custom_rdb=self._rdb_overrides.get(self._doc.name),
        )
        self._health = analyze_playlist_health(
            self._doc,
            ra_dir,
            rdb_index=rdb_idx,
            repo_overrides=self.config.repo_overrides,
        )

    def _on_playlist_changed(self) -> None:
        if self._dirty:
            ans = QMessageBox.question(
                self,
                tr("Несохранённые изменения"),
                tr("Сохранить изменения текущего плейлиста перед переключением?"),
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
            )
            if ans == QMessageBox.StandardButton.Cancel:
                if self._doc is not None:
                    idx = self.playlist_combo.findData(str(self._doc.file_path))
                    if idx >= 0:
                        self.playlist_combo.blockSignals(True)
                        self.playlist_combo.setCurrentIndex(idx)
                        self.playlist_combo.blockSignals(False)
                return
            if ans == QMessageBox.StandardButton.Yes:
                if not self._on_save_playlist():
                    if self._doc is not None:
                        idx = self.playlist_combo.findData(str(self._doc.file_path))
                        if idx >= 0:
                            self.playlist_combo.blockSignals(True)
                            self.playlist_combo.setCurrentIndex(idx)
                            self.playlist_combo.blockSignals(False)
                    return
        self._load_selected_playlist()

    def _load_selected_playlist(self) -> None:
        raw_path = self.playlist_combo.currentData()
        if not raw_path:
            self._doc = None
            self._health = None
            self._dirty = False
            self._rebuild_table()
            self._update_status_label()
            self._update_controls_enabled()
            return
        lpl_path = Path(str(raw_path))
        if not lpl_path.is_file():
            self._doc = None
            self._health = None
            self._dirty = False
            self._rebuild_table()
            self._update_status_label()
            self._update_controls_enabled()
            return
        try:
            self._doc = load_playlist_document(lpl_path)
        except Exception as exc:
            QMessageBox.warning(
                self,
                tr("Ошибка"),
                tr("Не удалось прочитать плейлист {name}:\n{error}", name=lpl_path.name, error=exc),
            )
            return

        self._dirty = False
        self._pending_thumb_renames.clear()
        self._pending_overlay_migrations.clear()
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.blockSignals(False)
        self._refresh_installed_cores_combo()
        self._sync_label_display_mode_combo()

        self._recompute_health()
        self._rebuild_table()
        self._update_excludes_button()
        self._update_status_label()
        self._update_controls_enabled()

    def _sync_label_display_mode_combo(self) -> None:
        mode = self._doc.label_display_mode if self._doc is not None else 0
        idx = self.label_display_mode_combo.findData(mode)
        if idx < 0:
            idx = 0
        self.label_display_mode_combo.blockSignals(True)
        try:
            self.label_display_mode_combo.setCurrentIndex(idx)
        finally:
            self.label_display_mode_combo.blockSignals(False)

    def _on_label_display_mode_changed(self) -> None:
        if self._doc is None:
            return
        data = self.label_display_mode_combo.currentData()
        new_mode = int(data) if data is not None else 0
        if self._doc.label_display_mode != new_mode:
            self._doc.label_display_mode = new_mode
            self._mark_dirty(True)

    def _on_default_core_changed(self) -> None:
        if self._doc is None:
            return
        cp, cn = _selected_core_pair(self.def_core_combo)
        self._doc.default_core_path = "" if cp == "DETECT" else cp
        self._doc.default_core_name = "" if cn == "DETECT" else cn
        self._mark_dirty(True)

    def _update_status_label(self) -> None:
        if self._doc is None:
            self.status_lbl.setText(tr("Плейлист не выбран"))
            return
        fmt = "JSON" if self._doc.format_kind == "json" else tr("Legacy (6 строк)")
        dirty_tag = f" • {tr('есть несохранённые изменения')}" if self._dirty else ""
        h = self._health
        if h is not None:
            if h.rdb_path is not None:
                rdb_tag = " | " + tr(
                    "RDB ({name}): нет в базе {missing}",
                    name=h.rdb_path.stem,
                    missing=len(h.not_in_rdb_indices),
                )
            else:
                rdb_tag = " | " + tr("RDB: не найдена")
            self.status_lbl.setText(
                tr(
                    "Формат: {fmt} | Игр: {total} | Дубликаты: {dups} | Битые ядра: {cores} | Нет ROM: {roms}{dirty}",
                    fmt=fmt,
                    total=h.total_items,
                    dups=len(h.duplicate_indices),
                    cores=len(h.broken_core_indices) + (1 if h.default_core_broken else 0),
                    roms=len(h.missing_rom_indices),
                    dirty=rdb_tag + dirty_tag,
                )
            )
        else:
            self.status_lbl.setText(f"{fmt} | {len(self._doc.items)}{dirty_tag}")

    def _is_mtp_active(self) -> bool:
        prof = self._active_profile()
        return prof is not None and prof.connection_type == "mtp"

    def _update_controls_enabled(self) -> None:
        valid_dir = self.config.is_valid_retroarch_dir()
        has_doc = self._doc is not None and valid_dir
        is_mtp = self._is_mtp_active()
        mtp_tip = tr("Недоступно в режиме MTP (требуется прямой доступ к папке ROM на microSD)")
        self.btn_new_pl.setEnabled(valid_dir)
        self.btn_arcade_filter.setEnabled(valid_dir and not is_mtp)
        for btn in (
            self.btn_add_files,
            self.btn_scan_dir,
            self.btn_1g1r,
            self.btn_m3u,
            self.btn_apply_core_all,
            self.btn_replace_prefix,
            self.btn_match_rdb,
            self.btn_excludes,
            self.btn_delete_pl,
            self.btn_edit_item,
            self.btn_sort,
            self.btn_dedupe,
            self.btn_remove_items,
            self.def_core_combo,
            self.label_display_mode_combo,
        ):
            btn.setEnabled(has_doc)
        if is_mtp:
            for btn in (self.btn_add_files, self.btn_scan_dir, self.btn_arcade_filter, self.btn_m3u):
                btn.setEnabled(False)
                btn.setToolTip(mtp_tip)
        is_filtered = bool(self.search_edit.text().strip()) or (
            str(self.filter_combo.currentData() or "all") != "all"
        )
        is_reordered = self._visible_indices != list(range(len(self._visible_indices)))
        has_sel = has_doc and bool(self._selected_doc_indices())
        self.btn_move_up.setEnabled(has_doc and has_sel and not is_filtered and not is_reordered)
        self.btn_move_down.setEnabled(has_doc and has_sel and not is_filtered and not is_reordered)
        self.item_core_combo.setEnabled(has_doc)
        self.btn_set_item_core.setEnabled(has_sel)
        self.btn_convert_json.setVisible(
            bool(self._doc is not None and self._doc.format_kind == "legacy")
        )
        self.btn_convert_json.setEnabled(has_doc)
        self.btn_save.setEnabled(has_doc and self._dirty)
        self.btn_revert.setEnabled(has_doc and self._dirty)

    def _on_table_sorted(self, perm: list[int]) -> None:
        reorder_list_inplace(self._visible_indices, perm)
        self._update_controls_enabled()

    def _rebuild_table(self) -> None:
        doc = self._doc
        h = self._health
        q = self.search_edit.text().strip().casefold()
        flt = str(self.filter_combo.currentData() or "all")

        self._visible_indices.clear()
        if doc is None:
            self.table.setRowCount(0)
            return

        for idx, item in enumerate(doc.items):
            if q and q not in item.label.casefold() and q not in item.path.casefold():
                continue
            if flt == "dup" and (h is None or idx not in h.duplicate_indices):
                continue
            if flt == "broken_core" and (h is None or idx not in h.broken_core_indices):
                continue
            if flt == "missing_rom" and (h is None or idx not in h.missing_rom_indices):
                continue
            if flt == "not_in_rdb" and (h is None or idx not in h.not_in_rdb_indices):
                continue
            self._visible_indices.append(idx)

        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(self._visible_indices))
            for row, doc_idx in enumerate(self._visible_indices):
                item = doc.items[doc_idx]
                flags: list[str] = []
                color = QColor("#7ce38b")
                if h is not None:
                    if doc_idx in h.not_in_rdb_indices:
                        flags.append(tr("Нет в базе"))
                        color = QColor("#f0a04b")
                    if doc_idx in h.duplicate_indices:
                        flags.append(tr("Дубликат"))
                        color = QColor("#ffcf66")
                    if doc_idx in h.broken_core_indices:
                        flags.append(tr("Битое ядро"))
                        color = QColor("#ff7b72")
                    if doc_idx in h.missing_rom_indices:
                        flags.append(tr("Нет файла ROM"))
                        color = QColor("#ff7b72")

                status_text = ", ".join(flags) if flags else "OK"
                cp_clean = (item.core_path or "").strip()
                cn_clean = (item.core_name or "").strip()
                if cp_clean and cp_clean.upper() != "DETECT":
                    base = _core_basename(cp_clean)
                    if cn_clean and cn_clean.upper() != "DETECT":
                        core_display = f"{cn_clean} ({base})"
                    else:
                        core_display = base or cp_clean
                else:
                    core_display = "DETECT"

                core_cell = QTableWidgetItem(core_display)
                if cp_clean:
                    core_cell.setToolTip(cp_clean)

                cells = [
                    QTableWidgetItem(str(doc_idx + 1)),
                    QTableWidgetItem(item.label),
                    QTableWidgetItem(item.path),
                    core_cell,
                    QTableWidgetItem(status_text),
                ]
                cells[0].setData(Qt.ItemDataRole.UserRole, doc_idx)
                cells[4].setForeground(color)
                if h is not None and h.rdb_path is not None:
                    cells[4].setToolTip(f"RDB: {h.rdb_path.name}")
                for col, cell in enumerate(cells):
                    self.table.setItem(row, col, cell)
        finally:
            self.table.setUpdatesEnabled(True)
            self.table.blockSignals(False)
        self._sync_item_core_combo()

    def _selected_doc_indices(self) -> list[int]:
        if self._doc is None:
            return []
        item_count = len(self._doc.items)
        rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        out: list[int] = []
        for r in rows:
            cell = self.table.item(r, 0)
            if cell is not None:
                val = cell.data(Qt.ItemDataRole.UserRole)
                if isinstance(val, int) and 0 <= val < item_count:
                    out.append(val)
        return out

    def _active_profile(self) -> DeviceProfile | None:
        active_name = (self.config.active_profile or "").strip().casefold()
        if not active_name:
            return None
        for p in profiles_from_config(self.config):
            if p.name.casefold() == active_name:
                return p
        return None

    def _default_rom_browse_dir(self) -> str:
        ra_raw = (self.config.retroarch_dir or "").strip()
        if self._doc is not None and self.config.is_valid_retroarch_dir():
            inferred = infer_local_rom_browse_dir(self._doc, Path(ra_raw))
            if inferred is not None and inferred.is_dir():
                return str(inferred)
        if ra_raw:
            roms_dir = Path(ra_raw).parent / "roms"
            if roms_dir.is_dir():
                return str(roms_dir)
        return ra_raw

    def _on_new_playlist(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        if self._dirty and not confirm_destructive(
            self,
            tr("Несохранённые изменения"),
            tr("Есть несохранённые изменения в плейлисте. Создать новый плейлист без сохранения?"),
        ):
            return
        name, ok = QInputDialog.getText(
            self,
            tr("Новый плейлист"),
            tr("Введите имя нового плейлиста (без .lpl):"),
        )
        if not ok or not name.strip():
            return
        try:
            doc = create_empty_playlist(self.config.playlists_dir, name.strip())
        except Exception as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self._doc = doc
        self._dirty = False
        self._pending_thumb_renames.clear()
        self._pending_overlay_migrations.clear()
        self.playlists_modified.emit()
        idx = self.playlist_combo.findData(str(doc.file_path))
        if idx >= 0:
            self.playlist_combo.setCurrentIndex(idx)

    def _on_add_rom_files(self) -> None:
        if self._doc is None:
            return
        files, _ = QFileDialog.getOpenFileNames(
            self,
            tr("Выберите ROM-файлы для добавления в плейлист"),
            self._default_rom_browse_dir(),
        )
        if not files:
            return
        core_path = self._doc.default_core_path.strip() or "DETECT"
        core_name = self._doc.default_core_name.strip() or "DETECT"
        prof = self._active_profile()
        ra_dir = Path(self.config.retroarch_dir)
        existing_paths = {it.path.replace("\\", "/").casefold() for it in self._doc.items}
        added = 0
        for f in files:
            p = Path(f)
            mapped_path = map_local_rom_to_playlist_path(
                p,
                ra_dir,
                profile_platform=prof.platform if prof else "",
                profile_roms_prefix=prof.roms_prefix if prof else "",
                existing_items=self._doc.items,
            )
            key = mapped_path.replace("\\", "/").casefold()
            if key in existing_paths:
                continue
            existing_paths.add(key)
            self._doc.items.append(
                PlaylistItemRecord(
                    path=mapped_path,
                    label=p.stem,
                    core_path=core_path,
                    core_name=core_name,
                    db_name=f"{self._doc.name}.lpl",
                )
            )
            added += 1
        if added > 0:
            self._mark_dirty(True)
            self._rebuild_table()

    def _on_1g1r(self) -> None:
        if self._doc is None:
            return
        dlg = OneG1RDialog(self._doc, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        rem_indices = dlg.removed_indices()
        if not rem_indices:
            return
        removed = apply_1g1r_plan(self._doc, rem_indices)
        if dlg.chk_add_excludes.isChecked() and removed:
            keys = [extract_exclude_key(it.path) for it in removed]
            self.config.add_playlist_excludes(self._doc.name, [k for k in keys if k])
            self.config.save()
            self._update_excludes_button()
        self._mark_dirty(True)
        self._recompute_health()
        self._rebuild_table()
        QMessageBox.information(
            self,
            tr("1G1R"),
            tr("Удалено вариантов: {count}. Сохраните плейлист для применения.", count=len(removed)),
        )

    def _on_multidisc_m3u(self) -> None:
        if self._doc is None:
            return
        ra_dir = Path(self.config.retroarch_dir) if self.config.is_valid_retroarch_dir() else None
        dlg = MultiDiscM3uDialog(self._doc, retroarch_dir=ra_dir, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        selected = dlg.selected_groups()
        if not selected:
            return
        written, collapsed, errors = apply_multidisc_m3u(
            self._doc,
            selected,
            write_files=dlg.chk_write_files.isChecked(),
        )
        if collapsed > 0:
            self._mark_dirty(True)
            self._recompute_health()
            self._rebuild_table()
        msg = tr(
            "Создано файлов .m3u: {written} | Объединено игр: {collapsed}",
            written=written,
            collapsed=collapsed,
        )
        if errors:
            msg += "\n\n" + tr("Ошибки ({count}):", count=len(errors)) + "\n" + "\n".join(errors[:10])
        QMessageBox.information(self, tr("Генератор .m3u"), msg)

    def _on_open_arcade_filter(self) -> None:
        if not self.config.is_valid_retroarch_dir():
            return
        def_cp = self._doc.default_core_path if self._doc is not None else "DETECT"
        def_cn = self._doc.default_core_name if self._doc is not None else "DETECT"
        def_name = self._doc.name if self._doc is not None else "MAME"
        dlg = ArcadeFilterDialog(
            self.config,
            default_core_path=def_cp or "DETECT",
            default_core_name=def_cn or "DETECT",
            default_playlist_name=def_name or "MAME",
            parent=self,
        )
        dlg.exec()
        if dlg.playlists_modified:
            self.playlists_modified.emit()

    def _on_scan_rom_dir(self) -> None:
        if self._doc is None:
            return
        chosen = QFileDialog.getExistingDirectory(
            self,
            tr("Выберите папку с ROM-файлами"),
            self._default_rom_browse_dir(),
        )
        if not chosen:
            return
        prof = self._active_profile()
        ra_dir = Path(self.config.retroarch_dir)
        suggested_prefix = infer_playlist_rom_prefix(
            Path(chosen),
            ra_dir,
            profile_platform=prof.platform if prof else "",
            profile_roms_prefix=prof.roms_prefix if prof else "",
            existing_items=self._doc.items,
        )
        has_archive_entries = any(
            bool(split_archive_rom_path(it.path)[1]) for it in self._doc.items
        )
        def _save_dat_path(new_path: str) -> None:
            if new_path != self.config.arcade_dat_path:
                self.config.arcade_dat_path = new_path
                self.config.save()

        excluded_files = self.config.get_playlist_excludes(self._doc.name)
        dlg = _ScanRomDirDialog(
            Path(chosen),
            suggested_prefix,
            default_scan_archives=has_archive_entries,
            default_dat_path=self.config.arcade_dat_path,
            browse_start_dir=self.config.retroarch_dir,
            on_dat_path_changed=_save_dat_path,
            excluded_files=excluded_files,
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        prefix_override = dlg.prefix_edit.text().strip()
        selected_exts = dlg.selected_extensions()
        scan_inside = dlg.chk_scan_archives.isChecked()
        update_existing = dlg.chk_update_existing.isChecked()
        remove_missing = dlg.chk_remove_missing.isChecked()
        active_excludes = excluded_files if dlg.chk_apply_excludes.isChecked() else ()

        arcade_dat_entries: dict[str, ArcadeDatEntry] | None = None
        arcade_dat_map: dict[str, str] | None = None
        arcade_filter = dlg.arcade_filter()
        if dlg.chk_use_dat.isChecked():
            dat_path_str = dlg.dat_edit.text().strip()
            try:
                arcade_dat_entries = parse_arcade_dat_entries(Path(dat_path_str))
                arcade_dat_map = {k: v.description for k, v in arcade_dat_entries.items()}
            except Exception as exc:
                QMessageBox.warning(
                    self,
                    tr("Ошибка чтения DAT"),
                    tr(
                        "Не удалось прочитать Arcade DAT-файл «{name}»:\n{error}",
                        name=Path(dat_path_str).name,
                        error=exc,
                    ),
                )
                return
            if dat_path_str != self.config.arcade_dat_path:
                self.config.arcade_dat_path = dat_path_str
                self.config.save()

        scanned = scan_rom_directory(
            Path(chosen),
            extensions=selected_exts,
            path_prefix_override=prefix_override,
            core_path=self._doc.default_core_path.strip() or "DETECT",
            core_name=self._doc.default_core_name.strip() or "DETECT",
            db_name=f"{self._doc.name}.lpl",
            scan_inside_archives=scan_inside,
            arcade_dat_map=arcade_dat_map,
            arcade_dat_entries=arcade_dat_entries,
            arcade_filter=arcade_filter,
            excluded_names=active_excludes,
        )
        if not scanned and not remove_missing:
            QMessageBox.information(
                self,
                tr("Сканирование ROM"),
                tr("Подходящие ROM-файлы в выбранной папке не найдены."),
            )
            return

        res = merge_scanned_playlist_items(
            self._doc,
            scanned,
            retroarch_dir=ra_dir,
            scanned_dir=Path(chosen),
            prefix_override=prefix_override,
            update_existing=update_existing,
            remove_missing=remove_missing,
            arcade_dat_map=arcade_dat_map,
        )
        if res.added > 0 or res.updated > 0 or res.removed > 0:
            self._mark_dirty(True)
            self._rebuild_table()
        QMessageBox.information(
            self,
            tr("Сканирование ROM"),
            tr(
                "Найдено ROM: {found} | Добавлено: {added} | Обновлено: {updated} | Удалено: {removed}",
                found=len(scanned),
                added=res.added,
                updated=res.updated,
                removed=res.removed,
            ),
        )

    def _on_save_playlist(self) -> bool:
        if self._doc is None:
            return False
        try:
            save_playlist_document(self._doc)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), tr("Не удалось сохранить плейлист:\n{error}", error=exc))
            return False
        if self._pending_thumb_renames and self.config.is_valid_retroarch_dir():
            ra_dir = Path(self.config.retroarch_dir)
            for pl_name, old_lbl, new_lbl in self._pending_thumb_renames:
                try:
                    sync_renamed_thumbnails(ra_dir, pl_name, old_lbl, new_lbl)
                except OSError:
                    pass
        if self._pending_overlay_migrations and self.config.is_valid_retroarch_dir():
            ra_dir = Path(self.config.retroarch_dir)
            for pl_name, rom_path, label, old_dir, new_dir in self._pending_overlay_migrations:
                try:
                    sync_game_overlay_on_core_change(
                        ra_dir,
                        rom_path,
                        label,
                        pl_name,
                        old_dir,
                        new_dir,
                        legacy_arcade_names=self.config.legacy_arcade_config_names,
                    )
                except OSError:
                    pass
        self._pending_thumb_renames.clear()
        self._pending_overlay_migrations.clear()
        self._dirty = False
        self._recompute_health()
        self._rebuild_table()
        self._update_excludes_button()
        self._update_status_label()
        self._update_controls_enabled()
        self.playlists_modified.emit()
        return True

    def _on_revert_playlist(self) -> None:
        if self._doc is None:
            return
        if self._dirty and not confirm_destructive(
            self,
            tr("Отменить изменения"),
            tr(
                "Отменить все несохранённые изменения в плейлисте «{name}»?",
                name=self._doc.file_path.name,
            ),
        ):
            return
        self._dirty = False
        self._pending_thumb_renames.clear()
        self._pending_overlay_migrations.clear()
        self._load_selected_playlist()

    def _on_delete_playlist(self) -> None:
        if self._doc is None:
            return
        if not confirm_destructive(
            self,
            tr("Удалить плейлист"),
            tr("Удалить файл плейлиста «{name}»?", name=self._doc.file_path.name),
        ):
            return
        try:
            delete_playlist(self._doc.file_path)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self._doc = None
        self._dirty = False
        self.playlists_modified.emit()

    def _playlist_fallback_core_dir(self) -> str:
        if self._doc is None or not self.config.is_valid_retroarch_dir():
            return ""
        ra_dir = Path(self.config.retroarch_dir)
        base_fallback = detect_core_dir_for_playlist(
            ra_dir,
            PlaylistInfo(name=self._doc.name, file_path=self._doc.file_path, games=[]),
        )
        return resolve_core_dir_for_core_spec(
            ra_dir,
            self._doc.default_core_path,
            self._doc.default_core_name,
            fallback_core_dir=base_fallback,
        )

    def _queue_overlay_migration(
        self,
        item: PlaylistItemRecord,
        old_cp: str,
        old_cn: str,
        new_cp: str,
        new_cn: str,
    ) -> None:
        if self._doc is None or not self.config.is_valid_retroarch_dir():
            return
        ra_dir = Path(self.config.retroarch_dir)
        pl_fallback = self._playlist_fallback_core_dir()
        old_dir = resolve_core_dir_for_core_spec(
            ra_dir, old_cp, old_cn, fallback_core_dir=pl_fallback
        )
        new_dir = resolve_core_dir_for_core_spec(
            ra_dir, new_cp, new_cn, fallback_core_dir=pl_fallback
        )
        if old_dir and new_dir and old_dir.casefold() != new_dir.casefold():
            self._pending_overlay_migrations.append(
                (self._doc.name, item.path, item.label, old_dir, new_dir)
            )

    def _on_apply_core_all(self) -> None:
        if self._doc is None:
            return
        cp, cn = _selected_core_pair(self.def_core_combo)
        for item in self._doc.items:
            if item.core_path != cp or item.core_name != cn:
                self._queue_overlay_migration(item, item.core_path, item.core_name, cp, cn)
        changed = bulk_set_core(self._doc, cp, cn, update_items=True)
        if changed:
            self._mark_dirty(True)
            self._rebuild_table()

    def _apply_core_to_indices(self, sel: list[int], cp: str, cn: str) -> bool:
        if self._doc is None or not sel:
            return False
        changed = False
        for idx in sel:
            item = self._doc.items[idx]
            if item.core_path != cp or item.core_name != cn:
                self._queue_overlay_migration(item, item.core_path, item.core_name, cp, cn)
                item.core_path = cp
                item.core_name = cn
                changed = True
        if changed:
            self._mark_dirty(True)
            self._rebuild_table()
            self.table.blockSignals(True)
            try:
                sel_model = self.table.selectionModel()
                flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
                for doc_idx in sel:
                    if doc_idx in self._visible_indices:
                        r = self._visible_indices.index(doc_idx)
                        sel_model.select(self.table.model().index(r, 0), flags)
            finally:
                self.table.blockSignals(False)
            self._sync_item_core_combo()
            self._update_controls_enabled()
        return changed

    def _on_set_selected_items_core(self) -> None:
        if self._doc is None:
            return
        sel = self._selected_doc_indices()
        if not sel:
            return
        cp, cn = _selected_core_pair(self.item_core_combo)
        self._apply_core_to_indices(sel, cp, cn)

    def _on_choose_core_for_selected(self) -> None:
        if self._doc is None:
            return
        sel = self._selected_doc_indices()
        if not sel:
            return
        if not self._installed_cores and self.config.is_valid_retroarch_dir():
            self._refresh_installed_cores_combo()
        first = self._doc.items[sel[0]]
        first_cf = (first.core_path or "").strip().casefold()
        all_same = all((self._doc.items[i].core_path or "").strip().casefold() == first_cf for i in sel)
        cur_p = first.core_path if all_same else ""
        cur_n = first.core_name if all_same else ""
        dlg = _SetCoreDialog(len(sel), self._installed_cores, cur_p, cur_n, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        cp, cn = dlg.selected_core()
        self._apply_core_to_indices(sel, cp, cn)

    def _on_replace_prefix(self) -> None:
        if self._doc is None:
            return
        sample = ""
        if self._doc.items:
            p = self._doc.items[0].path.replace("\\", "/")
            if "/" in p:
                sample = p.rsplit("/", 1)[0] + "/"
        dlg = _ReplacePrefixDialog(sample_prefix=sample, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        changed = bulk_replace_path_prefix(
            self._doc,
            dlg.old_edit.text(),
            dlg.new_edit.text(),
            slash_mode=str(dlg.slash_combo.currentData() or ""),
        )
        if changed:
            self._mark_dirty(True)
            self._rebuild_table()
        QMessageBox.information(
            self,
            tr("Замена путей"),
            tr("Обновлено записей: {count}", count=changed),
        )

    def _on_match_rdb(self) -> None:
        if self._doc is None or not self.config.is_valid_retroarch_dir():
            return
        dlg = RdbMatchDialog(
            self._doc,
            Path(self.config.retroarch_dir),
            repo_overrides=self.config.repo_overrides,
            initial_rdb_path=self._rdb_overrides.get(self._doc.name),
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        chosen_rdb = dlg.selected_rdb_path()
        if chosen_rdb is not None:
            self._rdb_overrides[self._doc.name] = chosen_rdb

        renames = dlg.selected_renames()
        sync_thumbs = dlg.sync_thumbnails_enabled()
        update_db = dlg.update_db_name_enabled() and chosen_rdb is not None
        changed = 0
        for doc_idx, new_label in renames:
            if not (0 <= doc_idx < len(self._doc.items)):
                continue
            item = self._doc.items[doc_idx]
            old_label = item.label
            item_changed = False
            if new_label and new_label != old_label:
                ok_ren, _ = rename_playlist_item(
                    self._doc,
                    doc_idx,
                    new_label,
                    retroarch_dir=None,
                    sync_thumbnails=False,
                )
                if ok_ren:
                    if sync_thumbs:
                        self._pending_thumb_renames.append((self._doc.name, old_label, new_label))
                    item_changed = True
            if update_db and chosen_rdb is not None:
                target_db = f"{chosen_rdb.stem}.lpl"
                if item.db_name != target_db:
                    item.db_name = target_db
                    item_changed = True
            if item_changed:
                changed += 1

        if changed > 0:
            self._mark_dirty(True)
            self._rebuild_table()
            QMessageBox.information(
                self,
                tr("Сопоставление с базой (RDB)"),
                tr("Переименовано записей по базе RDB: {count}", count=changed),
            )
        elif chosen_rdb is not None:
            self._recompute_health()
            self._rebuild_table()
            self._update_status_label()

    def _on_edit_selected(self) -> None:
        if self._doc is None:
            return
        sel = self._selected_doc_indices()
        if not sel:
            return
        idx = sel[0]
        item = self._doc.items[idx]
        if not self._installed_cores and self.config.is_valid_retroarch_dir():
            self._refresh_installed_cores_combo()
        dlg = _EditPlaylistItemDialog(item, self._installed_cores, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        new_label = dlg.label_edit.text().strip()
        if new_label and new_label != item.label:
            old_label = item.label
            ok_ren, _ = rename_playlist_item(
                self._doc,
                idx,
                new_label,
                retroarch_dir=None,
                sync_thumbnails=False,
            )
            if ok_ren and dlg.sync_thumbs_chk.isChecked():
                self._pending_thumb_renames.append((self._doc.name, old_label, new_label))
        item.path = dlg.path_edit.text().strip()
        cp, cn = dlg.selected_core()
        if item.core_path != cp or item.core_name != cn:
            self._queue_overlay_migration(item, item.core_path, item.core_name, cp, cn)
        item.core_path = cp
        item.core_name = cn
        item.db_name = dlg.db_edit.text().strip()
        self._mark_dirty(True)
        self._rebuild_table()

    def _move_selected(self, delta: int) -> None:
        if self._doc is None:
            return
        if self.search_edit.text().strip() or str(self.filter_combo.currentData() or "all") != "all":
            return
        sel = self._selected_doc_indices()
        if len(sel) != 1:
            return
        idx = sel[0]
        target = idx + delta
        if not (0 <= target < len(self._doc.items)):
            return
        self._doc.items[idx], self._doc.items[target] = (
            self._doc.items[target],
            self._doc.items[idx],
        )
        self._mark_dirty(True)
        self._rebuild_table()
        if target in self._visible_indices:
            self.table.selectRow(self._visible_indices.index(target))

    def _on_sort_items(self) -> None:
        if self._doc is None:
            return
        if sort_playlist_items(self._doc, by="label"):
            self._mark_dirty(True)
            self._rebuild_table()

    def _on_deduplicate(self) -> None:
        if self._doc is None:
            return
        seen: set[tuple[str, str]] = set()
        dup_count = 0
        for it in self._doc.items:
            key = (
                it.path.strip().replace("\\", "/").casefold(),
                it.label.strip().casefold(),
            )
            if key in seen:
                dup_count += 1
            else:
                seen.add(key)
        if dup_count == 0:
            QMessageBox.information(
                self,
                tr("Удаление дубликатов"),
                tr("Удалено дублирующихся записей: {count}", count=0),
            )
            return
        if not confirm_destructive(
            self,
            tr("Удаление дубликатов"),
            tr("Удалить дублирующиеся записи ({count}) из плейлиста?", count=dup_count),
        ):
            return
        removed = deduplicate_playlist_items(self._doc)
        if removed > 0:
            self._mark_dirty(True)
            self._rebuild_table()
        QMessageBox.information(
            self,
            tr("Удаление дубликатов"),
            tr("Удалено дублирующихся записей: {count}", count=removed),
        )

    def _on_remove_selected(self) -> None:
        if self._doc is None:
            return
        sel = set(self._selected_doc_indices())
        if not sel:
            return
        if not confirm_destructive(
            self,
            tr("Удалить выбранные игры"),
            tr("Удалить выбранные записи ({count}) из плейлиста?", count=len(sel)),
        ):
            return
        self._doc.items = [
            it for idx, it in enumerate(self._doc.items) if idx not in sel
        ]
        self._mark_dirty(True)
        self._rebuild_table()

    def _update_excludes_button(self) -> None:
        count = len(self.config.get_playlist_excludes(self._doc.name)) if self._doc is not None else 0
        if count > 0:
            self.btn_excludes.setText(tr("Скрытые ({count})...", count=count))
        else:
            self.btn_excludes.setText(tr("Скрытые..."))

    def _on_table_context_menu(self, pos) -> None:
        if self._doc is None:
            return
        index = self.table.indexAt(pos)
        if index.isValid():
            selected_rows = {idx.row() for idx in self.table.selectionModel().selectedRows()}
            if index.row() not in selected_rows:
                self.table.selectRow(index.row())
        sel = self._selected_doc_indices()
        if not sel:
            return
        menu = QMenu(self)
        if len(sel) == 1:
            act_edit = menu.addAction(fa_icon("pen-to-square", "primary"), tr("Редактировать..."))
            act_edit.triggered.connect(self._on_edit_selected)
        core_label = (
            tr("Назначить ядро...")
            if len(sel) == 1
            else tr("Назначить ядро ({count})...", count=len(sel))
        )
        act_core = menu.addAction(fa_icon("microchip", "primary"), core_label)
        act_core.triggered.connect(self._on_choose_core_for_selected)
        excl_label = (
            tr("Исключить из плейлиста")
            if len(sel) == 1
            else tr("Исключить из плейлиста ({count})", count=len(sel))
        )
        act_exclude = menu.addAction(fa_icon("eye-slash", "warning"), excl_label)
        act_exclude.triggered.connect(self._on_exclude_selected)
        menu.addSeparator()
        act_remove = menu.addAction(fa_icon("trash", "danger"), tr("Удалить выбранные"))
        act_remove.triggered.connect(self._on_remove_selected)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _on_exclude_selected(self) -> None:
        if self._doc is None:
            return
        sel = self._selected_doc_indices()
        if not sel:
            return
        keys = [k for k in (extract_exclude_key(self._doc.items[i].path) for i in sel) if k]
        if keys:
            self.config.add_playlist_excludes(self._doc.name, keys)
            self.config.save()
        drop = set(sel)
        self._doc.items = [it for idx, it in enumerate(self._doc.items) if idx not in drop]
        self._mark_dirty(True)
        self._rebuild_table()
        self._update_excludes_button()

    def _on_manage_excludes(self) -> None:
        if self._doc is None:
            return
        dlg = _ExcludedFilesDialog(
            self._doc.name,
            self.config.get_playlist_excludes(self._doc.name),
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self.config.set_playlist_excludes(self._doc.name, dlg.excluded_entries())
        self.config.save()
        self._update_excludes_button()
