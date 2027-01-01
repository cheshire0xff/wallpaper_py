"""
Home: the monitor arrangement to scale, the playlist rows' text, hover,
the buttons and the menu, all through a fake Client and a fake desktop
(never a real app).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtCore import QPoint, QUrl
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtTest import QTest
from pytestqt.qtbot import QtBot

from wallpaper_py.app.ui.arrangement import (
    LABEL_HEIGHT,
    MARGIN,
    Box,
    MonitorsView,
    arrange,
    caption,
    playlists_by_monitor,
    twins,
)
from wallpaper_py.app.ui.home import HomePage, details_text, schedule_text
from wallpaper_py.app.ui.thumbnails import (
    Decoded,
    ImageInfo,
    Sizes,
    Thumbnail,
    ThumbnailLoader,
)
from wallpaper_py.core.model import ImageMode, Look, MonitorId, WallpaperError
from wallpaper_py.core.service import Change
from wallpaper_py.core.settings import Order
from wallpaper_py.protocol import (
    DesktopMonitor,
    ErrorReply,
    Geometry,
    MarkRequest,
    MarkResult,
    MonitorView,
    NextResult,
    Overview,
    PlaylistDetails,
    PlaylistView,
    PrevResult,
    Request,
    StatusRequest,
    StatusResult,
)
from wallpaper_py.texts import format_size

from .fake_client import FakeClient as BaseFakeClient
from .test_image_menu import FakeDesktop, choose, enabled, right_click, texts

AW = DesktopMonitor(
    id=MonitorId("aw"),
    name="AW3225QF",
    geometry=Geometry(x=0, y=0, width=3840, height=2160),
)
PLX = DesktopMonitor(
    id=MonitorId("plx"),
    name="PLX2783H",
    geometry=Geometry(x=-1920, y=0, width=1920, height=1080),
)
ZERO = DesktopMonitor(
    id=MonitorId("zero"), name="ZeroMOD", geometry=None
)  # switched off
TV = DesktopMonitor(
    id=MonitorId("tv"),
    name="TV",
    geometry=Geometry(x=3840, y=0, width=1920, height=1080),
)

KONACHAN = PlaylistView(
    id="konachan-id",
    name="konachan",
    directory=Path("/p/konachan"),
    monitors=(
        MonitorView(id=MonitorId("aw"), name="AW3225QF", attached=True),
        MonitorView(id=MonitorId("plx"), name="PLX2783H", attached=True),
    ),
    current=Path("/p/konachan/123.jpg"),
    favourite=False,
)
FANTASY = PlaylistView(
    id="fantasy-id",
    name="fantasy",
    directory=Path("/p/fantasy"),
    monitors=(MonitorView(id=MonitorId("zero"), name="ZeroMOD", attached=False),),
    current=Path("/p/fantasy/7.png"),
    favourite=False,
    manual=True,
)
OVERVIEW = Overview(playlists=(KONACHAN, FANTASY), monitors=(AW, PLX, ZERO, TV))

INFO = ImageInfo(3840, 2160, 4_200_000)
THUMBNAIL = Thumbnail(INFO, None)


def details(view: PlaylistView, next_in: float | None = 754.0) -> PlaylistDetails:
    return PlaylistDetails(
        **dict(view),
        order=Order.SHUFFLE,
        interval=None if view.manual else 1800.0,
        next_in_seconds=None if view.manual else next_in,
        upcoming=(),
    )


# -- the arrangement -----------------------------------------------------------


def aspect(box: Box) -> float:
    return box.width / box.height


def test_negative_positions_are_scaled_to_fit_keeping_aspect() -> None:
    placed = {str(p.monitor.id): p.box for p in arrange([AW, PLX], 1000, 400)}
    aw, plx = placed["aw"], placed["plx"]
    # The PLX2783H at -1920,0 is left of the AW3225QF at 0,0, touching it.
    assert plx.x < aw.x and plx.right == pytest.approx(aw.x)
    assert plx.y == pytest.approx(aw.y)
    # One scale for both, aspect ratios kept.
    assert aw.width == pytest.approx(2 * plx.width)
    assert aspect(aw) == pytest.approx(16 / 9) and aspect(plx) == pytest.approx(16 / 9)
    # Inside the area (labels below), and as large as it fits.
    room_right, room_bottom = 1000 - MARGIN, 400 - MARGIN - LABEL_HEIGHT
    for box in (aw, plx):
        assert box.x >= MARGIN and box.y >= MARGIN
        assert box.right <= room_right + 1e-6 and box.bottom <= room_bottom + 1e-6
    # As large as it fits: here the height limits it.
    assert aw.bottom == pytest.approx(room_bottom)


def test_scaling_follows_the_area() -> None:
    small = arrange([AW, PLX], 500, 300)
    large = arrange([AW, PLX], 1500, 700)
    assert large[0].box.width > small[0].box.width
    assert aspect(large[0].box) == pytest.approx(aspect(small[0].box))


def test_stacked_monitors() -> None:
    top = DesktopMonitor(
        id=MonitorId("t"),
        name="T",
        geometry=Geometry(x=0, y=-1080, width=1920, height=1080),
    )
    bottom = DesktopMonitor(
        id=MonitorId("b"),
        name="B",
        geometry=Geometry(x=0, y=0, width=1920, height=1080),
    )
    placed = {str(p.monitor.id): p.box for p in arrange([top, bottom], 800, 600)}
    assert placed["t"].bottom == pytest.approx(placed["b"].y)
    assert placed["t"].x == pytest.approx(placed["b"].x)


def test_detached_monitors_go_right_of_the_arrangement() -> None:
    placed = arrange([AW, ZERO, PLX], 1200, 400)
    by_id = {str(p.monitor.id): p for p in placed}
    assert not by_id["zero"].attached and by_id["aw"].attached
    zero, aw = by_id["zero"].box, by_id["aw"].box
    assert zero.x > aw.right  # with a gap
    assert aspect(zero) == pytest.approx(16 / 9)  # never seen: 1920 x 1080
    # Its last known size, if it was seen attached.
    strip = arrange([AW, ZERO], 1200, 400, {MonitorId("zero"): (1920, 480)})
    assert aspect(strip[1].box) == pytest.approx(4)


def test_only_detached_monitors() -> None:
    placed = arrange([ZERO], 400, 300)
    assert len(placed) == 1 and placed[0].box.width > 0
    assert not arrange([], 400, 300)


def test_captions_and_monitors_in_no_playlist() -> None:
    by_monitor = playlists_by_monitor(OVERVIEW)
    assert {str(m): p.name for m, p in by_monitor.items()} == {
        "aw": "konachan",
        "plx": "konachan",
        "zero": "fantasy",
    }
    assert caption(AW, "konachan") == ("AW3225QF", "3840×2160 · konachan")
    assert caption(TV, None) == ("TV", "1920×1080 · no playlist")
    assert caption(ZERO, "fantasy") == ("ZeroMOD", "off · fantasy")


def test_a_scaled_screen_is_drawn_by_its_area_and_named_by_its_pixels() -> None:
    # Wayland at 150 %: the 4K spans 2560 of the desktop, beside a FullHD.
    scaled = AW.model_copy(
        update={
            "geometry": Geometry(
                x=1920, y=0, width=2560, height=1440, pixels=(3840, 2160)
            )
        }
    )
    side = PLX.model_copy(
        update={"geometry": Geometry(x=0, y=0, width=1920, height=1080)}
    )
    left, right = (p.box for p in arrange([side, scaled], 900, 300, label_height=0))
    assert left.right == pytest.approx(right.x)  # touching, not overlapping
    assert right.width / left.width == pytest.approx(2560 / 1920)
    assert caption(scaled, "konachan") == ("AW3225QF", "3840×2160 · konachan")


def test_monitors_sharing_a_name_are_numbered_left_to_right() -> None:
    left = PLX.model_copy(update={"id": MonitorId("plx-2")})
    right = PLX.model_copy(
        update={"geometry": Geometry(x=3840, y=0, width=1920, height=1080)}
    )
    off = PLX.model_copy(update={"id": MonitorId("plx-3"), "geometry": None})
    numbers = twins([AW, right, left, off])
    # Only attached ones count; the switched-off one is "off" anyway.
    assert numbers == {MonitorId("plx-2"): (1, 2), MonitorId("plx"): (2, 2)}
    assert caption(left, "konachan", numbers[left.id]) == (
        "PLX2783H",
        "1 of 2 · konachan",
    )


def test_the_selected_monitor_is_outlined(qtbot: QtBot) -> None:
    view = MonitorsView()
    qtbot.addWidget(view)
    view.resize(900, 300)
    view.show_overview(OVERVIEW)
    view.set_selected(MonitorId("aw"))
    assert view.selected() == MonitorId("aw")
    view.grab()  # paints without error
    view.set_selected(None)
    assert view.selected() is None


def test_monitors_view_draws_every_monitor(qtbot: QtBot) -> None:
    view = MonitorsView()
    qtbot.addWidget(view)
    view.resize(900, 300)
    view.show_overview(OVERVIEW)
    assert {str(p.monitor.id) for p in view.placed()} == {"aw", "plx", "zero", "tv"}
    assert "TV: 1920×1080 · no playlist" in view.accessibleDescription()
    assert "ZeroMOD: off · fantasy" in view.accessibleDescription()
    view.grab()  # paints without error
    before = view.placed()[0].box
    view.resize(500, 300)  # redrawn to the new size
    assert view.placed()[0].box.width < before.width
    # A monitor seen attached keeps its size once switched off.
    off = Overview(monitors=(AW.model_copy(update={"geometry": None}),))
    view.show_overview(off)
    assert aspect(view.placed()[0].box) == pytest.approx(16 / 9)
    view.grab()


# -- row text ------------------------------------------------------------------


def test_formats() -> None:
    assert format_size(980) == "980 B"
    assert format_size(12_300) == "12 KB"
    assert format_size(4_200_000) == "4.2 MB"
    assert format_size(1_100_000_000) == "1.1 GB"


def test_row_text_normal() -> None:
    assert details_text(KONACHAN, details(KONACHAN), THUMBNAIL, 754.0) == (
        "3840×2160 · 4.2 MB · shuffle, every 30m · next in 13m"
    )
    # Before the image and the schedule have arrived.
    assert details_text(KONACHAN, None, None, None) == ""
    unreadable = Thumbnail(None, None, "Unsupported image format")
    assert details_text(KONACHAN, None, unreadable, None) == (
        "can't read: Unsupported image format"
    )


def test_row_text_held() -> None:
    held = KONACHAN.model_copy(update={"held": True})
    assert schedule_text(held, details(held), 754.0) == (
        "shuffle, every 30m · 13m left once resumed"
    )


def test_row_text_manual() -> None:
    assert details_text(FANTASY, details(FANTASY), THUMBNAIL, None) == (
        "3840×2160 · 4.2 MB · shuffle · manual"
    )


def test_row_text_without_a_monitor() -> None:
    off = FANTASY.model_copy(update={"manual": False})
    assert schedule_text(off, details(off), 60.0) == (
        "shuffle, every 30m · 1m left once a monitor is on"
    )


# -- the page ------------------------------------------------------------------


class FakeClient(BaseFakeClient):
    """Also answers `status` from an overview."""

    def answer_status(self, overview: Overview) -> None:
        """Answer the status requests so far (the window may ask again)."""
        asked = [c for c in self.calls if c[0].command == "status"]
        self.calls = [c for c in self.calls if c[0].command != "status"]
        for _, on_reply in asked:
            on_reply(
                StatusResult(
                    playlists=tuple(details(p) for p in overview.playlists),
                    paused=None,
                )
            )


def fake_decode(path: Path, sizes: Sizes) -> Decoded:
    del path
    thumbnail = QImage(
        sizes.thumbnail[0], sizes.thumbnail[1], QImage.Format.Format_RGB32
    )
    thumbnail.fill(0x336699)
    # Square: on a 16:9 screen, Fit leaves bars where Fill doesn't.
    return Decoded(INFO, Image.new("RGB", (90, 90), (0x33, 0x66, 0x99)), thumbnail)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture(name="client")
def fixture_client() -> FakeClient:
    return FakeClient()


@pytest.fixture(name="clock")
def fixture_clock() -> Clock:
    return Clock()


@pytest.fixture(name="desktop")
def fixture_desktop() -> FakeDesktop:
    return FakeDesktop()


@pytest.fixture(name="page")
def fixture_page(
    qtbot: QtBot, client: FakeClient, clock: Clock, desktop: FakeDesktop
) -> Iterator[HomePage]:
    loader = ThumbnailLoader(Sizes(480, (176, 99)), fake_decode)
    page = HomePage(client, loader, clock, image_actions=desktop.actions())
    qtbot.addWidget(page)
    page.resize(1000, 800)
    page.show()
    yield page
    page.shutdown()
    loader.close()


def test_window_draws_the_overview(
    qtbot: QtBot, page: HomePage, client: FakeClient
) -> None:
    assert page.banner.text() == "Connecting to wallpaper_py…"
    client.publish(OVERVIEW)
    assert page.banner.isHidden()
    assert list(page.rows) == ["konachan-id", "fantasy-id"]
    assert page.monitors_heading.text() == "Monitors (4)"
    konachan, fantasy = page.rows["konachan-id"], page.rows["fantasy-id"]
    assert konachan.title.text() == "konachan"
    assert konachan.monitors.text() == "AW3225QF + PLX2783H"
    assert not konachan.link.isHidden()  # a mirrored group
    assert konachan.chip.isHidden()
    assert konachan.file.text() == "123.jpg"
    assert fantasy.monitors.text() == "ZeroMOD (off)"
    assert fantasy.link.isHidden()
    assert fantasy.chip.text() == "Manual" and not fantasy.chip.isHidden()
    assert fantasy.hold_button.isHidden()  # hold doesn't apply to manual
    assert not konachan.hold_button.isHidden()
    assert {str(p.monitor.id) for p in page.monitors_view.placed()} == {
        "aw",
        "plx",
        "zero",
        "tv",
    }
    # Thumbnails arrive off the main thread; details follow.
    qtbot.waitUntil(lambda: konachan.thumbnail() is not None)
    assert konachan.image.pixmap() is not None
    assert konachan.details.text() == "3840×2160 · 4.2 MB"
    # Then the schedule, from one status request.
    statuses = [r for r, _ in client.calls if r.command == "status"]
    assert statuses == [StatusRequest()]
    client.answer_status(OVERVIEW)
    assert konachan.details.text().endswith("shuffle, every 30m · next in 13m")
    assert fantasy.details.text().endswith("shuffle · manual")


def test_unused_monitors_are_not_drawn(page: HomePage, client: FakeClient) -> None:
    """
    A switched-off monitor on no playlist and with the default look is left
    out (`arrangement.unused`); a switched-off one the settings mention is not.
    """
    old = DesktopMonitor(id=MonitorId("aw-old"), name="DELA246", geometry=None)
    looked = DesktopMonitor(
        id=MonitorId("u27"), name="U27", geometry=None, look=Look(ImageMode.FIT)
    )
    client.publish(
        OVERVIEW.model_copy(update={"monitors": (*OVERVIEW.monitors, old, looked)})
    )

    def drawn() -> set[str]:
        return {str(p.monitor.id) for p in page.monitors_view.placed()}

    assert drawn() == {"aw", "plx", "zero", "tv", "u27"}  # zero: on fantasy
    assert page.monitors_heading.text() == "Monitors (5)"


def colour_at(pixmap: QPixmap | None, x: float, y: float) -> tuple[int, int, int]:
    """The colour at (x, y), as fractions of the pixmap's size."""
    assert pixmap is not None
    image = pixmap.toImage()
    colour = image.pixelColor(
        round(x * (image.width() - 1)), round(y * (image.height() - 1))
    )
    return colour.red(), colour.green(), colour.blue()


