"""RetroArch cheat (.cht) management and libretro-database GitHub downloader."""

from __future__ import annotations

import difflib
import json
import os
import re
import threading
import time
import urllib.parse
import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

import requests

from . import USER_AGENT
from .config import DEFAULT_CACHE_DIR
from .libretro_client import RateLimitError, ThreadSessionBox, write_bytes_atomic
from .models import GameEntry, PlaylistInfo
from .overlay_manager import resolve_retroarch_ref
from .remap_manager import extract_rom_stem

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


@dataclass(slots=True)
class GameCheatStatus:
    """Local cheat availability for a single playlist game entry."""

    game: GameEntry
    system_dir: str
    cht_path: Path | None
    total_cheats: int = 0
    enabled_cheats: int = 0

    @property
    def has_cheats(self) -> bool:
        return self.cht_path is not None and self.cht_path.is_file()


_CHEAT_SYSTEM_ALIASES: dict[str, str] = {
    "autobleem": "Sony - PlayStation",
    "ps1": "Sony - PlayStation",
    "psx": "Sony - PlayStation",
    "playstation": "Sony - PlayStation",
    "ps2": "Sony - PlayStation 2",
    "psp": "Sony - PlayStation Portable",
    "snes": "Nintendo - Super Nintendo Entertainment System",
    "super nintendo": "Nintendo - Super Nintendo Entertainment System",
    "nes": "Nintendo - Nintendo Entertainment System",
    "famicom": "Nintendo - Nintendo Entertainment System",
    "gba": "Nintendo - Game Boy Advance",
    "gbc": "Nintendo - Game Boy Color",
    "gb": "Nintendo - Game Boy",
    "n64": "Nintendo - Nintendo 64",
    "nds": "Nintendo - Nintendo DS",
    "gamecube": "Nintendo - GameCube",
    "genesis": "Sega - Mega Drive - Genesis",
    "mega drive": "Sega - Mega Drive - Genesis",
    "megadrive": "Sega - Mega Drive - Genesis",
    "saturn": "Sega - Saturn",
    "dreamcast": "Sega - Dreamcast",
    "master system": "Sega - Master System - Mark III",
    "game gear": "Sega - Game Gear",
    "sega cd": "Sega - Mega-CD - Sega CD",
    "32x": "Sega - 32X",
    "pc engine": "NEC - PC Engine - TurboGrafx 16",
    "turbografx": "NEC - PC Engine - TurboGrafx 16",
    "neo geo": "SNK - Neo Geo",
    "atari 2600": "Atari - 2600",
    "fbneo": "FBNeo - Arcade Games",
    "mame": "MAME",
}

_PARENS_TAGS_RE = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_SEARCH_NON_ALNUM_RE = re.compile(r"[^\w]+", re.UNICODE)
_SEARCH_STOP_WORDS = frozenset({"and", "the", "a", "an", "of"})
_AND_WORD_RE = re.compile(r"\band\b")
_REGION_TOKEN_RE = re.compile(r"\((USA|Europe|Japan|World|UK|France|Germany|Spain|Italy|Korea)\)", re.IGNORECASE)


def normalize_cheat_title(name: str) -> str:
    """Normalize a game or .cht title by stripping extension, region/version tags, and punctuation.

    Treats '&', '_', and standalone 'and' equivalently (libretro-database sanitizes '&' to '_').
    """
    s = (name or "").strip()
    if s.lower().endswith(".cht"):
        s = s[:-4]
    s = _PARENS_TAGS_RE.sub("", s)
    cleaned = _NON_ALNUM_RE.sub(" ", s.casefold()).strip()
    tokens = [t for t in cleaned.split() if t != "and"]
    return " ".join(tokens) if tokens else cleaned


