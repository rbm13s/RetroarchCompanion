"""Tests verifying consistent layout and control placement across workspace tabs."""

from __future__ import annotations

from pathlib import Path

import pytest
from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication, QHeaderView, QTableWidget, QWidget

from retroarch_companion.config import AppConfig
from retroarch_companion.libretro_client import LibretroClient
from retroarch_companion.models import MissingReportEntry, PlaylistInfo
from retroarch_companion.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp():
    """Ensure a QApplication exists in offscreen mode for UI geometry checks."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(["pytest-ui-consistency"])
    return app


def _pos_in(widget: QWidget, root: QWidget) -> QPoint:
    """Return top-left coordinates of widget mapped into root's coordinate space."""
    return widget.mapTo(root, QPoint(0, 0))


def test_workspace_tabs_share_consistent_control_zones(qapp, tmp_path: Path):
    """All 4 main tabs follow the same Row 1 (context+refresh) -> Row 2 (bulk) -> Search/Filter -> Actions/Bottom zones."""
    ra_dir = tmp_path / "retroarch_ui"
    (ra_dir / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra_dir), ui_mode="pro")

    win = MainWindow(config=cfg)
    try:
        win.resize(1360, 840)
        win.show()
        qapp.processEvents()

        # Tab 0: Thumbnails
        thumbs_tab = win.mode_tabs.widget(0)
        win.mode_tabs.setCurrentIndex(0)
        qapp.processEvents()

        t_pl = _pos_in(win.playlist_combo, thumbs_tab)
        t_stats = _pos_in(win.btn_disk_stats, thumbs_tab)
        t_ref = _pos_in(win.btn_refresh_index, thumbs_tab)
        t_bulk = _pos_in(win.btn_dl_playlist, thumbs_tab)
        t_search = _pos_in(win.search_edit, thumbs_tab)
        t_filter = _pos_in(win.filter_combo, thumbs_tab)
        t_table = _pos_in(win.games_table, thumbs_tab)
        t_dl_one = _pos_in(win.btn_dl_game_missing, thumbs_tab)
        t_manual = _pos_in(win.btn_manual_match, thumbs_tab)
        t_open = _pos_in(win.btn_open_folder, thumbs_tab)

        # Row 1: playlist on left, disk stats -> refresh on top-right
        assert abs(t_pl.y() - t_ref.y()) <= 10
        assert t_pl.x() < t_stats.x() < t_ref.x()
        # Row 2: bulk actions below Row 1
        assert t_bulk.y() > t_pl.y()
        # Left pane: Search -> Filter directly above table
        assert abs(t_search.y() - t_filter.y()) <= 10
        assert t_search.x() < t_filter.x()
        assert t_search.y() < t_table.y()
        # Right pane: per-game actions above folder button; manual match after primary; folder right-aligned
        assert t_dl_one.x() < t_manual.x()
        assert t_dl_one.y() < t_open.y()
        assert win.btn_reset_match.parentWidget() is not win.info_group
        assert _pos_in(win.btn_reset_match, thumbs_tab).x() >= 0  # lives in game_actions row

        # Tab 1: Overlays
        ov_tab = win.overlay_panel
        win.mode_tabs.setCurrentIndex(1)
        qapp.processEvents()

        o_pl = _pos_in(ov_tab.playlist_combo, ov_tab)
        o_stats = _pos_in(ov_tab.btn_disk_stats, ov_tab)
        o_ref = _pos_in(ov_tab.btn_refresh, ov_tab)
        o_bulk = _pos_in(ov_tab.btn_bulk_bezel, ov_tab)
        o_fix_v = _pos_in(ov_tab.btn_fix_vertical, ov_tab)
        o_search = _pos_in(ov_tab.search_edit, ov_tab)
        o_filter = _pos_in(ov_tab.filter_combo, ov_tab)
        o_table = _pos_in(ov_tab.table, ov_tab)
        o_dup = _pos_in(ov_tab.btn_dup_one, ov_tab)
        o_pick = _pos_in(ov_tab.btn_pick_create, ov_tab)
        o_del = _pos_in(ov_tab.btn_delete_cfg, ov_tab)
        o_open_cfg = _pos_in(ov_tab.btn_open_cfg, ov_tab)
        o_open_bz = _pos_in(ov_tab.btn_open_bezels, ov_tab)

        # Row 1: playlist left, disk stats -> refresh top-right
        assert abs(o_pl.y() - o_ref.y()) <= 10
        assert o_pl.x() < o_stats.x() < o_ref.x()
        # Row 2: bulk actions (including fix_vertical) below Row 1
        assert o_bulk.y() > o_pl.y()
        assert abs(o_bulk.y() - o_fix_v.y()) <= 10
        # Left pane: Search -> Filter directly above table
        assert abs(o_search.y() - o_filter.y()) <= 10
        assert o_search.x() < o_filter.x()
        assert o_search.y() < o_table.y()
        # Right pane: per-game actions -> destructive on right, folder buttons below & right-aligned
        assert o_dup.x() < o_pick.x() < o_del.x()
        assert o_dup.y() < o_open_cfg.y()
        assert o_del.x() > ov_tab.table.width() + 100
        assert o_open_cfg.x() < o_open_bz.x()
        assert o_open_cfg.x() > ov_tab.width() * 0.6

        # Tab 2: Shaders
        sh_tab = win.shader_panel
        win.mode_tabs.setCurrentIndex(2)
        qapp.processEvents()

        s_info = _pos_in(sh_tab.global_info_lbl, sh_tab)
        s_ref = _pos_in(sh_tab.btn_refresh, sh_tab)
        s_gbox = _pos_in(sh_tab.global_box, sh_tab)
        s_en = _pos_in(sh_tab.btn_core_enable, sh_tab)
        s_dis = _pos_in(sh_tab.btn_core_disable, sh_tab)
        s_set = _pos_in(sh_tab.btn_core_set_preset, sh_tab)
        s_rst = _pos_in(sh_tab.btn_core_reset, sh_tab)
        s_del = _pos_in(sh_tab.btn_core_del_preset, sh_tab)
        s_status = _pos_in(sh_tab.status_lbl, sh_tab)

        # Row 1: global info left, refresh top-right above global_box
        assert sh_tab.btn_refresh.parentWidget() is sh_tab
        assert s_info.x() < s_ref.x()
        assert s_ref.y() < s_gbox.y()
        # Core actions: enable/disable & set_preset before reset & delete; status_lbl at bottom
        assert s_en.x() < s_dis.x() < s_set.x() < s_rst.x() < s_del.x()
        assert s_status.y() > _pos_in(sh_tab.cores_box, sh_tab).y()

        # Tab 3: Playlists
        pl_tab = win.playlist_panel
        win.mode_tabs.setCurrentIndex(3)
        qapp.processEvents()

        p_pl = _pos_in(pl_tab.playlist_combo, pl_tab)
        p_def_all = _pos_in(pl_tab.btn_apply_core_all, pl_tab)
        p_new = _pos_in(pl_tab.btn_new_pl, pl_tab)
        p_save = _pos_in(pl_tab.btn_save, pl_tab)
        p_rev = _pos_in(pl_tab.btn_revert, pl_tab)
        p_del_pl = _pos_in(pl_tab.btn_delete_pl, pl_tab)
        p_search = _pos_in(pl_tab.search_edit, pl_tab)
        p_filter = _pos_in(pl_tab.filter_combo, pl_tab)
        p_table = _pos_in(pl_tab.table, pl_tab)
        p_edit = _pos_in(pl_tab.btn_edit_item, pl_tab)
        p_set_core = _pos_in(pl_tab.btn_set_item_core, pl_tab)
        p_rm = _pos_in(pl_tab.btn_remove_items, pl_tab)
        p_status = _pos_in(pl_tab.status_lbl, pl_tab)

        # Row 1: playlist + default core
        assert abs(p_pl.y() - p_def_all.y()) <= 10
        assert p_pl.x() < p_def_all.x()
        # Row 2: bulk actions left, revert/delete right
        assert p_new.y() > p_pl.y()
        assert p_new.x() < p_save.x() < p_rev.x() < p_del_pl.x()
        # Row 3: Search -> Filter directly above table
        assert abs(p_search.y() - p_filter.y()) <= 10
        assert p_search.x() < p_filter.x()
        assert p_search.y() < p_table.y()
        # Row 5: per-item actions left, remove right; status_lbl at bottom
        assert p_edit.x() < p_set_core.x() < p_rm.x()
        assert p_status.y() > p_rm.y()
    finally:
        win.close()


