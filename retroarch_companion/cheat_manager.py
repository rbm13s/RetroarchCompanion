"""RetroArch cheat (.cht) management and libretro-database GitHub downloader."""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.parse
import weakref
from dataclasses import dataclass, field
from pathlib import Path

import requests

from . import USER_AGENT
from .config import DEFAULT_CACHE_DIR
from .libretro_client import RateLimitError, ThreadSessionBox, write_bytes_atomic
from .overlay_manager import resolve_retroarch_ref

CHEATS_DIR_RE = re.compile(
    r'^\s*cheat_database_path\s*=\s*"?([^"\r\n]+)"?',
    re.IGNORECASE | re.MULTILINE,
)
_CHEAT_ITEM_RE = re.compile(r"^cheat(\d+)_(.+)$", re.IGNORECASE)
_UNSAFE_SEGMENT_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _validate_safe_name(name: str, label: str = "name") -> str:
    cleaned = (name or "").strip()
    if (
        not cleaned
        or cleaned in (".", "..")
        or ".." in cleaned.split("/")
        or ".." in cleaned.split("\\")
        or _UNSAFE_SEGMENT_CHARS_RE.search(cleaned)
    ):
        raise ValueError(f"Invalid {label}: {name!r}")
    return cleaned


@dataclass(slots=True)
class CheatCode:
    """Single cheat entry inside a .cht file."""

    desc: str
    code: str
    enable: bool = False
    extra_fields: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class CheatFile:
    """Parsed RetroArch .cht file."""

    file_path: Path
    system_dir: str
    name: str
    cheats: list[CheatCode]
    extra_header_fields: dict[str, str] = field(default_factory=dict)


def resolve_cheats_dir(retroarch_dir: Path) -> Path:
    """Resolve RetroArch cheats/ directory."""
    ra_dir = Path(retroarch_dir)
    ra_cfg = ra_dir / "retroarch.cfg"
    if ra_cfg.is_file():
        try:
            text = ra_cfg.read_text(encoding="utf-8-sig", errors="replace")
            matches = list(CHEATS_DIR_RE.finditer(text))
            if matches:
                raw_val = matches[-1].group(1).split("#", 1)[0].strip().strip('"').strip("'")
                if raw_val and raw_val.casefold() != "default":
                    mapped = resolve_retroarch_ref(ra_dir, raw_val)
                    if mapped is not None:
                        return mapped
        except OSError:
            pass
    return ra_dir / "cheats"


def parse_cht(cht_path: Path) -> CheatFile:
    """Parse a RetroArch .cht file into a CheatFile preserving native cheat fields."""
    fields: dict[str, str] = {}
    if cht_path.is_file():
        text = cht_path.read_text(encoding="utf-8-sig", errors="replace")
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            key = k.strip().casefold()
            val = v.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                val = val[1:-1]
            fields[key] = val

    try:
        count = int(fields.get("cheats", "0"))
    except ValueError:
        count = 0

    item_extras: dict[int, dict[str, str]] = {}
    header_extras: dict[str, str] = {}
    max_present_idx = -1
    for k, v in fields.items():
        if k == "cheats":
            continue
        m = _CHEAT_ITEM_RE.match(k)
        if m:
            idx_num = int(m.group(1))
            if idx_num > max_present_idx:
                max_present_idx = idx_num
            sub = m.group(2).casefold()
            if sub not in ("desc", "code", "enable"):
                item_extras.setdefault(idx_num, {})[sub] = v
        else:
            header_extras[k] = v

    effective_count = min(max(0, count), max(0, max_present_idx + 1), 50000)
    codes: list[CheatCode] = []
    for idx in range(effective_count):
        desc = fields.get(f"cheat{idx}_desc", "").strip()
        code = fields.get(f"cheat{idx}_code", "").strip()
        en_raw = fields.get(f"cheat{idx}_enable", "false").strip().lower()
        codes.append(
            CheatCode(
                desc=desc,
                code=code,
                enable=(en_raw == "true"),
                extra_fields=dict(item_extras.get(idx, {})),
            )
        )

    return CheatFile(
        file_path=cht_path,
        system_dir=cht_path.parent.name,
        name=cht_path.stem,
        cheats=codes,
        extra_header_fields=header_extras,
    )


def _sanitize_cht_val(val: str) -> str:
    return str(val).replace("\r", "").replace("\n", "").replace('"', "'")