def score_cheat_search_match(query: str, text: str) -> float:
    """Score how well text matches query (0.0 = no match, higher = better).

    Supports sanitized symbols (&/_/:), moved articles (', The' vs 'The ...'),
    'and' vs '&', and fuzzy title matching.
    """
    q_raw = (query or "").strip()
    if not q_raw:
        return 1.0
    t_cf = (text or "").casefold()
    q_cf = q_raw.casefold()
    if q_cf in t_cf:
        return 3.0

    q_norm = _SEARCH_NON_ALNUM_RE.sub(" ", q_cf.replace("_", " ")).strip()
    if not q_norm:
        return 1.0
    t_norm = _SEARCH_NON_ALNUM_RE.sub(" ", t_cf.replace("_", " ")).strip()
    if q_norm in t_norm:
        return 2.5

    q_tokens = q_norm.split()
    t_words = t_norm.split()
    t_word_set = set(t_words)

    # Full token match
    if all(tok in t_norm or tok in t_word_set for tok in q_tokens):
        return 2.2

    # Significant token match (ignoring filler words like 'and', 'the', 'of', 'a', 'an')
    q_sig = [tok for tok in q_tokens if tok not in _SEARCH_STOP_WORDS] or q_tokens
    sig_hits = sum(1 for tok in q_sig if tok in t_norm or tok in t_word_set)
    if sig_hits == len(q_sig):
        # Prefer entries whose base title length is closer to the query
        return 2.0

    # Partial token overlap + fuzzy base-title similarity
    if len(q_sig) >= 2 and sig_hits / len(q_sig) >= 0.65:
        return 1.0 + 0.5 * (sig_hits / len(q_sig))

    if len(q_norm) >= 5:
        t_base = normalize_cheat_title(text)
        q_base = normalize_cheat_title(q_raw)
        if t_base and q_base:
            ratio = difflib.SequenceMatcher(None, q_base, t_base).ratio()
            if ratio >= 0.72:
                return ratio
    return 0.0


def matches_cheat_search_query(query: str, text: str) -> bool:
    """Return True if text matches query (including fuzzy and sanitized-symbol matches)."""
    return score_cheat_search_match(query, text) > 0.0


def _extract_region_tokens(name: str) -> set[str]:
    return {m.group(1).casefold() for m in _REGION_TOKEN_RE.finditer(name or "")}


def resolve_cheat_system_name(
    playlist_name: str,
    available_systems: Sequence[str] | None = None,
) -> str:
    """Resolve a RetroArch playlist name to the corresponding cheats/<system>/ directory name."""
    raw = (playlist_name or "").strip()
    if not raw:
        return ""
    low = raw.casefold()
    candidate = _CHEAT_SYSTEM_ALIASES.get(low, raw)
    if candidate == raw:
        for alias, target in _CHEAT_SYSTEM_ALIASES.items():
            if alias in low and len(alias) >= 4:
                candidate = target
                break

    if available_systems:
        by_cf = {s.casefold(): s for s in available_systems}
        if raw.casefold() in by_cf:
            return by_cf[raw.casefold()]
        if candidate.casefold() in by_cf:
            return by_cf[candidate.casefold()]
        cand_norm = _NON_ALNUM_RE.sub(" ", candidate.casefold()).strip()
        for s in available_systems:
            if _NON_ALNUM_RE.sub(" ", s.casefold()).strip() == cand_norm:
                return s
        best = difflib.get_close_matches(candidate, list(available_systems), n=1, cutoff=0.78)
        if best:
            return best[0]
    return candidate


def _count_cht_quick(cht_path: Path) -> tuple[int, int]:
    """Return (total_cheats, enabled_cheats) for a local .cht file."""
    try:
        cf = parse_cht(cht_path)
    except OSError:
        return 0, 0
    total = len(cf.cheats)
    enabled = sum(1 for c in cf.cheats if c.enable)
    return total, enabled


