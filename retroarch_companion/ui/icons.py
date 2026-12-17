"""Theme-aware, cached Font Awesome icon helper powered by QtAwesome."""

from __future__ import annotations

import logging
import os
import sys
import weakref

from PyQt6.QtGui import QIcon, QPalette
from PyQt6.QtWidgets import QApplication

logger = logging.getLogger(__name__)

ICON_COLORS: dict[str, str] = {
    "primary": "#3b82f6",
    "success": "#22c55e",
    "danger": "#ef4444",
    "warning": "#f59e0b",
    "accent": "#a855f7",
    "folder": "#eab308",
    "white": "#ffffff",
    "neutral": "",
}

_ICON_CACHE: dict[tuple[str, str], QIcon] = {}
_QTA_INITIALIZED = False
_QTA_APP_REF: weakref.ref | None = None


def _reset_qta_state(*_args) -> None:
    """Clear QtAwesome singleton and cached icons when QApplication is recreated."""
    global _QTA_INITIALIZED, _QTA_APP_REF
    _QTA_INITIALIZED = False
    _QTA_APP_REF = None
    _ICON_CACHE.clear()
    qta = sys.modules.get("qtawesome")
    resource = getattr(qta, "_resource", None) if qta is not None else None
    if isinstance(resource, dict) and "iconic" in resource:
        resource["iconic"] = None


def _ensure_qta() -> object | None:
    """Import and initialize qtawesome without writing into Windows Fonts when restricted."""
    global _QTA_INITIALIZED, _QTA_APP_REF
    app = QApplication.instance()
    if app is None:
        return None

    try:
        import qtawesome as qta
    except Exception as exc:
        logger.warning("QtAwesome unavailable: %s", exc)
        return None

    same_app = _QTA_APP_REF is not None and _QTA_APP_REF() is app
    if not _QTA_INITIALIZED or not same_app:
        _reset_qta_state()
        # Load bundled TTF fonts from package directory via QFontDatabase.addApplicationFontFromData
        # without requiring write access to %LOCALAPPDATA%\Microsoft\Windows\Fonts.
        orig_local = os.environ.pop("LOCALAPPDATA", None)
        try:
            qta._instance()
        except Exception as exc:
            logger.warning("Failed to initialize QtAwesome iconic fonts: %s", exc)
        finally:
            if orig_local is not None:
                os.environ["LOCALAPPDATA"] = orig_local
        _QTA_INITIALIZED = True
        _QTA_APP_REF = weakref.ref(app)
        try:
            app.destroyed.connect(_reset_qta_state)
        except Exception:
            pass
    return qta


def _resolve_color(color: str) -> str:
    if color in ICON_COLORS:
        mapped = ICON_COLORS[color]
        if mapped:
            return mapped
        app = QApplication.instance()
        if isinstance(app, QApplication):
            return app.palette().color(QPalette.ColorRole.ButtonText).name()
        return "#d4d4d4"
    return color or "#d4d4d4"


def fa_icon(name: str, color: str = "neutral") -> QIcon:
    """Return a cached Font Awesome QIcon (trying fa6s then fa5s), or QIcon() on error."""
    cleaned = (name or "").strip()
    if not cleaned:
        return QIcon()

    resolved_color = _resolve_color(color)
    cache_key = (cleaned, resolved_color)
    app = QApplication.instance()
    same_app = app is not None and _QTA_APP_REF is not None and _QTA_APP_REF() is app
    if same_app:
        cached = _ICON_CACHE.get(cache_key)
        if cached is not None:
            return cached

    qta = _ensure_qta()
    if qta is None:
        return QIcon()

    candidates = [cleaned] if "." in cleaned else [f"fa6s.{cleaned}", f"fa5s.{cleaned}"]
    icon = QIcon()
    for spec in candidates:
        try:
            cand = qta.icon(spec, color=resolved_color)
            if not cand.isNull():
                icon = cand
                break
        except Exception:
            continue

    _ICON_CACHE[cache_key] = icon
    return icon


def clear_icon_cache() -> None:
    """Clear cached QIcons (e.g. after palette/theme changes)."""
    _ICON_CACHE.clear()
