"""Create an unapproved day-review graphic only from completed official fixtures."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
import argparse, hashlib, json, os, re, textwrap
from PIL import Image,ImageDraw,ImageFont,ImageChops
import fpl_calendar as cal
from post_drafts import image_for
from caption_policy import validate_caption
ROOT=Path(__file__).resolve().parent
def read(p):return json.loads(p.read_text(encoding='utf-8'))

def review_data(window,bootstrap,fixtures,picks,live,now):
    """Best/worst are raw fixture points among owned starting players, not captain multiplied."""
    if not window["eligible"] or window["scheduled_matches"]<2:
        raise ValueError("Fewer than two scheduled matches: skip review")
    teams={t['id']:t for t in bootstrap['teams']}
    def ident(f):return (teams[f['team_h']]['name'],teams[f['team_a']]['name'],cal.utc(f['kickoff_time']))
    expected={(m['home'],m['away'],cal.utc(m['kickoff_utc'])) for m in window['matches']}
    actual=[f for f in fixtures if f.get('event')==window['gw'] and f.get('kickoff_time') and ident(f) in expected]
    if len(actual)!=len(expected):raise ValueError('Fixture moved or postponed: refresh before review')
    completed=[f for f in actual if f.get('finished') or f.get('finished_provisional')]
    if len(completed)<2:raise ValueError('Fewer than two matches actually completed: skip review')
    if len(completed)!=len(actual):raise ValueError('Last match has not completed: no day review yet')
    fixture_ids={f['id'] for f in completed}
    provisional=not all(f.get('finished') for f in completed)
    event=next((e for e in bootstrap['events'] if e['id']==window['gw']),None)
    provisional=provisional or not bool(event and event.get('data_checked'))
    players={p['id']:p for p in bootstrap['elements']}; returns={e['id']:e for e in live['elements']}
    rows=[]
    for q in picks['picks']:
        if q.get('position',16)>11 or q.get('multiplier',0)<=0:continue
        p=players.get(q['element']); e=returns.get(q['element'])
        if not p or not e:continue
        detail=[x for x in e.get('explain',[]) if x.get('fixture') in fixture_ids]
        if not detail:continue
        stats=[s for x in detail for s in x.get('stats',[])]
        if not stats or any(type(s.get('points')) is not int for s in stats):continue
        pts=sum(s['points'] for s in stats);t=teams[p['team']]
        rows.append(dict(id=p['id'],name=p['web_name'],club=t['name'],photo=p['photo'],team_code=t['code'],points=pts))
    if not rows:raise ValueError('No verified player returns for the selected match day')
    rows.sort(key=lambda r:(-r['points'],r['id']))
    history=picks.get('entry_history') or {}
    if history.get('event')!=window['gw']:raise ValueError('Manager points are for the wrong gameweek')
    pts=history.get('points'); pts=pts if type(pts) is int else None
    return dict(best=rows[0],worst=rows[-1],points_so_far=pts,completed_matches=len(completed),provisional=provisional,
                same_best_worst=len(rows)==1,raw_player_points=True,as_of_utc=cal.stamp(now))

def render(window,data,inputs):
    if not inputs.get('mistake') or not inputs.get('take'):
        raise ValueError('Ask the manager for biggest mistake and take before generating')
    cfg=cal.read_config(ROOT); label=f"{cfg['label_order']['day_review']}/{cfg['label_total'] or 'xx'}"
    day=window['day_name'] if cfg['use_day_names'] else f"Match Day {window['match_day_number']}"
    points=data['points_so_far'] if data['points_so_far'] is not None else inputs.get('my_points')
    if points is not None and type(points) is not int:raise ValueError('Points must be verified integer')
    line=f'{points} GW points so far.' if points is not None else 'GW points not verified.'
    line+= ' Provisional.' if data['provisional'] else ''
    template=ROOT/'templates/day_review'
    pattern=(template/'caption.md').read_text().strip()
    best=data['best'];worst=data['worst']
    question=inputs.get('question') or 'Which pick would you change?'
    if not question.endswith('?'):raise ValueError('Question required')
    caption=inputs.get('caption_override') or pattern.format(gw=window['gw'],day=day,points_line=line,best=f"{best['name']} ({best['points']} pts)",worst=(f"{worst['name']} ({worst['points']} pts)" if not data['same_best_worst'] else "not enough returns to compare"),mistake=inputs['mistake'],question=question)
    validate_caption(caption)
    tags=f"#FPL #FantasyPremierLeague #GW{window['gw']}"
    if not caption.endswith(tags) or not caption[:-len(tags)].rstrip().endswith('?') or re.search(r'https?://|www\.',caption,re.I) or sum(ord(c)>0x1F000 for c in caption)>2:raise ValueError('Caption policy failed')
    if data['provisional'] and 'provisional' not in caption.casefold():raise ValueError('Caption must disclose provisional points')
    # Last-30 supplied verified post history; missing is a hard gate, not a fake check.
    previous=inputs.get('last_30_captions')
    if not isinstance(previous,list):raise ValueError('Need verified last-30 post history before ready-to-schedule review')
    from difflib import SequenceMatcher
    if not all(isinstance(s,str) for s in previous) or any(SequenceMatcher(None,caption.casefold(),s.casefold()).ratio()>=0.85 for s in previous[-30:]):raise ValueError('Caption too similar to recent post or invalid history')
    layout=read(template/'layout.json'); base=(template/layout['base']).resolve(); raw=base.read_bytes()
    im=Image.open(base).convert('RGB');start=im.copy();assert list(im.size)==layout['size'];d=ImageDraw.Draw(im)
    zones=layout['zones'];bounds=[]
    for z in zones.values():
        r=(z['x'],z['y'],z['x']+z['w'],z['y']+z['h']);p=layout['safe_panel']
        assert p[0]<=r[0]<r[2]<=p[0]+p[2] and p[1]<=r[1]<r[3]<=p[1]+p[3]
        assert not any(r[0]<s[2] and s[0]<r[2] and r[1]<s[3] and s[1]<r[3] for s in bounds);bounds.append(r)
    def text(s,x,y,w,h,size,color='#102644'):
        for fs in range(size,26,-1):
            font=ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',fs)
            bb=d.textbbox((0,0),s,font=font)
            if bb[2]-bb[0]<=w and bb[3]-bb[1]<=h:
                d.text((x-bb[0],y-bb[1]),s,font=font,fill=color);return
        raise ValueError('Text does not fit: '+s)
    def zt(k,t,c='#102644'):
        z=zones[k];text(t,z['x'],z['y'],z['w'],z['h'],z['font_size'],c)
    accent=layout['palette']['accent']
    zt('title',f'GW{window["gw"]} {day.upper()} REVIEW');zt('label',label,'#354963')
    zt('summary',line+'  '+f'{data["completed_matches"]} matches completed',accent)
    images=[]
    def paste(img,x,y,w,h):
        if img:
            img.thumbnail((w,h),Image.Resampling.LANCZOS);im.paste(img,(x+(w-img.width)//2,y+(h-img.height)//2),img)
    for key,r,heading in [('best',best,'BEST RETURN'),('worst',worst,'BIGGEST MISS')]:
        z=zones[key];x,y,w,h=(z[k] for k in ('x','y','w','h'))
        d.rounded_rectangle((x,y,x+w-1,y+h-1),radius=24,fill=layout['palette']['card'],outline=layout['palette']['outline'],width=3)
        if key=='worst' and data['same_best_worst']:
            text('NOT ENOUGH RETURNS TO COMPARE',x+30,y+50,w-60,100,40,accent);continue
        photo=image_for('players',r,cfg['use_player_images']);badge=image_for('teams',r,cfg['use_player_images'])
        paste(photo,x+25,y+25,220,220);paste(badge,x+w-110,y+18,85,85);lead=x+(260 if photo else 25)
        text(heading,lead,y+27,w-(lead-x)-135,48,35,accent)
        text(r['name']+'  •  '+r['club'],lead,y+95,w-(lead-x)-125,75,48)
        text(f"{r['points']} FPL points",lead,y+190,w-(lead-x)-30,60,46,accent)
        images.append({'player_id':r['id'],'photo':photo is not None,'badge':badge is not None})
    z=zones['take'];x,y,w,h=(z[k] for k in ('x','y','w','h'))
    text('MY MISTAKE',x,y,w,45,34,accent);text(inputs['mistake'],x,y+51,w,45,34)
    text('MY TAKE',x,y+105,w,45,34,accent);text(inputs['take'],x,y+155,w,55,34)
    zt('footer','Official FPL API • raw player points; captain multiplier excluded','#354963')
    mask=Image.new('L',im.size);md=ImageDraw.Draw(mask)
    for r in bounds:md.rectangle((r[0],r[1],r[2]-1,r[3]-1),fill=255)
    assert not ImageChops.multiply(ImageChops.difference(im,start),Image.merge('RGB',[ImageChops.invert(mask)]*3)).getbbox()
    assert raw==base.read_bytes()
    out=ROOT/'out'/f'gw{window["gw"]}_{window["anchor"]}_day_review.png';out.parent.mkdir(exist_ok=True);im.save(out)
    meta={**{k:v for k,v in window.items() if k!='matches'},'label':label,'caption':caption,'caption_characters':len(caption),'data':data,'images':images,'base_sha256':hashlib.sha256(raw).hexdigest(),'preview_only':True,'approved_for_publishing':False}
    out.with_suffix('.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2));return out,meta
def main():
    p=argparse.ArgumentParser();p.add_argument('--gw',type=int,required=True);p.add_argument('--day-offset',type=int,required=True);p.add_argument('--inputs',type=Path,required=True);a=p.parse_args()
    now=datetime.now(timezone.utc);inputs=read(a.inputs)
    calendar,_=cal.refresh(ROOT)
    windows=[w for w in cal.matchday_post_windows(a.gw,calendar) if w['slot']==2 and w['day_offset']==a.day_offset]
    if len(windows)!=1 or not windows[0]['eligible']:print('No review: fewer than two scheduled matches or no match day');return
    window=windows[0];entry=inputs.get('entry_id') or cal.read_config(ROOT).get('entry_id') or os.environ.get('FPL_ENTRY_ID')
    if not entry or not str(entry).isdigit():raise ValueError('Provide your FPL entry ID privately')
    b=read(ROOT/'data/raw/bootstrap-static.json');fixtures=read(ROOT/'data/raw/fixtures.json')
    picks=cal.fetch_json(cal.API+f'entry/{entry}/event/{a.gw}/picks/',attempts=1)
    live=cal.fetch_json(cal.API+f'event/{a.gw}/live/',attempts=1)
    data=review_data(window,b,fixtures,picks,live,now)
    out,meta=render(window,data,inputs);print(json.dumps(meta,ensure_ascii=False))
if __name__=='__main__': main()