def inspect_playlist_cheats(
    retroarch_dir: Path,
    playlist: PlaylistInfo,
) -> tuple[str, list[GameCheatStatus]]:
    """Inspect local .cht availability for every game in a playlist."""
    cheats_root = resolve_cheats_dir(retroarch_dir)
    existing_dirs: list[str] = []
    if cheats_root.is_dir():
        try:
            with os.scandir(cheats_root) as it:
                existing_dirs = [e.name for e in it if e.is_dir(follow_symlinks=False)]
        except OSError:
            existing_dirs = []

    system_dir = resolve_cheat_system_name(playlist.name, existing_dirs)
    by_exact: dict[str, Path] = {}
    by_norm: dict[str, list[Path]] = {}
    sys_path = cheats_root / system_dir if system_dir else cheats_root
    if sys_path.is_dir():
        try:
            with os.scandir(sys_path) as it:
                for entry in it:
                    if entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(".cht"):
                        p = Path(entry.path)
                        by_exact[p.stem.casefold()] = p
                        nk = normalize_cheat_title(p.stem)
                        if nk:
                            by_norm.setdefault(nk, []).append(p)
        except OSError:
            pass

    count_cache: dict[Path, tuple[int, int]] = {}
    statuses: list[GameCheatStatus] = []
    for game in playlist.games:
        stem = extract_rom_stem(game.path) or ""
        matched: Path | None = None
        for key in (game.sanitized_name, game.label, stem):
            k = (key or "").strip().casefold()
            if k and k in by_exact:
                matched = by_exact[k]
                break
        if matched is None:
            for key in (game.label, stem):
                nk = normalize_cheat_title(key)
                cands = by_norm.get(nk)
                if cands:
                    if len(cands) == 1:
                        matched = cands[0]
                    else:
                        g_regs = _extract_region_tokens(game.label) | _extract_region_tokens(stem)
                        matched = next(
                            (c for c in cands if g_regs and (_extract_region_tokens(c.stem) & g_regs)),
                            cands[0],
                        )
                    break

        total, enabled = 0, 0
        if matched is not None:
            if matched not in count_cache:
                count_cache[matched] = _count_cht_quick(matched)
            total, enabled = count_cache[matched]
        statuses.append(
            GameCheatStatus(
                game=game,
                system_dir=system_dir,
                cht_path=matched,
                total_cheats=total,
                enabled_cheats=enabled,
            )
        )
    return system_dir, statuses


def match_remote_cheat_filename(
    game: GameEntry,
    remote_files: Sequence[str],
) -> str | None:
    """Find the best matching .cht filename from libretro-database for a game entry."""
    if not remote_files:
        return None
    stem = extract_rom_stem(game.path) or ""
    by_exact: dict[str, str] = {}
    by_norm: dict[str, list[str]] = {}
    for fname in remote_files:
        base = fname[:-4] if fname.lower().endswith(".cht") else fname
        by_exact[base.casefold()] = fname
        nk = normalize_cheat_title(base)
        if nk:
            by_norm.setdefault(nk, []).append(fname)

    for key in (game.sanitized_name, game.label, stem):
        k = (key or "").strip().casefold()
        if k and k in by_exact:
            return by_exact[k]

    g_regs = _extract_region_tokens(game.label) | _extract_region_tokens(stem)
    for key in (game.label, stem):
        nk = normalize_cheat_title(key)
        cands = by_norm.get(nk)
        if cands:
            if len(cands) == 1:
                return cands[0]
            if g_regs:
                for c in cands:
                    if _extract_region_tokens(c) & g_regs:
                        return c
            return cands[0]

    # High-threshold fuzzy fallback on normalized base titles
    query_norm = normalize_cheat_title(game.label) or normalize_cheat_title(stem)
    if not query_norm or len(query_norm) < 4:
        return None
    best_norm = ""
    best_ratio = 0.0
    for nk in by_norm:
        if abs(len(nk) - len(query_norm)) > max(6, len(query_norm) // 3):
            continue
        ratio = difflib.SequenceMatcher(None, query_norm, nk).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_norm = nk
    if best_ratio >= 0.88 and best_norm in by_norm:
        cands = by_norm[best_norm]
        if g_regs:
            for c in cands:
                if _extract_region_tokens(c) & g_regs:
                    return c
        return cands[0]
    return None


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
        self,
        system: str,
        filename: str,
        dest_dir: Path,
        *,
        local_filename: str = "",
    ) -> Path:
        """Download a raw .cht file from libretro-database into dest_dir/<system>/<local_filename or filename>."""
        safe_sys = _validate_safe_name(system, "system")
        safe_remote = _validate_safe_name(filename, "filename")
        safe_local = _validate_safe_name(local_filename or filename, "filename")
        base_resolved = Path(dest_dir).resolve()
        dest = Path(dest_dir) / safe_sys / safe_local
        if not dest.resolve().is_relative_to(base_resolved):
            raise ValueError(f"Unsafe target path: {dest}")

        q_sys = urllib.parse.quote(safe_sys, safe="")
        q_file = urllib.parse.quote(safe_remote, safe="")
        url = f"https://raw.githubusercontent.com/{self.REPO}/master/cht/{q_sys}/{q_file}"
        sess = self._get_session()
        resp = sess.get(url, timeout=self.timeout, headers={"Authorization": None})
        resp.raise_for_status()
        write_bytes_atomic(dest, resp.content)
        return dest


