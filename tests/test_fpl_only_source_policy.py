from __future__ import annotations

from datetime import datetime, timezone

from PIL import Image

from src.rendering import assets
from src.verification.documents import FeedRegistry


def test_news_feed_configuration_disables_non_fpl_sources():
    registry = FeedRegistry.load("config/feeds.json")
    assert registry.feeds == ()
    assert registry.social_feeds == ()
    assert registry.official_discovery.get("enabled") is False


def test_player_image_uses_only_official_fpl_portrait(monkeypatch):
    portrait = Image.new("RGBA", (250, 250))
    monkeypatch.setattr(assets, "_fpl_data", lambda value: {"teams": [], "elements": []})
    monkeypatch.setattr(assets, "_fpl_player_image", lambda subject, data: None)
    # The only permitted fallback is the official FPL club shirt asset.
    monkeypatch.setattr(assets, "resolve_team_shirt", lambda *args, **kwargs: None)

    image, source = assets.resolve_player_image(
        "Test Player",
        {"provider_player_id": 12345},
        fpl_data={"teams": [], "elements": []},
    )

    assert image is None
    assert source == ""

    monkeypatch.setattr(assets, "_fpl_player_image", lambda subject, data: portrait)
    image, source = assets.resolve_player_image(
        "Test Player",
        {"provider_player_id": 12345},
        fpl_data={"teams": [], "elements": []},
    )
    assert image is portrait
    assert source == "FPL API"



def test_unavailable_status_is_not_automatically_called_an_injury(monkeypatch):
    import main

    class FixedClock(datetime):
        instant = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.instant.astimezone(tz) if tz else cls.instant.replace(tzinfo=None)

    monkeypatch.setattr(main, "datetime", FixedClock)

    payload = {
        "teams": [{"id": 1, "name": "Arsenal", "short_name": "ARS"}],
        "elements": [
            {
                "id": 1, "code": 111, "first_name": "Player", "second_name": "One",
                "team": 1, "status": "u", "news": "Not selected for the squad.",
                "news_added": "2026-11-30T10:00:00Z",
                "chance_of_playing_this_round": None,
            },
            {
                "id": 2, "code": 222, "first_name": "Player", "second_name": "Two",
                "team": 1, "status": "u", "news": "Out with a hamstring injury.",
                "news_added": "2026-11-30T10:00:00Z",
                "chance_of_playing_this_round": 0,
            },
            {
                "id": 3, "code": 333, "first_name": "Player", "second_name": "Three",
                "team": 1, "status": "d", "news": "Could be assessed before the match.",
                "news_added": "2026-11-30T10:00:00Z",
                "chance_of_playing_this_round": 50,
            },
            {
                "id": 4, "code": 444, "first_name": "Player", "second_name": "Four",
                "team": 1, "status": "d", "news": "Doubt with a calf injury.",
                "news_added": "2026-11-30T10:00:00Z",
                "chance_of_playing_this_round": 50,
            },
        ],
    }
    rows = main.fetch_fpl_injury_news(payload)
    assert [row["_fpl_pre_built"]["player"] for row in rows] == [
        "Player Two", "Player Four",
    ]
    assert all(row["_fpl_pre_built"]["event"] == "injury" for row in rows)

    # The same verified injuries must still be rejected after the live age limit.
    FixedClock.instant = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
    assert main.fetch_fpl_injury_news(payload) == []




def test_only_structured_official_fpl_claims_can_enrich_live_history():
    from types import SimpleNamespace
    from src.verification.engine import _is_fpl_api_claim

    api_claim = SimpleNamespace(
        source_id="official.fpl",
        document=SimpleNamespace(metadata={
            "structured_official": True,
            "structured_source": "FPL_BOOTSTRAP",
        }),
    )
    rss_claim = SimpleNamespace(
        source_id="media.bbc_sport",
        document=SimpleNamespace(metadata={"structured_official": False}),
    )
    legacy_fpl_claim = SimpleNamespace(
        source_id="official.fpl",
        document=SimpleNamespace(metadata={"structured_source": "OTHER"}),
    )

    assert _is_fpl_api_claim(api_claim)
    assert not _is_fpl_api_claim(rss_claim)
    assert not _is_fpl_api_claim(legacy_fpl_claim)



