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
    s,c=observe({"fixtures":{"9":{"finished":False}},"prices":{"1":49}},F,{"1":50},NOW,POL["timezone"])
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
    s,_=observe({"fixtures":{"9":{"finished":False}}},F,{},NOW,POL["timezone"])
    rows,_=plan(s)
    b=next(r for r in rows if r["window_id"].endswith(":B"))
    assert b["scheduled_at_et"]=="2026-10-06T12:00:00-04:00"
    s["fixtures"]["9"]["first_observed_finished_et"]=(NOW+timedelta(hours=1)).isoformat()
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