# ------------------------------------------------------------------
# External Cheat Format Parsers, Merge & GameHacking.org Helper
# ------------------------------------------------------------------

_HEX_PAIR_RE = re.compile(r"^[0-9A-Fa-f]{6,8}[\s:]+[0-9A-Fa-f]{2,8}$")
_GG_DASH_RE = re.compile(r"^[A-Za-z0-9]{3,4}-[A-Za-z0-9]{3,4}(?:-[A-Za-z0-9]{3,4})?$")
_NES_GG_RE = re.compile(r"^[AEPOZXLUGKISTVYN]{6}(?:[AEPOZXLUGKISTVYN]{2})?$", re.IGNORECASE)
_DS_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$", re.MULTILINE)
_DS_KV_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9_]*)\s*=\s*(.*)$")
_DS_HEX_LINE_RE = re.compile(r"^[0-9A-Fa-f?]{6,8}\s+[0-9A-Fa-f?]{2,8}$")
_CW_TAG_RE = re.compile(r"^\s*_(S|G|C[012]|L)\s+(.*)$")
_LIBRETRO_DETECT_RE = re.compile(r"^\s*cheat\d+_(?:desc|code)\s*=", re.MULTILINE)
_CW_DETECT_RE = re.compile(r"^\s*_(?:S|G|C[012]|L)\s+", re.MULTILINE)
_CLEAN_SEARCH_TAG_RE = re.compile(r"\s*(?:\([^)]*\)|\[[^\]]*\])")


@dataclass
class CwCheatGame:
    """Single game section parsed from a CWCheat / PPSSPP cheat.db or .ini file."""

    serial: str
    title: str
    cheats: list[CheatCode] = field(default_factory=list)


@dataclass
class ExternalCheatImportResult:
    """Result of auto-detecting and parsing an external cheat file or pasted text."""

    format_name: str  # "libretro" | "duckstation" | "cwcheat" | "raw_text" | "unknown"
    cheats: list[CheatCode] = field(default_factory=list)
    skipped_count: int = 0
    cwcheat_games: list[CwCheatGame] = field(default_factory=list)


def parse_libretro_cht_text(text: str) -> list[CheatCode]:
    """Parse RetroArch / libretro .cht content from a string."""
    fields: dict[str, str] = {}
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith(";") or "=" not in s:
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

    if count <= 0 and max_present_idx >= 0:
        count = max_present_idx + 1
    effective_count = min(max(0, count), max(0, max_present_idx + 1), 50000)
    codes: list[CheatCode] = []
    for idx in range(effective_count):
        desc = fields.get(f"cheat{idx}_desc", "").strip()
        code = fields.get(f"cheat{idx}_code", "").strip()
        en_raw = fields.get(f"cheat{idx}_enable", "false").strip().lower()
        if not desc and not code:
            continue
        codes.append(
            CheatCode(
                desc=desc or f"Cheat {idx + 1}",
                code=code,
                enable=(en_raw == "true"),
                extra_fields=dict(item_extras.get(idx, {})),
            )
        )
    return codes


