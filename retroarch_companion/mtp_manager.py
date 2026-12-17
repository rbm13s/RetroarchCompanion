"""Windows MTP (Media Transfer Protocol) sync helpers for Nintendo Switch (DBI/MTP) and portable devices.

Provides a local-mirror workflow:
1. Discover connected MTP devices and locate their RetroArch folder (e.g. Switch / 1: SD Card / retroarch).
2. Pull selected RetroArch categories into a local mirror folder so all RetroArch Companion tools run at SSD speed.
3. Track a local file manifest so pushing back to the device uploads only new/modified files.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .libretro_client import write_bytes_atomic

logger = logging.getLogger(__name__)

MTP_SYNC_CATEGORIES: tuple[tuple[str, str, bool], ...] = (
    ("retroarch.cfg", "retroarch.cfg (конфиг)", True),
    ("playlists", "Плейлисты (playlists/)", True),
    ("config", "Конфиги ядер и оверлеев (config/)", True),
    ("info", "Описания ядер (info/)", True),
    ("database", "Базы игр RDB (database/)", True),
    ("overlays", "Оверлеи (overlays/)", True),
    ("thumbnails", "Эскизы (thumbnails/)", True),
    ("shaders", "Шейдеры (shaders/)", False),
    ("system", "BIOS (system/)", False),
    ("saves", "Сохранения (saves/)", False),
    ("cheats", "Читы (cheats/)", False),
)


@dataclass(frozen=True, slots=True)
class MtpStorage:
    """One storage root on a connected MTP device (e.g. Switch -> 1: SD Card)."""

    device_name: str
    storage_name: str
    retroarch_subpath: str = "retroarch"
    has_retroarch: bool = False

    @property
    def display_label(self) -> str:
        suffix = f" / {self.retroarch_subpath}" if self.has_retroarch else ""
        return f"{self.device_name} — {self.storage_name}{suffix}"


@dataclass(slots=True)
class MtpSyncSummary:
    """Result summary for an MTP pull or push operation."""

    direction: str  # "pull" | "push"
    items_transferred: int = 0
    bytes_transferred: int = 0
    skipped: int = 0
    cancelled: bool = False
    errors: list[str] = field(default_factory=list)


def is_mtp_supported() -> bool:
    """Return True if native MTP bridge is supported on this OS (currently Windows)."""
    return sys.platform == "win32"


def slugify_device_name(name: str) -> str:
    """Convert an MTP device/storage name into a safe local folder slug."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (name or "").strip()).strip("._-")
    return cleaned or "mtp_device"


def manifest_path_for_mirror(mirror_dir: Path) -> Path:
    """Return the manifest JSON path stored alongside (outside) the RetroArch mirror folder."""
    p = Path(mirror_dir)
    return p.parent / f".{p.name}.mtp_manifest.json"


def pulled_meta_path_for_mirror(mirror_dir: Path) -> Path:
    """Return the metadata JSON path tracking which MTP categories have been pulled."""
    p = Path(mirror_dir)
    return p.parent / f".{p.name}.mtp_pulled.json"


def rom_index_path_for_mirror(mirror_dir: Path) -> Path:
    """Return the JSON path storing the lightweight MTP ROM file listing (paths + sizes)."""
    p = Path(mirror_dir)
    return p.parent / f".{p.name}.mtp_roms_index.json"


def _normalize_mtp_rom_path(rom_path: str) -> str:
    raw = (rom_path or "").strip()
    if "#" in raw:
        raw = raw.split("#", 1)[0]
    raw = raw.replace("\\", "/")
    if raw.casefold().startswith("sdmc:/"):
        raw = raw[5:]
    elif raw.casefold().startswith("sd:/"):
        raw = raw[3:]
    if raw and not raw.startswith("/"):
        raw = "/" + raw
    return raw


