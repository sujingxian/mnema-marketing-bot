"""CC0 / public-domain photo library + text-over-photo slides.

    python -m mnemabot.carousel.photos harvest [per_query]   # runs in GitHub Actions (needs internet)

Harvest queries Openverse (api.openverse.org, no key) with license=cc0,pdm only, downloads the
photos, resizes them to 1080 px wide and records licence, creator and source page of each one in
content/photos/manifest.json. Scenery only: the queries avoid people, and any photo id listed in
content/photos/blocked.txt (faces, logos, watermarks, bad quality) is never used.
"""
from __future__ import annotations

import io
import json
import random
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from .. import gfx

ROOT = Path(__file__).resolve().parents[2]
LIB = ROOT / "content" / "photos"
MANIFEST = LIB / "manifest.json"
BLOCKED = LIB / "blocked.txt"
W, H = 1080, 1920
API = "https://api.openverse.org/v1/images/"
UA = "mnema-marketing-bot/1.0 (+https://github.com/sujingxian/mnema-marketing-bot)"

# tag → search phrases. Tags are what content/carousels/photo.json asks for in "mood".
QUERIES = {
    "dusk": ["sunset street", "golden hour trees", "sunset silhouette trees"],
    "road": ["empty road", "country road", "railway tracks"],
    "night": ["night street lights", "city night", "neon street night"],
    "city": ["city street", "rooftops city", "tram city"],
    "rain": ["rain window", "rainy street", "raindrops glass"],
    "window": ["window light room", "curtain window light", "train window"],
    "water": ["ocean waves", "lake calm", "sea horizon"],
    "light": ["lamp light dark room", "fairy lights", "candle dark"],
    "fog": ["fog forest", "misty morning field", "foggy road"],
    "sky": ["clouds sky", "blue hour sky", "night sky stars"],
    "field": ["wildflowers field", "grass field wind", "meadow sunset"],
}


def _get(url: str, timeout=40) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def load_manifest() -> dict:
    if MANIFEST.exists():
        return json.loads(MANIFEST.read_text())
    return {"photos": []}


def blocked() -> set[str]:
    if not BLOCKED.exists():
        return set()
    return {ln.split("#")[0].strip() for ln in BLOCKED.read_text().splitlines() if ln.split("#")[0].strip()}


def harvest(per_query: int = 4):
    LIB.mkdir(parents=True, exist_ok=True)
    man = load_manifest()
    have = {p["id"] for p in man["photos"]}
    added = 0
    for tag, phrases in QUERIES.items():
        for q in phrases:
            results = []
            for extra in ({"aspect_ratio": "tall"}, {}):          # portrait first: less cropping
                params = {"q": q, "license": "cc0,pdm", "category": "photograph", "mature": "false",
                          "size": "large", "page_size": "20", **extra}
                try:
                    results += json.loads(_get(API + "?" + urllib.parse.urlencode(params))).get("results", [])
                except Exception as e:
                    print(f"search failed {q!r}: {e}")
                time.sleep(4)
            got = 0
            for r in results:
                if got >= per_query:
                    break
                pid = r["id"]
                if pid in have or (r.get("license") or "").lower() not in ("cc0", "pdm"):
                    continue
                try:
                    im = Image.open(io.BytesIO(_get(r["url"]))).convert("RGB")
                except Exception:
                    continue
                im = ImageOps.exif_transpose(im)
                if im.height < 1000 or im.width < 700:
                    continue
                orig = im.size
                im = _cover(im)                                   # store as the 9:16 slide crop
                f = LIB / f"{pid}.jpg"
                im.save(f, "JPEG", quality=86, optimize=True)
                man["photos"].append({
                    "id": pid, "file": f.name, "tags": [tag], "query": q,
                    "title": r.get("title"), "creator": r.get("creator"), "source": r.get("source"),
                    "license": r.get("license"), "license_version": r.get("license_version"),
                    "license_url": r.get("license_url"), "landing": r.get("foreign_landing_url"),
                    "w": orig[0], "h": orig[1],
                })
                have.add(pid)
                got += 1
                added += 1
            print(f"{tag:6s} {q!r}: +{got}")
    MANIFEST.write_text(json.dumps(man, indent=1, ensure_ascii=False) + "\n")
    print(f"added {added}, library {len(man['photos'])}")


