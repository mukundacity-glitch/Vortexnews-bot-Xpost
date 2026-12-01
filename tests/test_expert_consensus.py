from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import pytest
from src.expert_consensus import validate_feed, approved_feed_config, caption

CFG=json.loads(Path("config/expert_consensus.json").read_text())
NOW=datetime(2026,10,6,12,tzinfo=timezone.utc)
EVENT={"id":4,"deadline_time":"2026-10-06T18:00:00Z"}
B={"events":[EVENT],"teams":[{"id":1,"name":"Example","short_name":"EX"}],
   "elements":[{"id":10,"code":12345,"team":1,"element_type":3,"web_name":"Example Player","now_cost":65,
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


def test_native_preview(tmp_path,monkeypatch):
    from PIL import Image
    from src.rendering import expert_consensus as render
    monkeypatch.setattr(render,"player_asset",lambda *a,**k:None)
    monkeypatch.setattr(render,"resolve_club_logo",lambda *a,**k:None)
    output=render.render(validate_feed(P,B,EVENT,NOW,CFG),B,"America/New_York",tmp_path,fixture=True)
    with Image.open(output) as im:
        assert im.size==(3840,2160)
        assert im.getpixel((0,0))==(246,245,250)
    with Image.open(output) as im:
        im.verify()



def test_live_input_requires_source_permission():
    with pytest.raises(ValueError,match="disabled"):
        approved_feed_config(CFG)
    with pytest.raises(ValueError,match="permission"):
        approved_feed_config({**CFG,"enabled":True})
    assert approved_feed_config({**CFG,"enabled":True,"permission_record":"Test approval record"})["enabled"]
