"""Smart game title matcher for RetroArch playlists."""

from __future__ import annotations

import difflib
import ntpath
import posixpath
import re
import threading
from collections import defaultdict
from typing import Sequence

from .i18n import get_language, tr
from .libretro_client import RepoIndex
from .models import GameEntry, MatchCandidate
from .playlist_parser import sanitize_thumbnail_name

GENERIC_DIRS = {
    "games",
    "roms",
    "psx",
    "ps1",
    "playstation",
    "naomi",
    "media",
    "retroarch",
    "downloads",
    "usb",
    "iso",
    "chd",
    "pbp",
}

_THUMB_HINT_GENERIC_DIRS = GENERIC_DIRS | {
    "ps2",
    "ps3",
    "psp",
    "vita",
    "dreamcast",
    "megadrive",
    "genesis",
    "snes",
    "nes",
    "gba",
    "gbc",
    "gb",
    "n64",
    "nds",
    "3ds",
    "gamecube",
    "wii",
    "wiiu",
    "switch",
    "mame",
    "fbneo",
    "arcade",
    "app0:",
    "sdmc:",
    "ux0:",
    "uma0:",
    "sd:",
    "mass:",
    "ms0:",
    "ef0:",
    "dev_hdd0",
}

_ARCHIVE_HASH_RE = re.compile(r"\.(?:zip|7z|apk|rar)#", re.IGNORECASE)
_DEVICE_PREFIX_RE = re.compile(r"^[A-Za-z0-9]+:$")

SERIAL_TAG_RE = re.compile(
    r"\[(?:SLUS|SCUS|SLES|SCES|SLPS|SCPS|SLPM|SIPS|PAPX|PBPX|ULUS|UCUS|ULES)[-_ ]?\d{3,6}\]",
    re.IGNORECASE,
)
BRACKET_REGION_MAP = {
    "[U]": "(USA)",
    "[USA]": "(USA)",
    "[NTSC-U]": "(USA)",
    "[E]": "(Europe)",
    "[EUR]": "(Europe)",
    "[PAL]": "(Europe)",
    "[J]": "(Japan)",
    "[JPN]": "(Japan)",
    "[NTSC-J]": "(Japan)",
    "[W]": "(World)",
}
DISC_REV_RE = re.compile(
    r"\s*[\(\[](?:Disc|Disk|Track|Rev|v\d+(?:\.\d+)*)[^\)\]]*[\)\]]",
    re.IGNORECASE,
)
PARENS_BRACKETS_RE = re.compile(r"\([^)]*\)|\[[^\]]*\]")
LANG_HYPHEN_RE = re.compile(r"\(([A-Za-z]{2}(?:-[A-Za-z]{2})+)\)")
NON_ALNUM_SPACE_RE = re.compile(r"[^a-z0-9]+")
TRAILING_ARTICLE_RE = re.compile(r"^(.+?),\s*(the|a|an)$", re.IGNORECASE)


_BRACKET_REGION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(re.escape(k), re.IGNORECASE), v)
    for k, v in BRACKET_REGION_MAP.items()
]
_MULTI_SPACE_RE = re.compile(r"\s{2,}")


def split_archive_rom_path(rom_path: str) -> tuple[str, str]:
    """Split 'archive.zip#inner.sfc' into (outer_path, inner_path), ignoring '#' in titles."""
    m = _ARCHIVE_HASH_RE.search(rom_path)
    if m:
        hash_idx = m.end() - 1
        return rom_path[:hash_idx], rom_path[hash_idx + 1 :]
    return rom_path, ""


def extract_path_hints(rom_path: str) -> tuple[str | None, str | None]:
    """Extract (parent_folder_if_not_generic, file_stem) from POSIX, Windows, or console path."""
    if not rom_path:
        return None, None
    outer_path, _inner = split_archive_rom_path(rom_path)
    normalized = outer_path.replace("\\", "/")
    if "/" not in normalized:
        normalized = ntpath.split(outer_path)[1]
    dirname = posixpath.dirname(normalized)
    basename = posixpath.basename(normalized)

    file_stem: str | None = None
    if basename:
        stem, _ext = posixpath.splitext(basename)
        file_stem = stem.strip() or None

    parent_name: str | None = None
    if dirname:
        folder = posixpath.basename(dirname.rstrip("/"))
        if (
            folder
            and not _DEVICE_PREFIX_RE.match(folder)
            and folder.casefold() not in _THUMB_HINT_GENERIC_DIRS
        ):
            parent_name = folder.strip() or None

    return parent_name, file_stem


