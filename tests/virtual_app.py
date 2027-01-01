"""
The whole app on a virtual desktop (backends/virtual.py), for the end-to-end
tests: the real daemon, window and CLI, each in a process of its own as when a
user runs them, talking over their real socket.

`VirtualApp` plugs in made-up monitors (tests/desktops), starts the programs,
and tells what is on each monitor from what the virtual desktop recorded.
Everything happens some time after it was asked for, so tests wait for what
they expect (`wait_for`). `close` ends every program and fails if anything is
left: a process, a socket, a file.
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

from pydantic import JsonValue
from PySide6.QtCore import QLockFile
from PySide6.QtNetwork import QLocalServer

from wallpaper_py.app.ipc import server_name
from wallpaper_py.backends.virtual import DESKTOP_FILE, Desktop, Shown, read_shown
from wallpaper_py.core import paths
from wallpaper_py.core.model import MonitorId
from wallpaper_py.core.settings import (
    MonitorSettings,
    Order,
    PlaylistSettings,
    Settings,
)

from .app_processes import interrupt, kill, processes_on
from .clients import NO_WINDOW
from .fakes import make_images, save_settings, source_of
from .probe import Answer, View

ROOT = Path(__file__).parents[1]
DESKTOPS = Path(__file__).parent / "desktops"
TIMEOUT_S = 30.0  # for anything asked of the app: far more than it takes
TICK_S = 0.2  # between the daemon's checks (5 s for users)
# Where the system lists the sockets (named pipes on Windows).
SOCKETS = r"\\.\pipe" if sys.platform == "win32" else tempfile.gettempdir()


def _environment() -> dict[str, str]:
    """
    Ours (offscreen, on the test's virtual desktop), and output in UTF-8:
    through a pipe, Windows' code page may not have an image name's letters.
    """
    return {**os.environ, "PYTHONIOENCODING": "utf-8"}


class Program:
    """A tray or a window, started here, with the probe (tests/probe.py) in it."""

    def __init__(self, folder: Path, *command: str) -> None:
        self.name = " ".join(command)
        self._log = folder / f"{command[0]}.txt"
        with self._log.open("wb") as log:
            # Ended by `stop`, which every VirtualApp calls for each of its own.
            self._process = subprocess.Popen(  # pylint: disable=consider-using-with
                [sys.executable, "-m", "tests.probe", *command],
                cwd=ROOT,
                env=_environment(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=log,
                creationflags=NO_WINDOW,
            )
        self._answers: queue.Queue[bytes] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self._process.stdout is not None
        for line in self._process.stdout:
            self._answers.put(line)
        self._answers.put(b"")  # it has ended

    def ask(self, operation: str, *arguments: str) -> JsonValue:
        """
        One of the probe's operations, and its answer.

        Raises:
            LookupError: what it needs isn't there (yet).
        """
        assert self._process.stdin is not None
        call = json.dumps([operation, *arguments]) + "\n"
        try:
            self._process.stdin.write(call.encode())
            self._process.stdin.flush()
            line = self._answers.get(timeout=TIMEOUT_S)
        except (OSError, queue.Empty) as err:
            raise AssertionError(
                f"`{self.name}` doesn't answer ({err!r}):\n{self.log()}"
            ) from err
        assert line, f"`{self.name}` has ended:\n{self.log()}"
        answer = Answer.model_validate_json(line)
        if answer.error is not None:
            raise LookupError(answer.error)
        return answer.value

    def view(self) -> View:
        """What the window shows."""
        return View.model_validate(self.ask("view"))

    def ended(self) -> int:
        """Its exit code, once it has ended by itself."""
        return self._process.wait(TIMEOUT_S)

    def stop(self) -> str | None:
        """Ctrl+C, if it still runs; what went wrong, if anything did."""
        assert self._process.stdin is not None and self._process.stdout is not None
        # It may have crashed: a call it never read can't be sent any more.
        with contextlib.suppress(OSError):
            self._process.stdin.close()
        try:
            code = self._process.wait(TIMEOUT_S)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()
            return f"`{self.name}` didn't stop:\n{self.log()}"
        finally:
            self._process.stdout.close()
        return f"`{self.name}` exited with {code}:\n{self.log()}" if code else None

    def log(self) -> str:
        """The end of what it logged."""
        lines = self._log.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[-30:])


class VirtualApp:
    """See the module docstring. `folder` is the virtual desktop's."""

    def __init__(self, folder: Path) -> None:
        processes_on(folder)  # so that Windows tells of them from now on
        folder.mkdir()
        self.folder = folder
        self._programs: list[Program] = []

    # -- the desktop ---------------------------------------------------------------

    def plug_in(self, name: str) -> Desktop:
        """The desktop is tests/desktops/<name>.json from now on."""
        text = (DESKTOPS / f"{name}.json").read_text(encoding="utf-8")
        return self.change(Desktop.model_validate_json(text))

    def change(self, desktop: Desktop) -> Desktop:
        """It is this from now on (the daemon finds out at its next tick)."""
        file = self.folder / DESKTOP_FILE
        temporary = file.with_suffix(".tmp")
        temporary.write_text(desktop.model_dump_json(), encoding="utf-8")
        deadline = time.monotonic() + TIMEOUT_S
        while True:
            try:
                os.replace(temporary, file)
                return desktop
            except PermissionError:  # Windows: the daemon is reading it
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.01)

    def record(self) -> list[Shown]:
        """Every wallpaper set, oldest first (the last tick may not be done)."""
        return read_shown(self.folder)

    def on_screen(self) -> dict[str, str]:
        """What each monitor (by id) shows: "a.jpg 1920x1080", its render's size."""
        last = {str(shown.monitor): shown for shown in self.record()}
        result = {}
        for monitor, shown in last.items():
            image = source_of(shown.image)
            assert image is not None
            result[monitor] = f"{image.name} {shown.size[0]}x{shown.size[1]}"
        return result

    # -- the settings --------------------------------------------------------------

    def images(self, name: str) -> Path:
        """A folder of three images, <name>-1.jpg to <name>-3.jpg."""
        folder = self.folder / "pictures" / name
        make_images(folder, *(f"{name}-{number}.jpg" for number in (1, 2, 3)))
        return folder

    def playlists(self, **monitors: list[str]) -> Settings:
        """
        Save settings with a playlist of each name (its id too) on these
        monitors, by id: sorted `images` of that name, every 10 minutes.
        """
        playlists = tuple(
            PlaylistSettings(
                id=name,
                name=name,
                directory=self.images(name),
                order=Order.SORTED,
                interval=600.0,
            )
            for name in monitors
        )
        return save_settings(
            Settings(
                playlists=playlists,
                monitors=tuple(
                    MonitorSettings(id=MonitorId(monitor), playlist=name)
                    for name, members in monitors.items()
                    for monitor in members
                ),
            )
        )

    # -- the programs --------------------------------------------------------------

    def tray(self) -> Program:
        """The daemon, with its tray icon, once it has started."""
        tray = self._start("tray", "--poll", str(TICK_S))
        self.wait_for(lambda: "Starting..." in str(tray.ask("menu")), False)
        return tray

    def window(self, page: str = "home") -> Program:
        return self._start("ui", page)

    def _start(self, *command: str) -> Program:
        program = Program(self.folder, *command)
        self._programs.append(program)
        return program

    def cli(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        """`wallpaper <arguments>`, to its end."""
        return subprocess.run(
            [sys.executable, "-m", "wallpaper_py", "--backend", "virtual", *arguments],
            env=_environment(),
            capture_output=True,
            encoding="utf-8",
            timeout=TIMEOUT_S,
            creationflags=NO_WINDOW,
            check=False,
        )

    def log(self, name: str) -> str:
        """A log file of the app's, also from a program we have no hold of."""
        try:
            file = self.folder / "logs" / name
            return file.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return ""

    def wait_for[T](self, read: Callable[[], T], expected: T) -> None:
        """Until `read` gives `expected`. Not there yet (LookupError) is not yet."""
        deadline = time.monotonic() + TIMEOUT_S
        value: object = None
        while time.monotonic() < deadline:
            try:
                value = read()
            except LookupError as err:
                value = err
            if value == expected:
                return
            time.sleep(0.05)
        logs = "\n".join(f"-- {p.name}\n{p.log()}" for p in self._programs)
        raise AssertionError(f"Expected {expected!r}, still {value!r}\n{logs}")

    # -- the end -------------------------------------------------------------------

    def close(self) -> None:
        """End everything; raises AssertionError if that went wrong."""
        problems = [program.stop() for program in reversed(self._programs)]
        problems += [self._end_the_rest(), self._remove_files()]
        assert not any(problems), "\n".join(p for p in problems if p)

    def _end_the_rest(self) -> str | None:
        """
        What the app started, and we have no hold of: a daemon runs until it is
        told to end, and its window ends with it. One of them may only just be
        starting, and start the other yet.
        """
        deadline = time.monotonic() + TIMEOUT_S
        told = 0
        while left := processes_on(self.folder):
            if time.monotonic() > deadline:
                for process in left:
                    with contextlib.suppress(OSError):  # it has ended meanwhile
                        kill(process)
                logs = self.log("wallpaper.log") + self.log("ui.log")
                return f"Killed: the app still ran after {TIMEOUT_S:g} s:\n{logs}"
            # The daemon is the one that holds the instance lock.
            lock = QLockFile(str(paths.instance_lock()))
            daemon, _host, _program = lock.getLockInfo()
            if daemon in left and daemon != told:
                interrupt(daemon)
                told = daemon
            time.sleep(0.05)
        return None

    def _remove_files(self) -> str | None:
        """The virtual desktop's folder; and a socket, which nothing should leave."""
        socket = server_name(paths.data_dir())
        left = f"Left behind: {socket}" if socket in os.listdir(SOCKETS) else None
        QLocalServer.removeServer(socket)
        deadline = time.monotonic() + TIMEOUT_S
        while True:
            try:
                shutil.rmtree(self.folder)
                return left
            except OSError as err:  # Windows: a process that ended just now had it open
                if time.monotonic() > deadline:
                    return f"Left behind: {err}"
                time.sleep(0.05)
