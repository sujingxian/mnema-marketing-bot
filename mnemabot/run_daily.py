"""Daily job (runs in GitHub Actions): render the day's script in three formats, publish the files
to the repo, schedule them on every Buffer channel.

    python -m mnemabot.run_daily                 # full run (needs BUFFER_API_KEY secret + contents:write)
    python -m mnemabot.run_daily --dry-run       # render + print the schedule, no git / Buffer
    python -m mnemabot.run_daily --index 7       # force a calendar slot
    python -m mnemabot.run_daily --formats F2    # override the day's formats (testing)

Format test (marketing/ZERO_COST_AGENT_PLAN.md §二): one script per day, rendered in the formats
plan.formats_for_day() picks, posted to TikTok and YouTube in three slots (08:00 / 13:00 / 19:30
US Eastern) and to Instagram once (the 13:00 slot). Captions are identical, so the format is the
only variable. Which format went out in which slot is recorded in state/state.json — that is how
the weekly analytics join screenshots and YouTube data back to a format.

State lives in state/state.json (committed), so every fresh session picks up where the last left off.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

from . import plan, emotion, feature, buffer, convo, carousel, sim
from .formats import FORMATS

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state" / "state.json"
VIDEOS = ROOT / "videos"
AUDIO = sorted((ROOT / "assets" / "audio").glob("*.m4a"))
REPO = "sujingxian/mnema-marketing-bot"
BRANCH = "main"
ET = ZoneInfo("America/New_York")
SLOTS_ET = [(8, 0), (13, 0)]   # 2026-11-16 retro: 08:00 emotion card (F2), 13:00 real conversation (best TikTok slot)
IG_SLOT = 1                              # Instagram gets one post a day
MIN_LEAD = dt.timedelta(minutes=90)      # Buffer needs time to fetch the file before the first slot
KEEP_DAYS = 21                           # delete repo videos older than this (Buffer has fetched them long before)
SERVICES = {"tiktok", "youtube", "instagram", "twitter", "x"}
DISABLED = {"instagram"}                 # 2026-11-30 retro: ~70 views/post, dropped; channel can stay connected
VIDEO_TIKTOK = {"suuu0580"}              # the TikTok account that gets the videos; any other TikTok
                                         # channel in Buffer gets the photo-mode carousels instead
# Carousels are finished by hand on the owner's phone (notification mode), so they're timed for
# Hobart, where the owner is: 12:30 and 20:30 local. (ET 09:00/19:00 meant a 1 am ping.)
CAROUSEL_SLOTS_LOCAL = [(12, 30), (20, 30)]   # notebook carousel, photo carousel
CAROUSEL_TZ = ZoneInfo("Australia/Hobart")
CAROUSEL_SCHEDULING = "notification"     # "automatic" = posts silent; "notification" = owner adds a sound
CAROUSELS = ROOT / "carousels"
# 2026-12-09: the video account posts conversations only, no more text cards. First choice is a
# screen recording of the real app (content/sim, made on the owner's Mac); when that queue is empty
# it falls back to a live API reply rendered as a chat (convo.py). Slot 1 = 13:00 ET.
TEXT_CARDS = False
SIM_SLOTS = [1]


def load_state() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"next_index": 0, "history": []}


def save_state(s: dict):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(s, indent=1, ensure_ascii=False) + "\n")


def used_days(history: list | None) -> set[dt.date]:
    """ET days that already have at least one successfully scheduled post."""
    used = set()
    for h in history or []:
        if not any(r.get("ok") for r in h.get("results", [])):
            continue
        if h.get("post_day"):
            used.add(dt.date.fromisoformat(h["post_day"]))
        else:  # entries written before the format test: one post at 19:30 ET
            used.add(dt.datetime.fromisoformat(h["due"]).astimezone(ET).date())
    return used


def next_post_day(now_utc: dt.datetime, history: list | None = None) -> dt.date:
    """The next ET day whose *first* slot is still ≥ 90 min away and that has no posts yet."""
    local = now_utc.astimezone(ET)
    day = local.date()
    first = dt.datetime.combine(day, dt.time(*SLOTS_ET[0]), tzinfo=ET)
    if first - local < MIN_LEAD:
        day += dt.timedelta(days=1)
    used = used_days(history)
    while day in used:
        day += dt.timedelta(days=1)
    return day


def slot_time(day: dt.date, slot: int) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(*SLOTS_ET[slot]), tzinfo=ET).astimezone(dt.timezone.utc)


# Buffer free plan: at most 2 YouTube Shorts per *rolling* 24 h. Two a day at fixed clock times has
# zero slack — Buffer publishing a few minutes late pushed a 3rd post into the window and it failed
# (6 stuck posts, 2026-11-30). So YouTube runs on its own clock: one post every 12 h 10 min. Any 24 h
# window holds at most 2, with 20 min of slack per pair. YouTube times drift ~20 min later per day.
YT_GAP = dt.timedelta(hours=12, minutes=10)


def youtube_due(state: dict, now: dt.datetime) -> dt.datetime | None:
    """Next YouTube slot: YT_GAP after the last one scheduled, never sooner than MIN_LEAD from now.
    None when that is more than 30 h out: the 20 min/day drift has built a backlog, so skip one post
    (about every 18 days) instead of letting the queue creep toward the free plan's 10-post cap."""
    last = state.get("yt_last_due")
    soonest = now + MIN_LEAD
    if last:
        nxt = max(dt.datetime.fromisoformat(last) + YT_GAP, soonest)
        return None if nxt - now > dt.timedelta(hours=30) else nxt
    return soonest


