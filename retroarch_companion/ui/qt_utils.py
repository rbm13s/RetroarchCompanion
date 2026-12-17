"""Shared Qt lifecycle, thread cleanup, path opening, and HTML escaping helpers."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import html
from pathlib import Path
import re
from weakref import WeakKeyDictionary

from PyQt6.QtCore import QItemSelectionModel, QThread, QUrl, Qt
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QHeaderView, QMessageBox, QTableWidget, QTableWidgetItem, QWidget

# Keeps detached running workers alive until their QThread.finished fires so Qt never
# aborts with "QThread: Destroyed while thread is still running" on dialog close.
_DETACHED_THREADS: set[QThread] = set()


def stop_worker_safely(worker: QThread | None, timeout_ms: int = 2000) -> None:
    """Cooperatively stop a QThread, disconnect signals, and detach if still running."""
    if worker is None:
        return

    cancel_fn = getattr(worker, "cancel", None)
    if callable(cancel_fn):
        try:
            cancel_fn()
        except Exception:
            pass

    if not worker.isRunning():
        try:
            worker.deleteLater()
        except RuntimeError:
            pass
        return

    # Disconnect all widget/parent slots so signals cannot hit a closing dialog.
    try:
        worker.disconnect()
    except (TypeError, RuntimeError):
        pass

    try:
        worker.wait(timeout_ms)
    except RuntimeError:
        return

    if not worker.isRunning():
        try:
            worker.deleteLater()
        except RuntimeError:
            pass
        return

    # Thread is still blocked on network/IO; detach from closing parent until finished.
    try:
        worker.setParent(None)
    except RuntimeError:
        return
    _DETACHED_THREADS.add(worker)

    def _cleanup() -> None:
        _DETACHED_THREADS.discard(worker)
        try:
            worker.deleteLater()
        except RuntimeError:
            pass

    worker.finished.connect(_cleanup)
    if not worker.isRunning():
        _cleanup()


def open_local_path(path: Path) -> bool:
    """Open a local file or directory using the OS file manager cross-platform."""
    return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path)))))


def escape_html(text: str) -> str:
    """Escape dynamic text before interpolating into Qt rich-text HTML."""
    return html.escape(text, quote=True)


def confirm_destructive(parent: QWidget | None, title: str, message: str) -> bool:
    """Show a Yes/No confirmation prompt for destructive actions, defaulting to No."""
    reply = QMessageBox.question(
        parent,
        title,
        message,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return reply == QMessageBox.StandardButton.Yes


def configure_resizable_table(
    table: QTableWidget,
    widths: Sequence[int | None] | None = None,
    *,
    min_width: int = 36,
    stretch_last: bool = False,
    sortable: bool = True,
    on_sort: Callable[[list[int]], None] | None = None,
    pinned_bottom_rows: int | None = None,
) -> None:
    """Enable Excel-like interactive column resizing and optional header click-to-sort."""
    hdr = table.horizontalHeader()
    hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    for col in range(table.columnCount()):
        hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
    hdr.setMinimumSectionSize(min_width)
    hdr.setStretchLastSection(stretch_last)
    hdr.setCascadingSectionResizes(False)

    if widths is not None:
        for col, width in enumerate(widths):
            if col < table.columnCount() and width is not None and width > 0:
                hdr.resizeSection(col, width)

    if not hdr.property("_psc_resizable_connected"):
        hdr.sectionHandleDoubleClicked.connect(table.resizeColumnToContents)
        hdr.setProperty("_psc_resizable_connected", True)

    state = _TABLE_SORT_STATES.get(table)
    if state is None:
        state = _TableSortState()
        _TABLE_SORT_STATES[table] = state
    if on_sort is not None:
        state.on_sort = on_sort
    if pinned_bottom_rows is not None:
        state.pinned_bottom_rows = max(0, int(pinned_bottom_rows))

    hdr.setSectionsClickable(sortable)
    hdr.setSortIndicatorShown(sortable)
    if not hdr.property("_psc_sortable_connected"):
        hdr.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        hdr.sectionClicked.connect(lambda col, t=table: sort_table_by_column(t, col))
        hdr.setProperty("_psc_sortable_connected", True)


_BYTE_SIZE_RE = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s*(B|KB|MB|GB|TB|Б|КБ|МБ|ГБ|ТБ)\b",
    re.IGNORECASE,
)
_SIZE_MULTIPLIERS: dict[str, float] = {
    "b": 1.0,
    "б": 1.0,
    "kb": 1024.0,
    "кб": 1024.0,
    "mb": 1024.0**2,
    "мб": 1024.0**2,
    "gb": 1024.0**3,
    "гб": 1024.0**3,
    "tb": 1024.0**4,
    "тб": 1024.0**4,
}
_NAT_SPLIT_RE = re.compile(r"(\d+)")


@dataclass
class _TableSortState:
    on_sort: Callable[[list[int]], None] | None = None
    pinned_bottom_rows: int = 0
    last_col: int = -1
    last_order: Qt.SortOrder = Qt.SortOrder.AscendingOrder


_TABLE_SORT_STATES: WeakKeyDictionary[QTableWidget, _TableSortState] = WeakKeyDictionary()


def _cell_sort_key(item: QTableWidgetItem | None) -> tuple:
    """Return a comparable key for QTableWidgetItem (checkbox, byte sizes, or natural text)."""
    if item is None:
        return (2,)
    text = item.text() or ""
    stripped = text.strip()
    if not stripped and bool(item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
        return (0, 0 if item.checkState() == Qt.CheckState.Checked else 1)

    m = _BYTE_SIZE_RE.match(text)
    if m:
        unit = m.group(2).casefold()
        mult = _SIZE_MULTIPLIERS.get(unit, 1.0)
        return (0, float(m.group(1)) * mult)

    parts = tuple(
        (0, int(part)) if part.isdigit() else (1, part)
        for part in _NAT_SPLIT_RE.split(stripped.casefold())
        if part
    )
    return (1, parts)


def reorder_list_inplace(items: list, perm: Sequence[int]) -> None:
    """Reorder a backing Python list in-place according to a row permutation."""
    if len(items) == len(perm):
        items[:] = [items[i] for i in perm]


def sort_table_by_column(
    table: QTableWidget,
    col: int,
    order: Qt.SortOrder | None = None,
) -> list[int]:
    """Sort table rows by column (ascending/descending) and invoke any registered backing sync."""
    hdr = table.horizontalHeader()
    if not hdr.sectionsClickable() or col < 0 or col >= table.columnCount():
        return list(range(table.rowCount()))

    state = _TABLE_SORT_STATES.get(table)
    if state is None:
        state = _TableSortState()
        _TABLE_SORT_STATES[table] = state

    if order is None:
        if state.last_col == col:
            order = (
                Qt.SortOrder.DescendingOrder
                if state.last_order == Qt.SortOrder.AscendingOrder
                else Qt.SortOrder.AscendingOrder
            )
        else:
            order = Qt.SortOrder.AscendingOrder

    state.last_col = col
    state.last_order = order
    hdr.setSortIndicatorShown(True)
    hdr.setSortIndicator(col, order)

    sortable_count = max(0, table.rowCount() - state.pinned_bottom_rows)
    if sortable_count <= 1:
        return list(range(sortable_count))

    perm = sorted(
        range(sortable_count),
        key=lambda r: _cell_sort_key(table.item(r, col)),
        reverse=(order == Qt.SortOrder.DescendingOrder),
    )
    if perm == list(range(sortable_count)):
        return perm

    sel_model = table.selectionModel()
    selected_rows = (
        sorted({idx.row() for idx in sel_model.selectedRows() if idx.row() < sortable_count})
        if sel_model is not None
        else []
    )
    cur_row = table.currentRow()
    cur_col = table.currentColumn()
    col_count = table.columnCount()

    was_blocked = table.signalsBlocked()
    table.blockSignals(True)
    table.setUpdatesEnabled(False)
    try:
        rows_items: list[list[QTableWidgetItem | None]] = [
            [table.takeItem(r, c) for c in range(col_count)]
            for r in range(sortable_count)
        ]
        for new_r, old_r in enumerate(perm):
            row_cells = rows_items[old_r]
            for c, cell in enumerate(row_cells):
                if cell is not None:
                    table.setItem(new_r, c, cell)

        inv = {old_r: new_r for new_r, old_r in enumerate(perm)}
        if sel_model is not None:
            sel_model.clearSelection()
            for old_r in selected_rows:
                new_r = inv.get(old_r)
                if new_r is not None:
                    sel_model.select(
                        table.model().index(new_r, 0),
                        QItemSelectionModel.SelectionFlag.Select
                        | QItemSelectionModel.SelectionFlag.Rows,
                    )
        if 0 <= cur_row < sortable_count and cur_row in inv:
            table.setCurrentCell(
                inv[cur_row],
                max(0, cur_col),
                QItemSelectionModel.SelectionFlag.Current,
            )
    finally:
        table.setUpdatesEnabled(True)
        table.blockSignals(was_blocked)

    if state.on_sort is not None:
        state.on_sort(perm)
    return perm
