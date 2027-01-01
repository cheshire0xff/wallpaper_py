"""
Home, the main window's first page: the monitors to scale on a panel, then
one row per playlist with its current wallpaper (docs/design/README.md,
"The look").

Everything it shows comes from the daemon through `Client`: it redraws from
`overview_changed` (never polls), and after each new overview asks once
for `status` for the schedule (order, interval, time left), which it counts
down locally until the next overview. Buttons send the playlist commands;
their toggles (favourite, hold) show the daemon's state from the overview,
never the click. A command's error shows in its row, not as a dialog. A
right-click on a row or on a monitor opens the menu of the playlist's
current image (`image_menu.current_menu`), as it was when the menu opened;
why an entry didn't work shows in the row, as a button's error does.
Pointing at a row (or at a monitor) highlights the playlist in both: a
faint fill on the row, an accent outline on its monitors. Without
playlists, it says so, with a button to Settings (`page_wanted`). The
switched-off monitors the settings don't mention are left out of the
drawing (`arrangement.unused`): nothing rotates there, and they are set up
or forgotten in Settings (its *Show unused*).

Image details (dimensions, file size), thumbnails and the small copies the
monitor previews are rendered from are read from the files by
`ThumbnailLoader`, off the main thread (the window's, shared with Settings).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import cast, override

from PySide6.QtCore import QEvent, QPoint, QRectF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import (
    QContextMenuEvent,
    QEnterEvent,
    QPainter,
    QPaintEvent,
    QPalette,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...core.settings import PlaylistId
from ...protocol import (
    ErrorReply,
    MarkRequest,
    Overview,
    PlaylistDetails,
    PlaylistView,
    PrevResult,
    RemoveResult,
    Reply,
    StatusRequest,
    StatusResult,
    TargetCommand,
    target_request,
)
from ...texts import format_size, members, not_rotating, rounded_duration
from ..client import Client, OneAtATime, ReplyTo
from . import theme
from .header import PageHeader
from .arrangement import MonitorsView, unused, without
from .image_menu import ImageAction, ImageActions, current_menu
from .popups import PopupMenu
from .thumbnails import ROW_THUMBNAIL, ImageInfo, Thumbnail, ThumbnailLoader

COUNTDOWN_MS = 1000


Clock = Callable[[], float]


# -- text ------------------------------------------------------------------------


def counting(view: PlaylistView, paused: str | None) -> bool:
    """Whether its time left runs down right now (as the daemon counts it)."""
    return not view.manual and not view.held and view.attached and paused is None


def schedule_text(
    view: PlaylistView, details: PlaylistDetails | None, left: float | None
) -> str | None:
    """
    "shuffle, every 30m · next in 12m"; "… · 12m left once resumed"
    (held); "shuffle · manual". `left`: seconds of active time left.
    """
    if details is None:
        return None
    order = details.order.value
    if view.manual or details.interval is None:
        return f"{order} · manual"
    text = f"{order}, every {rounded_duration(details.interval)}"
    if left is None:
        return text
    remaining = rounded_duration(max(left, 0.0))
    if view.held:
        return f"{text} · {remaining} left once resumed"
    if not view.attached:
        return f"{text} · {remaining} left once a monitor is on"
    return f"{text} · next in {remaining}"


def details_text(
    view: PlaylistView,
    details: PlaylistDetails | None,
    thumbnail: Thumbnail | None,
    left: float | None,
) -> str:
    """The row's details line: dimensions · file size · order, interval · next."""
    parts: list[str] = []
    if view.current is not None and thumbnail is not None:
        info: ImageInfo | None = thumbnail.info
        if info is not None:
            parts += [f"{info.width}×{info.height}", format_size(info.file_size)]
        else:
            parts.append(f"can't read: {thumbnail.error or 'unknown error'}")
    if (schedule := schedule_text(view, details, left)) is not None:
        parts.append(schedule)
    return " · ".join(parts)


# -- a row ------------------------------------------------------------------------


