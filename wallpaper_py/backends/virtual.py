"""
A virtual desktop: made-up monitors in place of the real ones, to run the
whole app (daemon, window, CLI) where the real desktop must not change. For
the end-to-end tests, and for trying things by hand.

`wallpaper --backend virtual <command>` runs on it, and so does every process
that one starts. A virtual desktop is a folder (`paths.virtual_dir` says
which) with:

- `desktop.json`, written by whoever wants the desktop: its monitors, and
  whether someone is there (`Desktop`; examples in tests/desktops):

      {"monitors": [
        {"id": "main", "name": "Main", "width": 3840, "height": 2160},
        {"id": "side", "name": "Side", "x": 3840, "width": 1080, "height": 1920}
      ]}

  It is read again at every call, so a change is what the daemon finds at its
  next tick: `"attached": false` switches a monitor off, and taking it out
  makes the system forget it, as Windows does for a while.
- `shown.jsonl`: the wallpapers the app set, one a line, oldest first
  (`Shown`); a monitor's last one is what it shows.
- the app's own files: `data`, `cache`, `logs`, `autostart`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    ValidationError,
)

from wallpaper_py.core.imaging import image_size
from wallpaper_py.core.model import (
    Monitor,
    MonitorId,
    MonitorNotAttachedError,
    Rectangle,
    WallpaperError,
)

DESKTOP_FILE = "desktop.json"
SHOWN_FILE = "shown.jsonl"
EXAMPLE = (
    '{"monitors": [{"id": "main", "name": "Main", "width": 1920, "height": 1080}]}'
)

Length = Annotated[StrictInt, Field(gt=0)]


class VirtualMonitor(BaseModel):
    """
    One monitor. Its place and size are desktop coordinates; `pixels` is for
    a scaled screen on Wayland (see core.model.Rectangle).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: MonitorId
    name: StrictStr
    x: StrictInt = 0
    y: StrictInt = 0
    width: Length
    height: Length
    pixels: tuple[Length, Length] | None = None
    attached: StrictBool = True

    def rect(self) -> Rectangle | None:
        if not self.attached:
            return None
        right, bottom = self.x + self.width, self.y + self.height
        return Rectangle(self.x, self.y, right, bottom, self.pixels)


class Desktop(BaseModel):
    """`desktop.json`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    monitors: tuple[VirtualMonitor, ...]
    # What the app is told about the person at it (core.presence).
    locked: StrictBool = False
    idle_seconds: Annotated[float, Field(ge=0)] = 0.0


class Shown(BaseModel):
    """A line of `shown.jsonl`: a wallpaper the app set."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    monitor: MonitorId
    image: Path
    size: tuple[int, int]  # the image's: the app renders to the monitor's


def read_desktop(folder: Path) -> Desktop:
    """
    Raises:
        WallpaperError: there is no `desktop.json`, or it isn't one.
    """
    file = folder / DESKTOP_FILE
    try:
        desktop = Desktop.model_validate_json(file.read_bytes())
    except FileNotFoundError as err:
        raise WallpaperError(
            f"The virtual desktop has no monitors: write them to {file}, "
            f"such as {EXAMPLE}"
        ) from err
    except (OSError, ValidationError) as err:
        raise WallpaperError(f"Cannot use the virtual desktop {file}: {err}") from err
    if len({m.id for m in desktop.monitors}) < len(desktop.monitors):
        raise WallpaperError(f"Two monitors share an id in {file}")
    return desktop


def read_shown(folder: Path) -> list[Shown]:
    """Every wallpaper set so far, oldest first."""
    try:
        text = (folder / SHOWN_FILE).read_bytes()
    except FileNotFoundError:
        return []
    *lines, _ = text.split(b"\n")  # after the last one: nothing, or half a line yet
    return [Shown.model_validate_json(line) for line in lines]


class VirtualDesktop:
    """A virtual desktop's `Backend`, and its `Presence`."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def monitors(self) -> list[Monitor]:
        shown = {s.monitor: s.image for s in read_shown(self._folder)}
        return [
            Monitor(id=m.id, name=m.name, rect=m.rect(), wallpaper=shown.get(m.id))
            for m in read_desktop(self._folder).monitors
        ]

    def set_wallpaper(self, monitor_id: MonitorId, image: Path) -> None:
        attached = {m.id for m in read_desktop(self._folder).monitors if m.attached}
        if monitor_id not in attached:
            raise MonitorNotAttachedError(f"{monitor_id} is not attached")
        shown = Shown(monitor=monitor_id, image=image, size=image_size(image))
        # Appended, not a file replaced: that fails on Windows while another
        # process (the CLI, a test) reads it.
        with (self._folder / SHOWN_FILE).open("a", encoding="utf-8") as file:
            file.write(f"{shown.model_dump_json()}\n")

    def session_locked(self) -> bool | None:
        return read_desktop(self._folder).locked

    def idle_seconds(self) -> float | None:
        return read_desktop(self._folder).idle_seconds