def save_mtp_rom_index(
    mirror_dir: Path,
    storage: MtpStorage,
    roms_root: str,
    files: dict[str, int],
) -> None:
    """Persist lightweight MTP ROM file index ({posix_path: size_bytes}) alongside mirror_dir."""
    norm_files = {_normalize_mtp_rom_path(k): int(v) for k, v in files.items() if k}
    payload = json.dumps(
        {
            "device_name": storage.device_name,
            "storage_name": storage.storage_name,
            "roms_root": _normalize_mtp_rom_path(roms_root or "/roms"),
            "files": norm_files,
        },
        ensure_ascii=False,
        indent=2,
    ).encode("utf-8")
    write_bytes_atomic(rom_index_path_for_mirror(mirror_dir), payload)


def load_mtp_rom_index(mirror_dir: Path) -> dict[str, object] | None:
    """Load saved MTP ROM index for mirror_dir, or None if not an MTP mirror with an index."""
    p = rom_index_path_for_mirror(mirror_dir)
    if not p.is_file():
        return None
    try:
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict) or not isinstance(raw.get("files"), dict):
            return None
        files_cf: dict[str, tuple[str, int]] = {}
        for k, v in raw["files"].items():
            if isinstance(k, str):
                norm = _normalize_mtp_rom_path(k)
                try:
                    sz = int(v)
                except (TypeError, ValueError):
                    sz = 0
                files_cf[norm.casefold()] = (norm, sz)
        return {
            "device_name": str(raw.get("device_name") or ""),
            "storage_name": str(raw.get("storage_name") or ""),
            "roms_root": str(raw.get("roms_root") or "/roms"),
            "files_cf": files_cf,
        }
    except Exception:
        return None


def mtp_rom_exists(rom_index: dict[str, object], rom_path: str) -> bool:
    """Return True if rom_path (outer file/archive) exists in the loaded MTP ROM index."""
    files_cf = rom_index.get("files_cf")
    if not isinstance(files_cf, dict):
        return False
    norm = _normalize_mtp_rom_path(rom_path)
    return bool(norm) and norm.casefold() in files_cf


def load_pulled_categories(mirror_dir: Path) -> set[str]:
    """Return the lowercase set of MTP categories previously pulled into mirror_dir."""
    p = pulled_meta_path_for_mirror(mirror_dir)
    if not p.is_file():
        return set()
    try:
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
        cats = raw.get("pulled_categories") if isinstance(raw, dict) else None
        if isinstance(cats, list):
            return {str(c).strip().casefold() for c in cats if str(c).strip()}
    except Exception:
        pass
    return set()


def record_pulled_categories(mirror_dir: Path, categories: Sequence[str]) -> set[str]:
    """Persist the union of previously pulled and newly pulled MTP categories."""
    existing = load_pulled_categories(mirror_dir)
    for c in categories:
        cleaned = str(c).strip().strip("/").casefold()
        if cleaned:
            existing.add(cleaned)
    payload = json.dumps(
        {"pulled_categories": sorted(existing)},
        ensure_ascii=False,
        indent=2,
    ).encode("utf-8")
    write_bytes_atomic(pulled_meta_path_for_mirror(mirror_dir), payload)
    return existing


def clear_mtp_mirror(mirror_dir: Path) -> bool:
    """Remove local MTP mirror files and its sidecar manifest/pulled metadata."""
    mirror = Path(mirror_dir)
    removed = False
    if mirror.is_dir():
        try:
            shutil.rmtree(mirror)
            removed = True
        except OSError as exc:
            logger.warning("Failed to remove MTP mirror %s: %s", mirror, exc)
    for meta in (
        manifest_path_for_mirror(mirror),
        pulled_meta_path_for_mirror(mirror),
        rom_index_path_for_mirror(mirror),
    ):
        try:
            if meta.is_file():
                meta.unlink(missing_ok=True)
                removed = True
        except OSError:
            pass
    return removed


