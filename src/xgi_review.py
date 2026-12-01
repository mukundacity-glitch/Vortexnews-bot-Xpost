"""Post-gameweek season-to-date xGI versus actual FPL goal involvement."""
import math
from datetime import datetime,timedelta,time
from zoneinfo import ZoneInfo
from src.market_odds import _utc as parse_time


def completed_event(bootstrap,fixtures):
    events=sorted(bootstrap["events"],key=lambda e:parse_time(e["deadline_time"]))
    eligible=[]
    for event in events:
        fs=[f for f in fixtures if f.get("event")==event["id"]]
        if event.get("finished") is True and fs and all(f.get("finished") is True for f in fs):
            eligible.append(event)
    if not eligible:
        return None
    latest=eligible[-1]
    cutoff=parse_time(latest["deadline_time"])
    later={e["id"] for e in events if parse_time(e["deadline_time"])>cutoff}
    # Bootstrap contains season totals, not a historical snapshot. Do not
    # label them as a completed GW if a subsequent match has started.
    if any(f.get("event") in later and (f.get("started") or f.get("finished") or f.get("finished_provisional") or (f.get("minutes") or 0)>0)
           for f in fixtures):
        return None
    return latest


def build(bootstrap,event,cfg):
    teams={t["id"]:t for t in bootstrap["teams"]}
    rows=[]
    for p in bootstrap["elements"]:
        try:
            xgi=float(p["expected_goal_involvements"])
            goals=p["goals_scored"]; assists=p["assists"]
            if not math.isfinite(xgi) or xgi<0 or type(goals) is not int or type(assists) is not int or min(goals,assists)<0:
                raise ValueError("invalid goal data")
            if p["minutes"]<=0:
                continue
            rows.append({"id":p["id"],"name":p["web_name"],"team":teams[p["team"]]["short_name"],
                         "xgi":xgi,"gi":goals+assists,"delta":goals+assists-xgi})
        except (KeyError,TypeError,ValueError) as exc:
            raise ValueError("incomplete official player statistics") from exc
    n=int(cfg["top_n"])
    if not 1<=n<=20 or len(rows)<n:
        raise ValueError("insufficient validated players")
    rows.sort(key=lambda r:(-r["xgi"],-r["gi"],r["id"]))
    return {"event":event["id"],"rows":rows[:n]}


def caption(data):
    rows=data["rows"]
    over=max(rows,key=lambda r:r["delta"])
    under=min(rows,key=lambda r:r["delta"])
    return (f"GW{data['event']} REVIEW | xGI vs actual goal involvement\n"
            f"Biggest positive gap: {over['name']} {over['delta']:+.2f}.\n"
            f"Lowest gap: {under['name']} {under['delta']:+.2f}.\n"
            "Season totals; gaps are not predictions. Who is on your watchlist?\n"
            "#FPL #FPLCommunity #FPLVORTEX")
