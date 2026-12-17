"""Arcade ROM set multifilter: catver.ini / nplayers.ini parsing, genre splitting, and selective export."""

from __future__ import annotations

import os
import re
import shutil
import threading
from collections import defaultdict
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .playlist_manager import (
    ArcadeDatEntry,
    PlaylistDocument,
    PlaylistItemRecord,
    save_playlist_document,
)

ARCADE_ROM_EXTENSIONS: frozenset[str] = frozenset({".zip", ".7z"})
_MATURE_RE = re.compile(r"\*\s*mature\s*\*", re.IGNORECASE)
_UNSAFE_FILENAME_RE = re.compile(r'[\\/:*?"<>|]+')


@dataclass(frozen=True, slots=True)
class CatverEntry:
    """Genre/category record parsed from a MAME/FBNeo catver.ini file."""

    category: str
    subcategory: str
    full_category: str
    is_mature: bool = False


@dataclass(frozen=True, slots=True)
class ArcadeMultifilterOptions:
    """Filtering and dependency options for curating an arcade ROM collection."""

    exclude_bios_device: bool = True
    exclude_clones: bool = False
    exclude_preliminary: bool = False
    exclude_mature: bool = True
    include_categories: frozenset[str] = frozenset()
    exclude_categories: frozenset[str] = frozenset()
    include_nplayers: frozenset[str] = frozenset()
    manual_include: str = ""
    manual_exclude: str = ""
    include_bios_dependencies: bool = True
    include_chd: bool = True


@dataclass(frozen=True, slots=True)
class ArcadeMatchedGame:
    """A single arcade ROM that passed multifilter rules."""

    rom_path: Path
    short_name: str
    label: str
    category: str = ""
    subcategory: str = ""
    full_category: str = ""
    nplayers: str = ""
    is_mature: bool = False
    dat_entry: ArcadeDatEntry | None = None


@dataclass(slots=True)
class ArcadeFilterResult:
    """Outcome of scanning and filtering an arcade ROM directory."""

    matched: list[ArcadeMatchedGame] = field(default_factory=list)
    dependency_roms: list[Path] = field(default_factory=list)
    chd_paths: list[Path] = field(default_factory=list)
    total_scanned: int = 0
    skipped_bios: int = 0
    skipped_clones: int = 0
    skipped_preliminary: int = 0
    skipped_mature: int = 0
    skipped_category: int = 0
    skipped_nplayers: int = 0


@dataclass(slots=True)
class ArcadeExportSummary:
    """Counts and generated playlist paths from an arcade export operation."""

    copied_roms: int = 0
    skipped_existing_roms: int = 0
    copied_deps: int = 0
    copied_chds: int = 0
    playlists_written: list[Path] = field(default_factory=list)
    cancelled: bool = False
    errors: list[str] = field(default_factory=list)


def _sanitize_playlist_segment(text: str) -> str:
    cleaned = _UNSAFE_FILENAME_RE.sub(" ", text or "").strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip(". ")
    return cleaned or "Uncategorized"


def _ensure_within(base_dir: Path, target: Path) -> Path:
    base_res = base_dir.resolve()
    target_res = target.resolve()
    try:
        target_res.relative_to(base_res)
    except ValueError as exc:
        raise ValueError(f"Refusing path outside target directory: {target}") from exc
    return target_res


def parse_catver_ini(path: Path) -> dict[str, CatverEntry]:
    """Parse MAME/FBNeo catver.ini into {short_name_cf: CatverEntry}."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"catver.ini not found: {p}")

    out: dict[str, CatverEntry] = {}
    section = ""
    saw_category_section = False
    text = p.read_text(encoding="utf-8-sig", errors="replace")

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";") or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().casefold()
            if section == "category":
                saw_category_section = True
            continue
        if saw_category_section and section != "category":
            continue
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        short = key.strip().casefold()
        raw_val = val.strip()
        if not short or not raw_val:
            continue
        is_mature = bool(_MATURE_RE.search(raw_val))
        cleaned = _MATURE_RE.sub("", raw_val).strip()
        if "/" in cleaned:
            cat, sub = (part.strip() for part in cleaned.split("/", 1))
        else:
            cat, sub = cleaned, ""
        full_cat = f"{cat} / {sub}" if sub else cat
        out[short] = CatverEntry(
            category=cat,
            subcategory=sub,
            full_category=full_cat,
            is_mature=is_mature,
        )
    return out


def parse_nplayers_ini(path: Path) -> dict[str, str]:
    """Parse MAME nplayers.ini into {short_name_cf: players_label}."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"nplayers.ini not found: {p}")

    out: dict[str, str] = {}
    section = ""
    saw_nplayers = False
    text = p.read_text(encoding="utf-8-sig", errors="replace")

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";") or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().casefold()
            if section == "nplayers":
                saw_nplayers = True
            continue
        if saw_nplayers and section != "nplayers":
            continue
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        short = key.strip().casefold()
        players = val.strip()
        if short and players:
            out[short] = players
    return out


