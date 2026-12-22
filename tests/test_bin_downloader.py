"""Tests for bin/ binary discovery and official 7za / chdman auto-downloader."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from retroarch_companion import backup_manager, bin_downloader, storage_optimizer


class _FakeResponse:
    def __init__(self, json_data=None, chunks=None, total_bytes: int = 0) -> None:
        self._json = json_data
        self._chunks = chunks or []
        self.headers = {"Content-Length": str(total_bytes)} if total_bytes else {}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def raise_for_status(self) -> None:
        return None

    def json(self):
        return self._json

    def iter_content(self, chunk_size: int = 65536):
        yield from self._chunks


def test_find_7z_and_chdman_check_bin_dir(tmp_path: Path, monkeypatch) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_7za = bin_dir / "7za.exe"
    fake_7za.write_bytes(b"MZ7za")
    fake_chdman = bin_dir / "chdman.exe"
    fake_chdman.write_bytes(b"MZchdman")

    monkeypatch.setattr(backup_manager, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(storage_optimizer, "PROJECT_ROOT", tmp_path)

    assert backup_manager.find_7z_executable() == fake_7za
    assert storage_optimizer.find_chdman_executable("") == fake_chdman


def test_download_7z_to_bin_extracts_7za_and_verifies_pe(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(bin_downloader.sys, "platform", "win32")
    bin_dir = tmp_path / "bin"

    release_json = {
        "tag_name": "26.06",
        "assets": [
            {"name": "7zr.exe", "browser_download_url": "https://example.invalid/7zr.exe"},
            {"name": "7z2606-extra.7z", "browser_download_url": "https://example.invalid/7z2606-extra.7z"},
        ],
    }

    def fake_get(url: str, **kwargs):
        if "api.github.com" in url:
            return _FakeResponse(json_data=release_json)
        if url.endswith("7zr.exe"):
            return _FakeResponse(chunks=[b"MZ", b"7zr_payload"], total_bytes=13)
        if url.endswith("7z2606-extra.7z"):
            return _FakeResponse(chunks=[b"7z", b"archive"], total_bytes=9)
        raise AssertionError(f"Unexpected URL: {url}")

    def fake_run(cmd, **kwargs):
        out_arg = [a for a in cmd if a.startswith("-o")][0]
        out_dir = Path(out_arg[2:])
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "7za.exe").write_bytes(b"MZ7za_extracted")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(bin_downloader.requests, "get", fake_get)
    monkeypatch.setattr(bin_downloader.subprocess, "run", fake_run)

    progress_events: list[tuple[int, int, str]] = []
    res = bin_downloader.download_7z_to_bin(
        bin_dir=bin_dir,
        progress_cb=lambda c, t, lbl: progress_events.append((c, t, lbl)),
    )
    assert res == bin_dir / "7za.exe"
    assert (bin_dir / "7zr.exe").read_bytes() == b"MZ7zr_payload"
    assert (bin_dir / "7za.exe").read_bytes() == b"MZ7za_extracted"
    assert progress_events


def test_download_chdman_to_bin_extracts_chdman(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(bin_downloader.sys, "platform", "win32")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    seven_zip = bin_dir / "7za.exe"
    seven_zip.write_bytes(b"MZ7za")

    mame_json = {
        "tag_name": "mame0289",
        "assets": [
            {"name": "mame0289b_x64.exe", "browser_download_url": "https://example.invalid/mame0289b_x64.exe"},
        ],
    }

    def fake_get(url: str, **kwargs):
        if "mamedev/mame" in url:
            return _FakeResponse(json_data=mame_json)
        if url.endswith("mame0289b_x64.exe"):
            return _FakeResponse(chunks=[b"MZ", b"mame_sfx"], total_bytes=10)
        raise AssertionError(f"Unexpected URL: {url}")

    def fake_run(cmd, **kwargs):
        out_arg = [a for a in cmd if a.startswith("-o")][0]
        out_dir = Path(out_arg[2:])
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "chdman.exe").write_bytes(b"MZchdman_bin")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(bin_downloader.requests, "get", fake_get)
    monkeypatch.setattr(bin_downloader.subprocess, "run", fake_run)

    res = bin_downloader.download_chdman_to_bin(bin_dir=bin_dir, seven_zip_exe=seven_zip)
    assert res == bin_dir / "chdman.exe"
    assert res.read_bytes() == b"MZchdman_bin"


def test_download_cancelled_raises(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(bin_downloader.sys, "platform", "win32")
    monkeypatch.setattr(
        bin_downloader.requests,
        "get",
        lambda url, **kwargs: (
            _FakeResponse(
                json_data={
                    "tag_name": "26.06",
                    "assets": [{"name": "7zr.exe", "browser_download_url": "https://example.invalid/7zr.exe"}],
                }
            )
            if "api.github.com" in url
            else _FakeResponse(chunks=[b"MZ", b"more"], total_bytes=6)
        ),
    )
    with pytest.raises(bin_downloader.BinDownloadCancelled):
        bin_downloader.download_7z_to_bin(bin_dir=tmp_path / "bin", is_cancelled=lambda: True)
