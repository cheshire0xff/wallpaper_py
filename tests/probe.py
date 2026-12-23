"""
The real tray or window with a way in, for the end-to-end tests
(tests/virtual_app.py): `python -m tests.probe tray` is `wallpaper tray`, and
`... ui home` the window; the test asks what they show, and clicks in them.

A line in is a call, as JSON: the name of one of the OPERATIONS, then its
arguments. It runs on the main thread, between the app's own events. The line
out is its `Answer`. When the pipe closes (the test is done, or died), the app
gets a Ctrl+C.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
from collections.abc import Callable

from pydantic import BaseModel, JsonValue
from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from wallpaper_py import cli
from wallpaper_py.app.ui.settings import NEW
from wallpaper_py.app.ui.window import MainWindow
from wallpaper_py.core.model import MonitorId

TICKED = "✓ "


class Answer(BaseModel):
    value: JsonValue = None
    error: str | None = None  # what the operation raised


class Row(BaseModel):
    """A playlist's row on Home."""

    file: str
    details: str
    favourite: bool


class View(BaseModel):
    """What the window shows."""

    page: str
    status: str  # in the sidebar
    monitors: tuple[str, ...]  # in Home's drawing: "name: size · playlist"
    rows: dict[str, Row]  # Home's, by playlist name


def _top_level[W: QWidget](kind: type[W]) -> W:
    for widget in QApplication.topLevelWidgets():
        if isinstance(widget, kind):
            return widget
    raise LookupError(f"There is no {kind.__name__} (yet)")


# -- in the window -----------------------------------------------------------------


def view() -> JsonValue:
    window = _top_level(MainWindow)
    drawing = window.home.monitors_view.toolTip()
    shown = View(
        page=window.current_page(),
        status=window.sidebar.status.text(),
        monitors=tuple(drawing.splitlines()),
        rows={
            row.title.text(): Row(
                file=row.file.text(),
                details=row.details.text(),
                favourite=bool(row.view().favourite),
            )
            for row in window.home.rows.values()
        },
    )
    return shown.model_dump(mode="json")


def click(playlist: str, button: str) -> None:
    """In a playlist's row on Home: prev, next, fav, remove or hold."""
    for row in _top_level(MainWindow).home.rows.values():
        if row.title.text() == playlist:
            buttons = {
                "prev": row.prev_button,
                "next": row.next_button,
                "fav": row.fav_button,
                "remove": row.remove_button,
                "hold": row.hold_button,
            }
            buttons[button].click()


def add_playlist(monitor: str, name: str, folder: str) -> None:
    """In Settings, for this monitor: *New playlist…*, its fields, *Save*."""
    settings = _top_level(MainWindow).settings
    if settings.edited() is None:
        raise LookupError("The settings haven't come from the daemon (yet)")
    settings.select_monitor(MonitorId(monitor))
    choice = settings.playlist_combo
    choice.setCurrentIndex(choice.findData(NEW))
    editor = list(settings.editors.values())[-1]
    editor.name_edit.setText(name)
    editor.directory_edit.setText(folder)
    settings.save_button.click()


def close() -> None:
    window = _top_level(MainWindow)
    if window.settings.dirty():  # it would ask what to do with them
        raise LookupError("The daemon hasn't answered that it saved the settings (yet)")
    window.close()


# -- in the tray -------------------------------------------------------------------


def _items() -> list[QAction]:
    return [a for a in _top_level(QMenu).actions() if not a.isSeparator()]


def menu() -> JsonValue:
    """Its items, the ticked ones marked."""
    return [f"{TICKED if a.isChecked() else ''}{a.text()}" for a in _items()]


def choose(item: str) -> None:
    """Click the first item with this text."""
    next(a for a in _items() if a.text() == item).trigger()


OPERATIONS: dict[str, Callable[..., JsonValue]] = {
    f.__name__: f for f in (view, click, add_playlist, close, menu, choose)
}


class Probe(QObject):
    """Brings the calls from the pipe to the main thread, where the widgets are."""

    called = Signal(str)
    closed = Signal()  # the pipe

    def __init__(self) -> None:
        super().__init__()
        self.called.connect(self._answer)
        self.closed.connect(self._interrupt)
        # Stdin becomes empty, as the tray starts a window. Programs the app
        # runs would get our pipe with it, and wait for it (git on Windows).
        self._pipe = os.dup(0)
        with open(os.devnull, "rb") as empty:
            os.dup2(empty.fileno(), 0)

    def listen(self) -> None:
        """On a thread of its own, as reading a pipe blocks; until it closes."""
        # Unbuffered: a buffer holds a lock while it waits for a line, and
        # Python aborts if the process ends meanwhile.
        with open(self._pipe, "rb", buffering=0) as calls:
            for call in calls:
                self.called.emit(call.decode())
        self.closed.emit()

    @Slot(str)
    def _answer(self, call: str) -> None:
        name, *arguments = json.loads(call)
        try:
            answer = Answer(value=OPERATIONS[name](*arguments))
        except Exception as err:  # pylint: disable=broad-exception-caught
            answer = Answer(error=f"{type(err).__name__}: {err}")
        print(answer.model_dump_json(), flush=True)

    @Slot()
    def _interrupt(self) -> None:
        """By the event loop: Qt forgets a quit from before it runs."""
        signal.raise_signal(signal.SIGINT)


def main() -> int:
    probe = Probe()
    threading.Thread(target=probe.listen, daemon=True).start()
    return cli.main(["--backend", "virtual", *sys.argv[1:]])


if __name__ == "__main__":
    sys.exit(main())
