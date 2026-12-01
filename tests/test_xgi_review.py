from datetime import datetime,timezone
from src.xgi_review import completed_event,build,candidate,caption
from src.central_scheduler import plan

CFG={"delay_hours":5,"earliest_et":"09:00","top_n":2}
POL={"timezone":"America/New_York","daytime_start":"08:00","daytime_end":"21:00"}
NOW=datetime(2026,10,6,12,tzinfo=timezone.utc)
E={"id":3,"finished":True,"deadline_time":"2026-10-03T12:00:00Z"}
B={"events":[E,{"id":4,"deadline_time":"2026-10-07T18:00:00Z"}],
   "teams":[{"id":1,"short_name":"EX"}],
   "elements":[{"id":i,"team":1,"web_name":f"Player {i}","minutes":400,
                "expected_goal_involvements":str(i),"goals_scored":i,"assists":1} for i in range(1,4)]}
F=[{"id":1,"event":3,"finished":True},{"id":2,"event":4,"finished":False}]


def test_completed_and_top_players():
    assert completed_event(B,F)==E
    assert completed_event(B,[F[0],{**F[1],"started":True}]) is None
    d=build(B,E,CFG)
    assert [r["id"] for r in d["rows"]]==[3,2]
    assert d["rows"][0]["delta"]==1
    assert "#FPL" in caption(d)


def test_five_hour_delay_night_and_duplicate():
    c,note=candidate(B,E,{},NOW,"snap",POL,CFG)
    assert c is None and "historical" in note
    c,_=candidate(B,E,{"event_finish_et":{"3":"2026-10-06T01:00:00Z"}},NOW,"snap",POL,CFG)
    assert c.ready_at.isoformat()=="2026-10-06T09:00:00-04:00"
    assert plan([c],now=NOW,published=[(c.key,NOW)])[0]["status"]=="duplicate_or_unresolved"
    c,_=candidate(B,E,{"event_finish_et":{"3":"2026-10-06T14:00:00Z"}},NOW,"snap",POL,CFG)
    assert c.ready_at.isoformat()=="2026-10-06T15:00:00-04:00"


def test_headshot_chart(tmp_path,monkeypatch):
    from PIL import Image
    from src.rendering import xgi_review
    monkeypatch.setattr(xgi_review,"player_asset",lambda p:None)
    out=xgi_review.render(build(B,E,CFG),B,NOW.isoformat(),POL["timezone"],tmp_path)
    with Image.open(out) as im:
        assert im.size==(3840,2160)
        im.verify()
