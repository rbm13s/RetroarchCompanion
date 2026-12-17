"""Version detection and lossless editing helpers for RetroArch configuration."""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import zlib
from dataclasses import dataclass
from pathlib import Path

from .libretro_client import write_bytes_atomic


SETTING_CATEGORIES = (
    "Drivers", "Video", "Audio", "Input", "Latency", "Core", "Configuration",
    "Saving", "Logging", "File Browser", "Frame Throttle", "Recording",
    "On-Screen Display", "User Interface", "AI Service", "Accessibility",
    "Power Management", "Achievements", "Network", "Playlists", "User",
    "Directory", "Other",
)

_ASSIGNMENT = re.compile(r"^(\s*[A-Za-z0-9_]+\s*=\s*)(.*?)(\r?\n)?$")
_VERSION = re.compile(r"RetroArch\s+v?(\d+(?:\.\d+){1,3}(?:[-+][\w.-]+)?)", re.I)
_SELF_VERSION_RE = re.compile(
    rb"\x00(\d+\.\d+(?:\.\d+){0,2}(?:[-+][\w.-]+)?)\x00{1,8}Version: %s\x00"
)
_ZLIB_HEADERS: tuple[bytes, ...] = (b"\x78\xda", b"\x78\x9c", b"\x78\x01", b"\x78\x5e")


@dataclass(frozen=True)
class RetroArchVersion:
    version: str | None
    source: str
    binary_path: Path | None = None

    @property
    def display(self) -> str:
        return f"RetroArch {self.version}" if self.version else "RetroArch version unknown"


@dataclass
class _Setting:
    key: str
    value: str
    line_index: int


def category_for_setting(key: str) -> str:
    """Map settings by stable key conventions; unknown keys remain editable."""
    name = key.lower()
    if name.endswith(("_directory", "_dir", "_path")):
        return "Directory"
    if name.endswith("_driver") or name in {"video_context_driver", "audio_resampler"}:
        return "Drivers"
    if any(x in name for x in ("run_ahead", "frame_delay", "polling_behavior", "audio_latency")):
        return "Latency"
    if name.startswith(("input_overlay_", "onscreen_", "notification_", "video_font_", "video_layout_")):
        return "On-Screen Display"
    if name.startswith(("video_", "crt_switchres_")) and not name.endswith("_driver"):
        return "Video"
    if name.startswith("audio_") and not any(x in name for x in ("_driver", "resampler")):
        return "Audio"
    if name.startswith(("input_", "joypad_", "turbo_", "autoconfig_")) or "_bind" in name:
        return "Input"
    if name.startswith("core_"):
        return "Core"
    if name.startswith(("config_", "save_config")):
        return "Configuration"
    if name.startswith(("savefile_", "savestate_")):
        return "Saving"
    if name.startswith("log_"):
        return "Logging"
    if name.startswith(("file_browser_", "show_hidden_files", "filter_by_current_core")):
        return "File Browser"
    if name.startswith(("rewind_", "fastforward_", "slowmotion_", "frame_time_", "throttle_")):
        return "Frame Throttle"
    if name.startswith(("recording_", "ffmpeg_", "video_record_")):
        return "Recording"
    if name.startswith(("menu_", "ozone_", "xmb_", "rgui_", "materialui_", "user_interface_")):
        return "User Interface"
    if name.startswith(("ai_service_", "ai_service")):
        return "AI Service"
    if name.startswith(("accessibility_", "voice_")):
        return "Accessibility"
    if name.startswith(("power_", "battery_")):
        return "Power Management"
    if name.startswith("cheevos_"):
        return "Achievements"
    if name.startswith(("netplay_", "network_", "stdin_cmd_")):
        return "Network"
    if name.startswith(("playlist_", "history_", "favorites_")):
        return "Playlists"
    if name.startswith(("username", "user_", "user_language")):
        return "User"
    return "Other"


def _split_value_and_comment(raw: str) -> tuple[str, str]:
    stripped = raw.strip()
    if stripped.startswith('"'):
        i = 1
        chars: list[str] = []
        n = len(stripped)
        while i < n:
            ch = stripped[i]
            if ch == '"':
                rest = stripped[i + 1 :]
                rest_stripped = rest.lstrip()
                if not rest_stripped or rest_stripped.startswith("#"):
                    comment_idx = raw.find("#", raw.find('"', raw.find('"') + 1 if i == 1 else 0))
                    # Find exact trailing comment in original raw_value after closing quote
                    close_pos = raw.find(stripped) + i
                    after = raw[close_pos + 1 :]
                    cm = re.match(r"^\s+(#.*)$", after)
                    return "".join(chars), (cm.group(0) if cm else "")
            if ch == "\\" and i + 1 < n and stripped[i + 1] == '"':
                after_q = stripped[i + 2 :].lstrip()
                if not after_q or after_q.startswith("#"):
                    # Trailing backslash before closing quote (e.g. "E:\retroarch\")
                    chars.append("\\")
                    close_pos = raw.find(stripped) + i + 1
                    after = raw[close_pos + 1 :]
                    cm = re.match(r"^\s+(#.*)$", after)
                    return "".join(chars), (cm.group(0) if cm else "")
                chars.append('"')
                i += 2
                continue
            chars.append(ch)
            i += 1
        return stripped.split("#", 1)[0].strip(), ""

    cm = re.search(r"\s+(#.*)$", raw)
    comment = cm.group(0) if cm else ""
    val = stripped.split("#", 1)[0].strip()
    return val, comment


