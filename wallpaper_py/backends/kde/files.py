"""
Show a file in the file manager, selected: the freedesktop FileManager1
interface (Dolphin on Plasma, and most others), called with `busctl` as the
rest of the KDE backend (tools.py).
"""

import sys

assert sys.platform == "linux"  # pylint: disable=wrong-import-position

# pylint: disable=wrong-import-position,wrong-import-order
from pathlib import Path

from .tools import Runner, call, run

FILE_MANAGER = "org.freedesktop.FileManager1"
FILE_MANAGER_PATH = "/org/freedesktop/FileManager1"


def show_in_folder(path: Path, run_tool: Runner = run) -> None:
    """
    Asks the file manager to show `path` (absolute) in its folder, selected,
    and waits for its answer: D-Bus starts it first if it isn't running, so
    not on the main thread. No startup id: the file manager may open behind
    the window where the compositor prevents focus stealing.

    Raises:
        WallpaperError: busctl is missing, or no file manager answered.
    """
    arguments = ["ass", "1", path.as_uri(), ""]  # the files, a startup id
    method = f"{FILE_MANAGER}.ShowItems"
    call(run_tool, FILE_MANAGER, FILE_MANAGER_PATH, method, arguments)
