"""Platform-specific controller profiles, button mappings, and multi-player .rmp helpers."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re

MAX_PLAYERS = 4


@dataclass(frozen=True, slots=True)
class ButtonMeta:
    """Visual and logical metadata for one RetroPad button on a specific platform."""

    suffix: str          # e.g. "btn_b"
    retropad_id: int     # RetroArch numeric ID (e.g. 0 for B/Down)
    short_label: str     # Compact glyph drawn on the controller diagram (e.g. "×", "A", "1")
    full_label: str      # Descriptive label for menus/tooltips (e.g. "× Cross")
    accent_hex: str = "" # Optional subtle button accent color


@dataclass(frozen=True, slots=True)
class ControllerProfile:
    """Controller shell family and platform-appropriate button names."""

    profile_id: str
    display_name: str
    shell_style: str  # "playstation" | "snes" | "nes" | "gba" | "n64" | "genesis" | "arcade" | "retropad"
    buttons: dict[str, ButtonMeta]
    has_analog: bool = True
    has_triggers_2: bool = True
    has_l3_r3: bool = True

    def button_by_id(self, retropad_id: int) -> ButtonMeta | None:
        for meta in self.buttons.values():
            if meta.retropad_id == retropad_id:
                return meta
        return None


# Standard RetroArch RetroPad IDs for reference:
# -1: unmapped, 0: B (Down), 1: Y (Left), 2: Select, 3: Start,
#  4: Up, 5: Down, 6: Left, 7: Right,
#  8: A (Right), 9: X (Up), 10: L1, 11: R1, 12: L2, 13: R2, 14: L3, 15: R3.

_RETROPAD_BASE: dict[str, ButtonMeta] = {
    "btn_b": ButtonMeta("btn_b", 0, "B", "B (Down)", "#d95b5b"),
    "btn_y": ButtonMeta("btn_y", 1, "Y", "Y (Left)", "#4ca674"),
    "btn_a": ButtonMeta("btn_a", 8, "A", "A (Right)", "#4e92d9"),
    "btn_x": ButtonMeta("btn_x", 9, "X", "X (Up)", "#d9b44a"),
    "btn_l": ButtonMeta("btn_l", 10, "L1", "L1 (LB)"),
    "btn_r": ButtonMeta("btn_r", 11, "R1", "R1 (RB)"),
    "btn_l2": ButtonMeta("btn_l2", 12, "L2", "L2 (LT)"),
    "btn_r2": ButtonMeta("btn_r2", 13, "R2", "R2 (RT)"),
    "btn_l3": ButtonMeta("btn_l3", 14, "L3", "L3 (Left Stick)"),
    "btn_r3": ButtonMeta("btn_r3", 15, "R3", "R3 (Right Stick)"),
    "btn_select": ButtonMeta("btn_select", 2, "SEL", "Select / Minus"),
    "btn_start": ButtonMeta("btn_start", 3, "STA", "Start / Plus"),
}

_PS_BUTTONS: dict[str, ButtonMeta] = {
    "btn_b": ButtonMeta("btn_b", 0, "×", "× Cross", "#5b9be6"),
    "btn_y": ButtonMeta("btn_y", 1, "□", "□ Square", "#d67ab8"),
    "btn_a": ButtonMeta("btn_a", 8, "○", "○ Circle", "#e06262"),
    "btn_x": ButtonMeta("btn_x", 9, "△", "△ Triangle", "#5ac894"),
    "btn_l": ButtonMeta("btn_l", 10, "L1", "L1"),
    "btn_r": ButtonMeta("btn_r", 11, "R1", "R1"),
    "btn_l2": ButtonMeta("btn_l2", 12, "L2", "L2"),
    "btn_r2": ButtonMeta("btn_r2", 13, "R2", "R2"),
    "btn_l3": ButtonMeta("btn_l3", 14, "L3", "L3"),
    "btn_r3": ButtonMeta("btn_r3", 15, "R3", "R3"),
    "btn_select": ButtonMeta("btn_select", 2, "SEL", "Select"),
    "btn_start": ButtonMeta("btn_start", 3, "STA", "Start"),
}

_PSP_BUTTONS: dict[str, ButtonMeta] = {
    "btn_b": ButtonMeta("btn_b", 0, "×", "× Cross", "#5b9be6"),
    "btn_y": ButtonMeta("btn_y", 1, "□", "□ Square", "#d67ab8"),
    "btn_a": ButtonMeta("btn_a", 8, "○", "○ Circle", "#e06262"),
    "btn_x": ButtonMeta("btn_x", 9, "△", "△ Triangle", "#5ac894"),
    "btn_l": ButtonMeta("btn_l", 10, "L", "L Trigger"),
    "btn_r": ButtonMeta("btn_r", 11, "R", "R Trigger"),
    "btn_select": ButtonMeta("btn_select", 2, "SEL", "Select"),
    "btn_start": ButtonMeta("btn_start", 3, "STA", "Start"),
}

_SNES_BUTTONS: dict[str, ButtonMeta] = {
    "btn_b": ButtonMeta("btn_b", 0, "B", "B", "#e0be4a"),
    "btn_y": ButtonMeta("btn_y", 1, "Y", "Y", "#55b86e"),
    "btn_a": ButtonMeta("btn_a", 8, "A", "A", "#d95b5b"),
    "btn_x": ButtonMeta("btn_x", 9, "X", "X", "#5b8ee0"),
    "btn_l": ButtonMeta("btn_l", 10, "L", "L"),
    "btn_r": ButtonMeta("btn_r", 11, "R", "R"),
    "btn_select": ButtonMeta("btn_select", 2, "SEL", "Select"),
    "btn_start": ButtonMeta("btn_start", 3, "STA", "Start"),
}

_NES_BUTTONS: dict[str, ButtonMeta] = {
    "btn_b": ButtonMeta("btn_b", 0, "B", "B", "#d94e4e"),
    "btn_a": ButtonMeta("btn_a", 8, "A", "A", "#d94e4e"),
    "btn_select": ButtonMeta("btn_select", 2, "SEL", "Select"),
    "btn_start": ButtonMeta("btn_start", 3, "STA", "Start"),
}

_GBA_BUTTONS: dict[str, ButtonMeta] = {
    "btn_b": ButtonMeta("btn_b", 0, "B", "B", "#707ad9"),
    "btn_a": ButtonMeta("btn_a", 8, "A", "A", "#707ad9"),
    "btn_l": ButtonMeta("btn_l", 10, "L", "L"),
    "btn_r": ButtonMeta("btn_r", 11, "R", "R"),
    "btn_select": ButtonMeta("btn_select", 2, "SEL", "Select"),
    "btn_start": ButtonMeta("btn_start", 3, "STA", "Start"),
}

_GENESIS_BUTTONS: dict[str, ButtonMeta] = {
    "btn_y": ButtonMeta("btn_y", 1, "A", "A (Genesis)"),
    "btn_b": ButtonMeta("btn_b", 0, "B", "B (Genesis)"),
    "btn_a": ButtonMeta("btn_a", 8, "C", "C (Genesis)"),
    "btn_l": ButtonMeta("btn_l", 10, "X", "X (6-btn)"),
    "btn_x": ButtonMeta("btn_x", 9, "Y", "Y (6-btn)"),
    "btn_r": ButtonMeta("btn_r", 11, "Z", "Z (6-btn)"),
    "btn_select": ButtonMeta("btn_select", 2, "MODE", "Mode"),
    "btn_start": ButtonMeta("btn_start", 3, "STA", "Start"),
}

_DREAMCAST_BUTTONS: dict[str, ButtonMeta] = {
    "btn_b": ButtonMeta("btn_b", 0, "A", "A (Dreamcast)", "#d95b5b"),
    "btn_a": ButtonMeta("btn_a", 8, "B", "B (Dreamcast)", "#5b9be6"),
    "btn_y": ButtonMeta("btn_y", 1, "X", "X (Dreamcast)", "#e0be4a"),
    "btn_x": ButtonMeta("btn_x", 9, "Y", "Y (Dreamcast)", "#55b86e"),
    "btn_l2": ButtonMeta("btn_l2", 12, "L", "L Trigger"),
    "btn_r2": ButtonMeta("btn_r2", 13, "R", "R Trigger"),
    "btn_l": ButtonMeta("btn_l", 10, "L", "L (Shoulder)"),
    "btn_r": ButtonMeta("btn_r", 11, "R", "R (Shoulder)"),
    "btn_start": ButtonMeta("btn_start", 3, "STA", "Start"),
}

_SATURN_BUTTONS: dict[str, ButtonMeta] = {
    "btn_y": ButtonMeta("btn_y", 1, "A", "A (Saturn)"),
    "btn_b": ButtonMeta("btn_b", 0, "B", "B (Saturn)"),
    "btn_a": ButtonMeta("btn_a", 8, "C", "C (Saturn)"),
    "btn_l": ButtonMeta("btn_l", 10, "X", "X (Saturn)"),
    "btn_x": ButtonMeta("btn_x", 9, "Y", "Y (Saturn)"),
    "btn_r": ButtonMeta("btn_r", 11, "Z", "Z (Saturn)"),
    "btn_l2": ButtonMeta("btn_l2", 12, "L", "L Shoulder"),
    "btn_r2": ButtonMeta("btn_r2", 13, "R", "R Shoulder"),
    "btn_start": ButtonMeta("btn_start", 3, "STA", "Start"),
}

_PCE_BUTTONS: dict[str, ButtonMeta] = {
    "btn_b": ButtonMeta("btn_b", 0, "II", "II (PCE)", "#d95b5b"),
    "btn_a": ButtonMeta("btn_a", 8, "I", "I (PCE)", "#d95b5b"),
    "btn_select": ButtonMeta("btn_select", 2, "SEL", "Select"),
    "btn_start": ButtonMeta("btn_start", 3, "RUN", "Run"),
}

_ATARI_BUTTONS: dict[str, ButtonMeta] = {
    "btn_b": ButtonMeta("btn_b", 0, "FIRE", "Fire", "#d94e4e"),
    "btn_select": ButtonMeta("btn_select", 2, "SEL", "Select"),
    "btn_start": ButtonMeta("btn_start", 3, "RST", "Reset"),
}

_SMS_BUTTONS: dict[str, ButtonMeta] = {
    "btn_b": ButtonMeta("btn_b", 0, "1", "Button 1"),
    "btn_a": ButtonMeta("btn_a", 8, "2", "Button 2"),
    "btn_start": ButtonMeta("btn_start", 3, "STA", "Start / Pause"),
}

_N64_BUTTONS: dict[str, ButtonMeta] = {
    "btn_b": ButtonMeta("btn_b", 0, "A", "A (Blue)", "#4e8ee0"),
    "btn_y": ButtonMeta("btn_y", 1, "B", "B (Green)", "#4eb86e"),
    "btn_a": ButtonMeta("btn_a", 8, "C↓", "C-Down", "#e0be4a"),
    "btn_x": ButtonMeta("btn_x", 9, "C↑", "C-Up", "#e0be4a"),
    "btn_l": ButtonMeta("btn_l", 10, "L", "L"),
    "btn_r": ButtonMeta("btn_r", 11, "R", "R"),
    "btn_l2": ButtonMeta("btn_l2", 12, "Z", "Z Trigger"),
    "btn_r2": ButtonMeta("btn_r2", 13, "C→", "C-Right", "#e0be4a"),
    "btn_select": ButtonMeta("btn_select", 2, "C←", "C-Left", "#e0be4a"),
    "btn_start": ButtonMeta("btn_start", 3, "STA", "Start", "#d95b5b"),
}

_ARCADE_BUTTONS: dict[str, ButtonMeta] = {
    "btn_y": ButtonMeta("btn_y", 1, "1", "Btn 1", "#d95b5b"),
    "btn_x": ButtonMeta("btn_x", 9, "2", "Btn 2", "#e0be4a"),
    "btn_l": ButtonMeta("btn_l", 10, "3", "Btn 3", "#4eb86e"),
    "btn_b": ButtonMeta("btn_b", 0, "4", "Btn 4", "#5b9be6"),
    "btn_a": ButtonMeta("btn_a", 8, "5", "Btn 5", "#b87ad9"),
    "btn_r": ButtonMeta("btn_r", 11, "6", "Btn 6", "#d9894e"),
    "btn_select": ButtonMeta("btn_select", 2, "COIN", "Coin"),
    "btn_start": ButtonMeta("btn_start", 3, "STA", "Start"),
}

CONTROLLER_PROFILES: dict[str, ControllerProfile] = {
    "playstation": ControllerProfile(
        "playstation", "PlayStation", "playstation", _PS_BUTTONS, True, True, True
    ),
    "psp": ControllerProfile(
        "psp", "PSP", "gba", _PSP_BUTTONS, True, False, False
    ),
    "snes": ControllerProfile(
        "snes", "SNES / Super Famicom", "snes", _SNES_BUTTONS, False, False, False
    ),
    "nes": ControllerProfile(
        "nes", "NES / GB / GBC", "nes", _NES_BUTTONS, False, False, False
    ),
    "gba": ControllerProfile(
        "gba", "Game Boy Advance", "gba", _GBA_BUTTONS, False, False, False
    ),
    "genesis": ControllerProfile(
        "genesis", "Sega Genesis / Mega Drive", "genesis", _GENESIS_BUTTONS, False, False, False
    ),
    "dreamcast": ControllerProfile(
        "dreamcast", "Sega Dreamcast", "retropad", _DREAMCAST_BUTTONS, True, True, False
    ),
    "saturn": ControllerProfile(
        "saturn", "Sega Saturn", "genesis", _SATURN_BUTTONS, False, True, False
    ),
    "pce": ControllerProfile(
        "pce", "PC Engine / TurboGrafx-16", "nes", _PCE_BUTTONS, False, False, False
    ),
    "sms": ControllerProfile(
        "sms", "Sega Master System / Game Gear", "nes", _SMS_BUTTONS, False, False, False
    ),
    "atari2600": ControllerProfile(
        "atari2600", "Atari 2600", "nes", _ATARI_BUTTONS, False, False, False
    ),
    "n64": ControllerProfile(
        "n64", "Nintendo 64", "n64", _N64_BUTTONS, True, True, False
    ),
    "arcade": ControllerProfile(
        "arcade", "Arcade / FBNeo / MAME", "arcade", _ARCADE_BUTTONS, False, False, False
    ),
    "retropad": ControllerProfile(
        "retropad", "RetroPad (Standard)", "retropad", _RETROPAD_BASE, True, True, True
    ),
}


def detect_controller_profile_id(playlist_name: str, core_dir: str = "") -> str:
    """Detect the best matching console controller profile from playlist or core name."""
    hay = f"{playlist_name} {core_dir}".casefold()
    if any(k in hay for k in ("mame", "fbneo", "finalburn", "arcade", "neo geo", "neogeo", "cps", "atomiswave", "naomi")):
        return "arcade"
    if any(k in hay for k in ("game boy advance", "gba", "gpsp", "mgba", "vba")):
        return "gba"
    if any(k in hay for k in ("ppsspp", "playstation portable")) or bool(re.search(r"\bpsp\b", hay)):
        return "psp"
    if any(k in hay for k in ("playstation", "psx", "ps1", "pcsx", "duckstation", "swanstation", "beetle psx", "autobleem", "ps2", "ps3")):
        return "playstation"
    if any(k in hay for k in ("nintendo 64", "n64", "mupen64", "glupen64", "parallel n64")):
        return "n64"
    if any(k in hay for k in ("master system", "game gear")):
        return "sms"
    if any(k in hay for k in ("dreamcast", "flycast", "reicast")):
        return "dreamcast"
    if any(k in hay for k in ("saturn", "yabause", "yabasanshiro", "kronos", "beetle saturn")):
        return "saturn"
    if any(k in hay for k in ("mega drive", "genesis", "picodrive", "genesis plus")):
        return "genesis"
    if any(k in hay for k in ("pc engine", "turbografx", "pce", "beetle pce")):
        return "pce"
    if any(k in hay for k in ("atari - 2600", "atari 2600", "stella")):
        return "atari2600"
    if any(k in hay for k in ("super nintendo", "snes", "super famicom", "snes9x", "bsnes")):
        return "snes"
    if (
        "nintendo entertainment system" in hay
        or "famicom" in hay
        or "fceumm" in hay
        or "nestopia" in hay
        or "game boy" in hay
        or "gbc" in hay
        or "gambatte" in hay
        or bool(re.search(r"\bnes\b", hay))
    ):
        return "nes"
    return "retropad"


def get_controller_profile(profile_id: str) -> ControllerProfile:
    """Return a ControllerProfile by id, falling back to 'retropad'."""
    return CONTROLLER_PROFILES.get(profile_id, CONTROLLER_PROFILES["retropad"])


@dataclass(frozen=True, slots=True)
class PhysicalGamepad:
    """Physical controller held by the user (PS Classic / DualShock / Switch / Xbox / PS Vita / Retro)."""

    gamepad_id: str      # "ps_classic" | "playstation" | "switch" | "xbox" | "vita" | ...
    display_name: str
    svg_style: str       # key into _PNG_BY_STYLE / _RETRO_SVG_BY_STYLE / _SVG_BY_STYLE
    labels: dict[str, str]   # suffix -> physical label (e.g. "btn_b" -> "×" / "B" / "A")
    accents: dict[str, str]  # suffix -> optional hex accent color
    has_l_r: bool = True
    has_l2_r2: bool = True
    has_l3_r3: bool = True
    has_sticks: bool = True
    has_r_stick: bool = True
    has_select: bool = True
    face_buttons: tuple[str, ...] = ("btn_x", "btn_a", "btn_b", "btn_y")
    source_path: str = ""


_PS_PHYSICAL_LABELS: dict[str, str] = {
    "btn_b": "×",
    "btn_a": "○",
    "btn_y": "□",
    "btn_x": "△",
    "btn_l": "L1",
    "btn_r": "R1",
    "btn_l2": "L2",
    "btn_r2": "R2",
    "btn_l3": "L3",
    "btn_r3": "R3",
    "btn_select": "Select",
    "btn_start": "Start",
    "btn_up": "D-Pad ↑",
    "btn_down": "D-Pad ↓",
    "btn_left": "D-Pad ←",
    "btn_right": "D-Pad →",
}

_PS_PHYSICAL_ACCENTS: dict[str, str] = {
    "btn_b": "#5b9be6",
    "btn_a": "#e06262",
    "btn_y": "#d67ab8",
    "btn_x": "#5ac894",
}

_XBOX_ACCENTS: dict[str, str] = {
    "btn_b": "#55b86e",
    "btn_a": "#d95b5b",
    "btn_y": "#5b8ee0",
    "btn_x": "#e0be4a",
}

_XBOX_LABELS: dict[str, str] = {
    "btn_b": "A",
    "btn_a": "B",
    "btn_y": "X",
    "btn_x": "Y",
    "btn_l": "LB",
    "btn_r": "RB",
    "btn_l2": "LT",
    "btn_r2": "RT",
    "btn_l3": "LS",
    "btn_r3": "RS",
    "btn_select": "View",
    "btn_start": "Menu",
    "btn_up": "D-Pad ↑",
    "btn_down": "D-Pad ↓",
    "btn_left": "D-Pad ←",
    "btn_right": "D-Pad →",
}

_SWITCH_LABELS: dict[str, str] = {
    "btn_b": "B",
    "btn_a": "A",
    "btn_y": "Y",
    "btn_x": "X",
    "btn_l": "L",
    "btn_r": "R",
    "btn_l2": "ZL",
    "btn_r2": "ZR",
    "btn_l3": "LS",
    "btn_r3": "RS",
    "btn_select": "−",
    "btn_start": "+",
    "btn_up": "D-Pad ↑",
    "btn_down": "D-Pad ↓",
    "btn_left": "D-Pad ←",
    "btn_right": "D-Pad →",
}

_SWITCH_ACCENTS: dict[str, str] = {
    "btn_b": "#e0be4a",
    "btn_a": "#d95b5b",
    "btn_y": "#55b86e",
    "btn_x": "#5b8ee0",
}

PHYSICAL_GAMEPADS: dict[str, PhysicalGamepad] = {
    "ps_classic": PhysicalGamepad(
        "ps_classic",
        "PlayStation Classic / PS1 (Digital)",
        "ps_classic",
        labels=_PS_PHYSICAL_LABELS,
        accents=_PS_PHYSICAL_ACCENTS,
        has_l2_r2=True,
        has_l3_r3=False,
        has_sticks=False,
    ),
    "dualshock2": PhysicalGamepad(
        "dualshock2",
        "PlayStation DualShock 2 (PS2)",
        "dualshock2",
        labels=_PS_PHYSICAL_LABELS,
        accents=_PS_PHYSICAL_ACCENTS,
    ),
    "dualshock3": PhysicalGamepad(
        "dualshock3",
        "PlayStation DualShock 3 (PS3)",
        "dualshock3",
        labels=_PS_PHYSICAL_LABELS,
        accents=_PS_PHYSICAL_ACCENTS,
    ),
    "playstation": PhysicalGamepad(
        "playstation",
        "PlayStation DualShock 4 (PS4)",
        "playstation",
        labels={**_PS_PHYSICAL_LABELS, "btn_select": "Share", "btn_start": "Options"},
        accents=_PS_PHYSICAL_ACCENTS,
    ),
    "dualsense": PhysicalGamepad(
        "dualsense",
        "PlayStation DualSense (PS5)",
        "dualsense",
        labels={**_PS_PHYSICAL_LABELS, "btn_select": "Create", "btn_start": "Options"},
        accents=_PS_PHYSICAL_ACCENTS,
    ),
    "switch": PhysicalGamepad(
        "switch",
        "Nintendo Switch Pro Controller",
        "switch",
        labels=_SWITCH_LABELS,
        accents=_SWITCH_ACCENTS,
    ),
    "switch_joycon": PhysicalGamepad(
        "switch_joycon",
        "Nintendo Switch Joy-Con (Grip)",
        "switch_joycon",
        labels=_SWITCH_LABELS,
        accents=_SWITCH_ACCENTS,
    ),
    "wiiu_pro": PhysicalGamepad(
        "wiiu_pro",
        "Nintendo Wii U Pro Controller",
        "wiiu_pro",
        labels=_SWITCH_LABELS,
        accents=_SWITCH_ACCENTS,
    ),
    "xbox": PhysicalGamepad(
        "xbox",
        "Xbox Series X|S / PC Gamepad",
        "xbox",
        labels=_XBOX_LABELS,
        accents=_XBOX_ACCENTS,
    ),
    "xbox_one": PhysicalGamepad(
        "xbox_one",
        "Xbox One Controller",
        "xbox_one",
        labels=_XBOX_LABELS,
        accents=_XBOX_ACCENTS,
    ),
    "xbox_360": PhysicalGamepad(
        "xbox_360",
        "Xbox 360 Controller",
        "xbox_360",
        labels={**_XBOX_LABELS, "btn_select": "Back", "btn_start": "Start"},
        accents=_XBOX_ACCENTS,
    ),
    "steam_deck": PhysicalGamepad(
        "steam_deck",
        "Steam Deck",
        "steam_deck",
        labels={**_XBOX_LABELS, "btn_l": "L1", "btn_r": "R1", "btn_l2": "L2", "btn_r2": "R2"},
        accents=_XBOX_ACCENTS,
    ),
    "arcade_stick": PhysicalGamepad(
        "arcade_stick",
        "Arcade Stick (Fightstick)",
        "arcade_stick",
        labels={**_XBOX_LABELS, "btn_select": "Back", "btn_start": "Start"},
        accents=_XBOX_ACCENTS,
        has_l2_r2=True,
        has_l3_r3=False,
        has_sticks=False,
    ),
    "n64": PhysicalGamepad(
        "n64",
        "Nintendo 64 Controller",
        "n64",
        labels={
            "btn_b": "A",
            "btn_y": "B",
            "btn_a": "C↓",
            "btn_x": "C↑",
            "btn_l": "L",
            "btn_r": "R",
            "btn_l2": "Z",
            "btn_r2": "C→",
            "btn_select": "C←",
            "btn_start": "Start",
            "btn_l3": "Stick",
            "btn_r3": "C",
            "btn_up": "D-Pad ↑",
            "btn_down": "D-Pad ↓",
            "btn_left": "D-Pad ←",
            "btn_right": "D-Pad →",
        },
        accents={
            "btn_b": "#3b7cd4",
            "btn_y": "#3a9e5c",
            "btn_a": "#d9b43b",
            "btn_x": "#d9b43b",
        },
        has_l2_r2=True,
        has_l3_r3=False,
        has_sticks=True,
        has_r_stick=False,
    ),
    "gamecube": PhysicalGamepad(
        "gamecube",
        "Nintendo GameCube Controller",
        "gamecube",
        labels={
            "btn_b": "A",
            "btn_y": "B",
            "btn_a": "X",
            "btn_x": "Y",
            "btn_l": "L",
            "btn_r": "Z",
            "btn_l2": "L",
            "btn_r2": "R",
            "btn_l3": "LS",
            "btn_r3": "C-Stick",
            "btn_select": "Z",
            "btn_start": "Start",
            "btn_up": "D-Pad ↑",
            "btn_down": "D-Pad ↓",
            "btn_left": "D-Pad ←",
            "btn_right": "D-Pad →",
        },
        accents={
            "btn_b": "#3fa86b",
            "btn_y": "#cf4848",
            "btn_a": "#8b93ab",
            "btn_x": "#8b93ab",
        },
        has_select=False,
    ),
    "snes": PhysicalGamepad(
        "snes",
        "SNES / Super Famicom Controller",
        "snes",
        labels={**_SWITCH_LABELS, "btn_select": "Select", "btn_start": "Start"},
        accents=_SWITCH_ACCENTS,
        has_l_r=True,
        has_l2_r2=False,
        has_l3_r3=False,
        has_sticks=False,
        has_r_stick=False,
    ),
    "nes": PhysicalGamepad(
        "nes",
        "NES Controller",
        "nes",
        labels={**_SWITCH_LABELS, "btn_select": "Select", "btn_start": "Start"},
        accents={"btn_b": "#d94e4e", "btn_a": "#d94e4e"},
        has_l_r=False,
        has_l2_r2=False,
        has_l3_r3=False,
        has_sticks=False,
        has_r_stick=False,
        face_buttons=("btn_b", "btn_a"),
    ),
    "genesis": PhysicalGamepad(
        "genesis",
        "Sega Genesis / Mega Drive (6-Button)",
        "genesis",
        labels={
            "btn_y": "A",
            "btn_b": "B",
            "btn_a": "C",
            "btn_l": "X",
            "btn_x": "Y",
            "btn_r": "Z",
            "btn_l2": "X",
            "btn_r2": "Z",
            "btn_select": "Mode",
            "btn_start": "Start",
            "btn_up": "D-Pad ↑",
            "btn_down": "D-Pad ↓",
            "btn_left": "D-Pad ←",
            "btn_right": "D-Pad →",
        },
        accents={},
        has_l_r=True,
        has_l2_r2=False,
        has_l3_r3=False,
        has_sticks=False,
        has_r_stick=False,
        has_select=True,
    ),
    "genesis_3btn": PhysicalGamepad(
        "genesis_3btn",
        "Sega Genesis / Mega Drive (3-Button)",
        "genesis_3btn",
        labels={
            "btn_y": "A",
            "btn_b": "B",
            "btn_a": "C",
            "btn_start": "Start",
            "btn_up": "D-Pad ↑",
            "btn_down": "D-Pad ↓",
            "btn_left": "D-Pad ←",
            "btn_right": "D-Pad →",
        },
        accents={},
        has_l_r=False,
        has_l2_r2=False,
        has_l3_r3=False,
        has_sticks=False,
        has_r_stick=False,
        has_select=False,
        face_buttons=("btn_a", "btn_b", "btn_y"),
    ),
    "saturn": PhysicalGamepad(
        "saturn",
        "Sega Saturn Controller",
        "saturn",
        labels={
            "btn_y": "A",
            "btn_b": "B",
            "btn_a": "C",
            "btn_l": "X",
            "btn_x": "Y",
            "btn_r": "Z",
            "btn_l2": "L",
            "btn_r2": "R",
            "btn_select": "Mode",
            "btn_start": "Start",
            "btn_up": "D-Pad ↑",
            "btn_down": "D-Pad ↓",
            "btn_left": "D-Pad ←",
            "btn_right": "D-Pad →",
        },
        accents={},
        has_l_r=True,
        has_l2_r2=True,
        has_l3_r3=False,
        has_sticks=False,
        has_r_stick=False,
        has_select=False,
    ),
    "dreamcast": PhysicalGamepad(
        "dreamcast",
        "Sega Dreamcast Controller",
        "dreamcast",
        labels={
            "btn_b": "A",
            "btn_a": "B",
            "btn_y": "X",
            "btn_x": "Y",
            "btn_l": "L",
            "btn_r": "R",
            "btn_l2": "L",
            "btn_r2": "R",
            "btn_select": "Select",
            "btn_start": "Start",
            "btn_up": "D-Pad ↑",
            "btn_down": "D-Pad ↓",
            "btn_left": "D-Pad ←",
            "btn_right": "D-Pad →",
        },
        accents=_XBOX_ACCENTS,
        has_l_r=False,
        has_l2_r2=True,
        has_l3_r3=False,
        has_sticks=True,
        has_r_stick=False,
        has_select=False,
    ),
    "8bitdo_m30": PhysicalGamepad(
        "8bitdo_m30",
        "8BitDo M30",
        "8bitdo_m30",
        labels={
            "btn_y": "A",
            "btn_b": "B",
            "btn_a": "C",
            "btn_l": "X",
            "btn_x": "Y",
            "btn_r": "Z",
            "btn_l2": "L",
            "btn_r2": "R",
            "btn_select": "−",
            "btn_start": "Start",
            "btn_up": "D-Pad ↑",
            "btn_down": "D-Pad ↓",
            "btn_left": "D-Pad ←",
            "btn_right": "D-Pad →",
        },
        accents={},
        has_l_r=True,
        has_l2_r2=True,
        has_l3_r3=False,
        has_sticks=False,
        has_r_stick=False,
    ),
    "8bitdo_pro2": PhysicalGamepad(
        "8bitdo_pro2",
        "8BitDo Pro 2 / SN30 Pro+",
        "8bitdo_pro2",
        labels={**_SWITCH_LABELS, "btn_select": "Select", "btn_start": "Start"},
        accents=_SWITCH_ACCENTS,
    ),
    "pce": PhysicalGamepad(
        "pce",
        "PC Engine / TurboGrafx-16 Controller",
        "pce",
        labels={
            "btn_b": "II",
            "btn_a": "I",
            "btn_select": "Select",
            "btn_start": "Run",
            "btn_up": "D-Pad ↑",
            "btn_down": "D-Pad ↓",
            "btn_left": "D-Pad ←",
            "btn_right": "D-Pad →",
        },
        accents={"btn_b": "#d95b5b", "btn_a": "#d95b5b"},
        has_l_r=False,
        has_l2_r2=False,
        has_l3_r3=False,
        has_sticks=False,
        has_r_stick=False,
        face_buttons=("btn_b", "btn_a"),
    ),
    "neogeo": PhysicalGamepad(
        "neogeo",
        "Neo Geo CD Controller",
        "neogeo",
        labels={
            "btn_b": "A",
            "btn_a": "B",
            "btn_y": "C",
            "btn_x": "D",
            "btn_select": "Select",
            "btn_start": "Start",
            "btn_up": "D-Pad ↑",
            "btn_down": "D-Pad ↓",
            "btn_left": "D-Pad ←",
            "btn_right": "D-Pad →",
        },
        accents={
            "btn_b": "#d94e4e",
            "btn_a": "#e0be4a",
            "btn_y": "#4eb86e",
            "btn_x": "#4e8ee0",
        },
        has_l_r=False,
        has_l2_r2=False,
        has_l3_r3=False,
        has_sticks=False,
        has_r_stick=False,
    ),
    "atari2600": PhysicalGamepad(
        "atari2600",
        "Atari 2600 Joystick",
        "atari2600",
        labels={
            "btn_b": "Fire",
            "btn_start": "Reset",
            "btn_up": "Stick ↑",
            "btn_down": "Stick ↓",
            "btn_left": "Stick ←",
            "btn_right": "Stick →",
        },
        accents={"btn_b": "#d6423a"},
        has_l_r=False,
        has_l2_r2=False,
        has_l3_r3=False,
        has_sticks=False,
        has_r_stick=False,
        has_select=False,
        face_buttons=("btn_b",),
    ),
    "densha": PhysicalGamepad(
        "densha",
        "Densha de Go! Controller",
        "densha",
        labels={
            "btn_b": "B",
            "btn_a": "A",
            "btn_y": "D",
            "btn_x": "C",
            "btn_l": "Horn / L",
            "btn_r": "Bell / R",
            "btn_l2": "L2",
            "btn_r2": "R2",
            "btn_select": "Select",
            "btn_start": "Start",
            "btn_up": "D-Pad ↑",
            "btn_down": "D-Pad ↓",
            "btn_left": "D-Pad ←",
            "btn_right": "D-Pad →",
            "group_lstick": "Power Lever",
            "group_rstick": "Brake Lever",
        },
        accents={
            "btn_b": "#60a5fa",
            "btn_a": "#4ade80",
            "btn_y": "#94a3b8",
            "btn_x": "#94a3b8",
        },
        has_l_r=True,
        has_l2_r2=False,
        has_l3_r3=False,
        has_sticks=False,
        has_r_stick=False,
    ),
    "guitar": PhysicalGamepad(
        "guitar",
        "Guitar Hero / Rock Band Controller",
        "guitar",
        labels={
            "btn_b": "Green Fret",
            "btn_a": "Red Fret",
            "btn_x": "Yellow Fret",
            "btn_y": "Blue Fret",
            "btn_l": "Orange Fret (L1)",
            "btn_r": "Tilt / Star Power (R1)",
            "btn_select": "Select / Star Power",
            "btn_start": "Start",
            "btn_up": "Strum ↑",
            "btn_down": "Strum ↓",
            "btn_left": "D-Pad ←",
            "btn_right": "D-Pad →",
            "group_rstick": "Whammy",
        },
        accents={
            "btn_b": "#22c55e",
            "btn_a": "#ef4444",
            "btn_x": "#eab308",
            "btn_y": "#3b82f6",
            "btn_l": "#f97316",
        },
        has_l_r=True,
        has_l2_r2=False,
        has_l3_r3=False,
        has_sticks=False,
        has_r_stick=False,
        face_buttons=("btn_b", "btn_a", "btn_x", "btn_y"),
    ),
    "drums": PhysicalGamepad(
        "drums",
        "Drum Kit Controller",
        "drums",
        labels={
            "btn_a": "Red Pad",
            "btn_x": "Yellow Cymbal",
            "btn_y": "Blue Pad",
            "btn_b": "Green Pad",
            "btn_r": "Orange Cymbal (R1)",
            "btn_l": "Kick Pedal (L1)",
            "btn_select": "Select",
            "btn_start": "Start",
            "btn_up": "D-Pad ↑",
            "btn_down": "D-Pad ↓",
            "btn_left": "D-Pad ←",
            "btn_right": "D-Pad →",
        },
        accents={
            "btn_a": "#ef4444",
            "btn_x": "#eab308",
            "btn_y": "#3b82f6",
            "btn_b": "#22c55e",
            "btn_r": "#f97316",
        },
        has_l_r=True,
        has_l2_r2=False,
        has_l3_r3=False,
        has_sticks=False,
        has_r_stick=False,
        face_buttons=("btn_a", "btn_x", "btn_y", "btn_b"),
    ),
    "generic": PhysicalGamepad(
        "generic",
        "Generic / RetroPad",
        "generic",
        labels={
            "btn_b": "B",
            "btn_a": "A",
            "btn_y": "Y",
            "btn_x": "X",
            "btn_l": "L1",
            "btn_r": "R1",
            "btn_l2": "L2",
            "btn_r2": "R2",
            "btn_l3": "L3",
            "btn_r3": "R3",
            "btn_select": "Select",
            "btn_start": "Start",
            "btn_up": "D-Pad ↑",
            "btn_down": "D-Pad ↓",
            "btn_left": "D-Pad ←",
            "btn_right": "D-Pad →",
        },
        accents={},
    ),
    "vita": PhysicalGamepad(
        "vita",
        "PS Vita",
        "vita",
        labels={
            "btn_b": "×",
            "btn_a": "○",
            "btn_y": "□",
            "btn_x": "△",
            "btn_l": "L",
            "btn_r": "R",
            "btn_l2": "L2 (Rear)",
            "btn_r2": "R2 (Rear)",
            "btn_l3": "L3 (Rear)",
            "btn_r3": "R3 (Rear)",
            "btn_select": "Select",
            "btn_start": "Start",
            "btn_up": "D-Pad ↑",
            "btn_down": "D-Pad ↓",
            "btn_left": "D-Pad ←",
            "btn_right": "D-Pad →",
        },
        accents={
            "btn_b": "#5b9be6",
            "btn_a": "#e06262",
            "btn_y": "#d67ab8",
            "btn_x": "#5ac894",
        },
        has_l2_r2=True,
        has_l3_r3=True,
    ),
}

DPAD_SUFFIXES: tuple[tuple[str, int, str], ...] = (
    ("btn_up", 4, "D-Pad ↑"),
    ("btn_down", 5, "D-Pad ↓"),
    ("btn_left", 6, "D-Pad ←"),
    ("btn_right", 7, "D-Pad →"),
)

LEFT_STICK_AXES: tuple[tuple[str, int, str], ...] = (
    ("stk_l_y-", 19, "L-Stick ↑"),
    ("stk_l_y+", 18, "L-Stick ↓"),
    ("stk_l_x-", 17, "L-Stick ←"),
    ("stk_l_x+", 16, "L-Stick →"),
)

RIGHT_STICK_AXES: tuple[tuple[str, int, str], ...] = (
    ("stk_r_y-", 23, "R-Stick ↑"),
    ("stk_r_y+", 22, "R-Stick ↓"),
    ("stk_r_x-", 21, "R-Stick ←"),
    ("stk_r_x+", 20, "R-Stick →"),
)

ALL_AXIS_BY_SUFFIX: dict[str, tuple[int, str]] = {
    s: (rid, lbl) for s, rid, lbl in (*LEFT_STICK_AXES, *RIGHT_STICK_AXES)
}

EXTRA_RETROPAD_TARGETS: dict[int, tuple[str, str]] = {
    4: ("↑", "D-Pad ↑"),
    5: ("↓", "D-Pad ↓"),
    6: ("←", "D-Pad ←"),
    7: ("→", "D-Pad →"),
    16: ("LS→", "L-Stick →"),
    17: ("LS←", "L-Stick ←"),
    18: ("LS↓", "L-Stick ↓"),
    19: ("LS↑", "L-Stick ↑"),
    20: ("RS→", "R-Stick →"),
    21: ("RS←", "R-Stick ←"),
    22: ("RS↓", "R-Stick ↓"),
    23: ("RS↑", "R-Stick ↑"),
}


def get_physical_gamepad(gamepad_id: str) -> PhysicalGamepad:
    """Return a PhysicalGamepad by id, defaulting to 'xbox'."""
    return PHYSICAL_GAMEPADS.get(gamepad_id, PHYSICAL_GAMEPADS["xbox"])


def get_physical_profile_id(device_platform_id: str) -> str:
    """Return physical gamepad id matching the user's active device profile."""
    pid = (device_platform_id or "").strip().casefold()
    if pid in ("psc", "ps_classic", "psclassic"):
        return "ps_classic"
    if pid in ("ps2", "ps3", "psp", "playstation"):
        return "playstation"
    if pid == "vita":
        return "vita"
    if pid in ("switch", "wii", "wiiu", "3ds", "snes", "nes"):
        return "switch"
    return "xbox"