def test_each_monitor_shows_its_look(
    qtbot: QtBot, page: HomePage, client: FakeClient
) -> None:
    """
    A monitor's preview is the renderer's: its screen's shape and its
    look (two monitors of one playlist may differ), the whole of it drawn.
    """
    fit = AW.model_copy(update={"look": Look(ImageMode.FIT)})
    client.publish(OVERVIEW.model_copy(update={"monitors": (fit, PLX, ZERO, TV)}))
    view = page.monitors_view
    qtbot.waitUntil(lambda: view.preview(AW.id) is not None)
    fitted, filled = view.preview(AW.id), view.preview(PLX.id)
    assert fitted is not None and filled is not None
    ratio = view.devicePixelRatioF()
    assert fitted.size().toTuple() == (round(480 * ratio), round(270 * ratio))
    blue = (0x33, 0x66, 0x99)
    assert colour_at(fitted, 0.5, 0.5) == blue
    assert colour_at(fitted, 0.02, 0.5) == (0, 0, 0)  # a bar
    assert colour_at(filled, 0.02, 0.5) == blue
    assert view.preview(TV.id) is None  # no playlist
    assert view.preview(ZERO.id) is None  # switched off
    view.grab()  # paints them


def test_the_countdown_runs_only_while_counting(
    page: HomePage, client: FakeClient, clock: Clock
) -> None:
    client.publish(OVERVIEW)
    client.answer_status(OVERVIEW)
    row = page.rows["konachan-id"]
    assert row.details.text().endswith("next in 13m")
    clock.now += 600
    page.refresh_schedule()
    assert row.details.text().endswith("next in 2m34s")
    # Paused (locked / idle): it stands still (the sidebar says why).
    client.publish(OVERVIEW.model_copy(update={"paused": "idle"}))
    client.answer_status(OVERVIEW)
    clock.now += 600
    page.refresh_schedule()
    assert row.details.text().endswith("next in 13m")