def _rel_matches_categories(rel_posix: str, categories: Sequence[str] | None) -> bool:
    if not categories:
        return True
    top = rel_posix.split("/", 1)[0].casefold()
    allowed = {c.strip().strip("/").casefold() for c in categories if c.strip()}
    return top in allowed


def build_local_manifest(
    mirror_dir: Path,
    categories: Sequence[str] | None = None,
) -> dict[str, list[int]]:
    """Scan local mirror directory and return {rel_posix: [mtime_ns, size]}."""
    root = Path(mirror_dir)
    if not root.is_dir():
        return {}
    manifest: dict[str, list[int]] = {}
    for dirpath, _dirnames, filenames in os.walk(root):
        for fname in filenames:
            full = Path(dirpath) / fname
            try:
                rel = full.relative_to(root).as_posix()
            except ValueError:
                continue
            if not _rel_matches_categories(rel, categories):
                continue
            try:
                st = full.stat()
            except OSError:
                continue
            manifest[rel] = [int(st.st_mtime_ns), int(st.st_size)]
    return manifest


def load_manifest(path: Path) -> dict[str, list[int]]:
    """Load saved MTP sync manifest, returning empty dict if absent or corrupt."""
    p = Path(path)
    if not p.is_file():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            out: dict[str, list[int]] = {}
            for k, v in raw.items():
                if isinstance(k, str) and isinstance(v, list) and len(v) == 2:
                    out[k] = [int(v[0]), int(v[1])]
            return out
    except Exception:
        pass
    return {}


def save_manifest(path: Path, data: dict[str, list[int]]) -> None:
    """Atomically write MTP sync manifest JSON."""
    payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    write_bytes_atomic(Path(path), payload)


def find_changed_local_files(
    mirror_dir: Path,
    manifest: dict[str, list[int]],
    categories: Sequence[str] | None = None,
) -> list[str]:
    """Return sorted relative POSIX paths in mirror_dir that are new or modified vs manifest."""
    current = build_local_manifest(mirror_dir, categories=categories)
    changed: list[str] = []
    for rel, meta in current.items():
        prev = manifest.get(rel)
        if prev is None or prev[0] != meta[0] or prev[1] != meta[1]:
            changed.append(rel)
    changed.sort(key=str.casefold)
    return changed


def _run_powershell(script: str, timeout: int = 600) -> tuple[int, str, str]:
    """Execute a PowerShell script via UTF-16LE -EncodedCommand without shell quoting issues."""
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-EncodedCommand",
            encoded,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        **kwargs,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def list_mtp_devices() -> list[MtpStorage]:
    """Discover connected Windows MTP Portable Devices and their storage roots."""
    if not is_mtp_supported():
        return []

    script = r"""
$ErrorActionPreference = 'SilentlyContinue'
$shell = New-Object -ComObject Shell.Application
$pc = $shell.Namespace(17)
$out = @()
foreach ($dev in $pc.Items()) {
    if ($dev.Type -like '*Portable*' -or $dev.Path -like '*usb#*') {
        $devFolder = $dev.GetFolder
        if ($null -eq $devFolder) { continue }
        foreach ($st in $devFolder.Items()) {
            if (-not $st.IsFolder) { continue }
            $stFolder = $st.GetFolder
            $hasRa = $false
            if ($null -ne $stFolder) {
                foreach ($child in $stFolder.Items()) {
                    if ($child.IsFolder -and $child.Name.ToLower() -eq 'retroarch') {
                        $hasRa = $true
                        break
                    }
                }
            }
            $out += [PSCustomObject]@{
                device_name = [string]$dev.Name
                storage_name = [string]$st.Name
                has_retroarch = $hasRa
            }
        }
    }
}
if ($out.Count -eq 0) {
    Write-Output '[]'
} else {
    ConvertTo-Json -InputObject @($out) -Depth 3 -Compress
}
"""
    try:
        rc, stdout, stderr = _run_powershell(script, timeout=30)
    except Exception as exc:
        logger.warning("MTP device scan failed: %s", exc)
        return []
    if rc != 0:
        logger.warning("MTP device scan returned %s: %s", rc, stderr.strip())
        return []
    raw = stdout.strip()
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if isinstance(parsed, dict):
        parsed = [parsed]
    if not isinstance(parsed, list):
        return []
    results: list[MtpStorage] = []
    for entry in parsed:
        if not isinstance(entry, dict):
            continue
        dev = str(entry.get("device_name") or "").strip()
        st = str(entry.get("storage_name") or "").strip()
        if not dev or not st:
            continue
        results.append(
            MtpStorage(
                device_name=dev,
                storage_name=st,
                retroarch_subpath="retroarch",
                has_retroarch=bool(entry.get("has_retroarch", False)),
            )
        )
    # Prefer storages where retroarch/ was detected
    results.sort(key=lambda s: (not s.has_retroarch, s.device_name.casefold(), s.storage_name.casefold()))
    return results