def default_emulated_label_for_suffix(profile: ControllerProfile, suffix: str) -> str:
    """Return what action a physical button performs by default on the emulated console."""
    meta = profile.buttons.get(suffix)
    if meta is not None:
        return meta.full_label
    for s, _rid, lbl in DPAD_SUFFIXES:
        if s == suffix:
            return lbl
    if suffix in ALL_AXIS_BY_SUFFIX:
        return ALL_AXIS_BY_SUFFIX[suffix][1]
    return "—"


_SHORT_BUTTON_NAMES: frozenset[str] = frozenset(
    {
        "b",
        "y",
        "a",
        "x",
        "l",
        "r",
        "l2",
        "r2",
        "l3",
        "r3",
        "select",
        "start",
        "up",
        "down",
        "left",
        "right",
    }
)

_RMP_KEY_RE = re.compile(
    r"^input_player(\d+)_(?:(btn_[a-z0-9]+)|(stk_[lr]_[xy][+-])|([a-z0-9]+))$"
)


def normalize_rmp_key(key: str) -> tuple[int, str] | None:
    """Parse RetroArch .rmp button/axis key into (player_num, canonical_suffix).

    Accepts both canonical 'input_player1_btn_r' and RetroArch's short form 'input_player1_r',
    as well as analog stick axes 'input_player1_stk_l_x+'.
    """
    m = _RMP_KEY_RE.match((key or "").strip().lower())
    if not m:
        return None
    player = int(m.group(1))
    if m.group(2):
        suffix = m.group(2)
        if suffix[4:] in _SHORT_BUTTON_NAMES:
            return player, suffix
        return None
    if m.group(3):
        return player, m.group(3)
    short = m.group(4)
    if short in _SHORT_BUTTON_NAMES:
        return player, f"btn_{short}"
    return None


