"""Download official 7-Zip (7za/7zr) and MAME chdman binaries into local bin/."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

import requests

from .backup_manager import find_7z_executable
from .config import PROJECT_ROOT
from .i18n import tr

BIN_DIR: Path = PROJECT_ROOT / "bin"

_GITHUB_7ZIP_RELEASE_API = "https://api.github.com/repos/ip7z/7zip/releases/latest"
_GITHUB_MAME_RELEASE_API = "https://api.github.com/repos/mamedev/mame/releases/latest"
_USER_AGENT = "RetroArchCompanion/1.1"
_CHUNK_SIZE = 65536


class BinDownloadCancelled(RuntimeError):
    """Raised when a user cancels binary download."""


def _ensure_windows() -> None:
    if sys.platform != "win32":
        raise RuntimeError(
            tr("Автозагрузка бинарников в bin/ поддерживается только на Windows. На Linux/macOS установите p7zip и mame-tools через пакетный менеджер.")
        )


def _latest_release_assets(api_url: str) -> tuple[str, list[dict]]:
    resp = requests.get(
        api_url,
        headers={"Accept": "application/vnd.github+json", "User-Agent": _USER_AGENT},
        timeout=20,
    )
    resp.raise_for_status()
    payload = resp.json()
    return str(payload.get("tag_name") or ""), list(payload.get("assets") or [])


def _pick_asset(assets: list[dict], pattern: str) -> tuple[str, str]:
    rx = re.compile(pattern, re.IGNORECASE)
    for asset in assets:
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if url and rx.search(name):
            return name, url
    raise RuntimeError(tr("Не найден подходящий файл релиза ({pattern}).", pattern=pattern))


def _stream_download(
    url: str,
    dest_path: Path,
    *,
    label: str,
    progress_cb: Callable[[int, int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> Path:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_name(f".{dest_path.name}.{os.getpid()}.tmp")
    downloaded = 0
    try:
        with requests.get(
            url,
            headers={"User-Agent": _USER_AGENT},
            stream=True,
            timeout=30,
        ) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("Content-Length") or 0)
            if progress_cb is not None:
                progress_cb(0, total, label)
            with tmp_path.open("wb") as fh:
                for chunk in resp.iter_content(chunk_size=_CHUNK_SIZE):
                    if is_cancelled is not None and is_cancelled():
                        raise BinDownloadCancelled(tr("Загрузка отменена."))
                    if not chunk:
                        continue
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb is not None:
                        progress_cb(downloaded, total, label)
        os.replace(tmp_path, dest_path)
        return dest_path
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _verify_pe_executable(path: Path) -> None:
    with path.open("rb") as fh:
        magic = fh.read(2)
    if magic != b"MZ":
        raise RuntimeError(tr("Скачанный файл {name} не является исполняемым PE-файлом.", name=path.name))


def _extract_member_with_7z(
    seven_zip_exe: Path,
    archive_path: Path,
    member_name: str,
    out_dir: Path,
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    creationflags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    proc = subprocess.run(
        [str(seven_zip_exe), "e", str(archive_path), member_name, f"-o{out_dir}", "-y"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        creationflags=creationflags,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[:200]
        raise RuntimeError(tr("Ошибка распаковки {name}: {detail}", name=member_name, detail=detail))
    extracted = out_dir / Path(member_name).name
    if not extracted.is_file():
        raise RuntimeError(tr("Файл {name} не найден внутри архива.", name=member_name))
    return extracted


def download_7z_to_bin(
    bin_dir: Path = BIN_DIR,
    progress_cb: Callable[[int, int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> Path:
    """Download official standalone 7zr.exe / 7za.exe (ip7z/7zip) into bin/."""
    _ensure_windows()
    bin_dir = Path(bin_dir)
    bin_dir.mkdir(parents=True, exist_ok=True)

    tag, assets = _latest_release_assets(_GITHUB_7ZIP_RELEASE_API)
    _, url_7zr = _pick_asset(assets, r"^7zr\.exe$")

    with tempfile.TemporaryDirectory(prefix="ra_7z_dl_") as tmp_str:
        tmp_dir = Path(tmp_str)
        tmp_7zr = _stream_download(
            url_7zr,
            tmp_dir / "7zr.exe",
            label=tr("Загрузка 7-Zip ({tag})...", tag=tag or "latest"),
            progress_cb=progress_cb,
            is_cancelled=is_cancelled,
        )
        _verify_pe_executable(tmp_7zr)

        dest_7zr = bin_dir / "7zr.exe"
        tmp_dest_7zr = bin_dir / f".7zr.{os.getpid()}.tmp"
        tmp_dest_7zr.write_bytes(tmp_7zr.read_bytes())
        os.replace(tmp_dest_7zr, dest_7zr)

        # Also try to extract full x64 7za.exe (supports both .7z and .zip) from *-extra.7z
        try:
            extra_name, extra_url = _pick_asset(assets, r"-extra\.7z$")
        except RuntimeError:
            return dest_7zr

        tmp_extra = _stream_download(
            extra_url,
            tmp_dir / extra_name,
            label=tr("Загрузка 7za ({name})...", name=extra_name),
            progress_cb=progress_cb,
            is_cancelled=is_cancelled,
        )
        extracted_7za = _extract_member_with_7z(dest_7zr, tmp_extra, "x64/7za.exe", tmp_dir / "out")
        _verify_pe_executable(extracted_7za)
        dest_7za = bin_dir / "7za.exe"
        tmp_dest_7za = bin_dir / f".7za.{os.getpid()}.tmp"
        tmp_dest_7za.write_bytes(extracted_7za.read_bytes())
        os.replace(tmp_dest_7za, dest_7za)
        return dest_7za


def download_chdman_to_bin(
    bin_dir: Path = BIN_DIR,
    seven_zip_exe: Path | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> Path:
    """Download official MAME Windows package and extract chdman.exe into bin/."""
    _ensure_windows()
    bin_dir = Path(bin_dir)
    bin_dir.mkdir(parents=True, exist_ok=True)

    sz_exe = Path(seven_zip_exe) if seven_zip_exe else find_7z_executable()
    if sz_exe is None or not sz_exe.is_file():
        sz_exe = download_7z_to_bin(bin_dir=bin_dir, progress_cb=progress_cb, is_cancelled=is_cancelled)

    tag, assets = _latest_release_assets(_GITHUB_MAME_RELEASE_API)
    mame_name, mame_url = _pick_asset(assets, r"mame.*(?:x64|64bit).*\.exe$")

    with tempfile.TemporaryDirectory(prefix="ra_mame_dl_") as tmp_str:
        tmp_dir = Path(tmp_str)
        tmp_sfx = _stream_download(
            mame_url,
            tmp_dir / mame_name,
            label=tr("Загрузка MAME ({tag}) для chdman.exe...", tag=tag or mame_name),
            progress_cb=progress_cb,
            is_cancelled=is_cancelled,
        )
        if progress_cb is not None:
            progress_cb(1, 1, tr("Извлечение chdman.exe..."))
        extracted = _extract_member_with_7z(sz_exe, tmp_sfx, "chdman.exe", tmp_dir / "out")
        _verify_pe_executable(extracted)
        dest_chdman = bin_dir / "chdman.exe"
        tmp_dest = bin_dir / f".chdman.{os.getpid()}.tmp"
        tmp_dest.write_bytes(extracted.read_bytes())
        os.replace(tmp_dest, dest_chdman)
        return dest_chdman
