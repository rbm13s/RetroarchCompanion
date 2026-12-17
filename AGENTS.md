# RetroArch Companion — Project Context for Agents

## 1. Project Overview

**RetroArch Companion** is a PyQt6 desktop application for managing RetroArch installations and game collections across Windows, Linux, macOS, PlayStation Classic, Nintendo Switch, and PS Vita. Features include:

- Scanning and editing RetroArch `*.lpl` playlists, including JSON and legacy six-line formats.
- Checking and downloading thumbnails; matching games against libretro-thumbnails, ScreenScraper, and SteamGridDB.
- Managing overlays / GameBezels, shaders, BIOS, cheats, remaps, saves and states.
- Inspecting BIOS requirements, checking installed files against expected MD5 hashes, and opening a browser search for missing or mismatched BIOS files.
- Managing device profiles and converting playlist paths for another platform.
- Scanning for orphaned files, optimizing thumbnails, converting CUE/BIN disc images to CHD, and creating selective `.7z` backups.
- English and Russian UI, first-run setup, and configurable RetroArch paths and service credentials.
- Settings include direct links to the relevant GitHub, ScreenScraper, and SteamGridDB token/account pages; links open externally and do not retrieve credentials.

See `README.md` for the user-facing feature overview.

## 2. Environment & Commands

- **Working directory:** workspace root (directory containing this file)
- **Python / virtualenv:** Python 3.15.2 with local `.venv` (PyQt6, requests, pytest, qtawesome).
- **Run app:**
  ```powershell
  .\.venv\Scripts\python.exe main.py
  ```
  or launch `run.bat`.
- **Run unit tests:**
  ```powershell
  .\.venv\Scripts\python.exe -m pytest -v tests
  ```
- **Headless UI smoke test:**
  ```powershell
  $env:QT_QPA_PLATFORM="offscreen"; .\.venv\Scripts\python.exe -c "import sys; from PyQt6.QtWidgets import QApplication; from retroarch_companion.ui.main_window import MainWindow; app = QApplication(sys.argv); w = MainWindow(); w.close()"
  ```
