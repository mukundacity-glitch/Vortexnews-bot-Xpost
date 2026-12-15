"""Readable, source-labelled digest cards; one to four attachments per original post."""
from pathlib import Path
from math import ceil
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo
from PIL import Image,ImageDraw
from src.rendering.daily_availability import fit,font,wrap
from src.rendering.price_watch import official_media,LOGO
from src.rendering.layout import paste_contain
from src.routine_policy import ET,stamp
from src.editorial_copy import compose

NAVY="#101c35"; WHITE="#f8f9ff"; MUTED="#bccbdf"; GREEN="#51e1a0"; RED="#ff8799"
UK=ZoneInfo("Europe/London")


def header(im,title,subtitle):
    d=ImageDraw.Draw(im); w=im.width
    d.rectangle((0,0,w,142),fill="#07132c")
    if LOGO.is_file():
        with Image.open(LOGO) as logo:paste_contain(im,logo,(18,12,190,93))
    fit(d,(205,20),title,w-230,48,True,WHITE)
    fit(d,(25,99),subtitle,w-50,28,True,GREEN)
    return d


def footer(im,text):
    d=ImageDraw.Draw(im); h,w=im.height,im.width
    d.rectangle((0,h-60,w,h),fill="#07132c")
    fit(d,(25,h-46),text,w-50,24,True,MUTED)


def transfer_group(row):
    return {"Loan":"CONFIRMED LOANS","Contract extension":"CONTRACT EXTENSIONS","Club registration":"FPL REGISTRATION CHANGES"}.get(row["kind"],"CONFIRMED TRANSFERS")


def transfer(rows,now,root):
    rows=sorted(rows,key=lambda r:(transfer_group(r),r["name"]))
    per=max(10,ceil(len(rows)/4))
    if per>36:raise ValueError("Transfer digest too large for readable X attachments")
    pages=[]
    for start in range(0,len(rows),per):
        group=rows[start:start+per];height=220+len(group)*133+sum(i==0 or transfer_group(r)!=transfer_group(group[i-1]) for i,r in enumerate(group))*56
        im=Image.new("RGB",(1440,height),NAVY);d=header(im,"CONFIRMED TRANSFER NEWS",f"{now.astimezone(ET):%d %b %Y • %I:%M %p ET}  |  New deals only")
        y=155;last=None
        for r in group:
            section=transfer_group(r)
            if section!=last:
                d.rectangle((18,y,1422,y+48),fill="#176247")
                fit(d,(35,y+5),section,1360,32,True,WHITE);y+=56;last=section
            d.rounded_rectangle((20,y,1420,y+123),radius=12,fill="#1c304e")
            fit(d,(38,y+7),r["name"],1364,38,True,WHITE)
            route=r["destination"] if r["kind"]=="Contract extension" else f"{r['origin']} → {r['destination']}"
            fit(d,(38,y+52),route,1364,30,True,GREEN)
            evidence="FPL registration; terms not disclosed" if r["source_id"]=="official.fpl" else "FotMob Confirmed • "+r["kind"]
            details=" • ".join(x for x in (evidence,r.get("fee"),r.get("term")) if x)
            fit(d,(38,y+91),details,1364,23,False,MUTED);y+=133
        footer(im,"FPL VORTEX • Confirmed records only • No rumours")
        p=root/f"transfer-{start}.png";im.save(p,optimize=True);pages.append(p)
    names=", ".join(r["name"] for r in rows[:3])
    fact=f"{now.astimezone(ET):%d %b}: {len(rows)} confirmed club updates. {names}."
    return pages,compose(fact,"Check the new roles and likely minutes before making an FPL move.",["#FPL","#Transfers","#PremierLeague"])


