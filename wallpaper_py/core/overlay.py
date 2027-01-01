"""
The manga overlays (`Look.overlay`): a small part of a rendered wallpaper,
at an edge or in the corners, redrawn as printed manga (solid ink, halftone
dots, bare paper and one spot colour) behind a slanted ink and paper line.

`draw` works on the finished render (core.imaging.render), with nothing to
set per image. The image itself decides:

- its black, white and strongest colour (`_tones`, `_spot`);
- the side: away from its subject, which is where most detail and skin
  is (`_subject`). A guess, and a wrong one does little harm: the parts
  are small and where faces hardly ever are;
- for Edge, the bottom, or the top when the bottom is all black or white
  and the top is free (`_goes_on_top`).

Sizes are parts of the screen's shorter side, so a preview has the same
overlay, smaller. Its dots would be too small to draw: it shows the grey they
make from afar.
"""

from __future__ import annotations

import colorsys
import math
from collections.abc import Sequence
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .model import Overlay

RGB = tuple[int, int, int]
Point = tuple[float, float]
Box = tuple[int, int, int, int]

INK: RGB = (18, 18, 20)
PAPER: RGB = (246, 244, 238)

# Lengths below are in pixels of a screen this high (its shorter side).
UNIT = 1440
# The line along the inked part, from it outwards.
LINE = ((5, INK), (10, PAPER), (5, INK))
MARGIN = 45  # px: around the inked part, room for the line on a slant
# A halftone tile, two dots, in real pixels of any screen: as fine as in print.
# Smaller ones have no room for a shape, nor for the three greys.
DOTS = 4
# The flat greys between paper and ink, as the share of ink in each.
SHARES = (0.13, 0.28, 0.43)

# The parts, as (width, height) in parts of the screen's shorter side.
CORNER = (0.41, 0.2)
SMALL_CORNER = (0.178, 0.087)
# Edge: its height at the subject's end and at the other.
THIN, THICK = 0.03, 0.095

# What the image decides is worked out from a copy this small, so that a
# wallpaper and its preview decide the same (but for a near tie, as with
# imaging's `dominant`).
SMALL = (160, 90)
PIXELS = SMALL[0] * SMALL[1]
GREYS = 64
HUES = 72
REACH = 0.07  # hues this near (of 1) are one colour


@dataclass(frozen=True)
class _Tones:
    """Up to `black` is ink, from `white` paper, between them dots (0 to 255)."""

    black: float
    white: float


@dataclass(frozen=True)
class _Spot:
    """The one colour that stays a colour: hues near `hue`, from `least` saturated."""

    colour: RGB
    hue: float
    least: float


@dataclass(frozen=True)
class _Picture:
    """The render, and what it decides."""

    canvas: Image.Image
    unit: float  # output px in one of UNIT's
    dots: int  # a halftone tile in output px; 0: too small to draw
    tones: _Tones
    spot: _Spot | None


def draw(canvas: Image.Image, screen: tuple[int, int], overlay: Overlay) -> None:
    """
    Draw `overlay` on `canvas`: an RGB render for a screen of `screen`
    pixels, at that size or smaller (a preview).
    """
    if overlay is Overlay.NONE:
        return
    small = canvas.resize(SMALL, Image.Resampling.BOX)
    dots = DOTS if canvas.size == screen else 0
    picture = _Picture(
        canvas=canvas,
        unit=min(canvas.size) / UNIT,
        dots=dots,
        tones=_tones(small.convert("L").histogram()),
        spot=_spot(small),
    )
    right = _subject(small) < 0.5  # the overlay's side: away from the subject
    if overlay is Overlay.EDGE:
        _edge(picture, right=right, top=_goes_on_top(small, picture.tones))
    elif overlay is Overlay.CORNER:
        _corner(picture, CORNER, right=right, top=False)
    else:
        _corner(picture, SMALL_CORNER, right=right, top=False)
        _corner(picture, SMALL_CORNER, right=not right, top=True)


# -- where ----------------------------------------------------------------------------