def parse_duckstation_cht_text(text: str) -> tuple[list[CheatCode], int]:
    """Parse DuckStation INI-style .cht/.patch text into RetroArch CheatCode list.

    Returns (codes, skipped_count) where skipped_count tracks incompatible blocks
    such as Assembly patches or emulator-setting overrides.
    """
    codes: list[CheatCode] = []
    skipped = 0

    cur_name: str | None = None
    cur_type = "gameshark"
    cur_lines: list[str] = []
    cur_options: list[tuple[str, str]] = []

    def _flush() -> None:
        nonlocal skipped
        if cur_name is None:
            return
        if cur_type.casefold() != "gameshark" or not cur_lines:
            skipped += 1
            return
        joined = "+".join(cur_lines)
        if "?" in joined:
            if cur_options:
                # Expand up to 16 explicit Option = Label:Hex entries
                for opt_label, opt_val in cur_options[:16]:
                    val_hex = opt_val.strip().upper()
                    expanded = re.sub(
                        r"\?+",
                        lambda m: val_hex.zfill(len(m.group(0)))[-len(m.group(0)) :],
                        joined,
                    )
                    codes.append(
                        CheatCode(
                            desc=f"{cur_name} ({opt_label})",
                            code=expanded,
                            enable=False,
                        )
                    )
            else:
                skipped += 1
            return
        codes.append(CheatCode(desc=cur_name, code=joined, enable=False))

    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith(";") or s.startswith("#"):
            continue
        sm = _DS_SECTION_RE.match(s)
        if sm:
            _flush()
            cur_name = sm.group(1).strip()
            cur_type = "gameshark"
            cur_lines = []
            cur_options = []
            continue
        if cur_name is None:
            continue
        kvm = _DS_KV_RE.match(s)
        if kvm:
            k = kvm.group(1).strip().casefold()
            v = kvm.group(2).strip()
            if k == "type":
                cur_type = v
            elif k == "option" and ":" in v:
                opt_label, opt_val = v.rsplit(":", 1)
                cur_options.append((opt_label.strip(), opt_val.strip()))
            continue
        if _DS_HEX_LINE_RE.match(s):
            parts = s.split()
            cur_lines.append(f"{parts[0].upper()} {parts[1].upper()}")

    _flush()
    return codes, skipped


def parse_cwcheat_text(text: str) -> list[CwCheatGame]:
    """Parse CWCheat / PPSSPP cheat.db or .ini text into per-game cheat lists."""
    games: list[CwCheatGame] = []
    cur_game: CwCheatGame | None = None
    cur_desc: str | None = None
    cur_enable = False
    cur_lines: list[str] = []

    def _flush_cheat() -> None:
        nonlocal cur_desc, cur_enable, cur_lines
        if cur_game is not None and cur_desc is not None and cur_lines:
            cur_game.cheats.append(
                CheatCode(desc=cur_desc, code="+".join(cur_lines), enable=cur_enable)
            )
        cur_desc = None
        cur_enable = False
        cur_lines = []

    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith("#") or s.startswith(";"):
            continue
        m = _CW_TAG_RE.match(s)
        if not m:
            continue
        tag = m.group(1).upper()
        val = m.group(2).strip()
        if tag == "S":
            _flush_cheat()
            cur_game = CwCheatGame(serial=val, title="")
            games.append(cur_game)
        elif tag == "G":
            if cur_game is None:
                cur_game = CwCheatGame(serial="", title=val)
                games.append(cur_game)
            else:
                cur_game.title = val
        elif tag in ("C0", "C1", "C2"):
            _flush_cheat()
            if cur_game is None:
                cur_game = CwCheatGame(serial="", title="CWCheat")
                games.append(cur_game)
            cur_desc = val or "Cheat"
            cur_enable = tag == "C1"
        elif tag == "L":
            if cur_desc is not None:
                parts = val.split()
                if len(parts) >= 2:
                    cur_lines.append(f"{parts[0].upper()} {parts[1].upper()}")
                elif parts:
                    cur_lines.append(parts[0].upper())

    _flush_cheat()
    return [g for g in games if g.cheats]


def _is_raw_cheat_code_line(line: str) -> bool:
    s = line.strip()
    if not s or len(s) > 40:
        return False
    return bool(_HEX_PAIR_RE.match(s) or _GG_DASH_RE.match(s) or _NES_GG_RE.match(s))


def parse_raw_cheat_text(text: str) -> list[CheatCode]:
    """Parse pasted plain-text cheat blocks (description line followed by hex/GG code lines)."""
    codes: list[CheatCode] = []
    cur_desc = ""
    cur_lines: list[str] = []

    def _flush() -> None:
        nonlocal cur_desc, cur_lines
        if cur_lines:
            desc = cur_desc.strip().rstrip(":") or f"Cheat {len(codes) + 1}"
            codes.append(CheatCode(desc=desc, code="+".join(cur_lines), enable=False))
        cur_lines = []

    for raw in text.splitlines():
        s = raw.strip()
        if not s:
            _flush()
            continue
        if s.startswith("#") or s.startswith("//") or s.startswith(";"):
            continue
        if _is_raw_cheat_code_line(s):
            cur_lines.append(" ".join(s.split()).upper())
        else:
            _flush()
            cur_desc = s

    _flush()
    return codes