def test_status_is_asked_once_at_a_time(page: HomePage, client: FakeClient) -> None:
    client.publish(OVERVIEW)
    client.publish(OVERVIEW)
    assert len([r for r, _ in client.calls if r.command == "status"]) == 1
    client.answer_status(OVERVIEW)  # then once more, for the newer overview
    assert len([r for r, _ in client.calls if r.command == "status"]) == 1
    assert page.rows["konachan-id"].details.text()


def test_hover_highlights_a_playlist_in_the_drawing_and_its_row(
    qtbot: QtBot, page: HomePage, client: FakeClient
) -> None:
    client.publish(OVERVIEW)
    view = page.monitors_view
    konachan, fantasy = page.rows["konachan-id"], page.rows["fantasy-id"]
    assert view.highlight() is None and not konachan.highlighted()
    # Pointing at a row outlines its monitors.
    konachan.hovered.emit("konachan-id")
    assert view.highlight() == "konachan-id"
    assert konachan.highlighted() and not fantasy.highlighted()
    view.grab()  # paints the outline without error
    konachan.hovered.emit(None)
    assert view.highlight() is None and not konachan.highlighted()
    # Pointing at a monitor highlights its row; one in no playlist, nothing.
    boxes = {str(p.monitor.id): p.box for p in view.placed()}

    def centre(monitor_id: str) -> QPoint:
        box = boxes[monitor_id]
        return QPoint(round(box.x + box.width / 2), round(box.y + box.height / 2))

    QTest.mouseMove(view, centre("plx"))
    qtbot.waitUntil(konachan.highlighted)
    assert view.highlight() == "konachan-id" and not fantasy.highlighted()
    QTest.mouseMove(view, centre("tv"))
    qtbot.waitUntil(lambda: view.highlight() is None)
    assert not konachan.highlighted()