def _edge(picture: _Picture, *, right: bool, top: bool) -> None:
    """A slim strip along the whole edge, `right`: thicker on the right."""
    width, height = picture.canvas.size
    side = min(width, height)
    left_end, right_end = (THIN, THICK) if right else (THICK, THIN)
    a, b = left_end * side, right_end * side
    high = min(height, round(THICK * side + MARGIN * picture.unit))
    if top:
        _ink_beyond(picture, (width, b), (0, a), (0, 0, width, high))
    else:
        box = (0, height - high, width, height)
        _ink_beyond(picture, (0, height - a), (width, height - b), box)


def _corner(
    picture: _Picture, part: tuple[float, float], *, right: bool, top: bool
) -> None:
    """One corner, cut off by a slanted line."""
    width, height = picture.canvas.size
    a, b = (length * min(width, height) for length in part)
    # The line's ends: on the top or bottom edge, and on the left or right one.
    along = (width - a if right else a, 0 if top else height)
    beside = (width if right else 0, b if top else height - b)
    # The slant is flat: the line reaches further along the edge than up it.
    wide = min(width, round(a + 2.5 * MARGIN * picture.unit))
    high = min(height, round(b + 2 * MARGIN * picture.unit))
    x, y = width - wide if right else 0, 0 if top else height - high
    box = (x, y, x + wide, y + high)
    if right != top:
        _ink_beyond(picture, along, beside, box)
    else:
        _ink_beyond(picture, beside, along, box)


def _ink_beyond(picture: _Picture, start: Point, end: Point, box: Box) -> None:
    """
    Ink what lies to the right of the way from `start` to `end`, and draw
    the line on its left. All of it must be in `box`.
    """
    part = picture.canvas.crop(box)
    x, y = box[0], box[1]
    start, end = (start[0] - x, start[1] - y), (end[0] - x, end[1] - y)
    shown = _beyond(part.size, start, end, 0)
    inked = _ink(part, picture, shown)
    reach = sum(width for width, _ in LINE)
    for width, colour in reversed(LINE):
        mask = _beyond(part.size, start, end, reach * picture.unit)
        part.paste(colour, (0, 0), mask)
        reach -= width
    part.paste(inked, (0, 0), shown)
    picture.canvas.paste(part, (x, y))


def _beyond(
    size: tuple[int, int], start: Point, end: Point, away: float
) -> Image.Image:
    """
    A mask (smooth edges) of what is right of the way from `start` to `end`,
    and up to `away` left of it.
    """
    # Drawn this many times as wide and high, then reduced. More in height: a
    # line this flat climbs a pixel over many, and needs a shade for each.
    across, down = 4, 16
    length = math.dist(start, end)
    ux, uy = (end[0] - start[0]) / length, (end[1] - start[1]) / length
    far = 2 * sum(size)  # past the mask, from anywhere in it

    def at(point: Point, along: float, left: float) -> Point:
        x = point[0] + ux * along + uy * left
        y = point[1] + uy * along - ux * left
        return x * across, y * down

    mask = Image.new("L", (size[0] * across, size[1] * down))
    corners = [
        at(start, -far, away),
        at(end, far, away),
        at(end, far, -far),
        at(start, -far, -far),
    ]
    ImageDraw.Draw(mask).polygon(corners, fill=255)
    return mask.reduce((across, down))


# -- what the image decides -----------------------------------------------------------


def _tones(histogram: list[int]) -> _Tones:
    """Black and white for these greys, within limits: some of each in every image."""
    split = _split(histogram)
    black = max(0.10 * 255, min(0.42 * 255, split.black))
    white = max(black + 0.1 * 255, 0.30 * 255, min(0.74 * 255, split.white))
    return _Tones(black, white)


