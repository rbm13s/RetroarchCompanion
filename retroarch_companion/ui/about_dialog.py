"""About dialog with MIT license text, GitHub link, and background release update check."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import requests
from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from .. import APP_NAME, USER_AGENT, __version__
from ..config import PROJECT_ROOT
from ..i18n import tr
from .icons import fa_icon
from .qt_utils import escape_html, stop_worker_safely
from .style import is_dark_theme, muted_text_hex

logger = logging.getLogger(__name__)

GITHUB_REPO = "rbm13s/RetroarchCompanion"
GITHUB_URL = f"https://github.com/{GITHUB_REPO}"
RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE_URL = f"{GITHUB_URL}/releases"

_VERSION_NUMS_RE = re.compile(r"\d+")


def parse_semver(tag: str) -> tuple[int, ...]:
    """Extract numeric version tuple from a tag like 'v1.2.3'."""
    nums = [int(x) for x in _VERSION_NUMS_RE.findall(tag or "")]
    return tuple(nums) if nums else (0,)


def is_newer_version(latest_tag: str, current_version: str = __version__) -> bool:
    """Return True if latest_tag represents a strictly newer version than current_version."""
    lat = list(parse_semver(latest_tag))
    cur = list(parse_semver(current_version))
    width = max(len(lat), len(cur))
    lat.extend([0] * (width - len(lat)))
    cur.extend([0] * (width - len(cur)))
    return tuple(lat) > tuple(cur)


def _fetch_latest_release_via_redirect(timeout: int = 10) -> tuple[str, str, str] | None:
    """Fallback using GitHub's public /releases/latest redirect (consumes zero API quota)."""
    latest_url = f"{RELEASES_PAGE_URL}/latest"
    resp = requests.head(
        latest_url,
        headers={"User-Agent": USER_AGENT},
        allow_redirects=True,
        timeout=timeout,
    )
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    final_url = str(resp.url or "").strip()
    marker = "/releases/tag/"
    if marker not in final_url:
        return None
    tag = final_url.split(marker, 1)[1].split("?", 1)[0].split("#", 1)[0].strip("/")
    if not tag:
        return None
    return tag, final_url, tag


def fetch_latest_github_release(
    github_token: str = "",
    timeout: int = 10,
) -> tuple[str, str, str] | None:
    """Fetch (tag_name, html_url, title) for the latest GitHub release, or None if 404."""
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/vnd.github+json",
    }
    clean_token = (github_token or "").strip()
    if clean_token:
        headers["Authorization"] = f"Bearer {clean_token}"

    resp = requests.get(RELEASES_API_URL, headers=headers, timeout=timeout)
    if resp.status_code == 404:
        return None
    if resp.status_code in (403, 429):
        return _fetch_latest_release_via_redirect(timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict):
        return None
    tag = str(data.get("tag_name") or "").strip()
    url = str(data.get("html_url") or RELEASES_PAGE_URL).strip()
    title = str(data.get("name") or tag).strip()
    if not tag:
        return None
    return tag, url, title


def _load_license_text() -> str:
    lic_path: Path = PROJECT_ROOT / "LICENSE"
    if lic_path.is_file():
        try:
            return lic_path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            pass
    return (
        "MIT License\n\n"
        "Copyright (c) 2026 rbm13s\n\n"
        "Permission is hereby granted, free of charge, to any person obtaining a copy "
        "of this software and associated documentation files (the \"Software\"), to deal "
        "in the Software without restriction, including without limitation the rights "
        "to use, copy, modify, merge, publish, distribute, sublicense, and/or sell "
        "copies of the Software."
    )


class _ReleaseCheckWorker(QThread):
    check_finished = pyqtSignal(bool, str, str, str)  # ok, tag, url, error_or_title

    def __init__(self, github_token: str = "", parent=None) -> None:
        super().__init__(parent)
        self.github_token = github_token

    def run(self) -> None:
        try:
            info = fetch_latest_github_release(self.github_token)
            if info is None:
                self.check_finished.emit(True, "", RELEASES_PAGE_URL, "")
            else:
                tag, url, title = info
                self.check_finished.emit(True, tag, url, title)
        except Exception as exc:
            self.check_finished.emit(False, "", "", str(exc))


