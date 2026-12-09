"""Screen recordings of the real app (iOS Simulator) for the video TikTok account.

Each item is content/sim/<id>/ with:
    video.mp4   finished vertical video: the story's hook on top of a screen recording of the app,
                where the owner's lines were typed into a real check-in and Mnema's replies streamed
                in live from the production backend. Footage is only sped up (uniformly) and framed;
                no text in it is edited or re-typed.
    meta.json   {"id", "hook", "turns": [{"say", "reply"}], "recorded_at", "app", "captions": {...}}
Items are posted in id order, once each; used ids are read back from state.json history.
Recordings are made on the owner's Mac (the simulator can't run in GitHub Actions).
"""
from __future__ import annotations

import json
from pathlib import Path

from .approval import approved

ROOT = Path(__file__).resolve().parent.parent
SIM = ROOT / "content" / "sim"


def used(history: list) -> set[str]:
    out = set()
    for h in history or []:
        for v in h.get("videos", []):
            if v.get("format") == "sim" and any(r.get("ok") for r in h.get("results", [])):
                out.add(v["slug"].removeprefix("sim-"))
    return out


def queue() -> list[dict]:
    items = []
    for d in sorted(SIM.glob("*/meta.json")) if SIM.exists() else []:
        m = json.loads(d.read_text())
        if (d.parent / "video.mp4").exists():
            m["dir"] = d.parent
            items.append(m)
    return items


def next_items(history: list, n: int) -> list[dict]:
    u, ok = used(history), approved("sim")
    return [m for m in queue() if m["id"] not in u and m["id"] in ok][:n]


def remaining(history: list) -> int:
    u, ok = used(history), approved("sim")
    return sum(1 for m in queue() if m["id"] not in u and m["id"] in ok)
