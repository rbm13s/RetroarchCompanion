"""Storage optimization tools: heavy PNG compression/resizing and BIN/CUE -> CHD conversion."""

from __future__ import annotations

import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import subprocess
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QBuffer, QIODevice, Qt
from PyQt6.QtGui import QImage

from .config import PROJECT_ROOT
from .libretro_client import write_bytes_atomic
from .matcher import split_archive_rom_path
from .models import PlaylistInfo
from .mtp_manager import (
    MtpStorage,
    delete_mtp_files,
    load_mtp_rom_index,
    mtp_rom_exists,
    pull_mtp_files,
    push_mtp_files_to_dir,
    save_mtp_rom_index,
)
from .overlay_manager import (
    detect_core_dir_for_game,
    detect_core_dir_for_playlist,
    list_config_core_dirs,
    read_png_dimensions,
)
from .playlist_manager import load_playlist_document, save_playlist_document

_ORIG_SUBPROCESS_RUN = subprocess.run

_CUE_FILE_QUOTED_RE = re.compile(r'^\s*FILE\s+"([^"]+)"', re.IGNORECASE | re.MULTILINE)
_CUE_FILE_UNQUOTED_RE = re.compile(r"^\s*FILE\s+([^\s\"]+)", re.IGNORECASE | re.MULTILINE)
_CHDMAN_PROGRESS_RE = re.compile(r"^Compressing,\s*\d+(?:\.\d+)?%", re.IGNORECASE)
_CHDMAN_ERROR_KW_RE = re.compile(
    r"\b(?:error|fatal|failed|unable|cannot|invalid|missing)\b", re.IGNORECASE
)


def summarize_chdman_error(output: str | Sequence[str], max_chars: int = 240) -> str:
    """Return a concise single-line error summary from raw chdman output."""
    if isinstance(output, str):
        raw_parts = re.split(r"[\r\n]+", output)
    else:
        raw_parts = []
        for item in output:
            raw_parts.extend(re.split(r"[\r\n]+", str(item)))

    lines = [re.sub(r"\s+", " ", part).strip() for part in raw_parts]
    lines = [line for line in lines if line]
    if not lines:
        return ""

    non_progress = [line for line in lines if not _CHDMAN_PROGRESS_RE.match(line)]
    pool = non_progress if non_progress else lines
    err_lines = [line for line in pool if _CHDMAN_ERROR_KW_RE.search(line)]
    chosen = err_lines[-2:] if err_lines else pool[-2:]
    summary = " | ".join(chosen)
    if len(summary) > max_chars:
        return summary[: max_chars - 3].rstrip() + "..."
    return summary


def _read_stream_chunk(stream) -> bytes:
    """Read a raw chunk from a subprocess pipe or in-memory test stream."""
    fd = None
    if hasattr(stream, "fileno"):
        try:
            fd = stream.fileno()
        except (OSError, ValueError, AttributeError, io.UnsupportedOperation):
            fd = None
    if fd is not None:
        try:
            return os.read(fd, 4096)
        except OSError:
            return b""
    try:
        chunk = stream.read(256)
    except (OSError, ValueError):
        return b""
    if isinstance(chunk, str):
        return chunk.encode("utf-8", errors="replace")
    return bytes(chunk) if chunk else b""


