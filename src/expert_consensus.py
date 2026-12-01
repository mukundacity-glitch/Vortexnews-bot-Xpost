"""Weekly expert consensus: validated, permission-gated complete feed only."""
from datetime import timedelta
from src.central_scheduler import Candidate
from src.press_schedule import parse_time

ACTIONS=("buy","sell","hold","avoid")
POSITIONS={1:"GKP",2:"DEF",3:"MID",4:"FWD"}


def validate_feed(payload,bootstrap,event,now,cfg):
    if not isinstance(payload,dict) or payload.get("complete") is not True:
        raise ValueError("complete expert counts required")
    if payload.get("gameweek")!=event["id"] or parse_time(payload["deadline_time"])!=parse_time(event["deadline_time"]):
        raise ValueError("expert feed deadline or gameweek mismatch")
    stamp=parse_time(payload["updated_at"])
    if not now-timedelta(hours=cfg["max_age_hours"])<=stamp<=now+timedelta(minutes=5):
        raise ValueError("expert feed stale or future")
    experts=payload["expert_count"]
    if type(experts) is not int or experts<cfg["minimum_experts"]:
        raise ValueError("insufficient expert sample")
    actual={p["id"]:p for p in bootstrap["elements"]}
    teams={t["id"]:t for t in bootstrap["teams"]}
    result=[]; seen=set()
    for item in payload["rows"]:
        pid=item["player_id"]
        if type(pid) is not int or pid in seen or pid not in actual:
            raise ValueError("unknown or duplicate player")
        seen.add(pid)
        p=actual[pid]
        if item["team_id"]!=p["team"] or item["position"]!=POSITIONS[p["element_type"]]:
            raise ValueError("identity mismatch")
        counts={}
        for key in ACTIONS:
            n=item.get(key)
            if type(n) is not int or not 0<=n<=experts:
                raise ValueError("missing or invalid expert count")
            counts[key]=n
        # Counts are separate, not a partition of unique experts.
        if not any(counts.values()):
            continue
        net=int(p["transfers_in_event"])-int(p["transfers_out_event"])
        result.append(dict(player_id=pid,name=p["web_name"],team=teams[p["team"]]["name"],
            short_name=teams[p["team"]]["short_name"],position=POSITIONS[p["element_type"]],
            price=p["now_cost"]/10,net=net,**counts))
    if not result:
        raise ValueError("no verified expert rows")
    # Prioritize most discussed; do not sum counts as unique people.
    result.sort(key=lambda r:(-sum(r[k] for k in ACTIONS),-abs(r["net"]),r["player_id"]))
    return {"event":event["id"],"expert_count":experts,"updated_at":stamp.isoformat(),
            "rows":result[:cfg["maximum_rows"]],"source":cfg["source_name"],
            "source_url":cfg["source_page"],"attribution_required":cfg["attribution_required"]}


def weekly_candidate(bootstrap,event,windows,press_plan,state,now,snapshot_id,policy,cfg):
    first=next((w for w in windows if w["event_id"]==event["id"] and w["reference_type"]=="fpl_deadline"),None)
    if first is None:
        return None
    press=next((p for p in press_plan if p["window_id"]==first["window_id"] and p.get("scheduled_at")),None)
    if press is None:
        return None
    if any(r.get("post_type")=="press_conference" and r.get("event_id")==event["id"]
           and r.get("reference_type")=="fpl_deadline" for r in state.get("receipts",[])):
        return None
    gap=timedelta(minutes=max(cfg["lead_minutes"],policy["minimum_gap_minutes"]))
    target=parse_time(press["scheduled_at"])-gap
    cutoff=parse_time(press["scheduled_at"])-timedelta(minutes=policy["minimum_gap_minutes"])
    # A bounded retry window accommodates polling delays without moving after press.
    if now>cutoff:
        return None
    season=min(parse_time(e["deadline_time"]) for e in bootstrap["events"]).date().isoformat()
    return Candidate("expert_consensus",f"{season}:event:{event['id']}",target,
                     cutoff+timedelta(seconds=1),snapshot_id)


def caption(data):
    rows=data["rows"]
    buy=max(rows,key=lambda p:p["buy"])
    sell=max(rows,key=lambda p:p["sell"])
    lines=[f"GW{data['event']} EXPERT CONSENSUS — {data['expert_count']} EXPERTS."]
    if buy["buy"]:
        lines.append(f"BUY: {buy['name']} ({buy['buy']} CALLS).")
    if sell["sell"]:
        lines.append(f"SELL: {sell['name']} ({sell['sell']} CALLS).")
    lines.append("FIRM + CONDITIONAL CALLS. YOUR MOVE?")
    if data["attribution_required"]:
        lines.append(f"Source: {data['source']} {data['source_url']}")
    lines.append("#FPL #FPLCommunity #FPLVORTEX")
    return "\n".join(lines)
