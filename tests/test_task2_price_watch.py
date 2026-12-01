from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import task2_price_watch as task2


def test_gameweek_resolution_is_dynamic():
    events = [
        {"id": 4, "is_current": False, "finished": True},
        {"id": 5, "is_current": True, "finished": False},
        {"id": 6, "is_current": False, "finished": False},
    ]
    current, nxt = task2.resolve_gameweeks(events)
    assert current["id"] == 5
    assert nxt["id"] == 6


def test_between_gameweeks_selects_next_unfinished_event():
    events = [
        {"id": 9, "is_current": False, "finished": True},
        {"id": 10, "is_current": False, "finished": False},
    ]
    current, nxt = task2.resolve_gameweeks(events)
    assert current["id"] == 10
    assert nxt is None


def test_gameweek_resolution_ignores_malformed_event_rows():
    current, nxt = task2.resolve_gameweeks([
        None, {"id": "bad"}, {"id": 2, "finished": True},
        {"id": 3, "is_next": True, "finished": False},
    ])
    assert current["id"] == 3
    assert nxt is None


def test_price_snapshot_uses_only_valid_official_bootstrap_fields():
    players = [
        {
            "id": 7, "web_name": "Example", "team": 3, "now_cost": 75,
            "cost_change_event": 1, "transfers_in_event": 1200,
            "transfers_out_event": 200, "selected_by_percent": "12.3",
        },
        {"id": 8, "web_name": "Invalid bool price", "now_cost": True},
        {"id": 9, "web_name": "Invalid string price", "now_cost": "75"},
    ]
    snapshot = task2.official_price_snapshot(players)
    assert set(snapshot) == {"7"}
    assert snapshot["7"]["now_cost"] == 75
    assert snapshot["7"]["selected_by_percent"] == "12.3"
    assert "probability" not in snapshot["7"]


def test_price_change_comparison_uses_saved_official_price_only():
    elements = [{"id": 7, "web_name": "Example", "now_cost": 76}]
    state = {"price_snapshot": {"7": {"now_cost": 75}}}
    changes, statuses, snapshot = task2.price_families(
        elements, state, "2026-11-30T23:00:00+00:00"
    )
    assert changes[0]["direction"] == "RISE"
    assert changes[0]["change_m"] == 0.1
    assert statuses[1]["status"] == "VERIFIED — NOT PUBLISHED"
    assert snapshot["7"]["now_cost"] == 76


def test_five_picks_are_available_ranked_and_one_per_club():
    players = []
    for player_id in range(1, 8):
        players.append({
            "id": player_id,
            "web_name": f"Player {player_id}",
            "team": 1 if player_id < 3 else player_id,
            "status": "a",
            "minutes": 900,
            "element_type": (player_id % 4) + 1,
            "now_cost": 60 + player_id,
            "form": str(10 - player_id),
            "points_per_game": "5.0",
            "ep_next": "4.0",
            "total_points": 80,
        })
    picks = task2.pick_five_players(players)
    assert len(picks) == 5
    assert len({p["team"] for p in picks}) == 5
    assert picks[0]["selection_score"] >= picks[-1]["selection_score"]


def test_five_picks_reject_unavailable_or_low_minutes_players():
    players = [
        {"id": 1, "team": 1, "status": "i", "minutes": 900, "element_type": 3, "now_cost": 70},
        {"id": 2, "team": 2, "status": "a", "minutes": 90, "element_type": 3, "now_cost": 70},
    ]
    assert task2.pick_five_players(players) == []


def test_solio_rejects_unrecognised_or_untimestamped_payloads():
    result, error = task2.normalize_solio({"teams": [], "updated": "today"})
    assert result is None
    assert "Unrecognised schema" in error


def valid_solio(timestamp="2026-11-30T23:00:00Z"):
    return {
        "model_version": "v3",
        "timestamp": timestamp,
        "fixtures": [{
            "gameweek": 14,
            "team": "Arsenal",
            "opponent": "Chelsea",
            "projected_goals": 1.8,
            "clean_sheet_probability": 0.42,
        }],
    }


def test_solio_accepts_fresh_timezone_aware_canonical_rows():
    result, error = task2.normalize_solio(
        valid_solio(),
        observed_at="2026-11-30T23:10:00Z",
        expected_gameweeks={14},
    )
    assert error == ""
    assert result["rows"][0]["source"] == "S"
    assert result["rows"][0]["projected_goals"] == 1.8


def test_solio_rejects_naive_timestamps():
    result, error = task2.normalize_solio(
        valid_solio("2026-11-30T23:00:00"),
        observed_at="2026-11-30T23:10:00Z",
    )
    assert result is None
    assert "timezone-aware" in error


def test_solio_rejects_stale_timestamps():
    result, error = task2.normalize_solio(
        valid_solio("2026-11-28T00:00:00Z"),
        observed_at="2026-11-30T23:10:00Z",
    )
    assert result is None
    assert "stale" in error


