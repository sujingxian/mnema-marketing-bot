"""The "real reply" slide in photo carousels: one line said to Mnema, and Mnema's reply, verbatim.

The reply comes from the production backend through convo.fetch_say (same bot account, same
quality gate as the conversation videos) and its record is saved to content/convos/carousel/
before anything is drawn. If it can't be fetched, the carousel simply goes out without this slide.
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

from .. import gfx
from ..convo import CONVOS, ME_BG, AI_BG, AI_TX, PAPER, DIM, _bubble, _lines, fetch_say
from ..gfx import H, W, inter, mono
from . import photos

RECORDS = CONVOS / "carousel"
HEAD = "so i said it to mnema, the journal app i'm making:"
LEFT, RIGHT = 96, W - 150          # clear of TikTok's right-hand buttons
TOP, BOTTOM = 330, H - 560         # clear of the top bar and the caption


def fetch(item: dict) -> dict:
    """Live reply for item['say']; raises if none passes the gate."""
    return json.loads(fetch_say(item["id"], item["say"], dest=RECORDS).read_text())


def slide(rec: dict, photo: dict, out: Path, seed: int = 0) -> Path:
    im = photos.dark_bg(photo, seed)
    im.alpha_composite(Image.new("RGBA", (W, H), (0, 0, 0, 120)))          # quieter than text slides
    head_f = inter(52, "Bold")
    head = gfx.text_block(gfx.wrap(HEAD, head_f, RIGHT - LEFT), head_f, PAPER + (255,), width=W)
    tag = gfx.text_block(["REAL REPLY · UNEDITED"], mono(28), DIM, width=W)
    for size in (52, 48, 45, 42, 39, 36):
        f = inter(size, "Medium")
        me = _bubble(_lines(rec["say"], f, 640), f, ME_BG, PAPER)
        ai = _bubble(_lines(rec["reply"], f, 640), f, AI_BG, AI_TX)
        total = head.height + 60 + me.height + 60 + ai.height
        if total <= BOTTOM - TOP:
            break
    y = TOP + (BOTTOM - TOP - total) // 2
    im.alpha_composite(tag, (0, y - 80))
    im.alpha_composite(head, (0, y))
    y += head.height + 60
    im.alpha_composite(me, (RIGHT - me.width, y))
    y += me.height + 60
    im.alpha_composite(gfx.icon(60), (LEFT - 20, y + 6))
    im.alpha_composite(ai, (LEFT + 60, y))
    photos.draw_credit(im, photos.credit(photo))
    out.parent.mkdir(parents=True, exist_ok=True)
    im.convert("RGB").save(out, "JPEG", quality=90, optimize=True)
    return out
