#!/usr/bin/env python3
"""
Every page of the window as a PNG (build/pages/), to look at: in dark and in
light mode, at 100 % and at 150 %.

    uv run python scripts/render_pages.py

CI keeps them with each run, from Windows and from Linux. Nothing compares
them with anything (docs/plan.md, "Golden-image tests").

What they show is made up, but the app's own: the real service, which spent
four hours (of a made-up clock) on a virtual desktop (backends/virtual.py),
answers the window in place of the daemon. The window is never on the screen,
and this computer's scale, colours and accent change nothing.
"""

# pylint: disable=wrong-import-order,ungrouped-imports
# First: pydantic before Qt (AGENTS.md, Qt for Python rule 4).
from wallpaper_py.protocol import (
    ClientRequest,
    MarkRequest,
    OverviewChangedEvent,
    Request,
    ShowWindowRequest,
)

import colorsys
import math
import os
import random
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import override

from PIL import Image, ImageDraw
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QImage, QPalette
from PySide6.QtWidgets import QApplication, QScrollArea

from wallpaper_py.app.client import Client, ReplyCallback
from wallpaper_py.app.ui import library, settings
from wallpaper_py.app.ui.process import body_font
from wallpaper_py.app.ui.window import MainWindow
from wallpaper_py.backends.virtual import (
    DESKTOP_FILE,
    Desktop,
    VirtualDesktop,
    VirtualMonitor,
)
from wallpaper_py.commands import execute, overview
from wallpaper_py.core import paths
from wallpaper_py.core.model import ImageMode, Look, MonitorId
from wallpaper_py.core.service import PlaylistService
from wallpaper_py.core.settings import (
    MonitorSettings,
    Order,
    PlaylistSettings,
    Settings,
)
from wallpaper_py.core.store import Store

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "pages"
DEMO = ROOT / "build" / "pages-demo"  # the virtual desktops, deleted at the end
SCALES = ("100", "150")  # %
# Windows 11's buttons and windows, and its default accent: on Linux too, where
# Qt knows no dark mode without a display.
SCHEMES = {
    Qt.ColorScheme.Dark: ("#3c3c3c", "#1e1e1e"),
    Qt.ColorScheme.Light: ("#fbfbfb", "#f3f3f3"),
}
ACCENT = "#0078d4"
QUIET_S = 0.3  # a page is drawn once it has stayed the same for so long
TIMEOUT_S = 60.0


def main(arguments: list[str]) -> int:
    if arguments:
        return render(arguments[0])
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    with ThreadPoolExecutor() as pool:
        failed = any(list(pool.map(render_in_process, SCALES)))
    shutil.rmtree(DEMO, ignore_errors=True)
    if not failed:
        print(f"{len(list(OUT.iterdir()))} pages in {OUT.relative_to(ROOT)}")
    return int(failed)


def render_in_process(scale: str) -> int:
    """`render` in a process of its own: Qt reads the scale once."""
    environment = {
        **os.environ,
        "QT_SCALE_FACTOR": str(int(scale) / 100),
        "QT_ENABLE_HIGHDPI_SCALING": "0",  # not times the display's own scale
        "QT_FONT_DPI": "96",
        paths.VIRTUAL_VARIABLE: str(DEMO / scale),
    }
    if sys.platform != "win32":  # Windows' fonts and style are only on its own
        environment["QT_QPA_PLATFORM"] = "offscreen"
    command = [sys.executable, __file__, scale]
    return subprocess.run(command, env=environment, check=False).returncode


# -- what the app shows ------------------------------------------------------------

LEFT, MAIN, TALL, TV = map(MonitorId, ("left", "main", "tall", "tv"))
DESKTOP = Desktop(
    monitors=(
        VirtualMonitor(id=LEFT, name="FX2410", x=-1920, y=180, width=1920, height=1080),
        VirtualMonitor(id=MAIN, name="QX2790", width=2560, height=1440),
        VirtualMonitor(id=TALL, name="FX2410", x=2560, y=-240, width=1080, height=1920),
        VirtualMonitor(id=TV, name="LQ55", width=3840, height=2160, attached=False),
    )
)


@contextmanager
def demo(folder: Path) -> Iterator[PlaylistService]:
    """The service after four hours on `DESKTOP`; `folder` is the desktop's."""
    shutil.rmtree(folder, ignore_errors=True)
    mountains = pictures(folder / "Mountains", 15, steep=0.10)
    oceans = pictures(folder / "Oceans", 10, steep=0.03)
    (folder / DESKTOP_FILE).write_text(DESKTOP.model_dump_json(), encoding="utf-8")
    saved = Settings(
        playlists=(
            PlaylistSettings(
                id="mountains",
                name="Mountains",
                directory=mountains[0].parent,
                interval=1800.0,
            ),
            PlaylistSettings(
                id="oceans",
                name="Oceans",
                directory=oceans[0].parent,
                order=Order.SORTED,
                interval=3600.0,
            ),
        ),
        monitors=(
            MonitorSettings(id=MAIN, playlist="mountains"),
            MonitorSettings(id=TV, playlist="mountains"),
            MonitorSettings(id=LEFT, playlist="oceans"),
            MonitorSettings(id=TALL, playlist="oceans", look=Look(ImageMode.FIT)),
        ),
    )
    end = time.time()  # the pages say how long ago, by the real clock
    now = 0.0
    desktop = VirtualDesktop(folder)
    with Store(paths.state_db()) as store:
        store.save_settings(saved, revision=None)
        service = PlaylistService(
            desktop,
            desktop,
            store,
            paths.render_dir(),
            paths.data_dir(),
            clock=lambda: now,  # as the loop below moves it on
            rng=random.Random(1),
            tick_period=1800.0,
        )
        for minutes_ago in (*range(249, 0, -30), 0):
            now = end - 60 * minutes_ago
            service.tick()
        for request in (
            MarkRequest(command="fav", image=mountains[3]),
            MarkRequest(command="fav", image=oceans[8]),
            MarkRequest(command="fav", target="mountains"),
            MarkRequest(command="remove", image=mountains[6]),
            Request(command="hold", target="oceans"),
        ):
            execute(service, request)
        yield service