def test_a_rename_keeps_the_row(page: HomePage, client: FakeClient) -> None:
    client.publish(OVERVIEW)
    row = page.rows["konachan-id"]
    renamed = KONACHAN.model_copy(update={"name": "wallpapers"})
    client.publish(OVERVIEW.model_copy(update={"playlists": (renamed, FANTASY)}))
    assert page.rows["konachan-id"] is row
    assert row.title.text() == "wallpapers"
    row.next_button.click()
    assert client.commands()[-1] == Request(command="next", target="konachan-id")


def test_buttons_send_commands(page: HomePage, client: FakeClient) -> None:
    held_fav = KONACHAN.model_copy(update={"favourite": True, "held": True})
    other_playlist = held_fav.model_copy(update={"id": "other-id", "name": "other"})
    client.publish(Overview(playlists=(KONACHAN, other_playlist)))
    row, other = page.rows["konachan-id"], page.rows["other-id"]
    for button in (
        row.prev_button,
        row.next_button,
        row.fav_button,
        row.remove_button,
        row.hold_button,
        other.fav_button,
        other.hold_button,
    ):
        button.click()
    assert client.commands() == [
        Request(command="prev", target="konachan-id"),
        Request(command="next", target="konachan-id"),
        MarkRequest(command="fav", target="konachan-id"),
        MarkRequest(command="remove", target="konachan-id"),
        Request(command="hold", target="konachan-id"),
        MarkRequest(command="unfav", target="other-id"),  # it is a favourite
        Request(command="resume", target="other-id"),  # it is held
    ]
    assert row.prev_button.toolTip() == "Previous"
    assert row.prev_button.accessibleName() == "Previous"
    assert other.fav_button.accessibleName() == "Remove from favourites"


