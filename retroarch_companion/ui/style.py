"""Application-wide Qt style overrides for RetroArch Companion."""

from __future__ import annotations

import re

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QDialogButtonBox,
    QProxyStyle,
    QStyle,
    QStyleOptionButton,
    QStyleOptionMenuItem,
    QStyleOptionTab,
)

_COMBOBOX_POPUP_QSS = "QComboBox { combobox-popup: 0; }"
_THEME_QSS_MARKER = "/* psc-theme-qss */"
_MNEMONIC_FLAGS = int(Qt.TextFlag.TextShowMnemonic) | int(Qt.TextFlag.TextHideMnemonic)
_STYLE_FLAG = "pscNoMnemonicStyle"
_CT = QStyle.ContentsType
_TEXT_SIZE_TYPES = (
    _CT.CT_PushButton,
    _CT.CT_TabBarTab,
    _CT.CT_MenuItem,
)
_TEXT_OPTIONS = (QStyleOptionButton, QStyleOptionTab, QStyleOptionMenuItem)
_SINGLE_AMP_RE = re.compile(r"&(?!&)")


def _is_standard_dialog_button(widget) -> bool:
    if not isinstance(widget, QAbstractButton):
        return False
    parent = widget.parent()
    if not isinstance(parent, QDialogButtonBox):
        return False
    return parent.standardButton(widget) != QDialogButtonBox.StandardButton.NoButton


def _strip_qt_mnemonic(text: str) -> str:
    return _SINGLE_AMP_RE.sub("", text).replace("&&", "&")


class NoMnemonicProxyStyle(QProxyStyle):
    """Render a literal ``&`` instead of treating it as a keyboard mnemonic marker.

    Game titles and UI strings such as "Cleanup & Repair" would otherwise be
    drawn as "Cleanup _Repair" by buttons, menus, tabs and group boxes.
    """

    def drawItemText(self, painter, rect, flags, pal, enabled, text, textRole=...):
        flags = int(flags) & ~_MNEMONIC_FLAGS
        super().drawItemText(painter, rect, flags, pal, enabled, text, textRole)

    def itemTextRect(self, fm, r, flags, enabled, text):
        return super().itemTextRect(fm, r, int(flags) & ~_MNEMONIC_FLAGS, enabled, text)

    def drawControl(self, element, option, painter, widget=None):
        if (
            element in (QStyle.ControlElement.CE_PushButton, QStyle.ControlElement.CE_PushButtonLabel)
            and isinstance(option, QStyleOptionButton)
            and "&" in (option.text or "")
            and _is_standard_dialog_button(widget)
        ):
            option = QStyleOptionButton(option)
            option.text = _strip_qt_mnemonic(option.text)
        elif (
            element == QStyle.ControlElement.CE_MenuItem
            and isinstance(option, QStyleOptionMenuItem)
            and "&" in (option.text or "")
        ):
            option = QStyleOptionMenuItem(option)
            option.text = option.text.replace("&", "&&")
        super().drawControl(element, option, painter, widget)

    def sizeFromContents(self, ct, option, size, widget=None):
        if (
            ct == _CT.CT_PushButton
            and isinstance(option, QStyleOptionButton)
            and "&" in (option.text or "")
            and _is_standard_dialog_button(widget)
        ):
            option = QStyleOptionButton(option)
            option.text = _strip_qt_mnemonic(option.text)
            return super().sizeFromContents(ct, option, size, widget)
        result = super().sizeFromContents(ct, option, size, widget)
        if ct not in _TEXT_SIZE_TYPES or not isinstance(option, _TEXT_OPTIONS):
            return result
        amps = (option.text or "").replace("&&", "").count("&")
        if amps:
            result.setWidth(result.width() + amps * option.fontMetrics.horizontalAdvance("&"))
        return result

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.StyleHint.SH_UnderlineShortcut:
            return 0
        return super().styleHint(hint, option, widget, returnData)


def build_dark_palette() -> QPalette:
    """Build a balanced dark Fusion palette."""
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor("#1e1e1e"))
    pal.setColor(QPalette.ColorRole.WindowText, QColor("#e8eaed"))
    pal.setColor(QPalette.ColorRole.Base, QColor("#16171a"))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#24262b"))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor("#2b2d32"))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor("#e8eaed"))
    pal.setColor(QPalette.ColorRole.Text, QColor("#e8eaed"))
    pal.setColor(QPalette.ColorRole.Button, QColor("#2d2f34"))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor("#e8eaed"))
    pal.setColor(QPalette.ColorRole.BrightText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.Link, QColor("#60a5fa"))
    pal.setColor(QPalette.ColorRole.Highlight, QColor("#2563eb"))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#9aa0a6"))
    pal.setColor(QPalette.ColorRole.Light, QColor("#3c4048"))
    pal.setColor(QPalette.ColorRole.Midlight, QColor("#32353c"))
    pal.setColor(QPalette.ColorRole.Mid, QColor("#26282e"))
    pal.setColor(QPalette.ColorRole.Dark, QColor("#18191d"))
    pal.setColor(QPalette.ColorRole.Shadow, QColor("#0d0e11"))

    disabled_text = QColor("#6f7681")
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
    ):
        pal.setColor(QPalette.ColorGroup.Disabled, role, disabled_text)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Button, QColor("#24262b"))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Base, QColor("#1a1b1f"))
    return pal