def _ps_nav_to_subpath_snippet(device_name: str, storage_name: str, subpath: str) -> str:
    parts = [p for p in subpath.replace("\\", "/").split("/") if p]
    parts_arr = "@(" + ", ".join(_ps_quote(p) for p in parts) + ")"
    return f"""
$shell = New-Object -ComObject Shell.Application
$pc = $shell.Namespace(17)
$dev = $pc.Items() | Where-Object {{ $_.Name -eq {_ps_quote(device_name)} }} | Select-Object -First 1
if ($null -eq $dev) {{ throw "MTP device not found: {device_name}" }}
$st = $dev.GetFolder.Items() | Where-Object {{ $_.Name -eq {_ps_quote(storage_name)} }} | Select-Object -First 1
if ($null -eq $st) {{ throw "MTP storage not found: {storage_name}" }}
$cur = $st.GetFolder
foreach ($seg in {parts_arr}) {{
    $next = $cur.Items() | Where-Object {{ $_.Name.ToLower() -eq $seg.ToLower() }} | Select-Object -First 1
    if ($null -eq $next) {{
        throw "MTP folder not found: $seg"
    }}
    $cur = $next.GetFolder
}}
"""


def pull_from_mtp(
    storage: MtpStorage,
    local_mirror_dir: Path,
    categories: Sequence[str],
    *,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
    roms_root: str = "/roms",
) -> MtpSyncSummary:
    """Copy selected RetroArch items/folders from MTP device into local_mirror_dir."""
    summary = MtpSyncSummary(direction="pull")
    if not is_mtp_supported():
        summary.errors.append("MTP sync is currently supported on Windows only.")
        return summary

    mirror = Path(local_mirror_dir)
    mirror.mkdir(parents=True, exist_ok=True)
    cats = [c.strip().strip("/") for c in categories if c.strip()]
    total = max(1, len(cats))

    for idx, cat in enumerate(cats, start=1):
        if cancel_event is not None and cancel_event.is_set():
            summary.cancelled = True
            return summary
        if progress_cb is not None:
            progress_cb(idx - 1, total, cat)

        nav = _ps_nav_to_subpath_snippet(
            storage.device_name, storage.storage_name, storage.retroarch_subpath
        )
        script = (
            "$ErrorActionPreference = 'Stop'\n"
            + nav
            + f"""
$target = $cur.Items() | Where-Object {{ $_.Name.ToLower() -eq {_ps_quote(cat.lower())} }} | Select-Object -First 1
if ($null -eq $target) {{
    Write-Output 'MISSING'
    exit 0
}}
$dstNs = $shell.Namespace({_ps_quote(str(mirror.resolve()))})
$dstNs.CopyHere($target, 20)
Write-Output 'OK'
"""
        )
        try:
            rc, stdout, stderr = _run_powershell(script, timeout=1800)
        except Exception as exc:
            summary.errors.append(f"{cat}: {exc}")
            continue
        if rc != 0:
            summary.errors.append(f"{cat}: {(stderr or stdout).strip()[:300]}")
            continue
        status_tok = stdout.strip().splitlines()[-1] if stdout.strip() else ""
        if status_tok == "MISSING":
            summary.skipped += 1
        else:
            summary.items_transferred += 1
            local_item = mirror / cat
            if local_item.is_file():
                try:
                    summary.bytes_transferred += local_item.stat().st_size
                except OSError:
                    pass
            elif local_item.is_dir():
                for dp, _, fns in os.walk(local_item):
                    for fn in fns:
                        try:
                            summary.bytes_transferred += (Path(dp) / fn).stat().st_size
                        except OSError:
                            pass

    if progress_cb is not None:
        progress_cb(total, total, "OK")

    # Update local manifest and pulled-category record for pulled categories
    m_path = manifest_path_for_mirror(mirror)
    manifest = load_manifest(m_path)
    manifest.update(build_local_manifest(mirror, categories=cats))
    try:
        save_manifest(m_path, manifest)
    except OSError as exc:
        logger.warning("Failed to save MTP manifest: %s", exc)

    pulled_ok = [c for c in cats if not any(e.startswith(f"{c}:") for e in summary.errors)]
    if pulled_ok:
        try:
            record_pulled_categories(mirror, pulled_ok)
        except OSError as exc:
            logger.warning("Failed to save MTP pulled categories: %s", exc)

    if roms_root and (cancel_event is None or not cancel_event.is_set()):
        try:
            scan_mtp_rom_index(storage, roms_root=roms_root, mirror_dir=mirror)
        except Exception as exc:
            logger.warning("Failed to scan MTP ROM file index: %s", exc)

    return summary


