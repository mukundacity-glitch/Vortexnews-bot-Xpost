"""Observed transfer behaviour, not expert votes or future recommendations.

Reuses the MY-FPL-DATA top-100 sampling method, directly from official FPL.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path

import requests
from src.market_odds import _utc
from src.rendering.layout import font, fit_font, paste_contain
from src.rendering.brand import REPO_ROOT
from PIL import Image, ImageDraw

API = "https://fantasy.premierleague.com/api/"


def get(path, params=None):
    r = requests.get(API + path, params=params, timeout=(5, 20),
                     headers={"User-Agent": "FPLVortexBot/2.0", "Accept": "application/json"},
                     allow_redirects=False)
    if r.status_code != 200:
        raise ValueError("Official FPL request unavailable")
    return r.json()


def collect(bootstrap, now, *, fetch=get):
    locked = [e for e in bootstrap["events"] if e.get("released", True)
              and _utc(e["deadline_time"]) <= now]
    if not locked:
        raise ValueError("No revealed gameweek")
    gw = max(locked, key=lambda e: _utc(e["deadline_time"]))["id"]
    players = {p["id"]: p for p in bootstrap["elements"]}
    teams = {t["id"]: t["short_name"] for t in bootstrap["teams"]}
    def standings():
        entries = []
        for page in (1, 2):
            rows = fetch("leagues-classic/314/standings/", {"page_standings": page})["standings"]["results"]
            if len(rows) != 50:
                raise ValueError("Incomplete standings page")
            entries.extend(row["entry"] for row in rows)
        if len(set(entries)) != 100 or any(type(e) is not int or e <= 0 for e in entries):
            raise ValueError("Invalid top-100 cohort")
        return entries
    entries = standings()
    def read(entry):
        picks = fetch(f"entry/{entry}/event/{gw}/picks/")["picks"]
        if len(picks) != 15 or len({p["element"] for p in picks}) != 15 or any(p["element"] not in players for p in picks):
            raise ValueError("Incomplete official squad")
        transfers = fetch(f"entry/{entry}/transfers/")
        if not isinstance(transfers, list):
            raise ValueError("Incomplete transfer history")
        moves = [(t["element_in"], t["element_out"]) for t in transfers if t["event"] == gw]
        if any(a not in players or b not in players for a,b in moves):
            raise ValueError("Unmatched transfer identity")
        return {a for a,b in moves}, {b for a,b in moves}
    buys, sells = Counter(), Counter()
    with ThreadPoolExecutor(max_workers=3) as workers:
        for ins, outs in workers.map(read, entries):
            buys.update(ins)
            sells.update(outs)
    if entries != standings():
        raise ValueError("Standings changed during sampling; retry")
    latest = fetch("bootstrap-static/")
    if {p["id"]: (p["code"],p["team"]) for p in latest["elements"]} != {
        p["id"]: (p["code"],p["team"]) for p in bootstrap["elements"]
    } or max((e["id"] for e in latest["events"] if e.get("released", True) and _utc(e["deadline_time"]) <= datetime.now(timezone.utc)), default=0) != gw:
        raise ValueError("Official gameweek or identities changed during sampling")
    def ranking(counts):
        return [dict(name=players[pid]["web_name"], club=teams[players[pid]["team"]], managers=n)
                for pid,n in sorted(counts.items(), key=lambda item:(-item[1], item[0]))[:5]]
    return {"gameweek":gw,"sample":100,"collected_at":now.isoformat(),
            "source":"Official FPL API","bought":ranking(buys),"sold":ranking(sells),
            "mode":"observed_manager_behaviour","x_posts":0}


def render(report, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB",(1920,1080),"#f6f5fa")
    draw = ImageDraw.Draw(image)
    with Image.open(REPO_ROOT/"assets/branding/fpl_vortex_full.png") as logo:
        paste_contain(image,logo.convert("RGBA"),(35,22,340,130))
    title=f"GW{report['gameweek']} | TOP 100 MANAGER TRANSFERS"
    draw.text((370,78),title,font=fit_font(draw,title,1500,max_size=64,min_size=36),fill="#251642",anchor="lm")
    draw.text((45,165),"Current overall top 100 • revealed gameweek only • distinct managers",font=font(35,"bold"),fill="#51316f")
    for x,key,label,color in [(45,"bought","TRANSFERRED IN","#14744a"),(975,"sold","TRANSFERRED OUT","#a63c51")]:
        draw.rounded_rectangle((x,230,x+900,870),radius=24,fill="white")
        draw.rounded_rectangle((x,230,x+900,322),radius=24,fill=color)
        draw.text((x+35,276),label,font=font(43,"bold"),fill="white",anchor="lm")
        for i,row in enumerate(report[key]):
            y=365+i*92
            name=f"{row['name']} ({row['club']})"
            draw.text((x+30,y),name,font=fit_font(draw,name,710,max_size=39,min_size=26),fill="#251642",anchor="lm")
            draw.text((x+865,y),str(row["managers"]),font=font(42,"bold"),fill=color,anchor="rm")
            draw.line((x+30,y+38,x+870,y+38),fill="#e4dfeb",width=2)
        if not report[key]:
            draw.text((x+40,380),"No recorded transfers",font=font(36,"bold"),fill="#51316f")
    draw.text((45,916),"Official FPL API | Observed actions, not expert votes or upcoming transfer advice.",font=font(34,"bold"),fill="#51316f")
    draw.rectangle((0,978,1920,1080),fill="#371157")
    draw.text((960,1029),"FPL VORTEX   |   @FPLVORTEXM",font=font(40,"bold"),fill="white",anchor="mm")
    image.save(directory/"top100-transfers.png")
    caption=(f"GW{report['gameweek']} TOP 100 MANAGER TRANSFERS | Official FPL revealed actions. "
             "Current overall top 100; counts are distinct managers, not expert votes or future tips. "
             "#FPL #FPLCommunity #FPLVORTEX")
    (directory/"caption.txt").write_text(caption+"\n",encoding="utf-8")
    (directory/"source.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")


if __name__ == "__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",type=Path,required=True)
    args=parser.parse_args()
    now=datetime.now(timezone.utc)
    result=collect(get("bootstrap-static/"),now)
    if datetime.now(timezone.utc)-now > timedelta(minutes=20):
        raise ValueError("Sampling expired")
    render(result,args.output_dir)
