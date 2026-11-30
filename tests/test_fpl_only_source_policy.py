from __future__ import annotations

from pathlib import Path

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
    monkeypatch.setattr(
        assets,
        "resolve_team_shirt",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("fallback image used")),
    )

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
    assert source == "Official Premier League / FPL"