def test_thumbnail_double_click_opens_manual_match_for_clicked_game(qapp, tmp_path: Path, monkeypatch):
    ra_dir = tmp_path / "retroarch_double_click"
    playlists_dir = ra_dir / "playlists"
    playlists_dir.mkdir(parents=True)
    (playlists_dir / "Test.lpl").write_text(
        '{"version":"1.5","items":[{"path":"/roms/one.rom","label":"One"},'
        '{"path":"/roms/two.rom","label":"Two"}]}',
        encoding="utf-8",
    )
    win = MainWindow(config=AppConfig(retroarch_dir=str(ra_dir)))
    called: list[str] = []
    monkeypatch.setattr(win, "_open_manual_match_dialog", lambda: called.append(win._current_game_selection()[2].label))
    try:
        win._rebuild_games_table()
        win.games_table.cellDoubleClicked.emit(1, 0)
        assert called == ["Two"]
    finally:
        win.close()


def test_no_non_interactive_table_resize_modes_in_ui_source():
    """No UI module may lock table columns to Stretch or ResizeToContents."""
    ui_dir = Path(__file__).resolve().parent.parent / "retroarch_companion" / "ui"
    offenders: list[str] = []
    for py_file in sorted(ui_dir.glob("*.py")):
        text = py_file.read_text(encoding="utf-8")
        if "ResizeMode.Stretch" in text or "ResizeMode.ResizeToContents" in text:
            offenders.append(py_file.name)
    assert offenders == [], f"Found locked header resize modes in: {offenders}"


