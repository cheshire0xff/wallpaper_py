"""
Pick the platform pieces for the current desktop environment: wallpaper
backend, presence hook, autostart, the per-thread setup they need, window
focus between our processes, playing a sound, and showing a file in the
file manager.

On a virtual desktop (virtual.py) the monitors and the presence are made up, the
start-at-login entry is one that nothing reads, and a sound or a file to show
in the file manager is only logged.
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from wallpaper_py.core import paths
from wallpaper_py.core.autostart import Autostart
from wallpaper_py.core.backend import Backend
from wallpaper_py.core.model import UnsupportedPlatformError, WallpaperError
from wallpaper_py.core.presence import NoPresence, Presence

log = logging.getLogger(__name__)


@contextmanager
def thread_scope() -> Iterator[None]:
    """
    Per-thread setup for a thread that creates and uses the backend (COM on
    Windows). Enter it on that thread before `get_backend()`, and leave it
    only after the backend is released.
    """
    if sys.platform == "win32":
        # pylint: disable=import-outside-toplevel
        from .windows.com import com_apartment

        with com_apartment():
            yield
    else:
        yield


def get_backend() -> Backend:
    virtual = paths.virtual_dir()
    if virtual is not None:
        # pylint: disable=import-outside-toplevel
        from .virtual import VirtualDesktop, read_desktop

        read_desktop(virtual)  # no monitors yet: the app says so until it has some
        return VirtualDesktop(virtual)
    if sys.platform == "win32":
        # pylint: disable=import-outside-toplevel
        from .windows.backend import WindowsBackend

        return WindowsBackend()
    if sys.platform == "linux" and _kde():
        # pylint: disable=import-outside-toplevel
        from .kde.backend import KdeBackend

        return KdeBackend()
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "")
    raise UnsupportedPlatformError(
        f"No wallpaper backend for platform={sys.platform!r}, "
        f"XDG_CURRENT_DESKTOP={desktop!r}. Supported: Windows, KDE Plasma."
    )


def _kde() -> bool:
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "")
    return "KDE" in desktop.upper().split(":")


def get_presence() -> Presence:
    """Session lock / idle detection; never fails, may know nothing."""
    virtual = paths.virtual_dir()
    if virtual is not None:
        # pylint: disable=import-outside-toplevel
        from .virtual import VirtualDesktop

        return VirtualDesktop(virtual)
    if sys.platform == "win32":
        # pylint: disable=import-outside-toplevel
        from .windows.presence import WindowsPresence

        return WindowsPresence()
    if sys.platform == "linux" and _kde():
        # pylint: disable=import-outside-toplevel
        from .kde.presence import KdePresence

        return KdePresence()
    return NoPresence()


def allow_foreground() -> None:
    """
    Let another process (the window process) bring its window to the front;
    call it right after the user's click. Only Windows needs this.
    """
    if sys.platform == "win32":
        # pylint: disable=import-outside-toplevel
        from .windows.foreground import allow_foreground as allow

        allow()


def set_title_bar_colour(window: int, rgb: tuple[int, int, int]) -> None:
    """
    Paint a window's title bar (`window`: its native id) in `rgb`, where the
    system lets an app do that: Windows 11. Elsewhere (KDE: the window
    manager's, in the colour scheme) nothing.
    """
    if sys.platform == "win32":
        # pylint: disable=import-outside-toplevel
        from .windows.title_bar import set_title_bar_colour as set_colour

        set_colour(window, rgb)


def play_sound(path: Path) -> None:
    """
    Play a WAV file and return at once (it plays on); safe on the service
    thread.

    Raises:
        WallpaperError: the platform can't play it (e.g. no player installed).
    """
    if paths.virtual_dir() is not None:
        log.info("Virtual desktop: %s not played", path.name)
        return
    if sys.platform == "win32":
        # pylint: disable=import-outside-toplevel
        from .windows.sound import play_sound as play
    elif sys.platform == "linux":
        # pylint: disable=import-outside-toplevel
        from .pipewire import play_sound as play
    else:
        raise WallpaperError(f"No sound player for platform={sys.platform!r}")
    play(path)


def show_in_folder(path: Path) -> None:
    """
    Open the folder of `path` (absolute) in the file manager with the file
    selected. Waits until the file manager has taken it, which may mean
    starting it: call it off the main thread.

    Raises:
        WallpaperError: the file manager can't be reached, or refused (the
            file isn't there, say).
    """
    if paths.virtual_dir() is not None:
        log.info("Virtual desktop: %s not shown in its folder", path)
        return
    if sys.platform == "win32":
        # pylint: disable=import-outside-toplevel
        from .windows.files import show_in_folder as show
    elif sys.platform == "linux":
        # pylint: disable=import-outside-toplevel
        from .kde.files import show_in_folder as show
    else:
        raise WallpaperError(f"No file manager for platform={sys.platform!r}")
    show(path)


def get_autostart() -> Autostart:
    virtual = paths.virtual_dir()
    if sys.platform == "win32" and virtual is None:
        # pylint: disable=import-outside-toplevel
        from .windows.autostart import RunKeyAutostart

        return RunKeyAutostart()
    # pylint: disable=import-outside-toplevel
    from .xdg import XdgAutostart

    return XdgAutostart(None if virtual is None else virtual / "autostart")
