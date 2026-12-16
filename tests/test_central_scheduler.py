from datetime import datetime,timedelta,timezone
from PIL import Image

from src.central_scheduler import new_state,observe,plan
from tools.draft_scheduler import execute

NOW=datetime(2026,12,4,17,tzinfo=timezone.utc)
DEADLINE=NOW+timedelta(hours=18)
FIRST_KICKOFF=DEADLINE+timedelta(minutes=90)


def fixture():
    return {"bootstrap":{"events":[{"id":1,"deadline_time":"2026-08-21T17:30:00Z"},
        {"id":13,"deadline_time":(NOW-timedelta(days=4)).isoformat(),"finished":True},
        {"id":14,"deadline_time":DEADLINE.isoformat()}],"elements":[]},
        "fixtures":[{"event":13,"team_h":1,"team_a":2,"finished":True},
                    {"event":14,"team_h":1,"team_a":2,"finished":False,
                     "kickoff_time":FIRST_KICKOFF.isoformat()}]}


def test_pre_deadline_jobs_and_catchup():
    state=new_state()
    snapshot=fixture()
    jobs=plan(snapshot,state,NOW)
    assert [j["kind"] for j in jobs[:3]]==["press","projected_pre","players"]
    state["done"][jobs[0]["key"]]={}
    assert "press" not in [j["kind"] for j in plan(snapshot,state,NOW)]
    assert "players" in [j["kind"] for j in plan(snapshot,state,DEADLINE-timedelta(minutes=3))]
    assert not any(j["kind"] in {"press","projected_pre","players"} for j in plan(snapshot,state,DEADLINE))


def test_post_completion_and_pre_kickoff_slots():
    state=new_state()
    snapshot=fixture()
    observe(snapshot,state,NOW-timedelta(hours=6))
    kinds=[j["kind"] for j in plan(snapshot,state,NOW)]
    assert all(k in kinds for k in ("availability_after","availability_28h","projected_after"))
    assert "xgi" not in kinds
    assert len(state["observed_finished"])==1
    observe(snapshot,state,NOW)
    assert list(state["observed_finished"].values())==[(NOW-timedelta(hours=6)).isoformat()]


def test_availability_starts_24_hours_before_earliest_official_kickoff():
    snapshot = fixture()
    snapshot["fixtures"].insert(0, {**snapshot["fixtures"][-1],
        "kickoff_time": (FIRST_KICKOFF + timedelta(days=1)).isoformat()})
    target = FIRST_KICKOFF - timedelta(hours=24)
    state = new_state()

    def pre_kickoff_jobs(at):
        return [job for job in plan(snapshot, state, at) if job["kind"] == "availability_28h"]

    assert not pre_kickoff_jobs(target - timedelta(minutes=1))
    job, = pre_kickoff_jobs(target)
    assert job["target"] == target.isoformat()
    assert job["cutoff"] == DEADLINE.isoformat()
    state["done"][job["key"]] = {}
    assert not pre_kickoff_jobs(target + timedelta(minutes=5))


def test_missing_kickoff_holds_only_the_pre_kickoff_edition():
    snapshot = fixture()
    del snapshot["fixtures"][-1]["kickoff_time"]
    kinds = {job["kind"] for job in plan(snapshot, new_state(), NOW)}
    assert "availability_28h" not in kinds
    assert "press" in kinds


def test_wednesday_editorial_uses_updated_availability_window():
    now = datetime(2026, 12, 9, 19, 45, tzinfo=timezone.utc)
    snapshot = fixture()
    deadline = now + timedelta(hours=27, minutes=45)
    snapshot["bootstrap"]["events"][-1]["deadline_time"] = deadline.isoformat()
    snapshot["fixtures"][-1]["kickoff_time"] = (deadline + timedelta(minutes=90)).isoformat()
    kinds = {job["kind"] for job in plan(snapshot, new_state(), now)}
    assert "six_differentials" in kinds
    assert "availability_28h" not in kinds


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
    assert not state["done"]
    assert all(state["pending"][job["key"]]["last_error"] == "awaiting_verified_press_report"
               for job in jobs[1:])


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


def test_expired_market_draft_refresh_preserves_original_slot(tmp_path):
    state = new_state()
    jobs = plan(fixture(), state, NOW)
    press = next(j for j in jobs if j["kind"] == "press")
    players = next(j for j in jobs if j["kind"] == "players")
    state["done"][press["key"]] = {"verified_press_report_at": NOW.isoformat()}
    def handler(job, directory, at=NOW):
        Image.new("RGB", (400,400), "white").save(directory/"graphic.png")
        (directory/"caption.txt").write_text("Fresh official model draft")
        return {"market_as_of": at.isoformat()}
    original, = execute([players], state, tmp_path/"early", handler, clock=lambda:NOW)
    slot = NOW+timedelta(minutes=40)
    assert original["scheduled_for"] == slot.isoformat()
    assert original["market_as_of"] == NOW.isoformat()
    def recovery(at, receipts):
        return [j for j in plan(fixture(), state, at, editorial_receipts=receipts)
                if j["kind"] == "players" and j.get("market_refresh")]
    assert not recovery(slot-timedelta(seconds=1), {})
    assert not recovery(slot, None)
    for status in ("sent","awaiting","reserved","needs_review"):
        assert not recovery(slot, {players["key"]: {"status":status}})
    assert not recovery(slot, {"other":{"status":"sent","content_key":original["content_key"]}})
    assert not recovery(DEADLINE-timedelta(hours=1), {})
    refreshed, = execute(recovery(slot, {}), state, tmp_path/"fresh",
                         lambda j,d:handler(j,d,slot), clock=lambda:slot)
    assert refreshed["key"] == original["key"]
    assert refreshed["scheduled_for"] == original["scheduled_for"]
    assert refreshed["release_status"] == "reserved"
    assert refreshed["market_as_of"] == refreshed["market_refreshed_at"] == slot.isoformat()
    assert not recovery(slot+timedelta(minutes=31), {})


