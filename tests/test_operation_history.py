from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import pytest

from retroarch_companion.operation_history import OperationHistory, UndoConflict


def test_history_records_and_undoes_file_changes(tmp_path: Path) -> None:
    target = tmp_path / "playlist.lpl"
    target.write_text("before", encoding="utf-8")
    history = OperationHistory(tmp_path / "history.json")

    with history.capture("Export playlist", [target]):
        target.write_text("after", encoding="utf-8")

    assert history.entries()[0]["action"] == "Export playlist"
    history.undo_latest()
    assert target.read_text(encoding="utf-8") == "before"
    assert history.entries()[0]["undone_at"]


def test_history_refuses_undo_after_external_file_change(tmp_path: Path) -> None:
    target = tmp_path / "playlist.lpl"
    history = OperationHistory(tmp_path / "history.json")
    with history.capture("Create playlist", [target]):
        target.write_text("created", encoding="utf-8")
    target.write_text("changed by user", encoding="utf-8")

    with pytest.raises(UndoConflict):
        history.undo_latest()
    assert target.read_text(encoding="utf-8") == "changed by user"


def test_history_undoes_quarantine_move(tmp_path: Path) -> None:
    source = tmp_path / "retroarch" / "orphan.png"
    quarantine = tmp_path / "quarantine" / "orphan.png"
    source.parent.mkdir()
    source.write_bytes(b"orphan")
    quarantine.parent.mkdir()
    source.replace(quarantine)
    history = OperationHistory(tmp_path / "history.json")
    history.record_moves("Quarantine cleanup", [(source, quarantine)])

    history.undo_latest()

    assert source.read_bytes() == b"orphan"
    assert not quarantine.exists()


def test_history_can_undo_selected_older_action_and_clear(tmp_path: Path) -> None:
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    history = OperationHistory(tmp_path / "history.json")
    with history.capture("First", [first]):
        first.write_text("one", encoding="utf-8")
    first_id = history.entries()[0]["id"]
    with history.capture("Second", [second]):
        second.write_text("two", encoding="utf-8")

    history.undo_entry(str(first_id))

    assert not first.exists()
    assert second.read_text(encoding="utf-8") == "two"
    history.clear()
    assert history.entries() == []
    assert not history.snapshot_dir.exists()


def test_concurrent_history_appends_preserve_every_operation(tmp_path: Path) -> None:
    path = tmp_path / "history.json"
    histories = [OperationHistory(path) for _ in range(12)]

    with ThreadPoolExecutor(max_workers=len(histories)) as pool:
        list(pool.map(lambda pair: pair[1]._append({"id": str(pair[0])}), enumerate(histories)))

    assert {row["id"] for row in OperationHistory(path).entries()} == {
        str(i) for i in range(len(histories))
    }


def test_history_capture_skips_permission_error_but_reraises_fs_corruption(
    tmp_path: Path, monkeypatch
) -> None:
    locked = tmp_path / "locked.png"
    good = tmp_path / "good.png"
    locked.write_bytes(b"locked")
    history = OperationHistory(tmp_path / "history.json")

    orig_is_file = Path.is_file

    def flaky_is_file(self: Path) -> bool:
        if self.name == "locked.png":
            raise PermissionError("access denied")
        if self.name == "corrupted.png":
            err = OSError(22, "The file or directory is corrupted and unreadable", str(self))
            err.winerror = 1392  # type: ignore[attr-defined]
            raise err
        return orig_is_file(self)

    monkeypatch.setattr(Path, "is_file", flaky_is_file)

    with history.capture("Download thumbnails", [locked, good]):
        good.write_bytes(b"new_png")

    entries = history.entries()
    assert len(entries) == 1
    assert [Path(str(c["path"])).name for c in entries[0]["changes"]] == ["good.png"]

    corrupted = tmp_path / "corrupted.png"
    with pytest.raises(OSError):
        with history.capture("Download thumbnails", [corrupted, good]):
            pass