def set_player_remap_key(
    data: dict[str, str], player: int, suffix: str, target_val: str
) -> None:
    """Update or remove a button/axis override in data, clearing both canonical and short key forms."""
    canonical = player_button_key(player, suffix)
    data.pop(canonical, None)
    if suffix.startswith("btn_"):
        short_key = f"input_player{int(player)}_{suffix[4:]}"
        data.pop(short_key, None)
    cleaned = str(target_val or "").strip()
    if cleaned:
        data[canonical] = cleaned


def player_button_key(player: int, suffix: str) -> str:
    return f"input_player{int(player)}_{suffix}"


def player_analog_key(player: int) -> str:
    return f"input_player{int(player)}_analog_dpad_mode"


def player_device_type_key(player: int) -> str:
    return f"input_libretro_device_p{int(player)}"


def player_remap_port_key(player: int) -> str:
    return f"input_remap_port_p{int(player)}"


def get_device_types_for_profile(
    profile_id: str, core_dir: str = ""
) -> list[tuple[str, str]]:
    """Return (device_id_str, label) options for input_libretro_device_p{N}.

    Tailors RETRO_DEVICE_* and RETRO_DEVICE_SUBCLASS IDs to the active Libretro core
    when known (e.g. PCSX-ReARMed vs SwanStation/Beetle PSX, Genesis Plus GX vs PicoDrive,
    Snes9x, FCEUmm, Flycast, Beetle Saturn/YabaSanshiro, MAME/FBNeo).
    """
    core_l = (core_dir or "").casefold()
    opts: list[tuple[str, str]] = [
        ("", "Auto (core default)"),
        ("1", "RetroPad / Digital (1)"),
        ("5", "RetroPad w/ Analog (5)"),
    ]

    # --- Core-specific tables first ---
    if any(k in core_l for k in ("swanstation", "duckstation", "beetle psx", "mednafen psx")):
        opts.extend(
            [
                ("517", "DualShock (517)"),
                ("261", "Analog Controller (261)"),
                ("773", "Analog Joystick (773)"),
                ("1029", "NeGcon (1029)"),
                ("260", "Namco GunCon (260)"),
                ("516", "Konami Justifier (516)"),
                ("2", "PlayStation Mouse (2)"),
            ]
        )
    elif "pcsx" in core_l or profile_id == "playstation":
        opts.extend(
            [
                ("517", "DualShock (517)"),
                ("261", "Analog Controller (261)"),
                ("773", "NeGcon (773)"),
                ("260", "GunCon Light Gun (260)"),
                ("516", "Justifier Light Gun (516)"),
                ("2", "PlayStation Mouse (2)"),
            ]
        )
    elif "picodrive" in core_l:
        opts.extend(
            [
                ("257", "MD 3-Button Pad (257)"),
                ("513", "MD 6-Button Pad (513)"),
            ]
        )
    elif "genesis plus" in core_l or profile_id == "genesis":
        opts.extend(
            [
                ("257", "MD 3-Button Joypad (257)"),
                ("513", "MD 6-Button Joypad (513)"),
                ("1025", "MD 3-Button + 4-WayPlay (1025)"),
                ("1281", "MD 6-Button + 4-WayPlay (1281)"),
                ("260", "Sega Menacer Light Gun (260)"),
                ("516", "Konami Justifier (516)"),
                ("772", "MS Light Phaser (772)"),
                ("514", "MS Paddle Control (514)"),
                ("2", "Sega Mega Mouse (2)"),
            ]
        )
    elif profile_id == "sms":
        opts.extend(
            [
                ("257", "MS Control Pad (257)"),
                ("772", "Light Phaser Light Gun (772)"),
                ("514", "MS Paddle Control (514)"),
            ]
        )
    elif any(k in core_l for k in ("snes9x", "bsnes", "mesen-s")) or profile_id == "snes":
        opts.extend(
            [
                ("257", "SNES Multitap / Joypad (257)"),
                ("513", "SNES Multitap (513)"),
                ("260", "Super Scope Light Gun (260)"),
                ("516", "Justifier Light Gun (516)"),
                ("772", "Justifiers 2P (772)"),
                ("2", "SNES Mouse (2)"),
            ]
        )
    elif any(k in core_l for k in ("fceumm", "nestopia")) or profile_id == "nes":
        opts.extend(
            [
                ("258", "NES Zapper Light Gun (258)"),
                ("4", "Light Gun (4)"),
                ("257", "Four Score / Multitap (257)"),
                ("514", "Arkanoid Paddle (514)"),
            ]
        )
    elif any(k in core_l for k in ("saturn", "yaba", "kronos")) or profile_id == "saturn":
        opts.extend(
            [
                ("517", "3D Control Pad (517)"),
                ("260", "Virtua Gun / Stunner (260)"),
                ("773", "Mission Stick (773)"),
                ("1029", "Dual Mission Stick (1029)"),
                ("513", "Arcade Racer Wheel (513)"),
                ("2", "Saturn Mouse (2)"),
            ]
        )
    elif any(k in core_l for k in ("flycast", "reicast")) or profile_id == "dreamcast":
        opts.extend(
            [
                ("257", "Arcade Stick (257)"),
                ("513", "Twin Stick (513)"),
                ("4", "Dreamcast Light Gun (4)"),
                ("3", "Dreamcast Keyboard (3)"),
                ("2", "Dreamcast Mouse (2)"),
            ]
        )
    elif any(k in core_l for k in ("mupen", "glupen", "parallel")) or profile_id == "n64":
        opts.extend(
            [
                ("2", "N64 Mouse (2)"),
            ]
        )
    elif any(k in core_l for k in ("mame", "fbneo", "finalburn")) or profile_id == "arcade":
        opts.extend(
            [
                ("4", "Light Gun (4)"),
                ("2", "Mouse / Trackball (2)"),
                ("3", "Keyboard (3)"),
            ]
        )
    else:
        opts.extend(
            [
                ("2", "Mouse (2)"),
                ("4", "Light Gun (4)"),
                ("3", "Keyboard (3)"),
            ]
        )
    opts.append(("0", "None / Disconnected (0)"))
    return opts