def save_cht(cheat_file: CheatFile) -> None:
    """Serialize CheatFile (including native memory fields) and write atomically to disk."""
    lines = [f"cheats = {len(cheat_file.cheats)}"]
    for k, v in cheat_file.extra_header_fields.items():
        if k.strip():
            v_safe = _sanitize_cht_val(v)
            lines.append(f'{k} = "{v_safe}"')
    lines.append("")
    for idx, ch in enumerate(cheat_file.cheats):
        desc = _sanitize_cht_val(ch.desc)
        code = _sanitize_cht_val(ch.code)
        en = "true" if ch.enable else "false"
        lines.append(f'cheat{idx}_desc = "{desc}"')
        lines.append(f'cheat{idx}_code = "{code}"')
        lines.append(f'cheat{idx}_enable = {en}')
        for sub_k, sub_v in ch.extra_fields.items():
            sub_clean = sub_k.strip()
            if sub_clean and sub_clean.casefold() not in ("desc", "code", "enable"):
                v_safe = _sanitize_cht_val(sub_v)
                lines.append(f'cheat{idx}_{sub_clean} = "{v_safe}"')
        lines.append("")
    write_bytes_atomic(cheat_file.file_path, ("\n".join(lines)).encode("utf-8"))


def list_local_cheat_files(retroarch_dir: Path) -> list[tuple[str, Path]]:
    """List local (system_dir, .cht Path) pairs under cheats/."""
    root = resolve_cheats_dir(retroarch_dir)
    if not root.is_dir():
        return []
    items: list[tuple[str, Path]] = []
    stack: list[Path] = [root]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(".cht"):
                            p = Path(entry.path)
                            rel_parent = p.parent.relative_to(root).as_posix()
                            sys_name = "(root)" if rel_parent == "." else rel_parent
                            items.append((sys_name, p))
                    except OSError:
                        continue
        except OSError:
            continue
    items.sort(key=lambda pair: (pair[0].casefold(), pair[1].stem.casefold()))
    return items


