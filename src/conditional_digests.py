"""Single serialized publisher for morning transfers, price watch and deadline team news."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
from dataclasses import asdict
from math import isfinite
import asyncio
import hashlib
import json
import os
import subprocess
import tempfile

from src import official_news, fotmob_confirmed as fm, live_match_feed
from src.account_safety import GAP,hold
from src.buffer_x import CHANNEL, BufferX,BufferError,BufferRejected,BufferDeferred,receipt
from src.routine_policy import ET,account_receipts,cap_reached,read_ledger,stamp,window,matchday
from src.fpl_deadline import next_fpl_deadline

LEDGER="data/conditional_digest_receipts.json"
AGE=timedelta(hours=24)


def clock():
    return datetime.now(timezone.utc)


def local_day(now):
    return now.astimezone(ET).date().isoformat()


def at_local(now,hour,minute=0):
    return now.astimezone(ET).replace(hour=hour,minute=minute,second=0,microsecond=0)


def checkpoint(state):
    p=Path(LEDGER);p.parent.mkdir(exist_ok=True)
    body=json.dumps(state,ensure_ascii=False,sort_keys=True,indent=2)+"\n"
    if p.exists() and p.read_text(encoding="utf-8")==body:
        return
    tmp=p.with_suffix(".tmp");tmp.write_text(body,encoding="utf-8");tmp.replace(p)
    subprocess.run(["git","add","--",LEDGER],check=True,timeout=30)
    subprocess.run(["git","-c","user.name=FPL Vortex digest","-c","user.email=bot@users.noreply.github.com","commit","-m","Persist conditional digest queue [skip ci]","--",LEDGER],check=True,timeout=30)
    for _ in range(3):
        subprocess.run(["git","pull","--rebase","--autostash","origin","main"],check=True,timeout=60)
        if subprocess.run(["git","push","origin","HEAD:main"],timeout=60).returncode==0:
            return
    raise RuntimeError("Digest checkpoint failed; no new submission")


def sent(state,key):
    return state.get(key,{}).get("status")=="sent"


def closed(state,key):
    """Sent or definitively rejected: never automatically replay this edition."""
    return sent(state,key) or state.get(key,{}).get("status")=="needs_review"


def transfer_rows(boot,state,legacy,now,fetch=fm.fetch_confirmed):
    """Independent confirmed feeds, dedup by deal route and actual publication receipt."""
    memory=state.setdefault("_transfer_memory",{})
    memory.setdefault("official_registration_observed",legacy.get("official_registration_observed",{}))
    queue=memory.setdefault("queue",dict(legacy.get("confirmed_move_queue",{})))
    published={"posted_ids":list(legacy.get("posted_ids",[])),
               "published_club_moves":dict(legacy.get("published_club_moves",{}))}
    for row in state.values():
        if row.get("status")=="sent" and row.get("kind")=="transfer":
            published["posted_ids"].extend(row["ids"])
            published["published_club_moves"].update(row["routes"])
    try:
        new=list(fetch(now))
    except (ValueError,KeyError,TypeError,AttributeError,OSError,fm.requests.RequestException) as exc:
        print(f"::warning::FotMob unavailable ({type(exc).__name__}); FPL registration collection continues")
        new=[]
    # Each source is independent. A missing FPL snapshot cannot suppress confirmed FotMob deals.
    if boot is not None:
        new+=official_news.roster_moves(boot,memory,now)
    for m in new:
        if m.is_fresh(now):
            queue[m.key]=dict(asdict(m),published=m.published.isoformat())
    selected={}
    for key,raw in list(queue.items()):
        try:
            m=fm.ConfirmedMove(**(raw|{"published":stamp(raw["published"])}))
            if m.key!=key or m.source_id not in {fm.SOURCE_ID,"official.fpl"} or m.kind not in {"Permanent transfer","Free transfer","Loan","Contract extension","Club registration"}:
                raise ValueError("Invalid source deal")
            if m.source_id=="official.fpl" and (m.kind!="Club registration" or not key.startswith("fpl-reg-")):
                raise ValueError("FPL cannot establish deal terms")
            if m.source_id==fm.SOURCE_ID and not key.startswith("fotmob47-"):
                raise ValueError("Invalid FotMob identity")
            if not m.is_fresh(now) or official_news.move_duplicate(m,published,now):
                queue.pop(key,None);continue
            route=official_news.route_key(m)
            prior=selected.get(route)
            if prior is None or (m.source_id==fm.SOURCE_ID and prior.source_id!="data.fotmob.confirmed"):
                selected[route]=m
        except (ValueError,TypeError,KeyError,AttributeError):
            queue.pop(key,None)
    return [dict(asdict(m),published=m.published.isoformat(),route=route)
            for route,m in sorted(selected.items(),key=lambda x:(x[1].published,x[1].key))]


def number(v):
    if isinstance(v,bool): return None
    try:
        n=float(v)
        return n if isfinite(n) else None
    except (ValueError,TypeError,OverflowError):
        return None


def projections(boot,now):
    """Reuse the verified Telegram-Bot API field contract, never its retired sender."""
    config=boot["game_config"]
    deadlines=[stamp(v) for v in config["settings"]["price_change_deadlines"]]
    updated=stamp(config["status"]["price_change_last_updated"])
    if not deadlines or deadlines!=sorted(set(deadlines)) or not timedelta(0)<deadlines[0]-now<=timedelta(hours=26):
        raise ValueError("Official price deadline unavailable")
    if not -timedelta(minutes=2)<=now-updated<=timedelta(minutes=45):
        raise ValueError("Official price projections stale")
    update=deadlines[0]
    clubs={t["id"]:t for t in boot["teams"]}
    rows=[];seen=set()
    for p in boot["elements"]:
        pid=p.get("id"); code=p.get("code"); team=clubs.get(p.get("team"),{})
        if type(pid) is not int or pid in seen or type(code) is not int or code<=0 or p.get("has_temporary_code") or p.get("price_change_calibrating") is not False or p.get("can_transact") is False:
            continue
        seen.add(pid)
        try:
            if p.get("price_change_locked_until") and stamp(p["price_change_locked_until"])>update:
                continue
        except (TypeError,ValueError,AttributeError):continue
        pr=p.get("price_change_projections")
        offsets=[x for x in pr if isinstance(x,dict) and type(x.get("offset")) is int and x["offset"]==0] if isinstance(pr,list) else []
        if len(offsets)!=1:continue
        pct=number(offsets[0].get("projected_percent")); progress=number(p.get("price_change_percent"))
        band=offsets[0].get("likelihood"); cost=p.get("now_cost")
        if pct is None or pct==0 or progress is None or type(band) is not int or not -5<=band<=5 or type(cost) is not int or cost<=0 or not p.get("web_name") or not team.get("name"):
            continue
        rows.append({"id":pid,"code":code,"name":p["web_name"],"club":team["name"],"club_code":team.get("code"),
                     "cost":cost,"projected":pct,"progress":progress,"band":band})
    rises=sorted((r for r in rows if r["projected"]>0),key=lambda r:(-r["projected"],-r["progress"],r["id"]))[:10]
    drops=sorted((r for r in rows if r["projected"]<0),key=lambda r:(r["projected"],r["progress"],r["id"]))[:10]
    if not rises and not drops:raise ValueError("No calibrated official projections")
    sig={str(r["code"]):[1 if r["projected"]>0 else -1,r["cost"],r["band"],abs(r["projected"])>=100] for r in rises+drops}
    return {"rises":rises,"drops":drops,"update":update.isoformat(),"updated":updated.isoformat(),"signature":sig}


def new_price(board,state):
    old=max((r for r in state.values() if r.get("kind")=="price" and r.get("status")=="sent"),key=lambda r:r["sent_at"],default={})
    previous=old.get("signature",{})
    return any(previous.get(code)!=value for code,value in board["signature"].items())


def press_target(deadline):
    """Use the real FPL lock minus 150m; preserve the evening availability gap."""
    cutoff=deadline.astimezone(ET)-timedelta(minutes=150)
    if cutoff.hour<7 or (cutoff.hour==7 and cutoff.minute<20):
        end=(cutoff-timedelta(days=1)).replace(hour=19,minute=59,second=59,microsecond=0)
        return end.replace(hour=18,minute=30,second=0),end
    if cutoff.hour>=20:
        end=cutoff.replace(hour=19,minute=59,second=59,microsecond=0)
        return end.replace(hour=18,minute=30,second=0),end
    start=cutoff-timedelta(minutes=20)
    if cutoff.hour>=19:
        start=min(start,cutoff.replace(hour=18,minute=30,second=0,microsecond=0))
    return start,cutoff


def press_board(boot,fixtures,now,deadline):
    event=next(e for e in boot["events"] if stamp(e["deadline_time"])==deadline)
    gw=event["id"]; teams={t["id"]:t for t in boot["teams"]}
    participants={f[s] for f in fixtures if f.get("event")==gw and not f.get("finished") for s in ("team_h","team_a")}
    if not participants:raise ValueError("No upcoming GW clubs")
    groups={tid:[] for tid in participants}
    for p in boot["elements"]:
        if p.get("team") not in groups or p.get("status") not in {"a","d","i","s","u","n"} or not p.get("web_name"):
            continue
        if not official_news.fresh(p.get("news_added"),now) or not str(p.get("news") or "").strip():
            continue
        groups[p["team"]].append({"name":p["web_name"],"status":p["status"],"note":" ".join(p["news"].split()),
                                  "chance":p.get("chance_of_playing_next_round"),"source_at":p["news_added"]})
    rows=[{"club":teams[tid]["name"],"updates":sorted(groups[tid],key=lambda r:(r["status"],r["name"]))} for tid in sorted(participants,key=lambda i:teams[i]["name"])]
    return {"gw":gw,"deadline":deadline.isoformat(),"clubs":rows}


def make_plans(boot,fixtures,state,legacy,now,fetch=fm.fetch_confirmed,press_fetch=None):
    day=local_day(now); plans={}
    transfer=transfer_rows(boot,state,legacy,now,fetch)
    # Fixed morning target; late runs recover still-fresh deals collected by 07:00.
    morning=at_local(now,7)
    candidates=[r for r in transfer if stamp(r["published"])<=morning]
    if candidates and not closed(state,"transfer:"+day):
        plans["transfer"]={"key":"transfer:"+day,"start":morning.isoformat(),"end":at_local(now,20).isoformat(),
                          "expires":min(stamp(r["published"])+AGE for r in candidates).isoformat(),"data":candidates}
    deadline=next_fpl_deadline(boot,now=now) if boot is not None else None
    if deadline:
        start,end=press_target(deadline)
        event=next(e for e in boot["events"] if stamp(e["deadline_time"])==deadline)
        first=min(stamp(e["deadline_time"]) for e in boot["events"])
        key=f"press:{first.date()}:{event['id']}"
        if start-GAP<=now<=end and not closed(state,key):
            try:
                board=press_board(boot,fixtures,now,deadline)
                if press_fetch is not None:
                    board["manager_reports"]=press_fetch(board,now)
                expires=min([end]+[stamp(r["source_at"])+AGE for c in board["clubs"] for r in c["updates"]])
                plans["press"]={"key":key,"start":start.isoformat(),"end":end.isoformat(),"expires":expires.isoformat(),"data":board}
            except (KeyError,TypeError,ValueError,AttributeError) as exc:
                print(f"::warning::Deadline data unavailable ({type(exc).__name__}); independent deals remain eligible")
    # A projection is routine content, not breaking news. Keep existing matchday hold.
    if boot is not None and at_local(now,18)-GAP<=now<at_local(now,20) and not matchday(fixtures,now) and not closed(state,"price:"+day):
        try:
            board=projections(boot,now)
            if new_price(board,state):
                end=min(at_local(now,20),stamp(board["update"]),stamp(board["updated"])+timedelta(minutes=45))
                if end>at_local(now,18):
                    plans["price"]={"key":"price:"+day,"start":at_local(now,18).isoformat(),"end":end.isoformat(),"expires":end.isoformat(),"data":board}
        except (KeyError,TypeError,ValueError,AttributeError) as exc:
            print(f"::warning::No current price forecast ({type(exc).__name__}); no stale board")
    state["_plans"]={"items":plans}
    return plans


def valid(plan,now,state,lead=timedelta(0)):
    return not closed(state,plan["key"]) and stamp(plan["start"])-lead<=now<min(stamp(plan["end"]),stamp(plan["expires"]))


def reserved(now,state,kind=None):
    # Protect the intended slot, not an entire day of routine publishing when
    # a source or individual digest remains blocked. Delayed plans still get
    # first consideration at each tick, until their freshness window closes.
    return window(now) and any(valid(plan,now,state,GAP)
                              and (name=="press" or now<stamp(plan["start"])+timedelta(minutes=60))
                              for name,plan in state.get("_plans",{}).get("items",{}).items() if kind is None or name==kind)


def guard(now,state,plan):
    # Give a late pre-deadline report priority over late routine/transfer
    # digests, without weakening any account-level safety limit.
    if not plan["key"].startswith("press:"):
        from src.routine_policy import availability_hold
        if availability_hold(now):
            return False
        press=state.get("_plans",{}).get("items",{}).get("press")
        if press and valid(press,now,state,GAP):
            start,end=stamp(press["start"]),stamp(press["end"])
            if now+GAP >= min(end,start+timedelta(minutes=30)):
                return False
    pending,times=account_receipts(LEDGER)
    return window(now) and valid(plan,now,state) and not pending and not cap_reached(now,times) and not hold(now,times)


async def reconcile(client,state,key,save=checkpoint,result=None):
    row=state[key]
    if not row.get("buffer_id"):
        raise BufferError("Uncertain digest reservation; reconcile manually")
    result=result if result is not None else await client.fetch(row["buffer_id"])
    # An explicit rejection of this exact post is terminal, not pending.
    # Keep the original receipt and do not blindly replay the failed content.
    if (result.get("id") == row["buffer_id"] and result.get("channelId") == CHANNEL
            and result.get("channelService") == "twitter" and result.get("status") == "error"):
        row["status"] = "needs_review"
        save(state)
        raise BufferError("Buffer reported digest rejection; inspect before retry")
    if result.get("id") != row["buffer_id"]:
        raise BufferError("Buffer returned no matching digest post")
    link=receipt(result)
    if not link:
        print("Digest receipt pending; no new submission")
        return False
    row.update(status="sent",sent_at=clock().isoformat(),x_url=link.url)
    save(state)
    print("Confirmed digest:",link.url)
    return True


async def publish(client,state,kind,plan,save=checkpoint,check=guard,now_fn=clock,renderer=None):
    now=now_fn();key=plan["key"]
    if not check(now,state,plan) or closed(state,key):
        return False
    if renderer is None:
        from src.rendering.conditional_digests import render
        renderer=render
    await client.verify_account()
    with tempfile.TemporaryDirectory() as td:
        paths,caption=await asyncio.to_thread(renderer,kind,plan["data"],now,Path(td))
        from PIL import Image
        if not 1<=len(paths)<=4 or len(caption)>280:
            raise ValueError("Invalid digest output")
        for path in paths:
            with Image.open(path) as im:
                if im.format!="PNG" or min(im.size)<300:raise ValueError("Invalid digest image")
                im.verify()
        assets=[await client.upload_media(path) for path in paths]
        if not check(now_fn(),state,plan):return False
        row={"status":"reserved","kind":kind,"graphics_sha256":[hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]}
        if kind=="transfer":
            row.update(ids=[r["key"] for r in plan["data"]],routes={r["route"]:{"source_at":r["published"]} for r in plan["data"]})
        if kind=="price":row["signature"]=plan["data"]["signature"]
        state[key]=row;save(state)
        if not check(now_fn(),state,plan):
            row["status"]="retry";save(state);return False
        try:
            result=await client.submit(caption,assets,expires_at=min(stamp(plan["expires"]),stamp(plan["end"])))
        except BufferDeferred:
            row["status"]="retry";save(state);return False
        except BufferRejected:
            row["status"]="retry";save(state);raise
        row.update(status="awaiting",buffer_id=result["id"]);save(state)
        return await reconcile(client,state,key,save,result)


async def run():
    state=read_ledger(LEDGER)
    enabled=os.getenv("DIGEST_PUBLISH")=="true"
    pending=[k for k,r in state.items() if r.get("status") in {"reserved","awaiting"}]
    if pending:
        if len(pending)!=1:raise BufferError("Multiple unresolved digest receipts")
        if enabled:
            c=BufferX(os.getenv("BUFFER_X_API_KEY"));await c.verify_account();await reconcile(c,state,pending[0])
        return
    try:
        boot,fixtures=live_match_feed.official()
    except (ValueError,KeyError,TypeError,AttributeError,live_match_feed.requests.RequestException) as exc:
        print(f"::warning::Official FPL snapshot unavailable ({type(exc).__name__}); independent FotMob transfers still eligible")
        boot,fixtures=None,None
    p=Path("data/posted_news.json");legacy=json.loads(p.read_text()) if p.exists() else {}
    from src.press_editorial_state import load as load_press
    now=clock();plans=make_plans(boot,fixtures,state,legacy,now,press_fetch=load_press)
    checkpoint(state)
    print("Native digest check:", json.dumps({"enabled": enabled, "eligible_plans": sorted(plans),
        "transfer_candidates": len(state.get("_transfer_memory", {}).get("queue", {})),
        "outside_window": not window(clock())}))
    if not enabled:return
    for kind in ("press","transfer","price"):
        plan=plans.get(kind)
        if plan and guard(clock(),state,plan):
            await publish(BufferX(os.getenv("BUFFER_X_API_KEY")),state,kind,plan)
            return
    print("No currently eligible native digest; no X submission")


if __name__=="__main__":
    asyncio.run(run())