_DEVICE_BUTTON_MAPS: dict[str, dict[str, ButtonMeta]] = {
    "none": {},
    "justifier": {
        "btn_b": ButtonMeta("btn_b", 0, "Trig", "Trigger"),
        "btn_a": ButtonMeta("btn_a", 8, "Reload", "Offscreen Reload"),
        "btn_start": ButtonMeta("btn_start", 3, "STA", "Start"),
    },
    "super_scope": {
        "btn_b": ButtonMeta("btn_b", 0, "Fire", "Fire (Trigger)"),
        "btn_a": ButtonMeta("btn_a", 8, "Cur", "Cursor"),
        "btn_y": ButtonMeta("btn_y", 1, "Trb", "Turbo"),
        "btn_x": ButtonMeta("btn_x", 9, "Pau", "Pause"),
        "btn_start": ButtonMeta("btn_start", 3, "Reload", "Offscreen Reload"),
    },
    "guncon": {
        "btn_b": ButtonMeta("btn_b", 0, "Trig", "Trigger"),
        "btn_a": ButtonMeta("btn_a", 8, "A", "A (Reload)"),
        "btn_y": ButtonMeta("btn_y", 1, "B", "B"),
        "btn_start": ButtonMeta("btn_start", 3, "STA", "Start / C"),
    },
    "zapper": {
        "btn_b": ButtonMeta("btn_b", 0, "Trig", "Trigger"),
        "btn_a": ButtonMeta("btn_a", 8, "Reload", "Offscreen Reload"),
    },
    "lightgun": {
        "btn_b": ButtonMeta("btn_b", 0, "Trig", "Trigger"),
        "btn_a": ButtonMeta("btn_a", 8, "AuxA", "Reload / Aux A"),
        "btn_y": ButtonMeta("btn_y", 1, "AuxB", "Aux B"),
        "btn_start": ButtonMeta("btn_start", 3, "STA", "Start"),
    },
    "mouse": {
        "btn_b": ButtonMeta("btn_b", 0, "LMB", "Left Click"),
        "btn_a": ButtonMeta("btn_a", 8, "RMB", "Right Click"),
        "btn_x": ButtonMeta("btn_x", 9, "MMB", "Middle Click"),
        "btn_start": ButtonMeta("btn_start", 3, "STA", "Start"),
    },
    "paddle": {
        "btn_b": ButtonMeta("btn_b", 0, "Fire", "Fire / Action"),
        "btn_start": ButtonMeta("btn_start", 3, "STA", "Start"),
    },
    "negcon": {
        "btn_b": ButtonMeta("btn_b", 0, "A", "A"),
        "btn_a": ButtonMeta("btn_a", 8, "B", "B"),
        "btn_y": ButtonMeta("btn_y", 1, "I", "I (Analog)"),
        "btn_x": ButtonMeta("btn_x", 9, "II", "II (Analog)"),
        "btn_l": ButtonMeta("btn_l", 10, "L", "L (Analog)"),
        "btn_r": ButtonMeta("btn_r", 11, "R", "R"),
        "btn_start": ButtonMeta("btn_start", 3, "STA", "Start"),
    },
    "genesis_3btn": {
        "btn_y": ButtonMeta("btn_y", 1, "A", "A (Genesis)"),
        "btn_b": ButtonMeta("btn_b", 0, "B", "B (Genesis)"),
        "btn_a": ButtonMeta("btn_a", 8, "C", "C (Genesis)"),
        "btn_start": ButtonMeta("btn_start", 3, "STA", "Start"),
    },
}


