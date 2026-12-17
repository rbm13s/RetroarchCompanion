"""HTTP client and caching layer for libretro-thumbnails GitHub repositories."""

from __future__ import annotations

import json
import logging
import os
import posixpath
import re
import threading
import time
import urllib.parse
import uuid
import weakref
from dataclasses import dataclass, field
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter

from . import USER_AGENT
from .config import DEFAULT_CACHE_DIR
from .i18n import tr
from .models import THUMB_TYPES

logger = logging.getLogger(__name__)

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_MAX_SYMLINK_HOPS = 3
_MAX_SYMLINK_BYTES = 1024
NON_REPO_PLAYLISTS = {"applications"}
_SAFE_CACHE_NAME_RE = re.compile(r'[<>:"/\\|?*]+')


class LibretroError(Exception):
    """Base error for libretro-thumbnails client operations."""


class RateLimitError(LibretroError):
    """Raised when GitHub API rate limit is exceeded."""


class RepoNotFoundError(LibretroError):
    """Raised when a repository does not exist on libretro-thumbnails."""


@dataclass
class RepoIndex:
    """Cached directory tree of PNG stems in a libretro-thumbnails repository."""

    repo_name: str
    branch: str = "master"
    snaps: set[str] = field(default_factory=set)
    titles: set[str] = field(default_factory=set)
    boxarts: set[str] = field(default_factory=set)
    all_names: list[str] = field(default_factory=list)
    fetched_at: float = 0.0

    def has_type(self, remote_stem: str, thumb_type: str) -> bool:
        if thumb_type == "Named_Snaps":
            return remote_stem in self.snaps
        if thumb_type == "Named_Titles":
            return remote_stem in self.titles
        if thumb_type == "Named_Boxarts":
            return remote_stem in self.boxarts
        return False

    def to_dict(self) -> dict:
        return {
            "repo_name": self.repo_name,
            "branch": self.branch,
            "snaps": sorted(self.snaps),
            "titles": sorted(self.titles),
            "boxarts": sorted(self.boxarts),
            "fetched_at": self.fetched_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> RepoIndex:
        snaps = set(data.get("snaps", []))
        titles = set(data.get("titles", []))
        boxarts = set(data.get("boxarts", []))
        all_names = sorted(snaps | titles | boxarts)
        return cls(
            repo_name=str(data["repo_name"]),
            branch=str(data.get("branch", "master")),
            snaps=snaps,
            titles=titles,
            boxarts=boxarts,
            all_names=all_names,
            fetched_at=float(data.get("fetched_at", 0.0)),
        )


def _safe_cache_stem(repo_name: str) -> str:
    cleaned = _SAFE_CACHE_NAME_RE.sub("_", repo_name.strip()).strip(".")
    return cleaned or "unknown_repo"


def _normalize_repo_key(name: str) -> str:
    return re.sub(r"[\s_\-]+", "_", name.strip()).lower()


def write_bytes_atomic(dest_path: Path, content: bytes) -> None:
    """Write bytes to a unique temporary file, fsync, and atomically replace dest_path."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name = f".tmp.{os.getpid()}.{uuid.uuid4().hex[:8]}"
    tmp_path = dest_path.parent / tmp_name
    try:
        with tmp_path.open("wb") as stream:
            stream.write(content)
            stream.flush()
            try:
                os.fsync(stream.fileno())
            except OSError:
                pass
        for attempt in range(4):
            try:
                tmp_path.replace(dest_path)
                return
            except PermissionError:
                if attempt == 3:
                    raise
                time.sleep(0.05)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def copy_file_atomic(src_path: Path, dest_path: Path, chunk_size: int = 256 * 1024) -> None:
    """Stream-copy src_path to a temporary file, fsync, and atomically replace dest_path."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name = f".tmp.{os.getpid()}.{uuid.uuid4().hex[:8]}"
    tmp_path = dest_path.parent / tmp_name
    try:
        with src_path.open("rb") as src, tmp_path.open("wb") as dst:
            while True:
                chunk = src.read(chunk_size)
                if not chunk:
                    break
                dst.write(chunk)
            dst.flush()
            try:
                os.fsync(dst.fileno())
            except OSError:
                pass
        for attempt in range(4):
            try:
                tmp_path.replace(dest_path)
                return
            except PermissionError:
                if attempt == 3:
                    raise
                time.sleep(0.05)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


class ThreadSessionBox:
    """Per-thread box that closes its requests.Session automatically when the thread dies."""

    __slots__ = ("session", "__weakref__")

    def __init__(self, session: requests.Session) -> None:
        self.session = session
        weakref.finalize(self, session.close)


class LibretroClient:
    """Client for querying libretro-thumbnails GitHub repos and downloading PNGs."""

    def __init__(
        self,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        github_token: str = "",
        timeout: int = 20,
    ) -> None:
        self.cache_dir = cache_dir
        self.repos_cache_dir = cache_dir / "repos"
        self.org_cache_file = cache_dir / "org_repos.json"
        self.timeout = timeout
        self._lock = threading.RLock()
        self._mem_indices: dict[str, RepoIndex] = {}
        self._org_repos_mem: list[str] | None = None
        self._github_token = ""
        self._token_version = 0
        self._init_thread_id = threading.get_ident()
        self._thread_local = threading.local()
        self._sessions: weakref.WeakSet[requests.Session] = weakref.WeakSet()

        self.session = self._make_session("")
        self.update_token(github_token)

    def _make_session(self, token: str) -> requests.Session:
        sess = requests.Session()
        adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
        sess.mount("https://", adapter)
        sess.mount("http://", adapter)
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        sess.headers.update(headers)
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
        # Preserve test monkeypatching of client.session.get and main-thread affinity.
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
        """Update Authorization header on the underlying HTTP sessions."""
        with self._lock:
            token = github_token.strip()
            self._github_token = token
            self._token_version += 1
            self._apply_session_headers(self.session, token)

    def _check_rate_limit(self, resp: requests.Response, url: str) -> None:
        if resp.status_code in (403, 429):
            remaining = resp.headers.get("X-RateLimit-Remaining", "")
            reset_ts = resp.headers.get("X-RateLimit-Reset", "")
            if remaining == "0" or "rate limit" in resp.text.lower() or resp.status_code == 429:
                reset_note = ""
                if reset_ts.isdigit():
                    wait_min = max(1, int((int(reset_ts) - time.time()) // 60) + 1)
                    reset_note = tr(" (сброс примерно через {minutes} мин.)", minutes=wait_min)
                raise RateLimitError(
                    tr(
                        "Превышен лимит GitHub API при запросе {url}{reset_note}. "
                        "Можно указать GitHub Token в настройках.",
                        url=url,
                        reset_note=reset_note,
                    )
                )

    def get_org_repos(self, force_refresh: bool = False) -> list[str]:
        """Return list of repository names in github.com/libretro-thumbnails."""
        with self._lock:
            if not force_refresh and self._org_repos_mem is not None:
                return list(self._org_repos_mem)

            if not force_refresh and self.org_cache_file.is_file():
                try:
                    data = json.loads(self.org_cache_file.read_text(encoding="utf-8-sig"))
                    repos_raw = data.get("repos") if isinstance(data, dict) else None
                    if isinstance(repos_raw, list) and repos_raw:
                        self._org_repos_mem = [str(r) for r in repos_raw]
                        return list(self._org_repos_mem)
                except Exception as exc:
                    logger.warning("Failed to read org cache: %s", exc)

        sess = self._get_session()
        repos: list[str] = []
        page = 1
        while True:
            url = f"https://api.github.com/orgs/libretro-thumbnails/repos?per_page=100&page={page}"
            resp = sess.get(url, timeout=self.timeout)
            self._check_rate_limit(resp, url)
            resp.raise_for_status()
            batch = resp.json()
            if not isinstance(batch, list) or not batch:
                break
            for item in batch:
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                if name and name != "libretro-thumbnails":
                    repos.append(str(name))
            if len(batch) < 100:
                break
            page += 1

        payload = json.dumps({"repos": repos, "fetched_at": time.time()}, indent=2).encode("utf-8")
        write_bytes_atomic(self.org_cache_file, payload)
        with self._lock:
            self._org_repos_mem = repos
            return list(repos)

    def resolve_repo_name(
        self,
        playlist_name: str,
        overrides: dict[str, str],
        allow_network: bool = True,
    ) -> str | None:
        """Resolve a local playlist name to a libretro-thumbnails GitHub repository name."""
        if playlist_name in overrides:
            val = overrides[playlist_name].strip()
            return val or None

        lower_pl = playlist_name.casefold()
        for k, v in overrides.items():
            if k.casefold() == lower_pl:
                val = v.strip()
                return val or None

        if lower_pl in NON_REPO_PLAYLISTS:
            return None

        if lower_pl == "autobleem":
            return "Sony_-_PlayStation"

        candidate = playlist_name.replace(" ", "_")

        org_repos: list[str] = []
        with self._lock:
            if self._org_repos_mem is not None:
                org_repos = list(self._org_repos_mem)
        if not org_repos and self.org_cache_file.is_file():
            try:
                data = json.loads(self.org_cache_file.read_text(encoding="utf-8-sig"))
                repos_raw = data.get("repos") if isinstance(data, dict) else None
                if isinstance(repos_raw, list) and repos_raw:
                    org_repos = [str(r) for r in repos_raw]
                    with self._lock:
                        self._org_repos_mem = org_repos
            except Exception:
                org_repos = []
        if not org_repos and allow_network:
            try:
                org_repos = self.get_org_repos()
            except Exception as exc:
                logger.warning("Could not fetch org repo list: %s", exc)

        if org_repos:
            if candidate in org_repos:
                return candidate
            norm_target = _normalize_repo_key(playlist_name)
            for repo in org_repos:
                if _normalize_repo_key(repo) == norm_target:
                    return repo
            return None

        # Offline / uncached fallback: assume standard space->underscore naming
        return candidate

    def _repo_cache_file(self, repo_name: str) -> Path:
        return self.repos_cache_dir / f"{_safe_cache_stem(repo_name)}.json"

    def has_cached_index(self, repo_name: str) -> bool:
        """Return True if index for repo_name is cached in memory or on disk."""
        with self._lock:
            if repo_name in self._mem_indices:
                return True
        return self._repo_cache_file(repo_name).is_file()

    def list_cached_repos(self) -> list[str]:
        """Return sorted list of repository names cached in memory or on disk."""
        with self._lock:
            names: set[str] = set(self._mem_indices.keys())
        if self.repos_cache_dir.is_dir():
            for f in self.repos_cache_dir.glob("*.json"):
                names.add(f.stem)
        return sorted(names, key=str.casefold)

    def get_cached_org_repos(self) -> list[str]:
        """Return cached organization repository list without making network requests."""
        with self._lock:
            if self._org_repos_mem is not None:
                return list(self._org_repos_mem)
        if self.org_cache_file.is_file():
            try:
                data = json.loads(self.org_cache_file.read_text(encoding="utf-8-sig"))
                repos = data.get("repos") if isinstance(data, dict) else None
                if isinstance(repos, list):
                    cleaned = [str(r) for r in repos]
                    with self._lock:
                        self._org_repos_mem = cleaned
                    return cleaned
            except Exception as exc:
                logger.warning("Failed to read org cache: %s", exc)
        return []

    def get_repo_index(self, repo_name: str, force_refresh: bool = False) -> RepoIndex:
        """Load RepoIndex from cache or fetch recursive git tree from GitHub API."""
        if not force_refresh:
            with self._lock:
                if repo_name in self._mem_indices:
                    return self._mem_indices[repo_name]

        cache_file = self._repo_cache_file(repo_name)
        if not force_refresh and cache_file.is_file():
            try:
                data = json.loads(cache_file.read_text(encoding="utf-8-sig"))
                idx = RepoIndex.from_dict(data)
                with self._lock:
                    self._mem_indices[repo_name] = idx
                return idx
            except Exception as exc:
                logger.warning("Corrupt repo cache %s: %s", cache_file, exc)

        data, branch = self._fetch_tree_json(repo_name)
        snaps: set[str] = set()
        titles: set[str] = set()
        boxarts: set[str] = set()
        target_sets = {
            "Named_Snaps": snaps,
            "Named_Titles": titles,
            "Named_Boxarts": boxarts,
        }

        for entry in data.get("tree", []):
            if not isinstance(entry, dict) or entry.get("type") != "blob":
                continue
            rel_path: str = entry.get("path", "")
            if not rel_path.lower().endswith(".png") or "/" not in rel_path:
                continue
            folder, filename = rel_path.split("/", 1)
            if "/" in filename or folder not in target_sets:
                continue
            target_sets[folder].add(filename[:-4])

        cache_complete = True
        if data.get("truncated"):
            logger.warning(
                "GitHub recursive tree truncated for %s; fetching subdirectory trees individually.",
                repo_name,
            )
            cache_complete = self._populate_truncated_subdirs(repo_name, branch, target_sets)

        idx = RepoIndex(
            repo_name=repo_name,
            branch=branch,
            snaps=snaps,
            titles=titles,
            boxarts=boxarts,
            all_names=sorted(snaps | titles | boxarts),
            fetched_at=time.time(),
        )

        if cache_complete:
            write_bytes_atomic(
                cache_file,
                json.dumps(idx.to_dict(), ensure_ascii=False).encode("utf-8"),
            )
        with self._lock:
            self._mem_indices[repo_name] = idx
        return idx

    @staticmethod
    def _quote_segment(segment: str, label: str = "segment") -> str:
        cleaned = str(segment or "").strip()
        if not cleaned or ".." in cleaned or "/" in cleaned or "\\" in cleaned:
            raise ValueError(f"Unsafe {label}: {segment!r}")
        return urllib.parse.quote(cleaned, safe="")

    def _populate_truncated_subdirs(
        self,
        repo_name: str,
        branch: str,
        target_sets: dict[str, set[str]],
    ) -> bool:
        sess = self._get_session()
        q_repo = self._quote_segment(repo_name, "repo_name")
        q_branch = self._quote_segment(branch, "branch")
        root_url = f"https://api.github.com/repos/libretro-thumbnails/{q_repo}/git/trees/{q_branch}"
        try:
            resp = sess.get(root_url, timeout=self.timeout)
            self._check_rate_limit(resp, root_url)
            resp.raise_for_status()
            root_tree = resp.json().get("tree", [])
        except RateLimitError:
            raise
        except Exception as exc:
            logger.warning("Failed root tree lookup for %s: %s", repo_name, exc)
            return False
        all_ok = True
        for node in root_tree:
            if not isinstance(node, dict) or node.get("type") != "tree":
                continue
            folder = str(node.get("path") or "")
            sha = str(node.get("sha") or "")
            if folder not in target_sets or not sha:
                continue
            q_sha = self._quote_segment(sha, "sha")
            sub_url = f"https://api.github.com/repos/libretro-thumbnails/{q_repo}/git/trees/{q_sha}"
            try:
                sub_resp = sess.get(sub_url, timeout=self.timeout)
                self._check_rate_limit(sub_resp, sub_url)
                sub_resp.raise_for_status()
                for item in sub_resp.json().get("tree", []):
                    if not isinstance(item, dict) or item.get("type") != "blob":
                        continue
                    fname = str(item.get("path") or "")
                    if fname.lower().endswith(".png"):
                        target_sets[folder].add(fname[:-4])
            except RateLimitError:
                raise
            except Exception as exc:
                all_ok = False
                logger.warning("Failed subdir tree lookup %s/%s: %s", repo_name, folder, exc)
        return all_ok

    def _fetch_tree_json(self, repo_name: str) -> tuple[dict, str]:
        """Fetch recursive git tree JSON trying HEAD then master."""
        sess = self._get_session()
        q_repo = self._quote_segment(repo_name, "repo_name")
        last_err: Exception | None = None
        for branch in ("HEAD", "master"):
            q_branch = self._quote_segment(branch, "branch")
            url = f"https://api.github.com/repos/libretro-thumbnails/{q_repo}/git/trees/{q_branch}?recursive=1"
            resp = sess.get(url, timeout=self.timeout)
            self._check_rate_limit(resp, url)
            if resp.status_code == 404:
                last_err = RepoNotFoundError(
                    tr("Репозиторий не найден: {repo}", repo=repo_name)
                )
                continue
            resp.raise_for_status()
            return resp.json(), branch
        if last_err is not None:
            raise last_err
        raise RepoNotFoundError(tr("Репозиторий не найден: {repo}", repo=repo_name))

    @staticmethod
    def _build_raw_rel_url(repo_name: str, branch: str, rel_path: str) -> str:
        q_repo = LibretroClient._quote_segment(repo_name, "repo_name")
        q_branch = LibretroClient._quote_segment(branch, "branch")
        q_rel = "/".join(
            urllib.parse.quote(seg, safe="")
            for seg in rel_path.split("/")
            if seg
        )
        return f"https://raw.githubusercontent.com/libretro-thumbnails/{q_repo}/{q_branch}/{q_rel}"

    @staticmethod
    def _resolve_git_symlink_target(current_rel_path: str, content: bytes) -> str | None:
        """If raw.githubusercontent.com returned a Git symlink body, return normalized repo-relative target path."""
        if not content or len(content) > _MAX_SYMLINK_BYTES:
            return None
        try:
            text = content.decode("utf-8").strip()
        except UnicodeDecodeError:
            return None
        if not text or "\n" in text or "\r" in text or "\x00" in text:
            return None
        if text.startswith(("<", "/", "\\")) or "://" in text:
            return None
        target = text.replace("\\", "/")
        if not target.lower().endswith(".png"):
            return None
        base_dir = posixpath.dirname(current_rel_path)
        norm = posixpath.normpath(posixpath.join(base_dir, target))
        if norm.startswith("/") or norm == ".." or norm.startswith("../"):
            return None
        if not norm.lower().endswith(".png"):
            return None
        return norm

    def _fetch_raw_png(
        self,
        repo_name: str,
        thumb_type: str,
        remote_stem: str,
        branch: str = "master",
        *,
        stream: bool = False,
        raise_on_invalid: bool = True,
    ) -> bytes | None:
        if thumb_type not in THUMB_TYPES:
            raise ValueError(f"Invalid thumbnail type: {thumb_type}")
        sess = self._get_session()
        branches = [branch] if branch == "master" else [branch, "master"]
        raw_headers = {"Authorization": None, "Accept": "*/*"}
        initial_rel = f"{thumb_type}/{remote_stem}.png"

        for br in branches:
            rel_path = initial_rel
            visited = {rel_path}
            for _hop in range(_MAX_SYMLINK_HOPS + 1):
                url = self._build_raw_rel_url(repo_name, br, rel_path)
                with sess.get(
                    url, timeout=self.timeout, stream=stream, headers=raw_headers
                ) as resp:
                    if resp.status_code == 404:
                        break
                    resp.raise_for_status()
                    content = resp.content
                if content.startswith(PNG_MAGIC):
                    return content
                next_rel = self._resolve_git_symlink_target(rel_path, content)
                if next_rel and next_rel not in visited and _hop < _MAX_SYMLINK_HOPS:
                    logger.debug("Following Git symlink %s -> %s", rel_path, next_rel)
                    visited.add(next_rel)
                    rel_path = next_rel
                    continue
                if raise_on_invalid:
                    raise LibretroError(tr("Ответ не является PNG: {url}", url=url))
                break
        return None

    @staticmethod
    def build_raw_url(
        repo_name: str, thumb_type: str, remote_stem: str, branch: str = "master"
    ) -> str:
        """Construct raw.githubusercontent.com URL for a thumbnail PNG."""
        if thumb_type not in THUMB_TYPES:
            raise ValueError(f"Invalid thumbnail type: {thumb_type}")
        return LibretroClient._build_raw_rel_url(
            repo_name, branch, f"{thumb_type}/{remote_stem}.png"
        )

    def download_thumbnail(
        self,
        repo_name: str,
        thumb_type: str,
        remote_stem: str,
        dest_path: Path,
        branch: str = "master",
    ) -> bool:
        """Download a PNG thumbnail from raw.githubusercontent.com to dest_path atomically."""
        content = self._fetch_raw_png(
            repo_name,
            thumb_type,
            remote_stem,
            branch=branch,
            stream=True,
            raise_on_invalid=True,
        )
        if content is None:
            return False
        write_bytes_atomic(dest_path, content)
        return True

    def download_preview_bytes(
        self,
        repo_name: str,
        thumb_type: str,
        remote_stem: str,
        branch: str = "master",
    ) -> bytes | None:
        """Download raw PNG bytes in memory for UI preview."""
        return self._fetch_raw_png(
            repo_name,
            thumb_type,
            remote_stem,
            branch=branch,
            stream=False,
            raise_on_invalid=False,
        )

    def clear_cache(self) -> int:
        """Remove cached repository index JSON files. Returns count removed."""
        removed = 0
        with self._lock:
            self._mem_indices.clear()
            self._org_repos_mem = None
        if self.org_cache_file.is_file():
            self.org_cache_file.unlink(missing_ok=True)
            removed += 1
        if self.repos_cache_dir.is_dir():
            for f in self.repos_cache_dir.glob("*.json"):
                f.unlink(missing_ok=True)
                removed += 1
        return removed
