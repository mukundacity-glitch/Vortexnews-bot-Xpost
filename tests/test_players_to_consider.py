"""Focused #69 five-player data and layout tests."""
from datetime import datetime, timedelta, timezone
import json

from PIL import Image, ImageColor
import pytest

from src.players_to_consider import build_forecasts, caption, eligible_post_slots, forecast_lookup, select, verified_eo
from src.rendering.players_to_consider import FDR, SIZE, font, player_asset, render

NOW = datetime(2026, 12, 1, 20, tzinfo=timezone.utc)


@pytest.fixture
def inputs(tmp_path):
    p = tmp_path / "archive.json"
    p.write_text(json.dumps({"schema_version": 1, "official_fpl_seasons": {}}))
    teams = [{"id": i, "name": name, "code": code, "short_name": short}
             for i, (name, code, short) in enumerate(
                 [("Arsenal", 3, "ARS"), ("Hull", 88, "HUL"), ("Chelsea", 8, "CHE")], 1)]
    events = [{"id": i, "finished": i < 7, "deadline_time": "2026-08-22T12:00:00Z"}
              for i in range(1, 12)]
    fixtures = []
    for fid, gw in enumerate((4, 5, 6, 7, 8, 8, 10, 11), 1):
        fixtures.append({"id": fid, "event": gw, "team_h": 1, "team_a": 2,
                         "team_h_difficulty": 2, "team_a_difficulty": 5,
                         "finished": gw < 7, "kickoff_time": (NOW+timedelta(days=gw-7, hours=fid)).isoformat()})
    players, summaries = [], {}
    for pid, (position, cost) in enumerate(((3, 80), (4, 100), (3, 79), (4, 55), (2, 87), (3, 100)), 1):
        players.append({
            "id": pid, "code": 100+pid, "web_name": f"Player {pid}", "team": 1,
            "element_type": position, "now_cost": cost, "selected_by_percent": "20.1",
            "status": "i" if pid == 6 else "a", "chance_of_playing_next_round": None,
            "total_points": 40+pid, "minutes": 800, "expected_goals": "2.11",
            "goals_scored": 2, "clean_sheets": 3, "transfers_in_event": 20000*pid,
            "form": "6.0", "expected_assists": "1.75", "assists": 2, "transfers_out_event": 2000,
        })
        summaries[pid] = [{"fixture": f["id"], "round": f["event"], "opponent_team": 2,
                           "was_home": True, "starts": 1, "minutes": 88, "total_points": 5}
                          for f in fixtures if f["finished"]]
    projections = {"model_version": "fixture-test", "generated_at": NOW.isoformat(), "projections": [
        {"player_id": player["id"], "fixture_id": fixture["id"], "gw": fixture["event"], "xpts": 4.2}
        for player in players for fixture in fixtures if not fixture["finished"]
    ]}
    snapshot = {"next_gameweek": 7, "bootstrap": {"teams": teams, "events": events, "elements": players},
                "fixtures": fixtures}
    market = [{"team": teams[0], "opponent": teams[1], "fixture": 4, "goals": 2.2, "cs": .40}]
    return snapshot, summaries, projections, market, NOW, p


def test_data_and_layout(inputs, tmp_path):
    gw, picks = select(*inputs)
    assert gw == 7 and [p["id"] for p in picks] == [1, 2, 4, 3, 5]
    assert picks[0]["price"] == 8 and picks[3]["price"] == 7.9
    assert all(p["eo"] is None and p["xpts1"] == 4.2 and p["xpts5"] == pytest.approx(21) for p in picks)
    assert all(p["last_minutes"] == 264 and p["last_points"] == 15 for p in picks)
    assert len(picks[0]["strip"][1][1]) == 2 and picks[0]["strip"][2] == (9, [])
    assert all(p["reason"] == "priority fixture" for p in picks)
    assert all(f"Player {i}" in caption(gw, picks) for i in range(1, 6))
    assert len(caption(gw, picks)) <= 280
    output = tmp_path / "five-picks-test.png"
    render(picks, gw, output, portrait_loader=lambda _: Image.new("RGBA", (80, 150), "navy"))
    with Image.open(output) as result:
        assert result.size == SIZE
        assert result.getpixel((0, 0)) == (255, 255, 255)
        assert result.getpixel((51, 139)) == ImageColor.getrgb("#D4AF37")
    assert font(25).getname() == ("DejaVu Sans", "Condensed Bold")


