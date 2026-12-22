"""Steam-Input style interactive SVG controller widget with non-crossing callouts for buttons, D-Pad, and sticks."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QByteArray, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QMenu,
    QSizePolicy,
    QWidget,
)

from ..config import PROJECT_ROOT

from ..controller_profiles import (
    CONTROLLER_PROFILES,
    ControllerProfile,
    DPAD_SUFFIXES,
    EXTRA_RETROPAD_TARGETS,
    LEFT_STICK_AXES,
    PHYSICAL_GAMEPADS,
    PhysicalGamepad,
    RIGHT_STICK_AXES,
    default_emulated_label_for_suffix,
    format_short_target,
    format_target_button_name,
)
from ..i18n import tr

_CANVAS_W = 960.0
_CANVAS_H = 448.0
_HEADER_H = 26.0

_SVG_PS_CLASSIC = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 440 320">
  <defs>
    <linearGradient id="body" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#3c4252"/>
      <stop offset="100%" stop-color="#252934"/>
    </linearGradient>
    <linearGradient id="sh" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#4c5368"/>
      <stop offset="100%" stop-color="#303545"/>
    </linearGradient>
  </defs>
  <!-- L2 / R2 & L1 / R1 -->
  <rect x="68" y="18" width="66" height="20" rx="9" fill="url(#sh)" stroke="#626b84" stroke-width="1.5"/>
  <rect x="306" y="18" width="66" height="20" rx="9" fill="url(#sh)" stroke="#626b84" stroke-width="1.5"/>
  <rect x="58" y="42" width="84" height="22" rx="10" fill="url(#sh)" stroke="#707a96" stroke-width="1.5"/>
  <rect x="298" y="42" width="84" height="22" rx="10" fill="url(#sh)" stroke="#707a96" stroke-width="1.5"/>
  <!-- Authentic original PlayStation Classic digital body (no sticks) -->
  <path d="M 94 64 C 52 64 30 96 26 146 L 18 242 C 16 278 44 302 74 298 C 102 294 114 268 128 228 L 148 200 L 292 200 L 312 228 C 326 268 338 294 366 298 C 396 302 424 278 422 242 L 414 146 C 410 96 388 64 346 64 Z"
        fill="url(#body)" stroke="#6b748f" stroke-width="2.2"/>
  <circle cx="96" cy="142" r="42" fill="#1e222c" stroke="#4c546a" stroke-width="1.4"/>
  <circle cx="344" cy="142" r="42" fill="#1e222c" stroke="#4c546a" stroke-width="1.4"/>
  <!-- D-Pad -->
  <rect x="85" y="110" width="22" height="64" rx="5" fill="#2c3140" stroke="#5c657e" stroke-width="1.2"/>
  <rect x="64" y="131" width="64" height="22" rx="5" fill="#2c3140" stroke="#5c657e" stroke-width="1.2"/>
  <circle cx="96" cy="142" r="7" fill="#232734"/>
  <!-- Select & Start -->
  <rect x="174" y="146" width="32" height="14" rx="6" fill="#2d3240" stroke="#66708a" stroke-width="1.3"/>
  <rect x="234" y="146" width="32" height="14" rx="6" fill="#2d3240" stroke="#66708a" stroke-width="1.3"/>
</svg>"""

_SVG_PLAYSTATION = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 440 320">
  <defs>
    <linearGradient id="body" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#3c4252"/>
      <stop offset="100%" stop-color="#252934"/>
    </linearGradient>
    <linearGradient id="sh" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#4c5368"/>
      <stop offset="100%" stop-color="#303545"/>
    </linearGradient>
  </defs>
  <rect x="68" y="18" width="66" height="20" rx="9" fill="url(#sh)" stroke="#626b84" stroke-width="1.5"/>
  <rect x="306" y="18" width="66" height="20" rx="9" fill="url(#sh)" stroke="#626b84" stroke-width="1.5"/>
  <rect x="58" y="42" width="84" height="22" rx="10" fill="url(#sh)" stroke="#707a96" stroke-width="1.5"/>
  <rect x="298" y="42" width="84" height="22" rx="10" fill="url(#sh)" stroke="#707a96" stroke-width="1.5"/>
  <path d="M 94 64 C 52 64 30 96 26 146 L 18 242 C 16 278 44 302 74 298 C 102 294 114 268 128 232 L 146 210 L 294 210 L 312 232 C 326 268 338 294 366 298 C 396 302 424 278 422 242 L 414 146 C 410 96 388 64 346 64 Z"
        fill="url(#body)" stroke="#6b748f" stroke-width="2.2"/>
  <circle cx="96" cy="142" r="42" fill="#1e222c" stroke="#4c546a" stroke-width="1.4"/>
  <circle cx="344" cy="142" r="42" fill="#1e222c" stroke="#4c546a" stroke-width="1.4"/>
  <rect x="85" y="110" width="22" height="64" rx="5" fill="#2c3140" stroke="#5c657e" stroke-width="1.2"/>
  <rect x="64" y="131" width="64" height="22" rx="5" fill="#2c3140" stroke="#5c657e" stroke-width="1.2"/>
  <circle cx="96" cy="142" r="7" fill="#232734"/>
  <rect x="174" y="132" width="32" height="14" rx="6" fill="#2d3240" stroke="#66708a" stroke-width="1.3"/>
  <rect x="234" y="132" width="32" height="14" rx="6" fill="#2d3240" stroke="#66708a" stroke-width="1.3"/>
  <circle cx="158" cy="206" r="28" fill="#1b1e27" stroke="#5c657e" stroke-width="1.6"/>
  <circle cx="158" cy="206" r="20" fill="#2f3545" stroke="#707a96" stroke-width="1.4"/>
  <circle cx="282" cy="206" r="28" fill="#1b1e27" stroke="#5c657e" stroke-width="1.6"/>
  <circle cx="282" cy="206" r="20" fill="#2f3545" stroke="#707a96" stroke-width="1.4"/>
</svg>"""

_SVG_SWITCH = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 440 320">
  <defs>
    <linearGradient id="body" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#3c4252"/>
      <stop offset="100%" stop-color="#232732"/>
    </linearGradient>
    <linearGradient id="sh" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#4e566b"/>
      <stop offset="100%" stop-color="#303545"/>
    </linearGradient>
  </defs>
  <rect x="66" y="18" width="68" height="20" rx="9" fill="url(#sh)" stroke="#626b84" stroke-width="1.5"/>
  <rect x="306" y="18" width="68" height="20" rx="9" fill="url(#sh)" stroke="#626b84" stroke-width="1.5"/>
  <rect x="54" y="42" width="88" height="22" rx="10" fill="url(#sh)" stroke="#707a96" stroke-width="1.5"/>
  <rect x="298" y="42" width="88" height="22" rx="10" fill="url(#sh)" stroke="#707a96" stroke-width="1.5"/>
  <path d="M 92 64 C 48 64 26 98 24 148 L 20 236 C 18 274 46 296 78 290 C 106 284 118 258 134 224 L 154 206 L 286 206 L 306 224 C 322 258 334 284 362 290 C 394 296 422 274 420 236 L 416 148 C 414 98 392 64 348 64 Z"
        fill="url(#body)" stroke="#6b748f" stroke-width="2.2"/>
  <circle cx="102" cy="128" r="27" fill="#1b1e27" stroke="#5c657e" stroke-width="1.6"/>
  <circle cx="102" cy="128" r="19" fill="#2f3545" stroke="#707a96" stroke-width="1.4"/>
  <rect x="148" y="176" width="18" height="54" rx="4" fill="#2c3140" stroke="#5c657e" stroke-width="1.2"/>
  <rect x="130" y="194" width="54" height="18" rx="4" fill="#2c3140" stroke="#5c657e" stroke-width="1.2"/>
  <rect x="176" y="114" width="26" height="12" rx="6" fill="#2d3240" stroke="#66708a" stroke-width="1.3"/>
  <rect x="238" y="114" width="26" height="12" rx="6" fill="#2d3240" stroke="#66708a" stroke-width="1.3"/>
  <circle cx="338" cy="134" r="40" fill="#1e222c" stroke="#4c546a" stroke-width="1.4"/>
  <circle cx="282" cy="202" r="27" fill="#1b1e27" stroke="#5c657e" stroke-width="1.6"/>
  <circle cx="282" cy="202" r="19" fill="#2f3545" stroke="#707a96" stroke-width="1.4"/>
</svg>"""

_SVG_VITA = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 440 320">
  <defs>
    <linearGradient id="body" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#3c4252"/>
      <stop offset="100%" stop-color="#222630"/>
    </linearGradient>
    <linearGradient id="sh" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#4e566b"/>
      <stop offset="100%" stop-color="#303545"/>
    </linearGradient>
  </defs>
  <rect x="52" y="54" width="78" height="20" rx="9" fill="url(#sh)" stroke="#707a96" stroke-width="1.5"/>
  <rect x="310" y="54" width="78" height="20" rx="9" fill="url(#sh)" stroke="#707a96" stroke-width="1.5"/>
  <rect x="16" y="72" width="408" height="186" rx="84" fill="url(#body)" stroke="#6b748f" stroke-width="2.2"/>
  <rect x="132" y="96" width="176" height="110" rx="10" fill="#151820" stroke="#50586e" stroke-width="1.6"/>
  <rect x="64" y="106" width="18" height="54" rx="4" fill="#2c3140" stroke="#5c657e" stroke-width="1.2"/>
  <rect x="46" y="124" width="54" height="18" rx="4" fill="#2c3140" stroke="#5c657e" stroke-width="1.2"/>
  <circle cx="94" cy="204" r="20" fill="#1b1e27" stroke="#5c657e" stroke-width="1.4"/>
  <circle cx="94" cy="204" r="14" fill="#2f3545" stroke="#707a96" stroke-width="1.2"/>
  <circle cx="346" cy="204" r="20" fill="#1b1e27" stroke="#5c657e" stroke-width="1.4"/>
  <circle cx="346" cy="204" r="14" fill="#2f3545" stroke="#707a96" stroke-width="1.2"/>
  <rect x="164" y="224" width="34" height="13" rx="6" fill="#2d3240" stroke="#66708a" stroke-width="1.2"/>
  <rect x="242" y="224" width="34" height="13" rx="6" fill="#2d3240" stroke="#66708a" stroke-width="1.2"/>
