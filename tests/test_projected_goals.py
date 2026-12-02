"""#68 market and portrait renderer regression tests."""
from datetime import datetime, timedelta, timezone
import json
import math

from PIL import Image
import pytest

from src.projected_goals import MAX_AGE, _outcomes, market_rows, poisson
from src.rendering.projected_goals import (
    BLACK, CYAN, GREEN, GREY, RED, WHITE, caption, clean_sheet_cell, goals_cell,
    local_badge, render,
)

NOW = datetime(2026, 12, 1, 20, tzinfo=timezone.utc)


@pytest.mark.parametrize("value,fill,ink", [
    (24, RED, WHITE), (25, GREY, BLACK), (29, GREY, BLACK), (30, CYAN, BLACK),
    (37, CYAN, BLACK), (38, GREEN, BLACK), (46, GREEN, BLACK),
])
def test_clean_sheet_colors(value, fill, ink):
    assert clean_sheet_cell(value / 100) == (f"{value}%", fill, ink)


@pytest.mark.parametrize("value,fill,ink", [
    (.99, RED, WHITE), (1, GREY, BLACK), (1.49, GREY, BLACK), (1.50, CYAN, BLACK),
    (1.99, CYAN, BLACK), (2, GREEN, BLACK), (2.67, GREEN, BLACK),
])
def test_goals_colors(value, fill, ink):
    assert goals_cell(value) == (f"{value:.2f}", fill, ink)


def test_displayed_rounding_controls_color():
    assert clean_sheet_cell(.375) == ("38%", GREEN, BLACK)
    assert clean_sheet_cell(.245) == ("25%", GREY, BLACK)
    assert goals_cell(1.995) == ("2.00", GREEN, BLACK)
    assert goals_cell(.995) == ("1.00", GREY, BLACK)


def _fixture(identifier, event, home, away):
    kickoff = NOW + timedelta(days=identifier)
    return {"id": identifier, "event": event, "team_h": home, "team_a": away, "kickoff_time": kickoff.isoformat()}


def _market(fixture, teams, stamp=NOW):
    home, away = 2.2, 1.2
    matchup = [teams[fixture[f"team_{side}"]-1]["name"] for side in ("h", "a")]
    probs = _outcomes(home, away)
    over = 1 - sum(poisson(home + away)[:3])
    return {
        "home_team": matchup[0], "away_team": matchup[1], "commence_time": fixture["kickoff_time"],
        "bookmakers": [{"markets": [
            {"key": "h2h", "last_update": stamp.isoformat(), "outcomes": [
                {"name": name, "price": 1/(chance*1.04)}
                for name, chance in zip((matchup[0], "Draw", matchup[1]), probs)
            ]},
            {"key": "totals", "last_update": stamp.isoformat(), "outcomes": [
                {"name": name, "price": 1/(chance*1.04), "point": 2.5}
                for name, chance in (("Over", over), ("Under", 1-over))
            ]},
        ]}],
    }


@pytest.fixture
def data(tmp_path):
    teams = [{"id": i, "code": i, "name": f"Club {i}", "short_name": f"T{i:02d}"} for i in range(1, 21)]
    path = tmp_path / "archive.json"
    path.write_text(json.dumps({"schema_version": 1, "official_fpl_seasons": {"2026-27": {"matches": {}}}}))
    snapshot = {
        "next_gameweek": 15, "fixtures": [_fixture(1, 14, 1, 2), _fixture(2, 14, 1, 3)],
        "bootstrap": {"teams": teams, "events": [
            {"id": 1, "deadline_time": "2026-08-21T17:30:00Z"},
            {"id": 14, "is_current": True}, {"id": 15, "is_next": True},
        ]},
    }
    return snapshot, teams, path


def test_double_blank_and_score_symmetry(data):
    snapshot, teams, path = data
    markets = [_market(match, teams) for match in snapshot["fixtures"]]
    gw, rows, stamp = market_rows(snapshot, markets, NOW, path)
    assert gw == 14 and stamp == NOW and len(rows) == 21
    assert sum(row["opponent"] is None for row in rows) == 17
    assert sum(row["team"]["id"] == 1 for row in rows) == 2
    home, away = rows[:2]
    assert home["goals"] == pytest.approx(2.2, abs=1e-8)
    assert away["goals"] == pytest.approx(1.2, abs=1e-8)
    assert home["cs"] == pytest.approx(math.exp(-1.2))
    assert home["score"] == tuple(reversed(away["score"])) == (2, 1)
    assert home["exact"] == away["exact"] == pytest.approx(poisson(2.2)[2] * poisson(1.2)[1])


