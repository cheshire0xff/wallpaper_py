"""
Per-user locations for app data. State is per OS, never shared.

On a virtual desktop (backends/virtual.py) they are all in that desktop's
folder. The daemon's lock and its socket's name follow the data folder, so
an app running there never meets the real one.
"""

from __future__ import annotations

import os
from pathlib import Path

from platformdirs import user_cache_path, user_data_path, user_log_path

APP_NAME = "wallpaper_py"
# Names the virtual desktop's folder. In the environment, so that every
# process this one starts runs on the same desktop.
VIRTUAL_VARIABLE = "WALLPAPER_PY_VIRTUAL"


def virtual_dir() -> Path | None:
    """The folder of the virtual desktop we run on; None: the real desktop."""
    # Also with an empty one (the current folder): not the real one by mistake.
    folder = os.environ.get(VIRTUAL_VARIABLE)
    return None if folder is None else Path(os.path.abspath(folder))


def use_virtual_desktop() -> None:
    """
    Run on a virtual desktop from here on: the one VIRTUAL_VARIABLE names, or
    the user's own (`wallpaper_py-virtual`, beside the real data folder).
    """
    folder = user_data_path(f"{APP_NAME}-virtual", appauthor=False)
    os.environ.setdefault(VIRTUAL_VARIABLE, str(folder))


def _in_virtual_dir(name: str) -> Path | None:
    folder = virtual_dir()
    return None if folder is None else folder / name


def data_dir() -> Path:
    return _in_virtual_dir("data") or user_data_path(APP_NAME, appauthor=False)


def state_db() -> Path:
    """
    SQLite: the settings and the state (history, shuffle decks, holds, what
    each monitor shows). Written only by the daemon (core.store).
    """
    return data_dir() / "state.sqlite3"


def instance_lock() -> Path:
    """Held by the running daemon: one process rotates (and writes the state)."""
    return data_dir() / "daemon.lock"


def ui_state() -> Path:
    """
    The windows' view state (the Library's playlist, tab, ...): written only
    by the window process; not settings.
    """
    return data_dir() / "ui-state.json"


def log_file() -> Path:
    """The daemon's log (the tray daemon has no terminal)."""
    logs = _in_virtual_dir("logs") or user_log_path(APP_NAME, appauthor=False)
    return logs / "wallpaper.log"


def ui_log_file() -> Path:
    """The window process's log, next to the daemon's (each rotates its own file)."""
    return log_file().with_name("ui.log")


def cache_dir() -> Path:
    return _in_virtual_dir("cache") or user_cache_path(APP_NAME, appauthor=False)


def render_dir() -> Path:
    """Images rendered to exact monitor size (see core.setter)."""
    return cache_dir() / "rendered"


def thumbnail_dir() -> Path:
    """The library window's thumbnail disk cache (Phase 5; may not exist yet)."""
    return cache_dir() / "thumbnails"
