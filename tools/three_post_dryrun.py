"""Manual dry-run data audit for the six approved post families.

Never imports or invokes an X publisher. The local file lock and state are
only durable on a persistent filesystem; Actions artifacts are NOT a
production cross-run ledger. Missing inputs produce blocked statuses.
"""
from datetime import datetime, timezone
from pathlib import Path
import fcntl
import hashlib
import json
import os
from time import sleep

import task2_price_watch as task2
from src.xgi_review import completed_event, build as build_xgi, candidate as xgi_candidate, caption as xgi_caption
from src.rendering.xgi_review import render as render_xgi
from src.expert_consensus import validate_feed, weekly_candidate, caption as expert_caption
from src.rendering.expert_consensus import render as render_experts
from src.players_to_consider import transfer_observation, select, morning_candidate, caption as players_caption
from src.rendering.players_to_consider import render as render_players
from src.projected_goals import sideline_rows, market_rows, solio_check, injury_context
from src.projected_schedule import observe, combined_plan, et
from src.rendering.projected_goals import render as render_projected, caption as projected_caption
from src.press_schedule import parse_time
from src.press_schedule import event_windows
from src.press_window_preview import render_window
from src.press_reports import parse_reports, attach_published_times
import feedparser
import re
from urllib.parse import urlparse
import requests

ROOT = Path(os.getenv("VORTEX_DRYRUN_DIR", "queue/dryrun"))


