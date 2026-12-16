"""One official-deadline clock for read-only FPL report generation."""
from datetime import datetime, timedelta, timezone, time
from zoneinfo import ZoneInfo

from src.fpl_feed import finalized_gameweek
from src.market_odds import MARKET_MAX_AGE, MARKET_REPORT_KINDS, _utc
from tools.press_early_preview import select_event, release_target

ET = ZoneInfo("America/New_York")
PREDEADLINE = ("press", "projected_pre", "players")
WILDCARD_DELAY = timedelta(hours=36)
ALL = (*PREDEADLINE, "availability_after", "availability_28h", "projected_after", "manager_review", "wildcard", "price", "radar", "six_differentials")


def new_state():
    return {"schema_version": 1, "done": {}, "observed_finished": {}}


def check_state(state):
    if (state.get("schema_version") != 1 or not isinstance(state.get("done"), dict)
            or not isinstance(state.get("observed_finished"), dict)
            or not isinstance(state.get("official_price", {}), dict)
            or not isinstance(state.get("reviews", {}), dict)
            or not isinstance(state.get("pending", {}), dict)
            or not isinstance(state.get("missed", {}), dict)):
        raise ValueError("Invalid draft ledger; refusing reset")
    return state


def _season(snapshot):
    return min(_utc(e["deadline_time"]) for e in snapshot["bootstrap"]["events"]).date().isoformat()


def observe(snapshot, state, now):
    season = _season(snapshot)
    events = snapshot["bootstrap"]["events"]
    started = [event for event in events if _utc(event["deadline_time"]) <= now]
    review = None
    if started:
        current = max(started, key=lambda event: _utc(event["deadline_time"]))
        review = state.setdefault("reviews", {}).setdefault(
            season, {"first_event": current["id"], "settled_at": {}})
    for event in events:
        gw = event["id"]
        matches = [f for f in snapshot["fixtures"] if f.get("event") == gw]
        if event.get("finished") is True and matches and all(f.get("finished") is True for f in matches):
            state["observed_finished"].setdefault(f"{season}:{gw}", now.isoformat())
        if review is not None and gw >= review["first_event"] and finalized_gameweek(event, matches):
            review["settled_at"].setdefault(str(gw), now.isoformat())


def coverage_ready(snapshot, event, now):
    """All participating clubs have a fresh FPL news entry. Not conference proof."""
    clubs = {f[key] for f in snapshot["fixtures"] if str(f.get("event")) == event["event_id"]
             for key in ("team_h","team_a")}
    cutoff = max(event["previous"], event["deadline"]-timedelta(hours=72))
    covered = set()
    for p in snapshot["bootstrap"]["elements"]:
        if not p.get("news") or not p.get("news_added"):
            continue
        try:
            stamp = _utc(p["news_added"])
        except (ValueError, TypeError):
            continue
        if cutoff <= stamp <= now:
            covered.add(p.get("team"))
    return bool(clubs) and clubs <= covered


def wildcard_source_due(state, now):
    """Check the prior observed finish before downloading the read-only renderer."""
    observed = state["observed_finished"]
    if not observed:
        return False
    season, completed = max((key.rsplit(":", 1)[0], int(key.rsplit(":", 1)[1])) for key in observed)
    target = _utc(observed[f"{season}:{completed}"]) + WILDCARD_DELAY
    return target <= now and f"{season}:gw{completed+1}:wildcard" not in state["done"]


def pre_kickoff_availability_target(fixtures, gameweek):
    kickoffs = [fixture.get("kickoff_time") for fixture in fixtures
                if fixture.get("event") == gameweek]
    try:
        return min((_utc(kickoff) for kickoff in kickoffs)) - timedelta(hours=24)
    except (ValueError, OverflowError):
        # An empty slate or unresolved kickoff cannot establish the first match.
        return None


def market_refresh_due(kind, key, prior, target, cutoff, now, editorial_receipts):
    """Recover one expired native market draft, not a historical or sent edition."""
    if (editorial_receipts is None or kind not in MARKET_REPORT_KINDS
            or prior.get("status") != "generated" or not prior.get("market_as_of")
            or prior.get("market_refreshed_at") or cutoff is None
            or now >= cutoff - timedelta(hours=1)
            or not 7 <= now.astimezone(ET).hour < 20):
        return False
    terminal_or_pending = {"sent", "reserved", "awaiting", "needs_review"}
    delivery = editorial_receipts.get(key, {})
    if delivery.get("status") in terminal_or_pending:
        return False
    try:
        if (now < _utc(prior["market_as_of"]) + MARKET_MAX_AGE
                or now < _utc(prior.get("scheduled_for") or prior.get("target") or target.isoformat())):
            return False
        if delivery.get("retry_at") and now < _utc(delivery["retry_at"]):
            return False
    except (ValueError, TypeError, OverflowError) as exc:
        print(f"::warning::Market refresh skipped for {kind}: invalid timestamp ({type(exc).__name__})")
        return False
    content = prior.get("content_key")
    return not content or not any(r.get("content_key") == content and r.get("status") in terminal_or_pending
                                  for r in editorial_receipts.values())


