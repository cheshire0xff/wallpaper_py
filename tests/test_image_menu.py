"""
An image's menu (app/ui/image_menu.py): what it offers for an image, from
the lists as read, the playlists and whether its file is gone; and the
actions done in the window process. The default app and the file manager
are faked: a test never opens anything on the desktop.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, QPoint, Qt, QUrl
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from pytestqt.qtbot import QtBot

from wallpaper_py.app.ui.popups import MenuEntry, PopupMenu
from wallpaper_py.app.ui.entries import Entry
from wallpaper_py.app.ui.grid import Marks
from wallpaper_py.app.ui.image_menu import (
    ImageAction,
    ImageActions,
    current_menu,
    image_menu,
)
from wallpaper_py.core.model import WallpaperError
from wallpaper_py.protocol import MarkRequest, PickRequest, PlaylistView

PLAYLISTS = [("konachan-id", "konachan"), ("fantasy-id", "fantasy")]
# A menu's end with these playlists, the same for every image.
AFTER_THE_TOGGLES = [
    None,
    "Show on konachan",
    "Show on fantasy",
    None,
    "Open in default app",
    "Show in folder",
    "Copy path",
]


class FakeDesktop:
    """The default app and the file manager, recorded; never the real ones."""

    def __init__(self) -> None:
        self.opened: list[QUrl] = []
        self.shown: list[Path] = []
        self.threads: list[threading.Thread] = []  # where each was shown from
        self.opens = True  # what opening a file answers
        self.error: Exception | None = None  # what showing one raises

    def open_url(self, url: QUrl) -> bool:
        self.opened.append(url)
        return self.opens

    def show_in_folder(self, path: Path) -> None:
        self.threads.append(threading.current_thread())
        self.shown.append(path)
        if self.error is not None:
            raise self.error

    def actions(self, parent: QObject | None = None) -> ImageActions:
        return ImageActions(
            open_url=self.open_url, show_in_folder=self.show_in_folder, parent=parent
        )


class Said:
    """`failed`'s (origin, why), recorded."""

    def __init__(self, said: list[tuple[object, str]]) -> None:
        self.said = said

    def __call__(self, origin: object, why: str) -> None:
        self.said.append((origin, why))


def texts(menu: Sequence[MenuEntry | None]) -> list[str | None]:
    return [entry.text if entry is not None else None for entry in menu]


def named(menu: Sequence[MenuEntry | None], text: str) -> MenuEntry:
    return next(e for e in menu if e is not None and e.text == text)


def enabled(menu: Sequence[MenuEntry | None]) -> list[str]:
    return [e.text for e in menu if e is not None and e.enabled]


def right_click(
    widget: QWidget,
    point: QPoint,
    reason: QContextMenuEvent.Reason = QContextMenuEvent.Reason.Mouse,
) -> None:
    """What the platform sends for a right-click (or the menu key) there."""
    event = QContextMenuEvent(reason, point, widget.mapToGlobal(point))
    QApplication.sendEvent(widget, event)


def choose(menu: PopupMenu, text: str) -> None:
    """Click the open menu's entry with this text, as the user does."""
    row = texts(menu.entries()).index(text)
    center = menu.entry_rect(row).center().toPoint()
    QTest.mouseClick(
        menu, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center
    )


@pytest.fixture(name="desktop")
def fixture_desktop() -> FakeDesktop:
    return FakeDesktop()


@pytest.fixture(name="actions")
def fixture_actions(desktop: FakeDesktop) -> Iterator[ImageActions]:
    actions = desktop.actions()
    yield actions
    actions.close()


# -- what it offers -------------------------------------------------------------------


def test_a_tiles_menu(tmp_path: Path) -> None:
    image = tmp_path / "a.jpg"
    menu = image_menu(Entry(image, 0), marks=Marks(), playlists=PLAYLISTS, opens=True)
    toggles = ["Favourite", "List to remove"]
    assert texts(menu) == ["Open", None, *toggles, *AFTER_THE_TOGGLES]
    assert [e.text for e in menu if e is not None and e.default] == ["Open"]
    assert enabled(menu) == [t for t in texts(menu) if t is not None]
    assert named(menu, "Open").data is ImageAction.OPEN
    assert named(menu, "Favourite").data == MarkRequest(command="fav", image=image)
    assert named(menu, "List to remove").data == MarkRequest(
        command="remove", image=image
    )
    assert named(menu, "Show on fantasy").data == PickRequest(
        target="fantasy-id", image=image
    )
    assert named(menu, "Open in default app").data is ImageAction.OPEN_EXTERNALLY
    assert named(menu, "Show in folder").data is ImageAction.SHOW_IN_FOLDER
    assert named(menu, "Copy path").data is ImageAction.COPY_PATH


def test_the_enlarged_images_menu_has_no_open(tmp_path: Path) -> None:
    menu = image_menu(Entry(tmp_path / "a.jpg", 0), marks=Marks(), playlists=[])
    assert texts(menu) == [
        "Favourite",
        "List to remove",
        None,
        "Open in default app",
        "Show in folder",
        "Copy path",
    ]


