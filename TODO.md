# TODO — Planned Improvements

## Thumbnail Sources & GitHub Rate-Limit / Abuse Protection

- [x] **Prioritize Official Libretro CDN (`thumbnails.libretro.com`) & Wayback Fallback**:
  - Probe `thumbnails.libretro.com` on startup; fall back automatically to Wayback Machine (`web.archive.org`) / GitHub when unavailable, logging the actual source.
  - Added **Thumbnail Source** selector in *Settings* (`Auto`, `Libretro CDN only`, `Wayback Machine`, `GitHub only`, `Offline packs only`).
- [x] **Gentle GitHub Download Throttling & Caching**:
  - Lowered default `download_workers` for GitHub, added per-request pacing, `HTTP 429`/`403` + `Retry-After` handling, negative `404` cache, and extended repo index cache TTL.
- [x] **GitHub Token Policy for Bulk Downloads**:
  - Without a **GitHub Token**: enforce safe small-batch limits on GitHub fallback with a clear warning and torrent link, while keeping **Import from pack...**, **Libretro CDN**, **Wayback Machine**, and **SteamGridDB** unrestricted.
- [ ] **Offline Packs & Torrent Support (`Import from pack...` / `aria2c`)**:
  - Add optional **`aria2c`**-based selective torrent downloader for `https://github.com/hunterk/libretro_builds/raw/refs/heads/master/libretro-thumbnails.torrent.7z` (extract `.torrent`, let user pick specific platform folders via `--select-file=...`, stream progress, then auto-import downloaded thumbnails).
  - Enhance `Import from pack...` to batch-import directly from extracted torrent folders using multi-stage fuzzy matching against `.lpl` labels.
- [ ] **ScreenScraper / SteamGridDB Auto-Fallback**:
  - Optional automatic fallback to SteamGridDB (or ScreenScraper once API key registration stabilizes) when `libretro-thumbnails` has no match.

## Platform Support

- [ ] **Linux & macOS Verification**: Test full UI, paths, `chdman`, `7z`, and OpenGL shader preview on real Linux and macOS machines.
- [ ] **PSP Verification**: Verify PSP profile paths and overlays on real hardware.
- [ ] **Coming Soon Platforms**: Test and enable `Nintendo Wii`, `Nintendo Wii U`, `Sony PlayStation 2`, `Sony PlayStation 3`, and `Nintendo 3DS` in Device Profiles.

## Shader Preview

- [ ] **Slang (`.slangp`) Preview**: Investigate Vulkan/Slang or SPIRV-Cross preview support on desktop.
- [ ] **Complex Multi-Pass `.glslp`**: Improve compatibility with heavy multi-pass presets (e.g., `crt-royale`, `mega-bezel`) in the built-in OpenGL preview.

## UI & Onboarding

- [x] **Simple / Pro Mode Toggle**:
  - Added top-bar toggle, Settings selector, and First-Run Wizard option between **Simple Mode** and **Pro Mode**.
- [x] **Controls Remap Tab Redesign**:
  - Replaced the legacy modal dialog with a dedicated interactive **Controls** tab featuring 28 physical gamepad diagrams, autoconfig import/updates, 3-level remap hierarchy (`Game > ROM Folder > Core`), `P1–P4` player copying, core-aware device types (Light Gun / Mouse / NeGcon / 3-Button), `.opt` touchscreen/mouse aiming toggle, and unsaved-change protection.