def parse_external_cheat_text(text: str, filename: str = "") -> ExternalCheatImportResult:
    """Auto-detect cheat format (libretro, CWCheat, DuckStation, raw text) and parse."""
    if not text or not text.strip():
        return ExternalCheatImportResult("unknown")

    if _LIBRETRO_DETECT_RE.search(text):
        return ExternalCheatImportResult("libretro", cheats=parse_libretro_cht_text(text))

    if _CW_DETECT_RE.search(text):
        cw_games = parse_cwcheat_text(text)
        first_cheats = list(cw_games[0].cheats) if cw_games else []
        return ExternalCheatImportResult(
            "cwcheat", cheats=first_cheats, cwcheat_games=cw_games
        )

    if _DS_SECTION_RE.search(text):
        ds_codes, skipped = parse_duckstation_cht_text(text)
        if ds_codes or skipped:
            return ExternalCheatImportResult(
                "duckstation", cheats=ds_codes, skipped_count=skipped
            )

    raw_codes = parse_raw_cheat_text(text)
    if raw_codes:
        return ExternalCheatImportResult("raw_text", cheats=raw_codes)

    return ExternalCheatImportResult("unknown")


def merge_cheat_codes(
    existing: list[CheatCode],
    incoming: list[CheatCode],
    *,
    replace: bool = False,
) -> tuple[list[CheatCode], int]:
    """Merge incoming cheats into existing list with deduplication or full replacement.

    Returns (merged_list, added_count).
    """
    if replace:
        return list(incoming), len(incoming)

    merged = list(existing)
    seen = {(c.desc.strip().casefold(), c.code.strip().upper()) for c in existing}
    added = 0
    for ch in incoming:
        key = (ch.desc.strip().casefold(), ch.code.strip().upper())
        if key in seen:
            continue
        seen.add(key)
        merged.append(ch)
        added += 1
    return merged, added


def build_gamehacking_search_url(game_label: str, system_name: str = "") -> str:
    """Build a Google search URL targeting GameHacking.org for the selected game."""
    clean_title = _CLEAN_SEARCH_TAG_RE.sub("", game_label or "").strip() or (game_label or "").strip()
    sys_hint = ""
    if system_name:
        # Take the short platform name after "Vendor - " if present
        parts = [p.strip() for p in system_name.split(" - ") if p.strip()]
        sys_hint = parts[-1] if parts else system_name.strip()
    terms = ["site:gamehacking.org"]
    if clean_title:
        terms.append(f'"{clean_title}"')
    if sys_hint and sys_hint.casefold() not in clean_title.casefold():
        terms.append(sys_hint)
    q = urllib.parse.quote_plus(" ".join(terms))
    return f"https://www.google.com/search?q={q}"


# ------------------------------------------------------------------
# DuckStation chtdb & CWCheat-Database-Plus Clients
# ------------------------------------------------------------------


@dataclass(frozen=True)
class DuckStationCheatEntry:
    """Entry in github.com/duckstation/chtdb (cheats/ or patches/)."""

    filename: str
    folder: str  # "cheats" or "patches"
    is_patch: bool
    serial: str


