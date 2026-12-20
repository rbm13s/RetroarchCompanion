"""Dialog for managing device profiles and exporting playlists across platforms."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..config import AppConfig, PROJECT_ROOT
from ..i18n import tr
from ..mtp_manager import MtpStorage, is_mtp_supported, slugify_device_name
from ..playlist_parser import discover_playlists
from ..operation_history import OperationHistory
from ..profile_manager import (
    LEGACY_CONFIG_NAMES_TOOLTIP,
    PLATFORM_PRESETS,
    DeviceProfile,
    export_playlist_for_profile,
    format_platform_label,
    is_platform_coming_soon,
    profiles_from_config,
    profiles_to_config,
    preview_playlist_export,
)
from .deploy_dialog import DeployDialog
from .icons import fa_icon
from .mtp_dialog import _MtpDiscoverWorker
from .qt_utils import (
    configure_resizable_table,
    confirm_destructive,
    reorder_list_inplace,
    stop_worker_safely,
)
from .searchable_combo import SearchableComboBox


class ProfilesDialog(QDialog):
    """Manage RetroArch device profiles and migrate .lpl playlists across devices."""

    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        self.profiles = profiles_from_config(config)
        self.activated_profile: DeviceProfile | None = None
        self.active_profile_modified: bool = False
        self._mtp_discover_worker: _MtpDiscoverWorker | None = None
        self._stopping = False

        is_pro = (config.ui_mode or "pro").strip().lower() == "pro"
        self.setWindowTitle(
            tr("Профили устройств и перенос плейлистов")
            if is_pro
            else tr("Профили устройств")
        )
        self.setWindowIcon(fa_icon("hard-drive", "primary"))
        self.resize(960, 560)

        self._build_ui()
        self.tabs.setTabVisible(1, is_pro)
        self.btn_deploy.setVisible(is_pro)
        self._refresh_table()
        if is_pro:
            self._refresh_migrate_combos()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_profiles_tab()
        self._build_migrate_tab()

        bottom = QHBoxLayout()
        self.btn_deploy = QPushButton(tr("Выгрузить на устройство..."))
        self.btn_deploy.setIcon(fa_icon("rocket", "accent"))
        self.btn_deploy.clicked.connect(self._open_deploy_dialog)
        bottom.addWidget(self.btn_deploy)
        bottom.addStretch()
        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(self.accept)
        bottom.addWidget(btn_close)
        root.addLayout(bottom)

    def _open_deploy_dialog(self) -> None:
        DeployDialog(self.config, parent=self).exec()

    def _build_profiles_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left = QWidget()
        lv = QVBoxLayout(left)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(
            [tr("Профиль"), tr("Платформа"), tr("Папка RetroArch")]
        )
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.table,
            [130, 110, 210],
            on_sort=lambda perm: reorder_list_inplace(self.profiles, perm),
        )
        self.table.itemSelectionChanged.connect(self._on_profile_selected)
        lv.addWidget(self.table, 1)

        l_btns = QHBoxLayout()
        btn_new = QPushButton(tr("Новый"))
        btn_new.setIcon(fa_icon("plus", "success"))
        btn_new.clicked.connect(self._new_profile_form)
        l_btns.addWidget(btn_new)

        self.btn_activate = QPushButton(tr("Переключиться"))
        self.btn_activate.setIcon(fa_icon("right-left", "primary"))
        self.btn_activate.clicked.connect(self._activate_selected)
        l_btns.addWidget(self.btn_activate)

        self.btn_delete = QPushButton(tr("Удалить"))
        self.btn_delete.setIcon(fa_icon("trash", "danger"))
        self.btn_delete.clicked.connect(self._delete_selected)
        l_btns.addWidget(self.btn_delete)
        lv.addLayout(l_btns)
        splitter.addWidget(left)

        right = QWidget()
        rv = QVBoxLayout(right)
        form = QFormLayout()

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText(
            tr("Например: Основная флешка (E:) или Резервная (F:)")
        )
        form.addRow(tr("Название профиля:"), self.name_edit)

        self.dir_label = QLabel(tr("Папка RetroArch:"))
        self.dir_widget = QWidget()
        dir_row = QHBoxLayout(self.dir_widget)
        dir_row.setContentsMargins(0, 0, 0, 0)
        self.dir_edit = QLineEdit(self.config.retroarch_dir)
        dir_row.addWidget(self.dir_edit, 1)
        btn_browse = QPushButton(tr("Обзор..."))
        btn_browse.setIcon(fa_icon("folder-open", "folder"))
        btn_browse.clicked.connect(self._browse_profile_dir)
        dir_row.addWidget(btn_browse)
        form.addRow(self.dir_label, self.dir_widget)

        self.platform_combo = SearchableComboBox()
        for key in PLATFORM_PRESETS:
            self.platform_combo.addItem(format_platform_label(key), key)
            if is_platform_coming_soon(key):
                item = self.platform_combo.model().item(self.platform_combo.count() - 1)
                if item is not None:
                    item.setEnabled(False)
        self.platform_combo.activated.connect(self._apply_platform_preset)
        self.platform_combo.currentIndexChanged.connect(self._apply_platform_preset)
        form.addRow(tr("Платформа:"), self.platform_combo)

        # Switch connection mode (microSD direct vs USB MTP)
        self.connection_label = QLabel(tr("Способ подключения:"))
        self.connection_combo = SearchableComboBox()
        self.connection_combo.addItem(tr("microSD / Локальная папка"), "local")
        self.connection_combo.addItem(tr("USB MTP (медленно, рекомендуется microSD)"), "mtp")
        self.connection_combo.currentIndexChanged.connect(self._on_connection_mode_changed)
        form.addRow(self.connection_label, self.connection_combo)

        self.mtp_device_label = QLabel(tr("MTP-устройство:"))
        self.mtp_device_widget = QWidget()
        mtp_dev_row = QHBoxLayout(self.mtp_device_widget)
        mtp_dev_row.setContentsMargins(0, 0, 0, 0)
        self.mtp_device_combo = SearchableComboBox()
        self.mtp_device_combo.currentIndexChanged.connect(self._on_mtp_device_selected)
        mtp_dev_row.addWidget(self.mtp_device_combo, 1)
        self.btn_mtp_detect = QPushButton(tr("Найти"))
        self.btn_mtp_detect.setIcon(fa_icon("arrows-rotate", "primary"))
        self.btn_mtp_detect.setEnabled(is_mtp_supported())
        self.btn_mtp_detect.clicked.connect(self._start_mtp_discover)
        mtp_dev_row.addWidget(self.btn_mtp_detect)
        form.addRow(self.mtp_device_label, self.mtp_device_widget)

        self.mtp_subpath_label = QLabel(tr("Папка RetroArch на MTP:"))
        self.mtp_subpath_edit = QLineEdit("retroarch")
        form.addRow(self.mtp_subpath_label, self.mtp_subpath_edit)

        self.roms_prefix_edit = QLineEdit("/media/roms")
        form.addRow(tr("Префикс путей ROM:"), self.roms_prefix_edit)

        self.cores_prefix_edit = QLineEdit("/media/retroarch/cores")
        form.addRow(tr("Папка ядер (.lpl):"), self.cores_prefix_edit)

        self.core_ext_edit = QLineEdit(".so")
        form.addRow(tr("Суффикс/расширение ядра:"), self.core_ext_edit)

        self.chk_legacy = QCheckBox(tr("Использовать старые имена конфигов"))
        self.chk_legacy.setToolTip(tr(LEGACY_CONFIG_NAMES_TOOLTIP))
        self.chk_legacy.setChecked(self.config.legacy_arcade_config_names)
        form.addRow("", self.chk_legacy)
        if not self.profiles:
            self._apply_platform_preset()
        rv.addLayout(form)

        btn_save_row = QHBoxLayout()
        btn_save = QPushButton(tr("Сохранить профиль"))
        btn_save.setIcon(fa_icon("floppy-disk", "success"))
        btn_save.clicked.connect(self._save_profile)
        btn_save_row.addWidget(btn_save)
        btn_save_row.addStretch()
        rv.addLayout(btn_save_row)
        rv.addStretch()

        splitter.addWidget(right)
        splitter.setSizes([460, 460])
        layout.addWidget(splitter, 1)
        self.tabs.addTab(tab, fa_icon("hard-drive", "primary"), tr("Профили устройств"))

    def _build_migrate_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        info = QLabel(
            tr(
                "Конвертирует выбранный .lpl плейлист под другое устройство "
                "(заменяет префикс путей к ROM и пути/расширения ядер)."
            )
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        form = QFormLayout()
        self.mig_lpl_combo = SearchableComboBox()
        self.mig_lpl_combo.currentIndexChanged.connect(self._refresh_migration_preview)
        form.addRow(tr("Исходный плейлист:"), self.mig_lpl_combo)

        self.mig_src_roms_edit = QLineEdit("/media/roms")
        form.addRow(tr("Текущий префикс ROM:"), self.mig_src_roms_edit)

        self.mig_target_profile_combo = SearchableComboBox()
        self.mig_target_profile_combo.currentIndexChanged.connect(self._on_target_profile_changed)
        form.addRow(tr("Целевой профиль:"), self.mig_target_profile_combo)

        self.mig_dst_roms_edit = QLineEdit("C:/ROMs")
        form.addRow(tr("Новый префикс ROM:"), self.mig_dst_roms_edit)

        self.mig_dst_cores_edit = QLineEdit("cores")
        form.addRow(tr("Новая папка ядер:"), self.mig_dst_cores_edit)

        self.mig_dst_ext_edit = QLineEdit(".dll")
        form.addRow(tr("Расширение ядер:"), self.mig_dst_ext_edit)

        out_row = QHBoxLayout()
        self.mig_out_dir_edit = QLineEdit()
        out_row.addWidget(self.mig_out_dir_edit, 1)
        btn_out = QPushButton(tr("Обзор..."))
        btn_out.setIcon(fa_icon("folder-open", "folder"))
        btn_out.clicked.connect(self._browse_mig_out_dir)
        out_row.addWidget(btn_out)
        form.addRow(tr("Куда сохранить .lpl:"), out_row)

        self.chk_strip_km = QCheckBox(
            tr("Убирать префикс km_ у имён ядер (для всех платформ, кроме PS Classic)")
        )
        self.chk_strip_km.setChecked(True)
        self.chk_strip_km.stateChanged.connect(self._refresh_migration_preview)
        form.addRow("", self.chk_strip_km)
        layout.addLayout(form)

        btn_row = QHBoxLayout()
        self.btn_export = QPushButton(tr("Экспортировать .lpl для профиля"))
        self.btn_export.setIcon(fa_icon("file-export", "primary"))
        self.btn_export.clicked.connect(self._export_playlist)
        btn_row.addWidget(self.btn_export)
        btn_row.addStretch()
        layout.addLayout(btn_row)
        self.mig_preview_summary = QLabel(tr("Предпросмотр преобразования путей"))
        layout.addWidget(self.mig_preview_summary)
        self.mig_preview_table = QTableWidget(0, 5)
        self.mig_preview_table.setHorizontalHeaderLabels([
            tr("Запись"), tr("Путь ROM: было → будет"),
            tr("Ядро: было → будет"), tr("Проверка"), tr("Статус"),
        ])
        configure_resizable_table(self.mig_preview_table, [150, 300, 270, 100, 220])
        self.mig_preview_table.setMaximumHeight(190)
        layout.addWidget(self.mig_preview_table)
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(250)
        self._preview_timer.timeout.connect(self._refresh_migration_preview)
        for editor in (self.mig_src_roms_edit, self.mig_dst_roms_edit,
                       self.mig_dst_cores_edit, self.mig_dst_ext_edit):
            editor.textChanged.connect(self._preview_timer.start)
        layout.addStretch()

        self.tabs.addTab(tab, fa_icon("right-left", "accent"), tr("Перенос плейлиста"))

    def _save_config(self) -> None:
        try:
            self.config.save()
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))

    def _refresh_table(self) -> None:
        cur_row = self.table.currentRow()
        prev_name = (
            self.profiles[cur_row].name
            if 0 <= cur_row < len(self.profiles)
            else ""
        )
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.profiles))
        for row, p in enumerate(self.profiles):
            mark = "★ " if p.name == self.config.active_profile else ""
            self.table.setItem(row, 0, QTableWidgetItem(mark + p.name))
            preset_lbl = str(PLATFORM_PRESETS.get(p.platform, {}).get("label") or p.platform)
            if p.connection_type == "mtp":
                preset_lbl += " (MTP)"
                loc_display = (
                    f"MTP: {p.mtp_device} / {p.mtp_storage} / {p.mtp_subpath}"
                    if p.mtp_device and p.mtp_storage
                    else f"MTP: {p.mtp_subpath}"
                )
            else:
                loc_display = p.retroarch_dir
            self.table.setItem(row, 1, QTableWidgetItem(preset_lbl))
            self.table.setItem(row, 2, QTableWidgetItem(loc_display))
        self.table.blockSignals(False)
        has_rows = bool(self.profiles)
        self.btn_activate.setEnabled(has_rows)
        self.btn_delete.setEnabled(has_rows)
        if has_rows:
            target_row = 0
            if prev_name:
                for idx, p in enumerate(self.profiles):
                    if p.name == prev_name:
                        target_row = idx
                        break
            self.table.selectRow(target_row)
            self._on_profile_selected()

    def _on_profile_selected(self) -> None:
        row = self.table.currentRow()
        if not (0 <= row < len(self.profiles)):
            return
        p = self.profiles[row]
        self.name_edit.setText(p.name)
        self.dir_edit.setText(p.retroarch_dir)
        self.platform_combo.blockSignals(True)
        idx = self.platform_combo.findData(p.platform)
        if idx >= 0:
            self.platform_combo.setCurrentIndex(idx)
        self.platform_combo.blockSignals(False)
        self.connection_combo.blockSignals(True)
        c_idx = self.connection_combo.findData(p.connection_type if p.platform == "switch" else "local")
        self.connection_combo.setCurrentIndex(c_idx if c_idx >= 0 else 0)
        self.connection_combo.blockSignals(False)
        self.mtp_subpath_edit.setText(p.mtp_subpath or "retroarch")
        if p.mtp_device and p.mtp_storage:
            st = MtpStorage(
                device_name=p.mtp_device,
                storage_name=p.mtp_storage,
                retroarch_subpath=p.mtp_subpath or "retroarch",
                has_retroarch=True,
            )
            self._ensure_mtp_combo_has(st)
        self.roms_prefix_edit.setText(p.roms_prefix)
        self.cores_prefix_edit.setText(p.cores_prefix)
        self.core_ext_edit.setText(p.core_ext)
        self.chk_legacy.setChecked(p.legacy_arcade_config_names)
        self._update_connection_ui()

    def _new_profile_form(self) -> None:
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)
        self.name_edit.clear()
        self.dir_edit.clear()
        self._apply_platform_preset()
        self.name_edit.setFocus()

    def _browse_profile_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, tr("Выберите корневую папку RetroArch"), self.dir_edit.text()
        )
        if chosen:
            self.dir_edit.setText(chosen)

    def _ensure_mtp_combo_has(self, storage: MtpStorage) -> None:
        self.mtp_device_combo.blockSignals(True)
        try:
            for i in range(self.mtp_device_combo.count()):
                d = self.mtp_device_combo.itemData(i)
                if (
                    isinstance(d, MtpStorage)
                    and d.device_name == storage.device_name
                    and d.storage_name == storage.storage_name
                ):
                    self.mtp_device_combo.setCurrentIndex(i)
                    return
            self.mtp_device_combo.addItem(storage.display_label, storage)
            self.mtp_device_combo.setCurrentIndex(self.mtp_device_combo.count() - 1)
        finally:
            self.mtp_device_combo.blockSignals(False)

    def _update_connection_ui(self) -> None:
        is_switch = str(self.platform_combo.currentData() or "") == "switch"
        if not is_switch and self.connection_combo.currentData() != "local":
            self.connection_combo.blockSignals(True)
            self.connection_combo.setCurrentIndex(0)
            self.connection_combo.blockSignals(False)
        is_mtp = is_switch and str(self.connection_combo.currentData() or "local") == "mtp"
        self.connection_label.setVisible(is_switch)
        self.connection_combo.setVisible(is_switch)
        self.mtp_device_label.setVisible(is_mtp)
        self.mtp_device_widget.setVisible(is_mtp)
        self.mtp_subpath_label.setVisible(is_mtp)
        self.mtp_subpath_edit.setVisible(is_mtp)
        self.dir_label.setVisible(not is_mtp)
        self.dir_widget.setVisible(not is_mtp)

    def _on_connection_mode_changed(self) -> None:
        self._update_connection_ui()
        is_mtp = (
            str(self.platform_combo.currentData() or "") == "switch"
            and str(self.connection_combo.currentData() or "local") == "mtp"
        )
        if is_mtp and self.mtp_device_combo.count() == 0 and is_mtp_supported():
            self._start_mtp_discover()

    def _on_mtp_device_selected(self) -> None:
        pass

    def _start_mtp_discover(self) -> None:
        if self._mtp_discover_worker is not None:
            stop_worker_safely(self._mtp_discover_worker, timeout_ms=1000)
            self._mtp_discover_worker = None
        self.btn_mtp_detect.setEnabled(False)
        w = _MtpDiscoverWorker(parent=self)
        w.finished_scan.connect(self._on_mtp_discover_done)
        w.finished.connect(w.deleteLater)
        self._mtp_discover_worker = w
        w.start()

    def _on_mtp_discover_done(self, storages: list[MtpStorage]) -> None:
        self._mtp_discover_worker = None
        if self._stopping:
            return
        self.btn_mtp_detect.setEnabled(is_mtp_supported())
        prev = self.mtp_device_combo.currentData()
        self.mtp_device_combo.blockSignals(True)
        self.mtp_device_combo.clear()
        for st in storages:
            self.mtp_device_combo.addItem(st.display_label, st)
        if isinstance(prev, MtpStorage):
            for i, st in enumerate(storages):
                if st.device_name == prev.device_name and st.storage_name == prev.storage_name:
                    self.mtp_device_combo.setCurrentIndex(i)
                    break
        self.mtp_device_combo.blockSignals(False)
        if storages:
            self._on_mtp_device_selected()

    def _apply_platform_preset(self) -> None:
        key = str(self.platform_combo.currentData() or "custom")
        meta = PLATFORM_PRESETS.get(key)
        if not meta:
            return
        self.roms_prefix_edit.setText(str(meta["roms_prefix"]))
        self.cores_prefix_edit.setText(str(meta["cores_prefix"]))
        self.core_ext_edit.setText(str(meta["core_ext"]))
        self.chk_legacy.setChecked(bool(meta["legacy_arcade_config_names"]))
        self._update_connection_ui()

    def _save_profile(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, tr("Ошибка"), tr("Укажите название профиля."))
            return
        platform_key = str(self.platform_combo.currentData() or "custom")
        if is_platform_coming_soon(platform_key):
            QMessageBox.warning(
                self,
                tr("Ошибка"),
                tr("Эта платформа пока недоступна (Coming Soon)."),
            )
            return
        conn_type = (
            str(self.connection_combo.currentData() or "local")
            if platform_key == "switch"
            else "local"
        )
        mtp_dev = ""
        mtp_st = ""
        mtp_sub = "retroarch"
        ra_dir_val = self.dir_edit.text().strip()
        if conn_type == "mtp":
            sel_st = self.mtp_device_combo.currentData()
            if isinstance(sel_st, MtpStorage):
                mtp_dev = sel_st.device_name
                mtp_st = sel_st.storage_name
            mtp_sub = self.mtp_subpath_edit.text().strip().strip("/\\") or "retroarch"
            slug = slugify_device_name(name or mtp_dev or "Switch")
            ra_dir_val = str(PROJECT_ROOT / "cache" / "mtp_mirrors" / slug / "retroarch")
            try:
                Path(ra_dir_val).mkdir(parents=True, exist_ok=True)
            except OSError:
                pass

        prof = DeviceProfile(
            name=name,
            retroarch_dir=ra_dir_val,
            platform=platform_key,
            roms_prefix=self.roms_prefix_edit.text().strip(),
            cores_prefix=self.cores_prefix_edit.text().strip(),
            core_ext=self.core_ext_edit.text().strip() or ".so",
            legacy_arcade_config_names=self.chk_legacy.isChecked(),
            connection_type=conn_type,
            mtp_device=mtp_dev,
            mtp_storage=mtp_st,
            mtp_subpath=mtp_sub,
        )
        replaced = False
        for i, existing in enumerate(self.profiles):
            if existing.name.casefold() == name.casefold():
                self.profiles[i] = prof
                replaced = True
                break
        if not replaced:
            self.profiles.append(prof)
        if name.casefold() == self.config.active_profile.casefold():
            self.active_profile_modified = True
        profiles_to_config(self.config, self.profiles, self.config.active_profile)
        self._save_config()
        self._refresh_table()
        self._refresh_migrate_combos()

    def _delete_selected(self) -> None:
        row = self.table.currentRow()
        if not (0 <= row < len(self.profiles)):
            return
        prof = self.profiles[row]
        if not confirm_destructive(
            self,
            tr("Удалить профиль"),
            tr("Удалить профиль устройства «{name}»?", name=prof.name),
        ):
            return
        del self.profiles[row]
        if (
            self.activated_profile is not None
            and self.activated_profile.name.casefold() == prof.name.casefold()
        ):
            self.activated_profile = None
        active = self.config.active_profile
        if active.casefold() == prof.name.casefold():
            active = ""
        profiles_to_config(self.config, self.profiles, active)
        self._save_config()
        self._refresh_table()
        self._refresh_migrate_combos()

    def _activate_selected(self) -> None:
        row = self.table.currentRow()
        if not (0 <= row < len(self.profiles)):
            return
        prof = self.profiles[row]
        if prof.connection_type == "mtp" and prof.retroarch_dir:
            try:
                Path(prof.retroarch_dir).mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
        if not prof.retroarch_dir or not Path(prof.retroarch_dir).is_dir():
            QMessageBox.warning(
                self,
                tr("Папка не найдена"),
                tr("Директория не существует:\n{path}", path=prof.retroarch_dir),
            )
            return
        self.config.retroarch_dir = prof.retroarch_dir
        self.config.legacy_arcade_config_names = prof.legacy_arcade_config_names
        profiles_to_config(self.config, self.profiles, prof.name)
        self._save_config()
        self.activated_profile = prof
        self._refresh_table()
        self._refresh_migrate_combos()
        QMessageBox.information(
            self,
            tr("Профиль активирован"),
            tr("Активный профиль: {name}\nПапка: {path}", name=prof.name, path=prof.retroarch_dir),
        )

    def _refresh_migrate_combos(self) -> None:
        self.mig_lpl_combo.clear()
        if self.config.is_valid_retroarch_dir():
            for p in discover_playlists(self.config.playlists_dir):
                self.mig_lpl_combo.addItem(p.name, p)

        self.mig_target_profile_combo.blockSignals(True)
        self.mig_target_profile_combo.clear()
        for p in self.profiles:
            self.mig_target_profile_combo.addItem(p.name, p)
        for key, meta in PLATFORM_PRESETS.items():
            if key == "custom":
                continue
            preset_prof = DeviceProfile(
                name=str(meta["label"]),
                retroarch_dir="",
                platform=key,
                roms_prefix=str(meta["roms_prefix"]),
                cores_prefix=str(meta["cores_prefix"]),
                core_ext=str(meta["core_ext"]),
                legacy_arcade_config_names=bool(meta["legacy_arcade_config_names"]),
            )
            self.mig_target_profile_combo.addItem(f"[{format_platform_label(key)}]", preset_prof)
            if is_platform_coming_soon(key):
                item = self.mig_target_profile_combo.model().item(
                    self.mig_target_profile_combo.count() - 1
                )
                if item is not None:
                    item.setEnabled(False)
        self.mig_target_profile_combo.blockSignals(False)
        self._on_target_profile_changed()

    def _on_target_profile_changed(self) -> None:
        data = self.mig_target_profile_combo.currentData()
        if not isinstance(data, DeviceProfile):
            return
        for ed in (
            self.mig_dst_roms_edit,
            self.mig_dst_cores_edit,
            self.mig_dst_ext_edit,
            self.mig_out_dir_edit,
            self.chk_strip_km,
        ):
            ed.blockSignals(True)
        try:
            if data.roms_prefix:
                self.mig_dst_roms_edit.setText(data.roms_prefix)
            self.mig_dst_cores_edit.setText(data.cores_prefix)
            self.mig_dst_ext_edit.setText(data.core_ext)
            if data.retroarch_dir:
                self.mig_out_dir_edit.setText(str(Path(data.retroarch_dir) / "playlists"))
            if data.platform != "custom":
                self.chk_strip_km.setChecked(data.platform != "psc")
        finally:
            for ed in (
                self.mig_dst_roms_edit,
                self.mig_dst_cores_edit,
                self.mig_dst_ext_edit,
                self.mig_out_dir_edit,
                self.chk_strip_km,
            ):
                ed.blockSignals(False)
        self._preview_timer.stop()
        self._refresh_migration_preview()

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        self._preview_timer.stop()
        if self._mtp_discover_worker is not None:
            stop_worker_safely(self._mtp_discover_worker, timeout_ms=1500)
            self._mtp_discover_worker = None

    def done(self, result: int) -> None:
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._stop_workers()
        super().closeEvent(event)

    def _refresh_migration_preview(self, *_args) -> None:
        src = self.mig_lpl_combo.currentData()
        self.mig_preview_table.setRowCount(0)
        if not isinstance(src, Path) or not src.is_file():
            self.mig_preview_summary.setText(tr("Выберите исходный плейлист для предпросмотра"))
            return
        try:
            rows = preview_playlist_export(
                src,
                src_roms_prefix=self.mig_src_roms_edit.text().strip(),
                dst_roms_prefix=self.mig_dst_roms_edit.text().strip(),
                target_cores_prefix=self.mig_dst_cores_edit.text().strip(),
                target_core_ext=self.mig_dst_ext_edit.text().strip(),
                strip_km_prefix=self.chk_strip_km.isChecked(),
            )
        except (OSError, ValueError) as exc:
            self.mig_preview_summary.setText(tr("Не удалось построить предпросмотр: {error}", error=exc))
            return
        self.mig_preview_table.setRowCount(len(rows))
        for row, change in enumerate(rows):
            old_rom = change.old_rom_path or "—"
            new_rom = change.new_rom_path or "—"
            old_core = change.old_core_path or "—"
            new_core = change.new_core_path or "—"
            verification = {
                "unverified": tr("Не проверено на целевой платформе"),
                "source_prefix_mismatch": tr("ROM не совпадает с исходным префиксом"),
            }.get(change.verification, tr("Без изменений"))
            values = (
                change.label if change.item_index is not None else tr("Ядро по умолчанию"),
                f"{old_rom} → {new_rom}", f"{old_core} → {new_core}",
                verification, tr("Преобразовано") if change.verification == "unverified" else tr("Не преобразовано"),
            )
            for col, value in enumerate(values):
                self.mig_preview_table.setItem(row, col, QTableWidgetItem(value))
        self.mig_preview_summary.setText(tr(
            "Предпросмотр: изменений путей {count}; целевые ядра и пути не проверены на устройстве",
            count=sum(1 for row in rows if row.verification == "unverified"),
        ))

    def _browse_mig_out_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, tr("Выберите папку для сохранения .lpl"), self.mig_out_dir_edit.text()
        )
        if chosen:
            self.mig_out_dir_edit.setText(chosen)

    def _export_playlist(self) -> None:
        src = self.mig_lpl_combo.currentData()
        if not isinstance(src, Path) or not src.is_file():
            QMessageBox.warning(self, tr("Ошибка"), tr("Выберите исходный плейлист."))
            return
        out_dir_str = self.mig_out_dir_edit.text().strip()
        if not out_dir_str:
            QMessageBox.warning(self, tr("Ошибка"), tr("Укажите папку для сохранения .lpl."))
            return
        dst = Path(out_dir_str) / src.name
        if dst.is_file():
            if not confirm_destructive(
                self,
                tr("Перезаписать плейлист"),
                tr("Файл уже существует:\n{path}\nПерезаписать?", path=dst),
            ):
                return
        try:
            history = OperationHistory(PROJECT_ROOT / "cache" / "operation_history.json")
            with history.capture(tr("Экспорт плейлиста для платформы"), [dst]):
                changed = export_playlist_for_profile(
                    src,
                    dst,
                    src_roms_prefix=self.mig_src_roms_edit.text().strip(),
                    dst_roms_prefix=self.mig_dst_roms_edit.text().strip(),
                    target_cores_prefix=self.mig_dst_cores_edit.text().strip(),
                    target_core_ext=self.mig_dst_ext_edit.text().strip(),
                    strip_km_prefix=self.chk_strip_km.isChecked(),
                )
        except Exception as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        QMessageBox.information(
            self,
            tr("Плейлист перенесён"),
            tr("Сохранено в:\n{path}\nПреобразовано записей: {count}", path=dst, count=changed),
        )
