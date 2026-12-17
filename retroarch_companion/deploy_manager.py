"""Device deployment workflow: Analyze -> Review -> Deploy -> Verify for target RetroArch profiles."""

from __future__ import annotations

import logging
import os
import shutil
import threading
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .bios_manager import scan_bios_status
from .models import THUMB_TYPES, PlaylistInfo
from .playlist_manager import load_playlist_document
from .playlist_parser import parse_playlist, sanitize_thumbnail_name
from .profile_manager import export_playlist_for_profile

logger = logging.getLogger(__name__)


def _copy_file_atomic(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


@dataclass(frozen=True, slots=True)
class DeployFileTask:
    """One asset file (thumbnail, overlay, or BIOS) queued for device deployment."""

    kind: str  # "thumbnail" | "overlay" | "bios"
    src: Path
    rel_dst: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class DeployOptions:
    """Parameters for deploying playlists and their required assets to a target RetroArch directory."""

    source_ra_dir: Path
    dest_ra_dir: Path
    playlist_files: list[Path]
    src_roms_prefix: str = ""
    dst_roms_prefix: str = ""
    target_cores_prefix: str = ""
    target_core_ext: str = ""
    strip_km_prefix: bool = True
    include_thumbnails: bool = True
    include_overlays: bool = False
    include_bios: bool = True
    overwrite: bool = False


@dataclass(slots=True)
class DeployPlan:
    """Pre-flight plan listing playlists and exact asset files to deploy."""

    options: DeployOptions
    playlists: list[Path] = field(default_factory=list)
    file_tasks: list[DeployFileTask] = field(default_factory=list)
    total_bytes: int = 0
    counts_by_kind: dict[str, int] = field(default_factory=dict)


@dataclass(slots=True)
class DeploySummary:
    """Outcome and post-deploy verification counts."""

    playlists_written: int = 0
    files_copied: int = 0
    files_skipped: int = 0
    verified_ok: int = 0
    verified_failed: int = 0
    cancelled: bool = False
    errors: list[str] = field(default_factory=list)


def _ensure_within(base_dir: Path, target: Path) -> Path:
    base_res = base_dir.resolve()
    target_res = target.resolve()
    try:
        target_res.relative_to(base_res)
    except ValueError as exc:
        raise ValueError(f"Refusing path outside target directory: {target}") from exc
    return target_res


def _add_task(
    tasks: dict[str, DeployFileTask],
    kind: str,
    src: Path,
    rel_dst: str,
) -> None:
    if not src.is_file():
        return
    key = rel_dst.replace("\\", "/").casefold()
    if key in tasks:
        return
    try:
        size = src.stat().st_size
    except OSError:
        return
    tasks[key] = DeployFileTask(
        kind=kind,
        src=src,
        rel_dst=rel_dst.replace("\\", "/"),
        size_bytes=size,
    )


def plan_device_deploy(options: DeployOptions) -> DeployPlan:
    """Analyze selected playlists and collect only the thumbnails, overlays, and BIOS they need."""
    src_ra = Path(options.source_ra_dir)
    valid_pls = [Path(p) for p in options.playlist_files if Path(p).is_file()]
    tasks_map: dict[str, DeployFileTask] = {}
    all_sanitized_cf: set[str] = set()
    parsed_playlists: list[PlaylistInfo] = []

    for lpl in valid_pls:
        pl_name = lpl.stem
        try:
            doc = load_playlist_document(lpl)
        except Exception:
            continue

        sanitized_names = [sanitize_thumbnail_name(it.label) for it in doc.items if it.label]
        all_sanitized_cf.update(n.casefold() for n in sanitized_names)

        if options.include_thumbnails:
            for ttype in THUMB_TYPES:
                tdir = src_ra / "thumbnails" / pl_name / ttype
                if not tdir.is_dir():
                    continue
                for san in sanitized_names:
                    png = tdir / f"{san}.png"
                    if png.is_file():
                        _add_task(
                            tasks_map,
                            "thumbnail",
                            png,
                            f"thumbnails/{pl_name}/{ttype}/{san}.png",
                        )

        if options.include_bios:
            try:
                games = parse_playlist(lpl)
                parsed_playlists.append(PlaylistInfo(name=pl_name, file_path=lpl, games=games))
            except Exception:
                pass

    if options.include_overlays and all_sanitized_cf:
        for ov_folder in ("overlays", "overlay"):
            ov_root = src_ra / ov_folder
            if not ov_root.is_dir():
                continue
            for walk_root, _dirs, files in os.walk(ov_root):
                wp = Path(walk_root)
                for fname in files:
                    p = wp / fname
                    if p.suffix.lower() not in (".cfg", ".png"):
                        continue
                    if p.stem.casefold() in all_sanitized_cf:
                        rel = p.relative_to(src_ra).as_posix()
                        _add_task(tasks_map, "overlay", p, rel)

    if options.include_bios and parsed_playlists:
        try:
            sys_dir, bios_statuses = scan_bios_status(src_ra, parsed_playlists)
            for st in bios_statuses:
                if st.actual_path is not None and st.actual_path.is_file():
                    try:
                        rel = st.actual_path.relative_to(src_ra).as_posix()
                    except ValueError:
                        try:
                            rel_in_sys = st.actual_path.relative_to(sys_dir).as_posix()
                            rel = f"system/{rel_in_sys}"
                        except ValueError:
                            rel = f"system/{st.actual_path.name}"
                    if (
                        st.actual_path.parent == sys_dir
                        or rel.startswith("system/")
                        or rel.startswith("cores/system/")
                    ):
                        _add_task(tasks_map, "bios", st.actual_path, rel)
        except Exception as exc:
            logger.warning("BIOS scan during device deploy planning failed: %s", exc)

    tasks = sorted(tasks_map.values(), key=lambda t: (t.kind, t.rel_dst.casefold()))
    counts = dict(Counter(t.kind for t in tasks))
    total_bytes = sum(t.size_bytes for t in tasks)
    return DeployPlan(
        options=options,
        playlists=valid_pls,
        file_tasks=tasks,
        total_bytes=total_bytes,
        counts_by_kind=counts,
    )


def execute_device_deploy(
    plan: DeployPlan,
    *,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> DeploySummary:
    """Deploy converted playlists and assets to dest_ra_dir, then verify all deployed files."""
    opts = plan.options
    dst_ra = Path(opts.dest_ra_dir)
    dst_pl_dir = dst_ra / "playlists"
    dst_pl_dir.mkdir(parents=True, exist_ok=True)

    summary = DeploySummary()
    total_steps = max(1, len(plan.playlists) + len(plan.file_tasks))
    done = 0
    written_playlists: list[Path] = []
    copied_or_kept: list[tuple[Path, int]] = []

    for lpl in plan.playlists:
        if cancel_event is not None and cancel_event.is_set():
            summary.cancelled = True
            return summary
        done += 1
        if progress_cb is not None:
            progress_cb(done, total_steps, lpl.name)
        try:
            dst_lpl = _ensure_within(dst_pl_dir, dst_pl_dir / lpl.name)
            export_playlist_for_profile(
                lpl,
                dst_lpl,
                src_roms_prefix=opts.src_roms_prefix,
                dst_roms_prefix=opts.dst_roms_prefix,
                target_cores_prefix=opts.target_cores_prefix,
                target_core_ext=opts.target_core_ext,
                strip_km_prefix=opts.strip_km_prefix,
            )
            summary.playlists_written += 1
            written_playlists.append(dst_lpl)
        except Exception as exc:
            summary.errors.append(f"{lpl.name}: {exc}")

    for task in plan.file_tasks:
        if cancel_event is not None and cancel_event.is_set():
            summary.cancelled = True
            return summary
        done += 1
        if progress_cb is not None:
            progress_cb(done, total_steps, task.rel_dst)
        try:
            dst_file = _ensure_within(dst_ra, dst_ra / Path(task.rel_dst))
            if dst_file.is_file() and not opts.overwrite:
                summary.files_skipped += 1
                try:
                    copied_or_kept.append((dst_file, dst_file.stat().st_size))
                except OSError:
                    pass
                continue
            _copy_file_atomic(task.src, dst_file)
            summary.files_copied += 1
            copied_or_kept.append((dst_file, task.size_bytes))
        except Exception as exc:
            summary.errors.append(f"{task.rel_dst}: {exc}")

    # Verification pass
    for dst_lpl in written_playlists:
        if dst_lpl.is_file() and dst_lpl.stat().st_size > 0:
            summary.verified_ok += 1
        else:
            summary.verified_failed += 1
            summary.errors.append(f"Verify failed: {dst_lpl.name}")

    for dst_file, expected_size in copied_or_kept:
        try:
            if dst_file.is_file() and dst_file.stat().st_size == expected_size:
                summary.verified_ok += 1
            else:
                summary.verified_failed += 1
                summary.errors.append(f"Verify size mismatch: {dst_file.name}")
        except OSError as exc:
            summary.verified_failed += 1
            summary.errors.append(f"Verify error {dst_file.name}: {exc}")

    return summary
