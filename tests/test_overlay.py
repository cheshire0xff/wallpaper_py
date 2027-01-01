"""core.overlay: what it changes, and what the image decides."""

import pytest
from PIL import Image, ImageChops, ImageDraw

from wallpaper_py.core.imaging import render
from wallpaper_py.core.model import Look, Overlay
from wallpaper_py.core.overlay import INK, PAPER

SCREEN = (1280, 720)
GREY = (128, 128, 128)
DRAWN = [overlay for overlay in Overlay if overlay is not Overlay.NONE]


def picture(
    subject: float,
    size: tuple[int, int] = SCREEN,
    colour: tuple[int, int, int] = (120, 130, 140),
) -> Image.Image:
    """Something with a lot of detail, its middle at `subject` (0 to 1)."""
    width, height = size
    img = Image.new("RGB", size, colour)
    pen = ImageDraw.Draw(img)
    middle = round(subject * width)
    for i, y in enumerate(range(height // 4, height * 3 // 4, height // 24)):
        shade = 230 if i % 2 else 20
        pen.rectangle(
            (middle - width // 12, y, middle + width // 12, y + height // 24),
            fill=(shade, shade, shade),
        )
    return img


def changed(img: Image.Image, overlay: Overlay) -> Image.Image:
    """A mask of what `overlay` changes on `img`, which has the screen's size."""
    before = render(img, img.size, img.size, Look())
    after = render(img, img.size, img.size, Look(overlay=overlay))
    difference = ImageChops.difference(before, after).convert("L")
    return difference.point([255 if v else 0 for v in range(256)])


def inked(mask: Image.Image, x: float, y: float) -> bool:
    """Whether the mask covers most of a small box in this corner or edge."""
    width, height = mask.size
    side = min(mask.size) // 40
    left, top = round(x * (width - side)), round(y * (height - side))
    data = mask.crop((left, top, left + side, top + side)).tobytes()
    return sum(data) > 0.5 * 255 * len(data)


def test_none_changes_nothing() -> None:
    assert changed(picture(0.3), Overlay.NONE).getbbox() is None


@pytest.mark.parametrize("overlay", DRAWN)
@pytest.mark.parametrize("size", [SCREEN, (720, 1280), (1920, 480), (2560, 720)])
def test_only_a_small_part_changes(overlay: Overlay, size: tuple[int, int]) -> None:
    """The picture's middle stays as it is, on any screen shape."""
    mask = changed(picture(0.3, size), overlay)
    share = sum(mask.tobytes()) / 255 / (size[0] * size[1])
    assert 0 < share < 0.11
    width, height = size
    middle = (0, round(height * 0.3), width, round(height * 0.7))
    assert mask.crop(middle).getbbox() is None


@pytest.mark.parametrize("subject", [0.2, 0.8])
def test_the_corners_are_away_from_the_subject(subject: float) -> None:
    away, near = (1.0, 0.0) if subject < 0.5 else (0.0, 1.0)
    img = picture(subject)
    one = changed(img, Overlay.CORNER)
    assert [inked(one, x, y) for x in (away, near) for y in (1, 0)] == [
        True,
        False,
        False,
        False,
    ]
    two = changed(img, Overlay.CORNERS)
    assert [inked(two, x, y) for x in (away, near) for y in (1, 0)] == [
        True,
        False,
        False,
        True,
    ]


def test_the_edge_is_thicker_away_from_the_subject() -> None:
    mask = changed(picture(0.2), Overlay.EDGE)
    width, height = mask.size

    def thickness(x: int) -> int:
        box = mask.crop((x, 0, x + 1, height)).getbbox()
        assert box is not None and box[3] == height  # at the bottom
        return box[3] - box[1]

    assert thickness(20) < thickness(width // 2) < thickness(width - 20)


def test_the_line_has_no_steps() -> None:
    """Edge's line is nearly flat: each pixel it climbs fades in over many."""
    look = Look(overlay=Overlay.EDGE)
    result = render(picture(0.2), (2560, 1440), (2560, 1440), look).convert("L")
    strip = result.crop((0, 1440 - 180, 2560, 1440))
    row = strip.crop((0, 80, 2560, 81)).tobytes()
    between = {grey for grey in row if 30 < grey < 115}  # ink to the picture
    assert len(between) > 8


def test_the_edge_leaves_a_black_bottom() -> None:
    """Plain ink there would hardly show, so it goes on top, if that is free."""
    img = picture(0.3)
    img.paste((0, 0, 0), (0, SCREEN[1] * 5 // 6, *SCREEN))
    mask = changed(img, Overlay.EDGE)
    assert inked(mask, 0.5, 0) and not inked(mask, 0.5, 1)
    # Black at the top too: the bottom, as ever.
    img.paste((0, 0, 0), (0, 0, SCREEN[0], SCREEN[1] // 6))
    mask = changed(img, Overlay.EDGE)
    assert not inked(mask, 0.5, 0)


def colours(img: Image.Image) -> set[tuple[int, ...]]:
    """The colours of at least 1% of its bottom right corner."""
    corner = img.crop((SCREEN[0] - 200, SCREEN[1] - 60, *SCREEN))
    found = corner.getcolors(200 * 60) or []
    return {c for n, c in found if n > 120 and isinstance(c, tuple)}


def test_the_images_strongest_colour_stays() -> None:
    img = picture(0.2)
    img.paste((30, 60, 220), (900, 500, *SCREEN))
    result = render(img, SCREEN, SCREEN, Look(overlay=Overlay.CORNER))
    red, _, blue = max(colours(result), key=lambda c: c[2] - c[0])[:3]
    assert blue > red + 100


def test_an_image_without_colour_is_ink_and_paper() -> None:
    img = picture(0.2, colour=GREY)
    shades = Image.linear_gradient("L").rotate(90).resize((200, 60))
    img.paste(shades.convert("RGB"), (SCREEN[0] - 200, SCREEN[1] - 60))
    result = render(img, SCREEN, SCREEN, Look(overlay=Overlay.CORNER))
    assert {INK, PAPER} <= colours(result)
    assert all(max(c) - min(c) < 12 for c in colours(result))


def test_a_dark_corner_shows_what_is_in_it() -> None:
    """Not plain ink, though all of it is darker than the image's other blacks."""
    img = picture(0.2)
    img.paste((8, 8, 8), (900, 560, *SCREEN))
    img.paste((40, 40, 40), (SCREEN[0] - 150, SCREEN[1] - 50, *SCREEN))
    result = render(img, SCREEN, SCREEN, Look(overlay=Overlay.CORNER))
    assert result.getpixel((SCREEN[0] - 180, SCREEN[1] - 20)) == INK
    inside = result.crop((SCREEN[0] - 100, SCREEN[1] - 40, *SCREEN)).convert("L")
    assert sum(inside.tobytes()) / (100 * 40) > 100


def test_a_light_corner_has_no_ink() -> None:
    """Its darkest shade is dots: only what is dark is solid ink."""
    img = picture(0.2)
    img.paste((250, 250, 250), (900, 560, *SCREEN))
    img.paste((205, 205, 205), (SCREEN[0] - 150, SCREEN[1] - 50, *SCREEN))
    result = render(img, SCREEN, SCREEN, Look(overlay=Overlay.CORNER))
    inside = result.crop((SCREEN[0] - 100, SCREEN[1] - 40, *SCREEN)).convert("L")
    paper = result.convert("L").getpixel((SCREEN[0] - 180, SCREEN[1] - 20))
    assert isinstance(paper, int)
    assert 110 < sum(inside.tobytes()) / (100 * 40) < paper - 5


def test_the_colour_reaches_the_ink() -> None:
    """No paper between a coloured shape and the black one next to it."""
    img = picture(0.2)
    img.paste((0, 0, 0), (900, 560, *SCREEN))
    img.paste((30, 60, 220), (SCREEN[0] - 100, 560, *SCREEN))
    result = render(img, SCREEN, SCREEN, Look(overlay=Overlay.CORNER))
    edge = result.crop((SCREEN[0] - 110, SCREEN[1] - 40, SCREEN[0] - 90, SCREEN[1]))
    assert max(edge.getchannel("R").tobytes()) < 60


def test_a_dark_colour_stays_a_colour() -> None:
    """Dots at most, even where anything else as dark is solid ink."""
    img = picture(0.2)
    img.paste((255, 255, 255), (900, 560, *SCREEN))
    img.paste((10, 20, 110), (SCREEN[0] - 150, SCREEN[1] - 50, *SCREEN))
    result = render(img, SCREEN, SCREEN, Look(overlay=Overlay.CORNER))
    inside = result.crop((SCREEN[0] - 100, SCREEN[1] - 40, *SCREEN))
    assert sum(inside.getchannel("B").tobytes()) / (100 * 40) > 90


@pytest.mark.parametrize("overlay", DRAWN)
@pytest.mark.parametrize("colour", [(0, 0, 0), (255, 255, 255), (255, 0, 0)])
def test_an_image_of_one_colour(overlay: Overlay, colour: tuple[int, int, int]) -> None:
    img = Image.new("RGB", SCREEN, colour)
    assert changed(img, overlay).getbbox() is not None  # the line at least


@pytest.mark.parametrize("overlay", DRAWN)
def test_a_tiny_output(overlay: Overlay) -> None:
    look = Look(overlay=overlay)
    assert render(picture(0.3), SCREEN, (16, 9), look).size == (16, 9)
