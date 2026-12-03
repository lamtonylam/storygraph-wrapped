"""Render StoryGraph Wrapped share images from matched books.

Produces:
  wrapped_wall.png    - the year as a cover wall, in finish order
  wrapped_count.png   - the book count as a big standalone number
  wrapped_story.png   - the same wall as an Instagram Story (9:16), with --story

Two looks, selected with --style:
  light (default) - white page, pale-cyan banner with your avatar and
                    "@user's / <year> Reads", then a plain cover grid; the
                    StoryGraph mark anchors the bottom-right corner.
  dark            - the original editorial poster: teal gradient, oversized
                    two-tone headline, captions optional.

Typography and colours follow The StoryGraph (Poppins, teal palette). The
palette/geometry tables live in THEMES, CARD and STORY_*; Poppins ships in
fonts/ (SIL OFL) and the mark in brand/.

Usage:
    uv run wall.py matched.json --year 2026 --style light --story
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from scrape import fetch_bytes as fetch_cover

ROOT = Path(__file__).resolve().parent
COVER_DIR = ROOT / "covers"
BRAND_DIR = ROOT / "brand"
LOGO_FILE = "logo-no-text.png"  # StoryGraph mark, black on transparent
LOGO_ENABLED = True
LOGO_CACHE: dict[tuple[str, int], Image.Image] = {}

# Two looks. "light" mirrors the reference share card: white page, pale-cyan
# banner with avatar + "@user's / <year> Reads", then a plain cover grid.
# "dark" is the original editorial poster (teal gradient, oversized headline).
THEMES = {
    "light": {
        "bg": (255, 255, 255),
        "bg_top": None,  # flat background: no gradient
        "bg_bottom": None,
        "accent": (20, 145, 155),  # #14919B StoryGraph teal
        "text": (16, 20, 21),
        "muted": (108, 124, 127),
        "banner": (224, 252, 255),  # #E0FCFF, sampled from the reference card
        "tile_fill": (255, 255, 255),
        # Soft, short drop shadow (the reference's covers sit on a faint blur).
        "shadow": (0, 0, 0, 34),
        "shadow_blur": 9,
        "shadow_dy": 6,
        "shadow_pad": 3,
    },
    "dark": {
        # StoryGraph brand palette (Brandfetch: #14919B / #5AB7D4 / #072C2F) on a
        # dark teal gradient.
        "bg": (7, 44, 47),
        "bg_top": (13, 62, 67),  # #0D3E43
        "bg_bottom": (7, 44, 47),  # #072C2F Tiber
        "accent": (90, 183, 212),  # #5AB7D4 Shakespeare (light blue)
        "text": (247, 245, 240),
        "muted": (142, 178, 184),
        "banner": None,
        "tile_fill": (7, 44, 47),
        "shadow": (0, 0, 0, 150),
        "shadow_blur": 18,
        "shadow_dy": 10,
        "shadow_pad": 4,
    },
}
STYLE = "light"
THEME: dict = dict(THEMES[STYLE])


def use_style(style: str) -> None:
    """Switch the look everywhere (helpers read the module-level THEME)."""
    global STYLE
    STYLE = style
    THEME.clear()
    THEME.update(THEMES[style])


# Poppins (Google Fonts, OFL) is The StoryGraph's typeface; see fonts/OFL.txt.
FONT_DIR = ROOT / "fonts"
FONT_FILE = {"regular": "Regular", "medium": "Medium", "demi": "SemiBold", "heavy": "Bold", "xbold": "ExtraBold"}

# Geometry
MARGIN = 96
GAP = 40
COVER_W, COVER_H = 300, 440
RADIUS = 14
CAPTION_H = 78

# Light-card geometry, taken from the reference (cover width = 1 unit):
# margin .28, gap .07, banner height .72, banner radius .06, avatar .54.
CARD = {
    "cover_w": 300,
    "cover_h": 450,  # 2:3
    "margin": 88,
    "gap": 23,
    "radius": 16,
    "banner_h": 216,
    "banner_radius": 19,
    "banner_pad": 27,  # banner edge → avatar
    "avatar": 162,
    "text_gap": 34,  # avatar → text
    "font": 52,
    "line": 69,
    "chip_font": 44,
    "caption_h": 84,
    "caption_font": 30,
    "footer_font": 34,
    "header_gap": 21,  # banner → first row
    "logo": 0.085,  # mark height, relative to canvas width (reference: 62/732)
}


def logo_size(width: int) -> int:
    """StoryGraph mark height for a canvas of `width`."""
    return round(width * CARD["logo"])


def font(size: int, weight: str = "demi") -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_DIR / f"Poppins-{FONT_FILE[weight]}.ttf", size)


def _placeholder_cover(book: dict, size: tuple[int, int]) -> Image.Image:
    """Fallback cover tile when a book has no cover image or download fails."""
    w, h = size
    fill = THEME["banner"] or (18, 82, 88)
    tile = Image.new("RGB", size, fill)
    draw = ImageDraw.Draw(tile)
    pad = max(10, w // 12)
    f_t = font(max(12, w // 11), "demi")
    f_a = font(max(10, w // 14), "regular")
    words = (book.get("title") or "Untitled").split()
    lines: list[str] = []
    cur = ""
    for word in words:
        cand = f"{cur} {word}".strip()
        if draw.textlength(cand, font=f_t) <= w - 2 * pad:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = word
        if len(lines) >= 4:
            break
    if cur and len(lines) < 4:
        lines.append(cur)
    y = pad + h // 8
    line_h = int(f_t.size * 1.3)
    for line in lines:
        draw.text((pad, y), fit_text(draw, line, f_t, w - 2 * pad), font=f_t, fill=THEME["text"])
        y += line_h
    author = book.get("author") or ""
    if author:
        draw.text((pad, h - pad - f_a.size), fit_text(draw, author, f_a, w - 2 * pad), font=f_a, fill=THEME["muted"])
    return tile


def load_cover(book: dict, size: tuple[int, int]) -> Image.Image:
    """Download (cached under covers/<id>.jpg) and place a cover in a tile of
    `size` without cropping: the cover is scaled to fit and centred on a flat
    theme-coloured tile, so every cover is whole and every tile is identical."""
    cover_url = book.get("cover_url") or ""
    book_id = str(book.get("id") or "")
    im: Image.Image | None = None

    if cover_url and book_id:
        COVER_DIR.mkdir(parents=True, exist_ok=True)
        safe_id = re.sub(r"[^A-Za-z0-9._-]", "_", book_id) or "cover"
        path = COVER_DIR / f"{safe_id}.jpg"
        for attempt in range(2):
            try:
                if not path.exists():
                    path.write_bytes(fetch_cover(cover_url))
                with Image.open(path) as opened:
                    im = opened.convert("RGB")
                break
            except (RuntimeError, ValueError, OSError) as exc:
                if attempt == 0 and path.exists():
                    path.unlink(missing_ok=True)
                    continue
                print(
                    f"warning: could not load cover for {book.get('title', book_id)!r} ({exc}); using placeholder",
                    file=sys.stderr,
                )
    if im is None:
        return _placeholder_cover(book, size)

    tile = Image.new("RGB", size, THEME["tile_fill"])
    fg = ImageOps.contain(im, size, method=Image.Resampling.LANCZOS)
    tile.paste(fg, ((size[0] - fg.width) // 2, (size[1] - fg.height) // 2))
    return tile


# ---- drawing helpers -------------------------------------------------------


def gradient_bg(size: tuple[int, int], top: tuple[int, ...], bottom: tuple[int, ...]) -> Image.Image:
    """Vertical gradient built as a 1px-wide strip and stretched."""
    w, h = size
    strip = Image.new("RGB", (1, h))
    for y in range(h):
        t = y / max(h - 1, 1)
        strip.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(top, bottom, strict=True)))
    return strip.resize((w, h))


def text_size(draw: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont) -> tuple[int, int]:
    left, top, right, bottom = draw.textbbox((0, 0), text, font=f)
    return int(right - left), int(bottom - top)


def tracked_text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    f: ImageFont.FreeTypeFont,
    fill,
    tracking: float = 0,
    anchor: str = "la",
) -> int:
    """Draw text with extra letter-spacing; returns the drawn width."""
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=f, fill=fill, anchor=anchor)
        x += draw.textlength(ch, font=f) + tracking
    return int(x - tracking) if text else 0


def tracked_width(draw: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont, tracking: float) -> int:
    return int(sum(draw.textlength(c, font=f) for c in text) + tracking * max(len(text) - 1, 0))


def fit_text(draw: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont, max_w: int) -> str:
    """Truncate with an ellipsis so the text fits in max_w pixels."""
    if draw.textlength(text, font=f) <= max_w:
        return text
    ell = "…"
    while text and draw.textlength(text + ell, font=f) > max_w:
        text = text[:-1]
    return text.rstrip() + ell


def rounded(im: Image.Image, radius: int) -> Image.Image:
    mask = Image.new("L", im.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, im.width - 1, im.height - 1], radius, fill=255)
    im = im.convert("RGBA")
    im.putalpha(mask)
    return im


def hairline(im: Image.Image, radius: int) -> Image.Image:
    """Inset 2px stroke at 8% ink: keeps an all-white cover from dissolving
    into the white page, the one place the light card loses its edges."""
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, im.width - 1, im.height - 1], radius, outline=(0, 0, 0, 22), width=2)
    return im


STAR = "★"


def _star_parts(text: str) -> list[str | None]:
    """Split on STAR; None marks a star to be drawn as a polygon."""
    out: list[str | None] = []
    for i, chunk in enumerate(text.split(STAR)):
        if i:
            out.append(None)
        if chunk:
            out.append(chunk)
    return out


def _star_metrics(f: ImageFont.FreeTypeFont) -> tuple[float, float]:
    """(star box, gap after it) scaled off the font size."""
    return f.size * 0.62, f.size * 0.22


def star_line_width(draw: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont, tracking: float = 0) -> int:
    """Width of a STAR-bearing line once stars are drawn as polygons."""
    box, gap = _star_metrics(f)
    total = 0.0
    for part in _star_parts(text):
        total += (box + gap) if part is None else tracked_width(draw, part, f, tracking)
    return int(total)


def draw_star(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, fill) -> None:
    """Five-point star polygon centred on (cx, cy)."""
    pts = []
    for i in range(10):
        ang = -math.pi / 2 + i * math.pi / 5
        rad = r if i % 2 == 0 else r * 0.42
        pts.append((cx + rad * math.cos(ang), cy + rad * math.sin(ang)))
    draw.polygon(pts, fill=fill)


def draw_star_line(
    draw: ImageDraw.ImageDraw,
    cx: float,
    baseline: float,
    text: str,
    f: ImageFont.FreeTypeFont,
    fill,
    tracking: float = 0,
) -> None:
    """Draw a centred line whose STAR glyphs are polygons (Poppins has no
    U+2605, so a text glyph would render as tofu)."""
    box, gap = _star_metrics(f)
    x = cx - star_line_width(draw, text, f, tracking) / 2
    for part in _star_parts(text):
        if part is None:
            draw_star(draw, x + box / 2, baseline - box * 0.46, box / 2, fill)
            x += box + gap
        else:
            tracked_text(draw, (x, baseline), part, f, fill, tracking, anchor="ls")
            x += tracked_width(draw, part, f, tracking)


def cover_shadow_layer(size: tuple[int, int], boxes: list[tuple[int, int]], tile: tuple[int, int] = (COVER_W, COVER_H), radius: int = RADIUS) -> Image.Image:
    """One blurred rounded rect per cover position (soft drop shadow)."""
    tw_, th_ = tile
    pad, dy = THEME["shadow_pad"], THEME["shadow_dy"]
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for x, y in boxes:
        d.rounded_rectangle(
            [x - pad, y + dy, x + tw_ + pad, y + th_ + dy + pad], radius + pad, fill=THEME["shadow"]
        )
    return layer.filter(ImageFilter.GaussianBlur(THEME["shadow_blur"]))


# ---- avatar ----------------------------------------------------------------


def load_avatar(profile: dict | None, size: int) -> Image.Image | None:
    """Square, centre-cropped avatar from the file scrape.py cached, or None."""
    raw = (profile or {}).get("avatar_path") if isinstance(profile, dict) else None
    if not raw:
        return None
    path = Path(raw)
    if not path.exists() and not path.is_absolute():
        path = ROOT / path
    if not path.exists():
        return None
    try:
        with Image.open(path) as opened:
            im = opened.convert("RGB")
    except OSError:
        return None
    return ImageOps.fit(im, (size, size), method=Image.Resampling.LANCZOS)


def load_logo(size: int) -> Image.Image | None:
    """StoryGraph mark at `size`, tinted to the theme's ink colour. The shipped
    asset is black-on-transparent, so its alpha doubles as a stamp: the same
    file works on the white card and the dark poster."""
    if not LOGO_ENABLED:
        return None
    key = (STYLE, size)
    if key in LOGO_CACHE:
        return LOGO_CACHE[key]
    path = BRAND_DIR / LOGO_FILE
    if not path.exists():
        return None
    im = Image.open(path).convert("RGBA")
    bbox = im.getbbox()
    if bbox:
        im = im.crop(bbox)  # drop the asset's transparent padding
    im = ImageOps.contain(im, (size, size), method=Image.Resampling.LANCZOS)
    tinted = Image.new("RGBA", im.size, THEME["text"] + (255,))
    tinted.putalpha(im.getchannel("A"))
    LOGO_CACHE[key] = tinted
    return tinted


def draw_footer(
    img: Image.Image,
    left_x: int,
    right_x: int,
    bottom_y: int,
    text: str | None,
    f: ImageFont.FreeTypeFont,
    logo_size: int,
) -> None:
    """Brand footer: quiet site text on the left, StoryGraph mark on the right,
    both sitting on `bottom_y` (bottom of the text ink / of the mark)."""
    draw = ImageDraw.Draw(img)
    if text:
        b = draw.textbbox((0, 0), text, font=f, anchor="ls")
        draw.text((left_x, bottom_y - b[3]), text, font=f, fill=THEME["muted"], anchor="ls")
    logo = load_logo(logo_size)
    if logo is not None:
        img.alpha_composite(logo, (right_x - logo.width, bottom_y - logo.height))


def monogram(size: int, initial: str) -> Image.Image:
    """Fallback avatar: an accent disc with the first letter in white."""
    disc = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(disc)
    d.ellipse([0, 0, size - 1, size - 1], fill=THEME["accent"])
    f = font(int(size * 0.46), "demi")
    d.text((size / 2, size / 2), initial, font=f, fill=(255, 255, 255), anchor="mm")
    return disc


def circle(im: Image.Image) -> Image.Image:
    """Mask an image to a circle, antialiased via a 4x supersampled mask."""
    size = im.size[0]
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, size * 4 - 1, size * 4 - 1], fill=255)
    mask = mask.resize((size, size), Image.Resampling.LANCZOS)
    im = im.convert("RGBA")
    im.putalpha(mask)
    return im


def avatar_tile(profile: dict | None, user: str, size: int) -> Image.Image:
    """Circular avatar, or an initials disc when no picture is cached."""
    im = load_avatar(profile, size)
    if im is not None:
        return circle(im)
    return monogram(size, (user or "?")[:1].upper())


def book_ratings(books: list[dict]) -> list[float]:
    """The ratings that are actually present (StoryGraph leaves some blank)."""
    out = []
    for b in books:
        raw = b.get("rating")
        if raw is None or raw == "":
            continue
        try:
            out.append(float(raw))
        except (TypeError, ValueError):
            continue
    return out


def average_rating(books: list[dict]) -> float | None:
    """Mean of the present ratings, or None when none are rated."""
    vals = book_ratings(books)
    return sum(vals) / len(vals) if vals else None


# ---- light share card (reference style) ------------------------------------


def background(size: tuple[int, int]) -> Image.Image:
    """Flat page colour, or the vertical gradient for the dark style."""
    if THEME["bg_top"] is None:
        return Image.new("RGB", size, THEME["bg"])
    return gradient_bg(size, THEME["bg_top"], THEME["bg_bottom"])


def draw_banner(
    img: Image.Image,
    box: tuple[int, int, int, int],
    user: str,
    headline: str,
    chip: str | None,
    avatar: Image.Image | None,
    k: float = 1.0,
) -> None:
    """The pale rounded header: avatar, "@user's" on a quiet line, then the
    bold headline; an optional quiet right-aligned chip (the book count).
    `k` scales the card's type/padding metrics for bigger canvases."""
    c = CARD
    x0, y0, x1, y1 = box
    pad = round(c["banner_pad"] * k)
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle(box, round(c["banner_radius"] * k), fill=THEME["banner"] + (255,))
    if avatar is not None:
        layer.alpha_composite(avatar, (x0 + pad, y0 + (y1 - y0 - avatar.height) // 2))

    tx = x0 + pad + (avatar.width if avatar is not None else 0) + round(c["text_gap"] * k)
    f1 = font(round(c["font"] * k), "regular")
    f2 = font(round(c["font"] * k), "heavy")
    f_chip = font(round(c["chip_font"] * k), "medium") if chip else None
    chip_reserve = (d.textlength(chip, font=f_chip) + round(24 * k)) if (chip and f_chip) else 0
    max_text_w = max(40, int((x1 - pad) - tx - chip_reserve))

    line_h = round(c["line"] * k)
    top = y0 + ((y1 - y0) - 2 * line_h) / 2
    for i, (raw_text, f, fill) in enumerate(
        ((f"@{user}'s", f1, THEME["muted"]), (headline, f2, THEME["text"]))
    ):
        text = fit_text(d, raw_text, f, max_text_w)
        b = d.textbbox((0, 0), text, font=f, anchor="ls")
        d.text((tx, top + i * line_h + (line_h - (b[3] - b[1])) / 2 - b[1]), text, font=f, fill=fill, anchor="ls")

    if chip and f_chip:
        cb = d.textbbox((0, 0), chip, font=f_chip, anchor="rs")
        d.text(
            (x1 - pad, top + line_h * 1.5 - (cb[3] - cb[1]) / 2 - cb[1]),
            chip,
            font=f_chip,
            fill=THEME["muted"],
            anchor="rs",
        )
    img.alpha_composite(layer)


def draw_caption(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    cover_w: int,
    cover_h: int,
    book: dict,
    f_title: ImageFont.FreeTypeFont,
    f_author: ImageFont.FreeTypeFont,
    title_dy: int,
    author_dy: int,
) -> None:
    """Draw truncated title + author caption under a single cover."""
    title = fit_text(draw, book.get("title", ""), f_title, cover_w)
    draw.text((x + 2, y + cover_h + title_dy), title, font=f_title, fill=THEME["text"])
    author = fit_text(draw, book.get("author") or book.get("csv_authors") or "", f_author, cover_w)
    draw.text((x + 2, y + cover_h + author_dy), author, font=f_author, fill=THEME["muted"])


def build_card(
    books: list[dict],
    year: int,
    cols: int | None,
    title: str | None,
    captions: bool,
    out: Path,
    profile: dict | None,
    user: str,
) -> None:
    """White page, pale header banner, plain cover grid: the reference card."""
    c = CARD
    n = len(books)
    cols = cols or max(1, math.ceil(math.sqrt(n)))
    rows = -(-n // cols)
    cw, ch = c["cover_w"], c["cover_h"]
    row_h = ch + (c["caption_h"] if captions else 0)

    width = 2 * c["margin"] + cols * cw + (cols - 1) * c["gap"]
    banner_h = c["banner_h"]
    banner = (c["margin"], c["margin"], width - c["margin"], c["margin"] + banner_h)
    grid_y = banner[3] + c["header_gap"]
    footer_h = c["footer_font"] + 24
    logo_h = logo_size(width)  # reference: the mark is ~8.5% of the width
    footer_block = max(logo_h, footer_h)
    height = grid_y + rows * row_h + (rows - 1) * c["gap"] + footer_block + c["margin"]

    img = background((width, height)).convert("RGBA")
    draw_banner(
        img,
        banner,
        user,
        title or f"{year} Reads",
        f"{n} book{'s' if n != 1 else ''}",
        avatar_tile(profile, user, c["avatar"]),
    )

    positions = []
    for i in range(n):
        r, col = divmod(i, cols)
        positions.append((c["margin"] + col * (cw + c["gap"]), grid_y + r * (row_h + c["gap"])))

    img = Image.alpha_composite(img, cover_shadow_layer(img.size, positions, (cw, ch), c["radius"]))
    draw = ImageDraw.Draw(img) if captions else None
    f_t = font(c["caption_font"], "demi") if captions else None
    f_a = font(int(c["caption_font"] * 0.86), "regular") if captions else None
    for b, (x, y) in zip(books, positions, strict=True):
        img.alpha_composite(hairline(rounded(load_cover(b, (cw, ch)), c["radius"]), c["radius"]), (x, y))
        if captions and draw is not None and f_t is not None and f_a is not None:
            draw_caption(draw, x, y, cw, ch, b, f_t, f_a, 16, 52)

    # Quiet footer: site + year bottom-left, StoryGraph mark bottom-right.
    draw_footer(
        img,
        c["margin"],
        width - c["margin"],
        height - c["margin"],
        f"thestorygraph.com · {year}",
        font(c["footer_font"], "regular"),
        logo_h,
    )

    img.convert("RGB").save(out, quality=95)
    print(f"wrote {out} ({width}x{height}, {n} books, {cols}x{rows} grid, light card)")


# ---- renderers ------------------------------------------------------------


def _fit_font_size(draw: ImageDraw.ImageDraw, text: str, start: int, minimum: int, weight: str, max_w: int) -> ImageFont.FreeTypeFont:
    size = start
    while size > minimum and draw.textlength(text, font=font(size, weight)) > max_w:
        size -= 10
    return font(size, weight)


def render_header(draw: ImageDraw.ImageDraw, width: int, n: int, year: int, title: str | None) -> int:
    """Draw the header (accent rule + kicker, two-tone headline, subtitle),
    placing each line by its real ink bounds; returns its height."""
    x = MARGIN
    y = MARGIN
    max_w = max(200, width - 2 * MARGIN)

    kick = "STORYGRAPH WRAPPED"
    kick_size = 30
    while kick_size > 16 and 56 + 26 + tracked_width(draw, kick, font(kick_size, "demi"), 6) > max_w:
        kick_size -= 2
    f_kick = font(kick_size, "demi")
    kb = draw.textbbox((0, 0), kick, font=f_kick, anchor="la")
    ky = y - kb[1]
    draw.rounded_rectangle([x, ky + 10, x + 56, ky + 18], 4, fill=THEME["accent"])
    tracked_text(draw, (x + 56 + 26, ky), kick, f_kick, THEME["accent"], 6)
    y = int(ky + kb[3]) + 36  # kicker → headline

    headline = title or f"{n} books"
    f_big = _fit_font_size(draw, headline, 300, 60, "heavy", max_w)
    if draw.textlength(headline, font=f_big) > max_w:
        headline = fit_text(draw, headline, f_big, max_w)
    hb = draw.textbbox((0, 0), headline, font=f_big, anchor="ls")
    base = y - hb[1]  # baseline so the ink top sits at y
    # Two-tone headline: the number in accent, the rest in text colour.
    num = f"{n} "
    if headline.startswith(num):
        w_num = draw.textlength(num, font=f_big)
        draw.text((x, base), num, font=f_big, fill=THEME["accent"], anchor="ls")
        draw.text((x + w_num, base), headline[len(num) :], font=f_big, fill=THEME["text"], anchor="ls")
    else:
        draw.text((x, base), headline, font=f_big, fill=THEME["text"], anchor="ls")
    y = int(base + hb[3]) + 64  # headline → subtitle: let the big type breathe

    sub = f"read in {year}"
    f_sub = _fit_font_size(draw, sub, 64, 24, "regular", max_w)
    sb = draw.textbbox((0, 0), sub, font=f_sub, anchor="ls")
    base = y - sb[1]
    draw.text((x, base), sub, font=f_sub, fill=THEME["muted"], anchor="ls")
    y = int(base + sb[3]) + 72  # subtitle → grid
    return y


def build_wall(books: list[dict], year: int, cols: int, title: str | None, captions: bool, out: Path) -> None:
    rows = (len(books) + cols - 1) // cols
    row_h = COVER_H + (CAPTION_H if captions else 0)
    width = MARGIN * 2 + cols * COVER_W + (cols - 1) * GAP
    logo_h = logo_size(width)

    # Measure the header (and the footer text) on a scratch canvas so the final
    # height is known upfront — the mark must not land on the last cover row.
    f_foot = font(22, "regular")
    scratch = ImageDraw.Draw(Image.new("RGB", (width, 1)))
    header_h = render_header(scratch, width, len(books), year, title)
    footer_h = max(logo_h, text_size(scratch, f"thestorygraph.com · {year}", f_foot)[1])
    height = header_h + rows * row_h + (rows - 1) * GAP + 32 + footer_h + MARGIN

    img = background((width, height)).convert("RGBA")
    render_header(ImageDraw.Draw(img), width, len(books), year, title)

    positions = []
    for i in range(len(books)):
        r, c = divmod(i, cols)
        x = MARGIN + c * (COVER_W + GAP)
        y = header_h + r * (row_h + GAP)
        positions.append((x, y))

    img = Image.alpha_composite(img, cover_shadow_layer(img.size, positions))

    f_title = font(25, "demi")
    f_author = font(21, "regular")
    draw = ImageDraw.Draw(img)
    for b, (x, y) in zip(books, positions, strict=True):
        img.alpha_composite(rounded(load_cover(b, (COVER_W, COVER_H)), RADIUS), (x, y))
        if captions:
            draw_caption(draw, x, y, COVER_W, COVER_H, b, f_title, f_author, 14, 46)

    # Quiet footer: site + year at the left, StoryGraph mark at the right.
    draw_footer(
        img,
        MARGIN,
        width - MARGIN,
        height - MARGIN,
        f"thestorygraph.com · {year}",
        f_foot,
        logo_h,
    )

    img.convert("RGB").save(out, quality=95)
    print(f"wrote {out} ({width}x{height}, {len(books)} books, {cols}x{rows} grid)")


STORY_SIZE = (1080, 1920)  # 9:16 Instagram Story
STORY_SCALE = 2  # render at 2x; Instagram downscales
STORY_MARGIN = 20  # side margin only (2x) — safe zones handle top/bottom
STORY_GAP = 16


def best_grid(
    cells: int, canvas: tuple[int, int], margin: int, gap: int, reserve_y: int = 0, aspect: float = COVER_H / COVER_W
) -> tuple[int, int, int, int]:
    """Pick (cols, rows, tile_w, tile_h) that makes the largest tiles of
    `aspect` (h/w) fitting `cells` inside the canvas; tiles are limited by both
    dimensions. `reserve_y` is vertical space the grid may not use (header,
    safe zones). Candidates are visited fewest-columns first (rows from
    `cells` down to 1) and a later, wider layout only wins if its tiles are
    >2% taller, so covers stay as big as possible."""
    if cells <= 0:
        raise ValueError("cells must be positive")
    W, H = canvas
    for g in (gap, max(2, gap // 2), 0):
        best = (1, cells, 0, 0)
        for rows in range(cells, 0, -1):
            cols = -(-cells // rows)
            by_h = (H - 2 * margin - reserve_y - (rows - 1) * g) // rows
            by_w = int((W - 2 * margin - (cols - 1) * g) / cols * aspect)
            tile_h = min(by_h, by_w)
            tile_w = int(tile_h / aspect)
            grid_w = cols * tile_w + (cols - 1) * g
            if tile_h > 0 and tile_w > 0 and grid_w <= W - 2 * margin and tile_h >= best[3] * 1.02:
                best = (cols, rows, tile_w, tile_h)
        if best[2] > 0 and best[3] > 0:
            return best
    raise ValueError(f"canvas {canvas} too small for {cells} covers")


def draw_story_header(
    draw: ImageDraw.ImageDraw,
    canvas_w: int,
    y: int,
    n: int,
    year: int,
    ratings: list[float],
    title: str | None = None,
) -> int:
    """StoryGraph-style header: centred tracked kicker, a two-tone headline
    ("35" in accent, "books" in text) and one quiet stats line. Every line is
    placed by its real ink bounds, so spacing is independent of the font's
    font-box metrics. Returns the vertical space used."""
    cx = canvas_w / 2
    y_top = y
    max_w = canvas_w - 2 * STORY_MARGIN * STORY_SCALE

    f_kick = font(30, "demi")
    kick = f"STORYGRAPH WRAPPED  ·  {year}"
    kw = tracked_width(draw, kick, f_kick, 6)
    kb = draw.textbbox((0, 0), kick, font=f_kick, anchor="la")
    tracked_text(draw, (cx - kw / 2, y - kb[1]), kick, f_kick, THEME["accent"], 6)
    y = int(y - kb[1] + kb[3]) + 40

    headline = title or f"{n} books"
    f_big = _fit_font_size(draw, headline, 200, 60, "heavy", max_w)
    if draw.textlength(headline, font=f_big) > max_w:
        headline = fit_text(draw, headline, f_big, max_w)
    num = f"{n} "
    if headline.startswith(num):
        rest = headline[len(f"{n}") :]
        w_num = draw.textlength(f"{n}", font=f_big)
        w_rest = draw.textlength(rest, font=f_big)
        nb = draw.textbbox((0, 0), f"{n}", font=f_big, anchor="ls")
        rb = draw.textbbox((0, 0), rest, font=f_big, anchor="ls")
        base = y - min(nb[1], rb[1])
        x = cx - (w_num + w_rest) / 2
        draw.text((x, base), f"{n}", font=f_big, fill=THEME["accent"], anchor="ls")
        draw.text((x + w_num, base), rest, font=f_big, fill=THEME["text"], anchor="ls")
        y = int(base + max(nb[3], rb[3])) + 30
    else:
        hb = draw.textbbox((0, 0), headline, font=f_big, anchor="ls")
        base = y - hb[1]
        draw.text((cx, base), headline, font=f_big, fill=THEME["text"], anchor="ms")
        y = int(base + hb[3]) + 30

    f_sub = font(46, "regular")
    sub = f"read in {year}  ·  ★ {sum(ratings) / len(ratings):.1f} average rating" if ratings else f"read in {year}"
    sb = draw.textbbox((0, 0), sub.replace(STAR, ""), font=f_sub, anchor="ls")
    base = y - sb[1]
    draw_star_line(draw, cx, base, sub, f_sub, THEME["muted"])
    y = int(base + sb[3]) + 48
    return y - y_top


STORY_SAFE_TOP = 250  # Instagram profile bar (2x)
STORY_SAFE_BOTTOM = 360  # Instagram reply bar (2x)


def story_header_height(n: int, year: int, ratings: list[float], title: str | None = None) -> int:
    """Measure the header on a scratch canvas (text metrics don't need one)."""
    scratch = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
    return draw_story_header(scratch, STORY_SIZE[0] * STORY_SCALE, 0, n, year, ratings, title)


def build_story(
    books: list[dict],
    year: int,
    out: Path,
    profile: dict | None = None,
    user: str = "",
    title: str | None = None,
) -> None:
    """Instagram Story (9:16): header with the count, then a pure cover grid
    (N covers, no spare cells), then an average-rating line."""
    if STYLE == "light":
        return build_story_light(books, year, out, profile, user, title)
    canvas = (STORY_SIZE[0] * STORY_SCALE, STORY_SIZE[1] * STORY_SCALE)
    margin, gap = STORY_MARGIN * STORY_SCALE, STORY_GAP * STORY_SCALE
    n = len(books)
    ratings = book_ratings(books)
    header_h = story_header_height(n, year, ratings, title)
    logo_h = logo_size(canvas[0])
    reserved = header_h + STORY_SAFE_TOP + STORY_SAFE_BOTTOM + logo_h
    cols, rows, tw, th = best_grid(n, canvas, margin, gap, reserved)

    grid_w = cols * tw + (cols - 1) * gap
    grid_h = rows * th + (rows - 1) * gap
    x0 = (canvas[0] - grid_w) // 2
    # Header just under the profile bar; grid centred in the remaining room,
    # so the title keeps breathing space above and below it.
    y0 = STORY_SAFE_TOP
    safe_h = canvas[1] - STORY_SAFE_TOP - STORY_SAFE_BOTTOM
    grid_y = y0 + header_h + (safe_h - header_h - grid_h) // 2

    img = gradient_bg(canvas, THEME["bg_top"], THEME["bg_bottom"]).convert("RGBA")
    draw = ImageDraw.Draw(img)
    draw_story_header(draw, canvas[0], y0, n, year, ratings, title)

    positions = []
    for i in range(n):
        r, c = divmod(i, cols)
        positions.append((x0 + c * (tw + gap), grid_y + r * (th + gap)))

    img = Image.alpha_composite(img, cover_shadow_layer(img.size, positions, (tw, th)))
    for b, (x, y) in zip(books, positions, strict=True):
        img.alpha_composite(rounded(load_cover(b, (tw, th)), max(RADIUS, tw // 14)), (x, y))

    draw_footer(img, margin, canvas[0] - margin, canvas[1] - STORY_SAFE_BOTTOM, None, font(24), logo_h)

    img.convert("RGB").save(out, quality=95)
    print(f"wrote {out} ({canvas[0]}x{canvas[1]}), {cols}x{rows} grid of {n} covers, tiles {tw}x{th}")


def build_story_light(
    books: list[dict],
    year: int,
    out: Path,
    profile: dict | None,
    user: str,
    title: str | None = None,
) -> None:
    """Story version of the reference card: same banner, white page, grid, and
    one quiet stats line at the bottom."""
    W, H = STORY_SIZE[0] * STORY_SCALE, STORY_SIZE[1] * STORY_SCALE
    n = len(books)
    margin = round(W * 0.041)  # 30/732, as in the reference
    k = round(W * 0.153) / CARD["banner_h"]  # banner height drives the type scale
    banner_h = round(CARD["banner_h"] * k)
    gap = round(W * 0.016)

    ratings = book_ratings(books)
    f_stat = font(round(W * 0.019), "regular")
    scratch = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
    stat = (
        f"{n} book{'s' if n != 1 else ''} read in {year}  ·  ★ {sum(ratings) / len(ratings):.1f} average"
        if ratings
        else f"{n} book{'s' if n != 1 else ''} read in {year}"
    )
    sb = scratch.textbbox((0, 0), stat.replace(STAR, ""), font=f_stat, anchor="ls")
    stat_h = int(sb[3] - sb[1])

    logo_h = logo_size(W)
    footer_block = max(stat_h, logo_h)
    footer_h = footer_block + round(W * 0.02)
    canvas = (W, H)
    reserved = STORY_SAFE_TOP + banner_h + round(CARD["header_gap"] * k) * 2 + STORY_SAFE_BOTTOM + footer_h
    cols, rows, tw, th = best_grid(
        n, canvas, margin, gap, reserved, aspect=CARD["cover_h"] / CARD["cover_w"]
    )

    grid_w = cols * tw + (cols - 1) * gap
    grid_h = rows * th + (rows - 1) * gap
    x0 = (W - grid_w) // 2
    y0 = STORY_SAFE_TOP
    banner = (margin, y0, W - margin, y0 + banner_h)
    grid_y = banner[3] + round(CARD["header_gap"] * k)
    # Centre the grid in whatever room is left between banner and stats line.
    free = (H - STORY_SAFE_BOTTOM - footer_h) - grid_y
    grid_y += max(0, (free - grid_h) // 2)

    img = background(canvas).convert("RGBA")
    draw_banner(
        img,
        banner,
        user,
        title or f"{year} Reads",
        f"{n} book{'s' if n != 1 else ''}",
        avatar_tile(profile, user, round(CARD["avatar"] * k)),
        k=k,
    )

    positions = []
    for i in range(n):
        r, c = divmod(i, cols)
        positions.append((x0 + c * (tw + gap), grid_y + r * (th + gap)))

    radius = round(tw * CARD["radius"] / CARD["cover_w"])
    img = Image.alpha_composite(img, cover_shadow_layer(img.size, positions, (tw, th), radius))
    for b, (x, y) in zip(books, positions, strict=True):
        tile = rounded(load_cover(b, (tw, th)), radius)
        img.alpha_composite(hairline(tile, radius), (x, y))

    draw = ImageDraw.Draw(img)
    footer_bottom = H - STORY_SAFE_BOTTOM
    # Stats line centred on the band, mark flush right on the same band.
    draw_star_line(draw, W / 2, footer_bottom - footer_block / 2 - (sb[1] + sb[3]) / 2, stat, f_stat, THEME["muted"])
    draw_footer(img, margin, W - margin, footer_bottom, None, f_stat, logo_h)

    img.convert("RGB").save(out, quality=95)
    print(f"wrote {out} ({W}x{H}), {cols}x{rows} grid of {n} covers, tiles {tw}x{th}, light card")


def build_count(books: list[dict], year: int, out: Path, profile: dict | None = None, user: str = "") -> None:
    """4:5 share image: the book count, standalone."""
    if not books:
        raise ValueError("books must not be empty")
    if STYLE == "light":
        return build_count_light(books, year, out, profile, user)
    w, h = 1080, 1350  # 4:5, Instagram-friendly
    n = len(books)

    # Background: a mosaic of the covers, blurred and darkened.
    tile_w, tile_h = 270, 396
    mosaic = Image.new("RGB", (w, h), THEME["bg_bottom"])
    cols_m = w // tile_w + 1
    rows_m = h // tile_h + 1
    for i in range(cols_m * rows_m):
        b = books[i % n]
        r, c = divmod(i, cols_m)
        mosaic.paste(load_cover(b, (tile_w, tile_h)), (c * tile_w, r * tile_h))
    mosaic = mosaic.filter(ImageFilter.GaussianBlur(10))
    overlay = Image.new("RGBA", (w, h), THEME["bg_bottom"] + (0,))
    overlay_alpha = Image.new("L", (w, h), 180)
    mosaic = Image.alpha_composite(mosaic.convert("RGBA"), Image.merge("RGBA", (*overlay.split()[:3], overlay_alpha)))

    img = mosaic
    draw = ImageDraw.Draw(img)

    # Thin accent frame.
    draw.rectangle([0, 0, w, 18], fill=THEME["accent"])
    draw.rectangle([0, h - 18, w, h], fill=THEME["accent"])

    f_kick = font(34, "demi")
    f_big = font(620, "heavy")
    f_label = font(76, "demi")
    f_sub = font(42, "regular")
    f_stat = font(30, "demi")

    def centered(text: str, f: ImageFont.FreeTypeFont, y: int, fill, tracking: float = 0) -> None:
        tw = tracked_width(draw, text, f, tracking)
        tracked_text(draw, ((w - tw) / 2, y), text, f, fill, tracking)

    avg = average_rating(books)

    centered("STORYGRAPH WRAPPED", f_kick, 120, THEME["accent"], 8)
    centered(str(n), f_big, 205, THEME["text"])
    centered("BOOKS", f_label, 880, THEME["accent"], 14)
    centered(f"read in {year}", f_sub, 985, THEME["muted"])
    if avg is not None:
        rating = f"★ {avg:.1f} average rating"
        rb = draw.textbbox((0, 0), rating.replace(STAR, ""), font=f_stat, anchor="ls")
        draw_star_line(draw, w / 2, 1070 - rb[1], rating, f_stat, THEME["text"], 2)

    draw_footer(
        img,
        56,
        w - 56,
        h - 18 - 44,
        f"thestorygraph.com · {year}",
        font(26, "regular"),
        logo_size(w),
    )

    img.convert("RGB").save(out, quality=95)
    print(f"wrote {out} ({w}x{h})")


class _Line:
    """One stacked line on the count card, with its measured ink bounds."""

    __slots__ = ("fill", "font", "gap_after", "ink_bottom", "ink_top", "text", "tracking")

    def __init__(
        self,
        text: str,
        font: ImageFont.FreeTypeFont,
        fill: tuple[int, int, int],
        tracking: float,
        gap_after: int,
    ) -> None:
        self.text = text
        self.font = font
        self.fill = fill
        self.tracking = tracking
        self.gap_after = gap_after
        self.ink_top = 0.0
        self.ink_bottom = 0.0


def build_count_light(books: list[dict], year: int, out: Path, profile: dict | None, user: str) -> None:
    """Same card language as build_card, but the only content is the count:
    header banner, then a big number over a quiet label, vertically centred."""
    w, h = 1080, 1350
    n = len(books)
    avg = average_rating(books)
    margin = 44
    banner_h = 165

    img = Image.new("RGBA", (w, h), THEME["bg"] + (255,))
    draw_banner(
        img,
        (margin, margin, w - margin, margin + banner_h),
        user,
        f"{year} Reads",
        None,
        avatar_tile(profile, user, round(CARD["avatar"] * banner_h / CARD["banner_h"])),
        k=banner_h / CARD["banner_h"],
    )
    draw = ImageDraw.Draw(img)

    # The number must fit the page: shrink for 3- and 4-digit years of reading.
    size = 520
    while size > 120 and draw.textlength(str(n), font=font(size, "heavy")) > w - 2 * margin - 2 * 60:
        size -= 20
    rows = [
        _Line(str(n), font(size, "heavy"), THEME["text"], 0, 92),
        _Line("BOOKS", font(74, "demi"), THEME["accent"], 14, 44),
        _Line(f"read in {year}", font(44, "regular"), THEME["muted"], 0, 34),
    ]
    if avg is not None:
        rows.append(_Line(f"★ {avg:.1f} average rating", font(36, "demi"), THEME["text"], 2, 0))

    f_foot = font(30, "regular")
    foot = f"thestorygraph.com · {year}"
    foot_h = text_size(draw, foot, f_foot)[1]
    logo_h = logo_size(w)
    footer_block = max(foot_h, logo_h)

    # Stack the rows by their real ink bounds, so the block height is exact and
    # it can be centred between the banner and the footer.
    for row in rows:
        b = draw.textbbox((0, 0), row.text.replace(STAR, ""), font=row.font, anchor="ls")
        row.ink_top, row.ink_bottom = b[1], b[3]
    top = margin + banner_h
    bottom = h - margin - footer_block - 40
    block = sum(r.ink_bottom - r.ink_top for r in rows) + sum(r.gap_after for r in rows[:-1])

    y = top + max(0, (bottom - top - block) // 2)
    for row in rows:
        draw_star_line(draw, w / 2, y - row.ink_top, row.text, row.font, row.fill, row.tracking)
        y += (row.ink_bottom - row.ink_top) + row.gap_after

    draw_footer(img, margin, w - margin, h - margin, foot, f_foot, logo_h)

    img.convert("RGB").save(out, quality=95)
    print(f"wrote {out} ({w}x{h}, {n} books, light card)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("matched", help="matched.json from match.py")
    ap.add_argument("--year", type=int, required=True)
    ap.add_argument("--style", choices=sorted(THEMES), default="light", help="light share card (default) or dark poster")
    ap.add_argument("--cols", type=int, help="grid columns (light: square-ish by default; dark: 7)")
    ap.add_argument("--title", help="headline; default '<N> books' (dark) / '<year> Reads' (light)")
    ap.add_argument("--captions", action="store_true", help="show title/author under covers (off by default)")
    ap.add_argument("--profile", default="profile.json", help="profile.json from scrape.py (username + avatar)")
    ap.add_argument("--no-logo", action="store_true", help="omit the StoryGraph mark from the footer")
    ap.add_argument("--user", help="username for the header, if profile.json is missing")
    ap.add_argument("--wall", default="wrapped_wall.png")
    ap.add_argument("--story", metavar="PATH", const="wrapped_story.png", nargs="?", help="also render an Instagram Story (9:16) mosaic to PATH")
    ap.add_argument("--count", default="wrapped_count.png")
    args = ap.parse_args()

    if args.cols is not None and args.cols < 1:
        ap.error("--cols must be at least 1")

    use_style(args.style)
    global LOGO_ENABLED
    LOGO_ENABLED = not args.no_logo

    try:
        books = json.loads(Path(args.matched).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"{args.matched}: {exc}") from None
    if not isinstance(books, list) or not all(isinstance(b, dict) for b in books):
        raise SystemExit(f"{args.matched}: expected a JSON array of book objects")
    if not books:
        raise SystemExit(f"{args.matched}: no books for {args.year} — nothing to render")

    profile = None
    profile_path = Path(args.profile)
    if profile_path.exists():
        try:
            loaded = json.loads(profile_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            print(f"warning: {args.profile} is not valid JSON; header will use initials", file=sys.stderr)
        else:
            if isinstance(loaded, dict):
                profile = loaded
            else:
                print(f"warning: {args.profile} must be a JSON object; header will use initials", file=sys.stderr)
    user = args.user or (profile or {}).get("username") or "reader"

    if STYLE == "light":
        build_card(books, args.year, args.cols, args.title, args.captions, Path(args.wall), profile, user)
    else:
        build_wall(books, args.year, args.cols or 7, args.title, args.captions, Path(args.wall))
    build_count(books, args.year, Path(args.count), profile, user)
    if args.story is not None:
        build_story(books, args.year, Path(args.story), profile, user, args.title)


if __name__ == "__main__":
    main()
