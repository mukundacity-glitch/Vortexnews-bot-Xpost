from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from src.central_scheduler import new_state, plan
from src.six_differentials import caption


def fixture():
    return {"bootstrap": {"events": [
        {"id": 1, "deadline_time": "2026-08-21T17:30:00Z"},
        {"id": 13, "deadline_time": "2026-11-28T11:00:00Z", "finished": True},
        {"id": 14, "deadline_time": "2026-12-05T11:00:00Z"}], "elements": []},
        "fixtures": [{"event": 14, "team_h": 1, "team_a": 2, "finished": False}]}


def completed_price_state():
    state = new_state()
    state["done"]["price:2026-12-01"] = {}
    return state


def test_wednesday_only_and_date_dedup():
    data = fixture()
    now = datetime(2026, 12, 2, 19, 45, tzinfo=timezone.utc)
    state = completed_price_state()
    items = [j for j in plan(data, state, now) if j["kind"] == "six_differentials"]
    assert len(items) == 1
    state["done"][items[0]["key"]] = {"generated_at": now.isoformat()}
    assert not any(j["kind"] == "six_differentials" for j in plan(data, state, now + timedelta(minutes=20)))
    assert not any(j["kind"] == "six_differentials" for j in plan(data, new_state(), now + timedelta(days=1)))


def test_existing_due_jobs_take_priority():
    data = fixture()
    now = datetime(2026, 12, 2, 19, 45, tzinfo=timezone.utc)
    state = completed_price_state()
    state["done"]["existing"] = {"generated_at": now.isoformat()}
    assert not any(j["kind"] == "six_differentials" for j in plan(data, state, now))
    assert not any(j["kind"] == "six_differentials" for j in plan(data, new_state(), now))


def test_caption_five_lines_and_four_hashtags():
    players = [{"id": i, "name": f"Player {i}"} for i in range(1, 7)]
    report = SimpleNamespace(players=players, gw=14,
                             extra={"details": {"1": {"fpl_ep_next": 5.2}}})
    snapshot = SimpleNamespace(name=lambda p: p["name"])
    text = caption(report, snapshot, datetime(2026, 12, 2, 19, 45, tzinfo=timezone.utc))
    assert len(text) <= 280 and len(text.splitlines()) == 5
    assert text.splitlines()[-1] == "#FPL #GW14 #FPLVORTEX #FPLDifferentials"