def test_toggles_follow_the_overview_not_the_click(
    page: HomePage, client: FakeClient
) -> None:
    client.publish(Overview(playlists=(KONACHAN,)))
    row = page.rows["konachan-id"]
    row.fav_button.click()
    row.hold_button.click()
    request, on_reply = client.calls[-2]
    assert request == MarkRequest(command="fav", target="konachan-id")
    on_reply(
        MarkResult(
            command="fav",
            playlist="konachan",
            image=Path("/p/konachan/123.jpg"),
            list_file=Path("/p/favourites.txt"),
            changed=True,
        )
    )
    assert not row.fav_button.is_on() and not row.hold_button.is_on()
    on = KONACHAN.model_copy(update={"favourite": True, "held": True})
    client.publish(Overview(playlists=(on,)))
    assert row.fav_button.is_on() and row.hold_button.is_on()
    assert row.chip.text() == "Held"
    client.publish(Overview(playlists=(KONACHAN,)))
    assert not row.fav_button.is_on() and not row.hold_button.is_on()


def test_nothing_shown_yet(page: HomePage, client: FakeClient) -> None:
    empty = KONACHAN.model_copy(update={"current": None})
    client.publish(Overview(playlists=(empty,)))
    row = page.rows["konachan-id"]
    assert row.file.text() == "Nothing shown yet"
    assert not row.fav_button.isEnabled() and not row.remove_button.isEnabled()
    assert row.next_button.isEnabled()


