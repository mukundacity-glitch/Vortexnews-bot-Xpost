from datetime import datetime, timedelta, timezone

from src.central_scheduler import new_state, observe, plan, wildcard_source_due


def test_wildcard_uses_observed_finish_plus_36_hours_and_next_deadline():
    finish = datetime(2026, 11, 29, 23, tzinfo=timezone.utc)
    target = finish + timedelta(hours=36)
    deadline = target + timedelta(hours=5)
    data = {
        "bootstrap": {"events": [
            {"id": 1, "deadline_time": "2026-08-21T17:30:00Z"},
            {"id": 13, "deadline_time": "2026-11-28T11:00:00Z", "finished": True},
            {"id": 14, "deadline_time": deadline.isoformat()},
        ], "elements": []},
        "fixtures": [
            {"event": 13, "team_h": 1, "team_a": 2, "finished": False},
            {"event": 14, "team_h": 1, "team_a": 2, "finished": False},
        ],
    }
    state = new_state()

    def wildcard(at):
        return [job for job in plan(data, state, at) if job["kind"] == "wildcard"]

    observe(data, state, finish - timedelta(minutes=20))
    assert not wildcard(target) and not wildcard_source_due(state, target)
    data["fixtures"][0]["finished"] = True
    observe(data, state, finish)
    assert not wildcard(target - timedelta(seconds=1)) and not wildcard_source_due(state, target - timedelta(seconds=1))
    job, = wildcard(target)
    assert wildcard_source_due(state, target)
    assert job["gameweek"] == 14 and job["target"] == target.isoformat()
    assert wildcard(deadline) == []
    state["done"][job["key"]] = {"status": "generated"}
    assert not wildcard(target) and not wildcard_source_due(state, target)
