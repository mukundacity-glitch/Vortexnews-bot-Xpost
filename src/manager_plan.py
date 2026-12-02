"""Read-only authenticated FPL squad and conservative single-move planning.

The Day 3 notebook uses a richer model and user-entered bank/FT; this adapter
never treats those manual fields as verified. No transfers are submitted.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
from itertools import product
import json
import math
import os
from pathlib import Path

import requests
from PIL import Image, ImageDraw
from src.fpl_feed import fetch_analysis_snapshot
from src.market_odds import _utc
from src.rendering.brand import REPO_ROOT
from src.rendering.layout import font, fit_font, paste_contain
from tools.press_early_preview import select_event

BASE = "https://fantasy.premierleague.com/api/"
POSITIONS = {1:2, 2:5, 3:5, 4:3}


def get_private(path, cookie):
    # Only the two fixed same-origin GET routes; no redirects or cookie logging.
    try:
        r = requests.get(BASE + path, headers={"Cookie":cookie,"Accept":"application/json",
                         "User-Agent":"FPLVortexBot/2.0"}, timeout=(5,20), allow_redirects=False)
        if r.status_code != 200:
            raise ValueError("Session unavailable; refresh the FPL secret")
        return r.json()
    except requests.RequestException:
        raise ValueError("Authenticated FPL request failed") from None


def read_team(entry, cookie, *, fetch=get_private):
    if type(entry) is not int or entry <= 0 or not cookie or "\n" in cookie or "\r" in cookie:
        raise ValueError("Valid FPL_MANAGER_ID and FPL_SESSION_COOKIE required")
    profile = fetch("me/",cookie)
    if not isinstance(profile.get("player"),dict) or profile["player"].get("entry") != entry:
        raise ValueError("Session does not match configured FPL manager")
    return fetch(f"my-team/{entry}/",cookie)


def forecasts(snapshot,event,now,model_dir=None):
    players={p["id"]:p for p in snapshot["bootstrap"]["elements"]}
    def number(value):
        n=float(value)
        if not math.isfinite(n) or n<0:
            raise ValueError("Invalid forecast value")
        return n
    if model_dir is None:
        xp={}
        for pid,p in players.items():
            try: xp[pid]=number(p.get("ep_next"))
            except (ValueError,TypeError): pass
        return xp,"Official FPL ep_next"
    root=Path(model_dir)
    m=json.loads((root/"manifest.json").read_text())
    rows=json.loads((root/"player_gameweek_forecast.json").read_text())
    if (m["gameweek"]!=int(event["event_id"]) or _utc(m["deadline_time"])!=event["deadline"]
        or not timedelta(0)<=now-_utc(m["forecast_timestamp"])<=timedelta(minutes=45)
        or not m.get("is_pre_deadline") or not m.get("immutable_forecast_package")
        or not m.get("production_flags",{}).get("phase10_decision_release_ready")):
        raise ValueError("Vortex package is stale, mismatched or not release-approved")
    xp={}
    for r in rows:
        p=players.get(r["player_id"])
        if (not p or r["player_id"] in xp or r["gameweek"]!=m["gameweek"]
            or r["player_code"]!=p["code"] or r["team_id"]!=p["team"]):
            raise ValueError("Vortex player identity or gameweek mismatch")
        xp[p["id"]]=number(r["gameweek_expected_points"])
    if len(xp)<100:
        raise ValueError("Incomplete Vortex forecast")
    return xp,"Vortex Phase 12 model (approved snapshot)"


def best_xi(ids,players,xp):
    grouped={pos:sorted((i for i in ids if players[i]["element_type"]==pos),
                        key=lambda i:(-xp[i],i)) for pos in POSITIONS}
    best=None
    for d,m,f in product(range(3,6),range(2,6),range(1,4)):
        if d+m+f!=10:
            continue
        xi=grouped[1][:1]+grouped[2][:d]+grouped[3][:m]+grouped[4][:f]
        if len(xi)!=11:
            continue
        captain=max(xi,key=lambda i:(xp[i],-i))
        score=sum(xp[i] for i in xi)+xp[captain]
        if best is None or score>best[0]:
            best=(score,xi,captain)
    if best is None:
        raise ValueError("No legal starting eleven")
    return best


def verified_inputs(snapshot, team, now):
    event=select_event(snapshot["bootstrap"],now)
    if not event or not timedelta(0)<=now-_utc(snapshot["fetched_at"])<=timedelta(minutes=10):
        raise ValueError("No fresh upcoming FPL gameweek")
    players={p["id"]:p for p in snapshot["bootstrap"]["elements"]}
    picks=team["picks"]
    ids={p["element"] for p in picks}
    if (len(picks)!=15 or len(ids)!=15 or not ids<=players.keys() or
        sorted(p["position"] for p in picks)!=list(range(1,16)) or
        Counter(players[i]["element_type"] for i in ids)!=POSITIONS or
        max(Counter(players[i]["team"] for i in ids).values())>3):
        raise ValueError("Invalid authenticated squad")
    transfer=team["transfers"]
    if (any(type(transfer.get(k)) is not int or transfer[k]<0 for k in ("bank","limit","made"))
        or not isinstance(team.get("chips"),list) or not team["chips"]
        or any(c.get("status_for_entry") not in {"available","played","unavailable"} for c in team["chips"])):
        raise ValueError("Unknown transfer allowance or chip state; no standard move suggested")
    bank=transfer["bank"]
    free=max(0,transfer["limit"]-transfer["made"])
    if free>5:
        raise ValueError("Unknown transfer allowance")
    prices={p["element"]:p["selling_price"] for p in picks}
    if any(type(v) is not int or v<=0 for v in prices.values()):
        raise ValueError("Missing authenticated selling prices")
    return event, players, prices, bank, free


def build(snapshot,team,now,*,model_dir=None):
    event, players, prices, bank, free = verified_inputs(snapshot, team, now)
    gw=int(event["event_id"])
    ids=set(prices)
    xp,source=forecasts(snapshot,event,now,model_dir)
    if not ids<=xp.keys():
        raise ValueError("Forecast missing for current squad")
    clubs=Counter(players[i]["team"] for i in ids)
    baseline=best_xi(ids,players,xp)
    best=baseline
    action=None
    playing={f[k] for f in snapshot["fixtures"] if f.get("event")==gw and not f.get("finished")
             for k in ("team_h","team_a")}
    if not playing:
        raise ValueError("Upcoming fixture coverage missing")
    if free:
        for out in sorted(ids):
            old=players[out]
            for incoming,p in players.items():
                if (incoming in ids or incoming not in xp or p["element_type"]!=old["element_type"]
                    or p["team"] not in playing or p.get("status")!="a"
                    or p.get("chance_of_playing_next_round") not in (None,100)
                    or type(p.get("now_cost")) is not int or not 0<p["now_cost"]<=prices[out]+bank
                    or clubs[p["team"]]-(p["team"]==old["team"])>=3):
                    continue
                result=best_xi((ids-{out})|{incoming},players,xp)
                if result[0]>best[0]+1e-8:
                    best=result
                    action=(out,incoming,bank+prices[out]-p["now_cost"])
    # A tiny one-week forecast edge does not justify spending a free transfer.
    if action is None or best[0]-baseline[0]<0.5:
        action=None
        best=baseline
    return {"gameweek":gw,"generated_at":now.isoformat(),"deadline":event["deadline"].isoformat(),
            "forecast_source":source,"bank":bank,"free_transfers":free,
            "move":None if action is None else {"out":players[action[0]]["web_name"],
                "in":players[action[1]]["web_name"],"bank_after":action[2]},
            "xi":[players[i]["web_name"] for i in best[1]],"captain":players[best[2]]["web_name"],
            "estimated_points":round(best[0],2),"estimated_gain":round(best[0]-baseline[0],2),
            "method":"one-week, zero-hit, max-one-transfer baseline; not full Day 3 optimization",
            "x_posts":0,"transfers_submitted":0}


def render(plan,root):
    root=Path(root); root.mkdir(parents=True,exist_ok=True)
    image=Image.new("RGB",(1920,1080),"#f6f5fa")
    d=ImageDraw.Draw(image)
    with Image.open(REPO_ROOT/"assets/branding/fpl_vortex_full.png") as logo:
        paste_contain(image,logo.convert("RGBA"),(35,22,345,128))
    d.text((385,80),f"GW{plan['gameweek']} | MY GAMEWEEK PLAN",font=font(68,"bold"),fill="#30124b",anchor="lm")
    d.text((50,175),"AUTHENTICATED SQUAD • ONE-WEEK BASELINE • DRAFT",font=font(36,"bold"),fill="#51316f")
    d.rounded_rectangle((45,240,1215,895),radius=22,fill="#e5f4e9")
    d.text((80,288),"PROPOSED STARTING XI",font=font(42,"bold"),fill="#153d2a")
    for i,name in enumerate(plan["xi"]):
        x=85+(i//6)*570; y=365+(i%6)*82
        label=name+(" (C)" if name==plan["captain"] else "")
        d.text((x,y),label,font=fit_font(d,label,520,max_size=39,min_size=24),fill="#153d2a",anchor="lm")
    d.rounded_rectangle((1240,240,1875,895),radius=22,fill="white")
    d.text((1275,292),"TRANSFER PLAN",font=font(42,"bold"),fill="#30124b")
    move=plan["move"]
    if move:
        for y,label in [(375,"OUT: "+move["out"]),(465,"IN: "+move["in"])]:
            d.text((1275,y),label,font=fit_font(d,label,565,max_size=39,min_size=24),fill="#30124b")
        d.text((1275,570),f"Projected gain +{plan['estimated_gain']:.2f}",font=font(36,"bold"),fill="#14744a")
    else:
        d.text((1275,400),"ROLL / NO MOVE",font=font(44,"bold"),fill="#14744a")
    d.text((1275,680),f"Free transfers: {plan['free_transfers']}",font=font(37,"bold"),fill="#30124b")
    d.text((1275,755),f"Current bank: £{plan['bank']/10:.1f}m",font=font(37,"bold"),fill="#30124b")
    d.text((50,925),plan["forecast_source"]+" | Estimates, not guaranteed points. No transfers submitted.",font=font(31,"bold"),fill="#51316f")
    d.rectangle((0,984,1920,1080),fill="#371157")
    d.text((960,1032),"FPL VORTEX   |   @FPLVORTEXM",font=font(40,"bold"),fill="white",anchor="mm")
    image.save(root/"gameweek-plan.png")
    action="Roll / no move" if not move else f"{move['out']} → {move['in']}"
    caption=f"GW{plan['gameweek']} MY GAMEWEEK PLAN | {action}. Captain: {plan['captain']}. One-week forecast baseline; no hits. #FPL #FPLCommunity #FPLVORTEX"
    (root/"caption.txt").write_text(caption+"\n",encoding="utf-8")
    (root/"plan.json").write_text(json.dumps(plan,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    import argparse
    from tempfile import TemporaryDirectory
    parser=argparse.ArgumentParser(description=__doc__)
    destination=parser.add_mutually_exclusive_group(required=True)
    destination.add_argument("--output-dir",type=Path)
    destination.add_argument("--verify-only",action="store_true")
    source=parser.add_mutually_exclusive_group()
    source.add_argument("--model-dir",type=Path)
    source.add_argument("--day3-package",type=Path)
    args=parser.parse_args()
    entry=int(os.environ["FPL_MANAGER_ID"])
    cookie=os.environ.get("FPL_SESSION_COOKIE","")
    snapshot=fetch_analysis_snapshot()
    team=read_team(entry,cookie)
    now=datetime.now(timezone.utc)
    if args.day3_package:
        from src.day3_manager_plan import build_day3
        plan=build_day3(snapshot,team,now,json.loads(args.day3_package.read_text(encoding="utf-8")))
    else:
        plan=build(snapshot,team,now,model_dir=args.model_dir)
    # Confirm the session still sees the identical relevant team and budget.
    refreshed=read_team(entry,cookie)
    if any(team[k]!=refreshed[k] for k in ("picks","transfers","chips")) or datetime.now(timezone.utc)>=_utc(plan["deadline"]):
        raise ValueError("Authenticated team or deadline changed; retry")
    if args.day3_package:
        if args.output_dir:
            args.output_dir.mkdir(parents=True, exist_ok=True)
            (args.output_dir / "day3-plan.json").write_text(json.dumps(plan,indent=2)+"\n",encoding="utf-8")
    elif args.verify_only:
        with TemporaryDirectory() as directory:
            render(plan,directory)
    else:
        render(plan,args.output_dir)
    print("Read-only plan verified. No transfers or X posts submitted.")
