"""Render an unapproved chip-strategy preview from the verified canonical edition."""
from __future__ import annotations
import argparse, hashlib, json, math, re
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageChops
import fpl_calendar as cal
from caption_policy import validate_caption
from post_drafts import select_players, image_for
from schedule_policy import candidate_windows, resolve_conflicts
ROOT=Path(__file__).resolve().parent
NAMES={"bench_boost":"BENCH BOOST","triple_captain":"TRIPLE CAPTAIN",
       "wildcard":"WILDCARD","free_hit":"FREE HIT"}


def content_from_chip_export(gw, calendar, export):
    """Do not turn gross/unconstrained chip estimates into net gains."""
    data=export["data"]
    if data.get("status")!="ready" or data.get("start_gameweek")!=gw:
        raise ValueError("Chip timing is not ready for this gameweek")
    if data.get("rules")!="two_half_pools_one_chip_per_gameweek":
        raise ValueError("Unknown canonical chip rules; verify official rules")
    boundary=data.get("first_half_end")
    season_gws=[r["gw"] for r in calendar["gameweeks"]]
    if type(boundary) is not int or boundary not in season_gws or gw not in season_gws:
        raise ValueError("Chip pool boundary does not match official calendar")
    half=1 if gw<=boundary else 2
    expiry=boundary if half==1 else max(season_gws)
    current=[w for w in data["windows"] if w.get("half")==half]
    if len(current)!=4 or {w["chip"] for w in current}!=set(NAMES):
        raise ValueError("Incomplete or duplicate chip pool")
    if any(w.get("expires_after")!=expiry for w in current):
        raise ValueError("Chip expiry mismatch")
    cards=[]
    for name in NAMES:
        w=next(w for w in current if w["chip"]==name)
        target=w.get("recommended_gameweek");gain=w.get("expected_gain")
        valid=(w.get("status")=="ready" and w.get("available") is True
               and type(target) is int and target in season_gws and gw<=target<=expiry
               and target in w.get("remaining_gameweeks",[])
               and type(gain) in (int,float) and math.isfinite(gain))
        if name in {"wildcard","free_hit"}:
            # Canonical current version has unconstrained gross fallback paths.
            # A verified receipt alone does not establish a valid net comparison.
            subtitle="Needs a legal squad / net-gain comparison"
            value="NOT RANKED";target=None;gain=None
        elif valid:
            subtitle=f"Reference-squad opportunity: GW{target}"
            value=f"{gain:.1f} xPts"
            if name=="bench_boost": subtitle+=" • gross bench return"
            else: subtitle+=" • extra captain return"
        else:
            subtitle="No verified remaining target";value="UNAVAILABLE";target=None;gain=None
        cards.append({"chip":name,"heading":NAMES[name],"target":target,"value":value,"subtitle":subtitle})
    horizon=[x for x in season_gws if x>=gw][:5]
    outlook=[]
    for week in horizon:
        targets=[NAMES[x["chip"]] for x in cards if x["target"]==week]
        note=" / ".join(targets) if targets else "No supported chip target"
        if len(targets)>1:note+=" • choose one"
        outlook.append((week,note))
    if half==1:
        heading=f"FIRST-HALF POOL • EXPIRES GW{expiry}"
        if gw==expiry: heading="USE OR LOSE UNUSED FIRST-HALF CHIPS"
        pool_sentence="First-half chip expiry matters."
    else:
        heading=f"SECOND-HALF POOL • EXPIRES GW{expiry}"
        pool_sentence="Second-half chips are available."
    return {"gw":gw,"half":half,"expiry":expiry,"pool_heading":heading,"pool_sentence":pool_sentence,
            "horizon":horizon,"cards":cards,"outlook":outlook}


