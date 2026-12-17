"""Conservative orphan file cleanup and broken playlist core detection/repair."""

from __future__ import annotations

import json
import hashlib
import os
import posixpath
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .i18n import tr
from .libretro_client import write_bytes_atomic
from .matcher import split_archive_rom_path
from .models import THUMB_TYPES, PlaylistInfo
from .overlay_manager import (
    CORE_CONFIG_EXCLUDES,
    INTERNAL_CONFIG_DIRS,
    _OVERLAY_SUBPATH_RE,
    collect_sync_target_core_dirs,
    detect_content_dir_name,
    detect_core_dir_for_game,
    detect_core_dir_for_playlist,
    extract_rom_dir_name,
    extract_rom_stem,
    list_config_core_dirs,
    parse_input_overlay,
    parse_overlay_png_path,
    resolve_overlays_dir,
    resolve_retroarch_ref,
)

_OVERLAY_ANY_RE = re.compile(
    r'^\s*overlay\d+_overlay\s*=\s*"?([^"\r\n]+)"?',
    re.IGNORECASE | re.MULTILINE,
)

_PROTECTED_SYSTEM_BEZEL_STEMS: frozenset[str] = frozenset(
    {
        "sony-playstation",
        "dreamcast",
        "atari-2600",
        "atari-5200",
        "atari-7800",
        "atari-jaguar",
        "atari-lynx",
        "mame-horizontal",
        "mame-vertical",
        "nintendo-64",
        "nintendo-entertainment-system",
        "super-nintendo-entertainment-system",
        "nintendo-game-boy",
        "nintendo-game-boy-color",
        "nintendo-game-boy-advance",
        "sega-mega-drive",
        "sega-master-system",
        "sega-game-gear",
        "sega-cd",
        "sega-32x",
        "naomi",
        "psp",
        "fbneo",
        "arcade",
        "pc-engine",
        "nds",
        "gamecube",
        "ps2",
        "lowresnx",
        "lowres_nx",
    }
)

_CORE_FILE_EXTS: tuple[str, ...] = (
    ".so",
    ".dll",
    ".nro",
    ".dylib",
    ".self",
    ".rpx",
    ".elf",
    ".pbp",
    ".cia",
    ".3dsx",
)


@dataclass(slots=True)
class OrphanFileEntry:
    """Single unused file candidate for safe quarantine or deletion."""

    category: str  # "thumbnails" | "overlay_configs" | "game_bezels"
    rel_path: str
    abs_path: Path
    size_bytes: int
    reason: str


@dataclass(frozen=True, slots=True)
class CleanupAction:
    """Planned move or deletion shown to the user before cleanup runs."""

    entry: OrphanFileEntry
    size_bytes: int
    destination_path: Path | None
    issue: str = ""
    content_sha256: str = ""


@dataclass(slots=True)
class BrokenPlaylistCore:
    """Missing core binary referenced by a RetroArch JSON .lpl playlist."""

    playlist_name: str
    playlist_path: Path
    missing_core_path: str
    missing_core_name: str
    affected_items: int
    is_default_core: bool


def _rel_posix(path: Path, root_resolved: Path) -> str:
    try:
        return path.resolve().relative_to(root_resolved).as_posix()
    except ValueError:
        return path.name


def _is_cancelled(cancel_cb: Callable[[], bool] | None) -> bool:
    return bool(cancel_cb is not None and cancel_cb())


