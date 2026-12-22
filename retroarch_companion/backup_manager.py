"""7-Zip backup discovery and archiving helpers for RetroArch / Retroboot."""

from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import uuid
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from .config import PROJECT_ROOT
from .i18n import tr

_PROGRESS_PCT_RE = re.compile(r"(\d{1,3})%")

_BACKUP_SPECS: tuple[tuple[str, str, str, list[str], bool], ...] = (
    (
        "saves",
        "Сохранения игр (saves / savefiles)",
        "Внутриигровые сохранения (.srm, .mcr и др.)",
        ["saves", "savefiles", "cores/savefiles"],
        True,
    ),
    (
        "states",
        "Быстрые сохранения (states / savestates)",
        "Слоты быстрого сохранения RetroArch",
        ["states", "savestates", "cores/savestates"],
        True,
    ),
    (
        "config",
        "Конфиги ядер, оверлеев и опций (config / remaps)",
        "Папка config/: настройки ядер (.opt), конфиги игр (.cfg), ремапы и глобальные пресеты",
        ["config", "remaps"],
        True,
    ),
    (
        "playlists",
        "Плейлисты и история (playlists)",
        "Файлы *.lpl, избранное и история запусков",
        ["playlists", "content_favorites.lpl", "content_history.lpl"],
        True,
    ),
    (
        "retroarch_cfg",
        "Основной конфиг (retroarch.cfg)",
        "Главный конфигурационный файл RetroArch и глобальные опции ядер",
        ["retroarch.cfg", "retroarch-core-options.cfg", "retroarch-salamander.cfg"],
        True,
    ),
    (
        "cheats_autoconfig",
        "Читы и геймпады (cheats / autoconfig)",
        "Чит-коды и профили контроллеров",
        ["cheats", "autoconfig"],
        True,
    ),
    (
        "shaders",
        "Шейдеры (shaders)",
        "Каталог шейдеров и пресетов GLSL/SLang",
        ["shaders"],
        False,
    ),
    (
        "overlay",
        "Оверлеи и рамки (overlay / overlays)",
        "Папка GameBezels, системные рамки и .cfg оверлеев",
        ["overlay", "overlays"],
        False,
    ),
    (
        "thumbnails",
        "Эскизы и обложки (thumbnails)",
        "Скачанные скриншоты, титульники и боксарты",
        ["thumbnails"],
        False,
    ),
    (
        "system",
        "BIOS и системные файлы (system)",
        "Файлы BIOS и системные данные ядер",
        ["system", "cores/system"],
        False,
    ),
)


@dataclass(slots=True)
class BackupCategory:
    """Selectable backup category with pre-calculated file count and byte size."""

    key: str
    label: str
    description: str
    rel_paths: list[str]
    total_bytes: int
    file_count: int
    default_checked: bool


def find_7z_executable() -> Path | None:
    """Locate 7z/7za/7zr/7zz CLI executable in bin/, on PATH, or standard Windows install paths."""
    bin_dir = PROJECT_ROOT / "bin"
    for name in ("7za.exe", "7z.exe", "7zr.exe", "7za", "7z", "7zr", "7zz"):
        candidate = bin_dir / name
        if candidate.is_file():
            return candidate
    for name in ("7z", "7zz", "7za", "7zr"):
        found = shutil.which(name)
        if found:
            return Path(found)
    for candidate in (
        Path(r"C:\Program Files\7-Zip\7z.exe"),
        Path(r"C:\Program Files (x86)\7-Zip\7z.exe"),
    ):
        if candidate.is_file():
            return candidate
    return None


def _calc_path_stats(
    path: Path,
    is_cancelled: Callable[[], bool] | None = None,
) -> tuple[int, int]:
    """Return (total_bytes, file_count) for a regular file or directory tree."""
    try:
        if path.is_file():
            return path.stat().st_size, 1
        if not path.is_dir():
            return 0, 0
    except OSError:
        return 0, 0

    total_bytes = 0
    file_count = 0
    stack: list[Path] = [path]
    while stack:
        if is_cancelled and is_cancelled():
            raise InterruptedError(tr("Сканирование отменено"))
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total_bytes += entry.stat().st_size
                            file_count += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total_bytes, file_count