def test_errors_show_in_the_row(page: HomePage, client: FakeClient) -> None:
    client.publish(OVERVIEW)
    row = page.rows["fantasy-id"]
    row.next_button.click()
    _, on_reply = client.calls[-1]
    on_reply(ErrorReply.make("not_attached", "None of fantasy's monitors is attached"))
    assert row.message.text() == "None of fantasy's monitors is attached"
    assert not row.message.isHidden() and not row.message_icon.isHidden()
    row.prev_button.click()  # a new command clears it
    assert row.message.isHidden()
    _, on_reply = client.calls[-1]
    on_reply(PrevResult(playlist="fantasy", change=None))
    assert row.message.text() == "Nothing earlier in the history"
    assert row.message_icon.isHidden()  # a note, not an error
    row.next_button.click()
    _, on_reply = client.calls[-1]
    change = Change(
        "fantasy-id", "fantasy", Path("/p/fantasy/8.png"), "next", ("ZeroMOD",)
    )
    on_reply(NextResult(playlist="fantasy", change=change))
    assert row.message.isHidden()


def full_paths(tmp_path: Path) -> Overview:
    """OVERVIEW with images at full paths here (a daemon's always are)."""
    playlists = tuple(
        p.model_copy(update={"current": tmp_path / p.current.name})
        for p in OVERVIEW.playlists
        if p.current is not None
    )
    return OVERVIEW.model_copy(update={"playlists": playlists})


def test_a_right_click_on_a_row_opens_its_images_menu(
    page: HomePage, client: FakeClient, desktop: FakeDesktop, tmp_path: Path
) -> None:
    client.publish(full_paths(tmp_path))
    row = page.rows["konachan-id"]
    right_click(row, row.title.geometry().center())
    assert page.menu.isVisible()
    assert texts(page.menu.entries()) == [
        "Favourite",
        None,
        "Open in default app",
        "Show in folder",
        "Copy path",
    ]
    choose(page.menu, "Favourite")
    image = tmp_path / "123.jpg"
    # By path: the image the menu was opened on, if it rotated since.
    assert client.commands() == [MarkRequest(command="fav", image=image)]
    _, on_reply = client.calls[-1]
    on_reply(ErrorReply.make("failed", "favourites.txt is busy"))
    assert row.message.text() == "favourites.txt is busy"  # as a button's
    right_click(row, row.image.geometry().center())
    choose(page.menu, "Open in default app")
    assert row.message.isHidden()  # a new command clears it
    assert desktop.opened == [QUrl.fromLocalFile(str(image))]
    desktop.opens = False
    right_click(row, row.image.geometry().center())
    choose(page.menu, "Open in default app")
    assert row.message.text() == "Can't open 123.jpg in the default app"
    assert not row.message_icon.isHidden()


