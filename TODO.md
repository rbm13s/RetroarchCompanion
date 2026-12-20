# TODO — Planned Improvements

## Thumbnail Sources & GitHub Rate-Limit / Abuse Protection

- [ ] **Prioritize Official Libretro CDN (`thumbnails.libretro.com`)**:
  - Probe `thumbnails.libretro.com` first with a short health-check timeout; automatically fall back to configured mirrors / GitHub only when unavailable.
  - Add a **Thumbnail Source** selector in *Settings*: `Auto (Libretro CDN → Fallback)`, `Libretro CDN only`, `ScreenScraper / SteamGridDB only`, `Offline packs only`.
- [ ] **Gentle GitHub Download Throttling & Caching**:
  - Lower default `download_workers` for `raw.githubusercontent.com` to `1–2` and add per-request pacing (token bucket / delay).
  - Respect `HTTP 429` / `403` + `Retry-After` by pausing/stopping the entire batch cleanly instead of retrying aggressively.
  - Add a negative cache (session/24h) for `404` responses to avoid repeated lookups for missing artwork.
  - Increase `cache/repos/` index TTL (e.g. 14–30 days with manual refresh) to minimize `api.github.com` tree calls.
- [ ] **GitHub Token Policy for Bulk Downloads**:
  - Without a **GitHub Token**: allow only single-game (`Match manually...`) and small-batch downloads (e.g. up to 30–50 files, 1 worker with pacing), while keeping **Import from pack...**, **Libretro CDN** (when online), **ScreenScraper**, and **SteamGridDB** unrestricted.
  - For bulk playlist downloads (`Download missing (playlist / all)`) via GitHub: require a user-provided **GitHub Token** (or prompt to use an offline pack / torrent instead).
- [ ] **Offline Packs & Torrent Support (`Import from pack...` / `aria2c`)**:
  - Add optional **`aria2c`**-based selective torrent downloader for `https://github.com/hunterk/libretro_builds/raw/refs/heads/master/libretro-thumbnails.torrent.7z` (extract `.torrent`, let user pick specific platform folders via `--select-file=...`, stream progress, then auto-import downloaded thumbnails).
  - Warn before large bulk downloads (`Download missing (all playlists)`) and suggest official thumbnail packs / torrents / Archive.org mirrors for full romsets.
  - Enhance `Import from pack...` to batch-import directly from extracted torrent folders using multi-stage fuzzy matching against `.lpl` labels.
- [ ] **ScreenScraper / SteamGridDB Auto-Fallback**:
  - Optional automatic fallback to ScreenScraper or SteamGridDB when `libretro-thumbnails` has no match (if user credentials are configured).

## Platform Support

- [ ] **Linux & macOS Verification**: Test full UI, paths, `chdman`, `7z`, and OpenGL shader preview on real Linux and macOS machines.
- [ ] **PSP Verification**: Verify PSP profile paths and overlays on real hardware.
- [ ] **Coming Soon Platforms**: Test and enable `Nintendo Wii`, `Nintendo Wii U`, `Sony PlayStation 2`, `Sony PlayStation 3`, and `Nintendo 3DS` in Device Profiles.

## Shader Preview

- [ ] **Slang (`.slangp`) Preview**: Investigate Vulkan/Slang or SPIRV-Cross preview support on desktop.
- [ ] **Complex Multi-Pass `.glslp`**: Improve compatibility with heavy multi-pass presets (e.g., `crt-royale`, `mega-bezel`) in the built-in OpenGL preview.

## UI & Onboarding

- [ ] **Simple / Pro Mode Toggle**:
  - Add a mode switch (e.g., in the top bar / Settings / First-Run Wizard) between **Simple Mode** (streamlined UI hiding advanced/technical tools like raw config/shader text editors, 1G1R, arcade DAT filters, RDB matching, remap/cheat editors, storage optimizer) and **Pro Mode** (full feature set).
- [ ] **Controls Remap Tab Redesign**:
  - Move **Controls Remap** out of the modal dialog into its own dedicated main window tab and overhaul the interface to make viewing, editing, copying, and managing `.rmp` files much more intuitive and usable.

