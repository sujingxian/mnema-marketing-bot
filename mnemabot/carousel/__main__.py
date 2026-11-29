import datetime as dt
import sys

from . import items, build, ROOT


if sys.argv[1] == "sample":
    kind = sys.argv[2]
    ids = sys.argv[3:] or [it["id"] for it in items(kind)[:2]]
    for n, iid in enumerate(ids):
        it = next(x for x in items(kind) if x["id"] == iid)
        fs = build(kind, it, ROOT / "samples" / "carousels" / iid, dt.date.today(), seed=n + 1)
        print(iid, len(fs), "slides →", fs[0].parent)