</svg>"""

_SVG_BY_STYLE: dict[str, str] = {
    "ps_classic": _SVG_PS_CLASSIC,
    "playstation": _SVG_PLAYSTATION,
    "switch": _SVG_SWITCH,
    "xbox": _SVG_SWITCH,
    "generic": _SVG_PLAYSTATION,
    "vita": _SVG_VITA,
}


@dataclass(frozen=True, slots=True)
class _CalloutSpec:
    slot_id: str        # "btn_b", "btn_up", "stk_l_y-", "btn_l3", ...
    side: str           # "left" | "right" | "top_left" | "top_right" | "bottom_left" | "bottom_right"
    rect: QRectF
    anchor_x: float
    anchor_y: float
    hit_radius: float = 16.0
    route_under_y: float = 0.0  # optional waypoint Y to route cleanly around adjacent face buttons
    route_mode: str = "diag"    # "diag" | "hv" | "waypoints"
    waypoints: tuple[tuple[float, float], ...] = ()


_PNG_BY_STYLE: dict[str, Path] = {
    "playstation": PROJECT_ROOT / "assets" / "controllers" / "ds4.png",
    "dualsense": PROJECT_ROOT / "assets" / "controllers" / "dualsense.png",
    "switch": PROJECT_ROOT / "assets" / "controllers" / "switch_pro.png",
    "switch_joycon": PROJECT_ROOT / "assets" / "controllers" / "switch_joycon.png",
    "wiiu_pro": PROJECT_ROOT / "assets" / "controllers" / "wiiu_pro.png",
    "xbox": PROJECT_ROOT / "assets" / "controllers" / "xbox_series.png",
    "xbox_one": PROJECT_ROOT / "assets" / "controllers" / "xbox_one.png",
    "xbox_360": PROJECT_ROOT / "assets" / "controllers" / "xbox_360.png",
    "steam_deck": PROJECT_ROOT / "assets" / "controllers" / "steam_deck.png",
    "arcade_stick": PROJECT_ROOT / "assets" / "controllers" / "arcade_stick.png",
}

_RETRO_SVG_BY_STYLE: dict[str, Path] = {
    "ps_classic": PROJECT_ROOT / "assets" / "controllers" / "retro" / "ps1.svg",
    "dualshock2": PROJECT_ROOT / "assets" / "controllers" / "retro" / "ds2.svg",
    "dualshock3": PROJECT_ROOT / "assets" / "controllers" / "retro" / "ds3.svg",
    "n64": PROJECT_ROOT / "assets" / "controllers" / "retro" / "n64.svg",
    "gamecube": PROJECT_ROOT / "assets" / "controllers" / "retro" / "gamecube.svg",
    "snes": PROJECT_ROOT / "assets" / "controllers" / "retro" / "snes.svg",
    "nes": PROJECT_ROOT / "assets" / "controllers" / "retro" / "nes.svg",
    "genesis": PROJECT_ROOT / "assets" / "controllers" / "retro" / "genesis.svg",
    "genesis_3btn": PROJECT_ROOT / "assets" / "controllers" / "retro" / "genesis_3btn.svg",
    "saturn": PROJECT_ROOT / "assets" / "controllers" / "retro" / "saturn.svg",
    "dreamcast": PROJECT_ROOT / "assets" / "controllers" / "retro" / "dreamcast.svg",
    "8bitdo_m30": PROJECT_ROOT / "assets" / "controllers" / "retro" / "8bitdo_m30.svg",
    "8bitdo_pro2": PROJECT_ROOT / "assets" / "controllers" / "retro" / "8bitdo_pro2.svg",
    "pce": PROJECT_ROOT / "assets" / "controllers" / "retro" / "pce.svg",
    "neogeo": PROJECT_ROOT / "assets" / "controllers" / "retro" / "neogeo.svg",
    "atari2600": PROJECT_ROOT / "assets" / "controllers" / "retro" / "atari2600.svg",
    "densha": PROJECT_ROOT / "assets" / "controllers" / "retro" / "densha.svg",
    "guitar": PROJECT_ROOT / "assets" / "controllers" / "retro" / "guitar.svg",
    "drums": PROJECT_ROOT / "assets" / "controllers" / "retro" / "drums.svg",
}

_PROMPT_DIR: Path = PROJECT_ROOT / "assets" / "prompts"


def _prompt_svg_rel(style: str, slot_id: str) -> str:
    """Map (physical style, slot_id) to a relative SVG path inside assets/prompts/."""
    is_ps = style in ("ps_classic", "dualshock2", "dualshock3", "playstation", "dualsense", "vita")
    is_nintendo = style in ("switch", "switch_joycon", "wiiu_pro", "snes", "nes")
    is_xbox = style in ("xbox", "xbox_one", "xbox_360", "arcade_stick", "dreamcast")
    is_deck = style == "steam_deck"
    # Retro consoles with custom face labels show clear text labels
    if style in ("n64", "gamecube", "genesis", "genesis_3btn", "saturn", "8bitdo_m30", "pce", "neogeo", "atari2600", "densha", "guitar", "drums", "generic"):
        _dir_icons = {
            "group_dpad": "shared/dpad.svg",
            "btn_up": "shared/dpad_up.svg",
            "btn_down": "shared/dpad_down.svg",
            "btn_left": "shared/dpad_left.svg",
            "btn_right": "shared/dpad_right.svg",
            "group_lstick": "shared/lstick.svg",
            "group_rstick": "shared/rstick.svg",
            "btn_l3": "shared/lstick_click.svg",
            "btn_r3": "shared/rstick_click.svg",
            "stk_l_y-": "shared/lstick_up.svg",
            "stk_l_y+": "shared/lstick_down.svg",
            "stk_l_x-": "shared/lstick_left.svg",
            "stk_l_x+": "shared/lstick_right.svg",
            "stk_r_y-": "shared/rstick_up.svg",
            "stk_r_y+": "shared/rstick_down.svg",
            "stk_r_x-": "shared/rstick_left.svg",
            "stk_r_x+": "shared/rstick_right.svg",
        }
        return _dir_icons.get(slot_id, "")

    if slot_id == "btn_b":
        if is_ps:
            return "ps/cross.svg"
        if is_nintendo:
            return "shared/b.svg"
        return "shared/a_color.svg"
    if slot_id == "btn_a":
        if is_ps:
            return "ps/circle.svg"
        if is_nintendo:
            return "shared/a.svg"
        return "shared/b_color.svg"
    if slot_id == "btn_y":
        if is_ps:
            return "ps/square.svg"
        if is_nintendo:
            return "shared/y.svg"
        return "shared/x_color.svg"
    if slot_id == "btn_x":
        if is_ps:
            return "ps/triangle.svg"
        if is_nintendo:
            return "shared/x.svg"
        return "shared/y_color.svg"

    if slot_id == "btn_l":
        if is_nintendo:
            return "nintendo/l.svg"
        if is_xbox:
            return "shared/lb.svg"
        return "shared/l1.svg"
    if slot_id == "btn_r":
        if is_nintendo:
            return "nintendo/r.svg"
        if is_xbox:
            return "shared/rb.svg"
        return "shared/r1.svg"
    if slot_id == "btn_l2":
        if is_nintendo:
            return "nintendo/zl.svg"
        if is_xbox:
            return "shared/lt.svg"
        return "shared/l2.svg"
    if slot_id == "btn_r2":
        if is_nintendo:
            return "nintendo/zr.svg"
        if is_xbox:
            return "shared/rt.svg"
        return "shared/r2.svg"

    if slot_id == "btn_select":
        if style == "dualsense":
            return "ps/create.svg"
        if style == "playstation":
            return "ps/share.svg"
        if style in ("ps_classic", "dualshock2", "dualshock3", "vita"):
            return "ps/select.svg"
        if style in ("switch", "switch_joycon", "wiiu_pro"):
            return "nintendo/minus.svg"
        if style in ("xbox_360", "arcade_stick"):
            return "shared/back.svg"
        if is_xbox or is_deck:
            return "xbox/view.svg"
        return "shared/select.svg"
    if slot_id == "btn_start":
        if style == "dualsense":
            return "ps/ps5_options.svg"
        if style == "playstation":
            return "ps/options.svg"
        if style in ("ps_classic", "dualshock2", "dualshock3", "vita"):
            return "ps/start.svg"
        if style in ("switch", "switch_joycon", "wiiu_pro"):
            return "nintendo/plus.svg"
        if style in ("xbox_360", "arcade_stick"):
            return "shared/start.svg"
        if is_xbox or is_deck:
            return "xbox/menu.svg"
        return "shared/start.svg"

    if slot_id == "group_dpad":
        if style == "switch_joycon":
            return "nintendo/joycon_dpad.svg"
        return "ps/dpad.svg" if is_ps else "shared/dpad.svg"
    if slot_id == "btn_up":
        if style == "switch_joycon":
            return "nintendo/joycon_dpad_up.svg"
        return "ps/dpad_up.svg" if is_ps else "shared/dpad_up.svg"
    if slot_id == "btn_down":
        if style == "switch_joycon":
            return "nintendo/joycon_dpad_down.svg"
        return "ps/dpad_down.svg" if is_ps else "shared/dpad_down.svg"
    if slot_id == "btn_left":
        if style == "switch_joycon":
            return "nintendo/joycon_dpad_left.svg"
        return "ps/dpad_left.svg" if is_ps else "shared/dpad_left.svg"
    if slot_id == "btn_right":
        if style == "switch_joycon":
            return "nintendo/joycon_dpad_right.svg"
        return "ps/dpad_right.svg" if is_ps else "shared/dpad_right.svg"

    if slot_id == "group_lstick":
        return "shared/lstick.svg"
    if slot_id == "group_rstick":
        return "shared/rstick.svg"
    if slot_id == "btn_l3":
        return "shared/l3.svg" if (is_ps or is_deck) else "shared/lstick_click.svg"
    if slot_id == "btn_r3":
        return "shared/r3.svg" if (is_ps or is_deck) else "shared/rstick_click.svg"
    if slot_id == "stk_l_y-":
        return "shared/lstick_up.svg"
    if slot_id == "stk_l_y+":
        return "shared/lstick_down.svg"
    if slot_id == "stk_l_x-":
        return "shared/lstick_left.svg"
    if slot_id == "stk_l_x+":
        return "shared/lstick_right.svg"
    if slot_id == "stk_r_y-":
        return "shared/rstick_up.svg"
    if slot_id == "stk_r_y+":
        return "shared/rstick_down.svg"
    if slot_id == "stk_r_x-":
        return "shared/rstick_left.svg"
    if slot_id == "stk_r_x+":
        return "shared/rstick_right.svg"
    return ""


_PNG_NORMALIZED_ANCHORS: dict[str, dict[str, tuple[float, float, float]]] = {
    "playstation": {
        "btn_l2": (0.20, 0.08, 18),
        "btn_l": (0.20, 0.14, 20),
        "btn_select": (0.30, 0.34, 14),
        "group_dpad": (0.20, 0.51, 30),
        "group_lstick": (0.35, 0.72, 26),
        "btn_r2": (0.80, 0.08, 18),
        "btn_r": (0.80, 0.14, 20),
        "btn_start": (0.70, 0.34, 14),
        "btn_x": (0.80, 0.39, 17),
        "btn_a": (0.87, 0.51, 17),
        "btn_b": (0.80, 0.63, 17),
        "btn_y": (0.73, 0.51, 17),
        "group_rstick": (0.65, 0.72, 26),
    },
    "dualsense": {
        "btn_l2": (0.19, 0.09, 18),
        "btn_l": (0.19, 0.15, 20),
        "btn_select": (0.255, 0.34, 14),
        "group_dpad": (0.175, 0.50, 30),
        "group_lstick": (0.34, 0.72, 26),
        "btn_r2": (0.81, 0.09, 18),
        "btn_r": (0.81, 0.15, 20),
        "btn_start": (0.745, 0.34, 14),
        "btn_x": (0.825, 0.39, 17),
        "btn_a": (0.895, 0.50, 17),
        "btn_b": (0.825, 0.615, 17),
        "btn_y": (0.755, 0.50, 17),
        "group_rstick": (0.66, 0.72, 26),
    },
    "switch": {
        "btn_l2": (0.23, 0.04, 18),
        "btn_l": (0.23, 0.09, 20),
        "btn_select": (0.37, 0.22, 14),
        "group_lstick": (0.24, 0.33, 28),
        "group_dpad": (0.34, 0.52, 26),
        "btn_r2": (0.77, 0.04, 18),
        "btn_r": (0.77, 0.09, 20),
        "btn_start": (0.63, 0.22, 14),
        "btn_x": (0.77, 0.23, 16),
        "btn_a": (0.85, 0.33, 16),
        "btn_b": (0.77, 0.425, 16),
        "btn_y": (0.69, 0.33, 16),
        "group_rstick": (0.64, 0.52, 26),
    },
    "switch_joycon": {
        "btn_l2": (0.25, 0.03, 18),
        "btn_l": (0.25, 0.06, 20),
        "btn_select": (0.318, 0.145, 12),
        "group_lstick": (0.245, 0.285, 17),
        "group_dpad": (0.245, 0.57, 20),
        "btn_r2": (0.75, 0.03, 18),
        "btn_r": (0.75, 0.06, 20),
        "btn_start": (0.682, 0.145, 12),
        "btn_x": (0.755, 0.215, 13),
        "btn_a": (0.805, 0.285, 13),
        "btn_b": (0.755, 0.355, 13),
        "btn_y": (0.70, 0.285, 13),
        "group_rstick": (0.752, 0.555, 17),
    },
    "wiiu_pro": {
        "btn_l2": (0.26, 0.08, 16),
        "btn_l": (0.26, 0.135, 16),
        "btn_select": (0.438, 0.35, 12),
        "group_lstick": (0.242, 0.245, 18),
        "group_dpad": (0.345, 0.455, 18),
        "btn_r2": (0.74, 0.08, 16),
        "btn_r": (0.74, 0.135, 16),
        "btn_start": (0.562, 0.35, 12),
        "group_rstick": (0.758, 0.245, 18),
        "btn_x": (0.655, 0.38, 13),
        "btn_a": (0.718, 0.455, 13),
        "btn_b": (0.655, 0.53, 13),
        "btn_y": (0.592, 0.455, 13),
    },
    "xbox": {
        "btn_l2": (0.23, 0.08, 18),
        "btn_l": (0.23, 0.13, 20),
        "btn_select": (0.42, 0.44, 14),
        "group_lstick": (0.23, 0.44, 28),
        "group_dpad": (0.36, 0.69, 26),
        "btn_r2": (0.77, 0.08, 18),
        "btn_r": (0.77, 0.13, 20),
        "btn_start": (0.58, 0.44, 14),
        "btn_x": (0.765, 0.33, 16),
        "btn_a": (0.835, 0.43, 16),
        "btn_b": (0.765, 0.535, 16),
        "btn_y": (0.695, 0.43, 16),
        "group_rstick": (0.64, 0.68, 26),
    },
    "xbox_one": {
        "btn_l2": (0.22, 0.09, 18),
        "btn_l": (0.22, 0.16, 20),
        "btn_select": (0.42, 0.51, 14),
        "group_lstick": (0.225, 0.47, 26),
        "group_dpad": (0.36, 0.74, 26),
        "btn_r2": (0.78, 0.09, 18),
        "btn_r": (0.78, 0.16, 20),
        "btn_start": (0.58, 0.51, 14),
        "btn_x": (0.79, 0.40, 16),
        "btn_a": (0.86, 0.50, 16),
        "btn_b": (0.785, 0.60, 16),
        "btn_y": (0.71, 0.50, 16),
        "group_rstick": (0.64, 0.73, 26),
    },
    "xbox_360": {
        "btn_l2": (0.21, 0.08, 18),
        "btn_l": (0.21, 0.16, 20),
        "btn_select": (0.39, 0.50, 14),
        "group_lstick": (0.20, 0.49, 28),
        "group_dpad": (0.34, 0.73, 26),
        "btn_r2": (0.79, 0.08, 18),
        "btn_r": (0.79, 0.16, 20),
        "btn_start": (0.61, 0.50, 14),
        "btn_x": (0.81, 0.39, 16),
        "btn_a": (0.89, 0.49, 16),
        "btn_b": (0.805, 0.59, 16),
        "btn_y": (0.725, 0.49, 16),
        "group_rstick": (0.64, 0.72, 26),
    },
    "steam_deck": {
        "btn_l2": (0.115, 0.06, 16),
        "btn_l": (0.115, 0.10, 16),
        "btn_select": (0.185, 0.26, 12),
        "group_dpad": (0.135, 0.39, 14),
        "group_lstick": (0.22, 0.41, 14),
        "btn_r2": (0.885, 0.08, 16),
        "btn_r": (0.885, 0.12, 16),
        "btn_start": (0.815, 0.26, 12),
        "btn_x": (0.865, 0.345, 8),
        "btn_a": (0.895, 0.395, 8),
        "btn_b": (0.865, 0.445, 8),
        "btn_y": (0.835, 0.395, 8),
        "group_rstick": (0.78, 0.41, 14),
    },
    "arcade_stick": {
        "btn_l2": (0.90, 0.62, 22),
        "btn_l": (0.94, 0.25, 22),
        "btn_select": (0.36, 0.92, 14),
        "group_dpad": (0.17, 0.49, 44),
        "group_lstick": (0.17, 0.49, 44),
        "btn_r2": (0.74, 0.62, 22),
        "btn_r": (0.78, 0.25, 22),
        "btn_start": (0.64, 0.92, 14),
        "btn_x": (0.605, 0.25, 22),
        "btn_a": (0.58, 0.62, 22),
        "btn_b": (0.43, 0.74, 22),
        "btn_y": (0.46, 0.37, 22),
        "group_rstick": (0.74, 0.62, 22),
    },
    "ps_classic": {
        "btn_l2": (0.20, 0.07, 16),
        "btn_l": (0.20, 0.21, 18),
        "btn_select": (0.425, 0.54, 14),
        "group_dpad": (0.195, 0.46, 28),
        "group_lstick": (0.35, 0.68, 24),
        "btn_r2": (0.80, 0.07, 16),
        "btn_r": (0.80, 0.21, 18),
        "btn_start": (0.575, 0.54, 14),
        "btn_x": (0.795, 0.345, 16),
        "btn_a": (0.885, 0.46, 16),
        "btn_b": (0.795, 0.575, 16),
        "btn_y": (0.705, 0.46, 16),
        "group_rstick": (0.65, 0.68, 24),
    },
    "dualshock2": {
        "btn_l2": (0.20, 0.07, 16),
        "btn_l": (0.20, 0.16, 18),
        "btn_select": (0.425, 0.50, 14),
        "group_dpad": (0.195, 0.46, 28),
        "group_lstick": (0.36, 0.66, 25),
        "btn_r2": (0.80, 0.07, 16),
        "btn_r": (0.80, 0.16, 18),
        "btn_start": (0.575, 0.50, 14),
        "btn_x": (0.80, 0.37, 16),
        "btn_a": (0.87, 0.475, 16),
        "btn_b": (0.80, 0.585, 16),
        "btn_y": (0.725, 0.475, 16),
        "group_rstick": (0.64, 0.66, 25),
    },
    "dualshock3": {
        "btn_l2": (0.20, 0.07, 16),
        "btn_l": (0.20, 0.16, 18),
        "btn_select": (0.425, 0.50, 14),
        "group_dpad": (0.195, 0.46, 28),
        "group_lstick": (0.36, 0.66, 25),
        "btn_r2": (0.80, 0.07, 16),
        "btn_r": (0.80, 0.16, 18),
        "btn_start": (0.575, 0.50, 14),
        "btn_x": (0.80, 0.37, 16),
        "btn_a": (0.87, 0.475, 16),
        "btn_b": (0.80, 0.585, 16),
        "btn_y": (0.725, 0.475, 16),
        "group_rstick": (0.64, 0.66, 25),
    },
    "n64": {
        "btn_l2": (0.555, 0.68, 15),
        "btn_l": (0.24, 0.10, 18),
        "btn_select": (0.785, 0.27, 13),
        "group_dpad": (0.20, 0.34, 24),
        "group_lstick": (0.50, 0.54, 20),
        "btn_r2": (0.905, 0.27, 13),
        "btn_r": (0.76, 0.10, 18),
        "btn_start": (0.50, 0.35, 15),
        "btn_x": (0.845, 0.21, 13),
        "btn_a": (0.845, 0.325, 13),
        "btn_b": (0.77, 0.405, 16),
        "btn_y": (0.70, 0.335, 16),
        "group_rstick": (0.845, 0.27, 22),
    },
    "gamecube": {
        "btn_l2": (0.19, 0.08, 18),
        "btn_l": (0.19, 0.08, 18),
        "btn_select": (0.88, 0.14, 14),
        "group_lstick": (0.20, 0.39, 28),
        "group_dpad": (0.345, 0.68, 24),
        "btn_r2": (0.81, 0.08, 18),
        "btn_r": (0.88, 0.14, 16),
        "btn_start": (0.50, 0.44, 13),
        "btn_x": (0.78, 0.245, 14),
        "btn_a": (0.91, 0.34, 14),
        "btn_b": (0.81, 0.37, 20),
        "btn_y": (0.69, 0.45, 14),
        "group_rstick": (0.66, 0.68, 24),
    },
    "snes": {
        "btn_l2": (0.22, 0.06, 16),
        "btn_l": (0.22, 0.06, 18),
        "btn_select": (0.41, 0.62, 14),
        "group_dpad": (0.21, 0.52, 28),
        "group_lstick": (0.21, 0.52, 28),
        "btn_r2": (0.78, 0.06, 16),
        "btn_r": (0.78, 0.06, 18),
        "btn_start": (0.53, 0.62, 14),
        "btn_x": (0.78, 0.34, 16),
        "btn_a": (0.885, 0.50, 16),
        "btn_b": (0.78, 0.66, 16),
        "btn_y": (0.675, 0.50, 16),
        "group_rstick": (0.78, 0.50, 24),
    },
    "nes": {
        "btn_l2": (0.20, 0.12, 14),
        "btn_l": (0.20, 0.12, 14),
        "btn_select": (0.415, 0.72, 15),
        "group_dpad": (0.18, 0.58, 28),
        "group_lstick": (0.18, 0.58, 28),
        "btn_r2": (0.80, 0.12, 14),
        "btn_r": (0.80, 0.12, 14),
        "btn_start": (0.545, 0.72, 15),
        "btn_x": (0.70, 0.72, 16),
        "btn_a": (0.84, 0.72, 16),
        "btn_b": (0.70, 0.72, 16),
        "btn_y": (0.70, 0.72, 16),
        "group_rstick": (0.80, 0.72, 20),
    },
    "genesis": {
        "btn_l2": (0.67, 0.44, 15),
        "btn_l": (0.665, 0.46, 15),
        "btn_select": (0.74, 0.14, 14),
        "group_dpad": (0.22, 0.54, 30),
        "group_lstick": (0.22, 0.54, 30),
        "btn_r2": (0.86, 0.34, 15),
        "btn_r": (0.855, 0.35, 15),
        "btn_start": (0.49, 0.48, 15),
        "btn_x": (0.76, 0.40, 15),
        "btn_a": (0.91, 0.56, 17),
        "btn_b": (0.795, 0.635, 17),
        "btn_y": (0.695, 0.705, 17),
        "group_rstick": (0.795, 0.635, 22),
    },
    "genesis_3btn": {
        "btn_l2": (0.67, 0.44, 15),
        "btn_l": (0.665, 0.46, 15),
        "btn_select": (0.86, 0.12, 14),
        "group_dpad": (0.226, 0.524, 30),
        "group_lstick": (0.226, 0.524, 30),
        "btn_r2": (0.86, 0.34, 15),
        "btn_r": (0.855, 0.35, 15),
        "btn_start": (0.485, 0.487, 15),
        "btn_x": (0.76, 0.40, 15),
        "btn_a": (0.881, 0.468, 17),
        "btn_b": (0.772, 0.528, 17),
        "btn_y": (0.672, 0.633, 17),
        "group_rstick": (0.772, 0.528, 22),
    },
    "saturn": {
        "btn_l2": (0.22, 0.10, 18),
        "btn_l": (0.635, 0.40, 15),
        "btn_select": (0.50, 0.635, 14),
        "group_dpad": (0.23, 0.52, 30),
        "group_lstick": (0.23, 0.52, 30),
        "btn_r2": (0.78, 0.10, 18),
        "btn_r": (0.805, 0.275, 15),
        "btn_start": (0.50, 0.635, 14),
        "btn_x": (0.715, 0.33, 15),
        "btn_a": (0.875, 0.465, 16),
        "btn_b": (0.765, 0.535, 16),
        "btn_y": (0.665, 0.615, 16),
        "group_rstick": (0.765, 0.535, 22),
    },
    "dreamcast": {
        "btn_l2": (0.125, 0.12, 16),
        "btn_l": (0.125, 0.12, 16),
        "btn_select": (0.50, 0.32, 14),
        "group_lstick": (0.135, 0.365, 26),
        "group_dpad": (0.19, 0.55, 24),
        "btn_r2": (0.875, 0.12, 16),
        "btn_r": (0.875, 0.12, 16),
        "btn_start": (0.50, 0.72, 15),
        "btn_x": (0.83, 0.365, 13),
        "btn_a": (0.91, 0.435, 13),
        "btn_b": (0.83, 0.51, 13),
        "btn_y": (0.745, 0.435, 13),
        "group_rstick": (0.83, 0.51, 22),
    },
    "8bitdo_m30": {
        "btn_l2": (0.22, 0.10, 18),
        "btn_l": (0.635, 0.395, 15),
        "btn_select": (0.485, 0.66, 14),
        "group_dpad": (0.23, 0.52, 30),
        "group_lstick": (0.23, 0.52, 30),
        "btn_r2": (0.78, 0.10, 18),
        "btn_r": (0.805, 0.275, 15),
        "btn_start": (0.515, 0.44, 14),
        "btn_x": (0.715, 0.325, 15),
        "btn_a": (0.87, 0.46, 16),
        "btn_b": (0.76, 0.525, 16),
        "btn_y": (0.66, 0.605, 16),
        "group_rstick": (0.76, 0.525, 22),
    },
    "8bitdo_pro2": {
        "btn_l2": (0.22, 0.06, 18),
        "btn_l": (0.22, 0.17, 18),
        "btn_select": (0.45, 0.37, 13),
        "group_dpad": (0.22, 0.42, 28),
        "group_lstick": (0.36, 0.56, 25),
        "btn_r2": (0.78, 0.06, 18),
        "btn_r": (0.78, 0.17, 18),
        "btn_start": (0.55, 0.37, 13),
        "btn_x": (0.78, 0.32, 15),
        "btn_a": (0.86, 0.42, 15),
        "btn_b": (0.78, 0.52, 15),
        "btn_y": (0.70, 0.42, 15),
        "group_rstick": (0.64, 0.56, 25),
    },
    "pce": {
        "btn_l2": (0.20, 0.12, 14),
        "btn_l": (0.20, 0.12, 14),
        "btn_select": (0.455, 0.76, 14),
        "group_dpad": (0.155, 0.67, 28),
        "group_lstick": (0.155, 0.67, 28),
        "btn_r2": (0.80, 0.12, 14),
        "btn_r": (0.80, 0.12, 14),
        "btn_start": (0.565, 0.76, 14),
        "btn_x": (0.74, 0.76, 16),
        "btn_a": (0.86, 0.76, 16),
        "btn_b": (0.74, 0.76, 16),
        "btn_y": (0.74, 0.76, 16),
        "group_rstick": (0.80, 0.76, 20),
    },
    "neogeo": {
        "btn_l2": (0.20, 0.12, 14),
        "btn_l": (0.20, 0.12, 14),
        "btn_select": (0.51, 0.47, 14),
        "group_dpad": (0.25, 0.48, 30),
        "group_lstick": (0.25, 0.48, 30),
        "btn_r2": (0.80, 0.12, 14),
        "btn_r": (0.80, 0.12, 14),
        "btn_start": (0.55, 0.69, 14),
        "btn_x": (0.79, 0.25, 16),
        "btn_a": (0.855, 0.46, 16),
        "btn_b": (0.745, 0.61, 16),
        "btn_y": (0.68, 0.38, 16),
        "group_rstick": (0.75, 0.54, 22),
    },
    "atari2600": {
        "btn_l2": (0.27, 0.26, 16),
        "btn_l": (0.27, 0.26, 16),
        "btn_select": (0.50, 0.85, 14),
        "group_dpad": (0.50, 0.54, 42),
        "group_lstick": (0.50, 0.54, 42),
        "btn_r2": (0.27, 0.26, 16),
        "btn_r": (0.27, 0.26, 16),
        "btn_start": (0.50, 0.86, 14),
        "btn_x": (0.27, 0.26, 16),
        "btn_a": (0.27, 0.26, 16),
        "btn_b": (0.27, 0.26, 18),
        "btn_y": (0.27, 0.26, 16),
        "group_rstick": (0.50, 0.54, 22),
    },
    "densha": {
        "btn_l2": (0.33, 0.10, 14),
        "btn_l": (0.33, 0.10, 14),
        "btn_select": (0.443, 0.747, 14),
        "group_dpad": (0.357, 0.519, 30),
        "group_lstick": (0.183, 0.397, 26),
        "btn_r2": (0.67, 0.10, 14),
        "btn_r": (0.67, 0.10, 14),
        "btn_start": (0.557, 0.747, 14),
        "btn_y": (0.583, 0.456, 14),
        "btn_x": (0.670, 0.456, 14),
        "btn_b": (0.583, 0.581, 14),
        "btn_a": (0.670, 0.581, 14),
        "group_rstick": (0.817, 0.472, 26),
    },
    "guitar": {
        "btn_b": (0.193, 0.500, 14),
        "btn_a": (0.255, 0.500, 14),
        "btn_x": (0.316, 0.500, 14),
        "btn_y": (0.377, 0.500, 14),
        "btn_l": (0.438, 0.500, 14),
        "btn_r": (0.807, 0.350, 14),
        "btn_select": (0.673, 0.625, 12),
        "btn_start": (0.730, 0.625, 12),
        "btn_up": (0.655, 0.441, 10),
        "btn_down": (0.655, 0.509, 10),
        "group_dpad": (0.575, 0.612, 18),
        "group_lstick": (0.300, 0.500, 14),
        "group_rstick": (0.868, 0.612, 14),
    },
    "drums": {
        "btn_x": (0.346, 0.256, 20),
        "btn_r": (0.654, 0.256, 20),
        "btn_a": (0.225, 0.531, 28),
        "btn_y": (0.500, 0.431, 24),
        "btn_b": (0.775, 0.531, 28),
        "btn_l": (0.500, 0.862, 18),
        "btn_select": (0.441, 0.653, 12),
        "btn_start": (0.484, 0.653, 12),
        "group_dpad": (0.550, 0.656, 18),
        "group_lstick": (0.300, 0.500, 14),
        "group_rstick": (0.700, 0.500, 14),
    },
}

_PNG_CENTER_BOX = QRectF(252.0, 44.0, 456.0, 290.0)


def _fitted_pixmap_rect(pix: QPixmap, box: QRectF) -> QRectF:
    if pix.isNull() or pix.width() <= 0 or pix.height() <= 0:
        return box
    s = min(box.width() / pix.width(), box.height() / pix.height())
    w = pix.width() * s
    h = pix.height() * s
    return QRectF(box.x() + (box.width() - w) / 2.0, box.y() + (box.height() - h) / 2.0, w, h)


def _fitted_svg_rect(ren: QSvgRenderer, box: QRectF) -> QRectF:
    sz = ren.defaultSize()
    if sz.width() <= 0 or sz.height() <= 0:
        return box
    s = min(box.width() / sz.width(), box.height() / sz.height())
    w = sz.width() * s
    h = sz.height() * s
    return QRectF(box.x() + (box.width() - w) / 2.0, box.y() + (box.height() - h) / 2.0, w, h)


def _controller_anchors(
    svg_style: str,
    png_pix: QPixmap | None = None,
    asset_svg: QSvgRenderer | None = None,
) -> dict[str, tuple[float, float, float]]:
    """Return anchor (cx, cy, radius) in 920x394 canvas coords for PNG, retro SVG, or fallback SVG."""
    if png_pix is not None and not png_pix.isNull() and svg_style in _PNG_NORMALIZED_ANCHORS:
        r = _fitted_pixmap_rect(png_pix, _PNG_CENTER_BOX)
        return {
            slot: (r.x() + nx * r.width(), r.y() + ny * r.height(), rad)
            for slot, (nx, ny, rad) in _PNG_NORMALIZED_ANCHORS[svg_style].items()
        }
    if asset_svg is not None and asset_svg.isValid() and svg_style in _PNG_NORMALIZED_ANCHORS:
        r = _fitted_svg_rect(asset_svg, _PNG_CENTER_BOX)
        return {
            slot: (r.x() + nx * r.width(), r.y() + ny * r.height(), rad)
            for slot, (nx, ny, rad) in _PNG_NORMALIZED_ANCHORS[svg_style].items()
        }
    ox, oy = 260.0, 54.0
    if svg_style == "vita":
        return {
            "btn_l2": (ox + 91, oy + 46, 16),
            "btn_l": (ox + 91, oy + 64, 18),
            "btn_select": (ox + 181, oy + 230, 15),
            "group_dpad": (ox + 73, oy + 133, 28),
            "group_lstick": (ox + 94, oy + 204, 22),
            "btn_r2": (ox + 349, oy + 46, 16),
            "btn_r": (ox + 349, oy + 64, 18),
            "btn_start": (ox + 259, oy + 230, 15),
            "btn_x": (ox + 366, oy + 106, 16),
            "btn_a": (ox + 394, oy + 134, 16),
            "btn_b": (ox + 366, oy + 162, 16),
            "btn_y": (ox + 338, oy + 134, 16),
            "group_rstick": (ox + 346, oy + 204, 22),
        }
    if svg_style in ("switch", "xbox"):
        return {
            "btn_l2": (ox + 100, oy + 28, 18),
            "btn_l": (ox + 98, oy + 53, 20),
            "btn_select": (ox + 189, oy + 120, 15),
            "group_lstick": (ox + 102, oy + 128, 26),
            "group_dpad": (ox + 157, oy + 203, 26),
            "btn_r2": (ox + 340, oy + 28, 18),
            "btn_r": (ox + 342, oy + 53, 20),
            "btn_start": (ox + 251, oy + 120, 15),
            "btn_x": (ox + 338, oy + 104, 16),
            "btn_a": (ox + 368, oy + 134, 16),
            "btn_b": (ox + 338, oy + 164, 16),
            "btn_y": (ox + 308, oy + 134, 16),
            "group_rstick": (ox + 282, oy + 202, 25),
        }
    # ps_classic & playstation
    sel_y = oy + (153 if svg_style == "ps_classic" else 139)
    return {
        "btn_l2": (ox + 101, oy + 28, 18),
        "btn_l": (ox + 100, oy + 53, 20),
        "btn_select": (ox + 190, sel_y, 15),
        "group_dpad": (ox + 96, oy + 142, 30),
        "group_lstick": (ox + 158, oy + 206, 25),
        "btn_r2": (ox + 339, oy + 28, 18),
        "btn_r": (ox + 340, oy + 53, 20),
        "btn_start": (ox + 250, sel_y, 15),
        "btn_x": (ox + 344, oy + 112, 16),
        "btn_a": (ox + 374, oy + 142, 16),
        "btn_b": (ox + 344, oy + 172, 16),
        "btn_y": (ox + 314, oy + 142, 16),
        "group_rstick": (ox + 282, oy + 206, 25),
    }


def _column_y_layout(count: int) -> tuple[float, list[float]]:
    """Return (card_height, y_positions) for a vertical column of callout cards."""
    if count <= 0:
        return 34.0, []
    if count <= 6:
        card_h, gap = 36.0, 10.0
    elif count <= 8:
        card_h, gap = 34.0, 7.0
    elif count == 9:
        card_h, gap = 33.0, 5.5
    else:
        card_h, gap = 32.0, 4.5
    total_h = count * card_h + (count - 1) * gap
    top_y = max(14.0, (_CANVAS_H - total_h) / 2.0)
    return card_h, [top_y + i * (card_h + gap) for i in range(count)]


def _expand_directional_anchors(
    anchors: dict[str, tuple[float, float, float]],
) -> tuple[dict[str, tuple[float, float, float]], dict[str, float]]:
    """Derive true cardinal (Up/Down/Left/Right/Center) anchors proportional to each pad's stick/D-Pad size."""
    out = dict(anchors)
    dx, dy, dr = anchors["group_dpad"]
    d_off = max(8.0, min(19.0, dr * 0.62))
    out["btn_up"] = (dx, dy - d_off, 10.0)
    out["btn_left"] = (dx - d_off, dy, 10.0)
    out["btn_down"] = (dx, dy + d_off, 10.0)
    out["btn_right"] = (dx + d_off, dy, 10.0)

    lx, ly, lr = anchors["group_lstick"]
    l_off = max(8.0, min(18.0, lr * 0.64))
    out["stk_l_y-"] = (lx, ly - l_off, 9.0)
    out["stk_l_x-"] = (lx - l_off, ly, 9.0)
    out["btn_l3"] = (lx, ly, 9.0)
    out["stk_l_y+"] = (lx, ly + l_off, 9.0)
    out["stk_l_x+"] = (lx + l_off, ly, 9.0)

    rx, ry, rr = anchors["group_rstick"]
    r_off = max(8.0, min(18.0, rr * 0.64))
    out["stk_r_y-"] = (rx, ry - r_off, 9.0)
    out["stk_r_x+"] = (rx + r_off, ry, 9.0)
    out["btn_r3"] = (rx, ry, 9.0)
    out["stk_r_y+"] = (rx, ry + r_off, 9.0)
    out["stk_r_x-"] = (rx - r_off, ry, 9.0)
    return out, {"d_off": d_off, "l_off": l_off, "r_off": r_off}