def push_to_mtp(
    local_mirror_dir: Path,
    storage: MtpStorage,
    rel_files: Sequence[str],
    *,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> MtpSyncSummary:
    """Upload specified relative files from local_mirror_dir back to the MTP device."""
    summary = MtpSyncSummary(direction="push")
    if not is_mtp_supported():
        summary.errors.append("MTP sync is currently supported on Windows only.")
        return summary

    mirror = Path(local_mirror_dir).resolve()
    by_parent: dict[str, list[Path]] = defaultdict(list)
    for rel in rel_files:
        clean_rel = rel.replace("\\", "/").lstrip("/")
        if not clean_rel or ".." in clean_rel.split("/"):
            continue
        local_file = (mirror / Path(clean_rel)).resolve()
        if not local_file.is_relative_to(mirror) or not local_file.is_file():
            summary.skipped += 1
            continue
        parent_rel = clean_rel.rsplit("/", 1)[0] if "/" in clean_rel else ""
        by_parent[parent_rel].append(local_file)

    total = sum(len(v) for v in by_parent.values())
    if total == 0:
        return summary

    done = 0
    pushed_rels: list[str] = []
    nav = _ps_nav_to_subpath_snippet(
        storage.device_name, storage.storage_name, storage.retroarch_subpath
    )

    for parent_rel, files in sorted(by_parent.items(), key=lambda kv: kv[0].casefold()):
        if cancel_event is not None and cancel_event.is_set():
            summary.cancelled = True
            break
        if progress_cb is not None:
            progress_cb(done, total, parent_rel or "retroarch/")

        sub_parts = [p for p in parent_rel.split("/") if p]
        sub_arr = "@(" + ", ".join(_ps_quote(p) for p in sub_parts) + ")"
        files_arr = "@(" + ", ".join(_ps_quote(str(f)) for f in files) + ")"
        script = (
            "$ErrorActionPreference = 'Stop'\n"
            + nav
            + f"""
foreach ($seg in {sub_arr}) {{
    $next = $cur.Items() | Where-Object {{ $_.Name.ToLower() -eq $seg.ToLower() }} | Select-Object -First 1
    if ($null -eq $next) {{
        $cur.NewFolder($seg)
        Start-Sleep -Milliseconds 250
        $next = $cur.Items() | Where-Object {{ $_.Name.ToLower() -eq $seg.ToLower() }} | Select-Object -First 1
    }}
    if ($null -eq $next) {{ throw "Failed to create/open MTP folder: $seg" }}
    $cur = $next.GetFolder
}}
foreach ($fp in {files_arr}) {{
    $cur.CopyHere($fp, 20)
}}
Write-Output 'OK'
"""
        )
        try:
            rc, stdout, stderr = _run_powershell(script, timeout=1800)
        except Exception as exc:
            summary.errors.append(f"{parent_rel or '/'}: {exc}")
            done += len(files)
            continue
        if rc != 0:
            summary.errors.append(f"{parent_rel or '/'}: {(stderr or stdout).strip()[:300]}")
            done += len(files)
            continue

        for f in files:
            done += 1
            summary.items_transferred += 1
            try:
                summary.bytes_transferred += f.stat().st_size
                pushed_rels.append(f.relative_to(mirror).as_posix())
            except OSError:
                pass
        if progress_cb is not None:
            progress_cb(done, total, parent_rel or "retroarch/")

    if pushed_rels:
        m_path = manifest_path_for_mirror(mirror)
        manifest = load_manifest(m_path)
        for rel in pushed_rels:
            full = mirror / Path(rel)
            try:
                st = full.stat()
                manifest[rel] = [int(st.st_mtime_ns), int(st.st_size)]
            except OSError:
                pass
        try:
            save_manifest(m_path, manifest)
        except OSError as exc:
            logger.warning("Failed to update MTP manifest after push: %s", exc)

    return summary


def scan_mtp_rom_index(
    storage: MtpStorage,
    roms_root: str = "/roms",
    mirror_dir: Path | None = None,
) -> dict[str, int]:
    """Recursively list ROM file paths and sizes on an MTP storage WITHOUT downloading ROMs."""
    if not is_mtp_supported():
        return {}
    clean_root = _normalize_mtp_rom_path(roms_root or "/roms").rstrip("/")
    rel_sub = clean_root.lstrip("/")
    nav = _ps_nav_to_subpath_snippet(storage.device_name, storage.storage_name, rel_sub)
    script = (
        "$ErrorActionPreference = 'SilentlyContinue'\n"
        + nav
        + f"""
$result = @{{}}
function Walk-MtpFolder($folder, $prefix) {{
    foreach ($item in $folder.Items()) {{
        $full = "$prefix/$($item.Name)"
        if ($item.IsFolder) {{
            $sub = $item.GetFolder
            if ($null -ne $sub) {{ Walk-MtpFolder $sub $full }}
        }} else {{
            $sz = 0
            try {{ $sz = [int64]$item.Size }} catch {{ $sz = 0 }}
            $result[$full] = $sz
        }}
    }}
}}
Walk-MtpFolder $cur {_ps_quote(clean_root)}
ConvertTo-Json -InputObject $result -Depth 2 -Compress
"""
    )
    rc, stdout, stderr = _run_powershell(script, timeout=300)
    if rc != 0:
        logger.warning("MTP ROM index scan returned %s: %s", rc, stderr.strip())
        return {}
    raw = stdout.strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    files = {_normalize_mtp_rom_path(str(k)): int(v or 0) for k, v in parsed.items() if k}
    if mirror_dir is not None:
        save_mtp_rom_index(mirror_dir, storage, clean_root, files)
    return files


def pull_mtp_files(
    storage: MtpStorage,
    remote_paths: Sequence[str],
    local_dest_dir: Path,
) -> list[Path]:
    """Download specific files (by storage-relative POSIX path like /roms/psx/Game.cue) into local_dest_dir."""
    if not is_mtp_supported():
        raise RuntimeError("MTP is only supported on Windows.")
    dest = Path(local_dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    by_parent: dict[str, list[str]] = defaultdict(list)
    for rp in remote_paths:
        norm = _normalize_mtp_rom_path(rp).lstrip("/")
        if not norm or ".." in norm.split("/"):
            continue
        parent, name = (norm.rsplit("/", 1) if "/" in norm else ("", norm))
        by_parent[parent].append(name)

    pulled: list[Path] = []
    for parent_rel, names in by_parent.items():
        nav = _ps_nav_to_subpath_snippet(storage.device_name, storage.storage_name, parent_rel)
        names_arr = "@(" + ", ".join(_ps_quote(n.lower()) for n in names) + ")"
        script = (
            "$ErrorActionPreference = 'Stop'\n"
            + nav
            + f"""
$wanted = {names_arr}
$dstNs = $shell.Namespace({_ps_quote(str(dest.resolve()))})
foreach ($item in $cur.Items()) {{
    if (-not $item.IsFolder -and ($wanted -contains $item.Name.ToLower())) {{
        $dstNs.CopyHere($item, 20)
    }}
}}
Write-Output 'OK'
"""
        )
        rc, stdout, stderr = _run_powershell(script, timeout=1800)
        if rc != 0:
            raise RuntimeError(f"MTP pull failed for {parent_rel}: {(stderr or stdout).strip()[:300]}")
        for n in names:
            cand = dest / n
            if cand.is_file():
                pulled.append(cand)
    return pulled


def push_mtp_files_to_dir(
    storage: MtpStorage,
    remote_dir: str,
    local_files: Sequence[Path],
) -> int:
    """Upload specific local files directly into a storage-relative remote_dir (e.g. /roms/psx)."""
    if not is_mtp_supported():
        raise RuntimeError("MTP is only supported on Windows.")
    valid = [Path(f).resolve() for f in local_files if Path(f).is_file()]
    if not valid:
        return 0
    sub = _normalize_mtp_rom_path(remote_dir).lstrip("/")
    nav = _ps_nav_to_subpath_snippet(storage.device_name, storage.storage_name, sub)
    files_arr = "@(" + ", ".join(_ps_quote(str(f)) for f in valid) + ")"
    script = (
        "$ErrorActionPreference = 'Stop'\n"
        + nav
        + f"""
foreach ($fp in {files_arr}) {{
    $cur.CopyHere($fp, 20)
}}
Write-Output 'OK'
"""
    )
    rc, stdout, stderr = _run_powershell(script, timeout=1800)
    if rc != 0:
        raise RuntimeError(f"MTP push failed for {remote_dir}: {(stderr or stdout).strip()[:300]}")
    return len(valid)


def delete_mtp_files(
    storage: MtpStorage,
    remote_paths: Sequence[str],
) -> int:
    """Delete specific files on an MTP storage (used after verified CHD conversion)."""
    if not is_mtp_supported():
        return 0
    by_parent: dict[str, list[str]] = defaultdict(list)
    for rp in remote_paths:
        norm = _normalize_mtp_rom_path(rp).lstrip("/")
        if not norm or ".." in norm.split("/"):
            continue
        parent, name = (norm.rsplit("/", 1) if "/" in norm else ("", norm))
        by_parent[parent].append(name)

    deleted = 0
    for parent_rel, names in by_parent.items():
        nav = _ps_nav_to_subpath_snippet(storage.device_name, storage.storage_name, parent_rel)
        names_arr = "@(" + ", ".join(_ps_quote(n.lower()) for n in names) + ")"
        script = (
            "$ErrorActionPreference = 'SilentlyContinue'\n"
            + nav
            + f"""
$wanted = {names_arr}
$cnt = 0
foreach ($item in $cur.Items()) {{
    if (-not $item.IsFolder -and ($wanted -contains $item.Name.ToLower())) {{
        $item.InvokeVerb('delete')
        $cnt++
    }}
}}
Write-Output $cnt
"""
        )
        rc, stdout, _stderr = _run_powershell(script, timeout=300)
        if rc == 0 and stdout.strip():
            try:
                deleted += int(stdout.strip().splitlines()[-1])
            except ValueError:
                pass
    return deleted