def resolve_emulated_profile_for_device(
    base_profile: ControllerProfile,
    device_id: str,
    core_dir: str = "",
) -> ControllerProfile:
    """Adapt an emulated ControllerProfile's button map & title to the selected RetroArch device type."""
    did = str(device_id or "").strip()
    if not did:
        return base_profile

    dev_label = ""
    for opt_id, opt_lbl in get_device_types_for_profile(base_profile.profile_id, core_dir):
        if opt_id == did:
            dev_label = re.sub(r"\s*\(\d+\)\s*$", "", opt_lbl).strip()
            break
    if not dev_label:
        dev_label = f"Device {did}"

    low = dev_label.casefold()
    lk = base_profile.shell_style
    if did == "0" or "disconnected" in low or low == "none":
        return ControllerProfile(base_profile.profile_id, dev_label, lk, _DEVICE_BUTTON_MAPS["none"])
    if "justifier" in low:
        return ControllerProfile(base_profile.profile_id, dev_label, lk, _DEVICE_BUTTON_MAPS["justifier"])
    if "super scope" in low:
        return ControllerProfile(base_profile.profile_id, dev_label, lk, _DEVICE_BUTTON_MAPS["super_scope"])
    if "guncon" in low:
        return ControllerProfile(base_profile.profile_id, dev_label, lk, _DEVICE_BUTTON_MAPS["guncon"])
    if "zapper" in low or "phaser" in low:
        return ControllerProfile(base_profile.profile_id, dev_label, lk, _DEVICE_BUTTON_MAPS["zapper"])
    if any(k in low for k in ("light gun", "menacer", "virtua gun", "stunner")) or did == "4":
        return ControllerProfile(base_profile.profile_id, dev_label, lk, _DEVICE_BUTTON_MAPS["lightgun"])
    if "mouse" in low or "trackball" in low or did == "2":
        return ControllerProfile(base_profile.profile_id, dev_label, lk, _DEVICE_BUTTON_MAPS["mouse"])
    if "paddle" in low:
        return ControllerProfile(base_profile.profile_id, dev_label, lk, _DEVICE_BUTTON_MAPS["paddle"])
    if "keyboard" in low or did == "3":
        return ControllerProfile(base_profile.profile_id, dev_label, lk, _DEVICE_BUTTON_MAPS["none"])
    if "negcon" in low:
        return ControllerProfile(base_profile.profile_id, dev_label, lk, _DEVICE_BUTTON_MAPS["negcon"])
    if "3-button" in low and base_profile.profile_id == "genesis":
        return ControllerProfile(base_profile.profile_id, dev_label, lk, _DEVICE_BUTTON_MAPS["genesis_3btn"])

    return ControllerProfile(
        base_profile.profile_id,
        f"{base_profile.display_name} ({dev_label})",
        lk,
        base_profile.buttons,
    )