def clean_rom_name(name: str) -> str:
    """Clean serials, shorthand region brackets, and disc/rev tags from a ROM filename."""
    s = SERIAL_TAG_RE.sub("", name)
    for pat, repl in _BRACKET_REGION_PATTERNS:
        s = pat.sub(repl, s)
    s = LANG_HYPHEN_RE.sub(lambda m: "(" + m.group(1).replace("-", ",") + ")", s)
    s = DISC_REV_RE.sub("", s)
    s = _MULTI_SPACE_RE.sub(" ", s).strip()
    return s


def extract_region(text: str) -> str | None:
    """Detect canonical region (USA, Europe, Japan, World) from tags in text."""
    lower = text.lower()
    if "(usa)" in lower or "[u]" in lower or "[usa]" in lower or "[ntsc-u]" in lower:
        return "USA"
    if "(europe)" in lower or "[e]" in lower or "[eur]" in lower or "[pal]" in lower:
        return "Europe"
    if "(japan)" in lower or "[j]" in lower or "[jpn]" in lower or "[ntsc-j]" in lower:
        return "Japan"
    if "(world)" in lower or "[w]" in lower:
        return "World"
    return None


def normalize_base(name: str) -> str:
    """Normalize a title by stripping tags, contractions, articles, and punctuation."""
    s = PARENS_BRACKETS_RE.sub(" ", name)
    s = s.strip()
    m = TRAILING_ARTICLE_RE.match(s)
    if m:
        s = f"{m.group(2)} {m.group(1)}"
    s = s.lower()
    s = s.replace("you're", "you are").replace("you’re", "you are")
    s = s.replace("&", " and ")
    s = NON_ALNUM_SPACE_RE.sub(" ", s)
    return " ".join(s.split())


def normalize_compact(name: str) -> str:
    """Normalize title with all spaces removed for spaceless comparisons."""
    return normalize_base(name).replace(" ", "")


def _region_rank(remote_name: str, preferred_region: str | None) -> int:
    region = extract_region(remote_name)
    if preferred_region and region == preferred_region:
        return 0
    order = {"USA": 1, "World": 2, "Europe": 3, "Japan": 4}
    return order.get(region or "", 5)


def _is_variant_release(remote_name: str) -> bool:
    lower = remote_name.lower()
    return any(
        tag in lower
        for tag in ("(beta", "(demo", "(proto", "(sample", "(promo", "(rev ", "(alt", "(unl")
    )