def price(board,now,root,media=official_media):
    rows=board["rises"]+board["drops"]
    def safe(row):
        if not row.get("club_code"):return None,None
        return media(row)
    with ThreadPoolExecutor(max_workers=8) as pool:photos=dict(zip([r["code"] for r in rows],pool.map(safe,rows)))
    im=Image.new("RGB",(1920,1260),NAVY);d=header(im,"PROJECTED PRICE CHANGES","Official FPL projections • Next update")
    update=stamp(board["update"]).astimezone(UK)
    d.rounded_rectangle((1140,73,1898,139),radius=12,fill="#135679")
    fit(d,(1157,87),f"{update:%d %b • %H:%M UK}",720,36,True,WHITE)
    for x,title,color,side in ((20,"PROJECTED RISES",GREEN,"rises"),(980,"PROJECTED FALLS",RED,"drops")):
        d.rounded_rectangle((x,160,x+920,1170),radius=15,fill="#142742",outline=color,width=3)
        fit(d,(x+20,178),title,875,42,True,color)
        fit(d,(x+20,236),"PLAYER / CLUB",390,25,True,MUTED)
        fit(d,(x+570,236),"PRICE",130,25,True,MUTED)
        fit(d,(x+736,236),"TARGET %",165,25,True,MUTED)
        for i,r in enumerate(board[side]):
            y=282+88*i;d.rounded_rectangle((x+10,y,x+910,y+80),radius=9,fill="#203957")
            photo,badge=photos[r["code"]]
            if photo is not None:paste_contain(im,photo,(x+18,y+3,x+91,y+78))
            elif badge is not None:paste_contain(im,badge,(x+24,y+9,x+82,y+68))
            fit(d,(x+98,y+4),r["name"],440,34,True,WHITE)
            fit(d,(x+98,y+47),r["club"],430,23,False,MUTED)
            fit(d,(x+570,y+23),f"£{r['cost']/10:.1f}m",145,29,True,WHITE)
            fit(d,(x+736,y+6),f"{abs(r['projected']):.1f}%",165,33,True,color)
            fit(d,(x+736,y+47),f"BAND {r['band']:+d}",165,22,True,MUTED)
        if not board[side]:fit(d,(x+25,300),"No current candidates",860,30,True,WHITE)
    footer(im,"Official FPL predictor • Target progress is not probability • Price movements are not guaranteed")
    p=root/"projected-price.png";im.save(p,optimize=True)
    a=", ".join(r["name"] for r in board["rises"][:2]) or "none";b=", ".join(r["name"] for r in board["drops"][:2]) or "none"
    fact=f"Projected price watch, {update:%d %b %H:%M UK}: rises {a}; falls {b}. Moves aren't guaranteed."
    return [p],compose(fact,"Check your budget before moving early; don't let £0.1m force a bad transfer.",["#FPL","#PriceChanges","#PremierLeague"])


STATUS={"a":"Available","d":"Doubt","i":"Injured","s":"Suspended","u":"Unavailable","n":"Not in squad"}


def press(board,now,root):
    # One 20-club overview, additional pages for full fresh official notes if necessary.
    clubs=board["clubs"];deadline=stamp(board["deadline"]).astimezone(ET)
    im=Image.new("RGB",(1920,1260),"#201239");d=header(im,"PRE-DEADLINE TEAM NEWS",f"GW{board['gw']}  •  FPL deadline {deadline:%d %b %I:%M %p ET}")
    for i,c in enumerate(clubs):
        x=24+(i//10)*950;y=160+(i%10)*99
        d.rounded_rectangle((x,y,x+922,y+91),radius=10,fill="#382457",outline="#a76af3",width=2)
        fit(d,(x+15,y+5),c["club"],890,32,True,WHITE)
        text=", ".join(f"{r['name']} ({STATUS[r['status']]})" for r in c["updates"][:1]) or "No fresh official update reported"
        if len(c["updates"])>1:text+=f" +{len(c['updates'])-1} more"
        fit(d,(x+15,y+48),text,890,25,False,MUTED)
    footer(im,"Official FPL API • No manager quotes or conference completion claims • Check final team news")
    p=root/"deadline-overview.png";im.save(p,optimize=True);pages=[p]
    notes=[(c["club"],r) for c in clubs for r in c["updates"]]
    if notes:
        per=max(12,ceil(len(notes)/3))
        if per>36:raise ValueError("Too many team-news rows for readable attachments")
        for start in range(0,len(notes),per):
            group=notes[start:start+per]
            probe=ImageDraw.Draw(Image.new("RGB",(1,1)))
            lines=[wrap(probe,r["note"],1360,27) for _,r in group]
            heights=[max(110,70+32*len(n)) for n in lines]
            img=Image.new("RGB",(1440,215+sum(heights)),NAVY);dr=header(img,f"GW{board['gw']} • OFFICIAL PLAYER NOTES","Fresh official FPL reports • not manager quotes")
            y=150
            for (club,r),ls,rh in zip(group,lines,heights):
                dr.rounded_rectangle((18,y,1422,y+rh-6),radius=9,fill="#20334d")
                chance=f" • {r['chance']}% chance" if type(r.get("chance")) is int and 0<=r["chance"]<=100 and r["status"]!="a" else ""
                fit(dr,(35,y+7),f"{r['name']} • {club} • {STATUS[r['status']]}"+chance,1370,30,True,WHITE)
                for j,line in enumerate(ls):dr.text((35,y+50+j*32),line,font=font(27),fill=MUTED)
                y+=rh
            footer(img,"Official FPL API • Notes updated in the past 24 hours")
            p=root/f"deadline-notes-{start}.png";img.save(p,optimize=True);pages.append(p)
    fact=f"GW{board['gw']} deadline check: {len(notes)} fresh FPL player notes across {sum(bool(c['updates']) for c in clubs)}/{len(clubs)} clubs."
    return pages,compose(fact,"Review flagged starters and bench cover before locking transfers or captaincy.",["#FPL",f"#GW{board['gw']}","#TeamNews"])


def render(kind,data,now,root):
    return {"transfer":transfer,"price":price,"press":press}[kind](data,now,root)
