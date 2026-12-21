"""Application configuration management."""

from __future__ import annotations

import json
import logging
import math
import os
import time
import uuid
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .i18n import SUPPORTED_LANGUAGES
from .models import THUMB_TYPES

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.json"
DEFAULT_CACHE_DIR = PROJECT_ROOT / "cache"

DEFAULT_REPO_OVERRIDES: dict[str, str] = {}

VALID_LANGUAGE_SETTINGS = ("auto", *SUPPORTED_LANGUAGES)
VALID_THUMBNAIL_SOURCES = ("auto", "libretro", "wayback", "github", "offline")
VALID_UI_MODES = ("simple", "pro")
VALID_THEMES = ("auto", "light", "dark")


def encode_manual_match(
    remote_name: str,
    repo_name: str | None = None,
    default_repo: str | None = None,
) -> str:
    """Encode a manual match string, prefixing repo_name if it differs from default_repo."""
    if repo_name and repo_name != default_repo:
        return f"{repo_name}::{remote_name}"
    return remote_name


def parse_manual_match(
    value: str,
    default_repo: str | None = None,
) -> tuple[str | None, str]:
    """Parse a stored manual match string into (repo_name, remote_name)."""
    if "::" in value:
        repo, remote = value.split("::", 1)
        return (repo.strip() or default_repo), remote.strip()
    return default_repo, value


def _safe_str(val: Any, default: str = "") -> str:
    if val is None:
        return default
    return str(val)


def _safe_float(val: Any, default: float, lo: float, hi: float) -> float:
    if val is None or isinstance(val, bool):
        return default
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num):
        return default
    return max(lo, min(hi, num))


def _safe_int(val: Any, default: int, lo: int, hi: int) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        num = int(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, num))


def _normalize_exclude_list(entries: Iterable[Any]) -> list[str]:
    """Deduplicate exclude entries case-insensitively while sorting cleanly."""
    by_cf: dict[str, str] = {}
    for entry in entries:
        if entry is None:
            continue
        cleaned = str(entry).strip()
        if not cleaned:
            continue
        by_cf.setdefault(cleaned.casefold(), cleaned)
    return [by_cf[k] for k in sorted(by_cf)]


