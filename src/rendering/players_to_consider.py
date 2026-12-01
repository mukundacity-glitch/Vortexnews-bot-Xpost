"""Eight-player comparison graphic with owner artwork and official FPL assets."""
from pathlib import Path
from zoneinfo import ZoneInfo
from PIL import Image, ImageDraw
from src.rendering.brand import load_master_artwork, replace_footer_topic, CYAN, WHITE, MUTED
from src.rendering.layout import CANVAS, font, fit_font, truncate, paste_contain
from src.rendering.assets import _download_image, _safe_name, resolve_club_logo
from src.players_to_consider import rationale
from src.press_schedule import parse_time


def player_asset(player):
    # Direct identity from the same snapshot's player ID and photo/code.
    code=str(player.get("photo","")).split(".")[0]
    if not code.isdecimal():
        code=str(player.get("code",""))
    if not code.isdecimal():
        return None
    return _download_image(
        f"https://resources.premierleague.com/premierleague/photos/players/250x250/p{code}.png",
        _safe_name("fpl_player",code))


def placeholder(draw,box,label):
    x,y,X,Y=box
    draw.rounded_rectangle(box,radius=14,fill=(42,38,52))
    draw.text(((x+X)//2,(y+Y)//2),label,font=fit_font(draw,label,X-x-12,max_size=36,min_size=18),
              fill=MUTED,anchor="mm")


def line(draw,text,x,y,width,size=48,color=WHITE):
    tf=fit_font(draw,text,width,max_size=size,min_size=26)
    draw.text((x,y),truncate(draw,text,tf,width),font=tf,fill=color,anchor="lm")


def render(pairs,missing,bootstrap,event,observed_at,zone,transfer_label,root):
    if len(pairs)!=4:
        raise ValueError("eight player cards required")
    image=load_master_artwork()
    replace_footer_topic(image, "Daily player analysis")
    draw=ImageDraw.Draw(image)
    draw.rounded_rectangle((35,380,3805,1890),radius=26,fill=(15,12,24),outline=CYAN,width=4)
    draw.text((1920,438),"PLAYERS TO CONSIDER",font=font(94,"condensed"),fill=WHITE,anchor="mm")
    stamp=parse_time(observed_at).astimezone(ZoneInfo(zone)).strftime("%b %d · %I:%M %p %Z")
    title=f"GW {event} · {stamp} · DRY RUN — NOT FOR PUBLICATION"
    draw.text((1920,513),title,font=font(43,"bold"),fill=MUTED,anchor="mm")
    draw.text((965,566),"VORTEX TARGETS",font=font(47,"bold"),fill=CYAN,anchor="mm")
    draw.text((2875,566),"COMPARED AGAINST",font=font(47,"bold"),fill=WHITE,anchor="mm")
    draw.line((1920,600,1920,1780),fill=CYAN,width=3)
    players={p["id"]:p for p in bootstrap["elements"]}
    teams={t["id"]:t for t in bootstrap["teams"]}
    fdr_colors={1:(31,91,81),2:(36,72,62),3:(53,51,65),4:(99,59,58),5:(113,37,52)}
    for i,pair in enumerate(pairs):
        for side,half in (("in",0),("out",1)):
            p=pair[side]
            x=65+half*1880+(i%2)*925
            y=606+(i//2)*580
            w,h=902,562
            draw.rounded_rectangle((x,y,x+w,y+h),radius=20,fill=(25,21,36),outline=(73,68,89),width=3)
            draw.rounded_rectangle((x+8,y+8,x+w-8,y+152),radius=14,fill=(24,49,61) if half==0 else (37,33,48))
            crest=resolve_club_logo(p["team"],fpl_data=bootstrap)
            crest_box=(x+20,y+32,x+103,y+115)
            if crest is None:
                placeholder(draw,crest_box,teams[p["team_id"]]["short_name"])
            else:
                paste_contain(image,crest,crest_box)
            portrait=player_asset(players[p["id"]])
            photo_box=(x+681,y+10,x+882,y+151)
            if portrait is None:
                placeholder(draw,photo_box,"NO PHOTO")
            else:
                paste_contain(image,portrait,photo_box)
            line(draw,p["name"],x+118,y+55,548,61)
            line(draw,f"{p['position']} · {p['team']}",x+118,y+115,548,36,MUTED)
            availability="Available" if p["available"] else f"Risk / unavailable ({p['status'].upper()})"
            metrics=[("Availability",availability),("Price / xPts",f"£{p['price']:.1f}m  /  {p['xpts']:.1f}"),
                     ("Ownership / form",f"{p['ownership']:.1f}%  /  {p['form']:.1f}"),
                     ("Minutes / xGI",f"{p['minutes']:.0f}  /  {p['xgi']:.1f}")]
            for j,(label,val) in enumerate(metrics):
                yy=y+165+j*52
                draw.rounded_rectangle((x+10,yy,x+w-10,yy+47),radius=7,fill=(35,31,47))
                line(draw,label,x+22,yy+24,370,36,MUTED)
                line(draw,val,x+402,yy+24,480,39,CYAN if j==1 and half==0 else WHITE)
            strip=p["fixtures"]
            tilew=(w-24)//max(1,len(strip))
            for j,gw in enumerate(strip):
                tx=x+12+j*tilew
                fs=gw["fixtures"]
                avg=round(sum(f["fdr"] for f in fs)/len(fs)) if fs else 3
                draw.rounded_rectangle((tx,y+382,tx+tilew-5,y+480),radius=7,fill=fdr_colors[avg])
                draw.text((tx+(tilew-5)//2,y+400),f"GW{gw['event']}",font=font(30,"bold"),fill=WHITE,anchor="mm")
                label=" / ".join(teams[f["opponent"]]["short_name"]+(" H" if f["home"] else " A") for f in fs) if fs else "BLANK"
                tf=fit_font(draw,label,tilew-12,max_size=31,min_size=17)
                draw.text((tx+(tilew-5)//2,y+435),truncate(draw,label,tf,tilew-12),font=tf,fill=WHITE,anchor="mm")
                difficulty="/".join(str(f["fdr"]) for f in fs) if fs else "—"
                draw.text((tx+(tilew-5)//2,y+463),f"FDR {difficulty}",font=fit_font(draw,f"FDR {difficulty}",tilew-12,max_size=27,min_size=16),fill=WHITE,anchor="mm")
            line(draw,rationale(pair),x+20,y+512,w-40,34,CYAN if half==0 else MUTED)
            line(draw,f"PAIR {i+1} · {p['position']} · Avg FDR {p['avg_fdr']:.1f}",x+20,y+543,w-40,29,MUTED)
    footer=f"Data: FPL API · xPts = official ep_next · {transfer_label}"
    if missing:
        footer+=" · No valid pair: "+", ".join(missing)
    draw.text((1920,1820),footer,font=fit_font(draw,footer,3630,max_size=36,min_size=24),fill=MUTED,anchor="mm")
    draw.text((1920,1860),"FPL VORTEX analysis · No guaranteed points · FDR: 1 easiest / 5 hardest",
              font=font(32,"regular"),fill=MUTED,anchor="mm")
    if image.size!=CANVAS:
        raise ValueError("invalid graphic dimensions")
    path=Path(root)/"04_players_to_consider.png"
    temp=path.with_suffix(".tmp.png")
    image.save(temp,"PNG",optimize=True)
    with Image.open(temp) as check:
        check.verify()
    temp.replace(path)
    return str(path)