def test_market_refresh_without_press_anchor_is_bounded(tmp_path):
    state = new_state()
    players = next(j for j in plan(fixture(), state, NOW) if j["kind"]=="players")
    def handler(job, directory, at):
        Image.new("RGB",(400,400),"white").save(directory/"graphic.png")
        (directory/"caption.txt").write_text("Verified report")
        return {"market_as_of":at.isoformat()}
    first, = execute([players],state,tmp_path/"first",lambda j,d:handler(j,d,NOW),clock=lambda:NOW)
    assert first["release_status"]=="awaiting_verified_press_report"
    assert state["pending"][players["key"]]["market_as_of"]==NOW.isoformat()
    later=NOW+timedelta(minutes=31)
    jobs=[j for j in plan(fixture(),state,later,editorial_receipts={}) if j["kind"]=="players"]
    assert jobs[0]["market_refresh"]
    second,=execute(jobs,state,tmp_path/"refresh",lambda j,d:handler(j,d,later),clock=lambda:later)
    assert second["market_refreshed_at"]==later.isoformat()
    jobs=[j for j in plan(fixture(),state,later+timedelta(minutes=31),editorial_receipts={}) if j["kind"]=="players"]
    assert jobs and not jobs[0].get("market_refresh")
    assert not execute(jobs,state,tmp_path/"skip",lambda *_:None,clock=lambda:later+timedelta(minutes=31))


def test_market_refresh_does_not_double_count_draft_slot(tmp_path):
    state = new_state()
    players = next(j for j in plan(fixture(), state, NOW) if j["kind"]=="players")
    press_key = players["key"].rsplit(":",1)[0]+":press"
    state["done"][press_key] = {"verified_press_report_at":NOW.isoformat()}
    for i in range(5):
        state["done"][f"existing:{i}"] = {"release_status":"reserved",
            "scheduled_for":(NOW-timedelta(hours=i+1)).isoformat(),"content_key":f"other:{i}"}
    def render(job,directory,at):
        Image.new("RGB",(400,400),"white").save(directory/"graphic.png")
        (directory/"caption.txt").write_text(job["kind"])
        return {"market_as_of":at.isoformat(),"facts":[job["kind"]]}
    first,=execute([players],state,tmp_path/"first",lambda j,d:render(j,d,NOW),clock=lambda:NOW)
    assert first["release_status"]=="reserved"
    slot=NOW+timedelta(minutes=40)
    refresh=next(j for j in plan(fixture(),state,slot,editorial_receipts={}) if j["kind"]=="players")
    assert refresh["market_refresh"]
    unrelated={"kind":"radar","key":"independent-radar","gameweek":14,
               "target":(slot+timedelta(minutes=20)).isoformat(),"cutoff":None}
    def handler(j,d):
        r=render(j,d,slot)
        if j["kind"]=="radar":
            r["player_ids"]=[1]
        return r
    results=execute([refresh,unrelated],state,tmp_path/"refresh",handler,clock=lambda:slot)
    assert [r["release_status"] for r in results]==["reserved","reserved"]
    assert results[0]["scheduled_for"]==first["scheduled_for"]


def test_bad_market_refresh_timestamp_does_not_block_unrelated_drafts():
    state=new_state()
    players=next(j for j in plan(fixture(),state,NOW) if j["kind"]=="players")
    state["done"][players["key"]]={"status":"generated","market_as_of":"invalid"}
    jobs=plan(fixture(),state,NOW,editorial_receipts={})
    assert "press" in {j["kind"] for j in jobs}
    assert not any(j.get("market_refresh") for j in jobs)


def test_failed_market_refresh_preserves_original_pending_source(tmp_path):
    state=new_state()
    players=next(j for j in plan(fixture(),state,NOW) if j["kind"]=="players")
    def good(job,directory):
        Image.new("RGB",(400,400),"white").save(directory/"graphic.png")
        (directory/"caption.txt").write_text("Verified market")
        return {"market_as_of":NOW.isoformat()}
    execute([players],state,tmp_path/"first",good,clock=lambda:NOW)
    later=NOW+timedelta(minutes=31)
    refresh=next(j for j in plan(fixture(),state,later,editorial_receipts={}) if j["kind"]=="players")
    assert refresh["market_refresh"]
    def fail(*args):
        raise ValueError("temporarily unavailable")
    result,=execute([refresh],state,tmp_path/"failed",fail,clock=lambda:later)
    assert result["status"]=="retry_required"
    pending=state["pending"][players["key"]]
    assert pending["market_as_of"]==NOW.isoformat()
    assert pending["last_error"]=="awaiting_verified_press_report"
    assert pending["refresh_error"]=="ValueError"