def test_solio_rejects_future_timestamps():
    result, error = task2.normalize_solio(
        valid_solio("2026-12-01T01:00:00Z"),
        observed_at="2026-11-30T23:10:00Z",
    )
    assert result is None
    assert "future" in error


def test_solio_rejects_out_of_range_probability_and_wrong_gameweek():
    payload = valid_solio()
    payload["fixtures"][0]["clean_sheet_probability"] = 42
    result, error = task2.normalize_solio(
        payload, observed_at="2026-11-30T23:10:00Z", expected_gameweeks={14}
    )
    assert result is None
    assert "No fixture rows matched" in error

    payload = valid_solio()
    payload["fixtures"][0]["gameweek"] = 99
    result, error = task2.normalize_solio(
        payload, observed_at="2026-11-30T23:10:00Z", expected_gameweeks={14}
    )
    assert result is None
    assert "Gameweek scope" in error


def test_missing_state_is_a_first_run_not_a_corrupt_history(tmp_path, monkeypatch):
    monkeypatch.setattr(task2, "STATE_PATH", tmp_path / "missing.json")
    state, error = task2.load_state()
    assert state == {}
    assert error is None


def test_corrupt_state_is_not_silently_treated_as_a_new_baseline(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(task2, "STATE_PATH", path)
    state, error = task2.load_state()
    assert state == {}
    assert "cannot be read" in error


def test_unknown_or_incomplete_state_schema_fails_closed(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"price_snapshot": {}}), encoding="utf-8")
    monkeypatch.setattr(task2, "STATE_PATH", path)
    state, error = task2.load_state()
    assert state == {}
    assert "schema_version" in error


