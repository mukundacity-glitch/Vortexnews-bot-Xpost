"""Read-only canonical forecast + calendar driven watchlist preview. No publication."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import argparse, hashlib, json, math, re
from concurrent.futures import ThreadPoolExecutor
from PIL import Image, ImageDraw, ImageFont, ImageChops
import fpl_calendar as cal
from post_drafts import image_for,select_players
from caption_policy import validate_caption
ROOT=Path(__file__).resolve().parent
def read(p): return json.loads(p.read_text(encoding='utf-8'))
def choose(calendar,bootstrap,fixtures,edition,consumer,now,inputs=None):
    # The existing consumer validator is the only forecast validation path.
    gw,_,_,receipt=select_players(calendar,bootstrap,edition,consumer,now)
    zone=cal.ZoneInfo(calendar['timezone'])
    official=cal.normalize(bootstrap,fixtures,zone,now)
    fresh=next(r for r in official['gameweeks'] if r['gw']==gw['gw'])
    if fresh['fpl_deadline_utc']!=gw['fpl_deadline_utc'] or fresh['matches']!=gw['matches']:
        raise ValueError('Deadline or fixture moved; refresh calendar and review before drafting')
    window,games=cal.live_watchlist_window(gw['gw'],calendar,now=now,day_offset=(inputs or {}).get('day_offset'))
    teams={t['id']:t for t in bootstrap['teams']}; player={p['id']:p for p in bootstrap['elements']}; byname={t['name']:t for t in teams.values()}
    matchups={}
    for m in games:
        matchups.setdefault(m['home'],[]).append(byname[m['away']]['short_name']+' (H)')
        matchups.setdefault(m['away'],[]).append(byname[m['home']]['short_name']+' (A)')
    def metric(n):
        return {r['player_id']:r['value'] for r in read(edition/'metrics'/(n+'.json'))['rows'] if r['gameweek']==gw['gw'] and r['coverage']=='complete' and type(r['value']) in (int,float) and math.isfinite(r['value'])}
    points,mins=metric('xpts'),metric('xmins')
    ranked=[]
    for i,v in sorted(points.items(),key=lambda a:(-a[1],a[0])):
        p=player.get(i)
        if not p or p['status']!='a' or i not in mins:continue
        t=teams[p['team']]
        if t['name'] not in matchups:continue
        try: ownership=float(p['selected_by_percent'])
        except (ValueError,TypeError,KeyError):continue
        if not 0<=ownership<=100:continue
        ranked.append(dict(id=i,name=p['web_name'],club=t['name'],club_short=t['short_name'],position=p['element_type'],photo=p['photo'],team_code=t['code'],fixtures=matchups[t['name']],ownership=ownership,xpts=v,xmins=mins[i]))
    if len(ranked)<2:raise ValueError('Incomplete canonical match-day coverage')
    ids=(inputs or {}).get('player_ids',[])
    if ids:
        if len(ids)!=2 or len(set(ids))!=2:raise ValueError('Choose exactly two distinct players')
        by_id={r['id']:r for r in ranked}
        if not all(i in by_id for i in ids):raise ValueError('Player not eligible for the selected match day')
        if not (inputs or {}).get('caption_override') or not all(str(i) in (inputs or {}).get('reasons',{}) for i in ids):
            raise ValueError('Custom selections require a verified caption and a reason for each player')
        rows=[by_id[i] for i in ids]
    else:rows=ranked[:2]
    return gw,window,games,rows,receipt
def render(gw,window,games,rows,receipt,inputs):
    template=ROOT/'templates/live_watchlist'; layout=read(template/'layout.json'); base=(template/layout['base']).resolve(); raw=base.read_bytes()
    im=Image.open(base).convert('RGB');start=im.copy();assert list(im.size)==layout['size'];d=ImageDraw.Draw(im)
    zone=cal.timezone_from_config(ROOT);kick=cal.utc(window['kickoff_utc']).astimezone(zone);date=kick.date()
    label='5/xx'; cfg=cal.read_config(ROOT); mapping=cfg.get('label_order') or {'live':5}; label=f'{mapping["live"]}/{cfg.get("label_total") or "xx"}'
    if not re.fullmatch(r'[1-9][0-9]*/(?:xx|[1-9][0-9]*)',label):raise ValueError('Invalid series label')
    if len(games)==1:match=f'{games[0]["home"]} host {games[0]["away"]}'
    else:match=f'{len(games)} fixtures feature'
    a,b=rows
    # Caption is deterministic per inputs and fails closed on unsupported lengths.
    pattern=(template/'caption.md').read_text().strip()
    reason_lines=['One attacking route, one defensive route to returns.','Two forecast-backed options with different roles.','Projected points are an estimate, not a promise.']
    if a['position']==b['position']: reason_lines=reason_lines[1:]
    values=dict(gw=gw['gw'],match=match,kickoff=kick.strftime('%I:%M %p').lstrip('0'),player1=a['name'],player2=b['name'],xpts1=f'{a["xpts"]:.2f}',xpts2=f'{b["xpts"]:.2f}')
    captions=[pattern.format(**values,reason_line=s) for s in reason_lines]
    caption=inputs.get('caption_override')
    if caption is None:caption=next((s for s in captions if 270<=len(s)<=280),None)
    if not caption:raise ValueError('Supply a 270–280 character caption override')
    validate_caption(caption)
    if not caption.endswith(f'#FPL #FantasyPremierLeague #GW{gw["gw"]}') or re.search(r'https?://|www\.',caption,re.I) or sum(ord(ch)>0x1f000 for ch in caption)>2:raise ValueError('Caption policy failed')
    zones=layout['zones'];bounds=[]
    for z in zones.values():
        r=(z['x'],z['y'],z['x']+z['w'],z['y']+z['h'])
        p=layout['safe_panel'];assert p[0]<=r[0]<r[2]<=p[0]+p[2] and p[1]<=r[1]<r[3]<=p[1]+p[3]
        assert not any(r[0]<s[2] and s[0]<r[2] and r[1]<s[3] and s[1]<r[3] for s in bounds);bounds.append(r)
    navy='#102644';muted='#354963';accent=layout['palette']['accent']
    def text(s,x,y,w,h,size,color=navy,bold=True,minsize=28):
        for fs in range(size,minsize-1,-1):
            font=ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans'+('-Bold' if bold else '')+'.ttf',fs);bb=d.textbbox((0,0),s,font=font)
            if bb[2]-bb[0]<=w and bb[3]-bb[1]<=h:
                d.text((x-bb[0],y-bb[1]),s,font=font,fill=color);return
        raise ValueError('Text does not fit: '+s)
    def zone_text(k,s,color=navy):
        z=zones[k];text(s,z['x'],z['y'],z['w'],z['h'],z['font_size'],color,minsize=24)
    day_text=window["day_name"].upper() if cfg.get("use_day_names",True) else f"MATCH DAY {window['match_day_number']}"
    zone_text('title',f'GW{gw["gw"]} {day_text} WATCHLIST');zone_text('label',label,muted)
    zone_text('kickoff','FIRST KICKOFF  •  '+kick.strftime('%a %b %d, %I:%M %p %Z'),accent)
    enabled=cal.read_config(ROOT)['use_player_images']
    def assets(r): return image_for('players',r,enabled),image_for('teams',r,enabled)
    with ThreadPoolExecutor(max_workers=2) as ex:images=list(ex.map(assets,rows))
    def paste(photo,x,y,w,h):
        if photo:
            photo.thumbnail((w,h),Image.Resampling.LANCZOS);im.paste(photo,(x+(w-photo.width)//2,y+(h-photo.height)//2),photo)
    for i,(r,(photo,badge)) in enumerate(zip(rows,images),1):
        z=zones[f'player{i}'];x,y,w,h=(z[k] for k in ('x','y','w','h'))
        d.rounded_rectangle((x,y,x+w-1,y+h-1),radius=28,fill=layout['palette']['panel_card'],outline=layout['palette']['outline'],width=3)
        paste(photo,x+20,y+35,280,280);paste(badge,x+w-115,y+24,90,90);lead=x+(320 if photo else 28)
        text(f'#{i}  •  MODEL WATCHLIST',lead,y+28,w-(lead-x)-130,45,34,accent)
        text(r['name'],lead,y+82,w-(lead-x)-125,70,58)
        text(r['club']+' vs '+', '.join(r['fixtures']),lead,y+165,w-(lead-x)-32,54,39)
        text(f'{r["xpts"]:.2f} xPts   |   {r["ownership"]:.1f}% owned',lead,y+230,w-(lead-x)-30,50,39,accent)
        reason=inputs.get('reasons',{}).get(str(r['id']),f'{"Highest" if i==1 else "Second-highest"} xPts today • {r["xmins"]:.0f} projected mins')
        text(reason,lead,y+300,w-(lead-x)-30,50,32,muted,False)
    z=zones['footer'];x,y,w,h=(z[k] for k in ('x','y','w','h'))
    text('WHO ARE YOU BACKING TODAY?',x,y,w,55,48,accent)
    text('xPts and minutes: MY-FPL-DATA  •  Model estimates',x,y+67,w,40,32,muted,False)
    text('Ownership, fixtures and images: official FPL API',x,y+110,w,40,29,muted,False)
    mask=Image.new('L',im.size);md=ImageDraw.Draw(mask)
    for r in bounds:md.rectangle((r[0],r[1],r[2]-1,r[3]-1),fill=255)
    if ImageChops.multiply(ImageChops.difference(im,start),Image.merge('RGB',[ImageChops.invert(mask)]*3)).getbbox():raise ValueError('Template modified outside overlay zones')
    if base.read_bytes()!=raw:raise ValueError('Base modified')
    out=ROOT/'out'/f'gw{gw["gw"]}_live_{date.isoformat()}_watchlist.png';out.parent.mkdir(exist_ok=True)
    im.save(out)
    meta={**window,'caption':caption,'caption_characters':len(caption),'label':label,'players':rows,'images':[{'player':r['name'],'photo':p is not None,'badge':b is not None} for r,(p,b) in zip(rows,images)],'forecast_sha256':receipt['forecast_sha256'],'source_run':receipt['run_id'],'base_sha256':hashlib.sha256(raw).hexdigest(),'approved_for_publishing':False,'preview_only':True}
    out.with_suffix('.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2));return out,meta
def main():
    p=argparse.ArgumentParser();p.add_argument('--edition',type=Path,required=True);p.add_argument('--consumer',type=Path,required=True);p.add_argument('--inputs',type=Path,required=True);p.add_argument('--refresh',action='store_true');args=p.parse_args()
    now=datetime.now(timezone.utc)
    try:calendar=cal.load_calendar(ROOT,now,require_fresh=False)
    except cal.CalendarError:calendar,_=cal.refresh(ROOT)
    if args.refresh or now-cal.utc(calendar['fetched_at_utc'])>timedelta(hours=6) or not (ROOT/'data/raw/bootstrap-static.json').is_file() or not (ROOT/'data/raw/fixtures.json').is_file():calendar,_=cal.refresh(ROOT)
    b=read(ROOT/'data/raw/bootstrap-static.json');f=read(ROOT/'data/raw/fixtures.json')
    inputs=read(args.inputs);data=choose(calendar,b,f,args.edition,args.consumer,now,inputs);out,meta=render(*data,inputs);print(json.dumps(meta,ensure_ascii=False))
if __name__=='__main__':main()

