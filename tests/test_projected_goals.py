from datetime import datetime, timedelta, timezone
import pytest
from src.projected_goals import devig, total_rate, sideline_rows, injury_context, solio_check
from src.projected_schedule import observe, combined_plan

NOW=datetime(2026,10,6,12,tzinfo=timezone.utc)
CFG={"max_model_age_hours":24,"max_market_age_minutes":30,"injury_risk_lambda":.12,"max_injury_lambda":.35,
     "post_a_gap_minutes":20,"post_b_delay_hours":4,"deadline_safety_buffer_minutes":10,"preferred_next_morning":"09:00"}
POL={"timezone":"America/New_York","daytime_start":"08:00","daytime_end":"21:00","minimum_gap_minutes":20}
B={"events":[{"id":1,"is_current":True,"deadline_time":"2026-10-03T12:00:00Z"},
             {"id":2,"is_next":True,"deadline_time":"2026-10-06T18:00:00Z"}],
   "teams":[{"id":1,"name":"Example","short_name":"EX"},{"id":2,"name":"Other","short_name":"OT"}],
   "elements":[{"team":1,"element_type":1,"minutes":900,"status":"i"}]}
F=[{"id":9,"event":1,"finished":True},
   {"id":10,"event":2,"team_h":1,"team_a":2,"finished":False,"kickoff_time":"2026-10-06T19:30:00Z"}]
W=[{"window_id":"first","event_id":2,"reference_type":"fpl_deadline","cutoff_utc":"2026-10-06T18:00:00Z"}]
P=[{"window_id":"first","status":"preview_only","scheduled_at":"2026-10-06T16:30:00Z"}]


def test_devig():
    assert sum(devig([1.9,1.9]))==pytest.approx(1)
    assert total_rate(.5)==pytest.approx(2.674,abs=.01)


def payload():
    return {"gameweek":2,"generated_at":NOW.isoformat(),"rows":[
        {"fixture_id":10,"gameweek":2,"kickoff_time":F[1]["kickoff_time"],"was_home":True,
         "club":"Example","opponent":"Other","lambda_home":1.5,"lambda_away":1.2,
         "p_cs_home":.3,"p_cs_away":.22,"rates_source":"odds"}]}


def test_market_label_and_reject_bad_data():
    data=payload()
    result=sideline_rows(data,B,F,2,NOW,CFG)
    assert result["heading"]=="Market-Based Projections"
    assert injury_context(result,B,CFG)["rows"][0]["adjusted_cs_home"] is None
    data["rows"][0]["rates_source"]="model"
    with pytest.raises(ValueError):
        sideline_rows(data,B,F,2,NOW,CFG)


def test_solio_matched_only():
    result=sideline_rows(payload(),B,F,2,NOW,CFG)
    solio={"gameweek":2,"generatedAt":NOW.isoformat(),"bestCleanSheets":[
        {"team":"Example","fixtures":[{"opponent":"OT","isHome":True}],"prGoalsFor":1.6,"csProb":.31}]}
    assert solio_check(solio,result,B,2,NOW,CFG)["status"]=="compared"


def test_observe_no_backdating():
    s,c=observe({},F,{"1":50},NOW,POL["timezone"])
    assert s["fixtures"]["9"]["first_observed_finished_et"] is None
    s,c=observe({"fixtures":{"9":{"finished":False,"event":1}},"prices":{"1":49}},F,{"1":50},NOW,POL["timezone"])
    assert c==["1"] and s["fixtures"]["9"]["first_observed_finished_et"].endswith("-04:00")


def plan(state, now=NOW, b=B, changes=()):
    return combined_plan(b,F,W,P,state,now=now,snapshot_id="one",policy=POL,cfg=CFG,data_event=2,changes=changes)


def test_a_gap_and_conditional():
    s,_=observe({},F,{},NOW,POL["timezone"])
    rows,reasons=plan(s)
    a=next(r for r in rows if r["window_id"].endswith(":A"))
    assert a["scheduled_at_et"]=="2026-10-06T12:50:00-04:00"
    assert any("conditional" in r["reason"] for r in reasons)


