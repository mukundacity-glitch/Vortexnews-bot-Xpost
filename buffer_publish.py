"""Review and schedule one exact owner-approved FPL draft through Buffer.

Generators remain preview-only. A durable reservation must be committed before
submit, so an interrupted write cannot be automatically repeated.
"""
import argparse
from datetime import datetime, timedelta
from difflib import SequenceMatcher
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from PIL import Image
import fpl_calendar as cal
import schedule_policy as policy
from buffer_client import BufferClient
from caption_policy import validate_caption

ROOT = Path(__file__).resolve().parent
TEMPLATES = {"T-48h": "t48_differentials", "T-24h": "t24_captain_poll",
             "live": "live_watchlist", "day_review": "day_review", "chip_strategy": "chip_strategy"}
REVIEW_FIELDS = {"gw", "fpl_deadline_utc", "window", "scheduled_utc", "scheduled_local",
                 "anchor", "day_offset", "match_date", "caption", "players", "data",
                 "forecast_sha256", "source_run", "base_sha256"}


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def inside(root, path):
    result = (root / path).resolve()
    if not result.is_relative_to(root.resolve()) or result.is_symlink():
        raise ValueError("Draft files must remain inside the repository")
    return result


def packet(root, path):
    path = inside(root, path)
    if not path.is_relative_to(root / "data/drafts"):
        raise ValueError("Use a prepared packet under data/drafts")
    value = read(path)
    if set(value) != {"schema_version", "draft", "image_path", "image_sha256"} or value["schema_version"] != 1:
        raise ValueError("Unsupported draft packet")
    raw = inside(root, value["image_path"]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != value["image_sha256"]:
        raise ValueError("Graphic changed since review")
    if len(raw) > 5 * 1024 * 1024:
        raise ValueError("Graphic exceeds the conservative X image limit")
    with Image.open(io.BytesIO(raw)) as image:
        if image.format != "PNG" or image.size != (1440, 1800):
            raise ValueError("Use the approved portrait PNG template")
        image.verify()
    return value, raw


def prepare(root, draft_path, image_path, name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", name):
        raise ValueError("Choose a simple unique draft ID")
    source = read(inside(root, draft_path))
    validate_caption(source["caption"])
    if source["window"] not in TEMPLATES:
        raise ValueError("No supported verified renderer for this post type")
    folder = root / "data/drafts" / name
    if folder.exists():
        raise ValueError("Draft ID already exists; do not overwrite a reviewed packet")
    raw = inside(root, image_path).read_bytes()
    value = {"schema_version": 1, "draft": {k: v for k, v in source.items() if k in REVIEW_FIELDS},
             "image_path": str((folder / "graphic.png").relative_to(root)),
             "image_sha256": hashlib.sha256(raw).hexdigest()}
    # Do not copy raw private forecast editions, manager IDs or generator inputs.
    folder.mkdir(parents=True)
    (folder / "graphic.png").write_bytes(raw)
    cal._json_write(folder / "post.json", value)
    packet(root, folder / "post.json")
    return folder / "post.json", digest(value)


def ledger(root):
    records = read(root / "data/scheduled_posts.json")
    if not isinstance(records, list):
        raise ValueError("Invalid scheduling ledger")
    return records


def same_post(a, b):
    return policy.key(a) == policy.key(b)


def verify_editorial(root, post, calendar, now):
    if type(post.get("gw")) is not int:
        raise ValueError("Gameweek must be an official integer ID")
    validate_caption(post["caption"])
    caption = post["caption"]
    if re.search(r"https?://|www\.", caption, re.I) or sum(ord(c) > 0x1F000 for c in caption) > 2:
        raise ValueError("Caption requires no links and at most two emojis")
    if post["window"] in {"live", "day_review"} and not caption.endswith(
            f"#FPL #FantasyPremierLeague #GW{post['gw']}"):
        raise ValueError("Match-day caption hashtag order is invalid")
    name = TEMPLATES.get(post["window"])
    if name is None:
        raise ValueError("No verified renderer/template for this post type")
    layout = read(root / "templates" / name / "layout.json")
    base = inside(root, root / "templates" / name / layout["base"])
    if hashlib.sha256(base.read_bytes()).hexdigest() != post["base_sha256"]:
        raise ValueError("Approved light base changed; regenerate and review")
    row = cal._row(post["gw"], calendar)
    if row["fpl_deadline_utc"] != post["fpl_deadline_utc"]:
        raise ValueError("Fantasy deadline changed; regenerate and approve again")
    when = cal.utc(post["scheduled_utc"])
    if when < now + timedelta(minutes=5) or when > now + timedelta(days=13):
        raise ValueError("Schedule between five minutes and thirteen days ahead; never send late")
    local = when.astimezone(cal.ZoneInfo(calendar["timezone"]))
    if local.isoformat() != post["scheduled_local"]:
        raise ValueError("Local scheduled time does not match UTC/calendar timezone")
    if post["window"] in {"T-48h", "T-24h"}:
        cal.draft_metadata(post["gw"], post["window"], calendar,
                           scheduled_utc=post["scheduled_utc"], now=now)
    elif post["window"] in {"live", "day_review"}:
        windows = [w for w in cal.matchday_post_windows(post["gw"], calendar)
                   if w["window"] == post["window"] and w["anchor"] == post.get("anchor")]
        if len(windows) != 1 or not windows[0]["eligible"]:
            raise ValueError("No eligible official match-day window")
        window = windows[0]
        if post["window"] == "live" and post["scheduled_utc"] != window["scheduled_utc"]:
            raise ValueError("Watchlist time changed; regenerate and approve the actual time")
        if post["window"] == "day_review":
            from day_review_preview import review_data
            bootstrap = read(root / "data/raw/bootstrap-static.json")
            fixtures = read(root / "data/raw/fixtures.json")
            entry = os.environ.get("FPL_ENTRY_ID") or cal.read_config(root).get("entry_id")
            if not entry or not str(entry).isdigit():
                raise ValueError("FPL_ENTRY_ID required privately to reverify the day review")
            try:
                picks = cal.fetch_json(cal.API + f"entry/{entry}/event/{post['gw']}/picks/", attempts=1)
                live = cal.fetch_json(cal.API + f"event/{post['gw']}/live/", attempts=1)
            except cal.CalendarError:
                raise ValueError("Official manager returns unavailable; review held; private entry ID omitted") from None
            actual = review_data(window, bootstrap, fixtures, picks, live, now)
            expected = {k: v for k, v in post["data"].items() if k != "as_of_utc"}
            if {k: v for k, v in actual.items() if k != "as_of_utc"} != expected:
                raise ValueError("Official review data changed; regenerate and approve again")
            if actual["provisional"] and "provisional" not in caption.casefold():
                raise ValueError("Disclose provisional FPL points")
            if when < cal.utc(window["scheduled_utc"]):
                raise ValueError("Review precedes official minimum match-end window")
    return row


def verify_forecast(root, post, calendar, now, consumer, edition):
    if post["window"] == "day_review":
        return
    if consumer is None or edition is None:
        raise ValueError("Current canonical consumer and a newly fetched edition are required")
    # Reuse the existing validator/ranking path, never copy or recompute math.
    from post_drafts import select_players
    bootstrap = read(root / "data/raw/bootstrap-static.json")
    # Validate freshness at delivery too, so a fresh draft cannot be queued
    # beyond the canonical edition's own usable window.
    gw, captains, differentials, receipt = select_players(
        calendar, bootstrap, edition, consumer, cal.utc(post["scheduled_utc"]))
    if (gw["gw"], receipt["forecast_sha256"], str(receipt["run_id"])) != (
            post["gw"], post.get("forecast_sha256"), str(post.get("source_run"))):
        raise ValueError("Draft is from another forecast edition/gameweek; regenerate and approve")
    if post["window"] in {"T-48h", "T-24h"}:
        expected = differentials if post["window"] == "T-48h" else captains
        fields = ("id", "xpts", "xmins", "price", "ownership", "fixtures", "name", "club")
        if [[r[k] for k in fields] for r in post["players"]] != [[r[k] for k in fields] for r in expected]:
            raise ValueError("Canonical ranking or official player data changed; regenerate")
    if post["window"] == "chip_strategy":
        previous = [r for r in calendar["gameweeks"]
                    if cal.utc(r["fpl_deadline_utc"]) < cal.utc(gw["fpl_deadline_utc"])]
        if previous and not max(previous, key=lambda r: r["fpl_deadline_utc"])["finished"]:
            raise ValueError("Previous gameweek is incomplete")
        from chip_strategy_preview import content_from_chip_export
        content_from_chip_export(gw["gw"], calendar, read(edition / "metrics/chip_timing.json"))


def preflight(root, value, client, calendar, now, *, consumer=None, edition=None):
    post = value["draft"]
    if any(p.get("status") in {"submitting", "uncertain"} and p.get("payload_sha256") != digest(value)
           for p in ledger(root)):
        raise ValueError("Another unresolved Buffer attempt needs remote reconciliation first")
    verify_editorial(root, post, calendar, now)
    if read(root / "data/reschedule_required.json"):
        raise ValueError("Resolve and remotely verify calendar reschedule flags first")
    verify_forecast(root, post, calendar, now, consumer, edition)
    org, channel, cap = client.target()
    pending = client.posts(org["id"], channel["id"], ["scheduled", "sending", "error"])
    sent = client.posts(org["id"], channel["id"], ["sent"])
    if any(p["status"] in {"sending", "error"} for p in pending):
        raise ValueError("Reconcile sending/failed Buffer posts before another schedule")
    if len(pending) >= cap:
        raise ValueError("Buffer channel queue is full")
    if any(not p.get("sentAt") for p in sent):
        raise ValueError("Published history has unverified timestamps")
    recent = sorted(sent, key=lambda p: cal.utc(p["sentAt"]), reverse=True)[:30]
    if any(SequenceMatcher(None, post["caption"].casefold(), p["text"].casefold()).ratio() >= .85
           for p in [*pending, *recent]):
        raise ValueError("Duplicate or too-similar caption in actual Buffer history/queue")
    known = {p.get("buffer_id"): p for p in ledger(root) if p.get("buffer_id")}
    remote_ids = {p["id"] for p in [*pending, *sent]}
    if any(p.get("status") in {"scheduled", "queued"} and p.get("buffer_id") not in remote_ids
           for p in ledger(root)):
        raise ValueError("Local pending post is missing remotely; reconcile before scheduling")
    fixed = []
    for p in [*pending, *sent]:
        if p["channelId"] != channel["id"]:
            raise ValueError("Buffer returned a different channel")
        t = cal.utc(p["sentAt"] if p["status"] == "sent" else p["dueAt"])
        # Retain all posts capable of affecting this proposal, including midnight.
        if now - timedelta(days=2) <= t <= now + timedelta(days=15):
            saved = known.get(p["id"], {})
            fixed.append({**saved, "gw": saved.get("gw", 0),
                          "window": saved.get("window", "remote"),
                          "fpl_deadline_utc": saved.get("fpl_deadline_utc", cal.stamp(t)),
                          "scheduled_utc": cal.stamp(t), "id": p["id"]})
    logs = [json.loads(s) for s in (root / "data/posts.log").read_text().splitlines() if s.strip()]
    if post["window"] == "chip_strategy" and any(same_post(p, post) for p in logs
            if p.get("gw") is not None and p.get("fpl_deadline_utc") and p.get("window") == "chip_strategy"):
        raise ValueError("Chip guide already reported or delivered; require manual reconciliation")
    candidates = policy.candidate_windows(calendar, now, 14, posts=logs,
                         peak_hour=cal.read_config(root)["chip_strategy_peak_hour"])
    candidates = [p for p in candidates if not any(same_post(p, q) for q in fixed)]
    original = next((p for p in candidates if same_post(p, post)), None)
    if original is None and post["window"] == "day_review":
        future = [cal.utc(r["fpl_deadline_utc"]) for r in calendar["gameweeks"]
                  if cal.utc(r["fpl_deadline_utc"]) > cal.utc(post["fpl_deadline_utc"])]
        if not future:
            raise ValueError("No safe review expiry before next fantasy deadline")
        original = {**post, "expiry_utc": cal.stamp(min(future))}
    if original is None:
        raise ValueError("Draft has no current calendar-derived scheduling candidate")
    selected = {**original, **post}
    candidates = [p for p in candidates if not same_post(p, post)] + [selected]
    report = policy.resolve_conflicts(candidates, timezone=calendar["timezone"], now=now, fixed=fixed)
    cal._json_write(root / "out/buffer-conflicts.json", report)
    match = [p for p in report["proposed"] if same_post(p, post)]
    if report["blocked"] or len(match) != 1 or match[0]["scheduled_utc"] != post["scheduled_utc"]:
        raise ValueError("Conflict plan changes/blocks this post; regenerate at the proposed time and reapprove")
    return {"payload_sha256": digest(value), "channel": "@FPLVortexM", "channel_id": channel["id"],
            "organization_id": org["id"], "scheduled_utc": post["scheduled_utc"],
            "scheduled_local": post["scheduled_local"], "queue_count": len(pending),
            "queue_cap": cap, "actual_recent_posts_checked": len(recent), "conflict_report": report}


def reserve(root, value, approval, attempt, report, *, history_confirmed=False):
    if history_confirmed is not True:
        raise ValueError("Owner must confirm complete actual X/Buffer history coverage")
    if not approval or approval != digest(value):
        raise ValueError("Exact payload SHA256 approval is required")
    records = ledger(root)
    if any(same_post(p, value["draft"]) or p.get("payload_sha256") == approval for p in records):
        raise ValueError("Post already reserved/submitted; reconcile remotely, never retry automatically")
    if not attempt:
        raise ValueError("A unique scheduling attempt ID is required")
    records.append({**value["draft"], "payload_sha256": approval, "status": "submitting",
                    "attempt": attempt, "channel_id": report["channel_id"],
                    "organization_id": report["organization_id"], "approved_for_publishing": True,
                    "history_confirmed_by": os.environ.get("GITHUB_ACTOR", "owner CLI"),
                    "buffer_history_confirmed_complete": True})
    cal._json_write(root / "data/scheduled_posts.json", records)


def submit(root, value, image, approval, attempt, report, client):
    records = ledger(root)
    matches = [p for p in records if p.get("payload_sha256") == approval]
    if approval != digest(value) or len(matches) != 1:
        raise ValueError("No exact durable approval reservation")
    record = matches[0]
    if record["status"] != "submitting" or record["attempt"] != attempt:
        raise ValueError("Attempt already used or belongs to another run; reconcile")
    if (record["channel_id"], record["organization_id"]) != (report["channel_id"], report["organization_id"]):
        raise ValueError("Buffer target changed after approval reservation")
    try:
        committed = json.loads(subprocess.check_output(
            ["git", "show", "HEAD:data/scheduled_posts.json"], cwd=root, stderr=subprocess.DEVNULL))
    except (subprocess.CalledProcessError, OSError, ValueError):
        raise ValueError("Commit the exact approval reservation before any Buffer write") from None
    if record not in committed:
        raise ValueError("Approval reservation is not committed; no Buffer write allowed")
    # The workflow has committed the submitting state before this function runs.
    record["status"] = "uncertain"
    cal._json_write(root / "data/scheduled_posts.json", records)
    asset = client.upload(report["organization_id"], image)
    record["asset_id"] = asset
    cal._json_write(root / "data/scheduled_posts.json", records)
    created = client.create(report["channel_id"], value["draft"]["caption"], report["scheduled_utc"], asset)
    record["buffer_id"] = created["id"]
    cal._json_write(root / "data/scheduled_posts.json", records)
    remote = client.posts(report["organization_id"], report["channel_id"], ["scheduled"])
    checked = [p for p in remote if p["id"] == record["buffer_id"]]
    if len(checked) != 1:
        raise ValueError("Created post not found in actual queue; reconcile; do not resubmit")
    actual = checked[0]
    if (actual["channelId"] != report["channel_id"] or actual["status"] != "scheduled"
        or actual["text"] != value["draft"]["caption"]
        or cal.utc(actual["dueAt"]) != cal.utc(report["scheduled_utc"])
        or [a["id"] for a in actual["assets"]] != [asset]):
        raise ValueError("Remote post differs from exact approval; inspect Buffer before publication")
    record["status"] = "scheduled"
    record["remote_verified_at"] = cal.stamp(datetime.now(cal.UTC))
    cal._json_write(root / "data/scheduled_posts.json", records)
    return record["buffer_id"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "review", "reserve", "submit"])
    parser.add_argument("--packet", type=Path)
    parser.add_argument("--draft", type=Path)
    parser.add_argument("--image", type=Path)
    parser.add_argument("--id")
    parser.add_argument("--approve-sha256")
    parser.add_argument("--attempt")
    parser.add_argument("--consumer", type=Path)
    args = parser.parse_args()
    if args.action == "prepare":
        if not all((args.draft, args.image, args.id)):
            parser.error("prepare requires --draft, --image and --id")
        path, sha = prepare(ROOT, args.draft, args.image, args.id)
        print(path.relative_to(ROOT), sha)
        print("Unapproved packet prepared. Review the graphic, caption and exact times before scheduling.")
        return
    if not args.packet:
        parser.error("--packet is required")
    value, image = packet(ROOT, args.packet)
    if args.action in {"reserve", "submit"} and args.approve_sha256 != digest(value):
        parser.error("--approve-sha256 must match the exact reviewed packet")
    if args.action in {"reserve", "submit"} and os.environ.get("BUFFER_HISTORY_CONFIRMED") != "true":
        parser.error("Owner must confirm Buffer includes all recent and scheduled original X posts")
    client = BufferClient(os.environ.get("BUFFER_X_API_KEY"))
    calendar, _ = cal.refresh(ROOT)
    now = datetime.now(cal.UTC)
    cal.load_calendar(ROOT, now)  # Validate timezone and freshness after refresh.
    edition = None
    if value["draft"]["window"] != "day_review":
        if not args.consumer or not os.environ.get("FPL_DATA_READ_TOKEN"):
            parser.error("--consumer and FPL_DATA_READ_TOKEN are required")
        sys.path.insert(0, str(args.consumer.resolve()))
        try:
            from current import fetch_current
            edition = ROOT / "out/editions" / (args.action + "-" + str(os.getpid()))
            fetch_current(edition, token=os.environ["FPL_DATA_READ_TOKEN"])
        finally:
            sys.path.pop(0)
    report = preflight(ROOT, value, client, calendar, now, consumer=args.consumer, edition=edition)
    cal._json_write(ROOT / "out/buffer-review.json", report)
    print(json.dumps({k: v for k, v in report.items() if k not in {"channel_id", "organization_id"}}, indent=2))
    if args.action == "reserve":
        reserve(ROOT, value, args.approve_sha256, args.attempt, report, history_confirmed=True)
        print("Reservation saved. Commit it before submit; no Buffer write yet.")
    elif args.action == "submit":
        post_id = submit(ROOT, value, image, args.approve_sha256, args.attempt, report, client)
        print("Verified scheduled Buffer post:", post_id)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError) as exc:
        # External client errors are sanitized at the boundary; never print bodies/tokens.
        raise SystemExit(str(exc)) from None