def classify_device_kind(profile_id: str, device_id: str, core_dir: str = "") -> str:
    """Classify a RetroArch device ID into 'lightgun', 'mouse', 'paddle', 'none', or 'gamepad'."""
    did = str(device_id or "").strip()
    if not did:
        return "gamepad"
    dev_label = ""
    for opt_id, opt_lbl in get_device_types_for_profile(profile_id, core_dir):
        if opt_id == did:
            dev_label = opt_lbl.casefold()
            break
    if did == "0" or "disconnected" in dev_label:
        return "none"
    if any(
        k in dev_label
        for k in ("justifier", "super scope", "guncon", "zapper", "phaser", "light gun", "menacer", "virtua gun", "stunner")
    ) or did == "4":
        return "lightgun"
    if "mouse" in dev_label or "trackball" in dev_label or did == "2":
        return "mouse"
    if "paddle" in dev_label:
        return "paddle"
    return "gamepad"


def device_prefers_port2(profile_id: str, device_id: str, core_dir: str = "") -> bool:
    """Return True for light guns that historically plug into Port 2 (SNES Super Scope/Justifier, NES Zapper)."""
    if classify_device_kind(profile_id, device_id, core_dir) != "lightgun":
        return False
    return profile_id in ("snes", "nes")


def get_core_gun_input_option(core_dir: str) -> tuple[str, list[tuple[str, str]]] | None:
    """Return (opt_key, [(val, label), ...]) for cores with a Lightgun/Mouse vs Touchscreen .opt switch."""
    core_l = (core_dir or "").casefold()
    if "fceumm" in core_l:
        return (
            "fceumm_zapper_mode",
            [
                ("", "Auto (core default)"),
                ("lightgun", "Mouse / Lightgun"),
                ("touchscreen", "Touchscreen (Vita / Switch)"),
                ("clightgun", "Classic Lightgun"),
            ],
        )
    if "genesis plus" in core_l:
        return (
            "genesis_plus_gx_gun_input",
            [
                ("", "Auto (core default)"),
                ("lightgun", "Mouse / Lightgun"),
                ("touchscreen", "Touchscreen (Vita / Switch)"),
            ],
        )
    if any(k in core_l for k in ("beetle psx", "mednafen psx")):
        return (
            "beetle_psx_gun_input_mode",
            [
                ("", "Auto (core default)"),
                ("lightgun", "Mouse / Lightgun"),
                ("touchscreen", "Touchscreen (Vita / Switch)"),
            ],
        )
    if "snes9x" in core_l:
        return (
            "snes9x_lightgun_mode",
            [
                ("", "Auto (core default)"),
                ("Lightgun", "Mouse / Lightgun"),
                ("Touchscreen", "Touchscreen (Vita / Switch)"),
            ],
        )
    return None


def get_player_overrides(data: dict[str, str], player: int) -> dict[str, str]:
    """Return canonical suffix -> value entries belonging to a specific player (1-based)."""
    out: dict[str, str] = {}
    for k, v in data.items():
        parsed = normalize_rmp_key(k)
        if parsed is not None and parsed[0] == int(player):
            val = str(v).strip()
            if val:
                out[parsed[1]] = val
    return out


def player_has_overrides(data: dict[str, str], player: int) -> bool:
    """Return True if the given player has at least one active remap override."""
    analog_k = player_analog_key(player)
    dev_k = player_device_type_key(player)
    port_k = player_remap_port_key(player)
    default_port = str(int(player) - 1)
    for k, v in data.items():
        val = str(v).strip()
        if not val:
            continue
        if k == analog_k:
            if val != "0":
                return True
            continue
        if k == dev_k:
            return True
        if k == port_k:
            if val != default_port:
                return True
            continue
        parsed = normalize_rmp_key(k)
        if parsed is not None and parsed[0] == int(player):
            return True
    return False


def format_target_button_name(profile: ControllerProfile, retropad_id: int) -> str:
    """Return a readable full name for a RetroPad button/axis ID under profile."""
    if retropad_id == -1:
        return "OFF"
    meta = profile.button_by_id(retropad_id)
    if meta is not None:
        return meta.full_label
    if retropad_id in EXTRA_RETROPAD_TARGETS:
        return EXTRA_RETROPAD_TARGETS[retropad_id][1]
    base = CONTROLLER_PROFILES["retropad"].button_by_id(retropad_id)
    if base is not None:
        return base.full_label
    return f"ID {retropad_id}"


def format_short_target(profile: ControllerProfile, retropad_id: int) -> str:
    if retropad_id == -1:
        return "OFF"
    meta = profile.button_by_id(retropad_id)
    if meta is not None:
        return meta.short_label
    if retropad_id in EXTRA_RETROPAD_TARGETS:
        return EXTRA_RETROPAD_TARGETS[retropad_id][0]
    base = CONTROLLER_PROFILES["retropad"].button_by_id(retropad_id)
    return base.short_label if base is not None else str(retropad_id)


def get_presets_for_profile(profile_id: str) -> list[tuple[str, dict[str, str]]]:
    """Return quick presets as (preset_id, {suffix_or_analog: value}) for any player."""
    presets: list[tuple[str, dict[str, str]]] = [
        ("default", {}),
    ]
    if profile_id in ("playstation", "psp"):
        presets.append(
            ("ps_swap_xo", {"btn_b": "8", "btn_a": "0"})
        )
        if profile_id == "playstation":
            presets.append(
                ("swap_lr_triggers", {"btn_l": "12", "btn_r": "13", "btn_l2": "10", "btn_r2": "11"})
            )
            presets.append(("left_analog_dpad", {"analog_dpad_mode": "1"}))
    elif profile_id == "arcade":
        presets.append(
            ("arcade_shift_123_456", {"btn_y": "0", "btn_x": "8", "btn_l": "11", "btn_b": "1", "btn_a": "9", "btn_r": "10"})
        )
        presets.append(
            ("swap_ab", {"btn_b": "8", "btn_a": "0"})
        )
    elif profile_id in ("genesis", "saturn"):
        presets.append(
            ("sixbtn_m30_l1r1", {"btn_b": "1", "btn_a": "0", "btn_r": "8", "btn_y": "10", "btn_x": "9", "btn_l": "11"})
        )
        presets.append(
            ("sixbtn_m30_r1r2", {"btn_b": "1", "btn_a": "0", "btn_r2": "8", "btn_y": "10", "btn_x": "9", "btn_r": "11"})
        )
        if profile_id == "genesis":
            presets.append(
                ("genesis_abc_row", {"btn_y": "0", "btn_b": "8", "btn_a": "1"})
            )
        else:
            presets.append(
                ("swap_lr_triggers", {"btn_l": "12", "btn_r": "13", "btn_l2": "10", "btn_r2": "11"})
            )
        presets.append(("left_analog_dpad", {"analog_dpad_mode": "1"}))
    else:
        presets.append(
            ("swap_ab_xy", {"btn_b": "8", "btn_a": "0", "btn_y": "9", "btn_x": "1"})
        )
        presets.append(
            ("swap_ab", {"btn_b": "8", "btn_a": "0"})
        )
        presets.append(
            ("swap_lr_triggers", {"btn_l": "12", "btn_r": "13", "btn_l2": "10", "btn_r2": "11"})
        )
        presets.append(("left_analog_dpad", {"analog_dpad_mode": "1"}))
    return presets


