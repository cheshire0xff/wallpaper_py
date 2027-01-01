"""
Shared test setup: Qt runs offscreen (CI has no desktop, and tests never
show a tray icon), and every test, with every process it starts, runs on a
virtual desktop of its own (backends/virtual.py): no test can reach a real
running app, real state or, through `backends`, the real desktop.
"""

import os
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from wallpaper_py.core import paths

os.environ["QT_QPA_PLATFORM"] = "offscreen"


@pytest.fixture(autouse=True, scope="session")
def qt_application(qapp: QApplication) -> QApplication:
    """
    Create the QApplication before anything else can create a plain
    QCoreApplication (e.g. `wallpaper run` in a test).
    """
    return qapp


@pytest.fixture(autouse=True)
def virtual_desktop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Its folder (without monitors: the test writes them, if it needs any)."""
    folder = tmp_path / "user"
    monkeypatch.setenv(paths.VIRTUAL_VARIABLE, str(folder))
    return folder
