"""First-run wizard dialog for selecting RetroArch root directory and language."""

from __future__ import annotations

import os
from pathlib import Path

from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from .. import APP_NAME
from ..config import AppConfig
from ..i18n import set_language, tr
from ..profile_manager import (
    PLATFORM_PRESETS,
    DeviceProfile,
    format_platform_label,
    is_platform_coming_soon,
    profiles_from_config,
    profiles_to_config,
)
from .searchable_combo import SearchableComboBox

_NO_PROFILE_KEY = ""


def detect_candidate_retroarch_dirs() -> list[Path]:
    """Read-only probe of common RetroArch directories on this machine."""
    candidates: list[Path] = []
    seen: set[str] = set()

    raw_probes: list[Path] = [
        Path(r"C:\RetroArch-Win64"),
        Path(r"C:\RetroArch"),
        Path(r"D:\RetroArch-Win64"),
        Path(r"D:\RetroArch"),
        Path.home() / "RetroArch-Win64",
        Path.home() / "RetroArch",
        Path.home() / ".config" / "retroarch",
        Path.home() / ".var" / "app" / "org.libretro.RetroArch" / "config" / "retroarch",
        Path.home() / "snap" / "retroarch" / "current" / ".config" / "retroarch",
        Path.home() / "Library" / "Application Support" / "RetroArch",
    ]
    appdata = os.environ.get("APPDATA")
    if appdata:
        raw_probes.append(Path(appdata) / "RetroArch")

    for p in raw_probes:
        try:
            if p.is_dir():
                key = str(p).casefold()
                if key not in seen:
                    seen.add(key)
                    candidates.append(p)
        except OSError:
            continue
    return candidates