def atomic_json(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temp.replace(path)


def fetch_with_backoff(url, attempts=3):
    for attempt in range(attempts):
        data, error = task2.fetch_json(url)
        if error is None:
            return data, None
        if attempt + 1 < attempts:
            sleep(2 ** attempt)
    return None, "Source unavailable after bounded retries"


def run():
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / "scheduler.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return locked_run()


def locked_run():
    now = datetime.now(timezone.utc)
    (ROOT / "04_players_to_consider.png").unlink(missing_ok=True)
    (ROOT / "04_players_to_consider.caption.txt").unlink(missing_ok=True)
    (ROOT / "05_expert_consensus.png").unlink(missing_ok=True)
    (ROOT / "05_expert_consensus.caption.txt").unlink(missing_ok=True)
    (ROOT / "06_post_gameweek_xgi.png").unlink(missing_ok=True)
    (ROOT / "06_post_gameweek_xgi.caption.txt").unlink(missing_ok=True)
    bootstrap, boot_error = fetch_with_backoff(task2.FPL_BOOTSTRAP)
    fixtures, fixture_error = fetch_with_backoff(task2.FPL_FIXTURES)
    report = {"mode": "dry_run_only", "observed_at": now.isoformat(),
              "publishing_enabled": False, "posts": {}, "schedule": []}
    if (boot_error or fixture_error or not isinstance(bootstrap, dict)
            or not isinstance(fixtures, list) or not fixtures
            or not isinstance(bootstrap.get("elements"), list)
            or not isinstance(bootstrap.get("events"), list)):
        report["posts"] = {kind: {"status": "blocked", "reason": "Missing official FPL data"}
                           for kind in ("price_change", "press_conference", "projected_goals", "players_to_consider", "expert_consensus", "xgi_review")}
        atomic_json(ROOT / "schedule.json", report)
        return report
    snapshot = {"observed_at": now.isoformat(), "bootstrap": bootstrap, "fixtures": fixtures}
    solio, solio_error = fetch_with_backoff(task2.SOLIO_URL)
    snapshot["solio"] = solio
    projection_cfg = json.loads(Path("config/projected_goals.json").read_text())
    for key, env, cast in (("post_a_gap_minutes","POST_A_GAP_MINUTES",int),
                           ("post_b_delay_hours","POST_B_DELAY_HOURS",float),
                           ("deadline_safety_buffer_minutes","DEADLINE_SAFETY_BUFFER_MINUTES",int)):
        projection_cfg[key] = cast(os.getenv(env, projection_cfg[key]))
    sideline, sideline_error = fetch_with_backoff(projection_cfg["sideline_url"])
    snapshot["sideline_quant"] = sideline
    # Raw odds access is explicitly opt-in and never uses a paid service by default.
    raw_odds = None
    market_error = "No opt-in free odds API key"
    if os.getenv("VORTEX_ENABLE_FREE_ODDS") == "true" and os.getenv("ODDS_API_KEY"):
        try:
            response = requests.get(projection_cfg["odds_url"], params={"apiKey":os.environ["ODDS_API_KEY"], "regions":"uk","markets":"h2h,totals","oddsFormat":"decimal"}, timeout=15)
            response.raise_for_status()
            raw_odds = response.json()
            market_error = None
        except (requests.RequestException,ValueError):
            market_error = "Raw odds request failed (details withheld to protect key)"
    snapshot["raw_odds"] = raw_odds
    policy = json.loads(Path("config/press_schedule.json").read_text(encoding="utf-8"))
    policy["post_offset_hours"] = float(os.getenv("POST_OFFSET_HOURS", policy["post_offset_hours"]))
    policy["minimum_gap_minutes"] = int(os.getenv("VORTEX_MIN_GAP_MINUTES", policy["minimum_gap_minutes"]))
    policy["timezone"] = os.getenv("VORTEX_TIMEZONE", policy["timezone"])
    policy["daytime_start"] = os.getenv("VORTEX_DAY_START", policy["daytime_start"])
    policy["daytime_end"] = os.getenv("VORTEX_DAY_END", policy["daytime_end"])
    evidence = []
    for attempt in range(3):
        try:
            response = requests.get(policy["press_source_url"], timeout=15)
            response.raise_for_status()
            if response.url != policy["press_source_url"]:
                raise ValueError("unexpected press source redirect")
            evidence = parse_reports(response.text, bootstrap, fixtures, response.url)
            break
        except (requests.RequestException, ValueError):
            if attempt < 2:
                sleep(2 ** attempt)
    # Public RSS discovery; no fixed article dates or Gameweek URLs.
    source_errors = []
    if not evidence:
        source_errors.append("No validated pre-match report rows")
    else:
        try:
            rss = requests.get(policy["press_schedule_rss"], timeout=15)
            rss.raise_for_status()
            entries = feedparser.parse(rss.content).entries
            active = {int(e["id"]) for e in bootstrap["events"]
                      if e.get("is_current") or e.get("is_next")}
            count = 0
            for entry in entries:
                title = entry.get("title", "")
                found = re.search(r"gameweek\s+(\d+)\s+team news", title, re.I)
                url = entry.get("link", "")
                if not found or int(found.group(1)) not in active:
                    continue
                if urlparse(url).hostname not in ("www.fantasyfootballscout.co.uk",
                                                   "fantasyfootballscout.co.uk"):
                    continue
                if count >= int(policy["max_schedule_articles"]):
                    break
                count += 1
                page = requests.get(url, timeout=15)
                page.raise_for_status()
                evidence = attach_published_times(page.text, page.url, evidence, active)
        except (requests.RequestException, ValueError):
            source_errors.append("Daily schedule RSS or article unavailable")
    snapshot["press_conferences"] = evidence
    snapshot["press_source_errors"] = source_errors
    expert_cfg = json.loads(Path("config/expert_consensus.json").read_text())
    expert_payload = None
    expert_error = "Complete licensed expert feed not configured"
    if expert_cfg["enabled"] and expert_cfg["permission_record"] and expert_cfg["approved_feed_url"]:
        if urlparse(expert_cfg["approved_feed_url"]).scheme == "https":
            expert_payload, expert_error = fetch_with_backoff(expert_cfg["approved_feed_url"])
    snapshot["expert_consensus"] = expert_payload
    snapshot_id = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    atomic_json(ROOT / "snapshot.json", snapshot)
    report["snapshot_id"] = snapshot_id
    previous, error = task2.load_state()
    confirmed, statuses, prices = task2.price_families(bootstrap["elements"], previous, now.isoformat())
    if error or not prices:
        report["posts"]["price_change"] = {"status": "blocked", "reason": error or "Invalid prices"}
    else:
        report["posts"]["price_change"] = {"status": "graphic_not_connected" if confirmed else "no_confirmed_change",
                                            "changes": confirmed, "source_statuses": statuses}
    windows, press_plan = event_windows(bootstrap, fixtures, now=now,
        snapshot_id=snapshot_id, policy=policy, conferences=evidence)
    report["posts"]["press_conference"] = {
        "status": "schedule_preview_only", "windows": windows,
        "reason": "Reported conference completion and published scheduled starts where matched; confirmed graphic facts not connected"}
    zone = policy["timezone"]
    report["observed_at_et"] = et(now,zone)
    next_event = min((e for e in bootstrap["events"] if e.get("deadline_time")
                      and parse_time(e["deadline_time"]) > now),
                     key=lambda e:parse_time(e["deadline_time"]),default=None)
    data_event = next_event["id"] if next_event else None
    projection = None
    errors = []
    if data_event is not None:
        if raw_odds is not None:
            try:
                projection = market_rows(raw_odds,bootstrap,fixtures,data_event,now,projection_cfg)
            except (ValueError,KeyError,TypeError):
                errors.append("Raw odds failed fixture, freshness or market validation")
        if projection is None:
            try:
                projection = sideline_rows(sideline,bootstrap,fixtures,data_event,now,projection_cfg)
            except (ValueError,KeyError,TypeError):
                errors.append(sideline_error or "Sideline feed failed validation")
        if projection:
            projection = injury_context(projection,bootstrap,projection_cfg)
            projection["cross_check"] = solio_check(solio,projection,bootstrap,data_event,now,projection_cfg)
            projection["updated_at_et"] = et(parse_time(projection["updated_at"]),zone)
    if projection and projection["cross_check"].get("large_disagreement"):
        errors.append("Solio cross-check disagreement exceeds tolerance")
        projection = None
    players_cfg = json.loads(Path("config/players_to_consider.json").read_text())
    players_cfg["weekly_POST_TIME"] = float(os.getenv("weekly_POST_TIME",players_cfg["weekly_POST_TIME"]))
    pairs = None
    missing = []
    transfer_label = ""
    report["posts"]["players_to_consider"] = {"status":"blocked","reason":"No valid player comparison"}
    (ROOT / "04_players_to_consider.png").unlink(missing_ok=True)
    (ROOT / "04_players_to_consider.caption.txt").unlink(missing_ok=True)
    experts = None
    xgi = None
    xgi_cfg = json.loads(Path('config/xgi_review.json').read_text())
    report['posts']['xgi_review'] = {'status':'awaiting_gameweek_completion'}
    report['posts']['expert_consensus'] = {'status':'awaiting_source_update','reason':expert_error,'retry_on_next_run':True}
    state_path = ROOT / "scheduler.state.json"
    try:
        prior = json.loads(state_path.read_text()) if state_path.exists() else {}
        if not isinstance(prior,dict) or (prior and prior.get("schema_version")!=1):
            raise ValueError("invalid state")
        if prior and (not isinstance(prior.get("fixtures"),dict) or not isinstance(prior.get("prices"),dict)
                      or not isinstance(prior.get("receipts"),list)):
            raise ValueError("invalid state structure")
        state, observed_changes = observe(prior,fixtures,{str(k):v["now_cost"] for k,v in prices.items()},now,zone)
        extra = []
        try:
            completed = completed_event(bootstrap,fixtures)
            if completed:
                xgi = build_xgi(bootstrap,completed,xgi_cfg)
                review, note = xgi_candidate(bootstrap,completed,state,now,snapshot_id,policy,xgi_cfg)
                if review:
                    extra.append(review)
                report["posts"]["xgi_review"] = {"status":"preview_only","data":xgi,"reason":note}
        except (ValueError,KeyError,TypeError) as exc:
            xgi = None
            report["posts"]["xgi_review"] = {"status":"blocked","reason":str(exc)}
        if expert_payload is not None and next_event:
            try:
                experts = validate_feed(expert_payload,bootstrap,next_event,now,expert_cfg)
                candidate = weekly_candidate(bootstrap,next_event,windows,press_plan,state,now,snapshot_id,policy,expert_cfg)
                if candidate:
                    extra.append(candidate)
                report["posts"]["expert_consensus"] = {"status":"preview_only","data":experts,
                    "reason":None if candidate else "No safe slot before press"}
            except (ValueError,KeyError,TypeError) as exc:
                experts = None
                report["posts"]["expert_consensus"] = {"status":"awaiting_source_update","reason":str(exc),"retry_on_next_run":True}
        try:
            transfer_state, counts, transfer_label = transfer_observation(prior,bootstrap,now,zone)
            state["players_transfers"] = transfer_state
            if next_event is not None:
                pairs, missing = select(bootstrap,fixtures,data_event,counts,players_cfg)
                candidate, note = morning_candidate(now,parse_time(next_event["deadline_time"]),snapshot_id,policy,players_cfg)
                # No daily observation baseline means preview only; never claim
                # gameweek transfer totals are daily moves.
                if candidate and transfer_state["baseline"] is not None:
                    extra.append(candidate)
                report["posts"]["players_to_consider"] = {"status":"preview_only","timing_note":note,
                    "transfer_basis":transfer_label,"daily_baseline_available":transfer_state["baseline"] is not None,
                    "pairs":pairs,"missing_positions":missing}
        except (ValueError,TypeError,KeyError) as exc:
            pairs = None
            report["posts"]["players_to_consider"] = {"status":"blocked","reason":str(exc)}
        report["schedule"], report["schedule_reasons"] = combined_plan(
            bootstrap,fixtures,windows,press_plan,state,now=now,snapshot_id=snapshot_id,
            policy=policy,cfg=projection_cfg,data_event=data_event if projection else None,changes=observed_changes,extra_candidates=extra)
        if projection:
            old_projection = prior.get("projection")
            if (old_projection and old_projection.get("source")==projection["source"]
                    and old_projection.get("event")==data_event and old_projection.get("updated_at_et")
                    and parse_time(old_projection["updated_at_et"]) < parse_time(projection["updated_at"])):
                projection["movement_baseline_et"] = old_projection["updated_at_et"]
                old_rows = {x["fixture_id"]:x for x in old_projection["rows"]}
                projection["movement"] = [{"fixture_id":x["fixture_id"],
                    "goals_home_delta":x["goals_home"]-old_rows[x["fixture_id"]]["goals_home"],
                    "goals_away_delta":x["goals_away"]-old_rows[x["fixture_id"]]["goals_away"],
                    "cs_home_delta":x["cs_home"]-old_rows[x["fixture_id"]]["cs_home"],
                    "cs_away_delta":x["cs_away"]-old_rows[x["fixture_id"]]["cs_away"]}
                    for x in projection["rows"] if x["fixture_id"] in old_rows
                    and old_rows[x["fixture_id"]].get("kickoff_time")==x.get("kickoff_time")]
            elif old_projection and old_projection.get("source")==projection["source"] and old_projection.get("event")==data_event and old_projection.get("updated_at_et")==projection["updated_at_et"]:
                projection["movement"] = old_projection.get("movement",[])
                projection["movement_baseline_et"] = old_projection.get("movement_baseline_et")
            state["projection"] = {"event":data_event,"source":projection["source"],"rows":projection["rows"],"updated_at_et":projection["updated_at_et"],"movement":projection.get("movement",[]),"movement_baseline_et":projection.get("movement_baseline_et")}
        atomic_json(state_path,state)
    except (ValueError,KeyError,TypeError,OSError) as exc:
        report["schedule"] = []
        report["schedule_reasons"] = [{"reason":"Invalid scheduler state or input: "+type(exc).__name__}]
        projection = None
        pairs = None
        experts = None
        xgi = None
    if xgi:
        try:
            path = render_xgi(xgi,bootstrap,snapshot["observed_at"],zone,ROOT)
            cap = xgi_caption(xgi)
            (ROOT / "06_post_gameweek_xgi.caption.txt").write_text(cap+"\n",encoding="utf-8")
            report["posts"]["xgi_review"].update(preview=path,caption=cap)
        except (ValueError,OSError,RuntimeError) as exc:
            (ROOT / "06_post_gameweek_xgi.png").unlink(missing_ok=True)
            report["posts"]["xgi_review"].update(status="blocked_graphic",reason=str(exc))
            report["schedule"] = [r for r in report["schedule"] if r["post_type"]!="xgi_review"]
    if experts:
        try:
            path = render_experts(experts,bootstrap,zone,ROOT)
            cap = expert_caption(experts)
            (ROOT / '05_expert_consensus.caption.txt').write_text(cap+'\n',encoding='utf-8')
            report['posts']['expert_consensus'].update(preview=path,caption=cap)
        except (ValueError,OSError,RuntimeError) as exc:
            (ROOT / '05_expert_consensus.png').unlink(missing_ok=True)
            report['posts']['expert_consensus'].update(status='blocked_graphic',reason=str(exc))
            report['schedule'] = [row for row in report['schedule'] if row['post_type']!='expert_consensus']
    if pairs:
        try:
            path = render_players(pairs,missing,bootstrap,data_event,snapshot["observed_at"],zone,transfer_label,ROOT)
            cap = players_caption(pairs,data_event)
            (ROOT / "04_players_to_consider.caption.txt").write_text(cap+"\n",encoding="utf-8")
            report["posts"]["players_to_consider"].update(preview=path,caption=cap)
        except (ValueError,OSError,RuntimeError) as exc:
            (ROOT / "04_players_to_consider.png").unlink(missing_ok=True)
            report["posts"]["players_to_consider"].update(status="blocked_graphic",reason=str(exc))
            report["schedule"] = [row for row in report["schedule"] if row["post_type"]!="players_to_consider"]
    report["posts"]["projected_goals"] = {"status":"blocked","errors":errors,
         "market_error":market_error,"solio_error":solio_error}
    for old in ROOT.glob("03_projected_goals_clean_sheet_odds_*.png"):
        old.unlink()
    if projection:
        report["posts"]["projected_goals"].update(status="preview_only",data=projection,
            caption=projected_caption(projection,data_event,zone))
        if projection["cross_check"].get("large_disagreement"):
            report["posts"]["projected_goals"]["status"]="blocked_crosscheck_disagreement"
        else:
            try:
                report["posts"]["projected_goals"]["previews"]=render_projected(projection,bootstrap,data_event,zone,ROOT)
            except (ValueError,OSError,RuntimeError) as exc:
                for old in ROOT.glob("03_projected_goals_clean_sheet_odds_*.png"):
                    old.unlink()
                report["posts"]["projected_goals"].update(status="blocked_graphic",error=str(exc))
    # Schedule is advisory only. No delivery receipts written by dry runs.
    # Render only the due/future window proposals from the same fresh snapshot.
    # Remove prior-run generated previews before producing new ones.
    for previous_preview in ROOT.glob("press_*_preview.png"):
        previous_preview.unlink()
    eligible = {row["window_id"] for row in report["schedule"] if row["status"] == "preview_only" and row["post_type"]=="press_conference"}
    report["posts"]["press_conference"]["previews"] = [
        {"window_id": window["window_id"],
         **render_window(window, bootstrap, snapshot["observed_at"], policy["timezone"], ROOT)}
        for window in windows if window["window_id"] in eligible
    ]
    atomic_json(ROOT / "schedule.json", report)
    return report


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
