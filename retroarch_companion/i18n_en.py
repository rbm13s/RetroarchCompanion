"""Complete Russian-to-English UI and message translation catalog."""

from __future__ import annotations

EXTRA_RU_TO_EN: dict[str, str] = {
    "Авто ({name})": "Auto ({name})",
    "Загружен шаблон «{name}» (не сохранён).": "Loaded template '{name}' (not saved yet).",
    "Крестовина и аналоговые стики": "D-Pad & Analog Sticks",
    "Левый стик (P{p})": "Left Stick (P{p})",
    "Левый стик как D-Pad (принудительно)": "Left Stick as D-Pad (Forced)",
    "Мой геймпад:": "My gamepad:",
    "Нажмите на кнопку или выноску для переназначения": "Click any button or label to remap",
    "Настройка управления": "Control Mapping",
    "Обновление autoconfig с libretro...": "Updating autoconfig from libretro...",
    "Обновлено autoconfig: {count} ({drivers})": "Updated autoconfig: {count} ({drivers})",
    "Обновить autoconfig": "Update autoconfig",
    "По умолчанию (P{p})": "Default (P{p})",
    "Порт {p}": "Port {p}",
    "Порт игрока:": "Mapped port:",
    "Правый стик (P{p})": "Right Stick (P{p})",
    "Правый стик как D-Pad": "Right Stick as D-Pad",
    "Режим стика:": "Stick mode:",
    "Ремап папки ROM: {folder}.rmp": "Content directory remap: {folder}.rmp",
    "С ремапом папки": "With folder remap",
    "Скачать свежие профили геймпадов с libretro только для драйверов текущей платформы": (
        "Download latest controller profiles from libretro for the active platform's drivers only"
    ),
    "Стандарт": "Default",
    "Стик → D-Pad: Выкл.": "Stick → D-Pad: Off",
    "Тип контроллера:": "Device type:",
    "Удаление ремапа папки": "Delete Content Directory Remap",
    "Удалить ремап папки": "Delete folder remap",
    "Удалить ремап папки ROM {folder}.rmp?": "Delete content directory remap {folder}.rmp?",
    "Удалить ремап папки ROM?\n{path}": "Delete content directory remap?\n{path}",
    "Цель / Игра": "Target / Game",
    "переопределяет ремап ядра только для игр из папки «{folder}».": "overrides core remap only for games in folder '{folder}'.",
    "— Стандарт": "— Default",
    "↳ От папки": "↳ Folder",
    "↳ От ядра": "↳ Core",
    "📁 Папка ROM ({folder})": "📁 ROM Folder ({folder})",
    "● Настроен": "● Configured",
    "● Свой ремап": "● Game remap",
    "★ Вся платформа ({core})": "★ Entire platform ({core})",
    "Sega Genesis: ряд A / B / C": "Sega Genesis: A / B / C row",
    "6-кнопочный (M30 / XInput): A-B-C (B/A/R1), X-Y-Z (Y/X/L1)": "6-button (M30 / XInput): A-B-C (B/A/R1), X-Y-Z (Y/X/L1)",
    "6-кнопочный (M30 / триггер): A-B-C (B/A/R2), X-Y-Z (Y/X/R1)": "6-button (M30 / triggers): A-B-C (B/A/R2), X-Y-Z (Y/X/R1)",
    "Авто (по платформе)": "Auto (from platform)",
    "Активные изменения:": "Active changes:",
    "Аркадный сдвиг кнопок 1–6": "Arcade shift buttons 1–6",
    "Вся платформа / ядро": "Entire platform / core",
    "Выберите одну или несколько игр в таблице слева.": "Select one or more games in the table on the left.",
    "Выбранная игра": "Selected game",
    "Геймпад:": "Controller:",
    "Другие кнопки RetroPad": "Other RetroPad buttons",
    "Записать для всех игр": "Write to all games",
    "Игра наследует ремап ядра ({core}) — сохранение создаст отдельный .rmp для «{game}»": (
        "Game inherits core remap ({core}) — saving creates a separate .rmp for '{game}'"
    ),
    "Игрок:": "Player:",
    "Изменений нет — используются стандартные кнопки платформы.": (
        "No changes — using default platform controls."
    ),
    "Индивидуальный ремап игры: {name}": "Game-specific remap: {name}",
    "Интерактивный редактор управления": "Interactive Control Editor",
    "Нажмите на кнопку для переназначения": "Click any button to remap",
    "Настройка выбранной кнопки": "Selected Button",
    "Общий ремап платформы: {core}.rmp": "Platform-wide remap: {core}.rmp",
    "Отключить (Unmapped)": "Disable (Unmapped)",
    "По умолчанию ({name})": "Default ({name})",
    "По умолчанию (сбросить игрока)": "Default (clear player)",
    "Подставлен пресет «{name}» для P{player} (не сохранён).": (
        "Loaded preset '{name}' for P{player} (not saved yet)."
    ),
    "Поменять ×↔○ (Япония ↔ США/Европа)": "Swap ×↔○ (Japan ↔ US/Europe)",
    "Пресет:": "Preset:",
    "Стик → D-Pad:": "Stick → D-Pad:",
    "действует для ВСЕХ игр «{playlist}» без своего .rmp.": (
        "applies to ALL games in '{playlist}' without a game override."
    ),
    "сохранение создаст/обновит .rmp для каждой выбранной игры.": (
        "saving will create or update an .rmp file for each selected game."
    ),
    "Управление": "Controls",
    "Авто ({core})": "Auto ({core})",
    "Авто (по плейлисту)": "Auto (from playlist)",
    "Аналоговый стик → D-Pad:": "Analog stick → D-Pad:",
    "Быстрый пресет:": "Quick preset:",
    "Все кнопки выставлены по умолчанию. Удалить общий ремап ядра {core}.rmp?": (
        "All buttons are set to default. Delete the core remap {core}.rmp?"
    ),
    "Всего игр: {total} | С ремапом игры: {game} | От ядра: {core} | Показано: {shown}": (
        "Total: {total} | Game remap: {game} | Core remap: {core} | Shown: {shown}"
    ),
    "Выберите плейлист или игру слева.": "Select a playlist or game on the left.",
    "Выбрано игр: {n}": "Selected games: {n}",
    "Выкл.": "Off",
    "Готово: игр {count}, ядро {core}": "Ready: {count} games, core {core}",
    "Дополнительные параметры (сохраняются автоматически): {count}": (
        "Extra settings (preserved automatically on save): {count}"
    ),
    "Записать для всех игр плейлиста": "Write for all playlist games",
    "Записать раскладку ({summary}) в персональный .rmp для всех {count} игр плейлиста?": (
        "Write mapping ({summary}) to an individual .rmp file for all {count} games in the playlist?"
    ),
    "Игра (.rmp)": "Game (.rmp)",
    "Игра использует ремап ядра ({core}) — при сохранении будет создан свой .rmp": (
        "Game uses core remap ({core}) — saving will create a game-specific .rmp"
    ),
    "Левый стик": "Left Analog",
    "Левый стик (принудительно)": "Left Analog (Forced)",
    "Левый стик как D-Pad": "Left stick as D-Pad",
    "Новый ремап для игры: {name}": "New remap for game: {name}",
    "Общий ремап ядра: {core}.rmp": "Core remap: {core}.rmp",
    "Переназначения": "Mapping",
    "По умолчанию": "Default",
    "По умолчанию (сбросить все кнопки)": "Default (clear all buttons)",
    "Подставить": "Load",
    "Подставлен пресет «{name}» (не сохранён).": "Loaded preset '{name}' (not saved yet).",
    "Поменять A↔B": "Swap A↔B",
    "Поменять A↔B и X↔Y (Nintendo ↔ PS)": "Swap A↔B & X↔Y (Nintendo ↔ PS)",
    "Поменять L1/R1 ↔ L2/R2": "Swap L1/R1 ↔ L2/R2",
    "Правый стик": "Right Analog",
    "Применить к выбранным": "Apply to selected",
    "Применить ко всем играм плейлиста": "Apply to all playlist games",
    "Применить ко всему ядру": "Apply to whole core",
    "Пустая раскладка": "Empty mapping",
    "Пустой ремап": "Empty remap",
    "Редактирование .rmp файла": "Edit .rmp file",
    "Редактирование игры: {name}": "Editing game: {name}",
    "Редактирование ремапа: {name}": "Edit remap: {name}",
    "Редактор раскладки кнопок (Player 1)": "Button Mapping Editor (Player 1)",
    "Ремап сохранён: {name}": "Remap saved: {name}",
    "С ремапом игры": "With game remap",
    "С ремапом ядра": "Using core remap",
    "Сбросить ремап игры": "Remove game remap",
    "Сбросить ремапы игр": "Remove game remaps",
    "Сканирование ремапов...": "Scanning remaps...",
    "Сначала измените хотя бы одну кнопку или выберите пресет.": (
        "Change at least one button or load a preset first."
    ),
    "Создать или перезаписать персональный .rmp для каждой игры текущего плейлиста": (
        "Create or overwrite an individual .rmp file for every game in the current playlist"
    ),
    "Сохранение ремапов ({target})...": "Saving remaps ({target})...",
    "Сохранение ремапов управления": "Save control remaps",
    "Сохранено файлов ремапа: {count}": "Remap files saved: {count}",
    "Сохранить ремап": "Save remap",
    "Сохранить текущую раскладку как общий ремап ядра (<core>.rmp) для всего плейлиста": (
        "Save the current mapping as the shared core remap (<core>.rmp) for the whole playlist"
    ),
    "Текст .rmp...": "Raw .rmp...",
    "Удаление ремапа ядра": "Delete core remap",
    "Удаление ремапов игр": "Delete game remaps",
    "Удалено файлов ремапа: {count}": "Remap files deleted: {count}",
    "Удалить общий ремап ядра?\n{path}": "Delete the shared core remap?\n{path}",
    "Удалить персональные файлы ремапа для выбранных игр ({count})?": (
        "Delete individual remap files for the selected games ({count})?"
    ),
    "Удалить ремап ядра": "Delete core remap",
    "Ядро (.rmp)": "Core (.rmp)",
    "всех игр плейлиста: {n}": "all playlist games: {n}",
    "выбранных игр: {n}": "selected games: {n}",
    "нажмите «Применить к выбранным», чтобы записать раскладку.": (
        "click 'Apply to selected' to save this mapping."
    ),
    "не сохранено": "unsaved",
    "Заменять существующие оверлеи и конфиги": "Overwrite existing overlays and configs",
    "Перезаписать уже установленные оверлеи и конфиги выбранным репозиторием, чтобы все игры плейлиста были в единой теме.": (
        "Overwrite already installed overlays and configs using the selected repository so every game in the playlist shares one theme."
    ),
    "Перезаписать уже установленные оверлеи и конфиги выбранным стилем Bezel Project, чтобы все игры были в единой теме.": (
        "Overwrite already installed overlays and configs using the selected Bezel Project style so all games share one theme."
    ),
    "Найти и скачать оверлеи из GitHub (<b>{repo}</b>) для всех <b>{count}</b> игр (существующие будут заменены).": (
        "Find and download overlays from GitHub (<b>{repo}</b>) for all <b>{count}</b> games (existing files will be replaced)."
    ),
    "Нет игр": "No games",
    "В выбранном плейлисте нет игр.": "The selected playlist has no games.",
    "Версия RetroArch: {version} (источник: {source})": "RetroArch version: {version} (source: {source})",
    "Сбросить": "Reset",
    "Сбросить все несохранённые выборы, фильтры и предпросмотр к текущему состоянию на диске": (
        "Discard all unsaved selections, filters, and preview edits and return to the saved state on disk"
    ),
    "Несохранённые изменения сброшены.": "Unsaved changes discarded.",
    "Источник эскизов:": "Thumbnail source:",
    "Авто (Libretro CDN → Web Archive → GitHub)": "Auto (Libretro CDN → Web Archive → GitHub)",
    "Только Libretro CDN ({status})": "Libretro CDN only ({status})",
    "online": "online",
    "offline": "offline",
    "не проверен": "unchecked",
    "Только Web Archive (может быть медленно)": "Web Archive only (may be slow)",
    "Только GitHub (не рекомендуется)": "GitHub only (not recommended)",
    "Только офлайн-паки": "Offline packs only",
    "Выбран источник <b>GitHub</b> (не рекомендуется). Без GitHub Token действуют ограничения: <b>до 40 файлов за запуск</b>, пауза между запросами.<br><br>Для больших коллекций рекомендуем скачать торрент и импортировать эскизы локально через «Импорт из пака...»:<br><a href=\"{url}\">{url}</a><br><br>Продолжить онлайн-загрузку?": (
        "<b>GitHub</b> source is selected (not recommended). Without a GitHub Token, limits apply: "
        "<b>up to 40 files per run</b> with pacing between requests.<br><br>"
        "For large collections, we recommend downloading the torrent and importing thumbnails locally "
        "via 'Import from pack...':<br>"
        '<a href="{url}">{url}</a><br><br>'
        "Continue online download?"
    ),
    "Выбран источник <b>GitHub</b> (не рекомендуется). GitHub Token указан: лимит 40 файлов снят, но действует пауза между запросами и остановка при HTTP 403/429.<br><br>Для больших коллекций рекомендуем скачать торрент и импортировать эскизы локально через «Импорт из пака...»:<br><a href=\"{url}\">{url}</a><br><br>Продолжить онлайн-загрузку?": (
        "<b>GitHub</b> source is selected (not recommended). GitHub Token is set: the 40-file cap is disabled, "
        "but request pacing and HTTP 403/429 stop protection remain active.<br><br>"
        "For large collections, we recommend downloading the torrent and importing thumbnails locally "
        "via 'Import from pack...':<br>"
        '<a href="{url}">{url}</a><br><br>'
        "Continue online download?"
    ),
    "thumbnails.libretro.com доступен — используется основной CDN.": (
        "thumbnails.libretro.com is available — using the primary CDN."
    ),
    "thumbnails.libretro.com недоступен — используется зеркало web.archive.org (без лимитов; резерв GitHub ограничен 40 файлами без токена).": (
        "thumbnails.libretro.com is unavailable — using the web.archive.org mirror "
        "(unlimited; GitHub fallback is capped at 40 files without a token)."
    ),
    "thumbnails.libretro.com недоступен — загрузка идёт через зеркало web.archive.org (резерв: GitHub с лимитом 40 файлов без токена).": (
        "thumbnails.libretro.com is unavailable — downloading via the web.archive.org mirror "
        "(fallback: GitHub capped at 40 files without a token)."
    ),
    "[{playlist}] Скачано ({count}) [{source}]: '{label}' — {note}": (
        "[{playlist}] Downloaded ({count}) [{source}]: '{label}' — {note}"
    ),
    "Используется резервный источник (fallback)": "Using fallback source",
    "Официальный сервер <b>thumbnails.libretro.com</b> сейчас недоступен.<br><br>Будет использоваться резервный источник (<b>fallback</b>): <b>web.archive.org</b> (при отсутствии файла — GitHub с лимитом 40 файлов без токена). <b>Это может быть медленно.</b><br><br>Для больших коллекций рекомендуем скачать торрент и импортировать эскизы локально через «Импорт из пака...»:<br><a href=\"{url}\">{url}</a><br><br>Продолжить онлайн-загрузку?": (
        "The official <b>thumbnails.libretro.com</b> server is currently unavailable.<br><br>"
        "A <b>fallback</b> source will be used: <b>web.archive.org</b> "
        "(if missing — GitHub, capped at 40 files without a token). "
        "<b>This may be slow.</b><br><br>"
        "For large collections, we recommend downloading the torrent and importing thumbnails locally "
        "via 'Import from pack...':<br>"
        '<a href="{url}">{url}</a><br><br>'
        "Continue online download?"
    ),
    "Выбран резервный источник <b>web.archive.org</b> (Wayback Machine). <b>Загрузка может быть медленной.</b><br><br>Для больших коллекций рекомендуем скачать торрент и импортировать эскизы локально через «Импорт из пака...»:<br><a href=\"{url}\">{url}</a><br><br>Продолжить онлайн-загрузку?": (
        "Fallback source <b>web.archive.org</b> (Wayback Machine) is selected. "
        "<b>Downloads may be slow.</b><br><br>"
        "For large collections, we recommend downloading the torrent and importing thumbnails locally "
        "via 'Import from pack...':<br>"
        '<a href="{url}">{url}</a><br><br>'
        "Continue online download?"
    ),
    "GitHub ограничил загрузку; пакет остановлен.": "GitHub throttled the download; the batch was stopped.",
    "GitHub ограничил загрузку (HTTP {code}); Retry-After: {retry}": (
        "GitHub throttled the download (HTTP {code}); Retry-After: {retry}"
    ),
    "не указан": "not specified",
    "Загрузка через GitHub ограничена": "GitHub download limit",
    "Libretro CDN недоступен": "Libretro CDN unavailable",
    "Официальный сервер thumbnails.libretro.com сейчас недоступен.\n\nВыберите режим «Авто (Libretro CDN → Web Archive → GitHub)» или «Только офлайн-паки» в Настройках.": (
        "The official thumbnails.libretro.com server is currently unavailable.\n\n"
        "Switch to 'Auto (Libretro CDN → Web Archive → GitHub)' or 'Offline packs only' in Settings."
    ),
    "Загрузка через GitHub": "Downloading via GitHub",
    "Официальный сервер thumbnails.libretro.com сейчас недоступен.\n\nСкачивание будет выполняться с резервного источника GitHub с ограничениями:\n• не более 40 файлов за один запуск;\n• 1 поток с паузой между запросами.\n\nДля снятия ограничений укажите GitHub Token в Настройках или воспользуйтесь «Импорт из пака...».\n\nПродолжить скачивание?": (
        "The official thumbnails.libretro.com server is currently unavailable.\n\n"
        "Downloads will fall back to GitHub with limits enabled:\n"
        "• up to 40 files per run;\n"
        "• 1 thread with pacing between requests.\n\n"
        "To remove this limit, add a GitHub Token in Settings or use 'Import from pack...'.\n\n"
        "Continue downloading?"
    ),
    "Включён режим «Только офлайн-паки». Используйте «Импорт из пака...» или измените источник эскизов в Настройках.": (
        "Offline packs only mode is enabled. Use 'Import from pack...' or change the thumbnail source in Settings."
    ),
    "В настройках выбран режим «Только офлайн-паки». Используйте «Импорт из пака...» или измените источник эскизов в Настройках.": (
        "Offline packs only mode is selected in Settings. Use 'Import from pack...' or change the thumbnail source in Settings."
    ),
    "Без GitHub Token за один запуск скачивается не более {limit} файлов с GitHub; остальные пропущены.": (
        "Without a GitHub Token, up to {limit} files are downloaded from GitHub per run; the rest were skipped."
    ),
    "Скачана небольшая пачка с GitHub (до {limit} файлов), так как Libretro CDN и Web Archive не отдали эти эскизы, а GitHub Token не указан.\n\nЧтобы скачать остальные эскизы, запустите загрузку ещё раз, укажите GitHub Token в Настройках или воспользуйтесь «Импорт из пака...».": (
        "Downloaded a small batch from GitHub (up to {limit} files) because Libretro CDN and Web Archive did not have these thumbnails and no GitHub Token is set.\n\n"
        "To download the remaining thumbnails, run the download again, add a GitHub Token in Settings, or use 'Import from pack...'."
    ),
    "Скачана небольшая пачка с GitHub (до {limit} файлов), так как выбран источник «Только GitHub» и не указан GitHub Token.\n\nЧтобы скачать остальные эскизы, запустите загрузку ещё раз, укажите GitHub Token в Настройках или воспользуйтесь «Импорт из пака...».": (
        "Downloaded a small batch from GitHub (up to {limit} files) because 'GitHub only' is selected and no GitHub Token is set.\n\n"
        "To download the remaining thumbnails, run the download again, add a GitHub Token in Settings, or use 'Import from pack...'."
    ),
    "Редактор конфигурации RetroArch...": "RetroArch configuration editor...",
    "Редактор конфигурации RetroArch": "RetroArch configuration editor",
    "Версия: {version} (источник: {source})": "Version: {version} (source: {source})",
    "Поиск параметра или значения...": "Search settings or values...",
    "Значение": "Value",
    "В этой категории пока нет параметров конфигурации": "No configuration settings in this category yet",
    "Конфигурация изменилась": "Configuration changed",
    "Файл был изменён во время редактирования. Перечитайте конфигурацию и повторите изменения.": (
        "The file changed while you were editing. Reload the configuration and repeat your changes."
    ),
    "Не удалось сохранить": "Could not save",
    "RetroArch не найден": "RetroArch not found",
    "Сначала укажите папку RetroArch.": "Select the RetroArch folder first.",
    "Drivers": "Drivers",
    "Video": "Video",
    "Audio": "Audio",
    "Input": "Input",
    "Latency": "Latency",
    "Core": "Core",
    "Configuration": "Configuration",
    "Saving": "Saving",
    "Logging": "Logging",
    "File Browser": "File Browser",
    "Frame Throttle": "Frame Throttle",
    "Recording": "Recording",
    "On-Screen Display": "On-Screen Display",
    "User Interface": "User Interface",
    "AI Service": "AI Service",
    "Accessibility": "Accessibility",
    "Power Management": "Power Management",
    "Achievements": "Achievements",
    "Network": "Network",
    "Playlists": "Playlists",
    "User": "User",
    "Directory": "Directory",
    "Other": "Other",
    "Состояние ещё не проверено": "Status has not been checked yet",
    "Проверить сейчас": "Scan now",
    "Объект": "Item",
    "Найдено": "Finding",
    "Что сделать": "Suggested fix",
    "Состояние RetroArch": "RetroArch status",
    "Экспорт отчёта…": "Export report…",
    "Экспорт отчёта состояния": "Export status report",
    "Проверка: {stage}…": "Checking: {stage}…",
    "Не удалось экспортировать: {error}": "Export failed: {error}",
    "История операций": "Operation history",
    "История операций...": "Operation history...",
    "Дата": "Date",
    "Операция": "Operation",
    "Откатить последнее действие": "Undo last action",
    "Можно отменить": "Can be undone",
    "Восстановить файлы до последнего действия?": "Restore files to their state before the last action?",
    "Восстановить файлы до действия «{action}»?": "Restore files to their state before “{action}”?",
    "Откатить выбранное действие": "Undo selected action",
    "Откатить это действие": "Undo this action",
    "Очистить журнал": "Clear history",
    "Удалить все записи и снимки для отката? Это действие нельзя отменить.": (
        "Delete all entries and undo snapshots? This cannot be undone."
    ),
    "Не удалось очистить журнал": "Could not clear history",
    "Откат операции": "Undo operation",
    "Откат невозможен": "Undo unavailable",
    "Операция отменена": "Operation undone",
    "Восстановлено файлов: {count}": "Files restored: {count}",
    "Файл изменился после операции; чтобы не затереть новые данные, откат остановлен:\n{error}": (
        "A file changed after the operation; undo stopped to avoid overwriting newer data:\n{error}"
    ),
    "Экспорт плейлиста для платформы": "Export playlist for platform",
    "Запись": "Entry",
    "Путь ROM: было → будет": "ROM path: before → after",
    "Ядро: было → будет": "Core: before → after",
    "Выберите исходный плейлист для предпросмотра": "Select a source playlist to preview",
    "Не удалось построить предпросмотр: {error}": "Could not build preview: {error}",
    "Не проверено на целевой платформе": "Not verified on target platform",
    "ROM не совпадает с исходным префиксом": "ROM path does not match the source prefix",
    "Без изменений": "Unchanged",
    "Преобразовано": "Transformed",
    "Не преобразовано": "Not transformed",
    "Предпросмотр преобразования путей": "Path conversion preview",
    "Предпросмотр: изменений путей {count}; целевые ядра и пути не проверены на устройстве": (
        "Preview: {count} path changes; target cores and paths are unverified on the device"
    ),
    "Редактирование пресета шейдера": "Edit shader preset",
    "Изменение глобальных настроек шейдера": "Change global shader settings",
    "Назначение глобального пресета шейдера": "Apply global shader preset",
    "Изменение переопределения шейдера ядра": "Change core shader override",
    "Назначение пресета шейдера ядру": "Apply shader preset to core",
    "Удаление пресета шейдера ядра": "Remove core shader preset",
    "Импорт файла BIOS": "Import BIOS file",
    "Импорт BIOS из папки": "Import BIOS from folder",
    "Поиск BIOS в Google": "Search BIOS on Google",
    "Создать token": "Create token",
    "Получить доступ к API": "Get API access",
    "Аккаунт ScreenScraper": "ScreenScraper account",
    "Получить API-ключ": "Get API key",
    "Загрузка эскизов": "Download thumbnails",
    "Исправление регистра имени BIOS": "Fix BIOS filename case",
    "Исправление регистра имён BIOS": "Fix BIOS filename case",
    "Перемещение файлов очистки в карантин": "Move cleanup files to quarantine",
    "Удаление файлов при очистке": "Delete files during cleanup",
    "Эскизы": "Thumbnails",
    "Оверлей": "Overlay",
    "Шейдер": "Shader",
    "Очистка": "Cleanup",
    "Открыть «Очистка и ремонт» и проверить перед перемещением в карантин": (
        "Open Cleanup and review before moving files to quarantine"
    ),
    "{status}; ядро: {core}": "{status}; core: {core}",
    "Отсутствуют: {items}": "Missing: {items}",
    "Ядро по умолчанию отсутствует: {paths}": "Default core is missing: {paths}",
    "Неверная контрольная сумма": "Checksum mismatch",
    "Файл не связан с текущими плейлистами или конфигурацией RetroArch": (
        "File is not referenced by the current playlists or RetroArch configuration"
    ),
    "Проверка RetroArch…": "Checking RetroArch…",
    "Найдено проблем: {count}": "Problems found: {count}",
    "Проблем не найдено — состояние в порядке": "No problems found — everything looks good",
    "Не удалось проверить: {error}": "Check failed: {error}",
    "Открыть": "Open",
    "Открыть вкладку «Эскизы» и загрузить или сопоставить файлы": (
        "Open Thumbnails and download or match the missing files"
    ),
    "Открыть «Плейлисты» и исправить путь или просканировать папку ROM": (
        "Open Playlists to fix the path or scan the ROM folder"
    ),
    "Открыть «Плейлисты» и выбрать установленное ядро": (
        "Open Playlists and select an installed core"
    ),
    "Открыть «Плейлисты» и заменить ядро по умолчанию": (
        "Open Playlists and replace the default core"
    ),
    "Открыть инструмент BIOS для проверки и импорта файла": (
        "Open the BIOS tool to verify or import the file"
    ),
    "Открыть вкладку «Оверлеи» и назначить существующий конфиг": (
        "Open Overlays and assign an existing config"
    ),
    "Открыть вкладку «Оверлеи» и выбрать изображение для конфига": (
        "Open Overlays and choose an image for the config"
    ),
    "Открыть вкладку «Шейдеры» и выбрать исправный пресет": (
        "Open Shaders and choose a working preset"
    ),
    "Отсутствуют: ": "Missing: ",
    "Ссылка {overlay_ref} не найдена": "Reference {overlay_ref} was not found",
    "В конфиге отсутствует или не найден PNG": "The config has no PNG reference or the PNG is missing",
    "Глобальный шейдер": "Global shader",
    "Ядро {core_dir}": "Core {core_dir}",
    "{preset_name}: файл {ref} не найден": "{preset_name}: file {ref} was not found",
    "Пресет {preset_name} не найден": "Preset {preset_name} was not found",
    # Dynamic strings (backup_manager, cleanup_dialog, screenscraper_client)
    "Сохранения игр (saves)": "Game saves (saves)",
    "Сохранения игр (saves / savefiles)": "Game saves (saves / savefiles)",
    "Внутриигровые сохранения (.srm, .mcr и др.)": "In-game saves (.srm, .mcr, etc.)",
    "Быстрые сохранения (states / savestates)": "Save states (states / savestates)",
    "Слоты быстрого сохранения RetroArch": "RetroArch save state slots",
    "Конфиги ядер, оверлеев и опций (config)": "Core, overlay, and option configs (config)",
    "Конфиги ядер, оверлеев и опций (config / remaps)": "Core, overlay, and remap configs (config / remaps)",
    "Папка config/: настройки ядер (.opt), конфиги игр (.cfg), глобальные пресеты": (
        "config/ folder: core options (.opt), game configs (.cfg), global presets"
    ),
    "Папка config/: настройки ядер (.opt), конфиги игр (.cfg), ремапы и глобальные пресеты": (
        "config/ & remaps/ folders: core options (.opt), game configs (.cfg), remaps, and global presets"
    ),
    "Плейлисты и история (playlists)": "Playlists and history (playlists)",
    "Файлы *.lpl, избранное и история запусков": "*.lpl files, favorites, and launch history",
    "Основной конфиг (retroarch.cfg)": "Main config (retroarch.cfg)",
    "Главный конфигурационный файл RetroArch и глобальные опции ядер": (
        "Main RetroArch configuration file and global core options"
    ),
    "Читы и геймпады (cheats / autoconfig)": "Cheats and controller profiles (cheats / autoconfig)",
    "Чит-коды и профили контроллеров": "Cheat codes and controller profiles",
    "Шейдеры (shaders)": "Shaders (shaders)",
    "Каталог шейдеров и пресетов GLSL/SLang": "Shaders directory and GLSL/SLang presets",
    "Оверлеи и рамки (overlay / overlays)": "Overlays and bezels (overlay / overlays)",
    "Папка GameBezels, системные рамки и .cfg оверлеев": (
        "GameBezels directory, system bezels, and overlay .cfg files"
    ),
    "Эскизы и обложки (thumbnails)": "Thumbnails and boxarts (thumbnails)",
    "Скачанные скриншоты, титульники и боксарты": "Downloaded snaps, title screens, and boxarts",
    "BIOS и системные файлы (system)": "BIOS and system files (system)",
    "Файлы BIOS и системные данные ядер": "BIOS files and core system data",
    "Эскиз (PNG)": "Thumbnail (PNG)",
    "Конфиг оверлея (.cfg)": "Overlay config (.cfg)",
    "Оверлей (GameBezels)": "Overlay (GameBezels)",
    # Static tr() keys from missing_tr_keys.json (1-100)
    " (из них универсальных: {count})": " (universal: {count})",
    " (сброс примерно через {minutes} мин.)": " (resets in ~{minutes} min)",
    "(индекс в кэше)": "(index cached)",
    "(индекс не загружен)": "(index not loaded)",
    "(не задан)": "(not set)",
    ", ошибок: {count}": ", errors: {count}",
    ".opt файлов": ".opt files",
    "7-Zip (7z.exe) не найден. Установите 7-Zip в стандартную папку или добавьте в PATH.": (
        "7-Zip (7z.exe) not found. Install 7-Zip to a standard folder or add it to PATH."
    ),
    "7-Zip архивы (*.7z);;Все файлы (*)": "7-Zip archives (*.7z);;All files (*)",
    "7z завершился с кодом {code}.\n{tail}": "7z exited with code {code}.\n{tail}",
    "<b>{name}</b> (ручной выбор из {repo})": "<b>{name}</b> (manual match from {repo})",
    "<b>{name}</b> (ручной выбор)": "<b>{name}</b> (manual match)",
    "API-ключ SteamGridDB не задан в Настройках.": "SteamGridDB API key is not set in Settings.",
    "Bezel Project:": "Bezel Project:",
    "Bezel отсутствует": "Bezel missing",
    "Boxarts (Обложка / Grid):": "Boxarts (Cover / Grid):",
    "GameBezel": "GameBezel",
    "Legacy (6 строк)": "Legacy (6-line)",
    "PNG локального оверлея не найден": "Local overlay PNG not found",
    "PNG оверлея не найден": "Overlay PNG not found",
    "PNG оверлея не найден на диске": "Overlay PNG file not found on disk",
    "ScreenScraper вернул некорректный ответ вместо JSON: {snippet}": (
        "ScreenScraper returned invalid response instead of JSON: {snippet}"
    ),
    "Snaps (Hero / Баннер):": "Snaps (Hero / Banner):",
    "System Art (bezelprojectSA-*)": "System Art (bezelprojectSA-*)",
    "Theme (bezelproject-*)": "Theme (bezelproject-*)",
    "Titles (Логотип):": "Titles (Logo):",
    "[{playlist}] 404 для '{label}' ({types})": "[{playlist}] 404 for '{label}' ({types})",
    "[{playlist}] Drag&Drop ({thumb_type}): '{game}' ← {file}": (
        "[{playlist}] Drag&Drop ({thumb_type}): '{game}' ← {file}"
    ),
    "[{playlist}] Загрузка каталога {repo}...": "[{playlist}] Loading catalog {repo}...",
    "[{playlist}] Не найдено: '{label}' (лучшее: '{best}', {score})": (
        "[{playlist}] Not found: '{label}' (best: '{best}', {score})"
    ),
    "[{playlist}] Ошибка загрузки индекса {repo}: {error}": (
        "[{playlist}] Failed to load index {repo}: {error}"
    ),
    "[{playlist}] Репозиторий libretro-thumbnails не задан — пропуск ({count} игр).": (
        "[{playlist}] libretro-thumbnails repository not configured — skipping ({count} games)."
    ),
    "[{playlist}] Ручное сопоставление{repo_note}: '{game}' → '{remote}'": (
        "[{playlist}] Manual match{repo_note}: '{game}' → '{remote}'"
    ),
    "[{playlist}] Сброшен ручной выбор для '{game}'.": (
        "[{playlist}] Cleared manual match for '{game}'."
    ),
    "[{playlist}] Скачано ({count}): '{label}' — {note}": (
        "[{playlist}] Downloaded ({count}): '{label}' — {note}"
    ),
    "[{playlist}] Скачано без сопоставления ({thumb_type}): '{game}' ← '{remote}'": (
        "[{playlist}] Direct download ({thumb_type}): '{game}' ← '{remote}'"
    ),
    "{error} Попытка прямой загрузки по точному имени без индекса.": (
        "{error} Trying direct download by exact name without index."
    ),
    "{name} отсутствует": "{name} missing",
    "{name} — не хватает: {missing} / {total}": "{name} — missing: {missing} / {total}",
    "{name} — не хватает: {miss} / {tot}": "{name} — missing: {miss} / {tot}",
    "{playlist} — общий оверлей ({kind})": "{playlist} — shared overlay ({kind})",
    "{playlist}: пропуск": "{playlist}: skipped",
    "{w}×{h} px, {kb:.1f} КБ": "{w}×{h} px, {kb:.1f} KB",
    "Авто ({score:.0%})": "Auto ({score:.0%})",
    "Авто (как в новом префиксе)": "Auto (match new prefix)",
    "Автоподбор": "Auto-match",
    "Автоподбор:": "Auto-match:",
    "Активный оверлей: {name}": "Active overlay: {name}",
    "Архив .7z:": "Archive .7z:",
    "Архивация 7-Zip...": "Archiving with 7-Zip...",
    "База (db_name):": "Database (db_name):",
    "Базовое название ({kind})": "Base title ({kind})",
    "Без конфига": "No config",
    "Без конфига (есть автоподбор)": "No config (auto-match available)",
    "Без конфига (нет совпадений)": "No config (no match)",
    "Без пробелов ({kind})": "No spaces ({kind})",
    "Без регистра ({kind})": "Case-insensitive ({kind})",
    "Безопасный поиск неиспользуемых файлов (карантин) и ремонт ядер в *.lpl": (
        "Safely find unused files (quarantine) and repair core paths in *.lpl"
    ),
    "Безопасный режим: переместить в карантин вместо удаления": (
        "Safe mode: move to quarantine instead of deleting"
    ),
    "Битое ядро": "Broken core",
    "Битые конфиги (нет PNG)": "Broken configs (missing PNG)",
    "Битые ядра": "Broken cores",
    "Будет выполнен поиск и скачивание недостающих оверлеев для <b>{pl_count}</b> плейлистов (игр без конфига: <b>{games_count}</b>).<br>Стиль Bezel Project: <b>{style}</b>.": (
        "Search and download missing overlays for <b>{pl_count}</b> playlists (games without config: <b>{games_count}</b>).<br>Bezel Project style: <b>{style}</b>."
    ),
    "Бэкап (7z)...": "Backup (7z)...",
    "Бэкап готов": "Backup complete",
    "Бэкап не завершён": "Backup failed",
    "Бэкап создан: {path} ({size})": "Backup created: {path} ({size})",
    "В {repo} нет универсального оверлея — можно выбрать локальный файл PNG/CFG.": (
        "No universal overlay found in {repo} — you can choose a local PNG/CFG file."
    ),
    "В {repo} универсальные оверлеи не найдены.": "No universal overlays found in {repo}.",
    "В плейлисте '{name}' уже есть все выбранные эскизы.": (
        "Playlist '{name}' already has all selected thumbnails."
    ),
    "В скобках указано количество непустых PNG-файлов в соответствующей папке плейлиста.": (
        "Numbers in brackets show non-empty PNG files in the corresponding playlist folder."
    ),
    "ВНИМАНИЕ: удалить НАВСЕГДА {count} файлов ({size}) с диска?\nОтменить удаление будет невозможно.": (
        "WARNING: PERMANENTLY delete {count} files ({size}) from disk?\nThis action cannot be undone."
    ),
    "Введите имя нового плейлиста (без .lpl):": "Enter new playlist name (without .lpl):",
    "Введите название игры, часть слова или регион...": (
        "Enter game title, partial word, or region..."
    ),
    "Вверх": "Move up",
    "Включить dithering во всех конфигах PS1": "Enable dithering in all PS1 configs",
    "Включить для ядра": "Enable for core",
    "Включить шейдеры глобально (video_shader_enable)": (
        "Enable shaders globally (video_shader_enable)"
    ),
    "Вниз": "Move down",
    "Во всех плейлистах уже присутствуют все выбранные эскизы.": (
        "All playlists already contain all selected thumbnails."
    ),
    "Все PS1 плейлисты": "All PS1 playlists",
    "Все PS1 плейлисты — не хватает: {miss} / {tot}": (
        "All PS1 playlists — missing: {miss} / {tot}"
    ),
    "Все записи": "All entries",
    "Все игры": "All games",
    "Все игры, у которых сейчас отсутствуют локальные эскизы выбранных типов (двойной клик — перейти к игре):": (
        "All games currently missing local thumbnails of selected types (double-click to jump to game):"
    ),
    "Все категории": "All categories",
    "Все платформы": "All platforms",
    "Все платформы: {total} (оверлеи: {bezels} [{b_files}], конфиги: {configs} [{c_files}])": (
        "All platforms: {total} (overlays: {bezels} [{b_files}], configs: {configs} [{c_files}])"
    ),
    "Все плейлисты": "All playlists",
    "Все эскизы есть": "All thumbnails present",
    "Всего": "Total",
    "Всего игр: {total} | Полных: {complete} | Не хватает: {missing}": (
        "Total games: {total} | Complete: {complete} | Missing: {missing}"
    ),
    "Всего игр: {total} | Полных: {complete} | Не хватает: {missing} | Показано: {shown}": (
        "Total games: {total} | Complete: {complete} | Missing: {missing} | Shown: {shown}"
    ),
    "Всего: {total} | С конфигом: {with_cfg} | Без конфига: {without_cfg} (автоподбор: {with_auto}) | Показано: {shown}": (
        "Total: {total} | With config: {with_cfg} | Missing config: {without_cfg} (auto-match: {with_auto}) | Shown: {shown}"
    ),
    "Всё готово": "All done",
    "Выберите ROM-файлы для добавления в плейлист": "Select ROM files to add to playlist",
    "Выберите вариант слева для предпросмотра": "Select an item on the left to preview",
    "Выберите игру слева для предпросмотра": "Select a game on the left to preview",
    "Выберите изображение оверлея": "Select overlay image",
    # 101-200
    "Выберите оверлей слева": "Select an overlay on the left",
    "Выберите папку с ROM-файлами": "Select directory with ROM files",
    "Выберите плейлист платформы.": "Please select a platform playlist.",
    "Выберите универсальный оверлей (PNG/JPG или .cfg)": (
        "Select a universal overlay (PNG/JPG or .cfg)"
    ),
    "Выберите универсальный оверлей или укажите локальный файл PNG/CFG": (
        "Select a universal overlay or choose a local PNG/CFG file"
    ),
    "Выберите хотя бы один тип эскизов (Snaps, Titles или Boxarts).": (
        "Select at least one thumbnail type (Snaps, Titles, or Boxarts)."
    ),
    "Выберите ядро": "Select core",
    "Выберите ядро в таблице.": "Select a core in the table.",
    "Выбран файл: {name}": "Selected file: {name}",
    "Выбрано разделов: {sel} из {total} | Файлов: {files} | Размер до сжатия: {size}": (
        "Selected categories: {sel} of {total} | Files: {files} | Uncompressed size: {size}"
    ),
    "Выбрано: {sel} из {total} файлов ({size})": "Selected: {sel} of {total} files ({size})",
    "Выбрать PNG/JPG с диска...": "Choose PNG/JPG from disk...",
    "Выбрать важные (сохранения + конфиги)": "Select important (saves + configs)",
    "Выбрать все": "Select all",
    "Выбрать всё": "Select all",
    "Выбрать и скачать": "Select & download",
    "Глобальный шейдер (retroarch.cfg + config/global.*)": (
        "Global shader (retroarch.cfg + config/global.*)"
    ),
    "Готово (ошибок: {count})": "Done (errors: {count})",
    "Ошибки ({count})...": "Errors ({count})...",
    "Показать список ошибок последней загрузки": "Show errors from the last download",
    "Ошибки загрузки ({count})": "Download Errors ({count})",
    "Во время последней загрузки возникло ошибок: {count}": "Errors occurred during the last download: {count}",
    "Источник / детали": "Source / Details",
    "Готово к архивации": "Ready to archive",
    "Готово: {name}": "Done: {name}",
    "Директория не существует:\n{path}": "Directory does not exist:\n{path}",
    "Для загруженных плейлистов не заданы репозитории Bezel Project.": (
        "No Bezel Project repositories are configured for the loaded playlists."
    ),
    "Для каждой платформы без совпадения игры будет один раз скачан общий оверлей системы из её репозитория Bezel Project и привязан ко всем ненайденным играм.": (
        "For each platform without a game match, one universal system overlay will be downloaded from its Bezel Project repo and linked to all unmatched games."
    ),
    "Для плейлиста '{name}' не задан репозиторий libretro-thumbnails.\nВы можете добавить сопоставление в Настройках.": (
        "No libretro-thumbnails repository is set for playlist '{name}'.\nYou can add a mapping in Settings."
    ),
    "Для поиска на ScreenScraper укажите Dev ID, Dev Password и аккаунт screenscraper.fr в «Настройки».": (
        "To search ScreenScraper, configure Dev ID, Dev Password, and your screenscraper.fr account in Settings."
    ),
    "Для поиска на ScreenScraper укажите Dev ID, Dev Password и аккаунт screenscraper.fr в разделе «Настройки».": (
        "To search ScreenScraper, configure Dev ID, Dev Password, and your screenscraper.fr account in Settings."
    ),
    "Добавить ROM...": "Add ROM...",
    "Дубликат": "Duplicate",
    "Дубликаты": "Duplicates",
    "Если исходный .cfg больше не используется другой игрой, он будет переименован вместо дублирования": (
        "If the source .cfg is not used by any other game, it will be renamed instead of duplicated"
    ),
    "Журнал": "Log",
    "Завершено. Скачано файлов: {files}, обработано игр: {processed}, не найдено: {not_found}": (
        "Finished. Downloaded files: {files}, processed games: {processed}, not found: {not_found}"
    ),
    "Загружено плейлистов: {count} из {path}": "Loaded playlists: {count} from {path}",
    "Загружено ядер: {cores}, файлов .opt в аудите: {opts}": (
        "Loaded cores: {cores}, .opt files audited: {opts}"
    ),
    "Загрузите картинку по URL или выберите PNG/JPG файл с диска": (
        "Load an image from URL or choose a PNG/JPG file from disk"
    ),
    "Загрузить каталог GitHub": "Load GitHub catalog",
    "Загрузить платформу": "Load platform",
    "Загрузить превью по URL": "Load preview from URL",
    "Загрузить список универсальных оверлеев для выбранного репозитория с GitHub": (
        "Fetch universal overlays list for the selected repository from GitHub"
    ),
    "Загрузка изображения по URL...": "Downloading image from URL...",
    "Загрузка индекса {repo}...": "Loading index {repo}...",
    "Загрузка каталога {repo} с GitHub...": "Loading catalog {repo} from GitHub...",
    "Загрузка каталога {repo}...": "Loading catalog {repo}...",
    "Загрузка оверлея...": "Loading overlay...",
    "Загрузка превью с GitHub...": "Loading preview from GitHub...",
    "Загрузка превью...": "Loading preview...",
    "Замена путей": "Path replacement",
    "Замена ядра в плейлисте": "Replace core in playlist",
    "Заменить в {playlist}:\n  {old}\n→ {new}?": "Replace in {playlist}:\n  {old}\n→ {new}?",
    "Заменить на установленное ядро:": "Replace with installed core:",
    "Заменить путь ROM...": "Replace ROM path...",
    "Заменить ядро в плейлисте": "Replace core in playlist",
    "Запрос (название):": "Query (title):",
    "Запрос:": "Query:",
    "Затронуто записей": "Affected entries",
    "Значение:": "Value:",
    "ИТОГО (все платформы, без дублей)": "TOTAL (all platforms, deduplicated)",
    "ИТОГО (все плейлисты)": "TOTAL (all playlists)",
    "Игр": "Games",
    "Игра": "Game",
    "Игра / Цель:": "Game / Target:",
    "Игра:": "Game:",
    "Игровые .opt": "Per-game .opt",
    "Игры, для которых не удалось найти или скачать эскизы во время загрузки (двойной клик — перейти к игре):": (
        "Games whose thumbnails could not be found or downloaded during fetch (double-click to jump to game):"
    ),
    "Идёт подбор совпадения...": "Matching in progress...",
    "Изображение загружено. Нажмите «Создать оверлей и конфиг».": (
        "Image loaded. Click \"Create overlay & config\"."
    ),
    "Изображение:": "Image:",
    "Изображения (*.png *.jpg *.jpeg *.webp *.bmp);;Все файлы (*)": (
        "Images (*.png *.jpg *.jpeg *.webp *.bmp);;All files (*)"
    ),
    "Имя .cfg:": ".cfg name:",
    "Имя ROM (.cfg)": "ROM name (.cfg)",
    "Имя конфига:": "Config name:",
    "Имя оверлея:": "Overlay name:",
    "Имя файла:": "Filename:",
    "Имя ядра:": "Core name:",
    "Индекс {repo} загружен ({count} записей).": "Index {repo} loaded ({count} entries).",
    "Индекс {repo} загружен ({count} игр).": "Index {repo} loaded ({count} games).",
    "Индекс не загружен": "Index not loaded",
    "Индекс репозитория ещё не загружен": "Repository index is not loaded yet",
    "Информация об игре": "Game Information",
    "Информация об оверлее": "Overlay Information",
    "Использовать универсальный оверлей системы, если обложка для игры не найдена": (
        "Use universal system overlay if game bezel is not found"
    ),
    "Источник": "Source",
    "Кандидат: {name} ({score})": "Candidate: {name} ({score})",
    "Каталог {repo} загружен ({count} оверлеев).": "Catalog {repo} loaded ({count} overlays).",
    "Каталог {repo}: {error}": "Catalog {repo}: {error}",
    "Категория": "Category",
    "Категория:": "Category:",
    "Клиент Bezel Project недоступен": "Bezel Project client is unavailable",
    "Ключи через запятую:": "Keys (comma-separated):",
    "Конвертированный файл не является PNG": "Converted file is not a valid PNG",
    "Конвертировать в JSON": "Convert to JSON",
    "Конфиг {core}": "Config {core}",
    "Конфиг «{src}» переименован в «{dest}»": "Config '{src}' renamed to '{dest}'",
    "Конфиг есть": "Has config",
    "Конфиг отсутствует": "Config missing",
    "Конфиг уже существует": "Config already exists",
    "Конфиги (.cfg)": "Configs (.cfg)",
    "Критическая ошибка загрузки: {error}": "Fatal download error: {error}",
    "Локальное совпадение не найдено": "No local match found",
    "Локальные": "Local",
    # 201-300
    "Локальный список": "Local list",
    "Лучшее совпадение": "Best match",
    "Лучший кандидат ниже порога: {name} ({score:.0%})": (
        "Best candidate below threshold: {name} ({score:.0%})"
    ),
    "Массовая замена пути ROM": "Bulk Replace ROM Path",
    "Массово задать опцию — Ключ:": "Bulk set option — Key:",
    "Место ({subdir}): {total} (оверлеи: {bezels} [{b_files}] • конфиги: {configs} [{c_files}]) | {total_note}": (
        "Disk ({subdir}): {total} (overlays: {bezels} [{b_files}] • configs: {configs} [{c_files}]) | {total_note}"
    ),
    "Место на диске (всего): {size}": "Disk usage (total): {size}",
    "Место на диске: {total_note}": "Disk usage: {total_note}",
    "Место на диске: подсчёт...": "Disk usage: calculating...",
    "Место на диске: —": "Disk usage: —",
    "Место: {total} (Snaps: {snaps} • Titles: {titles} • Boxarts: {boxarts}) | Все плейлисты: {all_total}": (
        "Disk: {total} (Snaps: {snaps} • Titles: {titles} • Boxarts: {boxarts}) | All playlists: {all_total}"
    ),
    "Можно перетащить PNG/JPG/WebP файл прямо на карточку": (
        "Drag and drop a PNG/JPG/WebP file onto this card"
    ),
    "Можно перетащить сюда PNG/JPG/WebP файл для создания оверлея": (
        "Drag and drop a PNG/JPG/WebP file here to create an overlay"
    ),
    "На ScreenScraper ничего не найдено.": "Nothing found on ScreenScraper.",
    "На SteamGridDB ничего не найдено.": "Nothing found on SteamGridDB.",
    "Нажмите «Загрузить каталог GitHub», чтобы загрузить {repo}": (
        "Click \"Load GitHub catalog\" to fetch {repo}"
    ),
    "Нажмите «Найти» для поиска на SteamGridDB.": "Click \"Search\" to search SteamGridDB.",
    "Нажмите «Найти» для поиска оверлея (bezel-16-9)": (
        "Click \"Search\" to look up an overlay (bezel-16-9)"
    ),
    "Нажмите «Найти», чтобы искать на ScreenScraper": (
        "Click \"Search\" to search ScreenScraper"
    ),
    "Название": "Title",
    "Название (SteamGridDB)": "Title (SteamGridDB)",
    "Название (label)": "Title (label)",
    "Название (label):": "Title (label):",
    "Название в libretro-thumbnails": "Name in libretro-thumbnails",
    "Название игры для поиска на ScreenScraper...": "Game title to search on ScreenScraper...",
    "Название игры или региона...": "Game title or region...",
    "Название игры...": "Game title...",
    "Название или путь ROM...": "Title or ROM path...",
    "Название:": "Title:",
    "Назначен глобальный пресет: {name}": "Assigned global preset: {name}",
    "Назначить глобально": "Assign globally",
    "Назначить пресет ядру": "Assign preset to core",
    "Найдено ROM: {found}, добавлено новых записей: {added}": (
        "ROMs found: {found}, new entries added: {added}"
    ),
    "Найдено на ScreenScraper: {count}": "Found on ScreenScraper: {count}",
    "Найдено название, но отсутствуют выбранные типы PNG на сервере": (
        "Title matched, but selected PNG types are missing on server"
    ),
    "Найдено неиспользуемых файлов: {orphans} | Битых ссылок на ядра: {cores}": (
        "Unused files found: {orphans} | Broken core references: {cores}"
    ),
    "Найдено результатов: {count}": "Results found: {count}",
    "Найдено универсальных оверлеев в {repo}: {count}.": (
        "Universal overlays found in {repo}: {count}."
    ),
    "Найдено универсальных оверлеев: {count}.": "Universal overlays found: {count}.",
    "Найти": "Search",
    "Найти и скачать недостающие оверлеи из GitHub (<b>{repo}</b>) для <b>{count}</b> игр без конфига.": (
        "Find and download missing overlays from GitHub (<b>{repo}</b>) for <b>{count}</b> games without config."
    ),
    "Настройки": "Settings",
    "Не выбрано ни одного существующего файла или каталога для бэкапа.": (
        "No existing files or folders selected for backup."
    ),
    "Не загружено — нажмите «Найти»": "Not loaded — click \"Search\"",
    "Не задан репозиторий на сервере": "Remote repository not configured",
    "Не заданы ключи ScreenScraper API (Dev ID и Dev Password) в Настройках.": (
        "ScreenScraper API credentials (Dev ID and Dev Password) are not set in Settings."
    ),
    "Не используется ни в одном конфиге RetroArch": "Not referenced by any RetroArch config",
    "Не найдено": "Not found",
    "Не найдено игр без конфига с локальным совпадением ≥ {pct}.": (
        "No games without config found with local match >= {pct}."
    ),
    "Не найдено на сервере": "Not found on server",
    "Не найдено на сервере ({count})": "Not found on server ({count})",
    "Не найдено на сервере (можно подобрать вручную)": (
        "Not found on server (can be matched manually)"
    ),
    "Не найдены на сервере": "Not found on server",
    "Не удалось декодировать изображение (неподдерживаемый формат)": (
        "Failed to decode image (unsupported format)"
    ),
    "Не удалось загрузить": "Failed to load",
    "Не удалось загрузить дерево {repo}": "Failed to load repository tree for {repo}",
    "Не удалось загрузить индекс для {repo}:\n{error}": (
        "Failed to load index for {repo}:\n{error}"
    ),
    "Не удалось загрузить оверлей": "Failed to load overlay",
    "Не удалось загрузить превью": "Failed to load preview",
    "Не удалось загрузить список универсальных оверлеев: {error}": (
        "Failed to load universal overlays list: {error}"
    ),
    "Не удалось обновить список платформ: {error}": "Failed to refresh platforms list: {error}",
    "Не удалось открыть буфер для конвертации в PNG": "Failed to open buffer for PNG conversion",
    "Не удалось получить изображение оверлея": "Failed to retrieve overlay image",
    "Не удалось прочитать изображение": "Failed to read image",
    "Не удалось прочитать изображение универсального оверлея": (
        "Failed to read universal overlay image"
    ),
    "Не удалось прочитать изображение: {error}": "Failed to read image: {error}",
    "Не удалось прочитать плейлист {name}:\n{error}": "Failed to read playlist {name}:\n{error}",
    "Не удалось скачать {label}: {error}": "Failed to download {label}: {error}",
    "Не удалось скачать изображение SteamGridDB: {error}": (
        "Failed to download SteamGridDB image: {error}"
    ),
    "Не удалось сохранить config.json:\n{error}": "Failed to save config.json:\n{error}",
    "Не удалось сохранить плейлист:\n{error}": "Failed to save playlist:\n{error}",
    "Не удалось сохранить эскиз:\n{error}": "Failed to save thumbnail:\n{error}",
    "Не удалось удалить файл:\n{error}": "Failed to delete file:\n{error}",
    "Не указан в .cfg": "Not specified in .cfg",
    "Не указан источник изображения или .cfg оверлея": (
        "No image source or overlay .cfg specified"
    ),
    "Недопустимое имя плейлиста: {name}": "Invalid playlist name: {name}",
    "Неизвестная ошибка API": "Unknown API error",
    "Неиспользуемые GameBezels": "Unused GameBezels",
    "Неиспользуемые конфиги оверлеев (.cfg)": "Unused overlay configs (.cfg)",
    "Неиспользуемые эскизы (PNG)": "Unused thumbnails (PNG)",
    "Некорректный JSON от SteamGridDB: {error}": "Invalid JSON from SteamGridDB: {error}",
    "Нельзя сохранить архив внутрь папки, которая сама включена в бэкап.": (
        "Cannot save archive inside a folder included in the backup."
    ),
    "Неожиданный формат ответа SteamGridDB.": "Unexpected SteamGridDB response format.",
    "Неподдерживаемый формат плейлиста: {name}": "Unsupported playlist format: {name}",
    "Несохранённые изменения": "Unsaved changes",
    "Нет PNG файла": "No PNG file",
    "Нет ROM с таким именем в плейлистах для «{core}»": (
        "No ROM with this name in playlists for '{core}'"
    ),
    "Нет данных": "No data",
    "Нет данных для бэкапа": "Nothing to back up",
    "Нет доступных универсальных оверлеев": "No universal overlays available",
    "Нет игры в плейлисте «{name}»": "Game not found in playlist '{name}'",
    "Нет ключа": "No key",
    "Нет локального оверлея": "No local overlay",
    "Нет оверлея": "No overlay",
    "Нет папки": "No folder",
    "Нет плейлиста": "No playlist",
    "Нет плейлистов": "No playlists",
    "Нет подходящих совпадений": "No suitable matches",
    "Нет превью": "No preview",
    "Нет пути": "No path",
    # 301-400
    "Нет репозиториев": "No repositories",
    "Нет совпадений": "No matches",
    "Нет совпадений в репозитории": "No matches in repository",
    "Нет типов": "No types",
    "Нет файла": "No file",
    "Нет файла ROM": "Missing ROM file",
    "Нечёткое ({kind})": "Fuzzy ({kind})",
    "Нечёткое совпадение ({kind})": "Fuzzy match ({kind})",
    "Низкая уверенность ({score} < {threshold})": "Low confidence ({score} < {threshold})",
    "Низкое ({score:.0%})": "Low ({score:.0%})",
    "Ничего не выбрано": "Nothing selected",
    "Ничего не найдено. Попробуйте изменить запрос или выбрать «Все платформы».": (
        "Nothing found. Try changing the query or selecting \"All platforms\"."
    ),
    "Новый плейлист": "New Playlist",
    "Новый плейлист...": "New playlist...",
    "Новый префикс:": "New prefix:",
    "Обновить индекс": "Refresh index",
    "Обновить каталог": "Refresh catalog",
    "Обновить оверлеи": "Refresh overlays",
    "Обновить список платформ": "Refresh platforms list",
    "Обновление списка платформ с GitHub...": "Refreshing platforms list from GitHub...",
    "Обновлено записей в {playlist}: {count}.": "Updated entries in {playlist}: {count}.",
    "Обновлено записей: {count}": "Updated entries: {count}",
    "Обновлено конфигов: {applied}{fb_note}, пропущено: {skipped}": (
        "Updated configs: {applied}{fb_note}, skipped: {skipped}"
    ),
    "Обновлено файлов опций PS1: {count}": "Updated PS1 option files: {count}",
    "Обновлено файлов: {count}": "Updated files: {count}",
    "Обработано файлов: {count} ({size}).": "Processed files: {count} ({size}).",
    "Обратные слэши (Windows)": "Backslashes (Windows)",
    "Общий итог учитывает каждую папку GameBezels и папку конфигов ядра один раз (если несколько плейлистов используют общую систему или ядро).": (
        "Grand total counts each GameBezels and core config folder once (when multiple playlists share the same system or core)."
    ),
    "Общий оверлей платформы — удобно применять, если для игры нет отдельной обложки": (
        "Platform shared overlay — useful when a game has no individual bezel"
    ),
    "Общий оверлей платформы...": "Platform overlay...",
    "Оверлеи (*.png *.jpg *.jpeg *.webp *.bmp *.cfg);;Все файлы (*)": (
        "Overlays (*.png *.jpg *.jpeg *.webp *.bmp *.cfg);;All files (*)"
    ),
    "Оверлеи (GameBezels)": "Overlays (GameBezels)",
    "Оверлей '{name}.png' не найден (404)": "Overlay '{name}.png' not found (404)",
    "Оверлей (thebezelproject)": "Overlay (thebezelproject)",
    "Оверлей / Предложение": "Overlay / Suggestion",
    "Оверлей создан из {name}": "Overlay created from {name}",
    "Ожидание загрузки, затем {repo}...": "Waiting for download, then {repo}...",
    "Операция отменена пользователем. ": "Operation cancelled by user. ",
    "Операция отменена. ": "Operation cancelled. ",
    "Операция прервана из-за ошибки. ": "Operation aborted due to an error. ",
    "Прервано с ошибкой": "Aborted with error",
    "Повреждение файловой системы": "Filesystem Corruption Detected",
    (
        "Обнаружена ошибка чтения/записи накопителя (вероятно, повреждена "
        "файловая система флешки или SD-карты):\n{error}\n\n"
        "Загрузка остановлена. Рекомендуется прекратить любые действия с "
        "накопителем и выполнить проверку файловой системы "
        "(например, chkdsk {drive} /f) до продолжения работы."
    ): (
        "A storage read/write error was detected (the USB drive or SD card "
        "filesystem is likely corrupted):\n{error}\n\n"
        "Download has been stopped. It is recommended to stop all operations on "
        "this drive and run a filesystem check (e.g. chkdsk {drive} /f) before continuing."
    ),
    "Опции ядер (.opt) — аудит и массовое применение": "Core options (.opt) — audit and bulk apply",
    "Оставьте пустым для локальных путей или укажите префикс (например /media/roms):": (
        "Leave empty for local paths or enter a prefix (e.g. /media/roms):"
    ),
    "Ответ не является PNG: {url}": "Response is not a valid PNG: {url}",
    "Отключить для ядра": "Disable for core",
    "Открыть папку эскизов": "Open thumbnails folder",
    "Открыть поиск в Google (браузер)": "Open Google search (browser)",
    "Отмена архивации...": "Cancelling archive...",
    "Отмена...": "Cancelling...",
    "Отменено": "Cancelled",
    "Отменить": "Cancel",
    "Отменить изменения": "Discard changes",
    "Отменить скачивание": "Cancel download",
    "Отсутствует": "Missing",
    "Отсутствует локально ({count})": "Missing locally ({count})",
    "Отсутствует на сервере": "Missing on server",
    "Отсутствуют": "Missing",
    "Отсутствующее ядро (core_path)": "Missing core (core_path)",
    "Отсутствующие локальные ROM": "Missing local ROMs",
    "Отчёт по ненайденным": "Missing Report",
    "Отчёт по ненайденным ({count})": "Missing Report ({count})",
    "Отчёт по отсутствующим и ненайденным эскизам": "Missing & Not-Found Thumbnails Report",
    "Отчёт сохранён в:\n{path}": "Report saved to:\n{path}",
    "Оценка": "Score",
    "Очистка завершена": "Cleanup finished",
    "Очистка и ремонт...": "Cleanup & Repair...",
    "Очистка неиспользуемых файлов": "Clean up unused files",
    "Очистка неиспользуемых файлов и проверка ядер": "Unused Files Cleanup & Core Repair",
    "Предпросмотр очистки": "Cleanup preview",
    "Будет перемещено: {count} файлов, {size}. Проверьте назначения перед продолжением.": (
        "Files to move: {count}, {size}. Review destinations before continuing."
    ),
    "Будет удалено навсегда: {count} файлов, {size}. Это действие нельзя отменить.": (
        "Files to delete permanently: {count}, {size}. This action cannot be undone."
    ),
    "Некоторые строки будут пропущены; см. результат в таблице.": (
        "Some items will be skipped; see the result column."
    ),
    "Исходный файл": "Source file",
    "Действие": "Action",
    "Путь назначения": "Destination",
    "Проверка": "Status",
    "Будет выполнено": "Ready",
    "В карантин": "Quarantine",
    "Переместить в карантин": "Move to quarantine",
    "Удалить навсегда": "Delete permanently",
    "Путь выходит за пределы папки RetroArch": "Path is outside the RetroArch folder",
    "Путь назначения выходит за пределы карантина": "Destination is outside the quarantine folder",
    "Файл уже отсутствует; действие будет пропущено": "File is already missing; this action will be skipped",
    "Очищенное имя ({kind})": "Cleaned name ({kind})",
    "Ошибка ScreenScraper API (HTTP {code}): {snippet}": (
        "ScreenScraper API error (HTTP {code}): {snippet}"
    ),
    "Ошибка авторизации ScreenScraper (HTTP {code}): проверьте Dev ID / Dev Password и логин/пароль. {snippet}": (
        "ScreenScraper auth error (HTTP {code}): check Dev ID / Dev Password and username/password. {snippet}"
    ),
    "Ошибка авторизации SteamGridDB (HTTP {code}): проверьте API-ключ.": (
        "SteamGridDB auth error (HTTP {code}): check your API key."
    ),
    "Ошибка загрузки URL: {error}": "Failed to load URL: {error}",
    "Ошибка загрузки {repo}: {error}": "Failed to load {repo}: {error}",
    "Ошибка загрузки индекса": "Index load error",
    "Ошибка загрузки индекса {repo}: {error}": "Failed to load index {repo}: {error}",
    "Ошибка изображения": "Image error",
    "Ошибка кодирования изображения в PNG": "Failed to encode image as PNG",
    "Ошибка поиска универсальных оверлеев ({repo}): {error}": (
        "Failed to fetch universal overlays ({repo}): {error}"
    ),
    "Ошибка сети SteamGridDB: {error}": "SteamGridDB network error: {error}",
    "Ошибка сканирования: {error}": "Scan error: {error}",
    "Ошибка скачивания {label}: {error}": "Failed to download {label}: {error}",
    "Ошибка скачивания изображения: {error}": "Failed to download image: {error}",
    "Ошибка сохранения": "Save error",
    "Ошибка сохранения конфигурации: {error}": "Failed to save configuration: {error}",
    "Ошибка чтения {name}: {error}": "Failed to read {name}: {error}",
    "Ошибка: {error}": "Error: {error}",
    "Ошибки очистки": "Cleanup errors",
    "Ошибки:": "Errors:",
    "Папка GameBezels": "GameBezels folder",
    "Папка RetroArch не выбрана или не найдена": "RetroArch directory is not selected or missing",
    "Папка RetroArch не найдена": "RetroArch directory not found",
    "Папка RetroArch не найдена: {path}": "RetroArch directory not found: {path}",
    "Открыть папку настроек ядра": "Open core configuration folder",
    "Папка настроек ядра не найдена: {path}": "Core configuration folder not found: {path}",
    "Сначала выберите папку конфигурации ядра.": "Select a core configuration folder first.",
    "Параметры выбранного ядра": "Selected core options",
    "Фильтр параметров:": "Option filter:",
    "Показать параметры": "Show options",
    "Текущие значения": "Current values",
    "Дважды щёлкните, чтобы подготовить массовое изменение": (
        "Double-click to prepare a bulk change"
    ),
    "Общие настройки": "Global settings",
    "Ядро: {core} | Параметров: {opts} | Файлов настроек: {files}": (
        "Core: {core} | Options: {opts} | Settings files: {files}"
    ),
    "Оставьте пустым, чтобы обнаружить все имеющиеся параметры": (
        "Leave blank to discover all existing options"
    ),
    "Например: option_name_from_core": "For example: option_name_from_core",
    "Редактирование шейдера: {name}": "Edit shader preset: {name}",
    "Пресет шейдера не найден": "Shader preset not found",
    "Для выбранного ядра и глобального профиля нет пресета для редактирования.": (
        "There is no preset to edit for the selected core or global profile."
    ),
    "Путь бэкапа должен быть относительным к папке RetroArch.": (
        "Backup paths must be relative to the RetroArch directory."
    ),
    "Путь бэкапа выходит за пределы папки RetroArch: {path}": (
        "Backup path is outside the RetroArch directory: {path}"
    ),
    "Папка карантина": "Quarantine folder",
    "Папка конфигов": "Configs folder",
    "Папка не задана": "Directory not set",
    "Папка не найдена": "Folder not found",
    "Папка плейлистов не найдена": "Playlists folder not found",
    "Папка плейлистов не найдена: {path}": "Playlists folder not found: {path}",
    "Папка эскизов:": "Thumbnails folder:",
    # 401-500
    "Первые ошибки:": "First errors:",
    "Переименование конфига для {rom_stem}...": "Renaming config for {rom_stem}...",
    "Переименование конфига...": "Renaming config...",
    "Переименовать / Продублировать все": "Rename / Duplicate all",
    "Переименовать конфиг": "Rename config",
    "Переименовать совпадающие локальные миниатюры (Snaps/Titles/Boxarts)": (
        "Rename matching local thumbnails (Snaps/Titles/Boxarts)"
    ),
    "Переименовать/продублировать конфиги оверлеев для {count} игр?": (
        "Rename/duplicate overlay configs for {count} games?"
    ),
    "Переименовывать .cfg (если не занят)": "Rename .cfg (if unused)",
    "Переместить {count} файлов ({size}) в папку карантина?\n{path}": (
        "Move {count} files ({size}) to quarantine folder?\n{path}"
    ),
    "Переместить выбранные в карантин": "Move selected to quarantine",
    "Пересканировать": "Rescan",
    "Перескачать все для игры": "Redownload all for game",
    "Платформа": "Platform",
    "Платформа:": "Platform:",
    "Плейлист": "Playlist",
    "Плейлист «{name}.lpl» уже существует.": "Playlist '{name}.lpl' already exists.",
    "Плейлист не выбран": "No playlist selected",
    "Плейлист обновлён": "Playlist updated",
    "Плейлист:": "Playlist:",
    "Плейлисты": "Playlists",
    "Подбор оверлея — {label}": "Match Overlay — {label}",
    "Подбор сопоставления — {label}": "Match Game — {label}",
    "Подготовка к скачиванию...": "Preparing download...",
    "Подзаголовок ({kind})": "Subtitle match ({kind})",
    "Подобрать / Скачать / Создать...": "Match / Download / Create...",
    "Подобрать вручную...": "Match manually...",
    "Подсчёт размеров...": "Calculating sizes...",
    "Подтверждение": "Confirmation",
    "Подходящие ROM-файлы в выбранной папке не найдены.": (
        "No matching ROM files found in the selected folder."
    ),
    "Поиск «{query}» на ScreenScraper...": "Searching '{query}' on ScreenScraper...",
    "Поиск «{query}» на SteamGridDB...": "Searching '{query}' on SteamGridDB...",
    "Поиск в репозитории:": "Search repository:",
    "Поиск игры или имени .cfg...": "Search game or .cfg name...",
    "Поиск игры...": "Search game...",
    "Поиск неиспользуемых файлов и проверка ядер...": (
        "Scanning for unused files and checking cores..."
    ),
    "Поиск оверлея:": "Search overlay:",
    "Поиск по подстроке": "Substring search",
    "Поиск среди локальных:": "Search local:",
    "Поиск универсальных оверлеев в {repo}...": "Searching universal overlays in {repo}...",
    "Поиск...": "Searching...",
    "Показать объём на диске по каждому плейлисту и итого": (
        "Show disk usage per playlist and grand total"
    ),
    "Показать объём на диске по каждому плейлисту и итого для эскизов и оверлеев": (
        "Show disk usage per playlist and total for thumbnails and overlays"
    ),
    "Получен пустой ответ от сервера изображений": "Received empty response from image server",
    "Получен пустой файл от ScreenScraper": "Received empty file from ScreenScraper",
    "Похожее название": "Similar title",
    "Превышен лимит GitHub API при запросе {url}{reset_note}.": (
        "GitHub API rate limit exceeded requesting {url}{reset_note}."
    ),
    "Превышен лимит GitHub API при запросе {url}{reset_note}. Можно указать GitHub Token в настройках.": (
        "GitHub API rate limit exceeded requesting {url}{reset_note}. You can add a GitHub Token in Settings."
    ),
    "Превышен лимит запросов SteamGridDB (HTTP 429).": "SteamGridDB rate limit exceeded (HTTP 429).",
    "Превышена квота или сервер ScreenScraper перегружен (HTTP {code}). Попробуйте позже. {snippet}": (
        "ScreenScraper quota exceeded or server overloaded (HTTP {code}). Please try later. {snippet}"
    ),
    "Превью": "Preview",
    "Предпросмотр оверлея (16:9)": "Overlay Preview (16:9)",
    "Предпросмотр предлагаемого оверлея: {name}": "Suggested overlay preview: {name}",
    "Пресет PS1 не найден:\n{path}": "PS1 preset not found:\n{path}",
    "Пресет шейдера:": "Shader preset:",
    "Пресет ядра": "Core preset",
    "Префикс пути (необязательно)": "Path prefix (optional)",
    "Привязан оверлей ({bezel}) к конфигу ({cfg})": "Linked overlay ({bezel}) to config ({cfg})",
    "Привязать / Продублировать конфиг": "Link / Duplicate config",
    "Привязка универсального оверлея {name}...": "Linking universal overlay {name}...",
    "Применение конфигов...": "Applying configs...",
    "Применить": "Apply",
    "Применить ко всем файлам ядра": "Apply to all core files",
    "Применить универсальный": "Apply universal",
    "Применить ядро ко всем": "Apply core to all",
    "Причина": "Reason",
    "Причина / Предположение": "Reason / Issue",
    "Проверить": "Verify",
    "Проверка ссылок на отсутствующие ядра в файлах *.lpl. После повторного сканирования игр замену можно повторить здесь одним кликом.": (
        "Check *.lpl files for references to missing cores. After rescanning games, you can repeat the replacement here in one click."
    ),
    "Проверка ядер плейлистов (*.lpl)": "Playlist core verification (*.lpl)",
    "Продублирован конфиг из «{src}»": "Duplicated config from '{src}'",
    "Продублировать / Привязать конфиг": "Duplicate / Link config",
    "Продублировать конфиг": "Duplicate config",
    "Продублировать конфиги оверлеев для {count} игр?": (
        "Duplicate overlay configs for {count} games?"
    ),
    "Пропишет pcsx_rearmed_dithering='enabled' и pcsx_rearmed_neon_xtreme_dithering='enabled' в retroarch-core-options.cfg, PCSX-ReARMed.opt и все индивидуальные *.opt PS1": (
        "Sets pcsx_rearmed_dithering='enabled' and pcsx_rearmed_neon_xtreme_dithering='enabled' in retroarch-core-options.cfg, PCSX-ReARMed.opt, and all per-game PS1 *.opt files"
    ),
    "Прямое совпадение (без индекса)": "Direct match (no index)",
    "Прямые слэши (Linux / PSC / Vita / Switch)": "Forward slashes (Linux / PSC / Vita / Switch)",
    "Пути": "Paths",
    "Путь к ROM": "ROM path",
    "Путь к ROM:": "ROM path:",
    "Путь к конфигу:": "Config path:",
    "Путь к ядру:": "Core path:",
    "Путь конфига:": "Config path:",
    "Раздел": "Category",
    "Разделители пути:": "Path separators:",
    "Размер": "Size",
    "Редактировать запись плейлиста": "Edit Playlist Entry",
    "Редактировать...": "Edit...",
    "Результат операции с оверлеями": "Overlay Operation Result",
    "Репозиторий BezelProject:": "BezelProject repo:",
    "Репозиторий {repo} не найден": "Repository {repo} not found",
    "Репозиторий не загружен — выберите платформу в списке выше и нажмите «Загрузить платформу».": (
        "Repository not loaded — select a platform above and click \"Load platform\"."
    ),
    "Репозиторий не задан": "Repository not configured",
    "Репозиторий не найден: {repo}": "Repository not found: {repo}",
    "Репозиторий: {repo} {state}": "Repository: {repo} {state}",
    "Репозиторий: не задан (настраивается в Настройках)": (
        "Repository: not configured (set in Settings)"
    ),
    "Репозиторий: —": "Repository: —",
    "Ручной ({repo}): {name}": "Manual ({repo}): {name}",
    "Ручной выбор": "Manual match",
    "Ручной выбор ({repo})": "Manual match ({repo})",
    "Ручной: {name}": "Manual: {name}",
    # 501-600
    "Сбросить (как глобальный)": "Reset (use global)",
    "Сбросить выбор": "Reset match",
    "Сервер вернул пустой файл": "Server returned an empty file",
    "Сетевая ошибка при запросе к ScreenScraper: {error}": (
        "Network error querying ScreenScraper: {error}"
    ),
    "Система": "System",
    "Сканирование ROM": "ROM Scan",
    "Сканирование {core_dir} и GameBezels/{subdir}...": (
        "Scanning {core_dir} and GameBezels/{subdir}..."
    ),
    "Сканирование...": "Scanning...",
    "Сканировать папку...": "Scan folder...",
    "Скачано без сопоставления: {label} (источник: {source}) ✓": (
        "Direct download: {label} (source: {source}) ✓"
    ),
    "Скачано из ScreenScraper: {label} ({title}) ✓": (
        "Downloaded from ScreenScraper: {label} ({title}) ✓"
    ),
    "Скачано из SteamGridDB: {label} ({title}) ✓": (
        "Downloaded from SteamGridDB: {label} ({title}) ✓"
    ),
    "Скачать": "Download",
    "Скачать (все плейлисты)": "Download (all playlists)",
    "Скачать (плейлист)": "Download (playlist)",
    "Скачать без сопоставления": "Download directly",
    "Скачать все доступные": "Download all available",
    "Скачать всё": "Download all",
    "Скачать выбранные в главном окне типы эскизов из этого пункта без сохранения ручной привязки": (
        "Download enabled thumbnail types from this item without saving a manual match"
    ),
    "Скачать и создать конфиг": "Download & create config",
    "Скачать как Boxart": "Download as Boxart",
    "Скачать как Snap": "Download as Snap",
    "Скачать как Title": "Download as Title",
    "Скачать недостающие (все плейлисты)": "Download missing (all playlists)",
    "Скачать недостающие (плейлист)": "Download missing (playlist)",
    "Скачать недостающие для игры": "Download missing for game",
    "Скачать недостающие оверлеи и конфиги из репозитория thebezelproject для текущего плейлиста": (
        "Download missing overlays and configs from thebezelproject repository for current playlist"
    ),
    "Скачать недостающие оверлеи с The Bezel Project для всех плейлистов сразу": (
        "Download missing overlays from The Bezel Project for all playlists at once"
    ),
    "Скачать обложку": "Download boxart",
    "Скачать оверлеи для всех плейлистов": "Download overlays for all playlists",
    "Скачать оверлей и создать конфиг": "Download overlay & create config",
    "Скачать с The Bezel Project": "Download from The Bezel Project",
    "Скачать скриншот": "Download snap",
    "Скачать титульник": "Download title",
    "Скачивание {label}...": "Downloading {label}...",
    "Скачивание из ScreenScraper ({count} файл(ов))...": (
        "Downloading from ScreenScraper ({count} file(s))..."
    ),
    "Скачивание из SteamGridDB ({count} файл(ов))...": (
        "Downloading from SteamGridDB ({count} file(s))..."
    ),
    "Скачивание оверлеев для всех плейлистов ({count})...": (
        "Downloading overlays for all playlists ({count})..."
    ),
    "Скачивание оверлеев из {repo}...": "Downloading overlays from {repo}...",
    "Скачивание оверлея {name}.png...": "Downloading overlay {name}.png...",
    "Скачивание оверлея для «{title}»...": "Downloading overlay for '{title}'...",
    "Скачивание универсального оверлея {name}.png...": (
        "Downloading universal overlay {name}.png..."
    ),
    "Скопировать шейдер PS1 (PCSX-ReARMed) глобально": (
        "Copy PS1 shader (PCSX-ReARMed) globally"
    ),
    "Сначала загрузите плейлисты.": "Load playlists first.",
    "Снять все": "Unselect all",
    "Снять всё": "Deselect all",
    "Совпадение / Статус": "Match / Status",
    "Совпадение без пробелов ({kind})": "Spaceless match ({kind})",
    "Совпадение названия ({kind})": "Title match ({kind})",
    "Создан конфиг для GameBezel «{name}»": "Created config for GameBezel '{name}'",
    "Создание бэкапа отменено": "Backup creation cancelled",
    "Создание конфига для {rom_stem}...": "Creating config for {rom_stem}...",
    "Создание оверлея и конфига...": "Creating overlay and config...",
    "Создание оверлея из {name}...": "Creating overlay from {name}...",
    "Созданы оверлей ({bezel}) и конфиг ({cfg})": "Created overlay ({bezel}) and config ({cfg})",
    "Создать бэкап": "Create Backup",
    "Создать бэкап RetroArch (.7z)": "Create RetroArch Backup (.7z)",
    "Создать оверлей и конфиг": "Create overlay & config",
    "Сопоставление на сервере:": "Server match:",
    "Сортировать A–Z": "Sort A–Z",
    "Сохранение {label}...": "Saving {label}...",
    "Сохранение конфига...": "Saving config...",
    "Сохранить .lpl": "Save .lpl",
    "Сохранить бэкап как": "Save backup as",
    "Сохранить вкл/выкл": "Save enabled state",
    "Сохранить изменения текущего плейлиста перед переключением?": (
        "Save changes to the current playlist before switching?"
    ),
    "Сохранить отчёт в CSV": "Save report as CSV",
    "Сохранить отчёт в TXT": "Save report as TXT",
    "Список репозитория": "Repository list",
    "Старый префикс:": "Old prefix:",
    "Статистика диска...": "Disk usage...",
    "Статистика места на диске": "Disk Usage Statistics",
    "Статистика оверлеев ещё рассчитывается или плейлисты отсутствуют.": (
        "Overlay statistics are still calculating or no playlists are loaded."
    ),
    "Статус: не загружено": "Status: not loaded",
    "Сходство": "Score",
    "Текущий оверлей:": "Current overlay:",
    "Текущий репозиторий:": "Current repository:",
    "Текущий ручной выбор": "Current manual match",
    "Типы": "Types",
    "Только запомнить выбор": "Save match only",
    "Только с недостающими": "Missing only",
    "Точное ({kind})": "Exact ({kind})",
    "Точное без регистра ({kind})": "Exact case-insensitive ({kind})",
    "Точное совпадение ({kind})": "Exact match ({kind})",
    "У всех игр в выбранном плейлисте уже есть конфиги.": (
        "All games in the selected playlist already have configs."
    ),
    "Удаление дубликатов": "Remove Duplicates",
    "Удалено дублирующихся записей: {count}": "Removed duplicate entries: {count}",
    "Удалить выбранные": "Remove selected",
    "Удалить выбранные навсегда": "Delete selected permanently",
    "Удалить дубликаты": "Deduplicate",
    "Удалить конфиг": "Delete config",
    "Удалить плейлист": "Delete playlist",
    "Удалить файл конфига?\n{path}\n(Сам PNG оверлея в GameBezels затронут не будет.)": (
        "Delete config file?\n{path}\n(The PNG overlay in GameBezels will not be affected.)"
    ),
    "Удалить файл плейлиста «{name}»?" : "Delete playlist file '{name}'?",
    "Укажите API Key SteamGridDB в «Настройки».": "Enter SteamGridDB API Key in Settings.",
    "Укажите имя опции ядра.": "Specify a core option key name.",
    "Укажите папку карантина.": "Specify a quarantine directory.",
    # 601-662
    "Укажите путь для сохранения архива .7z.": "Specify output path for the .7z archive.",
    "Укажите существующую папку RetroArch перед очисткой.": (
        "Specify an existing RetroArch folder before cleaning up."
    ),
    "Укажите существующую папку RetroArch перед созданием бэкапа.": (
        "Specify an existing RetroArch folder before creating a backup."
    ),
    "Универсальный оверлей отключён (игры без совпадения будут пропущены)": (
        "Universal overlay disabled (unmatched games will be skipped)"
    ),
    "Универсальный оверлей системы:": "Universal system overlay:",
    "Универсальный оверлей:": "Universal overlay:",
    "Упаковать сохранения, конфиги и плейлисты в архив .7z": (
        "Pack saves, configs, and playlists into a .7z archive"
    ),
    "Установить единый оверлей на папку ROM или на всё ядро выбранной платформы": (
        "Set a shared overlay for the ROM folder or entire core of the selected platform"
    ),
    "Установлен общий оверлей: {name}": "Shared overlay set: {name}",
    "Файл (относительный путь)": "File (relative path)",
    "Файл / URL / Поиск в интернете": "File / URL / Web Search",
    "Файл PNG/CFG...": "PNG/CFG file...",
    "Файл источника не найден на диске": "Source file not found on disk",
    "Файл не найден на сервере (404)": "File not found on server (404)",
    "Файл не найден на сервере (HTTP 404)": "File not found on server (HTTP 404)",
    "Файл опций": "Options file",
    "Файл отсутствует локально": "File missing locally",
    "Файл по URL не является изображением: {error}": (
        "File from URL is not a valid image: {error}"
    ),
    "Файл универсального оверлея не найден: {path}": (
        "Universal overlay file not found: {path}"
    ),
    "Файлов": "Files",
    "Фильтр по названию игры или пути...": "Filter by game title or path...",
    "Формат: {fmt} | Игр: {total} | Дубликаты: {dups} | Битые ядра: {cores} | Нет ROM: {roms}{dirty}": (
        "Format: {fmt} | Games: {total} | Duplicates: {dups} | Broken cores: {cores} | Missing ROM: {roms}{dirty}"
    ),
    "Частично отсутствует на сервере для '{name}'": "Partially missing on server for '{name}'",
    "Чтение файла...": "Reading file...",
    "Чтение шейдеров и опций ядер...": "Reading shaders and core options...",
    "Шейдер PS1 ({src}) скопирован в {dest} и включён глобально.": (
        "PS1 shader ({src}) copied to {dest} and enabled globally."
    ),
    "Шейдеры и ядра": "Shaders & Cores",
    "Шейдеры по ядрам (config/<Ядро>/)": "Per-core shaders (config/<Core>/)",
    "Экспорт в CSV...": "Export CSV...",
    "Экспорт в TXT...": "Export TXT...",
    "Экспорт завершён": "Export complete",
    "Эскизы (Thumbnails)": "Thumbnails",
    "Ядро": "Core",
    "Ядро (папка config):": "Core (config folder):",
    "Ядро / Папка": "Core / Folder",
    "Ядро по умолчанию": "Default core",
    "Ядро по умолчанию:": "Default core:",
    "Ядро:": "Core:",
    "всего записей: {count}": "total entries: {count}",
    "выбранный файл": "selected file",
    "глобальный": "global",
    "есть несохранённые изменения": "unsaved changes",
    "конфиг": "config",
    "локальный .cfg": "local .cfg",
    "название": "title",
    "например: pcsx_rearmed_dithering": "e.g. pcsx_rearmed_dithering",
    "не задано": "not set",
    "не найден": "not found",
    "откл.": "off",
    "папка": "folder",
    "папка ROM '{name}'": "ROM folder '{name}'",
    "по умолч. (глобальный)": "default (global)",
    "пустой ответ": "empty response",
    "существующий .cfg": "existing .cfg",
    "файл": "file",
    "ядро": "core",
    "ядро '{name}'": "core '{name}'",
    "⚠ Без overlay": "⚠ No overlay",
    "⚠ Нет PNG": "⚠ Missing PNG",
    "✓ Конфиг": "✓ Config",
    "✗ Нет конфига": "✗ No config",
    # Legacy arcade overlay config names
    "Использовать старые имена конфигов": "Use legacy config names",
    (
        "Для старых версий RetroArch (1.8.x и ниже, PS Classic / Retroboot): имена .cfg "
        "для аркадных игр (FBNeo, MAME, Naomi и др.) берутся из названия в плейлисте с заменой "
        "спецсимволов на '_', а не из имени ROM/zip-файла.\n"
        "Для современных версий RetroArch 1.9+ (ПК, Switch, PS Vita, Wii U, PS3, PS2, PSP, 3DS) "
        "оставьте выключенным."
    ): (
        "For legacy RetroArch builds (1.8.x and earlier, PS Classic / Retroboot): arcade overlay .cfg "
        "filenames (FBNeo, MAME, Naomi, etc.) use the sanitized playlist title ('_' for special "
        "characters) instead of the ROM/zip filename.\n"
        "Leave unchecked for modern RetroArch 1.9+ (PC, Switch, PS Vita, Wii U, PS3, PS2, PSP, 3DS)."
    ),
    "Убирать префикс km_ у имён ядер (для всех платформ, кроме PS Classic)": (
        "Strip km_ prefix from core names (for all platforms except PS Classic)"
    ),
    "Для старых версий RetroArch (PS Classic / Retroboot): имена .cfg для аркадных игр (FBNeo, MAME, Naomi и др.) берутся из названия в плейлисте с заменой спецсимволов на '_', а не из имени zip-файла": (
        "For legacy RetroArch builds (PS Classic / Retroboot): arcade overlay .cfg filenames "
        "(FBNeo, MAME, Naomi, etc.) use the sanitized playlist title ('_' for special characters) "
        "instead of the zip filename"
    ),
    # Unified installed core selector in Playlist Manager
    "не установлено": "not installed",
    "Ядро для выбранных:": "Core for selected:",
    "Назначить играм": "Assign to games",
    # Destructive action confirmations
    "Отменить все несохранённые изменения в плейлисте «{name}»?": (
        "Discard all unsaved changes in playlist '{name}'?"
    ),
    "Удалить дублирующиеся записи ({count}) из плейлиста?": (
        "Remove {count} duplicate entries from the playlist?"
    ),
    "Удалить выбранные игры": "Remove selected games",
    "Удалить выбранные записи ({count}) из плейлиста?": (
        "Remove {count} selected entries from the playlist?"
    ),
    "Сбросить настройку шейдеров": "Reset shader setting",
    "Удалить переопределение шейдеров из конфига ядра «{core}»?": (
        "Remove shader override from core config '{core}'?"
    ),
    "Удалить пресет ядра": "Delete core preset",
    "Удалить файл пресета шейдеров для ядра «{core}»?": (
        "Delete shader preset file for core '{core}'?"
    ),
    "Удалить соответствие": "Remove mapping",
    "Удалить правило соответствия для «{name}»?": (
        "Remove mapping rule for '{name}'?"
    ),
    "Очистить кэш": "Clear cache",
    "Удалить все локально закэшированные списки файлов GitHub?": (
        "Delete all locally cached GitHub file lists?"
    ),
    "Сбросить ручной выбор": "Reset manual match",
    "Сбросить ручной выбор миниатюр для «{game}»?": (
        "Reset manual thumbnail match for '{game}'?"
    ),
    # Vertical fallback & screenshot-in-overlay preview
    "Показывать скриншот в оверлее": "Show screenshot in overlay",
    "Если для игры уже скачан скриншот (Named_Snaps / Named_Titles), подставлять его внутрь прозрачного окна оверлея на предпросмотре": (
        "When a screenshot (Named_Snaps / Named_Titles) is already downloaded for the game, "
        "composite it inside the transparent bezel cutout in the preview"
    ),
    "Для вертикальных игр (по скриншотам) использовать вертикальный оверлей:": (
        "For vertical games (detected from screenshots), use vertical overlay:"
    ),
    "Определяет вертикальные игры по размерам скачанных скриншотов (высота > ширины) и назначает им выбранный вертикальный оверлей": (
        "Detects vertical games from downloaded screenshot dimensions (height > width) "
        "and assigns the selected vertical overlay to them"
    ),
    # BIOS checker
    "Проверка BIOS...": "Check BIOS...",
    "Проверить наличие, регистр имён и MD5-хеши BIOS-файлов в папке system/": (
        "Verify presence, filename casing, and MD5 hashes of BIOS files in system/"
    ),
    "Укажите существующую папку RetroArch перед проверкой BIOS.": (
        "Specify an existing RetroArch directory before checking BIOS."
    ),
    "Проверка BIOS (папка system/)": "BIOS Check (system/ folder)",
    "Папка system/:": "system/ folder:",
    "Открыть папку system": "Open system folder",
    "Область:": "Scope:",
    "Ядра из плейлистов": "Cores from playlists",
    "Все установленные ядра": "All installed cores",
    "Все .info файлы": "All .info files",
    "Статус:": "Status:",
    "Все": "All",
    "Только проблемы": "Problems only",
    "Нет обязательных": "Missing required",
    "Неверный регистр": "Wrong case",
    "Несовпадение MD5": "MD5 mismatch",
    "Найденные (OK)": "Found (OK)",
    "Скрыть необязательные": "Hide optional",
    "Поиск ядра или файла BIOS...": "Search core or BIOS filename...",
    "Сканирование BIOS...": "Scanning BIOS...",
    "Файл (в system/)": "File (in system/)",
    "Тип": "Type",
    "Статус": "Status",
    "Описание": "Description",
    "Исправить регистр": "Fix case",
    "Исправить регистр (все)": "Fix case (all)",
    "Указать файл BIOS...": "Select BIOS file...",
    "Импорт из папки...": "Import from folder...",
    "Экспорт отчёта...": "Export report...",
    "Ошибка сканирования BIOS: {error}": "BIOS scan error: {error}",
    "✓ Найден": "✓ Found",
    "⚠ Регистр": "⚠ Wrong case",
    "✗ Битый MD5": "✗ Bad MD5",
    "— Нет (опц.)": "— Missing (opt.)",
    "✗ Нет (обязат.)": "✗ Missing (req.)",
    "Всего проверок: {total} | Найдено: {ok} | Нет обязательных: {miss} | Неверный регистр: {case} | Битый MD5: {bad} | Показано: {shown}": (
        "Total checks: {total} | Found: {ok} | Missing required: {miss} | "
        "Wrong case: {case} | Bad MD5: {bad} | Shown: {shown}"
    ),
    "Опц.": "Opt.",
    "Обязат.": "Req.",
    "Ожидаемый путь:": "Expected path:",
    "Фактически на диске:": "Actual on disk:",
    "Фактический MD5:": "Actual MD5:",
    "Эталонный MD5:": "Expected MD5:",
    "Плейлисты:": "Playlists:",
    "Исправлено имён файлов: {count}.": "Fixed filenames: {count}.",
    "Исправление регистра": "Fix case",
    "Перезаписать BIOS": "Overwrite BIOS",
    "Файл BIOS уже существует:\n{path}\nЗаменить его новым файлом?": (
        "BIOS file already exists:\n{path}\nReplace it with the selected file?"
    ),
    "Выбрать файл BIOS ({name})": "Select BIOS file ({name})",
    "MD5 выбранного файла ({actual}) не совпадает с эталонным ({expected}).\nВсё равно скопировать как «{target}»?": (
        "Selected file MD5 ({actual}) does not match expected ({expected}).\n"
        "Copy as '{target}' anyway?"
    ),
    "Выберите папку с файлами BIOS": "Select folder with BIOS files",
    "Импорт BIOS": "BIOS Import",
    "Подходящих недостающих файлов BIOS в выбранной папке не найдено.": (
        "No matching missing BIOS files were found in the selected folder."
    ),
    "Импортировано файлов BIOS: {count}\n\n{files}": (
        "Imported BIOS files: {count}\n\n{files}"
    ),
    "Сохранить отчёт BIOS": "Save BIOS report",
    "Отчёт сохранён": "Report saved",
    "Все файлы (*)": "All files (*)",
    "Файл сохранён:\n{path}": "File saved:\n{path}",
    # Profiles, Saves Sync, Optimizer, Remaps, Orientation Audit, Cheats
    "(Вручную)": "(Manual)",
    "chdman не найден": "chdman not found",
    "Активный профиль: {name}\nПапка: {path}": "Active profile: {name}\nFolder: {path}",
    "Вкл": "On",
    "Включить все": "Enable all",
    "Всего файлов: {total} | Отличий: {diffs}": "Total files: {total} | Differences: {diffs}",
    "Второй": "Second",
    "Второй RetroArch:": "Second RetroArch:",
    "Выберите .cht файл слева.": "Select a .cht file on the left.",
    "Выберите .rmp файл слева или создайте новый.": "Select a .rmp file on the left or create a new one.",
    "Выберите вторую папку RetroArch": "Select second RetroArch folder",
    "Выберите вторую папку RetroArch и нажмите «Сравнить».": "Select second RetroArch folder and click Compare.",
    "Выберите исходный плейлист.": "Select source playlist.",
    "Выберите папку для сохранения .lpl": "Select destination folder for .lpl",
    "Добавить параметр": "Add parameter",
    "Добавить параметр ремапа": "Add remap parameter",
    "Добавить чит": "Add cheat",
    "Загружено систем: {count}": "Loaded systems: {count}",
    "Загрузить список систем (GitHub)": "Load systems list (GitHub)",
    "Загрузка списка систем...": "Loading systems list...",
    "Загрузка списка читов для {sys}...": "Loading cheat list for {sys}...",
    "Изменён": "Modified",
    "Имя .rmp (без расширения):": ".rmp name (without extension):",
    "Инструменты ▾": "Tools ▾",
    "Исправить верт. оверлеи": "Fix vertical overlays",
    "Исходный плейлист:": "Source playlist:",
    "Кнопка": "Button",
    "Код": "Code",
    "Код RetroPad": "RetroPad code",
    "Код:": "Code:",
    "Конвертация CHD": "CHD Conversion",
    "Конвертер BIN/CUE → CHD": "BIN/CUE → CHD Converter",
    "Конвертировано игр в CHD: {count}\nЭкономия: {size}": "Converted games to CHD: {count}\nSpace saved: {size}",
    "Конвертировать выбранные в CHD": "Convert selected to CHD",
    "Конвертирует выбранный .lpl плейлист под другое устройство (заменяет префикс путей к ROM и пути/расширения ядер).": (
        "Converts selected .lpl playlist for another device "
        "(rewrites ROM path prefix and core paths/extensions)."
    ),
    "Копировать": "Copy",
    "Копировать на игры...": "Copy to games...",
    "Копировать ремап на игры": "Copy remap to games",
    "Куда сохранить .lpl:": "Save .lpl to:",
    "Локальные сохранения": "Local saves",
    "Локальные читы": "Local cheats",
    "Макс. размер (px):": "Max dimension (px):",
    "Менеджер и синхронизация сохранений (saves / states)": "Saves & States Manager / Sync",
    "Менеджер читов (cheats/)": "Cheat Manager (cheats/)",
    "Менеджер читов (cheats/)...": "Cheat Manager (cheats/)...",
    "Мин. вес (КБ):": "Min size (KB):",
    "Нажмите «Найти тяжёлые PNG», чтобы найти крупные эскизы для сжатия.": (
        "Click 'Find heavy PNGs' to locate oversized thumbnails for compression."
    ),
    "Название профиля:": "Profile name:",
    "Назначить вертикальный оверлей ({name}) для {count} вертикальных игр?": (
        "Assign vertical overlay ({name}) to {count} vertical game(s)?"
    ),
    "Найдено эскизов: {count} (общий размер: {size})": "Found thumbnails: {count} (total size: {size})",
    "Найти тяжёлые PNG": "Find heavy PNGs",
    "Не найден вертикальный системный оверлей (например MAME-Vertical) для {subdir}.": (
        "Vertical system overlay (e.g. MAME-Vertical) not found for {subdir}."
    ),
    "Несоответствие ориентации (↕/↔)": "Orientation mismatch (↕/↔)",
    "Новая папка ядер:": "Target cores folder:",
    "Новее здесь": "Newer here",
    "Новее там": "Newer there",
    "Новый": "New",
    "Новый префикс ROM:": "Target ROM prefix:",
    "Новый ремап": "New remap",
    "Новый ремап...": "New remap...",
    "Новый чит": "New cheat",
    "Обработано PNG: {count}\nОсвобождено места: {size}": "Processed PNGs: {count}\nSpace freed: {size}",
    "Одинаковы": "Identical",
    "Описание чита:": "Cheat description:",
    "Оптимизация завершена": "Optimization complete",
    "Оптимизация места (PNG / CHD)...": "Storage Optimizer (PNG / CHD)...",
    "Оптимизация места на флешке / SD-карте": "USB / SD Storage Optimizer",
    "Оптимизация миниатюр": "Optimize thumbnails",
    "Оптимизировать выбранные": "Optimize selected",
    "Отключить все": "Disable all",
    "Открыть saves/": "Open saves/",
    "Открыть states/": "Open states/",
    "Папка RetroArch": "RetroArch folder",
    "Папка cheats": "cheats folder",
    "Папка remaps": "remaps folder",
    "Папка ядер (.lpl):": "Cores path (.lpl):",
    "Папка ядра:": "Core folder:",
    "Параметр": "Parameter",
    "Параметр:": "Parameter:",
    "Перевести вертикальные игры (по скриншотам) с горизонтального на вертикальный оверлей": (
        "Switch vertical games (detected from screenshots) from horizontal to vertical overlay"
    ),
    "Перезаписать и сжать выбранные PNG-файлы ({count})?": (
        "Overwrite and compress selected PNG files ({count})?"
    ),
    "Перезаписать плейлист": "Overwrite playlist",
    "Переключиться": "Switch",
    "Перенос плейлиста": "Playlist Migration",
    "Плейлист перенесён": "Playlist migrated",
    "Поиск игры или файла...": "Search game or file...",
    "После конвертации в CHD исходные файлы BIN/CUE ({count} игр) будут удалены и плейлисты обновлены. Продолжить?": (
        "After CHD conversion, original BIN/CUE files ({count} game(s)) will be deleted "
        "and playlists updated. Continue?"
    ),
    "Префикс путей ROM:": "ROM path prefix:",
    "Профили устройств": "Device Profiles",
    "Профили устройств...": "Device Profiles...",
    "Профили устройств и перенос плейлистов": "Device Profiles & Playlist Migration",
    "Профили устройств и перенос...": "Device Profiles & Migration...",
    "Профиль": "Profile",
    "Профиль активирован": "Profile activated",
    "Профиль:": "Profile:",
    "Путь к chdman.exe...": "Path to chdman.exe...",
    "Размер набора": "Set size",
    "Разрешение": "Resolution",
    "Расширение ядер:": "Core extension:",
    "Редактор ремапов (config/remaps/)...": "Control Remap Editor (config/remaps/)...",
    "Редактор ремапов управления (config/remaps/)": "Control Remap Editor (config/remaps/)",
    "Ремап сохранён:\n{path}": "Remap saved:\n{path}",
    "Сейвстейты (states)": "Savestates (states)",
    "Сжатие миниатюр (PNG)": "Thumbnail Compression (PNG)",
    "Синхронизация": "Synchronization",
    "Синхронизация сохранений": "Saves Sync",
    "Синхронизировать новейшие (с бэкапом)": "Sync newest (with backup)",
    "Синхронизировать файлов: {count} (с резервным копированием перезаписываемых файлов)?": (
        "Sync {count} file(s) (with automatic backup of overwritten files)?"
    ),
    "Система:": "System:",
    "Сканировать BIN/CUE": "Scan BIN/CUE",
    "Скачать выбранный .cht": "Download selected .cht",
    "Скачать из libretro-database": "Download from libretro-database",
    "Скопировано файлов ремапа: {count}.": "Copied remap files: {count}.",
    "Скопировано файлов: {count}.": "Copied files: {count}.",
    "Скопировать туда →": "Copy there →",
    "Сохранения (saves)": "Saves (saves)",
    "Сохранения и синхронизация...": "Saves & Sync...",
    "Сохранено": "Saved",
    "Сохранено в:\n{path}\nПреобразовано записей: {count}": (
        "Saved to:\n{path}\nConverted entries: {count}"
    ),
    "Сохранить .cht": "Save .cht",
    "Сохранить .rmp": "Save .rmp",
    "Сохранить профиль": "Save profile",
    "Сравнение saves/ и states/ между текущим RetroArch и вторым устройством/профилем. Перед перезаписью существующих файлов автоматически создаётся бэкап.": (
        "Compare saves/ and states/ between the current RetroArch and another device/profile. "
        "A backup is automatically created before overwriting existing files."
    ),
    "Сравнение...": "Comparing...",
    "Сравнить": "Compare",
    "Суффикс/расширение ядра:": "Core suffix/extension:",
    "Текущий": "Current",
    "Текущий префикс ROM:": "Current ROM prefix:",
    "Тип:": "Type:",
    "Только здесь": "Only here",
    "Только там": "Only there",
    "Убирать префикс km_ у имён ядер (для ПК / Switch / Vita)": (
        "Strip km_ prefix from core names (for PC / Switch / Vita)"
    ),
    "Удалить": "Delete",
    "Удалить .cht": "Delete .cht",
    "Удалить выбранное": "Delete selected",
    "Удалить выбранные файлы сохранений ({count})?": "Delete {count} selected save file(s)?",
    "Удалить исходные BIN/CUE после успешной конвертации в CHD": (
        "Delete original BIN/CUE files after successful CHD conversion"
    ),
    "Удалить параметр «{name}» из ремапа?": "Remove parameter '{name}' from remap?",
    "Удалить профиль": "Delete profile",
    "Удалить профиль устройства «{name}»?": "Delete device profile '{name}'?",
    "Удалить ремап": "Delete remap",
    "Удалить сохранения": "Delete saves",
    "Удалить строку": "Delete row",
    "Удалить файл ремапа?\n{path}": "Delete remap file?\n{path}",
    "Удалить файл читов": "Delete cheat file",
    "Удалить файл читов?\n{path}": "Delete cheat file?\n{path}",
    "Удалить чит": "Delete cheat",
    "Удалить чит «{name}» из файла?": "Delete cheat '{name}' from file?",
    "Укажите название профиля.": "Specify profile name.",
    "Укажите папку для сохранения .lpl.": "Specify destination folder for .lpl.",
    "Укажите существующий исполняемый файл chdman.": "Specify an existing chdman executable.",
    "Указать chdman": "Select chdman",
    "Файл": "File",
    "Файл .cue": ".cue file",
    "Файл уже существует:\n{path}\nПерезаписать?": "File already exists:\n{path}\nOverwrite?",
    "Файл эскиза": "Thumbnail file",
    "Файлов: {total} (saves: {saves}, states: {states}) | Размер: {size} | Показано: {shown}": (
        "Files: {total} (saves: {saves}, states: {states}) | Size: {size} | Shown: {shown}"
    ),
    "Фильтр по названию игры...": "Filter by game title...",
    "Целевой профиль:": "Target profile:",
    "Экспортировать .lpl для профиля": "Export .lpl for profile",
    "← Скопировать сюда": "← Copy here",
    "⚠ Ориентация": "⚠ Orientation",
    # Unit 0: Default horizontal arcade overlays
    "Аркады: Horizontal по умолч.": "Arcade: Default Horizontal",
    "Назначить горизонтальный оверлей по умолчанию (MAME-Horizontal) для всех аркадных эмуляторов/папок и исправить горизонтальные игры, у которых стоит вертикальный оверлей": (
        "Set the default horizontal overlay (MAME-Horizontal) for all arcade "
        "emulators/folders and fix horizontal games that currently use a vertical overlay"
    ),
    "MAME-Horizontal (будет скачан из bezelproject-MAME)": (
        "MAME-Horizontal (will be downloaded from bezelproject-MAME)"
    ),
    "Горизонтальный оверлей для аркад": "Default Horizontal Overlay for Arcade",
    "Назначить горизонтальный оверлей по умолчанию ({overlay}) для всех аркадных эмуляторов и плейлистов?\n\nАркадные ядра: {cores}\nТакже будут обновлены папки аркадных плейлистов (например Naomi), вертикальный глобальный конфиг (если задан) и горизонтальные игры с вертикальным оверлеем.": (
        "Set the default horizontal overlay ({overlay}) for all arcade emulators and playlists?\n\n"
        "Arcade cores: {cores}\n"
        "Arcade playlist content folders (e.g. Naomi), a vertical global retroarch.cfg "
        "overlay (if set), and horizontal games currently using a vertical overlay will also be updated."
    ),
    "Назначение горизонтального оверлея для аркад...": (
        "Setting default horizontal overlay for arcade..."
    ),
    "Назначен Horizontal по умолчанию: ядер — {cores}, папок — {dirs}, игр — {games}, retroarch.cfg — {ra}.": (
        "Default Horizontal set: cores — {cores}, folders — {dirs}, games — {games}, retroarch.cfg — {ra}."
    ),
    "Не найден горизонтальный системный оверлей MAME-Horizontal.": (
        "Horizontal system overlay MAME-Horizontal not found."
    ),
    "В bezelproject-MAME не найден горизонтальный системный оверлей.": (
        "No horizontal system overlay found in bezelproject-MAME."
    ),
    # Units 2-3: confirmations, async USB workers & i18n
    "{subdir}-Vertical (будет скачан из {repo})": "{subdir}-Vertical (will download from {repo})",
    "Назначение вертикального оверлея...": "Assigning vertical overlay...",
    "Переименовать файлы BIOS ({count}) в точный регистр, требуемый RetroArch?": (
        "Rename {count} BIOS file(s) to the exact case required by RetroArch?"
    ),
    "Импорт BIOS из папки...": "Importing BIOS from folder...",
    "В ремапе «{name}» есть несохранённые изменения. Отменить их?": (
        "Remap '{name}' has unsaved changes. Discard them?"
    ),
    "Недопустимое имя папки ядра: {name}": "Invalid core folder name: {name}",
    "Недопустимое имя файла: {name}": "Invalid filename: {name}",
    "Перезаписать файл": "Overwrite file",
    "Перезаписать файлы ремапов": "Overwrite remap files",
    "Найдено существующих ремапов: {count}. Перезаписать их?": (
        "Found {count} existing remap file(s). Overwrite them?"
    ),
    "В файле читов «{name}» есть несохранённые изменения. Отменить их?": (
        "Cheat file '{name}' has unsaved changes. Discard them?"
    ),
    "Поиск тяжёлых PNG...": "Scanning heavy PNGs...",
    "Поиск BIN/CUE в плейлистах...": "Scanning BIN/CUE files in playlists...",
    "Сохранение": "Save",
    "Состояние": "State",
    "Синхронизация сохранений...": "Syncing saves...",
    "Настроить / добавить профиль...": "Manage / add profile...",
    "Управление профилями устройств (добавить / изменить / переключить)": (
        "Manage device profiles (add / edit / switch)"
    ),
    "Например: Основная флешка (E:) или Резервная (F:)": (
        "e.g., Main USB (E:) or Backup USB (F:)"
    ),
    "Выделить всё / снять выделение": "Select all / Deselect all",
    "Подсчёт файлов PNG: {count}...": "Counting PNG files: {count}...",
    "Проверено PNG: {cur} / {total} (найдено: {found})": (
        "Checked PNGs: {cur} / {total} (found: {found})"
    ),
    "Сканирование плейлистов: {cur} / {total} ({name})": (
        "Scanning playlists: {cur} / {total} ({name})"
    ),
    "Сканирование отменено": "Scan cancelled",
    "Фильтр списка...": "Filter list...",
    "Лог chdman:": "chdman log:",
    "Очистить": "Clear",
    "Вывод chdman будет отображаться здесь во время конвертации...": (
        "chdman output will appear here during conversion..."
    ),
    "Подробности см. в логе chdman ниже.": "See the chdman log below for full details.",
    "... и ещё {n} ошибок.": "... and {n} more error(s).",
    "Только по размеру (быстро)": "Size only (fast)",
    "Искать только PNG тяжелее указанного веса, не открывая остальные файлы для чтения разрешения (намного быстрее на USB/SD)": (
        "Only match PNGs above the min size without opening every other file to read resolution (much faster on USB/SD)"
    ),
    "Серийный номер": "Serial",
    "Имя файла ROM": "ROM filename",
    "Выбор названия из базы RDB": "Select Title from RDB Database",
    "Игра в плейлисте: {label}": "Playlist game: {label}",
    "Выбрать": "Select",
    "Сопоставление плейлиста с базой (RDB)": "Match Playlist Against RDB Database",
    "База RDB:": "RDB database:",
    "Обзор .rdb...": "Browse .rdb...",
    "Только найденные совпадения": "Only matched entries",
    "Текущее название (label)": "Current label",
    "Название в базе (RDB)": "RDB database title",
    "Совпадение": "Match",
    "Обновить db_name по выбранной базе RDB": "Update db_name to selected RDB database",
    "Выбрать вручную...": "Select manually...",
    "Применить переименование": "Apply rename",
    "Файлы .rdb не найдены (выберите вручную)": "No .rdb files found (browse manually)",
    "Выберите файл базы RetroArch (.rdb)": "Select RetroArch database file (.rdb)",
    "Ошибка чтения RDB": "Failed to read RDB",
    "Не удалось прочитать файл базы «{name}»:\n{error}": (
        "Failed to read database file '{name}':\n{error}"
    ),
    "База RDB не выбрана": "No RDB database selected",
    "В базе: {in_db}/{total} | Отсутствуют: {missing} | Найдены совпадения: {matched}": (
        "In RDB: {in_db}/{total} | Missing: {missing} | Matched: {matched}"
    ),
    "Выбор вручную": "Manual selection",
    "Сопоставить с базой...": "Match with RDB...",
    "Нет в базе (RDB)": "Not in RDB",
    "RDB ({name}): нет в базе {missing}": "RDB ({name}): {missing} missing",
    "RDB: не найдена": "RDB: not found",
    "Нет в базе": "Not in RDB",
    "Сопоставление с базой (RDB)": "RDB Database Match",
    "Переименовано записей по базе RDB: {count}": "Updated playlist entries from RDB: {count}",
    "Параметры сканирования папки ROM": "ROM Folder Scan Options",
    "Папка:": "Folder:",
    "Префикс пути (необязательно):": "Path prefix (optional):",
    "Смотреть внутри архивов (.zip / .7z)": "Scan inside archives (.zip / .7z)",
    "Прописывать путь вида archive.zip#game.sfc и считывать CRC32 для ROM внутри архивов (для SNES, NES, GBA, MD и др.)": (
        "Record paths as archive.zip#game.sfc and read CRC32 for ROMs inside archives (SNES, NES, GBA, MD, etc.)"
    ),
    "Обновить уже существующие записи": "Update existing entries",
    "Обновлять пути, внутренние файлы архивов (#) и CRC32 у уже добавленных игр, а также убирать дубликаты без #": (
        "Update paths, inner archive members (#), and CRC32 for existing entries, and remove redundant bare-archive duplicates"
    ),
    "Удалить из плейлиста отсутствующие записи": "Remove missing entries from playlist",
    "Удалить из плейлиста записи, чьи ROM-файлы (или файлы внутри архивов) больше не найдены на диске": (
        "Remove playlist entries whose ROM files (or inner archive members) are no longer found on disk"
    ),
    "Сканировать": "Scan",
    "Найдено ROM: {found} | Добавлено: {added} | Обновлено: {updated} | Удалено: {removed}": (
        "Found ROMs: {found} | Added: {added} | Updated: {updated} | Removed: {removed}"
    ),
    "Использовать Arcade DAT-файл": "Use Arcade DAT file",
    "Подставлять полные названия игр из DAT-файла MAME/FBNeo по имени архива (например, 3wonders.zip → Three Wonders)": (
        "Resolve full game titles from a MAME/FBNeo DAT file using archive names (e.g. 3wonders.zip -> Three Wonders)"
    ),
    "Путь к MAME / FBNeo .dat (.xml)...": "Path to MAME / FBNeo .dat (.xml)...",
    "Выберите Arcade DAT-файл (MAME / FBNeo)": "Select Arcade DAT file (MAME / FBNeo)",
    "DAT-файл не найден": "DAT file not found",
    "Укажите существующий Arcade DAT-файл или снимите галочку.": (
        "Specify an existing Arcade DAT file or uncheck the option."
    ),
    "Ошибка чтения DAT": "Failed to read DAT",
    "Не удалось прочитать Arcade DAT-файл «{name}»:\n{error}": (
        "Failed to read Arcade DAT file '{name}':\n{error}"
    ),
    "Шейдеры": "Shaders",
    "Ядра": "Cores",
    "Чтение шейдеров...": "Reading shaders...",
    "Чтение опций ядер...": "Reading core options...",
    "Загружено ядер: {cores}, пресетов: {presets}": "Loaded cores: {cores}, presets: {presets}",
    "Ядро: {core} | Файлов .opt в аудите: {opts}": "Core: {core} | Audited .opt files: {opts}",
    "Типы файлов (расширения):": "File types (extensions):",
    "Только ROM": "ROMs only",
    "Ничего": "None",
    "Доп. расширения (напр.: .zip, .chd, .sfc)": "Extra extensions (e.g. .zip, .chd, .sfc)",
    "Типы файлов не выбраны": "No file types selected",
    "Выберите хотя бы одно расширение файла для сканирования.": (
        "Select at least one file extension to scan."
    ),
    "Пропускать скрытые файлы плейлиста ({count})": "Skip excluded playlist files ({count})",
    "Скрытые...": "Excluded...",
    "Скрытые ({count})...": "Excluded ({count})...",
    "Скрытые файлы — {name}": "Excluded files — {name}",
    "Файлы из этого списка скрываются и пропускаются при сканировании папки ROM для текущего плейлиста.": (
        "Files in this list are hidden and skipped when scanning a ROM folder for the current playlist."
    ),
    "Имя файла (например: neogeo.zip)": "Filename (e.g. neogeo.zip)",
    "Добавить": "Add",
    "Очистить всё": "Clear all",
    "Исключить из плейлиста": "Exclude from playlist",
    "Исключить из плейлиста ({count})": "Exclude from playlist ({count})",
    "Управление списком файлов, скрытых при сканировании этого плейлиста": (
        "Manage files excluded when scanning this playlist"
    ),
    "Назначить ядро...": "Set core...",
    "Назначить ядро ({count})...": "Set core ({count})...",
    "Назначить ядро выбранным играм": "Set core for selected games",
    "Выбрано игр: {count}": "Selected games: {count}",
    "Отмена сканирования...": "Cancelling scan...",
    "Сканирование эскизов: {name}": "Scanning thumbnails: {name}",
    "Сканирование конфигов оверлеев: {name}": "Scanning overlay configs: {name}",
    "Анализ ссылок GameBezels: {name}": "Analyzing GameBezels references: {name}",
    "Проверка GameBezels: {name}": "Checking GameBezels: {name}",
    "Проверка ядер плейлистов: {name}": "Checking playlist cores: {name}",
    "Синхр. между ядрами": "Sync across cores",
    "Скопировать игровые оверлеи (.cfg) текущего плейлиста во все его папки ядер, чтобы оверлеи сохранялись при смене ядра в RetroArch": (
        "Copy per-game overlay (.cfg) files of the current playlist into all its core folders "
        "so overlays keep working when switching cores in RetroArch"
    ),
    "Синхронизация оверлеев между ядрами": "Sync overlays across cores",
    "Синхронизация оверлеев между ядрами...": "Syncing overlays across cores...",
    "Скопировать игровые оверлеи (.cfg) плейлиста «{playlist}» во все целевые папки ядер ({cores})?\n\nПапки:\n{dirs}": (
        "Copy per-game overlay (.cfg) files of playlist '{playlist}' into all target core folders ({cores})?\n\n"
        "Folders:\n{dirs}"
    ),
    "Синхронизировано конфигов оверлеев: {copied} (игр: {games}, папок ядер: {cores}).": (
        "Synced overlay configs: {copied} (games: {games}, core folders: {cores})."
    ),
    "У выбранного плейлиста найдена только одна папка ядра — синхронизация не требуется.": (
        "Selected playlist has only one core folder — no sync needed."
    ),
    "Выберите конкретный плейлист для синхронизации оверлеев между ядрами.": (
        "Select a specific playlist to sync overlays across cores."
    ),
    "Перезаписать архив": "Overwrite archive",
    "Файл уже существует:\n{path}\nПерезаписать его?": "File already exists:\n{path}\nOverwrite it?",
    "Небезопасное имя пути для 7-Zip: {path}": "Unsafe path name for 7-Zip: {path}",
    "Недопустимый URL изображения": "Invalid image URL",
    "Файл изображения превышает допустимый размер": "Image file exceeds maximum allowed size",
    "Оверлеи": "Overlays",
    "Есть несохранённые изменения в плейлисте. Закрыть окно без сохранения?": (
        "There are unsaved playlist changes. Close without saving?"
    ),
    "Есть несохранённые изменения в плейлисте. Создать новый плейлист без сохранения?": (
        "There are unsaved playlist changes. Create a new playlist without saving?"
    ),
    "Выполнение очистки...": "Running cleanup...",
    "Исправление ядра плейлиста": "Repair playlist core",
    "Версия: определение...": "Version: detecting...",
    "Редактирование конфигурации RetroArch": "Edit RetroArch configuration",
    "Прервать создание бэкапа": "Abort backup creation",
    "Создание архива ещё выполняется. Прервать его и закрыть окно?": (
        "Archive creation is still in progress. Abort it and close the window?"
    ),
    # Arcade DAT filters, label_display_mode, Arcade Multifilter, Offline Thumbnail Importer
    "Исключить BIOS и системные устройства (isbios / isdevice)": (
        "Exclude BIOS and system devices (isbios / isdevice)"
    ),
    "Исключить клоны (оставить только parent-игры)": (
        "Exclude clones (keep parent games only)"
    ),
    "Исключить нерабочие игры (driver status = preliminary)": (
        "Exclude non-working games (driver status = preliminary)"
    ),
    "Отображение имён:": "Label display:",
    "Режим отображения названий в меню RetroArch (label_display_mode). Скрывает теги региона/версии без переименования файлов и без поломки эскизов.": (
        "RetroArch playlist label display mode (label_display_mode). Hides region/version tags without renaming files or breaking thumbnails."
    ),
    "Показывать полностью": "Show full label",
    "Скрыть ()": "Remove ()",
    "Скрыть []": "Remove []",
    "Скрыть () и []": "Remove () and []",
    "Оставить только регион": "Keep region only",
    "Оставить только диск": "Keep disc only",
    "Оставить регион и диск": "Keep region & disc",
    "Аркадный фильтр...": "Arcade Filter...",
    "Фильтрация MAME/FBNeo по DAT, catver.ini и nplayers.ini, разбивка по жанрам и экспорт ROM": (
        "Filter MAME/FBNeo sets by DAT, catver.ini, and nplayers.ini, split by genre, and export ROMs"
    ),
    "Аркадный мультифильтр (MAME / FBNeo)": "Arcade Multifilter (MAME / FBNeo)",
    "Аркадный мультифильтр": "Arcade Multifilter",
    "Источники (папка ROM, DAT, catver.ini, nplayers.ini)": (
        "Sources (ROM folder, DAT, catver.ini, nplayers.ini)"
    ),
    "Папка с аркадными ROM (.zip / .7z)...": "Folder with arcade ROMs (.zip / .7z)...",
    "Папка ROM:": "ROM folder:",
    "Необязательно: MAME / FBNeo .dat (.xml)...": "Optional: MAME / FBNeo .dat (.xml)...",
    "Arcade DAT:": "Arcade DAT:",
    "Необязательно: catver.ini (жанры и Mature)...": "Optional: catver.ini (genres & Mature)...",
    "Необязательно: nplayers.ini (число игроков)...": "Optional: nplayers.ini (player counts)...",
    "Исключить BIOS и системные устройства": "Exclude BIOS and system devices",
    "Исключить клоны (только parent-игры)": "Exclude clones (parent games only)",
    "Исключить нерабочие (preliminary)": "Exclude non-working (preliminary)",
    "Исключить Mature / Adult (из catver.ini)": "Exclude Mature / Adult (from catver.ini)",
    "Жанры (catver.ini):": "Genres (catver.ini):",
    "Включить (через |):": "Include (pipe-separated):",
    "Исключить (через |):": "Exclude (pipe-separated):",
    "Просканировать и показать результат": "Scan and preview results",
    "Выберите папку ROM и нажмите «Просканировать».": "Select a ROM folder and click Scan.",
    "ROM": "ROM",
    "Жанр": "Genre",
    "Игроки": "Players",
    "Экспорт плейлистов и ROM-файлов": "Export playlists and ROM files",
    "Создать плейлист(ы) .lpl в RetroArch": "Create .lpl playlist(s) in RetroArch",
    "Разбить по жанрам (отдельный .lpl на жанр)": "Split by genre (separate .lpl per genre)",
    "Префикс пути ROM:": "ROM path prefix:",
    "Базовое имя плейлиста:": "Base playlist name:",
    "Копировать отфильтрованные ROM + BIOS/parent + CHD в папку:": (
        "Copy filtered ROMs + BIOS/parent + CHD to folder:"
    ),
    "Целевая папка для экспорта ROM...": "Destination folder for ROM export...",
    "Папка экспорта:": "Export folder:",
    "Подтянуть BIOS / parent-зависимости из DAT": "Include BIOS / parent dependencies from DAT",
    "Копировать папки/файлы CHD": "Copy CHD folders/files",
    "Выполнить экспорт": "Run export",
    "Отменить операцию": "Cancel operation",
    "Выберите папку с аркадными ROM": "Select arcade ROM folder",
    "Выберите catver.ini": "Select catver.ini",
    "Выберите nplayers.ini": "Select nplayers.ini",
    "Выберите целевую папку для экспорта ROM": "Select destination folder for ROM export",
    "Ошибка чтения catver.ini": "Failed to read catver.ini",
    "Ошибка чтения nplayers.ini": "Failed to read nplayers.ini",
    "Папка ROM не выбрана": "ROM folder not selected",
    "Укажите существующую папку с аркадными ROM-файлами.": (
        "Specify an existing folder containing arcade ROM files."
    ),
    "Всего ROM: {total} | Отобрано: {matched} | Зависимости BIOS/parent: {deps} | CHD: {chds} | Пропущено (BIOS: {sb}, клоны: {sc}, нерабочие: {sp}, Mature: {sm}, жанр: {sg})": (
        "Total ROMs: {total} | Matched: {matched} | BIOS/parent deps: {deps} | CHDs: {chds} | Skipped (BIOS: {sb}, clones: {sc}, preliminary: {sp}, Mature: {sm}, genre: {sg})"
    ),
    "Не выбрано действие": "No action selected",
    "Включите создание плейлиста .lpl и/или копирование ROM-файлов.": (
        "Enable .lpl playlist creation and/or ROM file copying."
    ),
    "Папка экспорта не указана": "Export folder not specified",
    "Укажите целевую папку для копирования ROM-файлов.": (
        "Specify a destination folder to copy ROM files into."
    ),
    "Готово!\nСкопировано ROM: {roms} (пропущено существующих: {skip})\nЗависимостей BIOS/parent: {deps}\nCHD: {chds}\nСоздано плейлистов: {pls}": (
        "Done!\nCopied ROMs: {roms} (skipped existing: {skip})\nBIOS/parent dependencies: {deps}\nCHDs: {chds}\nPlaylists created: {pls}"
    ),
    "Операция отменена.\n": "Operation cancelled.\n",
    "Ошибки ({count}):": "Errors ({count}):",
    "Ошибка экспорта": "Export error",
    "Импорт из пака...": "Import from pack...",
    "Импортировать подходящие PNG-эскизы из локальной папки или ZIP-архива libretro-thumbnails": (
        "Import matching PNG thumbnails from a local folder or libretro-thumbnails ZIP archive"
    ),
    "Импорт эскизов из локального пака": "Import Thumbnails from Local Pack",
    "Плейлист: {name} ({count} игр). Выберите папку с Named_Snaps/Named_Titles/Named_Boxarts или ZIP-архив пака эскизов.": (
        "Playlist: {name} ({count} games). Select a folder with Named_Snaps/Named_Titles/Named_Boxarts or a thumbnail pack ZIP archive."
    ),
    "Путь к папке или .zip архиву с эскизами...": "Path to thumbnail folder or .zip archive...",
    "Папка...": "Folder...",
    "ZIP...": "ZIP...",
    "Источник:": "Source:",
    "Типы эскизов:": "Thumbnail types:",
    "Авто (по папкам Named_*)": "Auto (by Named_* folders)",
    "Плоская папка → {label}": "Flat folder → {label}",
    "Если нет подпапок Named_*:": "If no Named_* subfolders:",
    "Использовать нечёткий подбор (если точного совпадения имени нет)": (
        "Use fuzzy matching (when no exact filename match exists)"
    ),
    "Перезаписывать уже существующие эскизы": "Overwrite existing thumbnails",
    "Импортировать": "Import",
    "Выберите папку с паком эскизов": "Select thumbnail pack folder",
    "Выберите ZIP-архив с эскизами": "Select thumbnail pack ZIP archive",
    "Источник не выбран": "Source not selected",
    "Выберите существующую папку или .zip архив с PNG-эскизами.": (
        "Select an existing folder or .zip archive containing PNG thumbnails."
    ),
    "Типы не выбраны": "No types selected",
    "Выберите хотя бы один тип эскизов для импорта.": (
        "Select at least one thumbnail type to import."
    ),
    "Импорт завершён.\nИмпортировано PNG: {imp}\nПропущено существующих: {skip}\nИгр без совпадений: {nf}\nПовреждённых/не-PNG: {inv}": (
        "Import finished.\nImported PNGs: {imp}\nSkipped existing: {skip}\nUnmatched games: {nf}\nInvalid/non-PNG: {inv}"
    ),
    "Импорт эскизов": "Thumbnail Import",
    "Ошибка импорта эскизов": "Thumbnail import error",
    # 1G1R, Multi-disc M3U, 7z Backup Restore, Device Deploy, Status Quick-Fix
    "1G1R...": "1G1R...",
    "1G1R": "1G1R",
    "Оставить по одной лучшей версии каждой игры (приоритет регионов, ревизии, отсев Beta/Proto/Demo)": (
        "Keep one best version per game (region priority, revisions, filter out Beta/Proto/Demo)"
    ),
    "1G1R — убрать дубли вариантов ({name})": "1G1R — prune variant duplicates ({name})",
    "Приоритет регионов:": "Region priority:",
    "Предпочитать переводы (RU / T+Rus)": "Prefer translations (RU / T+Rus)",
    "Предпочитать старшую ревизию (Rev 1, v1.1)": "Prefer higher revision (Rev 1, v1.1)",
    "Убрать Beta": "Remove Beta",
    "Убрать Proto": "Remove Proto",
    "Убрать Demo / Sample": "Remove Demo / Sample",
    "Убрать Unlicensed / Pirate": "Remove Unlicensed / Pirate",
    "Пересчитать предпросмотр": "Recalculate preview",
    "Остаётся": "Kept",
    "Будет удалено из плейлиста": "Will be removed from playlist",
    "— (все варианты исключены)": "— (all variants excluded)",
    "Всего игр: {total} | Останется: {kept} | Будет убрано вариантов: {removed}": (
        "Total games: {total} | Kept: {kept} | Variants removed: {removed}"
    ),
    "Также добавить удалённые файлы в список скрытых (чтобы не возвращались при сканировании)": (
        "Also add removed files to playlist excludes (so they won't reappear on rescan)"
    ),
    "Применить 1G1R": "Apply 1G1R",
    "Удалено вариантов: {count}. Сохраните плейлист для применения.": (
        "Removed {count} variant(s). Save the playlist to apply."
    ),
    "M3U (диски)...": "M3U (discs)...",
    "Создать файлы .m3u для многодисковых игр (Disc 1, Disc 2...) и объединить записи в плейлисте": (
        "Create .m3u files for multi-disc games (Disc 1, Disc 2...) and collapse playlist entries"
    ),
    "Генератор .m3u для многодисковых игр ({name})": "Multi-disc .m3u generator ({name})",
    "Генератор .m3u": ".m3u Generator",
    "Найдено многодисковых игр: {count}. Отметьте игры для создания .m3u и объединения записей в плейлисте.": (
        "Found {count} multi-disc game(s). Select games to create .m3u files and merge playlist entries."
    ),
    "Диски": "Discs",
    "Путь .m3u в плейлисте": ".m3u playlist path",
    "Локальный файл": "Local file",
    "папка не найдена на диске": "folder not found on disk",
    "Создать файлы .m3u на диске рядом с образами дисков": (
        "Create .m3u files on disk next to disc images"
    ),
    "Создать .m3u и объединить": "Create .m3u & merge",
    "Создано файлов .m3u: {written} | Объединено игр: {collapsed}": (
        "Created .m3u files: {written} | Merged games: {collapsed}"
    ),
    "Восстановить из .7z...": "Restore from .7z...",
    "Восстановление RetroArch из бэкапа (.7z / .zip)": "Restore RetroArch from backup (.7z / .zip)",
    "Архив бэкапа:": "Backup archive:",
    "Выберите .7z или .zip архив...": "Select a .7z or .zip archive...",
    "Создать резервную копию перезаписываемых файлов (_restore_backup_...)": (
        "Back up overwritten files (_restore_backup_...)"
    ),
    "Перезаписывать существующие файлы": "Overwrite existing files",
    "Восстановить выбранное": "Restore selected",
    "Выберите архив бэкапа": "Select backup archive",
    "Ошибка чтения архива": "Failed to read archive",
    "Отметьте хотя бы одну категорию для восстановления.": (
        "Select at least one category to restore."
    ),
    "Подтверждение восстановления": "Confirm restore",
    "Восстановить файлов: {count} в {dest}?": "Restore {count} file(s) to {dest}?",
    "Восстановлено файлов: {restored}\nСохранено в резерв перед перезаписью: {bak}\nПропущено: {skip}": (
        "Restored files: {restored}\nBacked up before overwrite: {bak}\nSkipped: {skip}"
    ),
    "Резервная копия: {path}": "Safety backup: {path}",
    "Восстановление бэкапа": "Backup Restore",
    "Ошибка восстановления": "Restore error",
    "Прочие файлы": "Other files",
    "Распаковка архива во временную папку...": "Extracting archive to temporary folder...",
    "Восстановление завершено": "Restore complete",
    "Не удалось прочитать архив (код {code}): {err}": "Failed to read archive (code {code}): {err}",
    "7-Zip (7z.exe) не найден. Установите 7-Zip для работы с .7z архивами.": (
        "7-Zip (7z.exe) not found. Install 7-Zip to work with .7z archives."
    ),
    "Выгрузить на устройство...": "Deploy to device...",
    "Сборка и выгрузка на устройство (Deploy)": "Build & Deploy to Device",
    "Целевая папка RetroArch на флешке / SD-карте...": (
        "Target RetroArch folder on USB / SD card..."
    ),
    "Папка RetroArch назначения:": "Target RetroArch folder:",
    "Плейлисты для выгрузки:": "Playlists to deploy:",
    "Эскизы (только нужные)": "Thumbnails (needed only)",
    "Оверлеи (совпадающие)": "Overlays (matching)",
    "BIOS (необходимые для ядер)": "BIOS (required by cores)",
    "Перезаписывать существующие": "Overwrite existing",
    "Проанализировать план": "Analyze plan",
    "Нажмите «Проанализировать план» для подсчёта файлов и объёма.": (
        "Click 'Analyze plan' to calculate files and total size."
    ),
    "Выгрузить и проверить": "Deploy & verify",
    "Выберите целевую папку RetroArch": "Select target RetroArch folder",
    "Папка назначения не указана": "Destination folder not specified",
    "Укажите целевую папку RetroArch для выгрузки.": (
        "Specify a target RetroArch folder for deployment."
    ),
    "Плейлисты не выбраны": "No playlists selected",
    "Выберите хотя бы один плейлист для выгрузки.": (
        "Select at least one playlist to deploy."
    ),
    "План: плейлистов — {pls}, эскизов — {th}, оверлеев — {ov}, BIOS — {bios} | Объём: {size}": (
        "Plan: playlists — {pls}, thumbnails — {th}, overlays — {ov}, BIOS — {bios} | Size: {size}"
    ),
    "Выгрузка завершена!\nПлейлистов записано: {pls}\nФайлов скопировано: {copied} (пропущено актуальных: {skip})\nПроверка пройдена: {vok} | Ошибок проверки: {vfail}": (
        "Deployment complete!\nPlaylists written: {pls}\nFiles copied: {copied} (skipped up-to-date: {skip})\nVerified OK: {vok} | Verification errors: {vfail}"
    ),
    "Выгрузка на устройство": "Device Deployment",
    "Ошибка выгрузки": "Deployment error",
    "Исправить →": "Fix →",
    "Быстрые исправления:": "Quick fixes:",
    "⚠ Указанный DAT-файл не найден на диске: {name}": (
        "⚠ Specified DAT file not found on disk: {name}"
    ),
    "Поиск в интернете": "Search online",
    "Открыть поиск изображений игры в Google (можно перетащить найденную картинку на карточку эскиза)": (
        "Open Google Images search for this game (you can drag and drop the image onto a thumbnail card)"
    ),
    "В базе ничего не найдено — попробуйте другой запрос, другую платформу или «Поиск в интернете»": (
        "Nothing found in the database — try another query, another platform, or 'Search online'"
    ),
    "Эта платформа пока недоступна (Coming Soon).": (
        "This platform is not available yet (Coming Soon)."
    ),
    "Синхронизация по MTP (Switch)...": "MTP Device Sync (Switch)...",
    "Синхронизация по MTP (Nintendo Switch)": "MTP Device Sync (Nintendo Switch)",
    "Синхронизация по MTP": "MTP Sync",
    "Подключите Nintendo Switch в режиме MTP (например, DBI → Run MTP responder). Файлы копируются в локальную папку-зеркало для быстрой работы всех инструментов, а затем изменённые файлы отправляются обратно на устройство.": (
        "Connect Nintendo Switch in MTP mode (e.g., DBI → Run MTP responder). "
        "Files are mirrored locally so all tools run at full speed, then changed files are pushed back to the device."
    ),
    "MTP-устройство:": "MTP device:",
    "Найти устройства": "Detect devices",
    "Папка RetroArch на устройстве:": "RetroArch folder on device:",
    "Локальная папка-зеркало:": "Local mirror folder:",
    "Выберите локальную папку-зеркало": "Select local mirror folder",
    "Категории для синхронизации:": "Categories to sync:",
    "retroarch.cfg (конфиг)": "retroarch.cfg (config)",
    "Плейлисты (playlists/)": "Playlists (playlists/)",
    "Конфиги ядер и оверлеев (config/)": "Core & overlay configs (config/)",
    "Описания ядер (info/)": "Core info files (info/)",
    "Оверлеи (overlays/)": "Overlays (overlays/)",
    "Эскизы (thumbnails/)": "Thumbnails (thumbnails/)",
    "Шейдеры (shaders/)": "Shaders (shaders/)",
    "BIOS (system/)": "BIOS (system/)",
    "Сохранения (saves/)": "Saves (saves/)",
    "Читы (cheats/)": "Cheats (cheats/)",
    "Скачать с устройства (Pull)": "Pull from device",
    "Открыть зеркало в программе": "Open mirror in app",
    "Отправить изменения (Push)": "Push changes",
    "Синхронизация по MTP через Windows Portable Devices доступна только на Windows.": (
        "MTP sync via Windows Portable Devices is currently available on Windows only."
    ),
    "Локальное зеркало ещё не создано. Нажмите «Скачать с устройства (Pull)».": (
        "Local mirror does not exist yet. Click 'Pull from device'."
    ),
    "Локальное зеркало готово. Изменённых/новых файлов для отправки (Push): {count}": (
        "Local mirror ready. New/modified files to push: {count}"
    ),
    "Поиск подключённых MTP-устройств...": "Scanning for connected MTP devices...",
    "MTP-устройства не найдены. Подключите Switch по USB и запустите DBI → Run MTP responder.": (
        "No MTP devices found. Connect Switch via USB and start DBI → Run MTP responder."
    ),
    "Нет новых или изменённых файлов для отправки на устройство.": (
        "No new or modified files to push to the device."
    ),
    "Скачано с устройства": "Pulled from device",
    "Отправлено на устройство": "Pushed to device",
    "{action}: {count} ({size})\nПропущено: {skip}": "{action}: {count} ({size})\nSkipped: {skip}",
    "Ошибка MTP": "MTP Error",
    "Способ подключения:": "Connection mode:",
    "microSD / Локальная папка": "microSD / Local folder",
    "USB MTP (медленно, рекомендуется microSD)": "USB MTP (Slow, recommended to use Micro SD)",
    "Папка RetroArch на MTP:": "RetroArch folder on MTP:",
    "Локальное зеркало (MTP):": "Local mirror (MTP):",
    "MTP (Pull / Push)": "MTP (Pull / Push)",
    "Синхронизация активного MTP-профиля с Nintendo Switch по USB": (
        "Sync active MTP profile with Nintendo Switch over USB"
    ),
    "Устройство MTP:": "MTP device:",
    "Загрузка данных с {dev} по MTP...": "Loading data from {dev} via MTP...",
    "Автозагрузка с MTP ({dev} / {st}): playlists, config, info, database, retroarch.cfg + список ROM": (
        "Auto-pulling from MTP ({dev} / {st}): playlists, config, info, database, retroarch.cfg + ROM list"
    ),
    "MTP: {item} ({cur}/{tot})": "MTP: {item} ({cur}/{tot})",
    "Ошибка MTP: {err}": "MTP error: {err}",
    "Данные с MTP загружены ({count}).": "Loaded data from MTP ({count}).",
    "Данные не загружены по MTP": "Data not pulled via MTP",
    "Раздел «{feature}» недоступен: категория «{cat}» ещё не загружена с MTP-устройства.\n\nНажмите «MTP (Pull / Push)», отметьте «{cat}» и выполните Pull.": (
        "'{feature}' is unavailable: category '{cat}' has not been pulled from the MTP device yet.\n\n"
        "Click 'MTP (Pull / Push)', check '{cat}', and run Pull."
    ),
    "Проверка BIOS": "BIOS Check",
    "Сохранения и синхронизация": "Saves & Sync",
    "Оптимизация места": "Storage Optimizer",
    "Редактор ремапов": "Remap Editor",
    "Менеджер читов": "Cheat Manager",
    "Неотправленные изменения MTP": "Unpushed MTP Changes",
    "В кэше MTP-профиля «{name}» есть неотправленные изменения ({count} файл(ов)).\n\nОткрыть синхронизацию MTP для отправки на устройство?": (
        "MTP profile '{name}' has {count} unpushed file change(s) in its local cache.\n\n"
        "Open MTP Sync to push them to the device?"
    ),
    "Очистить кэш MTP?": "Clear MTP Cache?",
    "Очистить локальный кэш MTP-профиля «{name}»?\n\nЕсли оставить кэш, при следующем открытии не придётся заново скачивать файлы с устройства.": (
        "Clear the local cache for MTP profile '{name}'?\n\n"
        "If you keep it, you won't need to re-download files from the device next time."
    ),
    "Базы игр RDB (database/)": "Game databases RDB (database/)",
    "Недоступно в режиме MTP (требуется прямой доступ к папке ROM на microSD)": (
        "Unavailable in MTP mode (requires direct microSD ROM folder access)"
    ),
    # Shaders v2 redesign
    "CRT (ЭЛТ-телевизор)": "CRT (TV Tube)",
    "Портативные (LCD-сетка)": "Handheld (LCD Grid)",
    "Чёткие пиксели (Sharp)": "Sharp Pixels",
    "Сглаживание (Upscale)": "Smoothing (Upscale)",
    "Сканлайны": "Scanlines",
    "Другие": "Other",
    "Чёткий": "Sharp",
    "Сглаж.": "Smooth",
    "Сканл.": "Scanl.",
    "Другой": "Other",
    "Имитация ЭЛТ-экрана: сканлайны, маска люминофора, мягкое свечение.": (
        "CRT screen emulation: scanlines, phosphor mask, subtle glow."
    ),
    "Пиксельная сетка LCD-экрана для портативных консолей (GB/GBA/NDS).": (
        "LCD pixel grid effect for handheld consoles (GB/GBA/NDS)."
    ),
    "Чёткие пиксели без мыла при сохранении правильных пропорций.": (
        "Crisp pixels without blur while preserving aspect ratio."
    ),
    "Сглаживание и апскейл пиксельной графики (xBR/HQx/ScaleFX).": (
        "Pixel art smoothing and upscaling (xBR/HQx/ScaleFX)."
    ),
    "Лёгкие горизонтальные линии развёртки без тяжёлой эмуляции ЭЛТ.": (
        "Lightweight horizontal scanlines without heavy CRT emulation."
    ),
    "Специальный или пользовательский пресет шейдера.": (
        "Specialized or custom shader preset."
    ),
    "Лёгкий": "Lightweight",
    "Средний": "Medium",
    "Тяжёлый": "Heavy",
    "LCD-сетка для портативной консоли": "LCD grid for handheld console",
    "CRT для 2D-консоли / аркады": "CRT for 2D console / arcade",
    "Чёткое масштабирование для 3D-ядра": "Sharp scaling for 3D core",
    "Отключить шейдер для 3D-ядра (макс. скорость)": "Disable shader for 3D core (max speed)",
    "Нет совместимого пресета в папке shaders/": "No compatible preset in shaders/ folder",
    "Подобрать оптимальные шейдеры": "Auto-Recommend Shaders",
    "Автоподбор выбирает совместимые пресеты ({ext}) по типу каждого ядра: CRT для 2D-консолей, LCD для портативных, чёткий или выкл. для 3D.": (
        "Auto-recommend picks compatible presets ({ext}) by core type: "
        "CRT for 2D consoles, LCD for handhelds, sharp or off for 3D."
    ),
    "Только лёгкие шейдеры (рекомендуется для Switch / PS Classic / Vita)": (
        "Lightweight shaders only (recommended for Switch / PS Classic / Vita)"
    ),
    "Отключить шейдер": "Disable shader",
    "Пропустить": "Skip",
    "Глобальный шейдер и фильтр пресетов": "Global Shader & Preset Filter",
    "Включить шейдеры глобально": "Enable shaders globally",
    "Подобрать оптимальные...": "Auto-Recommend...",
    "Только совместимые с драйвером": "Driver-compatible only",
    "Скопировать шейдер ядра глобально": "Copy core shader globally",
    "Глобальный пресет:": "Global preset:",
    "Глобальный": "Global",
    "Шейдеры по ядрам (можно выбрать несколько)": "Per-Core Shaders (multi-select supported)",
    "Пресет": "Preset",
    "Включить": "Enable",
    "Отключить": "Disable",
    "Как глобальный": "Use global",
    "Назначить пресет": "Apply preset",
    "Удалить пресет": "Delete preset",
    "Инспектор пресета": "Preset Inspector",
    "Проверка файлов и проходов:": "File & pass integrity check:",
    "Параметры шейдера:": "Shader parameters:",
    "Сохранить параметры": "Save parameters",
    "Редактировать текст...": "Edit raw text...",
    "Видеодрайвер:": "Video driver:",
    "✓ Включён": "✓ Enabled",
    "✗ Отключён": "✗ Disabled",
    "↳ Как глобальный": "↳ Global",
    "⚠ {name} (битых: {n})": "⚠ {name} (broken: {n})",
    "Выберите ядро слева для просмотра пресета": "Select a core on the left to inspect its preset",
    "пресет не задан": "no preset assigned",
    "Нагрузка:": "Performance:",
    "Проходов:": "Passes:",
    "(нет ссылок на файлы шейдеров)": "(no shader file references)",
    "внешний путь": "external path",
    "В этом пресете нет переопределённых параметров.": "No custom parameters defined in this preset.",
    "Редактирование параметров шейдера": "Edit shader parameters",
    "Параметры сохранены: {name}": "Parameters saved: {name}",
    "Выберите ядро с назначенным пресетом шейдера.": "Select a core that has an assigned shader preset.",
    "Шейдер ядра {core} ({src}) скопирован в {dest} и включён глобально.": (
        "Core {core} shader ({src}) copied to {dest} and enabled globally."
    ),
    "Нет ядер в папке config/ для подбора шейдеров.": "No cores found in config/ for shader recommendations.",
    "Автоподбор шейдеров по ядрам": "Auto-recommend shaders per core",
    "Автоподбор применён к ядрам: {n}": "Auto-recommendations applied to {n} core(s)",
    "Удалить переопределение шейдеров для выбранных ядер ({n})?": (
        "Remove shader override for {n} selected core(s)?"
    ),
    "Удалить файлы пресетов шейдеров для выбранных ядер ({n})?": (
        "Delete shader preset files for {n} selected core(s)?"
    ),
    # Shaders hardware load & interactive preview
    "✓ Потянет (~60 FPS)": "✓ Smooth (~60 FPS)",
    "⚠ На грани (возможны просадки)": "⚠ Borderline (possible drops)",
    "✗ Тяжёлый для железа": "✗ Too heavy for hardware",
    "✗ Несовместим формат": "✗ Incompatible format",
    "много проходов": "many passes",
    "много выборок текстур": "many texture fetches",
    "циклы в шейдере": "shader loops",
    "3D-ядро": "3D core",
    "Vita требует .cgp": "Vita requires .cgp",
    "Switch требует .glslp": "Switch requires .glslp",
    "PS Classic требует .glslp": "PS Classic requires .glslp",
    "Анализ кода: выборок текстур — {tex}, циклов — {loops}, мат. операций — {math}": (
        "Code analysis: texture fetches — {tex}, loops — {loops}, math ops — {math}"
    ),
    "Предпросмотр эффекта:": "Effect preview:",
    "До (оригинал)": "Before (original)",
    "Сцена: Портативка": "Scene: Handheld",
    "Сцена: 2D Консоль": "Scene: 2D Console",
    "Показан исходный кадр 240p без шейдера": "Showing raw 240p frame without shader",
    "Приближённая симуляция эффекта и параметров пресета": (
        "Approximate simulation of preset effect and parameters"
    ),
    "Нет пресета для предпросмотра": "No preset to preview",
    "Предпросмотр шейдера": "Shader Preview",
    "Сравнение До | После": "Compare Before | After",
    "Только оригинал (240p)": "Original only (240p)",
    "Приближённая симуляция эффекта и параметров пресета (слева — оригинал при включённом сравнении)": (
        "Approximate simulation of preset effect and parameters (left side is original when split compare is enabled)"
    ),
    "Открыть предпросмотр в большом окне": "Open preview in large window",
    "Нажмите, чтобы открыть предпросмотр в большом окне": "Click to open preview in a large window",
    "Приближённая симуляция эффекта — нажмите на картинку для увеличения": (
        "Approximate effect simulation — click image to enlarge"
    ),
    "Предпросмотр (глобально)": "Preview (global)",
    "Предпросмотр (для ядра)": "Preview (for core)",
    "ещё не применён": "not applied yet",
    "Сначала назначьте пресет ядру или глобально, чтобы сохранить параметры": (
        "Apply the preset to a core or globally first to save parameter changes"
    ),
    "Предпросмотр шейдера (GPU):": "Shader preview (GPU):",
    "Реальный GPU-рендер (OpenGL) — нажмите на картинку для увеличения": (
        "Real GPU render (OpenGL) — click image to enlarge"
    ),
    "Реальный GPU-рендер GLSL-шейдера (слева — оригинал при включённом сравнении)": (
        "Real GPU render of GLSL shader (left side is original when split compare is enabled)"
    ),
    "GPU-предпросмотр доступен только для .glslp\n(формат .slangp требует Vulkan / Slang)": (
        "GPU preview is only available for .glslp\n(.slangp format requires Vulkan / Slang)"
    ),
    "GPU-предпросмотр доступен только для .glslp\n(формат .cgp для PS Vita не поддерживается на ПК)": (
        "GPU preview is only available for .glslp\n(PS Vita .cgp format is not supported on PC)"
    ),
    "Невозможно отрендерить пресет:\nотсутствует файл шейдера (.glsl)": (
        "Cannot render preset:\nshader file (.glsl) is missing"
    ),
    "Не удалось скомпилировать этот GLSL-шейдер\nв встроенном окне OpenGL": (
        "Failed to compile this GLSL shader\nin the built-in OpenGL preview"
    ),
    "Слишком много проходов для встроенного превью (>12)": (
        "Too many passes for built-in preview (>12)"
    ),
    "OpenGL-контекст недоступен на этом устройстве": (
        "OpenGL context is unavailable on this device"
    ),
    "Предпросмотр недоступен для этого пресета ({code})": (
        "Preview unavailable for this preset ({code})"
    ),
    "Скриншот...": "Screenshot...",
    "Выбрать существующий скриншот с диска для предпросмотра шейдера": (
        "Choose an existing screenshot from disk for shader preview"
    ),
    "Выберите скриншот для предпросмотра шейдера": "Select screenshot for shader preview",
    "Изображения (*.png *.jpg *.jpeg *.bmp)": "Images (*.png *.jpg *.jpeg *.bmp)",
    "Сцена: Сброс": "Scene: Reset",
    "Используется скриншот: {name}\nНажмите, чтобы вернуться к встроенной сцене": (
        "Using screenshot: {name}\nClick to return to the built-in scene"
    ),
    "GPU-рендер ({name}) — нажмите на картинку для полного экрана": (
        "GPU render ({name}) — click image for full screen"
    ),
    "Показывать шейдер": "Show shader",
    "Применять активный GLSL-шейдер выбранного ядра (или глобальный) к скриншоту внутри оверлея": (
        "Apply the selected core's active GLSL shader (or global shader) to the screenshot inside the overlay"
    ),
    # First-run device selection
    "Не создавать профиль (только папка)": "Don't create a profile (folder only)",
    "Устройство:": "Device:",
    "Например: Мой Switch": "e.g. My Switch",
    "Профиль устройства задаёт формат путей к ROM и ядрам. Его можно создать позже в «Инструменты → Профили».": (
        "A device profile defines the ROM and core path format. "
        "You can create one later in Tools → Profiles."
    ),
    "Укажите папку RetroArch на microSD-карте (подключённой как диск). Режим USB MTP можно настроить позже в «Инструменты → Профили».": (
        "Select the RetroArch folder on the microSD card (mounted as a drive). "
        "USB MTP mode can be configured later in Tools → Profiles."
    ),
    "Будет создан профиль устройства и выбран активным.": (
        "A device profile will be created and set as active."
    ),
    # Simple / Pro UI mode
    "Режим интерфейса:": "Interface mode:",
    "Простой (базовые функции)": "Simple (core features)",
    "Простой (рекомендуется для новичков)": "Simple (recommended for beginners)",
    "Pro (все инструменты и вкладки)": "Pro (all tools and tabs)",
    "Режим: Pro": "Mode: Pro",
    "Режим: Простой": "Mode: Simple",
    "Нажмите, чтобы переключиться в упрощённый режим (Simple)": (
        "Click to switch to Simple mode"
    ),
    "Нажмите, чтобы включить расширенный режим (Pro) со всеми инструментами": (
        "Click to enable Pro mode with all tools and tabs"
    ),
    "Игра наследует ремап папки ({folder}) — сохранение создаст отдельный .rmp для «{game}»": (
        "Game inherits folder remap ({folder}) — saving creates a separate .rmp for '{game}'"
    ),
    "Копировать...": "Copy...",
    "Скопировать раскладку текущего игрока другим игрокам": (
        "Copy current player's layout to other players"
    ),
    "P{src} → Всем (P1–P{max})": "P{src} → All (P1–P{max})",
    "Раскладка P{src} скопирована в {targets} (не сохранено).": (
        "P{src} layout copied to {targets} (unsaved)."
    ),
    "Файл autoconfig: {path}": "Autoconfig file: {path}",
    "В текущем ремапе есть несохранённые изменения. Сохранить их перед переходом?": (
        "Current remap has unsaved changes. Save before switching?"
    ),
    "Прицеливание:": "Aiming:",
    "Записывается в файл опций ядра (.opt) — переключает мышь и тачскрин (Vita / Switch)": (
        "Saved to core options (.opt) — switches between PC mouse and Vita / Switch touchscreen"
    ),
    "ℹ Для SNES (Super Scope / Justifier) и NES (Zapper) световой пистолет обычно подключается в порт P2 — переключитесь на P2.": (
        "ℹ For SNES (Super Scope / Justifier) and NES (Zapper), light guns usually plug into Port 2 — switch to P2."
    ),
    "ℹ Для сенсорного экрана Switch / PS Vita выберите «Touchscreen» в поле «Прицеливание».": (
        "ℹ For Switch / PS Vita touchscreen aiming, choose 'Touchscreen' in the Aiming selector."
    ),
    "ℹ На ПК прицеливание работает системной мышью автоматически; на Switch / PS Vita используйте режим Touchscreen в опциях ядра.": (
        "ℹ On PC, system mouse aiming works automatically; on Switch / PS Vita, use Touchscreen mode in core options."
    ),
    "ℹ На ПК мышь работает автоматически; на Switch / PS Vita используется сенсорный экран.": (
        "ℹ On PC, mouse works automatically; on Switch / PS Vita, the touchscreen is used."
    ),
    "Настройка прицеливания (.opt)": "Configure lightgun aiming (.opt)",
    "Прицеливание сохранено в {name}": "Aiming option saved to {name}",
    # Cheats tab
    "Читы": "Cheats",
    "Без читов": "No cheats",
    "В файле читов «{name}» есть несохранённые изменения. Сохранить их перед переходом?": (
        "Cheat file '{name}' has unsaved changes. Save before switching?"
    ),
    "Все локальные .cht (cheats/)": "All local .cht (cheats/)",
    "Всего: {total} | С читами: {found} | Активных: {enabled} | Показано: {shown}": (
        "Total: {total} | With cheats: {found} | Active: {enabled} | Shown: {shown}"
    ),
    "Выберите игру слева.": "Select a game on the left.",
    "Готово: игр {total}, с читами {found}": "Ready: {total} games, {found} with cheats",
    "Для всех игр плейлиста уже есть локальные читы.": (
        "All games in this playlist already have local cheat files."
    ),
    "Для этой игры ещё нет локального .cht файла.": (
        "There is no local .cht file for this game yet."
    ),
    "Есть включённые": "With enabled cheats",
    "Есть читы": "Has cheats",
    "Загрузка читов": "Download Cheats",
    "Каталог читов...": "Cheat catalog...",
    "Каталог читов": "Cheat Catalog",
    "Найти и скачать .cht": "Find & download .cht",
    "Найти и скачать недостающие .cht файлы из libretro-database для игр текущего плейлиста": (
        "Find and download missing .cht files from libretro-database for games in the current playlist"
    ),
    "Обновить список систем": "Refresh system list",
    "Открыть ручной поиск и загрузку читов из онлайн-баз (libretro-database, DuckStation, CWCheat)": (
        "Open manual cheat search and download (libretro-database, DuckStation, CWCheat)"
    ),
    "Отмена загрузки читов...": "Cancelling cheat download...",
    "Поиск и скачивание читов ({count})...": "Searching & downloading cheats ({count})...",
    "Поиск по описанию или коду...": "Filter by description or code...",
    "Редактор читов (.cht)": "Cheat Editor (.cht)",
    "Система «{name}» не найдена в libretro-database. Попробуйте «Каталог читов...».": (
        "System '{name}' was not found in libretro-database. Try 'Cheat catalog...'."
    ),
    "Сканирование читов...": "Scanning cheats...",
    "Скачать читы (плейлист)": "Download cheats (playlist)",
    "Скачивание читов ({done}/{total}): {game}": "Downloading cheats ({done}/{total}): {game}",
    "Создан файл читов: {name}": "Created cheat file: {name}",
    "Создание файла читов": "Create cheat file",
    "Создать пустой .cht": "Create empty .cht",
    "Сохранение файла читов": "Save cheat file",
    "Удаление файла читов": "Delete cheat file",
    "Удалён файл читов: {name}": "Deleted cheat file: {name}",
    "Файл сохранён: {name}": "File saved: {name}",
    "Файл читов сохранён: {name}": "Cheat file saved: {name}",
    "Фильтр читов:": "Filter cheats:",
    "Читы: скачано {dl}, не найдено {nf}, уже были {skip}": (
        "Cheats: downloaded {dl}, not found {nf}, already present {skip}"
    ),
    "нет локального .cht файла": "no local .cht file",
    "читов: {total}, включено: {en}": "cheats: {total}, enabled: {en}",
    "— Нет": "— None",
    "● {total} (вкл: {en})": "● {total} (on: {en})",
    # Cheats external import, DuckStation chtdb, CWCheat DB, GameHacking.org & empty state
    "В выбранном источнике читы не найдены. Попробуйте другой источник или GameHacking.org.": (
        "No cheats found in the selected source. Try another source or GameHacking.org."
    ),
    "Включая патчи (60 FPS, widescreen — экспериментально)": (
        "Include patches (60 FPS, widescreen — experimental)"
    ),
    "Вставить из буфера": "Paste from clipboard",
    "Выберите файл (.cht, DuckStation .cht, CWCheat .db/.ini, .txt) или вставьте коды GameShark / Action Replay / Game Genie сюда...": (
        "Select a file (.cht, DuckStation .cht, CWCheat .db/.ini, .txt) "
        "or paste GameShark / Action Replay / Game Genie codes here..."
    ),
    "Выберите файл читов": "Select cheat file",
    "Выбрать файл...": "Choose file...",
    "Добавить к текущим (без дубликатов)": "Add to existing (deduplicate)",
    "Загрузка CWCheat-Database-Plus (cheat.db)...": "Loading CWCheat-Database-Plus (cheat.db)...",
    "Загрузка списка DuckStation chtdb...": "Loading DuckStation chtdb list...",
    "Заменить текущий файл": "Replace current file",
    "Игра в CWCheat:": "Game in CWCheat:",
    "Импорт читов": "Import Cheats",
    "Импорт...": "Import...",
    "Импортировано из CWCheat ({count}): {name}": "Imported from CWCheat ({count}): {name}",
    "Импортировано читов: {added} → {name}": "Imported cheats: {added} → {name}",
    "Импортировать читы из файла (.cht, DuckStation, CWCheat) или буфера обмена": (
        "Import cheats from a file (.cht, DuckStation, CWCheat) or clipboard"
    ),
    "Импортировать читы из файла (.cht, DuckStation, CWCheat) или вставить коды текстом": (
        "Import cheats from a file (.cht, DuckStation, CWCheat) or paste codes as text"
    ),
    "Конвертировано из DuckStation: {name} (кодов: {count})": (
        "Converted from DuckStation: {name} (codes: {count})"
    ),
    "Конвертировано из DuckStation: {name} (кодов: {count}, пропущено Assembly: {skipped})": (
        "Converted from DuckStation: {name} (codes: {count}, skipped Assembly: {skipped})"
    ),
    "Найти страницу этой игры на GameHacking.org в браузере (экспорт в Libretro .cht)": (
        "Search this game on GameHacking.org in browser (export as Libretro .cht)"
    ),
    "Ничего не найдено по запросу «{query}» (всего в источнике: {total}). Попробуйте изменить фильтр или поискать на GameHacking.org.": (
        "Nothing found for '{query}' (total in source: {total}). "
        "Try changing the filter or searching on GameHacking.org."
    ),
    "Обновить базу": "Refresh database",
    "Ожидание файла или текста...": "Waiting for a file or pasted text...",
    "Патчи работают в экспериментальном режиме: импортируются только совместимые GameShark-коды, Assembly-патчи DuckStation пропускаются.": (
        "Patches are experimental: only compatible GameShark codes are imported; "
        "DuckStation Assembly patches are skipped."
    ),
    "Распознан формат: {fmt} | Найдено читов: {count}": (
        "Detected format: {fmt} | Cheats found: {count}"
    ),
    "Распознан формат: {fmt} | Найдено читов: {count} (пропущено несовместимых блоков/Assembly: {skipped})": (
        "Detected format: {fmt} | Cheats found: {count} (skipped incompatible/Assembly blocks: {skipped})"
    ),
    "Режим импорта:": "Import mode:",
    "Сбросить фильтр": "Clear filter",
    "Файлы читов (*.cht *.db *.ini *.txt);;Все файлы (*.*)": (
        "Cheat files (*.cht *.db *.ini *.txt);;All files (*.*)"
    ),
    "Фильтр по серийнику PS1 (например SLUS-00986, SCES)...": (
        "Filter by PS1 serial (e.g. SLUS-00986, SCES)..."
    ),
    "Формат: {fmt} — совместимых читов: 0 (пропущено несовместимых блоков: {skipped}).": (
        "Format: {fmt} — compatible cheats: 0 (skipped incompatible blocks: {skipped})."
    ),
    "Целевая игра:": "Target game:",
    "Читы не распознаны. Проверьте формат файла или текста.": (
        "No cheats recognized. Check the file or pasted text format."
    ),
    "патч — эксп.": "patch — exp.",
    # Theme settings
    "Тема оформления:": "Color theme:",
    "Авто (как в системе)": "Auto (system)",
    "Светлая": "Light",
    "Тёмная": "Dark",
    # About dialog & update check
    "О программе — {app_name}": "About — {app_name}",
    "О программе, лицензия и проверка обновлений на GitHub": (
        "About, license, and GitHub update check"
    ),
    "Утилита для управления установками RetroArch: эскизы, оверлеи, шейдеры, плейлисты, переназначение управления, читы, BIOS и бэкапы.": (
        "Desktop utility for managing RetroArch installations: thumbnails, overlays, "
        "shaders, playlists, control remaps, cheats, BIOS, and backups."
    ),
    "Проверка обновлений...": "Checking for updates...",
    "Проверка обновлений на GitHub...": "Checking GitHub releases for updates...",
    "Проверить обновления": "Check for updates",
    "Лицензия (MIT):": "License (MIT):",
    "Доступно обновление: {tag}": "Update available: {tag}",
    "Открыть релиз на GitHub ↗": "Open release on GitHub ↗",
    "У вас установлена актуальная версия ({ver}).": "You are using the latest version ({ver}).",
    "Не удалось проверить обновления: {error}": "Failed to check for updates: {error}",
    # bin/ auto-downloader (7-Zip & chdman)
    "Автозагрузка бинарников в bin/ поддерживается только на Windows. На Linux/macOS установите p7zip и mame-tools через пакетный менеджер.": (
        "Auto-downloading binaries to bin/ is supported on Windows only. On Linux/macOS, install p7zip and mame-tools via your package manager."
    ),
    "Не найден подходящий файл релиза ({pattern}).": "No matching release asset found ({pattern}).",
    "Загрузка отменена.": "Download cancelled.",
    "Скачанный файл {name} не является исполняемым PE-файлом.": "Downloaded file {name} is not a valid PE executable.",
    "Ошибка распаковки {name}: {detail}": "Failed to extract {name}: {detail}",
    "Файл {name} не найден внутри архива.": "File {name} was not found inside the archive.",
    "Загрузка 7-Zip ({tag})...": "Downloading 7-Zip ({tag})...",
    "Загрузка 7za ({name})...": "Downloading 7za ({name})...",
    "Загрузка MAME ({tag}) для chdman.exe...": "Downloading MAME ({tag}) for chdman.exe...",
    "Извлечение chdman.exe...": "Extracting chdman.exe...",
    "Скачать 7-Zip": "Download 7-Zip",
    "Скачать официальный автономный 7za.exe (ip7z/7zip) в папку bin/": (
        "Download official standalone 7za.exe (ip7z/7zip) into bin/"
    ),
    "Загрузка 7-Zip в bin/...": "Downloading 7-Zip to bin/...",
    "7-Zip загружен: {path}": "7-Zip downloaded: {path}",
    "Ошибка загрузки 7-Zip": "7-Zip Download Error",
    "Скачать chdman": "Download chdman",
    "Скачать официальный релиз MAME (~90 МБ во временную папку) и извлечь chdman.exe в bin/": (
        "Download official MAME release (~90 MB to a temporary folder) and extract chdman.exe into bin/"
    ),
    "Загрузка chdman.exe в bin/...": "Downloading chdman.exe to bin/...",
    "chdman загружен: {path}": "chdman downloaded: {path}",
    "Ошибка загрузки chdman": "chdman Download Error",
}
