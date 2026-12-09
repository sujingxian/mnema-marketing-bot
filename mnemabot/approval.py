"""Owner approval gate (2026-12-09): nothing is scheduled in Buffer until the owner has read it.

content/approved.json lists, per kind, the ids the owner replied "ok" to after reading the
Chinese translation:  {"sim": ["d01", ...], "notebook": ["n11", ...], "photo": ["p11", ...]}
An id that isn't listed is never posted; a slot with nothing approved is skipped that day
(no fallback content, no looping back to old items).
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "content" / "approved.json"


def approved(kind: str) -> set[str]:
    if not FILE.exists():
        return set()
    return set(json.loads(FILE.read_text()).get(kind, []))