def slots_for(service: str, n_slots: int) -> list[int]:
    if service == "tiktok":
        return list(range(n_slots))
    if service == "youtube":
        return list(range(n_slots))          # both videos; times come from youtube_due(), not SLOTS_ET
    if service == "instagram":
        return [IG_SLOT, 0]               # first one that exists that day (conversation, else the card)
    return [n_slots - 1]                 # x / twitter: evening only


def render(entry: dict, fmt: str, out: Path, idx: int) -> Path:
    music = AUDIO[idx % len(AUDIO)]      # same music for every format of the day — not a variable
    if entry["kind"] == "emotion":
        item = emotion.parse_series()[entry["key"]]
        return FORMATS[fmt].build(item, out, music, Path(tempfile.mkdtemp()))
    if entry["key"] == "same-thing":
        shutil.copy(ROOT / "content" / "prerendered" / "same-thing.mp4", out)
        return out
    return feature.build(entry["key"], out, music)


def git(*args):
    subprocess.run(["git", *args], cwd=ROOT, check=True)


def wait_public(url: str, timeout=300):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=20) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(10)
    raise RuntimeError(f"video never became public: {url} (is the repo public?)")


def metadata_for(service: str, caps: dict) -> dict | None:
    """Per-network extras. Field names verified against the live schema (see README)."""
    if service == "youtube":
        return {"youtube": {"title": caps["youtube_title"], "categoryId": "22", "privacy": "public",
                            "madeForKids": False, "notifySubscribers": True, "embeddable": True}}
    if service == "instagram":
        return {"instagram": {"type": "reel", "shouldShareToFeed": True}}
    return None


def text_for(service: str, caps: dict) -> str:
    return {"tiktok": caps["tiktok"], "youtube": caps["youtube_desc"], "instagram": caps["instagram"],
            "twitter": caps["x"], "x": caps["x"]}[service]


def cleanup_old():
    cutoff = dt.date.today() - dt.timedelta(days=KEEP_DAYS)
    for f in VIDEOS.glob("*.mp4"):
        try:
            d = dt.date.fromisoformat(f.name[:10])
        except ValueError:
            continue
        if d < cutoff:
            git("rm", "-q", str(f.relative_to(ROOT)))
    for dd in CAROUSELS.glob("*"):
        try:
            d = dt.date.fromisoformat(dd.name[:10])
        except ValueError:
            continue
        if d < cutoff:
            git("rm", "-rq", str(dd.relative_to(ROOT)))