class LibretroCheatsClient:
    """Cached client for browsing/downloading .cht files from libretro/libretro-database."""

    REPO = "libretro/libretro-database"

    def __init__(
        self,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        github_token: str = "",
        timeout: int = 20,
    ) -> None:
        self.cache_dir = Path(cache_dir) / "cheats"
        self.timeout = timeout
        self._lock = threading.RLock()
        self._github_token = ""
        self._token_version = 0
        self._init_thread_id = threading.get_ident()
        self._thread_local = threading.local()
        self._sessions: weakref.WeakSet[requests.Session] = weakref.WeakSet()
        self._system_shas: dict[str, str] | None = None
        self.session = self._make_session("")
        self.update_token(github_token)

    def _make_session(self, token: str) -> requests.Session:
        sess = requests.Session()
        self._apply_session_headers(sess, token)
        with self._lock:
            self._sessions.add(sess)
        return sess

    def close(self) -> None:
        """Close all tracked HTTP sessions."""
        with self._lock:
            sessions = list(self._sessions)
            self._sessions.clear()
        for sess in sessions:
            try:
                sess.close()
            except Exception:
                pass

    def _apply_session_headers(self, sess: requests.Session, token: str) -> None:
        sess.headers["User-Agent"] = USER_AGENT
        sess.headers["Accept"] = "application/vnd.github+json"
        if token:
            sess.headers["Authorization"] = f"Bearer {token}"
        else:
            sess.headers.pop("Authorization", None)

    def _get_session(self) -> requests.Session:
        with self._lock:
            token = self._github_token
            ver = self._token_version
        if (
            threading.get_ident() == self._init_thread_id
            or getattr(self.session.get, "__func__", None) is not requests.Session.get
        ):
            return self.session
        box = getattr(self._thread_local, "session_box", None)
        sess = box.session if box is not None else None
        sess_ver = getattr(self._thread_local, "token_version", -1)
        if sess is None:
            sess = self._make_session(token)
            self._thread_local.session_box = ThreadSessionBox(sess)
            self._thread_local.token_version = ver
        elif sess_ver != ver:
            self._apply_session_headers(sess, token)
            self._thread_local.token_version = ver
        return sess

    def update_token(self, github_token: str) -> None:
        with self._lock:
            token = github_token.strip()
            self._github_token = token
            self._token_version += 1
            self._apply_session_headers(self.session, token)

    def _check_rate_limit(self, resp: requests.Response, url: str) -> None:
        if resp.status_code in (403, 429):
            rem = resp.headers.get("X-RateLimit-Remaining", "")
            if rem == "0" or resp.status_code == 429 or "rate limit" in resp.text.lower():
                raise RateLimitError(f"GitHub API rate limit exceeded: {url}")

    def list_systems(self, force_refresh: bool = False) -> list[str]:
        """Return list of system subdirectories under cht/ in libretro-database."""
        cache_file = self.cache_dir / "systems.json"
        if not force_refresh and cache_file.is_file():
            try:
                data = json.loads(cache_file.read_text(encoding="utf-8-sig"))
                if isinstance(data, list) and data:
                    return [str(x) for x in data]
            except Exception:
                pass

        sess = self._get_session()
        url = f"https://api.github.com/repos/{self.REPO}/contents/cht"
        resp = sess.get(url, timeout=self.timeout)
        self._check_rate_limit(resp, url)
        resp.raise_for_status()
        payload = resp.json()
        systems = sorted(
            [str(item["name"]) for item in payload if isinstance(item, dict) and item.get("type") == "dir"],
            key=str.casefold,
        )
        write_bytes_atomic(cache_file, json.dumps(systems, ensure_ascii=False).encode("utf-8"))
        return systems

    def _get_system_tree_shas(
        self, sess: requests.Session, *, force_refresh: bool = False
    ) -> dict[str, str] | None:
        with self._lock:
            if not force_refresh and self._system_shas is not None:
                return dict(self._system_shas)
        root_url = f"https://api.github.com/repos/{self.REPO}/git/trees/HEAD"
        r1 = sess.get(root_url, timeout=self.timeout)
        self._check_rate_limit(r1, root_url)
        if r1.status_code != 200:
            return None
        cht_sha = ""
        for item in r1.json().get("tree", []):
            if isinstance(item, dict) and item.get("type") == "tree" and item.get("path") == "cht":
                cht_sha = str(item.get("sha") or "")
                break
        if not cht_sha:
            return None

        cht_url = f"https://api.github.com/repos/{self.REPO}/git/trees/{cht_sha}"
        r2 = sess.get(cht_url, timeout=self.timeout)
        self._check_rate_limit(r2, cht_url)
        if r2.status_code != 200:
            return None
        shas = {
            str(item["path"]): str(item.get("sha") or "")
            for item in r2.json().get("tree", [])
            if isinstance(item, dict) and item.get("type") == "tree" and item.get("path") and item.get("sha")
        }
        with self._lock:
            self._system_shas = dict(shas)
        return shas

    def _list_system_cheats_via_trees(
        self, sess: requests.Session, system: str, *, force_refresh: bool = False
    ) -> list[str] | None:
        shas = self._get_system_tree_shas(sess, force_refresh=force_refresh)
        if not shas:
            return None
        sys_sha = shas.get(system, "")
        if not sys_sha:
            return None

        sys_url = f"https://api.github.com/repos/{self.REPO}/git/trees/{sys_sha}"
        r3 = sess.get(sys_url, timeout=self.timeout)
        self._check_rate_limit(r3, sys_url)
        if r3.status_code != 200:
            return None
        files = sorted(
            [
                str(item["path"])
                for item in r3.json().get("tree", [])
                if isinstance(item, dict)
                and item.get("type") == "blob"
                and str(item.get("path", "")).lower().endswith(".cht")
            ],
            key=str.casefold,
        )
        return files

    def list_system_cheats(self, system: str, force_refresh: bool = False) -> list[str]:
        """Return .cht filenames available for a system in libretro-database (untruncated >1000)."""
        safe_sys = re.sub(r'[<>:"/\\|?*]+', "_", system).strip() or "sys"
        cache_file = self.cache_dir / f"{safe_sys}.json"
        if not force_refresh and cache_file.is_file():
            try:
                data = json.loads(cache_file.read_text(encoding="utf-8-sig"))
                if isinstance(data, list):
                    return [str(x) for x in data]
            except Exception:
                pass

        sess = self._get_session()
        files: list[str] | None = None
        try:
            files = self._list_system_cheats_via_trees(sess, system, force_refresh=force_refresh)
        except RateLimitError:
            raise
        except Exception:
            files = None

        if files is None:
            q_sys = urllib.parse.quote(system, safe="")
            url = f"https://api.github.com/repos/{self.REPO}/contents/cht/{q_sys}"
            resp = sess.get(url, timeout=self.timeout)
            self._check_rate_limit(resp, url)
            resp.raise_for_status()
            payload = resp.json()
            files = sorted(
                [
                    str(item["name"])
                    for item in payload
                    if isinstance(item, dict)
                    and item.get("type") == "file"
                    and str(item.get("name", "")).lower().endswith(".cht")
                ],
                key=str.casefold,
            )
        write_bytes_atomic(cache_file, json.dumps(files, ensure_ascii=False).encode("utf-8"))
        return files

    def download_cheat_file(
        self, system: str, filename: str, dest_dir: Path
    ) -> Path:
        """Download a raw .cht file from libretro-database into dest_dir/<system>/<filename>."""
        safe_sys = _validate_safe_name(system, "system")
        safe_file = _validate_safe_name(filename, "filename")
        base_resolved = Path(dest_dir).resolve()
        dest = Path(dest_dir) / safe_sys / safe_file
        if not dest.resolve().is_relative_to(base_resolved):
            raise ValueError(f"Unsafe target path: {dest}")

        q_sys = urllib.parse.quote(safe_sys, safe="")
        q_file = urllib.parse.quote(safe_file, safe="")
        url = f"https://raw.githubusercontent.com/{self.REPO}/master/cht/{q_sys}/{q_file}"
        sess = self._get_session()
        resp = sess.get(url, timeout=self.timeout, headers={"Authorization": None})
        resp.raise_for_status()
        write_bytes_atomic(dest, resp.content)
        return dest
