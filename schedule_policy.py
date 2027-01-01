"""Read-only X scheduling proposal; never writes to Buffer."""
from __future__ import annotations
import argparse
import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import fpl_calendar as cal

PRIORITY = {
    "T-3h": 1, "T-1h": 1, "T-24h": 2, "T-48h": 2,
    "live": 3, "day_review": 4, "recap": 5,
    "transfer_decision": 6, "buy_or_roll": 7, "chip_strategy": 8,
}
CAP = 3
SPACING = timedelta(minutes=90)
OPTIONAL = {"transfer_decision", "buy_or_roll"}
BLOCKERS = {"T-48h", "T-24h"}


def key(post):
    return (post["gw"], post["fpl_deadline_utc"], post["window"], post.get("anchor"))


def chip_strategy_candidate(row, calendar, now, peak_hour=19, posts=()):
    """One optional evening slot before the next fantasy deadline."""
    zone = ZoneInfo(calendar["timezone"])
    lock = cal.utc(row["fpl_deadline_utc"])
    if row["finished"] or now >= lock:
        return None
    if any(p.get("gw") == row["gw"] and p.get("window") == "chip_strategy"
           and p.get("fpl_deadline_utc") == row["fpl_deadline_utc"]
           and (p.get("status") in {"published", "scheduled", "queued"} or p.get("png"))
           for p in posts):
        return None
    previous = max((r for r in calendar["gameweeks"] if cal.utc(r["fpl_deadline_utc"]) < lock),
                   key=lambda r:cal.utc(r["fpl_deadline_utc"]),default=None)
    if previous and any(not m["kickoff_utc"] for m in previous["matches"]):
        return None
    finish_est = max((cal.utc(m["kickoff_utc"])+timedelta(hours=2)
                      for m in (previous or {}).get("matches",[]) if m["kickoff_utc"]),
                     default=now)
    day = lock.astimezone(zone).date() - timedelta(days=1)
    peak = datetime.combine(day,datetime.min.time(),tzinfo=zone)+timedelta(hours=peak_hour)
    limit = datetime.combine(day+timedelta(days=1),datetime.min.time(),tzinfo=zone)
    expiry = min(limit.astimezone(cal.UTC),lock,peak.astimezone(cal.UTC)+timedelta(hours=3))
    desired = max(peak.astimezone(cal.UTC),finish_est)
    if desired < now or desired >= expiry:
        return None
    return {"gw":row["gw"],"window":"chip_strategy","fpl_deadline_utc":row["fpl_deadline_utc"],
            "scheduled_utc":cal.stamp(desired),"scheduled_local":desired.astimezone(zone).isoformat(),
            "expiry_utc":cal.stamp(expiry),"requires_fresh_canonical_edition":True,
            "requires_previous_matches_complete":True,"optional":True}


def candidate_windows(calendar, now, days=4, *, posts=(), peak_hour=19):
    """Calendar-derived candidates only, including conditional content slots."""
    zone = ZoneInfo(calendar["timezone"])
    local_today = now.astimezone(zone).date()
    end_day = local_today + timedelta(days=days)
    candidates = []
    rows = calendar["gameweeks"]
    for row in rows:
        lock = cal.utc(row["fpl_deadline_utc"])
        future_locks = [cal.utc(r["fpl_deadline_utc"]) for r in rows
                        if cal.utc(r["fpl_deadline_utc"]) > lock]
        next_lock = min(future_locks, default=None)
        if not row["finished"] and lock > now:
            for name, w in cal.posting_windows(row["gw"], calendar).items():
                if name in PRIORITY:
                    candidates.append({**w, "expiry_utc": cal.stamp(lock),
                                       "requires_verified_news": name == "T-1h"})
        chip=chip_strategy_candidate(row,calendar,now,peak_hour,posts)
        if chip:
            candidates.append(chip)
        # Include the final-day recap even when its match day was earlier.
        for offset in sorted({w["day_offset"] for w in cal.matchday_post_windows(row["gw"], calendar)}):
            for w in cal.day_post_plan(row["gw"], offset, calendar, now=now)["posts"]:
                kind = w["window"]
                requested = cal.utc(w["scheduled_utc"])
                if kind == "live":
                    expiry = cal.utc(w["kickoff_utc"])
                elif kind == "recap":
                    expiry = requested + timedelta(hours=12, seconds=1)
                    if next_lock:
                        expiry = min(expiry, next_lock)
                else:
                    # No review/transfer for an old gameweek after next lock.
                    expiry = next_lock or requested + timedelta(days=1)
                candidates.append({**w, "expiry_utc": cal.stamp(expiry)})
    return [p for p in candidates
            if cal.utc(p["scheduled_utc"]) >= now
            and cal.utc(p["scheduled_utc"]).astimezone(zone).date() < end_day]


