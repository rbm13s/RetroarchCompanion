<div align="center">

# RetroArch Companion

**Desktop Manager for RetroArch Installations & Game Collections: Thumbnails, Overlays, Shaders, Playlists, Controls, Cheats, BIOS, Themes & Switch MTP**

[![Version](https://img.shields.io/badge/Version-v1.1.1-blue)](https://github.com/rbm13s/RetroarchCompanion/releases)
[![Downloads](https://img.shields.io/github/downloads/rbm13s/RetroarchCompanion/total?style=flat&color=brightgreen)](https://github.com/rbm13s/RetroarchCompanion/releases)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![GUI](https://img.shields.io/badge/GUI-PyQt6-41CD52?logo=qt&logoColor=white)](https://riverbankcomputing.com/software/pyqt/)
[![Shader Preview](https://img.shields.io/badge/GPU_Preview-OpenGL_2.1%2B-5586A4?logo=opengl&logoColor=white)](#5-shaders-tab--presets-hardware-load--gpu-preview)
[![HTTP](https://img.shields.io/badge/HTTP-requests-2CA5E0)](#)
[![Icons](https://img.shields.io/badge/Icons-QtAwesome_%28FA6%29-528DD7)](#)
[![Languages](https://img.shields.io/badge/Languages-8_(EN%20%7C%20RU%20%7C%20ES%20%7C%20PT--BR%20%7C%20ZH--CN%20%7C%20JA%20%7C%20FR%20%7C%20DE)-purple)](#13-settings--credentials)
[![Platform](https://img.shields.io/badge/Platform-Windows_%7C_Linux_%28Untested%29_%7C_macOS_%28Untested%29-0078D6)](#platform-support--testing-status)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

<br/>

**Languages / Языки:**<br/>
**English** •
[Русский](docs/README-ru.md)

</div>

---

## Table of Contents

- [Introduction](#introduction)
- [Core Pillars at a Glance](#core-pillars-at-a-glance)
- [Screenshots & Visual Tour](#screenshots--visual-tour)
- [Functional Documentation](#functional-documentation)
  - [1. First-Run Wizard](#1-first-run-wizard)
  - [2. Main Window & Shared Ergonomics](#2-main-window--shared-ergonomics)
  - [3. Thumbnails Tab](#3-thumbnails-tab)
  - [4. Overlays Tab (GameBezels)](#4-overlays-tab-gamebezels)
  - [5. Shaders Tab — Presets, Hardware Load & GPU Preview](#5-shaders-tab--presets-hardware-load--gpu-preview)
  - [6. Playlists Tab (`*.lpl` Editor)](#6-playlists-tab-lpl-editor)
  - [7. Controls Tab (Interactive Remaps & Autoconfig)](#7-controls-tab-interactive-remaps--autoconfig)
  - [8. Cheats Tab (Multi-Source Catalog & Import)](#8-cheats-tab-multi-source-catalog--import)
  - [9. RetroArch Status Tab — Diagnostics](#9-retroarch-status-tab--diagnostics)
  - [10. Top Toolbar & Tools Menu](#10-top-toolbar--tools-menu)
  - [11. Device Profiles, Deployment & Playlist Migration](#11-device-profiles-deployment--playlist-migration)
  - [12. Nintendo Switch over USB (MTP)](#12-nintendo-switch-over-usb-mtp)
  - [13. Settings & Credentials](#13-settings--credentials)
- [Getting Started](#getting-started)
  - [Requirements](#requirements)
  - [Installation & Launching](#installation--launching)
- [Platform Support & Testing Status](#platform-support--testing-status)
- [Data Safety](#data-safety)
- [Troubleshooting](#troubleshooting)
- [For Developers](#for-developers)
- [License](#license)

---

## Introduction

**RetroArch Companion** is a Python & PyQt6 desktop application for managing RetroArch installations and game collections across PC and handheld/retro consoles.

Instead of hand-editing `.lpl` playlists, hunting down missing boxart, fixing overlay paths for each console, checking BIOS filename casing, or guessing whether a shader will run smoothly on a Nintendo Switch or PS Vita, you can manage everything from one unified workspace — safely, with live previews and a reversible operation history (Undo).

---

## Core Pillars at a Glance

- **Smart Thumbnail Management:** Inspects `Named_Snaps`, `Named_Titles`, and `Named_Boxarts`, routes downloads through `thumbnails.libretro.com` CDN → **Wayback Machine** mirror → GitHub (with built-in rate-limit protection), supports manual matching via **SteamGridDB** and **Google Images**, plus Drag & Drop and offline pack/ZIP import.
- **Overlays (GameBezels):** Integrates with **The Bezel Project** (including custom repo selection & overwrite mode), syncs configs across cores, fixes vertical/horizontal arcade orientations, writes platform-accurate paths for **Switch** (`/retroarch/overlays/...`) and **PS Vita** (`ux0:data/retroarch/overlays/...`), and previews bezels with the game screenshot and active GLSL shader inside.
- **Next-Gen Shader Manager:** Categorizes presets, filters by video-driver compatibility, runs a **static hardware load estimator for Switch / PS Vita / PS Classic**, renders a **real OpenGL GPU preview for `.glslp` presets** (live before applying + maximized Before | After split view + per-profile custom screenshot), and offers 1-click auto-recommendations.
- **Full Playlist Editor (`*.lpl`):** Supports JSON and legacy 6-line formats, ROM folder/archive scanning, **RDB matching**, **1G1R deduplication**, **Arcade multi-filter** (DAT + `catver.ini` + `nplayers.ini`), `.m3u` multi-disc generator, core verification, and bulk path/core replacement.
- **Visual Controls Remapper:** Interactive gamepad diagram for **28+ controllers**, P1–P4 `.rmp` editing, individual D-Pad/stick direction mapping, core controller types (Light Gun, Mouse, NeGcon, etc.), `.opt` aiming mode, and `autoconfig` updater.
- **Multi-Source Cheats Manager:** Playlist-aware `.cht` scanning, batch download from `libretro-database`, Catalog with **DuckStation `chtdb`** and **CWCheat-Database-Plus**, external format import (`.cht`, DuckStation, CWCheat, raw codes), and **GameHacking.org** lookup.
- **Complete RetroArch Toolkit:** BIOS verification from core `.info` files & reference MD5s, Saves & States sync, heavy PNG optimizer, batch **CUE/BIN → CHD** conversion, selective `.7z` backups, quarantine-first cleanup, **Simple / Pro** UI modes, **Auto / Light / Dark** themes, and **8 UI languages**.
- **Device Profiles & Switch MTP:** Switch between setups (PC, PS Classic, Switch, PS Vita, PSP), migrate playlists across platforms, and manage Switch installations over **USB MTP** (Windows only).

---

## Screenshots & Visual Tour

![RetroArch Companion Main Window](docs/screenshots/main-window.png)

<details>
<summary><b>Open Full Screenshot Gallery</b></summary>

| | |
|---|---|
| **First-Run Wizard**<br>![First Run](docs/screenshots/first-run.png) | **Simple Mode & Light Theme**<br>![Light Theme](docs/screenshots/theme-light.png) |
| **Controls (Gamepad Diagram)**<br>![Controls](docs/screenshots/controls.png) | **Cheats & Multi-Source Catalog**<br>![Cheats](docs/screenshots/cheats.png) |
| **Overlays (GameBezels)**<br>![Overlays](docs/screenshots/overlays.png) | **Shaders & Preset Inspector**<br>![Shaders](docs/screenshots/shaders.png) |
| **Maximized GPU Shader Preview**<br>![Shader Preview](docs/screenshots/shader-preview.png) | **Playlist Manager**<br>![Playlists](docs/screenshots/playlists.png) |
| **RetroArch Status Diagnostics**<br>![Status](docs/screenshots/status.png) | **Device Profiles**<br>![Profiles](docs/screenshots/profiles.png) |

</details>

---

## Functional Documentation

### 1. First-Run Wizard

When launched for the first time (with no `retroarch_dir` configured), a setup wizard opens:

![First-Run Wizard](docs/screenshots/first-run.png)

1. **Interface Language** — Auto-detects system locale (`Auto`, `English`, `Русский`, `Español`, `Português (Brasil)`, `简体中文`, `日本語`, `Français`, `Deutsch`) with live switching.
2. **UI Mode** — Choose **Simple** (recommended for beginners; default for fresh installs) or **Pro** (all advanced tabs and tools).
3. **RetroArch Folder** — Probes standard RetroArch paths on Windows, Linux, and macOS, or lets you browse manually.
4. **Device** — Optionally select which device this installation belongs to (`Windows / Linux PC`, `Nintendo Switch`, `PS Classic`, `PS Vita`, `PSP`, `Custom`) and enter a profile name to create and activate it immediately with the right ROM/core path presets.

---

### 2. Main Window & Shared Ergonomics

- The window title displays the app name and version (`RetroArch Companion v1.1.1`), and the top bar shows the **detected RetroArch version** badge next to the folder path.
- **Top Toolbar:** Active **Profile** selector, **RetroArch folder** indicator & **Browse...**, **MTP (Pull / Push)** button (for MTP profiles), **Refresh**, **Settings**, **Cleanup & Repair** (Pro), **Check BIOS**, **Tools** menu (including **Backup (7z)**), **Simple / Pro** mode toggle, and the **`?` (About)** button (MIT license, GitHub link, and background release update check).
- **Tables & Dropdowns:** Every table supports click-to-sort headers and Excel-style resizable columns; every dropdown (`SearchableComboBox`) supports instant substring filtering.
- **Non-blocking Operations:** Indexing, downloads, scans, conversions, and sync run on background threads with progress bars and cooperative cancellation.

---

### 3. Thumbnails Tab

Manage local playlist artwork (`Named_Snaps`, `Named_Titles`, `Named_Boxarts`):

![Main Window — Thumbnails Tab](docs/screenshots/main-window.png)

- **Playlist Inspection:** Displays availability of all 3 artwork types per game, status filters (all / missing / partial), and live search.
- **Batch Downloads:** `Download missing (playlist)` / `Download missing (all playlists)` with multi-threaded downloads from `libretro-thumbnails`. Downloaded files are always saved as `<sanitized_playlist_label>.png` as required by RetroArch.
- **Multi-Stage Matching:** Uses playlist labels, ROM filenames, useful parent folder names, regions, variants, and fuzzy similarity (configurable threshold).
- **Manual Matching (`Match manually...`):** Search across `libretro-thumbnails` (including cross-repository lookup), **SteamGridDB**, or click **Search online** (opens Google Images when databases have no match).
- **Offline Packs & Drag & Drop:** Import thumbnails from local folders/ZIP archives (`Import from pack...`) or drop image files directly onto preview slots.
- **Disk Usage & Reports:** Inspect thumbnail disk usage (**Disk usage...**) and export missing/unmatched reports (**Missing Report**) to CSV/TXT.

> **Why Batch Downloading Thumbnails from GitHub Is Not Recommended (and Built-In Limits):**
> - **Source Routing (`Auto`):** By default, thumbnails are downloaded from **`thumbnails.libretro.com` CDN** first, then automatically fall back to the **`web.archive.org` (Wayback Machine)** mirror (unlimited), and only use **`raw.githubusercontent.com`** as a last-resort fallback.
> - **Why not GitHub for bulk downloads:** GitHub is a code hosting platform, not a bulk media CDN. Downloading hundreds or thousands of PNGs directly from GitHub triggers aggressive rate limiting (`HTTP 403 / 429`) and temporary IP blocks. Additionally, the GitHub REST API used for repository/tree indexing is limited to **60 requests/hour** without a token (5,000/hour with a token).
> - **Built-in 40-file batch cap:** Whenever a batch download falls back to GitHub (or when **Only GitHub** is selected in Settings) **without a GitHub Token**, the app enforces a strict limit of **40 files per batch** (`MAX_UNAUTHENTICATED_GITHUB_FILES = 40`) to protect the upstream `libretro-thumbnails` GitHub repositories from excessive traffic and throttling/bans.
> - **Recommended alternatives:** Keep **Auto** (which uses `thumbnails.libretro.com` or the **Wayback Machine** mirror without the 40-file cap), or download the official **`libretro-thumbnails.torrent.7z`** offline pack and import it locally via **Import from pack...**.

| Manual Matching | Thumbnail Disk Usage |
|---|---|
| ![Match Manually](docs/screenshots/match-manually.png) | ![Disk Usage Screenshots](docs/screenshots/disk-usage-screenshots.png) |

---

### 4. Overlays Tab (GameBezels)

Manage per-game and per-core bezels:

![Overlays Tab](docs/screenshots/overlays.png)

- **Config Inspection:** Matches playlist games against `.cfg` files in `config/<Core>/` and verifies referenced PNGs.
- **The Bezel Project:** Search and download game or system bezels in `Theme` or `System Art` modes, or apply platform-wide bezels.
- **Arcade & Orientation Tools:** Bulk-apply a default horizontal arcade overlay (`MAME-Horizontal`) across arcade cores/folders, and run **Fix vertical overlays** for vertical games.
- **Cross-Core Sync & Renaming:** **Sync across cores** copies configs across cores for the same system; rename unused `.cfg` files cleanly; optional **Use legacy config names** for PS Classic.
- **Platform-Accurate Paths & Auto-Enable:** Automatically writes `input_overlay_enable = "true"` and formats overlay paths per target platform (Switch: `/retroarch/overlays/...`, PS Vita: `ux0:data/retroarch/overlays/...`, others: `:/overlays/...`).
- **Live Composite Preview:** **Show screenshot in overlay** places the game's screenshot inside the bezel cutout; **Show shader** next to it runs the core's (or global) active GLSL shader on that screenshot in real time.

![Overlay Disk Usage](docs/screenshots/disk-usage-overlays.png)

---

### 5. Shaders Tab — Presets, Hardware Load & GPU Preview

![Shaders Tab](docs/screenshots/shaders.png)

- **Global Controls & Filtering:** Displays the active `video_driver` and compatible format (`.glslp` / `.slangp` / `.cgp`), global enable toggle, category filter (`CRT`, `Handheld LCD`, `Sharp`, `Smoothing`, `Scanlines`, `Other`), and **Driver-compatible only** filter.
- **1-Click Auto-Recommend (`Auto-Recommend...`):** Scans all cores and proposes suitable presets (CRT for 2D consoles/arcades, LCD grid for handhelds, sharp scaling or off for 3D cores). Defaults to lightweight presets on Switch / PS Classic / Vita.
- **Per-Core Table (Left):** Human-readable statuses (`✓ Enabled`, `✗ Disabled`, `↳ Global`), broken reference warnings (`⚠`), effect type badge, and **multi-select** for batch enable, disable, preset assignment, reset, or deletion. Double-click any row to open the raw text editor.
- **Preset Inspector (Right):**
  - Works both for applied shaders and **before applying** (immediately upon selecting any preset in a dropdown).
  - **Static Hardware Load Estimator:** Parses pass code (texture fetches, loops, `float_framebuffer`, `viewport` passes, 3D core weight) and estimates feasibility for **Switch 720p / 1080p**, **PS Vita 544p**, and **PS Classic 720p**. *(Static heuristic estimate, not a live console FPS benchmark.)*
  - **Integrity Check:** Lists every `shader0..N`, `#reference`, and LUT texture with disk verification (`✓` / `✗ missing`).
  - **Inline Parameter Editor:** Edit numeric shader parameters directly in the Inspector with live preview updates.
  - **Real OpenGL GPU Preview:** Compiles and renders `.glslp` presets on the GPU. Choose a **custom screenshot from disk** (saved per device profile) or toggle between built-in test scenes (2D Console / Handheld). Click the preview image to open a **maximized window** with a **Before | After** split comparison.

![Maximized GPU Shader Preview](docs/screenshots/shader-preview.png)

> **Shader Preview Limitations / Untested & TODO:**
> - **`.slangp`** (Vulkan/Slang) and **`.cgp`** (PS Vita Cg) presets cannot be GPU-rendered on PC (**TODO**; an explanatory notice is shown, while hardware load estimation and integrity checks still work).
> - Very complex multi-pass `.glslp` presets (e.g. `crt-royale`, `mega-bezel`) may fail to compile in the built-in OpenGL 2.1 preview (**Untested** across the entire libretro-shaders catalog).

---

### 6. Playlists Tab (`*.lpl` Editor)

![Playlists Tab](docs/screenshots/playlists.png)

- **JSON & Legacy 6-Line Support:** Full read/write support plus a live playlist health bar (game count, duplicates, broken cores, missing ROMs).
- **Editing:** Create playlists, add ROMs (`Add ROM...`), edit metadata, reorder, sort, deduplicate, sync thumbnail renames, and discard unsaved edits (`Discard changes`).
- **Folder & Archive Scanning (`Scan folder...`):** Automatically discovers ROMs and `.zip`/`.7z` contents.
- **Bulk Operations:** `Replace ROM path...`, bulk core assignment, core verification, and `Excluded...` list management.
- **RDB Matching (`Match with RDB...`):** Matches playlist entries against official RetroArch `.rdb` databases and updates `db_name`.
- **Arcade Multi-Filter (`Arcade filter...`):** Filters arcade playlists using MAME/FBNeo DAT files, `catver.ini`, `nplayers.ini`, and clone/working status.
- **1G1R Deduplication (`1G1R...`):** Keeps a single best version per game by region and revision priority.
- **`.m3u` Generator (`M3U (discs)...`):** Generates `.m3u` playlists for multi-disc games and updates `.lpl` entries.

| Core Verification | Match with RDB |
|---|---|
| ![Core Verification](docs/screenshots/playlist-core-verification.png) | ![Match with RDB](docs/screenshots/match-with-rdb.png) |
| **Arcade Multi-Filter** | **1G1R Deduplication** |
| ![Arcade Filter](docs/screenshots/playlists-arcade-filter.png) | ![1G1R](docs/screenshots/playlist-1g1r.png) |

---

### 7. Controls Tab (Interactive Remaps & Autoconfig)

![Controls Tab](docs/screenshots/controls.png)

- **Visual Gamepad Diagram:** Interactive schematic supporting **28+ controller layouts** (PlayStation, Xbox, Nintendo Switch, Wii U Pro, N64, GameCube, Genesis/Mega Drive 3 & 6-button, Saturn, Dreamcast, PSP, PS Vita, Arcade Stick, Generic RetroPad, etc.).
- **Platform & Per-Game `.rmp` Editing:** Edit platform-wide core remaps or individual game overrides for **Players P1–P4**, with individual D-Pad and analog stick direction remapping, port mapping, Stick-to-D-Pad, and quick player presets/copy.
- **Core Controller Types & Aiming:** Select core-specific device types (Digital, Analog, Mouse, Light Gun / GunCon / Super Scope / Zapper / Justifier, NeGcon, etc.) and configure lightgun aiming in `.opt` (PC Mouse vs. Switch/Vita Touchscreen).
- **Autoconfig Integration:** Automatically detects your connected gamepad from `autoconfig/`, remembers your selected gamepad per device profile, and updates `libretro/retroarch-joypad-autoconfig` profiles in 1 click.

---

### 8. Cheats Tab (Multi-Source Catalog & Import)

![Cheats Tab](docs/screenshots/cheats.png)

- **Playlist-Aware Cheat Management:** Scans `cheats/<System>/` for every game in the selected playlist, supports in-file cheat search, bulk **Enable all / Disable all**, adding/removing custom codes (Pro), and **Download cheats (playlist)** with progress and cancellation.
- **Multi-Source Cheat Catalog:** Browse and download from **`libretro-database`**, **`duckstation/chtdb`** (PS1, with optional experimental patches), and **`CWCheat-Database-Plus`** (PSP) — with fuzzy title search and a direct **GameHacking.org ↗** lookup when nothing matches.
- **External Format Importer & Drag & Drop (Pro):** Import `.cht` (RetroArch / GameHacking.org export), DuckStation `.cht` (automatic GameShark conversion), CWCheat `.db`/`.ini`, or pasted GameShark / Action Replay / Game Genie codes with deduplicating merge or replace.

---

### 9. RetroArch Status Tab — Diagnostics

![RetroArch Status Tab](docs/screenshots/status.png)

Unified health dashboard checking directory structure, playlist integrity, installed cores, thumbnail/overlay/shader coverage, and required BIOS files — with exportable diagnostic reports.

---

### 10. Top Toolbar & Tools Menu

| Tool | Description | Screenshot |
|---|---|---|
| **Check BIOS** | Parses firmware requirements from installed `info/*.info` files, checks `system/`, fixes filename casing, verifies MD5s against `KNOWN_BIOS_MD5`, imports from folders, and opens a Google search for missing files (never auto-downloads BIOS). | ![Check BIOS](docs/screenshots/check-bios.png) |
| **Backup (7z)** | Selective backup (playlists, configs, saves, thumbnails, etc.) to `.7z` with progress, non-blocking cancellation, and restore. Requires 7-Zip. | ![Backup and Restore](docs/screenshots/backup_and_restore.png) |
| **Cleanup & Repair** | Finds orphaned thumbnails/overlays with SHA-256 verification before moving to `quarantine/` (safe, non-destructive) and repairs broken core paths in playlists. | ![Cleanup and Repair](docs/screenshots/cleanup.png) |
| **RetroArch Config** | Basic `retroarch.cfg` editor (currently covers only a limited subset of settings; planned for expansion). | ![RetroArch Config](docs/screenshots/retroarch-config-editor.png) |
| **Saves & Sync** | Compare `saves/` and `states/` between two RetroArch installations and sync with automatic pre-overwrite backups. | ![Saves and States](docs/screenshots/savestate-manager.png) |
| **Storage Optimizer** | Scan and optimize heavy PNG thumbnails; batch-convert **CUE/BIN → CHD** via `chdman` (source files are only deleted after successful conversion and playlist updates, if selected). | — |
| **Operation History** | View recorded file mutations with reversible **Undo** support. | ![Operation History](docs/screenshots/operation-history.png) |

---

### 11. Device Profiles, Deployment & Playlist Migration

![Device Profiles](docs/screenshots/profiles.png)

- **Profile Management:** Maintain separate profiles for PC, PS Classic, Nintendo Switch (microSD or MTP), PS Vita, and PSP — each with its own paths and saved shader preview screenshot.
- **Playlist Migration:** Convert ROM path prefixes and core extensions between platforms with a verification preview.
- **Deploy to device...:** Guided wizard for deploying playlists, configs, thumbnails, and overlays to a target device.
- **Nintendo Wii, Nintendo Wii U, PS2, PS3, Nintendo 3DS** are marked `(Coming Soon)` and temporarily disabled until verified on real hardware (**Untested / TODO**).

---

### 12. Nintendo Switch over USB (MTP)

> ⚠️ **Windows only** (`Shell.Application` COM). Direct **microSD** mode is significantly faster and recommended whenever possible.

1. On your Switch, launch **DBI → MTP Responder** and connect via USB.
2. Create a **Nintendo Switch** profile, select **USB MTP (Slow, recommended to use Micro SD)**, click **Search**, and pick the device/storage (`retroarch`).
3. The app maintains a local mirror under `cache/mtp_mirror/<profile>/`. Use **MTP (Pull / Push)** on the top bar to pull or push categories (`playlists`, `config`, `info`, `database`, `thumbnails`, `overlays`, `shaders`, `cheats`, `remaps`, `saves`, `states`).
4. ROM filenames are indexed from MTP without copying ROM files themselves; **CUE/BIN → CHD** conversion downloads only the needed disc images to cache, converts them, and pushes the resulting `.chd`.
5. When closing the app or switching away from an MTP profile, unpushed changes are detected and you are prompted to **Push** and optionally clear the MTP cache.

> **Limitation:** `Scan folder...` is disabled in MTP mode because direct filesystem access is unavailable.

---

### 13. Settings & Credentials

![Settings](docs/screenshots/settings.png)

- Configure **UI language** (`Auto`, `English`, `Русский`, `Español`, `Português (Brasil)`, `简体中文`, `日本語`, `Français`, `Deutsch`), **UI mode** (`Simple` / `Pro`), **Color theme** (`Auto (system)` / `Light` / `Dark`), fuzzy match threshold, download concurrency, **Thumbnail source** (`Auto`, `Libretro CDN`, `Web Archive`, `GitHub`, `Offline`), `chdman` path, and arcade DAT path.
- **Credentials:** Optional **GitHub Token** (raises GitHub API rate limit from 60 to 5000 requests/hour and lifts the 40-file unauthenticated GitHub thumbnail batch cap) and **SteamGridDB** API key. External links open official token/account pages in your browser; credentials are stored locally in `config.json` and never logged or sent to third-party CDNs.
- **Repo Overrides (`repo_overrides`):** Map custom playlist names to `libretro-thumbnails` repositories (empty by default).
- **Cache Management:** Inspect and clear local metadata caches (`cache/`).

---

## Getting Started

### Requirements

- **Python:** 3.10 or newer *(developed and tested on Python 3.15.2)*
- **Python packages:** `PyQt6>=6.7`, `requests>=2.31`, `qtawesome>=1.3`
- **Optional:**
  - `7z` (7-Zip) — for `.7z` backup & restore;
  - `chdman` (from MAME) — for CUE/BIN → CHD conversion;
  - **OpenGL 2.1+** — for real GPU `.glslp` shader previews.

### Installation & Launching

#### Option 1: Release Archive (Recommended — Windows)

1. Install **Python 3.10 or newer** from [python.org/downloads](https://www.python.org/downloads/) (make sure to check **"Add Python to PATH"** during installation).
2. Download the latest `RetroArchCompanion-v*.zip` from [GitHub Releases](https://github.com/rbm13s/RetroarchCompanion/releases) and extract it to any folder.
3. Double-click **`run.bat`**.
   - On the first launch, `run.bat` automatically creates `.venv`, installs the required packages from `requirements.txt`, and starts the app.
   - On subsequent launches, it starts immediately via `.venv\Scripts\pythonw.exe` without a console window.

#### Option 2: From Source (Git / Linux / macOS)

**Windows (PowerShell):**

```powershell
git clone https://github.com/rbm13s/RetroarchCompanion
cd RetroarchCompanion
.\run.bat
```

**Linux / macOS:** *(Untested — cross-platform paths are implemented, not yet verified on real Linux/macOS machines)*

```bash
git clone https://github.com/rbm13s/RetroarchCompanion
cd RetroarchCompanion
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python main.py
```

> On Linux, PyQt6 may require system Qt/XCB libraries (for example `libxcb-cursor0` on Debian/Ubuntu).

---

## Platform Support & Testing Status

| Platform | Status | Notes |
|---|---|---|
| **Windows 10 / 11** | ✅ Tested | Primary development platform; full feature set including Switch MTP |
| **Nintendo Switch** | ✅ Tested | Direct microSD & USB MTP (DBI); `/retroarch/overlays/...` paths |
| **PlayStation Classic** | ✅ Tested | Retroboot / `km_*` support and internal `AutoBleem.lpl` fallback |
| **PS Vita** | ✅ Tested | `ux0:data/retroarch/...` paths and `.cgp` shader presets |
| **PSP** | ⚠️ Untested | Profile preset available (`ms0:/...`); not yet verified on real hardware |
| **Linux** | ⚠️ Untested (TODO) | Cross-platform paths ready; needs real-machine testing; MTP unavailable |
| **macOS** | ⚠️ Untested (TODO) | Cross-platform paths ready; needs real-machine testing; MTP unavailable |
| **Wii / Wii U / PS2 / PS3 / 3DS** | 🚧 Coming Soon (TODO) | Draft presets disabled in UI until verified on real hardware |

---

## Data Safety

> ⚠️ **Disclaimer (Use at Your Own Risk):** RetroArch Companion is provided **"AS IS"** without warranty of any kind (see [MIT License](LICENSE)). Always **create a backup** (for example using the built-in **Backup (7z)** tool) before modifying your RetroArch playlists, configs, saves, or overlays. The author is not responsible for any data loss or broken configurations.

- **Path Containment:** Playlist paths, archive member names, and config references are treated as untrusted input and validated before any write, move, or delete.
- **Quarantine-First Cleanup:** Cleanup moves files to `quarantine/` by default and re-validates size + SHA-256 fingerprints before acting.
- **Atomic Writes & Undo:** Configs, playlists, and presets are written atomically; mutations are tracked in `OperationHistory` for Undo.
- **Credential Hygiene:** GitHub, ScreenScraper, and SteamGridDB secrets are never logged, appended to URLs, or forwarded to CDNs.

---

## Troubleshooting

- **GitHub API Rate Limit (60 req/hr unauthenticated):** Repository indexes are cached in `cache/repos/`. Add a **GitHub Token** in *Settings* to raise the limit to 5000/hr. PNG downloads use `raw.githubusercontent.com` without consuming API quota.
- **Custom playlist name not matching thumbnails:** Add `<Playlist> → <GitHub Repo>` under *Settings → Repo Overrides*.
- **Shader GPU preview unavailable:** Ensure your GPU driver supports OpenGL 2.1+. `.slangp` and `.cgp` formats are not rendered on PC.
- **Overlays not showing on Switch / PS Vita:** Make sure the active profile matches your console so `.cfg` files use `/retroarch/overlays/...` or `ux0:data/retroarch/overlays/...`.
- **Switch not detected over MTP:** Ensure **DBI → MTP Responder** is running on the Switch, you are on Windows with a data-capable USB cable, and click *Search* in Device Profiles.
- **Logs:** `logs/retroarch_companion.log`.

---

## For Developers

```powershell
# Run full unit & headless UI test suite
.\.venv\Scripts\python.exe -m pytest -v tests

# Headless UI smoke test
$env:QT_QPA_PLATFORM="offscreen"
.\.venv\Scripts\python.exe -c "import sys; from PyQt6.QtWidgets import QApplication; from retroarch_companion.ui.main_window import MainWindow; app = QApplication(sys.argv); w = MainWindow(); w.close()"
```

See [AGENTS.md](AGENTS.md) for architecture and domain rules. All UI strings use Russian as the source language via `tr("...")` and must have duplicate-free English translations in [i18n_en.py](retroarch_companion/i18n_en.py).

---

## Development & AI Assistance

This project was developed by the author with AI-assisted coding and testing (using **Google Antigravity** with **Gemini** models) for architecture prototyping, PyQt6 UI implementation, refactoring, and automated `pytest` coverage. All features, edge cases, and RetroArch device integrations were reviewed and verified manually on real setups.

## License

Licensed under the [MIT License](LICENSE).

Controller illustrations (`assets/controllers/*.png`) and button prompt icons (`assets/prompts/**/*.svg`) are sourced from [AL2009man/Gamepad-Asset-Pack](https://github.com/AL2009man/Gamepad-Asset-Pack) and [AL2009man/Gamepad-Prompt-Asset-Pack](https://github.com/AL2009man/Gamepad-Prompt-Asset-Pack) under the MIT License ([controllers](assets/controllers/LICENSE-Gamepad-Asset-Pack.txt), [prompts](assets/prompts/LICENSE-Gamepad-Prompt-Asset-Pack.txt)). Retro console controller SVGs (`assets/controllers/retro/*.svg`) include skins from [frolovlife/gamepadviewer-skins](https://github.com/frolovlife/gamepadviewer-skins) under [MPL-2.0](assets/controllers/retro/LICENSE-gamepadviewer-skins-MPL2.txt) and [zzattack/munia](https://github.com/zzattack/munia) (`n64.svg`, `gamecube.svg`) under [MIT](assets/controllers/retro/LICENSE-munia-MIT.txt). `assets/controllers/wiiu_pro.png` is sourced from Wikimedia Commons (Public Domain).