class FirstRunDialog(QDialog):
    """Startup prompt shown when RetroArch directory is not yet configured."""

    def __init__(
        self,
        config: AppConfig,
        candidates: list[Path] | None = None,
        config_path: Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self._config_path = config_path
        self._candidates = (
            candidates if candidates is not None else detect_candidate_retroarch_dirs()
        )
        self.resize(660, 440)
        self._build_ui()
        self._retranslate()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        self.welcome_lbl = QLabel()
        self.welcome_lbl.setStyleSheet("font-size: 15px; font-weight: bold;")
        root.addWidget(self.welcome_lbl)

        self.desc_lbl = QLabel()
        self.desc_lbl.setWordWrap(True)
        root.addWidget(self.desc_lbl)

        form = QFormLayout()

        self.lang_combo = SearchableComboBox()
        self.lang_combo.addItem("", "auto")
        self.lang_combo.addItem("", "en")
        self.lang_combo.addItem("", "ru")
        idx = self.lang_combo.findData(self.config.language)
        self.lang_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.lang_combo.currentIndexChanged.connect(self._on_language_changed)
        self.lang_row_lbl = QLabel()
        form.addRow(self.lang_row_lbl, self.lang_combo)

        self.mode_combo = SearchableComboBox()
        self.mode_combo.addItem("", "simple")
        self.mode_combo.addItem("", "pro")
        mode_idx = self.mode_combo.findData(self.config.ui_mode)
        self.mode_combo.setCurrentIndex(mode_idx if mode_idx >= 0 else 0)
        self.mode_row_lbl = QLabel()
        form.addRow(self.mode_row_lbl, self.mode_combo)

        path_row = QHBoxLayout()
        default_text = self.config.retroarch_dir.strip()
        if not default_text and self._candidates:
            default_text = str(self._candidates[0])
        self.path_edit = QLineEdit(default_text)
        self.btn_browse = QPushButton()
        self.btn_browse.clicked.connect(self._browse)
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(self.btn_browse)
        self.path_row_lbl = QLabel()
        form.addRow(self.path_row_lbl, path_row)

        root.addLayout(form)

        # Device selection: which device this RetroArch installation belongs to
        self.device_combo = SearchableComboBox()
        self.device_combo.addItem("", _NO_PROFILE_KEY)
        for key in PLATFORM_PRESETS:
            self.device_combo.addItem("", key)
            if is_platform_coming_soon(key):
                item = self.device_combo.model().item(self.device_combo.count() - 1)
                if item is not None:
                    item.setEnabled(False)
        self.device_combo.currentIndexChanged.connect(self._on_device_changed)
        self.device_row_lbl = QLabel()
        form.addRow(self.device_row_lbl, self.device_combo)

        self.profile_name_edit = QLineEdit()
        self.profile_name_edit.setEnabled(False)
        self.profile_name_row_lbl = QLabel()
        form.addRow(self.profile_name_row_lbl, self.profile_name_edit)

        root.addLayout(form)

        self.device_hint_lbl = QLabel()
        self.device_hint_lbl.setWordWrap(True)
        self.device_hint_lbl.setStyleSheet("color: #9aa0a6;")
        root.addWidget(self.device_hint_lbl)

        self.detected_lbl = QLabel()
        self.detected_buttons_row = QHBoxLayout()
        if self._candidates:
            root.addWidget(self.detected_lbl)
            for cand in self._candidates[:5]:
                btn = QPushButton(str(cand))
                btn.clicked.connect(lambda _=False, p=str(cand): self.path_edit.setText(p))
                self.detected_buttons_row.addWidget(btn)
            self.detected_buttons_row.addStretch()
            root.addLayout(self.detected_buttons_row)

        root.addStretch()

        bottom = QHBoxLayout()
        bottom.addStretch()
        self.btn_skip = QPushButton()
        self.btn_skip.clicked.connect(self._on_skip)
        self.btn_save = QPushButton()
        self.btn_save.setDefault(True)
        self.btn_save.clicked.connect(self._on_save)
        bottom.addWidget(self.btn_skip)
        bottom.addWidget(self.btn_save)
        root.addLayout(bottom)

    def _retranslate(self) -> None:
        self.setWindowTitle(f"{tr('Первоначальная настройка')} — {APP_NAME}")
        self.welcome_lbl.setText(tr("Добро пожаловать в {app_name}!", app_name=APP_NAME))
        self.desc_lbl.setText(
            tr(
                "Путь к папке RetroArch пока не задан. Укажите корневую папку RetroArch "
                "(на ПК, флешке PlayStation Classic / Retroboot, SD-карте PS Vita или Nintendo Switch)."
            )
        )
        self.lang_row_lbl.setText(tr("Язык интерфейса:"))
        self.lang_combo.setItemText(0, tr("Авто (язык системы)"))
        self.lang_combo.setItemText(1, tr("English"))
        self.lang_combo.setItemText(2, tr("Русский"))

        self.mode_row_lbl.setText(tr("Режим интерфейса:"))
        self.mode_combo.setItemText(0, tr("Простой (рекомендуется для новичков)"))
        self.mode_combo.setItemText(1, tr("Pro (все инструменты и вкладки)"))

        self.path_row_lbl.setText(tr("Папка RetroArch:"))
        self._retranslate_device_ui()
        self.path_edit.setPlaceholderText(tr("Укажите путь к корневой папке RetroArch..."))
        self.btn_browse.setText(tr("Обзор..."))
        self.detected_lbl.setText(tr("Обнаруженные папки RetroArch:"))
        self.btn_skip.setText(tr("Пропустить"))
        self.btn_save.setText(tr("Сохранить и продолжить"))

    def _device_label(self, key: str) -> str:
        if not key:
            return tr("Не создавать профиль (только папка)")
        return format_platform_label(key)

    def _retranslate_device_ui(self) -> None:
        self.device_row_lbl.setText(tr("Устройство:"))
        self.profile_name_row_lbl.setText(tr("Название профиля:"))
        self.profile_name_edit.setPlaceholderText(tr("Например: Мой Switch"))
        for i in range(self.device_combo.count()):
            self.device_combo.setItemText(
                i, self._device_label(str(self.device_combo.itemData(i) or ""))
            )
        self._update_device_hint()

    def _selected_device_key(self) -> str:
        return str(self.device_combo.currentData() or "")

    def _update_device_hint(self) -> None:
        key = self._selected_device_key()
        if not key:
            self.device_hint_lbl.setText(
                tr(
                    "Профиль устройства задаёт формат путей к ROM и ядрам. "
                    "Его можно создать позже в «Инструменты → Профили»."
                )
            )
        elif key == "switch":
            self.device_hint_lbl.setText(
                tr(
                    "Укажите папку RetroArch на microSD-карте (подключённой как диск). "
                    "Режим USB MTP можно настроить позже в «Инструменты → Профили»."
                )
            )
        else:
            self.device_hint_lbl.setText(
                tr("Будет создан профиль устройства и выбран активным.")
            )

    def _on_device_changed(self) -> None:
        key = self._selected_device_key()
        auto_names = {format_platform_label(k) for k in PLATFORM_PRESETS} | {""}
        if self.profile_name_edit.text().strip() in auto_names:
            self.profile_name_edit.setText(format_platform_label(key) if key else "")
        self.profile_name_edit.setEnabled(bool(key))
        self._update_device_hint()

    def _create_device_profile(self, retroarch_dir: str) -> None:
        key = self._selected_device_key()
        meta = PLATFORM_PRESETS.get(key)
        if not key or not meta:
            return
        name = self.profile_name_edit.text().strip() or format_platform_label(key)
        profile = DeviceProfile(
            name=name,
            retroarch_dir=retroarch_dir,
            platform=key,
            roms_prefix=str(meta["roms_prefix"]),
            cores_prefix=str(meta["cores_prefix"]),
            core_ext=str(meta["core_ext"]),
            legacy_arcade_config_names=bool(meta["legacy_arcade_config_names"]),
            connection_type="local",
        )
        existing = [
            p
            for p in profiles_from_config(self.config)
            if p.name.casefold() != name.casefold()
        ]
        existing.append(profile)
        profiles_to_config(self.config, existing, active_name=name)
        self.config.legacy_arcade_config_names = profile.legacy_arcade_config_names

    def _on_language_changed(self) -> None:
        lang = str(self.lang_combo.currentData() or "auto")
        self.config.language = lang
        set_language(lang)
        self._retranslate()

    def _browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            tr("Выберите корневую папку RetroArch"),
            self.path_edit.text().strip(),
        )
        if chosen:
            self.path_edit.setText(chosen)

    def _on_skip(self) -> None:
        self.config.language = str(self.lang_combo.currentData() or "auto")
        set_language(self.config.language)
        self.reject()

    def _on_save(self) -> None:
        chosen = self.path_edit.text().strip()
        if not chosen:
            QMessageBox.information(
                self,
                APP_NAME,
                tr("Укажите папку RetroArch или нажмите «Пропустить»."),
            )
            return
        if not Path(chosen).is_dir():
            reply = QMessageBox.question(
                self,
                APP_NAME,
                tr(
                    "Указанная папка не существует:\n{path}\n\nВсё равно сохранить этот путь?",
                    path=chosen,
                ),
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        self.config.retroarch_dir = chosen
        self.config.language = str(self.lang_combo.currentData() or "auto")
        self.config.ui_mode = str(self.mode_combo.currentData() or "simple")
        set_language(self.config.language)
        self._create_device_profile(chosen)
        try:
            if self._config_path is not None:
                self.config.save(self._config_path)
            else:
                self.config.save()
        except OSError as exc:
            QMessageBox.warning(
                self,
                tr("Ошибка"),
                tr("Не удалось сохранить настройки:\n{error}", error=exc),
            )
            return
        self.accept()