class DuckStationCheatsClient:
    """Cached client for browsing and converting PlayStation cheats from duckstation/chtdb."""

    REPO = "duckstation/chtdb"

    def __init__(
        self,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        github_token: str = "",
        timeout: int = 20,
    ) -> None:
        self.cache_dir = Path(cache_dir) / "duckstation_chtdb"
        self.timeout = timeout
        self._branch = "master"
        self._lock = threading.RLock()
        self._github_token = ""
        self._token_version = 0
        self._init_thread_id = threading.get_ident()
        self._thread_local = threading.local()
        self._sessions: weakref.WeakSet[requests.Session] = weakref.WeakSet()
        self.session = self._make_session("")
        self.update_token(github_token)

    def _make_session(self, token: str) -> requests.Session:
        sess = requests.Session()
        self._apply_session_headers(sess, token)
        with self._lock:
            self._sessions.add(sess)
        return sess

    def _apply_session_headers(self, sess: requests.Session, token: str) -> None:
        sess.headers["User-Agent"] = USER_AGENT
        sess.headers["Accept"] = "application/vnd.github+json"
        if token:
            sess.headers["Authorization"] = f"Bearer {token}"
        else:
            sess.headers.pop("Authorization", None)

    def update_token(self, token: str) -> None:
        clean = token.strip()
        with self._lock:
            self._github_token = clean
            self._token_version += 1
            for sess in list(self._sessions):
                self._apply_session_headers(sess, clean)

    def _get_session(self) -> requests.Session:
        if threading.get_ident() == self._init_thread_id:
            return self.session
        with self._lock:
            token = self._github_token
            ver = self._token_version
        sess = getattr(self._thread_local, "session", None)
        if sess is None:
            sess = self._make_session(token)
            self._thread_local.session = sess
            self._thread_local.token_version = ver
        elif getattr(self._thread_local, "token_version", -1) != ver:
            self._apply_session_headers(sess, token)
            self._thread_local.token_version = ver
        return sess

    def close(self) -> None:
        with self._lock:
            sessions = list(self._sessions)
            self._sessions.clear()
        for sess in sessions:
            try:
                sess.close()
            except Exception:
                pass

    def list_entries(
        self,
        *,
        include_patches: bool = False,
        force_refresh: bool = False,
    ) -> list[DuckStationCheatEntry]:
        """Return cached or freshly fetched list of .cht files from duckstation/chtdb."""
        cache_file = self.cache_dir / "tree.json"
        raw_items: list[dict[str, str]] | None = None
        if not force_refresh and cache_file.is_file():
            try:
                payload = json.loads(cache_file.read_text(encoding="utf-8-sig"))
                if isinstance(payload, dict) and isinstance(payload.get("items"), list):
                    self._branch = str(payload.get("branch") or "master")
                    raw_items = payload["items"]
            except Exception:
                raw_items = None

        if raw_items is None:
            sess = self._get_session()
            tree_data = None
            for branch in ("master", "main"):
                url = f"https://api.github.com/repos/{self.REPO}/git/trees/{branch}?recursive=1"
                resp = sess.get(url, timeout=self.timeout)
                if resp.status_code == 403 and resp.headers.get("X-RateLimit-Remaining") == "0":
                    raise RateLimitError(
                        "Превышен лимит GitHub API (60 запр./час). Добавьте GitHub Token в Настройках."
                    )
                if resp.status_code == 200:
                    self._branch = branch
                    tree_data = resp.json()
                    break
            if not isinstance(tree_data, dict):
                raise RuntimeError("Не удалось загрузить индекс duckstation/chtdb с GitHub.")
            raw_items = []
            for node in tree_data.get("tree", []):
                if not isinstance(node, dict) or node.get("type") != "blob":
                    continue
                p = str(node.get("path", ""))
                if not p.lower().endswith(".cht"):
                    continue
                if p.startswith("cheats/") or p.startswith("patches/"):
                    folder, fname = p.split("/", 1)
                    if "/" not in fname:
                        raw_items.append({"folder": folder, "filename": fname})
            raw_items.sort(key=lambda x: (x["folder"], x["filename"].casefold()))
            write_bytes_atomic(
                cache_file,
                json.dumps(
                    {"branch": self._branch, "items": raw_items}, ensure_ascii=False
                ).encode("utf-8"),
            )

        entries: list[DuckStationCheatEntry] = []
        for item in raw_items:
            folder = str(item.get("folder", "cheats"))
            fname = str(item.get("filename", ""))
            if not fname:
                continue
            is_patch = folder == "patches"
            if is_patch and not include_patches:
                continue
            serial = Path(fname).stem
            entries.append(
                DuckStationCheatEntry(
                    filename=fname,
                    folder=folder,
                    is_patch=is_patch,
                    serial=serial,
                )
            )
        return entries

    def download_and_convert(
        self,
        entry: DuckStationCheatEntry,
        dest_dir: Path,
        *,
        system_dir: str = "Sony - PlayStation",
        local_filename: str = "",
    ) -> tuple[Path, int, int]:
        """Download a DuckStation .cht/.patch and save converted RetroArch .cht.

        Returns (saved_path, imported_count, skipped_count).
        """
        safe_sys = _validate_safe_name(system_dir, "system")
        safe_remote = _validate_safe_name(entry.filename, "filename")
        safe_local = _validate_safe_name(local_filename or entry.filename, "filename")
        base_resolved = Path(dest_dir).resolve()
        dest = Path(dest_dir) / safe_sys / safe_local
        if not dest.resolve().is_relative_to(base_resolved):
            raise ValueError(f"Unsafe target path: {dest}")

        q_folder = urllib.parse.quote(entry.folder, safe="")
        q_file = urllib.parse.quote(safe_remote, safe="")
        url = f"https://raw.githubusercontent.com/{self.REPO}/{self._branch}/{q_folder}/{q_file}"
        sess = self._get_session()
        resp = sess.get(url, timeout=self.timeout, headers={"Authorization": None})
        resp.raise_for_status()
        text = resp.content.decode("utf-8-sig", errors="replace")
        codes, skipped = parse_duckstation_cht_text(text)
        if not codes:
            raise ValueError(
                "В файле не найдено совместимых GameShark-кодов (возможно, файл содержит только Assembly-патчи DuckStation)."
            )
        save_cht(CheatFile(file_path=dest, system_dir=safe_sys, name=dest.stem, cheats=codes))
        return dest, len(codes), skipped