def discover_backup_categories(
    retroarch_dir: Path,
    is_cancelled: Callable[[], bool] | None = None,
) -> list[BackupCategory]:
    """Inspect retroarch_dir and return available backup categories with disk sizes."""
    ra_dir = Path(retroarch_dir)
    if not ra_dir.is_dir():
        return []

    categories: list[BackupCategory] = []
    for key, label, desc, candidates, default_checked in _BACKUP_SPECS:
        if is_cancelled and is_cancelled():
            raise InterruptedError(tr("Сканирование отменено"))
        existing_rels: list[str] = []
        cat_bytes = 0
        cat_files = 0
        for rel in candidates:
            target = ra_dir / rel
            if target.exists():
                existing_rels.append(rel)
                b, f = _calc_path_stats(target, is_cancelled=is_cancelled)
                cat_bytes += b
                cat_files += f
        if existing_rels:
            categories.append(
                BackupCategory(
                    key=key,
                    label=tr(label),
                    description=tr(desc),
                    rel_paths=existing_rels,
                    total_bytes=cat_bytes,
                    file_count=cat_files,
                    default_checked=default_checked,
                )
            )
    return categories


def _has_symlink_between(path: Path, root: Path) -> bool:
    """Return True if path or any ancestor strictly below root is a symlink."""
    cur = path
    while cur != root and cur != cur.parent:
        try:
            if cur.is_symlink():
                return True
        except OSError:
            return True
        cur = cur.parent
    return False


def _is_subpath(child: Path, parent: Path) -> bool:
    try:
        return child.resolve().is_relative_to(parent.resolve())
    except (OSError, ValueError):
        return False


def _read_stdout_chunk(stream) -> bytes:
    if hasattr(stream, "read1"):
        return stream.read1(256)
    return stream.read(256)