def resolve_conflicts(candidates, *, timezone="America/New_York", now=None, fixed=()):
    """Prioritize all candidates together. Fixed posts are immutable actuals.

    A pending Buffer post belongs in candidates, not fixed, so any change
    becomes a proposal requiring approval and verified remote reconciliation.
    """
    zone = ZoneInfo(timezone)
    now = cal.utc(now or datetime.now(cal.UTC))
    accepted = [{**p, "scheduled_utc": cal.stamp(cal.utc(p["scheduled_utc"]))}
                for p in fixed]
    report, scheduled, seen = [], [], set()
    protected_conflict = False
    for p in sorted(candidates, key=lambda p:(PRIORITY[p["window"]], cal.utc(p["scheduled_utc"]), key(p)[:3], str(p.get("anchor")))):
        k = key(p)
        if k in seen:
            raise cal.CalendarError("Duplicate scheduling candidate")
        seen.add(k)
        desired = cal.utc(p["scheduled_utc"])
        expiry = cal.utc(p["expiry_utc"])
        if p["window"] == "recap":
            expiry = min(expiry, desired + timedelta(hours=12, seconds=1))
        t = max(desired, now)
        local_day = lambda v: v.astimezone(zone).date()
        occupied = lambda q: cal.utc(q["scheduled_utc"])
        reasons = set()
        status = None
        # Optional posts are suppressed by a poll/differentials on the original
        # day or next day, or on the proposed moved day or next day.
        def blocked(day):
            return any(q["window"] in BLOCKERS and local_day(occupied(q)) in
                       {day, day + timedelta(days=1)} for q in accepted)
        if p["window"] in OPTIONAL and blocked(local_day(desired)):
            status = "skipped"; reasons.add("captain_or_differentials_on_day_or_next")
        if status is None and p["window"] == "transfer_decision":
            reviews = [occupied(q) for q in accepted if q["window"] == "day_review"
                       and q["gw"] == p["gw"] and q.get("anchor") == p.get("anchor")]
            if not reviews:
                status = "skipped"; reasons.add("no_matching_day_review")
            else:
                t = max(t, max(reviews) + SPACING)
        while status is None and t < expiry:
            day = local_day(t)
            if p["window"] in OPTIONAL and blocked(day):
                status = "skipped"; reasons.add("captain_or_differentials_on_day_or_next"); break
            if sum(local_day(occupied(q)) == day for q in accepted) >= CAP:
                reasons.add("daily_cap")
                next_day = day + timedelta(days=1)
                t = datetime.combine(next_day, datetime.min.time(), tzinfo=zone).astimezone(cal.UTC)
                continue
            collisions = [occupied(q) for q in accepted if abs(occupied(q)-t) < SPACING]
            if collisions:
                reasons.add("minimum_spacing")
                t = max(collisions) + SPACING
                continue
            status = "kept" if t == desired else "moved"
            updated = {**p, "scheduled_utc": cal.stamp(t), "scheduled_local": t.astimezone(zone).isoformat(),
                       "original_scheduled_utc": cal.stamp(desired), "requires_approval": True,
                       "revalidate_content_for_actual_time": t != desired}
            accepted.append(updated); scheduled.append(updated)
        if status is None:
            status = "blocked_scorecard" if p["window"] == "recap" else "skipped"
            reasons.add("no_legal_slot_before_expiry")
            if status == "blocked_scorecard":
                protected_conflict = True
        report.append({"gw":p["gw"],"window":p["window"],"anchor":p.get("anchor"),
                       "status":status,"original_local":desired.astimezone(zone).isoformat(),
                       "proposed_local":t.astimezone(zone).isoformat() if status in {"kept","moved"} else None,
                       "reason":sorted(reasons)})
    # Check fixed conflicts too; no permissive schedule if actual queue and
    # proposed schedule do not satisfy cap and separation.
    counts = {}
    times = sorted(cal.utc(p["scheduled_utc"]) for p in accepted)
    for t in times:
        day = t.astimezone(zone).date()
        counts[day] = counts.get(day,0)+1
    valid = all(n<=CAP for n in counts.values()) and all(b-a>=SPACING for a,b in zip(times,times[1:]))
    return {"proposed":sorted(scheduled,key=lambda p:p["scheduled_utc"]),
            "conflicts":report,"valid":valid,"blocked":protected_conflict or not valid,
            "requires_owner_review":True,"buffer_mutated":False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=4)
    args=parser.parse_args()
    now=datetime.now(cal.UTC)
    calendar=cal.load_calendar(now=now)
    if not 1 <= args.days <= 14:
        parser.error("--days must be between 1 and 14")
    log=cal.ROOT/"data/posts.log"
    records=[json.loads(line) for line in log.read_text().splitlines() if line.strip()] if log.exists() else []
    candidates=candidate_windows(calendar,now,args.days,posts=records,
                                 peak_hour=cal.read_config()["chip_strategy_peak_hour"])
    # A local queue record can be used to include already-pending proposals.
    # It is NOT evidence of the actual remote queue or publication.
    occupancy=json.loads((cal.ROOT/"data/scheduled_posts.json").read_text())
    fixed=[p for p in occupancy if p.get("status")=="published" and p.get("published_verified") is True]
    pending=[p for p in occupancy if p.get("status") in {"scheduled","queued"}]
    if pending:
        # Preserve the remote IDs, but replan according to higher priority.
        bykey={key(p):p for p in pending}
        candidates=[{**p, **{k:v for k,v in bykey.get(key(p),{}).items() if k in {"id","buffer_id","status"}}}
                    for p in candidates]
        missing=[p for p in pending if key(p) not in {key(q) for q in candidates}]
        if missing:
            raise cal.CalendarError("Existing pending posts outside candidate plan; reconcile queue first")
    print(json.dumps(resolve_conflicts(candidates, timezone=calendar["timezone"],now=now,fixed=fixed),indent=2))


if __name__=="__main__":
    main()