def pictures(folder: Path, count: int, steep: float) -> list[Path]:
    """Ridges (or waves, less steep) under a sun, no two alike; in three shapes."""
    folder.mkdir(parents=True)
    files = []
    for number in range(1, count + 1):
        size = ((1600, 1067), (1920, 1080), (1000, 1400))[number % 7 % 3]
        file = folder / f"{folder.name.lower()}-{number:02}.jpg"
        picture(number, size, steep).save(file)
        files.append(file)
    return files


def picture(number: int, size: tuple[int, int], steep: float) -> Image.Image:
    width, height = size
    hue = number * 0.13 + steep * 5
    image = Image.new("RGB", size, colour(hue, 0.35, 0.95))
    draw = ImageDraw.Draw(image)
    sun = (width * (0.2 + number * 0.37 % 0.6), height * 0.25)
    draw.circle(sun, height / 7, colour(hue + 0.5, 0.3, 1))
    for layer in range(4):
        ridge = []
        for x in range(0, width + 20, 20):
            wave = math.sin(x / width * (5 + 2 * layer) + number + layer)
            wave += math.sin(x / width * 23 + number * layer) / 3
            ridge.append((x, height * (0.45 + 0.14 * layer + steep * wave)))
        shade = colour(hue + 0.04 * layer, 0.45, 0.8 - 0.18 * layer)
        draw.polygon([*ridge, (width, height), (0, height)], shade)
    return image


def colour(hue: float, saturation: float, value: float) -> tuple[int, int, int]:
    red, green, blue = colorsys.hsv_to_rgb(hue % 1, saturation, value)
    return round(red * 255), round(green * 255), round(blue * 255)


class DemoClient(Client):
    """The daemon's side of the socket: `service`, asked on `answer()`."""

    def __init__(self, service: PlaylistService) -> None:
        super().__init__()
        self._service = service
        self._waiting: list[tuple[ClientRequest, ReplyCallback]] = []
        self._dispatch(OverviewChangedEvent(overview=overview(service)))

    @override
    def run(self, request: ClientRequest, on_reply: ReplyCallback) -> None:
        self._waiting.append((request, on_reply))

    def answer(self) -> None:
        """Replies to what was asked so far (later, as the daemon does)."""
        waiting, self._waiting = self._waiting, []
        for request, on_reply in waiting:
            assert not isinstance(request, ShowWindowRequest)  # only the tray's
            on_reply(execute(self._service, request).reply)


# -- rendering ---------------------------------------------------------------------


def render(scale: str) -> int:
    """Every page at this process's scale (see `render_in_process`)."""
    app = QApplication(sys.argv[:1])
    font = app.font() if sys.platform == "win32" else QFont("Noto Sans", 10)  # Plasma's
    app.setFont(body_font(font))
    with demo(DEMO / scale) as service:
        for scheme, (button, background) in SCHEMES.items():
            app.styleHints().setColorScheme(scheme)  # for Windows' style
            palette = QPalette(QColor(button), QColor(background))
            for role in (QPalette.ColorRole.Accent, QPalette.ColorRole.Highlight):
                palette.setColor(role, QColor(ACCENT))
            app.setPalette(palette)
            client = DemoClient(service)
            window = MainWindow(client)
            window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            window.show()
            for page in pages(window):
                file = OUT / f"{page}-{scheme.name.lower()}-{scale}.png"
                if not drawn(window, client, page).save(str(file)):
                    raise OSError(f"Cannot write {file}")
            window.shutdown()
            window.deleteLater()
            app.processEvents()
    return 0


def pages(window: MainWindow) -> Iterator[str]:
    """Shows each page, tab by tab; its name."""
    yield "home"
    window.show_page("library")
    for index, (tab, _) in enumerate(library.TABS):
        window.library.tabs.set_current_index(index)
        yield f"library-{tab.replace('_', '-')}"
    window.library.tabs.set_current_index(0)
    grid = window.library.grids["all"]
    grid.open_requested.emit(grid, 0)  # a click on its first image
    yield "library-image"
    window.show_page("settings")
    for index, title in enumerate(settings.TABS):
        window.settings.tabs.set_current_index(index)
        yield f"settings-{title.lower()}"
    window.settings.tabs.set_current_index(0)
    editor = window.settings.editors["mountains"]
    editor.summary.click()  # opens it
    QApplication.processEvents()  # lays it out: the tab gets longer
    for area in window.settings.findChildren(QScrollArea):
        if area.isAncestorOf(editor):
            area.verticalScrollBar().setValue(area.verticalScrollBar().maximum())
    yield "settings-playlist"


def drawn(window: MainWindow, client: DemoClient, page: str) -> QImage:
    """The window once it has its answers and images, and stays the same."""
    image, since = QImage(), time.monotonic()
    deadline = since + TIMEOUT_S
    while time.monotonic() < deadline:
        client.answer()
        QApplication.processEvents()
        latest = window.grab().toImage()
        loading = window.loader.pending() or not window.library.tiles.idle.is_set()
        if loading or latest != image:
            image, since = latest, time.monotonic()
        elif time.monotonic() > since + QUIET_S:
            return image
        time.sleep(0.02)
    raise TimeoutError(f"{page} still changes after {TIMEOUT_S:.0f} s")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
