from datetime import datetime, timezone
import json
from pathlib import Path
import pytest
from src.players_to_consider import select, fixture_strip, morning_candidate, transfer_observation, validate, caption
from src.central_scheduler import Candidate, plan

CFG=json.loads(Path("config/players_to_consider.json").read_text())
NOW=datetime(2026,10,6,12,tzinfo=timezone.utc)
POL={"timezone":"America/New_York","daytime_start":"08:00"}


def sample():
    b={"events":[{"id":3,"is_current":True,"deadline_time":"2026-10-03T12:00:00Z"},
                 {"id":4,"deadline_time":"2026-10-06T18:00:00Z"},
                 {"id":5,"deadline_time":"2026-10-13T18:00:00Z"},
                 {"id":6,"deadline_time":"2026-10-20T18:00:00Z"}],
       "teams":[{"id":1,"name":"Example","short_name":"EX"},{"id":2,"name":"Other","short_name":"OT"}],
       "elements":[]}
    for pos in range(1,5):
        for team in (1,2):
            pid=pos*10+team
            b["elements"].append({"id":pid,"team":team,"element_type":pos,"web_name":f"Player {pid}",
               "now_cost":60,"minutes":700,"ep_next":"7" if team==1 else "2","form":"6" if team==1 else "2",
               "expected_goal_involvements":"3" if team==1 else "0.1","selected_by_percent":"10",
               "status":"a" if team==1 else "i","chance_of_playing_next_round":None if team==1 else 0,
               "transfers_in_event":100 if team==1 else 0,"transfers_out_event":100 if team==2 else 0})
    f=[{"id":1,"event":4,"team_h":1,"team_a":2,"team_h_difficulty":2,"team_a_difficulty":4,"kickoff_time":"2026-10-06T19:30:00Z"},
       {"id":2,"event":4,"team_h":2,"team_a":1,"team_h_difficulty":4,"team_a_difficulty":2,"kickoff_time":"2026-10-08T19:30:00Z"},
       {"id":3,"event":6,"team_h":1,"team_a":2,"team_h_difficulty":2,"team_a_difficulty":4,"kickoff_time":"2026-10-20T19:30:00Z"}]
    return b,f


def test_selection_and_doubles_blanks():
    b,f=sample()
    _,counts,basis=transfer_observation({},b,NOW,POL["timezone"])
    assert "GW totals" in basis
    pairs,missing=select(b,f,4,counts,CFG)
    assert not missing and len(pairs)==4
    assert {p["in"]["position"] for p in pairs}=={"GKP","DEF","MID","FWD"}
    assert all(p["in"]["available"] and not p["out"]["available"] for p in pairs)
    strip=fixture_strip(1,[4,5,6],f,CFG)
    assert len(strip[0]["fixtures"])==2 and strip[1]["fixtures"]==[]
    assert len(caption(pairs,4))<=280
    b["elements"][0]["now_cost"]=61
    with pytest.raises(ValueError):
        validate(pairs,b,CFG)


def test_insufficient_pairs_fail_closed():
    b,f=sample()
    b["elements"][0]["status"]="i"
    _,counts,_=transfer_observation({},b,NOW,POL["timezone"])
    with pytest.raises(ValueError,match="fewer"):
        select(b,f,4,counts,CFG)


def test_daily_baseline_and_collision():
    b,_=sample()
    prior,_,_=transfer_observation({},b,datetime(2026,10,5,12,tzinfo=timezone.utc),POL["timezone"])
    b["elements"][0]["transfers_in_event"]+=7
    state,counts,basis=transfer_observation({"players_transfers":prior},b,NOW,POL["timezone"])
    assert counts["11"]==[7,0] and state["baseline"] is not None and "previous-day" in basis
    deadline=datetime(2026,10,6,18,tzinfo=timezone.utc)
    c,note=morning_candidate(NOW,deadline,"snap",POL,CFG)
    assert "adjusted" in note
    press=Candidate("press_conference","p",c.ready_at,c.expires_at,"snap")
    price=Candidate("price_change","q",c.ready_at,c.expires_at,"snap")
    proj=Candidate("projected_goals","r",c.ready_at,c.expires_at,"snap")
    rows=plan([price,c,press,proj],now=NOW)
    assert [r["post_type"] for r in rows]==["press_conference","projected_goals","players_to_consider","price_change"]
    assert rows[2]["scheduled_at"]=="2026-10-06T12:40:00+00:00"
    assert plan([c],now=NOW,published=[(c.key,NOW)])[0]["status"]=="duplicate_or_unresolved"


def test_render_eight_cards_missing_assets(tmp_path,monkeypatch):
    from PIL import Image
    from src.rendering import players_to_consider as renderer
    from src.rendering.layout import CANVAS
    b,f=sample()
    _,counts,basis=transfer_observation({},b,NOW,POL["timezone"])
    pairs,missing=select(b,f,4,counts,CFG)
    monkeypatch.setattr(renderer,"resolve_club_logo",lambda *a,**k:None)
    monkeypatch.setattr(renderer,"player_asset",lambda *a,**k:None)
    path=renderer.render(pairs,missing,b,4,NOW.isoformat(),POL["timezone"],basis,tmp_path)
    with Image.open(path) as image:
        assert image.size==CANVAS
        image.verify()


def test_ignore_unused_cheap_comparison_and_prefer_relevant_sold_player():
    b,f=sample()
    unused={**b["elements"][1],"id":99,"web_name":"Unused reserve","status":"a",
            "chance_of_playing_next_round":None,"minutes":0,"now_cost":40,
            "transfers_out_event":99999}
    b["elements"].append(unused)
    _,counts,_=transfer_observation({},b,NOW,POL["timezone"])
    pairs,_=select(b,f,4,counts,CFG)
    assert all(p["out"]["id"]!=99 for p in pairs)
