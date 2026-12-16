"""Serial read-only draft jobs. No X client, tokens or publishing methods."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from PIL import Image
from src.availability_receipts import published_updates
from src.central_scheduler import ET, check_state, new_state, observe, plan
from src.constants import POSTED_FILE
from src.draft_release import DAILY_LIMIT, MIN_GAP, PRESS_OFFSETS, content_family, fingerprint, reserve
from src.fpl_feed import fetch_analysis_snapshot, finalized_gameweek, update_match_history, MATCH_HISTORY_PATH
from src.market_odds import MARKET_MAX_AGE, MARKET_REPORT_KINDS, _utc
from tools.press_early_preview import select_event, plan as press_plan, write_draft

STATE_PATH=Path("data/draft_schedule_state.json")


def now_utc():
    return datetime.now(timezone.utc)


def write_json(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value,default=str,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    tmp.replace(path)


def load_state(path):
    return check_state(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else new_state()


def for_event(snapshot,gw):
    return {**snapshot,"next_gameweek":gw,
            "bootstrap":{**snapshot["bootstrap"],"events":[{**e,"is_current":False} for e in snapshot["bootstrap"]["events"]]}}


def validate(directory):
    graphics=sorted(directory.glob("*.png"))
    captions=sorted(p for p in directory.glob("*.txt") if not p.name.endswith(".audit.txt"))
    if not graphics or not captions or not all(p.read_text(encoding="utf-8").strip() for p in captions):
        raise ValueError("Incomplete graphics or captions")
    for p in graphics:
        with Image.open(p) as im:
            if im.format!="PNG" or min(im.size)<300:
                raise ValueError("Invalid PNG")
            im.verify()
    return {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in graphics+captions}


def record_missed(state, job, when, reason):
    state.setdefault("missed", {})[job["key"]] = {
        "kind": job["kind"], "gameweek": job["gameweek"], "target": job["target"],
        "observed_at": when.isoformat(), "reason": reason,
    }
    state.get("pending", {}).pop(job["key"], None)


def expire_pending(state, now):
    for job in tuple(state.get("pending", {}).values()):
        if job["cutoff"] and _utc(job["cutoff"]) <= now:
            record_missed(state, job, now, "retry_window_closed")


def execute(jobs,state,root,handler,*,clock=now_utc,preview=False):
    results=[]
    produced={}
    release_receipts = list(state["done"].values())
    for job in jobs:
        kind=job["kind"]
        refresh = not preview and job.get("market_refresh") is True
        previous_draft = state["done"].get(job["key"]) or state.get("pending", {}).get(job["key"], {})
        if kind in {"projected_pre", "players"} and not preview:
            press_key = job["key"].rsplit(":", 1)[0] + ":press"
            anchor = state["done"].get(press_key, {}).get("verified_press_report_at")
            if anchor:
                target_time = _utc(anchor) + timedelta(minutes=PRESS_OFFSETS[kind])
                job = {**job, "target": target_time.isoformat(), "verified_press_report_at": anchor}
                if refresh and clock() < target_time:
                    continue
            elif state.get("pending", {}).get(job["key"], {}).get("last_error") == "awaiting_verified_press_report" and not refresh:
                continue
        deadline = _utc(job["cutoff"]) if job["cutoff"] else None
        if not preview and deadline is not None and clock() >= deadline:
            record_missed(state, job, clock(), "missed_deadline")
            results.append({**job,"status":"missed_deadline"})
            continue
        target=root/job["key"].replace(":","-")
        target.mkdir(parents=True,exist_ok=True)
        family = content_family(kind)
        identity=(family,job["gameweek"])
        try:
            outcome = None
            if identity in produced:
                # Simultaneously due editions use one verified artifact, not two identical posts.
                first=produced[identity]
                receipt={"status":"coalesced","same_as":first["key"],"hashes":first["hashes"]}
            else:
                outcome = handler(job, target)
                if kind == "price" and outcome is not None and not outcome["changed"]:
                    receipt = {"status": "unchanged" if outcome["comparable"] else "baseline_recorded"}
                elif outcome and outcome.get("already_published"):
                    receipt = {"status": "unchanged", "release_status": "duplicate_content"}
                else:
                    hashes = validate(target)
                    receipt = {"status": "generated", "hashes": hashes}
            checked = clock()
            if not preview and deadline is not None and checked >= deadline:
                if kind == "price":
                    for name in ("price_watch.png", "price_watch.txt"):
                        (target / name).unlink(missing_ok=True)
                record_missed(state, job, checked, "missed_deadline_after_generation")
                results.append({**job,"status":"missed_deadline_after_generation"})
                continue
            receipt["generated_at"] = checked.isoformat()
            if receipt["status"] == "generated":
                if kind in MARKET_REPORT_KINDS and outcome and outcome.get("market_as_of"):
                    source_at = _utc(outcome["market_as_of"])
                    if not timedelta(0) <= checked - source_at < MARKET_MAX_AGE:
                        raise ValueError("Market source expired during draft generation")
                    receipt["market_as_of"] = source_at.isoformat()
                if refresh and not receipt.get("market_as_of"):
                    raise ValueError("Refreshed market report has no verified source timestamp")
                if kind == "press" and not preview and outcome and outcome.get("press_report_verified"):
                    anchor = checked.isoformat()
                    job = {**job, "target": anchor, "verified_press_report_at": anchor}
                facts = outcome.get("facts", receipt["hashes"]) if outcome is not None else receipt["hashes"]
                content_key = fingerprint(family, job["gameweek"], facts)
                receipt["content_key"] = content_key
                if refresh and previous_draft.get("release_status") == "reserved":
                    # Retain the original reservation; refreshing data is not a new slot.
                    receipt.update(release_status="reserved", scheduled_for=previous_draft["scheduled_for"])
                else:
                    receipt.update(reserve(job, release_receipts, checked, content_key))
                if refresh:
                    receipt["market_refreshed_at"] = checked.isoformat()
                if kind == "press" and receipt["release_status"] == "reserved":
                    receipt["verified_press_report_at"] = job["verified_press_report_at"]
                if refresh and previous_draft in release_receipts:
                    # The replacement occupies the original slot exactly once.
                    release_receipts.remove(previous_draft)
                release_receipts.append(receipt)
            if kind == "radar" and outcome is not None:
                receipt["player_ids"] = outcome["player_ids"]
            results.append({**job,**receipt})
            if receipt.get("release_status") == "reserved":
                produced[identity]={"key":job["key"],"hashes":receipt["hashes"]}
            if not preview:
                if kind == "price" and outcome is not None:
                    state["official_price"] = outcome["observation"]
                if receipt.get("release_status") == "awaiting_verified_press_report":
                    state.setdefault("pending", {})[job["key"]] = {
                        **job, **receipt, "last_error": "awaiting_verified_press_report",
                    }
                else:
                    state["done"][job["key"]]=receipt
                    state.get("pending", {}).pop(job["key"], None)
        except Exception as exc:
            # Do not expose API keys or private request URLs in logs.
            error_type = type(exc).__name__
            if not preview:
                pending = {**job, "last_error": error_type}
                if refresh and previous_draft.get("release_status") == "awaiting_verified_press_report":
                    # Retain the old source time and pending press state if a
                    # recovery fetch fails; do not restart the refresh budget.
                    pending = {**previous_draft, **job, "last_error": "awaiting_verified_press_report",
                               "refresh_error": error_type}
                state.setdefault("pending", {})[job["key"]] = pending
            results.append({**job,"status":"retry_required","error_type":error_type})
    return results


def handlers(snapshot, *, preview=False, state=None):
    markets={}
    def market(gw):
        if gw not in markets:
            from src.projected_goals import resolve_projection_rows
            chosen=for_event(snapshot,gw)
            actual,rows,stamp,source=resolve_projection_rows(chosen,now_utc())
            if actual!=gw:
                raise ValueError("Market gameweek mismatch")
            if source!="The Odds API":
                raise ValueError("Solio fallback available only for internal review; public graphic not supported")
            markets[gw]=(rows,stamp)
        return markets[gw]

    def run(job,directory):
        kind,gw=job["kind"],job["gameweek"]
        chosen=for_event(snapshot,gw)
        current=now_utc()
        if not timedelta(0) <= current - _utc(snapshot["fetched_at"]) <= timedelta(minutes=10):
            raise ValueError("Official FPL draft input is stale")
        if kind=="press":
            # Manual previews can inspect the upcoming GW outside the live collection window.
            event=select_event(snapshot["bootstrap"],current)
            if not event or int(event["event_id"])!=gw:
                raise ValueError("Official deadline advanced during preparation")
            lead=72 if not preview else max(72, (event["deadline"]-current).total_seconds()/3600+1)
            result=press_plan(snapshot["bootstrap"],snapshot["fixtures"],current,lead_hours=lead)
            if preview and result["state"]=="no_fresh_team_news":
                result={"state":"ready","gameweek":str(gw),"columns":([],[]),
                        "conference_completion_verified":False,"source":"Official FPL API"}
            if result["state"]!="ready" or str(result["gameweek"])!=str(gw):
                raise ValueError("No verified current-cycle press data")
            write_draft(result,directory,current)
            return {"press_report_verified": result.get("press_release_eligible") is True}
        elif kind.startswith("projected_"):
            from src.rendering.projected_goals import caption, clean_sheet_cell, goals_cell, render
            rows,stamp=market(gw)
            render(rows,gw,stamp,directory/"projected.png")
            (directory/"caption.txt").write_text(caption(rows,gw,stamp),encoding="utf-8")
            facts = sorted((row["team"]["id"], row.get("fixture") or 0,
                            clean_sheet_cell(row["cs"])[0] if row["opponent"] is not None else "",
                            goals_cell(row["goals"])[0] if row["opponent"] is not None else "")
                           for row in rows)
            return {"facts": facts, "market_as_of": stamp.isoformat()}
        elif kind=="players":
            from src.players_to_consider import fetch_history,build_forecasts,select,caption
            from src.rendering.players_to_consider import render,player_asset
            rows,stamp=market(gw)
            eligible=[p["id"] for p in snapshot["bootstrap"]["elements"]
                      if p.get("status")=="a" and p.get("element_type") in (2,3,4)
                      and p.get("minutes",0)>=240 and p.get("chance_of_playing_next_round") in (None,100)]
            evidence={}
            with ThreadPoolExecutor(max_workers=8) as pool:
                futures={pid:pool.submit(fetch_history,pid) for pid in eligible}
                for pid,f in futures.items():
                    try:
                        evidence[pid]=f.result()
                    except ValueError:
                        continue
            checked=now_utc()
            if checked-stamp>timedelta(minutes=30):
                raise ValueError("Market odds expired during history check")
            forecast=build_forecasts(chosen,evidence,rows,checked)
            actual,picks=select(chosen,evidence,forecast,rows,checked)
            if actual!=gw:
                raise ValueError("Player gameweek mismatch")
            render(picks,gw,directory/"players.png",portrait_loader=lambda code:player_asset(code,official=True))
            (directory/"caption.txt").write_text(caption(gw,picks),encoding="utf-8")
            return {"market_as_of": stamp.isoformat()}
        elif kind.startswith("availability_"):
            from src.availability_roundup import build_roundup,caption,audit_text
            from src.rendering.availability_roundup import render
            excluded = published_updates(json.loads(POSTED_FILE.read_text(encoding="utf-8"))) if not preview else ()
            report=build_roundup(chosen,current,exclude_updates=excluded)
            if not any(report["rows"].values()):
                return {"already_published": True}
            render(report,directory/"availability.png")
            (directory/"caption.txt").write_text(caption(report),encoding="utf-8")
            (directory/"availability.audit.txt").write_text(audit_text(report),encoding="utf-8")
            facts = {status: [(row["player"]["id"], row["team"]["id"], round(row["ownership"], 1),
                               row.get("news"), row.get("recent_minutes"),
                               row["player"].get("chance_of_playing_next_round"), row["fixtures"])
                              for row in records] for status, records in report["rows"].items()}
            return {"facts": facts}
        elif kind == "wildcard":
            source = os.environ["WC_FH_SOURCE"]
            if not (Path(source) / "wc_fh" / "broadcast.py").is_file():
                raise ValueError("The pinned WC-FH renderer is unavailable")
            environment = dict(os.environ, PYTHONPATH=source)
            environment.pop("ODDS_API_KEY", None)
            subprocess.run([sys.executable, "-m", "src.wildcard_fixture_intelligence",
                            "--gameweek", str(gw), "--output-dir", str(directory)],
                           env=environment, check=True, timeout=240)
        elif kind == "manager_review":
            from src.gameweek_review import generate

            generate(snapshot, gw, int(os.environ["FPL_MANAGER_ID"]), directory)
        elif kind == "radar":
            from src.player_radar import generate, recent_players

            day = _utc(job["target"]).astimezone(ET).date()
            excluded = recent_players(state, day) if state is not None else set()
            return {"player_ids": generate(snapshot, gw, directory, exclude=excluded)}
        elif kind=="six_differentials":
            from src.six_differentials import generate
            generate(snapshot, gw, directory)
        elif kind=="price":
            from task2_price_watch import generate_price_post, official_price_snapshot

            observed = snapshot["fetched_at"]
            if not timedelta(0) <= current - _utc(observed) <= timedelta(minutes=10):
                raise ValueError("Stale official price data")
            prior = state.get("official_price", {}) if state is not None else {}
            prices = official_price_snapshot(snapshot["bootstrap"]["elements"])
            if not prices:
                raise ValueError("Official FPL returned no valid prices")
            report = generate_price_post(snapshot["bootstrap"], prior, observed, directory)
            return {
                "changed": bool(report["confirmed"]),
                "comparable": report["confirmed_comparable"],
                "observation": {"price_snapshot": prices,
                                "price_snapshot_observed_at": observed,
                                "price_snapshot_season": report["season"]},
            }
        else:
            raise ValueError("Unsupported report")
    return run


def integrated_preview_jobs(snapshot, now):
    """Exercise each enabled content path on official data without reserving production slots."""
    jobs = plan(snapshot, new_state(), now, preview=True)
    gameweek = snapshot["next_gameweek"]
    latest_settled = max((event["id"] for event in snapshot["bootstrap"]["events"]
                          if finalized_gameweek(event, [match for match in snapshot["fixtures"]
                                                       if match.get("event") == event["id"]])), default=None)
    previews = [(kind, gameweek) for kind in (
        "availability_after", "availability_28h", "projected_after",
        "wildcard", "radar", "six_differentials", "price",
    )]
    if latest_settled is not None:
        previews.append(("manager_review", latest_settled))
    elif gameweek > 5:
        raise ValueError("The integrated preview requires a finalized gameweek for the personal review")
    for kind, gw in previews:
        jobs.append({"kind": kind, "key": f"preview:gw{gw}:{kind}", "gameweek": gw,
                     "target": now.isoformat(), "cutoff": None})
    return jobs


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",type=Path,required=True)
    parser.add_argument("--state",type=Path,default=STATE_PATH)
    preview_mode = parser.add_mutually_exclusive_group()
    preview_mode.add_argument("--preview", action="store_true")
    preview_mode.add_argument("--preview-all", action="store_true", help="Exercise every enabled draft path")
    fixed_slot = parser.add_mutually_exclusive_group()
    fixed_slot.add_argument("--price-only", action="store_true", help="Run the dedicated price slot")
    fixed_slot.add_argument("--radar-only", action="store_true", help="Run the dedicated Radar slot")
    args=parser.parse_args()
    preview = args.preview or args.preview_all
    state=new_state() if preview else load_state(args.state)
    snapshot=fetch_analysis_snapshot()
    now=now_utc()
    if not preview:
        update_match_history(snapshot["bootstrap"],snapshot["fixtures"])
        observe(snapshot,state,now)
        expire_pending(state, now)
    editorial_receipts = None
    # This is recovery generation only: read existing receipts, never contact X.
    # Only scheduled runs may refresh; previews/push diagnostics remain unchanged.
    if not preview and os.getenv("GITHUB_EVENT_NAME") == "schedule" and not (args.price_only or args.radar_only):
        from src.routine_policy import read_ledger
        try:
            editorial_receipts = read_ledger("data/editorial_x_receipts.json")
        except (ValueError, OSError, TypeError) as exc:
            print(f"::warning::Market refresh unavailable: unreadable delivery ledger ({type(exc).__name__})")
    jobs = integrated_preview_jobs(snapshot, now) if args.preview_all else plan(
        snapshot, state, now, preview=preview, editorial_receipts=editorial_receipts)
    if any(job.get("market_refresh") for job in jobs):
        from src.routine_policy import account_receipts, cap_reached, matchday
        from src.account_safety import hold
        try:
            pending, times = account_receipts()
            allowed = not (pending or cap_reached(now, times) or hold(now, times)
                           or matchday(snapshot["fixtures"], now))
        except (ValueError, OSError, TypeError, KeyError, AttributeError) as exc:
            print(f"::warning::Market refresh unavailable: account/fixture state ({type(exc).__name__})")
            allowed = False
        if not allowed:
            print("Market refresh deferred by existing account or matchday policy")
            jobs = [job for job in jobs if not job.get("market_refresh")]
    if args.price_only or args.radar_only:
        kind = "price" if args.price_only else "radar"
        jobs = [job for job in jobs if job["kind"] == kind]
    results=execute(jobs,state,args.output_dir,handlers(snapshot,preview=preview,state=state),preview=preview)
    # Record the two planned release offsets, not any X publication.
    write_json(args.output_dir/"manifest.json",{"observed_at":now.isoformat(),"results":results,
        "x_posts":0,"mode":"read_only_draft","release_policy":{
            "timezone":str(ET),"daily_limit":DAILY_LIMIT,"minimum_gap_minutes":MIN_GAP // timedelta(minutes=1)},
        "expert_consensus":"blocked: no approved expert dataset",
        "future_release_offsets_minutes":PRESS_OFFSETS})
    if not preview:
        write_json(args.state,state)
    failed=[r for r in results if r["status"] not in {"generated","coalesced","unchanged","baseline_recorded"}]
    print(f"Draft jobs: {len(results)}; incomplete: {len(failed)}; X posts: 0")
    # Scheduled failures leave successful draft artifacts/ledger available for
    # upload; retry unfinished jobs on the next tick. PR previews must pass.
    if preview and (failed or not results):
        raise SystemExit("Integrated preview incomplete")


if __name__=="__main__":
    main()
