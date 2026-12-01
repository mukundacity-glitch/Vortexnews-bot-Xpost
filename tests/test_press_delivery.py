"""The separate press owner must distinguish delivery from a quiet/dry run."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from tools import press_publish as press


def test_official_press_dry_run_uses_local_artwork_and_archived_fixtures(monkeypatch, tmp_path, capsys):
    from PIL import Image, ImageColor
    from src import fpl_feed
    from src.rendering.press_preview import CORAL, GOLD, PANELS, PURPLE

    now = datetime(2026, 12, 1, 20, tzinfo=timezone.utc)
    history = tmp_path / "history.json"
    history.write_text(json.dumps({
        "schema_version": 1,
        "official_fpl_seasons": {"2026-27": {"matches": {"99": {}}}},
    }))
    monkeypatch.setattr(fpl_feed, "MATCH_HISTORY_PATH", history)
    monkeypatch.setattr(press, "utcnow", lambda: now)
    teams = [{"id": i, "name": f"Club {i}", "short_name": f"C{i}"} for i in (1, 2, 3)]
    players = [
        {"id": i, "team": i, "web_name": name, "status": flag, "news": note,
         "news_added": now.isoformat(), "chance_of_playing_next_round": chance}
        for i, (name, flag, note, chance) in enumerate([
            ("Returning player", "i", "Ankle injury - Expected back 5 Dec", 0),
            ("Fitness doubt", "d", "Thigh injury - 75% chance of playing", 75),
            ("Archived fixture player", "s", "Suspended until 5 Dec", 0),
        ], start=1)
    ]
    monkeypatch.setattr(press, "fetch_fpl_bootstrap", lambda: {
        "teams": teams, "elements": players, "events": [
            {"id": 1, "deadline_time": "2026-08-21T17:30:00Z"},
            {"id": 14, "deadline_time": "2026-12-05T11:00:00Z"},
        ],
    })
    monkeypatch.setattr(press, "fetch_fpl_fixtures", lambda: [
        {"id": 98, "event": 14, "team_h": 1, "team_a": 2, "kickoff_time": "2026-12-05T12:30:00Z"},
        {"id": 99, "event": 14, "team_h": 3, "team_a": 1, "kickoff_time": "2026-12-05T12:30:00Z"},
    ])
    publisher = Mock(side_effect=AssertionError("dry run invoked the publisher"))
    monkeypatch.setattr(press, "run", publisher)

    assert press.main(["--dry-run", "--output-dir", str(tmp_path)]) == 0
    publisher.assert_not_called()
    caption = (tmp_path / "press_conference.txt").read_text()
    assert "GW14" in caption and "Official FPL API" in caption
    assert "Returning player" in caption and "Fitness doubt" in caption
    assert "Archived fixture player" not in caption
    assert caption.strip() in capsys.readouterr().out
    assert PANELS[0][2] - PANELS[0][0] == PANELS[1][2] - PANELS[1][0] == 924
    with Image.open(tmp_path / "press_conference.png") as graphic:
        assert graphic.size == (1920, 1080)
        assert graphic.getpixel((25, 300)) == graphic.getpixel((973, 300)) == ImageColor.getrgb(PURPLE)
        left = graphic.crop((620, 250, 925, 295)).getcolors(20000)
        right = graphic.crop((1568, 250, 1873, 295)).getcolors(20000)
        assert ImageColor.getrgb(CORAL) in {color for _, color in left}
        assert ImageColor.getrgb(GOLD) in {color for _, color in right}


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("result,ledger,dry_run,expected,locked", [
    (True, True, False, 0, True),
    (False, True, False, 0, True),  # X duplicate receipt, no new post.
    (False, False, False, 1, False),
    (False, False, True, 0, False),
    (KeyError("private-response"), False, False, 1, False),
])
def test_press_delivery_outcome_is_honest_and_retryable(
    monkeypatch, tmp_path, capsys, result, ledger, dry_run, expected, locked, late,
):
    now = datetime.now(timezone.utc)
    deadline = now + timedelta(minutes=75)
    decision = SimpleNamespace(may_publish=True, fingerprint="press-fingerprint",
                               source_url="https://www.premierleague.com/en/news/test",
                               verified_facts={"roundup": ["A verified manager update"]})
    repository = Mock()
    repository.has_publication_fingerprint.side_effect = [False, ledger]
    runtime = SimpleNamespace(
        live_enabled=True, database_was_empty=False, repository=repository,
        config=SimpleNamespace(rollout_config={
            "database_rebuild_environment_variable": "TEST_PRESS_REBUILD",
            "database_rebuild_required_value": "ACK",
        }), sources=Mock(), verify_observations=Mock(return_value=decision), close=Mock(),
    )
    client = SimpleNamespace(set_cookies=Mock(), http=SimpleNamespace(aclose=AsyncMock()))
    status_path, lock_path = tmp_path / "run.json", tmp_path / "lock.json"
    collection = tmp_path / "collection.json"
    collection.write_text(json.dumps({"event_id": "5", "items": [{"id": "article"}]}))
    monkeypatch.setattr(press, "COLLECTION_PATH", collection)
    monkeypatch.setattr(press, "RUN_STATUS_PATH", status_path)
    monkeypatch.setattr(press, "LOCK_PATH", lock_path)
    clock = iter([now, deadline-timedelta(minutes=60)]) if late else None
    monkeypatch.setattr(press, "utcnow", lambda: next(clock, deadline-timedelta(minutes=60)) if clock else now)
    monkeypatch.setattr(press, "fetch_fpl_bootstrap", lambda: {
        "events": [{"id": 5, "name": "Gameweek 5", "deadline_time": deadline.isoformat()}],
    })
    monkeypatch.setattr(press, "VerificationRuntime", lambda **kwargs: runtime)
    monkeypatch.setattr(press, "_candidate", lambda raw, rt: (1, now.isoformat(), {}, {}))
    monkeypatch.setattr(press, "validate_official_press_conference", lambda *args: SimpleNamespace(ok=True))
    monkeypatch.setattr(press.bot, "_VERIFICATION_RUNTIME", None)
    monkeypatch.setattr(press.bot, "_v2_project_verified_facts", lambda *args: None)
    monkeypatch.setattr(press.bot, "load_data", lambda: {})
    monkeypatch.setattr(press.bot, "save_data", Mock())
    monkeypatch.setattr(press.bot, "ENABLE_AUTOPOST", True)
    monkeypatch.setattr(press.bot, "DRY_RUN", dry_run)
    monkeypatch.setattr(press.bot, "in_cooldown", lambda data: False)
    monkeypatch.setattr(press.bot, "check_daily_limit", lambda data: True)
    monkeypatch.setattr(press.bot, "_recent_post_count", lambda *args: 0)
    monkeypatch.setattr(press.bot, "build_draft", AsyncMock(return_value={}))
    monkeypatch.setattr(press.bot, "Client", lambda language: client)
    monkeypatch.setattr(press.bot, "X_POST_AUTH_TOKEN", "test-only")
    monkeypatch.setattr(press.bot, "X_POST_CT0_TOKEN", "test-only")
    monkeypatch.setattr(press.bot, "POST_JITTER_RANGE_S", (0, 0))
    post = AsyncMock(side_effect=result) if isinstance(result, Exception) else AsyncMock(return_value=result)
    monkeypatch.setattr(press.bot, "post_item", post)

    assert asyncio.run(press.run()) == (0 if late else expected)
    status = json.loads(status_path.read_text())
    assert status["posted_count"] == (0 if late else int(result is True))
    assert lock_path.exists() is (False if late else locked)
    assert bool(status.get("posting_failures")) == (not late and expected == 1)
    assert "private-response" not in capsys.readouterr().out
    client.http.aclose.assert_awaited_once()
    runtime.close.assert_called_once()
    if late:
        assert status["run_exit"] == "publication_cutoff_reached"
        post.assert_not_awaited()
    else:
        post.assert_awaited_once()
