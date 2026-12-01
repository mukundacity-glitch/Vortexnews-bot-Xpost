import json
from datetime import datetime, timedelta, timezone

from tools.press_early_preview import plan


def example(tmp_path):
    now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    deadline = now + timedelta(hours=23)
    archive = tmp_path / "history.json"
    archive.write_text(json.dumps({"schema_version": 1, "official_fpl_seasons": {}}))
    bootstrap = {
        "events": [{"id": 1, "deadline_time": "2026-08-21T17:30:00Z"},
                   {"id": 13, "deadline_time": (now-timedelta(days=4)).isoformat()},
                   {"id": 14, "deadline_time": deadline.isoformat()},
                   {"id": 15, "deadline_time": (deadline+timedelta(days=4)).isoformat()}],
        "teams": [{"id": 1, "name": "Club 1", "short_name": "C1"},
                  {"id": 2, "name": "Club 2", "short_name": "C2"}],
        "elements": [
            {"id": 1, "team": 1, "web_name": "Fresh doubt", "status": "d",
             "news": "Fitness assessment pending", "news_added": now.isoformat(),
             "chance_of_playing_next_round": 75},
            {"id": 2, "team": 2, "web_name": "Old injury", "status": "i",
             "news": "Old news", "news_added": (now-timedelta(days=5)).isoformat()},
            {"id": 3, "team": 2, "web_name": "Fresh available", "status": "a",
             "news": "Available", "news_added": now.isoformat()},
        ],
    }
    fixtures = [{"id": 100, "event": 14, "team_h": 1, "team_a": 2,
                 "kickoff_time": (deadline+timedelta(minutes=90)).isoformat()}]
    return bootstrap, fixtures, now, deadline, archive


def test_ready_23_hours_before_deadline_and_only_fresh_news(tmp_path):
    bootstrap, fixtures, now, deadline, archive = example(tmp_path)
    result = plan(bootstrap, fixtures, now, archive)
    assert result["state"] == "ready"
    assert result["gameweek"] == "14"
    assert result["conference_completion_verified"] is False
    assert {r["id"] for column in result["columns"] for r in column} == {1, 3}
    assert plan(bootstrap, fixtures, now+timedelta(minutes=20), archive)["fingerprint"] == result["fingerprint"]
    bootstrap["elements"][0]["news"] = "Training update"
    assert plan(bootstrap, fixtures, now, archive)["fingerprint"] != result["fingerprint"]


def test_no_current_gameweek_transfer_report_after_lock(tmp_path):
    bootstrap, fixtures, now, deadline, archive = example(tmp_path)
    assert plan(bootstrap, fixtures, deadline, archive)["state"] == "outside_pre_deadline_window"


def test_no_stale_report_or_report_before_window(tmp_path):
    bootstrap, fixtures, now, deadline, archive = example(tmp_path)
    assert plan(bootstrap, fixtures, now-timedelta(days=3), archive)["state"] == "outside_pre_deadline_window"
    bootstrap["elements"] = bootstrap["elements"][1:2]
    assert plan(bootstrap, fixtures, now, archive)["state"] == "no_fresh_team_news"


def test_deadline_included_in_fingerprint(tmp_path):
    bootstrap, fixtures, now, deadline, archive = example(tmp_path)
    original = plan(bootstrap, fixtures, now, archive)
    bootstrap["events"][2]["deadline_time"] = (deadline+timedelta(minutes=15)).isoformat()
    changed = plan(bootstrap, fixtures, now, archive)
    assert changed["fingerprint"] != original["fingerprint"]


def test_scheduled_release_uses_uk_time_and_deadline(tmp_path):
    from tools.press_early_preview import release_target, select_event
    bootstrap, fixtures, now, deadline, archive = example(tmp_path)
    event = select_event(bootstrap, now)
    target = release_target(event)
    assert target.isoformat() == "2026-12-04T16:30:00+00:00"
    assert plan(bootstrap, fixtures, now, archive, scheduled=True)["state"] == "collecting_until_release_target"
    ready = plan(bootstrap, fixtures, target, archive, scheduled=True)
    assert ready["state"] == "ready"
    assert ready["cycle_key"] == plan(bootstrap, fixtures, target+timedelta(minutes=20), archive, scheduled=True)["cycle_key"]
    assert plan(bootstrap, fixtures, deadline-timedelta(minutes=30), archive, scheduled=True)["state"] == "too_late_for_full_pre_deadline_sequence"


def test_evening_deadline_reserves_two_hours():
    from tools.press_early_preview import release_target
    deadline = datetime(2026, 12, 1, 18, 30, tzinfo=timezone.utc)
    assert release_target({"deadline": deadline}) == deadline - timedelta(hours=2, minutes=30)
    earlier = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)
    assert release_target({"deadline": earlier}) == earlier - timedelta(hours=2, minutes=30)