def _assert_table_excel_resizable(table: QTableWidget) -> None:
    hdr = table.horizontalHeader()
    assert table.columnCount() >= 2
    for col in range(table.columnCount()):
        assert hdr.sectionResizeMode(col) == QHeaderView.ResizeMode.Interactive
    assert hdr.stretchLastSection() is False
    assert hdr.cascadingSectionResizes() is False
    assert hdr.sectionsClickable() is True
    assert hdr.isSortIndicatorShown() is True

    w0_before = hdr.sectionSize(0)
    w1_before = hdr.sectionSize(1)
    hdr.resizeSection(0, w0_before + 50)
    assert hdr.sectionSize(0) == w0_before + 50
    assert hdr.sectionSize(1) == w1_before


def test_all_tables_in_main_window_and_dialogs_support_excel_resize(qapp, tmp_path: Path):
    """All QTableWidgets in MainWindow tabs and dialogs allow independent border resizing."""
    from retroarch_companion.ui.backup_dialog import BackupDialog
    from retroarch_companion.ui.bios_dialog import BiosDialog
    from retroarch_companion.ui.cheat_dialog import CheatDialog
    from retroarch_companion.ui.cleanup_dialog import CleanupDialog
    from retroarch_companion.ui.disk_stats_dialog import DiskStatsDialog
    from retroarch_companion.ui.optimizer_dialog import OptimizerDialog
    from retroarch_companion.ui.profiles_dialog import ProfilesDialog
    from retroarch_companion.ui.remap_dialog import RemapDialog
    from retroarch_companion.ui.report_dialog import ReportDialog
    from retroarch_companion.ui.saves_dialog import SavesDialog
    from retroarch_companion.ui.settings_dialog import SettingsDialog

    ra_dir = tmp_path / "retroarch_tables"
    (ra_dir / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra_dir), ui_mode="pro")

    win = MainWindow(config=cfg)
    dialogs = [
        BiosDialog(ra_dir, []),
        SavesDialog(cfg),
        OptimizerDialog(ra_dir, []),
        RemapDialog(ra_dir, []),
        CheatDialog(ra_dir),
        ProfilesDialog(cfg),
        DiskStatsDialog([], {}, None),
        ReportDialog([], []),
        SettingsDialog(cfg, LibretroClient()),
        CleanupDialog(ra_dir, []),
        BackupDialog(ra_dir),
    ]
    try:
        main_tables = win.findChildren(QTableWidget)
        assert len(main_tables) == 5
        for tbl in main_tables:
            _assert_table_excel_resizable(tbl)

        for dlg in dialogs:
            dlg_tables = dlg.findChildren(QTableWidget)
            assert dlg_tables, f"Expected at least one table in {type(dlg).__name__}"
            for tbl in dlg_tables:
                _assert_table_excel_resizable(tbl)
    finally:
        win.close()
        for dlg in dialogs:
            dlg.close()


