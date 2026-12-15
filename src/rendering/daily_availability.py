"""Portrait daily board, inspired by the supplied Vortex availability layout."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from math import ceil,isfinite
from PIL import Image,ImageDraw,ImageFont
from src.routine_policy import ET
from src.availability_roundup import official_portrait
from src.rendering.projected_goals import ASSETS
from src.rendering.layout import paste_contain

WIDTH=1440
GROUPS=("INJURY / UNAVAILABLE","SUSPENDED","FITNESS DOUBT","AVAILABLE AGAIN")
COLORS={"INJURY / UNAVAILABLE":"#9c2634","SUSPENDED":"#9c2634","FITNESS DOUBT":"#99500a","AVAILABLE AGAIN":"#126b3f"}
def category(row):
    if row["status"]=="a": return "AVAILABLE AGAIN"
    if row["status"]=="s": return "SUSPENDED"
    if row["status"]=="d": return "FITNESS DOUBT"
    return "INJURY / UNAVAILABLE"

def font(n,bold=False):
    return ImageFont.truetype("DejaVuSans"+("-Bold" if bold else "")+".ttf",n)

def wrap(draw,text,width,size):
    lines=[]; line=""
    for word in text.split():
        if draw.textlength(word,font=font(size))>width:
            raise ValueError("Official note contains an unrenderable token")
        candidate=(line+" "+word).strip()
        if draw.textlength(candidate,font=font(size))>width:
            lines.append(line); line=word
        else: line=candidate
    return lines+([line] if line else [])

def fit(draw,point,text,width,size,bold=False,fill="#142d52"):
    while size>20 and draw.textlength(text,font=font(size,bold))>width:
        size-=1
    if draw.textlength(text,font=font(size,bold))>width: raise ValueError("Availability label cannot fit")
    draw.text(point,text,font=font(size,bold),fill=fill)

def portrait(row):
    try: return official_portrait(row["code"])
    except (ValueError,OSError,KeyError): return None

def render(rows,gw,now,root,portrait_loader=portrait):
    if not rows: raise ValueError("No changed official statuses")
    def ownership(r):
        try:
            value=float(r["ownership"]); return value if isfinite(value) and 0<=value<=100 else -1
        except (ValueError,TypeError): return -1
    ordered=sorted(rows,key=lambda r:(GROUPS.index(category(r)),-ownership(r),r["player"]))
    # Up to four attachments in one X post. No top-N truncation.
    per=max(12,ceil(len(ordered)/4))
    pages=[ordered[i:i+per] for i in range(0,len(ordered),per)]
    if per>40: raise ValueError("Too many changes for readable four-image digest; retain for review")
    with ThreadPoolExecutor(max_workers=8) as pool:
        portraits=list(pool.map(portrait_loader,ordered))
    photos={r["state"]:p for r,p in zip(ordered,portraits)}
    paths=[]
    for i,group in enumerate(pages,1):
        probe=ImageDraw.Draw(Image.new("RGB",(1,1)))
        notes=[wrap(probe,r["news"],WIDTH-200,27) for r in group]
        heights=[max(142,104+32*len(n)) for n in notes]
        sections=sum(j==0 or category(r)!=category(group[j-1]) for j,r in enumerate(group))
        height=190+sum(heights)+sections*55+65
        im=Image.new("RGB",(WIDTH,height),"#fffde9"); d=ImageDraw.Draw(im)
        d.rectangle((0,0,WIDTH,150),fill="#35b35f")
        logo=ASSETS/"branding"/"fpl_vortex_full.png"
        if logo.is_file():
            with Image.open(logo) as image: paste_contain(im,image,(20,12,170,85))
        fit(d,(185,20),"FPL VORTEX • INJURY & SUSPENSION",WIDTH-205,44,True,"#092030")
        fit(d,(25,99),f"GW{gw}  |  New official updates  |  {now.astimezone(ET):%d %b %I:%M %p ET}  |  {i}/{len(pages)}",WIDTH-50,26,True,"#092030")
        y=160; last=None
        for r,lines,rh in zip(group,notes,heights):
            cat=category(r)
            if cat!=last:
                d.rectangle((0,y,WIDTH,y+49),fill="#35b35f")
                fit(d,(24,y+7),cat,WIDTH-48,32,True,"#092030")
                y+=55; last=cat
            d.rounded_rectangle((18,y,WIDTH-18,y+rh-7),radius=13,fill="#fffde9",outline="#b6bda8",width=2)
            photo=photos[r["state"]]
            if photo is not None: paste_contain(im,photo,(24,y+9,155,y+rh-12))
            fit(d,(165,y+8),r["player"],WIDTH-500,36,True)
            cost=f"£{r['cost']/10:.1f}m" if type(r.get("cost")) is int else "Price —"
            fit(d,(165,y+53),f"{r['club']}  •  {r['position']}  •  {cost}",WIDTH-500,27,True,"#18271f")
            own=ownership(r)
            own_label=f"OWN {own:.1f}%" if own>=0 else "OWN —"
            fit(d,(WIDTH-300,y+11),own_label,275,27,True)
            chance=r.get("chance")
            detail="Available" if r["status"]=="a" else f"Chance {chance}%" if type(chance) is int else "Chance not stated"
            fit(d,(WIDTH-300,y+49),detail,275,24,True,COLORS[cat])
            for j,line in enumerate(lines): d.text((165,y+94+j*32),line,font=font(27),fill="#15261b")
            fdr=r.get("fdr")
            if fdr is not None:
                fit(d,(WIDTH-155,y+80),f"FDR {fdr}/5",130,22,True)
            y+=rh
        d.rectangle((0,height-55,WIDTH,height),fill="#c9f1ca")
        fit(d,(25,height-43),"Official FPL data • Changed statuses only • Availability does not guarantee a start",WIDTH-50,24,True,"#092030")
        path=Path(root)/f"availability-{i}.png"; im.save(path,optimize=True); paths.append(path)
    counts={k:sum(category(r)==k for r in rows) for k in GROUPS}
    lead=max(rows,key=ownership)
    caption=(f"GW{gw} team news: {len(rows)} new FPL updates — {counts[GROUPS[0]]} injury/unavailable, "
             f"{counts[GROUPS[1]]} suspended, {counts[GROUPS[2]]} doubts, {counts[GROUPS[3]]} back available. "
             "Check bench cover and minutes before using a transfer.\n\n#FPL #FPLTeamNews #PremierLeague")
    # The date is genuine edition evidence, not a random variation.
    caption=f"{now.astimezone(ET):%d %b} | "+caption
    return paths,caption
