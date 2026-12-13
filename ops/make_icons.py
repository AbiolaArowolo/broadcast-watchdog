"""Generates the Watchdog's app icons from the Watchdog dog -- the very same drawing the page header,
the loading screen, the offline screen, the unavailable page and the control page use
(DOG_ICON_SHAPES in core-listener/app/brand.py; dog_svg() writes the same strings into the svg,
and a test checks they match). The shapes are deliberately plain (paths made only of M, L, V, Q and Z,
plus a few circles and an ellipse), so this script can draw them with Pillow alone and no SVG
renderer. Change the dog in brand.py, re-run this, and every icon follows. His request, 2026-11-23:
the dog is the logo everywhere, so the installed app and the alert mails carry it too (this replaces
the Bulldog mark).

Outputs, into core-listener/app/static_icons: icon-192.png, icon-512.png, apple-touch-icon.png,
favicon-32.png, and icon-512-maskable.png (full-bleed, mark kept inside the central safe zone so an
Android launcher can crop it to any shape; the splash screen Android builds for an installed app is
made from these icons plus the manifest's background colour).

Not a runtime dependency: the service never imports Pillow. To regenerate: pip install pillow
"""
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

LISTENER_DIR = Path(__file__).resolve().parent.parent / "core-listener"
OUT_DIR = LISTENER_DIR / "app" / "static_icons"
sys.path.insert(0, str(LISTENER_DIR))
from app.brand import DOG_ICON_SHAPES, DOG_VIEWBOX  # noqa: E402

BACKGROUND = (5, 9, 17, 255)       # the dashboard's own --bg
CARD = (11, 20, 38, 255)
SUPERSAMPLE = 4                    # draw big, shrink once: smooth edges without an SVG renderer
CURVE_STEPS = 14                   # a quadratic curve is drawn as this many short straight pieces
ART_CENTRE = (60, 66)              # the middle of what the dog actually covers (the ears at the top, the collar tag at the bottom), so the mark sits centred in the icon


def parse_color(value: str):
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def curve_points(start, control, end):
    """Points along a quadratic curve, excluding the start (it is already in the line)."""
    points = []
    for step in range(1, CURVE_STEPS + 1):
        u = step / CURVE_STEPS
        points.append(((1 - u) ** 2 * start[0] + 2 * (1 - u) * u * control[0] + u * u * end[0],
                       (1 - u) ** 2 * start[1] + 2 * (1 - u) * u * control[1] + u * u * end[1]))
    return points


def parse_path(d: str):
    """Only M, L, V, Q and Z are understood; anything else is a hard error so the dog can never quietly
    render wrong. Returns a list of (points, closed), one per sub-path (a path may hold several M)."""
    tokens = re.findall(r"[A-Za-z]|-?\d+(?:\.\d+)?", d)
    paths, points, closed = [], [], False
    command, index = None, 0

    def take(count):
        nonlocal index
        values = [float(v) for v in tokens[index:index + count]]
        if len(values) != count:
            raise ValueError(f"path {d!r} ends in the middle of a {command} command")
        index += count
        return values

    while index < len(tokens):
        token = tokens[index]
        if re.fullmatch(r"[A-Za-z]", token):
            if token not in "MLVQZ":
                raise ValueError(f"unsupported SVG path command {token!r} in the dog; keep it to M, L, V, Q and Z")
            command = token
            index += 1
            if command == "Z":
                closed = True
                continue
        elif command is None or command == "Z":
            raise ValueError(f"path {d!r} has numbers with no command")
        if command == "M":
            if points:
                paths.append((points, closed))
            points, closed = [tuple(take(2))], False
            command = "L"                                   # extra pairs after an M are line-to's, as in SVG
        elif command == "L":
            points.append(tuple(take(2)))
        elif command == "V":
            points.append((points[-1][0], take(1)[0]))
        elif command == "Q":
            cx, cy, x, y = take(4)
            points.extend(curve_points(points[-1], (cx, cy), (x, y)))
    if points:
        paths.append((points, closed))
    return paths


def draw_dog(size: int, mark_fraction: float) -> Image.Image:
    """The dog alone, glowing, on a transparent layer of size x size, filling mark_fraction of it."""
    big = size * SUPERSAMPLE
    scale = big * mark_fraction / DOG_VIEWBOX
    offset_x = big / 2 - ART_CENTRE[0] * scale
    offset_y = big / 2 - ART_CENTRE[1] * scale

    def place(point):
        return (offset_x + point[0] * scale, offset_y + point[1] * scale)

    sharp = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(sharp)
    for shape in DOG_ICON_SHAPES:
        kind = shape["kind"]
        if kind == "path":
            stroke = parse_color(shape["stroke"]) + (255,)
            pixel_width = max(1, round(shape["width"] * scale))
            radius = pixel_width / 2                        # round joins and caps, as the svg's stroke-linecap and stroke-linejoin ask
            for points, closed in parse_path(shape["d"]):
                placed = [place(p) for p in points]
                draw.line(placed + [placed[0]] if closed else placed, fill=stroke, width=pixel_width)
                for x, y in placed:
                    draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=stroke)
        elif kind == "ellipse":
            cx, cy = place((shape["cx"], shape["cy"]))
            rx, ry = shape["rx"] * scale, shape["ry"] * scale
            draw.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=parse_color(shape["fill"]) + (255,))
        elif kind == "circle":
            cx, cy = place((shape["cx"], shape["cy"]))
            r = shape["r"] * scale
            ring = max(1, round(shape.get("width", 0) * scale))
            outline = parse_color(shape["stroke"]) + (255,) if "stroke" in shape else None
            draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=parse_color(shape["fill"]) + (255,), outline=outline, width=ring)
        else:
            raise ValueError(f"unsupported shape {kind!r} in the dog")

    glow = sharp.filter(ImageFilter.GaussianBlur(radius=max(2, big // 40)))
    glow = Image.composite(glow, Image.new("RGBA", glow.size, (0, 0, 0, 0)), glow.split()[3])
    layer = Image.alpha_composite(glow, sharp)
    # a second, tighter halo so the mark still reads at 32 px
    halo = sharp.filter(ImageFilter.GaussianBlur(radius=max(1, big // 120)))
    layer = Image.alpha_composite(halo, layer)
    return layer.resize((size, size), Image.LANCZOS)


def render_icon(size: int, maskable: bool = False) -> Image.Image:
    image = Image.new("RGBA", (size, size), BACKGROUND)
    if not maskable:
        inset = int(size * 0.07)
        ImageDraw.Draw(image).rounded_rectangle((inset, inset, size - inset, size - inset), radius=int(size * 0.18), fill=CARD)
    centre = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ImageDraw.Draw(centre).ellipse((size * 0.18, size * 0.18, size * 0.82, size * 0.82), fill=(255, 154, 46, 52))     # a warm light behind the dog
    centre = centre.filter(ImageFilter.GaussianBlur(radius=max(6, size // 10)))
    image = Image.alpha_composite(image, centre)
    # maskable icons must keep the mark inside the central 80% (the launcher may crop the rest)
    mark = draw_dog(size, 0.58 if maskable else 0.78)
    return Image.alpha_composite(image, mark)


if __name__ == "__main__":
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, size, maskable in [
        ("icon-192.png", 192, False),
        ("icon-512.png", 512, False),
        ("icon-512-maskable.png", 512, True),
        ("apple-touch-icon.png", 180, False),
        ("favicon-32.png", 32, False),
    ]:
        render_icon(size, maskable).convert("RGB").save(OUT_DIR / name)
        print("wrote", name)