def _split(histogram: list[int]) -> _Tones:
    """
    Split the greys into black, middle and white where the three differ
    most (Otsu's method).
    """
    step = 256 // GREYS
    counts, sums = [0], [0]  # of all greys below each
    for grey in range(GREYS):
        count = sum(histogram[grey * step : (grey + 1) * step])
        counts.append(counts[-1] + count)
        sums.append(sums[-1] + count * grey)

    def apart(first: int, last: int) -> float:
        count = counts[last] - counts[first]
        return (sums[last] - sums[first]) ** 2 / count if count else 0.0

    _, first, second = max(
        (apart(0, a) + apart(a, b) + apart(b, GREYS), -a, -b)
        for a in range(1, GREYS - 1)
        for b in range(a + 1, GREYS)
    )
    return _Tones(-first * step, -second * step)


def _tones_of_part(shown: list[int], whole: _Tones) -> _Tones:
    """
    Black and white for a part with these greys: its own, and a little of
    the whole image's. Where that would leave it nearly all ink or all
    paper, though there is something to see, its own alone, without limits;
    but what was lighter than ink does not turn to ink.
    """
    own = _tones(shown)
    tones = _Tones(
        0.65 * own.black + 0.35 * whole.black, 0.65 * own.white + 0.35 * whole.white
    )
    ink, paper = sum(shown[: int(tones.black) + 1]), sum(shown[int(tones.white) :])
    if max(ink, paper) <= 0.75 * sum(shown):
        return tones
    darkest = _grey_above(shown, 0.03)
    if _grey_above(shown, 0.97) - darkest < 24:
        return tones
    split = _split(shown)
    black = min(tones.black, max(split.black, darkest))
    return _Tones(black, max(split.white, black + 12))


def _grey_above(histogram: list[int], share: float) -> int:
    """The grey that this share of the pixels is no lighter than."""
    wanted, count = share * sum(histogram), 0
    for grey, pixels in enumerate(histogram):
        count += pixels
        if count >= wanted:
            return grey
    return 255


def _spot(small: Image.Image) -> _Spot | None:
    """
    The image's strongest colour, but not skin; None: it has hardly any. It
    may fill 30% of the image: of a colour with more, only the strongest part.
    """
    colours = _strong_colours(small)
    hues = [0.0] * HUES
    for hue, saturation, value in colours:
        hues[int(hue * HUES) % HUES] += saturation * saturation * value
    smooth = [hues[i - 1] + 2 * hues[i] + hues[(i + 1) % HUES] for i in range(HUES)]
    most = max(smooth)
    if most / PIXELS < 0.0004:
        return None
    hue = (smooth.index(most) + 0.5) / HUES
    near = sorted(
        (s for h, s, _ in colours if _hue_apart(h, hue) < REACH), reverse=True
    )
    least = 0.0
    if len(near) > 0.3 * PIXELS:
        least = near[int(0.3 * PIXELS)]
        if least > near[0] - 0.15:  # all about as strong: keep all of it
            least -= 0.15
    r, g, b = colorsys.hls_to_rgb(hue, 0.47, 0.82)
    colour = (round(r * 255), round(g * 255), round(b * 255))
    return _Spot(colour, hue, max(0.45, least))


def _strong_colours(small: Image.Image) -> list[tuple[float, float, float]]:
    """Hue, saturation and value of each pixel with a clear colour, but not skin's."""
    data = small.tobytes()
    pixels = (
        colorsys.rgb_to_hsv(red / 255, green / 255, blue / 255)
        for red, green, blue in zip(data[::3], data[1::3], data[2::3])
    )
    return [
        (hue, saturation, value)
        for hue, saturation, value in pixels
        if value >= 0.25
        and saturation >= 0.4
        and not (0.01 < hue < 0.13 and saturation < 0.62)
    ]


def _hue_apart(first: float, second: float) -> float:
    """0 to 0.5: hues go round."""
    return abs((first - second + 1.5) % 1 - 0.5)


def _detail(grey: Image.Image) -> Image.Image:
    return ImageChops.difference(grey, grey.filter(ImageFilter.GaussianBlur(4)))