def _report_progress(
    progress_cb: Callable[[int, int, str], None] | None,
    done: int,
    total: int,
    detail: str,
) -> None:
    if progress_cb is not None:
        progress_cb(done, max(1, total), detail)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_orphan_thumbnails(
    retroarch_dir: Path,
    playlists: list[PlaylistInfo],
    *,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> list[OrphanFileEntry]:
    """Find PNG thumbnails in loaded playlists whose stem matches no game in that playlist."""
    ra_dir = Path(retroarch_dir)
    ra_resolved = ra_dir.resolve()
    thumbs_root = ra_dir / "thumbnails"
    if not thumbs_root.is_dir():
        return []

    orphans: list[OrphanFileEntry] = []
    total = max(1, len(playlists))
    for idx, pl in enumerate(playlists, start=1):
        if _is_cancelled(cancel_cb):
            return []
        _report_progress(progress_cb, idx, total, pl.name)
        pl_dir = thumbs_root / pl.name
        if not pl_dir.is_dir():
            continue
        valid_stems = {g.sanitized_name.casefold() for g in pl.games}
        for thumb_type in THUMB_TYPES:
            if _is_cancelled(cancel_cb):
                return []
            folder = pl_dir / thumb_type
            if not folder.is_dir():
                continue
            try:
                with os.scandir(folder) as it:
                    for entry in it:
                        if _is_cancelled(cancel_cb):
                            return []
                        if not entry.is_file() or not entry.name.lower().endswith(".png"):
                            continue
                        stem = entry.name[:-4]
                        if stem.casefold() in valid_stems:
                            continue
                        try:
                            size = entry.stat().st_size
                        except OSError:
                            size = 0
                        p = Path(entry.path)
                        orphans.append(
                            OrphanFileEntry(
                                category="thumbnails",
                                rel_path=_rel_posix(p, ra_resolved),
                                abs_path=p,
                                size_bytes=size,
                                reason=tr("Нет игры в плейлисте «{name}»", name=pl.name),
                            )
                        )
            except OSError:
                continue

    orphans.sort(key=lambda e: e.rel_path.casefold())
    return orphans


def find_orphan_overlay_configs(
    retroarch_dir: Path,
    playlists: list[PlaylistInfo],
    *,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> list[OrphanFileEntry]:
    """Find per-game overlay .cfg files in config/<Core>/ not matching any ROM in loaded playlists."""
    ra_dir = Path(retroarch_dir)
    ra_resolved = ra_dir.resolve()
    existing_cf = {d.casefold(): d for d in list_config_core_dirs(ra_dir)}
    info_cache: dict[str, str] = {}
    core_to_protected: dict[str, tuple[str, set[str]]] = {}

    def ensure_core_bucket(c_dir: str) -> set[str]:
        c_cf = c_dir.casefold()
        if c_cf not in core_to_protected:
            protected = set(CORE_CONFIG_EXCLUDES) | {
                c_cf,
                "retroarch",
                "retroarch-core-options",
            }
            core_to_protected[c_cf] = (c_dir, protected)
        return core_to_protected[c_cf][1]

    pl_core_buckets: list[tuple[set[str], set[str]]] = []

    for pl in playlists:
        if _is_cancelled(cancel_cb):
            return []
        if pl.name.casefold() == "applications":
            continue
        pl_core_dir = detect_core_dir_for_playlist(ra_dir, pl)
        pl_protected = ensure_core_bucket(pl_core_dir)
        pl_cores: set[str] = {pl_core_dir.casefold()}
        pl_stems: set[str] = set()

        content_dir = detect_content_dir_name(pl)
        if content_dir:
            pl_protected.add(content_dir.casefold())
            pl_stems.add(content_dir.casefold())
        for g in pl.games:
            if _is_cancelled(cancel_cb):
                return []
            g_core = detect_core_dir_for_game(
                ra_dir,
                pl,
                g,
                pl_core_dir,
                existing_cf=existing_cf,
                info_cache=info_cache,
                playlist_default_core_dir=pl_core_dir,
            )
            pl_cores.add(g_core.casefold())
            g_protected = ensure_core_bucket(g_core)
            if content_dir:
                g_protected.add(content_dir.casefold())
            # Protect inner ROM stem, outer archive stem, sanitized label, and parent dir override
            rom_stem = extract_rom_stem(g.path)
            if rom_stem:
                g_protected.add(rom_stem.casefold())
                pl_stems.add(rom_stem.casefold())
            outer_path, _inner = split_archive_rom_path(g.path)
            if outer_path:
                outer_stem = posixpath.splitext(
                    posixpath.basename(outer_path.replace("\\", "/"))
                )[0].strip()
                if outer_stem:
                    g_protected.add(outer_stem.casefold())
                    pl_stems.add(outer_stem.casefold())
            if g.sanitized_name:
                g_protected.add(g.sanitized_name.casefold())
                pl_stems.add(g.sanitized_name.casefold())
            parent_dir = extract_rom_dir_name(g.path)
            if parent_dir:
                g_protected.add(parent_dir.casefold())
                pl_stems.add(parent_dir.casefold())
        pl_target_cores = {c.casefold() for c in collect_sync_target_core_dirs(ra_dir, pl)}
        pl_core_buckets.append((pl_cores | pl_target_cores, pl_stems))

    # Protect per-game overlays duplicated across multiple cores of the same playlist
    for pl_cores, pl_stems in pl_core_buckets:
        if len(pl_cores) > 1 and pl_stems:
            for c_cf in pl_cores:
                bucket = core_to_protected.get(c_cf)
                if bucket is not None:
                    bucket[1].update(pl_stems)

    orphans: list[OrphanFileEntry] = []
    core_items = list(core_to_protected.values())
    total = max(1, len(core_items))
    for idx, (core_dir, protected) in enumerate(core_items, start=1):
        if _is_cancelled(cancel_cb):
            return []
        _report_progress(progress_cb, idx, total, core_dir)
        cfg_folder = ra_dir / "config" / core_dir
        if not cfg_folder.is_dir():
            continue
        try:
            with os.scandir(cfg_folder) as it:
                for entry in it:
                    if _is_cancelled(cancel_cb):
                        return []
                    if not entry.is_file() or not entry.name.lower().endswith(".cfg"):
                        continue
                    stem = entry.name[:-4]
                    if not stem or stem.casefold() in protected:
                        continue
                    p = Path(entry.path)
                    if not parse_input_overlay(p):
                        continue
                    try:
                        size = entry.stat().st_size
                    except OSError:
                        size = 0
                    orphans.append(
                        OrphanFileEntry(
                            category="overlay_configs",
                            rel_path=_rel_posix(p, ra_resolved),
                            abs_path=p,
                            size_bytes=size,
                            reason=tr("Нет ROM с таким именем в плейлистах для «{core}»", core=core_dir),
                        )
                    )
        except OSError:
            continue

    orphans.sort(key=lambda e: e.rel_path.casefold())
    return orphans


def find_orphan_game_bezels(
    retroarch_dir: Path,
    *,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> list[OrphanFileEntry]:
    """Find files in overlay(s)/GameBezels/* not referenced by any RetroArch .cfg file."""
    ra_dir = Path(retroarch_dir)
    ra_resolved = ra_dir.resolve()
    overlay_root = resolve_overlays_dir(ra_dir)
    gb_root = overlay_root / "GameBezels"
    if not gb_root.is_dir() or _is_cancelled(cancel_cb):
        return []

    referenced: set[str] = set()
    visited_ov_cfgs: set[str] = set()

    def _record_bezel_cfg(ov_cfg: Path) -> None:
        if _is_cancelled(cancel_cb):
            return
        ov_key = str(ov_cfg.resolve()).casefold()
        if ov_key in visited_ov_cfgs:
            return
        visited_ov_cfgs.add(ov_key)
        referenced.add(ov_key)
        ov_png = parse_overlay_png_path(ov_cfg)
        if ov_png is not None:
            referenced.add(str(ov_png.resolve()).casefold())
        if ov_cfg.is_file():
            try:
                text = ov_cfg.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return
            for m in _OVERLAY_ANY_RE.finditer(text):
                if _is_cancelled(cancel_cb):
                    return
                raw_img = m.group(1).strip().strip('"').strip("'")
                if not raw_img:
                    continue
                cand = ov_cfg.parent / Path(raw_img.replace("\\", "/"))
                if cand.is_file():
                    referenced.add(str(cand.resolve()).casefold())
                else:
                    target_cf = cand.name.casefold()
                    try:
                        with os.scandir(cand.parent) as it:
                            for entry in it:
                                if entry.name.casefold() == target_cf and entry.is_file():
                                    referenced.add(str(Path(entry.path).resolve()).casefold())
                                    break
                    except OSError:
                        referenced.add(str(cand.resolve()).casefold())

    def _record_refs_from_cfg(cfg_file: Path) -> None:
        if _is_cancelled(cancel_cb):
            return
        ref = parse_input_overlay(cfg_file)
        if not ref:
            return
        ov_cfg = resolve_retroarch_ref(ra_dir, ref)
        if ov_cfg is not None:
            _record_bezel_cfg(ov_cfg)
        posix_ref = ref.strip().strip('"').strip("'").replace("\\", "/")
        sub_m = _OVERLAY_SUBPATH_RE.search(posix_ref)
        if sub_m:
            alt_cfg = ra_dir / Path(sub_m.group(1).lstrip("/"))
            if ov_cfg is None or alt_cfg.resolve() != ov_cfg.resolve():
                _record_bezel_cfg(alt_cfg)

    root_ra_cfg = ra_dir / "retroarch.cfg"
    if root_ra_cfg.is_file():
        _record_refs_from_cfg(root_ra_cfg)

    cfg_root = ra_dir / "config"
    sub_entries: list[os.DirEntry[str]] = []
    if cfg_root.is_dir():
        try:
            with os.scandir(cfg_root) as top_it:
                sub_entries = list(top_it)
        except OSError:
            sub_entries = []

    sys_entries: list[os.DirEntry[str]] = []
    try:
        with os.scandir(gb_root) as sys_it:
            sys_entries = [e for e in sys_it if e.is_dir()]
    except OSError:
        sys_entries = []

    total_all = max(1, len(sub_entries) + len(sys_entries))

    for idx, sub in enumerate(sub_entries, start=1):
        if _is_cancelled(cancel_cb):
            return []
        _report_progress(
            progress_cb,
            idx,
            total_all,
            tr("Анализ ссылок GameBezels: {name}", name=sub.name),
        )
        if sub.is_file() and sub.name.lower().endswith(".cfg"):
            _record_refs_from_cfg(Path(sub.path))
        elif sub.is_dir() and sub.name.casefold() not in INTERNAL_CONFIG_DIRS:
            try:
                with os.scandir(sub.path) as inner_it:
                    for entry in inner_it:
                        if _is_cancelled(cancel_cb):
                            return []
                        if entry.is_file() and entry.name.lower().endswith(".cfg"):
                            _record_refs_from_cfg(Path(entry.path))
            except OSError:
                continue

    orphans: list[OrphanFileEntry] = []
    base_done = len(sub_entries)
    for idx, sys_entry in enumerate(sys_entries, start=1):
        if _is_cancelled(cancel_cb):
            return []
        _report_progress(
            progress_cb,
            base_done + idx,
            total_all,
            tr("Проверка GameBezels: {name}", name=sys_entry.name),
        )
        subdir_cf = sys_entry.name.casefold()
        try:
            with os.scandir(sys_entry.path) as f_it:
                for entry in f_it:
                    if _is_cancelled(cancel_cb):
                        return []
                    if not entry.is_file():
                        continue
                    ext = Path(entry.name).suffix.lower()
                    if ext not in (".png", ".cfg"):
                        continue
                    stem_cf = entry.name[: -len(ext)].casefold()
                    if (
                        stem_cf == subdir_cf
                        or stem_cf in _PROTECTED_SYSTEM_BEZEL_STEMS
                        or stem_cf.replace("_", "-") in _PROTECTED_SYSTEM_BEZEL_STEMS
                    ):
                        continue
                    p = Path(entry.path)
                    if str(p.resolve()).casefold() in referenced:
                        continue
                    try:
                        size = entry.stat().st_size
                    except OSError:
                        size = 0
                    orphans.append(
                        OrphanFileEntry(
                            category="game_bezels",
                            rel_path=_rel_posix(p, ra_resolved),
                            abs_path=p,
                            size_bytes=size,
                            reason=tr("Не используется ни в одном конфиге RetroArch"),
                        )
                    )
        except OSError:
            continue

    orphans.sort(key=lambda e: e.rel_path.casefold())
    return orphans


def _unique_quarantine_dest(dest: Path, reserved: set[str] | None = None) -> Path:
    def _taken(p: Path) -> bool:
        if p.exists():
            return True
        if reserved is not None and str(p.resolve()).casefold() in reserved:
            return True
        return False

    if not _taken(dest):
        if reserved is not None:
            reserved.add(str(dest.resolve()).casefold())
        return dest
    stem = dest.stem
    suffix = dest.suffix
    counter = 1
    while True:
        cand = dest.parent / f"{stem}_{counter}{suffix}"
        if not _taken(cand):
            if reserved is not None:
                reserved.add(str(cand.resolve()).casefold())
            return cand
        counter += 1


def plan_cleanup(
    entries: list[OrphanFileEntry],
    retroarch_dir: Path,
    quarantine_dir: Path | None,
) -> list[CleanupAction]:
    """Build the exact cleanup plan and validate each source and destination path."""
    ra_resolved = Path(retroarch_dir).resolve()
    q_resolved = Path(quarantine_dir).resolve() if quarantine_dir is not None else None
    actions: list[CleanupAction] = []
    reserved_dests: set[str] = set()

    for entry in entries:
        try:
            source = entry.abs_path.resolve()
            if not source.is_relative_to(ra_resolved):
                actions.append(
                    CleanupAction(entry, entry.size_bytes, None, tr("Путь выходит за пределы папки RetroArch"))
                )
                continue
        except OSError as exc:
            actions.append(CleanupAction(entry, entry.size_bytes, None, str(exc)))
            continue

        if not entry.abs_path.exists():
            actions.append(
                CleanupAction(entry, 0, None, tr("Файл уже отсутствует; действие будет пропущено"))
            )
            continue
        try:
            size = entry.abs_path.stat().st_size
            content_sha256 = _file_sha256(entry.abs_path)
        except OSError as exc:
            actions.append(
                CleanupAction(entry, entry.size_bytes, None, tr("Не удалось проверить: {error}", error=exc))
            )
            continue

        destination: Path | None = None
        if quarantine_dir is not None and q_resolved is not None:
            try:
                candidate = (quarantine_dir / Path(entry.rel_path)).resolve()
                if not candidate.is_relative_to(q_resolved):
                    actions.append(
                        CleanupAction(entry, size, None, tr("Путь назначения выходит за пределы карантина"))
                    )
                    continue
                destination = _unique_quarantine_dest(candidate, reserved_dests)
            except OSError as exc:
                actions.append(CleanupAction(entry, size, None, str(exc)))
                continue

        actions.append(CleanupAction(entry, size, destination, content_sha256=content_sha256))
    return actions


def execute_cleanup_plan(
    actions: list[CleanupAction],
    retroarch_dir: Path,
    quarantine_dir: Path | None,
) -> tuple[int, int, list[str]]:
    """Execute a previously previewed plan, rejecting paths changed since planning."""
    ra_resolved = Path(retroarch_dir).resolve()
    q_resolved = Path(quarantine_dir).resolve() if quarantine_dir is not None else None
    processed = 0
    reclaimed = 0
    errors: list[str] = []

    for action in actions:
        entry = action.entry
        if action.issue:
            errors.append(f"{entry.rel_path}: {action.issue}")
            continue
        try:
            source = entry.abs_path.resolve()
            if not source.is_relative_to(ra_resolved):
                errors.append(f"{entry.rel_path}: path escapes RetroArch directory")
                continue
        except OSError as exc:
            errors.append(f"{entry.rel_path}: {exc}")
            continue
        if not entry.abs_path.exists():
            continue
        try:
            size = entry.abs_path.stat().st_size
            if size != action.size_bytes or _file_sha256(entry.abs_path) != action.content_sha256:
                errors.append(f"{entry.rel_path}: file changed since preview; review the plan again")
                continue
            if quarantine_dir is not None and q_resolved is not None:
                dest = action.destination_path
                if dest is None or not dest.resolve().is_relative_to(q_resolved):
                    errors.append(f"{entry.rel_path}: invalid quarantine destination")
                    continue
                if dest.exists():
                    errors.append(f"{entry.rel_path}: destination changed since preview; review the plan again")
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(entry.abs_path), str(dest))
            else:
                if action.destination_path is not None:
                    errors.append(f"{entry.rel_path}: plan does not match selected action")
                    continue
                entry.abs_path.unlink(missing_ok=True)
            processed += 1
            reclaimed += size
        except Exception as exc:
            errors.append(f"{entry.rel_path}: {exc}")

    return processed, reclaimed, errors


def execute_cleanup(
    entries: list[OrphanFileEntry],
    retroarch_dir: Path,
    quarantine_dir: Path | None,
) -> tuple[int, int, list[str]]:
    """Move selected orphan files to quarantine_dir (safe) or permanently delete them."""
    plan = plan_cleanup(entries, retroarch_dir, quarantine_dir)
    return execute_cleanup_plan(plan, retroarch_dir, quarantine_dir)


def _candidate_cores_dirs(retroarch_dir: Path) -> list[Path]:
    """Return candidate directories where RetroArch stores installed core binaries."""
    ra_dir = Path(retroarch_dir)
    dirs: list[Path] = [ra_dir / "cores"]
    if ra_dir.parent.name.casefold() == "data":
        dirs.append(ra_dir.parent.parent / "app" / "RETROVITA")
    return dirs


def list_installed_cores(retroarch_dir: Path) -> list[str]:
    """Return sorted libretro core filenames under cores/ or PS Vita app/RETROVITA/."""
    seen: dict[str, str] = {}
    for cores_dir in _candidate_cores_dirs(retroarch_dir):
        if not cores_dir.is_dir():
            continue
        try:
            with os.scandir(cores_dir) as it:
                for entry in it:
                    if entry.is_file() and entry.name.lower().endswith(_CORE_FILE_EXTS):
                        seen.setdefault(entry.name.casefold(), entry.name)
        except OSError:
            continue
    return sorted(seen.values(), key=str.casefold)


def find_broken_playlist_cores(
    retroarch_dir: Path,
    playlists: list[PlaylistInfo],
    *,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_cb: Callable[[], bool] | None = None,
) -> list[BrokenPlaylistCore]:
    """Detect missing core binaries referenced in JSON .lpl playlists."""
    installed_cf = {c.casefold() for c in list_installed_cores(retroarch_dir)}
    if not installed_cf:
        return []
    broken: list[BrokenPlaylistCore] = []
    total = max(1, len(playlists))

    for idx, pl in enumerate(playlists, start=1):
        if _is_cancelled(cancel_cb):
            return []
        _report_progress(progress_cb, idx, total, pl.name)
        if not pl.file_path.is_file():
            continue
        try:
            raw = pl.file_path.read_text(encoding="utf-8-sig", errors="replace")
            if not raw.lstrip().startswith("{"):
                continue
            data = json.loads(raw)
            if not isinstance(data, dict):
                continue
        except Exception:
            continue

        grouped: dict[str, list] = {}

        def _check_path(cp: str, cname: str, is_default: bool) -> None:
            cleaned = (cp or "").strip()
            if not cleaned or cleaned.upper() == "DETECT":
                return
            base = posixpath.basename(cleaned.replace("\\", "/"))
            if not base or base.casefold() in installed_cf:
                return
            rec = grouped.setdefault(cleaned, [cname, 0, False])
            if is_default:
                rec[2] = True
            else:
                rec[1] += 1
            if cname and not rec[0]:
                rec[0] = cname

        _check_path(
            str(data.get("default_core_path") or ""),
            str(data.get("default_core_name") or ""),
            is_default=True,
        )
        for item in data.get("items", []):
            if isinstance(item, dict):
                _check_path(
                    str(item.get("core_path") or ""),
                    str(item.get("core_name") or ""),
                    is_default=False,
                )

        for cp, (cname, count, is_def) in sorted(grouped.items(), key=lambda x: x[0].casefold()):
            broken.append(
                BrokenPlaylistCore(
                    playlist_name=pl.name,
                    playlist_path=pl.file_path,
                    missing_core_path=cp,
                    missing_core_name=cname,
                    affected_items=count,
                    is_default_core=is_def,
                )
            )
    return broken


def replace_playlist_core(
    playlist_path: Path,
    old_core_path: str,
    new_core_filename: str,
    new_core_name: str | None = None,
) -> int:
    """Replace old_core_path with new_core_filename (preserving prefix dir & separator) in a JSON .lpl."""
    raw = playlist_path.read_text(encoding="utf-8-sig", errors="replace")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(tr("Неподдерживаемый формат плейлиста: {name}", name=playlist_path.name))

    use_backslash = "\\" in old_core_path and "/" not in old_core_path
    old_norm = old_core_path.replace("\\", "/")
    prefix = posixpath.dirname(old_norm)
    if prefix:
        joined = posixpath.join(prefix, new_core_filename)
        new_core_path = joined.replace("/", "\\") if use_backslash else joined
    else:
        new_core_path = new_core_filename

    updated = 0
    if str(data.get("default_core_path") or "").strip() == old_core_path:
        data["default_core_path"] = new_core_path
        if new_core_name is not None:
            data["default_core_name"] = new_core_name
        updated += 1

    for item in data.get("items", []):
        if isinstance(item, dict) and str(item.get("core_path") or "").strip() == old_core_path:
            item["core_path"] = new_core_path
            if new_core_name is not None:
                item["core_name"] = new_core_name
            updated += 1

    if updated > 0:
        write_bytes_atomic(
            playlist_path,
            (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
        )
    return updated
