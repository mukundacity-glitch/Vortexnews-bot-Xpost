from datetime import datetime,timedelta,timezone
from PIL import Image

from src.central_scheduler import new_state,observe,plan
from tools.draft_scheduler import execute

NOW=datetime(2026,12,4,17,tzinfo=timezone.utc)
DEADLINE=NOW+timedelta(hours=18)


def fixture():
    return {"bootstrap":{"events":[{"id":1,"deadline_time":"2026-08-21T17:30:00Z"},
        {"id":13,"deadline_time":(NOW-timedelta(days=4)).isoformat(),"finished":True},
        {"id":14,"deadline_time":DEADLINE.isoformat()}],"elements":[]},
        "fixtures":[{"event":13,"team_h":1,"team_a":2,"finished":True},
                    {"event":14,"team_h":1,"team_a":2,"finished":False}]}


def test_pre_deadline_jobs_and_catchup():
    state=new_state()
    snapshot=fixture()
    jobs=plan(snapshot,state,NOW)
    assert [j["kind"] for j in jobs[:3]]==["press","projected_pre","players"]
    state["done"][jobs[0]["key"]]={}
    assert "press" not in [j["kind"] for j in plan(snapshot,state,NOW)]
    assert "players" in [j["kind"] for j in plan(snapshot,state,DEADLINE-timedelta(minutes=3))]
    assert not any(j["kind"] in {"press","projected_pre","players"} for j in plan(snapshot,state,DEADLINE))


def test_post_completion_and_28h_slots():
    state=new_state()
    snapshot=fixture()
    observe(snapshot,state,NOW-timedelta(hours=6))
    kinds=[j["kind"] for j in plan(snapshot,state,NOW)]
    assert all(k in kinds for k in ("availability_after","availability_28h","projected_after","xgi"))
    assert len(state["observed_finished"])==1
    observe(snapshot,state,NOW)
    assert list(state["observed_finished"].values())==[(NOW-timedelta(hours=6)).isoformat()]


def test_failed_press_does_not_block_other_drafts(tmp_path):
    state=new_state()
    jobs=plan(fixture(),state,NOW,preview=True)
    def handler(job,directory):
        if job["kind"]=="press":
            raise ValueError("news not available")
        Image.new("RGB",(400,400),"white").save(directory/"graphic.png")
        (directory/"caption.txt").write_text("Verified draft")
    results=execute(jobs,state,tmp_path,handler,clock=lambda:NOW)
    assert [r["status"] for r in results]==["retry_required","generated","generated"]
    assert jobs[0]["key"] not in state["done"]
    assert jobs[1]["key"] in state["done"] and jobs[2]["key"] in state["done"]


def test_official_news_can_trigger_earlier_than_estimate():
    state=new_state()
    snapshot=fixture()
    before=NOW-timedelta(hours=5)
    snapshot["bootstrap"]["elements"]=[{"team":i,"news":"Official update","news_added":before.isoformat()} for i in (1,2)]
    assert "press" in [j["kind"] for j in plan(snapshot,state,before)]


def test_simultaneous_editions_coalesce(tmp_path):
    state=new_state()
    snapshot=fixture()
    observe(snapshot,state,NOW-timedelta(hours=6))
    jobs=[j for j in plan(snapshot,state,NOW) if j["kind"].startswith("availability_")]
    def handler(job,directory):
        Image.new("RGB",(400,400),"white").save(directory/"graphic.png")
        (directory/"caption.txt").write_text("Verified draft")
    assert [r["status"] for r in execute(jobs,state,tmp_path,handler,clock=lambda:NOW)]==["generated","coalesced"]


def test_xgi_review_completed_snapshot_and_chart(tmp_path,monkeypatch):
    from src.xgi_review import completed_event,build,caption
    from src.rendering import xgi_review
    snapshot=fixture()
    bootstrap=snapshot["bootstrap"]
    bootstrap["teams"]=[{"id":1,"short_name":"ONE"},{"id":2,"short_name":"TWO"}]
    bootstrap["elements"]=[{"id":i,"team":1,"web_name":f"Player {i}","code":i,"minutes":400,
        "expected_goal_involvements":str(i),"goals_scored":i,"assists":1} for i in range(1,3)]
    completed=completed_event(bootstrap,snapshot["fixtures"])
    assert completed["id"]==13
    data=build(bootstrap,completed,{"top_n":2})
    assert data["rows"][0]["delta"]==1
    monkeypatch.setattr(xgi_review,"official_portrait",lambda code:Image.new("RGBA",(90,110),"navy"))
    out=xgi_review.render(data,bootstrap,NOW.isoformat(),"America/New_York",tmp_path)
    with Image.open(out) as im:
        assert im.size==(3840,2160)
        im.verify()
    assert "FPL" in caption(data)
    snapshot["fixtures"][1]["started"]=True
    assert completed_event(bootstrap,snapshot["fixtures"]) is None


def test_only_one_price_slot_at_1930_eastern_in_summer_and_winter():
    for slot in (datetime(2026, 9, 4, 23, 30, tzinfo=timezone.utc),
                 datetime(2026, 12, 5, 0, 30, tzinfo=timezone.utc)):
        state = new_state()
        price_jobs = lambda at: [job for job in plan(fixture(), state, at) if job["kind"] == "price"]
        assert not price_jobs(slot - timedelta(minutes=30))
        assert not price_jobs(slot - timedelta(minutes=10))
        assert len(price_jobs(slot)) == 1
        assert not price_jobs(slot + timedelta(minutes=20))
        state["done"][price_jobs(slot)[0]["key"]] = {}
        assert not price_jobs(slot + timedelta(minutes=15))


def test_unchanged_price_observation_records_a_baseline_without_a_post(tmp_path):
    state = new_state()
    slot = datetime(2026, 12, 5, 0, 30, tzinfo=timezone.utc)
    job = next(j for j in plan(fixture(), state, slot) if j["kind"] == "price")
    observation = {"price_snapshot": {"1": {"now_cost": 56}}}
    handler = lambda job, directory: {"changed": False, "comparable": True, "observation": observation}

    results = execute([job], state, tmp_path, handler, clock=lambda: slot)

    assert results[0]["status"] == "unchanged"
    assert state["official_price"] == observation
    assert not list(tmp_path.rglob("*.png"))
    assert not list(tmp_path.rglob("*.txt"))
