"""Device Deploy Wizard dialog: Analyze -> Review -> Deploy -> Verify for target profiles."""

from __future__ import annotations

import threading
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from ..config import AppConfig
from ..deploy_manager import (
    DeployOptions,
    DeployPlan,
    DeploySummary,
    execute_device_deploy,
    plan_device_deploy,
)
from ..i18n import tr
from ..models import format_bytes
from ..profile_manager import DeviceProfile, profiles_from_config
from .icons import fa_icon
from .qt_utils import stop_worker_safely
from .searchable_combo import SearchableComboBox


class _DeployWorker(QThread):
    progress = pyqtSignal(int, int, str)
    finished_deploy = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, plan: DeployPlan, parent=None) -> None:
        super().__init__(parent)
        self._plan = plan
        self._cancel = threading.Event()

    def request_cancel(self) -> None:
        self._cancel.set()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            summary = execute_device_deploy(
                self._plan,
                progress_cb=lambda cur, tot, msg: self.progress.emit(cur, tot, msg),
                cancel_event=self._cancel,
            )
            self.finished_deploy.emit(summary)
        except Exception as exc:
            self.failed.emit(str(exc))


class _DeployPlanWorker(QThread):
    finished_plan = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, opts: DeployOptions, parent=None) -> None:
        super().__init__(parent)
        self._opts = opts

    def run(self) -> None:
        try:
            self.finished_plan.emit(plan_device_deploy(self._opts))
        except Exception as exc:
            self.failed.emit(str(exc))


