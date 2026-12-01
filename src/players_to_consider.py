"""Deterministic FPL VORTEX comparisons from one official snapshot."""
import math
from datetime import datetime, timedelta, time
from zoneinfo import ZoneInfo
from src.central_scheduler import Candidate
from src.press_schedule import parse_time

POSITIONS={1:"GKP",2:"DEF",3:"MID",4:"FWD"}


def number(value):
    n=float(value)
    if not math.isfinite(n) or n<0:
        raise ValueError("invalid FPL numeric field")
    return n


def available(p,cfg):
    chance=p.get("chance_of_playing_next_round")
    return p.get("status")=="a" and (chance is None or number(chance)>=cfg["min_play_chance"])


def transfer_observation(prior,bootstrap,now,zone):
    """Previous local-day observation is the baseline; no fabricated daily counts."""
    day=now.astimezone(ZoneInfo(zone)).date().isoformat()
    event=next((e["id"] for e in bootstrap["events"] if e.get("is_current")),None)
    season=min(e["deadline_time"] for e in bootstrap["events"])
    totals={str(p["id"]):[int(p["transfers_in_event"]),int(p["transfers_out_event"])]
            for p in bootstrap["elements"]}
    previous=prior.get("players_transfers",{})
    valid=previous.get("event")==event and previous.get("season")==season and previous.get("day") in (day,(now.astimezone(ZoneInfo(zone)).date()-timedelta(days=1)).isoformat())
    baseline=(previous.get("baseline") if previous.get("day")==day else previous.get("latest")) if valid else None
    if not isinstance(baseline,dict):
        baseline=None
    counts={}
    for pid,values in totals.items():
        old=baseline.get(pid) if baseline else None
        if old is not None and all(a>=b for a,b in zip(values,old)):
            counts[pid]=[a-b for a,b in zip(values,old)]
        elif baseline is None:
            counts[pid]=values
    return {"day":day,"event":event,"season":season,"baseline":baseline,"latest":totals},counts,(
        "Since previous-day observation" if baseline is not None else "GW totals — no daily baseline")


def fixture_strip(team,events,fixtures,cfg):
    output=[]
    used=0
    for event in events[:cfg["lookahead_gameweeks"]]:
        rows=sorted((f for f in fixtures if f.get("event")==event and
                     team in (f["team_h"],f["team_a"]) and not f.get("finished")),
                     key=lambda f:(f.get("kickoff_time") or "9999",f["id"]))
        items=[]
        for f in rows:
            if used>=cfg["fixture_limit"]:
                break
            home=f["team_h"]==team
            fdr=f.get("team_h_difficulty" if home else "team_a_difficulty")
            if type(fdr) is not int or not 1<=fdr<=5 or not f.get("kickoff_time"):
                raise ValueError("missing fixture difficulty or kickoff")
            items.append({"id":f["id"],"opponent":f["team_a" if home else "team_h"],
                          "home":home,"fdr":fdr})
            used+=1
        if not rows or items:
            output.append({"event":event,"fixtures":items})
    return output


