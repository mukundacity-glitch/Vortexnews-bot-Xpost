"""One official FPL injury/suspension digest per Eastern day, never individual alerts."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import asyncio
import json
import os
import subprocess
import tempfile

from src import official_news, live_match_feed
import hashlib
from src.account_safety import hold
from src.availability_receipts import published_updates
from src.buffer_x import CHANNEL, BufferX, BufferRejected, BufferDeferred, BufferError, receipt
from src.routine_policy import ET, account_receipts, cap_reached, read_ledger, stamp, window

LEDGER="data/daily_availability_receipts.json"
DUE=19*60+30
RESERVE_FROM=DUE-45


def clock():
    return datetime.now(timezone.utc)


def day(now):
    return now.astimezone(ET).date().isoformat()


def minute(now):
    local=now.astimezone(ET)
    return local.hour*60+local.minute


def fresh_rows(state,now):
    return [r for r in state.get("_candidates",{}).get("rows",[])
            if official_news.fresh(r["source_at"],now)]


def due(now,state):
    return window(now) and minute(now)>=DUE and state.get(day(now),{}).get("status") not in {"sent","needs_review"} and bool(fresh_rows(state,now))


def reserve_slot(now,state):
    return window(now) and minute(now)>=RESERVE_FROM and state.get(day(now),{}).get("status") not in {"sent","needs_review"} and bool(fresh_rows(state,now))


def checkpoint(state):
    path=Path(LEDGER); path.parent.mkdir(exist_ok=True)
    body=json.dumps(state,ensure_ascii=False,indent=2,sort_keys=True)+"\n"
    if path.exists() and path.read_text(encoding="utf-8")==body:
        return
    temp=path.with_suffix(".tmp"); temp.write_text(body,encoding="utf-8"); temp.replace(path)
    subprocess.run(["git","add","--",LEDGER],check=True,timeout=30)
    subprocess.run(["git","-c","user.name=FPL Vortex availability","-c","user.email=bot@users.noreply.github.com","commit","-m","Persist daily availability state [skip ci]","--",LEDGER],check=True,timeout=30)
    for _ in range(3):
        subprocess.run(["git","pull","--rebase","--autostash","origin","main"],check=True,timeout=60)
        if subprocess.run(["git","push","origin","HEAD:main"],timeout=60).returncode==0:
            return
    raise RuntimeError("Availability checkpoint not confirmed; no send")


def observe(boot,fixtures,state,legacy,now):
    """Current states only; never relabel an old note or unobserved recovery."""
    observed=state.setdefault("_observed",{"official_availability_observed":legacy.get("official_availability_observed",{})})
    rows=official_news.observe(boot,observed,now)
    prior_ids=published_updates(legacy)
    prior_states=set(legacy.get("published_availability_states",{}))
    for item in state.values():
        if item.get("status")=="sent":
            prior_ids.update(item.get("update_ids",[])); prior_states.update(item.get("states",[]))
    roster={p["id"]:p for p in boot["elements"]}
    gw=min((e["id"] for e in boot["events"] if not e.get("finished") and stamp(e["deadline_time"])>now),default=None)
    if gw is None:
        gw=max((e["id"] for e in boot["events"] if stamp(e["deadline_time"])<=now),default=1)
    upcoming={}
    for f in sorted((f for f in fixtures if f.get("kickoff_time") and not f.get("started") and not f.get("finished") and stamp(f["kickoff_time"])>now),key=lambda f:stamp(f["kickoff_time"])):
        for side in ("h","a"):
            difficulty=f.get("team_"+side+"_difficulty")
            if type(difficulty) is int and 1<=difficulty<=5:
                upcoming.setdefault(f["team_"+side],difficulty)
    result=[]
    for row in rows:
        if row["id"] in prior_ids or row["state"] in prior_states:
            continue
        p=roster[row["player_id"]]
        result.append(dict(row,web_name=p.get("web_name") or row["player"],position={1:"GK",2:"DEF",3:"MID",4:"FWD"}.get(p.get("element_type"),"—"),
                           cost=p.get("now_cost"),ownership=p.get("selected_by_percent"),fdr=upcoming.get(p["team"])))
    state["_candidates"]={"rows":result,"gw":gw,"observed_at":now.isoformat()}
    return result


def guard(now,state):
    pending,times=account_receipts(LEDGER)
    # A protected pre-deadline post must not lose its last eligible gap to an
    # evening availability digest. Other digests share the ordinary gap.
    from src.routine_policy import DIGEST_LEDGER
    from src.conditional_digests import reserved
    return (due(now,state) and not pending and not cap_reached(now,times) and not hold(now,times)
            and not reserved(now,read_ledger(DIGEST_LEDGER),"press"))


async def reconcile(client,state,key,save=checkpoint,result=None):
    row=state[key]
    if not row.get("buffer_id"):
        raise BufferError("Availability reservation has no confirmed Buffer ID; reconcile manually")
    result=result if result is not None else await client.fetch(row["buffer_id"])
    # An explicit rejection of this exact post is terminal, not pending.
    # Keep the original receipt and do not blindly replay the failed content.
    if (result.get("id") == row["buffer_id"] and result.get("channelId") == CHANNEL
            and result.get("channelService") == "twitter" and result.get("status") == "error"):
        row["status"] = "needs_review"
        save(state)
        raise BufferError("Buffer reported availability rejection; inspect before retry")
    if result.get("id") != row["buffer_id"]:
        raise BufferError("Buffer returned no matching availability post")
    link=receipt(result)
    if link is None:
        print("Availability receipt pending; no new submission")
        return False
    row.update(status="sent",sent_at=clock().isoformat(),x_url=link.url)
    save(state)
    print("Confirmed daily injury and suspension board:",link.url)
    return True


async def publish(client,state,save=checkpoint,check=guard,now_fn=clock,renderer=None):
    pending=[k for k,r in state.items() if r.get("status") in {"reserved","awaiting"}]
    if pending:
        if len(pending)!=1:
            raise BufferError("Multiple unresolved availability receipts")
        await client.verify_account()
        return await reconcile(client,state,pending[0],save)
    now=now_fn()
    if not check(now,state):
        return False
    rows=fresh_rows(state,now)
    if not rows:
        return False
    key=day(now)
    if state.get(key,{}).get("status") in {"sent","needs_review"}:
        return False
    if renderer is None:
        from src.rendering.daily_availability import render
        renderer=render
    await client.verify_account()
    with tempfile.TemporaryDirectory() as td:
        paths,caption=await asyncio.to_thread(renderer,rows,state["_candidates"]["gw"],now,Path(td))
        from PIL import Image
        for path in paths:
            with Image.open(path) as image:
                if image.format!="PNG" or min(image.size)<300:
                    raise ValueError("Invalid availability attachment")
                image.verify()
        if not 1<=len(paths)<=4 or len(caption)>280:
            raise ValueError("Availability board exceeds X post limits")
        assets=[await client.upload_media(p) for p in paths]
        expires=min(stamp(r["source_at"])+timedelta(hours=24) for r in rows)
        if not check(now_fn(),state) or now_fn()>expires or day(now_fn())!=key:
            return False
        row=state[key]={"status":"reserved","states":[r["state"] for r in rows],"update_ids":[r["id"] for r in rows],"count":len(rows),"graphics_sha256":[hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]}
        save(state)
        if not check(now_fn(),state) or now_fn()>expires or day(now_fn())!=key:
            row["status"]="retry"; save(state); return False
        try:
            result=await client.submit(caption,assets,expires_at=expires)
        except BufferDeferred:
            row["status"]="retry"; save(state); return False
        except BufferRejected:
            row["status"]="retry"; save(state); raise
        row.update(status="awaiting",buffer_id=result["id"]); save(state)
        return await reconcile(client,state,key,save,result)


async def run():
    state=read_ledger(LEDGER)
    if any(r.get("status") in {"reserved","awaiting"} for r in state.values()):
        if os.getenv("AVAILABILITY_PUBLISH")=="true":
            await publish(BufferX(os.getenv("BUFFER_X_API_KEY")),state)
        return
    # Fresh official feed on every tick. No cached note is used to publish.
    boot,fixtures=live_match_feed.official()
    legacy_path=Path("data/posted_news.json")
    legacy=json.loads(legacy_path.read_text()) if legacy_path.exists() else {}
    now=clock()
    observe(boot,fixtures,state,legacy,now)
    checkpoint(state)
    enabled = os.getenv("AVAILABILITY_PUBLISH") == "true"
    ready = due(clock(), state)
    print("Daily availability:", json.dumps({"enabled": enabled, "due": ready,
        "fresh_candidates": len(fresh_rows(state, clock())), "target_et": "19:30"}))
    if enabled and ready:
        await publish(BufferX(os.getenv("BUFFER_X_API_KEY")),state)


if __name__=="__main__":
    asyncio.run(run())