def _drain_chdman_stream(
    stream,
    output_tail: deque[str],
    log_cb: Callable[[str, bool], None] | None,
) -> None:
    """Stream chdman stdout/stderr lines incrementally, distinguishing \\r progress overwrites."""
    buf = b""
    pending_cr = False
    last_replace_emit = 0.0

    def _emit_line(raw_bytes: bytes, replace_last: bool) -> None:
        nonlocal last_replace_emit
        line = raw_bytes.decode("utf-8", errors="replace").strip()
        if not line:
            return
        if replace_last and output_tail and _CHDMAN_PROGRESS_RE.match(output_tail[-1]):
            output_tail[-1] = line
        else:
            output_tail.append(line)
        if log_cb is None:
            return
        if replace_last and "100%" not in line:
            now = time.monotonic()
            if (now - last_replace_emit) < 0.08:
                return
            last_replace_emit = now
        log_cb(line, replace_last)

    while True:
        chunk = _read_stream_chunk(stream)
        if not chunk:
            break
        if pending_cr:
            pending_cr = False
            if chunk.startswith(b"\n"):
                chunk = chunk[1:]
        buf += chunk
        while buf:
            cr_idx = buf.find(b"\r")
            lf_idx = buf.find(b"\n")
            if cr_idx < 0 and lf_idx < 0:
                break
            if lf_idx >= 0 and (cr_idx < 0 or lf_idx < cr_idx):
                _emit_line(buf[:lf_idx], replace_last=False)
                buf = buf[lf_idx + 1 :]
                continue
            # Standalone \r, \r\n, or trailing \r at chunk boundary
            raw_line = buf[:cr_idx]
            rest = buf[cr_idx + 1 :]
            if not rest:
                _emit_line(raw_line, replace_last=True)
                buf = b""
                pending_cr = True
                break
            if rest.startswith(b"\n"):
                _emit_line(raw_line, replace_last=False)
                buf = rest[1:]
            else:
                _emit_line(raw_line, replace_last=True)
                buf = rest

    if buf:
        _emit_line(buf, replace_last=False)


@dataclass(slots=True)
class HeavyImageEntry:
    """Oversized thumbnail PNG candidate for downscaling/compression."""

    abs_path: Path
    rel_path: str
    width: int
    height: int
    size_bytes: int


@dataclass(slots=True)
class ConvertibleDiscEntry:
    """Playlist .cue/.bin entry eligible for CHD conversion via chdman."""

    playlist_path: Path
    playlist_name: str
    game_label: str
    rom_path_in_lpl: str
    local_cue_path: Path
    related_files: list[Path]
    total_bytes: int
    core_dir: str = ""
    is_mtp: bool = False
    remote_cue_path: str = ""
    mtp_device: str = ""
    mtp_storage: str = ""


def _png_dims_cache_path(cache_dir: Path, thumbs_root: Path) -> Path:
    try:
        norm = str(thumbs_root.resolve()).casefold()
    except OSError:
        norm = str(thumbs_root).casefold()
    digest = hashlib.sha1(norm.encode("utf-8", errors="replace")).hexdigest()[:12]
    return Path(cache_dir) / f"png_dims_{digest}.json"


def _load_png_dims_cache(cache_path: Path) -> dict[str, tuple[int, int, int, int]]:
    try:
        if not cache_path.is_file():
            return {}
        data = json.loads(cache_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict) or data.get("v") != 1:
        return {}
    raw_entries = data.get("entries")
    if not isinstance(raw_entries, dict):
        return {}
    out: dict[str, tuple[int, int, int, int]] = {}
    for rel, vals in raw_entries.items():
        if isinstance(rel, str) and isinstance(vals, list) and len(vals) == 4:
            try:
                out[rel] = (int(vals[0]), int(vals[1]), int(vals[2]), int(vals[3]))
            except (TypeError, ValueError):
                continue
    return out


def _save_png_dims_cache(cache_path: Path, entries: dict[str, tuple[int, int, int, int]]) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"v": 1, "entries": {k: list(v) for k, v in entries.items()}},
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        write_bytes_atomic(cache_path, payload)
    except OSError:
        pass