def write_pinned(day: dt.date, videos: list[dict]):
    """PINNED_COMMENTS.md: newest first. TikTok's API can't pin comments, so the owner pastes these."""
    p = ROOT / "PINNED_COMMENTS.md"
    old = p.read_text(encoding="utf-8").split("\n---\n", 1)[-1] if p.exists() else ""
    lines = [f"## {day.isoformat()}"]
    for v in videos:
        pin = v["caps"].get("pinned")
        if pin:
            lines.append(f"- **{SLOTS_ET[v['slot']][0]:02d}:{SLOTS_ET[v['slot']][1]:02d} ET · {v['slug']}** → {pin}")
    if len(lines) == 1:
        return
    head = ("# Pinned comments to post\n\nTikTok and Instagram can't pin comments through any API. "
            "After a post goes live, paste its line as a comment and pin it (about 1 minute).\n\n---\n")
    p.write_text(head + "\n".join(lines) + "\n\n" + old.lstrip(), encoding="utf-8")


def used_carousels(history: list) -> tuple[set[str], set[str]]:
    ids, photos = set(), set()
    for h in history or []:
        for c in h.get("carousels", []):
            if any(r.get("ok") for r in c.get("results", [])) or c.get("dry"):
                ids.add(c["id"])
                photos.update(c.get("photos", []))
    return ids, photos


def carousel_due(day: dt.date, slot: int) -> dt.datetime:
    """Hobart wall-clock slot on the post day; pushed a day later if that has already passed."""
    due = dt.datetime.combine(day, dt.time(*CAROUSEL_SLOTS_LOCAL[slot]), tzinfo=CAROUSEL_TZ)
    now = dt.datetime.now(dt.timezone.utc)
    while due < now + MIN_LEAD:
        due += dt.timedelta(days=1)
    return due.astimezone(dt.timezone.utc)


