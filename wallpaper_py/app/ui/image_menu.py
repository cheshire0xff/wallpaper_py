"""
An image's menu in the Library, opened by a right-click on a tile or on
the enlarged image (docs/plan.md, Phase 7, "Image menu"):

    Open                                (a tile's only: what a click does)
    ───
    Favourite | Remove from favourites
    List to remove | Take off the to-remove list
    ───
    Show on konachan                    (one per playlist, in the settings' order)
    Show on fantasy
    ───
    Open in default app
    Show in folder
    Copy path

Home has a smaller one (`current_menu`), on a playlist's row or one of its
monitors, for the image shown now: its favourite toggle and the last three.

`image_menu` makes its entries from the image, the lists as the page last
read them (a toggle says what choosing it does, as the enlarged view's
buttons: the lists decide, never the click), the playlists, and whether
the file is known to be gone. The lists' entries come before the
playlists', so they stay in place however many playlists there are. An
entry that can't work is greyed: the toggles until the lists are read;
*Show on* for an image listed to remove (`pick` refuses it) or gone; every
command for a list's line that is no full path (the daemon has no
directory to read it against); opening or showing a file that is gone. A
gone file can still be taken off a list, which would otherwise mean
editing the file by hand: the lists never drop an entry by themselves
(core/marks.py).

Each entry carries what it asks for, as the tray's items do: a request for
the daemon, which whoever opened the menu sends (its error shows there),
or an `ImageAction`. *Open* is the Library's; `ImageActions` does the others,
here: opening the file in the system's default app, showing it in the file
manager (off the main thread, as the file manager may have to start:
`backends.show_in_folder`), and copying its path.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from enum import Enum
from functools import partial
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication

from ... import backends
from ...core.model import WallpaperError
from ...core.settings import PlaylistId
from ...protocol import MarkCommand, MarkRequest, PickRequest, PlaylistView
from .entries import Entry
from .grid import Marks
from .jobs import Jobs
from .popups import MenuEntry

log = logging.getLogger(__name__)


class ImageAction(Enum):
    """What an entry asks for that the daemon has no part in."""

    OPEN = "open"  # enlarged: the page does it
    OPEN_EXTERNALLY = "open_externally"  # in the system's default app
    SHOW_IN_FOLDER = "show_in_folder"
    COPY_PATH = "copy_path"


# What an entry asks for: its data.
ImageItem = MarkRequest | PickRequest | ImageAction

# A list's toggle: what it says and sends to put the image on the list, and
# to take it off.
_Toggle = tuple[tuple[str, MarkCommand], tuple[str, MarkCommand]]
_FAVOURITES: _Toggle = (("Favourite", "fav"), ("Remove from favourites", "unfav"))
_TO_REMOVE: _Toggle = (
    ("List to remove", "remove"),
    ("Take off the to-remove list", "unremove"),
)


def image_menu(
    entry: Entry,
    *,
    marks: Marks | None,
    playlists: Sequence[tuple[PlaylistId, str]],
    gone: bool = False,
    opens: bool = False,
) -> list[MenuEntry | None]:
    """
    The menu of `entry`'s image (None: a separator). `marks`: the lists as
    read (None: not yet); `playlists`: (id, name), in the settings' order;
    `gone`: its file is known to be gone; `opens`: a tile's, *Open* first.
    """
    image = entry.path
    full = image.is_absolute()
    there = full and not gone
    favourite = None if marks is None else entry.key in marks.favourites
    listed = None if marks is None else entry.key in marks.to_remove
    menu: list[MenuEntry | None] = []
    if opens:
        menu += [MenuEntry("Open", ImageAction.OPEN, default=True), None]
    menu += [
        _toggle(image, _FAVOURITES, favourite, gone),
        _toggle(image, _TO_REMOVE, listed, gone),
    ]
    if playlists:
        menu.append(None)
    for playlist_id, name in playlists:
        pick = PickRequest(target=playlist_id, image=image) if full else None
        menu.append(MenuEntry(f"Show on {name}", pick, enabled=there and not listed))
    return menu + [None, *_actions(there)]


def current_menu(view: PlaylistView) -> list[MenuEntry | None]:
    """
    Home's menu of `view`'s current image: its favourite toggle (as the
    overview has it, as the row's button), then the actions. Empty while
    nothing is shown.
    """
    image = view.current
    if image is None:
        return []
    toggle = _toggle(image, _FAVOURITES, view.favourite, gone=False)
    return [toggle, None, *_actions(image.is_absolute())]


def _actions(there: bool) -> list[MenuEntry]:
    """The last entries: an image's actions (`there`: its file may be)."""
    return [
        MenuEntry("Open in default app", ImageAction.OPEN_EXTERNALLY, enabled=there),
        MenuEntry("Show in folder", ImageAction.SHOW_IN_FOLDER, enabled=there),
        MenuEntry("Copy path", ImageAction.COPY_PATH),
    ]


def _toggle(image: Path, toggle: _Toggle, on: bool | None, gone: bool) -> MenuEntry:
    """
    A list's toggle, from `on` (the image is on the list; None: the list
    isn't read). Greyed until the list is read, for a line that is no full
    path, and for putting a gone file on the list.
    """
    text, command = toggle[1] if on else toggle[0]
    full = image.is_absolute()
    request = MarkRequest(command=command, image=image) if full else None
    return MenuEntry(
        text, request, enabled=full and on is not None and (on or not gone)
    )


# QDesktopServices.openUrl: False if nothing opened it.
OpenUrl = Callable[[QUrl], bool]
# backends.show_in_folder: raises WallpaperError.
ShowInFolder = Callable[[Path], None]


class ImageActions(QObject):
    """
    Does an `ImageAction` (but *Open*) on an image, and says why one didn't
    work (`failed`, with the `origin` that `do` was given: where to show
    it). `close()` before the owner goes away: it waits for a file manager
    call under way.
    """

    failed = Signal(object, str)  # origin, why: "can't …"

    def __init__(
        self,
        *,
        open_url: OpenUrl = QDesktopServices.openUrl,
        show_in_folder: ShowInFolder = backends.show_in_folder,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._open_url = open_url
        self._show_in_folder = show_in_folder
        self._jobs = Jobs(parent=self)
        self._jobs.done.connect(self._shown)

    def do(self, action: ImageAction, image: Path, origin: object = None) -> None:
        match action:
            case ImageAction.OPEN_EXTERNALLY:
                if not self._open_url(QUrl.fromLocalFile(str(image))):
                    why = f"can't open {image.name} in the default app"
                    self.failed.emit(origin, why)
            case ImageAction.SHOW_IN_FOLDER:
                backends.allow_foreground()  # now, while the click still counts
                work = partial(_show, self._show_in_folder, image)
                self._jobs.run(origin, work)
            case ImageAction.COPY_PATH:
                QGuiApplication.clipboard().setText(str(image))
            case ImageAction.OPEN:
                pass  # the page's

    def wait(self) -> None:
        """Wait for the file manager calls under way (their results may follow)."""
        self._jobs.wait()

    def close(self) -> None:
        self._jobs.close()

    @Slot(object, object)
    def _shown(self, origin: object, error: str | None) -> None:
        if error is not None:
            self.failed.emit(origin, error)


def _show(show: ShowInFolder, image: Path) -> str | None:
    """On a pool thread: `show(image)`; why it didn't work, or None."""
    try:
        show(image)
    except WallpaperError as err:
        return f"can't show {image.name} in its folder: {err}"
    except Exception as err:  # pylint: disable=broad-exception-caught
        log.exception("Showing %s in its folder failed", image)
        return f"can't show {image.name} in its folder: {err}"
    return None