def test_b_delay_and_midweek():
    s,_=observe({"fixtures":{"9":{"finished":False,"event":1}}},F,{},NOW,POL["timezone"])
    rows,_=plan(s)
    b=next(r for r in rows if r["window_id"].endswith(":B"))
    assert b["scheduled_at_et"]=="2026-10-06T12:00:00-04:00"
    s["event_finish_et"]["1"]=(NOW+timedelta(hours=1)).isoformat()
    rows,reasons=plan(s)
    assert not any(r["window_id"].endswith(":B") for r in rows)
    assert any("midweek" in r["reason"] for r in reasons)


def test_deadline_change_skips_a():
    s,_=observe({},F,{},NOW,POL["timezone"])
    b={**B,"events":[B["events"][0],{**B["events"][1],"deadline_time":"2026-10-06T16:55:00Z"}]}
    rows,_=plan(s,b=b)
    assert not any(r["window_id"].endswith(":A") for r in rows)


def test_actual_receipt_duplicate_and_gap():
    s,_=observe({},F,{},NOW,POL["timezone"])
    rows,_=plan(s)
    a=next(r for r in rows if r["window_id"].endswith(":A"))
    s["receipts"]=[{"key":"projected_goals:"+a["window_id"],"confirmed":True,"delivered_at_et":a["scheduled_at_et"]}]
    rows,_=plan(s)
    assert next(r for r in rows if r["window_id"].endswith(":A"))["status"]=="duplicate_or_unresolved"


def test_night_and_price_collision():
    s,_=observe({"fixtures":{"9":{"finished":False,"event":1}}},F,{},NOW,POL["timezone"])
    s["event_finish_et"]["1"]="2026-10-06T03:00:00Z"
    rows,reasons=plan(s)
    b=next(r for r in rows if r["window_id"].endswith(":B"))
    assert b["scheduled_at_et"]=="2026-10-06T09:00:00-04:00"
    assert any("night shift" in r["reason"] for r in reasons)
    s["price_change_observed_et"]="2026-10-06T12:30:00-04:00"
    rows,_=plan(s,now=datetime(2026,10,6,16,30,tzinfo=timezone.utc),changes=["1"])
    price=next(r for r in rows if r["post_type"]=="price_change")
    assert price["scheduled_at_et"]=="2026-10-06T13:10:00-04:00"


def test_dst_and_injury_sensitivity():
    from src.projected_schedule import et
    assert et(datetime(2026,1,2,15,tzinfo=timezone.utc),POL["timezone"]).endswith("-05:00")
    assert et(NOW,POL["timezone"]).endswith("-04:00")
    result=sideline_rows(payload(),B,F,2,NOW,CFG)
    result["raw_market"]=True
    row=injury_context(result,B,CFG)["rows"][0]
    assert 0<row["adjusted_cs_home"]<row["cs_home"]


def test_scoreline_and_missing_movement():
    from src.rendering.projected_goals import scorelines, delta_text
    rows = scorelines({"goals_home":1.5,"goals_away":1.2})
    assert len(rows)==3 and rows[0][:2]==(1,1)
    assert rows[0][2]>=rows[1][2]>=rows[2][2]
    assert delta_text(None)=="—"
    assert delta_text(.025,True)=="+2.5 pp"


def test_reference_layout_render(tmp_path, monkeypatch):
    from PIL import Image
    from src.rendering import projected_goals as renderer
    from src.rendering.layout import CANVAS
    monkeypatch.setattr(renderer,"resolve_club_logo",lambda *a,**k:Image.new("RGBA",(80,80),(255,255,255,255)))
    result=sideline_rows(payload(),B,F,2,NOW,CFG)
    paths=renderer.render(result,B,2,POL["timezone"],tmp_path)
    assert len(paths)==1
    with Image.open(paths[0]) as image:
        assert image.size==CANVAS
        image.verify()
    monkeypatch.setattr(renderer,"resolve_club_logo",lambda *a,**k:None)
    with pytest.raises(ValueError,match="crest"):
        renderer.render(result,B,2,POL["timezone"],tmp_path)