def test_live_card_rejects_non_fpl_authority(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from src.verification.card import create_verified_card, RenderingAuthorizationError
    from src.verification.models import EventType

    decision = SimpleNamespace(
        may_publish=True,
        authority_source_ids=["media.example"],
        source_ids=["media.example"],
        event_type=EventType.INJURY,
        verified_facts={"subject_name": "Example Player", "club_name": "Arsenal"},
    )
    try:
        create_verified_card(decision, None, tmp_path / "blocked.png", require_fpl_visuals=True)
    except RenderingAuthorizationError as exc:
        assert "only official FPL API" in str(exc)
    else:
        raise AssertionError("non-FPL authority must never produce a live card")


def test_live_card_rejects_event_types_not_supported_by_fpl_news(tmp_path):
    from types import SimpleNamespace
    from src.verification.card import create_verified_card, RenderingAuthorizationError
    from src.verification.models import EventType

    decision = SimpleNamespace(
        may_publish=True,
        authority_source_ids=["official.fpl"],
        source_ids=["official.fpl"],
        event_type=EventType.TRANSFER,
        verified_facts={"subject_name": "Example Player", "club_name": "Arsenal"},
    )
    try:
        create_verified_card(decision, None, tmp_path / "blocked.png", require_fpl_visuals=True)
    except RenderingAuthorizationError as exc:
        assert "not supported by FPL API news" in str(exc)
    else:
        raise AssertionError("FPL API must not be used to claim transfer news")


def test_live_card_requires_fpl_portrait_and_current_team_crest(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from PIL import Image
    import src.verification.card as card
    from src.verification.models import EventType

    fpl_data = {"teams": [{"id": 1, "code": 1, "name": "Arsenal"}],
                "elements": [{"id": 10, "code": 1010, "first_name": "Example",
                              "second_name": "Player", "team": 1}]}
    portrait = Image.new("RGBA", (250, 250))
    crest = Image.new("RGBA", (100, 100))
    monkeypatch.setattr(card, "_fpl_data", lambda value: fpl_data)
    monkeypatch.setattr(card, "resolve_player_metadata", lambda subject, fpl_data: {
        "club_name": "Arsenal"
    })
    monkeypatch.setattr(card, "resolve_player_image", lambda *a, **k: (portrait, "FPL API"))
    monkeypatch.setattr(card, "resolve_club_logo", lambda *a, **k: crest)

    class Renderer:
        def __init__(self, *args, **kwargs):
            pass
        def render(self, decision, output_path):
            return str(output_path)

    monkeypatch.setattr(card, "MasterGraphicRenderer", Renderer)
    decision = SimpleNamespace(
        may_publish=True,
        authority_source_ids=["official.fpl"],
        source_ids=["official.fpl"],
        event_type=EventType.INJURY,
        verified_facts={"subject_name": "Example Player", "club_name": "Arsenal"},
    )
    assert card.create_verified_card(decision, None, tmp_path / "approved.png",
                                     fpl_data=fpl_data, require_fpl_visuals=True).endswith("approved.png")


def test_live_card_fails_closed_when_player_portrait_is_missing(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from PIL import Image
    import src.verification.card as card
    from src.verification.card import RenderingAuthorizationError
    from src.verification.models import EventType

    fpl_data = {"teams": [{"id": 1, "code": 1, "name": "Arsenal"}],
                "elements": [{"id": 10, "code": 1010, "first_name": "Example",
                              "second_name": "Player", "team": 1}]}
    monkeypatch.setattr(card, "_fpl_data", lambda value: fpl_data)
    monkeypatch.setattr(card, "resolve_player_metadata", lambda subject, fpl_data: {
        "club_name": "Arsenal"
    })
    monkeypatch.setattr(card, "resolve_player_image", lambda *a, **k: (None, ""))
    monkeypatch.setattr(card, "resolve_club_logo", lambda *a, **k: Image.new("RGBA", (100, 100)))
    decision = SimpleNamespace(
        may_publish=True,
        authority_source_ids=["official.fpl"],
        source_ids=["official.fpl"],
        event_type=EventType.INJURY,
        verified_facts={"subject_name": "Example Player", "club_name": "Arsenal"},
    )
    try:
        card.create_verified_card(decision, None, tmp_path / "blocked.png",
                                  fpl_data=fpl_data, require_fpl_visuals=True)
    except RenderingAuthorizationError as exc:
        assert "player portrait unavailable" in str(exc)
    else:
        raise AssertionError("missing portrait must block publication")



def test_club_crest_requires_current_fpl_team_record(monkeypatch):
    monkeypatch.setattr(assets, "_fpl_data", lambda value: {
        "teams": [], "elements": [{"id": 1}],
    })
    monkeypatch.setattr(assets, "_download_image", lambda *args, **kwargs: None)
    assert assets.resolve_club_logo("Arsenal", fpl_data={"teams": [], "elements": []}) is None


def test_legacy_news_collector_does_not_query_fotmob(monkeypatch):
    from types import SimpleNamespace
    from src.verification import ingestion
    from src.verification.documents import FeedRegistry

    def forbidden(*args, **kwargs):
        raise AssertionError("external news request attempted")

    assert not hasattr(ingestion, "_fetch_fotmob_transfers")
    monkeypatch.setattr(ingestion.requests, "get", forbidden)
    runtime = SimpleNamespace(feeds=FeedRegistry.load("config/feeds.json"))
    rows, health = ingestion.fetch_configured_news(runtime)
    assert rows == []
    assert health["feeds_total"] == 0


def test_official_analysis_helpers():
    from src.fpl_feed import validate_live, team_form, _season_stage_from_counts

    assert _season_stage_from_counts(0, 0) == "PRESEASON"
    assert _season_stage_from_counts(2, 20) == "EARLY_SEASON"
    assert _season_stage_from_counts(25, 250) == "LATE_SEASON"
    data = {"events": [{"id": 1, "finished": True}, {"id": 2, "is_next": True}],
            "teams": [{}] * 20, "elements": [{}] * 100}
    assert validate_live(data, [{}] * 380) == (2, 1)
    fixture = {"team_h": 1, "team_a": 2, "team_h_score": 2,
               "team_a_score": 0, "finished": True}
    rows = team_form({1: "A", 2: "B"}, [fixture])
    assert rows == [[1, "A", 1, 1, 0, 0, 2, 0, 3, 1],
                    [2, "B", 1, 0, 0, 1, 0, 2, 0, 0]]


def test_market_devig_and_solio_fail_closed():
    import pytest
    from src.market_odds import no_vig_prob, check_solio_team_projections

    assert no_vig_prob([2, 2]) == [0.5, 0.5]
    assert no_vig_prob([1, 2]) is None
    assert no_vig_prob([float("nan"), 2]) is None
    reference = {"text": """## Best clean sheet odds for Gameweek 14
| 1 | Man Utd | vs COV | 1.05 | 35% |
## Best attacking fixtures for Gameweek 14
| 1 | Man Utd | vs COV | 2.29 | 1.05 |
"""}
    row = {"team": "Manchester United", "projected_goals": 2.3,
           "clean_sheet_probability": 0.35}
    assert check_solio_team_projections(reference, [row])
    with pytest.raises(ValueError, match="discrepancy"):
        check_solio_team_projections(reference, [{**row, "projected_goals": 4}])
    with pytest.raises(ValueError, match="incomplete"):
        check_solio_team_projections(reference, [{**row, "team": "Arsenal"}])


def test_local_match_history_is_idempotent_and_preserves_historical_seed(tmp_path):
    import json
    import pytest
    from src.fpl_feed import update_match_history

    path = tmp_path / "history.json"
    seed = {"2025-26": {"matches": [["2025-08-15", "A", "B", 2, 1]]}}
    path.write_text(json.dumps({"schema_version": 1, "historical_seasons": seed,
                                "official_fpl_seasons": {}}))
    teams = [{"id": i, "code": 100+i, "name": f"Team {i}"} for i in range(1, 21)]
    bootstrap = {"teams": teams, "elements": [{"id": 1}],
                 "events": [{"id": 1, "deadline_time": "2026-08-15T10:00:00Z"}]}
    fixtures = [{"id": i+1, "team_h": 1, "team_a": 2, "finished": False}
                for i in range(380)]
    fixtures[0].update(finished=True, event=1, team_h_score=0, team_a_score=0,
                       kickoff_time="2026-08-15T12:00:00Z")
    assert update_match_history(bootstrap, fixtures, path)["finished"] == 1
    saved = path.read_bytes()
    data = json.loads(saved)
    assert data["historical_seasons"] == seed
    assert data["official_fpl_seasons"]["2026-27"]["matches"]["1"]["home_goals"] == 0
    assert not update_match_history(bootstrap, fixtures, path)["changed"]
    assert path.read_bytes() == saved
    fixtures[0]["team_h_score"] = 2
    assert update_match_history(bootstrap, fixtures, path)["changed"]
    saved = path.read_bytes()
    fixtures[0]["finished"] = False
    with pytest.raises(ValueError, match="omits"):
        update_match_history(bootstrap, fixtures, path)
    assert path.read_bytes() == saved


def test_market_input_loader_joins_official_fixtures_without_solio(monkeypatch):
    from datetime import datetime, timedelta, timezone
    import pytest
    from src import fpl_feed, market_odds

    now = datetime.now(timezone.utc)
    kickoff = (now + timedelta(days=2)).isoformat()
    stamp = (now - timedelta(minutes=5)).isoformat()
    snapshot = {
        "next_gameweek": 14,
        "bootstrap": {"teams": [{"id": 1, "name": "Man Utd"},
                                {"id": 2, "name": "Coventry"}]},
        "fixtures": [{"id": 123, "event": 14, "team_h": 1, "team_a": 2,
                      "kickoff_time": kickoff, "started": False}],
    }
    quotes = [{
        "home_team": "Manchester United", "away_team": "Coventry City",
        "commence_time": kickoff, "bookmakers": [{"markets": [
            {"key": "h2h", "last_update": stamp, "outcomes": [
                {"name": "Manchester United", "price": 1.8},
                {"name": "Draw", "price": 4.0},
                {"name": "Coventry City", "price": 5.0}]},
            {"key": "totals", "last_update": stamp, "outcomes": [
                {"name": "Over", "point": 2.5, "price": 2.0},
                {"name": "Under", "point": 2.5, "price": 2.0}]},
        ]}],
    }]
    from src import projected_goals

    monkeypatch.setattr(fpl_feed, "fetch_analysis_snapshot", lambda: snapshot)
    monkeypatch.setattr(market_odds, "fetch_market_odds", lambda: quotes)

    def forbidden(*args, **kwargs):
        raise AssertionError("Solio was requested despite complete Odds API data")

    monkeypatch.setattr(projected_goals, "solio_rows", forbidden)
    result = market_odds.load_market_inputs()
    assert result["markets"][0]["fixture_id"] == 123
    assert result["markets"][0]["over_probability"] == 0.5
    assert result["solio"] is None
    assert result["source"] == "The Odds API"
    quotes[0]["away_team"] = "Chelsea"
    monkeypatch.setattr(projected_goals, "solio_rows",
                        lambda *args: (14, [{"goals": 1.5}], now))
    result = market_odds.load_market_inputs()
    assert result["markets"] == []
    assert result["source"] == "Solio Analytics"
    assert result["solio"]["gameweek"] == 14