class CwCheatDatabaseClient:
    """Cached client for Saramagrean/CWCheat-Database-Plus- (PSP cheat.db)."""

    REPO = "Saramagrean/CWCheat-Database-Plus-"

    def __init__(
        self,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        timeout: int = 30,
    ) -> None:
        self.cache_dir = Path(cache_dir) / "cwcheat_db"
        self.timeout = timeout
        self._lock = threading.RLock()
        self._cached_games: list[CwCheatGame] | None = None
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT

    def close(self) -> None:
        try:
            self.session.close()
        except Exception:
            pass

    def list_games(self, *, force_refresh: bool = False) -> list[CwCheatGame]:
        """Download/cache cheat.db and return parsed CwCheatGame entries."""
        with self._lock:
            if not force_refresh and self._cached_games is not None:
                return list(self._cached_games)

        cache_file = self.cache_dir / "cheat.db"
        raw_text: str | None = None
        if not force_refresh and cache_file.is_file():
            try:
                raw_text = cache_file.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                raw_text = None

        if raw_text is None:
            content: bytes | None = None
            last_err: Exception | None = None
            for branch in ("master", "main"):
                url = f"https://raw.githubusercontent.com/{self.REPO}/{branch}/cheat.db"
                try:
                    resp = self.session.get(
                        url, timeout=self.timeout, headers={"Authorization": None}
                    )
                    if resp.status_code == 200 and resp.content:
                        content = resp.content
                        break
                except Exception as exc:
                    last_err = exc
            if content is None:
                if last_err is not None:
                    raise last_err
                raise RuntimeError("Не удалось скачать cheat.db из CWCheat-Database-Plus-.")
            write_bytes_atomic(cache_file, content)
            raw_text = content.decode("utf-8-sig", errors="replace")

        games = parse_cwcheat_text(raw_text)
        games.sort(key=lambda g: ((g.title or g.serial).casefold(), g.serial.casefold()))
        with self._lock:
            self._cached_games = games
        return list(games)

    def export_game_to_cht(
        self,
        game: CwCheatGame,
        dest_dir: Path,
        *,
        system_dir: str = "Sony - PlayStation Portable",
        local_filename: str = "",
    ) -> Path:
        """Export a CwCheatGame into a RetroArch .cht file under dest_dir/<system_dir>/."""
        safe_sys = _validate_safe_name(system_dir, "system")
        base_name = local_filename or f"{game.title or game.serial or 'PSP_Cheats'}.cht"
        base_name = re.sub(r'[<>:"/\\|?*]+', "_", base_name).strip()
        if not base_name.lower().endswith(".cht"):
            base_name += ".cht"
        safe_local = _validate_safe_name(base_name, "filename")
        base_resolved = Path(dest_dir).resolve()
        dest = Path(dest_dir) / safe_sys / safe_local
        if not dest.resolve().is_relative_to(base_resolved):
            raise ValueError(f"Unsafe target path: {dest}")
        save_cht(CheatFile(file_path=dest, system_dir=safe_sys, name=dest.stem, cheats=list(game.cheats)))
        return dest
