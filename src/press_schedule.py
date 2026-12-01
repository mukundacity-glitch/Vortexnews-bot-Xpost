"""Matchday press windows derived only from official FPL fixture timestamps."""
from datetime import datetime, timedelta, time, timezone
from hashlib import sha256
from zoneinfo import ZoneInfo

from src.central_scheduler import Candidate, aware, plan


def parse_time(value):
    if not isinstance(value, str):
        raise ValueError("missing timestamp")
    return aware(datetime.fromisoformat(value.replace("Z", "+00:00")))


def event_windows(bootstrap, fixtures, *, now, snapshot_id, policy, published=(),
                  blocked_keys=(), published_fixture_ids=(), conferences=()):
    now = aware(now)
    zone = ZoneInfo(policy["timezone"])
    offset = timedelta(hours=float(policy["post_offset_hours"]))
    opens = time.fromisoformat(policy["daytime_start"])
    closes = time.fromisoformat(policy["daytime_end"])
    if offset <= timedelta(0) or opens >= closes:
        raise ValueError("invalid press timing policy")
    events = {int(e["id"]): e for e in bootstrap["events"] if not e.get("finished")}
    # Select current unfinished event AND next event. After the deadline, future
    # matchdays of the current event remain eligible; no next-deadline-only gate.
    eligible_ids = {int(e["id"]) for e in events.values()
                    if e.get("is_current") or e.get("is_next")}
    if not eligible_ids:
        return [], []
    evidence = {(row["fixture_id"], row["team_id"]): row for row in conferences}
    candidates, windows = [], []
    already_covered = set(published_fixture_ids)
    for event_id in sorted(eligible_ids):
        event = events[event_id]
        deadline = parse_time(event["deadline_time"])
        rows = [f for f in fixtures if f.get("event") == event_id]
        known = sorted([(parse_time(f["kickoff_time"]), f) for f in rows
                        if f.get("kickoff_time")], key=lambda pair: pair[0])
        if not known:
            continue
        first = known[0][0]
        difference = (first - deadline).total_seconds() / 60
        by_day = {}
        for kickoff, fixture in known:
            by_day.setdefault(kickoff.astimezone(zone).date(), []).append((kickoff, fixture))
        for day, group in sorted(by_day.items()):
            open_fixtures = [(k, f) for k, f in group
                             if k > now and not f.get("started") and not f.get("finished")
                             and f["id"] not in already_covered]
            if not open_fixtures:
                continue
            # Group identity comes from fixture IDs, not a hard-coded date.
            ids = sorted(f["id"] for _, f in group)
            digest = sha256(",".join(map(str, ids)).encode()).hexdigest()[:16]
            key = f"event:{event_id}:fixtures:{digest}"
            kickoff = group[0][0]
            first_window = day == first.astimezone(zone).date()
            reference = deadline if first_window else kickoff
            cutoff = min(reference, open_fixtures[0][0])
            target = reference - offset
            local = target.astimezone(zone)
            # Prefer nearest daytime slot BEFORE cutoff. Never move earlier
            # than now or a known future conference's scheduled start.
            earliest = now
            clubs = []
            for _, fixture in open_fixtures:
                for team_id in (fixture["team_h"], fixture["team_a"]):
                    record = evidence.get((fixture["id"], team_id), {})
                    status = record.get("status", "awaiting_confirmation")
                    if status not in ("confirmed", "estimated", "done"):
                        status = "awaiting_confirmation"
                    clubs.append({"fixture_id": fixture["id"], "team_id": team_id,
                                  "status": status,
                                  "scheduled_at_utc": record.get("scheduled_at_utc"),
                                  "source_url": record.get("source_url"),
                                  "schedule_source_url": record.get("schedule_source_url"),
                                  "actual_start_verified": False})
                    if status == "confirmed" and record.get("scheduled_at_utc"):
                        earliest = max(earliest, parse_time(record["scheduled_at_utc"]))
            adjusted = target
            reason = None
            if not opens <= local.time() < closes:
                opening = datetime.combine(local.date(), opens, tzinfo=zone)
                closing = datetime.combine(local.date(), closes, tzinfo=zone) - timedelta(minutes=1)
                prev_close = closing - timedelta(days=1) if local < opening else closing
                next_open = opening if local < opening else opening + timedelta(days=1)
                safe = [v.astimezone(timezone.utc) for v in (prev_close, next_open)
                        if earliest <= v.astimezone(timezone.utc) < cutoff]
                if safe:
                    adjusted = min(safe, key=lambda v: abs(v-target))
                    reason = "nearest_safe_daytime_slot"
                else:
                    reason = "no_safe_daytime_slot"
            ready = max(adjusted, earliest)
            row = {"window_id": key, "event_id": event_id, "fixture_ids": ids,
                   "active_fixture_ids": [f["id"] for _, f in open_fixtures],
                   "clubs": clubs, "kickoff_utc": kickoff.isoformat(),
                   "reference_type": "fpl_deadline" if first_window else "first_kickoff",
                   "reference_utc": reference.isoformat(), "target_utc": target.isoformat(),
                   "target_eastern": target.astimezone(zone).isoformat(),
                   "cutoff_utc": cutoff.isoformat(),
                   "deadline_to_first_kickoff_minutes": difference,
                   "deadline_discrepancy": difference != 90,
                   "adjustment_reason": reason,
                   "readiness": "complete" if all(c["status"] == "done" for c in clubs)
                                else "awaiting_news"}
            windows.append(row)
            if ready < cutoff and reason != "no_safe_daytime_slot":
                candidates.append(Candidate("press_conference", key, ready, cutoff, snapshot_id))
            else:
                row["adjustment_reason"] = reason or "cutoff_passed"
    scheduled = plan(candidates, now=now, published=published, blocked_keys=blocked_keys,
                     gap_minutes=int(policy["minimum_gap_minutes"]),
                     timezone_name=policy["timezone"], opens=opens, closes=closes)
    return windows, scheduled
