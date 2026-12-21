"""Dialog for verifying RetroArch BIOS files in system/ (existence, case, and MD5)."""

from __future__ import annotations

import csv
from pathlib import Path
from urllib.parse import urlencode

from PyQt6.QtCore import QUrl, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QDesktopServices
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..bios_manager import (
    BiosCheckEntry,
    compute_file_md5,
    fix_bios_case,
    import_bios_file,
    match_and_import_bios_folder,
    resolve_system_dir,
    scan_bios_status,
)
from ..config import PROJECT_ROOT
from ..i18n import tr
from ..models import PlaylistInfo, format_bytes
from ..operation_history import OperationHistory
from .icons import fa_icon
from .qt_utils import (
    configure_resizable_table,
    confirm_destructive,
    escape_html,
    open_local_path,
    reorder_list_inplace,
    stop_worker_safely,
)
from .searchable_combo import SearchableComboBox
from .style import is_dark_theme, muted_text_hex


class _BiosScanWorker(QThread):
    finished_scan = pyqtSignal(int, object, object)  # gen, system_dir, list[BiosCheckEntry]
    error_occurred = pyqtSignal(int, str)

    def __init__(
        self,
        generation: int,
        retroarch_dir: Path,
        playlists: list[PlaylistInfo],
        scope: str,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.generation = generation
        self.retroarch_dir = retroarch_dir
        self.playlists = list(playlists)
        self.scope = scope
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            system_dir, entries = scan_bios_status(
                self.retroarch_dir, self.playlists, scope=self.scope
            )
            if not self._cancelled:
                self.finished_scan.emit(self.generation, system_dir, entries)
        except Exception as exc:
            if not self._cancelled:
                self.error_occurred.emit(self.generation, str(exc))


class _BiosImportWorker(QThread):
    finished_import = pyqtSignal(bool, int, object)  # ok, count, rels or error str

    def __init__(
        self,
        source_dir: Path,
        system_dir: Path,
        entries: list[BiosCheckEntry],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.source_dir = source_dir
        self.system_dir = system_dir
        self.entries = list(entries)

    def run(self) -> None:
        try:
            targets = [
                entry.expected_path for entry in self.entries
                if entry.status in {"missing", "wrong_case", "bad_md5"}
            ]
            with OperationHistory(PROJECT_ROOT / "cache" / "operation_history.json").capture(
                tr("Импорт BIOS из папки"), targets
            ):
                count, rels = match_and_import_bios_folder(
                    self.source_dir, self.system_dir, self.entries
                )
            self.finished_import.emit(True, count, rels)
        except Exception as exc:
            self.finished_import.emit(False, 0, str(exc))


class BiosDialog(QDialog):
    """Dialog for inspecting RetroArch BIOS files, fixing filename casing, and importing."""

    def __init__(
        self,
        retroarch_dir: Path,
        playlists: list[PlaylistInfo],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.retroarch_dir = Path(retroarch_dir)
        self.playlists = list(playlists)
        self._system_dir = resolve_system_dir(self.retroarch_dir)

        self._entries: list[BiosCheckEntry] = []
        self._visible_entries: list[BiosCheckEntry] = []
        self._scan_worker: _BiosScanWorker | None = None
        self._import_worker: _BiosImportWorker | None = None
        self._scan_gen: int = 0
        self._pending_rescan: bool = False
        self._stopping: bool = False

        self.setWindowTitle(tr("Проверка BIOS (папка system/)"))
        self.setWindowIcon(fa_icon("microchip", "primary"))
        self.resize(1040, 680)

        self._build_ui()
        self._start_scan()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        # Top system/ folder bar
        top_row = QHBoxLayout()
        self.sys_dir_lbl = QLabel(
            f"<b>{escape_html(tr('Папка system/:'))}</b> <code>{escape_html(str(self._system_dir))}</code>"
        )
        self.sys_dir_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top_row.addWidget(self.sys_dir_lbl, 1)

        self.btn_open_sys = QPushButton(tr("Открыть папку system"))
        self.btn_open_sys.setIcon(fa_icon("folder-open", "folder"))
        self.btn_open_sys.clicked.connect(self._open_system_dir)
        top_row.addWidget(self.btn_open_sys)
        root.addLayout(top_row)

        # Filters row
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel(tr("Область:")))
        self.scope_combo = SearchableComboBox()
        self.scope_combo.addItem(tr("Ядра из плейлистов"), "playlists")
        self.scope_combo.addItem(tr("Все установленные ядра"), "installed")
        self.scope_combo.addItem(tr("Все .info файлы"), "all_info")
        self.scope_combo.currentIndexChanged.connect(self._on_scope_changed)
        filter_row.addWidget(self.scope_combo)

        filter_row.addWidget(QLabel(tr("Статус:")))
        self.status_combo = SearchableComboBox()
        self.status_combo.addItem(tr("Все"), "all")
        self.status_combo.addItem(tr("Только проблемы"), "problems")
        self.status_combo.addItem(tr("Нет обязательных"), "missing_req")
        self.status_combo.addItem(tr("Неверный регистр"), "wrong_case")
        self.status_combo.addItem(tr("Несовпадение MD5"), "bad_md5")
        self.status_combo.addItem(tr("Найденные (OK)"), "ok")
        self.status_combo.currentIndexChanged.connect(self._rebuild_table)
        filter_row.addWidget(self.status_combo)

        self.chk_hide_optional = QCheckBox(tr("Скрыть необязательные"))
        self.chk_hide_optional.stateChanged.connect(self._rebuild_table)
        filter_row.addWidget(self.chk_hide_optional)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(tr("Поиск ядра или файла BIOS..."))
        self.search_edit.textChanged.connect(self._rebuild_table)
        filter_row.addWidget(self.search_edit, 1)

        self.btn_rescan = QPushButton(tr("Обновить"))
        self.btn_rescan.setIcon(fa_icon("arrows-rotate", "primary"))
        self.btn_rescan.clicked.connect(self._start_scan)
        filter_row.addWidget(self.btn_rescan)
        root.addLayout(filter_row)

        self.summary_lbl = QLabel(tr("Сканирование BIOS..."))
        self.summary_lbl.setStyleSheet(f"color: {muted_text_hex()};")
        root.addWidget(self.summary_lbl)

        # Table
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            [
                tr("Ядро"),
                tr("Файл (в system/)"),
                tr("Тип"),
                tr("Статус"),
                tr("MD5"),
                tr("Описание"),
            ]
        )
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_resizable_table(
            self.table,
            [170, 170, 95, 130, 130, 280],
            on_sort=lambda perm: reorder_list_inplace(self._visible_entries, perm),
        )
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        root.addWidget(self.table, 1)

        # Details box
        self.detail_lbl = QLabel("—")
        self.detail_lbl.setWordWrap(True)
        self.detail_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        if is_dark_theme():
            self.detail_lbl.setStyleSheet(
                "background: #1b1b1b; border: 1px solid #3c3c3c; border-radius: 4px; padding: 6px;"
            )
        else:
            self.detail_lbl.setStyleSheet(
                "background: #ffffff; border: 1px solid #cbd5e1; border-radius: 4px; padding: 6px;"
            )
        root.addWidget(self.detail_lbl)

        # Action buttons
        btn_row = QHBoxLayout()
        self.btn_fix_case_one = QPushButton(tr("Исправить регистр"))
        self.btn_fix_case_one.setIcon(fa_icon("wrench", "warning"))
        self.btn_fix_case_one.setEnabled(False)
        self.btn_fix_case_one.clicked.connect(self._fix_selected_case)
        btn_row.addWidget(self.btn_fix_case_one)

        self.btn_fix_case_all = QPushButton(tr("Исправить регистр (все)"))
        self.btn_fix_case_all.setIcon(fa_icon("wand-magic-sparkles", "warning"))
        self.btn_fix_case_all.setEnabled(False)
        self.btn_fix_case_all.clicked.connect(self._fix_all_cases)
        btn_row.addWidget(self.btn_fix_case_all)

        self.btn_import_one = QPushButton(tr("Указать файл BIOS..."))
        self.btn_import_one.setIcon(fa_icon("file-import", "primary"))
        self.btn_import_one.setEnabled(False)
        self.btn_import_one.clicked.connect(self._import_single_file)
        btn_row.addWidget(self.btn_import_one)

        self.btn_search_online = QPushButton(tr("Поиск BIOS в Google"))
        self.btn_search_online.setIcon(fa_icon("magnifying-glass", "primary"))
        self.btn_search_online.setEnabled(False)
        self.btn_search_online.clicked.connect(self._search_selected_online)
        btn_row.addWidget(self.btn_search_online)

        self.btn_import_folder = QPushButton(tr("Импорт из папки..."))
        self.btn_import_folder.setIcon(fa_icon("folder-open", "success"))
        self.btn_import_folder.setEnabled(False)
        self.btn_import_folder.clicked.connect(self._import_from_folder)
        btn_row.addWidget(self.btn_import_folder)

        btn_row.addStretch()

        self.btn_export = QPushButton(tr("Экспорт отчёта..."))
        self.btn_export.setIcon(fa_icon("file-export"))
        self.btn_export.setEnabled(False)
        self.btn_export.clicked.connect(self._export_report)
        btn_row.addWidget(self.btn_export)

        btn_close = QPushButton(tr("Закрыть"))
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        root.addLayout(btn_row)

    def _on_scope_changed(self) -> None:
        self._start_scan()

    def _start_scan(self) -> None:
        if self._stopping:
            return
        self._scan_gen += 1
        gen = self._scan_gen
        if self._scan_worker is not None and self._scan_worker.isRunning():
            self._pending_rescan = True
            self._scan_worker.cancel()
            return
        self._pending_rescan = False
        scope = str(self.scope_combo.currentData() or "playlists")
        self.btn_rescan.setEnabled(False)
        self.summary_lbl.setText(tr("Сканирование BIOS..."))
        worker = _BiosScanWorker(
            gen, self.retroarch_dir, self.playlists, scope, parent=self
        )
        worker.finished_scan.connect(self._on_scan_finished)
        worker.error_occurred.connect(self._on_scan_error)
        worker.finished.connect(self._on_scan_worker_done)
        self._scan_worker = worker
        worker.start()

    def _on_scan_worker_done(self) -> None:
        if self._scan_worker is not None:
            self._scan_worker.deleteLater()
            self._scan_worker = None
        if not self._stopping and self._pending_rescan:
            self._pending_rescan = False
            self._start_scan()

    def _on_scan_error(self, gen: int, message: str) -> None:
        if self._stopping or gen != self._scan_gen:
            return
        self.btn_rescan.setEnabled(True)
        self.summary_lbl.setText(tr("Ошибка сканирования BIOS: {error}", error=message))

    def _on_scan_finished(self, gen: int, system_dir: object, entries: object) -> None:
        if self._stopping or gen != self._scan_gen:
            return
        self.btn_rescan.setEnabled(True)
        if isinstance(system_dir, Path):
            self._system_dir = system_dir
            self.sys_dir_lbl.setText(
                f"<b>{escape_html(tr('Папка system/:'))}</b> <code>{escape_html(str(system_dir))}</code>"
            )
        if isinstance(entries, list):
            self._entries = entries
            self._rebuild_table()

    def _status_display(
        self, entry: BiosCheckEntry
    ) -> tuple[str, QColor, QColor | None]:
        green = QColor(90, 200, 120)
        amber = QColor(230, 180, 90)
        red = QColor(225, 95, 95)
        muted = QColor(160, 160, 160)
        tint_amber = QColor(110, 80, 30, 75)
        tint_red = QColor(95, 40, 40, 75)

        if entry.status == "ok":
            return tr("✓ OK (MD5)"), green, None
        if entry.status == "present":
            return tr("✓ Найден"), green, None
        if entry.status == "wrong_case":
            return tr("⚠ Регистр"), amber, tint_amber
        if entry.status == "bad_md5":
            return tr("✗ Битый MD5"), red, tint_red
        if entry.requirement.optional:
            return tr("— Нет (опц.)"), muted, None
        return tr("✗ Нет (обязат.)"), red, tint_red

    def _update_summary(self) -> None:
        total = len(self._entries)
        ok_cnt = sum(1 for e in self._entries if e.status in ("ok", "present"))
        miss_req = sum(
            1
            for e in self._entries
            if e.status == "missing" and not e.requirement.optional
        )
        case_cnt = sum(1 for e in self._entries if e.status == "wrong_case")
        bad_cnt = sum(1 for e in self._entries if e.status == "bad_md5")
        self.summary_lbl.setText(
            tr(
                "Всего проверок: {total} | Найдено: {ok} | Нет обязательных: {miss} | "
                "Неверный регистр: {case} | Битый MD5: {bad} | Показано: {shown}",
                total=total,
                ok=ok_cnt,
                miss=miss_req,
                case=case_cnt,
                bad=bad_cnt,
                shown=len(self._visible_entries),
            )
        )
        self.btn_fix_case_all.setEnabled(case_cnt > 0)
        self.btn_import_folder.setEnabled(bool(self._entries))
        self.btn_export.setEnabled(bool(self._entries))

    def _rebuild_table(self) -> None:
        status_filter = str(self.status_combo.currentData() or "all")
        hide_opt = self.chk_hide_optional.isChecked()
        q = self.search_edit.text().strip().casefold()

        visible: list[BiosCheckEntry] = []
        for e in self._entries:
            req = e.requirement
            if hide_opt and req.optional:
                continue
            if status_filter == "problems":
                if e.status in ("ok", "present") or (e.status == "missing" and req.optional):
                    continue
            elif status_filter == "missing_req":
                if not (e.status == "missing" and not req.optional):
                    continue
            elif status_filter == "wrong_case":
                if e.status != "wrong_case":
                    continue
            elif status_filter == "bad_md5":
                if e.status != "bad_md5":
                    continue
            elif status_filter == "ok":
                if e.status not in ("ok", "present"):
                    continue

            if q:
                hay = f"{req.core_display_name} {req.rel_path} {req.description}".casefold()
                if q not in hay:
                    continue
            visible.append(e)

        self._visible_entries = visible
        self._update_summary()

        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(visible))
            for row, entry in enumerate(visible):
                req = entry.requirement
                self.table.setItem(row, 0, QTableWidgetItem(req.core_display_name))
                self.table.setItem(row, 1, QTableWidgetItem(req.rel_path))

                type_item = QTableWidgetItem(
                    tr("Опц.") if req.optional else tr("Обязат.")
                )
                type_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, 2, type_item)

                st_txt, st_col, row_bg = self._status_display(entry)
                st_item = QTableWidgetItem(st_txt)
                st_item.setForeground(st_col)
                self.table.setItem(row, 3, st_item)

                if entry.actual_md5:
                    md5_txt = f"{entry.actual_md5[:12]}..."
                elif req.expected_md5s:
                    md5_txt = f"({req.expected_md5s[0][:10]}...)"
                else:
                    md5_txt = "—"
                md5_item = QTableWidgetItem(md5_txt)
                md5_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, 4, md5_item)

                self.table.setItem(row, 5, QTableWidgetItem(req.description))

                if row_bg is not None:
                    bg_brush = QBrush(row_bg)
                    for col in range(6):
                        self.table.item(row, col).setBackground(bg_brush)

            if visible:
                self.table.selectRow(0)
        finally:
            self.table.setUpdatesEnabled(True)
            self.table.blockSignals(False)
        self._on_selection_changed()

    def _selected_entry(self) -> BiosCheckEntry | None:
        row = self.table.currentRow()
        if 0 <= row < len(self._visible_entries):
            return self._visible_entries[row]
        return None

    def _on_selection_changed(self) -> None:
        entry = self._selected_entry()
        self.btn_fix_case_one.setEnabled(entry is not None and entry.status == "wrong_case")
        self.btn_import_one.setEnabled(entry is not None)
        self.btn_search_online.setEnabled(
            entry is not None
            and entry.status in {"bad_md5", "missing"}
        )
        if entry is None:
            self.detail_lbl.setText("—")
            return

        req = entry.requirement
        lines = [
            f"<b>{escape_html(tr('Ожидаемый путь:'))}</b> <code>{escape_html(str(entry.expected_path))}</code>"
        ]
        if entry.status == "wrong_case" and entry.actual_rel_path:
            lines.append(
                f"<b>{escape_html(tr('Фактически на диске:'))}</b> "
                f"<code>{escape_html(entry.actual_rel_path)}</code>"
            )
        if entry.actual_path is not None:
            size_note = f" ({format_bytes(entry.size_bytes)})"
            lines.append(
                f"<b>{escape_html(tr('Фактический MD5:'))}</b> "
                f"<code>{escape_html(entry.actual_md5 or '—')}</code>{escape_html(size_note)}"
            )
        if req.expected_md5s:
            exp_list = ", ".join(req.expected_md5s)
            lines.append(
                f"<b>{escape_html(tr('Эталонный MD5:'))}</b> <code>{escape_html(exp_list)}</code>"
            )
        if req.used_by_playlists:
            lines.append(
                f"<b>{escape_html(tr('Плейлисты:'))}</b> {escape_html(', '.join(req.used_by_playlists))}"
            )
        self.detail_lbl.setText("<br>".join(lines))

    def _search_selected_online(self) -> None:
        entry = self._selected_entry()
        if (
            entry is None
            or entry.status not in {"bad_md5", "missing"}
        ):
            return
        filename = Path(entry.requirement.rel_path).name
        terms = [f'"{filename}"']
        terms.extend(f'"{checksum}"' for checksum in entry.requirement.expected_md5s)
        terms.append("(download OR archive OR zip OR 7z)")
        query = " ".join(terms)
        url = QUrl("https://www.google.com/search?" + urlencode({"q": query}))
        QDesktopServices.openUrl(url)

    def _open_system_dir(self) -> None:
        if self._system_dir.is_dir():
            open_local_path(self._system_dir)
        else:
            QMessageBox.warning(
                self,
                tr("Папка не найдена"),
                tr("Директория не существует:\n{path}", path=self._system_dir),
            )

    def _fix_selected_case(self) -> None:
        entry = self._selected_entry()
        if entry is None or entry.status != "wrong_case":
            return
        try:
            paths = [self._system_dir / entry.actual_rel_path,
                     self._system_dir / entry.requirement.rel_path]
            with OperationHistory(PROJECT_ROOT / "cache" / "operation_history.json").capture(
                tr("Исправление регистра имени BIOS"), paths
            ):
                fix_bios_case(self._system_dir, entry.actual_rel_path, entry.requirement.rel_path)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self._start_scan()

    def _fix_all_cases(self) -> None:
        targets = [e for e in self._entries if e.status == "wrong_case"]
        if not targets:
            return
        unique_rels: list[BiosCheckEntry] = []
        seen: set[str] = set()
        for e in targets:
            rel_cf = e.requirement.rel_path.casefold()
            if rel_cf not in seen:
                seen.add(rel_cf)
                unique_rels.append(e)
        if not confirm_destructive(
            self,
            tr("Исправление регистра"),
            tr(
                "Переименовать файлы BIOS ({count}) в точный регистр, требуемый RetroArch?",
                count=len(unique_rels),
            ),
        ):
            return
        fixed = 0
        errors: list[str] = []
        paths = [self._system_dir / rel for e in unique_rels
                 for rel in (e.actual_rel_path, e.requirement.rel_path)]
        with OperationHistory(PROJECT_ROOT / "cache" / "operation_history.json").capture(
            tr("Исправление регистра имён BIOS"), paths
        ):
            for e in unique_rels:
                try:
                    fix_bios_case(self._system_dir, e.actual_rel_path, e.requirement.rel_path)
                    fixed += 1
                except OSError as exc:
                    errors.append(f"{e.requirement.rel_path}: {exc}")
        msg = tr("Исправлено имён файлов: {count}.", count=fixed)
        if errors:
            msg += "\n\n" + "\n".join(errors[:5])
            QMessageBox.warning(self, tr("Исправление регистра"), msg)
        else:
            QMessageBox.information(self, tr("Исправление регистра"), msg)
        self._start_scan()

    def _import_single_file(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            return
        if entry.actual_path is not None and entry.actual_path.is_file():
            if not confirm_destructive(
                self,
                tr("Перезаписать BIOS"),
                tr(
                    "Файл BIOS уже существует:\n{path}\nЗаменить его новым файлом?",
                    path=entry.expected_path,
                ),
            ):
                return

        path_str, _ = QFileDialog.getOpenFileName(
            self,
            tr("Выбрать файл BIOS ({name})", name=entry.requirement.rel_path),
            str(self._system_dir if self._system_dir.is_dir() else self.retroarch_dir),
            tr("Все файлы (*)"),
        )
        if not path_str:
            return
        src = Path(path_str)
        expected_md5s = entry.requirement.expected_md5s
        if expected_md5s:
            digest = compute_file_md5(src)
            if not digest or digest not in expected_md5s:
                if not confirm_destructive(
                    self,
                    tr("Несовпадение MD5"),
                    tr(
                        "MD5 выбранного файла ({actual}) не совпадает с эталонным ({expected}).\n"
                        "Всё равно скопировать как «{target}»?",
                        actual=digest or "?",
                        expected=expected_md5s[0],
                        target=entry.requirement.rel_path,
                    ),
                ):
                    return
        try:
            target = self._system_dir / entry.requirement.rel_path
            with OperationHistory(PROJECT_ROOT / "cache" / "operation_history.json").capture(
                tr("Импорт файла BIOS"), [target]
            ):
                import_bios_file(src, self._system_dir, entry.requirement.rel_path)
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        self._start_scan()

    def _import_from_folder(self) -> None:
        if self._import_worker is not None and self._import_worker.isRunning():
            return
        folder = QFileDialog.getExistingDirectory(
            self,
            tr("Выберите папку с файлами BIOS"),
            str(Path.home()),
        )
        if not folder:
            return
        self.btn_import_folder.setEnabled(False)
        self.summary_lbl.setText(tr("Импорт BIOS из папки..."))
        w = _BiosImportWorker(
            Path(folder), self._system_dir, self._entries, parent=self
        )
        w.finished_import.connect(self._on_import_folder_finished)
        w.finished.connect(self._on_import_worker_done)
        self._import_worker = w
        w.start()

    def _on_import_worker_done(self) -> None:
        if self._import_worker is not None:
            self._import_worker.deleteLater()
            self._import_worker = None
        if not self._stopping:
            self.btn_import_folder.setEnabled(True)

    def _on_import_folder_finished(
        self, ok: bool, count: int, payload: object
    ) -> None:
        if self._stopping:
            return
        if not ok:
            QMessageBox.warning(self, tr("Ошибка"), str(payload))
            self._rebuild_table()
            return
        rels = payload if isinstance(payload, list) else []
        if count == 0:
            QMessageBox.information(
                self,
                tr("Импорт BIOS"),
                tr("Подходящих недостающих файлов BIOS в выбранной папке не найдено."),
            )
            self._rebuild_table()
            return

        preview = "\n".join(f"• {r}" for r in rels[:15])
        if len(rels) > 15:
            preview += f"\n... (+{len(rels) - 15})"
        QMessageBox.information(
            self,
            tr("Импорт BIOS"),
            tr("Импортировано файлов BIOS: {count}\n\n{files}", count=count, files=preview),
        )
        self._start_scan()

    def _export_report(self) -> None:
        rows = self._visible_entries or self._entries
        if not rows:
            return
        default_name = str(self.retroarch_dir / "bios_report.csv")
        out_path_str, _ = QFileDialog.getSaveFileName(
            self,
            tr("Сохранить отчёт BIOS"),
            default_name,
            "CSV (*.csv);;Text (*.txt)",
        )
        if not out_path_str:
            return
        out_path = Path(out_path_str)
        try:
            if out_path.suffix.lower() == ".txt":
                lines = [
                    f"{e.requirement.core_display_name} | {e.requirement.rel_path} | "
                    f"{'OPT' if e.requirement.optional else 'REQ'} | {e.status} | "
                    f"{e.actual_md5 or '-'} | {e.requirement.description}"
                    for e in rows
                ]
                out_path.write_text("\n".join(lines), encoding="utf-8")
            else:
                with open(out_path, "w", encoding="utf-8-sig", newline="") as fh:
                    writer = csv.writer(fh)
                    writer.writerow(
                        ["Core", "File", "Type", "Status", "ActualMD5", "ExpectedMD5", "Description"]
                    )
                    for e in rows:
                        writer.writerow(
                            [
                                e.requirement.core_display_name,
                                e.requirement.rel_path,
                                "optional" if e.requirement.optional else "required",
                                e.status,
                                e.actual_md5,
                                ";".join(e.requirement.expected_md5s),
                                e.requirement.description,
                            ]
                        )
        except OSError as exc:
            QMessageBox.warning(self, tr("Ошибка"), str(exc))
            return
        QMessageBox.information(
            self,
            tr("Отчёт сохранён"),
            tr("Файл сохранён:\n{path}", path=out_path),
        )

    def _stop_workers(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        self._pending_rescan = False
        if self._scan_worker is not None:
            self._scan_worker.cancel()
        stop_worker_safely(self._scan_worker, timeout_ms=2000)
        stop_worker_safely(self._import_worker, timeout_ms=2000)
        self._scan_worker = None
        self._import_worker = None

    def done(self, result: int) -> None:
        self._stop_workers()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._stop_workers()
        super().closeEvent(event)
