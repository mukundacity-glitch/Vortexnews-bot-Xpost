"""Crisp 4K xGI scatter. Headshots stay anchored to exact data via leader lines."""
from pathlib import Path
from math import ceil,hypot
from zoneinfo import ZoneInfo
from PIL import Image,ImageDraw
from src.rendering.layout import CANVAS,font,fit_font,paste_contain
from src.rendering.brand import REPO_ROOT
from src.availability_roundup import official_portrait
from src.market_odds import _utc as parse_time

INK=(31,25,44)
PURPLE=(60,26,89)
MUTED=(99,95,111)
GREEN=(21,132,88)
RED=(181,52,72)


def render(data,bootstrap,observed_at,zone,root):
    rows=data["rows"]
    if not rows:
        raise ValueError("empty chart")
    image=Image.new("RGB",CANVAS,(248,247,251))
    draw=ImageDraw.Draw(image)
    with Image.open(REPO_ROOT/"assets/branding/fpl_vortex_full.png") as logo:
        paste_contain(image,logo.convert("RGBA"),(65,20,650,225))
    draw.text((700,65),f"GAMEWEEK {data['event']} / FPL VORTEX",font=font(43,"bold"),fill=PURPLE)
    draw.text((700,125),"xGI vs ACTUAL GOAL INVOLVEMENT",font=font(92,"bold"),fill=INK)
    stamp=parse_time(observed_at).astimezone(ZoneInfo(zone)).strftime("%A, %d %B %Y · %I:%M %p %Z")
    draw.text((65,275),f"TOP {len(rows)} BY xGI · SEASON TOTALS THROUGH GW{data['event']} · {stamp.upper()}",
              font=font(43,"bold"),fill=MUTED)
    draw.text((3775,340),"DRY RUN — NOT FOR PUBLICATION",font=font(38,"bold"),fill=PURPLE,anchor="rm")
    x0,y0,x1,y1=210,410,2900,1820
    mx=max(5,ceil(max(max(r["xgi"],r["gi"]) for r in rows)*1.15))
    def xy(x,y):
        return (round(x0+(x1-x0)*x/mx),round(y1-(y1-y0)*y/mx))
    draw.polygon([(x0,y0),(x1,y0),(x0,y1)],fill=(231,245,237))
    draw.polygon([(x0,y1),(x1,y1),(x1,y0)],fill=(252,235,238))
    step=max(1,ceil(mx/10))
    for n in range(0,mx+1,step):
        x,y=xy(n,n)
        draw.line((x,y0,x,y1),fill=(216,217,222),width=2)
        draw.line((x0,y,x1,y),fill=(216,217,222),width=2)
        draw.text((x,y1+35),str(n),font=font(35,"regular"),fill=MUTED,anchor="mm")
        draw.text((x0-30,y),str(n),font=font(35,"regular"),fill=MUTED,anchor="rm")
    draw.rectangle((x0,y0,x1,y1),outline=(150,145,160),width=3)
    draw.line((x0,y1,x1,y0),fill=PURPLE,width=5)
    draw.text((x0+35,y0+22),"ABOVE EXPECTATION",font=font(44,"bold"),fill=GREEN)
    draw.text((x1-35,y1-25),"BELOW EXPECTATION",font=font(44,"bold"),fill=RED,anchor="rb")
    draw.text(((x0+x1)//2,1910),"EXPECTED GOAL INVOLVEMENT (xGI)",font=font(45,"bold"),fill=INK,anchor="mm")
    draw.text((x0,370),"ACTUAL GI (GOALS + FPL ASSISTS)",font=font(39,"bold"),fill=INK,anchor="lm")
    players={p["id"]:p for p in bootstrap["elements"]}
    positions=[]
    # Separate colliding headshots without falsifying their underlying coordinates.
    for idx,row in enumerate(rows,1):
        x,y=xy(row["xgi"],row["gi"])
        d=82+min(70,round(abs(row["delta"])*12))
        options=[(x,y)]
        for dist in (100,175,250,325,400,500):
            options.extend((x+dx*dist,y+dy*dist) for dx,dy in ((1,0),(-1,0),(0,1),(0,-1),(1,1),(-1,1),(1,-1),(-1,-1)))
        viable=[(a,b) for a,b in options if x0+d//2+8<=a<=x1-d//2-8 and y0+d//2+8<=b<=y1-d//2-8
                and all(hypot(a-c,b-e)>(d+f)/2+14 for c,e,f in positions)]
        a,b=viable[0] if viable else min(options,key=lambda q:sum(max(0,(d+f)/2+14-hypot(q[0]-c,q[1]-e)) for c,e,f in positions)+10000*(not(x0+d//2<=q[0]<=x1-d//2 and y0+d//2<=q[1]<=y1-d//2)))
        a=max(x0+d//2,min(x1-d//2,a)); b=max(y0+d//2,min(y1-d//2,b))
        positions.append((a,b,d))
        color=GREEN if row["delta"]>=0 else RED
        draw.line((x,y,a,b),fill=color,width=3)
        draw.ellipse((x-5,y-5,x+5,y+5),fill=color)
        box=(a-d//2,b-d//2,a+d//2,b+d//2)
        draw.ellipse(box,fill="white",outline=color,width=5)
        try:
            photo=official_portrait(players[row["id"]]["code"])
        except (ValueError, OSError, KeyError):
            photo=None
        if photo is not None:
            paste_contain(image,photo,(box[0]+8,box[1]+8,box[2]-8,box[3]-8))
        else:
            draw.text((a,b),row["team"],font=font(26,"bold"),fill=MUTED,anchor="mm")
        draw.ellipse((a+d//2-30,b-d//2-10,a+d//2+12,b-d//2+32),fill=PURPLE)
        draw.text((a+d//2-9,b-d//2+11),str(idx),font=font(24,"bold"),fill="white",anchor="mm")
    draw.rounded_rectangle((2960,410,3780,1820),radius=25,fill="white",outline=(219,215,228),width=3)
    draw.text((2990,450),"PLAYER / xGI / GI / GAP",font=font(38,"bold"),fill=PURPLE)
    h=64
    for i,row in enumerate(rows):
        y=530+i*h
        draw.line((2980,y+30,3760,y+30),fill=(235,232,240),width=2)
        label=f"{i+1:02d}  {row['name'].upper()}"
        draw.text((2990,y),label,font=fit_font(draw,label,360,max_size=37,min_size=25),fill=INK,anchor="lm")
        for x,value in [(3440,f"{row['xgi']:.1f}"),(3560,str(row["gi"])),(3750,f"{row['delta']:+.1f}")]:
            draw.text((x,y),value,font=font(35,"bold"),fill=(GREEN if row["delta"]>=0 else RED) if x==3750 else INK,anchor="rm")
    draw.text((65,1970),"DATA: FPL API · HEADSHOT SIZE = ABSOLUTE GAP · FPL ASSISTS MAY DIFFER FROM OPTA ASSISTS",
              font=font(36,"bold"),fill=MUTED)
    draw.rectangle((0,2020,3840,2160),fill=PURPLE)
    footer="@FPLVORTEX     |     X @FPLVORTEXM     |     T.ME/FPLVORTEXDAILYBOT     |     INSTAGRAM @FPLVORTEX"
    draw.text((1920,2090),footer,font=fit_font(draw,footer,3700,max_size=49,min_size=30),fill="white",anchor="mm")
    path=Path(root)/"06_post_gameweek_xgi.png"
    temp=path.with_suffix(".tmp.png")
    image.save(temp,"PNG",optimize=True)
    with Image.open(temp) as check:
        check.verify()
    temp.replace(path)
    return str(path)
