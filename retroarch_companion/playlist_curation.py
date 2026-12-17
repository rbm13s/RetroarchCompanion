"""Playlist curation tools: 1G1R multi-variant deduplication and multi-disc .m3u generation."""

from __future__ import annotations

import os
import posixpath
import re
from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .libretro_client import write_bytes_atomic
from .matcher import extract_region, split_archive_rom_path
from .playlist_manager import PlaylistDocument, PlaylistItemRecord

DEFAULT_REGION_ORDER: tuple[str, ...] = ("USA", "World", "Europe", "Japan")

_TAG_GROUP_RE = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")
_DISC_TAG_RE = re.compile(
    r"[\(\[]\s*(?:disc|disk|cd)\s*(\d+)(?:\s*of\s*\d+)?\s*[\)\]]",
    re.IGNORECASE,
)
_REV_NUM_RE = re.compile(r"\(\s*(?:rev|v)\s*(\d+(?:\.\d+)?)\s*\)", re.IGNORECASE)
_REV_LETTER_RE = re.compile(r"\(\s*rev\s*([a-z])\s*\)", re.IGNORECASE)
_TRANSLATION_RE = re.compile(
    r"[\(\[]\s*(?:t[+-]|rus|russian|ru\b|trans(?:lation)?)",
    re.IGNORECASE,
)
_BETA_RE = re.compile(r"[\(\[]\s*beta\b", re.IGNORECASE)
_PROTO_RE = re.compile(r"[\(\[]\s*proto(?:type)?\b", re.IGNORECASE)
_DEMO_RE = re.compile(r"[\(\[]\s*(?:demo|sample|promo|kiosk)\b", re.IGNORECASE)
_UNL_RE = re.compile(r"[\(\[]\s*(?:unl|unlicensed|pirate|aftermarket)\b", re.IGNORECASE)
_BAD_DUMP_RE = re.compile(r"\[\s*b\d*\s*\]", re.IGNORECASE)
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_CONSOLE_MOUNT_PREFIXES = ("/media/", "/storage/", "ux0:/", "sdmc:/")


@dataclass(frozen=True, slots=True)
class OneG1ROptions:
    """Configuration for 1G1R (1 Game 1 ROM) multi-variant deduplication."""

    region_order: tuple[str, ...] = DEFAULT_REGION_ORDER
    prefer_translations: bool = False
    prefer_higher_rev: bool = True
    exclude_betas: bool = True
    exclude_protos: bool = True
    exclude_demos: bool = True
    exclude_unl: bool = False


@dataclass(frozen=True, slots=True)
class OneG1RGroup:
    """One deduplicated title group showing the winner and removed variants."""

    base_title: str
    kept_index: int | None
    removed_indices: tuple[int, ...]
    reason: str = ""


@dataclass(slots=True)
class OneG1RPlan:
    """Preview result of 1G1R evaluation over a playlist."""

    groups: list[OneG1RGroup] = field(default_factory=list)
    kept_indices: list[int] = field(default_factory=list)
    removed_indices: list[int] = field(default_factory=list)
    total_items: int = 0


def _extract_disc_number(label: str) -> int | None:
    m = _DISC_TAG_RE.search(label or "")
    return int(m.group(1)) if m else None


def _base_title_key(label: str) -> tuple[str, int | None]:
    disc_num = _extract_disc_number(label)
    stripped = _TAG_GROUP_RE.sub("", label or "")
    norm = re.sub(r"[^0-9a-zA-Zа-яА-Я]+", " ", stripped).strip().casefold()
    return norm or (label or "").strip().casefold(), disc_num


def _is_excluded_variant(label: str, opts: OneG1ROptions) -> str:
    if opts.exclude_betas and _BETA_RE.search(label):
        return "Beta"
    if opts.exclude_protos and _PROTO_RE.search(label):
        return "Proto"
    if opts.exclude_demos and _DEMO_RE.search(label):
        return "Demo/Sample"
    if opts.exclude_unl and _UNL_RE.search(label):
        return "Unlicensed"
    if _BAD_DUMP_RE.search(label):
        return "Bad dump"
    return ""


def _revision_score(label: str) -> tuple[int, float]:
    m_num = _REV_NUM_RE.search(label)
    if m_num:
        try:
            return (2, float(m_num.group(1)))
        except ValueError:
            pass
    m_let = _REV_LETTER_RE.search(label)
    if m_let:
        return (1, float(ord(m_let.group(1).lower()) - ord("a") + 1))
    return (0, 0.0)


