"""Dialogs for 1G1R multi-variant deduplication and multi-disc .m3u generation."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..i18n import tr
from ..playlist_curation import (
    DEFAULT_REGION_ORDER,
    MultiDiscGroup,
    OneG1ROptions,
    OneG1RPlan,
    plan_1g1r,
    plan_multidisc_m3u,
)
from ..playlist_manager import PlaylistDocument
from .icons import fa_icon
from .qt_utils import configure_resizable_table, reorder_list_inplace


class OneG1RDialog(QDialog):
    """Preview and apply 1G1R (1 Game 1 ROM) multi-variant deduplication on a playlist."""

    def __init__(self, doc: PlaylistDocument, parent=None) -> None:
        super().__init__(parent)
        self._doc = doc
        self._plan: OneG1RPlan | None = None
        self.setWindowTitle(tr("1G1R — убрать дубли вариантов ({name})", name=doc.name))
        self.setWindowIcon(fa_icon("wand-magic-sparkles", "accent"))
        self.resize(860, 560)

        root = QVBoxLayout(self)
        form = QFormLayout()

        self.region_edit = QLineEdit(", ".join(DEFAULT_REGION_ORDER))
        self.region_edit.setPlaceholderText("USA, World, Europe, Japan")
        form.addRow(tr("Приоритет регионов:"), self.region_edit)
        root.addLayout(form)

        opts_row1 = QHBoxLayout()
        self.chk_prefer_tr = QCheckBox(tr("Предпочитать переводы (RU / T+Rus)"))
        self.chk_prefer_tr.setChecked(False)
        opts_row1.addWidget(self.chk_prefer_tr)

        self.chk_higher_rev = QCheckBox(tr("Предпочитать старшую ревизию (Rev 1, v1.1)"))
        self.chk_higher_rev.setChecked(True)
        opts_row1.addWidget(self.chk_higher_rev)
        opts_row1.addStretch()
        root.addLayout(opts_row1)

        opts_row2 = QHBoxLayout()
        self.chk_no_beta = QCheckBox(tr("Убрать Beta"))
        self.chk_no_beta.setChecked(True)
        opts_row2.addWidget(self.chk_no_beta)

        self.chk_no_proto = QCheckBox(tr("Убрать Proto"))
        self.chk_no_proto.setChecked(True)
        opts_row2.addWidget(self.chk_no_proto)

        self.chk_no_demo = QCheckBox(tr("Убрать Demo / Sample"))
        self.chk_no_demo.setChecked(True)
        opts_row2.addWidget(self.chk_no_demo)

        self.chk_no_unl = QCheckBox(tr("Убрать Unlicensed / Pirate"))
        self.chk_no_unl.setChecked(False)
        opts_row2.addWidget(self.chk_no_unl)
        opts_row2.addStretch()
        root.addLayout(opts_row2)

        btn_recalc = QPushButton(tr("Пересчитать предпросмотр"))
        btn_recalc.setIcon(fa_icon("arrows-rotate", "primary"))
        btn_recalc.clicked.connect(self._recompute)
        root.addWidget(btn_recalc, alignment=Qt.AlignmentFlag.AlignLeft)

        self.summary_lbl = QLabel()
        root.addWidget(self.summary_lbl)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(
            [tr("Остаётся"), tr("Будет удалено из плейлиста"), tr("Причина")]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(self.table, [280, 400, 120])
        root.addWidget(self.table, 1)

        self.chk_add_excludes = QCheckBox(
            tr("Также добавить удалённые файлы в список скрытых (чтобы не возвращались при сканировании)")
        )
        self.chk_add_excludes.setChecked(False)
        root.addWidget(self.chk_add_excludes)

        btns = QHBoxLayout()
        btns.addStretch()
        self.btn_apply = QPushButton(tr("Применить 1G1R"))
        self.btn_apply.setIcon(fa_icon("check", "success"))
        self.btn_apply.setDefault(True)
        self.btn_apply.clicked.connect(self.accept)
        btns.addWidget(self.btn_apply)

        btn_cancel = QPushButton(tr("Отмена"))
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_cancel)
        root.addLayout(btns)

        self._recompute()

    def _current_options(self) -> OneG1ROptions:
        regions = tuple(
            r.strip()
            for r in self.region_edit.text().split(",")
            if r.strip()
        ) or DEFAULT_REGION_ORDER
        return OneG1ROptions(
            region_order=regions,
            prefer_translations=self.chk_prefer_tr.isChecked(),
            prefer_higher_rev=self.chk_higher_rev.isChecked(),
            exclude_betas=self.chk_no_beta.isChecked(),
            exclude_protos=self.chk_no_proto.isChecked(),
            exclude_demos=self.chk_no_demo.isChecked(),
            exclude_unl=self.chk_no_unl.isChecked(),
        )

    def _recompute(self) -> None:
        self._plan = plan_1g1r(self._doc.items, self._current_options())
        self.table.setRowCount(len(self._plan.groups))
        for row, grp in enumerate(self._plan.groups):
            kept_txt = (
                self._doc.items[grp.kept_index].label
                if grp.kept_index is not None
                else tr("— (все варианты исключены)")
            )
            rem_txt = "; ".join(self._doc.items[i].label for i in grp.removed_indices)
            self.table.setItem(row, 0, QTableWidgetItem(kept_txt))
            self.table.setItem(row, 1, QTableWidgetItem(rem_txt))
            self.table.setItem(row, 2, QTableWidgetItem(grp.reason))

        self.summary_lbl.setText(
            tr(
                "Всего игр: {total} | Останется: {kept} | Будет убрано вариантов: {removed}",
                total=self._plan.total_items,
                kept=len(self._plan.kept_indices),
                removed=len(self._plan.removed_indices),
            )
        )
        self.btn_apply.setEnabled(bool(self._plan.removed_indices))

    def removed_indices(self) -> list[int]:
        return list(self._plan.removed_indices) if self._plan is not None else []


class MultiDiscM3uDialog(QDialog):
    """Preview and generate .m3u playlists for multi-disc games in a playlist."""

    def __init__(
        self,
        doc: PlaylistDocument,
        retroarch_dir: Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._groups = plan_multidisc_m3u(doc, retroarch_dir=retroarch_dir)
        self.setWindowTitle(tr("Генератор .m3u для многодисковых игр ({name})", name=doc.name))
        self.setWindowIcon(fa_icon("compact-disc", "accent"))
        self.resize(840, 480)

        root = QVBoxLayout(self)
        root.addWidget(
            QLabel(
                tr(
                    "Найдено многодисковых игр: {count}. Отметьте игры для создания .m3u и объединения записей в плейлисте.",
                    count=len(self._groups),
                )
            )
        )

        self.table = QTableWidget(len(self._groups), 4)
        self.table.setHorizontalHeaderLabels(
            [tr("Игра"), tr("Диски"), tr("Путь .m3u в плейлисте"), tr("Локальный файл")]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.table,
            [230, 80, 270, 220],
            on_sort=lambda perm: reorder_list_inplace(self._groups, perm),
        )

        for row, grp in enumerate(self._groups):
            it0 = QTableWidgetItem(grp.base_label)
            it0.setFlags(it0.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it0.setCheckState(
                Qt.CheckState.Checked
                if grp.m3u_local_path is not None
                else Qt.CheckState.Unchecked
            )
            self.table.setItem(row, 0, it0)
            self.table.setItem(
                row,
                1,
                QTableWidgetItem(", ".join(str(n) for n in grp.disc_numbers)),
            )
            self.table.setItem(row, 2, QTableWidgetItem(grp.m3u_playlist_path))
            local_txt = (
                str(grp.m3u_local_path)
                if grp.m3u_local_path is not None
                else tr("папка не найдена на диске")
            )
            self.table.setItem(row, 3, QTableWidgetItem(local_txt))
        root.addWidget(self.table, 1)

        self.chk_write_files = QCheckBox(tr("Создать файлы .m3u на диске рядом с образами дисков"))
        self.chk_write_files.setChecked(True)
        root.addWidget(self.chk_write_files)

        btns = QHBoxLayout()
        btns.addStretch()
        self.btn_apply = QPushButton(tr("Создать .m3u и объединить"))
        self.btn_apply.setIcon(fa_icon("check", "success"))
        self.btn_apply.setEnabled(bool(self._groups))
        self.btn_apply.clicked.connect(self.accept)
        btns.addWidget(self.btn_apply)

        btn_cancel = QPushButton(tr("Отмена"))
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_cancel)
        root.addLayout(btns)

    def selected_groups(self) -> list[MultiDiscGroup]:
        out: list[MultiDiscGroup] = []
        for row, grp in enumerate(self._groups):
            item = self.table.item(row, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                out.append(grp)
        return out