def build_light_palette() -> QPalette:
    """Build a crisp light Fusion palette."""
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor("#f3f4f6"))
    pal.setColor(QPalette.ColorRole.WindowText, QColor("#1f2328"))
    pal.setColor(QPalette.ColorRole.Base, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#f8f9fb"))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor("#1f2328"))
    pal.setColor(QPalette.ColorRole.Text, QColor("#1f2328"))
    pal.setColor(QPalette.ColorRole.Button, QColor("#e5e7eb"))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor("#1f2328"))
    pal.setColor(QPalette.ColorRole.BrightText, QColor("#000000"))
    pal.setColor(QPalette.ColorRole.Link, QColor("#2563eb"))
    pal.setColor(QPalette.ColorRole.Highlight, QColor("#2563eb"))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#6b7280"))
    pal.setColor(QPalette.ColorRole.Light, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.Midlight, QColor("#ebedf0"))
    pal.setColor(QPalette.ColorRole.Mid, QColor("#d1d5db"))
    pal.setColor(QPalette.ColorRole.Dark, QColor("#9ca3af"))
    pal.setColor(QPalette.ColorRole.Shadow, QColor("#6b7280"))

    disabled_text = QColor("#9ca3af")
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
    ):
        pal.setColor(QPalette.ColorGroup.Disabled, role, disabled_text)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Button, QColor("#edf0f3"))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Base, QColor("#f3f4f6"))
    return pal


def resolve_effective_theme(theme: str, app: QApplication | None = None) -> str:
    """Resolve 'auto' | 'light' | 'dark' into concrete 'light' or 'dark'."""
    norm = (theme or "auto").strip().lower()
    if norm in ("light", "dark"):
        return norm
    inst = app if app is not None else QApplication.instance()
    if isinstance(inst, QApplication):
        hints = inst.styleHints()
        if hasattr(hints, "colorScheme"):
            scheme = hints.colorScheme()
            if scheme == Qt.ColorScheme.Light:
                return "light"
            if scheme == Qt.ColorScheme.Dark:
                return "dark"
        return "dark" if inst.palette().color(QPalette.ColorRole.Window).lightness() < 128 else "light"
    return "dark"


def is_dark_theme(app: QApplication | None = None) -> bool:
    """Return True if the active application palette is dark."""
    inst = app if app is not None else QApplication.instance()
    if isinstance(inst, QApplication):
        return inst.palette().color(QPalette.ColorRole.Window).lightness() < 128
    return True


def muted_text_hex(app: QApplication | None = None) -> str:
    """Return a readable muted text color for the current light or dark theme."""
    return "#9aa0a6" if is_dark_theme(app) else "#5f6368"


def apply_app_theme(app: QApplication | None, theme: str = "auto") -> str:
    """Apply 'auto', 'light', or 'dark' theme to QApplication and return effective theme."""
    norm = (theme or "auto").strip().lower()
    if norm not in ("auto", "light", "dark"):
        norm = "auto"
    if app is None:
        return "dark" if norm == "dark" else "light"

    hints = app.styleHints()
    if hasattr(hints, "setColorScheme"):
        if norm == "light":
            hints.setColorScheme(Qt.ColorScheme.Light)
        elif norm == "dark":
            hints.setColorScheme(Qt.ColorScheme.Dark)
        else:
            hints.setColorScheme(Qt.ColorScheme.Unknown)

    effective = resolve_effective_theme(norm, app)
    pal = build_dark_palette() if effective == "dark" else build_light_palette()
    app.setPalette(pal)
    app.setProperty("pscEffectiveTheme", effective)
    app.setProperty("pscThemeSetting", norm)

    from .icons import clear_icon_cache

    clear_icon_cache()

    if effective == "dark":
        theme_qss = (
            f"{_THEME_QSS_MARKER}\n"
            "QToolTip { color: #e8eaed; background-color: #2b2d32; border: 1px solid #454954; }"
        )
    else:
        theme_qss = (
            f"{_THEME_QSS_MARKER}\n"
            "QToolTip { color: #1f2328; background-color: #ffffff; border: 1px solid #cbd5e1; }"
        )

    existing = app.styleSheet() or ""
    if _THEME_QSS_MARKER in existing:
        existing = existing.split(_THEME_QSS_MARKER, 1)[0].rstrip()
    if "combobox-popup:" not in existing:
        sep = "\n" if existing and not existing.endswith("\n") else ""
        existing = f"{existing}{sep}{_COMBOBOX_POPUP_QSS}"
    app.setStyleSheet(f"{existing}\n{theme_qss}")
    return effective


def apply_app_style(
    app: QApplication | None,
    *,
    set_fusion: bool = False,
    theme: str | None = None,
) -> None:
    """Ensure Fusion style (at startup), literal ``&``, classic QComboBox popups, and theme."""
    if app is None:
        return
    if set_fusion:
        app.setStyle("Fusion")
    if not app.property(_STYLE_FLAG):
        app.setStyle(NoMnemonicProxyStyle(app.style().name()))
        app.setProperty(_STYLE_FLAG, True)
    if theme is not None:
        apply_app_theme(app, theme)
    else:
        existing = app.styleSheet() or ""
        if "combobox-popup:" not in existing:
            sep = "\n" if existing and not existing.endswith("\n") else ""
            app.setStyleSheet(f"{existing}{sep}{_COMBOBOX_POPUP_QSS}")