def _directional_waypoints(
    slot: str,
    side: str,
    rect: QRectF,
    anchors: dict[str, tuple[float, float, float]],
    radii: dict[str, float],
    *,
    lstick_below_dpad: bool,
    rstick_above_face: bool,
    dpad_ladder_below: bool = False,
) -> tuple[str, tuple[tuple[float, float], ...]]:
    """Compute crisp zero-crossing orthogonal waypoints to true cardinal points on D-Pad and sticks."""
    if slot not in _ORTHO_SLOTS:
        return "diag", ()
    cy = rect.center().y()
    ax, ay, _rad = anchors[slot]

    # --- D-Pad ---
    if slot in ("btn_up", "btn_left", "btn_down", "btn_right"):
        dx, dy, _dr = anchors["group_dpad"]
        d_off = radii["d_off"]
        if slot == "btn_up":
            if cy > ay + 4.0:
                lane_x = (dx - d_off * 0.42) if dpad_ladder_below else (dx - d_off - 7.0)
                return "waypoints", ((lane_x, cy), (lane_x, ay))
            return "hv", ()
        if slot == "btn_left":
            return "hv", ()
        if slot == "btn_down":
            if cy < dy + 2.0:
                lane_x = dx - d_off - 7.0
                return "waypoints", ((lane_x, cy), (lane_x, ay))
            if cy > ay + 4.0:
                lane_x = dx + d_off * 0.32
                return "waypoints", ((lane_x, cy), (lane_x, ay))
            return "hv", ()
        return "hv", ()

    # --- Left Stick ---
    if slot in ("stk_l_y-", "stk_l_x-", "btn_l3", "stk_l_y+", "stk_l_x+"):
        lx, ly, _lr = anchors["group_lstick"]
        l_off = radii["l_off"]
        dx, dy, _dr = anchors["group_dpad"]
        d_off = radii["d_off"]
        stacked_above_dpad = (not lstick_below_dpad) and abs(lx - dx) < l_off + d_off + 4.0
        if slot == "stk_l_y-":
            if cy > ay + 4.0:
                lane_x = lx - l_off - 7.0
                return "waypoints", ((lane_x, cy), (lane_x, ay))
            return "hv", ()
        if slot == "stk_l_x-":
            return "hv", ()
        if slot == "btn_l3":
            lane_x = lx - l_off * 0.45
            return "waypoints", ((lane_x, cy), (lane_x, ly))
        if slot == "stk_l_y+":
            if stacked_above_dpad and cy > dy - d_off - 4.0:
                corridor_y = dy - d_off - 7.0
                left_x = min(lx - l_off, dx - d_off) - 16.0
                return "waypoints", ((left_x, cy), (left_x, corridor_y), (lx, corridor_y))
            return "hv", ()
        if slot == "stk_l_x+":
            if stacked_above_dpad and cy > dy - d_off - 4.0:
                corridor_y = dy - d_off - 3.0
                left_x = min(lx - l_off, dx - d_off) - 10.0
                return "waypoints", ((left_x, cy), (left_x, corridor_y), (ax, corridor_y))
            return "hv", ()

    # --- Right Stick ---
    if slot in ("stk_r_y-", "stk_r_x+", "btn_r3", "stk_r_y+", "stk_r_x-"):
        rx, ry, _rr = anchors["group_rstick"]
        r_off = radii["r_off"]
        if slot == "stk_r_y-":
            if cy > ay + 4.0:
                lane_x = rx + r_off + 5.0
                return "waypoints", ((lane_x, cy), (lane_x, ay))
            return "hv", ()
        if slot == "stk_r_x+":
            return "hv", ()
        if slot == "btn_r3":
            lane_x = rx + r_off * 0.45
            return "waypoints", ((lane_x, cy), (lane_x, ry))
        if slot == "stk_r_y+":
            return "hv", ()
        if slot == "stk_r_x-":
            return "hv", ()

    return "hv", ()


