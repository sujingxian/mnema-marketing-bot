"""Photo-mode carousels for the second TikTok account.

Two kinds, alternating by slot: generated notebook pages (notebook.py) and text over CC0 photos
(photos.py). Content lives in content/carousels/{notebook,photo}.json; each item is used once,
in order, and the ids used so far are read back from state/state.json.

    python -m mnemabot.carousel sample notebook n01     # render to samples/carousels/ for a look
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from ..links import CTA
from ..approval import approved

ROOT = Path(__file__).resolve().parents[2]
CONTENT = ROOT / "content" / "carousels"
KINDS = ("notebook", "photo")

PS_NOTEBOOK = [
    ["if writing it down feels like too much,", "try saying it out loud.", "that's why i'm building mnema."],
    ["i'm building an app that does this", "from a voice note.", "it's called mnema."],
    ["you talk for two minutes,", "it writes the page.", "that's mnema, the app i'm making."],
]
PS_PHOTO = [
    "if writing feels like too much, say it out loud. i'm building an app for that: mnema",
    "p.s. i'm making a voice journal called mnema. you talk, it writes the page.",
]


def items(kind: str) -> list[dict]:
    return json.loads((CONTENT / f"{kind}.json").read_text())["items"]


def next_item(kind: str, used: set[str]) -> dict:
    ok = approved(kind)
    for it in items(kind):
        if it["id"] not in used and it["id"] in ok:
            return it
    # nothing approved and unused: skip the slot (owner approval gate, see approval.py)
    raise LookupError(f"no approved {kind} carousel left — waiting for the owner's ok")


def build(kind: str, item: dict, out_dir: Path, day: dt.date, seed: int,
          used_photos: set[str] | None = None) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files: list[Path] = []
    if kind == "notebook":
        from . import notebook
        style = "black"      # dark black-and-white performs best (2026-11-30)
        pages = list(item["pages"])
        pages.append({"type": "list", "title": "p.s.", "lines": [], "note": PS_NOTEBOOK[seed % len(PS_NOTEBOOK)]})
        for i, pg in enumerate(pages):
            pg = dict(pg)
            pg.setdefault("date", f"{day.day:02d} / {day.month:02d}")
            files.append(notebook.render(pg, out_dir / f"{i + 1:02d}.jpg", seed=seed * 10 + i, style=style))
    else:
        from . import photos
        slides = list(item["slides"])
        if item.get("ps", True):
            slides.append(PS_PHOTO[seed % len(PS_PHOTO)])
        # optional real-reply slide: item["say"] is sent to the live backend, the reply is shown
        # verbatim after slide item["say_after"] (default: the last content slide). No reply → no slide.
        rec = None
        if item.get("say"):
            from . import reply
            try:
                rec = reply.fetch(item)
                at = item.get("say_after", len(item["slides"]) - 1) + 1
                slides.insert(at, {"reply": rec})
            except Exception as e:                       # noqa: BLE001
                print(f"WARNING: {item['id']}: reply slide skipped: {type(e).__name__}: {str(e)[:300]}")
        chosen = photos.pick(item.get("mood", []), len(slides), used_photos or set(), seed)
        for i, (txt, ph) in enumerate(zip(slides, chosen)):
            out = out_dir / f"{i + 1:02d}.jpg"
            if isinstance(txt, dict):
                from . import reply
                files.append(reply.slide(txt["reply"], ph, out, seed=seed + i))
            else:
                files.append(photos.slide(ph, txt, out, first=(i == 0), seed=seed + i))
        (out_dir / "photos.json").write_text(json.dumps(
            [{**{k: p.get(k) for k in ("id", "creator", "source", "license", "license_url", "landing")},
              "credit": photos.credit(p)} for p in chosen],
            indent=1, ensure_ascii=False))
        (out_dir / "credits.txt").write_text(photos.credits_line(chosen) + "\n")
    return files


def captions(kind: str, item: dict, out_dir: Path | None = None) -> dict:
    body = item.get("caption") or item["slides"][0]
    cred = ""
    if out_dir is not None and (out_dir / "credits.txt").exists():
        cred = "\n\n" + (out_dir / "credits.txt").read_text().strip()      # 2026-12-09: owner wants sources shown
    return {
        "title": item["title"][:90],
        "tiktok": f"{body} {CTA['tiktok']} {item.get('tags', '#journaling #feelings')}{cred}",
        "ai_generated": kind == "notebook",        # generated photo-realistic pages → TikTok AIGC label
    }

