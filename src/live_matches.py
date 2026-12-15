"""Season-scoped match event obligations, dynamic facts and one serialized publisher."""
from __future__ import annotations
import argparse
import asyncio
from collections import Counter,defaultdict
from datetime import datetime,timedelta,timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from statistics import median
from PIL import Image, ImageDraw, ImageFont
from src import live_match_feed as feed
from src.buffer_x import BufferX, BufferError, BufferRejected, BufferDeferred, receipt
from src.routine_policy import ET,stamp,window,account_receipts,cap_reached,read_ledger,LEDGERS

LEDGER="data/live_match_receipts.json"
AGE=timedelta(hours=24)
from src.account_safety import GAP as LIVE_GAP, hold as budget_hold
ROUTINE_GAP=LIVE_GAP
PENDING={"reserved","awaiting"}
ACTIVE={"queued","retry"}


# Editorial selection only; fixture IDs and names come from each season's FPL feed.
CLUB_ALIASES=(
    frozenset(("man utd","man united","manchester united")),
    frozenset(("man city","manchester city")),
    frozenset(("arsenal",)),
    frozenset(("liverpool",)),
    frozenset(("brighton","brighton and hove albion","brighton hove albion")),
    frozenset(("hull","hull city")),
    frozenset(("chelsea","chelsea fc")),
)


def club_priority(clubs):
    labels={feed.norm(name) for name in clubs}
    for i,aliases in enumerate(CLUB_ALIASES):
        if labels & {feed.norm(alias) for alias in aliases}:
            return 0 if i==0 else 1
    return None


def apply_live_scope(state):
    """Retire unselected, unsent obligations; keep observations and receipt history."""
    for row in state.values():
        if row.get("status") not in ACTIVE or row.get("kind") not in {"event","correction","ft","fact"}:
            continue
        meta=state.get("_"+row.get("group",""),{})
        priority=club_priority(meta.get("clubs",[]))
        if priority is None:
            row["status"]="outside_editorial_scope"
        else:
            row["editorial_priority"]=priority
    return state


def season(boot):
    return min(stamp(e["deadline_time"]) for e in boot["events"]).date().isoformat()


def key_for(season_id,f):
    return f"{season_id}:fixture:{f['id']}"