def _split_pipe_terms(raw: str) -> tuple[str, ...]:
    return tuple(tok.strip().casefold() for tok in (raw or "").split("|") if tok.strip())


def _category_matches_set(entry: CatverEntry | None, target_cf: frozenset[str]) -> bool:
    if entry is None:
        return False
    return (
        entry.category.casefold() in target_cf
        or entry.full_category.casefold() in target_cf
        or (bool(entry.subcategory) and entry.subcategory.casefold() in target_cf)
    )


def _text_matches_any_term(haystack_cf: str, terms: Sequence[str]) -> bool:
    return any(term in haystack_cf for term in terms)


def _resolve_dependencies(
    matched: Sequence[ArcadeMatchedGame],
    rom_index: dict[str, Path],
    dat_entries: dict[str, ArcadeDatEntry] | None,
) -> list[Path]:
    if not dat_entries:
        return []
    matched_stems = {g.short_name.casefold() for g in matched}
    needed_stems: set[str] = set()
    queue = [g.short_name.casefold() for g in matched]
    visited: set[str] = set()

    while queue:
        stem = queue.pop()
        if stem in visited:
            continue
        visited.add(stem)
        entry = dat_entries.get(stem)
        if entry is None:
            continue
        for dep in (entry.romof.casefold(), entry.cloneof.casefold()):
            if dep and dep not in visited:
                if dep not in matched_stems:
                    needed_stems.add(dep)
                queue.append(dep)

    deps: list[Path] = []
    for stem in sorted(needed_stems):
        rom_file = rom_index.get(stem)
        if rom_file is not None:
            deps.append(rom_file)
    return deps


def _resolve_chd_paths(
    matched: Sequence[ArcadeMatchedGame],
    rom_dir: Path,
) -> list[Path]:
    found: dict[str, Path] = {}
    for game in matched:
        candidate_names = [game.short_name]
        if game.dat_entry is not None:
            if game.dat_entry.cloneof:
                candidate_names.append(game.dat_entry.cloneof)
            candidate_names.extend(game.dat_entry.chd_names)
        for name in candidate_names:
            sub = rom_dir / name
            if sub.is_dir() and any(
                f.suffix.lower() == ".chd" for f in sub.iterdir() if f.is_file()
            ):
                found[str(sub).casefold()] = sub
            chd_file = rom_dir / f"{name}.chd"
            if chd_file.is_file():
                found[str(chd_file).casefold()] = chd_file
    return sorted(found.values(), key=lambda p: p.name.casefold())


