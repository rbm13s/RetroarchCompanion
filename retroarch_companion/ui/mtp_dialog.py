"""MTP Device Sync dialog for Nintendo Switch (DBI MTP Responder) and portable RetroArch devices."""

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

from ..config import PROJECT_ROOT, AppConfig
from ..i18n import tr
from ..models import format_bytes
from ..mtp_manager import (
    MTP_SYNC_CATEGORIES,
    MtpStorage,
    MtpSyncSummary,
    find_changed_local_files,
    is_mtp_supported,
    list_mtp_devices,
    load_manifest,
    manifest_path_for_mirror,
    pull_from_mtp,
    push_to_mtp,
    slugify_device_name,
)
from ..profile_manager import (
    PLATFORM_PRESETS,
    DeviceProfile,
    profiles_from_config,
    profiles_to_config,
)
from .icons import fa_icon
from .qt_utils import stop_worker_safely
from .searchable_combo import SearchableComboBox


class _MtpDiscoverWorker(QThread):
    finished_scan = pyqtSignal(object)  # list[MtpStorage]

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

    def run(self) -> None:
        self.finished_scan.emit(list_mtp_devices())


class _MtpPullWorker(QThread):
    progress = pyqtSignal(int, int, str)
    finished_sync = pyqtSignal(object)  # MtpSyncSummary
    failed = pyqtSignal(str)

    def __init__(
        self,
        storage: MtpStorage,
        mirror_dir: Path,
        categories: list[str],
        roms_root: str = "/roms",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._storage = storage
        self._mirror_dir = mirror_dir
        self._categories = categories
        self._roms_root = roms_root
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            summary = pull_from_mtp(
                self._storage,
                self._mirror_dir,
                self._categories,
                progress_cb=lambda cur, tot, msg: self.progress.emit(cur, tot, msg),
                cancel_event=self._cancel,
                roms_root=self._roms_root,
            )
            self.finished_sync.emit(summary)
        except Exception as exc:
            self.failed.emit(str(exc))


class _MtpPushWorker(QThread):
    progress = pyqtSignal(int, int, str)
    finished_sync = pyqtSignal(object)  # MtpSyncSummary
    failed = pyqtSignal(str)

    def __init__(
        self,
        mirror_dir: Path,
        storage: MtpStorage,
        rel_files: list[str],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._mirror_dir = mirror_dir
        self._storage = storage
        self._rel_files = rel_files
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            summary = push_to_mtp(
                self._mirror_dir,
                self._storage,
                self._rel_files,
                progress_cb=lambda cur, tot, msg: self.progress.emit(cur, tot, msg),
                cancel_event=self._cancel,
            )
            self.finished_sync.emit(summary)
        except Exception as exc:
            self.failed.emit(str(exc))


class MtpSyncDialog(QDialog):
    """Pull/Push RetroArch data between a connected MTP device (e.g. Switch DBI) and a local mirror."""

    def __init__(
        self,
        config: AppConfig,
        *,
        profile: DeviceProfile | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self._profile = profile
        self.activated_profile: DeviceProfile | None = None
        self.synced_pull: bool = False
        self._storages: list[MtpStorage] = []
        self._discover_worker: _MtpDiscoverWorker | None = None
        self._sync_worker: QThread | None = None
        self._stopping = False

        self.setWindowTitle(tr("Синхронизация по MTP (Nintendo Switch)"))
        self.setWindowIcon(fa_icon("plug", "primary"))
        self.resize(740, 540)

        self._build_ui()
        if profile is not None:
            if profile.mtp_subpath:
                self.remote_path_edit.setText(profile.mtp_subpath)
            if profile.retroarch_dir:
                self.mirror_edit.setText(profile.retroarch_dir)
            if profile.mtp_device and profile.mtp_storage:
                st = MtpStorage(
                    device_name=profile.mtp_device,
                    storage_name=profile.mtp_storage,
                    retroarch_subpath=profile.mtp_subpath or "retroarch",
                    has_retroarch=True,
                )
                self.device_combo.addItem(st.display_label, st)
            self._update_changes_status()
        if is_mtp_supported():
            self._start_discover()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        hint = QLabel(
            tr(
                "Подключите Nintendo Switch в режиме MTP (например, DBI → Run MTP responder). "
                "Файлы копируются в локальную папку-зеркало для быстрой работы всех инструментов, "
                "а затем изменённые файлы отправляются обратно на устройство."
            )
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #aaa;")
        root.addWidget(hint)

        form = QFormLayout()

        dev_row = QHBoxLayout()
        self.device_combo = SearchableComboBox()
        self.device_combo.currentIndexChanged.connect(self._on_device_changed)
        dev_row.addWidget(self.device_combo, 1)

        self.btn_refresh = QPushButton(tr("Найти устройства"))
        self.btn_refresh.setIcon(fa_icon("arrows-rotate", "primary"))
        self.btn_refresh.setEnabled(is_mtp_supported())
        self.btn_refresh.clicked.connect(self._start_discover)
        dev_row.addWidget(self.btn_refresh)
        form.addRow(tr("MTP-устройство:"), dev_row)

        self.remote_path_edit = QLineEdit("retroarch")
        form.addRow(tr("Папка RetroArch на устройстве:"), self.remote_path_edit)

        mirror_row = QHBoxLayout()
        default_mirror = PROJECT_ROOT / "cache" / "mtp_mirrors" / "Switch" / "retroarch"
        self.mirror_edit = QLineEdit(str(default_mirror))
        self.mirror_edit.textChanged.connect(self._update_changes_status)
        mirror_row.addWidget(self.mirror_edit, 1)

        btn_browse = QPushButton(tr("Обзор..."))
        btn_browse.setIcon(fa_icon("folder-open", "folder"))
        btn_browse.clicked.connect(self._browse_mirror)
        mirror_row.addWidget(btn_browse)
        form.addRow(tr("Локальная папка-зеркало:"), mirror_row)

        root.addLayout(form)

        root.addWidget(QLabel(tr("Категории для синхронизации:")))
        self.cat_list = QListWidget()
        self.cat_list.setMaximumHeight(190)
        for key, label, checked in MTP_SYNC_CATEGORIES:
            item = QListWidgetItem(tr(label))
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )
            self.cat_list.addItem(item)
        self.cat_list.itemChanged.connect(lambda _it: self._update_changes_status())
        root.addWidget(self.cat_list)

        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        root.addWidget(self.status_lbl)

        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        root.addWidget(self.progress_bar)

        btns = QHBoxLayout()
        self.btn_pull = QPushButton(tr("Скачать с устройства (Pull)"))
        self.btn_pull.setIcon(fa_icon("cloud-arrow-down", "primary"))
        self.btn_pull.setEnabled(False)
        self.btn_pull.clicked.connect(self._on_pull)
        btns.addWidget(self.btn_pull)

        self.btn_open_mirror = QPushButton(tr("Открыть зеркало в программе"))
        self.btn_open_mirror.setIcon(fa_icon("folder-open", "accent"))
        self.btn_open_mirror.clicked.connect(self._on_activate_mirror)
        btns.addWidget(self.btn_open_mirror)

        self.btn_push = QPushButton(tr("Отправить изменения (Push)"))
        self.btn_push.setIcon(fa_icon("cloud-arrow-up", "success"))
        self.btn_push.setEnabled(False)
        self.btn_push.clicked.connect(self._on_push)
        btns.addWidget(self.btn_push)

        self.btn_cancel_op = QPushButton(tr("Отменить операцию"))
        self.btn_cancel_op.setVisible(False)
        self.btn_cancel_op.clicked.connect(self._on_cancel_op)
        btns.addWidget(self.btn_cancel_op)

        btns.addStretch()
        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_close)
        root.addLayout(btns)

        if not is_mtp_supported():
            self.status_lbl.setText(
                tr("Синхронизация по MTP через Windows Portable Devices доступна только на Windows.")
            )
        else:
            self._update_changes_status()

    def _selected_storage(self) -> MtpStorage | None:
        data = self.device_combo.currentData()
        if not isinstance(data, MtpStorage):
            return None
        sub = self.remote_path_edit.text().strip().strip("/\\") or "retroarch"
        return MtpStorage(
            device_name=data.device_name,
            storage_name=data.storage_name,
            retroarch_subpath=sub,
            has_retroarch=data.has_retroarch,
        )

    def _selected_categories(self) -> list[str]:
        out: list[str] = []
        for i in range(self.cat_list.count()):
            it = self.cat_list.item(i)
            if it.checkState() == Qt.CheckState.Checked:
                out.append(str(it.data(Qt.ItemDataRole.UserRole)))
        return out

    def _browse_mirror(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, tr("Выберите локальную папку-зеркало"), self.mirror_edit.text() or ""
        )
        if chosen:
            self.mirror_edit.setText(chosen)

    def _on_device_changed(self) -> None:
        st = self._selected_storage()
        if st is not None:
            slug = slugify_device_name(st.device_name)
            cur_mirror = Path(self.mirror_edit.text().strip() or ".")
            if "mtp_mirrors" in cur_mirror.parts:
                self.mirror_edit.setText(
                    str(PROJECT_ROOT / "cache" / "mtp_mirrors" / slug / "retroarch")
                )
        self._update_action_states()

    def _update_action_states(self) -> None:
        busy = self._sync_worker is not None or self._discover_worker is not None
        has_dev = self._selected_storage() is not None
        mirror = Path(self.mirror_edit.text().strip()) if self.mirror_edit.text().strip() else None
        mirror_exists = bool(mirror and mirror.is_dir())
        self.btn_refresh.setEnabled(is_mtp_supported() and not busy)
        self.btn_pull.setEnabled(is_mtp_supported() and has_dev and not busy)
        self.btn_push.setEnabled(is_mtp_supported() and has_dev and mirror_exists and not busy)
        self.btn_open_mirror.setEnabled(mirror_exists and not busy)

    def _update_changes_status(self) -> None:
        mirror_raw = self.mirror_edit.text().strip()
        if not mirror_raw:
            self._update_action_states()
            return
        mirror = Path(mirror_raw)
        if not mirror.is_dir():
            if is_mtp_supported():
                self.status_lbl.setText(
                    tr("Локальное зеркало ещё не создано. Нажмите «Скачать с устройства (Pull)».")
                )
            self._update_action_states()
            return
        manifest = load_manifest(manifest_path_for_mirror(mirror))
        changed = find_changed_local_files(mirror, manifest, categories=self._selected_categories())
        self.status_lbl.setText(
            tr(
                "Локальное зеркало готово. Изменённых/новых файлов для отправки (Push): {count}",
                count=len(changed),
            )
        )
        self._update_action_states()

    def _start_discover(self) -> None:
        if self._discover_worker is not None:
            stop_worker_safely(self._discover_worker, timeout_ms=1000)
            self._discover_worker = None
        self.status_lbl.setText(tr("Поиск подключённых MTP-устройств..."))
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        w = _MtpDiscoverWorker(parent=self)
        w.finished_scan.connect(self._on_discover_done)
        w.finished.connect(w.deleteLater)
        self._discover_worker = w
        self._update_action_states()
        w.start()

    def _on_discover_done(self, storages: list[MtpStorage]) -> None:
        self._discover_worker = None
        if self._stopping:
            return
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setVisible(False)
        self._storages = storages
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        for st in storages:
            self.device_combo.addItem(st.display_label, st)
        if self._profile is not None and self._profile.mtp_device and self._profile.mtp_storage:
            for i, st in enumerate(storages):
                if (
                    st.device_name == self._profile.mtp_device
                    and st.storage_name == self._profile.mtp_storage
                ):
                    self.device_combo.setCurrentIndex(i)
                    break
        self.device_combo.blockSignals(False)
        if not storages:
            self.status_lbl.setText(
                tr(
                    "MTP-устройства не найдены. Подключите Switch по USB и запустите DBI → Run MTP responder."
                )
            )
        else:
            self._on_device_changed()
            self._update_changes_status()
        self._update_action_states()

    def _on_pull(self) -> None:
        st = self._selected_storage()
        cats = self._selected_categories()
        mirror_raw = self.mirror_edit.text().strip()
        if st is None or not mirror_raw or not cats:
            return
        self.progress_bar.setRange(0, max(1, len(cats)))
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(True)
        self.btn_cancel_op.setVisible(True)
        roms_root = self._profile.roms_prefix if self._profile and self._profile.roms_prefix else "/roms"
        w = _MtpPullWorker(st, Path(mirror_raw), cats, roms_root=roms_root, parent=self)
        w.progress.connect(self._on_progress)
        w.finished_sync.connect(self._on_sync_done)
        w.failed.connect(self._on_sync_failed)
        w.finished.connect(w.deleteLater)
        self._sync_worker = w
        self._update_action_states()
        w.start()

    def _on_push(self) -> None:
        st = self._selected_storage()
        cats = self._selected_categories()
        mirror_raw = self.mirror_edit.text().strip()
        if st is None or not mirror_raw:
            return
        mirror = Path(mirror_raw)
        manifest = load_manifest(manifest_path_for_mirror(mirror))
        changed = find_changed_local_files(mirror, manifest, categories=cats)
        if not changed:
            QMessageBox.information(
                self,
                tr("Синхронизация по MTP"),
                tr("Нет новых или изменённых файлов для отправки на устройство."),
            )
            return
        self.progress_bar.setRange(0, max(1, len(changed)))
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(True)
        self.btn_cancel_op.setVisible(True)
        w = _MtpPushWorker(mirror, st, changed, parent=self)
        w.progress.connect(self._on_progress)
        w.finished_sync.connect(self._on_sync_done)
        w.failed.connect(self._on_sync_failed)
        w.finished.connect(w.deleteLater)
        self._sync_worker = w
        self._update_action_states()
        w.start()

    def _on_progress(self, cur: int, total: int, msg: str) -> None:
        if self._stopping:
            return
        self.progress_bar.setMaximum(max(1, total))
        self.progress_bar.setValue(cur)
        self.progress_bar.setFormat(f"{cur}/{total} — {msg}")

    def _on_cancel_op(self) -> None:
        if self._sync_worker is not None and hasattr(self._sync_worker, "cancel"):
            self._sync_worker.cancel()

    def _on_sync_done(self, summary: MtpSyncSummary) -> None:
        self._sync_worker = None
        if self._stopping:
            return
        self.progress_bar.setVisible(False)
        self.btn_cancel_op.setVisible(False)
        self._update_changes_status()
        if summary.direction == "pull" and summary.items_transferred > 0 and not summary.cancelled:
            self.synced_pull = True
            self._ensure_mirror_profile_activated()
        action = tr("Скачано с устройства") if summary.direction == "pull" else tr("Отправлено на устройство")
        msg = tr(
            "{action}: {count} ({size})\nПропущено: {skip}",
            action=action,
            count=summary.items_transferred,
            size=format_bytes(summary.bytes_transferred),
            skip=summary.skipped,
        )
        if summary.cancelled:
            msg = tr("Операция отменена.\n") + msg
        if summary.errors:
            msg += "\n\n" + tr("Ошибки ({count}):", count=len(summary.errors)) + "\n" + "\n".join(summary.errors[:10])
        QMessageBox.information(self, tr("Синхронизация по MTP"), msg)

    def _on_sync_failed(self, err: str) -> None:
        self._sync_worker = None
        if self._stopping:
            return
        self.progress_bar.setVisible(False)
        self.btn_cancel_op.setVisible(False)
        self._update_action_states()
        QMessageBox.warning(self, tr("Ошибка MTP"), err)

    def _ensure_mirror_profile_activated(self) -> DeviceProfile | None:
        mirror_raw = self.mirror_edit.text().strip()
        mirror = Path(mirror_raw)
        if not mirror.is_dir():
            return None
        st = self._selected_storage()
        if self._profile is not None:
            prof_name = self._profile.name
        else:
            dev_name = st.device_name if st else "Nintendo Switch"
            prof_name = f"{dev_name} (MTP)"
        sw_preset = PLATFORM_PRESETS["switch"]
        new_prof = DeviceProfile(
            name=prof_name,
            retroarch_dir=str(mirror),
            platform="switch",
            roms_prefix=str(sw_preset["roms_prefix"]),
            cores_prefix=str(sw_preset["cores_prefix"]),
            core_ext=str(sw_preset["core_ext"]),
            legacy_arcade_config_names=False,
            connection_type="mtp",
            mtp_device=st.device_name if st else (self._profile.mtp_device if self._profile else ""),
            mtp_storage=st.storage_name if st else (self._profile.mtp_storage if self._profile else ""),
            mtp_subpath=st.retroarch_subpath if st else (self._profile.mtp_subpath if self._profile else "retroarch"),
        )
        profiles = profiles_from_config(self.config)
        replaced = False
        for i, p in enumerate(profiles):
            if p.name.casefold() == prof_name.casefold():
                profiles[i] = new_prof
                replaced = True
                break
        if not replaced:
            profiles.append(new_prof)
        profiles_to_config(self.config, profiles, prof_name)
        try:
            self.config.save()
        except OSError:
            pass
        self.activated_profile = new_prof
        return new_prof

    def _on_activate_mirror(self) -> None:
        if self._ensure_mirror_profile_activated() is not None:
            self.accept()

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        if self._discover_worker is not None:
            stop_worker_safely(self._discover_worker, timeout_ms=1500)
            self._discover_worker = None
        if self._sync_worker is not None:
            stop_worker_safely(self._sync_worker, timeout_ms=2000)
            self._sync_worker = None

    def done(self, result: int) -> None:
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._stop_workers()
        super().closeEvent(event)
