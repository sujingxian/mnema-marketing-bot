"""Hand-written journal page, rendered to look like a phone photo of a notebook on a desk.

Everything is generated (no photos): desk, page, paper grain, wobbly hand-ruled table, gel-pen
handwriting with per-letter jitter, perspective, light falloff, sensor noise.

    page = {"title": "FEELING CHECK-IN", "date": "04 / 09",
            "cols": ["what happened", "what i felt", "what i needed"],
            "rows": [["everyone was talking", "still alone", "to feel seen"], ...],
            "note": ["maybe loneliness isn't being alone.", "maybe it's not being known."]}
    render(page, out_jpg, seed=3, style="black")
"""
from __future__ import annotations

import math
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .. import gfx

W, H = 1080, 1920
PW, PH = 1000, 1500            # page canvas before perspective (drawn at 1x, fine detail is enough)

STYLES = {
    # page colour, ink colour, ink alpha, desk base colour
    "black": ((22, 22, 23), (238, 236, 232), 235, (30, 30, 31)),
    "cream": ((236, 229, 214), (30, 34, 52), 225, (88, 66, 48)),
    "kraft": ((196, 168, 128), (34, 30, 28), 230, (40, 38, 40)),
}

_fonts: dict = {}


def hand(size: int, weight: str = "Regular") -> ImageFont.FreeTypeFont:
    key = (size, weight)
    if key not in _fonts:
        f = ImageFont.truetype(str(gfx.FONTS / "Caveat.ttf"), size)
        try:
            f.set_variation_by_name(weight)
        except Exception:
            pass
        _fonts[key] = f
    return _fonts[key]


# ---------- noise / texture ----------

