"""Render unapproved X previews from one verified MY-FPL-DATA edition.

This module never schedules or publishes. Use fpl_calendar for every time.
"""
from pathlib import Path
from datetime import datetime, timezone
import argparse, hashlib, io, json, math, re, sys
from urllib.request import Request, urlopen
from PIL import Image, ImageDraw, ImageFont, ImageChops
import fpl_calendar as cal
from caption_policy import validate_caption

ROOT = Path(__file__).resolve().parent
PALETTE = {"navy":"#102644","blue":"#056CB4","gold":"#A36C00","muted":"#354963"}
def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))

def select_players(calendar, bootstrap, edition, consumer, now=None):
    now=now or datetime.now(timezone.utc)
    gw=cal.next_deadline(calendar, now)
    if not gw: raise ValueError("No next fantasy deadline")
    year=cal.utc(calendar["gameweeks"][0]["fpl_deadline_utc"]).year
    season=f"{year}-{(year+1)%100:02d}"
    # Call the canonical consumer's verifier and manifest checker, not another math model.
    sys.path.insert(0,str(consumer))
    try:
        from current import validate, verify_metrics
        receipt=validate(edition,now=now,season=season,allow_retain=False)
        verify_metrics(edition,receipt)
    finally:
        sys.path.pop(0)
    if (receipt["start_gameweek"]!=gw["gw"] or cal.utc(receipt["target_deadline"])!=cal.utc(gw["fpl_deadline_utc"])
        or not receipt["freshness"]["current"]):
        raise ValueError("Forecast is stale or for a different FPL deadline")
    teams={t["id"]:t for t in bootstrap["teams"]}
    byname={t["name"]:t["short_name"] for t in teams.values()}
    fixtures={}
    for m in gw["matches"]:
        fixtures.setdefault(m["home"],[]).append(byname[m["away"]]+" (H)")
        fixtures.setdefault(m["away"],[]).append(byname[m["home"]]+" (A)")
    players={p["id"]:p for p in bootstrap["elements"]}
    def metric(name):
        rows=read_json(edition/"metrics"/(name+".json"))["rows"]
        result={}
        for r in rows:
            if r["gameweek"]!=gw["gw"]: continue
            if r["player_id"] in result: raise ValueError("Duplicate canonical player prediction")
            if r["coverage"]=="complete" and type(r["value"]) in (int,float) and math.isfinite(r["value"]):
                result[r["player_id"]]=r["value"]
        return result
    points,mins=metric("xpts"),metric("xmins")
    ranked=[]
    for pid,xpts in sorted(points.items(),key=lambda i:(-i[1],i[0])):
        p=players.get(pid)
        if not p or p["status"]!="a" or pid not in mins: continue
        team=teams.get(p["team"])
        if not team or team["name"] not in fixtures: continue
        try: own,price=float(p["selected_by_percent"]),p["now_cost"]/10
        except (TypeError,ValueError,KeyError): continue
        if not (0<=own<=100 and price>0): continue
        ranked.append(dict(id=pid,name=p["web_name"],club=team["short_name"],price=price,
            ownership=own,fixtures=fixtures[team["name"]],xpts=xpts,xmins=mins[pid],
            photo=p.get("photo"),team_code=team.get("code")))
    cap=ranked[:3]; diff=[r for r in ranked if r["ownership"]<10][:3]
    if len(cap)!=3 or len(diff)!=3: raise ValueError("Incomplete verified player coverage")
    return gw,cap,diff,receipt

def image_for(kind, row, enabled=True):
    if not enabled: return None
    if kind=="players":
        match=re.fullmatch(r"(\d+)\.jpg",str(row.get("photo","")),re.I)
        if not match: return None
        code=match[1]
        url=f"https://resources.premierleague.com/premierleague/photos/players/250x250/p{code}.png"
    elif kind=="teams":
        code=str(row.get("team_code",""))
        if not re.fullmatch(r"\d+",code): return None
        url=f"https://resources.premierleague.com/premierleague/badges/t{code}.png"
    else: raise ValueError("Unknown image kind")
    path=ROOT/"data/images"/kind/(code+".png")
    def decode(raw):
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            if image.format!="PNG" or image.width<10 or image.height<10: raise ValueError("Not a valid PNG")
            return image.convert("RGBA")
    try:
        if path.exists():
            try: return decode(path.read_bytes())
            except (ValueError,OSError): path.unlink()
        with urlopen(Request(url,headers={"User-Agent":"FPL-Vortex-Xpost/1"}),timeout=8) as response:
            if response.status!=200: return None
            raw=response.read(4*1024*1024+1)
            if len(raw)>4*1024*1024: return None
        image=decode(raw)
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(raw)
        return image
    except (ValueError,OSError,Image.DecompressionBombError): return None