_ORTHO_SLOTS: frozenset[str] = frozenset(
    {
        "btn_up",
        "btn_left",
        "btn_down",
        "btn_right",
        "stk_l_y-",
        "stk_l_x-",
        "btn_l3",
        "stk_l_y+",
        "stk_l_x+",
        "stk_r_y-",
        "stk_r_x+",
        "btn_r3",
        "stk_r_y+",
        "stk_r_x-",
    }
)


def _build_non_crossing_callouts(
    physical: PhysicalGamepad,
    png_pix: QPixmap | None = None,
    asset_svg: QSvgRenderer | None = None,
) -> list[_CalloutSpec]:
    """Build callout specs with expanded D-Pad and analog stick directions and zero crossing lines."""
    style = physical.svg_style
    base_anchors = _controller_anchors(style, png_pix, asset_svg)
    lstick_below_dpad = base_anchors["group_lstick"][1] >= base_anchors["group_dpad"][1]
    rstick_above_face = style == "wiiu_pro"
    dpad_ladder_below = physical.has_sticks and not lstick_below_dpad
    anchors, radii = _expand_directional_anchors(base_anchors)
    if style == "guitar":
        anchors["btn_up"] = base_anchors["btn_up"]
        anchors["btn_down"] = base_anchors["btn_down"]
        anchors["stk_r_x+"] = base_anchors["group_rstick"]
    specs: list[_CalloutSpec] = []

    dpad_slots = (
        ["btn_left", "btn_up", "btn_down", "btn_right"]
        if dpad_ladder_below
        else ["btn_up", "btn_left", "btn_down", "btn_right"]
    )
    lstick_slots = ["stk_l_y-", "stk_l_x-"]
    if physical.has_l3_r3:
        lstick_slots.append("btn_l3")
    lstick_slots.extend(["stk_l_y+", "stk_l_x+"])

    rstick_slots = ["stk_r_y-", "stk_r_x+"]
    if physical.has_l3_r3:
        rstick_slots.append("btn_r3")
    rstick_slots.extend(["stk_r_y+", "stk_r_x-"])

    # Left column: ordered top-to-bottom by real anchor Y
    six_btn_right = style in ("genesis", "saturn", "8bitdo_m30")
    if style == "arcade_stick":
        left_slots = ["btn_y", *dpad_slots, "btn_b"]
    elif style == "atari2600":
        left_slots = ["btn_b", *dpad_slots]
    elif style == "n64":
        left_slots = ["btn_l", *dpad_slots, *lstick_slots]
    elif style == "densha":
        left_slots = ["btn_l", "stk_l_y-", "stk_l_y+", *dpad_slots]
    elif style == "guitar":
        left_slots = ["btn_b", "btn_a", "btn_x", "btn_y", "btn_l"]
    elif style == "drums":
        left_slots = ["btn_x", "btn_y", "btn_a", "btn_l"]
    else:
        left_slots: list[str] = []
        top_left_btns: list[str] = []
        if physical.has_l2_r2:
            top_left_btns.append("btn_l2")
        if physical.has_l_r and style != "gamecube" and not six_btn_right:
            top_left_btns.append("btn_l")
        top_left_btns.sort(key=lambda s: (anchors[s][1], anchors[s][0]))
        left_slots.extend(top_left_btns)
        if physical.has_sticks and not lstick_below_dpad:
            left_slots.extend(lstick_slots)
            left_slots.extend(dpad_slots)
        else:
            left_slots.extend(dpad_slots)
            if physical.has_sticks:
                left_slots.extend(lstick_slots)

    card_w = 222.0
    left_h, left_y = _column_y_layout(len(left_slots))
    if style == "atari2600":
        left_y = [y - 24.0 for y in left_y]
    for idx, slot in enumerate(left_slots):
        ax, ay, rad = anchors[slot]
        rect = QRectF(10.0, left_y[idx], card_w, left_h)
        rmode, wpts = _directional_waypoints(
            slot,
            "left",
            rect,
            anchors,
            radii,
            lstick_below_dpad=lstick_below_dpad,
            rstick_above_face=rstick_above_face,
            dpad_ladder_below=dpad_ladder_below,
        )
        if style == "arcade_stick" and slot == "btn_b":
            # Rise to btn_b.y before reaching btn_select's X so A never crosses D-Pad Right or Select
            rmode = "waypoints"
            wpts = ((anchors["group_dpad"][0] + radii["d_off"] + 18.0, rect.center().y()), (anchors["group_dpad"][0] + radii["d_off"] + 18.0, ay))
        elif style == "guitar":
            # Route above/below the headstock cleanly into each fret button
            rmode = "waypoints"
            if idx <= 1:
                lane_y = 142.0 + idx * 10.0
            else:
                lane_y = 232.0 + (idx - 2) * 12.0
            wpts = ((rect.right() + 14.0, lane_y), (ax, lane_y))
        specs.append(
            _CalloutSpec(
                slot,
                "left",
                rect,
                ax,
                ay,
                rad,
                route_mode=rmode,
                waypoints=wpts,
            )
        )

    # Right column
    use_west_route = style not in (
        "arcade_stick",
        "genesis",
        "genesis_3btn",
        "saturn",
        "8bitdo_m30",
        "n64",
        "gamecube",
        "neogeo",
        "nes",
        "pce",
        "atari2600",
        "densha",
        "guitar",
        "drums",
        "wiiu_pro",
    )
    if style == "atari2600":
        right_slots: list[str] = []
    elif style == "arcade_stick":
        right_slots = ["btn_x", "btn_l", "btn_r", "btn_l2", "btn_r2", "btn_a"]
    elif style == "genesis":
        right_slots = ["btn_select", "btn_l", "btn_x", "btn_r", "btn_a", "btn_b", "btn_y"]
    elif style in ("saturn", "8bitdo_m30"):
        right_slots = ["btn_r2", "btn_l", "btn_x", "btn_r", "btn_a", "btn_b", "btn_y"]
    elif style == "wiiu_pro":
        right_slots = ["btn_r2", "btn_r", *rstick_slots, "btn_a", "btn_x", "btn_b", "btn_y"]
    elif style == "n64":
        right_slots = ["btn_r", "btn_x", "btn_r2", "btn_a", "btn_select", "btn_b", "btn_y", "btn_l2"]
    elif style == "neogeo":
        right_slots = ["btn_x", "btn_a", "btn_b", "btn_y"]
    elif style in ("genesis_3btn", "nes", "pce"):
        right_slots = list(physical.face_buttons)
    elif style == "densha":
        right_slots = ["btn_r", "stk_r_y-", "stk_r_y+", "btn_x", "btn_y", "btn_a", "btn_b"]
    elif style == "guitar":
        right_slots = ["btn_r", "btn_up", "btn_down", "stk_r_x+", "btn_left", "btn_right"]
    elif style == "drums":
        right_slots = ["btn_r", "btn_b", "btn_up", "btn_left", "btn_down", "btn_right"]
    else:
        right_slots = []
        if physical.has_l2_r2:
            right_slots.append("btn_r2")
        if physical.has_l_r:
            right_slots.append("btn_r")
        face_list = list(physical.face_buttons)
        if not use_west_route:
            face_list.sort(key=lambda s: (anchors[s][1], -anchors[s][0]))
            right_slots.sort(key=lambda s: (anchors[s][1], -anchors[s][0]))
        right_slots.extend(face_list)
        if physical.has_sticks and physical.has_r_stick:
            right_slots.extend(rstick_slots)

    right_h, right_y = _column_y_layout(len(right_slots))
    south_y = anchors["btn_b"][1]
    for idx, slot in enumerate(right_slots):
        ax, ay, rad = anchors[slot]
        rect = QRectF(_CANVAS_W - card_w - 10.0, right_y[idx], card_w, right_h)
        route_y = (south_y + 11.0) if (slot == "btn_y" and use_west_route) else 0.0
        if style == "neogeo" and slot == "btn_y":
            route_y = south_y + 14.0
        if style == "n64" and slot == "btn_select":
            # Route C← cleanly underneath C↓ so it never crosses C↓, A, or B
            route_y = anchors["btn_a"][1] + 13.0
        elif style == "n64" and slot == "btn_y":
            # Route B cleanly underneath A (blue) so B and A never cross
            route_y = anchors["btn_b"][1] + 16.0
        rmode, wpts = _directional_waypoints(
            slot,
            "right",
            rect,
            anchors,
            radii,
            lstick_below_dpad=lstick_below_dpad,
            rstick_above_face=rstick_above_face,
            dpad_ladder_below=dpad_ladder_below,
        )
        if style == "switch" and slot == "btn_y":
            route_y = 0.0
            pass_x = anchors["btn_b"][0] - 18.0
            rmode = "waypoints"
            wpts = ((pass_x, rect.center().y()), (pass_x, ay))
        if style == "wiiu_pro" and slot in ("btn_x", "btn_a", "btn_b", "btn_y"):
            if slot == "btn_b":
                pass_x = anchors["btn_x"][0] - 14.0
                rmode = "waypoints"
                wpts = ((pass_x, rect.center().y()), (pass_x, ay))
            else:
                rmode = "hv"
                wpts = ()
        if style in ("genesis", "saturn", "8bitdo_m30") and slot in ("btn_l", "btn_x"):
            # Route X and Y cleanly over the top arc above Z so X, Y, Z, C, B, A read in natural order with 0 crossings
            z_y = anchors["btn_r"][1]
            over_y = z_y - (24.0 if slot == "btn_l" else 13.0)
            rmode = "waypoints"
            wpts = (
                (rect.left() - 18.0, rect.center().y()),
                (anchors["btn_r"][0] + 18.0, over_y),
                (ax, over_y),
            )
        if style == "guitar" and slot in ("btn_up", "btn_down", "stk_r_x+"):
            rmode, wpts = ("hv", ()) if slot == "stk_r_x+" else ("diag", ())
        specs.append(
            _CalloutSpec(
                slot,
                "right",
                rect,
                ax,
                ay,
                rad,
                route_under_y=route_y,
                route_mode=rmode,
                waypoints=wpts,
            )
        )

    # Center Select & Start: place at top above controller (or bottom when physical buttons are near the bottom edge)
    use_bottom_center = style in ("pce", "atari2600", "densha", "guitar", "drums", "vita", "dreamcast", "arcade_stick")
    center_y = (_CANVAS_H - 42.0) if use_bottom_center else 10.0
    side_prefix = "bottom" if use_bottom_center else "top"
    if physical.has_select and style not in ("genesis", "n64"):
        center_pair = sorted(("btn_select", "btn_start"), key=lambda s: anchors[s][0])
        b0, b1 = center_pair[0], center_pair[1]
        x0, y0, r0 = anchors[b0]
        x1, y1, r1 = anchors[b1]
        specs.append(
            _CalloutSpec(b0, f"{side_prefix}_left", QRectF(286.0, center_y, 182.0, 32.0), x0, y0, r0)
        )
        specs.append(
            _CalloutSpec(b1, f"{side_prefix}_right", QRectF(492.0, center_y, 182.0, 32.0), x1, y1, r1)
        )
    else:
        tx, ty, trad = anchors["btn_start"]
        specs.append(
            _CalloutSpec("btn_start", f"{side_prefix}_right", QRectF(389.0, center_y, 182.0, 32.0), tx, ty, trad)
        )
    return specs