def render_carousels(day: dt.date, state: dict, idx: int) -> list[dict]:
    """Next notebook + photo carousel. A kind that fails (e.g. empty photo library) is skipped."""
    used, used_ph = used_carousels(state["history"])
    out = []
    for slot, kind in enumerate(carousel.KINDS):
        try:
            item = carousel.next_item(kind, used)
            d = CAROUSELS / f"{day.isoformat()}-{item['id']}"
            files = carousel.build(kind, item, d, day, seed=idx * 7 + slot, used_photos=used_ph)
            ph = []
            if (d / "photos.json").exists():
                ph = [p["id"] for p in json.loads((d / "photos.json").read_text())]
            out.append({"kind": kind, "id": item["id"], "slot": slot, "dir": d, "files": files,
                        "photos": ph, "caps": carousel.captions(kind, item, d),
                        "due": carousel_due(day, slot)})
            print(f"carousel {kind} {item['id']}: {len(files)} slides → {d.relative_to(ROOT)}")
        except Exception as e:
            print(f"WARNING: {kind} carousel skipped: {e}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--index", type=int)
    ap.add_argument("--formats", help="comma-separated format codes, e.g. F2 or F1,F2,F3")
    ap.add_argument("--no-convo", action="store_true", help="skip the real-conversation post")
    args = ap.parse_args()

    cal = plan.calendar()
    state = load_state()
    idx = args.index if args.index is not None else state["next_index"]
    if idx >= len(cal):
        print(f"WARNING: calendar exhausted ({len(cal)} slots) — looping. Add fresh content.")
    entry = cal[idx % len(cal)]
    slug = plan.slug(entry)
    caps = plan.captions(entry)
    now = dt.datetime.now(dt.timezone.utc)
    day = next_post_day(now, state["history"])
    # The workflow now runs three times a day because GitHub's cron fires hours late or not at all
    # (2026-12-04 never ran). Only the first run that finds tomorrow unscheduled does anything.
    if not args.dry_run and (day - now.astimezone(ET).date()).days >= 2:
        print(f"already scheduled through {day - dt.timedelta(days=1)}; nothing to do")
        return

    videos = []
    if not TEXT_CARDS:
        pass
    elif entry["kind"] == "emotion":
        formats = args.formats.split(",") if args.formats else plan.formats_for_day(idx)
        for f in formats:
            if f not in FORMATS:
                raise SystemExit(f"unknown format {f}; known: {', '.join(FORMATS)}")
        fmt = formats[0]
        fname = f"{day.isoformat()}-{slug}-{fmt.lower()}.mp4"
        due = slot_time(day, 0)
        print(f"slot {idx}: {slug} [{fmt}] → {fname}, due {due.astimezone(ET).strftime('%a %H:%M ET')}")
        render(entry, fmt, VIDEOS / fname, idx)
        videos.append({"format": fmt, "slot": 0, "file": fname, "due": due, "caps": caps, "slug": slug})
    else:
        fname = f"{day.isoformat()}-{slug}-product.mp4"
        due = slot_time(day, 0)
        render(entry, "product", VIDEOS / fname, idx)
        videos.append({"format": "product", "slot": 0, "file": fname, "due": due, "caps": caps, "slug": slug})

    # real conversation (13:00 ET). Never blocks the day: on any failure the card still goes out.
    convo_rec = None
    convo_err = None                                # kept in state.json: Action logs aren't readable from here
    sims = [] if TEXT_CARDS else sim.next_items(state["history"], len(SIM_SLOTS))
    for slot, m in zip(SIM_SLOTS, sims):
        sfile = f"{day.isoformat()}-sim-{m['id']}.mp4"
        VIDEOS.mkdir(parents=True, exist_ok=True)
        shutil.copy(m["dir"] / "video.mp4", VIDEOS / sfile)
        videos.append({"format": "sim", "slot": slot, "file": sfile, "due": slot_time(day, slot),
                       "caps": m["captions"], "slug": f"sim-{m['id']}",
                       "record": str((m["dir"] / "meta.json").relative_to(ROOT))})
        print(f"sim {m['id']}: {m['hook']!r} ({sim.remaining(state['history']) - len(sims)} left after today)")
    # live-API fallback is off: its reply would go out unread (owner approval gate)
    if False and not args.no_convo and not sims:
        try:
            cid = convo.next_id()
            rec_path = convo.fetch(cid)
            convo_rec = json.loads(rec_path.read_text())
            cfile = f"{day.isoformat()}-convo-{cid}.mp4"
            convo.build(convo_rec, VIDEOS / cfile, AUDIO[(idx + 1) % len(AUDIO)])
            videos.append({"format": "convo", "slot": SIM_SLOTS[0], "file": cfile, "due": slot_time(day, SIM_SLOTS[0]),
                           "caps": convo.captions(convo_rec), "slug": f"convo-{cid}",
                           "record": str(rec_path.relative_to(ROOT))})
            print(f"convo {cid}: {convo_rec['say']!r} → {convo_rec['reply']!r}")
        except Exception as e:                      # any failure: the card still goes out
            convo_err = f"{type(e).__name__}: {e}"[:600]
            print(f"WARNING: conversation skipped today: {convo_err}")

    chans = [] if args.dry_run else buffer.channels()
    car_chans = [c for c in chans if (c.get("service") or "").lower() == "tiktok"
                 and c.get("name") not in VIDEO_TIKTOK and not c.get("isQueuePaused")]
    cars = render_carousels(day, state, idx) if (car_chans or args.dry_run) else []
    if args.dry_run:
        return
    if not videos and not cars:
        # owner approval gate: nothing approved for this day. Leave the day open so a later run
        # (after the owner's ok lands in content/approved.json) can still schedule it.
        print(f"nothing approved for {day}; nothing scheduled")
        return

    # publish video files (raw URL needs a public repo)
    cleanup_old()
    for v in videos:
        git("add", f"videos/{v['file']}")
        if v.get("record"):
            git("add", v["record"])
    for c in cars:
        git("add", str(c["dir"].relative_to(ROOT)))
    if (ROOT / "content" / "convos" / "carousel").exists():
        git("add", "content/convos/carousel")       # verbatim records behind the reply slides
    write_pinned(day, videos)
    git("add", "PINNED_COMMENTS.md")
    git("commit", "-q", "-m", f"video: {day.isoformat()} ({', '.join(v['slug'] for v in videos) or 'carousels only'})")
    git("push", "-q", "origin", BRANCH)
    for v in videos:
        v["url"] = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/videos/{v['file']}"
        wait_public(v["url"])
    for c in cars:
        rel = c["dir"].relative_to(ROOT)
        c["urls"] = [f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/{rel}/{f.name}" for f in c["files"]]
        wait_public(c["urls"][-1])

    results = []
    by_slot = {v["slot"]: v for v in videos}
    for ch in chans:
        svc = (ch.get("service") or "").lower()
        if svc not in SERVICES or svc in DISABLED or ch.get("isQueuePaused") or ch in car_chans:
            continue
        wanted = slots_for(svc, len(SLOTS_ET))
        if svc == "instagram":
            wanted = [next(s for s in wanted if s in by_slot)]
        for s in wanted:
            v = by_slot.get(s)
            if v is None:
                continue
            due = v["due"]
            if svc == "youtube":
                due = youtube_due(state, now)
                if due is None:
                    results.append({"service": svc, "format": v["format"], "slot": s, "ok": True,
                                    "skipped": "youtube backlog; resyncing"})
                    continue
            due_iso = due.isoformat().replace("+00:00", "Z")
            try:
                post = buffer.create_post(ch["id"], text_for(svc, v["caps"]), v["url"], due_iso,
                                          metadata_for(svc, v["caps"]))
                results.append({"service": svc, "format": v["format"], "slot": s, "ok": True, "post_id": post.get("id"),
                                **({"due": due_iso} if svc == "youtube" else {})})
                if svc == "youtube":
                    state["yt_last_due"] = due.isoformat()
            except buffer.BufferError as e:
                results.append({"service": svc, "format": v["format"], "slot": s, "ok": False, "error": str(e)[:400]})
    for c in cars:
        c["results"] = []
        for ch in car_chans:
            meta = {"tiktok": {"title": c["caps"]["title"], "isAiGenerated": c["caps"]["ai_generated"]}}
            try:
                # 2026-12-04: notification mode — Buffer's API has no TikTok sound option, so carousels
                # went out silent. Buffer now pings the owner's phone at due time; they add a trending
                # sound in TikTok and post (~1 min).
                post = buffer.create_post(ch["id"], c["caps"]["tiktok"], None,
                                          c["due"].isoformat().replace("+00:00", "Z"), meta, image_urls=c["urls"],
                                          scheduling=CAROUSEL_SCHEDULING)
                r = {"service": "tiktok", "channel": ch.get("name"), "format": f"carousel-{c['kind']}",
                     "ok": True, "post_id": post.get("id")}
            except buffer.BufferError as e:
                r = {"service": "tiktok", "channel": ch.get("name"), "format": f"carousel-{c['kind']}",
                     "ok": False, "error": str(e)[:400]}
            c["results"].append(r)
            results.append(r)
    print(json.dumps(results, indent=1))

    state["history"].append({
        "index": idx, "slug": slug, "post_day": day.isoformat(),
        **({"file": videos[0]["file"], "due": videos[0]["due"].isoformat()} if videos else {"due": None}),
        "scheduled_at": now.isoformat(),
        "videos": [{k: (val.isoformat() if k == "due" else val) for k, val in v.items() if k != "caps"}
                   for v in videos],
        "results": results,
        **({"convo_error": convo_err} if convo_err else {}),
        "carousels": [{"kind": c["kind"], "id": c["id"], "dir": str(c["dir"].relative_to(ROOT)),
                       "photos": c["photos"], "due": c["due"].isoformat(), "results": c["results"]}
                      for c in cars],
    })
    if any(r["ok"] for r in results):
        state["next_index"] = idx + 1
    save_state(state)
    git("add", "state/state.json")
    git("commit", "-q", "-m", f"state: slot {idx} {slug}")
    git("push", "-q", "origin", BRANCH)
    if not all(r["ok"] for r in results):
        raise SystemExit("some channels failed — see results above")


if __name__ == "__main__":
    main()
