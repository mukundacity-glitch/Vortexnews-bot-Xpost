"""Serial read-only draft jobs. No X client, tokens or publishing methods."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import shutil

from PIL import Image
from src.central_scheduler import check_state, new_state, observe, plan
from src.fpl_feed import fetch_analysis_snapshot, update_match_history, MATCH_HISTORY_PATH
from src.market_odds import _utc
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


def execute(jobs,state,root,handler,*,clock=now_utc,preview=False):
    results=[]
    produced={}
    for job in jobs:
        kind=job["kind"]
        if not preview and clock()>=_utc(job["cutoff"]):
            results.append({**job,"status":"missed_deadline"})
            continue
        target=root/job["key"].replace(":","-")
        target.mkdir(parents=True,exist_ok=True)
        family = ("projected" if kind.startswith("projected_") else
                  "availability" if kind.startswith("availability_") else kind)
        identity=(family,job["gameweek"])
        try:
            if identity in produced:
                # Simultaneously due editions use one verified artifact, not two identical posts.
                first=produced[identity]
                receipt={"status":"coalesced","same_as":first["key"],"hashes":first["hashes"]}
            else:
                handler(job,target)
                hashes=validate(target)
                receipt={"status":"generated","hashes":hashes}
            if not preview and clock()>=_utc(job["cutoff"]):
                results.append({**job,"status":"missed_deadline_after_generation"})
                continue
            receipt["generated_at"]=clock().isoformat()
            results.append({**job,**receipt})
            if receipt["status"]=="generated":
                produced[identity]={"key":job["key"],"hashes":receipt["hashes"]}
            if not preview:
                state["done"][job["key"]]=receipt
        except Exception as exc:
            # Do not expose API keys or private request URLs in logs.
            results.append({**job,"status":"retry_required","error_type":type(exc).__name__})
    return results


def handlers(snapshot, *, preview=False):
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
        if kind=="press":
            # Manual previews can inspect the upcoming GW outside the live collection window.
            event=select_event(snapshot["bootstrap"],current)
            if not event or int(event["event_id"])!=gw:
                raise ValueError("Official deadline advanced during preparation")
            lead=72 if not preview else max(72, (event["deadline"]-current).total_seconds()/3600+1)
            result=press_plan(snapshot["bootstrap"],snapshot["fixtures"],current,lead_hours=lead)
            if result["state"]=="no_fresh_team_news":
                result={"state":"ready","gameweek":str(gw),"columns":([],[]),
                        "conference_completion_verified":False,"source":"Official FPL API"}
            if result["state"]!="ready" or str(result["gameweek"])!=str(gw):
                raise ValueError("No verified current-cycle press data")
            write_draft(result,directory,current)
        elif kind.startswith("projected_"):
            from src.rendering.projected_goals import render,caption
            rows,stamp=market(gw)
            render(rows,gw,stamp,directory/"projected.png")
            (directory/"caption.txt").write_text(caption(rows,gw,stamp),encoding="utf-8")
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
        elif kind.startswith("availability_"):
            from src.availability_roundup import build_roundup,caption,audit_text
            from src.rendering.availability_roundup import render
            report=build_roundup(chosen,current)
            render(report,directory/"availability.png")
            (directory/"caption.txt").write_text(caption(report),encoding="utf-8")
            (directory/"availability.audit.txt").write_text(audit_text(report),encoding="utf-8")
        elif kind=="xgi":
            from src.xgi_review import completed_event,build,caption
            from src.rendering.xgi_review import render
            event=completed_event(snapshot["bootstrap"],snapshot["fixtures"])
            if not event or event["id"]!=gw:
                raise ValueError("No season totals snapshot for requested completed GW")
            data=build(snapshot["bootstrap"],event,{"top_n":20})
            render(data,snapshot["bootstrap"],current.isoformat(),"America/New_York",directory)
            (directory/"caption.txt").write_text(caption(data),encoding="utf-8")
        elif kind=="six_differentials":
            from src.six_differentials import generate
            generate(snapshot, gw, directory)
        elif kind=="price":
            from task2_price_watch import load_state,save_state,generate_price_post,official_price_snapshot,STATE_SCHEMA_VERSION
            price_state,error=load_state()
            if error:
                raise ValueError("Price observation history invalid")
            observed=current.isoformat()
            report=generate_price_post(snapshot["bootstrap"],price_state,observed,directory)
            validate(directory)
            price_state.update(price_snapshot=official_price_snapshot(snapshot["bootstrap"]["elements"]),
                               price_snapshot_observed_at=observed,
                               price_snapshot_season=report["season"],schema_version=STATE_SCHEMA_VERSION)
            save_state(price_state)
        else:
            raise ValueError("Unsupported report")
    return run


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",type=Path,required=True)
    parser.add_argument("--state",type=Path,default=STATE_PATH)
    parser.add_argument("--preview",action="store_true")
    args=parser.parse_args()
    state=new_state() if args.preview else load_state(args.state)
    snapshot=fetch_analysis_snapshot()
    now=now_utc()
    if not args.preview:
        update_match_history(snapshot["bootstrap"],snapshot["fixtures"])
        observe(snapshot,state,now)
    jobs=plan(snapshot,state,now,preview=args.preview)
    results=execute(jobs,state,args.output_dir,handlers(snapshot,preview=args.preview),preview=args.preview)
    # Record the two planned release offsets, not any X publication.
    write_json(args.output_dir/"manifest.json",{"observed_at":now.isoformat(),"results":results,
        "x_posts":0,"mode":"read_only_draft","expert_consensus":"blocked: no approved expert dataset",
        "future_release_offsets_minutes":{"press":0,"projected_pre":20,"players":40}})
    if not args.preview:
        write_json(args.state,state)
    failed=[r for r in results if r["status"] not in {"generated","coalesced"}]
    print(f"Draft jobs: {len(results)}; incomplete: {len(failed)}; X posts: 0")
    # Scheduled failures leave successful draft artifacts/ledger available for
    # upload; retry unfinished jobs on the next tick. PR previews must pass.
    if args.preview and (failed or not results):
        raise SystemExit("Integrated preview incomplete")


if __name__=="__main__":
    main()
