"""
The virtual desktop: its files, that the platform's pieces are its own there,
and the CLI on it. The whole app on one is in test_end_to_end.py.
"""

import logging
import os
from pathlib import Path

import pytest
from PIL import Image
from platformdirs import user_data_path

from wallpaper_py import backends, cli
from wallpaper_py.backends.virtual import (
    DESKTOP_FILE,
    EXAMPLE,
    SHOWN_FILE,
    Shown,
    VirtualDesktop,
    read_shown,
)
from wallpaper_py.core import paths
from wallpaper_py.core.model import (
    Monitor,
    MonitorId,
    MonitorNotAttachedError,
    Rectangle,
    WallpaperError,
)

MAIN = MonitorId("main")
DESKTOP = """{"monitors": [
  {"id": "main", "name": "Main", "width": 2560, "height": 1440, "pixels": [3840, 2160]},
  {"id": "side", "name": "Side", "x": 2560, "y": -200, "width": 1080, "height": 1920},
  {"id": "off", "name": "Off", "width": 1920, "height": 1080, "attached": false}
]}"""


def write(folder: Path, desktop: str) -> VirtualDesktop:
    folder.mkdir(exist_ok=True)
    (folder / DESKTOP_FILE).write_text(desktop, encoding="utf-8")
    return VirtualDesktop(folder)


@pytest.fixture(name="desktop")
def fixture_desktop(virtual_desktop: Path) -> VirtualDesktop:
    return write(virtual_desktop, DESKTOP)


@pytest.fixture(name="image")
def fixture_image(tmp_path: Path) -> Path:
    path = tmp_path / "wall.png"
    Image.new("RGB", (64, 36)).save(path)
    return path


def test_monitors_are_the_files(desktop: VirtualDesktop, virtual_desktop: Path) -> None:
    assert desktop.monitors() == [
        Monitor(MAIN, "Main", Rectangle(0, 0, 2560, 1440, (3840, 2160))),
        Monitor(MonitorId("side"), "Side", Rectangle(2560, -200, 3640, 1720)),
        Monitor(MonitorId("off"), "Off", None),
    ]
    write(virtual_desktop, EXAMPLE)  # changed: seen at the next call
    assert desktop.monitors() == [Monitor(MAIN, "Main", Rectangle(0, 0, 1920, 1080))]


def test_wallpapers_are_recorded(
    desktop: VirtualDesktop, virtual_desktop: Path, image: Path
) -> None:
    desktop.set_wallpaper(MAIN, image)
    desktop.set_wallpaper(MonitorId("MAIN"), image)  # ids ignore case
    shown = Shown(monitor=MAIN, image=image, size=(64, 36))
    assert read_shown(virtual_desktop) == [shown, shown]
    with (virtual_desktop / SHOWN_FILE).open("a", encoding="utf-8") as file:
        file.write(shown.model_dump_json()[:20])  # still being written
    assert read_shown(virtual_desktop) == [shown, shown]
    # What the system shows, to any process that asks.
    images = {m.name: m.wallpaper for m in VirtualDesktop(virtual_desktop).monitors()}
    assert images == {"Main": image, "Side": None, "Off": None}


@pytest.mark.parametrize("monitor", ["off", "never seen"])
def test_only_an_attached_monitor_takes_a_wallpaper(
    desktop: VirtualDesktop, virtual_desktop: Path, image: Path, monitor: str
) -> None:
    with pytest.raises(MonitorNotAttachedError, match=f"{monitor} is not attached"):
        desktop.set_wallpaper(MonitorId(monitor), image)
    assert not read_shown(virtual_desktop)


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("{", "Invalid JSON"),
        ("{}", "monitors"),
        (EXAMPLE.replace("width", "widht"), "widht"),
        (EXAMPLE.replace("1920", "0"), "greater than 0"),
        (
            EXAMPLE.replace(
                "}]", '}, {"id": "MAIN", "name": "B", "width": 1, "height": 1}]'
            ),
            "share an id",
        ),
    ],
)
def test_a_desktop_that_cant_be_used_says_why(
    virtual_desktop: Path, text: str, problem: str
) -> None:
    desktop = write(virtual_desktop, text)
    with pytest.raises(WallpaperError, match=problem) as error:
        desktop.monitors()
    assert str(virtual_desktop / DESKTOP_FILE) in str(error.value)


