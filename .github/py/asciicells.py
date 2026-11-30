"""ASCII-cell artwork engine shared by the profile blocks.

Every cell carries a brightness (0..1). Brightness picks a tinted tile and a
glyph from the same ramp, and the wave field rolls forward one frame at a
time. The palette and glyph ramp follow the dark, blue reference artwork.
"""

import math
import os
from PIL import Image, ImageDraw, ImageFont, ImageOps

CELL = 20
GAP = 2
FRAMES = 32
TAU = math.tau

BG = "#040c0f"
PANEL = "#071419"
BORDER = "#183843"
TEXT = "#e4f6f8"
MUTED = "#78a5ae"
ACCENT = "#66cfe2"

RAMP = " .'`:;!toS%X8#@"
TILE_STOPS = [
    (0.00, (4, 12, 15)),
    (0.22, (6, 34, 43)),
    (0.38, (10, 57, 70)),
    (0.52, (16, 85, 104)),
    (0.64, (43, 130, 151)),
    (0.76, (101, 188, 208)),
    (0.88, (169, 223, 232)),
    (1.00, (222, 246, 248)),
]
GLYPHS = ["#062630", "#d7f3f6", "#3d95a8"]
MONO = os.path.join(os.path.dirname(__file__), "fonts", "JetBrainsMono.ttf")


def hex_rgb(value):
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def tile_color(brightness):
    for (b0, c0), (b1, c1) in zip(TILE_STOPS, TILE_STOPS[1:]):
        if brightness <= b1:
            k = max(0.0, (brightness - b0) / (b1 - b0))
            return tuple(round(a + (z - a) * k) for a, z in zip(c0, c1))
    return TILE_STOPS[-1][1]


def clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def hash_cell(c, r, frame=0):
    n = (c * 374761393 + r * 668265263 + frame * 1442695041) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((n ^ (n >> 16)) & 0xFFFFFF) / 0x1000000


class CellPainter:
    """Draws animated tiles and glyphs into a PIL image."""

    def __init__(self, cell=CELL, font_size=13, glyphs=None):
        self.cell = cell
        self.glyphs = glyphs or GLYPHS
        self.font = ImageFont.truetype(MONO, font_size)
        self.atlas = {}
        for color in self.glyphs:
            for char in RAMP:
                self.atlas[(color, char)] = self._glyph_tile(char, color)

    def _glyph_tile(self, char, color):
        tile = Image.new("RGBA", (self.cell, self.cell), (0, 0, 0, 0))
        draw = ImageDraw.Draw(tile)
        left, top, right, bottom = self.font.getbbox(char)
        x = (self.cell - (right - left)) // 2 - left
        y = (self.cell - (bottom - top)) // 2 - top
        draw.text((x, y), char, font=self.font, fill=color)
        return tile

    def glyph_index(self, b, c, r, frame):
        index = min(len(RAMP) - 1, 1 + int(b * (len(RAMP) - 1)))
        if index >= 8 and hash_cell(c, r, frame // 3) < 0.45:
            index = max(8, min(len(RAMP) - 1,
                               index + (1 if hash_cell(c, r, frame // 5) < 0.5 else -1)))
        return index

    def paint(self, image, brightness, frame, tile_min=0.40, glyph_min=0.07,
              opacity=1.0):
        width, height = image.size
        cols = (width + self.cell - 1) // self.cell
        rows = (height + self.cell - 1) // self.cell
        draw = ImageDraw.Draw(image)
        cells = []
        for r in range(rows):
            for c in range(cols):
                b = brightness(c, r, frame)
                if b < glyph_min:
                    continue
                cells.append((c, r, b))
        for c, r, b in cells:
            if b >= tile_min:
                color = tile_color(b)
                if opacity < 1.0:
                    color = tuple(round(v * opacity) for v in color)
                x, y = c * self.cell, r * self.cell
                draw.rectangle((x, y, x + self.cell - GAP, y + self.cell - GAP), fill=color)
        for c, r, b in cells:
            ink = 0 if b >= 0.60 else 1 if b >= 0.32 else 2
            char = RAMP[self.glyph_index(b, c, r, frame)]
            image.paste(self.atlas[(self.glyphs[ink], char)],
                        (c * self.cell, r * self.cell),
                        self.atlas[(self.glyphs[ink], char)])


def field_brightness(c, r, frame, intensity=1.0, cell=CELL):
    """Rolling ocean-like swell, with dark voids between the bright clusters."""
    x, y = c * cell, r * cell
    phase = TAU * frame / FRAMES
    swell = (
        0.46 * math.sin(x / 220 + y / 300 + phase)
        + 0.32 * math.sin(x / 310 - y / 190 + 2 * phase)
        + 0.17 * math.sin(y / 95 + x / 420 - phase)
    )
    v = clamp((swell + 0.95) / 1.9)
    b = 0.02 + 0.88 * v ** 2.4 + (hash_cell(c, r, frame) - 0.5) * 0.12
    return clamp(b * intensity)


def portrait_image(path):
    image = Image.open(path).convert("L")
    width, height = image.size
    # Frame head plus a little of the shoulders: close enough for the face to
    # read at ASCII resolution, but not a tight crop of just the head.
    side = max(1, round(min(width, height) * 0.52))
    left = round(width * 0.25)
    top = round(height * 0.02)
    crop = ImageOps.autocontrast(image.crop((left, top, left + side, top + side)))

    # A soft vignette stops the light wall from overpowering the face.
    w, h = crop.size
    pixels = crop.load()
    shaded = Image.new("L", (w, h))
    out = shaded.load()
    for y in range(h):
        dy = (y / (h - 1) - 0.42) * 2 if h > 1 else 0.0
        for x in range(w):
            dx = (x / (w - 1) - 0.5) * 2 if w > 1 else 0.0
            mask = max(0.0, 1.0 - (dx * dx + dy * dy) / 2.4) ** 1.2
            out[x, y] = int(pixels[x, y] * mask + 18 * (1 - mask))
    return shaded


def paint_portrait(image, portrait, box, frame, cell=9, font_size=7,
                   tile_min=0.62, glyph_min=0.20, contrast=2.7,
                   threshold=0.16):
    """Render a grayscale photo as an ASCII-cell portrait inside `box`."""
    x0, y0, x1, y1 = box
    cols, rows = (x1 - x0) // cell, (y1 - y0) // cell
    small = portrait.resize((cols, rows), Image.Resampling.LANCZOS)
    pixels = small.load()
    painter = CellPainter(cell=cell, font_size=font_size)

    def brightness(c, r, f):
        light = pixels[c, r] / 255.0
        b = clamp((light - threshold) * contrast)
        return clamp(b + (hash_cell(c, r, f // 3) - 0.5) * 0.015)

    layer = Image.new("RGB", (cols * cell, rows * cell), BG)
    painter.paint(layer, brightness, frame, tile_min=tile_min,
                  glyph_min=glyph_min)
    image.paste(layer, (x0, y0))


def save_gif(frames, path, duration=160):
    palette = frames[0].quantize(colors=256, method=Image.Quantize.FASTOCTREE)
    indexed = [frame.quantize(palette=palette, dither=Image.Dither.NONE)
               for frame in frames]
    indexed[0].save(path, save_all=True, append_images=indexed[1:],
                    duration=duration, loop=0, optimize=True)
    return path
