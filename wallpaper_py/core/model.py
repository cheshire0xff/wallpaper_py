"""Platform-independent data model shared by backends, core logic, CLI and GUI."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Annotated, Any, final, override

from pydantic import ConfigDict, Field, GetCoreSchemaHandler, StringConstraints
from pydantic.dataclasses import dataclass as pydantic_dataclass
from pydantic_core import CoreSchema, core_schema

# Seconds since the epoch (time.time); injected so tests control time.
Clock = Callable[[], float]


@final
@dataclass(frozen=True, eq=False)
class MonitorId:
    """
    A monitor's id, as some API spells it.

    Windows spells one id in different cases in different APIs (the
    wallpaper COM interface, DisplayConfig), so ids are equal, and hash,
    case-insensitively: plain `==`, `in` and dict keys are right. `str()`
    gives the spelling it was made from, for the backend and for display.

    In pydantic models (the settings, the protocol) it is a plain string,
    read and written.

    The one place an id is normalized: surrounding whitespace goes, so every
    reader of the settings (the daemon, the settings window) gets the same id.
    """

    text: str
    # The case-folded form: what equality goes by (also a storage key).
    # Computed once: ids are dict keys on every tick and paint.
    key: str = field(init=False)

    def __post_init__(self) -> None:
        text = self.text.strip()
        object.__setattr__(self, "text", text)
        object.__setattr__(self, "key", text.casefold())

    @override
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, MonitorId):
            return NotImplemented
        return self.key == other.key

    @override
    def __hash__(self) -> int:
        return hash(self.key)

    @override
    def __str__(self) -> str:
        return self.text

    @override
    def __repr__(self) -> str:
        return f"MonitorId({self.text!r})"

    @classmethod
    def __get_pydantic_core_schema__(
        cls, _source: Any, _handler: GetCoreSchemaHandler
    ) -> CoreSchema:
        # Strict: a number or `true` is not an id.
        from_text = core_schema.no_info_after_validator_function(
            cls, core_schema.str_schema(strict=True)
        )
        return core_schema.json_or_python_schema(
            json_schema=from_text,
            python_schema=core_schema.union_schema(
                [core_schema.is_instance_schema(cls), from_text]
            ),
            serialization=core_schema.plain_serializer_function_ser_schema(str),
        )


@dataclass(frozen=True)
class Rectangle:
    """
    A monitor's area in desktop coordinates, and its size in pixels.

    On Windows (per-monitor DPI aware) desktop coordinates are pixels. On
    Wayland they are logical: a 4K screen at 150 % spans 2560x1440 of the
    desktop but has 3840x2160 pixels, so `pixels` gives those (None: the
    same as the area).
    """

    x1: int
    y1: int
    x2: int
    y2: int
    pixels: tuple[int, int] | None = None

    @property
    def width(self) -> int:
        """In desktop coordinates."""
        return self.x2 - self.x1

    @property
    def height(self) -> int:
        """In desktop coordinates."""
        return self.y2 - self.y1

    @property
    def size(self) -> tuple[int, int]:
        """The screen's size in pixels: what a wallpaper is rendered at."""
        return self.pixels or (self.width, self.height)


class ImageMode(Enum):
    FILL = "fill"
    FIT = "fit"
    STRETCH = "stretch"


class Background(Enum):
    """
    A background worked out from the image (core.imaging): its average
    colour, its most common colour, the colour of its edges next to the
    bars, or a blurred copy of the image itself.
    """

    AVERAGE = "average"
    DOMINANT = "dominant"
    EDGES = "edges"
    BLUR = "blur"


class Overlay(Enum):
    """
    A small part of the wallpaper redrawn as printed manga (core.overlay): a
    strip along the bottom edge, two opposite corners, or one larger corner.
    """

    NONE = "none"
    EDGE = "edge"
    CORNERS = "corners"
    CORNER = "corner"


# A fixed background colour, as `#rrggbb` (lower case, as QColor.name()).
Colour = Annotated[str, StringConstraints(strict=True, pattern=r"^#[0-9a-f]{6}$")]
BLACK = "#000000"

# A number from a client, strictly: never `true` or "0.5", nor inf / nan.
Number = Annotated[float, Field(strict=True, allow_inf_nan=False)]

# The `blur` background: the radius, as a part of the screen's longer side
# (in screen pixels, so a preview has the same blur, smaller), and how much
# darker the blurred bars are (0: not at all), so the sharp image stands out.
# Their ranges are checked in core.settings.check_settings.
DEFAULT_BLUR = 0.005
MIN_BLUR, MAX_BLUR = 0.001, 0.02
DEFAULT_DARKEN = 0.25
MAX_DARKEN = 0.8


@pydantic_dataclass(frozen=True, config=ConfigDict(extra="forbid"))
class Look:
    """
    How an image looks on one screen: everything the renderer needs besides
    the image and the sizes (core.imaging.render). Per monitor; more fields
    (later a crop anchor) join here.

    `background` fills the bars of Fit, and is kept (unused) in the other
    modes, so going back to Fit brings it back; so are `blur` and `darken`
    (the `blur` background's) with any other background. `overlay` goes on
    top of the finished image, in every mode.

    A pydantic dataclass: stored with the monitor's settings (as JSON, so a
    new field with a default loads from rows stored before it) and sent on
    the socket (the overview, the settings), read strictly.
    """

    mode: ImageMode = ImageMode.FILL
    background: Background | Colour = BLACK
    blur: Number = DEFAULT_BLUR
    darken: Number = DEFAULT_DARKEN
    overlay: Overlay = Overlay.NONE


@dataclass(frozen=True)
class Monitor:
    """
    One physical monitor.

    `id` is the only stable identity: it survives the monitor being switched
    off and on, while index and position do not (on Windows, switching the
    monitor off re-indexes and moves the remaining ones).
    `rect` is None while the monitor is known but detached.
    """

    id: MonitorId
    name: str
    rect: Rectangle | None
    wallpaper: Path | None = None

    @property
    def attached(self) -> bool:
        return self.rect is not None


class AppError(Exception):
    """
    An expected failure, with a message for the user. Catch it only where
    any of them ends what runs (the CLI, opening the service); elsewhere
    catch one of the two kinds:

    - WallpaperError: one operation failed; the rest goes on.
    - ConfigError: a file the settings name can't be used; whatever runs
      on it stops (the service, until the file can be read again).
    """


class ConfigError(AppError):
    """
    A list file the settings name can't be used. Not a
    WallpaperError: `except WallpaperError` (one operation failed, carry on)
    lets it through, to stop the service.
    """


class WallpaperError(AppError):
    """One operation failed (backends and core); the rest goes on."""


class MonitorNotAttachedError(WallpaperError):
    """The target monitor is unknown or currently detached; nothing was set."""


class UnsupportedPlatformError(WallpaperError):
    """No backend exists for the current desktop environment."""


class ImageLoadError(WallpaperError):
    """The image file is missing, unreadable or not an image."""