def test_without_a_desktop_the_error_says_what_to_write(virtual_desktop: Path) -> None:
    with pytest.raises(WallpaperError) as error:
        backends.get_backend()
    assert str(virtual_desktop / DESKTOP_FILE) in str(error.value)
    assert EXAMPLE in str(error.value)


def test_the_platform_is_the_virtual_one(
    desktop: VirtualDesktop,
    virtual_desktop: Path,
    image: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Nothing that `backends` gives reaches the real desktop."""
    assert backends.get_backend().monitors() == desktop.monitors()
    presence = backends.get_presence()
    assert (presence.session_locked(), presence.idle_seconds()) == (False, 0.0)
    write(virtual_desktop, '{"monitors": [], "locked": true, "idle_seconds": 300}')
    assert (presence.session_locked(), presence.idle_seconds()) == (True, 300.0)

    autostart = backends.get_autostart()
    autostart.enable(["wallpaper", "tray"])
    assert autostart.enabled()
    assert [f.parent for f in virtual_desktop.rglob("*.desktop")] == [
        virtual_desktop / "autostart"
    ]

    caplog.set_level(logging.INFO)
    backends.play_sound(Path("rotation.wav"))
    backends.show_in_folder(image)
    assert [r.getMessage() for r in caplog.records] == [
        "Virtual desktop: rotation.wav not played",
        f"Virtual desktop: {image} not shown in its folder",
    ]


def test_every_file_is_in_its_folder(
    virtual_desktop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def places() -> list[Path]:
        return [paths.data_dir(), paths.cache_dir(), paths.log_file().parent]

    assert places() == [virtual_desktop / n for n in ("data", "cache", "logs")]
    # One folder, one name, wherever a process runs: the socket's comes from it.
    monkeypatch.setenv(paths.VIRTUAL_VARIABLE, "here")
    assert paths.virtual_dir() == Path.cwd() / "here"
    monkeypatch.delenv(paths.VIRTUAL_VARIABLE)
    real = user_data_path("wallpaper_py", appauthor=False)
    assert paths.data_dir() == real
    assert not any(p.is_relative_to(virtual_desktop) for p in places())

    paths.use_virtual_desktop()  # none named: the user's own, apart from the real one
    assert paths.virtual_dir() == real.with_name("wallpaper_py-virtual")
    assert not any(p.is_relative_to(real) for p in places())


def test_the_option_alone_is_enough(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Where the variable isn't set, as in a user's terminal."""
    monkeypatch.delenv(paths.VIRTUAL_VARIABLE)
    monkeypatch.setattr(paths, "user_data_path", lambda name, **_: tmp_path / name)
    own = tmp_path / "wallpaper_py-virtual"
    write(own, EXAMPLE)
    assert cli.main(["--backend", "virtual", "list"]) == 0
    assert "id:        main" in capsys.readouterr().out
    assert os.environ[paths.VIRTUAL_VARIABLE] == str(own)  # for what it starts


def test_the_cli_on_a_virtual_desktop(
    desktop: VirtualDesktop,
    virtual_desktop: Path,
    image: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    del desktop  # written
    assert cli.main(["--backend", "virtual", "list", "--all"]) == 0
    assert "3840x2160" in (listed := capsys.readouterr().out)
    assert "detached" in listed
    assert cli.main(["--backend", "virtual", "set", str(image), "-m", "side"]) == 0
    [shown] = read_shown(virtual_desktop)
    assert (shown.monitor, shown.size) == (MonitorId("side"), (1080, 1920))
    assert shown.image.is_relative_to(virtual_desktop / "cache")
