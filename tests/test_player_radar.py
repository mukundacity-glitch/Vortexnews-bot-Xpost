from datetime import date, datetime, timedelta, timezone

from PIL import Image

from src.central_scheduler import new_state, plan
from src.player_radar import recent_players
from tools.draft_scheduler import execute


def snapshot():
    return {
        "bootstrap": {
            "events": [
                {"id": 1, "deadline_time": "2026-08-21T17:30:00Z"},
                {"id": 15, "deadline_time": "2026-12-07T23:00:00Z"},
            ],
            "elements": [],
        },
        "fixtures": [],
    }


def due(state, at):
    return [job for job in plan(snapshot(), state, at) if job["kind"] == "radar"]


def test_radar_at_1130_eastern_with_friday_excluded():
    state = new_state()
    monday = datetime(2026, 11, 30, 16, 30, tzinfo=timezone.utc)
    friday = monday + timedelta(days=4)
    summer = datetime(2026, 9, 3, 15, 30, tzinfo=timezone.utc)
    assert len(due(state, monday)) == len(due(state, summer)) == 1
    assert due(state, monday - timedelta(minutes=1)) == []
    assert len(due(state, monday + timedelta(minutes=20))) == 1
    assert len(due(state, monday + timedelta(minutes=89))) == 1
    assert due(state, monday + timedelta(minutes=90)) == []
    assert due(state, friday) == []
    for offset in range(7):
        assert len(due(state, monday + timedelta(days=offset))) == (0 if offset == 4 else 1)


def test_radar_spacing_and_receipt_prevent_duplicate_editions(tmp_path):
    now = datetime(2026, 11, 30, 16, 30, tzinfo=timezone.utc)
    state = new_state()
    job = due(state, now)[0]
    state["done"]["radar:2026-11-29"] = {"generated_at": (now-timedelta(hours=2)).isoformat()}
    assert due(state, now) == []
    state["done"].clear()

    def handler(job, directory):
        Image.new("RGB", (400, 400), "white").save(directory / "player-radar.png")
        (directory / "caption.txt").write_text("Verified player comparison", encoding="utf-8")
        return {"player_ids": [14, 16]}

    result = execute([job], state, tmp_path, handler, clock=lambda: now)
    assert result[0]["player_ids"] == [14, 16]
    assert due(state, now + timedelta(minutes=15)) == []
    assert recent_players(state, date(2026, 12, 1)) == {14, 16}
    assert recent_players(state, date(2026, 12, 7)) == set()


def test_radar_media_uses_current_team_not_player_photo():
    from src.rendering.radar import current_club_media

    class Snapshot:
        def team_code(self, player):
            return 2
        def photo_code(self, player):
            raise AssertionError("Player-code portraits cannot establish current club")

    calls = []
    kit, crest = object(), object()
    def image_loader(session, url):
        calls.append(url)
        return kit
    def crest_loader(session, code, kind, cache):
        calls.append((code, kind))
        return crest

    assert current_club_media(None, Snapshot(), {"element_type": 4, "code": 123},
                              image_loader, crest_loader) == (kit, crest)
    assert calls == ["https://fantasy.premierleague.com/dist/img/shirts/standard/shirt_2-220.png",
                     (2, "crest")]
    assert current_club_media(None, Snapshot(), {"element_type": 1},
                              lambda _, url: calls.append(url), crest_loader) == (None, crest)
    assert calls[-2].endswith("shirt_2_1-220.png")


def test_radar_media_without_official_crest_fails_closed():
    import pytest
    from src.rendering.radar import current_club_media

    class Snapshot:
        def team_code(self, player):
            return 2

    with pytest.raises(RuntimeError, match="official current club crest"):
        current_club_media(None, Snapshot(), {"element_type": 4},
                           lambda *_: None, lambda *_: None)
