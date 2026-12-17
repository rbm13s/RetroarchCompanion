"""Dialog showing per-playlist and total disk usage for thumbnails and overlays."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..i18n import tr
from ..models import (
    OverlayTotalDiskStats,
    PlaylistInfo,
    PlaylistThumbDiskStats,
    format_bytes,
)
from .icons import fa_icon
from .qt_utils import configure_resizable_table


def _fmt_cell(num_bytes: int, files: int | None = None) -> str:
    if files is None:
        return format_bytes(num_bytes)
    return f"{format_bytes(num_bytes)} ({files})"


def _make_item(text: str, align_right: bool = False, bold: bool = False) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    if align_right:
        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    if bold:
        font = item.font()
        font.setBold(True)
        item.setFont(font)
    return item


class DiskStatsDialog(QDialog):
    """Modal summary of disk space occupied by thumbnails and overlays."""

    def __init__(
        self,
        playlists: list[PlaylistInfo],
        thumb_stats: dict[str, PlaylistThumbDiskStats],
        overlay_stats: OverlayTotalDiskStats | None,
        initial_tab: int = 0,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.playlists = playlists
        self.thumb_stats = thumb_stats
        self.overlay_stats = overlay_stats

        self.setWindowTitle(tr("Статистика места на диске"))
        self.setWindowIcon(fa_icon("chart-pie", "primary"))
        self.resize(860, 520)

        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_thumbs_tab()
        self._build_overlays_tab()
        self.tabs.setCurrentIndex(1 if initial_tab == 1 else 0)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        root.addLayout(btn_row)

    def _build_thumbs_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        self.thumbs_table = QTableWidget(0, 6)
        self.thumbs_table.setHorizontalHeaderLabels(
            [tr("Плейлист"), tr("Игр"), "Snaps", "Titles", "Boxarts", tr("Всего")]
        )
        self.thumbs_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.thumbs_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.thumbs_table,
            [240, 70, 120, 120, 120, 130],
            pinned_bottom_rows=1,
        )

        tot_games = 0
        tot_snaps_b = tot_snaps_f = 0
        tot_titles_b = tot_titles_f = 0
        tot_box_b = tot_box_f = 0

        row_count = len(self.playlists) + (1 if self.playlists else 0)
        self.thumbs_table.setUpdatesEnabled(False)
        try:
            self.thumbs_table.setRowCount(row_count)

            for row, pl in enumerate(self.playlists):
                st = self.thumb_stats.get(pl.name) or PlaylistThumbDiskStats(pl.name)
                tot_games += len(pl.games)
                tot_snaps_b += st.snaps_bytes
                tot_snaps_f += st.snaps_files
                tot_titles_b += st.titles_bytes
                tot_titles_f += st.titles_files
                tot_box_b += st.boxarts_bytes
                tot_box_f += st.boxarts_files

                self.thumbs_table.setItem(row, 0, _make_item(pl.name))
                self.thumbs_table.setItem(row, 1, _make_item(str(len(pl.games)), align_right=True))
                self.thumbs_table.setItem(
                    row, 2, _make_item(_fmt_cell(st.snaps_bytes, st.snaps_files), align_right=True)
                )
                self.thumbs_table.setItem(
                    row, 3, _make_item(_fmt_cell(st.titles_bytes, st.titles_files), align_right=True)
                )
                self.thumbs_table.setItem(
                    row, 4, _make_item(_fmt_cell(st.boxarts_bytes, st.boxarts_files), align_right=True)
                )
                self.thumbs_table.setItem(
                    row,
                    5,
                    _make_item(_fmt_cell(st.total_bytes, st.total_files), align_right=True, bold=True),
                )

            if self.playlists:
                r = len(self.playlists)
                grand_b = tot_snaps_b + tot_titles_b + tot_box_b
                grand_f = tot_snaps_f + tot_titles_f + tot_box_f
                self.thumbs_table.setItem(r, 0, _make_item(tr("ИТОГО (все плейлисты)"), bold=True))
                self.thumbs_table.setItem(r, 1, _make_item(str(tot_games), align_right=True, bold=True))
                self.thumbs_table.setItem(
                    r, 2, _make_item(_fmt_cell(tot_snaps_b, tot_snaps_f), align_right=True, bold=True)
                )
                self.thumbs_table.setItem(
                    r, 3, _make_item(_fmt_cell(tot_titles_b, tot_titles_f), align_right=True, bold=True)
                )
                self.thumbs_table.setItem(
                    r, 4, _make_item(_fmt_cell(tot_box_b, tot_box_f), align_right=True, bold=True)
                )
                self.thumbs_table.setItem(
                    r, 5, _make_item(_fmt_cell(grand_b, grand_f), align_right=True, bold=True)
                )
        finally:
            self.thumbs_table.setUpdatesEnabled(True)

        layout.addWidget(self.thumbs_table, 1)
        note = QLabel(
            tr("В скобках указано количество непустых PNG-файлов в соответствующей папке плейлиста.")
        )
        note.setStyleSheet("color: #aaa; font-size: 11px;")
        layout.addWidget(note)
        self.tabs.addTab(tab, fa_icon("images", "primary"), tr("Эскизы (Thumbnails)"))

    def _build_overlays_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        self.overlays_table = QTableWidget(0, 6)
        self.overlays_table.setHorizontalHeaderLabels(
            [
                tr("Плейлист"),
                tr("Ядро / Папка"),
                tr("Без конфига"),
                "GameBezels",
                tr("Конфиги (.cfg)"),
                tr("Всего"),
            ]
        )
        self.overlays_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.overlays_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.overlays_table,
            [190, 170, 100, 130, 120, 100],
            pinned_bottom_rows=1,
        )

        stats = self.overlay_stats
        if stats is None or not stats.per_playlist:
            info = QLabel(tr("Статистика оверлеев ещё рассчитывается или плейлисты отсутствуют."))
            info.setStyleSheet("color: #aaa;")
            layout.addWidget(info)
            layout.addWidget(self.overlays_table, 1)
            self.tabs.addTab(tab, fa_icon("tv", "accent"), tr("Оверлеи (GameBezels)"))
            return

        items = list(stats.per_playlist.values())
        self.overlays_table.setUpdatesEnabled(False)
        try:
            self.overlays_table.setRowCount(len(items) + 1)
            tot_missing = 0
            for row, st in enumerate(items):
                tot_missing += st.missing_configs
                self.overlays_table.setItem(row, 0, _make_item(st.playlist_name))
                self.overlays_table.setItem(
                    row, 1, _make_item(f"{st.core_dir} / {st.bezels_subdir}")
                )
                self.overlays_table.setItem(
                    row, 2, _make_item(f"{st.missing_configs} / {st.total_games}", align_right=True)
                )
                self.overlays_table.setItem(
                    row, 3, _make_item(_fmt_cell(st.bezels_bytes, st.bezels_files), align_right=True)
                )
                self.overlays_table.setItem(
                    row, 4, _make_item(_fmt_cell(st.configs_bytes, st.configs_files), align_right=True)
                )
                self.overlays_table.setItem(
                    row, 5, _make_item(format_bytes(st.total_bytes), align_right=True, bold=True)
                )

            r = len(items)
            self.overlays_table.setItem(
                r, 0, _make_item(tr("ИТОГО (все платформы, без дублей)"), bold=True)
            )
            self.overlays_table.setItem(r, 1, _make_item("—", align_right=True, bold=True))
            self.overlays_table.setItem(r, 2, _make_item(str(tot_missing), align_right=True, bold=True))
            self.overlays_table.setItem(
                r,
                3,
                _make_item(
                    _fmt_cell(stats.total_bezels_bytes, stats.total_bezels_files),
                    align_right=True,
                    bold=True,
                ),
            )
            self.overlays_table.setItem(
                r,
                4,
                _make_item(
                    _fmt_cell(stats.total_configs_bytes, stats.total_configs_files),
                    align_right=True,
                    bold=True,
                ),
            )
            self.overlays_table.setItem(
                r, 5, _make_item(format_bytes(stats.total_bytes), align_right=True, bold=True)
            )
        finally:
            self.overlays_table.setUpdatesEnabled(True)

        layout.addWidget(self.overlays_table, 1)
        note = QLabel(
            tr(
                "Общий итог учитывает каждую папку GameBezels и папку конфигов ядра один раз "
                "(если несколько плейлистов используют общую систему или ядро)."
            )
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #aaa; font-size: 11px;")
        layout.addWidget(note)
        self.tabs.addTab(tab, fa_icon("tv", "accent"), tr("Оверлеи (GameBezels)"))