def _noise(w, h, scale, rng, octaves=3):
    """Smooth value noise in [0,1], built from upscaled random grids."""
    acc = np.zeros((h, w), np.float32)
    amp, tot = 1.0, 0.0
    for o in range(octaves):
        s = max(2, int(scale * (2 ** o)))
        g = rng.random((max(2, h // s + 2), max(2, w // s + 2))).astype(np.float32)
        im = Image.fromarray((g * 255).astype(np.uint8)).resize((w, h), Image.BICUBIC)
        acc += amp * (np.asarray(im, np.float32) / 255)
        tot += amp
        amp *= 0.5
    return acc / tot


def _desk(base, rng):
    """Wood-ish desk: streaks along x, warm light from the top-left."""
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    streak = _noise(W, H, 6, rng, 2)
    grain = np.sin((y / H * 40 + streak * 9) * math.pi) * 0.5 + 0.5
    fine = rng.random((H, W)).astype(np.float32)
    shade = 0.55 + 0.45 * grain * 0.35 + fine * 0.06
    light = 1.15 - 0.55 * np.clip(((x / W - 0.2) ** 2 + (y / H - 0.15) ** 2) ** 0.5, 0, 1)
    arr = np.stack([np.full((H, W), c, np.float32) for c in base], -1)
    arr = arr * (shade * light)[..., None]
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


def _paper(color, rng):
    """Page with fibre grain, faint ruled lines, slight uneven exposure."""
    tex = _noise(PW, PH, 3, rng, 3)
    fine = rng.random((PH, PW)).astype(np.float32)
    k = 1 + (tex - 0.5) * 0.10 + (fine - 0.5) * 0.05
    arr = np.stack([np.full((PH, PW), c, np.float32) for c in color], -1) * k[..., None]
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).convert("RGBA")
    d = ImageDraw.Draw(img)
    if sum(color) > 600:                       # cream: faint dot grid, like a bullet journal
        for yy in range(40, PH - 20, 40):
            for xx in range(30, PW - 20, 40):
                d.ellipse([xx - 1.6, yy - 1.6, xx + 1.6, yy + 1.6], fill=(90, 90, 100, 70))
    return img


# ---------- hand drawing ----------

def _wobbly(d, p0, p1, fill, width, rng, amp=1.6):
    """Hand-ruled line: slight bow + jitter, a little overshoot at the ends."""
    (x0, y0), (x1, y1) = p0, p1
    n = max(8, int(math.hypot(x1 - x0, y1 - y0) / 18))
    bow = rng.uniform(-3, 3)
    over = rng.uniform(-6, 10)
    L = math.hypot(x1 - x0, y1 - y0) or 1
    ux, uy = (x1 - x0) / L, (y1 - y0) / L
    x0, y0 = x0 - ux * rng.uniform(-4, 8), y0 - uy * rng.uniform(-4, 8)
    x1, y1 = x1 + ux * over, y1 + uy * over
    pts = []
    off = 0.0
    for i in range(n + 1):
        t = i / n
        off = off * 0.7 + rng.uniform(-amp, amp)
        b = math.sin(t * math.pi) * bow + off
        pts.append((x0 + (x1 - x0) * t - uy * b, y0 + (y1 - y0) * t + ux * b))
    w = width
    for a, b in zip(pts, pts[1:]):
        d.line([a, b], fill=fill, width=max(1, int(round(w))))
        w = min(width + 1, max(width - 1, w + rng.uniform(-0.4, 0.4)))


def _write(layer, xy, text, size, ink, rng, spacing=0, weight="Regular", max_w=None, anchor="l"):
    """Write text letter by letter with baseline drift, size wobble and tiny rotations.
    Returns the width used. Shrinks to max_w if given."""
    f = hand(size, weight)
    natural = sum(f.getlength(c) + spacing for c in text)
    if max_w and natural > max_w:
        size = max(18, int(size * max_w / natural))
        f = hand(size, weight)
        natural = sum(f.getlength(c) + spacing for c in text)
    x, y = xy
    if anchor == "c":
        x -= natural / 2
    elif anchor == "r":
        x -= natural
    drift = 0.0
    slope = rng.uniform(-0.012, 0.012)
    start = x
    for c in text:
        if c == " ":
            x += f.getlength(" ") * rng.uniform(0.85, 1.25) + spacing
            continue
        s = max(14, int(size * rng.uniform(0.94, 1.06)))
        fc = hand(s, weight)
        cw = fc.getlength(c)
        box = int(s * 1.9)
        g = Image.new("L", (box, box), 0)
        ImageDraw.Draw(g).text((box * 0.25, box * 0.2), c, font=fc, fill=255)
        g = g.rotate(rng.uniform(-4, 4), resample=Image.BICUBIC, center=(box * 0.25 + cw / 2, box * 0.6))
        drift = drift * 0.8 + rng.uniform(-1.2, 1.2)
        yy = y + drift + (x - start) * slope
        col = Image.new("RGBA", (box, box), ink[:3] + (0,))
        a = np.asarray(g, np.float32) / 255 * ink[3] * rng.uniform(0.86, 1.0)
        col.putalpha(Image.fromarray(a.astype(np.uint8)))
        layer.alpha_composite(col, (int(x - box * 0.25), int(yy - box * 0.2)))
        x += cw + spacing
    return x - start


# ---------- page ----------

def _draw_page(page, style, rng, nrng) -> Image.Image:
    pcol, ink_rgb, ink_a, _ = STYLES[style]
    img = _paper(pcol, nrng)
    ink = Image.new("RGBA", (PW, PH), (0, 0, 0, 0))
    d = ImageDraw.Draw(ink)
    INK = ink_rgb + (ink_a,)
    mL, mR = 70, PW - 70

    # header
    _write(ink, (mL + 8, 70), page.get("title", "FEELING NOTE").upper(), 60, INK, rng, spacing=7, max_w=mR - mL - 150)
    if page.get("date"):
        _write(ink, (mR - 8, 128), page["date"], 34, INK, rng, spacing=2, anchor="r")

    if page.get("type") == "list":
        return _list_page(page, img, ink, d, INK, rng, nrng)
    cols, rows = page["cols"], page["rows"]
    n = len(cols)
    top = 200
    head_h = 92
    row_h = 170 if len(rows) >= 4 else 200
    bottom = top + head_h + row_h * len(rows)
    xs = [mL + (mR - mL) * i / n for i in range(n + 1)]
    lw = 3
    # outer box + rules
    _wobbly(d, (mL, top), (mR, top), INK, lw, rng)
    _wobbly(d, (mL, bottom), (mR, bottom), INK, lw, rng)
    _wobbly(d, (mL, top + head_h), (mR, top + head_h), INK, lw, rng)
    for x in xs:
        _wobbly(d, (x, top), (x, bottom), INK, lw, rng)
    for i, c in enumerate(cols):
        cx = (xs[i] + xs[i + 1]) / 2
        _write(ink, (cx, top + 22), c.upper(), 34, INK, rng, spacing=3, anchor="c",
               max_w=(xs[i + 1] - xs[i]) - 30)
    for r, row in enumerate(rows):
        y = top + head_h + r * row_h + row_h * 0.5 - 30
        for i, cell in enumerate(row):
            lines = cell if isinstance(cell, list) else _wrap(cell, 50, xs[i + 1] - xs[i] - 34)
            lines = lines[:2]
            for k, ln in enumerate(lines):
                _write(ink, (xs[i] + 18 + rng.uniform(-3, 6), y + k * 52 - (len(lines) - 1) * 26), ln,
                       50, INK, rng, max_w=xs[i + 1] - xs[i] - 28)

    # bottom note in a hand-drawn box
    note = page.get("note") or []
    if note:
        ny = bottom + 80
        nh = 80 + 70 * len(note)
        bx0, bx1 = mL + 60, mR - 60
        _wobbly(d, (bx0, ny), (bx1, ny), INK, lw, rng)
        _wobbly(d, (bx0, ny + nh), (bx1, ny + nh), INK, lw, rng)
        _wobbly(d, (bx0, ny), (bx0, ny + nh), INK, lw, rng)
        _wobbly(d, (bx1, ny), (bx1, ny + nh), INK, lw, rng)
        for k, ln in enumerate(note):
            _write(ink, ((bx0 + bx1) / 2, ny + 40 + k * 70), ln, 52, INK, rng, anchor="c",
                   max_w=bx1 - bx0 - 50)

    # ink sits in the paper: soften + uneven pressure
    a = np.asarray(ink.split()[3], np.float32)
    press = 0.82 + 0.18 * _noise(PW, PH, 30, nrng, 2)
    ink.putalpha(Image.fromarray(np.clip(a * press, 0, 255).astype(np.uint8)))
    ink = ink.filter(ImageFilter.GaussianBlur(0.7))
    img.alpha_composite(ink)
    end = max(1380, (ny + nh + 170) if note else bottom + 170)
    return img.crop((0, 0, PW, min(PH, int(end))))


def _list_page(page, img, ink, d, INK, rng, nrng):
    """Title, a short hand-written list with dashes, optional note at the bottom."""
    mL, mR = 90, PW - 90
    y = 250
    for ln in page.get("lines", []):
        lines = _wrap(ln, 56, mR - mL - 70)
        _wobbly(d, (mL, y + 38), (mL + 30, y + 36), INK, 3, rng, amp=0.8)      # dash
        for k, part in enumerate(lines[:2]):
            _write(ink, (mL + 58, y + k * 60), part, 56, INK, rng, max_w=mR - mL - 60)
        y += 60 * len(lines[:2]) + 70
    big = not page.get("lines")              # a page that is only a note (the p.s.) gets bigger writing
    ns, nl = (64, 84) if big else (54, 64)
    if big:
        y = 430
    for k, ln in enumerate(page.get("note") or []):
        _write(ink, (PW / 2, y + 60 + k * nl), ln, ns, INK, rng, anchor="c", max_w=mR - mL)
    if page.get("note"):
        y += 60 + nl * len(page["note"])
    if page.get("sign"):
        _write(ink, (mR, y + 70), page["sign"], 44, INK, rng, anchor="r")
        y += 120
    a = np.asarray(ink.split()[3], np.float32)
    press = 0.82 + 0.18 * _noise(PW, PH, 30, nrng, 2)
    ink.putalpha(Image.fromarray(np.clip(a * press, 0, 255).astype(np.uint8)))
    img.alpha_composite(ink.filter(ImageFilter.GaussianBlur(0.7)))
    return img.crop((0, 0, PW, min(PH, int(max(1380, y + 200)))))


def _wrap(text, size, max_w):
    f = hand(size)
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if f.getlength(t) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _find_coeffs(src, dst):
    m = []
    for (x, y), (X, Y) in zip(dst, src):
        m.append([x, y, 1, 0, 0, 0, -X * x, -X * y])
        m.append([0, 0, 0, x, y, 1, -Y * x, -Y * y])
    A = np.array(m, dtype=np.float64)
    B = np.array(src, dtype=np.float64).reshape(8)
    return np.linalg.solve(A, B).tolist()


def render(page: dict, out: Path, seed: int = 0, style: str | None = None) -> Path:
    rng_py = random.Random(seed)
    rng = np.random.default_rng(seed)
    style = style or "black"
    _, _, _, desk = STYLES[style]
    canvas = _desk(desk, rng).convert("RGBA")

    sheet = _draw_page(page, style, rng_py, rng)

    # page stack edge under the sheet (lighter pages peeking out right/bottom)
    ph = sheet.height
    stack = Image.new("RGBA", (PW + 16, ph + 14), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stack)
    edge = (205, 200, 188, 255) if style != "cream" else (214, 205, 188, 255)
    for k in range(5):
        sd.rectangle([k * 3, k * 3, PW + k * 3, ph + k * 3], fill=tuple(int(c * (0.9 - k * 0.05)) for c in edge[:3]) + (255,))
    stack.alpha_composite(sheet, (0, 0))
    if style == "black" and rng_py.random() < 0.7:     # elastic band, Moleskine-style
        bx = PW - 34
        band = Image.new("RGBA", stack.size, (0, 0, 0, 0))
        bd = ImageDraw.Draw(band)
        bd.rectangle([bx, 0, bx + 22, ph + 14], fill=(14, 14, 15, 255))
        bd.line([(bx + 6, 0), (bx + 6, ph + 14)], fill=(70, 70, 72, 140), width=2)
        sh_b = Image.new("RGBA", stack.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh_b).rectangle([bx + 22, 0, bx + 34, ph + 14], fill=(0, 0, 0, 90))
        stack.alpha_composite(sh_b.filter(ImageFilter.GaussianBlur(5)))
        stack.alpha_composite(band)
    # spine shadow on the left
    sh = np.zeros((stack.height, stack.width), np.float32)
    sh[:, :60] = np.linspace(0.45, 0, 60)[None, :]
    dark = Image.new("RGBA", stack.size, (0, 0, 0, 0))
    dark.putalpha(Image.fromarray((sh * 255).astype(np.uint8)))
    stack.alpha_composite(dark)

    # place with perspective: the phone is held a bit above, slightly rotated
    sw, shh = stack.size
    # TikTok draws its own UI over photo posts: tab bar on top (~0-250 px), caption + sound row at
    # the bottom (~1480+), action buttons down the right edge (x > ~960). Keep the page's writing
    # inside y 290-1420 and x < 940 (2026-12-04: the header was hidden under the tab bar).
    scale = rng_py.uniform(0.82, 0.86)
    top = 250 + rng_py.uniform(0, 15)                 # where the page's top edge lands on screen
    cx = 515 + rng_py.uniform(-12, 8)
    cy = top + shh * scale / 2
    ang = math.radians(rng_py.uniform(-2.5, 2.5))
    keystone = rng_py.uniform(0.02, 0.05)   # top edge narrower → camera tilted
    hw, hh = sw * scale / 2, shh * scale / 2
    corners = [(-hw * (1 - keystone), -hh), (hw * (1 - keystone), -hh), (hw, hh), (-hw, hh)]
    dst = [(cx + x * math.cos(ang) - y * math.sin(ang), cy + x * math.sin(ang) + y * math.cos(ang)) for x, y in corners]
    src = [(0, 0), (sw, 0), (sw, shh), (0, shh)]
    coeffs = _find_coeffs(src, dst)

    # drop shadow
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).polygon([(x + 14, y + 22) for x, y in dst], fill=170)
    mask = mask.filter(ImageFilter.GaussianBlur(26))
    canvas.alpha_composite(Image.merge("RGBA", (*[Image.new("L", (W, H), 0)] * 3, mask)))

    warped = stack.transform((W, H), Image.PERSPECTIVE, coeffs, Image.BICUBIC)
    canvas.alpha_composite(warped)

    # lighting: soft window light from one side + vignette
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    lx = rng_py.choice([0.15, 0.85])
    light = 1.08 - 0.32 * np.clip(((x / W - lx) ** 2 * 0.8 + (y / H - 0.1) ** 2) ** 0.5, 0, 1.3)
    vig = 1 - 0.38 * np.clip(((x / W - 0.5) ** 2 + (y / H - 0.5) ** 2) / 0.5, 0, 1) ** 1.6
    arr = np.asarray(canvas.convert("RGB"), np.float32)
    warm = np.array([1.0, 1.0, 1.0], np.float32)
    arr = arr * (light * vig)[..., None] * warm
    arr += rng.normal(0, 4.5, arr.shape).astype(np.float32)   # sensor noise
    if style == "black":                       # dark black-and-white look: drop colour entirely
        arr = np.repeat(arr.mean(-1, keepdims=True), 3, -1)
    out_img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    out_img = out_img.filter(ImageFilter.GaussianBlur(0.45))
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out_img.save(out, "JPEG", quality=88, optimize=True)
    return out
