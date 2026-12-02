"""The live discovery pipeline accepts only official FPL API news."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import main
from src.verification import VerificationRuntime


def _fpl():
    return {
        "teams": [
            {"id": 1, "name": "Chelsea", "short_name": "CHE"},
            {"id": 2, "name": "Brighton", "short_name": "BHA"},
        ],
        "elements": [{
            "id": 10,
            "code": 12345,
            "first_name": "Danny",
            "second_name": "Welbeck",
            "web_name": "Welbeck",
            "team": 2,
            "status": "i",
            "news": "Hamstring injury - Expected back 15 September",
            "news_added": datetime.now(timezone.utc).isoformat(),
            "chance_of_playing_this_round": 25,
            "now_cost": 55,
            "total_points": 40,
        }],
    }


def _data():
    return {
        "daily": {"date": "", "count": 0, "limit": 15},
        "stories": {}, "posted_ids": [], "pending": {}, "pending_v2": {},
        "extracted": {}, "posted_hashes": [], "posted_headlines": [],
        "posted_v2_fingerprints": [], "posted_v2_fact_signatures": [],
    }


def test_scrape_uses_only_fpl_api_and_publishes_verified_player_news(monkeypatch, tmp_path):
    fpl = _fpl()
    runtime = VerificationRuntime(fpl_data=fpl, database_path=tmp_path / "v2.sqlite3")

    monkeypatch.setattr(main, "save_data", lambda _data: None)

    try:
        queue = asyncio.run(main.scrape(_data(), fpl=fpl, verification_runtime=runtime))
        assert len(queue) == 1
        item = queue[0]
        assert item["_v2_verified"] is True
        assert item["event"] == "injury"
        assert item["player"] == "Danny Welbeck"
        assert item["source_url"] == "https://fantasy.premierleague.com/api/bootstrap-static/"
        assert item["_v2_decision"]["decision"] == "PUBLISH"
        assert item["fpl_update_id"] == main.fetch_fpl_injury_news(fpl)[0]["id"]
    finally:
        runtime.close()


def test_identical_fpl_news_gets_a_stable_non_repeating_id():
    fpl = _fpl()
    first = main.fetch_fpl_injury_news(fpl)
    second = main.fetch_fpl_injury_news(fpl)

    assert len(first) == len(second) == 1
    assert first[0]["id"] == second[0]["id"]


def test_breaking_alert_records_update_identity_only_with_confirmed_x_id(monkeypatch):
    monkeypatch.setattr(main, "save_data", lambda _data: None)
    monkeypatch.setattr(main, "move_to_posted", lambda _item: None)
    data = _data()
    update = main.fetch_fpl_injury_news(_fpl())[0]["id"]
    item = {"key": "test-story", "player": "Danny Welbeck", "stage": 4,
            "event": "injury", "sources": ["official.fpl"], "fpl_update_id": update}
    main.record_posted(item, data)
    assert "published_fpl_updates" not in data
    main.record_posted({**item, "x_post_id": "12345", "x_post_url": "https://x.com/i/status/12345"}, data)
    assert data["published_fpl_updates"] == {update: "12345"}


def test_posted_fpl_news_is_not_queued_again(monkeypatch, tmp_path):
    fpl = _fpl()
    runtime = VerificationRuntime(fpl_data=fpl, database_path=tmp_path / "v2.sqlite3")
    data = _data()
    data["posted_ids"] = [main.fetch_fpl_injury_news(fpl)[0]["id"]]
    monkeypatch.setattr(main, "save_data", lambda _data: None)

    try:
        assert asyncio.run(main.scrape(data, fpl=fpl, verification_runtime=runtime)) == []
    finally:
        runtime.close()


def test_confirmed_official_update_is_not_queued_with_new_source_timestamp(monkeypatch, tmp_path):
    fpl = _fpl()
    runtime = VerificationRuntime(fpl_data=fpl, database_path=tmp_path / "v2.sqlite3")
    data = _data()
    update = main.fetch_fpl_injury_news(fpl)[0]["id"]
    data["published_fpl_updates"] = {update: "12345"}
    fpl["elements"][0]["news_added"] = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(main, "save_data", lambda _data: None)
    try:
        assert asyncio.run(main.scrape(data, fpl=fpl, verification_runtime=runtime)) == []
    finally:
        runtime.close()


def test_no_fpl_news_means_no_story(monkeypatch, tmp_path):
    fpl = _fpl()
    fpl["elements"][0]["news"] = ""
    runtime = VerificationRuntime(fpl_data=fpl, database_path=tmp_path / "v2.sqlite3")
    monkeypatch.setattr(main, "save_data", lambda _data: None)
    try:
        assert asyncio.run(main.scrape(_data(), fpl=fpl, verification_runtime=runtime)) == []
    finally:
        runtime.close()
