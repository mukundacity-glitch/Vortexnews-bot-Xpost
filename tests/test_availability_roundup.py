"""Step 4 identity, scope, and rendering checks."""
from datetime import datetime, timedelta, timezone

from PIL import Image

from src.availability_receipts import published_updates, update_id
from src.availability_roundup import audit_text, build_roundup, caption
from src.rendering.availability_roundup import render

NOW = datetime(2026, 12, 2, 15, 10, tzinfo=timezone.utc)


def snapshot():
    teams = [{"id": 1, "name": "Arsenal", "short_name": "ARS", "code": 3},
             {"id": 2, "name": "Chelsea", "short_name": "CHE", "code": 8}]
    players = []
    for pid, status, age in ((1, "i", 1), (2, "s", 1), (3, "d", 1), (4, "a", 1),
                             (5, "i", 20), (6, "a", 1), (7, "a", 1), (8, "u", 1)):
        players.append({"id": pid, "code": 100+pid, "web_name": f"Player {pid}",
                        "team": 1, "element_type": 3, "now_cost": 55, "selected_by_percent": str(30-pid),
                        "chance_of_playing_next_round": 75 if status == "d" else None,
                        "minutes": 500, "status": status, "news": "" if status == "a" else "Official FPL update",
                        "news_added": (NOW-timedelta(days=age)).isoformat()})
    fixtures = [{"id": i, "event": gw, "team_h": 1, "team_a": 2, "finished": gw < 14,
                 "team_h_difficulty": 2, "team_a_difficulty": 4,
                 "kickoff_time": (NOW+timedelta(days=gw-13)).isoformat()}
                for i, gw in enumerate((11, 12, 13, 14, 15, 16), 1)]
    events = [{"id": gw, "finished": gw < 14, "deadline_time": (NOW+timedelta(days=gw-14, hours=19)).isoformat()}
              for gw in (1, 11, 12, 13, 14, 15, 16)]
    return {"bootstrap": {"teams": teams, "events": events, "elements": players},
            "fixtures": fixtures, "next_gameweek": 14}


def history(pid):
    return [{"element": pid if pid != 7 else 77, "fixture": idx, "round": gw,
             "was_home": True, "opponent_team": 2,
             "starts": 0 if pid == 6 and idx == 2 else 1, "minutes": 87}
            for idx, gw in enumerate((11, 12, 13), 1)]


def test_roundup_uses_recent_flags_and_confirmed_minutes(tmp_path):
    report = build_roundup(snapshot(), NOW, history_loader=history,
                           portrait_loader=lambda code: Image.new("RGBA", (110, 140), "navy"))
    assert {key: [row["player"]["id"] for row in rows] for key, rows in report["rows"].items()} == {
        "i": [1], "s": [2], "d": [3], "likely": [4],
    }
    assert report["rows"]["likely"][0]["recent_minutes"] == 261
    assert report["rows"]["likely"][0]["fixtures"] == [(14, "CHE", "H", 2), (15, "CHE", "H", 2), (16, "CHE", "H", 2)]
    text = caption(report)
    assert "Suspended: Player 2" in text and "Likely starters: Player 4" in text
    assert len(text) <= 280
    audit = audit_text(report)
    assert "FPL chance: 75" in audit and "261 minutes from three starts" in audit
    assert "GW14 CHE (H) FDR 2" in audit
    output = tmp_path / "availability.png"
    render(report, output)
    with Image.open(output) as image:
        assert image.size == (1920, 1080) and image.getpixel((0, 0)) == (255, 255, 255)


def test_roundup_omits_only_identical_official_updates_confirmed_on_x():
    data = snapshot()
    injury, suspension, doubt = data["bootstrap"]["elements"][:3]
    ledger = {"published_fpl_updates": {
        update_id(injury): "12345", update_id(suspension): None, update_id(doubt): "67890",
    }}
    doubt["news"] = "New official update after a fitness test"
    report = build_roundup(data, NOW, history_loader=history,
                           portrait_loader=lambda code: Image.new("RGBA", (110, 140), "navy"),
                           exclude_updates=published_updates(ledger))
    assert {key: [row["player"]["id"] for row in rows] for key, rows in report["rows"].items()} == {
        "i": [], "s": [2], "d": [3], "likely": [4],
    }