def test_archived_fixture_moves_selection_to_next(data):
    snapshot, teams, path = data
    path.write_text(json.dumps({"schema_version": 1,
        "official_fpl_seasons": {"2026-27": {"matches": {"1": {}}}}}))
    future = _fixture(3, 15, 3, 4)
    snapshot["fixtures"].append(future)
    gw, rows, _ = market_rows(snapshot, [_market(future, teams)], NOW, path)
    assert gw == 15 and len(rows) == 20


@pytest.mark.parametrize("problem", ["stale", "future", "missing", "invalid", "mapped-to-wrong-time", "duplicate"])
def test_market_unusable(data, problem):
    snapshot, teams, path = data
    markets = [_market(match, teams) for match in snapshot["fixtures"]]
    first = markets[0]
    if problem == "stale":
        markets[0] = _market(snapshot["fixtures"][0], teams, NOW-MAX_AGE-timedelta(seconds=1))
    elif problem == "future":
        markets[0] = _market(snapshot["fixtures"][0], teams, NOW+timedelta(seconds=1))
    elif problem == "missing":
        markets.pop()
    elif problem == "invalid":
        first["bookmakers"][0]["markets"][0]["outcomes"][0]["price"] = float("nan")
    elif problem == "mapped-to-wrong-time":
        first["commence_time"] = NOW.isoformat()
    elif problem == "duplicate":
        markets.append(first)
    with pytest.raises(ValueError, match="missing|ambiguous"):
        market_rows(snapshot, markets, NOW, path)


def test_portrait_reference_contract(data, tmp_path):
    snapshot, teams, path = data
    snapshot["fixtures"] = [_fixture(i, 14, i, i+10) for i in range(1, 11)]
    gw, rows, stamp = market_rows(snapshot, [_market(match, teams) for match in snapshot["fixtures"]], NOW, path)
    output = tmp_path / "test-market-board.png"
    # Test-only solid markers exercise badge layout without acquiring artwork.
    render(rows, gw, stamp, output, now=NOW,
           badge_loader=lambda team: Image.new("RGBA", (32, 32), "#1674D0"))
    with Image.open(output) as image:
        assert image.size == (1080, 1920)
        assert image.getpixel((0, 0)) == (255, 255, 255)
        assert image.getpixel((510, 350)) == (103, 221, 232)
        assert image.getpixel((650, 350)) == (134, 217, 147)
        assert image.getpixel((1000, 350)) == (199, 242, 179)
        assert image.getpixel((745, 1858)) == (7, 20, 38)
        assert image.getpixel((50, 350)) == (22, 116, 208)
    assert "GW14 LIVE MARKET ODDS" in caption(rows, gw, stamp)
    assert "Odds as of Dec 01, 03:00 PM EST" in caption(rows, gw, stamp)
    assert len(caption(rows, gw, stamp)) <= 280
    with pytest.raises(ValueError, match="badge missing"):
        local_badge(teams[0], tmp_path)
    with pytest.raises(ValueError, match="stale"):
        render(rows, gw, stamp, tmp_path / "stale.png", now=NOW + MAX_AGE + timedelta(seconds=1))
    assert not (tmp_path / "stale.png").exists()


def test_complete_market_does_not_call_solio(data, monkeypatch):
    from src import projected_goals as model
    snapshot, teams, path = data
    monkeypatch.setattr(model, "fetch_market_odds",
                        lambda: [_market(match, teams) for match in snapshot["fixtures"]])

    def forbidden(*args, **kwargs):
        raise AssertionError("Unnecessary Solio call")

    monkeypatch.setattr(model, "solio_rows", forbidden)
    assert model.resolve_projection_rows(snapshot, NOW, path)[3] == "The Odds API"


def test_market_failure_uses_complete_single_fixture_fallback(data, monkeypatch):
    from src import projected_goals as model
    snapshot, teams, path = data
    snapshot["fixtures"] = snapshot["fixtures"][:1]

    def unavailable():
        raise RuntimeError("Odds unavailable")

    monkeypatch.setattr(model, "fetch_market_odds", unavailable)
    monkeypatch.setattr(model, "fetch_solio_reference", lambda gw, **kwargs: {
        "generated_at": NOW.isoformat(),
        "text": "## Best attacking fixtures\n| 1 | Club 1 | Club 2 | 1.5 | H |\n"
                "| 2 | Club 2 | Club 1 | 0.8 | A |\n"
                "## Best clean sheet odds\n| 1 | Club 1 | Club 2 | H | 45% |\n"
                "| 2 | Club 2 | Club 1 | A | 22% |",
    })
    gw, rows, stamp, source = model.resolve_projection_rows(snapshot, NOW, path)
    assert source == "Solio Analytics"
    assert gw == 14
    active = [row for row in rows if row["opponent"] is not None]
    assert len(active) == 2
    assert active[0]["goals"] == 1.5
    assert active[0]["cs"] == 0.45
    assert active[0]["score"] is None
