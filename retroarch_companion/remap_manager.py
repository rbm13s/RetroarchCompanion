"""RetroArch control remap (.rmp) discovery, parsing, editing, and bulk assignment."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from .libretro_client import write_bytes_atomic
from .overlay_manager import resolve_retroarch_ref

REMAPS_DIR_RE = re.compile(
    r'^\s*input_remapping_directory\s*=\s*"?([^"\r\n]+)"?',
    re.IGNORECASE | re.MULTILINE,
)

RETRO_BUTTON_NAMES: dict[int, str] = {
    -1: "--- (Unmapped)",
    0: "B (Down)",
    1: "Y (Left)",
    2: "Select",
    3: "Start",
    4: "D-Pad Up",
    5: "D-Pad Down",
    6: "D-Pad Left",
    7: "D-Pad Right",
    8: "A (Right)",
    9: "X (Up)",
    10: "L1",
    11: "R1",
    12: "L2",
    13: "R2",
    14: "L3",
    15: "R3",
}

COMMON_REMAP_KEYS: tuple[str, ...] = (
    "input_player1_btn_b",
    "input_player1_btn_y",
    "input_player1_btn_a",
    "input_player1_btn_x",
    "input_player1_btn_l",
    "input_player1_btn_r",
    "input_player1_btn_l2",
    "input_player1_btn_r2",
    "input_player1_btn_l3",
    "input_player1_btn_r3",
    "input_player1_btn_select",
    "input_player1_btn_start",
    "input_player1_analog_dpad_mode",
)


@dataclass(slots=True)
class RemapFileEntry:
    """Single RetroArch .rmp remap configuration file."""

    core_dir: str
    name: str
    file_path: Path
    is_core_remap: bool = False


def resolve_remaps_dir(retroarch_dir: Path) -> Path:
    """Resolve RetroArch config/remaps directory."""
    ra_dir = Path(retroarch_dir)
    ra_cfg = ra_dir / "retroarch.cfg"
    if ra_cfg.is_file():
        try:
            text = ra_cfg.read_text(encoding="utf-8-sig", errors="replace")
            matches = list(REMAPS_DIR_RE.finditer(text))
            if matches:
                raw_val = matches[-1].group(1).split("#", 1)[0].strip().strip('"').strip("'")
                if raw_val and raw_val.casefold() != "default":
                    mapped = resolve_retroarch_ref(ra_dir, raw_val)
                    if mapped is not None:
                        return mapped
        except OSError:
            pass
    default_dir = ra_dir / "config" / "remaps"
    if not default_dir.is_dir():
        vita_cand = ra_dir / "remaps"
        if vita_cand.is_dir():
            return vita_cand
    return default_dir


def list_remap_files(retroarch_dir: Path) -> list[RemapFileEntry]:
    """List all .rmp files under config/remaps/<Core>/."""
    remaps_root = resolve_remaps_dir(retroarch_dir)
    if not remaps_root.is_dir():
        return []
    entries: list[RemapFileEntry] = []
    try:
        with os.scandir(remaps_root) as it:
            for core_ent in it:
                if not core_ent.is_dir(follow_symlinks=False):
                    continue
                core_dir = core_ent.name
                try:
                    with os.scandir(core_ent.path) as sub_it:
                        for f_ent in sub_it:
                            if f_ent.is_file(follow_symlinks=False) and f_ent.name.lower().endswith(".rmp"):
                                stem = f_ent.name[:-4]
                                entries.append(
                                    RemapFileEntry(
                                        core_dir=core_dir,
                                        name=stem,
                                        file_path=Path(f_ent.path),
                                        is_core_remap=(stem.casefold() == core_dir.casefold()),
                                    )
                                )
                except OSError:
                    continue
    except OSError:
        return []
    entries.sort(key=lambda e: (e.core_dir.casefold(), 0 if e.is_core_remap else 1, e.name.casefold()))
    return entries


def parse_rmp(rmp_path: Path) -> dict[str, str]:
    """Parse RetroArch key = "value" .rmp entries preserving key order."""
    if not rmp_path.is_file():
        return {}
    out: dict[str, str] = {}
    text = rmp_path.read_text(encoding="utf-8-sig", errors="replace")
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        key = k.strip()
        val = v.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        if key:
            out[key] = val
    return out


def _sanitize_rmp_field(val: str) -> str:
    return str(val).replace("\r", "").replace("\n", "").replace('"', "'")


def save_rmp(rmp_path: Path, data: dict[str, str]) -> None:
    """Save RetroArch .rmp dictionary atomically."""
    lines = [
        f'{_sanitize_rmp_field(k.strip())} = "{_sanitize_rmp_field(v)}"'
        for k, v in data.items()
        if k.strip()
    ]
    content = ("\n".join(lines) + "\n") if lines else ""
    write_bytes_atomic(Path(rmp_path), content.encode("utf-8"))


def is_safe_filename_stem(name: str) -> bool:
    """Return True if name is a single safe filename stem with no separators or traversal."""
    cleaned = (name or "").strip()
    if (
        not cleaned
        or cleaned in (".", "..")
        or "/" in cleaned
        or "\\" in cleaned
        or any(ord(ch) < 32 for ch in cleaned)
        or any(ch in cleaned for ch in '<>:"|?*')
    ):
        return False
    return True


def copy_remap_to_stems(
    src_rmp: Path,
    remaps_dir: Path,
    core_dir: str,
    target_stems: Sequence[str],
) -> int:
    """Copy src_rmp atomically to <remaps_dir>/<core_dir>/<stem>.rmp for each safe target stem."""
    if not is_safe_filename_stem(core_dir):
        raise ValueError(f"Unsafe core folder name: {core_dir!r}")
    remaps_resolved = Path(remaps_dir).resolve()
    raw = Path(src_rmp).read_bytes()
    src_resolved = Path(src_rmp).resolve()
    copied = 0
    for stem in target_stems:
        cleaned = (stem or "").strip()
        if not is_safe_filename_stem(cleaned):
            continue
        dest = Path(remaps_dir) / core_dir / f"{cleaned}.rmp"
        dest_resolved = dest.resolve()
        if not dest_resolved.is_relative_to(remaps_resolved) or dest_resolved == src_resolved:
            continue
        write_bytes_atomic(dest, raw)
        copied += 1
    return copied