def digest(*args):
    return hashlib.sha256(json.dumps(args,sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:24]


def now_utc():
    return datetime.now(timezone.utc)


def fresh(row,now):
    try:
        return timedelta(0)<=now-stamp(row["at"])<=AGE and now<=stamp(row["expires"])
    except (KeyError,TypeError,ValueError,AttributeError):
        return False


def backlog(state,now):
    return any(row.get("status") in ACTIVE and fresh(row,now) for row in state.values())


def checkpoint(state):
    path=Path(LEDGER)
    path.parent.mkdir(exist_ok=True)
    body=json.dumps(state,indent=2,sort_keys=True,ensure_ascii=False)+"\n"
    if path.exists() and path.read_text(encoding="utf-8")==body:
        return
    tmp=path.with_suffix(".tmp")
    tmp.write_text(body,encoding="utf-8")
    tmp.replace(path)
    subprocess.run(["git","add","--",LEDGER],check=True,timeout=30)
    subprocess.run(["git","-c","user.name=FPL Vortex live matches","-c","user.email=bot@users.noreply.github.com","commit","-m","Persist live match queue and receipts [skip ci]","--",LEDGER],check=True,timeout=30)
    for _ in range(3):
        subprocess.run(["git","pull","--rebase","--autostash","origin","main"],check=True,timeout=60)
        if subprocess.run(["git","push","origin","HEAD:main"],timeout=60).returncode==0:
            return
    raise RuntimeError("Match queue checkpoint failed; no submission allowed")


def obligation(state,key,kind,group,gw,at,expires,text,**extra):
    old=state.get(key)
    if old and old.get("status") not in ACTIVE|{"retracted"}:
        return
    state[key]={"status":"queued" if not old or old["status"]=="retracted" else old["status"],
                "kind":kind,"group":group,"gw":gw,"at":old["at"] if old else at.isoformat(),
                "expires":expires.isoformat(),"text":text,**extra}
    if old and "retry_at" in old:
        state[key]["retry_at"]=old["retry_at"]


def names(player):
    return {feed.norm(player.get("web_name")),feed.norm(" ".join((player.get("first_name",""),player.get("second_name","")))),
            feed.norm(player.get("second_name"))}-{""}


def event_line(kind,player,ordinal,rich):
    label={"goals_scored":"GOAL","assists":"FPL ASSIST","own_goals":"OWN GOAL"}[kind]
    name=player.get("web_name") or " ".join((player.get("first_name",""),player.get("second_name",""))).strip()
    if not name:
        raise ValueError("Missing player name")
    result=f"{label} · {name}"
    if ordinal>1:
        result+=f" ({ordinal} in match)"
    field="assist" if kind=="assists" else "player"
    matches=[row for row in rich.get("timeline",[]) if feed.norm(row.get(field)) in names(player)
             and (kind=="assists" or (row["type"]=="own_goal")== (kind=="own_goals"))]
    if len(matches)>=ordinal:
        row=matches[ordinal-1]
        result+=f" · {row['minute']}'"
        event_score=row.get("score")
        if isinstance(event_score,list) and len(event_score)==2 and all(type(v) is int and v>=0 for v in event_score):
            result+=f" · event score {event_score[0]}–{event_score[1]}"
        if kind=="goals_scored" and row.get("assist"):
            result+=f" · provider assist: {row['assist']}"
    return result


def ranks(values,value):
    return sum(v<value for v in values)/len(values) if values else 0


def feature_values(stats,minute):
    """Counts remain actual counts. No early-game 90-minute extrapolation."""
    out={}
    for name,pair in stats.items():
        a,b=pair
        if a+b<=0:
            continue
        if name=="Possession":
            out[(name,"gap")]=(abs(a-b),0 if a>=b else 1)
        else:
            out[(name,"count")]=(max(a,b),0 if a>=b else 1)
            if a+b>=3:
                out[(name,"gap")]=(abs(a-b)/(a+b),0 if a>=b else 1)
    return out


def history_features(fixtures,state,season_id,cutoff):
    baseline=defaultdict(list)
    for f in fixtures:
        if f.get("finished") is not True or not f.get("kickoff_time") or stamp(f["kickoff_time"])>=cutoff:
            continue
        stats=feed.official_stats(f)
        archived=state.get("_"+key_for(season_id,f),{})
        stats.update(archived.get("stats",{}))
        for key,(v,side) in feature_values(stats,90).items():
            baseline[key].append(v)
    return baseline


PREDICATES={"unbeaten":lambda g,c:g>=c,"winless":lambda g,c:g<=c,
            "wins":lambda g,c:g>c,"scoring":lambda g,c:g>0,
            "conceding":lambda g,c:c>0,"clean sheets":lambda g,c:c==0}


def team_results(fixtures,team,cutoff,include=None):
    out=[]
    for f in fixtures:
        if not f.get("kickoff_time") or team not in (f["team_h"],f["team_a"]):
            continue
        t=stamp(f["kickoff_time"])
        if not (f.get("finished") is True and t<cutoff or include==f["id"] and feed.final(f)):
            continue
        result=feed.score(f)
        if result is not None:
            g,c=result if team==f["team_h"] else result[::-1]
            out.append((t,g,c))
    return sorted(out)


def streak(rows,pred):
    n=0
    for _,g,c in reversed(rows):
        if not pred(g,c):
            break
        n+=1
    return n


def standout(f,stats,minute,teams,fixtures,state,season_id):
    cutoff=stamp(f["kickoff_time"])
    baseline=history_features(fixtures,state,season_id,cutoff)
    clubs=[teams[f[k]]["name"] for k in ("team_h","team_a")]
    candidates=[]
    for (metric,kind),(value,side) in feature_values(stats,minute).items():
        vals=baseline[(metric,kind)]
        if len(vals)<10 or value<=0:
            continue
        rank=ranks(vals,value)
        if kind=="gap" and metric!="Possession":
            magnitudes=baseline.get((metric,"count"),[])
            if magnitudes and sum(stats[metric])<median(magnitudes):
                continue
        if rank<0.95 and not feed.final(f):
            continue
        pair=stats[metric]
        source="FPL" if metric in {"Player goals","FPL assists","Red cards"} or metric not in feed.METRICS else "match data"
        comparison="imbalance" if kind=="gap" else "single-team count"
        text=f"{clubs[side]}: {metric} {pair[side]} vs {pair[1-side]} · {comparison} above {round(100*rank)}% of {len(vals)} prior fixtures ({source})."
        candidates.append((rank,metric+":"+kind,side,str(value),text,False))
    # Only scoring/conceding streaks may extend before full time. Wins,
    # unbeaten runs and clean sheets need a completed result.
    if feed.final(f) or (feed.score(f) and sum(feed.score(f))>0):
        for side,tid in enumerate((f["team_h"],f["team_a"])):
            before=team_results(fixtures,tid,cutoff)
            after=team_results(fixtures,tid,cutoff,f["id"])
            if not feed.final(f):
                pair=feed.score(f) if side==0 else feed.score(f)[::-1]
                after=before+[(cutoff,*pair)]
            for label,pred in PREDICATES.items():
                if not feed.final(f) and label not in {"scoring","conceding"}:
                    continue
                value=streak(after,pred)
                if value<2 or value==streak(before,pred):
                    continue
                vals=[]
                for team in teams:
                    hist=team_results(fixtures,team,cutoff)
                    vals.extend(streak(hist[:i],pred) for i in range(1,len(hist)+1))
                if len(vals)<10:
                    continue
                rank=ranks(vals,value)
                if not feed.final(f) and rank<0.95:
                    continue
                text=f"{clubs[side]}: {value} consecutive league games ({label}) · above {round(100*rank)}% of {len(vals)} prior team-match streak states."
                candidates.append((rank,"streak:"+label,side,str(value),text,True))
    if not candidates:
        return None
    best=max(candidates,key=lambda r:(r[0],r[5],r[1],r[2]))
    return {"rank":best[0],"metric":best[1],"side":best[2],"value":best[3],"text":best[4],"streak":best[5]}


def observe(boot,fixtures,rich,state,now,*,selected_only=False):
    season_id=season(boot)
    teams={t["id"]:t for t in boot["teams"]}
    players={p["id"]:p for p in boot["elements"]}
    for f in fixtures:
        if not feed.recent(f,now) or feed.score(f) is None:
            continue
        group=key_for(season_id,f); meta_key="_"+group
        prev=state.get(meta_key,{})
        exp=stamp(f["kickoff_time"])+AGE
        snapshot=rich.get(f["id"],{})
        # Keep verified final data when provider is temporarily unavailable, not stale live data.
        if not snapshot and feed.final(f) and prev.get("final"):
            snapshot=prev.get("rich",{})
        stats=feed.official_stats(f)
        stats.update(snapshot.get("stats",{}))
        minute=90 if feed.final(f) else snapshot.get("minute") or f.get("minutes")
        minute=minute if type(minute) is int and 0<minute<=130 else None
        score=feed.score(f)
        clubs=[teams[f[k]]["name"] for k in ("team_h","team_a")]
        scoreline=f"{clubs[0]} {score[0]}–{score[1]} {clubs[1]}"
        observed=prev.get("at",now.isoformat())
        meta={"status":"observation","kind":"match","group":group,"gw":f["event"],"season":season_id,
              "at":observed,"expires":exp.isoformat(),"score":score,"scoreline":scoreline,"clubs":clubs,
              "stats":stats,"rich":snapshot,"final":feed.final(f),"minute":minute,"kickoff":f["kickoff_time"],"snapshot_at":now.isoformat()}
        if selected_only and club_priority(clubs) is None:
            # Retain league-wide statistics for historical comparisons and the
            # all-fixture gameweek recap, but do not create standalone posts.
            state[meta_key]={**meta,"event_keys":prev.get("event_keys",[])}
            continue
        current=set()
        for (kind,side,pid),count in feed.counts(f).items():
            if kind not in {"goals_scored","assists","own_goals"} or pid not in players:
                continue
            for ordinal in range(1,count+1):
                ident=f"{group}:{kind}:{side}:{pid}:{ordinal}"
                current.add(ident)
                line=event_line(kind,players[pid],ordinal,snapshot)
                obligation(state,ident,"event",group,f["event"],now,exp,line)
                if ident not in prev.get("event_keys",[]) and state[ident].get("status")=="delivered":
                    corrections=[(k,r) for k,r in state.items() if r.get("target_event")==ident and r.get("transition")=="removed"]
                    for k,r in corrections:
                        if r.get("status") in ACTIVE:
                            r["status"]="retracted"
                        elif r.get("status") in {"delivered","inflight"}:
                            restore=group+":restore:"+digest(k)
                            obligation(state,restore,"correction",group,f["event"],now,exp,
                                       "Official FPL update: "+line+" was restored.",target_event=ident,transition="restored")
        old_keys=set(prev.get("event_keys",[]))
        for ident in old_keys-current:
            row=state.get(ident,{})
            if row.get("status")=="inflight":
                # Preserve removed in-flight keys for reconciliation then correction.
                current.add(ident)
            elif row.get("status") in ACTIVE:
                row["status"]="retracted"
            elif row.get("status")=="delivered":
                revision=sum(r.get("target_event")==ident and r.get("transition")=="removed" for r in state.values())
                correction=group+":correction:"+digest(ident,revision)
                obligation(state,correction,"correction",group,f["event"],now,exp,
                           "Official FPL correction: "+row["text"]+" was removed or revised.",target_event=ident,transition="removed")
        # Never relabel old goals as new. Current FPL totals remain the authority.
        meta["event_keys"]=sorted(current)
        if feed.final(f):
            obligation(state,group+":ft","ft",group,f["event"],now,exp,"FULL TIME · "+scoreline)
            old_score=prev.get("score")
            if prev.get("final") and old_score!=score and state.get(group+":ft",{}).get("status")=="delivered":
                obligation(state,group+":ft-correction:"+digest(score),"correction",group,f["event"],now,exp,"Corrected full-time result · "+scoreline)
        state[meta_key]=meta
        if feed.final(f) or (minute is not None and minute>=30) or now-stamp(f["kickoff_time"])>=timedelta(minutes=30):
            fact=standout(f,stats,minute or 0,teams,fixtures,state,season_id)
            if fact:
                fact_key=group+":fact"
                old=state.get(fact_key)
                label="UNUSUAL FACT" if fact["rank"]>=0.95 else "STANDOUT STAT"
                if not old or old.get("status") in ACTIVE:
                    if not old or fact["rank"]>=old.get("rank",0):
                        obligation(state,fact_key,"fact",group,f["event"],now,exp,label+" · "+fact["text"],**{k:v for k,v in fact.items() if k!="text"})
                elif old.get("status")=="delivered" and feed.final(f) and fact["rank"]>=0.95 and (
                        fact["metric"],fact["side"],fact["value"])!=(old.get("metric"),old.get("side"),old.get("value")) and (
                        fact["streak"] or fact["rank"]>old.get("rank",0)):
                    obligation(state,group+":fact-final","fact",group,f["event"],now,exp,label+" · "+fact["text"],**{k:v for k,v in fact.items() if k!="text"})
    # One summary for the actual number of fixtures in each completed GW.
    by_gw=defaultdict(list)
    for f in fixtures:
        if type(f.get("event")) is int:
            by_gw[f["event"]].append(f)
    for gw,matches in by_gw.items():
        if not matches or not all(feed.final(f) and feed.score(f) is not None and f.get("kickoff_time") for f in matches):
            continue
        last=max(stamp(f["kickoff_time"]) for f in matches)
        if not timedelta(0)<=now-last<=AGE:
            continue
        group=f"{season_id}:gw:{gw}"
        rows=[]; goals=Counter(); assists=Counter()
        for f in sorted(matches,key=lambda x:(x["kickoff_time"],x["id"])):
            meta=state.get("_"+key_for(season_id,f),{})
            totals=feed.official_stats(f); totals.update(meta.get("stats",{}))
            h,a=feed.score(f)
            rows.append({"clubs":[teams[f["team_h"]]["name"],teams[f["team_a"]]["name"]],
                         "score":[h,a],"stats":totals})
            for (kind,side,pid),v in feed.counts(f).items():
                if pid in players and kind in {"goals_scored","assists"}:
                    (goals if kind=="goals_scored" else assists)[pid]+=v
        event=next((e for e in boot["events"] if e["id"]==gw),{})
        prior=state.get("_"+group,{})
        state["_"+group]={"status":"observation","kind":"summary","group":group,"gw":gw,
                          "rows":rows,"at":now.isoformat(),"expires":(last+AGE).isoformat(),
                          "goals":sum(sum(r["score"]) for r in rows),"clean_sheets":sum(r["score"].count(0) for r in rows),
                          "top_goals":[[players[p]["web_name"],v] for p,v in goals.most_common(5)],
                          "top_assists":[[players[p]["web_name"],v] for p,v in assists.most_common(5)],
                          "average_points":event.get("average_entry_score") if event.get("data_checked") is True else None,
                          "checked":event.get("data_checked") is True,"top_points":prior.get("top_points",[]),
                          "points_checked":prior.get("points_checked")}
        obligation(state,group+":summary","summary",group,gw,now,last+AGE,
                   f"GAMEWEEK {gw} SUMMARY · {len(matches)} fixtures · {state['_'+group]['goals']} goals")
    for row in state.values():
        if row.get("status") in ACTIVE and not fresh(row,now):
            row["status"]="expired"
    if selected_only:
        apply_live_scope(state)
    return state


def pick(state,now):
    groups=defaultdict(list)
    for key,row in state.items():
        if row.get("status") in ACTIVE and fresh(row,now) and (not row.get("retry_at") or stamp(row["retry_at"])<=now):
            groups[row["group"]].append(key)
    # Even a deferred retry must precede its gameweek summary.
    for g in list(groups):
        if all(state[k]["kind"]=="summary" for k in groups[g]):
            gw=state[groups[g][0]]["gw"]; prefix=g.split(":gw:")[0]+":fixture:"
            if any(row.get("kind") in {"event","correction","ft","fact"} and row.get("gw")==gw
                   and row.get("group","").startswith(prefix) and row.get("status") in ACTIVE|{"inflight"}
                   and fresh(row,now) for row in state.values()):
                del groups[g]
    if not groups:
        return []
    # Finish all fixture batches before the GW summary; oldest source obligations first.
    group=min(groups,key=lambda g:(all(state[k]["kind"]=="summary" for k in groups[g]),
                                   min(state[k].get("editorial_priority",1) for k in groups[g]),
                                   min(state[k]["at"] for k in groups[g]),g))
    return sorted(groups[group],key=lambda k:({"event":0,"correction":1,"ft":2,"fact":3,"summary":4}[state[k]["kind"]],k))


LIVE_DAILY_LIMIT=2
LIVE_WEEKLY_LIMIT=4
UNITED_BUFFER=timedelta(minutes=20)


def receipt_budget(state,now):
    """Count original fixture batches, not cards/events; GW summaries are separate."""
    all_times=[]; other_times=[]
    for row in state.values():
        if row.get("kind")!="receipt" or row.get("status") not in {"sent","reserved","awaiting"}:
            continue
        items=[state.get(k,{}) for k in row.get("items",[])]
        if not items or all(r.get("kind")=="summary" for r in items):
            continue
        at=stamp(row.get("sent_at") or row["at"])
        if at>now:
            continue
        all_times.append(at)
        if not any(r.get("editorial_priority")==0 or club_priority(state.get("_"+r.get("group",""),{}).get("clubs",[]))==0 for r in items):
            other_times.append(at)
    def room(times,daily,weekly):
        return (sum(now-t<timedelta(hours=24) for t in times)<daily
                and sum(t.astimezone(ET).date()==now.astimezone(ET).date() for t in times)<daily
                and sum(now-t<timedelta(days=7) for t in times)<weekly)
    # Retain one potential daily/weekly slot for Manchester United.
    return room(all_times,LIVE_DAILY_LIMIT,LIVE_WEEKLY_LIMIT),room(other_times,LIVE_DAILY_LIMIT-1,LIVE_WEEKLY_LIMIT-1)


def editorial_view(state,now):
    """Only ready, budgeted fixture batches compete with the whole-GW recap."""
    view={k:dict(v) for k,v in state.items()}
    total_room,other_room=receipt_budget(state,now)
    united_ready=False
    for row in state.values():
        if row.get("editorial_priority")!=0 or row.get("status") not in ACTIVE or not fresh(row,now):
            continue
        if row.get("retry_at") and stamp(row["retry_at"])>now:
            continue
        meta=state.get("_"+row["group"],{})
        if meta.get("final") or now-stamp(row["at"])>=UNITED_BUFFER:
            united_ready=True
            break
    for row in view.values():
        if row.get("status") not in ACTIVE or row.get("kind") not in {"event","correction","ft","fact"}:
            continue
        priority=row.get("editorial_priority")
        # Historical generic observer remains useful for league-wide diagnostics.
        # The production collect and CLI always set editorial priority.
        if priority is None:
            continue
        meta=state.get("_"+row["group"],{})
        united=priority==0
        ready=meta.get("final") or (united and united_ready) or (not united and united_ready)
        if not total_room or not ready or (not united and not other_room and not united_ready):
            row["status"]="editorial_hold"
    return view


def pick_batch(state,now,max_groups=4):
    """Combine ready fixtures in one paced post; keep a separate full GW recap."""
    view=editorial_view(state,now)
    keys=pick(view,now)
    if not keys or state[keys[0]]["kind"]=="summary":
        return [keys] if keys else []
    gw=state[keys[0]]["gw"]
    batches=[]
    while keys and len(batches)<max_groups and state[keys[0]]["gw"]==gw and state[keys[0]]["kind"]!="summary":
        batches.append(keys)
        for k in keys:
            view[k]["status"]="delivered"
        keys=pick(view,now)
    return batches


def font(size,bold=False):
    path="/usr/share/fonts/truetype/dejavu/DejaVuSans"+("-Bold" if bold else "")+".ttf"
    return ImageFont.truetype(path,size)


def fit(draw,text,x,y,width,size,bold=False,fill="#f5f7ff"):
    while size>18 and draw.textlength(text,font=font(size,bold))>width:
        size-=1
    if draw.textlength(text,font=font(size,bold))>width:
        raise ValueError("Text does not fit match graphic")
    draw.text((x,y),text,font=font(size,bold),fill=fill)


def render(state,keys,path):
    item=state[keys[0]]; meta=state["_"+item["group"]]; gw=item["gw"]
    summary=meta["kind"]=="summary"
    lines=[state[k]["text"] for k in keys]
    if summary:
        rows=meta["rows"]; height=max(960,250+len(rows)*70+360)
    else:
        height=max(1000,300+len(lines)*60+len(meta["stats"])*48+100)
    im=Image.new("RGB",(1920,height),"#101626"); d=ImageDraw.Draw(im)
    d.rectangle((0,0,1920,18),fill="#42e8ac")
    fit(d,f"FPL VORTEX  |  GW{gw}",65,48,1790,46,True,"#42e8ac")
    if summary:
        fit(d,f"GAMEWEEK SUMMARY  ·  {len(rows)} FIXTURES  ·  {meta['goals']} GOALS  ·  {meta['clean_sheets']} CLEAN SHEETS",65,120,1790,38,True)
        labels=("POS","SH","SOT","COR","FOUL","YC","PASS","SAVE")
        fit(d,"RESULT",65,200,600,28,True)
        for i,label in enumerate(labels):
            fit(d,label,690+i*145,200,140,24,True)
        for j,row in enumerate(rows):
            y=250+j*70; h,a=row["score"]
            if j%2==0:d.rectangle((48,y-6,1870,y+55),fill="#192338")
            fit(d,f"{row['clubs'][0]} {h}–{a} {row['clubs'][1]}",65,y,610,29,True)
            for i,metric in enumerate(feed.METRICS):
                val=row["stats"].get(metric)
                text=f"{val[0]}:{val[1]}" if val is not None else "—"
                fit(d,text,690+i*145,y,140,25)
        y=260+len(rows)*70
        for title,values in (("Goals",meta["top_goals"]),("FPL assists",meta["top_assists"])):
            fit(d,title+": "+(", ".join(f"{n} {v}" for n,v in values) or "None"),65,y,1790,31)
            y+=55
        if meta["average_points"] is not None:
            fit(d,f"Official average FPL points: {meta['average_points']}",65,y,1790,30)
        else:
            fit(d,"FPL points not yet officially checked.",65,y,1790,30)
        y+=55
        if meta.get("top_points"):
            prefix="Top FPL points: " if meta.get("points_checked") else "Provisional FPL point leaders: "
            fit(d,prefix+", ".join(f"{n} {v}" for n,v in meta["top_points"]),65,y,1790,30)
        caption=f"GW{gw} complete: {len(rows)} fixtures, {meta['goals']} goals, {meta['clean_sheets']} clean sheets. All results, available match stats and leading contributors on the board."
    else:
        timing="FULL TIME" if meta["final"] else (f"{meta['minute']}' snapshot" if meta["minute"] is not None else "MATCH snapshot")
        timing+=" · observed "+stamp(meta["snapshot_at"]).astimezone(timezone.utc).strftime("%H:%M UTC")
        fit(d,meta["scoreline"],65,122,1790,62,True)
        fit(d,timing,65,210,1790,35,True,"#42e8ac")
        y=285
        for line in lines:
            fit(d,line,65,y,1790,34,False); y+=60
        for name in feed.METRICS+tuple(k for k in meta["stats"] if k not in feed.METRICS):
            val=meta["stats"].get(name)
            if val is None:
                continue
            fit(d,name,65,y,650,29)
            fit(d,f"{val[0]}  |  {val[1]}",770,y,900,31,True)
            y+=48
        if len(lines)==1:
            caption=f"{meta['scoreline']} | {lines[0]}"
        else:
            caption=f"{meta['scoreline']} | {timing} | {len(lines)} new match updates. Scorers, FPL assists, facts and available stats on the board."
    fit(d,"Source: official FPL fixtures"+(" + PitchAPI where available" if any(k in feed.METRICS for k in meta.get("stats",{})) or summary else "")+"  ·  — = unavailable  ·  No estimated event minutes",65,height-68,1790,23,False,"#b8c6d8")
    im.save(path,"PNG",optimize=True)
    from src.editorial_copy import compose,match_takeaway
    tags=["#FPL",f"#gw{gw}","#PremierLeague"]
    takeaway=match_takeaway(meta,lines)
    try:
        return compose(caption,takeaway,tags)
    except ValueError:
        return compose(meta.get("scoreline",f"GW{gw} complete.")+" Verified match details on the board.",takeaway,tags)


def allowed(now):
    from src.routine_policy import availability_hold,digest_hold
    if availability_hold(now) or digest_hold(now) or not window(now):
        return False
    pending,times=account_receipts(LEDGER)
    if pending or cap_reached(now,times) or budget_hold(now,times):
        return False
    news=json.loads(Path("data/posted_news.json").read_text()) if Path("data/posted_news.json").exists() else {}
    if news.get("cooldown_until") and stamp(news["cooldown_until"])>now:
        return False
    for path in LEDGERS:
        if path==LEDGER:
            continue
        for row in read_ledger(path).values():
            if row.get("status")=="sent" and row.get("sent_at") and now-stamp(row["sent_at"])<ROUTINE_GAP:
                return False
    return True


async def finish(client,state,batch,save,result=None):
    row=state[batch]
    if not row.get("buffer_id"):
        raise BufferError("Ambiguous live-match reservation: reconcile before resending")
    result=result if result is not None else await client.fetch(row["buffer_id"])
    link=receipt(result)
    if not link:
        print("Live match receipt pending; no duplicate submission.")
        return False
    row.update(status="sent",sent_at=now_utc().isoformat(),x_url=link.url)
    for k in row["items"]:
        state[k]["status"]="delivered"
        state[k]["batch"]=batch
    # A completed recap supersedes remaining fixture-only alerts for this GW.
    # Preserve records; do not falsely mark individual alerts as published.
    for k in row["items"]:
        item=state[k]
        if item.get("kind")=="summary":
            prefix=item["group"].split(":gw:")[0]+":fixture:"
            for queued in state.values():
                if (queued.get("status") in ACTIVE and queued.get("gw")==item["gw"]
                        and queued.get("group","").startswith(prefix)
                        and queued.get("kind") in {"event","correction","ft","fact"}):
                    queued["status"]="superseded_by_gw_summary"
    save(state)
    print("Confirmed live match post:",link.url)
    return True


async def publish(state,client,save=checkpoint,guard=allowed,clock=now_utc):
    pending=[k for k,row in state.items() if row.get("status") in PENDING]
    if pending:
        if len(pending)!=1:
            raise BufferError("Multiple unresolved match receipts")
        await client.verify_account()
        return await finish(client,state,pending[0],save)
    now=clock()
    if not guard(now):
        return False
    batches=pick_batch(state,now)
    if not batches:
        return False
    keys=[key for group in batches for key in group]
    # No new external mutation before a durable reservation.
    await client.verify_account()
    with tempfile.TemporaryDirectory() as td:
        from src.editorial_copy import compose
        captions=[]; assets=[]; summaries=[]
        for i,group in enumerate(batches):
            path=Path(td)/f"live-match-{i}.png"
            captions.append(render(state,group,path))
            with Image.open(path) as image:
                image.verify()
            assets.append(await client.upload_media(path))
            meta=state["_"+state[group[0]]["group"]]
            summaries.append(meta.get("scoreline",""))
        if len(batches)==1:
            caption=captions[0]
        else:
            gw=state[keys[0]]["gw"]
            fact=f"GW{gw}: "+"; ".join(summaries)+". "
            # Name a new scorer or assist where there is one, so a changed
            # match state is visibly distinct rather than a repeated template.
            first=next((state[k]["text"] for k in keys if state[k]["kind"]=="event"),None)
            if first:
                fact+=first+". "
            try:
                caption=compose(fact,"Review the returns and minutes before chasing points.",["#FPL",f"#gw{gw}","#PremierLeague"])
            except ValueError:
                caption=compose(f"GW{gw}: "+"; ".join(summaries)+". "+f"{len(keys)} new updates on the boards.","Review minutes before chasing returns.",["#FPL",f"#gw{gw}","#PremierLeague"])
        asset=assets[0] if len(assets)==1 else assets
        if not guard(clock()) or not all(fresh(state[k],clock()) for k in keys):
            return False
        batch="_batch:"+digest(keys)
        if batch in state and state[batch].get("status")!="rejected":
            raise BufferError("Live match batch already reserved")
        row=state[batch]={"status":"reserved","kind":"receipt","items":keys,"at":clock().isoformat()}
        for k in keys:
            state[k]["status"]="inflight"
        save(state)
        if not guard(clock()) or not all(fresh(state[k],clock()) for k in keys):
            row["status"]="rejected"
            for k in keys:
                state[k]["status"]="queued"
            save(state); return False
        try:
            if os.getenv("X_ACCOUNT_POLICY_REQUIRED")=="true":
                result=await client.submit(caption,asset,expires_at=min(stamp(state[k]["expires"]) for k in keys))
            else:
                result=await client.submit(caption,asset)
        except BufferDeferred as exc:
            row["status"]="rejected"
            for k in keys:
                state[k].update(status="retry",reason=str(exc),retry_at=(clock()+LIVE_GAP).isoformat())
            save(state)
            print(f"[X POLICY] Match facts retained while fresh: {exc}")
            return False
        except BufferRejected:
            row["status"]="rejected"
            for k in keys:
                state[k].update(status="retry",retry_at=(clock()+timedelta(minutes=30)).isoformat())
            save(state)
            raise
        row.update(status="awaiting",buffer_id=result["id"])
        save(state)
        return await finish(client,state,batch,save,result)


def priority_due(state,news,now):
    """An older match batch gets a turn after a confirmed news publication.

    Reconcile uncertain match receipts before allowing another publisher to send.
    This prevents repeated urgent news from monopolizing every dispatch tick.
    """
    if any(r.get("status") in PENDING for r in state.values()):
        return True
    queued=[r for r in state.values() if r.get("status") in ACTIVE and fresh(r,now)]
    if not queued or now-min(stamp(r["at"]) for r in queued)<timedelta(minutes=20):
        return False
    news_times=[stamp(r["last_updated"]) for r in news.get("stories",{}).values()
                if r.get("x_post_id") and r.get("last_updated")]
    live_times=[stamp(r["sent_at"]) for r in state.values() if r.get("status")=="sent" and r.get("sent_at")]
    return bool(news_times) and (not live_times or max(news_times)>max(live_times))


def collect():
    state=read_ledger(LEDGER)
    boot,fixtures=feed.official()
    now=now_utc()
    teams={t["id"]:t for t in boot["teams"]}
    key=os.getenv("PITCHAPI_API_KEY","").strip()
    # Reuse final snapshots rather than repeatedly request finished matches.
    targets=[f for f in fixtures if feed.recent(f,now) and not (
        feed.final(f) and state.get("_"+key_for(season(boot),f),{}).get("final") and
        len(state.get("_"+key_for(season(boot),f),{}).get("rich",{}).get("stats",{}))>=len(feed.METRICS))]
    richer=feed.enrich(targets,teams,now,key)
    observe(boot,fixtures,richer,state,now_utc(),selected_only=True)
    # Fetch current official GW point leaders. Provisional points are labeled.
    for k,row in list(state.items()):
        if row.get("kind")!="summary" or row.get("status") not in ACTIVE or not fresh(row,now_utc()):
            continue
        meta=state["_"+row["group"]]
        if meta.get("top_points") and meta.get("points_checked")==meta.get("checked"):
            continue
        try:
            players={p["id"]:p["web_name"] for p in boot["elements"]}
            live=feed.get(f"event/{row['gw']}/live/")
            vals=[(players[p["id"]],p["stats"]["total_points"]) for p in live["elements"]
                  if p["id"] in players and type(p["stats"]["total_points"]) is int]
            meta["top_points"]=sorted(vals,key=lambda v:(-v[1],v[0]))[:5]
            meta["points_checked"]=meta["checked"]
        except (ValueError,KeyError,TypeError,AttributeError,feed.requests.RequestException) as exc:
            print(f"::warning::Official GW point leaders unavailable ({type(exc).__name__})")
    checkpoint(state)
    print(f"Live fixture queue: {sum(r.get('status') in ACTIVE for r in state.values())} eligible/awaiting retry; source coverage {len(richer)} enriched.")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=("collect","publish","priority"))
    args=parser.parse_args()
    if args.action=="collect":
        collect()
    else:
        state=read_ledger(LEDGER)
        # Reapply scope even if collection failed this tick. Never alter in-flight
        # receipts; reconcile previously submitted posts normally.
        apply_live_scope(state)
        checkpoint(state)
        news_path=Path("data/posted_news.json")
        news=json.loads(news_path.read_text(encoding="utf-8")) if news_path.exists() else {}
        if args.action=="priority" and not priority_due(state,news,now_utc()):
            print("Immediate news retains the next turn.")
        elif backlog(state,now_utc()) or any(r.get("status") in PENDING for r in state.values()):
            asyncio.run(publish(state,BufferX(os.getenv("BUFFER_X_API_KEY"))))
