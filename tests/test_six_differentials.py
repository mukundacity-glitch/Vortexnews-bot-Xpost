from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from src.central_scheduler import new_state, plan
from src.six_differentials import caption


def fixture():
    return {"bootstrap": {"events": [
        {"id": 1, "deadline_time": "2026-08-21T17:30:00Z"},
        {"id": 13, "deadline_time": "2026-11-28T11:00:00Z", "finished": True},
        {"id": 14, "deadline_time": "2026-12-05T11:00:00Z"}], "elements": []},
        "fixtures": [{"event": 14, "team_h": 1, "team_a": 2, "finished": False}]}


def test_wednesday_only_and_date_dedup():
    data = fixture()
    now = datetime(2026, 12, 2, 19, 45, tzinfo=timezone.utc)
    state = new_state()
    items = [j for j in plan(data, state, now) if j["kind"] == "six_differentials"]
    assert len(items) == 1
    state["done"][items[0]["key"]] = {"generated_at": now.isoformat()}
    assert not any(j["kind"] == "six_differentials" for j in plan(data, state, now + timedelta(minutes=20)))
    assert not any(j["kind"] == "six_differentials" for j in plan(data, new_state(), now + timedelta(days=1)))


def test_existing_due_jobs_take_priority():
    data = fixture()
    now = datetime(2026, 12, 2, 19, 45, tzinfo=timezone.utc)
    state = new_state()
    state["done"]["existing"] = {"generated_at": now.isoformat()}
    assert not any(j["kind"] == "six_differentials" for j in plan(data, state, now))
    # An overdue availability job takes precedence if one is due.
    state = new_state()
    state["observed_finished"]["2026-08-21:13"] = (now - timedelta(hours=2)).isoformat()
    assert not any(j["kind"] == "six_differentials" for j in plan(data, state, now))


def test_caption_five_lines_and_four_hashtags():
    players = [{"id": i, "name": f"Player {i}"} for i in range(1, 7)]
    report = SimpleNamespace(players=players, gw=14,
                             extra={"details": {"1": {"fpl_ep_next": 5.2}}})
    snapshot = SimpleNamespace(name=lambda p: p["name"])
    text = caption(report, snapshot, datetime(2026, 12, 2, 19, 45, tzinfo=timezone.utc))
    assert len(text) <= 280 and len(text.splitlines()) == 5
    assert text.splitlines()[-1] == "#FPL #GW14 #FPLVORTEX #FPLDifferentials"


def test_white_and_gold_board_renders_doubles_and_role_stats(tmp_path, monkeypatch):
    from PIL import Image

    from src.rendering import six_differentials as board

    portrait = Image.new("RGBA", (110, 140), "blue")
    monkeypatch.setattr(board, "official_portrait", lambda code: portrait)
    monkeypatch.setattr(board, "local_badge", lambda team: portrait)
    players = [
        {"id": i, "code": i, "team": 1, "minutes": 1420,
         "expected_goals": "4.31", "expected_assists": "2.05"}
        for i in range(1, 7)
    ]
    details = {
        str(i): {
            "fpl_ep_next": 7.83, "fixtures": [("ARS", "H", 4, 3), ("MUN", "A", 3, 1)],
            "l3_points": 16, "l3_minutes": 270,
            "metrics": {
                "POSITION": ("GK", "DEF", "MID", "FWD", "DEF", "MID")[i-1],
                "PRICE": "£10.5m", "OWNERSHIP": "9.9%", "FORM": "7.2",
                "TOTAL PTS": "88", "MINUTES": "1420", "CS": "5", "DC ACTIONS": "112",
                "SAVES": "50",
            },
        }
        for i in range(1, 7)
    }
    report = SimpleNamespace(gw=24, players=players, extra={"details": details})
    snapshot = SimpleNamespace(teams={1: {}}, team=lambda p: "NEW",
                               name=lambda p: "Jan Paul van Hecke")
    output = tmp_path / "six-differentials.png"

    board.render(report, snapshot, output, ("@FPLVortexDailyBot", "@fplvortex"))

    with Image.open(output) as graphic:
        assert graphic.size == (1920, 1080)
        assert graphic.getpixel((0, 0)) == (255, 255, 255)
    assert list(tmp_path.iterdir()) == [output]


def test_pending_press_retry_does_not_starve_wednesday_editorial():
    data = fixture()
    data["bootstrap"]["events"][-1]["deadline_time"] = "2026-12-03T11:00:00Z"
    now = datetime(2026, 12, 2, 19, 45, tzinfo=timezone.utc)
    state = new_state()
    jobs = plan(data, state, now)
    press = next(j for j in jobs if j["kind"] == "press")
    for j in jobs:
        if j["kind"] != "press":
            state["done"][j["key"]] = {}
    assert not any(j["kind"] == "six_differentials" for j in plan(data, state, now))
    state["pending"] = {press["key"]: {**press, "last_error": "ValueError"}}
    assert [j["kind"] for j in plan(data, state, now)] == ["press", "six_differentials"]