def _parse_value(raw: str) -> str:
    val, _ = _split_value_and_comment(raw)
    return val


class RetroArchConfigDocument:
    """Config document retaining all untouched lines and duplicate definitions."""

    def __init__(self, path: Path, raw: bytes = b"") -> None:
        self.path = Path(path)
        self._bom = raw.startswith(b"\xef\xbb\xbf")
        content = raw[3:] if self._bom else raw
        self._lines = content.decode("utf-8", errors="replace").splitlines(keepends=True)
        self._settings: dict[str, _Setting] = {}
        for index, line in enumerate(self._lines):
            match = _ASSIGNMENT.match(line)
            if match:
                key = re.match(r"\s*([A-Za-z0-9_]+)", match.group(1)).group(1)
                self._settings[key] = _Setting(key, _parse_value(match.group(2)), index)

    @classmethod
    def load(cls, path: Path) -> "RetroArchConfigDocument":
        path = Path(path)
        return cls(path, path.read_bytes() if path.is_file() else b"")

    @property
    def settings(self) -> list[tuple[str, str]]:
        return [(setting.key, setting.value) for setting in self._settings.values()]

    def get_value(self, key: str) -> str | None:
        setting = self._settings.get(key)
        return setting.value if setting else None

    def set_value(self, key: str, value: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_]+", key):
            raise ValueError("Invalid RetroArch setting name")
        if any(char in str(value) for char in "\r\n\0"):
            raise ValueError("RetroArch setting values cannot contain line breaks or NUL bytes")
        # RetroArch commonly stores Windows paths with single backslashes; only
        # escape quotes so editing a path does not change its meaning.
        escaped = str(value).replace('"', '\\"')
        setting = self._settings.get(key)
        if setting is None:
            if self._lines and not self._lines[-1].endswith(("\n", "\r")):
                self._lines[-1] += "\n"
            index = len(self._lines)
            self._lines.append(f'{key} = "{escaped}"\n')
            self._settings[key] = _Setting(key, str(value), index)
            return
        line = self._lines[setting.line_index]
        match = _ASSIGNMENT.match(line)
        raw_value, ending = match.group(2), match.group(3) or ""
        _, comment = _split_value_and_comment(raw_value)
        self._lines[setting.line_index] = f'{match.group(1)}"{escaped}"{comment}{ending}'
        setting.value = str(value)

    def settings_by_category(self) -> dict[str, list[str]]:
        grouped = {category: [] for category in SETTING_CATEGORIES}
        for key, _ in self.settings:
            grouped[category_for_setting(key)].append(key)
        return grouped

    def render(self) -> str:
        return ("\ufeff" if self._bom else "") + "".join(self._lines)

    def save(self) -> None:
        write_bytes_atomic(self.path, self.render().encode("utf-8"))


def _windows_file_version(binary: Path) -> str | None:
    if os.name != "nt":
        return None
    try:
        version = ctypes.WinDLL("version", use_last_error=True)
        size_fn = version.GetFileVersionInfoSizeW
        size_fn.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint)]
        size_fn.restype = ctypes.c_uint
        size = size_fn(str(binary), None)
        if not size:
            return None
        buffer = ctypes.create_string_buffer(size)
        if not version.GetFileVersionInfoW(str(binary), 0, size, buffer):
            return None
        pointer, length = ctypes.c_void_p(), ctypes.c_uint()
        if not version.VerQueryValueW(buffer, "\\", ctypes.byref(pointer), ctypes.byref(length)):
            return None
        class FixedInfo(ctypes.Structure):
            _fields_ = [("signature", ctypes.c_uint32), ("struct_version", ctypes.c_uint32),
                        ("file_version_ms", ctypes.c_uint32), ("file_version_ls", ctypes.c_uint32)]
        info = ctypes.cast(pointer, ctypes.POINTER(FixedInfo)).contents
        if info.signature != 0xFEEF04BD:
            return None
        ms, ls = info.file_version_ms, info.file_version_ls
        return f"{ms >> 16}.{ms & 0xffff}.{ls >> 16}.{ls & 0xffff}"
    except (AttributeError, OSError, ValueError):
        return None


