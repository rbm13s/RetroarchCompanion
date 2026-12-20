"""Searchable, generously sized QComboBox with live substring filtering in its popup."""

from __future__ import annotations

import time

from PyQt6.QtCore import (
    QEvent,
    QModelIndex,
    QPoint,
    QRect,
    QSize,
    QSortFilterProxyModel,
    Qt,
)
from PyQt6.QtGui import QFontMetrics, QKeyEvent
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFrame,
    QLineEdit,
    QListView,
    QStyledItemDelegate,
    QVBoxLayout,
)

from ..i18n import tr
from .icons import fa_icon


class _SearchableItemDelegate(QStyledItemDelegate):
    """Ensure generous row height for SearchableComboBox items without clipping glyphs."""

    def sizeHint(self, option, index) -> QSize:
        sz = super().sizeHint(option, index)
        if index.data(Qt.ItemDataRole.AccessibleDescriptionRole) == "separator":
            return QSize(sz.width(), max(8, sz.height()))
        fm_h = option.fontMetrics.height()
        return QSize(sz.width() + 12, max(sz.height(), fm_h + 10, 26))


class _SubstringFilterProxyModel(QSortFilterProxyModel):
    """Case-insensitive multi-token substring filter for QComboBox item models."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._tokens: list[str] = []

    def set_filter_text(self, text: str) -> None:
        tokens = text.strip().casefold().split()
        if tokens != self._tokens:
            self._tokens = tokens
            self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        model = self.sourceModel()
        if model is None:
            return True
        idx = model.index(source_row, self.filterKeyColumn(), source_parent)
        if idx.data(Qt.ItemDataRole.AccessibleDescriptionRole) == "separator":
            return not self._tokens
        if not self._tokens:
            return True
        text = str(idx.data(Qt.ItemDataRole.DisplayRole) or "").casefold()
        return all(tok in text for tok in self._tokens)


class SearchableComboBox(QComboBox):
    """Drop-in QComboBox replacement with a larger popup and live substring search field."""

    _MIN_POPUP_WIDTH = 340
    _MAX_POPUP_WIDTH = 760
    _MIN_POPUP_ROWS = 18
    _MAX_POPUP_HEIGHT = 500

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._popup: QFrame | None = None
        self._search_edit: QLineEdit | None = None
        self._list_view: QListView | None = None
        self._proxy: _SubstringFilterProxyModel | None = None
        self._popup_closed_at: float = 0.0

    def _ensure_popup(self) -> None:
        if self._popup is not None:
            return

        popup = QFrame(self, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        popup.setFrameShape(QFrame.Shape.StyledPanel)
        popup.setFrameShadow(QFrame.Shadow.Raised)
        popup.setObjectName("searchableComboPopup")
        popup.installEventFilter(self)

        layout = QVBoxLayout(popup)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        search_edit = QLineEdit(popup)
        search_edit.setClearButtonEnabled(True)
        search_edit.addAction(
            fa_icon("magnifying-glass", "primary"),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        search_edit.setPlaceholderText(tr("Фильтр списка..."))
        search_edit.textChanged.connect(self._on_search_changed)
        search_edit.installEventFilter(self)
        layout.addWidget(search_edit)

        proxy = _SubstringFilterProxyModel(popup)
        proxy.setSourceModel(self.model())

        list_view = QListView(popup)
        list_view.setModel(proxy)
        list_view.setUniformItemSizes(False)
        list_view.setItemDelegate(_SearchableItemDelegate(list_view))
        list_view.setSpacing(0)
        list_view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        list_view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        list_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        list_view.setStyleSheet("QListView::item { padding: 0px 6px; }")
        list_view.clicked.connect(self._on_list_clicked)
        list_view.installEventFilter(self)
        layout.addWidget(list_view, 1)

        self._popup = popup
        self._search_edit = search_edit
        self._proxy = proxy
        self._list_view = list_view

    def showPopup(self) -> None:
        if (time.monotonic() - self._popup_closed_at) < 0.15:
            return
        self._ensure_popup()
        assert self._popup is not None
        assert self._search_edit is not None
        assert self._list_view is not None
        assert self._proxy is not None

        if self._proxy.sourceModel() is not self.model():
            self._proxy.setSourceModel(self.model())

        self._search_edit.setPlaceholderText(tr("Фильтр списка..."))
        self._search_edit.blockSignals(True)
        self._search_edit.clear()
        self._search_edit.blockSignals(False)
        self._proxy.set_filter_text("")

        screen = QApplication.screenAt(self.mapToGlobal(QPoint(0, 0))) or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else QRect(0, 0, 1280, 800)

        fm = QFontMetrics(self._list_view.font())
        sample_count = min(self.count(), 250)
        max_text_w = 0
        for row in range(sample_count):
            w = fm.horizontalAdvance(self.itemText(row))
            if w > max_text_w:
                max_text_w = w

        popup_w = max(
            self.width(),
            min(self._MAX_POPUP_WIDTH, max(self._MIN_POPUP_WIDTH, max_text_w + 60)),
        )
        popup_w = min(popup_w, max(160, avail.width() - 24))

        row_h = max(26, fm.height() + 10)
        if self._proxy.rowCount() > 0:
            actual_row_h = self._list_view.sizeHintForRow(0)
            if actual_row_h > 0:
                row_h = actual_row_h
        visible_rows = min(max(self.maxVisibleItems(), self._MIN_POPUP_ROWS), max(1, self.count()))
        search_h = max(28, self._search_edit.sizeHint().height())
        margins = self._popup.layout().contentsMargins() if self._popup.layout() else None
        margin_v = (margins.top() + margins.bottom()) if margins else 12
        spacing_v = self._popup.layout().spacing() if self._popup.layout() else 6
        frame_v = self._popup.frameWidth() * 2 + self._list_view.frameWidth() * 2 + 4
        popup_h = min(
            self._MAX_POPUP_HEIGHT,
            max(80, visible_rows * row_h + search_h + margin_v + spacing_v + frame_v),
        )
        popup_h = min(popup_h, max(80, int(avail.height() * 0.65)))

        pos_below = self.mapToGlobal(QPoint(0, self.height()))
        pos_above = self.mapToGlobal(QPoint(0, 0))
        space_below = avail.bottom() - pos_below.y()
        space_above = pos_above.y() - avail.top()
        if space_below < popup_h and space_above > space_below:
            y = max(avail.top(), pos_above.y() - popup_h)
        else:
            y = min(pos_below.y(), max(avail.top(), avail.bottom() - popup_h))

        x = min(max(avail.left(), pos_below.x()), max(avail.left(), avail.right() - popup_w))
        self._popup.setGeometry(x, y, popup_w, popup_h)

        cur_src = self.model().index(self.currentIndex(), self.modelColumn())
        cur_proxy = self._proxy.mapFromSource(cur_src) if cur_src.isValid() else QModelIndex()
        if cur_proxy.isValid():
            self._list_view.setCurrentIndex(cur_proxy)
            if self.count() > visible_rows:
                self._list_view.scrollTo(cur_proxy, QAbstractItemView.ScrollHint.PositionAtCenter)
            else:
                self._list_view.scrollToTop()
        else:
            self._highlight_first_enabled()

        self._popup.show()
        self._search_edit.setFocus(Qt.FocusReason.PopupFocusReason)

    def hidePopup(self) -> None:
        if self._popup is not None and self._popup.isVisible():
            self._popup.hide()
        self._popup_closed_at = time.monotonic()

    def _on_search_changed(self, text: str) -> None:
        if self._proxy is None:
            return
        self._proxy.set_filter_text(text)
        self._highlight_first_enabled()

    def _is_row_selectable(self, proxy_idx: QModelIndex) -> bool:
        if not proxy_idx.isValid():
            return False
        if proxy_idx.data(Qt.ItemDataRole.AccessibleDescriptionRole) == "separator":
            return False
        return bool(proxy_idx.flags() & Qt.ItemFlag.ItemIsEnabled)

    def _highlight_first_enabled(self) -> None:
        if self._list_view is None or self._proxy is None:
            return
        for row in range(self._proxy.rowCount()):
            idx = self._proxy.index(row, self.modelColumn())
            if self._is_row_selectable(idx):
                self._list_view.setCurrentIndex(idx)
                self._list_view.scrollTo(idx)
                return
        self._list_view.setCurrentIndex(QModelIndex())

    def _move_highlight(self, delta: int) -> None:
        if self._list_view is None or self._proxy is None:
            return
        total = self._proxy.rowCount()
        if total <= 0:
            return
        cur = self._list_view.currentIndex()
        row = cur.row() if cur.isValid() else (-1 if delta > 0 else total)
        step = 1 if delta > 0 else -1
        steps_left = abs(delta)
        pos = row
        last_valid: QModelIndex | None = None
        while 0 <= pos + step < total:
            pos += step
            cand = self._proxy.index(pos, self.modelColumn())
            if self._is_row_selectable(cand):
                last_valid = cand
                steps_left -= 1
                if steps_left <= 0:
                    break
        if last_valid is not None:
            self._list_view.setCurrentIndex(last_valid)
            self._list_view.scrollTo(last_valid)

    def _select_proxy_index(self, proxy_idx: QModelIndex) -> bool:
        if self._proxy is None or not self._is_row_selectable(proxy_idx):
            return False
        src_idx = self._proxy.mapToSource(proxy_idx)
        if not src_idx.isValid():
            return False
        source_row = src_idx.row()
        self.hidePopup()
        self.setCurrentIndex(source_row)
        self.activated.emit(source_row)
        return True

    def _on_list_clicked(self, proxy_idx: QModelIndex) -> None:
        self._select_proxy_index(proxy_idx)

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()
        if obj is self._popup and etype == QEvent.Type.Hide:
            self._popup_closed_at = time.monotonic()
            return False

        if etype == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            key = event.key()
            if obj is self._search_edit:
                if key == Qt.Key.Key_Down:
                    self._move_highlight(1)
                    return True
                if key == Qt.Key.Key_Up:
                    self._move_highlight(-1)
                    return True
                if key == Qt.Key.Key_PageDown:
                    self._move_highlight(10)
                    return True
                if key == Qt.Key.Key_PageUp:
                    self._move_highlight(-10)
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    cur = self._list_view.currentIndex() if self._list_view else QModelIndex()
                    if not self._select_proxy_index(cur):
                        self._highlight_first_enabled()
                        cur2 = self._list_view.currentIndex() if self._list_view else QModelIndex()
                        if not self._select_proxy_index(cur2):
                            self.hidePopup()
                    return True
                if key == Qt.Key.Key_Escape:
                    self.hidePopup()
                    return True
            elif obj is self._list_view:
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self._select_proxy_index(self._list_view.currentIndex())
                    return True
                if key == Qt.Key.Key_Escape:
                    self.hidePopup()
                    return True

        return super().eventFilter(obj, event)