def test_header_click_sorting_natural_sizes_and_pinned_totals(qapp, tmp_path: Path):
    """Clicking headers toggles ascending/descending natural + byte-size sorting and keeps totals pinned."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QTableWidgetItem
    from retroarch_companion.ui.disk_stats_dialog import DiskStatsDialog
    from retroarch_companion.ui.qt_utils import configure_resizable_table

    tbl = QTableWidget(3, 2)
    tbl.setHorizontalHeaderLabels(["Game", "Size"])
    rows = [("game 10", "1.5 MB"), ("alpha 2", "900 KB"), ("Beta", "200 B")]
    for r, (name, sz) in enumerate(rows):
        tbl.setItem(r, 0, QTableWidgetItem(name))
        tbl.setItem(r, 1, QTableWidgetItem(sz))
    configure_resizable_table(tbl, [200, 120])

    hdr = tbl.horizontalHeader()
    hdr.sectionClicked.emit(0)
    assert [tbl.item(r, 0).text() for r in range(3)] == ["alpha 2", "Beta", "game 10"]
    assert hdr.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder

    hdr.sectionClicked.emit(0)
    assert [tbl.item(r, 0).text() for r in range(3)] == ["game 10", "Beta", "alpha 2"]
    assert hdr.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder

    hdr.sectionClicked.emit(1)
    assert [tbl.item(r, 1).text() for r in range(3)] == ["200 B", "900 KB", "1.5 MB"]
    hdr.sectionClicked.emit(1)
    assert [tbl.item(r, 1).text() for r in range(3)] == ["1.5 MB", "900 KB", "200 B"]

    # DiskStatsDialog keeps the summary row pinned at the bottom under both sort orders
    p1 = PlaylistInfo("Zeta", tmp_path / "Zeta.lpl")
    p2 = PlaylistInfo("Alpha", tmp_path / "Alpha.lpl")
    dlg = DiskStatsDialog([p1, p2], {}, None)
    try:
        t_hdr = dlg.thumbs_table.horizontalHeader()
        t_hdr.sectionClicked.emit(0)
        assert [dlg.thumbs_table.item(r, 0).text() for r in range(3)] == [
            "Alpha",
            "Zeta",
            dlg.thumbs_table.item(2, 0).text(),
        ]
        assert "ИТОГО" in dlg.thumbs_table.item(2, 0).text()
        t_hdr.sectionClicked.emit(0)
        assert [dlg.thumbs_table.item(r, 0).text() for r in range(2)] == ["Zeta", "Alpha"]
        assert "ИТОГО" in dlg.thumbs_table.item(2, 0).text()
    finally:
        dlg.close()


def test_table_sorting_keeps_backing_lists_and_row_maps_synced(qapp, tmp_path: Path):
    """Sorting MainWindow, PlaylistPanel, and ReportDialog syncs _row_by_game_idx and backing lists."""
    from retroarch_companion.ui.report_dialog import ReportDialog

    ra_dir = tmp_path / "ra_sort"
    pl_dir = ra_dir / "playlists"
    pl_dir.mkdir(parents=True)
    lpl = pl_dir / "Sony - PlayStation.lpl"
    lpl.write_text(
        '{"version": "1.5", "items": ['
        '{"path": "/roms/z.chd", "label": "Zebra", "core_path": "DETECT", "core_name": "DETECT"},'
        '{"path": "/roms/a.chd", "label": "Alundra", "core_path": "DETECT", "core_name": "DETECT"},'
        '{"path": "/roms/m.chd", "label": "Metal Gear", "core_path": "DETECT", "core_name": "DETECT"}'
        "]}",
        encoding="utf-8",
    )

    cfg = AppConfig(retroarch_dir=str(ra_dir), ui_mode="pro")
    win = MainWindow(config=cfg)
    try:
        # Tab 0: MainWindow.games_table
        g_hdr = win.games_table.horizontalHeader()
        g_hdr.sectionClicked.emit(0)
        assert [win.games_table.item(r, 0).text() for r in range(3)] == [
            "Alundra",
            "Metal Gear",
            "Zebra",
        ]
        assert win._row_by_game_idx == {1: 0, 2: 1, 0: 2}
        win.games_table.selectRow(0)
        qapp.processEvents()
        assert win.info_name_lbl.text() == "Alundra"

        g_hdr.sectionClicked.emit(0)
        assert [win.games_table.item(r, 0).text() for r in range(3)] == [
            "Zebra",
            "Metal Gear",
            "Alundra",
        ]
        assert win._row_by_game_idx == {0: 0, 2: 1, 1: 2}
        win.games_table.selectRow(0)
        qapp.processEvents()
        assert win.info_name_lbl.text() == "Zebra"

        # Tab 4: PlaylistPanel.table
        win.mode_tabs.setCurrentIndex(3)
        qapp.processEvents()
        pl_tab = win.playlist_panel
        pl_hdr = pl_tab.table.horizontalHeader()
        pl_hdr.sectionClicked.emit(1)
        assert [pl_tab.table.item(r, 1).text() for r in range(3)] == [
            "Alundra",
            "Metal Gear",
            "Zebra",
        ]
        assert pl_tab._visible_indices == [1, 2, 0]
        pl_tab.table.selectRow(0)
        qapp.processEvents()
        assert pl_tab.btn_move_up.isEnabled() is False
        assert pl_tab.btn_move_down.isEnabled() is False

        # Re-sorting ascending by '#' restores natural doc order and re-enables Move Up/Down
        pl_hdr.sectionClicked.emit(0)
        assert pl_tab._visible_indices == [0, 1, 2]
        assert pl_tab.btn_move_up.isEnabled() is True
    finally:
        win.close()

    # ReportDialog: double-clicking row after sort jumps using synced _filtered_local
    e_z = MissingReportEntry("PSX", 0, "Zeta", "/roms/z.chd", ["Snaps"], "missing")
    e_a = MissingReportEntry("PSX", 1, "Alpha", "/roms/a.chd", ["Snaps"], "missing")
    rep = ReportDialog([], [e_z, e_a])
    try:
        rep.tabs.setCurrentIndex(1)
        qapp.processEvents()
        jumped: list[tuple[str, int]] = []
        rep.jump_to_game.connect(lambda pl_name, idx: jumped.append((pl_name, idx)))
        r_hdr = rep.local_table.horizontalHeader()
        r_hdr.sectionClicked.emit(1)
        assert [rep.local_table.item(r, 1).text() for r in range(2)] == ["Alpha", "Zeta"]
        assert [e.game_label for e in rep._filtered_local] == ["Alpha", "Zeta"]
        rep._on_row_double_clicked(rep._filtered_local, 0)
        assert jumped == [("PSX", 1)]
    finally:
        rep.close()


def test_no_bare_qcombobox_instantiations_in_ui_source():
    """All dropdowns in retroarch_companion/ui must use SearchableComboBox instead of bare QComboBox()."""
    ui_dir = Path(__file__).resolve().parent.parent / "retroarch_companion" / "ui"
    offenders: list[str] = []
    for py_file in sorted(ui_dir.glob("*.py")):
        if py_file.name == "searchable_combo.py":
            continue
        if "QComboBox()" in py_file.read_text(encoding="utf-8"):
            offenders.append(py_file.name)
    assert offenders == [], f"Found bare QComboBox() in: {offenders}"


def test_all_comboboxes_in_main_window_and_dialogs_are_searchable(qapp, tmp_path: Path):
    """Every QComboBox inside MainWindow tabs and dialogs is a SearchableComboBox."""
    from PyQt6.QtWidgets import QComboBox
    from retroarch_companion.ui.bios_dialog import BiosDialog
    from retroarch_companion.ui.cheat_dialog import CheatDialog
    from retroarch_companion.ui.cleanup_dialog import CleanupDialog
    from retroarch_companion.ui.profiles_dialog import ProfilesDialog
    from retroarch_companion.ui.remap_dialog import RemapDialog
    from retroarch_companion.ui.report_dialog import ReportDialog
    from retroarch_companion.ui.saves_dialog import SavesDialog
    from retroarch_companion.ui.searchable_combo import SearchableComboBox
    from retroarch_companion.ui.settings_dialog import SettingsDialog

    ra_dir = tmp_path / "ra_combos"
    (ra_dir / "playlists").mkdir(parents=True)
    cfg = AppConfig(retroarch_dir=str(ra_dir), ui_mode="pro")

    win = MainWindow(config=cfg)
    dialogs = [
        BiosDialog(ra_dir, []),
        CheatDialog(ra_dir),
        CleanupDialog(ra_dir, []),
        ProfilesDialog(cfg),
        RemapDialog(ra_dir, []),
        ReportDialog([], []),
        SavesDialog(cfg),
        SettingsDialog(cfg, LibretroClient()),
    ]
    try:
        main_combos = win.findChildren(QComboBox)
        assert len(main_combos) >= 10
        for cb in main_combos:
            assert isinstance(cb, SearchableComboBox)

        for dlg in dialogs:
            combos = dlg.findChildren(QComboBox)
            assert combos, f"Expected combo boxes in {type(dlg).__name__}"
            for cb in combos:
                assert isinstance(cb, SearchableComboBox)
    finally:
        win.close()
        for dlg in dialogs:
            dlg.close()


def test_searchable_combo_large_popup_substring_filter_selection_and_i18n(qapp):
    """SearchableComboBox opens a large popup, filters by substring, maps selection, and translates."""
    from PyQt6.QtGui import QFontMetrics
    from retroarch_companion.i18n import get_language, set_language
    from retroarch_companion.ui.searchable_combo import SearchableComboBox

    cb = SearchableComboBox()
    cb.setFixedWidth(160)
    for i in range(25):
        if i == 10:
            cb.insertSeparator(cb.count())
        name = (
            f"Nintendo - SNES (km_Snes9x 2010 Xtreme) — /media/retroarch/cores/snes_{i}.so"
            if i in (14, 21)
            else f"Core Option Number {i:02d} — /media/retroarch/cores/core_{i:02d}_libretro.so"
        )
        cb.addItem(name, f"data_{i}")

    activated_indices: list[int] = []
    cb.activated.connect(activated_indices.append)

    prev_lang = get_language()
    try:
        set_language("en")
        cb.show()
        qapp.processEvents()
        cb.showPopup()
        qapp.processEvents()

        assert cb._popup is not None and cb._popup.isVisible()
        assert cb._popup.width() >= 340
        assert cb._popup.height() >= 300
        assert cb._search_edit is not None
        assert cb._search_edit.placeholderText() == "Filter list..."
        assert cb._list_view is not None and cb._proxy is not None
        rect0 = cb._list_view.visualRect(cb._proxy.index(0, 0))
        rect1 = cb._list_view.visualRect(cb._proxy.index(1, 0))
        fm_h = QFontMetrics(cb._list_view.font()).height()
        assert rect0.height() >= max(26, fm_h + 8)
        assert rect1.top() > rect0.bottom()

        # Filtering by multiple substring tokens hides non-matching items and separators
        cb._search_edit.setText("snes 2010")
        qapp.processEvents()
        assert cb._proxy is not None
        visible_texts = [
            cb._proxy.index(r, 0).data() for r in range(cb._proxy.rowCount())
        ]
        assert len(visible_texts) == 2
        assert all("snes" in t.lower() and "2010" in t.lower() for t in visible_texts)

        # Selecting the second filtered item updates currentIndex/currentData to original source row 22
        # (because separator was inserted at index 10, item i=21 sits at source row 22).
        cb._select_proxy_index(cb._proxy.index(1, 0))
        qapp.processEvents()
        assert cb.currentData() == "data_21"
        assert cb.currentIndex() == 22
        assert activated_indices == [22]
        assert not cb._popup.isVisible()
    finally:
        set_language(prev_lang)
        cb.hidePopup()
        cb.close()


def test_no_mnemonic_style_keeps_literal_ampersand():
    from PyQt6.QtWidgets import QApplication, QPushButton

    from retroarch_companion.ui.style import apply_app_style

    app = QApplication.instance() or QApplication([])
    apply_app_style(app, set_fusion=True)
    apply_app_style(app)  # idempotent
    assert app.property("pscNoMnemonicStyle") is True

    btn = QPushButton("Cleanup & Repair...")
    assert btn.text() == "Cleanup & Repair..."
    plain = QPushButton("Cleanup Repair...")
    # '&' must take space (literal), not be swallowed as a mnemonic marker
    assert btn.sizeHint().width() > plain.sizeHint().width()
