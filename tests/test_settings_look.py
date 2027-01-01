"""LookEditor alone; with the page around it: test_settings.py."""

from pytestqt.qtbot import QtBot
from PySide6.QtWidgets import QWidget

from wallpaper_py.app.ui.settings_dialogs import Dialogs
from wallpaper_py.app.ui.settings_draft import OVERLAY_HELP, OVERLAY_NAMES
from wallpaper_py.app.ui.settings_look import LookEditor
from wallpaper_py.core.model import ImageMode, Look, MonitorId, Overlay

ONE, OTHER = MonitorId("one"), MonitorId("other")


def test_the_overlay(qtbot: QtBot) -> None:
    """In every mode, one of them for each monitor."""
    page = QWidget()
    qtbot.addWidget(page)
    editor = LookEditor(Dialogs(), page, indent=0)
    choice = editor.overlay_choice
    assert choice.count() == len(Overlay) == len(OVERLAY_NAMES) == len(OVERLAY_HELP)
    edits: list[tuple[MonitorId, Look]] = []
    editor.edited.connect(lambda monitor, look: edits.append((monitor, look)))
    for mode in ImageMode:
        look = Look(mode)
        editor.show_look(ONE, look, look)
        assert choice.current_value() is Overlay.NONE
        assert not editor.overlay_row.isHidden()
        choice.set_current_index(choice.find_value(Overlay.EDGE))
        assert edits.pop() == (ONE, Look(mode, overlay=Overlay.EDGE))
    # Another monitor shows its own, which is no edit.
    corners = Look(overlay=Overlay.CORNERS)
    editor.show_look(OTHER, corners, corners)
    assert choice.current_value() is Overlay.CORNERS and not edits
    choice.set_current_index(0)
    assert edits == [(OTHER, Look())]