def _extract_version_from_self(binary: Path) -> str | None:
    """Extract RetroArch PACKAGE_VERSION from a raw or zlib-compressed console binary."""
    try:
        with binary.open("rb") as stream:
            raw = stream.read(16 * 1024 * 1024)
    except OSError:
        return None
    m_raw = _SELF_VERSION_RE.search(raw)
    if m_raw:
        return m_raw.group(1).decode("ascii", errors="ignore")
    for hdr in _ZLIB_HEADERS:
        idx = 0
        while True:
            idx = raw.find(hdr, idx)
            if idx < 0:
                break
            try:
                dec = zlib.decompressobj().decompress(raw[idx:], 8 * 1024 * 1024)
                m = _SELF_VERSION_RE.search(dec)
                if m:
                    return m.group(1).decode("ascii", errors="ignore")
            except zlib.error:
                pass
            idx += 2
    return None


def _detect_vita_self_version(directory: Path) -> RetroArchVersion | None:
    """Detect RetroArch version from the smallest PS Vita *_libretro*.self in app/RETROVITA."""
    if directory.parent.name.casefold() != "data":
        return None
    vita_app = directory.parent.parent / "app" / "RETROVITA"
    if not vita_app.is_dir():
        return None
    candidates: list[tuple[int, Path]] = []
    try:
        with os.scandir(vita_app) as it:
            for entry in it:
                name_low = entry.name.lower()
                if entry.is_file() and name_low.endswith(".self"):
                    try:
                        candidates.append((entry.stat().st_size, Path(entry.path)))
                    except OSError:
                        continue
    except OSError:
        return None
    candidates.sort(key=lambda pair: pair[0])
    for _size, self_path in candidates[:3]:
        ver = _extract_version_from_self(self_path)
        if ver:
            return RetroArchVersion(ver, "PS Vita binary", self_path)
    return None


def _extract_version_from_nro(binary: Path) -> str | None:
    """Extract RetroArch PACKAGE_VERSION from an uncompressed Nintendo Switch .nro binary."""
    chunk_size = 2 * 1024 * 1024
    overlap = 128
    try:
        with binary.open("rb") as stream:
            prev_tail = b""
            while True:
                chunk = stream.read(chunk_size)
                if not chunk:
                    break
                buf = prev_tail + chunk
                m = _SELF_VERSION_RE.search(buf)
                if m:
                    return m.group(1).decode("ascii", errors="ignore")
                prev_tail = buf[-overlap:]
    except OSError:
        return None
    return None


def _detect_switch_nro_version(directory: Path) -> RetroArchVersion | None:
    """Detect RetroArch version from Nintendo Switch retroarch_switch.nro or smallest *_libnx.nro core."""
    direct_candidates = (
        directory.parent / "switch" / "retroarch_switch.nro",
        directory.parent / "switch" / "retroarch" / "retroarch_switch.nro",
        directory / "retroarch_switch.nro",
    )
    for nro_path in direct_candidates:
        if nro_path.is_file():
            ver = _extract_version_from_nro(nro_path)
            if ver:
                return RetroArchVersion(ver, "Nintendo Switch binary", nro_path)

    cores_dir = directory / "cores"
    if cores_dir.is_dir():
        candidates: list[tuple[int, Path]] = []
        try:
            with os.scandir(cores_dir) as it:
                for entry in it:
                    if entry.is_file() and entry.name.lower().endswith("_libnx.nro"):
                        try:
                            candidates.append((entry.stat().st_size, Path(entry.path)))
                        except OSError:
                            continue
        except OSError:
            return None
        candidates.sort(key=lambda pair: pair[0])
        for _size, nro_path in candidates[:3]:
            ver = _extract_version_from_nro(nro_path)
            if ver:
                return RetroArchVersion(ver, "Nintendo Switch binary", nro_path)
    return None


def detect_retroarch_version(directory: Path) -> RetroArchVersion:
    """Try executable metadata and bounded CLI output, then inspect known log files."""
    directory = Path(directory)
    binaries = [directory / name for name in ("retroarch.exe", "retroarch", "RetroArch.app/Contents/MacOS/RetroArch")]
    for binary in binaries:
        if not binary.is_file():
            continue
        version = _windows_file_version(binary)
        if version:
            return RetroArchVersion(version, "executable metadata", binary)
        try:
            result = subprocess.run([str(binary), "--version"], capture_output=True, text=True,
                                    timeout=2, check=False,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            match = _VERSION.search((result.stdout or "") + "\n" + (result.stderr or ""))
            if result.returncode == 0 and match:
                return RetroArchVersion(match.group(1), "command line", binary)
        except (OSError, subprocess.TimeoutExpired):
            pass
    for log in (directory / "retroarch.log", directory / "logs" / "retroarch.log"):
        try:
            with log.open("rb") as stream:
                content = stream.read(32768).decode("utf-8", errors="replace")
        except OSError:
            continue
        match = _VERSION.search(content)
        if match:
            return RetroArchVersion(match.group(1), "log")
    vita_ver = _detect_vita_self_version(directory)
    if vita_ver is not None:
        return vita_ver
    switch_ver = _detect_switch_nro_version(directory)
    if switch_ver is not None:
        return switch_ver
    return RetroArchVersion(None, "unavailable")
