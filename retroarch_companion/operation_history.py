"""Undo journal for reversible file operations initiated by the application."""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import shutil
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Sequence

from .models import is_filesystem_corruption_error


_LOCKS_GUARD = threading.Lock()
_INDEX_LOCKS: dict[str, threading.RLock] = {}
logger = logging.getLogger(__name__)


def _lock_for(path: Path) -> threading.RLock:
    key = str(path.resolve()).casefold()
    with _LOCKS_GUARD:
        return _INDEX_LOCKS.setdefault(key, threading.RLock())


class UndoConflict(RuntimeError):
    """Raised when an affected file changed after the recorded operation."""


class OperationHistory:
    def __init__(self, index_path: Path) -> None:
        self.index_path = Path(index_path)
        self.snapshot_dir = self.index_path.with_suffix("").with_name(
            self.index_path.stem + "_snapshots"
        )
        self._lock = _lock_for(self.index_path)

    @contextmanager
    def capture(self, action: str, paths: Sequence[Path]) -> Iterator[None]:
        """Snapshot existing files, run an operation, then record its resulting state."""
        operation_id = uuid.uuid4().hex
        snapshot_folder = self.snapshot_dir / operation_id
        snapshot_folder.mkdir(parents=True, exist_ok=True)
        before: list[dict[str, object]] = []
        unique_paths: list[Path] = []
        seen_paths: set[str] = set()
        for path in paths:
            try:
                resolved = Path(path).resolve()
            except OSError as exc:
                if is_filesystem_corruption_error(exc):
                    raise
                logger.warning("Skipping unreadable history path %s: %s", path, exc)
                continue
            key = str(resolved)
            if key not in seen_paths:
                seen_paths.add(key)
                unique_paths.append(resolved)
        try:
            for index, target in enumerate(unique_paths):
                try:
                    existed = target.is_file()
                    snapshot = snapshot_folder / f"{index}.before" if existed else None
                    if snapshot is not None:
                        shutil.copy2(target, snapshot)
                except OSError as exc:
                    if is_filesystem_corruption_error(exc):
                        raise
                    logger.warning("Skipping unreadable history snapshot %s: %s", target, exc)
                    continue
                before.append({"path": str(target), "existed": existed,
                               "snapshot": str(snapshot) if snapshot else None})
            try:
                yield
            finally:
                changes: list[dict[str, object]] = []
                for item in before:
                    target = Path(str(item["path"]))
                    try:
                        after_hash = _file_hash(target) if target.is_file() else None
                        before_hash = (
                            _file_hash(Path(str(item["snapshot"])))
                            if item["snapshot"] else None
                        )
                    except OSError as exc:
                        if is_filesystem_corruption_error(exc):
                            raise
                        logger.warning("Skipping unreadable post-op file %s: %s", target, exc)
                        continue
                    if after_hash == before_hash:
                        continue
                    changes.append({
                        **item,
                        "after_hash": after_hash,
                    })
                if changes:
                    self._append({
                        "id": operation_id,
                        "created_at": _now(),
                        "action": action,
                        "changes": changes,
                        "undone_at": None,
                    })
                else:
                    shutil.rmtree(snapshot_folder, ignore_errors=True)
        except Exception:
            raise

    def entries(self) -> list[dict[str, object]]:
        with self._lock:
            return self._read()

    def record_moves(self, action: str, moves: Sequence[tuple[Path, Path]]) -> None:
        """Record successful source-to-quarantine moves without copying the moved files."""
        changes: list[dict[str, object]] = []
        for source, destination in moves:
            source = Path(source).resolve()
            destination = Path(destination).resolve()
            if source.exists() or not destination.is_file():
                continue
            changes.append({
                "path": str(source), "moved_to": str(destination), "existed": True,
                "snapshot": None, "after_hash": _file_hash(destination),
            })
        if changes:
            self._append({"id": uuid.uuid4().hex, "created_at": _now(), "action": action,
                          "changes": changes, "undone_at": None})

    def undo_latest(self) -> dict[str, object]:
        with self._lock:
            entries = self._read()
            entry = next((item for item in reversed(entries) if not item.get("undone_at")), None)
            if entry is None:
                raise LookupError("No reversible operation is available")
            return self._undo_entry_locked(str(entry.get("id") or ""))

    def undo_entry(self, operation_id: str) -> dict[str, object]:
        """Undo the selected operation if its resulting files are still unchanged."""
        with self._lock:
            return self._undo_entry_locked(operation_id)

    def _undo_entry_locked(self, operation_id: str) -> dict[str, object]:
        entries = self._read()
        entry = next((item for item in entries if str(item.get("id") or "") == operation_id), None)
        if entry is None or entry.get("undone_at"):
            raise LookupError("Selected operation is not available for undo")
        changes = entry.get("changes")
        if not isinstance(changes, list):
            raise ValueError("Invalid operation history entry")

        validated: list[tuple[Path, Path | None, bool, Path | None]] = []
        snapshot_root = self.snapshot_dir.resolve()
        for item in changes:
            if not isinstance(item, dict):
                raise ValueError("Invalid operation history change")
            target = Path(str(item.get("path") or "")).resolve()
            moved_to = Path(str(item["moved_to"])).resolve() if item.get("moved_to") else None
            raw_snapshot = item.get("snapshot")
            snapshot = Path(str(raw_snapshot)).resolve() if raw_snapshot else None
            if snapshot is not None and not snapshot.is_relative_to(snapshot_root):
                raise ValueError("Operation snapshot is outside the history directory")
            current_path = moved_to or target
            current_hash = _file_hash(current_path) if current_path.is_file() else None
            if current_hash != item.get("after_hash"):
                raise UndoConflict(f"File changed after operation: {current_path}")
            if moved_to is not None and target.exists():
                raise UndoConflict(f"Original path is occupied: {target}")
            if moved_to is None and item.get("existed") and (snapshot is None or not snapshot.is_file()):
                raise FileNotFoundError(f"Before-operation snapshot is missing: {snapshot}")
            validated.append((target, snapshot, bool(item.get("existed")), moved_to))

        applied: list[tuple[Path, Path | None, bool, Path | None, Path | None]] = []
        import tempfile
        with tempfile.TemporaryDirectory(prefix="rac_undo_rb_") as rb_dir_str:
            rb_dir = Path(rb_dir_str)
            try:
                for idx_item, (target, snapshot, existed, moved_to) in enumerate(validated):
                    pre_undo_backup: Path | None = None
                    if moved_to is None and target.is_file():
                        pre_undo_backup = rb_dir / f"{idx_item}.bak"
                        shutil.copy2(target, pre_undo_backup)
                    if moved_to is not None:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        _move_replacing(moved_to, target)
                    elif not existed:
                        if target.exists():
                            target.unlink()
                    else:
                        _atomic_restore(snapshot, target)
                    applied.append((target, snapshot, existed, moved_to, pre_undo_backup))
            except Exception:
                for target, _snapshot, _existed, moved_to, pre_undo_backup in reversed(applied):
                    try:
                        if moved_to is not None and target.is_file():
                            moved_to.parent.mkdir(parents=True, exist_ok=True)
                            _move_replacing(target, moved_to)
                        elif pre_undo_backup is not None and pre_undo_backup.is_file():
                            _atomic_restore(pre_undo_backup, target)
                        elif target.exists():
                            target.unlink()
                    except OSError:
                        pass
                raise
        entry["undone_at"] = _now()
        self._write(entries)
        return entry

    def clear(self) -> None:
        """Remove the operation index and all snapshots kept for undo."""
        with self._lock:
            try:
                self.index_path.unlink()
            except FileNotFoundError:
                pass
            shutil.rmtree(self.snapshot_dir, ignore_errors=True)

    def _append(self, entry: dict[str, object]) -> None:
        with self._lock:
            entries = self._read()
            entries.append(entry)
            self._write(entries)

    def _read(self) -> list[dict[str, object]]:
        try:
            payload = json.loads(self.index_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, json.JSONDecodeError):
            return []
        if not isinstance(payload, list):
            return []
        return [item for item in payload if isinstance(item, dict)]

    def _write(self, entries: list[dict[str, object]]) -> None:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(entries, ensure_ascii=False, indent=2) + "\n"
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{self.index_path.name}.", suffix=".tmp", dir=self.index_path.parent
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            _replace_with_retry(temp_name, self.index_path)
        finally:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _replace_with_retry(src: Path | str, dst: Path | str) -> None:
    for attempt in range(5):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.02 * (attempt + 1))


def _move_replacing(src: Path, dst: Path) -> None:
    try:
        _replace_with_retry(src, dst)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        _atomic_restore(src, dst)
        src.unlink(missing_ok=True)


def _atomic_restore(snapshot: Path | None, target: Path) -> None:
    if snapshot is None:
        raise FileNotFoundError("Operation snapshot is missing")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".restore", dir=target.parent)
    os.close(fd)
    try:
        shutil.copy2(snapshot, temp_name)
        _replace_with_retry(temp_name, target)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
