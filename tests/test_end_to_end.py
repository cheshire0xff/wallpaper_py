"""
The whole app, end to end: the real daemon, window and CLI as processes of
their own, on a virtual desktop (tests/virtual_app.py). What each part does
alone is tested with fakes elsewhere; here, that they do it together, on
desktops no test machine has.
"""

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from wallpaper_py.cli import NOT_RUNNING
from wallpaper_py.core.model import MonitorId
from wallpaper_py.core.paths import state_db
from wallpaper_py.core.store import Store

from .probe import TICKED
from .virtual_app import Program, VirtualApp


@pytest.fixture(name="app")
def fixture_app(virtual_desktop: Path) -> Iterator[VirtualApp]:
    app = VirtualApp(virtual_desktop)
    try:
        yield app
    finally:
        app.close()


def files(window: Program) -> dict[str, str]:
    """The image Home shows for each playlist."""
    return {name: row.file for name, row in window.view().rows.items()}


def drawing(window: Program) -> list[str]:
    """The monitors in Home's drawing, each with the line under it."""
    return list(window.view().monitors)


def test_a_monitor_switched_off_and_back_on(app: VirtualApp) -> None:
    """
    An OLED refreshing its panel, as Windows was seen to report it
    (spikes/README.md): gone from the list, then listed as detached, and the
    other monitors moved meanwhile.
    """
    app.plug_in("oled-on")
    app.playlists(oled=["oled"], desk=["fullhd", "strip"])
    app.tray()
    app.wait_for(
        app.on_screen,
        {
            "oled": "oled-1.jpg 3840x2160",
            "fullhd": "desk-1.jpg 1920x1080",
            "strip": "desk-1.jpg 1920x480",
        },
    )
    window = app.window()
    oled, fullhd, strip = (
        "AW3225QF: 3840×2160 · oled",
        "PLX2783H: 1920×1080 · desk",
        "ZeroMOD: 1920×480 · desk",
    )
    app.wait_for(lambda: drawing(window), [oled, fullhd, strip])
    assert app.cli("next", "oled").stdout == "oled: oled-2.jpg on AW3225QF\n"

    before = app.record()
    app.plug_in("oled-gone")
    app.wait_for(lambda: drawing(window), [fullhd, strip])
    app.plug_in("oled-off")
    app.wait_for(lambda: drawing(window), [fullhd, strip, "AW3225QF: off · oled"])
    refused = app.cli("next", "oled")
    assert refused.returncode == 1
    assert refused.stderr == "error: None of oled's monitors is attached (oled)\n"
    assert app.record() == before  # nothing was set, on any monitor

    assert app.cli("next", "desk").returncode == 0  # the others go on
    assert app.on_screen() == {
        "oled": "oled-2.jpg 3840x2160",  # (before it went off)
        "fullhd": "desk-2.jpg 1920x1080",
        "strip": "desk-2.jpg 1920x480",
    }

    before = app.record()
    app.plug_in("oled-on")
    app.wait_for(lambda: drawing(window), [oled, fullhd, strip])  # after the tick
    [again] = app.record()[len(before) :]  # only that one was set
    assert again.monitor == MonitorId("oled")
    assert app.on_screen()["oled"] == "oled-2.jpg 3840x2160"


@pytest.mark.parametrize("scale", ["", "-scaled"], ids=["100%", "Wayland"])
def test_a_4k_screen_next_to_a_vertical_one(app: VirtualApp, scale: str) -> None:
    """
    One playlist on both: the same image, rendered for each one's shape in
    pixels (on Wayland, a scaled screen's place on the desktop is smaller).
    """
    desktop = app.plug_in(f"4k-and-vertical{scale}")
    app.playlists(both=["wide", "tall"])
    app.tray()
    app.wait_for(
        app.on_screen,
        {"wide": "both-1.jpg 3840x2160", "tall": "both-1.jpg 1440x2560"},
    )

    wide, tall = desktop.monitors
    turned = tall.model_copy(
        update={
            "width": tall.height,
            "height": tall.width,
            "pixels": tall.pixels and tall.pixels[::-1],
        }
    )
    app.change(desktop.model_copy(update={"monitors": (wide, turned)}))
    app.wait_for(
        app.on_screen,
        {"wide": "both-1.jpg 3840x2160", "tall": "both-1.jpg 2560x1440"},
    )
    assert app.cli("status").returncode == 0  # answered after the tick
    assert len(app.record()) == 3  # the one not turned wasn't set again


def test_five_monitors(app: VirtualApp) -> None:
    """Two are of one model and share its name; one is on no playlist."""
    desktop = app.plug_in("five")
    app.playlists(mountains=["main", "left"], oceans=["right", "tall"])
    tray = app.tray()
    first = {
        "main": "mountains-1.jpg 3840x2160",
        "left": "mountains-1.jpg 2560x1440",
        "right": "oceans-1.jpg 2560x1440",
        "tall": "oceans-1.jpg 1080x1920",
    }
    app.wait_for(app.on_screen, first)

    # The model's name could be either one's; an id is one monitor's.
    unclear = app.cli("next", "U2723QE")
    assert unclear.returncode == 1 and "left" in unclear.stderr, unclear.stderr
    assert (
        app.cli("next", "right").stdout == "oceans: oceans-2.jpg on U2723QE, PLX2783H\n"
    )
    second = {
        **first,
        "right": "oceans-2.jpg 2560x1440",
        "tall": "oceans-2.jpg 1080x1920",
    }
    assert app.on_screen() == second

    # One of a mirrored pair off: the other goes on, and it catches up.
    main, left, *others = desktop.monitors
    off = left.model_copy(update={"attached": False})
    app.change(desktop.model_copy(update={"monitors": (main, off, *others)}))
    app.wait_for(
        lambda: "mountains · AW3225QF + U2723QE (off)" in str(tray.ask("menu")), True
    )
    assert app.cli("next", "mountains").returncode == 0
    third = {**second, "main": "mountains-2.jpg 3840x2160"}
    assert app.on_screen() == third
    app.change(desktop)
    app.wait_for(app.on_screen, {**third, "left": "mountains-2.jpg 2560x1440"})