def plan_arcade_filter(
    rom_dir: Path,
    dat_entries: dict[str, ArcadeDatEntry] | None = None,
    catver: dict[str, CatverEntry] | None = None,
    nplayers: dict[str, str] | None = None,
    options: ArcadeMultifilterOptions | None = None,
    *,
    extensions: Collection[str] | None = None,
) -> ArcadeFilterResult:
    """Scan rom_dir and evaluate ArcadeMultifilterOptions, returning matched games and dependencies."""
    root = Path(rom_dir)
    if not root.is_dir():
        return ArcadeFilterResult()

    opts = options or ArcadeMultifilterOptions()
    allowed_exts = (
        {e.lower() if e.startswith(".") else f".{e.lower()}" for e in extensions}
        if extensions is not None
        else set(ARCADE_ROM_EXTENSIONS)
    )
    inc_cats = frozenset(c.strip().casefold() for c in opts.include_categories if c.strip())
    exc_cats = frozenset(c.strip().casefold() for c in opts.exclude_categories if c.strip())
    inc_np = frozenset(n.strip().casefold() for n in opts.include_nplayers if n.strip())
    manual_inc = _split_pipe_terms(opts.manual_include)
    manual_exc = _split_pipe_terms(opts.manual_exclude)

    rom_files: list[Path] = []
    with os.scandir(root) as it:
        for entry in it:
            if entry.is_file():
                p = Path(entry.path)
                if p.suffix.lower() in allowed_exts:
                    rom_files.append(p)
    rom_files.sort(key=lambda p: p.name.casefold())

    rom_index = {p.stem.casefold(): p for p in rom_files}
    res = ArcadeFilterResult(total_scanned=len(rom_files))

    for rom_file in rom_files:
        stem = rom_file.stem
        stem_cf = stem.casefold()
        dat_entry = dat_entries.get(stem_cf) if dat_entries else None

        if dat_entry is not None:
            if opts.exclude_bios_device and dat_entry.is_bios_or_device:
                res.skipped_bios += 1
                continue
            if opts.exclude_clones and dat_entry.is_clone:
                res.skipped_clones += 1
                continue
            if opts.exclude_preliminary and dat_entry.is_preliminary:
                res.skipped_preliminary += 1
                continue

        cat_entry = catver.get(stem_cf) if catver else None
        if opts.exclude_mature and cat_entry is not None and cat_entry.is_mature:
            res.skipped_mature += 1
            continue

        haystack_cf = " ".join(
            part
            for part in (
                cat_entry.full_category if cat_entry else "",
                dat_entry.description if dat_entry else stem,
                stem,
            )
            if part
        ).casefold()

        if inc_cats and not _category_matches_set(cat_entry, inc_cats):
            res.skipped_category += 1
            continue
        if exc_cats and _category_matches_set(cat_entry, exc_cats):
            res.skipped_category += 1
            continue
        if manual_inc and not _text_matches_any_term(haystack_cf, manual_inc):
            res.skipped_category += 1
            continue
        if manual_exc and _text_matches_any_term(haystack_cf, manual_exc):
            res.skipped_category += 1
            continue

        np_val = (nplayers.get(stem_cf) or "") if nplayers else ""
        if inc_np and np_val.casefold() not in inc_np:
            res.skipped_nplayers += 1
            continue

        res.matched.append(
            ArcadeMatchedGame(
                rom_path=rom_file,
                short_name=stem,
                label=dat_entry.description if dat_entry is not None else stem,
                category=cat_entry.category if cat_entry is not None else "",
                subcategory=cat_entry.subcategory if cat_entry is not None else "",
                full_category=cat_entry.full_category if cat_entry is not None else "",
                nplayers=np_val,
                is_mature=cat_entry.is_mature if cat_entry is not None else False,
                dat_entry=dat_entry,
            )
        )

    if opts.include_bios_dependencies:
        res.dependency_roms = _resolve_dependencies(res.matched, rom_index, dat_entries)
    if opts.include_chd:
        res.chd_paths = _resolve_chd_paths(res.matched, root)
    return res


def _format_playlist_rom_path(
    game: ArcadeMatchedGame,
    dest_dir: Path | None,
    path_prefix: str,
) -> str:
    pref = path_prefix.strip().replace("\\", "/").rstrip("/")
    if pref:
        return f"{pref}/{game.rom_path.name}"
    if dest_dir is not None:
        return str(dest_dir / game.rom_path.name)
    return str(game.rom_path)


def build_genre_playlists(
    matched: Sequence[ArcadeMatchedGame],
    *,
    base_name: str,
    playlists_dir: Path,
    dest_dir: Path | None = None,
    path_prefix: str = "",
    core_path: str = "DETECT",
    core_name: str = "DETECT",
    label_display_mode: int = 0,
    min_games: int = 1,
) -> list[Path]:
    """Write one RetroArch JSON .lpl playlist per top-level genre category."""
    pl_root = Path(playlists_dir)
    pl_root.mkdir(parents=True, exist_ok=True)
    safe_base = _sanitize_playlist_segment(base_name or "Arcade")

    groups: dict[str, list[ArcadeMatchedGame]] = defaultdict(list)
    for game in matched:
        genre = _sanitize_playlist_segment(game.category or "Uncategorized")
        groups[genre].append(game)

    written: list[Path] = []
    for genre in sorted(groups.keys(), key=str.casefold):
        games = groups[genre]
        if len(games) < min_games:
            continue
        pl_name = f"{safe_base} - {genre}"
        out_path = _ensure_within(pl_root, pl_root / f"{pl_name}.lpl")
        items = [
            PlaylistItemRecord(
                path=_format_playlist_rom_path(g, dest_dir, path_prefix),
                label=g.label,
                core_path=core_path or "DETECT",
                core_name=core_name or "DETECT",
                db_name=f"{pl_name}.lpl",
            )
            for g in sorted(games, key=lambda x: x.label.casefold())
        ]
        doc = PlaylistDocument(
            file_path=out_path,
            name=pl_name,
            format_kind="json",
            default_core_path="" if core_path in ("", "DETECT") else core_path,
            default_core_name="" if core_name in ("", "DETECT") else core_name,
            label_display_mode=label_display_mode,
            items=items,
        )
        save_playlist_document(doc)
        written.append(out_path)
    return written