@dataclass
class AppConfig:
    """Persistent application configuration."""

    retroarch_dir: str = ""
    language: str = "auto"
    ui_mode: str = "simple"
    theme: str = "auto"
    enabled_types: list[str] = field(
        default_factory=lambda: ["Named_Snaps", "Named_Titles"]
    )
    fuzzy_threshold: float = 0.85
    github_token: str = ""
    screenscraper_dev_id: str = ""
    screenscraper_dev_password: str = ""
    screenscraper_user: str = ""
    screenscraper_password: str = ""
    steamgriddb_api_key: str = ""
    repo_overrides: dict[str, str] = field(
        default_factory=lambda: dict(DEFAULT_REPO_OVERRIDES)
    )
    manual_matches: dict[str, dict[str, str]] = field(default_factory=dict)
    download_workers: int = 4
    thumbnail_source: str = "auto"
    legacy_arcade_config_names: bool = False
    show_screenshot_in_overlay: bool = True
    show_shader_in_overlay: bool = False
    shader_preview_image: str = ""
    remap_gamepad: str = ""
    device_profiles: list[dict[str, Any]] = field(default_factory=list)
    active_profile: str = ""
    chdman_path: str = ""
    arcade_dat_path: str = ""
    playlist_excludes: dict[str, list[str]] = field(default_factory=dict)

    def is_valid_retroarch_dir(self) -> bool:
        """Return True iff retroarch_dir is non-empty and points to an existing directory."""
        raw = self.retroarch_dir.strip()
        if not raw:
            return False
        try:
            return Path(raw).is_dir()
        except OSError:
            return False

    @property
    def playlists_dir(self) -> Path:
        raw = self.retroarch_dir.strip()
        if not raw:
            return Path("__unconfigured__") / "playlists"
        return Path(raw) / "playlists"

    @property
    def thumbnails_dir(self) -> Path:
        raw = self.retroarch_dir.strip()
        if not raw:
            return Path("__unconfigured__") / "thumbnails"
        return Path(raw) / "thumbnails"

    @classmethod
    def load(cls, path: Path | None = None) -> AppConfig:
        """Load configuration from JSON file without side-effect writes if missing."""
        if path is None:
            path = DEFAULT_CONFIG_PATH
        if not path.is_file():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            logger.warning("Failed to read config %s: %s", path, exc)
            return cls()

        if not isinstance(data, dict):
            logger.warning("Config %s root is not a JSON object; using defaults", path)
            return cls()

        raw_overrides = data.get("repo_overrides")
        if isinstance(raw_overrides, dict):
            overrides = {
                str(k): _safe_str(v)
                for k, v in raw_overrides.items()
                if k is not None and str(k).strip()
            }
        else:
            overrides = dict(DEFAULT_REPO_OVERRIDES)

        raw_enabled = data.get("enabled_types")
        if isinstance(raw_enabled, list):
            enabled = list(dict.fromkeys(str(t) for t in raw_enabled if str(t) in THUMB_TYPES))
        else:
            enabled = []
        if not enabled:
            enabled = ["Named_Snaps", "Named_Titles"]

        manual_raw = data.get("manual_matches")
        manual: dict[str, dict[str, str]] = {}
        if isinstance(manual_raw, dict):
            for pl, mapping in manual_raw.items():
                if pl is not None and isinstance(mapping, dict):
                    manual[str(pl)] = {
                        str(k): _safe_str(v)
                        for k, v in mapping.items()
                        if k is not None and v is not None
                    }

        lang_raw = _safe_str(data.get("language"), "auto").strip().lower()
        language = lang_raw if lang_raw in VALID_LANGUAGE_SETTINGS else "auto"

        theme_raw = _safe_str(data.get("theme"), "auto").strip().lower()
        theme = theme_raw if theme_raw in VALID_THEMES else "auto"

        # Existing configs created before ui_mode was introduced default to "pro"
        # so current users do not lose access to controls unexpectedly.
        if "ui_mode" not in data:
            ui_mode = "pro"
        else:
            raw_ui_mode = _safe_str(data.get("ui_mode"), "pro").strip().lower()
            ui_mode = raw_ui_mode if raw_ui_mode in VALID_UI_MODES else "pro"

        threshold = _safe_float(data.get("fuzzy_threshold"), 0.85, 0.50, 1.00)
        workers = _safe_int(data.get("download_workers"), 4, 1, 8)
        thumbnail_source = _safe_str(data.get("thumbnail_source"), "auto").strip().lower()
        if thumbnail_source not in VALID_THUMBNAIL_SOURCES:
            thumbnail_source = "auto"
        raw_legacy = data.get("legacy_arcade_config_names", False)
        legacy_arcade_config_names = raw_legacy if isinstance(raw_legacy, bool) else False
        raw_show_shot = data.get("show_screenshot_in_overlay", True)
        show_screenshot_in_overlay = raw_show_shot if isinstance(raw_show_shot, bool) else True
        raw_show_shader = data.get("show_shader_in_overlay", False)
        show_shader_in_overlay = raw_show_shader if isinstance(raw_show_shader, bool) else False
        shader_preview_image = _safe_str(data.get("shader_preview_image"), "").strip()
        remap_gamepad = _safe_str(data.get("remap_gamepad"), "").strip().lower()

        raw_profiles = data.get("device_profiles", [])
        device_profiles: list[dict[str, Any]] = []
        if isinstance(raw_profiles, list):
            for entry in raw_profiles:
                if not isinstance(entry, dict):
                    continue
                pname = _safe_str(entry.get("name"), "").strip()
                if not pname:
                    continue
                conn_type = _safe_str(entry.get("connection_type"), "local").strip().lower()
                if conn_type not in ("local", "mtp"):
                    conn_type = "local"
                device_profiles.append(
                    {
                        "name": pname,
                        "retroarch_dir": _safe_str(entry.get("retroarch_dir"), "").strip(),
                        "platform": _safe_str(entry.get("platform"), "custom").strip() or "custom",
                        "roms_prefix": _safe_str(entry.get("roms_prefix"), "").strip(),
                        "cores_prefix": _safe_str(entry.get("cores_prefix"), "").strip(),
                        "core_ext": _safe_str(entry.get("core_ext"), ".so").strip() or ".so",
                        "legacy_arcade_config_names": bool(
                            entry.get("legacy_arcade_config_names", False)
                        ),
                        "connection_type": conn_type,
                        "mtp_device": _safe_str(entry.get("mtp_device"), "").strip(),
                        "mtp_storage": _safe_str(entry.get("mtp_storage"), "").strip(),
                        "mtp_subpath": _safe_str(entry.get("mtp_subpath"), "retroarch").strip() or "retroarch",
                        "shader_preview_image": _safe_str(entry.get("shader_preview_image"), "").strip(),
                        "remap_gamepad": _safe_str(entry.get("remap_gamepad"), "").strip().lower(),
                    }
                )
        active_profile = _safe_str(data.get("active_profile"), "").strip()
        chdman_path = _safe_str(data.get("chdman_path"), "").strip()
        arcade_dat_path = _safe_str(data.get("arcade_dat_path"), "").strip()

        excludes_raw = data.get("playlist_excludes")
        playlist_excludes: dict[str, list[str]] = {}
        if isinstance(excludes_raw, dict):
            for pl_name, entries in excludes_raw.items():
                if pl_name is None or not str(pl_name).strip() or not isinstance(entries, list):
                    continue
                norm_list = _normalize_exclude_list(
                    item for item in entries if isinstance(item, str)
                )
                if norm_list:
                    playlist_excludes[str(pl_name)] = norm_list

        return cls(
            retroarch_dir=_safe_str(data.get("retroarch_dir"), "").strip(),
            language=language,
            ui_mode=ui_mode,
            theme=theme,
            enabled_types=enabled,
            fuzzy_threshold=threshold,
            github_token=_safe_str(data.get("github_token"), ""),
            screenscraper_dev_id=_safe_str(data.get("screenscraper_dev_id"), ""),
            screenscraper_dev_password=_safe_str(data.get("screenscraper_dev_password"), ""),
            screenscraper_user=_safe_str(data.get("screenscraper_user"), ""),
            screenscraper_password=_safe_str(data.get("screenscraper_password"), ""),
            steamgriddb_api_key=_safe_str(data.get("steamgriddb_api_key"), ""),
            repo_overrides=overrides,
            manual_matches=manual,
            download_workers=workers,
            thumbnail_source=thumbnail_source,
            legacy_arcade_config_names=legacy_arcade_config_names,
            show_screenshot_in_overlay=show_screenshot_in_overlay,
            show_shader_in_overlay=show_shader_in_overlay,
            shader_preview_image=shader_preview_image,
            remap_gamepad=remap_gamepad,
            device_profiles=device_profiles,
            active_profile=active_profile,
            chdman_path=chdman_path,
            arcade_dat_path=arcade_dat_path,
            playlist_excludes=playlist_excludes,
        )

    def save(self, path: Path | None = None) -> None:
        """Persist configuration to disk atomically."""
        if path is None:
            path = DEFAULT_CONFIG_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(asdict(self), ensure_ascii=False, indent=2).encode("utf-8")
        tmp_path = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            tmp_path.write_bytes(payload)
            for attempt in range(4):
                try:
                    tmp_path.replace(path)
                    return
                except PermissionError:
                    if attempt == 3:
                        raise
                    time.sleep(0.03 * (attempt + 1))
        finally:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass

    def get_shader_preview_image(self) -> str:
        """Return saved shader preview screenshot path for the active profile (or fallback)."""
        active = (self.active_profile or "").strip()
        if active:
            for prof in self.device_profiles:
                if prof.get("name") == active:
                    return str(prof.get("shader_preview_image", "") or "").strip()
        return (self.shader_preview_image or "").strip()

    def set_shader_preview_image(self, image_path: str) -> None:
        """Store shader preview screenshot path on the active profile (and top-level fallback)."""
        cleaned = str(image_path or "").strip()
        active = (self.active_profile or "").strip()
        if active:
            for prof in self.device_profiles:
                if prof.get("name") == active:
                    prof["shader_preview_image"] = cleaned
                    return
        self.shader_preview_image = cleaned

    def get_remap_gamepad(self) -> str:
        """Return saved physical gamepad id for the active profile (empty = auto)."""
        active = (self.active_profile or "").strip()
        if active:
            for prof in self.device_profiles:
                if prof.get("name") == active:
                    return str(prof.get("remap_gamepad", "") or "").strip().lower()
        return (self.remap_gamepad or "").strip().lower()

    def set_remap_gamepad(self, gamepad_id: str) -> None:
        """Store physical gamepad id on the active profile (or top-level fallback)."""
        cleaned = str(gamepad_id or "").strip().lower()
        active = (self.active_profile or "").strip()
        if active:
            for prof in self.device_profiles:
                if prof.get("name") == active:
                    prof["remap_gamepad"] = cleaned
                    return
        self.remap_gamepad = cleaned

    def set_manual_match(self, playlist_name: str, game_label: str, remote_name: str) -> None:
        """Save or update a manual remote match for a game."""
        pl_map = self.manual_matches.setdefault(playlist_name, {})
        pl_map[game_label] = remote_name

    def get_manual_match(self, playlist_name: str, game_label: str) -> str | None:
        """Return manually assigned remote name if configured."""
        return self.manual_matches.get(playlist_name, {}).get(game_label)

    def clear_manual_match(self, playlist_name: str, game_label: str) -> bool:
        """Remove a manual match override if present."""
        pl_map = self.manual_matches.get(playlist_name)
        if pl_map and game_label in pl_map:
            del pl_map[game_label]
            if not pl_map:
                del self.manual_matches[playlist_name]
            return True
        return False

    def get_playlist_excludes(self, playlist_name: str) -> list[str]:
        """Return a copy of excluded filename patterns for the given playlist."""
        return list(self.playlist_excludes.get(playlist_name, ()))

    def add_playlist_excludes(self, playlist_name: str, entries: Iterable[str]) -> int:
        """Add excluded filenames for playlist_name and return count of newly added entries."""
        existing = list(self.playlist_excludes.get(playlist_name, ()))
        before_cf = {e.casefold() for e in existing}
        combined = _normalize_exclude_list([*existing, *entries])
        if combined:
            self.playlist_excludes[playlist_name] = combined
        else:
            self.playlist_excludes.pop(playlist_name, None)
        return sum(1 for item in combined if item.casefold() not in before_cf)

    def set_playlist_excludes(self, playlist_name: str, entries: Iterable[str]) -> None:
        """Replace excluded filenames for playlist_name (removing key when empty)."""
        combined = _normalize_exclude_list(entries)
        if combined:
            self.playlist_excludes[playlist_name] = combined
        else:
            self.playlist_excludes.pop(playlist_name, None)

    def remove_playlist_excludes(self, playlist_name: str, entries: Iterable[str]) -> int:
        """Remove excluded filenames from playlist_name and return count removed."""
        existing = self.playlist_excludes.get(playlist_name)
        if not existing:
            return 0
        drop_cf = {str(e).strip().casefold() for e in entries if e is not None and str(e).strip()}
        if not drop_cf:
            return 0
        kept = [e for e in existing if e.casefold() not in drop_cf]
        removed = len(existing) - len(kept)
        if kept:
            self.playlist_excludes[playlist_name] = kept
        else:
            self.playlist_excludes.pop(playlist_name, None)
        return removed