def test_the_window_the_tray_and_the_cli_agree(app: VirtualApp) -> None:
    """What one of them does shows in the others; the tray's Quit ends all."""
    app.plug_in("oled-on")
    app.playlists(desk=["oled", "fullhd", "strip"])
    tray = app.tray()
    window = app.window()
    app.wait_for(lambda: files(window), {"desk": "desk-1.jpg"})

    window.ask("click", "desk", "next")
    app.wait_for(lambda: files(window), {"desk": "desk-2.jpg"})
    app.wait_for(lambda: "desk-2.jpg" in str(tray.ask("menu")), True)
    assert app.on_screen()["strip"] == "desk-2.jpg 1920x480"
    assert app.cli("prev").stdout == "desk: desk-1.jpg on AW3225QF, PLX2783H, ZeroMOD\n"
    app.wait_for(lambda: files(window), {"desk": "desk-1.jpg"})
    app.wait_for(lambda: "desk-1.jpg" in str(tray.ask("menu")), True)

    window.ask("click", "desk", "fav")
    app.wait_for(lambda: window.view().rows["desk"].favourite, True)
    app.wait_for(lambda: f"{TICKED}Favourite" in str(tray.ask("menu")), True)
    favourites = app.folder / "data" / "favourites.txt"
    image = app.folder / "pictures" / "desk" / "desk-1.jpg"
    assert favourites.read_text(encoding="utf-8") == f"{image}\n"
    tray.ask("choose", "Favourite")
    app.wait_for(lambda: window.view().rows["desk"].favourite, False)
    assert favourites.read_text(encoding="utf-8") == ""

    tray.ask("choose", "Quit")
    assert (tray.ended(), window.ended()) == (0, 0)


def test_the_first_run(app: VirtualApp) -> None:
    """
    No daemon, no settings: the window starts the daemon, a playlist is added
    in it, and the monitor shows its first image. The daemon outlives the
    window.
    """
    app.plug_in("4k-and-vertical")
    folder = app.images("łąki 草原")
    refused = app.cli("status")
    assert (refused.returncode, refused.stderr) == (1, f"error: {NOT_RUNNING}\n")

    window = app.window("settings")
    app.wait_for(lambda: window.ask("add_playlist", "tall", "łąki", str(folder)), None)
    app.wait_for(lambda: list(app.on_screen()), ["tall"])
    image, size = app.on_screen()["tall"].rsplit(maxsplit=1)
    assert (folder / image).is_file() and size == "1440x2560"  # any: it shuffles
    app.wait_for(lambda: window.ask("close"), None)
    assert window.ended() == 0
    status = app.cli("status")
    assert "monitors:  U2723QE (attached, fill)" in status.stdout
    assert f"current:   {folder / image}\n" in status.stdout


def test_it_says_why_it_cannot_start_until_it_can(app: VirtualApp) -> None:
    """No desktop yet, as when Plasma starts after us: then there is one."""
    app.playlists(desk=["oled"])
    tray = app.tray()
    window = app.window()
    app.wait_for(lambda: window.view().status, "Error")
    assert "Error: The virtual desktop has no monitors" in str(tray.ask("menu"))

    app.plug_in("oled-on")
    app.wait_for(app.on_screen, {"oled": "desk-1.jpg 3840x2160"})
    app.wait_for(lambda: window.view().status, "Rotation active")
    assert "Error" not in str(tray.ask("menu"))


def test_one_daemon_and_one_window(app: VirtualApp) -> None:
    """
    The tray starts a window (a process we have no hold of); a second one, and
    a second daemon, leave it to the first. The window ends with the daemon.
    """
    app.plug_in("oled-on")
    app.playlists(desk=["oled"])
    tray = app.tray()
    tray.ask("choose", "Open wallpaper_py")
    app.wait_for(lambda: "Connected to the daemon" in app.log("ui.log"), True)

    assert app.cli("ui", "library").returncode == 0
    assert "The window is open: showing library there" in app.log("wallpaper.log")
    app.wait_for(lambda: "Showing library" in app.log("ui.log"), True)
    second = app.cli("tray")
    assert second.returncode == 1 and "already running" in second.stderr

    tray.ask("choose", "Quit")
    assert tray.ended() == 0
    app.wait_for(lambda: app.log("ui.log").count("UI stopped"), 2)


def test_rotation_waits_while_the_session_is_locked(app: VirtualApp) -> None:
    """Due half a second from now, and only that much later once unlocked."""
    desktop = app.plug_in("oled-on").model_copy(update={"locked": True})
    app.change(desktop)
    settings = app.playlists(desk=["oled"])
    playlist = settings.playlists[0]
    with Store(state_db()) as store:
        shown = store.append_history("desk", playlist.directory / "desk-1.jpg", 0.0)
        store.set_cursor("desk", shown)
        store.add_elapsed("desk", 599.5)
    app.tray()
    window = app.window()
    app.wait_for(lambda: window.view().status, "Rotation paused: session locked")
    time.sleep(1)
    assert files(window) == {"desk": "desk-1.jpg"}

    app.change(desktop.model_copy(update={"locked": False}))
    app.wait_for(lambda: files(window), {"desk": "desk-2.jpg"})
    assert window.view().status == "Rotation active"
    assert app.on_screen() == {"oled": "desk-2.jpg 3840x2160"}