def apply_preset_for_player(
    data: dict[str, str],
    player: int,
    preset_suffix_map: dict[str, str],
) -> dict[str, str]:
    """Replace player's P{N} button/analog overrides with preset_suffix_map while preserving other players & keys."""
    analog_k = player_analog_key(player)
    out: dict[str, str] = {}
    for k, v in data.items():
        if k == analog_k:
            continue
        parsed = normalize_rmp_key(k)
        if parsed is not None and parsed[0] == int(player):
            continue
        out[k] = v
    for suffix, val in preset_suffix_map.items():
        if suffix == "analog_dpad_mode":
            out[analog_k] = val
        else:
            out[player_button_key(player, suffix)] = val
    return out


def copy_player_remap(
    data: dict[str, str],
    src_player: int,
    dst_players: list[int] | tuple[int, ...],
) -> dict[str, str]:
    """Copy button, stick, analog-mode, and device-type overrides from src_player to dst_players.

    Mapped port (input_remap_port_pN) is intentionally not copied so players keep their own ports.
    """
    src = int(src_player)
    targets = [int(p) for p in dst_players if 1 <= int(p) <= MAX_PLAYERS and int(p) != src]
    if not targets:
        return dict(data)

    src_overrides = get_player_overrides(data, src)
    src_analog = str(data.get(player_analog_key(src), "")).strip()
    src_dev = str(data.get(player_device_type_key(src), "")).strip()

    target_set = set(targets)
    drop_keys: set[str] = set()
    for p in target_set:
        drop_keys.add(player_analog_key(p))
        drop_keys.add(player_device_type_key(p))

    out: dict[str, str] = {}
    for k, v in data.items():
        if k in drop_keys:
            continue
        parsed = normalize_rmp_key(k)
        if parsed is not None and parsed[0] in target_set:
            continue
        out[k] = v

    for p in targets:
        for suffix, val in src_overrides.items():
            out[player_button_key(p, suffix)] = val
        if src_analog:
            out[player_analog_key(p)] = src_analog
        if src_dev:
            out[player_device_type_key(p)] = src_dev
    return out


def summarize_rmp_multilayer(
    data: dict[str, str],
    profile: ControllerProfile | None = None,
    max_items: int = 4,
    physical: PhysicalGamepad | None = None,
) -> str:
    """Summarize overrides across all players (buttons, short keys, D-Pad, and analog axes)."""
    if not data:
        return ""
    prof = profile or CONTROLLER_PROFILES["retropad"]
    parts: list[str] = []
    other_keys = 0
    dpad_map = {s: lbl for s, _id, lbl in DPAD_SUFFIXES}
    for k, v in data.items():
        parsed = normalize_rmp_key(k)
        if parsed is not None:
            p_num, key_part = parsed
            try:
                target_id = int(str(v).strip())
            except ValueError:
                other_keys += 1
                continue
            if physical is not None and key_part in physical.labels:
                src_lbl = physical.labels[key_part]
            elif key_part in ALL_AXIS_BY_SUFFIX:
                src_lbl = ALL_AXIS_BY_SUFFIX[key_part][1]
            else:
                src_meta = prof.buttons.get(key_part) or CONTROLLER_PROFILES["retropad"].buttons.get(key_part)
                if src_meta is not None:
                    src_lbl = src_meta.short_label
                else:
                    src_lbl = dpad_map.get(key_part, key_part.replace("btn_", "").upper())
            dst_lbl = format_short_target(prof, target_id)
            p_prefix = f"P{p_num}:" if p_num > 1 else ""
            parts.append(f"{p_prefix}{src_lbl}→{dst_lbl}")
        elif k.startswith("input_player") and k.endswith("_analog_dpad_mode"):
            val = str(v).strip()
            if val and val != "0":
                p_str = k[len("input_player"):].split("_", 1)[0]
                p_prefix = f"P{p_str}:" if p_str != "1" else ""
                m_lbl = {"1": "L-Stick", "2": "R-Stick", "3": "L-Stick!"}.get(val, val)
                parts.append(f"{p_prefix}Analog→{m_lbl}")
        elif k.startswith("input_libretro_device_p"):
            val = str(v).strip()
            if val:
                p_str = k[len("input_libretro_device_p"):]
                p_prefix = f"P{p_str}:" if p_str != "1" else ""
                parts.append(f"{p_prefix}Dev:{val}")
        elif k.startswith("input_remap_port_p"):
            val = str(v).strip()
            p_str = k[len("input_remap_port_p"):]
            try:
                p_num = int(p_str)
                mapped_port = int(val) + 1
                if mapped_port != p_num:
                    parts.append(f"P{p_num}→Port {mapped_port}")
            except ValueError:
                other_keys += 1
        else:
            other_keys += 1
    if len(parts) > max_items:
        shown = ", ".join(parts[:max_items]) + f" (+{len(parts) - max_items})"
    else:
        shown = ", ".join(parts)
    if other_keys:
        extra_txt = f"+{other_keys}"
        return f"{shown}, {extra_txt}" if shown else extra_txt
    return shown


_AUTOCONFIG_VERBOSE_LABELS: dict[str, str] = {
    "left bumper": "LB",
    "l bumper": "LB",
    "left shoulder": "LB",
    "right bumper": "RB",
    "r bumper": "RB",
    "right shoulder": "RB",
    "left trigger": "LT",
    "l trigger": "LT",
    "right trigger": "RT",
    "r trigger": "RT",
    "left thumb": "LS",
    "left stick": "LS",
    "l stick": "LS",
    "left analog": "LS",
    "right thumb": "RS",
    "right stick": "RS",
    "r stick": "RS",
    "right analog": "RS",
    "cross": "×",
    "circle": "○",
    "square": "□",
    "triangle": "△",
    "minus": "−",
    "plus": "+",
    "d-pad up": "D-Pad ↑",
    "d-pad down": "D-Pad ↓",
    "d-pad left": "D-Pad ←",
    "d-pad right": "D-Pad →",
}


def _normalize_autoconfig_label(raw: str) -> str:
    """Shorten verbose RetroArch autoconfig button labels without chopping words mid-word."""
    cleaned = re.sub(r"\s+", " ", (raw or "").strip())
    if not cleaned:
        return ""
    low = cleaned.casefold()
    if low in _AUTOCONFIG_VERBOSE_LABELS:
        return _AUTOCONFIG_VERBOSE_LABELS[low]
    # Strip redundant parenthetical suffixes like "A (Bottom)" -> "A"
    cleaned = re.sub(r"\s*\([^)]*\)\s*$", "", cleaned).strip()
    low2 = cleaned.casefold()
    if low2 in _AUTOCONFIG_VERBOSE_LABELS:
        return _AUTOCONFIG_VERBOSE_LABELS[low2]
    if len(cleaned) <= 13:
        return cleaned
    return cleaned[:12].rstrip() + "…"


_AUTOCONFIG_LABEL_KEYS: dict[str, str] = {
    "input_b_btn_label": "btn_b",
    "input_a_btn_label": "btn_a",
    "input_y_btn_label": "btn_y",
    "input_x_btn_label": "btn_x",
    "input_l_btn_label": "btn_l",
    "input_r_btn_label": "btn_r",
    "input_l2_btn_label": "btn_l2",
    "input_r2_btn_label": "btn_r2",
    "input_l3_btn_label": "btn_l3",
    "input_r3_btn_label": "btn_r3",
    "input_select_btn_label": "btn_select",
    "input_start_btn_label": "btn_start",
    "input_up_btn_label": "btn_up",
    "input_down_btn_label": "btn_down",
    "input_left_btn_label": "btn_left",
    "input_right_btn_label": "btn_right",
}