def _rank_1g1r_candidate(
    index: int,
    item: PlaylistItemRecord,
    opts: OneG1ROptions,
) -> tuple:
    label = item.label or ""
    is_tr = bool(_TRANSLATION_RE.search(label))
    tr_rank = 0 if (opts.prefer_translations and is_tr) else (1 if opts.prefer_translations else 0)

    region = extract_region(label) or ""
    region_cf = region.casefold()
    reg_rank = len(opts.region_order)
    for pos, pref in enumerate(opts.region_order):
        if pref.strip().casefold() == region_cf:
            reg_rank = pos
            break

    is_prerelease = 1 if (
        _BETA_RE.search(label)
        or _PROTO_RE.search(label)
        or _DEMO_RE.search(label)
        or _UNL_RE.search(label)
        or _BAD_DUMP_RE.search(label)
    ) else 0

    rev_kind, rev_val = _revision_score(label)
    rev_rank = (-rev_kind, -rev_val) if opts.prefer_higher_rev else (rev_kind, rev_val)

    return (tr_rank, is_prerelease, reg_rank, rev_rank, len(label), index)


def plan_1g1r(
    items: Sequence[PlaylistItemRecord],
    options: OneG1ROptions | None = None,
) -> OneG1RPlan:
    """Group playlist items by normalized title (+ disc number) and pick 1 winner per group."""
    opts = options or OneG1ROptions()
    plan = OneG1RPlan(total_items=len(items))
    if not items:
        return plan

    grouped: dict[tuple[str, int | None], list[int]] = defaultdict(list)
    for idx, item in enumerate(items):
        grouped[_base_title_key(item.label)].append(idx)

    kept_set: set[int] = set()
    removed_set: set[int] = set()

    for (base_key, disc_num), indices in grouped.items():
        eligible: list[int] = []
        excluded: list[tuple[int, str]] = []
        for idx in indices:
            excl_reason = _is_excluded_variant(items[idx].label, opts)
            if excl_reason:
                excluded.append((idx, excl_reason))
            else:
                eligible.append(idx)

        if not eligible:
            removed_idxs = tuple(idx for idx, _ in excluded)
            removed_set.update(removed_idxs)
            reasons = sorted({r for _, r in excluded})
            display = f"{base_key} (Disc {disc_num})" if disc_num is not None else base_key
            plan.groups.append(
                OneG1RGroup(
                    base_title=display,
                    kept_index=None,
                    removed_indices=removed_idxs,
                    reason=", ".join(reasons),
                )
            )
            continue

        eligible.sort(key=lambda i: _rank_1g1r_candidate(i, items[i], opts))
        winner = eligible[0]
        kept_set.add(winner)

        losers = eligible[1:] + [idx for idx, _ in excluded]
        if losers:
            losers_sorted = tuple(sorted(losers))
            removed_set.update(losers_sorted)
            display = f"{base_key} (Disc {disc_num})" if disc_num is not None else base_key
            plan.groups.append(
                OneG1RGroup(
                    base_title=display,
                    kept_index=winner,
                    removed_indices=losers_sorted,
                    reason="1G1R",
                )
            )

    plan.kept_indices = sorted(kept_set)
    plan.removed_indices = sorted(removed_set)
    return plan


def apply_1g1r_plan(
    doc: PlaylistDocument,
    removed_indices: Collection[int],
) -> list[PlaylistItemRecord]:
    """Remove the selected indices from doc.items in place, returning the removed records."""
    rem_set = set(removed_indices)
    removed: list[PlaylistItemRecord] = []
    kept: list[PlaylistItemRecord] = []
    for idx, item in enumerate(doc.items):
        if idx in rem_set:
            removed.append(item)
        else:
            kept.append(item)
    doc.items = kept
    return removed


# ---------------------------------------------------------------------------
# Multi-disc .m3u playlist generator
# ---------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class MultiDiscGroup:
    """Detected multi-disc game group that can be collapsed into a single .m3u entry."""

    base_label: str
    disc_indices: tuple[int, ...]
    disc_numbers: tuple[int, ...]
    disc_paths: tuple[str, ...]
    disc_filenames: tuple[str, ...]
    m3u_playlist_path: str
    m3u_local_path: Path | None


def _strip_disc_tag(text: str) -> str:
    cleaned = _DISC_TAG_RE.sub("", text or "")
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned


def _resolve_local_file_for_playlist_path(
    rom_path: str,
    retroarch_dir: Path | None,
) -> Path | None:
    outer, inner = split_archive_rom_path(rom_path)
    if inner or not outer:
        return None
    p = Path(outer)
    if _WINDOWS_DRIVE_RE.match(outer) or (p.is_absolute() and (not outer.startswith("/") or os.name != "nt")):
        if p.parent.is_dir():
            return p
    if retroarch_dir is None:
        return None
    posix_outer = outer.replace("\\", "/")
    ra_dir = Path(retroarch_dir)
    for pref in _CONSOLE_MOUNT_PREFIXES:
        if posix_outer.casefold().startswith(pref):
            rel = posix_outer[len(pref) :].lstrip("/")
            if rel:
                for base in (ra_dir.parent, Path(ra_dir.anchor) if ra_dir.anchor else ra_dir.parent):
                    cand = base / Path(rel)
                    try:
                        if cand.resolve().is_relative_to(base.resolve()) and cand.parent.is_dir():
                            return cand
                    except OSError:
                        continue
    return None