class DeployDialog(QDialog):
    """Deploy selected playlists, thumbnails, overlays, and BIOS to a target device profile."""

    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        self._profiles: list[DeviceProfile] = profiles_from_config(config)
        self._plan: DeployPlan | None = None
        self._worker: _DeployWorker | None = None
        self._plan_worker: _DeployPlanWorker | None = None
        self._stopping = False

        self.setWindowTitle(tr("Сборка и выгрузка на устройство (Deploy)"))
        self.setWindowIcon(fa_icon("rocket", "accent"))
        self.resize(740, 600)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        form = QFormLayout()
        self.profile_combo = SearchableComboBox()
        for prof in self._profiles:
            self.profile_combo.addItem(f"{prof.name} ({prof.platform})", prof)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_changed)
        form.addRow(tr("Целевой профиль:"), self.profile_combo)

        dest_row = QHBoxLayout()
        self.dest_dir_edit = QLineEdit()
        self.dest_dir_edit.setPlaceholderText(tr("Целевая папка RetroArch на флешке / SD-карте..."))
        dest_row.addWidget(self.dest_dir_edit, 1)
        btn_dest = QPushButton(tr("Обзор..."))
        btn_dest.setIcon(fa_icon("folder-open", "folder"))
        btn_dest.clicked.connect(self._on_browse_dest)
        dest_row.addWidget(btn_dest)
        form.addRow(tr("Папка RetroArch назначения:"), dest_row)

        self.src_prefix_edit = QLineEdit()
        self.src_prefix_edit.setPlaceholderText("E:/roms  |  /media/roms")
        form.addRow(tr("Текущий префикс ROM:"), self.src_prefix_edit)

        self.dst_prefix_edit = QLineEdit()
        self.dst_prefix_edit.setPlaceholderText("ux0:/roms  |  sdmc:/roms")
        form.addRow(tr("Новый префикс ROM:"), self.dst_prefix_edit)
        root.addLayout(form)

        pl_hdr = QHBoxLayout()
        pl_hdr.addWidget(QLabel(tr("Плейлисты для выгрузки:")))
        pl_hdr.addStretch()
        btn_all = QPushButton(tr("Все"))
        btn_all.clicked.connect(lambda: self._set_pl_checks(True))
        pl_hdr.addWidget(btn_all)
        btn_none = QPushButton(tr("Ничего"))
        btn_none.clicked.connect(lambda: self._set_pl_checks(False))
        pl_hdr.addWidget(btn_none)
        root.addLayout(pl_hdr)

        self.pl_list = QListWidget()
        pl_dir = Path(self.config.retroarch_dir) / "playlists"
        if pl_dir.is_dir():
            for lpl in sorted(pl_dir.glob("*.lpl"), key=lambda p: p.name.casefold()):
                item = QListWidgetItem(lpl.stem)
                item.setData(Qt.ItemDataRole.UserRole, lpl)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked)
                self.pl_list.addItem(item)
        root.addWidget(self.pl_list, 1)

        opts_row = QHBoxLayout()
        self.chk_thumbs = QCheckBox(tr("Эскизы (только нужные)"))
        self.chk_thumbs.setChecked(True)
        opts_row.addWidget(self.chk_thumbs)

        self.chk_overlays = QCheckBox(tr("Оверлеи (совпадающие)"))
        self.chk_overlays.setChecked(False)
        opts_row.addWidget(self.chk_overlays)

        self.chk_bios = QCheckBox(tr("BIOS (необходимые для ядер)"))
        self.chk_bios.setChecked(True)
        opts_row.addWidget(self.chk_bios)

        self.chk_overwrite = QCheckBox(tr("Перезаписывать существующие"))
        self.chk_overwrite.setChecked(False)
        opts_row.addWidget(self.chk_overwrite)
        opts_row.addStretch()
        root.addLayout(opts_row)

        self.chk_strip_km = QCheckBox(tr("Убирать префикс km_ у имён ядер (для ПК / Switch / Vita)"))
        self.chk_strip_km.setChecked(True)
        root.addWidget(self.chk_strip_km)

        plan_row = QHBoxLayout()
        self.btn_analyze = QPushButton(tr("Проанализировать план"))
        self.btn_analyze.setIcon(fa_icon("magnifying-glass", "primary"))
        self.btn_analyze.clicked.connect(self._on_analyze)
        plan_row.addWidget(self.btn_analyze)
        self.plan_lbl = QLabel(tr("Нажмите «Проанализировать план» для подсчёта файлов и объёма."))
        self.plan_lbl.setWordWrap(True)
        plan_row.addWidget(self.plan_lbl, 1)
        root.addLayout(plan_row)

        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        root.addWidget(self.progress_bar)

        btns = QHBoxLayout()
        btns.addStretch()
        self.btn_deploy = QPushButton(tr("Выгрузить и проверить"))
        self.btn_deploy.setIcon(fa_icon("rocket", "success"))
        self.btn_deploy.setEnabled(False)
        self.btn_deploy.clicked.connect(self._on_deploy)
        btns.addWidget(self.btn_deploy)

        self.btn_cancel_op = QPushButton(tr("Отменить операцию"))
        self.btn_cancel_op.setVisible(False)
        self.btn_cancel_op.clicked.connect(self._on_cancel)
        btns.addWidget(self.btn_cancel_op)

        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_close)
        root.addLayout(btns)

        self._on_profile_changed()

    def _set_pl_checks(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for i in range(self.pl_list.count()):
            self.pl_list.item(i).setCheckState(state)

    def _selected_profile(self) -> DeviceProfile | None:
        data = self.profile_combo.currentData()
        return data if isinstance(data, DeviceProfile) else None

    def _on_profile_changed(self) -> None:
        prof = self._selected_profile()
        if prof is None:
            return
        if prof.retroarch_dir:
            self.dest_dir_edit.setText(prof.retroarch_dir)
        if prof.roms_prefix:
            self.dst_prefix_edit.setText(prof.roms_prefix)
        self.chk_strip_km.setChecked(prof.platform != "psc")

    def _on_browse_dest(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, tr("Выберите целевую папку RetroArch"), self.dest_dir_edit.text() or ""
        )
        if chosen:
            self.dest_dir_edit.setText(chosen)

    def _selected_playlists(self) -> list[Path]:
        out: list[Path] = []
        for i in range(self.pl_list.count()):
            item = self.pl_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                p = item.data(Qt.ItemDataRole.UserRole)
                if isinstance(p, Path):
                    out.append(p)
        return out

    def _on_analyze(self) -> None:
        dest_raw = self.dest_dir_edit.text().strip()
        if not dest_raw:
            QMessageBox.warning(
                self,
                tr("Папка назначения не указана"),
                tr("Укажите целевую папку RetroArch для выгрузки."),
            )
            return
        pls = self._selected_playlists()
        if not pls:
            QMessageBox.warning(
                self,
                tr("Плейлисты не выбраны"),
                tr("Выберите хотя бы один плейлист для выгрузки."),
            )
            return

        prof = self._selected_profile()
        opts = DeployOptions(
            source_ra_dir=Path(self.config.retroarch_dir),
            dest_ra_dir=Path(dest_raw),
            playlist_files=pls,
            src_roms_prefix=self.src_prefix_edit.text().strip(),
            dst_roms_prefix=self.dst_prefix_edit.text().strip(),
            target_cores_prefix=prof.cores_prefix if prof else "",
            target_core_ext=prof.core_ext if prof else "",
            strip_km_prefix=self.chk_strip_km.isChecked(),
            include_thumbnails=self.chk_thumbs.isChecked(),
            include_overlays=self.chk_overlays.isChecked(),
            include_bios=self.chk_bios.isChecked(),
            overwrite=self.chk_overwrite.isChecked(),
        )
        if self._plan_worker is not None:
            stop_worker_safely(self._plan_worker, timeout_ms=1000)
            self._plan_worker = None
        self.btn_analyze.setEnabled(False)
        self.btn_deploy.setEnabled(False)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        w = _DeployPlanWorker(opts, parent=self)
        w.finished_plan.connect(self._on_plan_ready)
        w.failed.connect(self._on_plan_failed)
        w.finished.connect(w.deleteLater)
        self._plan_worker = w
        w.start()

    def _on_plan_ready(self, plan: DeployPlan) -> None:
        self._plan_worker = None
        if self._stopping:
            return
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setVisible(False)
        self.btn_analyze.setEnabled(True)
        self._plan = plan
        self.plan_lbl.setText(
            tr(
                "План: плейлистов — {pls}, эскизов — {th}, оверлеев — {ov}, BIOS — {bios} | Объём: {size}",
                pls=len(self._plan.playlists),
                th=self._plan.counts_by_kind.get("thumbnail", 0),
                ov=self._plan.counts_by_kind.get("overlay", 0),
                bios=self._plan.counts_by_kind.get("bios", 0),
                size=format_bytes(self._plan.total_bytes),
            )
        )
        self.btn_deploy.setEnabled(bool(self._plan.playlists))

    def _on_plan_failed(self, err: str) -> None:
        self._plan_worker = None
        if self._stopping:
            return
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setVisible(False)
        self.btn_analyze.setEnabled(True)
        QMessageBox.warning(self, tr("Ошибка выгрузки"), err)

    def _on_deploy(self) -> None:
        if self._plan is None:
            return
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self.btn_deploy.setEnabled(False)
        self.btn_analyze.setEnabled(False)
        self.btn_cancel_op.setVisible(True)

        self._worker = _DeployWorker(self._plan, parent=self)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_deploy.connect(self._on_done)
        self._worker.failed.connect(self._on_failed)
        self._worker.finished.connect(self._worker.deleteLater)
        self._worker.start()

    def _on_progress(self, cur: int, total: int, msg: str) -> None:
        if self._stopping:
            return
        self.progress_bar.setMaximum(max(1, total))
        self.progress_bar.setValue(cur)
        self.progress_bar.setFormat(f"{cur}/{total} — {msg}")

    def _on_cancel(self) -> None:
        if self._worker is not None:
            self._worker.cancel()

    def _reset_ui(self) -> None:
        self.btn_cancel_op.setVisible(False)
        self.btn_analyze.setEnabled(True)
        self.btn_deploy.setEnabled(self._plan is not None)
        self._worker = None

    def _on_done(self, summary: DeploySummary) -> None:
        if self._stopping:
            return
        self._reset_ui()
        msg = tr(
            "Выгрузка завершена!\nПлейлистов записано: {pls}\nФайлов скопировано: {copied} (пропущено актуальных: {skip})\nПроверка пройдена: {vok} | Ошибок проверки: {vfail}",
            pls=summary.playlists_written,
            copied=summary.files_copied,
            skip=summary.files_skipped,
            vok=summary.verified_ok,
            vfail=summary.verified_failed,
        )
        if summary.cancelled:
            msg = tr("Операция отменена.\n") + msg
        if summary.errors:
            msg += "\n\n" + tr("Ошибки ({count}):", count=len(summary.errors)) + "\n" + "\n".join(summary.errors[:10])
        QMessageBox.information(self, tr("Выгрузка на устройство"), msg)

    def _on_failed(self, err: str) -> None:
        if self._stopping:
            return
        self._reset_ui()
        QMessageBox.warning(self, tr("Ошибка выгрузки"), err)

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        if self._plan_worker is not None:
            stop_worker_safely(self._plan_worker, timeout_ms=1500)
            self._plan_worker = None
        if self._worker is not None:
            stop_worker_safely(self._worker, timeout_ms=2000)
            self._worker = None

    def done(self, result: int) -> None:
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._stop_workers()
        super().closeEvent(event)
