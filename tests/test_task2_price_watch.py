import json

from task2_price_watch import normalize_solio, official_price_snapshot, resolve_gameweeks


def test_gameweek_resolution_is_dynamic():
    events = [
        {"id": 4, "is_current": False, "finished": True},
        {"id": 5, "is_current": True, "finished": False},
        {"id": 6, "is_current": False, "finished": False},
    ]
    current, nxt = resolve_gameweeks(events)
    assert current["id"] == 5
    assert nxt["id"] == 6


def test_between_gameweeks_selects_next_unfinished_event():
    events = [
        {"id": 9, "is_current": False, "finished": True},
        {"id": 10, "is_current": False, "finished": False},
    ]
    current, nxt = resolve_gameweeks(events)
    assert current["id"] == 10
    assert nxt is None


def test_price_snapshot_uses_only_official_bootstrap_fields():
    players = [{
        "id": 7, "web_name": "Example", "team": 3, "now_cost": 75,
        "cost_change_event": 1, "transfers_in_event": 1200,
        "transfers_out_event": 200, "selected_by_percent": "12.3",
    }]
    snapshot = official_price_snapshot(players)
    assert snapshot["7"]["now_cost"] == 75
    assert snapshot["7"]["selected_by_percent"] == "12.3"
    assert "probability" not in snapshot["7"]


def test_solio_rejects_unrecognised_or_untimestamped_payloads():
    result, error = normalize_solio({"teams": [], "updated": "today"})
    assert result is None
    assert "Unrecognised schema" in error


def test_solio_accepts_only_timestamped_canonical_rows():
    payload = {
        "model_version": "v3",
        "timestamp": "2026-11-30T23:00:00Z",
        "fixtures": [{
            "gameweek": 14, "team": "Arsenal", "opponent": "Chelsea",
            "projected_goals": 1.8, "clean_sheet_probability": 0.42,
        }],
    }
    result, error = normalize_solio(payload)
    assert error == ""
    assert result["rows"][0]["source"] == "S"
    assert result["rows"][0]["projected_goals"] == 1.8


def test_solio_rejects_out_of_range_probability():
    payload = {
        "version": "v1", "timestamp": "2026-11-30T23:00:00Z",
        "fixtures": [{
            "gameweek": 14, "team": "Arsenal", "opponent": "Chelsea",
            "projected_goals": 1.8, "clean_sheet_probability": 42,
        }],
    }
    result, error = normalize_solio(payload)
    assert result is None
    assert "No fixture rows matched" in error
