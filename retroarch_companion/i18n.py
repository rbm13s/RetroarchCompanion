"""Lightweight internationalization (English / Russian) for RetroArch Companion."""

from __future__ import annotations

import locale
import os
import sys
import threading
from typing import Final

SUPPORTED_LANGUAGES: Final[tuple[str, ...]] = (
    "en",
    "ru",
    "es",
    "pt-br",
    "zh-cn",
    "ja",
    "fr",
    "de",
)

LANGUAGE_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    ("en", "English"),
    ("ru", "Русский"),
    ("es", "Español"),
    ("pt-br", "Português (Brasil)"),
    ("zh-cn", "简体中文"),
    ("ja", "日本語"),
    ("fr", "Français"),
    ("de", "Deutsch"),
)

_LOCK = threading.RLock()


def _normalize_locale_tag(tag: str | None) -> str | None:
    if not tag:
        return None
    cleaned = tag.strip().lower().replace("-", "_")
    if not cleaned or cleaned in ("c", "posix"):
        return None
    if cleaned.startswith(("ru", "russian")):
        return "ru"
    if cleaned.startswith(("es", "spanish")):
        return "es"
    if cleaned.startswith(("pt", "portuguese")):
        return "pt-br"
    if cleaned.startswith(("zh", "chinese")):
        return "zh-cn"
    if cleaned.startswith(("ja", "jp", "japanese")):
        return "ja"
    if cleaned.startswith(("fr", "french")):
        return "fr"
    if cleaned.startswith(("de", "german")):
        return "de"
    if cleaned.startswith(("en", "english")):
        return "en"
    return "other"


def detect_system_language() -> str:
    """Detect system language from environment, OS UI locale, or Qt QLocale."""
    # 1. Environment overrides (POSIX / user testing)
    for env_key in ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"):
        norm = _normalize_locale_tag(os.environ.get(env_key))
        if norm in SUPPORTED_LANGUAGES:
            return norm
        if norm == "other":
            return "en"

    # 2. Windows native UI language
    if sys.platform == "win32":
        try:
            import ctypes

            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            primary = lang_id & 0x3FF
            win_map = {
                0x19: "ru",     # LANG_RUSSIAN
                0x0A: "es",     # LANG_SPANISH
                0x16: "pt-br",  # LANG_PORTUGUESE
                0x04: "zh-cn",  # LANG_CHINESE
                0x11: "ja",     # LANG_JAPANESE
                0x0C: "fr",     # LANG_FRENCH
                0x07: "de",     # LANG_GERMAN
                0x09: "en",     # LANG_ENGLISH
            }
            if primary in win_map:
                return win_map[primary]
            if primary:
                return "en"
        except Exception:
            pass

    # 3. Qt QLocale
    try:
        from PyQt6.QtCore import QLocale

        norm = _normalize_locale_tag(QLocale.system().name())
        if norm in SUPPORTED_LANGUAGES:
            return norm
        if norm == "other":
            return "en"
    except Exception:
        pass

    # 4. Python stdlib locale
    try:
        loc_lang, _ = locale.getlocale()
        norm = _normalize_locale_tag(loc_lang)
        if norm in SUPPORTED_LANGUAGES:
            return norm
    except Exception:
        pass

    return "en"


def resolve_language(setting: str | None) -> str:
    """Resolve config language ('auto' or supported language code) to a concrete code."""
    val = (setting or "auto").strip().lower().replace("_", "-")
    if val in SUPPORTED_LANGUAGES:
        return val
    return detect_system_language()


_current_language: str = detect_system_language()


def get_language() -> str:
    """Return active resolved language code ('en' or 'ru')."""
    with _LOCK:
        return _current_language


def set_language(setting: str | None) -> str:
    """Set active language from config setting ('auto', 'en', 'ru') and return resolved code."""
    global _current_language
    resolved = resolve_language(setting)
    with _LOCK:
        _current_language = resolved
    return resolved


