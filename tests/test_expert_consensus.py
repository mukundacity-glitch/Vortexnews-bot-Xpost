from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import pytest
from src.expert_consensus import validate_feed, weekly_candidate, caption
from src.central_scheduler import Candidate,plan

CFG=json.loads(Path("config/expert_consensus.json").read_text())
NOW=datetime(2026,10,6,12,tzinfo=timezone.utc)
EVENT={"id":4,"deadline_time":"2026-10-06T18:00:00Z"}
B={"events":[EVENT],"teams":[{"id":1,"name":"Example","short_name":"EX"}],
   "elements":[{"id":10,"team":1,"element_type":3,"web_name":"Example Player","now_cost":65,
                "transfers_in_event":120,"transfers_out_event":20}]}
P={"complete":True,"gameweek":4,"deadline_time":EVENT["deadline_time"],"updated_at":NOW.isoformat(),
   "expert_count":12,"rows":[{"player_id":10,"team_id":1,"position":"MID","buy":8,"sell":2,"hold":5,"avoid":1}]}


def test_valid_and_missing_counts():
    d=validate_feed(P,B,EVENT,NOW,CFG)
    assert d["rows"][0]["net"]==100
    assert d["rows"][0]["price"]==6.5
    assert d["rows"][0]["buy"]==8
    assert "Source:" in caption(d)
    with pytest.raises(ValueError):
        validate_feed({**P,"complete":False},B,EVENT,NOW,CFG)
    with pytest.raises(ValueError):
        validate_feed({**P,"rows":[{**P["rows"][0],"avoid":None}]},B,EVENT,NOW,CFG)
    with pytest.raises(ValueError):
        validate_feed(P,B,EVENT,NOW+timedelta(days=2),CFG)


def test_before_press_and_duplicate():
    w=[{"window_id":"first","event_id":4,"reference_type":"fpl_deadline"}]
    p=[{"window_id":"first","scheduled_at":"2026-10-06T16:30:00Z"}]
    policy={"minimum_gap_minutes":20}
    c=weekly_candidate(B,EVENT,w,p,{},NOW,"snap",policy,CFG)
    assert c.ready_at.isoformat()=="2026-10-06T15:50:00+00:00"
    press=Candidate("press_conference","first",c.ready_at+timedelta(minutes=40),c.ready_at+timedelta(hours=1),"snap")
    rows=plan([c,press],now=NOW)
    assert rows[1]["scheduled_at"]==c.ready_at.isoformat()
    assert plan([c],now=NOW,published=[(c.key,NOW)])[0]["status"]=="duplicate_or_unresolved"
    assert weekly_candidate(B,EVENT,w,p,{},NOW+timedelta(hours=5),"snap",policy,CFG) is None


def test_native_preview(tmp_path,monkeypatch):
    from PIL import Image
    from src.rendering import expert_consensus as render
    monkeypatch.setattr(render,"player_asset",lambda p:None)
    monkeypatch.setattr(render,"resolve_club_logo",lambda *a,**k:None)
    output=render.render(validate_feed(P,B,EVENT,NOW,CFG),B,"America/New_York",tmp_path,fixture=True)
    with Image.open(output) as im:
        assert im.size==(3840,2160)
        assert im.getpixel((0,0))==(246,245,250)
    with Image.open(output) as im:
        im.verify()


def test_polling_delay_still_safe():
    w=[{"window_id":"first","event_id":4,"reference_type":"fpl_deadline"}]
    p=[{"window_id":"first","scheduled_at":"2026-10-06T16:30:00Z"}]
    policy={"minimum_gap_minutes":20}
    late=datetime(2026,10,6,16,0,tzinfo=timezone.utc)
    c=weekly_candidate(B,EVENT,w,p,{},late,"snap",policy,CFG)
    assert plan([c],now=late)[0]["scheduled_at"]==late.isoformat()
    assert weekly_candidate(B,EVENT,w,p,{},late+timedelta(minutes=11),"snap",policy,CFG) is None
