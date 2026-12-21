"""Application settings dialog."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
from PyQt6.QtCore import Qt

from .. import APP_NAME
from ..config import AppConfig
from ..i18n import LANGUAGE_CHOICES, set_language, tr
from ..libretro_client import LibretroClient
from ..screenscraper_client import ScreenScraperClient
from ..steamgriddb_client import SteamGridDBClient
from .icons import fa_icon
from .qt_utils import configure_resizable_table, confirm_destructive
from .searchable_combo import SearchableComboBox
from .style import apply_app_theme, muted_text_hex


class SettingsDialog(QDialog):
    """Dialog for editing RetroArch path, language, threshold, tokens, and repo mappings."""

    def __init__(
        self,
        config: AppConfig,
        client: LibretroClient,
        ss_client: ScreenScraperClient | None = None,
        sgdb_client: SteamGridDBClient | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.client = client
        self.ss_client = ss_client
        self.sgdb_client = sgdb_client
        self.cache_cleared = False
        self.language_changed = False
        self.theme_changed = False
        self._initial_language = config.language
        self._initial_theme = config.theme
        self.setWindowTitle(tr("Настройки — {app_name}", app_name=APP_NAME))
        self.setWindowIcon(fa_icon("gear", "primary"))
        self.resize(720, 680)
        self._build_ui()
        self._load_values()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        form = QFormLayout()

        path_row = QHBoxLayout()
        self.retroarch_edit = QLineEdit()
        btn_browse = QPushButton(tr("Обзор..."))
        btn_browse.setIcon(fa_icon("folder-open", "folder"))
        btn_browse.clicked.connect(self._browse_retroarch)
        path_row.addWidget(self.retroarch_edit, 1)
        path_row.addWidget(btn_browse)
        form.addRow(tr("Папка RetroArch:"), path_row)

        self.lang_combo = SearchableComboBox()
        self.lang_combo.addItem(tr("Авто (язык системы)"), "auto")
        for code, label in LANGUAGE_CHOICES:
            self.lang_combo.addItem(label, code)
        form.addRow(tr("Язык интерфейса:"), self.lang_combo)

        self.ui_mode_combo = SearchableComboBox()
        self.ui_mode_combo.addItem(tr("Простой (базовые функции)"), "simple")
        self.ui_mode_combo.addItem(tr("Pro (все инструменты и вкладки)"), "pro")
        form.addRow(tr("Режим интерфейса:"), self.ui_mode_combo)

        self.theme_combo = SearchableComboBox()
        self.theme_combo.addItem(tr("Авто (как в системе)"), "auto")
        self.theme_combo.addItem(tr("Светлая"), "light")
        self.theme_combo.addItem(tr("Тёмная"), "dark")
        form.addRow(tr("Тема оформления:"), self.theme_combo)

        self.threshold_spin = QDoubleSpinBox()
        self.threshold_spin.setRange(0.50, 1.00)
        self.threshold_spin.setSingleStep(0.05)
        self.threshold_spin.setDecimals(2)
        form.addRow(tr("Порог автосопоставления:"), self.threshold_spin)

        self.workers_spin = QSpinBox()
        self.workers_spin.setRange(1, 8)
        form.addRow(tr("Потоков скачивания:"), self.workers_spin)

        self.source_combo = SearchableComboBox()
        cdn_state = getattr(self.client, "_cdn_available", None)
        if cdn_state is True:
            cdn_status = tr("online")
        elif cdn_state is False:
            cdn_status = tr("offline")
        else:
            cdn_status = tr("не проверен")
        for label, value in (
            (tr("Авто (Libretro CDN → Web Archive → GitHub)"), "auto"),
            (tr("Только Libretro CDN ({status})", status=cdn_status), "libretro"),
            (tr("Только Web Archive (может быть медленно)"), "wayback"),
            (tr("Только GitHub (не рекомендуется)"), "github"),
            (tr("Только офлайн-паки"), "offline"),
        ):
            self.source_combo.addItem(label, value)
        form.addRow(tr("Источник эскизов:"), self.source_combo)

        self.token_edit = QLineEdit()
        self.token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_edit.setPlaceholderText(
            tr("Необязательно (увеличивает лимит GitHub API с 60 до 5000/час)")
        )
        form.addRow(
            "GitHub Token:",
            self._field_with_link(
                self.token_edit,
                "Создать token",
                "https://github.com/settings/personal-access-tokens",
            ),
        )

        root.addLayout(form)

        # ScreenScraper API v2 credentials
        ss_group = QGroupBox(tr("ScreenScraper API v2 (дополнительный источник графики)"))
        ss_layout = QVBoxLayout(ss_group)
        ss_form = QFormLayout()

        self.ss_dev_id_edit = QLineEdit()
        self.ss_dev_id_edit.setPlaceholderText("Developer ID (devid)")
        ss_form.addRow(
            "Dev ID (devid):",
            self._field_with_link(
                self.ss_dev_id_edit,
                "Получить доступ к API",
                "https://www.screenscraper.fr/forumsujets.php?frub=12&numpage=0",
            ),
        )

        self.ss_dev_pass_edit = QLineEdit()
        self.ss_dev_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ss_dev_pass_edit.setPlaceholderText("Developer Password (devpassword)")
        ss_form.addRow("Dev Password:", self.ss_dev_pass_edit)

        self.ss_user_edit = QLineEdit()
        self.ss_user_edit.setPlaceholderText(tr("Логин на screenscraper.fr (ssid)"))
        ss_form.addRow(
            tr("Логин (ssid):"),
            self._field_with_link(
                self.ss_user_edit,
                "Аккаунт ScreenScraper",
                "https://www.screenscraper.fr/",
            ),
        )

        self.ss_pass_edit = QLineEdit()
        self.ss_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ss_pass_edit.setPlaceholderText(tr("Пароль на screenscraper.fr (sspassword)"))
        ss_form.addRow(tr("Пароль (sspassword):"), self.ss_pass_edit)

        ss_layout.addLayout(ss_form)
        ss_hint = QLabel(
            tr(
                "Для поиска через ScreenScraper API v2 необходимы ключи разработчика "
                "(devid / devpassword) и аккаунт на screenscraper.fr (ssid / sspassword)."
            )
        )
        ss_hint.setWordWrap(True)
        ss_hint.setStyleSheet(f"color: {muted_text_hex()}; font-size: 11px;")
        ss_layout.addWidget(ss_hint)
        ss_group.setVisible(False)
        root.addWidget(ss_group)

        # SteamGridDB API v2
        sgdb_group = QGroupBox(tr("SteamGridDB (альтернативный источник обложек / логотипов)"))
        sgdb_layout = QVBoxLayout(sgdb_group)
        sgdb_form = QFormLayout()
        self.sgdb_key_edit = QLineEdit()
        self.sgdb_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.sgdb_key_edit.setPlaceholderText(tr("Личный API-ключ SteamGridDB (необязательно)"))
        sgdb_form.addRow(
            "API Key:",
            self._field_with_link(
                self.sgdb_key_edit,
                "Получить API-ключ",
                "https://www.steamgriddb.com/profile/preferences/api",
            ),
        )
        sgdb_layout.addLayout(sgdb_form)
        sgdb_hint = QLabel(
            tr(
                "Ключ создаётся в 1 клик в профиле steamgriddb.com/profile/preferences/api. "
                "Когда ключ указан, в окне подбора появляется вкладка SteamGridDB."
            )
        )
        sgdb_hint.setWordWrap(True)
        sgdb_hint.setStyleSheet(f"color: {muted_text_hex()}; font-size: 11px;")
        sgdb_layout.addWidget(sgdb_hint)
        root.addWidget(sgdb_group)

        # Repo mapping table
        map_group = QGroupBox(tr("Сопоставление плейлистов с репозиториями libretro-thumbnails"))
        map_layout = QVBoxLayout(map_group)
        map_layout.addWidget(
            QLabel(tr("Например: PS1 → Sony_-_PlayStation, naomi → Sega_-_Naomi"))
        )
        self.mapping_table = QTableWidget(0, 2)
        self.mapping_table.setHorizontalHeaderLabels(
            [tr("Имя плейлиста (без .lpl)"), tr("Репозиторий на GitHub")]
        )
        configure_resizable_table(self.mapping_table, [280, 340])
        map_layout.addWidget(self.mapping_table)

        map_btns = QHBoxLayout()
        btn_add = QPushButton(tr("Добавить строку"))
        btn_add.setIcon(fa_icon("plus", "success"))
        btn_add.clicked.connect(self._add_mapping_row)
        btn_del = QPushButton(tr("Удалить выбранную"))
        btn_del.setIcon(fa_icon("minus", "danger"))
        btn_del.clicked.connect(self._remove_mapping_row)
        map_btns.addWidget(btn_add)
        map_btns.addWidget(btn_del)
        map_btns.addStretch()
        map_layout.addLayout(map_btns)
        root.addWidget(map_group, 1)

        # Cache & Dialog buttons
        bottom_row = QHBoxLayout()
        btn_clear_cache = QPushButton(tr("Очистить кэш индексов"))
        btn_clear_cache.setIcon(fa_icon("trash", "danger"))
        btn_clear_cache.clicked.connect(self._clear_cache)
        bottom_row.addWidget(btn_clear_cache)
        bottom_row.addStretch()

        btn_save = QPushButton(tr("Сохранить"))
        btn_save.setIcon(fa_icon("check", "success"))
        btn_save.setDefault(True)
        btn_save.clicked.connect(self._save_and_accept)
        btn_cancel = QPushButton(tr("Отмена"))
        btn_cancel.setIcon(fa_icon("ban"))
        btn_cancel.clicked.connect(self.reject)
        bottom_row.addWidget(btn_save)
        bottom_row.addWidget(btn_cancel)
        root.addLayout(bottom_row)

    @staticmethod
    def _field_with_link(edit: QLineEdit, text: str, url: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(edit, 1)
        link = QLabel(f'<a href="{url}">{tr(text)}</a>')
        link.setTextFormat(Qt.TextFormat.RichText)
        link.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        link.setOpenExternalLinks(True)
        row.addWidget(link)
        return row

    def _load_values(self) -> None:
        self.retroarch_edit.setText(self.config.retroarch_dir)
        lang_idx = self.lang_combo.findData(self.config.language)
        self.lang_combo.setCurrentIndex(lang_idx if lang_idx >= 0 else 0)
        mode_idx = self.ui_mode_combo.findData(self.config.ui_mode)
        self.ui_mode_combo.setCurrentIndex(mode_idx if mode_idx >= 0 else 0)
        theme_idx = self.theme_combo.findData(self.config.theme)
        self.theme_combo.setCurrentIndex(theme_idx if theme_idx >= 0 else 0)
        self.threshold_spin.setValue(self.config.fuzzy_threshold)
        self.workers_spin.setValue(self.config.download_workers)
        source_idx = self.source_combo.findData(self.config.thumbnail_source)
        self.source_combo.setCurrentIndex(source_idx if source_idx >= 0 else 0)
        self.token_edit.setText(self.config.github_token)
        self.ss_dev_id_edit.setText(self.config.screenscraper_dev_id)
        self.ss_dev_pass_edit.setText(self.config.screenscraper_dev_password)
        self.ss_user_edit.setText(self.config.screenscraper_user)
        self.ss_pass_edit.setText(self.config.screenscraper_password)
        self.sgdb_key_edit.setText(self.config.steamgriddb_api_key)

        items = sorted(self.config.repo_overrides.items(), key=lambda kv: kv[0].casefold())
        self.mapping_table.setRowCount(len(items))
        for row, (pl, repo) in enumerate(items):
            self.mapping_table.setItem(row, 0, QTableWidgetItem(pl))
            self.mapping_table.setItem(row, 1, QTableWidgetItem(repo))

    def _browse_retroarch(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            tr("Выберите корневую папку RetroArch"),
            self.retroarch_edit.text(),
        )
        if chosen:
            self.retroarch_edit.setText(chosen)

    def _add_mapping_row(self) -> None:
        row = self.mapping_table.rowCount()
        self.mapping_table.insertRow(row)
        self.mapping_table.setItem(row, 0, QTableWidgetItem(""))
        self.mapping_table.setItem(row, 1, QTableWidgetItem(""))
        self.mapping_table.editItem(self.mapping_table.item(row, 0))

    def _remove_mapping_row(self) -> None:
        row = self.mapping_table.currentRow()
        if row < 0:
            return
        item = self.mapping_table.item(row, 0)
        playlist_name = item.text().strip() if item is not None else ""
        if not confirm_destructive(
            self,
            tr("Удалить соответствие"),
            tr(
                "Удалить правило соответствия для «{name}»?",
                name=playlist_name or str(row + 1),
            ),
        ):
            return
        self.mapping_table.removeRow(row)

    def _clear_cache(self) -> None:
        if not confirm_destructive(
            self,
            tr("Очистить кэш"),
            tr("Удалить все локально закэшированные списки файлов GitHub?"),
        ):
            return
        removed = self.client.clear_cache()
        self.cache_cleared = True
        QMessageBox.information(
            self,
            tr("Кэш очищен"),
            tr("Удалено файлов кэша: {count}", count=removed),
        )

    def _save_and_accept(self) -> None:
        self.config.retroarch_dir = self.retroarch_edit.text().strip()
        new_lang = str(self.lang_combo.currentData() or "auto")
        self.language_changed = new_lang != self._initial_language
        self.config.language = new_lang
        self.config.ui_mode = str(self.ui_mode_combo.currentData() or "pro")
        new_theme = str(self.theme_combo.currentData() or "auto")
        self.theme_changed = new_theme != self._initial_theme
        self.config.theme = new_theme
        set_language(new_lang)
        apply_app_theme(QApplication.instance(), new_theme)

        self.config.fuzzy_threshold = float(self.threshold_spin.value())
        self.config.download_workers = int(self.workers_spin.value())
        self.config.thumbnail_source = str(self.source_combo.currentData() or "auto")
        self.client.thumbnail_source = self.config.thumbnail_source
        self.config.github_token = self.token_edit.text().strip()
        self.client.update_token(self.config.github_token)
        self.config.screenscraper_dev_id = self.ss_dev_id_edit.text().strip()
        self.config.screenscraper_dev_password = self.ss_dev_pass_edit.text().strip()
        self.config.screenscraper_user = self.ss_user_edit.text().strip()
        self.config.screenscraper_password = self.ss_pass_edit.text().strip()
        if self.ss_client is not None:
            self.ss_client.update_credentials(
                self.config.screenscraper_dev_id,
                self.config.screenscraper_dev_password,
                self.config.screenscraper_user,
                self.config.screenscraper_password,
            )
        self.config.steamgriddb_api_key = self.sgdb_key_edit.text().strip()
        if self.sgdb_client is not None:
            self.sgdb_client.update_api_key(self.config.steamgriddb_api_key)

        new_overrides: dict[str, str] = {}
        for row in range(self.mapping_table.rowCount()):
            pl_item = self.mapping_table.item(row, 0)
            repo_item = self.mapping_table.item(row, 1)
            pl = pl_item.text().strip() if pl_item else ""
            repo = repo_item.text().strip() if repo_item else ""
            if pl:
                new_overrides[pl] = repo
        self.config.repo_overrides = new_overrides
        try:
            self.config.save()
        except OSError as exc:
            QMessageBox.warning(
                self,
                tr("Ошибка"),
                tr("Не удалось сохранить настройки:\n{error}", error=exc),
            )
            return
        self.accept()