def test_a_right_click_on_a_monitor_opens_its_playlists_menu(
    qtbot: QtBot,
    page: HomePage,
    client: FakeClient,
    desktop: FakeDesktop,
    tmp_path: Path,
) -> None:
    client.publish(full_paths(tmp_path))
    view = page.monitors_view
    boxes = {str(p.monitor.id): p.box for p in view.placed()}

    def centre(monitor_id: str) -> QPoint:
        box = boxes[monitor_id]
        return QPoint(round(box.x + box.width / 2), round(box.y + box.height / 2))

    right_click(view, centre("tv"))  # on no playlist: nothing to act on
    assert not page.menu.isVisible()
    right_click(view, centre("plx"))  # konachan's
    assert page.menu.isVisible()
    desktop.error = WallpaperError("busctl is missing: install systemd")
    choose(page.menu, "Show in folder")
    row = page.rows["konachan-id"]
    qtbot.waitUntil(row.message.isVisible)  # in its row: no other place to say it
    assert desktop.shown == [tmp_path / "123.jpg"]
    assert row.message.text() == (
        "Can't show 123.jpg in its folder: busctl is missing: install systemd"
    )


def test_nothing_shown_has_no_menu(page: HomePage, client: FakeClient) -> None:
    nothing = KONACHAN.model_copy(update={"current": None})
    client.publish(Overview(playlists=(nothing,)))
    row = page.rows["konachan-id"]
    right_click(row, row.title.geometry().center())
    assert not page.menu.isVisible()
    favourite_unread = KONACHAN.model_copy(update={"favourite": None})
    client.publish(Overview(playlists=(favourite_unread,)))
    right_click(row, row.title.geometry().center())
    assert "Favourite" not in enabled(page.menu.entries())


def test_no_playlists_offers_settings(page: HomePage, client: FakeClient) -> None:
    client.publish(Overview())
    assert page.empty.isVisible()
    wanted: list[str] = []
    page.page_wanted.connect(wanted.append)
    page.add_button.click()
    assert wanted == ["settings"]
    client.publish(OVERVIEW)
    assert page.empty.isHidden()


def test_service_error_and_unreachable_daemon(
    page: HomePage, client: FakeClient
) -> None:
    client.publish(Overview(error="favourites.txt is not UTF-8 text"))
    assert page.banner.text() == "Error: favourites.txt is not UTF-8 text"
    assert not page.rows and page.empty.isHidden()
    assert not client.calls  # no status while the service is down
    client.failed.emit("could not start wallpaper_py")
    assert page.banner.text() == "Error: could not start wallpaper_py"


def test_a_reply_after_closing_is_ignored(page: HomePage, client: FakeClient) -> None:
    client.publish(OVERVIEW)
    page.rows["konachan-id"].next_button.click()
    page.shutdown()  # the window closed
    for _, on_reply in client.calls:
        on_reply(ErrorReply.make("unreachable", "gone"))  # no error
    client.publish(OVERVIEW)  # nor from a late overview


def test_rows_follow_the_settings_order_with_dividers_between(
    page: HomePage, client: FakeClient
) -> None:
    third = KONACHAN.model_copy(update={"id": "third-id", "name": "third"})
    client.publish(
        OVERVIEW.model_copy(update={"playlists": (third, *OVERVIEW.playlists)})
    )
    assert list(page.rows) == ["third-id", "konachan-id", "fantasy-id"]
    assert [r.divider() for r in page.rows.values()] == [False, True, True]
    # A playlist gone from the settings: its row goes too.
    client.publish(OVERVIEW)
    assert list(page.rows) == ["konachan-id", "fantasy-id"]
    assert [r.divider() for r in page.rows.values()] == [False, True]


def test_a_highlighted_row_gets_a_faint_fill(
    page: HomePage, client: FakeClient
) -> None:
    client.publish(OVERVIEW)
    row = page.rows["konachan-id"]
    point = (row.width() // 2, 4)  # above the text, beside the image

    def colour() -> str:
        return str(row.grab().toImage().pixelColor(*point).name())

    plain = colour()
    row.set_highlighted(True)
    assert colour() != plain
    row.set_highlighted(False)
    assert colour() == plain
