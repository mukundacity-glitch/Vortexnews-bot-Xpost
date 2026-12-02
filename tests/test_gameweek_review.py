from datetime import datetime, timedelta, timezone

import pytest

from src.central_scheduler import new_state, observe, plan
from src.gameweek_review import build, caption

NOW = datetime(2026, 12, 1, 21, tzinfo=timezone.utc)


def snapshot():
    return {
        "bootstrap": {
            "events": [
                {"id": 1, "deadline_time": "2026-08-21T17:30:00Z"},
                {"id": 13, "deadline_time": "2026-11-28T11:00:00Z", "finished": True,
                 "data_checked": True, "average_entry_score": 32},
                {"id": 14, "deadline_time": "2026-12-05T11:00:00Z"},
            ],
            "teams": [{"id": 1, "code": 3, "name": "Arsenal", "short_name": "ARS"}],
            "elements": [{"id": i, "web_name": f"Player {i}", "team": 1, "code": i}
                         for i in range(1, 16)],
        },
        "fixtures": [{"event": 13, "team_h": 1, "team_a": 2, "finished": True}],
    }


def reviews(data, state, now):
    return [job for job in plan(data, state, now) if job["kind"] == "manager_review"]


def test_review_waits_until_assigned_fixtures_and_official_ranks_are_final():
    state = new_state()
    data = snapshot()
    current = data["bootstrap"]["events"][1]
    current["data_checked"] = False
    data["fixtures"][0]["finished"] = False
    observe(data, state, NOW)
    assert not reviews(data, state, NOW)

    # The fixture stays assigned after the next deadline.
    after = NOW + timedelta(days=5)
    current["data_checked"] = True
    observe(data, state, after)
    assert not reviews(data, state, after)

    data["fixtures"][0]["finished"] = True
    observe(data, state, after)
    job, = reviews(data, state, after)
    assert job["gameweek"] == 13
    assert job["target"] == after.isoformat()
    assert job["cutoff"] is None
    state["done"][job["key"]] = {}
    assert not reviews(data, state, after + timedelta(minutes=20))


def test_review_reconciles_finalized_entry_results_and_lineup():
    data = snapshot()
    result = {"event": 13, "points": 36, "rank": 120, "overall_rank": 42, "total_points": 500,
              "event_transfers_cost": 0, "points_on_bench": 12}
    picks = [
        {"element": i, "position": i, "multiplier": 2 if i == 1 else int(i <= 11)}
        for i in range(1, 16)
    ]
    responses = {
        "entry/123/": {"id": 123, "name": "Example Team"},
        "entry/123/history/": {"current": [{"event": 12, "overall_rank": 51}, result]},
        "entry/123/event/13/picks/": {"entry_history": dict(result), "picks": picks, "active_chip": None},
        "event/13/live/": {"elements": [{"id": row["element"], "stats": {"total_points": 3}} for row in picks]},
    }
    review = build(data, 13, 123, fetch=responses.__getitem__)
    assert review["rank_gain"] == 9
    assert review["squad"][0]["label"] == "CAPTAIN"
    assert review["squad"][0]["contribution"] == 6
    assert review["squad"][-1]["label"] == "BENCH"
    assert "36 pts" in caption(review)

    responses["entry/123/event/13/picks/"]["entry_history"]["overall_rank"] = 999
    with pytest.raises(ValueError, match="lineup disagree"):
        build(data, 13, 123, fetch=responses.__getitem__)


def test_full_preview_uses_the_latest_finalized_review_and_all_enabled_drafts():
    from tools.draft_scheduler import integrated_preview_jobs

    data = snapshot()
    data["next_gameweek"] = 14
    rows = integrated_preview_jobs(data, NOW)
    assert {row["kind"] for row in rows} == {
        "press", "projected_pre", "players", "availability_after", "availability_28h",
        "projected_after", "wildcard", "radar", "six_differentials", "price", "manager_review",
    }
    assert next(row for row in rows if row["kind"] == "manager_review")["gameweek"] == 13