def _unescape(t: str) -> str:
    """Openverse returns some names in JavaScript escape() form ('Luk%E1%u0161')."""
    import re
    t = re.sub(r"%u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), t)
    return re.sub(r"%([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), t)


SOURCES = {"stocksnap": "StockSnap", "flickr": "Flickr", "wikimedia": "Wikimedia Commons",
           "rawpixel": "rawpixel", "nappy": "nappy"}


def credit(photo: dict) -> str:
    """Short on-slide credit: 'photo: Name / Source · CC0'."""
    who = _unescape(photo.get("creator") or "").strip()
    src = SOURCES.get(photo.get("source") or "", photo.get("source") or "Openverse")
    lic = {"cc0": "CC0", "pdm": "public domain"}.get(photo.get("license") or "", photo.get("license") or "")
    return f"photo: {who + ' / ' if who else ''}{src} · {lic}"


def credits_line(photos: list[dict]) -> str:
    """Caption line listing every photo's creator once."""
    names = []
    for p in photos:
        c = credit(p).removeprefix("photo: ").split(" · ")[0]
        if c not in names:
            names.append(c)
    return "📷 photos: " + ", ".join(names) + " (CC0 / public domain, via Openverse)"


def draw_credit(im: Image.Image, text: str) -> None:
    """Small grey credit, bottom left, just above TikTok's caption area."""
    f = gfx.inter(26, "Medium")
    ImageDraw.Draw(im).text((60, H - 600), text, font=f, fill=(200, 200, 200, 170),
                            stroke_width=2, stroke_fill=(0, 0, 0, 160))


def pick(moods: list[str], n: int, used: set[str], seed: int) -> list[dict]:
    """n photos matching the moods, least-used first, never blocked."""
    rng = random.Random(seed)
    bad = blocked()
    pool = [p for p in load_manifest()["photos"] if p["id"] not in bad]
    if not pool:
        raise RuntimeError("photo library is empty — run the 'photos' workflow mode first")
    want = [p for p in pool if set(p["tags"]) & set(moods)]
    fresh = [p for p in want if p["id"] not in used]
    rng.shuffle(fresh)
    rest = [p for p in pool if p not in fresh]
    rng.shuffle(rest)
    out = (fresh + [p for p in want if p not in fresh] + rest)
    seen, res = set(), []
    for p in out:
        if p["id"] not in seen:
            res.append(p)
            seen.add(p["id"])
        if len(res) == n:
            break
    return res


def _cover(im: Image.Image) -> Image.Image:
    s = max(W / im.width, H / im.height)
    im = im.resize((int(im.width * s + 0.5), int(im.height * s + 0.5)), Image.LANCZOS)
    x, y = (im.width - W) // 2, (im.height - H) // 2
    return im.crop((x, y, x + W, y + H))


def dark_bg(photo: dict, seed: int = 0) -> Image.Image:
    """The photo as a low-key black-and-white 9:16 background (RGBA)."""
    im = _cover(Image.open(LIB / photo["file"]).convert("RGB"))   # no-op for harvested 9:16 files
    # dark black-and-white: greyscale, lifted contrast, pulled down to a low-key image
    g = np.asarray(im.convert("L"), np.float32)
    g = np.clip((g - g.mean()) * 1.25 + g.mean(), 0, 255)
    target = 62.0                                                     # mean brightness of the finished slide
    g = g * min(1.0, target / max(g.mean(), 1))
    y = np.linspace(0, 1, H, dtype=np.float32)[:, None]
    g = g * (0.80 + 0.20 * np.sin(y * np.pi))                         # darker top/bottom edges
    arr = np.repeat(g[..., None], 3, -1)
    arr += np.random.default_rng(seed).normal(0, 3, arr.shape)        # film grain hides upscaling
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).convert("RGBA")


def slide(photo: dict, text: str, out: Path, first: bool = False, seed: int = 0) -> Path:
    """One slide: photo cover-cropped to 9:16, darkened a little, text centred in TikTok's style."""
    im = dark_bg(photo, seed)

    size = 92 if first else 76
    font = gfx.inter(size, "Bold")
    lines = gfx.wrap(text, font, W - 300)   # clear of TikTok's right-hand buttons
    while len(lines) > 5 and size > 46:
        size -= 4
        font = gfx.inter(size, "Bold")
        lines = gfx.wrap(text, font, W - 300)   # clear of TikTok's right-hand buttons
    lh = int(size * 1.22)
    y0 = int(H * 0.42) - len(lines) * lh // 2
    txt = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(txt)
    for i, ln in enumerate(lines):
        x = (W - 40 - font.getlength(ln)) / 2           # centred a little left of the buttons
        d.text((x, y0 + i * lh), ln, font=font, fill=(255, 255, 255, 255),
               stroke_width=max(2, size // 30), stroke_fill=(0, 0, 0, 255))
    shadow = txt.split()[3].filter(ImageFilter.GaussianBlur(10))
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sh.putalpha(shadow.point(lambda v: int(v * 0.5)))
    im.alpha_composite(sh)
    im.alpha_composite(txt)
    draw_credit(im, credit(photo))
    out.parent.mkdir(parents=True, exist_ok=True)
    im.convert("RGB").save(out, "JPEG", quality=88, optimize=True)
    return out


if __name__ == "__main__":
    if sys.argv[1] == "harvest":
        harvest(int(sys.argv[2]) if len(sys.argv) > 2 else 6)