def caption_for(kind,gw,rows,inputs,template,past):
    if inputs.get("caption_override"):
        value=inputs["caption_override"]
    else:
        pattern=(template/"caption.md").read_text().strip()
        take=inputs.get("bold_take","The model sees upside beyond the template.")
        time_phrase="The deadline is approaching." if past else "The deadline is 24 hours away."
        if kind=="t24":
            formats=[
                lambda r,i:f"{chr(65+i)}) {r['name']} {r['xpts']:.2f} xPts",
                lambda r,i:f"{chr(65+i)}) {r['name']} {r['xpts']:.2f} xPts ({', '.join(r['fixtures'])})",
                lambda r,i:f"{chr(65+i)}) {r['name']} ({r['xpts']:.2f} xPts; £{r['price']:.1f}m)",
            ]
            prompts=[
                "Vote A, B or C and explain which factor drives your captaincy decision: expected minutes, the fixture or attacking threat.",
                "Three forecast-backed options, but one armband. Which would you trust with double points? Vote A, B or C and tell us why.",
                "All three have a case on the model. Are you backing the highest projection, chasing upside or protecting rank? Vote A, B or C.",
                "No captaincy is guaranteed. Which option best fits your strategy? Vote A, B or C and tell us the number or fixture that tipped it.",
                "The model gives us a shortlist, not a certainty. Are you trusting expected points or taking a different approach? Vote A, B or C.",
            ]
        else:
            formats=[
                lambda r,i:f"{r['name']} ({r['ownership']:.1f}% owned, {r['xpts']:.2f} xPts)",
                lambda r,i:f"{r['name']} {r['ownership']:.1f}% | {r['xpts']:.2f} xPts",
                lambda r,i:f"{r['name']} ({r['ownership']:.1f}%) {r['xpts']:.2f} xPts",
            ]
            prompts=[
                "Ownership is low, but value is in the forecast. Which one improves your starting XI?",
                "Low ownership alone is not a reason to buy. Which of these players improves your starting XI?",
                "Three options below 10% ownership. Would you buy one with your next free transfer, or keep your current squad and roll?",
                "Low ownership is not enough on its own: compare the expected points with the player you would sell. Which move is worth it?",
                "The projections identify value, not guaranteed returns. Are you backing one of these differentials or saving your transfer?",
                "Don't buy a differential just because he is unpopular. Who improves your starting XI enough to justify a free transfer?",
                "Which of the three has the best balance of expected points, cost and fixture? Tell us who you would bring into your squad.",
            ]
        if inputs.get("reply_instruction"): prompts.insert(0,inputs["reply_instruction"])
        candidates=[]
        for fmt in formats:
            opts=" · ".join(fmt(r,i) for i,r in enumerate(rows))
            for question in prompts:
                draft=pattern.format(gw=gw,take=take,time_phrase=time_phrase,options_line=opts,reply_instruction=question)
                try: validate_caption(draft)
                except ValueError: continue
                candidates.append(draft)
        if not candidates: raise ValueError("No compliant caption; provide substantive 270–280 character copy")
        value=candidates[(gw+sum(r["id"] for r in rows)) % len(candidates)]
    validate_caption(value)
    if re.search(r"https?://|www\.",value,re.I) or sum(ord(c)>0x1F000 for c in value)>2:
        raise ValueError("Post requires no links and at most two emojis")
    return value