def _copy_file_if_needed(src: Path, dst: Path, overwrite: bool) -> bool:
    if dst.is_file() and not overwrite:
        try:
            if dst.stat().st_size == src.stat().st_size:
                return False
        except OSError:
            pass
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return True


def export_arcade_filter_result(
    result: ArcadeFilterResult,
    dest_dir: Path | None,
    *,
    playlists_dir: Path | None = None,
    playlist_name: str = "Arcade",
    path_prefix: str = "",
    core_path: str = "DETECT",
    core_name: str = "DETECT",
    label_display_mode: int = 0,
    split_by_genre: bool = False,
    overwrite: bool = False,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> ArcadeExportSummary:
    """Copy filtered arcade ROMs, dependencies, and CHDs to dest_dir and/or generate .lpl playlists."""
    summary = ArcadeExportSummary()
    copy_tasks: list[tuple[str, Path]] = []
    if dest_dir is not None:
        copy_tasks.extend(("rom", g.rom_path) for g in result.matched)
        copy_tasks.extend(("dep", p) for p in result.dependency_roms)
        copy_tasks.extend(("chd", p) for p in result.chd_paths)

    total = max(1, len(copy_tasks) + (1 if playlists_dir is not None else 0))
    done = 0

    if dest_dir is not None:
        dest_root = Path(dest_dir)
        dest_root.mkdir(parents=True, exist_ok=True)
        for kind, src in copy_tasks:
            if cancel_event is not None and cancel_event.is_set():
                summary.cancelled = True
                return summary
            done += 1
            if progress_cb is not None:
                progress_cb(done, total, src.name)
            try:
                target = _ensure_within(dest_root, dest_root / src.name)
                if src.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    copied_any = False
                    for child in sorted(src.iterdir(), key=lambda p: p.name.casefold()):
                        if child.is_file():
                            child_dst = _ensure_within(target, target / child.name)
                            if _copy_file_if_needed(child, child_dst, overwrite):
                                copied_any = True
                    if copied_any or kind == "chd":
                        summary.copied_chds += 1
                else:
                    copied = _copy_file_if_needed(src, target, overwrite)
                    if kind == "rom":
                        if copied:
                            summary.copied_roms += 1
                        else:
                            summary.skipped_existing_roms += 1
                    elif kind == "dep" and copied:
                        summary.copied_deps += 1
                    elif kind == "chd" and copied:
                        summary.copied_chds += 1
            except Exception as exc:
                summary.errors.append(f"{src.name}: {exc}")

    if playlists_dir is not None and result.matched:
        if cancel_event is not None and cancel_event.is_set():
            summary.cancelled = True
            return summary
        if progress_cb is not None:
            progress_cb(total, total, f"{playlist_name}.lpl")
        if split_by_genre:
            summary.playlists_written = build_genre_playlists(
                result.matched,
                base_name=playlist_name,
                playlists_dir=playlists_dir,
                dest_dir=dest_dir,
                path_prefix=path_prefix,
                core_path=core_path,
                core_name=core_name,
                label_display_mode=label_display_mode,
            )
        else:
            pl_root = Path(playlists_dir)
            pl_root.mkdir(parents=True, exist_ok=True)
            safe_name = _sanitize_playlist_segment(playlist_name or "Arcade")
            out_path = _ensure_within(pl_root, pl_root / f"{safe_name}.lpl")
            items = [
                PlaylistItemRecord(
                    path=_format_playlist_rom_path(g, dest_dir, path_prefix),
                    label=g.label,
                    core_path=core_path or "DETECT",
                    core_name=core_name or "DETECT",
                    db_name=f"{safe_name}.lpl",
                )
                for g in sorted(result.matched, key=lambda x: x.label.casefold())
            ]
            doc = PlaylistDocument(
                file_path=out_path,
                name=safe_name,
                format_kind="json",
                default_core_path="" if core_path in ("", "DETECT") else core_path,
                default_core_name="" if core_name in ("", "DETECT") else core_name,
                label_display_mode=label_display_mode,
                items=items,
            )
            save_playlist_document(doc)
            summary.playlists_written = [out_path]

    return summary