class AboutDialog(QDialog):
    """About dialog showing version, GitHub link, MIT license, and background update check."""

    def __init__(
        self,
        github_token: str = "",
        *,
        auto_check: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._github_token = github_token
        self._worker: _ReleaseCheckWorker | None = None
        self._stopping = False

        self.setWindowTitle(tr("О программе — {app_name}", app_name=APP_NAME))
        self.setWindowIcon(fa_icon("circle-question", "primary"))
        self.resize(560, 460)

        self._build_ui()
        if auto_check:
            self.start_update_check()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        title_lbl = QLabel(f"<h2>{escape_html(APP_NAME)} v{escape_html(__version__)}</h2>")
        root.addWidget(title_lbl)

        desc_lbl = QLabel(
            tr(
                "Утилита для управления установками RetroArch: эскизы, оверлеи, шейдеры, "
                "плейлисты, переназначение управления, читы, BIOS и бэкапы."
            )
        )
        desc_lbl.setWordWrap(True)
        root.addWidget(desc_lbl)

        gh_lbl = QLabel(
            f'<b>GitHub:</b> <a href="{GITHUB_URL}">{escape_html(GITHUB_URL)}</a>'
        )
        gh_lbl.setTextFormat(Qt.TextFormat.RichText)
        gh_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        gh_lbl.setOpenExternalLinks(True)
        root.addWidget(gh_lbl)

        # Update check row
        upd_row = QHBoxLayout()
        self.update_lbl = QLabel(tr("Проверка обновлений..."))
        self.update_lbl.setWordWrap(True)
        self.update_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.update_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.update_lbl.setOpenExternalLinks(True)
        self.update_lbl.setStyleSheet(f"color: {muted_text_hex()};")
        upd_row.addWidget(self.update_lbl, 1)

        self.btn_recheck = QPushButton(tr("Проверить обновления"))
        self.btn_recheck.setIcon(fa_icon("arrows-rotate", "primary"))
        self.btn_recheck.clicked.connect(self.start_update_check)
        upd_row.addWidget(self.btn_recheck)
        root.addLayout(upd_row)

        # License box
        lic_hdr = QLabel(f"<b>{escape_html(tr('Лицензия (MIT):'))}</b>")
        root.addWidget(lic_hdr)

        self.license_edit = QPlainTextEdit()
        self.license_edit.setReadOnly(True)
        self.license_edit.setPlainText(_load_license_text())
        root.addWidget(self.license_edit, 1)

        # Close button
        bot = QHBoxLayout()
        bot.addStretch(1)
        btn_close = QPushButton(tr("Закрыть"))
        btn_close.setDefault(True)
        btn_close.clicked.connect(self.accept)
        bot.addWidget(btn_close)
        root.addLayout(bot)

    def start_update_check(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self.btn_recheck.setEnabled(False)
        self.update_lbl.setStyleSheet(f"color: {muted_text_hex()};")
        self.update_lbl.setText(escape_html(tr("Проверка обновлений на GitHub...")))
        w = _ReleaseCheckWorker(self._github_token, parent=self)
        w.check_finished.connect(self._on_check_finished)
        w.finished.connect(self._on_worker_done)
        self._worker = w
        w.start()

    def _on_worker_done(self) -> None:
        if self._worker is not None:
            self._worker.deleteLater()
            self._worker = None
        if not self._stopping:
            self.btn_recheck.setEnabled(True)

    def _on_check_finished(self, ok: bool, tag: str, url: str, detail: str) -> None:
        if self._stopping:
            return
        if not ok:
            self.update_lbl.setStyleSheet(f"color: {muted_text_hex()};")
            self.update_lbl.setText(
                escape_html(tr("Не удалось проверить обновления: {error}", error=detail))
            )
            return

        if tag and is_newer_version(tag, __version__):
            accent = "#22c55e" if is_dark_theme() else "#15803d"
            self.update_lbl.setStyleSheet(f"color: {accent}; font-weight: bold;")
            msg = escape_html(tr("Доступно обновление: {tag}", tag=tag))
            link_txt = escape_html(tr("Открыть релиз на GitHub ↗"))
            self.update_lbl.setText(f'{msg} — <a href="{escape_html(url)}">{link_txt}</a>')
        else:
            self.update_lbl.setStyleSheet(f"color: {muted_text_hex()};")
            self.update_lbl.setText(
                escape_html(tr("У вас установлена актуальная версия ({ver}).", ver=f"v{__version__}"))
            )

    def _stop_worker(self) -> None:
        self._stopping = True
        stop_worker_safely(self._worker, timeout_ms=2000)
        self._worker = None

    def done(self, result: int) -> None:
        self._stop_worker()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._stop_worker()
        super().closeEvent(event)
