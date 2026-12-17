"""Application-wide Qt style overrides for RetroArch Companion."""

from __future__ import annotations

import re

from PyQt6.QtCore import Qt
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


def apply_app_style(app: QApplication | None, *, set_fusion: bool = False) -> None:
    """Ensure Fusion style (at startup), literal ``&`` and classic QComboBox popups."""
    if app is None:
        return
    if set_fusion:
        app.setStyle("Fusion")
    if not app.property(_STYLE_FLAG):
        app.setStyle(NoMnemonicProxyStyle(app.style().name()))
        app.setProperty(_STYLE_FLAG, True)
    existing = app.styleSheet() or ""
    if "combobox-popup:" not in existing:
        sep = "\n" if existing and not existing.endswith("\n") else ""
        app.setStyleSheet(f"{existing}{sep}{_COMBOBOX_POPUP_QSS}")
