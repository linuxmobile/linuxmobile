#!/usr/bin/env python3
"""Render the profile artwork as animated, section-sized GIF blocks.

Usage: python3 render.py [--data path/to/data.json] [--out assets] [--frames 24]

The data file is the same shape produced by .github/bun/bun_stats.ts. A
committed snapshot lives next to this script so the art can be rebuilt
without network access.
"""

import argparse
import json
import math
import re
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from asciicells import (ACCENT, BG, BORDER, CELL, FRAMES, MUTED, PANEL, TEXT,
                        TAU, CellPainter, clamp, field_brightness, hash_cell,
                        hex_rgb, paint_portrait, portrait_image, save_gif)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FONTS = HERE / "fonts"

PLAYFAIR = FONTS / "PlayfairDisplay.ttf"
PLAYFAIR_ITALIC = FONTS / "PlayfairDisplay-Italic.ttf"
INTER = FONTS / "Inter.ttf"
MONO = FONTS / "JetBrainsMono.ttf"

WIDTH = 1200
FONT_CACHE = {}


# ---------------------------------------------------------------------------
# drawing helpers
# ---------------------------------------------------------------------------

def font(kind, size, weight=400):
    key = (kind, size, weight)
    if key in FONT_CACHE:
        return FONT_CACHE[key]
    path = {"serif": PLAYFAIR, "italic": PLAYFAIR_ITALIC,
            "sans": INTER, "mono": MONO}[kind]
    face = ImageFont.truetype(str(path), size)
    try:
        values = []
        for axis in face.get_variation_axes():
            name = axis["name"].lower()
            if b"weight" in name:
                values.append(weight)
            elif b"optical" in name:
                values.append(14)
            else:
                values.append(axis["default"])
        face.set_variation_by_axes(values)
    except Exception:
        pass
    FONT_CACHE[key] = face
    return face


MEASURE = ImageDraw.Draw(Image.new("RGB", (1, 1)))


def measure(text, face):
    return MEASURE.textlength(text, font=face)


def fit(text, face, max_width):
    if measure(text, face) <= max_width:
        return text
    while text and measure(text + "…", face) > max_width:
        text = text[:-1]
    return text.rstrip() + "…"


def wrap(text, face, max_width):
    lines, current = [], ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if measure(candidate, face) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def tracked(draw, xy, text, face, fill, spacing=2):
    x, y = xy
    for char in text:
        draw.text((x, y), char, font=face, fill=fill)
        x += measure(char, face) + spacing


def tracked_width(text, face, spacing=2):
    return sum(measure(ch, face) for ch in text) + spacing * max(0, len(text) - 1)


def dot_cluster(draw, cx, cy, char, color, face, gap=3):
    """A 2x2 cluster of dots, like one braille cell in btop."""
    for dx in (-gap, gap):
        for dy in (-gap, gap):
            draw.text((cx + dx, cy + dy), char, font=face, fill=color, anchor="mm")


def fit_chips(items, max_width, gap=4):
    """Shrink a row of stack chips until it fits inside its panel."""
    for size in range(13, 9, -1):
        face = font("mono", size)
        for pad in range(7, 3, -1):
            widths = [math.ceil(measure(item, face)) + 2 * pad for item in items]
            used = sum(widths) + gap * max(0, len(items) - 1)
            if used <= max_width:
                return face, widths, pad, gap
    face = font("mono", 9)
    widths = [math.ceil(measure(item, face)) + 8 for item in items]
    return face, widths, 4, 2


def star_icon(draw, cx, cy, radius, color):
    """A small five-point star, centred on (cx, cy)."""
    points = []
    for index in range(10):
        angle = -math.pi / 2 + index * math.pi / 5
        r = radius if index % 2 == 0 else radius * 0.45
        points.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    draw.polygon(points, fill=color)


def panel(image, box, alpha=205, fill=PANEL, border=BORDER, width=1):
    x0, y0, x1, y1 = box
    patch = Image.new("RGBA", (x1 - x0, y1 - y0), hex_rgb(fill) + (alpha,))
    region = image.crop(box).convert("RGBA")
    image.paste(Image.alpha_composite(region, patch).convert("RGB"), (x0, y0))
    if border:
        ImageDraw.Draw(image).rectangle(box, outline=border, width=width)