def test_the_toggles_say_what_choosing_them_does(tmp_path: Path) -> None:
    entry = Entry(tmp_path / "a.jpg", 0)
    both = Marks(favourites=frozenset({entry.key}), to_remove=frozenset({entry.key}))
    menu = image_menu(entry, marks=both, playlists=PLAYLISTS)
    assert texts(menu)[:2] == ["Remove from favourites", "Take off the to-remove list"]
    assert named(menu, "Remove from favourites").data == MarkRequest(
        command="unfav", image=entry.path
    )
    assert named(menu, "Take off the to-remove list").data == MarkRequest(
        command="unremove", image=entry.path
    )
    # Listed to remove: `pick` refuses it.
    assert not named(menu, "Show on konachan").enabled
    assert not named(menu, "Show on fantasy").enabled


def test_until_the_lists_are_read_the_toggles_are_greyed(tmp_path: Path) -> None:
    menu = image_menu(Entry(tmp_path / "a.jpg", 0), marks=None, playlists=PLAYLISTS)
    assert not named(menu, "Favourite").enabled
    assert not named(menu, "List to remove").enabled
    assert named(menu, "Show on konachan").enabled  # the daemon checks the list


def test_a_gone_file_can_still_be_taken_off_the_lists(tmp_path: Path) -> None:
    entry = Entry(tmp_path / "gone.jpg", 0)
    both = Marks(favourites=frozenset({entry.key}), to_remove=frozenset({entry.key}))
    menu = image_menu(entry, marks=both, playlists=PLAYLISTS, gone=True, opens=True)
    assert enabled(menu) == [
        "Open",
        "Remove from favourites",
        "Take off the to-remove list",
        "Copy path",
    ]
    unmarked = image_menu(entry, marks=Marks(), playlists=PLAYLISTS, gone=True)
    assert enabled(unmarked) == ["Copy path"]  # nothing to list a gone file for


def test_a_lists_line_that_is_no_full_path_can_only_be_copied() -> None:
    line = Entry(Path("pics/a.jpg"), 0)  # written by hand, or from another system
    marks = Marks(favourites=frozenset({line.key}))
    menu = image_menu(line, marks=marks, playlists=PLAYLISTS, opens=True)
    assert enabled(menu) == ["Open", "Copy path"]
    assert named(menu, "Remove from favourites").data is None  # never sent
    assert named(menu, "Show on konachan").data is None


def test_homes_menu_of_a_playlists_current_image(tmp_path: Path) -> None:
    image = tmp_path / "a.jpg"
    view = PlaylistView(
        id="konachan-id",
        name="konachan",
        directory=tmp_path,
        monitors=(),
        current=image,
        favourite=False,
    )
    favourite = view.model_copy(update={"favourite": True})
    assert texts(current_menu(favourite)) == ["Remove from favourites", None] + [
        "Open in default app",
        "Show in folder",
        "Copy path",
    ]
    assert enabled(current_menu(favourite)) == [
        "Remove from favourites",
        "Open in default app",
        "Show in folder",
        "Copy path",
    ]
    # By path, not by playlist: the image it was opened on, if it rotated since.
    assert named(current_menu(favourite), "Remove from favourites").data == (
        MarkRequest(command="unfav", image=image)
    )
    # favourites.txt not read yet: greyed; nothing shown yet: no menu.
    unread = view.model_copy(update={"favourite": None})
    assert "Favourite" not in enabled(current_menu(unread))
    assert not current_menu(view.model_copy(update={"current": None}))


# -- what it does here ----------------------------------------------------------------


def test_open_in_the_default_app(
    actions: ImageActions, desktop: FakeDesktop, tmp_path: Path
) -> None:
    image = tmp_path / "a.jpg"
    why: list[tuple[object, str]] = []
    actions.failed.connect(Said(why))
    actions.do(ImageAction.OPEN_EXTERNALLY, image)
    assert desktop.opened == [QUrl.fromLocalFile(str(image))] and not why
    desktop.opens = False  # no app for it
    actions.do(ImageAction.OPEN_EXTERNALLY, image, "row")
    assert why == [("row", "can't open a.jpg in the default app")]


def test_copy_path(actions: ImageActions, tmp_path: Path) -> None:
    image = tmp_path / "a.jpg"
    actions.do(ImageAction.COPY_PATH, image)
    assert QApplication.clipboard().text() == str(image)


def test_show_in_folder_waits_off_the_main_thread_and_says_why_not(
    qtbot: QtBot, actions: ImageActions, desktop: FakeDesktop, tmp_path: Path
) -> None:
    image = tmp_path / "a.jpg"
    why: list[tuple[object, str]] = []
    actions.failed.connect(Said(why))
    actions.do(ImageAction.SHOW_IN_FOLDER, image)
    actions.wait()
    assert desktop.shown == [image]
    assert desktop.threads[0] is not threading.main_thread()
    qtbot.wait(10)  # a result is delivered on the main thread
    assert not why
    desktop.error = WallpaperError("busctl is missing: install systemd")
    with qtbot.waitSignal(actions.failed):
        actions.do(ImageAction.SHOW_IN_FOLDER, image, "row")
    message = "can't show a.jpg in its folder: busctl is missing: install systemd"
    assert why == [("row", message)]  # where it was asked from
    desktop.error = RuntimeError("a bug")  # logged, and still said
    with qtbot.waitSignal(actions.failed):
        actions.do(ImageAction.SHOW_IN_FOLDER, image)
    assert why[-1] == (None, "can't show a.jpg in its folder: a bug")
