"""Shared pytest configuration and deterministic locale setup."""

from __future__ import annotations

import os
from pathlib import Path
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import retroarch_companion.config as _cfg_mod
from retroarch_companion.i18n import set_language


@pytest.fixture(autouse=True)
def _pin_test_language():
    """Keep default test language deterministic ('ru') unless a test changes it."""
    set_language("ru")
    yield
    set_language("ru")


@pytest.fixture(autouse=True)
def _isolate_default_config_path(tmp_path: Path, monkeypatch):
    """Prevent any test from accidentally writing to the workspace's real config.json."""
    monkeypatch.setattr(_cfg_mod, "DEFAULT_CONFIG_PATH", tmp_path / "isolated_config.json")