@pytest.mark.parametrize("fdr,fill,ink", [
    (1, "#86D993", "#000000"), (2, "#86D993", "#000000"), (3, "#67DDE8", "#000000"),
    (4, "#D1D5DB", "#000000"), (5, "#E53935", "#FFFFFF"), (None, "#EEF0F3", "#000000"),
])
def test_fdr_colors(fdr, fill, ink):
    assert FDR[fdr] == (fill, ink)


def test_missing_second_fixture_projection_blocks(inputs):
    snapshot, _, forecasts, *_ = inputs
    forecasts["projections"] = [p for p in forecasts["projections"] if p["fixture_id"] != 6]
    with pytest.raises(ValueError, match="No five distinct"):
        select(*inputs)
    assert snapshot["next_gameweek"] == 7


def test_rotation_risk_blocks(inputs):
    inputs[1][3][0]["starts"] = 0
    with pytest.raises(ValueError, match="No five distinct"):
        select(*inputs)


def test_stale_forecast_and_missing_portrait(inputs, tmp_path):
    with pytest.raises(ValueError, match="stale"):
        forecast_lookup(inputs[2], NOW+timedelta(hours=31))
    with pytest.raises(ValueError, match="Official photo missing"):
        player_asset(123, tmp_path)


def test_eo_counts_include_captaincy():
    snapshot = {"gameweek": 7, "source": "test", "sample_definition": "test sample",
                "generated_at": NOW.isoformat(), "sample_size": 100,
                "players": [{"player_id": 2, "owned": 60, "captained": 50, "triple_captained": 5}]}
    assert verified_eo(snapshot, 7, NOW) == {2: 115.0}
    with pytest.raises(ValueError, match="unverified"):
        verified_eo(snapshot, 8, NOW)


def test_build_xpts_from_official_rates_and_minutes(inputs):
    snapshot, history, _, market, now, archive = inputs
    for f in snapshot["fixtures"]:
        if f["finished"]:
            f.update(team_h_score=2, team_a_score=1)
    for p in snapshot["bootstrap"]["elements"]:
        p.update(expected_goals_per_90="0.45", expected_assists_per_90="0.30")
        for row in history[p["id"]]:
            row["element"] = p["id"]
    result = build_forecasts(snapshot, history, market, now, archive)
    gw, picks = select(snapshot, history, result, market, now, archive)
    assert gw == 7 and len(picks) == 5
    assert all(0 < pick["xpts1"] < pick["xpts5"] for pick in picks)
    assert all(row["player_id"] != 6 for row in result["projections"])
    assert not any(row["gw"] == 9 for row in result["projections"])
    assert len([row for row in result["projections"] if row["player_id"] == 1 and row["gw"] == 8]) == 2
    assert all(pick["xpts1"] != pick["form"] for pick in picks)


def test_schedule_uses_finished_flag_kickoff_and_stable_dedup_keys(inputs):
    snapshot = inputs[0]
    next_fixture = next(f for f in snapshot["fixtures"] if f["event"] == 7)
    next_fixture["kickoff_time"] = "2026-12-03T17:30:00Z"
    after = datetime(2026, 12, 2, 16, 10, tzinfo=timezone.utc)
    key = "2026-08-22:gw7:gw-finished"
    assert eligible_post_slots(snapshot, after, set()) == [key]
    assert eligible_post_slots(snapshot, after, {key}) == []
    lead = datetime(2026, 12, 2, 17, 30, tzinfo=timezone.utc)
    assert eligible_post_slots(snapshot, lead, {key}) == ["2026-08-22:gw7:24h-before-kickoff"]
    assert eligible_post_slots(snapshot, lead + timedelta(minutes=10), {key}) == []