class ControllerDiagramWidget(QWidget):
    """Interactive Steam-Input style SVG gamepad with zero-crossing callout boxes."""

    button_selected = pyqtSignal(str)                # slot_id
    button_remapped = pyqtSignal(str, str)           # suffix/axis, target id str ("" = default)
    analog_mode_changed = pyqtSignal(str)            # "0" | "1" | "2" | "3"

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._physical: PhysicalGamepad = PHYSICAL_GAMEPADS["xbox"]
        self._emulated: ControllerProfile = CONTROLLER_PROFILES["retropad"]
        self._player: int = 1
        self._overrides: dict[str, str] = {}
        self._analog_mode: str = "0"
        self._selected_slot: str = ""
        self._hovered_slot: str = ""
        self._svg_renderers: dict[str, QSvgRenderer] = {
            style: QSvgRenderer(QByteArray(svg.encode("utf-8")), self)
            for style, svg in _SVG_BY_STYLE.items()
        }
        self._png_pixmaps: dict[str, QPixmap] = {}
        for style, p_path in _PNG_BY_STYLE.items():
            if p_path.is_file():
                pm = QPixmap(str(p_path))
                if not pm.isNull():
                    self._png_pixmaps[style] = pm
        self._asset_svg_renderers: dict[str, QSvgRenderer] = {}
        for style, s_path in _RETRO_SVG_BY_STYLE.items():
            if s_path.is_file():
                ren = QSvgRenderer(str(s_path), self)
                if ren.isValid():
                    self._asset_svg_renderers[style] = ren
        self._prompt_renderers: dict[str, QSvgRenderer] = {}
        self._prompt_icons: dict[str, QIcon] = {}
        self._callouts: list[_CalloutSpec] = _build_non_crossing_callouts(
            self._physical,
            self._png_pixmaps.get(self._physical.svg_style),
            self._asset_svg_renderers.get(self._physical.svg_style),
        )

        self.setMouseTracking(True)
        self.setMinimumSize(560, 290)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_state(
        self,
        emulated_profile: ControllerProfile,
        player: int,
        overrides: dict[str, str],
        analog_mode: str = "0",
        selected_suffix: str = "",
        physical_gamepad: PhysicalGamepad | None = None,
    ) -> None:
        self._emulated = emulated_profile
        if physical_gamepad is not None:
            self._physical = physical_gamepad
        self._player = int(player)
        self._overrides = dict(overrides)
        self._analog_mode = str(analog_mode or "0")
        self._selected_slot = selected_suffix
        self._callouts = _build_non_crossing_callouts(
            self._physical,
            self._png_pixmaps.get(self._physical.svg_style),
            self._asset_svg_renderers.get(self._physical.svg_style),
        )
        self.update()

    def _transform_params(self) -> tuple[float, float, float]:
        w = max(1.0, float(self.width()))
        h = max(1.0, float(self.height()))
        pad = 6.0
        avail_h = max(1.0, h - _HEADER_H - pad)
        scale = min((w - 2 * pad) / _CANVAS_W, avail_h / _CANVAS_H)
        scale = max(0.3, scale)
        ox = (w - _CANVAS_W * scale) / 2.0
        oy = _HEADER_H + (avail_h - _CANVAS_H * scale) / 2.0
        return scale, ox, oy

    def _to_canvas(self, pos: QPointF) -> QPointF:
        scale, ox, oy = self._transform_params()
        return QPointF((pos.x() - ox) / scale, (pos.y() - oy) / scale)

    def _hit_test(self, pt: QPointF) -> _CalloutSpec | None:
        for spec in self._callouts:
            if spec.rect.contains(pt):
                return spec
        for spec in self._callouts:
            dx = pt.x() - spec.anchor_x
            dy = pt.y() - spec.anchor_y
            if dx * dx + dy * dy <= (spec.hit_radius + 4.0) ** 2:
                return spec
        return None

    def _slot_is_overridden(self, slot_id: str) -> bool:
        return bool(self._overrides.get(slot_id, "").strip())

    def _slot_physical_label(self, slot_id: str) -> str:
        l_name = self._physical.labels.get("group_lstick", "L-Stick")
        r_name = self._physical.labels.get("group_rstick", "R-Stick")
        _axis_labels = {
            "stk_l_y-": f"{l_name} ↑",
            "stk_l_y+": f"{l_name} ↓",
            "stk_l_x-": f"{l_name} ←",
            "stk_l_x+": f"{l_name} →",
            "stk_r_y-": f"{r_name} ↑",
            "stk_r_y+": f"{r_name} ↓",
            "stk_r_x-": f"{r_name} ←",
            "stk_r_x+": f"{r_name} →",
        }
        if slot_id in _axis_labels:
            return _axis_labels[slot_id]
        return self._physical.labels.get(slot_id, slot_id)

    def _slot_value_label(self, slot_id: str) -> str:
        raw = self._overrides.get(slot_id, "").strip()
        if raw:
            try:
                return format_target_button_name(self._emulated, int(raw))
            except ValueError:
                return raw
        return default_emulated_label_for_suffix(self._emulated, slot_id)

    def _short_target(self, raw_id: str) -> str:
        try:
            return format_short_target(self._emulated, int(raw_id))
        except ValueError:
            return raw_id

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        hit = self._hit_test(self._to_canvas(event.position()))
        new_hover = hit.slot_id if hit is not None else ""
        if new_hover != self._hovered_slot:
            self._hovered_slot = new_hover
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if new_hover else Qt.CursorShape.ArrowCursor
            )
            if new_hover:
                self.setToolTip(
                    f"{self._slot_physical_label(new_hover)}  →  {self._slot_value_label(new_hover)}"
                )
            else:
                self.setToolTip("")
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hovered_slot:
            self._hovered_slot = ""
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            hit = self._hit_test(self._to_canvas(event.position()))
            if hit is not None:
                self._selected_slot = hit.slot_id
                self.button_selected.emit(hit.slot_id)
                self.update()
                self._open_button_menu(hit.slot_id, event.globalPosition().toPoint())
                return
        super().mousePressEvent(event)

    def _add_target_actions(self, menu: QMenu, suffix: str, current: str) -> None:
        default_lbl = default_emulated_label_for_suffix(self._emulated, suffix)
        act_def = menu.addAction(tr("По умолчанию ({name})", name=default_lbl))
        act_def.setCheckable(True)
        act_def.setChecked(not current)
        act_def.triggered.connect(lambda: self.button_remapped.emit(suffix, ""))
        menu.addSeparator()

        seen_ids: set[int] = set()
        for other in self._emulated.buttons.values():
            if other.retropad_id in seen_ids:
                continue
            seen_ids.add(other.retropad_id)
            val_str = str(other.retropad_id)
            act = menu.addAction(f"→ {other.full_label}")
            act.setCheckable(True)
            act.setChecked(current == val_str)
            act.triggered.connect(
                lambda _c=False, s=suffix, v=val_str: self.button_remapped.emit(s, v)
            )

        dpad_sub = menu.addMenu(tr("Крестовина и аналоговые стики"))
        for target_id, (_short, full_lbl) in EXTRA_RETROPAD_TARGETS.items():
            val_str = str(target_id)
            act = dpad_sub.addAction(f"→ {full_lbl}")
            act.setCheckable(True)
            act.setChecked(current == val_str)
            act.triggered.connect(
                lambda _c=False, s=suffix, v=val_str: self.button_remapped.emit(s, v)
            )

        extras = [
            m
            for m in CONTROLLER_PROFILES["retropad"].buttons.values()
            if m.retropad_id not in seen_ids
        ]
        if extras:
            sub = menu.addMenu(tr("Другие кнопки RetroPad"))
            for other in extras:
                val_str = str(other.retropad_id)
                act = sub.addAction(f"→ {other.full_label}")
                act.setCheckable(True)
                act.setChecked(current == val_str)
                act.triggered.connect(
                    lambda _c=False, s=suffix, v=val_str: self.button_remapped.emit(s, v)
                )

        menu.addSeparator()
        act_off = menu.addAction(tr("Отключить (Unmapped)"))
        act_off.setCheckable(True)
        act_off.setChecked(current == "-1")
        act_off.triggered.connect(lambda: self.button_remapped.emit(suffix, "-1"))

    def _prompt_renderer(self, slot_id: str) -> QSvgRenderer | None:
        rel = _prompt_svg_rel(self._physical.svg_style, slot_id)
        if not rel:
            return None
        if rel not in self._prompt_renderers:
            full = _PROMPT_DIR / rel
            if full.is_file():
                ren = QSvgRenderer(str(full), self)
                if ren.isValid():
                    self._prompt_renderers[rel] = ren
        return self._prompt_renderers.get(rel)

    def _prompt_qicon(self, slot_id: str, size: int = 18) -> QIcon:
        rel = _prompt_svg_rel(self._physical.svg_style, slot_id)
        if not rel:
            return QIcon()
        cache_key = f"{rel}:{size}"
        if cache_key not in self._prompt_icons:
            ren = self._prompt_renderer(slot_id)
            if ren is None:
                return QIcon()
            pm = QPixmap(size, size)
            pm.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pm)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            ren.render(painter, QRectF(0, 0, size, size))
            painter.end()
            self._prompt_icons[cache_key] = QIcon(pm)
        return self._prompt_icons.get(cache_key, QIcon())

    def _open_button_menu(self, suffix: str, global_pos) -> None:
        menu = QMenu(self)
        phys_lbl = self._slot_physical_label(suffix)
        header = menu.addAction(self._prompt_qicon(suffix), f"{phys_lbl}  (P{self._player})")
        header.setEnabled(False)
        menu.addSeparator()
        self._add_target_actions(menu, suffix, self._overrides.get(suffix, "").strip())
        menu.exec(global_pos)

    # ------------------------------------------------------------------
    # Painting
    # ------------------------------------------------------------------

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        p.fillRect(self.rect(), QColor(20, 22, 28))
        p.setPen(QPen(QColor(52, 56, 68), 1))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 6, 6)

        hf = QFont(self.font())
        hf.setPointSizeF(9.5)
        hf.setBold(True)
        p.setFont(hf)
        p.setPen(QColor(200, 208, 222))
        p.drawText(
            QRectF(14, 4, self.width() * 0.65, _HEADER_H - 2),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f"{self._physical.display_name}  →  {self._emulated.display_name}  ·  P{self._player}",
        )
        sf = QFont(self.font())
        sf.setPointSizeF(8.5)
        p.setFont(sf)
        p.setPen(QColor(135, 142, 158))
        p.drawText(
            QRectF(self.width() * 0.55, 4, self.width() * 0.45 - 14, _HEADER_H - 2),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            tr("Нажмите на кнопку или выноску для переназначения"),
        )

        scale, ox, oy = self._transform_params()
        p.translate(ox, oy)
        p.scale(scale, scale)

        png_pix = self._png_pixmaps.get(self._physical.svg_style)
        asset_svg = self._asset_svg_renderers.get(self._physical.svg_style)
        if png_pix is not None and not png_pix.isNull():
            target_rect = _fitted_pixmap_rect(png_pix, _PNG_CENTER_BOX)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.drawPixmap(target_rect.toRect(), png_pix)
        elif asset_svg is not None and asset_svg.isValid():
            target_rect = _fitted_svg_rect(asset_svg, _PNG_CENTER_BOX)
            asset_svg.render(p, target_rect)
        else:
            renderer = self._svg_renderers.get(self._physical.svg_style)
            if renderer is not None:
                renderer.render(p, QRectF(260.0, 54.0, 440.0, 300.0))
            self._draw_face_buttons_on_svg(p)

        for spec in self._callouts:
            self._draw_callout(p, spec)

        p.end()

    def _draw_face_buttons_on_svg(self, p: QPainter) -> None:
        anchors = _controller_anchors(self._physical.svg_style)
        is_ps = self._physical.svg_style in ("ps_classic", "playstation", "vita")
        f = QFont(self.font())
        f.setPointSizeF(10.0)
        f.setBold(True)
        p.setFont(f)

        for suffix in ("btn_x", "btn_a", "btn_b", "btn_y"):
            ax, ay, rad = anchors[suffix]
            overridden = self._slot_is_overridden(suffix)
            hovered = self._hovered_slot == suffix
            accent = self._physical.accents.get(suffix, "#5c657e")
            base = QColor(accent)
            fill = QColor(base.red(), base.green(), base.blue(), 225 if hovered else 175)
            pen = QPen(
                QColor(96, 192, 255) if hovered else (QColor(235, 185, 85) if overridden else QColor(215, 222, 238)),
                2.5 if (hovered or overridden) else 1.3,
            )
            p.setPen(pen)
            p.setBrush(fill)
            p.drawEllipse(QPointF(ax, ay), rad - 1.5, rad - 1.5)
            if is_ps:
                self._draw_ps_symbol(p, ax, ay, (rad - 1.5) * 0.48, suffix)
            else:
                p.setPen(QColor(250, 252, 255))
                p.drawText(
                    QRectF(ax - rad, ay - rad, rad * 2, rad * 2),
                    Qt.AlignmentFlag.AlignCenter,
                    self._physical.labels.get(suffix, ""),
                )

    def _draw_ps_symbol(
        self, p: QPainter, cx: float, cy: float, r: float, suffix: str
    ) -> None:
        p.save()
        p.setPen(QPen(QColor(250, 252, 255), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        if suffix == "btn_b":
            p.drawLine(QPointF(cx - r, cy - r), QPointF(cx + r, cy + r))
            p.drawLine(QPointF(cx + r, cy - r), QPointF(cx - r, cy + r))
        elif suffix == "btn_a":
            p.drawEllipse(QPointF(cx, cy), r, r)
        elif suffix == "btn_y":
            p.drawRect(QRectF(cx - r * 0.9, cy - r * 0.9, r * 1.8, r * 1.8))
        elif suffix == "btn_x":
            tri = QPainterPath()
            tri.moveTo(cx, cy - r * 1.05)
            tri.lineTo(cx + r * 1.05, cy + r * 0.85)
            tri.lineTo(cx - r * 1.05, cy + r * 0.85)
            tri.closeSubpath()
            p.drawPath(tri)
        p.restore()

    def _draw_callout(self, p: QPainter, spec: _CalloutSpec) -> None:
        rect = spec.rect
        overridden = self._slot_is_overridden(spec.slot_id)
        hovered = self._hovered_slot == spec.slot_id
        selected = self._selected_slot == spec.slot_id
        val_txt = self._slot_value_label(spec.slot_id)
        is_unused = (not overridden) and val_txt == "—"

        if hovered:
            line_col = QColor(96, 192, 255)
            border_col = QColor(96, 192, 255)
            bg_col = QColor(34, 42, 58)
        elif overridden:
            line_col = QColor(235, 185, 85)
            border_col = QColor(235, 185, 85)
            bg_col = QColor(42, 36, 26)
        elif selected:
            line_col = QColor(120, 175, 235)
            border_col = QColor(120, 175, 235)
            bg_col = QColor(30, 34, 44)
        elif is_unused:
            line_col = QColor(62, 66, 80, 110)
            border_col = QColor(48, 52, 64)
            bg_col = QColor(24, 26, 33)
        else:
            line_col = QColor(84, 92, 112, 175)
            border_col = QColor(64, 70, 86)
            bg_col = QColor(28, 31, 40)

        # Clean non-crossing leader line
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(line_col, 2.0 if (hovered or overridden) else 1.25))
        path = QPainterPath()
        if spec.side in ("top_left", "top_right"):
            # Clean line from bottom edge of top card straight down to Select/Start
            start_x = max(rect.left() + 18.0, min(rect.right() - 18.0, spec.anchor_x))
            path.moveTo(start_x, rect.bottom())
            if abs(start_x - spec.anchor_x) > 1.0:
                path.lineTo(start_x, rect.bottom() + 12.0)
                path.lineTo(spec.anchor_x, rect.bottom() + 12.0)
            path.lineTo(spec.anchor_x, spec.anchor_y)
        elif spec.side in ("bottom_left", "bottom_right"):
            # Clean line from top edge of bottom card up to Select/Start (clamped inside card bounds)
            start_x = max(rect.left() + 18.0, min(rect.right() - 18.0, spec.anchor_x))
            path.moveTo(start_x, rect.top())
            if abs(start_x - spec.anchor_x) > 1.0:
                path.lineTo(start_x, rect.top() - 14.0)
                path.lineTo(spec.anchor_x, rect.top() - 14.0)
            path.lineTo(spec.anchor_x, spec.anchor_y)
        elif spec.route_under_y > 0.0:
            # West face button routed cleanly down & around under South button so zero lines cross
            edge_x = rect.left()
            edge_y = rect.center().y()
            path.moveTo(edge_x, edge_y)
            path.lineTo(edge_x - 20.0, edge_y)
            path.lineTo(spec.anchor_x, spec.route_under_y)
            path.lineTo(spec.anchor_x, spec.anchor_y)
        elif spec.route_mode == "waypoints" and spec.waypoints:
            edge_x = rect.right() if spec.side == "left" else rect.left()
            edge_y = rect.center().y()
            path.moveTo(edge_x, edge_y)
            for wx, wy in spec.waypoints:
                path.lineTo(wx, wy)
            path.lineTo(spec.anchor_x, spec.anchor_y)
        elif spec.route_mode == "hv":
            # Crisp orthogonal horizontal -> vertical ladder (Lakka/RetroArch diagram style)
            edge_x = rect.right() if spec.side == "left" else rect.left()
            edge_y = rect.center().y()
            path.moveTo(edge_x, edge_y)
            path.lineTo(spec.anchor_x, edge_y)
            path.lineTo(spec.anchor_x, spec.anchor_y)
        else:
            edge_x = rect.right() if spec.side == "left" else rect.left()
            edge_y = rect.center().y()
            elbow_x = edge_x + (18.0 if spec.side == "left" else -18.0)
            path.moveTo(edge_x, edge_y)
            path.lineTo(elbow_x, edge_y)
            path.lineTo(spec.anchor_x, spec.anchor_y)
        p.drawPath(path)

        # Anchor dot on controller
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(line_col)
        dot_r = 3.8 if (hovered or overridden) else 2.6
        p.drawEllipse(QPointF(spec.anchor_x, spec.anchor_y), dot_r, dot_r)

        # Callout card
        p.setPen(QPen(border_col, 1.8 if (hovered or overridden) else 1.1))
        p.setBrush(bg_col)
        p.drawRoundedRect(rect, 6, 6)

        phys_txt = self._slot_physical_label(spec.slot_id)
        is_autoconfig = self._physical.gamepad_id.startswith("autoconfig:")
        prompt_ren = None if is_autoconfig else self._prompt_renderer(spec.slot_id)
        show_icon_text = spec.slot_id in _ORTHO_SLOTS or spec.slot_id in ("btn_select", "btn_start")
        if prompt_ren is not None:
            icon_sz = min(20.0, rect.height() - 10.0)
            icon_rect = QRectF(rect.left() + 7.0, rect.center().y() - icon_sz / 2.0, icon_sz, icon_sz)
            p.save()
            if is_unused:
                p.setOpacity(0.45)
            prompt_ren.render(p, icon_rect)
            p.restore()
            if show_icon_text:
                f_key = QFont(self.font())
                f_key.setPointSizeF(8.0)
                f_key.setBold(True)
                p.setFont(f_key)
                p.setPen(QColor(130, 136, 150) if is_unused else QColor(225, 232, 245))
                key_rect = QRectF(icon_rect.right() + 5.0, rect.top() + 1, 74, rect.height() - 2)
                p.drawText(key_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, phys_txt)
        else:
            is_ps_face = (
                self._physical.svg_style in ("ps_classic", "playstation", "dualsense", "vita")
                and spec.slot_id in ("btn_b", "btn_a", "btn_y", "btn_x")
            )
            if is_ps_face:
                accent = QColor(self._physical.accents.get(spec.slot_id, "#8892b0"))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 190 if not is_unused else 110))
                badge_cx = rect.left() + 18.0
                badge_cy = rect.center().y()
                p.drawEllipse(QPointF(badge_cx, badge_cy), 9.5, 9.5)
                self._draw_ps_symbol(p, badge_cx, badge_cy, 4.8, spec.slot_id)
            else:
                f_key = QFont(self.font())
                f_key.setPointSizeF(8.2)
                f_key.setBold(True)
                p.setFont(f_key)
                p.setPen(QColor(130, 136, 150) if is_unused else QColor(235, 240, 250))
                key_rect = QRectF(rect.left() + 8, rect.top() + 1, 90, rect.height() - 2)
                p.drawText(key_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, phys_txt)

        f_val = QFont(self.font())
        f_val.setPointSizeF(8.2)
        f_val.setBold(overridden)
        p.setFont(f_val)
        p.setPen(
            QColor(240, 195, 95)
            if overridden
            else (QColor(102, 108, 122) if is_unused else QColor(172, 180, 196))
        )
        val_left = rect.left() + (96 if (prompt_ren is not None and show_icon_text) else (36 if prompt_ren is not None else 92))
        val_rect = QRectF(val_left, rect.top() + 1, rect.right() - val_left - 8, rect.height() - 2)
        p.drawText(val_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, val_txt)
