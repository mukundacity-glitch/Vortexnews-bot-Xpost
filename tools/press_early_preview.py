"""Early pre-deadline FPL team-news drafts. Never imports or calls X."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

UK = ZoneInfo("Europe/London")

from src.fpl_feed import MATCH_HISTORY_PATH
from src.rendering.press_preview import ROWS_PER_COLUMN, press_updates, render_press_preview
from tools.press_deadline_window import fetch_fpl_bootstrap, fetch_fpl_fixtures


def select_event(bootstrap, now):
    deadlines = []
    for row in bootstrap["events"]:
        deadline = datetime.fromisoformat(row["deadline_time"].replace("Z", "+00:00"))
        if deadline.tzinfo is None:
            raise ValueError("Official deadline must be timezone-aware")
        deadlines.append((deadline, str(row["id"])))
    deadlines.sort()
    for i, (deadline, event_id) in enumerate(deadlines):
        if now < deadline:
            previous = deadlines[i - 1][0] if i else deadline - timedelta(days=7)
            return {"event_id": event_id, "deadline": deadline, "previous": previous,
                    "cycle_key": f"{deadlines[0][0].isoformat()}:{event_id}"}
    return None


def release_target(event):
    """Estimated press-news release, not a confirmed press conference time.

    Standard Saturday morning deadline: Friday 16:30 London.
    Evening deadline: same day, no later than two and a half hours before the FPL lock.
    Reserve time for the two downstream graphics.
    """
    local = event["deadline"].astimezone(UK)
    cutoff = local - timedelta(hours=2, minutes=30)
    day = local.date() if local.hour >= 12 else local.date() - timedelta(days=1)
    predicted = datetime.combine(day, datetime.min.time(), UK).replace(hour=16, minute=30)
    return min(cutoff, predicted)


def plan(bootstrap, fixtures, now, history_path=MATCH_HISTORY_PATH, *, lead_hours=72, scheduled=False):
    event = select_event(bootstrap, now)
    if event is None or now < event["deadline"] - timedelta(hours=lead_hours):
        return {"state": "outside_pre_deadline_window"}
    target = release_target(event)
    if scheduled and now < target:
        return {"state": "collecting_until_release_target", "gameweek": event["event_id"],
                "release_target": target.isoformat()}
    if scheduled and now >= event["deadline"] - timedelta(hours=1):
        return {"state": "too_late_for_full_pre_deadline_sequence", "gameweek": event["event_id"]}
    cutoff = max(event["previous"], event["deadline"] - timedelta(hours=lead_hours))
    columns = press_updates(bootstrap, fixtures, event, now, history_path,
                            since=cutoff, limit=None, include_available=True)
    rows = [row for column in columns for row in column]
    if not rows:
        return {"state": "no_fresh_team_news", "gameweek": event["event_id"]}
    signature = [{"id": row["id"], "status": row["status"], "news": row["news"],
                  "chance": row["chance"], "opponents": row["opponents"],
                  "updated": row["updated"].isoformat()} for row in sorted(rows, key=lambda r: r["id"])]
    fingerprint = hashlib.sha256(json.dumps([event["event_id"], event["deadline"].isoformat(), signature],
                                             sort_keys=True).encode()).hexdigest()
    return {"state": "ready", "gameweek": event["event_id"], "deadline": event["deadline"],
            "cutoff": cutoff, "columns": columns, "fingerprint": fingerprint,
            "cycle_key": event["cycle_key"], "release_target": target.isoformat(),
            "conference_completion_verified": False, "source": "Official FPL API"}


def write_draft(result, output_dir, now):
    output_dir.mkdir(parents=True, exist_ok=True)
    if result["state"] != "ready":
        (output_dir / "status.json").write_text(json.dumps(result, indent=2))
        return
    columns = result["columns"]
    event = {"event_id": result["gameweek"]}
    count = max(1, *((len(column) + ROWS_PER_COLUMN - 1) // ROWS_PER_COLUMN for column in columns))
    for page in range(count):
        rows = tuple(column[page*ROWS_PER_COLUMN:(page+1)*ROWS_PER_COLUMN] for column in columns)
        render_press_preview(event, rows, now, output_dir / f"team_news_{page+1:02d}.png",
                             team_news_only=True, page=f"{page+1}/{count}")
    caption = (f"GW{event['event_id']} PRE-DEADLINE TEAM NEWS | "
               f"{sum(map(len, columns))} fresh FPL player updates. "
               "Official FPL API; conference completion not confirmed. #FPL #FPLVortex")
    (output_dir / "team_news.txt").write_text(caption + "\n", encoding="utf-8")
    (output_dir / "status.json").write_text(json.dumps(result, default=str, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--state-file", type=Path)
    parser.add_argument("--scheduled", action="store_true")
    args = parser.parse_args()
    bootstrap = fetch_fpl_bootstrap()
    now = datetime.now(timezone.utc)
    event = select_event(bootstrap, now)
    if event is None or now < event["deadline"] - timedelta(hours=72):
        result = {"state": "outside_pre_deadline_window"}
    else:
        fixtures = fetch_fpl_fixtures()
        now = datetime.now(timezone.utc)
        result = plan(bootstrap, fixtures, now, scheduled=args.scheduled)
    state = args.state_file
    if result["state"] == "ready" and state and state.exists():
        previous = json.loads(state.read_text(encoding="utf-8"))
        if previous.get("cycle_key") == result["cycle_key"]:
            result = {"state": "already_generated_this_gameweek", "gameweek": result["gameweek"],
                      "fingerprint": previous.get("fingerprint")}
    write_draft(result, args.output_dir, now)
    if result["state"] == "ready" and state:
        state.parent.mkdir(parents=True, exist_ok=True)
        temporary = state.with_suffix(".tmp")
        temporary.write_text(json.dumps({"cycle_key": result["cycle_key"], "fingerprint": result["fingerprint"]}), encoding="utf-8")
        temporary.replace(state)
    print(f"FPL-only early team news: {result['state']}; X posts: 0")


if __name__ == "__main__":
    main()