def create_7z_backup(
    retroarch_dir: Path,
    rel_paths: list[str],
    dest_archive: Path,
    seven_zip_exe: Path | None = None,
    on_progress: Callable[[int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> Path:
    """Archive selected relative paths under retroarch_dir into dest_archive (.7z)."""
    ra_dir = Path(retroarch_dir).resolve()
    if not ra_dir.is_dir():
        raise FileNotFoundError(tr("Папка RetroArch не найдена: {path}", path=ra_dir))

    existing_rels: list[Path] = []
    for raw_rel in rel_paths:
        rel_path = Path(raw_rel)
        if rel_path.is_absolute():
            raise ValueError(tr("Путь бэкапа должен быть относительным к папке RetroArch."))
        src_path = (ra_dir / rel_path).resolve()
        if not src_path.is_relative_to(ra_dir):
            raise ValueError(tr("Путь бэкапа выходит за пределы папки RetroArch: {path}", path=raw_rel))
        rel_path = src_path.relative_to(ra_dir)
        rel_str = str(rel_path)
        if not rel_str or rel_str.startswith(("-", "@")) or (rel_path.parts and rel_path.parts[0].startswith(("-", "@"))):
            raise ValueError(tr("Небезопасное имя пути для 7-Zip: {path}", path=raw_rel))
        if src_path.exists():
            existing_rels.append(rel_path)

    exe = seven_zip_exe or find_7z_executable()
    if exe is None or not Path(exe).is_file():
        raise RuntimeError(
            tr("7-Zip (7z.exe) не найден. Установите 7-Zip в стандартную папку или добавьте в PATH.")
        )

    if not existing_rels:
        raise ValueError(tr("Не выбрано ни одного существующего файла или каталога для бэкапа."))

    dest = Path(dest_archive).resolve()
    for rel in existing_rels:
        src_path = (ra_dir / rel).resolve()
        if src_path.is_dir() and _is_subpath(dest, src_path):
            raise ValueError(
                tr("Нельзя сохранить архив внутрь папки, которая сама включена в бэкап.")
            )

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_archive = (
        dest.parent / f".{dest.stem}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp.7z"
    )

    cmd = [
        str(exe),
        "a",
        "-t7z",
        "-mx=5",
        "-mmt=on",
        "-bsp1",
        "-sccUTF-8",
        "-y",
        "--",
        str(tmp_archive),
        *(str(rel) for rel in existing_rels),
    ]
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        cmd,
        cwd=str(ra_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=creation_flags,
    )

    last_lines: list[str] = []
    last_pct = -1
    buf = b""
    chunks: queue.Queue[bytes | None] = queue.Queue()

    def _read_output() -> None:
        assert proc.stdout is not None
        try:
            while True:
                chunk = _read_stdout_chunk(proc.stdout)
                if not chunk:
                    break
                chunks.put(chunk)
        except (OSError, ValueError):
            pass
        finally:
            chunks.put(None)

    reader = threading.Thread(target=_read_output, name="7z-output-reader", daemon=True)
    reader.start()
    try:
        while True:
            if is_cancelled and is_cancelled():
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2)
                raise InterruptedError(tr("Создание бэкапа отменено"))

            try:
                chunk = chunks.get(timeout=0.1)
            except queue.Empty:
                continue
            if chunk is None:
                break
            buf += chunk
            while True:
                sep_pos = -1
                for sep in (b"\r", b"\n"):
                    idx = buf.find(sep)
                    if idx >= 0 and (sep_pos < 0 or idx < sep_pos):
                        sep_pos = idx
                if sep_pos < 0:
                    break
                raw_line = buf[:sep_pos]
                buf = buf[sep_pos + 1 :]
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                last_lines.append(line)
                if len(last_lines) > 20:
                    last_lines.pop(0)
                m = _PROGRESS_PCT_RE.search(line)
                if m and on_progress is not None:
                    pct = min(100, int(m.group(1)))
                    if pct != last_pct:
                        last_pct = pct
                        on_progress(pct, line)

        if buf.strip():
            line = buf.decode("utf-8", errors="replace").strip()
            if line:
                last_lines.append(line)
                m = _PROGRESS_PCT_RE.search(line)
                if m and on_progress is not None:
                    pct = min(100, int(m.group(1)))
                    if pct != last_pct:
                        last_pct = pct
                        on_progress(pct, line)

        rc = proc.wait()
        if is_cancelled and is_cancelled():
            raise InterruptedError(tr("Создание бэкапа отменено"))
        if rc != 0:
            tail = "\n".join(last_lines[-5:])
            raise RuntimeError(
                tr("7z завершился с кодом {code}.\n{tail}", code=rc, tail=tail).strip()
            )
        tmp_archive.replace(dest)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
        reader.join(timeout=1)
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except OSError:
                pass
        tmp_archive.unlink(missing_ok=True)

    if on_progress is not None:
        on_progress(100, tr("Готово: {name}", name=dest.name))
    return dest


# ---------------------------------------------------------------------------
# Backup archive inspection & safe restore (.7z / .zip)
# ---------------------------------------------------------------------------

@dataclass(slots=True)
class BackupRestoreCategory:
    """Grouped files inside a backup archive available for selective restore."""

    key: str
    label: str
    file_count: int = 0
    total_bytes: int = 0
    members: list[str] = field(default_factory=list)


@dataclass(slots=True)
class BackupRestoreSummary:
    """Outcome of restoring files from a backup archive."""

    restored_files: int = 0
    backed_up_files: int = 0
    skipped_files: int = 0
    safety_backup_dir: Path | None = None
    cancelled: bool = False
    errors: list[str] = field(default_factory=list)


_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")


def _normalize_safe_archive_member(raw_path: str) -> str | None:
    text = (raw_path or "").strip().replace("\\", "/")
    if not text or text.startswith("/") or _DRIVE_PREFIX_RE.match(text):
        return None
    parts = [p for p in text.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None
    return "/".join(parts)


def _categorize_archive_member(rel_path: str) -> tuple[str, str]:
    rel_cf = rel_path.replace("\\", "/").lstrip("/").casefold()
    for key, label, _desc, candidates, _default in _BACKUP_SPECS:
        for cand in candidates:
            cand_cf = cand.replace("\\", "/").strip("/").casefold()
            if rel_cf == cand_cf or rel_cf.startswith(cand_cf + "/"):
                return key, tr(label)
    return "other", tr("Прочие файлы")


def _list_7z_members(archive_path: Path, exe: Path) -> list[tuple[str, int]]:
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        [str(exe), "l", "-slt", "-sccUTF-8", "--", str(archive_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        **kwargs,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            tr("Не удалось прочитать архив (код {code}): {err}", code=proc.returncode, err=(proc.stderr or proc.stdout).strip())
        )

    entries: list[tuple[str, int]] = []
    cur_path = ""
    cur_size = 0
    is_folder = False
    in_items = False

    def _flush() -> None:
        if cur_path and not is_folder:
            norm = _normalize_safe_archive_member(cur_path)
            if norm is not None:
                entries.append((norm, max(0, cur_size)))

    for raw_line in proc.stdout.splitlines():
        line = raw_line.strip()
        if line == "----------":
            in_items = True
            continue
        if not in_items:
            continue
        if not line:
            _flush()
            cur_path = ""
            cur_size = 0
            is_folder = False
            continue
        if line.startswith("Path = "):
            cur_path = line[7:].strip()
        elif line.startswith("Size = "):
            try:
                cur_size = int(line[7:].strip())
            except ValueError:
                cur_size = 0
        elif line.startswith("Folder = "):
            is_folder = line[9:].strip() == "+"
    _flush()
    return entries


def inspect_7z_backup(
    archive_path: Path,
    seven_zip_exe: Path | None = None,
) -> list[BackupRestoreCategory]:
    """Inspect a .7z or .zip backup archive and group safe file entries by category."""
    arch = Path(archive_path)
    if not arch.is_file():
        raise FileNotFoundError(f"Backup archive not found: {arch}")

    raw_entries: list[tuple[str, int]] = []
    if arch.suffix.lower() == ".zip":
        with zipfile.ZipFile(arch, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                norm = _normalize_safe_archive_member(info.filename)
                if norm is not None:
                    raw_entries.append((norm, max(0, info.file_size)))
    else:
        exe = seven_zip_exe or find_7z_executable()
        if exe is None or not Path(exe).is_file():
            raise FileNotFoundError(
                tr("7-Zip (7z.exe) не найден. Установите 7-Zip для работы с .7z архивами.")
            )
        raw_entries = _list_7z_members(arch, Path(exe))

    groups: dict[str, BackupRestoreCategory] = {}
    for rel_path, size_bytes in raw_entries:
        key, label = _categorize_archive_member(rel_path)
        cat = groups.get(key)
        if cat is None:
            cat = BackupRestoreCategory(key=key, label=label)
            groups[key] = cat
        cat.file_count += 1
        cat.total_bytes += size_bytes
        cat.members.append(rel_path)

    order = [spec[0] for spec in _BACKUP_SPECS] + ["other"]
    return [groups[k] for k in order if k in groups]


def restore_7z_backup(
    archive_path: Path,
    retroarch_dir: Path,
    selected_members: Sequence[str],
    *,
    seven_zip_exe: Path | None = None,
    create_safety_backup: bool = True,
    overwrite: bool = True,
    on_progress: Callable[[int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> BackupRestoreSummary:
    """Safely extract selected files from a .7z/.zip backup into retroarch_dir with optional safety backup."""
    arch = Path(archive_path)
    ra_root = Path(retroarch_dir)
    if not arch.is_file():
        raise FileNotFoundError(f"Backup archive not found: {arch}")
    ra_root.mkdir(parents=True, exist_ok=True)

    safe_members: list[str] = []
    for raw in selected_members:
        norm = _normalize_safe_archive_member(raw)
        if norm is not None:
            safe_members.append(norm)
    summary = BackupRestoreSummary()
    if not safe_members:
        return summary

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safety_dir = ra_root / f"_restore_backup_{stamp}"
    used_safety_dir = False

    with tempfile.TemporaryDirectory(prefix="ra_restore_") as tmp_str:
        tmp_root = Path(tmp_str)
        if on_progress is not None:
            on_progress(5, tr("Распаковка архива во временную папку..."))

        if arch.suffix.lower() == ".zip":
            wanted_cf = {m.casefold() for m in safe_members}
            with zipfile.ZipFile(arch, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    norm = _normalize_safe_archive_member(info.filename)
                    if norm is None or norm.casefold() not in wanted_cf:
                        continue
                    dst_tmp = tmp_root / Path(norm)
                    if not _is_subpath(dst_tmp, tmp_root):
                        continue
                    dst_tmp.parent.mkdir(parents=True, exist_ok=True)
                    dst_tmp.write_bytes(zf.read(info))
        else:
            exe = seven_zip_exe or find_7z_executable()
            if exe is None or not Path(exe).is_file():
                raise FileNotFoundError(
                    tr("7-Zip (7z.exe) не найден. Установите 7-Zip для работы с .7z архивами.")
                )
            kwargs: dict = {}
            if os.name == "nt":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                [str(exe), "x", "-y", f"-o{tmp_root}", "--", str(arch)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                **kwargs,
            )
            if proc.returncode != 0:
                raise RuntimeError(
                    tr("7z завершился с кодом {code}.\n{tail}", code=proc.returncode, tail=(proc.stderr or proc.stdout)[-400:])
                )

        total = len(safe_members)
        try:
            for idx, rel in enumerate(safe_members, start=1):
                if is_cancelled and is_cancelled():
                    summary.cancelled = True
                    return summary
                if on_progress is not None:
                    pct = 10 + int(90 * idx / max(1, total))
                    on_progress(pct, rel)

                src_file = tmp_root / Path(rel)
                if (
                    _has_symlink_between(src_file, tmp_root)
                    or not src_file.is_file()
                    or not _is_subpath(src_file, tmp_root)
                ):
                    summary.skipped_files += 1
                    continue

                dest_file = ra_root / Path(rel)
                if _has_symlink_between(dest_file, ra_root) or not _is_subpath(dest_file, ra_root):
                    summary.errors.append(f"Unsafe path skipped: {rel}")
                    continue

                if dest_file.is_file() and not overwrite:
                    summary.skipped_files += 1
                    continue

                tmp_dst: Path | None = None
                try:
                    if dest_file.is_file() and create_safety_backup:
                        bak_file = safety_dir / Path(rel)
                        if _is_subpath(bak_file, safety_dir):
                            bak_file.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(dest_file, bak_file)
                            summary.backed_up_files += 1
                            used_safety_dir = True

                    dest_file.parent.mkdir(parents=True, exist_ok=True)
                    tmp_dst = dest_file.parent / f".{dest_file.name}.{uuid.uuid4().hex[:8]}.tmp"
                    shutil.copy2(src_file, tmp_dst)
                    os.replace(tmp_dst, dest_file)
                    tmp_dst = None
                    summary.restored_files += 1
                except Exception as exc:
                    summary.errors.append(f"{rel}: {exc}")
                finally:
                    if tmp_dst is not None:
                        try:
                            tmp_dst.unlink(missing_ok=True)
                        except OSError:
                            pass
        finally:
            if used_safety_dir:
                summary.safety_backup_dir = safety_dir

    if on_progress is not None:
        on_progress(100, tr("Восстановление завершено"))
    return summary