class ElidedLabel(QLabel):
    """One line, cut with "…" when narrower than its text (full text in the tooltip)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    @override
    def paintEvent(self, event: QPaintEvent) -> None:  # pylint: disable=invalid-name
        del event
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        rect = self.contentsRect()
        text = self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideMiddle, rect.width()
        )
        flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        painter.drawText(rect, flags, text)
        painter.end()


class PlaylistRow(QWidget):
    """
    One playlist: thumbnail; name, monitors, chip; file name; details; then
    the borderless buttons previous, next | favourite, remove, hold.
    `requested` asks the page to send a command, `menu_requested` to open
    the menu; the row holds no client.
    """

    # pylint: disable=too-many-instance-attributes

    requested = Signal(str, str)  # playlist id, command
    menu_requested = Signal(object, QPoint)  # playlist id, where (global)
    # This playlist's id when the pointer enters, None on leave.
    hovered = Signal(object)

    def __init__(self, view: PlaylistView, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._view = view
        self._highlighted = False
        self._divider = False  # a line above (every row but the first)
        self._details: PlaylistDetails | None = None
        self._thumbnail: Thumbnail | None = None
        self._left: float | None = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self.image = theme.ImageView(parent=self)
        self.image.setFixedSize(ROW_THUMBNAIL)
        self.title = QLabel(self)
        self.title.setFont(theme.scaled_font(self.title.font(), 1.15, bold=True))
        self.link = QLabel(self)
        self.link.setToolTip("Mirrored group: the same image on every monitor")
        self.monitors = ElidedLabel(self)
        self.monitors.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred
        )
        self.monitors.setMinimumWidth(theme.space(5))
        self.monitors.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        self.chip = theme.Chip(self)
        self.file = ElidedLabel(self)
        self.file.setFont(theme.scaled_font(self.file.font(), theme.CONTROL_TEXT))
        self.details = theme.muted("", self, wrap=True)
        self.message_icon = QLabel(self)
        self.message = QLabel(self)
        self.message.setWordWrap(True)
        self.message.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self.prev_button = theme.IconButton("skip-back", "Previous", self)
        self.next_button = theme.IconButton("skip-forward", "Next", self)
        self.fav_button = theme.IconButton("star", "Favourite", self)
        self.remove_button = theme.IconButton(
            "trash-2", "Remove (list for removal and move on)", self
        )
        self.hold_button = theme.IconButton("pin", "Hold", self)
        self.prev_button.clicked.connect(self._prev)
        self.next_button.clicked.connect(self._next)
        self.fav_button.clicked.connect(self._fav)
        self.remove_button.clicked.connect(self._remove)
        self.hold_button.clicked.connect(self._hold)

        self._build()
        self._tint()
        self.show_view(view)
        self.show_message(None)

    def _build(self) -> None:
        heading = QHBoxLayout()
        heading.setSpacing(theme.space())
        heading.addWidget(self.title)
        heading.addWidget(self.link)
        heading.addWidget(self.monitors)
        heading.addWidget(self.chip)
        heading.addStretch(1)

        message = QHBoxLayout()
        message.setSpacing(theme.space())
        message.addWidget(self.message_icon, 0, Qt.AlignmentFlag.AlignTop)
        message.addWidget(self.message, 1)

        text = QVBoxLayout()
        text.setSpacing(theme.space(0.5))
        text.addStretch(1)
        text.addLayout(heading)
        text.addWidget(self.file)
        text.addWidget(self.details)
        text.addLayout(message)
        text.addStretch(1)

        buttons = QHBoxLayout()
        buttons.setSpacing(theme.space(0.5))
        buttons.addWidget(self.prev_button)
        buttons.addWidget(self.next_button)
        separator = QWidget(self)
        separator.setFixedSize(theme.space(1.5) + 1, 20)
        separator_layout = QHBoxLayout(separator)
        separator_layout.setContentsMargins(theme.space(0.75), 0, theme.space(0.75), 0)
        separator_layout.addWidget(theme.Divider(separator, Qt.Orientation.Vertical))
        buttons.addWidget(separator)
        buttons.addWidget(self.fav_button)
        buttons.addWidget(self.remove_button)
        buttons.addWidget(self.hold_button)

        layout = QHBoxLayout(self)
        vertical = theme.space(1.75)
        layout.setContentsMargins(0, vertical + 1, theme.space(), vertical)
        layout.setSpacing(theme.space(2.5))
        layout.addWidget(self.image, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(text, 1)
        layout.addLayout(buttons)

    # -- state -------------------------------------------------------------------

    @property
    def playlist_id(self) -> PlaylistId:
        return self._view.id

    def view(self) -> PlaylistView:
        return self._view

    def show_view(self, view: PlaylistView) -> None:
        """Draw the playlist as the overview has it (toggles included)."""
        if view.current != self._view.current:
            self._thumbnail = None
        self._view = view
        self.title.setText(view.name)
        self.monitors.setText(members(view))
        self.monitors.setToolTip(members(view))
        self.link.setVisible(len(view.monitors) > 1)  # a mirrored group
        chip = not_rotating(view)  # "manual", "held"
        self.chip.setText(chip.capitalize() if chip else "")
        self.chip.setVisible(chip is not None)
        current = view.current
        self.file.setText(current.name if current else "Nothing shown yet")
        self.file.setToolTip(str(current) if current else "")
        shown = current is not None
        # favourite None: favourites.txt can't be read yet (not known).
        self.fav_button.setEnabled(shown and view.favourite is not None)
        self.remove_button.setEnabled(shown)
        self.fav_button.set_on(bool(view.favourite))
        self.fav_button.set_label(
            "Remove from favourites" if view.favourite else "Favourite"
        )
        self.hold_button.setVisible(not view.manual)
        self.hold_button.set_on(view.held)
        self.hold_button.set_label(
            "Resume (rotate again)" if view.held else "Hold (stop rotating)"
        )
        self.image.setAccessibleName(
            f"{view.name}: {current.name}" if current else f"{view.name}: no image"
        )
        self._show_image()
        self._show_details()

    def set_details(self, details: PlaylistDetails | None, left: float | None) -> None:
        """The schedule from `status`; `left`: seconds of active time left now."""
        self._details = details
        self._left = left
        self._show_details()

    def set_thumbnail(self, thumbnail: Thumbnail | None) -> None:
        self._thumbnail = thumbnail
        self._show_image()
        self._show_details()

    def thumbnail(self) -> Thumbnail | None:
        return self._thumbnail

    def show_message(self, text: str | None, error: bool = False) -> None:
        """A note under the details (e.g. a command's error); None hides it."""
        self.message.setText(text or "")
        self.message.setVisible(bool(text))
        self.message_icon.setVisible(bool(text) and error)

    def set_divider(self, divider: bool) -> None:
        """A thin line above this row (every row but the first)."""
        if divider != self._divider:
            self._divider = divider
            self.update()

    def divider(self) -> bool:
        return self._divider

    def _show_image(self) -> None:
        if self._view.current is None:
            self.image.set_pixmap(None, "Nothing shown yet")
        elif self._thumbnail is None:
            self.image.set_pixmap(None, "Loading…")
        elif self._thumbnail.pixmap is None:
            self.image.set_pixmap(None, "Can't show this image")
        else:
            self.image.set_pixmap(self._thumbnail.pixmap)

    def _show_details(self) -> None:
        text = details_text(self._view, self._details, self._thumbnail, self._left)
        self.details.setText(text)
        self.details.setVisible(bool(text))

    def _tint(self) -> None:
        """The small icons in the text (buttons do their own)."""
        ratio = self.devicePixelRatioF()
        muted = self.palette().color(QPalette.ColorRole.PlaceholderText)
        text = self.palette().color(QPalette.ColorRole.WindowText)
        self.link.setPixmap(theme.tinted_pixmap("link", muted, 14, ratio))
        self.message_icon.setPixmap(
            theme.tinted_pixmap("circle-alert", text, 16, ratio)
        )

    # -- painting ----------------------------------------------------------------

    def set_highlighted(self, highlighted: bool) -> None:
        """A faint fill while this playlist is pointed at (here or a monitor)."""
        if highlighted != self._highlighted:
            self._highlighted = highlighted
            self.update()

    def highlighted(self) -> bool:
        return self._highlighted

    @override
    def enterEvent(self, event: QEnterEvent) -> None:  # pylint: disable=invalid-name
        super().enterEvent(event)
        self.hovered.emit(self._view.id)

    @override
    def leaveEvent(self, event: QEvent) -> None:  # pylint: disable=invalid-name
        super().leaveEvent(event)
        self.hovered.emit(None)

    @override
    def paintEvent(self, event: QPaintEvent) -> None:  # pylint: disable=invalid-name
        del event
        tones = theme.tones()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._divider:
            painter.fillRect(QRectF(0, 0, self.width(), 1), tones.line)
        if self._highlighted:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(tones.hover)
            rect = QRectF(self.rect()).adjusted(0, 1 if self._divider else 0, 0, 0)
            painter.drawRoundedRect(rect, theme.RADIUS, theme.RADIUS)
        painter.end()

    @override
    def changeEvent(self, event: QEvent) -> None:  # pylint: disable=invalid-name
        super().changeEvent(event)
        if theme.palette_changed(event):
            self._tint()

    @override
    def contextMenuEvent(  # pylint: disable=invalid-name
        self, event: QContextMenuEvent
    ) -> None:
        self.menu_requested.emit(self._view.id, event.globalPos())

    # -- buttons -----------------------------------------------------------------

    def _send(self, command: TargetCommand) -> None:
        self.requested.emit(self._view.id, command)

    @Slot()
    def _prev(self) -> None:
        self._send("prev")

    @Slot()
    def _next(self) -> None:
        self._send("next")

    @Slot()
    def _fav(self) -> None:
        # The overview's state decides, not the button's.
        self._send("unfav" if self._view.favourite else "fav")

    @Slot()
    def _remove(self) -> None:
        self._send("remove")

    @Slot()
    def _hold(self) -> None:
        self._send("resume" if self._view.held else "hold")


# -- the page ---------------------------------------------------------------------


class HomePage(QWidget):
    """See the module docstring. `page_wanted`: a page to switch to."""

    # pylint: disable=too-many-instance-attributes

    page_wanted = Signal(str)  # PageName

    def __init__(
        self,
        client: Client,
        loader: ThumbnailLoader,
        clock: Clock = time.monotonic,
        parent: QWidget | None = None,
        *,
        image_actions: ImageActions | None = None,
    ) -> None:
        super().__init__(parent)
        self._client = client
        self._clock = clock
        self._overview: Overview | None = None
        self._details: dict[PlaylistId, PlaylistDetails] = {}
        self._details_at = 0.0
        self._status_asks = OneAtATime()
        self._closed = False
        self.rows: dict[PlaylistId, PlaylistRow] = {}

        self.loader = loader  # the window's, shared with Settings; it closes it
        self.loader.loaded.connect(self._thumbnail_loaded)

        self.banner = theme.Banner(self)
        self.monitors_heading = theme.heading("Monitors", self)
        self.monitors_view = MonitorsView(self)
        self.monitors_view.set_heights(220, 360, 0.3)
        self.monitors_view.hovered.connect(self._hover)
        self.monitors_view.menu_requested.connect(self._open_menu)
        self.image_actions = (
            image_actions if image_actions is not None else ImageActions(parent=self)
        )
        self.image_actions.failed.connect(self._action_failed)
        self.menu = PopupMenu("Image", self)
        self.menu.chosen.connect(self._menu_chosen)
        self._menu_on: PlaylistView | None = None  # as it was when it opened
        self.empty = QWidget(self)
        self.add_button = theme.TextButton("Add one in Settings", self.empty)
        self.add_button.clicked.connect(self._open_settings)
        self._rows_box = QVBoxLayout()
        self._rows_box.setSpacing(0)
        self._build()

        self._countdown = QTimer(self)
        self._countdown.setInterval(COUNTDOWN_MS)
        self._countdown.timeout.connect(self.refresh_schedule)

        client.overview_changed.connect(self.show_overview)
        client.failed.connect(self.show_error)
        if client.overview is not None:
            self.show_overview(client.overview)
        else:
            self.banner.set_message("Connecting to wallpaper_py…")

    def _build(self) -> None:
        panel = theme.Panel(self)
        header = QHBoxLayout()
        header.setSpacing(theme.space(1.5))
        header.addWidget(self.monitors_heading, 1)
        header.addWidget(theme.muted("Hover a playlist to see its monitors", panel))
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(
            theme.space(2.5), theme.space(1.75), theme.space(2.5), theme.space()
        )
        panel_layout.setSpacing(theme.space(1.5))
        panel_layout.addLayout(header)
        panel_layout.addWidget(theme.Divider(panel, on_panel=True))
        panel_layout.addWidget(self.monitors_view)

        content = QWidget(self)
        layout = theme.page_layout(
            content, top=theme.space(2.5), bottom=theme.PAGE_MARGIN
        )
        layout.addWidget(self.banner)
        layout.addWidget(panel)
        layout.addSpacing(theme.space())
        playlists = theme.heading("Playlists", content)
        layout.addWidget(playlists)
        empty = QHBoxLayout(self.empty)
        empty.setContentsMargins(0, 0, 0, 0)
        empty.setSpacing(theme.space())
        empty.addWidget(theme.muted("No playlists yet.", self.empty))
        empty.addWidget(self.add_button)
        empty.addStretch(1)
        layout.addWidget(self.empty)
        layout.addLayout(self._rows_box)
        layout.addStretch(1)
        layout.setSpacing(theme.space(2))

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidget(content)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(PageHeader("Home", self))
        outer.addWidget(self._scroll)

    # -- from the daemon ------------------------------------------------------------

    @Slot(object)
    def show_overview(self, overview: Overview) -> None:
        if self._closed:
            return
        self._overview = overview
        self.banner.set_message(f"Error: {overview.error}" if overview.error else None)
        self._show_monitors(overview)
        self._update_rows(overview)
        current = [p.current for p in overview.playlists if p.current is not None]
        self.loader.want(current)
        for path in current:  # the cached ones now; the others once loaded
            self._give_thumbnail(path)
        self._refresh_details()
        self._ask_status()

    def _show_monitors(self, overview: Overview) -> None:
        """The drawing and its heading, without the unused monitors."""
        shown = without(overview, unused(overview))
        self.monitors_heading.setText(f"Monitors ({len(shown.monitors)})")
        self.monitors_view.show_overview(shown)

    @Slot(str)
    def show_error(self, message: str) -> None:
        self.banner.set_message(f"Error: {message}")

    def replied(self, playlist: PlaylistId, reply: Reply) -> None:
        """A playlist command's reply (`playlist`: its id)."""
        if self._closed:
            return
        row = self.rows.get(playlist)
        if row is None:
            return
        if isinstance(reply, ErrorReply):
            row.show_message(reply.error.message, error=True)
        elif isinstance(reply, PrevResult) and reply.change is None:
            row.show_message("Nothing earlier in the history")
        elif isinstance(reply, RemoveResult) and reply.change is None:
            row.show_message(
                f"{reply.image.name} is listed for removal; the playlist "
                "moves on once a monitor is on"
            )
        else:
            row.show_message(None)

    def shutdown(self) -> None:
        """The window closes: stop counting (the window closes the loader)."""
        self._closed = True
        self._countdown.stop()
        self.image_actions.close()

    # -- rows --------------------------------------------------------------------

    def _update_rows(self, overview: Overview) -> None:
        ids = [p.id for p in overview.playlists]
        for gone_id in [i for i in self.rows if i not in ids]:
            gone = self.rows.pop(gone_id)
            self._rows_box.removeWidget(gone)
            gone.hide()
            gone.deleteLater()
        for view in overview.playlists:
            row = self.rows.get(view.id)
            if row is None:
                new = PlaylistRow(view, self)
                new.requested.connect(self._send)
                new.menu_requested.connect(self._open_menu)
                new.hovered.connect(self._hover)
                self.rows[view.id] = new
            else:
                row.show_view(view)
        # In the overview's (the settings') order.
        self.rows = {playlist_id: self.rows[playlist_id] for playlist_id in ids}
        for index, row in enumerate(self.rows.values()):
            self._rows_box.removeWidget(row)
            self._rows_box.insertWidget(index, row)
            row.set_divider(index > 0)
        self.empty.setVisible(not ids and not overview.error)

    @Slot()
    def _open_settings(self) -> None:
        self.page_wanted.emit("settings")

    @Slot(object)
    def _hover(self, playlist: PlaylistId | None) -> None:
        """A row or a monitor is pointed at: highlight its playlist in both."""
        self.monitors_view.set_highlight(playlist)
        for playlist_id, row in self.rows.items():
            row.set_highlighted(playlist_id == playlist)

    @Slot(str, str)
    def _send(self, playlist: PlaylistId, command: str) -> None:
        row = self.rows.get(playlist)
        if row is not None:
            row.show_message(None)
        request = target_request(cast(TargetCommand, command), playlist)
        self._client.run(request, ReplyTo(self, HomePage.replied, playlist))

    # -- the menu ----------------------------------------------------------------

    @Slot(object, QPoint)
    def _open_menu(self, playlist: PlaylistId, where: QPoint) -> None:
        """A row or a monitor's playlist: the menu of its current image."""
        row = self.rows.get(playlist)
        if row is not None:
            self._menu_on = row.view()
            self.menu.open_at(where, current_menu(row.view()))

    @Slot(object)
    def _menu_chosen(self, item: object) -> None:
        view = self._menu_on
        row = None if view is None else self.rows.get(view.id)
        if view is None or row is None or view.current is None:
            return  # the playlist is gone since
        row.show_message(None)
        match item:
            case MarkRequest():  # by path: the image it was opened on
                self._client.run(item, ReplyTo(self, HomePage.replied, view.id))
            case ImageAction():
                self.image_actions.do(item, view.current, view.id)

    @Slot(object, str)
    def _action_failed(self, playlist: object, why: str) -> None:
        row = self.rows.get(cast(PlaylistId, playlist))
        if row is not None:
            row.show_message(why[:1].upper() + why[1:], error=True)

    # -- thumbnails --------------------------------------------------------------

    @Slot(object)
    def _thumbnail_loaded(self, path: Path) -> None:
        self._give_thumbnail(path)

    def _give_thumbnail(self, path: Path) -> None:
        thumbnail = self.loader.get(path)
        if thumbnail is None:
            return
        for row in self.rows.values():
            if row.view().current == path:  # only where it is still current
                row.set_thumbnail(thumbnail)
        self.monitors_view.set_image(path, thumbnail.small)

    # -- the schedule (status) ---------------------------------------------------

    def _ask_status(self) -> None:
        """One status request at a time; asked again if more came meanwhile."""
        if self._overview is None or self._overview.error:
            return
        if self._status_asks.ask():
            self._client.run(StatusRequest(), ReplyTo(self, HomePage.status_replied))

    def status_replied(self, reply: Reply) -> None:
        if self._closed:
            return
        if self._status_asks.done():  # the overview changed meanwhile
            self._ask_status()
        if isinstance(reply, StatusResult):
            self._details = {p.id: p for p in reply.playlists}
            self._details_at = self._clock()
            self._refresh_details()
        elif isinstance(reply, ErrorReply) and reply.error.kind == "unreachable":
            self.show_error(reply.error.message)

    def _left(self, view: PlaylistView) -> float | None:
        details = self._details.get(view.id)
        if details is None or details.next_in_seconds is None:
            return None
        left = details.next_in_seconds
        paused = self._overview.paused if self._overview else None
        if counting(view, paused):
            left -= self._clock() - self._details_at
        return left

    def _refresh_details(self) -> None:
        paused = self._overview.paused if self._overview else None
        any_counting = False
        for row in self.rows.values():
            view = row.view()
            row.set_details(self._details.get(view.id), self._left(view))
            any_counting |= counting(view, paused) and view.id in self._details
        if any_counting and not self._countdown.isActive():
            self._countdown.start()
        elif not any_counting:
            self._countdown.stop()

    @Slot()
    def refresh_schedule(self) -> None:
        """Redraw the time left (the countdown timer calls it every second)."""
        self._refresh_details()