def scan_heavy_thumbnails(
    retroarch_dir: Path,
    *,
    min_size_kb: int = 150,
    max_dim: int = 512,
    size_only: bool = False,
    cache_dir: Path | None = None,
    workers: int = 8,
    progress_cb: Callable[[int, int, int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[HeavyImageEntry]:
    """Find thumbnail PNGs exceeding min_size_kb or max_dim pixels."""
    thumbs_root = Path(retroarch_dir) / "thumbnails"
    if not thumbs_root.is_dir():
        return []

    min_bytes = max(0, min_size_kb) * 1024
    candidates: list[tuple[str, str, int, int]] = []
    stack: list[tuple[str, str]] = [(str(thumbs_root), "")]
    last_emit = time.monotonic()

    while stack:
        if cancel_event is not None and cancel_event.is_set():
            return []
        cur_dir, prefix = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                for entry in it:
                    if cancel_event is not None and cancel_event.is_set():
                        return []
                    rel = f"{prefix}/{entry.name}" if prefix else entry.name
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append((entry.path, rel))
                        elif entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(".png"):
                            st = entry.stat(follow_symlinks=False)
                            candidates.append((entry.path, rel, st.st_size, st.st_mtime_ns))
                            if progress_cb is not None and (
                                len(candidates) % 200 == 0 or (time.monotonic() - last_emit) >= 0.08
                            ):
                                last_emit = time.monotonic()
                                progress_cb(0, 0, len(candidates), prefix or entry.name)
                    except OSError:
                        continue
        except OSError:
            continue

    total = len(candidates)
    if progress_cb is not None and total > 0:
        progress_cb(0, total, 0, "")

    cache_path = _png_dims_cache_path(cache_dir, thumbs_root) if cache_dir is not None else None
    dim_cache: dict[str, tuple[int, int, int, int]] = (
        _load_png_dims_cache(cache_path) if cache_path is not None else {}
    )
    cache_dirty = False
    seen_rels: set[str] = set()
    to_read: list[tuple[str, str, int, int]] = []
    results: list[HeavyImageEntry] = []
    checked = 0
    last_rel = ""
    last_emit = time.monotonic()
    cancelled = False

    def _maybe_append(p_str: str, rel_str: str, sz: int, w: int, h: int) -> None:
        if sz >= min_bytes or (not size_only and max_dim > 0 and max(w, h) > max_dim):
            results.append(
                HeavyImageEntry(
                    abs_path=Path(p_str),
                    rel_path=rel_str,
                    width=w,
                    height=h,
                    size_bytes=sz,
                )
            )

    try:
        for p_str, rel, size, mtime_ns in candidates:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                return []
            seen_rels.add(rel)
            last_rel = rel
            if (size_only or max_dim <= 0) and size < min_bytes:
                checked += 1
                continue
            cached = dim_cache.get(rel)
            if cached is not None and cached[0] == size and cached[1] == mtime_ns:
                _maybe_append(p_str, rel, size, cached[2], cached[3])
                checked += 1
                if progress_cb is not None and (
                    checked % 200 == 0 or (time.monotonic() - last_emit) >= 0.06
                ):
                    last_emit = time.monotonic()
                    progress_cb(checked, total, len(results), rel)
                continue
            to_read.append((p_str, rel, size, mtime_ns))

        if progress_cb is not None and checked > 0 and to_read:
            last_emit = time.monotonic()
            progress_cb(checked, total, len(results), last_rel)

        def _read_one(item: tuple[str, str, int, int]) -> tuple[str, str, int, int, int, int] | None:
            if cancel_event is not None and cancel_event.is_set():
                return None
            p_s, r_s, sz_i, mt_i = item
            dims = read_png_dimensions(Path(p_s))
            w_i, h_i = dims if dims else (0, 0)
            return (p_s, r_s, sz_i, mt_i, w_i, h_i)

        def _consume(row: tuple[str, str, int, int, int, int] | None) -> None:
            nonlocal checked, cache_dirty, last_rel, last_emit
            if row is None:
                return
            p_s, r_s, sz_i, mt_i, w_i, h_i = row
            dim_cache[r_s] = (sz_i, mt_i, w_i, h_i)
            cache_dirty = True
            checked += 1
            last_rel = r_s
            _maybe_append(p_s, r_s, sz_i, w_i, h_i)
            if progress_cb is not None and (
                checked == total or checked % 40 == 0 or (time.monotonic() - last_emit) >= 0.06
            ):
                last_emit = time.monotonic()
                progress_cb(checked, total, len(results), r_s)

        if len(to_read) >= 16 and workers > 1:
            batch_size = 64
            with ThreadPoolExecutor(max_workers=min(workers, 16)) as pool:
                for start in range(0, len(to_read), batch_size):
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled = True
                        return []
                    batch = to_read[start : start + batch_size]
                    for res in pool.map(_read_one, batch):
                        if cancel_event is not None and cancel_event.is_set():
                            cancelled = True
                            return []
                        _consume(res)
        else:
            for item in to_read:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    return []
                _consume(_read_one(item))
    finally:
        if cache_path is not None:
            if not cancelled:
                stale = [k for k in dim_cache if k not in seen_rels]
                if stale:
                    for k in stale:
                        del dim_cache[k]
                    cache_dirty = True
            if cache_dirty:
                _save_png_dims_cache(cache_path, dim_cache)

    if progress_cb is not None and total > 0:
        progress_cb(total, total, len(results), last_rel)

    results.sort(key=lambda e: (-e.size_bytes, e.rel_path.casefold()))
    return results


def optimize_png_file(png_path: Path, *, max_dim: int = 512) -> int:
    """Downscale/recompress png_path atomically if result is smaller; return bytes saved."""
    raw = png_path.read_bytes()
    orig_len = len(raw)
    if orig_len == 0:
        return 0

    img = QImage()
    if not img.loadFromData(raw) or img.isNull():
        return 0

    if max_dim > 0 and max(img.width(), img.height()) > max_dim:
        img = img.scaled(
            max_dim,
            max_dim,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

    best: bytes | None = None
    for q in (0, -1):
        ba = QBuffer()
        ba.open(QIODevice.OpenModeFlag.WriteOnly)
        ok = img.save(ba, "PNG", q)
        ba.close()
        if ok:
            cand = bytes(ba.data())
            if cand and (best is None or len(cand) < len(best)):
                best = cand

    if best is None or len(best) >= orig_len:
        return 0

    write_bytes_atomic(png_path, best)
    return orig_len - len(best)


def find_chdman_executable(custom_path: str = "") -> Path | None:
    """Locate chdman binary from custom path, PATH, tools/, or common install locations."""
    candidates: list[Path] = []
    if custom_path.strip():
        candidates.append(Path(custom_path.strip()))
    which_hit = shutil.which("chdman")
    if which_hit:
        candidates.append(Path(which_hit))
    candidates.extend(
        [
            PROJECT_ROOT / "bin" / "chdman.exe",
            PROJECT_ROOT / "bin" / "chdman",
            PROJECT_ROOT / "tools" / "chdman.exe",
            PROJECT_ROOT / "tools" / "chdman",
            Path(r"C:\MAME\chdman.exe"),
        ]
    )
    for c in candidates:
        try:
            if c.is_file():
                return c
        except OSError:
            continue
    return None


def resolve_local_rom_path(retroarch_dir: Path, rom_path: str) -> Path | None:
    """Resolve a playlist ROM path (including /media/... console paths) to a local file."""
    outer, _inner = split_archive_rom_path(rom_path)
    raw = outer.strip()
    if not raw:
        return None

    ra_dir = Path(retroarch_dir)
    ra_resolved = ra_dir.resolve()
    direct = Path(raw)
    if direct.is_absolute():
        try:
            if direct.is_file():
                return direct
        except OSError:
            pass
    else:
        rel_in_ra = ra_dir / direct
        try:
            if rel_in_ra.resolve().is_relative_to(ra_resolved) and rel_in_ra.is_file():
                return rel_in_ra
        except OSError:
            pass

    posix_raw = raw.replace("\\", "/")
    for prefix in (
        "/media/retroarch/",
        "/retroarch/",
        "sdmc:/retroarch/",
        "ux0:/data/retroarch/",
        "sd:/retroarch/",
        "mass:/retroarch/",
        "ms0:/psp/game/retroarch/",
        "/dev_hdd0/game/ssne10000/usrdir/",
    ):
        if posix_raw.casefold().startswith(prefix):
            cand = ra_dir / Path(posix_raw[len(prefix) :].lstrip("/"))
            try:
                if cand.resolve().is_relative_to(ra_resolved) and cand.is_file():
                    return cand
            except OSError:
                pass
    if posix_raw.casefold().startswith("/media/"):
        rel = posix_raw[len("/media/") :].lstrip("/")
        media_root = ra_dir.parent.resolve()
        cand = ra_dir.parent / Path(rel)
        try:
            if cand.resolve().is_relative_to(media_root) and cand.is_file():
                return cand
        except OSError:
            pass
    return None


def parse_cue_referenced_files(cue_path: Path) -> list[Path]:
    """Extract existing track files strictly contained within cue_path.parent."""
    try:
        text = cue_path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return []
    names: list[str] = []
    for line in text.splitlines():
        m = _CUE_FILE_QUOTED_RE.match(line) or _CUE_FILE_UNQUOTED_RE.match(line)
        if m:
            names.append(m.group(1).strip())

    parent_resolved = cue_path.parent.resolve()
    seen: set[Path] = set()
    files: list[Path] = []
    for name in names:
        cand = cue_path.parent / Path(name.replace("\\", "/"))
        try:
            cand_resolved = cand.resolve()
            if not cand_resolved.is_relative_to(parent_resolved):
                continue
        except OSError:
            continue
        if cand.is_file():
            if cand_resolved not in seen:
                seen.add(cand_resolved)
                files.append(cand)
        else:
            target_cf = cand.name.casefold()
            try:
                with os.scandir(cand.parent) as it:
                    for entry in it:
                        if entry.name.casefold() == target_cf and entry.is_file():
                            found = Path(entry.path)
                            found_res = found.resolve()
                            if found_res.is_relative_to(parent_resolved) and found_res not in seen:
                                seen.add(found_res)
                                files.append(found)
                            break
            except OSError:
                pass
    return files


def scan_convertible_disc_images(
    retroarch_dir: Path,
    playlists: Sequence[PlaylistInfo],
    *,
    progress_cb: Callable[[int, int, int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[ConvertibleDiscEntry]:
    """Scan playlists for local .cue disc images eligible for CHD conversion."""
    ra_dir = Path(retroarch_dir)
    existing_cf = {d.casefold(): d for d in list_config_core_dirs(ra_dir)}
    info_cache: dict[str, str] = {}
    mtp_idx = load_mtp_rom_index(ra_dir)
    out: list[ConvertibleDiscEntry] = []
    seen_cues: set[Path] = set()
    seen_remote_cues: set[str] = set()
    total_pl = len(playlists)
    for pl_idx, pl in enumerate(playlists, start=1):
        if cancel_event is not None and cancel_event.is_set():
            return []
        pl_core = detect_core_dir_for_playlist(ra_dir, pl)
        for game in pl.games:
            if cancel_event is not None and cancel_event.is_set():
                return []
            outer_raw, _inner = split_archive_rom_path(game.path)
            if not outer_raw.strip().lower().endswith(".cue"):
                continue
            local_rom = resolve_local_rom_path(ra_dir, game.path)
            if local_rom is None and mtp_idx is not None and mtp_rom_exists(mtp_idx, game.path):
                files_cf = mtp_idx.get("files_cf") or {}
                norm_key = outer_raw.strip().replace("\\", "/")
                if norm_key.casefold().startswith("sdmc:/"):
                    norm_key = norm_key[5:]
                if not norm_key.startswith("/"):
                    norm_key = "/" + norm_key
                hit = files_cf.get(norm_key.casefold())
                if hit is None or hit[0].casefold() in seen_remote_cues:
                    continue
                actual_remote, cue_sz = hit
                seen_remote_cues.add(actual_remote.casefold())
                remote_dir = posixpath.dirname(actual_remote).casefold()
                cue_stem_cf = posixpath.splitext(posixpath.basename(actual_remote))[0].casefold()
                est_total = cue_sz
                for _f_cf, (f_path, f_sz) in files_cf.items():
                    if posixpath.dirname(f_path).casefold() != remote_dir:
                        continue
                    low_name = posixpath.basename(f_path).casefold()
                    if low_name.endswith((".bin", ".img", ".wav")) and (
                        low_name.startswith(cue_stem_cf) or cue_stem_cf in low_name
                    ):
                        est_total += f_sz
                g_core = detect_core_dir_for_game(
                    ra_dir,
                    pl,
                    game,
                    pl_core,
                    existing_cf=existing_cf,
                    info_cache=info_cache,
                    playlist_default_core_dir=pl_core,
                )
                out.append(
                    ConvertibleDiscEntry(
                        playlist_path=pl.file_path,
                        playlist_name=pl.name,
                        game_label=game.label,
                        rom_path_in_lpl=game.path,
                        local_cue_path=Path(posixpath.basename(actual_remote)),
                        related_files=[],
                        total_bytes=est_total,
                        core_dir=g_core,
                        is_mtp=True,
                        remote_cue_path=actual_remote,
                        mtp_device=str(mtp_idx.get("device_name") or ""),
                        mtp_storage=str(mtp_idx.get("storage_name") or ""),
                    )
                )
                continue
            if local_rom is None or local_rom.suffix.lower() != ".cue":
                continue
            try:
                rom_res = local_rom.resolve()
            except OSError:
                continue
            if rom_res in seen_cues:
                continue
            seen_cues.add(rom_res)
            tracks = parse_cue_referenced_files(local_rom)
            try:
                total = local_rom.stat().st_size + sum(t.stat().st_size for t in tracks)
            except OSError:
                continue
            g_core = detect_core_dir_for_game(
                ra_dir,
                pl,
                game,
                pl_core,
                existing_cf=existing_cf,
                info_cache=info_cache,
                playlist_default_core_dir=pl_core,
            )
            out.append(
                ConvertibleDiscEntry(
                    playlist_path=pl.file_path,
                    playlist_name=pl.name,
                    game_label=game.label,
                    rom_path_in_lpl=game.path,
                    local_cue_path=local_rom,
                    related_files=tracks,
                    total_bytes=total,
                    core_dir=g_core,
                )
            )
        if progress_cb is not None:
            progress_cb(pl_idx, total_pl, len(out), pl.name)
    return out


def _convert_mtp_disc_to_chd(
    entry: ConvertibleDiscEntry,
    retroarch_dir: Path,
    chdman_exe: Path,
    *,
    remove_sources: bool = False,
    overwrite: bool = False,
    cancel_event: threading.Event | None = None,
    timeout_sec: float | None = 1800.0,
    playlist_paths: Sequence[Path] | None = None,
    log_cb: Callable[[str, bool], None] | None = None,
) -> tuple[Path, int]:
    """Download .cue/.bin from MTP to temp cache, convert to .chd, upload to MTP, update .lpl, optionally delete remote sources."""
    import tempfile

    if not entry.mtp_device or not entry.mtp_storage or not entry.remote_cue_path:
        raise RuntimeError("Missing MTP device/path metadata for CHD conversion.")
    storage = MtpStorage(entry.mtp_device, entry.mtp_storage)
    remote_dir = posixpath.dirname(entry.remote_cue_path)
    cue_name = posixpath.basename(entry.remote_cue_path)
    chd_name = posixpath.splitext(cue_name)[0] + ".chd"
    remote_chd_path = f"{remote_dir}/{chd_name}" if remote_dir else f"/{chd_name}"

    with tempfile.TemporaryDirectory(prefix="rac_mtp_chd_") as stage_str:
        stage_dir = Path(stage_str)
        if log_cb is not None:
            log_cb(f"MTP pull: {cue_name}", False)
        pulled_cues = pull_mtp_files(storage, [entry.remote_cue_path], stage_dir)
        local_cue = stage_dir / cue_name
        if not local_cue.is_file() and pulled_cues:
            local_cue = pulled_cues[0]
        if not local_cue.is_file():
            raise FileNotFoundError(f"Failed to pull {entry.remote_cue_path} from MTP.")

        raw_text = local_cue.read_text(encoding="utf-8-sig", errors="replace")
        track_names: list[str] = []
        seen_t: set[str] = set()
        for pat in (_CUE_FILE_QUOTED_RE, _CUE_FILE_UNQUOTED_RE):
            for m in pat.finditer(raw_text):
                ref = (m.group(1) or "").strip()
                if not ref:
                    continue
                tname = posixpath.basename(ref.replace("\\", "/"))
                if tname and tname.casefold() not in seen_t:
                    seen_t.add(tname.casefold())
                    track_names.append(tname)

        remote_tracks = [
            f"{remote_dir}/{tn}" if remote_dir else f"/{tn}" for tn in track_names
        ]
        if remote_tracks:
            if log_cb is not None:
                log_cb(f"MTP pull tracks ({len(remote_tracks)})...", False)
            pull_mtp_files(storage, remote_tracks, stage_dir)

        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("Cancelled")

        local_tracks = [stage_dir / tn for tn in track_names if (stage_dir / tn).is_file()]
        staged_entry = ConvertibleDiscEntry(
            playlist_path=entry.playlist_path,
            playlist_name=entry.playlist_name,
            game_label=entry.game_label,
            rom_path_in_lpl=entry.rom_path_in_lpl,
            local_cue_path=local_cue,
            related_files=local_tracks,
            total_bytes=entry.total_bytes,
            core_dir=entry.core_dir,
            is_mtp=False,
        )
        chd_local, _ = convert_disc_to_chd(
            staged_entry,
            retroarch_dir,
            chdman_exe,
            remove_sources=False,
            overwrite=True,
            cancel_event=cancel_event,
            timeout_sec=timeout_sec,
            playlist_paths=playlist_paths,
            log_cb=log_cb,
        )
        chd_size = chd_local.stat().st_size if chd_local.is_file() else 0
        if chd_size <= 0:
            raise RuntimeError(f"Generated CHD is empty: {chd_local}")

        if log_cb is not None:
            log_cb(f"MTP push: {chd_local.name}", False)
        push_mtp_files_to_dir(storage, remote_dir, [chd_local])

        ra_dir = Path(retroarch_dir)
        mtp_idx = load_mtp_rom_index(ra_dir)
        if mtp_idx is not None:
            files_map = {
                actual: sz for actual, sz in (mtp_idx.get("files_cf") or {}).values()
            }
            files_map[remote_chd_path] = chd_size
            if remove_sources:
                to_delete = [entry.remote_cue_path, *remote_tracks]
                if log_cb is not None:
                    log_cb(f"MTP delete sources ({len(to_delete)})...", False)
                delete_mtp_files(storage, to_delete)
                del_cf = {p.casefold() for p in to_delete}
                files_map = {k: v for k, v in files_map.items() if k.casefold() not in del_cf}
            save_mtp_rom_index(
                ra_dir,
                storage,
                str(mtp_idx.get("roms_root") or "/roms"),
                files_map,
            )
        elif remove_sources:
            delete_mtp_files(storage, [entry.remote_cue_path, *remote_tracks])

        return Path(remote_chd_path), chd_size


def convert_disc_to_chd(
    entry: ConvertibleDiscEntry,
    retroarch_dir: Path,
    chdman_exe: Path,
    *,
    remove_sources: bool = False,
    overwrite: bool = False,
    cancel_event: threading.Event | None = None,
    timeout_sec: float | None = 1800.0,
    playlist_paths: Sequence[Path] | None = None,
    log_cb: Callable[[str, bool], None] | None = None,
) -> tuple[Path, int]:
    """Convert .cue/.bin entry to .chd, update referencing .lpl paths, and optionally delete source files."""
    if entry.is_mtp:
        return _convert_mtp_disc_to_chd(
            entry,
            retroarch_dir,
            chdman_exe,
            remove_sources=remove_sources,
            overwrite=overwrite,
            cancel_event=cancel_event,
            timeout_sec=timeout_sec,
            playlist_paths=playlist_paths,
            log_cb=log_cb,
        )
    cue_path = entry.local_cue_path
    target_chd = cue_path.with_suffix(".chd")
    if not overwrite and target_chd.is_file():
        try:
            existing_size = target_chd.stat().st_size
        except OSError:
            existing_size = 0
        if existing_size > 0:
            raise FileExistsError(f"CHD already exists: {target_chd}")
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("Cancelled")

    tmp_chd = target_chd.parent / f".tmp.{os.getpid()}.{uuid.uuid4().hex[:8]}.chd"
    cmd = [str(chdman_exe), "createcd", "-i", str(cue_path), "-o", str(tmp_chd)]

    try:
        output_tail: deque[str] = deque(maxlen=60)
        stderr_out = ""
        if subprocess.run is not _ORIG_SUBPROCESS_RUN:
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            rc = proc.returncode
            stderr_out = proc.stderr or proc.stdout or ""
            if log_cb is not None and stderr_out:
                for line in stderr_out.splitlines():
                    stripped = line.strip()
                    if stripped:
                        log_cb(stripped, False)
        else:
            popen = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            stream = getattr(popen, "stdout", None)
            reader_thread: threading.Thread | None = None
            if stream is not None:
                reader_thread = threading.Thread(
                    target=_drain_chdman_stream,
                    args=(stream, output_tail, log_cb),
                    daemon=True,
                )
                reader_thread.start()

            def _stop_popen() -> None:
                if popen.poll() is None:
                    popen.terminate()
                    try:
                        popen.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        if hasattr(popen, "kill"):
                            popen.kill()
                            popen.wait(timeout=2)
                if reader_thread is not None:
                    reader_thread.join(timeout=1.0)
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass

            deadline = (time.monotonic() + timeout_sec) if timeout_sec else None
            try:
                while True:
                    rc = popen.poll()
                    if rc is not None:
                        if reader_thread is not None:
                            reader_thread.join(timeout=2.0)
                            try:
                                stream.close()
                            except OSError:
                                pass
                            stderr_out = "\n".join(output_tail)
                        else:
                            stdout_s, stderr_s = popen.communicate()
                            raw_err = stderr_s or stdout_s or ""
                            stderr_out = (
                                raw_err.decode("utf-8", errors="replace")
                                if isinstance(raw_err, (bytes, bytearray))
                                else raw_err
                            )
                        break
                    if cancel_event is not None and cancel_event.is_set():
                        _stop_popen()
                        raise RuntimeError("Cancelled")
                    if deadline is not None and time.monotonic() > deadline:
                        _stop_popen()
                        raise TimeoutError(f"chdman timed out for {cue_path.name}")
                    time.sleep(0.1)
            except BaseException:
                _stop_popen()
                raise

        if rc != 0 or not tmp_chd.is_file() or tmp_chd.stat().st_size == 0:
            summary = summarize_chdman_error(output_tail if output_tail else stderr_out)
            raise RuntimeError(f"chdman failed (code {rc}): {summary}")
        tmp_chd.replace(target_chd)
    finally:
        if tmp_chd.exists():
            tmp_chd.unlink(missing_ok=True)

    # Collect entry playlist and any sibling playlists in RetroArch referencing the same .cue
    lpl_candidates: list[Path] = [entry.playlist_path]
    seen_lpls: set[Path] = {entry.playlist_path.resolve()}
    extra_lpls = playlist_paths if playlist_paths is not None else sorted(
        (Path(retroarch_dir) / "playlists").glob("*.lpl")
    )
    for lp in extra_lpls:
        try:
            lp_res = Path(lp).resolve()
            if lp_res not in seen_lpls and Path(lp).is_file():
                seen_lpls.add(lp_res)
                lpl_candidates.append(Path(lp))
        except OSError:
            continue

    base_stem = cue_path.stem
    updated_primary = False
    cue_resolved = cue_path.resolve()
    ra_dir = Path(retroarch_dir)
    for lpl_path in lpl_candidates:
        if not lpl_path.is_file():
            continue
        doc = load_playlist_document(lpl_path)
        changed = False
        for item in doc.items:
            same_raw = item.path.casefold() == entry.rom_path_in_lpl.casefold()
            same_local = False
            if not same_raw and item.path.lower().endswith(".cue"):
                resolved_item = resolve_local_rom_path(ra_dir, item.path)
                if resolved_item is not None:
                    try:
                        same_local = resolved_item.resolve() == cue_resolved
                    except OSError:
                        same_local = False
            if same_raw or same_local:
                if item.path.lower().endswith(".cue"):
                    item.path = item.path[:-4] + ".chd"
                else:
                    parent_p = posixpath.dirname(item.path.replace("\\", "/"))
                    item.path = f"{parent_p}/{target_chd.name}" if parent_p else target_chd.name
                changed = True
        if changed:
            save_playlist_document(doc)
            if lpl_path.resolve() == entry.playlist_path.resolve():
                updated_primary = True

    if (
        remove_sources
        and updated_primary
        and target_chd.is_file()
        and target_chd.stat().st_size > 0
    ):
        cue_parent_res = cue_path.parent.resolve()
        cue_path.unlink(missing_ok=True)
        for rel_file in entry.related_files:
            try:
                if not rel_file.resolve().is_relative_to(cue_parent_res):
                    continue
            except OSError:
                continue
            if rel_file != target_chd and (
                rel_file.stem.casefold() == base_stem.casefold()
                or rel_file.suffix.lower() in (".bin", ".iso", ".img", ".wav")
            ):
                rel_file.unlink(missing_ok=True)

    chd_size = target_chd.stat().st_size if target_chd.is_file() else 0
    return target_chd, max(0, entry.total_bytes - chd_size)