def test_state_save_requires_aware_timestamp_and_supported_schema(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    monkeypatch.setattr(task2, "STATE_PATH", path)
    state = {
        "schema_version": task2.STATE_SCHEMA_VERSION,
        "price_snapshot": {"7": {"now_cost": 75}},
        "price_snapshot_observed_at": "2026-11-30T23:00:00",
    }
    try:
        task2.save_state(state)
    except ValueError as exc:
        assert "timezone-aware" in str(exc)
    else:
        raise AssertionError("save_state should reject a naive timestamp")
    assert not path.exists()



def test_run_creates_first_baseline_and_always_reports_four_families(tmp_path, monkeypatch):
    state_path = tmp_path / "task2_state.json"
    report_path = tmp_path / "status.json"
    monkeypatch.setattr(task2, "STATE_PATH", state_path)
    monkeypatch.setattr(task2, "REPORT_PATH", report_path)

    players = []
    for player_id in range(1, 6):
        players.append({
            "id": player_id, "web_name": f"Player {player_id}",
            "team": player_id, "status": "a", "minutes": 900,
            "element_type": 3, "now_cost": 60 + player_id,
            "form": "5.0", "points_per_game": "4.0",
            "ep_next": "3.0", "total_points": 60,
        })
    bootstrap = {
        "elements": players,
        "events": [
            {"id": 14, "is_current": True, "finished": False},
            {"id": 15, "is_current": False, "finished": False},
        ],
    }

    def fake_fetch(url):
        if url == task2.FPL_BOOTSTRAP:
            return bootstrap, None
        if url == task2.FPL_FIXTURES:
            return [{"id": 100, "event": 14}], None
        return None, "Solio unavailable"

    monkeypatch.setattr(task2, "fetch_json", fake_fetch)
    report = task2.run()

    assert report["all_families_reported"] is True
    assert len(report["families"]) == 4
    assert report["details"]["live_gameweek"] == 14
    assert len(report["details"]["five_fpl_picks"]) == 5
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["schema_version"] == task2.STATE_SCHEMA_VERSION
    assert saved["price_snapshot"]["1"]["now_cost"] == 61
    assert report_path.exists()


def test_run_does_not_overwrite_corrupt_history(tmp_path, monkeypatch):
    state_path = tmp_path / "task2_state.json"
    report_path = tmp_path / "status.json"
    original = "{corrupt-history"
    state_path.write_text(original, encoding="utf-8")
    monkeypatch.setattr(task2, "STATE_PATH", state_path)
    monkeypatch.setattr(task2, "REPORT_PATH", report_path)
    monkeypatch.setattr(
        task2, "fetch_json",
        lambda url: ({"elements": [], "events": []}, None) if url == task2.FPL_BOOTSTRAP
        else ([{"id": 1}], None),
    )

    report = task2.run()

    assert len(report["families"]) == 4
    assert all(family["status"] == "BLOCKED" for family in report["families"])
    assert state_path.read_text(encoding="utf-8") == original
    assert report_path.exists()


def test_run_rejects_empty_official_player_list(tmp_path, monkeypatch):
    monkeypatch.setattr(task2, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(task2, "REPORT_PATH", tmp_path / "status.json")
    monkeypatch.setattr(
        task2, "fetch_json",
        lambda url: ({"elements": [], "events": []}, None) if url == task2.FPL_BOOTSTRAP
        else ([{"id": 1}], None),
    )

    report = task2.run()

    assert len(report["families"]) == 4
    assert all(family["status"] == "BLOCKED" for family in report["families"])
    assert not (tmp_path / "state.json").exists()


def official_price_fixture():
    return {
        "total_players": 1000000,
        "events": [{"id": 1, "deadline_time": "2026-08-15T10:00:00Z"}],
        "teams": [{"id": 1, "code": 3, "name": "Arsenal"},
                  {"id": 2, "code": 8, "name": "Chelsea"}],
        "elements": [
            {"id": 1, "code": 101, "web_name": "Example Rise", "team": 1,
             "now_cost": 75, "selected_by_percent": "10", "transfers_in_event": 30000,
             "transfers_out_event": 10000, "price_change_calibrating": False,
             "price_change_percent": "93.0", "price_change_projections": [{"offset": 0, "projected_percent": "103.6", "likelihood": 5}]},
            {"id": 2, "code": 102, "web_name": "Example Drop", "team": 2,
             "now_cost": 64, "selected_by_percent": "5", "transfers_in_event": 1000,
             "transfers_out_event": 6000, "price_change_calibrating": False,
             "price_change_percent": "-87.0", "price_change_projections": [{"offset": 0, "projected_percent": "-98.5", "likelihood": -4}]},
        ],
    }


def test_price_post_uses_official_predictions_and_season_scoped_confirmations():
    from src.rendering.price_watch import price_report, caption
    data = official_price_fixture()
    state = {"price_snapshot_season": "2026-27", "price_snapshot_observed_at": "2026-12-01T00:00:00Z",
             "price_snapshot": {"1": {"code": 101, "now_cost": 74},
                                "2": {"code": 999, "now_cost": 65}}}
    report = price_report(data, state, "2026-12-01T12:00:00Z")
    assert report["rises"][0]["target"] == 103.6
    assert report["rises"][0]["label"] == "Very Likely"
    assert report["drops"][0]["target"] == -98.5
    assert report["drops"][0]["label"] == "Likely"
    assert len(report["confirmed"]) == 1
    assert report["confirmed"][0]["change_m"] == 0.1
    assert "not guaranteed" in caption(report)
    state["price_snapshot_season"] = "2025-26"
    assert not price_report(data, state, "2026-12-01T12:00:00Z")["confirmed"]


def test_price_post_dry_run_uses_two_equal_panels_and_no_publishing(tmp_path):
    from PIL import Image
    # Test media are explicit synthetic fixtures, never production fallback.
    def media(row):
        return Image.new("RGBA", (200, 200), "#BBBBBB"), Image.new("RGBA", (100, 100), "#FFFFFF")
    post = task2.generate_price_post(official_price_fixture(), {}, "2026-12-01T12:00:00Z",
                                     tmp_path, media=media, test_label=True)
    with Image.open(post["graphic"]) as im:
        assert im.size == (1920, 1080)
        assert im.getpixel((30, 190)) == (0, 135, 81)
        assert im.getpixel((1890, 190)) == (188, 32, 67)
    assert "Example Rise" in (tmp_path / "price_watch.txt").read_text()
    assert not (tmp_path / "task2_state.json").exists()


def test_price_post_withholds_output_on_missing_official_media(tmp_path):
    import pytest
    with pytest.raises(ValueError, match="portrait or club badge missing"):
        task2.generate_price_post(official_price_fixture(), {}, "2026-12-01T12:00:00Z",
                                  tmp_path, media=lambda row: (None, None))
    assert not (tmp_path / "price_watch.png").exists()
    assert not (tmp_path / "price_watch.txt").exists()


def test_price_post_uses_observed_transfers_when_predictions_are_unavailable(tmp_path):
    from PIL import Image
    from src.rendering.price_watch import price_report
    data = official_price_fixture()
    data["elements"][0]["price_change_calibrating"] = True
    data["elements"][1]["price_change_locked_until"] = "2026-12-02T12:00:00Z"
    observed_at = "2026-12-01T12:00:00Z"
    report = price_report(data, {}, observed_at)
    assert report["mode"] == "transfers"
    assert report["rises"][0]["net_transfers"] == 20000
    assert report["drops"][0]["net_transfers"] == -5000
    assert all("target" not in row for row in report["rises"] + report["drops"])
    media = lambda row: (Image.new("RGBA", (100, 100)), Image.new("RGBA", (100, 100)))
    post = task2.generate_price_post(data, {}, observed_at, tmp_path, media=media)
    assert post["mode"] == "transfers"
    assert "No official price predictions available" in (tmp_path / "price_watch.txt").read_text()
    with Image.open(post["graphic"]) as image:
        assert image.size == (1920, 1080)