def plan(snapshot, state, now, *, preview=False, editorial_receipts=None):
    check_state(state)
    event = select_event(snapshot["bootstrap"], now)
    season = _season(snapshot)
    jobs = []
    def add(kind, key, target, cutoff, gw):
        prior_receipt = state["done"].get(key, {})
        waiting_for_press = kind in PREDEADLINE and prior_receipt.get("release_status") == "awaiting_verified_press_report"
        previous_draft = prior_receipt or state.get("pending", {}).get(key, {})
        refresh = not preview and market_refresh_due(kind, key, previous_draft, target, cutoff, now, editorial_receipts)
        if preview or (target <= now and (cutoff is None or now < cutoff)
                       and (key not in state["done"] or waiting_for_press or refresh)):
            job = {"kind": kind, "key": key, "gameweek": gw,
                   "target": target.isoformat(), "cutoff": cutoff.isoformat() if cutoff else None}
            if refresh:
                job["market_refresh"] = True
            jobs.append(job)
    if event:
        gw = int(event["event_id"])
        cutoff = event["deadline"]
        target = release_target(event)
        if cutoff-timedelta(hours=72) <= now and coverage_ready(snapshot, event, now):
            target = min(target, now)
        # Generate all three as soon as due; future delivery slots do not delay
        # generation. A missing press result must not suppress the other drafts.
        for kind in PREDEADLINE:
            add(kind, f"{season}:gw{gw}:{kind}", target, cutoff, gw)
        if not preview:
            availability_target = pre_kickoff_availability_target(snapshot["fixtures"], gw)
            prior = state["observed_finished"].get(f"{season}:{gw-1}")
            if prior:
                finished = _utc(prior)
                add("availability_after",f"{season}:gw{gw}:availability_after",
                    finished+timedelta(hours=1),cutoff,gw)
                add("projected_after",f"{season}:gw{gw}:projected_after",
                    finished+timedelta(hours=4),cutoff,gw)
                add("wildcard", f"{season}:gw{gw}:wildcard", finished+WILDCARD_DELAY, cutoff, gw)
            if availability_target is not None:
                # Keep the stored edition key so existing receipts still suppress duplicates.
                add("availability_28h",f"{season}:gw{gw}:availability_28h",
                    availability_target,cutoff,gw)
    if not preview:
        review = state.get("reviews", {}).get(season, {})
        for gameweek, observed in review.get("settled_at", {}).items():
            review_gw = int(gameweek)
            reviewed_event = next(e for e in snapshot["bootstrap"]["events"] if e["id"] == review_gw)
            review_matches = [f for f in snapshot["fixtures"] if f.get("event") == review_gw]
            if finalized_gameweek(reviewed_event, review_matches):
                add("manager_review", f"{season}:gw{review_gw}:manager_review", _utc(observed), None, review_gw)
        local = now.astimezone(ET)
        price_target = datetime.combine(local.date(), time(19, 30), ET)
        add("price",f"price:{price_target.date().isoformat()}",price_target,
            price_target+timedelta(minutes=20),int(event["event_id"]) if event else None)
    if not preview and event and local.weekday() != 4:
        radar_start = datetime.combine(local.date(), time(11, 30), ET)
        radar_end = min(radar_start + timedelta(minutes=90), event["deadline"])
        recent_radar = any(
            key.startswith("radar:") and isinstance(receipt, dict) and receipt.get("generated_at")
            and abs(now - _utc(receipt["generated_at"])) < timedelta(hours=3)
            for key, receipt in state["done"].items()
        )
        if not recent_radar:
            add("radar", f"radar:{local.date().isoformat()}", radar_start, radar_end, gw)
    # One Wednesday editorial draft; existing due reports have priority.
    # Actual account-wide release spacing is a separate scheduler dependency.
    if not preview and event and local.weekday() == 2:
        start = datetime.combine(local.date(), time(14, 45), ET)
        end = min(datetime.combine(local.date(), time(18), ET), event["deadline"])
        key = f"six_differentials:{local.date().isoformat()}"
        reservations = [target + timedelta(minutes=m) for m in (0, 20, 40)]
        reservations.append(price_target)
        if availability_target is not None:
            reservations.append(availability_target)
        if prior:
            reservations.extend(finished+timedelta(hours=h) for h in (1, 4))
        recent = [r["generated_at"] for r in state["done"].values()
                  if isinstance(r, dict) and r.get("generated_at")]
        clear = all(abs(now - _utc(stamp)) >= timedelta(minutes=20) for stamp in recent)
        clear = clear and all(abs(now - stamp) >= timedelta(minutes=20) for stamp in reservations)
        # A previously failed team-news attempt must not starve the Wednesday
        # editorial slot for the rest of the window. Keep retrying it, and
        # preserve priority for new press jobs and every other due report.
        pending = state.get("pending", {})
        blocking = [job for job in jobs if not (
            (job["kind"] == "press" and job["key"] in pending)
            or (job["kind"] in PREDEADLINE
                and pending.get(job["key"], {}).get("last_error") == "awaiting_verified_press_report")
        )]
        if not blocking and clear:
            add("six_differentials", key, start, end, gw)
    # Pre-deadline reports win resource contention. The same image may serve two
    # simultaneously due editions; do not issue duplicate market requests.
    order = {kind:i for i,kind in enumerate(ALL)}
    return sorted(jobs,key=lambda j:order[j["kind"]])
