"""Native-resolution light weekly consensus table; no static sample data."""
from pathlib import Path
from zoneinfo import ZoneInfo
from PIL import Image, ImageDraw
from src.rendering.layout import CANVAS,font,fit_font,paste_contain,truncate
from src.rendering.brand import REPO_ROOT
from src.rendering.assets import resolve_club_logo
from src.rendering.players_to_consider import player_asset
from src.market_odds import _utc as parse_time

INK=(27,23,42)
PURPLE=(55,17,87)
MUTED=(85,81,100)
FILLS={"buy":(209,239,226),"sell":(247,216,220),"hold":(218,229,246),"avoid":(250,237,210)}


def render(data,bootstrap,zone,root,fixture=False):
    image=Image.new("RGB",CANVAS,(246,245,250))
    draw=ImageDraw.Draw(image)
    logo=REPO_ROOT/"assets/branding/fpl_vortex_full.png"
    with Image.open(logo) as mark:
        paste_contain(image,mark.convert("RGBA"),(60,25,670,225))
    draw.rounded_rectangle((700,35,1490,100),radius=32,fill=PURPLE)
    draw.text((1095,67),f"GAMEWEEK {data['event']} / FPL VORTEX",font=font(38,"bold"),fill="white",anchor="mm")
    title="EXPERTS TRANSFER CONSENSUS"
    draw.text((700,158),title,font=fit_font(draw,title,3030,max_size=96,min_size=60),fill=INK,anchor="lm")
    stamp=parse_time(data["updated_at"]).astimezone(ZoneInfo(zone))
    subtitle=f"{data['expert_count']} EXPERTS · {stamp:%A, %d %B %Y}".upper()
    draw.text((65,267),subtitle,font=font(44,"bold"),fill=MUTED,anchor="lm")
    draw.text((3775,267),"TEST FIXTURE — NOT REAL VOTES" if fixture else "DRY RUN — NOT FOR PUBLICATION",
              font=font(38,"bold"),fill=PURPLE,anchor="rm")
    draw.rounded_rectangle((55,325,3785,1930),radius=30,fill="white",outline=(220,216,230),width=3)
    for x,label in [(100,"PLAYER"),(1710,"BUY"),(2140,"SELL"),(2570,"HOLD"),(3000,"AVOID"),(3620,"NET TRANSFERS")]:
        draw.text((x,390),label,font=font(44,"bold"),fill=MUTED,anchor="lm" if x==100 else "mm")
    draw.line((85,438,3755,438),fill=PURPLE,width=4)
    players={p["id"]:p for p in bootstrap["elements"]}
    rows=data["rows"]
    height=min(146,1470//len(rows))
    for i,row in enumerate(rows):
        y=448+i*height
        cy=y+height//2
        draw.line((85,y+height,3755,y+height),fill=(231,229,238),width=2)
        try:
            photo=player_asset(players[row["player_id"]]["code"],official=True)
        except (KeyError, ValueError):
            photo=None
        if photo is not None:
            paste_contain(image,photo,(93,y+5,225,y+height-5))
        else:
            draw.rounded_rectangle((98,y+8,215,y+height-8),radius=12,fill=(234,230,242))
            draw.text((156,cy),"NO PHOTO",font=font(20,"bold"),fill=MUTED,anchor="mm")
        crest=resolve_club_logo(row["team"],fpl_data=bootstrap)
        if crest is not None:
            paste_contain(image,crest,(240,y+12,340,y+height-12))
        else:
            draw.text((290,cy),row["short_name"],font=font(31,"bold"),fill=MUTED,anchor="mm")
        name=row["name"].upper()
        f=fit_font(draw,name,1040,max_size=57,min_size=35)
        draw.text((365,cy-21),truncate(draw,name,f,1040),font=f,fill=INK,anchor="lm")
        draw.text((365,cy+34),f"{row['short_name']} · {row['position']} · £{row['price']:.1f}M",font=font(35,"regular"),fill=MUTED,anchor="lm")
        for x,key in zip((1710,2140,2570,3000),FILLS):
            n=row[key]
            if n:
                draw.rounded_rectangle((x-195,y+10,x+195,y+height-10),radius=22,fill=FILLS[key])
            draw.text((x,cy),str(n) if n else "—",font=font(60,"bold"),fill=INK if n else MUTED,anchor="mm")
        draw.text((3735,cy),f"{row['net']:+,}",font=font(49,"bold"),
                  fill=(13,112,75) if row["net"]>0 else (165,42,61) if row["net"]<0 else MUTED,anchor="rm")
    draw.text((65,1974),f"FIRM + CONDITIONAL CALLS · COUNTS MAY OVERLAP · GW NET TRANSFERS · SOURCE: {data['source']}",
              font=font(35,"bold"),fill=MUTED,anchor="lm")
    draw.rectangle((0,2020,3840,2160),fill=PURPLE)
    draw.text((1920,2090),"YOUTUBE  @FPLVORTEX     |     X  @FPLVORTEXM     |     T.ME/FPLVORTEXDAILYBOT     |     INSTAGRAM  @FPLVORTEX",
              font=fit_font(draw,"YOUTUBE  @FPLVORTEX     |     X  @FPLVORTEXM     |     T.ME/FPLVORTEXDAILYBOT     |     INSTAGRAM  @FPLVORTEX",3690,max_size=46,min_size=30),fill="white",anchor="mm")
    path=Path(root)/("05_expert_consensus_fixture.png" if fixture else "05_expert_consensus.png")
    temp=path.with_suffix(".tmp.png")
    image.save(temp,"PNG",optimize=True)
    with Image.open(temp) as check:
        check.verify()
    temp.replace(path)
    return str(path)