def glass_panel(image, box, alpha=215, fill=PANEL, border=BORDER, width=1,
                blur=3.2, grain=6):
    """Soft frosted glass: blur + fine static grain, then a translucent tint."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    region = image.crop(box).convert("RGB")
    soft = region.filter(ImageFilter.GaussianBlur(blur))

    sw, sh = max(1, w // 5), max(1, h // 5)
    noise = Image.new("L", (sw, sh))
    noise.putdata([
        int(128 + (hash_cell(i % sw, i // sw, 0) - 0.5) * grain * 2)
        for i in range(sw * sh)
    ])
    noise = noise.resize((w, h), Image.Resampling.BICUBIC).convert("RGB")
    soft = ImageChops.add(soft, noise, scale=1, offset=-128)
    soft = Image.blend(region, soft, 0.86)

    patch = Image.new("RGBA", (w, h), hex_rgb(fill) + (alpha,))
    image.paste(Image.alpha_composite(soft.convert("RGBA"), patch).convert("RGB"),
                (x0, y0))
    if border:
        ImageDraw.Draw(image).rectangle(box, outline=border, width=width)


def ascii_ribbon(image, frame, y, x0=48, x1=1152, step=14):
    """A thin animated ASCII data band that drifts across the footer."""
    draw = ImageDraw.Draw(image)
    face = font("mono", 11)
    ramp = "·.:-=+*#%@"
    colors = ["#173a45", "#245066", "#356f82", "#63bdd1"]
    phase = TAU * frame / FRAMES
    for i, x in enumerate(range(x0, x1, step)):
        wave = 0.5 + 0.5 * math.sin(i * 0.42 + phase)
        wave = clamp(wave * 0.82 + (hash_cell(i, y, frame // 3) - 0.5) * 0.18)
        char = ramp[min(len(ramp) - 1, int(wave * len(ramp)))]
        color = colors[min(len(colors) - 1, int(wave * len(colors)))]
        draw.text((x, y), char, font=face, fill=color)


def stars(count):
    return str(count) if count < 1000 else f"{count / 1000:.1f}k".upper()


def rich_text(text):
    """Turn the snapshot's highlighted HTML fragment into (text, highlighted)."""
    plain = re.sub(r"<[^>]+>", "", text)
    highlighted = "linuxmobile-PKGBUILD" if "linuxmobile-PKGBUILD" in plain else None
    return plain, highlighted


CELL_PAINTER = None


def new_canvas(height, frame, intensity):
    global CELL_PAINTER
    if CELL_PAINTER is None:
        CELL_PAINTER = CellPainter()
    image = Image.new("RGB", (WIDTH, height), BG)
    CELL_PAINTER.paint(
        image,
        lambda c, r, f: field_brightness(c, r, f, intensity=intensity),
        frame,
    )
    return image


# ---------------------------------------------------------------------------
# header
# ---------------------------------------------------------------------------