def caption_for(content, inputs):
    gw=content["gw"];pattern=(ROOT/"templates/chip_strategy/caption.md").read_text().strip()
    caption=inputs.get("caption_override") or pattern.format(gw=gw,pool_sentence=content["pool_sentence"])
    # Fail closed rather than pad or claim uniqueness against missing history.
    validate_caption(caption)
    if re.search(r"https?://|www\.",caption,re.I) or not caption.endswith(f"#FPL #FantasyPremierLeague #GW{gw}"):
        raise ValueError("Caption policy failed")
    if sum(ord(ch)>0x1F000 for ch in caption)>2: raise ValueError("Too many emojis")
    history=inputs.get("last_30_captions")
    if not isinstance(history,list) or not all(isinstance(x,str) for x in history) or not inputs.get("history_verified"):
        raise ValueError("Verified last-30 post history required")
    if any(SequenceMatcher(None,caption.lower(),x.lower()).ratio()>=0.85 for x in history[-30:]):
        raise ValueError("Caption is too similar to an earlier post; supply a fresh caption")
    return caption


def render(content, gw, cap, receipt, window, caption):
    template=ROOT/"templates/chip_strategy";layout=json.loads((template/"layout.json").read_text())
    base=(template/layout["base"]).resolve();raw=base.read_bytes()
    im=Image.open(base).convert("RGB");original=im.copy();d=ImageDraw.Draw(im)
    if list(im.size)!=layout["size"]:raise ValueError("Wrong base size")
    zones=layout["zones"];palette=layout["palette"];bounds=[]; panel=layout["safe_panel"]
    for z in zones.values():
        r=(z["x"],z["y"],z["x"]+z["w"],z["y"]+z["h"])
        if not(panel[0]<=r[0]<r[2]<=panel[0]+panel[2] and panel[1]<=r[1]<r[3]<=panel[1]+panel[3]):
            raise ValueError("Zone outside safe panel")
        if any(r[0]<b[2] and b[0]<r[2] and r[1]<b[3] and b[1]<r[3] for b in bounds):
            raise ValueError("Overlapping zones")
        bounds.append(r)
    def fit(t,x,y,w,h,size,color=None,bold=True):
        for fs in range(size,23,-1):
            ft=ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans"+("-Bold" if bold else "")+".ttf",fs)
            b=d.textbbox((0,0),t,font=ft)
            if b[2]-b[0]<=w and b[3]-b[1]<=h:
                d.text((x-b[0],y-b[1]),t,font=ft,fill=color or palette["navy"]);return
        raise ValueError("Text overflow: "+t)
    def zone(name,t,color=None):
        z=zones[name];fit(t,z["x"],z["y"],z["w"],z["h"],z["font_size"],color)
    def card(name,fill=None):
        z=zones[name];x,y,w,h=[z[k] for k in ("x","y","w","h")]
        d.rounded_rectangle((x,y,x+w-1,y+h-1),radius=22,fill=fill or palette["card"],outline=palette["outline"],width=2)
        return x,y,w,h
    cfg=cal.read_config(ROOT);label=f"{cfg['label_order']['chip_strategy']}/{cfg['label_total'] or 'xx'}"
    zone("title","FPL CHIP STRATEGY");zone("label",label,palette["accent"])
    last=content["horizon"][-1];zone("subtitle",f"GW{gw['gw']}–{last} • FPL deadline: "+cal.utc(gw["fpl_deadline_utc"]).astimezone(cal.ZoneInfo(cfg["timezone"])).strftime("%b %d, %I:%M %p %Z"))
    x,y,w,h=card("pool",palette["alert"] if content["half"]==1 and content["gw"]==content["expiry"] else None)
    fit(content["pool_heading"],x+25,y+15,w-50,45,42,palette["accent"])
    fit("One chip per GW • Use only if still available • Free Hit not consecutive",x+25,y+67,w-50,32,29,bold=False)
    for i,row in enumerate(content["cards"],1):
        x,y,w,h=card("chip"+str(i))
        fit(row["heading"],x+24,y+12,w-400,44,37)
        fit(row["value"],x+w-350,y+12,326,44,34,palette["accent"])
        fit(row["subtitle"],x+24,y+59,w-48,35,29,bold=False)
    x,y,w,h=card("outlook")
    fit("FIVE-GAMEWEEK OUTLOOK • CONDITIONAL TARGETS",x+24,y+12,w-48,42,35,palette["accent"])
    for i,(week,note) in enumerate(content["outlook"]):
        fit(f"GW{week}  •  {note}",x+26,y+59+34*i,w-52,32,29,bold=False)
    x,y,w,h=card("captains")
    fit("ARMBAND CHECK • CANONICAL xPTS",x+24,y+12,w-48,40,34,palette["accent"])
    images=[]
    for i,r in enumerate(cap[:2]):
        bx=x+24+i*(w//2);bw=w//2-36
        photo=image_for("players",r,cfg["use_player_images"])
        badge=image_for("teams",r,cfg["use_player_images"])
        def paste(asset,px,py,aw,ah):
            if asset:
                asset.thumbnail((aw,ah),Image.Resampling.LANCZOS)
                im.paste(asset,(px+(aw-asset.width)//2,py+(ah-asset.height)//2),asset)
        paste(photo,bx,y+55,120,120);paste(badge,bx+bw-68,y+60,62,62)
        lead=bx+130 if photo else bx
        fit(r["name"],lead,y+63,bx+bw-75-lead,45,39)
        fit(f"{r['xpts']:.2f} xPts",lead,y+112,bx+bw-lead,38,33,palette["accent"])
        fit(", ".join(r["fixtures"]),lead,y+154,bx+bw-lead,36,28,bold=False)
        images.append({"id":r["id"],"photo":photo is not None,"badge":badge is not None})
    zone("footer","MY-FPL-DATA • Reference estimates, not personalized or net chip gains")
    mask=Image.new("L",im.size);md=ImageDraw.Draw(mask)
    for r in bounds:md.rectangle((r[0],r[1],r[2]-1,r[3]-1),fill=255)
    if ImageChops.multiply(ImageChops.difference(im,original),Image.merge("RGB",[ImageChops.invert(mask)]*3)).getbbox():
        raise ValueError("Changed pixels outside overlay zones")
    if base.read_bytes()!=raw:raise ValueError("Base image modified")
    out=ROOT/"out"/f"gw{gw['gw']}_chip_strategy.png";out.parent.mkdir(exist_ok=True)
    im.save(out)
    meta={**window,"caption":caption,"caption_characters":len(caption),"label":label,
          "forecast_sha256":receipt["forecast_sha256"],"source_run":receipt["run_id"],
          "base_sha256":hashlib.sha256(raw).hexdigest(),"images":images,
          "approved_for_publishing":False,"preview_only":True}
    out.with_suffix(".json").write_text(json.dumps(meta,indent=2));return out,meta


def main():
    p=argparse.ArgumentParser();p.add_argument("--edition",type=Path,required=True);p.add_argument("--consumer",type=Path,required=True);p.add_argument("--inputs",type=Path,required=True);a=p.parse_args()
    now=datetime.now(cal.UTC);calendar,_=cal.refresh(ROOT,if_due=True)
    b=json.loads((ROOT/"data/raw/bootstrap-static.json").read_text())
    gw,cap,_,receipt=select_players(calendar,b,a.edition,a.consumer,now)
    previous=[r for r in calendar["gameweeks"] if cal.utc(r["fpl_deadline_utc"])<cal.utc(gw["fpl_deadline_utc"])]
    if previous and not max(previous,key=lambda r:r["fpl_deadline_utc"])["finished"]:
        raise ValueError("Previous gameweek not complete")
    log=ROOT/"data/posts.log";records=[json.loads(line) for line in log.read_text().splitlines() if line.strip()]
    candidates=candidate_windows(calendar,now,days=4,posts=records,peak_hour=cal.read_config()["chip_strategy_peak_hour"])
    report=resolve_conflicts(candidates,timezone=calendar["timezone"],now=now)
    if report["blocked"]:raise ValueError("Conflict report blocked")
    matches=[w for w in report["proposed"] if w["gw"]==gw["gw"] and w["window"]=="chip_strategy"]
    if len(matches)!=1:raise ValueError("No eligible chip strategy slot or already posted")
    data=json.loads((a.edition/"metrics/chip_timing.json").read_text())
    content=content_from_chip_export(gw["gw"],calendar,data)
    inputs=json.loads(a.inputs.read_text());caption=caption_for(content,inputs)
    _,meta=render(content,gw,cap,receipt,matches[0],caption)
    print(json.dumps({"draft":meta,"conflict_report":report},indent=2))

if __name__=="__main__":main()