def parse_autoconfig_gamepad(
    cfg_path: Path, autoconfig_root: Path
) -> PhysicalGamepad | None:
    """Parse a RetroArch autoconfig/*.cfg file into a PhysicalGamepad with real button labels."""
    try:
        raw_text = cfg_path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    kv: dict[str, str] = {}
    for line in raw_text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        key = k.strip().lower()
        val = v.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        if key:
            kv[key] = val.strip()

    display = (
        kv.get("input_device_display_name")
        or kv.get("input_device")
        or cfg_path.stem
    ).strip()
    if not display:
        return None

    has_sticks = any(
        k in kv
        for k in (
            "input_l_x_plus_axis",
            "input_l_x_plus_btn",
            "input_l3_btn",
            "input_r3_btn",
        )
    )
    has_l2_r2 = any(k in kv for k in ("input_l2_btn", "input_l2_axis", "input_r2_btn", "input_r2_axis"))
    has_l3_r3 = any(k in kv for k in ("input_l3_btn", "input_r3_btn"))

    hay = re.sub(r"[_-]+", " ", f"{display} {cfg_path.stem}".casefold())
    if "densha" in hay:
        svg_style = "densha"
        base = PHYSICAL_GAMEPADS["densha"]
    elif any(k in hay for k in ("drum", "drums", "drum kit")):
        svg_style = "drums"
        base = PHYSICAL_GAMEPADS["drums"]
    elif any(k in hay for k in ("guitar", "rock band", "harmonix", "redoctane", "guitarfreaks")):
        svg_style = "guitar"
        base = PHYSICAL_GAMEPADS["guitar"]
    elif any(
        k in hay
        for k in (
            "wheel",
            "racing",
            "hotas",
            "flight",
            "dance",
            "taiko",
        )
    ):
        svg_style = "generic"
        base = PHYSICAL_GAMEPADS["generic"]
    elif "vita" in hay:
        svg_style = "vita"
        base = PHYSICAL_GAMEPADS["vita"]
    elif "atari" in hay and "vcs" not in hay:
        svg_style = "atari2600"
        base = PHYSICAL_GAMEPADS["atari2600"]
    elif any(k in hay for k in ("n64", "nintendo 64", "brawler64", "tribute64", "8bitdo 64")):
        svg_style = "n64"
        base = PHYSICAL_GAMEPADS["n64"]
    elif any(k in hay for k in ("gamecube", "wup 028", "ngc")) or bool(re.search(r"\bgc\b", hay)):
        svg_style = "gamecube"
        base = PHYSICAL_GAMEPADS["gamecube"]
    elif "m30" in hay:
        svg_style = "8bitdo_m30"
        base = PHYSICAL_GAMEPADS["8bitdo_m30"]
    elif any(k in hay for k in ("pro 2", "pro2", "pro 3", "pro3", "sn30 pro", "sf30 pro", "pro+", "wii classic")):
        svg_style = "8bitdo_pro2"
        base = PHYSICAL_GAMEPADS["8bitdo_pro2"]
    elif any(k in hay for k in ("pc engine", "turbografx", "tg16", "p30")) or bool(re.search(r"\bpce\b", hay)):
        svg_style = "pce"
        base = PHYSICAL_GAMEPADS["pce"]
    elif any(k in hay for k in ("neo geo", "neogeo")):
        svg_style = "neogeo"
        base = PHYSICAL_GAMEPADS["neogeo"]
    elif "saturn" in hay or bool(re.search(r"\bsat\b", hay)):
        svg_style = "saturn"
        base = PHYSICAL_GAMEPADS["saturn"]
    elif "dreamcast" in hay or bool(re.search(r"\bdc\b", hay)):
        svg_style = "dreamcast"
        base = PHYSICAL_GAMEPADS["dreamcast"]
    elif any(k in hay for k in ("genesis", "mega drive", "megadrive", "sega 6")) or bool(
        re.search(r"\b(gen [36]|md)\b", hay)
    ):
        is_3btn = any(k in hay for k in ("gen 3", "3 button", "3btn", "3b"))
        svg_style = "genesis_3btn" if is_3btn else "genesis"
        base = PHYSICAL_GAMEPADS[svg_style]
    elif any(k in hay for k in ("snes", "super famicom", "super nintendo", "supernintendo", "sn30", "sf30")) or bool(
        re.search(r"\bsfc\b", hay)
    ):
        svg_style = "snes"
        base = PHYSICAL_GAMEPADS["snes"]
    elif any(k in hay for k in ("famicom", "n30", "nes30", "f30")) or bool(re.search(r"\bnes\b", hay)):
        svg_style = "nes"
        base = PHYSICAL_GAMEPADS["nes"]
    elif any(
        k in hay
        for k in (
            "fightstick",
            "arcade stick",
            "fighting stick",
            "qanba",
            "quanba",
            "mad catz",
            "madcatz",
            "rap4",
            "real arcade",
            "hori fighting",
            "fighting commander",
            "arcade",
        )
    ):
        svg_style = "arcade_stick"
        base = PHYSICAL_GAMEPADS["arcade_stick"]
    elif any(k in hay for k in ("steam deck", "neptune")):
        svg_style = "steam_deck"
        base = PHYSICAL_GAMEPADS["steam_deck"]
    elif any(k in hay for k in ("dualsense", "ps5")):
        svg_style = "dualsense"
        base = PHYSICAL_GAMEPADS["dualsense"]
    elif any(k in hay for k in ("dualshock 2", "dualshock2", "ps2")) or bool(re.search(r"\bds2\b", hay)):
        svg_style = "dualshock2"
        base = PHYSICAL_GAMEPADS["dualshock2"]
    elif any(
        k in hay
        for k in (
            "dualshock 3",
            "dualshock3",
            "sixaxis",
            "ps3",
            "playstation(r)3",
            "f310",
            "f510",
            "f710",
            "rumblepad",
            "dual action",
            "chillstream",
            "twin shock",
            "saitek p",
            "thrustmaster dual",
        )
    ) or bool(re.search(r"\bds3\b", hay)):
        svg_style = "dualshock3"
        base = PHYSICAL_GAMEPADS["dualshock3"]
    elif any(k in hay for k in ("dualshock", "playstation", "ps4", "ps classic", "scph", "stadia")) or bool(
        re.search(r"\b(psx|ps1|ps|ds4)\b", hay)
    ):
        svg_style = "playstation" if has_sticks else "ps_classic"
        base = PHYSICAL_GAMEPADS[svg_style]
    elif any(k in hay for k in ("360", "x360")):
        svg_style = "xbox_360"
        base = PHYSICAL_GAMEPADS["xbox_360"]
    elif any(k in hay for k in ("xbox one", "xb1")):
        svg_style = "xbox_one"
        base = PHYSICAL_GAMEPADS["xbox_one"]
    elif "xbox" in hay or "x box" in hay:
        svg_style = "xbox"
        base = PHYSICAL_GAMEPADS["xbox"]
    elif any(k in hay for k in ("wiiu pro", "wii u pro")):
        svg_style = "wiiu_pro"
        base = PHYSICAL_GAMEPADS["wiiu_pro"]
    elif any(k in hay for k in ("joy con", "joycon")):
        svg_style = "switch_joycon"
        base = PHYSICAL_GAMEPADS["switch_joycon"]
    elif any(k in hay for k in ("switch", "pro controller", "nintendo", "8bitdo")):
        svg_style = "switch"
        base = PHYSICAL_GAMEPADS["switch"]
    elif any(
        k in hay
        for k in (
            "xiaomi",
            "steelseries",
            "stratus",
            "redragon",
            "betop",
            "bigben",
            "nacon",
            "gulikit",
            "kingkong",
            "gamesir",
            "flydigi",
            "razer",
            "wolverine",
            "kishi",
            "nvidia",
            "shield",
            "ipega",
            "horipad",
            "afterglow",
            "pdp",
            "powera",
            "asus",
            "rog ally",
            "amazon",
            "luna",
            "ouya",
            "moga",
            "mocute",
            "terios",
            "gxt",
            "trust",
            "speedlink",
            "xeox",
            "torid",
            "thunderobot",
            "easysmx",
            "easy smx",
            "machenike",
            "mobapad",
            "nyxi",
            "crkd",
            "backbone",
            "scuf",
            "turtle beach",
            "victrix",
        )
    ):
        svg_style = "xbox"
        base = PHYSICAL_GAMEPADS["xbox"]
    else:
        svg_style = "generic"
        base = PHYSICAL_GAMEPADS["generic"]

    labels = dict(base.labels)
    for cfg_key, suffix in _AUTOCONFIG_LABEL_KEYS.items():
        lbl = _normalize_autoconfig_label(kv.get(cfg_key, ""))
        if lbl:
            labels[suffix] = lbl

    try:
        rel = cfg_path.relative_to(autoconfig_root).as_posix()
    except ValueError:
        rel = cfg_path.name

    return PhysicalGamepad(
        gamepad_id=f"autoconfig:{rel}".lower(),
        display_name=f"{display} (autoconfig)",
        svg_style=svg_style,
        labels=labels,
        accents=dict(base.accents),
        has_l_r=base.has_l_r,
        has_l2_r2=has_l2_r2 and base.has_l2_r2,
        has_l3_r3=has_l3_r3 and base.has_l3_r3,
        has_sticks=has_sticks and base.has_sticks,
        has_r_stick=has_sticks and base.has_r_stick,
        has_select=base.has_select,
        face_buttons=base.face_buttons,
        source_path=str(cfg_path),
    )


def autoconfig_drivers_for_platform(platform_id: str) -> tuple[str, ...]:
    """Return the prioritized RetroArch autoconfig driver folders for a device platform."""
    pid = (platform_id or "").strip().lower()
    if pid in ("psc", "ps_classic", "psclassic", "linux", "steam_deck"):
        return ("udev", "sdl2", "linuxraw")
    if pid in ("macos", "mac", "darwin"):
        return ("hid", "sdl2")
    if pid in ("switch", "vita", "psp"):
        return ("sdl2", "hid")
    # Default / Windows PC
    return ("xinput", "sdl2", "dinput", "winraw")


def discover_autoconfig_gamepads(
    retroarch_dir: Path, platform_id: str = ""
) -> list[PhysicalGamepad]:
    """Discover physical gamepad definitions from <retroarch_dir>/autoconfig/**/*.cfg.

    Filters driver subfolders to those relevant for platform_id (if driver subfolders exist)
    and deduplicates by display name in driver-priority order so the dropdown stays clean.
    """
    ac_root = Path(retroarch_dir) / "autoconfig"
    if not ac_root.is_dir():
        return []

    allowed_drivers = autoconfig_drivers_for_platform(platform_id)
    found: list[PhysicalGamepad] = []
    seen_names: set[str] = set()

    def _collect_from_folder(folder: Path) -> None:
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name.casefold())
        except OSError:
            return
        for ent in entries:
            try:
                if ent.is_file(follow_symlinks=False) and ent.name.lower().endswith(".cfg"):
                    gp = parse_autoconfig_gamepad(Path(ent.path), ac_root)
                    if gp is None:
                        continue
                    key = gp.display_name.casefold()
                    if key in seen_names:
                        continue
                    seen_names.add(key)
                    found.append(gp)
            except OSError:
                continue

    # 1. Always scan root-level .cfg files first
    _collect_from_folder(ac_root)

    # 2. Scan driver subfolders in priority order (xinput > sdl2 > dinput on Windows, etc.)
    try:
        subdirs = {
            e.name.lower(): Path(e.path)
            for e in os.scandir(ac_root)
            if e.is_dir(follow_symlinks=False)
        }
    except OSError:
        subdirs = {}

    matched_any_driver = False
    for drv in allowed_drivers:
        sub = subdirs.get(drv)
        if sub is not None:
            matched_any_driver = True
            _collect_from_folder(sub)

    # Fallback: if the user only has custom/unrecognized subfolders (none of allowed_drivers), scan them too
    if not matched_any_driver:
        for name in sorted(subdirs):
            _collect_from_folder(subdirs[name])

    found.sort(key=lambda g: g.display_name.casefold())
    return found