def _subject(small: Image.Image) -> float:
    """
    Where the subject is, 0 (left) to 1 (right): the middle of the 30% wide
    column with the most detail and skin in it, a little less counted
    towards the sides, as most subjects aren't there.
    """
    detail = _detail(small.convert("L"))
    hue, saturation, value = small.convert("HSV").split()
    skin = ImageChops.multiply(
        ImageChops.multiply(
            hue.point([255 if v < 30 or v > 245 else 0 for v in range(256)]),
            saturation.point([255 if 20 < v < 150 else 0 for v in range(256)]),
        ),
        value.point([255 if v > 140 else 0 for v in range(256)]),
    )
    score = ImageChops.add(
        detail.point([min(255, v * 4) for v in range(256)]),
        skin.point([v // 2 for v in range(256)]),
    )
    width = SMALL[0]
    columns = score.resize((width, 1), Image.Resampling.BOX).tobytes()
    low = min(columns)
    window = 48
    sums = [
        sum(column - low for column in columns[i : i + window])
        * (1 - 0.6 * abs((i + window / 2) / width - 0.5))
        for i in range(width - window + 1)
    ]
    best = max(sums)
    near = [i for i, value in enumerate(sums) if value >= best * 0.97]
    return (sum(near) / len(near) + window / 2) / width


def _goes_on_top(small: Image.Image, tones: _Tones) -> bool:
    """
    Whether Edge is better at the top: the bottom would be plain ink or
    paper, the top would not, and nothing up there stands out (a head).
    """
    width, height = SMALL
    rows = height // 10
    grey = small.convert("L")

    def plain(top: int) -> bool:
        data = grey.crop((0, top, width, top + rows)).tobytes()
        black = sum(value <= tones.black for value in data)
        white = sum(value >= tones.white for value in data)
        return max(black, white) > 0.93 * len(data)

    if not plain(height - rows) or plain(0):
        return False
    detail = _detail(grey)
    usual = sum(detail.tobytes()) / PIXELS + 0.5
    upper = detail.crop((0, 0, width, rows + 4))
    columns = upper.resize((width, 1), Image.Resampling.BOX).tobytes()
    window = 24
    most = max(sum(columns[i : i + window]) for i in range(width - window + 1))
    return most / window < 1.1 * usual


# -- ink ------------------------------------------------------------------------------


def _ink(part: Image.Image, picture: _Picture, shown: Image.Image) -> Image.Image:
    """`part` of the render as printed manga. `shown` masks what will be seen of it."""
    calm, around = _smoothed(part, picture.unit)
    tone = calm.convert("L")
    shown = shown.point([255 if v > 127 else 0 for v in range(256)])
    tones = _tones_of_part(tone.histogram(shown), picture.tones)
    page = Image.new("RGB", part.size, PAPER)
    if picture.spot is not None:
        tint = _tint(calm, picture.spot)
        # A little larger than it is: it reaches under the ink around it.
        tint = tint.filter(ImageFilter.GaussianBlur(2 * picture.unit))
        tint = tint.point(_ramp(20, 90))
        page.paste(picture.spot.colour, (0, 0), tint)
        # A strong blue or red is a dark grey, but shall not be lost in the
        # ink: go by how bright it is, too, and have dots at most.
        bright = Image.blend(tone, calm.convert("HSV").getchannel("V"), 0.5)
        least = min(255, round(tones.black) + 6)
        bright = bright.point([max(v, least) for v in range(256)])
        tone = Image.composite(bright, tone, tint)
    solid = tone.point(_ramp(tones.black + 4, tones.black - 4))
    dark, light = _lines(part.convert("L"), around)
    ink = ImageChops.lighter(solid, dark)
    ink = ImageChops.lighter(ink, _halftone(tone, tones, picture.dots))
    ink = ImageChops.subtract(ink, ImageChops.multiply(light, solid))
    page.paste(INK, (0, 0), ink)
    return page


def _lines(grey: Image.Image, around: Image.Image) -> tuple[Image.Image, Image.Image]:
    """Masks of what is darker than what is around it, and of what is much lighter."""
    dark = around.point([round(v * 0.86) for v in range(256)])
    light = around.point([min(255, round(v * 1.45 + 6)) for v in range(256)])
    return (
        ImageChops.subtract(dark, grey, 1 / 14),
        ImageChops.subtract(grey, light, 1 / 10),
    )


def _smoothed(part: Image.Image, unit: float) -> tuple[Image.Image, Image.Image]:
    """
    `part` without its small texture, and how light it is around each pixel.
    Worked out at half of UNIT (or smaller, as it is), so it costs the same
    on every screen and a preview is smoothed as much.
    """
    scale = min(1.0, 0.5 / unit)
    work = (max(1, round(part.width * scale)), max(1, round(part.height * scale)))
    reduced = part.resize(work, Image.Resampling.BOX)
    texture = 2 * round(4 * unit * scale) + 1
    calm = reduced.filter(ImageFilter.MedianFilter(texture)) if texture > 1 else reduced
    grey = reduced.convert("L").filter(ImageFilter.GaussianBlur(6.4 * unit * scale))
    return (
        calm.resize(part.size, Image.Resampling.BICUBIC),
        grey.resize(part.size, Image.Resampling.BILINEAR),
    )


def _tint(calm: Image.Image, spot: _Spot) -> Image.Image:
    """A mask of what has the spot colour."""
    hue, saturation, value = calm.convert("HSV").split()
    apart = [_hue_apart(v / 255, spot.hue) for v in range(256)]
    near = [255 if a < 0.85 * REACH else 128 if a <= REACH else 0 for a in apart]
    least = spot.least * 255
    strong = ImageChops.multiply(
        saturation.point(_ramp(least, least + 14)), value.point(_ramp(45, 75))
    )
    return ImageChops.multiply(hue.point(near), strong)


def _halftone(tone: Image.Image, tones: _Tones, dots: int) -> Image.Image:
    """
    A mask of the ink on the tones between black and white, in flat greys
    (`SHARES`): dots, larger on darker ones, or with `dots` 0 the grey they
    make (part ink everywhere).
    """
    wanted = tone.point([round(_share(v, tones) * 255) for v in range(256)])
    if not dots:
        return wanted
    mask = ImageChops.subtract(wanted, _screen(tone.size, dots), 1 / 5, 128)
    return ImageChops.multiply(
        mask, tone.point([255 if v < tones.white else 0 for v in range(256)])
    )


def _share(grey: int, tones: _Tones) -> float:
    """How much of this grey is ink."""
    if grey <= tones.black:
        return 1.0
    if grey >= tones.white:
        return 0.0
    along = (tones.white - grey) / (tones.white - tones.black) * len(SHARES)
    step = int(along)
    lighter = SHARES[step - 1] if step else 0.0
    # Flat, but for a short way from one to the next: no hard edge in a soft shade.
    return lighter + (SHARES[step] - lighter) * min(1.0, (along - step) / 0.18)


def _screen(size: tuple[int, int], period: int) -> Image.Image:
    """
    A halftone screen at 45 degrees: how much ink (0 to 255) a pixel needs
    around it to be inked itself. Two round dots a tile grow with it.
    """
    turn = 2 * math.pi / period
    waves = [math.cos(turn * (i + 0.5)) for i in range(period)]
    height = [waves[i % period] * waves[i // period] for i in range(period * period)]
    data = bytearray(period * period)
    for rank, i in enumerate(
        sorted(range(len(height)), key=height.__getitem__, reverse=True)
    ):
        data[i] = int((rank + 0.5) / len(height) * 255)
    tile = Image.frombytes("L", (period, period), bytes(data))
    row = Image.new("L", (size[0], period))
    for x in range(0, size[0], period):
        row.paste(tile, (x, 0))
    screen = Image.new("L", size)
    for y in range(0, size[1], period):
        screen.paste(row, (0, y))
    return screen


def _ramp(none: float, full: float) -> Sequence[int]:
    """A table for `Image.point`: 0 at `none`, 255 at `full`."""
    return [
        max(0, min(255, round((v - none) / (full - none) * 255))) for v in range(256)
    ]