def plan_multidisc_m3u(
    doc: PlaylistDocument,
    retroarch_dir: Path | None = None,
) -> list[MultiDiscGroup]:
    """Find multi-disc game groups (Disc 1, Disc 2, ...) in doc that can be collapsed into .m3u."""
    buckets: dict[tuple[str, str], list[tuple[int, int, PlaylistItemRecord]]] = defaultdict(list)

    for idx, item in enumerate(doc.items):
        outer, inner = split_archive_rom_path(item.path)
        if inner or outer.lower().endswith(".m3u"):
            continue
        disc_num = _extract_disc_number(item.label)
        if disc_num is None:
            disc_num = _extract_disc_number(posixpath.basename(outer.replace("\\", "/")))
        if disc_num is None:
            continue
        base_label = _strip_disc_tag(item.label)
        norm_dir = posixpath.dirname(outer.replace("\\", "/"))
        buckets[(norm_dir.casefold(), base_label.casefold())].append((disc_num, idx, item))

    groups: list[MultiDiscGroup] = []
    for entries in buckets.values():
        if len(entries) < 2:
            continue
        entries.sort(key=lambda t: (t[0], t[1]))
        disc_nums = [e[0] for e in entries]
        if len(set(disc_nums)) < 2:
            continue

        first_item = entries[0][2]
        base_label = _strip_disc_tag(first_item.label)
        first_outer = first_item.path.strip()
        uses_backslash = "\\" in first_outer and "/" not in first_outer
        first_posix = first_outer.replace("\\", "/")
        parent_posix = posixpath.dirname(first_posix)
        safe_m3u_stem = re.sub(r'[\\/:*?"<>|]+', "_", base_label).strip(". ") or "multidisc"
        m3u_name = f"{safe_m3u_stem}.m3u"

        if parent_posix:
            m3u_pl_path = f"{parent_posix}/{m3u_name}"
        else:
            m3u_pl_path = m3u_name
        if uses_backslash:
            m3u_pl_path = m3u_pl_path.replace("/", "\\")

        local_first = _resolve_local_file_for_playlist_path(first_item.path, retroarch_dir)
        m3u_local = (local_first.parent / m3u_name) if local_first is not None else None

        disc_filenames = tuple(
            posixpath.basename(e[2].path.replace("\\", "/")) for e in entries
        )
        groups.append(
            MultiDiscGroup(
                base_label=base_label,
                disc_indices=tuple(e[1] for e in entries),
                disc_numbers=tuple(disc_nums),
                disc_paths=tuple(e[2].path for e in entries),
                disc_filenames=disc_filenames,
                m3u_playlist_path=m3u_pl_path,
                m3u_local_path=m3u_local,
            )
        )

    groups.sort(key=lambda g: g.base_label.casefold())
    return groups


def apply_multidisc_m3u(
    doc: PlaylistDocument,
    groups: Sequence[MultiDiscGroup],
    *,
    write_files: bool = True,
) -> tuple[int, int, list[str]]:
    """Write .m3u files and collapse selected multi-disc groups in doc.items.

    Returns (m3u_files_written, collapsed_groups, errors).
    """
    written = 0
    collapsed = 0
    errors: list[str] = []

    replace_at: dict[int, PlaylistItemRecord] = {}
    remove_set: set[int] = set()

    for grp in groups:
        if not grp.disc_indices:
            continue
        if write_files:
            if grp.m3u_local_path is None:
                errors.append(f"{grp.base_label}: cannot resolve local directory for .m3u")
                continue
            try:
                content = "\n".join(grp.disc_filenames) + "\n"
                write_bytes_atomic(grp.m3u_local_path, content.encode("utf-8"))
                written += 1
            except Exception as exc:
                errors.append(f"{grp.base_label}: {exc}")
                continue

        first_idx = grp.disc_indices[0]
        template = doc.items[first_idx]
        replace_at[first_idx] = PlaylistItemRecord(
            path=grp.m3u_playlist_path,
            label=grp.base_label,
            core_path=template.core_path,
            core_name=template.core_name,
            crc32="DETECT",
            db_name=template.db_name,
        )
        for idx in grp.disc_indices[1:]:
            remove_set.add(idx)
        collapsed += 1

    if collapsed > 0:
        new_items: list[PlaylistItemRecord] = []
        for idx, item in enumerate(doc.items):
            if idx in remove_set:
                continue
            if idx in replace_at:
                new_items.append(replace_at[idx])
            else:
                new_items.append(item)
        doc.items = new_items

    return written, collapsed, errors