RU_TO_EN: dict[str, str] = {
    # Common / shared labels & buttons
    "Обзор...": "Browse...",
    "Обновить": "Refresh",
    "Сохранить": "Save",
    "Отмена": "Cancel",
    "Закрыть": "Close",
    "Пропустить": "Skip",
    "Настройки...": "Settings...",
    "Поиск:": "Search:",
    "Фильтр:": "Filter:",
    "Ошибка": "Error",
    "Готово": "Done",
    "Не удалось": "Failed",
    "Загрузка...": "Loading...",
    "Не указано": "Not specified",
    "Нет": "No",
    "Да": "Yes",
    # Thumbnail types
    "Snaps (Скриншоты)": "Snaps (Screenshots)",
    "Titles (Титульные)": "Titles (Title Screens)",
    "Boxarts (Обложки)": "Boxarts (Covers)",
    # First-run dialog
    "Первоначальная настройка": "Initial Setup",
    "Добро пожаловать в {app_name}!": "Welcome to {app_name}!",
    "Путь к папке RetroArch пока не задан. Укажите корневую папку RetroArch "
    "(на ПК, флешке PlayStation Classic / Retroboot, SD-карте PS Vita или Nintendo Switch).": (
        "The RetroArch root directory is not configured yet. Please select your RetroArch "
        "folder (on PC, PlayStation Classic / Retroboot USB, PS Vita, or Nintendo Switch)."
    ),
    "Язык интерфейса:": "Interface language:",
    "Авто (язык системы)": "Auto (System language)",
    "Русский": "Russian",
    "English": "English",
    "Папка RetroArch:": "RetroArch folder:",
    "Укажите путь к корневой папке RetroArch...": "Select path to the RetroArch root directory...",
    "Обнаруженные папки RetroArch:": "Detected RetroArch directories:",
    "Сохранить и продолжить": "Save & Continue",
    "Выберите корневую папку RetroArch": "Select RetroArch root directory",
    "Указанная папка не существует:\n{path}\n\nВсё равно сохранить этот путь?": (
        "The specified directory does not exist:\n{path}\n\nSave this path anyway?"
    ),
    "Укажите папку RetroArch или нажмите «Пропустить».": (
        "Please specify a RetroArch directory or click \"Skip\"."
    ),
    # Settings dialog
    "Настройки — {app_name}": "Settings — {app_name}",
    "Порог автосопоставления:": "Auto-match threshold:",
    "Потоков скачивания:": "Download threads:",
    "Необязательно (увеличивает лимит GitHub API с 60 до 5000/час)": (
        "Optional (increases GitHub API rate limit from 60 to 5000/hour)"
    ),
    "ScreenScraper API v2 (дополнительный источник графики)": (
        "ScreenScraper API v2 (additional media source)"
    ),
    "Логин (ssid):": "Username (ssid):",
    "Логин на screenscraper.fr (ssid)": "screenscraper.fr username (ssid)",
    "Пароль (sspassword):": "Password (sspassword):",
    "Пароль на screenscraper.fr (sspassword)": "screenscraper.fr password (sspassword)",
    "Для поиска через ScreenScraper API v2 необходимы ключи разработчика "
    "(devid / devpassword) и аккаунт на screenscraper.fr (ssid / sspassword).": (
        "ScreenScraper API v2 search requires developer credentials (devid / devpassword) "
        "and a screenscraper.fr account (ssid / sspassword)."
    ),
    "SteamGridDB (альтернативный источник обложек / логотипов)": (
        "SteamGridDB (alternative covers / logos source)"
    ),
    "Личный API-ключ SteamGridDB (необязательно)": "Personal SteamGridDB API key (optional)",
    "Ключ создаётся в 1 клик в профиле steamgriddb.com/profile/preferences/api. "
    "Когда ключ указан, в окне подбора появляется вкладка SteamGridDB.": (
        "Create a key in 1 click at steamgriddb.com/profile/preferences/api. "
        "When set, the SteamGridDB tab appears in the manual match window."
    ),
    "Сопоставление плейлистов с репозиториями libretro-thumbnails": (
        "Playlist to libretro-thumbnails repository mapping"
    ),
    "Например: PS1 → Sony_-_PlayStation, naomi → Sega_-_Naomi": (
        "Example: PS1 → Sony_-_PlayStation, naomi → Sega_-_Naomi"
    ),
    "Имя плейлиста (без .lpl)": "Playlist name (without .lpl)",
    "Репозиторий на GitHub": "GitHub repository",
    "Добавить строку": "Add row",
    "Удалить выбранную": "Remove selected",
    "Очистить кэш индексов": "Clear index cache",
    "Кэш очищен": "Cache cleared",
    "Удалено файлов кэша: {count}": "Cache files removed: {count}",
    "Не удалось сохранить настройки:\n{error}": "Failed to save settings:\n{error}",
}

from .i18n_en import EXTRA_RU_TO_EN  # noqa: E402
from .i18n_es import RU_TO_ES  # noqa: E402
from .i18n_pt_br import RU_TO_PT_BR  # noqa: E402
from .i18n_zh_cn import RU_TO_ZH_CN  # noqa: E402
from .i18n_ja import RU_TO_JA  # noqa: E402
from .i18n_fr import RU_TO_FR  # noqa: E402
from .i18n_de import RU_TO_DE  # noqa: E402

RU_TO_EN.update(EXTRA_RU_TO_EN)

TRANSLATIONS: dict[str, dict[str, str]] = {
    "en": RU_TO_EN,
    "es": RU_TO_ES,
    "pt-br": RU_TO_PT_BR,
    "zh-cn": RU_TO_ZH_CN,
    "ja": RU_TO_JA,
    "fr": RU_TO_FR,
    "de": RU_TO_DE,
}


def tr(ru_text: str, **kwargs: object) -> str:
    """Translate a Russian UI/message string according to active language."""
    lang = get_language()
    if lang == "ru":
        text = ru_text
    else:
        catalog = TRANSLATIONS.get(lang, RU_TO_EN)
        text = catalog.get(ru_text) or RU_TO_EN.get(ru_text, ru_text)
    if kwargs:
        try:
            return text.format(**kwargs)
        except Exception:
            return text
    return text


def tr_thumb_label(thumb_type: str) -> str:
    """Return localized display label for a thumbnail type."""
    mapping = {
        "Named_Snaps": "Snaps (Скриншоты)",
        "Named_Titles": "Titles (Титульные)",
        "Named_Boxarts": "Boxarts (Обложки)",
    }
    raw = mapping.get(thumb_type)
    return tr(raw) if raw else thumb_type