def draw_post(kind,gw,rows,inputs,window,caption,receipt,preview_only):
    name="t24_captain_poll" if kind=="t24" else "t48_differentials"
    template=ROOT/"templates"/name
    layout=read_json(template/"layout.json")
    base=(template/layout["base"]).resolve()
    original=base.read_bytes()
    with Image.open(base) as image: start=image.convert("RGB")
    if list(start.size)!=layout["size"]: raise ValueError("Template size mismatch")
    im=start.copy(); d=ImageDraw.Draw(im); bounds=[]; placed=[]; image_status=[]
    zones=layout["zones"]; p=layout["safe_panel"]
    for z in zones.values():
        r=(z["x"],z["y"],z["x"]+z["w"],z["y"]+z["h"])
        if not(p[0]<=r[0]<r[2]<=p[0]+p[2] and p[1]<=r[1]<r[3]<=p[1]+p[3]):raise ValueError("Zone outside template panel")
        if any(r[0]<s[2] and s[0]<r[2] and r[1]<s[3] and s[1]<r[3] for s in bounds):raise ValueError("Overlapping zones")
        bounds.append(r)
    def font(size,bold=True):
        candidates=[Path("/usr/share/fonts/truetype/artifacts/inter")/("Inter_700Bold.ttf" if bold else "Inter_400Regular.ttf"),Path("/usr/share/fonts/truetype/dejavu")/("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")]
        return ImageFont.truetype(str(next(p for p in candidates if p.exists())),size)
    def text(s,x,y,w,h,size,fill="navy",bold=True):
        for fs in range(size,19,-1):
            ft=font(fs,bold); b=d.textbbox((0,0),s,font=ft)
            if b[2]-b[0]<=w and b[3]-b[1]<=h:
                d.text((x-b[0],y-b[1]),s,font=ft,fill=PALETTE.get(fill,fill))
                placed.append((x,y,x+b[2]-b[0],y+b[3]-b[1]));return
        raise ValueError("Text will not fit: "+s)
    def zone(key,s,fill="navy"):
        z=zones[key];text(s,z["x"],z["y"],z["w"],z["h"],z["font_size"],fill)
    def fit_image(image,x,y,w,h):
        image.thumbnail((w,h),Image.Resampling.LANCZOS)
        im.paste(image,(x+(w-image.width)//2,y+(h-image.height)//2),image)
    zone("title",f"GW{gw['gw']} "+("CAPTAIN POLL" if kind=="t24" else "DIFFERENTIALS"))
    deadline=cal.utc(gw["fpl_deadline_utc"]).astimezone(cal.timezone_from_config(ROOT))
    zone("deadline","FPL DEADLINE  •  "+deadline.strftime("%a %b %d, %I:%M %p %Z"),"blue")
    if kind=="t48":
        z=zones["take"];x,y,w,h=(z[k] for k in ("x","y","w","h"))
        d.rounded_rectangle((x,y,x+w-1,y+h-1),radius=24,fill="#E4F2FC",outline="#B9D7EB",width=3)
        text("BOLD TAKE",x+28,y+21,w-56,38,30,"gold")
        text(inputs.get("bold_take","The model sees upside beyond the template."),x+28,y+76,w-56,h-95,50)
    enabled=cal.read_config(ROOT)["use_player_images"]
    for i,row in enumerate(rows):
        z=zones[("option"+chr(65+i)) if kind=="t24" else ("row"+str(i+1))];x,y,w,h=(z[k] for k in ("x","y","w","h"))
        d.rounded_rectangle((x,y,x+w-1,y+h-1),radius=22,fill="white",outline="#CCD9E9",width=2)
        d.rounded_rectangle((x+24,y+25,x+100,y+100),radius=16,fill=PALETTE["navy"])
        text(chr(65+i) if kind=="t24" else f"{i+1:02}",x+43,y+43,42,45,32,"white")
        photo=image_for("players",row,enabled) if kind=="t24" else None
        badge=image_for("teams",row,enabled) if kind=="t24" else None
        lead=x+126
        if photo is not None:
            slot=z["photo"];fit_image(photo,slot["x"],slot["y"],slot["w"],slot["h"]);lead=x+320
        # No empty placeholder: text expands left when image absent.
        right=x+w-34
        if badge is not None: fit_image(badge,right-100,y+20,94,94)
        badge_space=110 if badge is not None else 0
        text(row["name"]+"  •  "+row["club"],lead,y+26,right-lead-badge_space-240,60,46)
        text(f"{row['xpts']:.2f} xPts",right-badge_space-225,y+29,225,52,40,"blue")
        text(f"£{row['price']:.1f}m  |  {row['ownership']:.1f}% owned  |  "+", ".join(row["fixtures"]),lead,y+94,right-lead,43,35,"gold")
        detail=(f"Expected minutes: {row['xmins']:.0f}" if kind=="t24" else inputs.get("reasons",{}).get(str(row["id"]),f"{row['xpts']:.2f} projected points; {row['xmins']:.0f} projected minutes."))
        text(detail,lead,y+155,right-lead,45,32,"muted",False)
        image_status.append({"player_id":row["id"],"photo":photo is not None,"badge":badge is not None})
    if kind=="t24": zone("prompt","VOTE A, B OR C  •  TELL US WHY","blue")
    z=zones["footer"]; x,y,w,h=(z[k] for k in ("x","y","w","h"))
    text("xPts and xMins: MY-FPL-DATA  •  Figures are projections",x,y+10,w,38,31,"muted",False)
    text("Price, ownership and fixtures: official FPL API",x,y+50,w,36,29,"muted",False)
    mask=Image.new("L",im.size);md=ImageDraw.Draw(mask)
    for r in bounds: md.rectangle((r[0],r[1],r[2]-1,r[3]-1),fill=255)
    if ImageChops.multiply(ImageChops.difference(im,start),Image.merge("RGB",[ImageChops.invert(mask)]*3)).getbbox():
        raise ValueError("Base art changed outside safe zones")
    if not all(any(a>=r[0] and b>=r[1] and c<=r[2] and e<=r[3] for r in bounds) for a,b,c,e in placed):
        raise ValueError("Text outside zones")
    if base.read_bytes()!=original: raise ValueError("Base file changed")
    out=ROOT/"out"/f"gw{gw['gw']}_{window['window']}_{'captain_poll' if kind=='t24' else 'differentials'}.png"
    out.parent.mkdir(exist_ok=True);im.save(out)
    metadata={**window,"preview_only":preview_only,"approved_for_publishing":False,"caption":caption,
        "caption_characters":len(caption),"source_run":receipt["run_id"],"forecast_sha256":receipt["forecast_sha256"],
        "engine_commit":receipt["engine_commit"],"calculated_at":receipt["calculated_at"],"players":rows,
        "images":image_status,"base_sha256":hashlib.sha256(original).hexdigest(),"size":list(im.size)}
    out.with_suffix(".json").write_text(json.dumps(metadata,ensure_ascii=False,indent=2)+"\n")
    return out,metadata

def run(kind,edition,consumer,inputs,preview=True):
    calendar,_=cal.refresh(ROOT)
    bootstrap=read_json(ROOT/"data/raw/bootstrap-static.json")
    gw,cap,diff,receipt=select_players(calendar,bootstrap,edition,consumer)
    window_name="T-24h" if kind=="t24" else "T-48h"
    window=cal.posting_windows(gw["gw"],calendar)[window_name]
    past=cal.utc(window["scheduled_utc"])<datetime.now(timezone.utc)
    if not preview: window=cal.draft_metadata(gw["gw"],window_name,calendar)
    rows=cap if kind=="t24" else diff
    template=ROOT/"templates"/("t24_captain_poll" if kind=="t24" else "t48_differentials")
    captext=caption_for(kind,gw["gw"],rows,inputs,template,past)
    return draw_post(kind,gw,rows,inputs,window,captext,receipt,preview)

if __name__=="__main__":
    ap=argparse.ArgumentParser();ap.add_argument("kind",choices=["t24","t48"])
    ap.add_argument("--edition",type=Path,required=True);ap.add_argument("--consumer",type=Path,required=True)
    ap.add_argument("--inputs",type=Path,required=True)
    ap.add_argument("--validate-window",action="store_true",help="Reject expired posting windows; still does not publish")
    a=ap.parse_args();out,metadata=run(a.kind,a.edition,a.consumer,read_json(a.inputs),not a.validate_window)
    print(out.relative_to(ROOT));print(json.dumps(metadata,ensure_ascii=False,indent=2))