def header(data, portrait, frame):
    height = 520
    image = new_canvas(height, frame, 1.0)
    panel(image, (0, 0, 440, height), alpha=150)
    panel(image, (440, 0, WIDTH, height), alpha=165)
    draw = ImageDraw.Draw(image)

    draw.rectangle((0, 0, WIDTH - 1, height - 1), outline=BORDER, width=1)
    draw.line((440, 0, 440, height), fill=BORDER, width=1)

    generated = data.get("generated_on")
    today = datetime.strptime(generated, "%Y-%m-%d") if generated else datetime.now()
    date = f"{today:%b} {today.day} — NO. {today.timetuple().tm_yday}".upper()
    face = font("mono", 16)
    draw.text((WIDTH - 28 - measure(date, face), 25), date, font=face, fill=MUTED)

    panel(image, (60, 48, 380, 368), alpha=235)
    paint_portrait(image, portrait, (76, 64, 364, 352), frame,
                   cell=9, font_size=7, tile_min=0.55, glyph_min=0.25,
                   contrast=2.7, threshold=0.16)

    draw.line((76, 386, 364, 386), fill=BORDER, width=1)
    draw.line((76, 444, 364, 444), fill=BORDER, width=1)
    tile_w, tile_gap = 92, 6
    counter_xs = [76 + index * (tile_w + tile_gap) for index in range(3)]
    counter_values = ((data["hero"]["total_repos"], "REPOS"),
                       (stars(data["hero"]["total_stars"]), "STARS"),
                       (data["hero"]["total_followers"], "READERS"))
    for x, (value, label) in zip(counter_xs, counter_values):
        glass_panel(image, (x, 390, x + tile_w, 438), alpha=205, blur=2.4,
                    grain=4, border="#173a45")
        value_face = font("sans", 21, 700)
        label_face = font("mono", 12)
        draw.text((x + 10, 393), str(value), font=value_face, fill=TEXT)
        draw.text((x + 10, 418), label, font=label_face, fill=MUTED)
    for x in counter_xs[:-1]:
        divider = x + tile_w + tile_gap // 2
        draw.line((divider, 396, divider, 432), fill=BORDER, width=1)

    face = font("mono", 16, 600)
    tracked(draw, (472, 61), "PROFILE / EDITORIAL", face, ACCENT, spacing=2)

    headline = font("serif", 84, 700)
    draw.text((472, 104), "Building the", font=headline, fill=TEXT)
    draw.text((472, 194), "Digital", font=headline, fill=TEXT)
    light = font("italic", 84, 400)
    draw.text((472, 282), "Environment.", font=light, fill=TEXT)
    draw.line((472, 390, 1168, 390), fill=BORDER, width=1)

    draw.text((472, 414), "By Brian (@linuxmobile) — Frontend",
              font=font("sans", 16, 700), fill=TEXT)
    draw.text((472, 436), "Developer, Argentina.", font=font("sans", 16, 700), fill=TEXT)
    draw.text((472, 464), "bdiez19@gmail.com", font=font("sans", 16, 700), fill=TEXT)

    quote = font("italic", 23)
    for index, line in enumerate(wrap(
        '"Code is not just functionality; it is a curated collection of logic '
        'and craftsmanship designed to be read."', quote, 400)):
        draw.text((780, 414 + index * 34), line, font=quote, fill=TEXT)
    return image


# ---------------------------------------------------------------------------
# projects
# ---------------------------------------------------------------------------

def project_card(image, box, repo, featured=False):
    glass_panel(image, box, alpha=215, blur=3.2, grain=5)
    x0, y0, x1, y1 = box
    draw = ImageDraw.Draw(image)
    text_size = 14 if featured else 12
    topic = font("mono", text_size, 600)
    tracked(draw, (x0 + 24, y0 + 22), repo["topic"].upper(), topic, MUTED, spacing=2)
    count = stars(repo["stars"])
    star_face = font("mono", text_size)
    count_width = measure(count, star_face)
    icon_r = 5 if featured else 4
    icon_w = icon_r * 2
    start = x1 - 24 - count_width - icon_w - 6
    star_icon(draw, start + icon_r, y0 + 31, icon_r, MUTED)
    draw.text((start + icon_w + 6, y0 + 21), count, font=star_face, fill=MUTED)

    title_size = 81 if featured else 43
    title_face = font("serif", title_size, 400)
    draw.text((x0 + 24, y0 + (66 if featured else 54)), repo["title"],
              font=title_face, fill=TEXT)

    desc_face = font("sans", 19 if featured else 15)
    top = y0 + (192 if featured else 122)
    if featured:
        draw.line((x0 + 24, top, x0 + 24, top + 84), fill=ACCENT, width=2)
        lines = wrap(repo["description"], desc_face, x1 - x0 - 88)
        for index, line in enumerate(lines[:3]):
            draw.text((x0 + 44, top + index * 32), line, font=desc_face, fill=TEXT)
    else:
        lines = wrap(fit(repo["description"], desc_face, (x1 - x0 - 48) * 2),
                     desc_face, x1 - x0 - 48)
        for index, line in enumerate(lines[:2]):
            draw.text((x0 + 24, top + index * 22), line, font=desc_face, fill=TEXT)

    lang_face = font("mono", text_size)
    draw.text((x0 + 24, y1 - 34), repo["language"], font=lang_face, fill=MUTED)


