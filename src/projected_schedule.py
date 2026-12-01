"""Projected-goal timing, observations and shared scheduler inputs."""
from datetime import timedelta, time
from zoneinfo import ZoneInfo
from src.central_scheduler import Candidate, plan
from src.press_schedule import parse_time


def et(value, zone):
    return value.astimezone(ZoneInfo(zone)).isoformat()


def observe(previous, fixtures, prices, now, zone):
    state = {"schema_version":1,"observed_at_et":et(now,zone),"fixtures":{},"prices":prices,
             "receipts":previous.get("receipts",[])}
    old = previous.get("fixtures",{})
    for f in fixtures:
        fid = str(f["id"])
        before = old.get(fid,{})
        finished = f.get("finished") is True
        first = before.get("first_observed_finished_et") if finished else None
        if finished and before.get("finished") is False:
            first = et(now,zone)
        state["fixtures"][fid] = {"event":f.get("event"),"finished":finished,
                                  "first_observed_finished_et":first}
    changes = [pid for pid,p in prices.items() if pid in previous.get("prices",{}) and previous["prices"][pid]!=p]
    # Record an event-level transition only when the prior observation
    # covered the same fixture set and at least one was not finished.
    state["event_finish_et"] = {}
    event_ids = {f["event"] for f in fixtures if f.get("event") is not None}
    for event in event_ids:
        fs = [f for f in fixtures if f.get("event")==event]
        ids = {str(f["id"]) for f in fs}
        old_ids = {fid for fid, row in old.items() if row.get("event")==event}
        if not all(f.get("finished") is True for f in fs):
            continue
        prior_finish = previous.get("event_finish_et",{}).get(str(event))
        if prior_finish and ids==old_ids:
            state["event_finish_et"][str(event)] = prior_finish
        elif ids==old_ids and any(old[fid].get("finished") is False for fid in ids):
            state["event_finish_et"][str(event)] = et(now,zone)
    state["price_change_observed_et"] = et(now,zone) if changes else previous.get("price_change_observed_et")
    return state, changes


def combined_plan(bootstrap, fixtures, press_windows, press_plan, state, *, now,
                  snapshot_id, policy, cfg, data_event, changes, extra_candidates=()):
    zone = policy["timezone"]
    gap = timedelta(minutes=policy["minimum_gap_minutes"])
    receipt_rows = state.get("receipts",[])
    receipts = [(r["key"],parse_time(r["delivered_at_et"])) for r in receipt_rows if r.get("confirmed") is True]
    blocks = [r["key"] for r in receipt_rows if r.get("confirmed") is not True]
    candidates, reasons = list(extra_candidates), []
    windows = {w["window_id"]:w for w in press_windows}
    for row in press_plan:
        if row["status"]=="preview_only":
            w = windows[row["window_id"]]
            candidates.append(Candidate("press_conference",row["window_id"],parse_time(row["scheduled_at"]),
                                        parse_time(w["cutoff_utc"]),snapshot_id))
    events = sorted(bootstrap["events"],key=lambda e:parse_time(e["deadline_time"]))
    season = parse_time(events[0]["deadline_time"]).astimezone(ZoneInfo(zone)).date().isoformat()
    next_event = next((e for e in events if parse_time(e["deadline_time"])>now),None)
    current = next((e for e in events if e.get("is_current")),None)
    if next_event:
        event = next_event["id"]
        deadline = parse_time(next_event["deadline_time"])
        safe = deadline-timedelta(minutes=cfg["deadline_safety_buffer_minutes"])
        first = next((w for w in press_windows if w["event_id"]==event and w["reference_type"]=="fpl_deadline"),None)
        first_key = "press_conference:"+first["window_id"] if first else None
        actual = [t for k,t in receipts if k==first_key]
        # Receipt metadata survives the press window disappearing after delivery.
        actual += [parse_time(r["delivered_at_et"]) for r in receipt_rows
                   if r.get("confirmed") is True and r.get("post_type")=="press_conference"
                   and r.get("event_id")==event and r.get("reference_type")=="fpl_deadline"]
        planned = [parse_time(p["scheduled_at"]) for p in press_plan if first and p["window_id"]==first["window_id"] and p["scheduled_at"]]
        reference = max(actual) if actual else (planned[0] if planned else None)
        post_a = f"{season}:event:{event}:A"
        if reference and data_event==event:
            ready = max(reference+max(gap,timedelta(minutes=cfg["post_a_gap_minutes"])),now)
            if ready <= safe:
                candidates.append(Candidate("projected_goals",post_a,ready,safe+timedelta(seconds=1),snapshot_id))
                reasons.append({"key":post_a,"reason":"confirmed press receipt" if actual else "conditional on planned press; not delivery-authorized"})
            else:
                reasons.append({"key":post_a,"reason":"deadline buffer or minimum gap impossible"})
        else:
            reasons.append({"key":post_a,"reason":"missing press reference or verified projections"})
        if current and current["id"]!=event:
            fs = [f for f in fixtures if f.get("event")==current["id"]]
            observed = state.get("event_finish_et",{}).get(str(current["id"]))
            key = f"{season}:event:{event}:B"
            if fs and all(f.get("finished") is True for f in fs) and observed and reference and data_event==event:
                ready = parse_time(observed)+timedelta(hours=cfg["post_b_delay_hours"])
                local = ready.astimezone(ZoneInfo(zone))
                opens, closes = time.fromisoformat(policy["daytime_start"]),time.fromisoformat(policy["daytime_end"])
                if not opens<=local.time()<closes:
                    day = local.date()+timedelta(days=1) if local.time()>=closes else local.date()
                    ready = local.replace(year=day.year,month=day.month,day=day.day,
                        hour=time.fromisoformat(cfg["preferred_next_morning"]).hour,
                        minute=time.fromisoformat(cfg["preferred_next_morning"]).minute,second=0,microsecond=0)
                    reasons.append({"key":key,"reason":"night shift to preferred morning"})
                end = reference-gap+timedelta(seconds=1)
                if max(now,ready)<end:
                    candidates.append(Candidate("projected_goals",key,ready,end,snapshot_id))
                else:
                    reasons.append({"key":key,"reason":"midweek cutoff; skip in favor of A"})
            else:
                reasons.append({"key":key,"reason":"missing observed finish transition, press reference or data"})
        if changes:
            # Price lane remains a proposal until its own approved renderer is connected.
            key = f"{season}:price:{state['price_change_observed_et'][:10]}"
            if now<deadline:
                candidates.append(Candidate("price_change",key,now,deadline,snapshot_id))
    rows = plan(candidates,now=now,published=receipts,blocked_keys=blocks,
                gap_minutes=policy["minimum_gap_minutes"],timezone_name=zone,
                opens=time.fromisoformat(policy["daytime_start"]),closes=time.fromisoformat(policy["daytime_end"]))
    for row in rows:
        if row["scheduled_at"]:
            row["scheduled_at_et"] = et(parse_time(row["scheduled_at"]),zone)
    return rows,reasons
