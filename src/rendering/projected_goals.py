"""4K projected-goals dry-run cards using the owner master artwork."""
from pathlib import Path
from src.projected_goals import poisson
from zoneinfo import ZoneInfo
from PIL import Image, ImageDraw
from src.press_schedule import parse_time
from src.rendering.brand import load_master_artwork, replace_footer_topic, CYAN, WHITE, MUTED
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


def scorelines(row):
    """Independent Poisson scoreline estimates, not bookmaker correct-score quotes."""
    h, a = poisson(row["goals_home"]), poisson(row["goals_away"])
    return sorted(((i,j,x*y) for i,x in enumerate(h) for j,y in enumerate(a)),
                  key=lambda item: (-item[2],item[0],item[1]))[:3]


def delta_text(value, probability=False):
    if value is None:
        return "—"
    value = value * 100 if probability else value
    if abs(value) < (0.05 if probability else 0.005):
        return "0.0 pp" if probability else "0.00"
    return f"{value:+.1f} pp" if probability else f"{value:+.2f}"


def render(result, bootstrap, event, zone, root):
    rows = sorted(result["rows"],key=lambda row:(parse_time(row["kickoff_time"]),row["fixture_id"]))
    if not rows:
        raise ValueError("empty projections")
    # Official crests are mandatory; do not silently substitute invented logos.
    crests = {}
    for row in rows:
        for side in ("home","away"):
            name = row[side]
            if name not in crests:
                crest = resolve_club_logo(name,fpl_data=bootstrap)
                if crest is None:
                    raise ValueError("official crest unavailable: "+name)
                crests[name] = crest
    movement = {m["fixture_id"]:m for m in result.get("movement",[])}
    output = []
    tz = ZoneInfo(zone)
    stamp = parse_time(result["updated_at"]).astimezone(tz).strftime("%b %d %Y · %I:%M %p %Z")
    baseline = result.get("movement_baseline_et")
    movement_label = ("Change since "+parse_time(baseline).astimezone(tz).strftime("%b %d · %I:%M %p %Z")
                      if baseline and movement else "Movement: no comparable prior snapshot")
    # Keep both-column layout from the supplied reference. Paginate every ten
    # fixtures rather than squeezing extra rows. Preserve the master header/footer.
    for start in range(0,len(rows),10):
        group = rows[start:start+10]
        image = load_master_artwork()
        replace_footer_topic(image, "Projected goals & clean sheets")
        draw = ImageDraw.Draw(image)
        panel = (15,12,24)
        card = (25,21,36)
        tile = (33,29,45)
        draw.rounded_rectangle((35,380,3805,1885),radius=32,fill=panel,outline=CYAN,width=4)
        draw.text((1920,438),"PROJECTED GOALS & CLEAN SHEET ODDS",
                  font=font(86,"condensed"),anchor="mm",fill=WHITE)
        draw.text((1920,515),f"GW {event}  |  {result['heading'].upper()}",
                  font=font(56,"bold"),anchor="mm",fill=CYAN)
        info = f"Updated {stamp}  ·  DRY RUN — NOT FOR PUBLICATION"
        draw.text((1920,578),info,font=fit_font(draw,info,3520,max_size=44,min_size=34),
                  anchor="mm",fill=MUTED)
        for index,row in enumerate(group):
            col, line = index%2,index//2
            x,y = 65+col*1880,620+line*230
            w,h = 1830,216
            draw.rounded_rectangle((x,y,x+w,y+h),radius=20,fill=card,outline=(67,63,81),width=3)
            kickoff = parse_time(row["kickoff_time"]).astimezone(tz)
            draw.text((x+118,y+57),kickoff.strftime("%a").upper(),font=font(39,"bold"),anchor="mm",fill=CYAN)
            draw.text((x+118,y+108),kickoff.strftime("%m/%d"),font=font(49,"bold"),anchor="mm",fill=WHITE)
            draw.text((x+118,y+162),kickoff.strftime("%I:%M %p").lstrip("0"),font=font(31,"bold"),anchor="mm",fill=MUTED)
            draw.line((x+240,y+14,x+240,y+h-14),fill=(67,63,81),width=3)
            for off,label in [(1030,"GOALS"),(1260,"CS %"),(1570,"SCORES")]:
                draw.text((x+off,y+22),label,font=font(35,"bold"),anchor="mm",fill=CYAN)
            mv = movement.get(row["fixture_id"],{})
            for k,side in enumerate(("home","away")):
                top=y+43+k*83
                center=top+39
                draw.rounded_rectangle((x+255,top,x+1390,top+77),radius=10,fill=tile)
                name=row[side]
                paste_contain(image,crests[name],(x+268,top+5,x+334,top+71))
                tf=fit_font(draw,name,535,max_size=57,min_size=38,role="bold")
                draw.text((x+350,center),name,font=tf,fill=WHITE,anchor="lm")
                for off,key,is_cs in [(1030,"goals_"+side,False),(1260,"cs_"+side,True)]:
                    value=row[key]
                    delta=mv.get(key+"_delta")
                    # Single accent: higher values get a cyan-tinted tile.
                    strength=min(1., value/(.5 if is_cs else 2.5))
                    color=tuple(int(a+(b-a)*strength) for a,b in zip(tile,(12,68,77)))
                    draw.rounded_rectangle((x+off-106,top,x+off+106,top+77),radius=9,fill=color)
                    draw.text((x+off,top+25),format(value,".0%" if is_cs else ".2f"),
                              font=font(50,"bold"),fill=WHITE,anchor="mm")
                    draw.text((x+off,top+60),delta_text(delta,is_cs),font=font(29,"bold"),
                              fill=CYAN if delta is not None else MUTED,anchor="mm")
            draw.line((x+1410,y+39,x+1410,y+h-14),fill=(67,63,81),width=3)
            for k,(hg,ag,prob) in enumerate(scorelines(row)):
                cy=y+65+k*56
                draw.rounded_rectangle((x+1430,cy-24,x+1570,cy+24),radius=8,fill=(12,68,77))
                draw.text((x+1500,cy),f"{hg}–{ag}",font=font(40,"bold"),fill=WHITE,anchor="mm")
                draw.text((x+1745,cy),f"{prob:.0%}",font=font(43,"bold"),fill=WHITE,anchor="rm")
        credit=f"Source: {result['source']}  ·  {movement_label}  ·  Page {start//10+1}/{(len(rows)+9)//10}"
        draw.text((1920,1798),credit,font=fit_font(draw,credit,3580,max_size=37,min_size=26),fill=MUTED,anchor="mm")
        draw.text((1920,1850),"Scorelines are Poisson estimates · CS changes in percentage points · ET kickoffs",
                  font=font(34,"regular"),fill=MUTED,anchor="mm")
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