class GameMatcher:
    """Pre-indexed matcher between local GameEntry items and a RepoIndex."""

    def __init__(self, index: RepoIndex) -> None:
        self.index = index
        self.exact_set: set[str] = set(index.all_names)
        self.lower_map: dict[str, list[str]] = defaultdict(list)
        self.norm_base_map: dict[str, list[str]] = defaultdict(list)
        self.compact_base_map: dict[str, list[str]] = defaultdict(list)

        for name in index.all_names:
            self.lower_map[name.casefold()].append(name)
            nb = normalize_base(name)
            if nb:
                self.norm_base_map[nb].append(name)
            cb = nb.replace(" ", "")
            if cb:
                self.compact_base_map[cb].append(name)

        self.unique_norm_bases: list[tuple[str, frozenset[str], list[str]]] = [
            (nb, frozenset(nb.split()), names)
            for nb, names in self.norm_base_map.items()
        ]
        self._cache_lock = threading.Lock()
        self._match_cache: dict[
            tuple[str, str, str, tuple[str, ...], int, bool], list[MatchCandidate]
        ] = {}

    def has_cached_full_match(
        self,
        game: GameEntry,
        required_types: Sequence[str] = ("Named_Snaps", "Named_Titles"),
        top_n: int = 1,
    ) -> bool:
        """Return True if a full (fuzzy-enabled) match result is already cached."""
        key = (get_language(), game.label, game.path, tuple(sorted(set(required_types))), top_n, True)
        with self._cache_lock:
            return key in self._match_cache

    def _make_candidate(
        self, remote_name: str, score: float, reason: str
    ) -> MatchCandidate:
        return MatchCandidate(
            remote_name=remote_name,
            score=round(min(1.0, max(0.0, score)), 4),
            reason=reason,
            has_snap=remote_name in self.index.snaps,
            has_title=remote_name in self.index.titles,
            has_boxart=remote_name in self.index.boxarts,
        )

    def _sort_key(
        self,
        cand: MatchCandidate,
        required_types: Sequence[str],
        preferred_region: str | None,
    ) -> tuple:
        req_count = sum(1 for t in required_types if cand.has_type(t))
        all_req = 0 if req_count == len(required_types) else 1
        return (
            -round(cand.score, 4),
            all_req,
            -req_count,
            _region_rank(cand.remote_name, preferred_region),
            1 if _is_variant_release(cand.remote_name) else 0,
            len(cand.remote_name),
            cand.remote_name.casefold(),
        )

    def match(
        self,
        game: GameEntry,
        required_types: Sequence[str] = ("Named_Snaps", "Named_Titles"),
        top_n: int = 10,
        allow_fuzzy: bool = True,
    ) -> list[MatchCandidate]:
        """Return top matching remote entries sorted by confidence and tie-breakers."""
        req_key = tuple(sorted(set(required_types)))
        lang = get_language()
        full_key = (lang, game.label, game.path, req_key, top_n, True)
        fast_key = (lang, game.label, game.path, req_key, top_n, False)
        with self._cache_lock:
            cached = self._match_cache.get(full_key)
            if cached is not None:
                return list(cached)
            if not allow_fuzzy:
                cached = self._match_cache.get(fast_key)
                if cached is not None:
                    return list(cached)

        folder_hint, file_stem = extract_path_hints(game.path)
        preferred_region = (
            extract_region(game.label)
            or (extract_region(folder_hint) if folder_hint else None)
            or (extract_region(file_stem) if file_stem else None)
        )

        best_by_name: dict[str, MatchCandidate] = {}

        def add_match(remote_name: str, score: float, reason: str) -> None:
            existing = best_by_name.get(remote_name)
            if existing is None or score > existing.score:
                best_by_name[remote_name] = self._make_candidate(remote_name, score, reason)

        # Build source strings in priority order
        raw_sources: list[tuple[str, str, float]] = [
            (game.label, tr("название"), 1.00),
        ]
        if folder_hint and folder_hint != game.label:
            raw_sources.append((folder_hint, tr("папка"), 0.99))
        if file_stem and file_stem not in (game.label, folder_hint):
            raw_sources.append((file_stem, tr("файл"), 0.99))

        # Stage 1 & 2: Exact and case-insensitive exact match
        for src, src_kind, base_score in raw_sources:
            san = sanitize_thumbnail_name(src)
            if san in self.exact_set:
                add_match(san, base_score, tr("Точное совпадение ({kind})", kind=src_kind))
            lower_hits = self.lower_map.get(san.casefold())
            if lower_hits:
                for hit in lower_hits:
                    add_match(
                        hit,
                        min(base_score, 0.98),
                        tr("Точное без регистра ({kind})", kind=src_kind),
                    )

        # Stage 3: Cleaned ROM name (serials, [U], (En-Fr-De), Disc N stripped)
        for src, src_kind, _ in raw_sources:
            cleaned = sanitize_thumbnail_name(clean_rom_name(src))
            if cleaned in self.exact_set:
                add_match(cleaned, 0.96, tr("Очищенное имя ({kind})", kind=src_kind))
            for hit in self.lower_map.get(cleaned.casefold(), []):
                add_match(hit, 0.96, tr("Очищенное имя ({kind})", kind=src_kind))

        # Stage 4: Normalized base title exact match
        query_norms: list[tuple[str, str]] = []
        for src, src_kind, _ in raw_sources:
            nb = normalize_base(src)
            if nb and not any(existing_nb == nb for existing_nb, _ in query_norms):
                query_norms.append((nb, src_kind))
            for hit in self.norm_base_map.get(nb, []):
                add_match(hit, 0.94, tr("Совпадение названия ({kind})", kind=src_kind))

        # Stage 5: Compact (spaceless) base title match (e.g. Brain Dead 13 <-> BrainDead 13)
        for nb, src_kind in query_norms:
            cb = nb.replace(" ", "")
            for hit in self.compact_base_map.get(cb, []):
                add_match(hit, 0.92, tr("Совпадение без пробелов ({kind})", kind=src_kind))

        # If we already have strong >= 0.92 hits covering top_n, sort and return fast
        strong_hits = [c for c in best_by_name.values() if c.score >= 0.92]
        if strong_hits and len(strong_hits) >= top_n and (
            top_n <= 1 or any(all(c.has_type(t) for t in required_types) for c in strong_hits)
        ):
            ranked = sorted(
                best_by_name.values(),
                key=lambda c: self._sort_key(c, required_types, preferred_region),
            )[:top_n]
            with self._cache_lock:
                self._match_cache[full_key] = ranked
            return list(ranked)

        if not allow_fuzzy:
            ranked = sorted(
                best_by_name.values(),
                key=lambda c: self._sort_key(c, required_types, preferred_region),
            )[:top_n]
            with self._cache_lock:
                self._match_cache[fast_key] = ranked
            return list(ranked)

        # Stage 6 & 7: Word-prefix subtitle matching & fuzzy matching
        for nb, src_kind in query_norms:
            if not nb:
                continue
            q_tokens = nb.split()
            q_token_set = frozenset(q_tokens)
            q_len = len(nb)
            sm = difflib.SequenceMatcher(None, "", nb)

            for r_nb, r_token_set, r_names in self.unique_norm_bases:
                # Word-prefix subtitle match: e.g. "alundra 2" -> "alundra 2 a new legend begins"
                if (
                    len(q_tokens) >= 2
                    and r_nb.startswith(nb + " ")
                    and not _looks_like_sequel_suffix(r_nb[len(nb) + 1 :])
                ):
                    score = 0.87 + 0.03 * (len(nb) / max(1, len(r_nb)))
                    for rn in r_names:
                        add_match(rn, score, tr("Подзаголовок ({kind})", kind=src_kind))
                    continue

                # Quick pre-filter before SequenceMatcher
                len_ratio = min(q_len, len(r_nb)) / max(q_len, len(r_nb), 1)
                if len_ratio < 0.50 and not (q_token_set & r_token_set):
                    continue
                if not (q_token_set & r_token_set) and nb[:2] != r_nb[:2]:
                    continue

                sm.set_seq1(r_nb)
                if sm.real_quick_ratio() < 0.62 or sm.quick_ratio() < 0.62:
                    continue
                seq_ratio = sm.ratio()
                if seq_ratio < 0.62:
                    continue

                union_len = len(q_token_set | r_token_set)
                jaccard = len(q_token_set & r_token_set) / union_len if union_len else 0.0
                combined = 0.70 * seq_ratio + 0.30 * jaccard
                # Cap fuzzy scores below 0.90 so exact/normalized stages stay dominant
                fuzzy_score = min(0.89, combined)
                if fuzzy_score >= 0.60:
                    for rn in r_names:
                        add_match(
                            rn,
                            fuzzy_score,
                            tr("Нечёткое совпадение ({kind})", kind=src_kind),
                        )

        ranked = sorted(
            best_by_name.values(),
            key=lambda c: self._sort_key(c, required_types, preferred_region),
        )
        result = ranked[:top_n]
        with self._cache_lock:
            self._match_cache[full_key] = result
        return list(result)

    def search(self, query: str, limit: int = 60) -> list[MatchCandidate]:
        """Interactive search across all remote titles for MatchDialog."""
        q = query.strip()
        if not q:
            return [
                self._make_candidate(name, 1.0, tr("Список репозитория"))
                for name in self.index.all_names[:limit]
            ]

        q_lower = q.casefold()
        q_norm = normalize_base(q)
        results: list[MatchCandidate] = []
        seen: set[str] = set()

        # Scan all titles for exact/prefix/substring matches so later letters are not truncated
        for name in self.index.all_names:
            name_cf = name.casefold()
            if q_lower in name_cf:
                score = (
                    1.0
                    if name_cf == q_lower
                    else (0.95 if name_cf.startswith(q_lower) else 0.88)
                )
                results.append(self._make_candidate(name, score, tr("Поиск по подстроке")))
                seen.add(name)

        # Fuzzy fallback if few substring matches
        if len(results) < limit and q_norm:
            q_tokens = frozenset(q_norm.split())
            sm = difflib.SequenceMatcher(None, "", q_norm)
            for r_nb, r_token_set, r_names in self.unique_norm_bases:
                if not (q_tokens & r_token_set) and q_norm[:1] != r_nb[:1]:
                    continue
                sm.set_seq1(r_nb)
                if sm.quick_ratio() < 0.55:
                    continue
                ratio = sm.ratio()
                if ratio >= 0.55:
                    for rn in r_names:
                        if rn not in seen:
                            results.append(
                                self._make_candidate(rn, ratio * 0.85, tr("Похожее название"))
                            )
                            seen.add(rn)

        results.sort(key=lambda c: (-c.score, len(c.remote_name), c.remote_name.casefold()))
        return results[:limit]


def _looks_like_sequel_suffix(suffix: str) -> bool:
    """Prevent 'Doom' matching 'Doom II' or 'Street Fighter' matching 'Street Fighter 2'."""
    first_word = suffix.split(" ", 1)[0].lower()
    return first_word in {"2", "3", "4", "5", "6", "ii", "iii", "iv", "v", "vi", "zero", "alpha", "turbo", "ex"}
