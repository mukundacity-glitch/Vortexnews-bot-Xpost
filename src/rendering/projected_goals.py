"""4K projected-goals dry-run cards using the owner master artwork."""
from pathlib import Path
from zoneinfo import ZoneInfo
from PIL import Image, ImageDraw
from src.press_schedule import parse_time
from src.rendering.brand import load_master_artwork, CYAN, WHITE, MUTED, BLACK
from src.rendering.layout import CANVAS, font, fit_font, paste_contain
from src.rendering.assets import resolve_club_logo


def caption(result, event, zone):
    attack, defence = [], []
    for row in result["rows"]:
        for side in ("home","away"):
            attack.append((row["goals_"+side],row[side]))
            defence.append((row["cs_"+side],row[side]))
    best = ", ".join(f"{team} {prob:.0%}" for prob,team in sorted(defence,reverse=True)[:3])
    top = ", ".join(f"{team} {goals:.2f}" for goals,team in sorted(attack,reverse=True)[:3])
    stamp = parse_time(result["updated_at"]).astimezone(ZoneInfo(zone)).strftime("%b %d, %I:%M %p %Z")
    return (f"GW{event} projected goals & clean sheets | {result['heading']}\n"
            f"Clean sheets: {best}\nAttack: {top}\n"
            f"Source: {result['source']} {result['url']} | {stamp}\n"
            "#FPL #FPLCommunity #FPLVORTEX")


def render(result, bootstrap, event, zone, root):
    rows = result["rows"]
    if not rows:
        raise ValueError("empty projections")
    output = []
    # Paginate instead of shrinking text below readable dimensions.
    for start in range(0,len(rows),10):
        group = rows[start:start+10]
        image = load_master_artwork()
        draw = ImageDraw.Draw(image)
        # Only central content zone is painted. Existing owner header and
        # footer artwork, including the original logos, remains intact.
        draw.rounded_rectangle((35,385,3805,1875),radius=35,fill=(13,10,20),outline=CYAN,width=5)
        draw.text((1920,445),"PROJECTED GOALS & CLEAN SHEET ODDS",font=font(87,"condensed"),anchor="mm",fill=WHITE)
        draw.text((1920,525),result["heading"].upper()+f"  |  GW {event}",font=font(54,"bold"),anchor="mm",fill=CYAN)
        draw.text((1920,590),"DRY RUN — NOT FOR PUBLICATION",font=font(35,"bold"),anchor="mm",fill=MUTED)
        for x,label in [(160,"HOME"),(1380,"GOALS"),(1700,"CS %"),(2140,"CS %"),(2460,"GOALS"),(3650,"AWAY")]:
            draw.text((x,665),label,font=font(48,"bold"),fill=CYAN,anchor="mm")
        for i,row in enumerate(group):
            y=720+i*102
            draw.rounded_rectangle((85,y,3755,y+94),radius=16,fill=(23,19,32))
            for side,x,tx,anchor in (("home",120,225,"lm"),("away",3620,3590,"rm")):
                crest=resolve_club_logo(row[side],fpl_data=bootstrap)
                if crest is None:
                    raise ValueError("official crest unavailable: "+row[side])
                paste_contain(image,crest,(x,y+5,x+82,y+87))
                tf=fit_font(draw,row[side],970,max_size=58,min_size=36,role="bold")
                draw.text((tx,y+47),row[side],font=tf,fill=WHITE,anchor=anchor)
            for x,key,fmt in [(1380,"goals_home",".2f"),(1700,"cs_home",".0%"),(2140,"cs_away",".0%"),(2460,"goals_away",".2f")]:
                draw.text((x,y+47),format(row[key],fmt),font=font(58,"bold"),fill=WHITE,anchor="mm")
            draw.text((1920,y+47),"vs",font=font(37,"bold"),fill=MUTED,anchor="mm")
        stamp=parse_time(result["updated_at"]).astimezone(ZoneInfo(zone)).strftime("%b %d %Y · %I:%M %p %Z")
        credit=f"Source: {result['source']}  |  Updated {stamp}  |  Page {start//10+1}/{(len(rows)+9)//10}"
        draw.text((1920,1790),credit,font=fit_font(draw,credit,3500,max_size=40,min_size=28),fill=MUTED,anchor="mm")
        draw.text((1920,1840),"Goals and clean sheets are estimates; not guarantees.",font=font(32,"regular"),fill=MUTED,anchor="mm")
        if image.size!=CANVAS:
            raise ValueError("wrong master canvas dimensions")
        path=Path(root)/f"03_projected_goals_clean_sheet_odds_{start//10+1}.png"
        tmp=path.with_suffix(".tmp.png")
        image.save(tmp,"PNG",optimize=True)
        with Image.open(tmp) as check:
            check.verify()
        tmp.replace(path)
        output.append(str(path))
    return output