- **Safety:** Never modify or write files under `E:\retroarch\` during automated tests or verification. Use temporary test directories. Do not touch unrelated projects such as `OniAnvil`.

## 3. Architecture & File Map

- `main.py` — Configures logging to `logs/retroarch_companion.log`, initializes `QApplication`, applies the app style, loads config and language, shows first-run setup when needed, and launches `MainWindow`.
- `run.bat` — Windows launcher, preferring `.venv\Scripts\pythonw.exe`.
- `requirements.txt` — Runtime dependencies (`PyQt6>=6.7`, `requests>=2.31`, `qtawesome>=1.3`).
- `config.json` — Runtime settings and persisted service credentials, profile data, playlist exclusions, and manual matches; created/updated by the application. Do not expose secrets in logs or reports.
- `cache/` — Runtime service indexes and metadata caches (GitHub repositories, thumbnail trees, Bezel Project, image dimensions, etc.); cache clearing is available in settings/features.
- `logs/retroarch_companion.log` — Application log file.
- `retroarch_companion/models.py` — Shared dataclasses and domain constants, including games, playlists, thumbnail status, reports, and worker summaries.
- `retroarch_companion/config.py` — `AppConfig` loading, validation/defaulting, manual matches and playlist exclusions, and atomic JSON persistence.
- `retroarch_companion/playlist_parser.py` — Playlist discovery, JSON/legacy parsing, and RetroArch thumbnail filename sanitization.
- `retroarch_companion/playlist_manager.py` — Playlist document load/save, CRUD and editing, ROM directory/archive scans, path/core updates, and playlist health analysis.
- `retroarch_companion/thumbnail_checker.py` — Local PNG availability and thumbnail disk usage checks.
- `retroarch_companion/libretro_client.py`, `matcher.py` — GitHub libretro-thumbnails index/cache and atomic downloads; multi-stage matching using labels, ROM paths, regions, variants, and fuzzy similarity.
- `retroarch_companion/screenscraper_client.py`, `steamgriddb_client.py` — External metadata/image search and downloads. Keep API credentials out of CDN requests and error messages.
- `retroarch_companion/overlay_manager.py` — Platform-aware core/overlay path resolution, GameBezel management, overlay config synchronization, and Bezel Project client/cache.
- `retroarch_companion/shader_manager.py` — Shader preset discovery, global settings, path rewriting, and per-core shader overrides.
- `retroarch_companion/bios_manager.py` — BIOS requirements parsed from installed core `info/*.info` files, playlist/core scope selection, `system/` status checks, filename-case checks, known MD5 verification, and import helpers. `KNOWN_BIOS_MD5` is a curated in-app checksum table; `.info` files do not generally provide expected hashes.
- `retroarch_companion/cheat_manager.py`, `remap_manager.py` — Cheat discovery/download and controller remap management.
- `retroarch_companion/saves_manager.py` — Save/state discovery, comparison, and cross-installation synchronization.
- `retroarch_companion/profile_manager.py` — Device profiles and cross-platform playlist path conversion/export.
- `retroarch_companion/cleanup_manager.py` — Orphan thumbnail/overlay discovery, cleanup/quarantine, and broken playlist core detection/repair.
- `retroarch_companion/storage_optimizer.py` — Heavy thumbnail scan/optimization and CUE-based CHD conversion.
- `retroarch_companion/backup_manager.py` — Selective RetroArch backup discovery and 7-Zip archive creation with progress/cancellation.
- `retroarch_companion/workers.py` — Background indexing, matching, thumbnail downloads, and local preview workers.
- `retroarch_companion/ui/main_window.py` — Main window and navigation across thumbnails, overlays, shaders, playlists, and status.
- `retroarch_companion/status_dashboard.py`, `operation_history.py` — Unified diagnostics, report export, and reversible operation history.
- `retroarch_companion/ui/` — Feature panels/dialogs for playlists, overlays, shaders, BIOS, backups, cheats, cleanup, optimization, profiles, saves, remaps, reports, RDB matching, and settings. Long-running UI operations generally use feature-specific `QThread` workers.
- `retroarch_companion/ui/bios_dialog.py` — BIOS status table, case fixes, imports, and Google search for the selected missing or MD5-mismatched BIOS. Online search only opens a browser; it never downloads BIOS files.
- `retroarch_companion/ui/settings_dialog.py` — App settings and external links for obtaining GitHub, ScreenScraper, and SteamGridDB credentials.
- `retroarch_companion/i18n.py`, `i18n_en.py` — Language selection and English translation catalog; Russian is the source/default text.
- `retroarch_companion/ui/style.py`, `qt_utils.py` — Shared visual style and Qt worker/thread lifecycle helpers.
- `tests/` — Unit and headless UI coverage for parsers, matchers, managers, clients, cross-platform paths, async workflows, and dialogs.

## 4. Domain Rules & Pitfalls

- **Thumbnail source:** Use the GitHub API for `libretro-thumbnails` repository/tree indexing and cache results to conserve the unauthenticated API quota. Download PNG content from `raw.githubusercontent.com`, not the API endpoint. Verify PNG signatures and use atomic writes.
- **Thumbnail local filename:** Save a downloaded thumbnail as `<sanitized_playlist_label>.png`, not its remote matched filename; RetroArch resolves thumbnails using the playlist label.
- **Default repository overrides:** none (`DEFAULT_REPO_OVERRIDES` is empty; users add overrides in Settings). Do not expose `AutoBleem` in UI text, hints, or default settings outside the PS Classic device profile (keep silent internal fallback for `AutoBleem.lpl` playlists when present on PS Classic). Some playlists (for example `Applications`) may not have an upstream repository.
- **Short/abbreviated label matching:** Playlist labels may be abbreviated or lowercase; preserve label, useful ROM parent-folder, and ROM file-stem signals in matching.
- **Platform compatibility:** `km_*` core names and `KM_CORE_RUNTIME_DIR_OVERRIDES` are Retroboot-specific. Never assume or create `km_*` cores for stock RetroArch or other platforms. Keep Wii U and other planned platform support RetroArch-compatible and mark it unverified until tested.
- **Paths and destructive operations:** Treat playlist paths, archive member names, config references, and user-selected paths as external input. Resolve and validate containment before writing, moving, or deleting. Cleanup should quarantine by default where supported. Never delete CUE-related source files unless conversion and playlist updates succeeded and the user selected source removal.
- **Cleanup preview integrity:** `plan_cleanup` fingerprints candidate file contents with SHA-256; `execute_cleanup_plan` must revalidate the fingerprint and size before moving/deleting so same-size changes are rejected.
- **BIOS requirements:** Core firmware names, paths, descriptions, and optional flags come from the matching core `.info` file. Expected MD5s come from the curated `KNOWN_BIOS_MD5` table. Do not assume every requirement has a known checksum. BIOS search is a user-directed external Google query, not an automated download or install flow.
- **Operation history:** `OperationHistory` serializes read-modify-write mutations with a per-index in-process lock to avoid lost updates across concurrent application threads. Keep all history mutations routed through this class.
- **Backup cancellation:** 7-Zip stdout is drained on a reader thread while the backup loop polls for cancellation; avoid returning to blocking stdout reads on the controlling thread.
- **Settings credential links:** These are external browser links only. Never append credentials to URLs, log them, or transmit them when opening token/account pages.
- **Long operations:** Disk scans, network access, conversions, sync, and bulk file operations must run off the GUI thread. Provide progress/status and cooperative cancellation where appropriate. Note that cancellation cannot instantly stop an already-running blocking I/O operation.
- **Credentials:** Do not log GitHub, ScreenScraper, or SteamGridDB secrets. Do not forward API authorization headers to third-party CDN hosts.
- **Literal `&` in UI text:** `NoMnemonicProxyStyle` (`retroarch_companion/ui/style.py`, installed by `apply_app_style`) renders ampersands literally in buttons, menus, tabs, and group boxes. Do not double `&&` in UI strings.

## 5. Development Workflow (`ub-mode`)

- Before changing code, read and follow `.agents/skills/ub-mode/SKILL.md`: First Make it Work → Then Make it Right → Practice. Use TDD where practical, keep changes small, test behavior, and report an action log.
- Run the relevant tests after code changes; run the full suite with the command above when appropriate. Keep tests isolated from real RetroArch data.
- Quality-gate CLIs (`crapper`, `dryer`, `mutator`): use them when installed on `PATH` or in `.venv`; otherwise apply their principles manually (small functions, low duplication, useful behavior tests).
- Do not modify generated runtime data, caches, logs, user config, or unrelated files unless the task requires it.
- Git instructions apply only if `.git` is initialized in this workspace. Do not push unless explicitly requested.