def projects(data, frame):
    height = 840
    image = new_canvas(height, frame, 0.55)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, WIDTH - 1, height - 1), outline=BORDER, width=1)
    tracked(draw, (28, 22), "01. — SECTION", font("mono", 15, 600), ACCENT, spacing=2)

    repos = data["pinned"]
    project_card(image, (24, 64, 584, 560), repos[0], featured=True)
    project_card(image, (600, 64, 1176, 308), repos[1])
    project_card(image, (600, 320, 1176, 560), repos[2])
    for index, repo in enumerate(repos[3:]):
        x0 = 24 + index * 384
        project_card(image, (x0, 572, x0 + 368, 816), repo)
    return image


# ---------------------------------------------------------------------------
# chronicle
# ---------------------------------------------------------------------------

def draw_timeline(image, data, box, frame):
    x0, y0, x1, y1 = box
    draw = ImageDraw.Draw(image)
    timeline = data["chronicle"]["stats"]["timeline"]
    counts = [day["count"] for day in timeline]
    peak = max(counts) or 1
    bins = [max(counts[start:start + 7]) for start in range(0, len(counts), 7)]
    cols, rows = len(bins), 13
    step_x = (x1 - x0) / cols
    step_y = (y1 - y0 - 18) / rows
    dot_face = font("mono", 10)
    gradient = ["#358ea5", "#63bdd1", "#9ddbe7", "#dff6f8"]
    sweep = (frame / FRAMES) * (cols + 10) - 5

    for ci, value in enumerate(bins):
        level = min(rows, round(rows * (value / peak) ** 0.5))
        cx = x0 + (ci + 0.5) * step_x
        glow = max(0.0, 1.0 - abs(ci - sweep) / 5.0)
        for ri in range(rows):
            filled = ri < level
            char = "•" if filled else "·"
            if filled:
                color = gradient[min(len(gradient) - 1,
                                     1 + level * len(gradient) // rows)]
                if glow > 0.45 or hash_cell(ci, ri, frame // 3) > 0.94:
                    color = "#e8fbff"
            else:
                color = "#356f82" if glow > 0.5 else "#245066"
            cy = y1 - 18 - (ri + 0.5) * step_y
            dot_cluster(draw, cx, cy, char, color, dot_face, gap=3)

    month_face = font("mono", 12, 600)
    last_month = timeline[0]["date"][5:7]
    for index, day in enumerate(timeline):
        if index % 7:
            continue
        month = day["date"][5:7]
        if month == last_month:
            continue
        last_month = month
        label = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG",
                 "SEP", "OCT", "NOV", "DEC"][int(month) - 1]
        x = x0 + (index // 7) * step_x
        if x + measure(label, month_face) < x1:
            draw.text((x, y1 + 10), label, font=month_face, fill=MUTED)

    tooltip_face = font("mono", 14)
    placements = [(-74, -62), (-74, 18), (-74, -58)]
    for activity, (dx, dy) in zip(data["chronicle"]["top_activities"], placements):
        date = activity["date"]
        index = None
        for i, day in enumerate(timeline):
            month = datetime.strptime(day["date"], "%Y-%m-%d").strftime("%b")
            if month.lower() == date.split()[0].lower() and int(day["date"][8:10]) == int(date.split()[1]):
                index = i
                break
        if index is None:
            continue
        level = min(rows, round(rows * (counts[index] / peak) ** 0.5))
        x = max(x0, min(x1 - 130, x0 + (index // 7) * step_x + dx))
        y = max(y0, min(y1 - 48, y1 - 18 - level * step_y + dy))
        draw.rectangle((x, y, x + 126, y + 48), fill="#081a20", outline="#2b6a79")
        draw.text((x + 10, y + 5), date, font=font("serif", 15), fill=MUTED)
        draw.text((x + 10, y + 25), f"{activity['count']} Commits",
                  font=tooltip_face, fill=TEXT)


def chronicle(data, frame):
    height = 920
    image = new_canvas(height, frame, 0.45)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, WIDTH - 1, height - 1), outline=BORDER, width=1)
    chron = data["chronicle"]
    tracked(draw, (28, 20), "03. — SECTION", font("mono", 15, 600), ACCENT, spacing=2)

    draw.text((28, 58), "The Chronicle", font=font("italic", 70, 700), fill=TEXT)
    subtitle = font("serif", 25)
    for index, line in enumerate(wrap(
        "Visualizing the cadence of code. A timeline of open source contributions "
        "and linguistic proficiency.", subtitle, 580)):
        draw.text((30, 154 + index * 34), line, font=subtitle, fill=TEXT)

    volume_label = "TOTAL CONTRIBUTION VOLUME"
    volume_face = font("mono", 14, 600)
    draw.text((1172 - measure(volume_label, volume_face), 122),
              volume_label, font=volume_face, fill=MUTED)
    value = str(chron["total_contribution_volume"])
    value_face = font("serif", 64, 700)
    draw.text((1172 - measure(value, value_face), 148), value,
              font=value_face, fill=TEXT)
    growth = f"↗ {chron['growth_percentage']} vs last year"
    growth_face = font("mono", 14)
    draw.text((1172 - measure(growth, growth_face), 226), growth,
              font=growth_face, fill=ACCENT)
    draw.line((28, 266, 1172, 266), fill=BORDER, width=1)

    glass_panel(image, (24, 286, 374, 896), alpha=218, blur=3.2, grain=6)
    draw = ImageDraw.Draw(image)
    draw.text((44, 306), "</> Dialects.", font=font("italic", 30), fill=TEXT)
    bar_colors = ["#dff6f8", "#9ddbe7", "#63bdd1", "#358ea5", "#1d627a"]
    dot_face = font("mono", 9)
    dot_count = 30
    sweep = (frame / FRAMES) * (dot_count + 6) - 3
    for index, lang in enumerate(chron["languages"]):
        y = 396 + index * 84
        draw.text((44, y), lang["name"], font=font("serif", 22, 700), fill=TEXT)
        percent = f"{lang['percent']}%"
        draw.text((354 - measure(percent, font("mono", 14)), y + 8), percent,
                  font=font("mono", 14), fill=MUTED)
        filled = round(dot_count * lang["percent"] / 100)
        for dot in range(dot_count):
            glow = max(0.0, 1.0 - abs(dot - sweep) / 3.0)
            char = "•" if dot < filled else "·"
            if dot < filled:
                color = bar_colors[index % len(bar_colors)]
                if glow > 0.5:
                    color = "#e8fbff"
            else:
                color = "#356f82" if glow > 0.5 else "#1c3b44"
            dot_cluster(draw, 49 + dot * 10, y + 40, char, color, dot_face, gap=2)
    draw.line((44, 826, 354, 826), fill=BORDER, width=1)
    tracked(draw, (44, 840), "CORE STACK (DETECTED)", font("mono", 12), MUTED, spacing=1)
    x = 44
    chip_face, chip_widths, chip_pad, chip_gap = fit_chips(
        chron["stack"], 354 - 44)
    for item, width in zip(chron["stack"], chip_widths):
        draw.rectangle((x, 862, x + width, 886), outline=BORDER)
        draw.text((x + chip_pad, 865), item, font=chip_face, fill=TEXT)
        x += width + chip_gap

    glass_panel(image, (390, 286, 1176, 666), alpha=218, blur=3.2, grain=6)
    draw = ImageDraw.Draw(image)
    draw.text((412, 306), "The Timeline.", font=font("italic", 30), fill=TEXT)
    for label, value, x in (("CURRENT STREAK", f"{chron['current_streak']} Days", 760),
                            ("PEAK ACTIVITY", chron["peak_activity_day"]["date"], 980)):
        face = font("mono", 13, 600)
        draw.text((x, 306), label, font=face, fill=MUTED)
        draw.text((x, 330), value, font=font("sans", 22, 700), fill=TEXT)
    draw.line((412, 372, 1154, 372), fill=BORDER, width=1)
    draw_timeline(image, data, (412, 392, 1154, 600), frame)

    for x, width, heading in ((390, 376, "Monthly Focus"),
                              (784, 392, "Most Productive")):
        glass_panel(image, (x, 682, x + width, 896), alpha=224,
                    blur=2.8, grain=5)
    draw = ImageDraw.Draw(image)
    draw.text((414, 704), "Monthly Focus", font=font("italic", 27), fill=TEXT)
    focus, _ = rich_text(chron["monthly_focus_html"])
    focus_face = font("sans", 15)
    draw.rectangle((414, 748, 748, 856), fill="#081a20")
    lines = wrap(focus, focus_face, 328)
    for index, line in enumerate(lines[:4]):
        draw.text((414, 752 + index * 26), fit(line, focus_face, 328),
                  font=focus_face, fill=TEXT)

    draw.text((808, 704), "Most Productive", font=font("italic", 27), fill=TEXT)
    draw.text((1158, 704), "⚡", font=font("sans", 22), fill=ACCENT)
    draw.text((808, 754), chron["most_productive_day"],
              font=font("italic", 38, 700), fill=TEXT)
    tracked(draw, (808, 848), "BASED ON COMMIT HISTORY", font("mono", 12), MUTED, spacing=1)
    return image


# ---------------------------------------------------------------------------
# footer
# ---------------------------------------------------------------------------

def footer(frame):
    height = 460
    image = new_canvas(height, frame, 0.38)
    glass_panel(image, (0, 0, WIDTH, height - 8), alpha=195, blur=3.8,
                grain=5, border=None)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, WIDTH - 1, height - 1), outline=BORDER, width=1)
    ascii_ribbon(image, frame, 148)
    ascii_ribbon(image, frame, 232, x0=48, x1=420, step=13)
    ascii_ribbon(image, frame, 232, x0=780, x1=1152, step=13)

    end_face = font("italic", 36)
    label = "End of content stream"
    draw.text(((WIDTH - measure(label, end_face)) / 2, 44), label,
              font=end_face, fill="#6296a1")
    draw.polygon([(600, 112), (608, 120), (600, 128), (592, 120)], fill=ACCENT)

    draw.ellipse((584, 166, 616, 198), outline=ACCENT, width=2)
    draw.ellipse((592, 166, 608, 198), outline=ACCENT, width=1)
    draw.line((584, 182, 616, 182), fill=ACCENT, width=1)
    place = "PUBLISHED IN BUENOS AIRES, AR"
    place_face = font("mono", 14, 600)
    draw.text(((WIDTH - tracked_width(place, place_face, 2)) / 2, 212),
              place, font=place_face, fill=MUTED)

    tagline = font("italic", 40)
    for index, line in enumerate((
        "Crafting digital environments",
        "with a focus on typography and",
        "negative space.",
    )):
        draw.text(((WIDTH - measure(line, tagline)) / 2, 244 + index * 42),
                  line, font=tagline, fill=TEXT)
    draw.line((24, 418, 1176, 418), fill=BORDER, width=1)
    ascii_ribbon(image, frame, 392, x0=360, x1=840, step=12)
    draw.text((32, 428), "BUILT WITH PYTHON & PILLOW — V2.0.0",
              font=font("mono", 12), fill=MUTED)
    copyright = "© 2026 Linuxmobile. Open Source."
    draw.text((1170 - measure(copyright, font("mono", 12)), 428), copyright,
              font=font("mono", 12), fill=MUTED)
    draw.rectangle((0, height - 8, WIDTH, height), fill="#000000")
    return image


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", default=str(HERE.parent / "bun" / "data.json"))
    parser.add_argument("--out", default=str(ROOT / "assets"))
    parser.add_argument("--frames", type=int, default=FRAMES)
    parser.add_argument("--duration", type=int, default=160)
    parser.add_argument("--still", action="store_true", help="render frame 0 PNGs")
    args = parser.parse_args()

    data_path = Path(args.data)
    if not data_path.exists():
        data_path = HERE / "data.json"
    data = json.loads(data_path.read_text())
    portrait = portrait_image(HERE / "portrait.jpg")
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)

    blocks = {
        "header": lambda f: header(data, portrait, f),
        "projects": lambda f: projects(data, f),
        "chronicle": lambda f: chronicle(data, f),
        "footer": lambda f: footer(f),
    }
    for name, render in blocks.items():
        frames = [render(frame) for frame in range(args.frames)]
        if args.still:
            frames[0].save(output / f"{name}.png")
        else:
            save_gif(frames, output / f"{name}.gif", duration=args.duration)
        print(f"wrote {output / (name + ('.png' if args.still else '.gif'))}")


if __name__ == "__main__":
    main()