def select(bootstrap,fixtures,event,counts,cfg):
    teams={t["id"]:t for t in bootstrap["teams"]}
    events=[e["id"] for e in sorted(bootstrap["events"],key=lambda e:parse_time(e["deadline_time"]))
            if parse_time(e["deadline_time"])>=parse_time(next(x["deadline_time"] for x in bootstrap["events"] if x["id"]==event))]
    if not events or not any(f.get("event")==event for f in fixtures):
        raise ValueError("next event fixtures unavailable")
    maximum={team:max((number(p["minutes"]) for p in bootstrap["elements"] if p["team"]==team),default=0) for team in teams}
    strips={team:fixture_strip(team,events,fixtures,cfg) for team in teams}
    weights=cfg["weights"]
    if abs(sum(weights.values())-1)>1e-8:
        raise ValueError("weights must sum to one")
    pool=[]
    for p in bootstrap["elements"]:
        pid=str(p["id"])
        if pid not in counts or p["element_type"] not in POSITIONS:
            continue
        try:
            strip=strips[p["team"]]
            fdrs=[f["fdr"] for gw in strip for f in gw["fixtures"]]
            if not fdrs:
                continue
            mins=number(p["minutes"])
            xpts=number(p["ep_next"])
            form=number(p["form"])
            xgi=number(p["expected_goal_involvements"])
            price=number(p["now_cost"])/10
            ownership=number(p["selected_by_percent"])
            if not price or ownership>100:
                continue
            avg=sum(fdrs)/len(fdrs)
            security=mins/max(1,maximum[p["team"]])
            rate=xgi*90/max(90,mins)
            score=sum(weights[k]*v for k,v in {
                "xpts":min(xpts/10,1),"fdr":(5-avg)/4,"form":min(form/10,1),
                "xgi":min(rate/1.2,1),"minutes":min(security,1),
                "price":min(xpts/price/1.5,1),"ownership":1-ownership/100}.items())
            row={"id":p["id"],"team_id":p["team"],"team":teams[p["team"]]["name"],
                 "name":p["web_name"],"position":POSITIONS[p["element_type"]],
                 "price":price,"xpts":xpts,"form":form,"ownership":ownership,"minutes":mins,
                 "xgi":xgi,"avg_fdr":avg,"score":score,"minutes_share":security,"available":available(p,cfg),
                 "status":p["status"],"chance":p.get("chance_of_playing_next_round"),
                 "in":counts[pid][0],"out":counts[pid][1],"fixtures":strip}
            pool.append(row)
        except (ValueError,TypeError,KeyError):
            continue
    options={}
    for pos in POSITIONS.values():
        rows=[p for p in pool if p["position"]==pos]
        ins=sorted((p for p in rows if p["available"] and p["in"]>0 and
                    p["fixtures"] and p["fixtures"][0]["event"]==event and p["fixtures"][0]["fixtures"]),
                   key=lambda p:(-p["in"],p["id"]))[:cfg["transfer_pool"]]
        outs=sorted((p for p in rows if p["out"]>0 and
                     (p["minutes_share"]>=cfg["minimum_comparison_minutes_share"] or
                      (not p["available"] and p["ownership"]>=cfg["minimum_unavailable_comparison_ownership"]))),
                    key=lambda p:(-p["out"],p["id"]))[:cfg["transfer_pool"]]
        pairs=[]
        for in_rank,i in enumerate(ins):
            for out_rank,o in enumerate(outs):
                if i["id"]==o["id"] or abs(i["price"]-o["price"])>cfg["max_price_gap_m"][pos]:
                    continue
                edge=i["score"]-o["score"]
                # Availability alone is not a fabricated points advantage.
                if edge<cfg["min_score_advantage"] or not (i["xpts"]>o["xpts"] or i["avg_fdr"]<o["avg_fdr"] or not o["available"]):
                    continue
                pairs.append({"in":i,"out":o,"edge":edge,"transfer_rank":in_rank+out_rank})
        options[pos]=sorted(pairs,key=lambda p:(p["transfer_rank"],-p["edge"],abs(p["in"]["price"]-p["out"]["price"]),p["in"]["id"],p["out"]["id"]))
    chosen=[]; used=set(); missing=[]
    def add(pair):
        chosen.append(pair)
        used.update((pair["in"]["id"],pair["out"]["id"]))
    def unused(p):
        return p["in"]["id"] not in used and p["out"]["id"] not in used
    for pos,pairs in options.items():
        match=next((p for p in pairs if unused(p)),None)
        if match:
            add(match)
        else:
            missing.append(pos)
    all_pairs=sorted((p for pairs in options.values() for p in pairs),key=lambda p:(-p["edge"],p["in"]["id"],p["out"]["id"]))
    while len(chosen)<4:
        match=next((p for p in all_pairs if unused(p)),None)
        if match is None:
            raise ValueError("fewer than four supported same-position pairs")
        add(match)
    validate(chosen,bootstrap,cfg)
    return chosen,missing


def validate(pairs,bootstrap,cfg):
    actual={p["id"]:p for p in bootstrap["elements"]}
    seen=set()
    if len(pairs)!=4:
        raise ValueError("four pairs required")
    for pair in pairs:
        if pair["in"]["position"]!=pair["out"]["position"] or not available(actual[pair["in"]["id"]],cfg):
            raise ValueError("invalid recommendation")
        for row in (pair["in"],pair["out"]):
            p=actual[row["id"]]
            if row["id"] in seen or p["team"]!=row["team_id"] or p["now_cost"]/10!=row["price"] or POSITIONS[p["element_type"]]!=row["position"]:
                raise ValueError("shared snapshot consistency failure")
            seen.add(row["id"])


def morning_candidate(now,deadline,snapshot_id,policy,cfg):
    zone=ZoneInfo(policy["timezone"])
    local=now.astimezone(zone)
    day=local.date()
    start=datetime.combine(day,time.fromisoformat(policy["daytime_start"]),tzinfo=zone)
    target=datetime.combine(day,time.fromisoformat(cfg["morning_target_et"]),tzinfo=zone)
    end=datetime.combine(day,time.fromisoformat(cfg["morning_end_et"]),tzinfo=zone)
    ideal=min(target,deadline-timedelta(hours=cfg["weekly_POST_TIME"]))
    ready=max(start,ideal,now)
    expiry=min(end,deadline)
    note="morning opening adjusted deadline-offset target" if ideal<start else "daily morning target"
    if ready>=expiry:
        return None,"no safe morning slot"
    return Candidate("players_to_consider",day.isoformat(),ready,expiry,snapshot_id),note


def rationale(pair):
    a,b=pair["in"],pair["out"]
    return f"xPts {a['xpts']:.1f} vs {b['xpts']:.1f} · FDR {a['avg_fdr']:.1f} vs {b['avg_fdr']:.1f}"


def caption(pairs,event):
    picks=sorted(pairs,key=lambda p:-p["edge"])[:3]
    lines=[f"GW{event} green arrow watch — VORTEX picks"]
    for p in picks:
        a,b=p["in"],p["out"]
        lines.append(f"{a['name']} over {b['name']}: xPts {a['xpts']:.1f}/{b['xpts']:.1f}, FDR {a['avg_fdr']:.1f}/{b['avg_fdr']:.1f}")
    end="\nYour move? #FPL #FPLCommunity #FPLVORTEX"
    while len("\n".join(lines)+end)>280 and len(lines)>2:
        lines.pop()
    return "\n".join(lines)+end
