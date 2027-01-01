"""
Lists in a popup window of their own, in the drop-down's tones (why not
Qt's: controls.py, `FieldCombo`): `PopupList`, what they share, and
`PopupMenu`, a right-click's menu (a `QMenu` is drawn by the style too):
entries and separators, a disabled entry greyed, the default one (what a
click does anyway) in bold. The drop-down's open list is controls.py's.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import override

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
)
from PySide6.QtWidgets import QApplication, QWidget

from . import theme

ITEM_HEIGHT = 32  # an entry
ITEM_GAP = 2
POPUP_PADDING = 4
ENTRY_PADDING = 12  # an entry's text from its sides, as a segment's label
SEPARATOR_HEIGHT = 9  # a menu's separator: its line in the middle
SEPARATOR_INK = 0.12  # the line: the text's share in it, on the menu's tone
MENU_WIDTH = 200  # a menu at least
MENU_END = 32  # px after a menu's widest entry, as native menus leave


class PopupList(QWidget):
    """
    A list in a popup window of its own, in the drop-down's tones: the
    entry under the pointer (or picked with the arrow keys, which pass over
    what can't be chosen) has the hover tone; a click, Enter or Space
    chooses one; Escape or a click elsewhere closes it. Every entry shows
    (the lists are short). A subclass says what its rows are and paints
    each one's mark and text.

    A release with no press in the list, where the pointer was when it
    opened, chooses nothing: it ends the click that opened it (a menu opens
    on the right button's press on Linux, so its release would choose the
    entry under the pointer). Pressing elsewhere and dragging onto an entry
    still chooses it, as in a native list.
    """

    def __init__(self, parent: QWidget) -> None:
        flags = Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
        super().__init__(parent, flags)
        self.pointed = -1
        self._pressed = False  # a press in the list since it opened
        self._opened_at = QPoint()  # the pointer then (global)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    # -- what a list says about its rows -------------------------------------------

    def _row_count(self) -> int:
        raise NotImplementedError

    def _row_height(self, row: int) -> int:
        del row
        return ITEM_HEIGHT

    def _choosable(self, row: int) -> bool:
        del row
        return True

    def _choose_row(self, row: int) -> None:
        """`row` was chosen; the list has closed."""
        raise NotImplementedError

    def _paint_row(self, painter: QPainter, row: int, rect: QRectF) -> None:
        """A row's mark and text, over its hover tone."""
        raise NotImplementedError

    def _pressed_outside(self, point: QPoint) -> None:
        """A press at `point` (global), outside: the list closes after this."""
        del point

    # -- geometry and choosing -----------------------------------------------------

    def list_height(self) -> int:
        rows = self._row_count()
        heights = sum(self._row_height(row) for row in range(rows))
        return 2 * POPUP_PADDING + heights + max(rows - 1, 0) * ITEM_GAP

    def entry_rect(self, row: int) -> QRectF:
        top = POPUP_PADDING + sum(self._row_height(r) + ITEM_GAP for r in range(row))
        width = self.width() - 2 * POPUP_PADDING
        return QRectF(POPUP_PADDING, top, width, self._row_height(row))

    def entry_at(self, point: QPointF) -> int:
        """The entry at `point`; -1: none."""
        return next(
            (
                row
                for row in range(self._row_count())
                if self.entry_rect(row).contains(point)
            ),
            -1,
        )

    def choose(self, row: int) -> None:
        """Close; then `row` is chosen, if it can be."""
        self.close()
        if 0 <= row < self._row_count() and self._choosable(row):
            self._choose_row(row)

    def _open(self, geometry: QRect, pointed: int) -> None:
        self.setGeometry(geometry)
        self.pointed = pointed
        self._pressed = False
        self._opened_at = QCursor.pos()
        self.show()
        self.setFocus(Qt.FocusReason.PopupFocusReason)

    def _point(self, row: int) -> None:
        if row >= 0 and not self._choosable(row):
            row = -1
        if row != self.pointed:
            self.pointed = row
            self.update()

    def _next(self, start: int, step: int) -> int:
        """The first choosable row after `start`, going by `step`; else `start`."""
        row = start + step
        while 0 <= row < self._row_count():
            if self._choosable(row):
                return row
            row += step
        return start

    # -- the pointer and the keys --------------------------------------------------

    @override
    def mouseMoveEvent(  # pylint: disable=invalid-name
        self, event: QMouseEvent
    ) -> None:
        self._point(self.entry_at(event.position()))

    @override
    def mousePressEvent(  # pylint: disable=invalid-name
        self, event: QMouseEvent
    ) -> None:
        if self.rect().contains(event.position().toPoint()):
            self._pressed = True
            event.accept()
            return
        self._pressed_outside(event.globalPosition().toPoint())
        self.close()

    @override
    def mouseReleaseEvent(  # pylint: disable=invalid-name
        self, event: QMouseEvent
    ) -> None:
        moved = event.globalPosition().toPoint() - self._opened_at
        if not self._pressed and moved.manhattanLength() < (
            QApplication.startDragDistance()
        ):
            return  # the end of the click that opened it
        row = self.entry_at(event.position())
        if row >= 0 and self._choosable(row):
            self.choose(row)

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:  # pylint: disable=invalid-name
        key, rows, pointed = event.key(), self._row_count(), self.pointed
        first, last = self._next(-1, 1), self._next(rows, -1)
        moves = {
            Qt.Key.Key_Up: last if pointed < 0 else self._next(pointed, -1),
            Qt.Key.Key_Down: self._next(pointed, 1),
            Qt.Key.Key_Home: first,
            Qt.Key.Key_PageUp: first,
            Qt.Key.Key_End: last,
            Qt.Key.Key_PageDown: last,
        }
        alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        if key in moves and not alt:
            self._point(moves[Qt.Key(key)])
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.choose(self.pointed)
        elif key in (Qt.Key.Key_Escape, Qt.Key.Key_F4, Qt.Key.Key_Tab) or alt:
            self.close()
        event.accept()

    @override
    def paintEvent(self, event: QPaintEvent) -> None:  # pylint: disable=invalid-name
        del event
        tones = theme.tones()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(tones.line)
        painter.setBrush(tones.popup)
        outline = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.drawRoundedRect(outline, theme.RADIUS, theme.RADIUS)
        radius = theme.RADIUS_SMALL
        for row in range(self._row_count()):
            rect = self.entry_rect(row)
            if row == self.pointed:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(tones.hover)
                painter.drawRoundedRect(rect, radius, radius)
            self._paint_row(painter, row, rect)
        painter.end()


def paint_entry_text(
    painter: QPainter, rect: QRectF, text: str, font: QFont, colour: QColor
) -> None:
    """An entry's text, at its left, cut with "…" if it is too long."""
    painter.setFont(font)
    painter.setPen(colour)
    area = rect.adjusted(ENTRY_PADDING, 0, -ENTRY_PADDING, 0)
    elided = QFontMetrics(font).elidedText(
        text, Qt.TextElideMode.ElideRight, round(area.width())
    )
    flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
    # Not clipped: a last letter (an f) may reach a little past its width.
    painter.drawText(area, int(flags) | int(Qt.TextFlag.TextDontClip), elided)


@dataclass(frozen=True)
class MenuEntry:
    """An entry of a `PopupMenu`: its text, and what choosing it gives back."""

    text: str
    data: object = None
    enabled: bool = True
    default: bool = False  # in bold: what a click on the thing does anyway


# A menu's entries; None is a separator between two groups.
MenuEntries = Sequence[MenuEntry | None]


class PopupMenu(PopupList):
    """
    See the module docstring. `open_at` shows the entries with the menu's
    top left at the pointer (to its left, or above it, where the screen ends
    first); choosing an entry closes the menu, then `chosen` gives back its
    data. Its text is a control's, as the drop-downs in the toolbars.
    """

    chosen = Signal(object)  # the chosen entry's data

    def __init__(self, name: str, parent: QWidget) -> None:
        super().__init__(parent)
        self._entries: list[MenuEntry | None] = []
        self.setAccessibleName(name)
        self.setFont(theme.scaled_font(parent.font(), theme.CONTROL_TEXT))

    def entries(self) -> list[MenuEntry | None]:
        return list(self._entries)

    def open_at(self, point: QPoint, entries: MenuEntries) -> None:
        """Show `entries` at `point` (global); none to show: nothing."""
        if not any(entry is not None for entry in entries):
            return
        self._entries = list(entries)
        screen = QGuiApplication.screenAt(point) or self.screen()
        room = screen.availableGeometry()
        # No wider than the screen: a long entry is cut with "…".
        size = QSize(min(self._width(), room.width()), self.list_height())
        x, y = point.x(), point.y()
        if x + size.width() > room.right() + 1:
            x = max(room.left(), x - size.width())
        if y + size.height() > room.bottom() + 1:
            y = max(room.top(), y - size.height())
        self._open(QRect(QPoint(x, y), size), -1)

    def _font_of(self, entry: MenuEntry) -> QFont:
        if entry.default:
            return theme.scaled_font(self.font(), 1.0, bold=True)
        return QFont(self.font())

    def _width(self) -> int:
        widest = max(
            (
                QFontMetrics(self._font_of(entry)).horizontalAdvance(entry.text)
                for entry in self._entries
                if entry is not None
            ),
            default=0,
        )
        padding = 2 * (POPUP_PADDING + ENTRY_PADDING)
        return max(MENU_WIDTH, widest + padding + MENU_END)

    @override
    def _row_count(self) -> int:
        return len(self._entries)

    @override
    def _row_height(self, row: int) -> int:
        return ITEM_HEIGHT if self._entries[row] is not None else SEPARATOR_HEIGHT

    @override
    def _choosable(self, row: int) -> bool:
        entry = self._entries[row]
        return entry is not None and entry.enabled

    @override
    def _choose_row(self, row: int) -> None:
        entry = self._entries[row]
        assert entry is not None
        self.chosen.emit(entry.data)

    @override
    def _paint_row(self, painter: QPainter, row: int, rect: QRectF) -> None:
        tones = theme.tones()
        entry = self._entries[row]
        if entry is None:  # a separator: a line across, in the middle
            line = QRectF(rect.left(), round(rect.center().y()), rect.width(), 1)
            painter.fillRect(line, theme.mix(tones.popup, tones.text, SEPARATOR_INK))
            return
        ink = tones.text if entry.enabled else tones.disabled
        paint_entry_text(painter, rect, entry.text, self._font_of(entry), ink)
