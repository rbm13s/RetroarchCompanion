"""Application entry point for RetroArch Companion."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import sys

from PyQt6.QtWidgets import QApplication

from retroarch_companion import APP_NAME
from retroarch_companion.config import PROJECT_ROOT, AppConfig
from retroarch_companion.i18n import set_language
from retroarch_companion.ui.first_run_dialog import FirstRunDialog
from retroarch_companion.ui.main_window import MainWindow
from retroarch_companion.ui.style import apply_app_style


def _configure_logging() -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    log_dir = PROJECT_ROOT / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / "retroarch_companion.log"
        handlers.insert(
            0,
            RotatingFileHandler(
                log_file,
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            ),
        )
    except OSError:
        pass

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
    )


def main() -> int:
    _configure_logging()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    cfg = AppConfig.load()
    apply_app_style(app, set_fusion=True, theme=cfg.theme)
    set_language(cfg.language)

    if not cfg.retroarch_dir.strip():
        dlg = FirstRunDialog(cfg)
        dlg.exec()

    window = MainWindow(config=cfg)
    window.showMaximized()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
