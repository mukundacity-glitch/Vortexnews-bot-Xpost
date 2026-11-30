from __future__ import annotations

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



def test_unavailable_status_is_not_automatically_called_an_injury():
    from main import fetch_fpl_injury_news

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
    rows = fetch_fpl_injury_news(payload)
    assert [row["_fpl_pre_built"]["player"] for row in rows] == [
        "Player Two", "Player Four",
    ]
    assert all(row["_fpl_pre_built"]["event"] == "injury" for row in rows)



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
