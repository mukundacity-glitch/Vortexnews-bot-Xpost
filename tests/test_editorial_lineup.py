from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from src.central_scheduler import ET
from src.editorial_lineup import build_lineup
from src.fpl_feed import team_form
from src.market_odds import _utc

MONDAY = datetime(2026, 12, 7, 7, tzinfo=ET)


def snapshot(now):
    teams = {1: "Arsenal", 2: "Chelsea"}
    fixtures = [
        {"id": i, "event": i, "kickoff_time": (now - timedelta(days=12-i)).isoformat(),
         "team_h": 1, "team_a": 2, "team_h_score": 3 if i % 2 else 1,
         "team_a_score": 0, "finished": True}
        for i in range(1, 12)
    ]
    fixtures.append({"id": 12, "event": 12, "kickoff_time": (now + timedelta(hours=4)).isoformat(),
                     "team_h": 2, "team_a": 1, "finished": False})
    return {
        "bootstrap": {
            "teams": [{"id": i, "short_name": name[:3].upper()} for i, name in teams.items()],
            "events": [{"id": 12, "deadline_time": (now + timedelta(hours=2)).isoformat()}],
            "elements": [
                {"id": i, "web_name": f"Player {i}", "now_cost": 40 + i, "element_type": i % 3 + 2,
                 "status": "a", "form": i, "points_per_game": i + 1, "selected_by_percent": i + 2,
                 "total_points": i + 10, "goals_scored": i + 15, "assists": i + 20,
                 "ep_next": i + 3, "event_points": i + 4, "transfers_in_event": i * 40}
                for i in range(1, 10)
            ],
        },
        "fixtures": fixtures,
        "team_form": team_form(teams, fixtures),
    }


@pytest.mark.parametrize("day", range(7))
def test_weekday_lineup_has_seven_unique_drafts_with_sufficient_evidence(day):
    now = MONDAY + timedelta(days=day)
    lineup = build_lineup(snapshot(now), {}, now)
    slots = lineup["slots"]
    assert lineup["target_count"] == len(slots) == 7
    assert len({s["title"] for s in slots}) == 7
    assert len({s["caption"].partition(" | ")[2] for s in slots}) == 7
    assert [s["time"] for s in slots] == sorted(s["time"] for s in slots)
    assert lineup["x_posts"] == 0


def test_existing_reservations_keep_their_times_and_replace_flexible_slots():
    receipts = {
        "season:gw12:press": ("10:05", "reserved"),
        "season:gw12:projected_pre": ("10:25", "reserved"),
        "season:gw12:players": ("10:45", "reserved"),
        "season:gw12:availability_28h": ("16:55", "reserved"),
        "season:gw11:manager_review": ("18:30", "reserved"),
        "price:2026-12-07": ("19:30", "reserved"),
        "season:gw12:projected_after": ("21:25", "spacing_conflict"),
    }
    receipts = {key: {"release_status": status, "scheduled_for": f"2026-12-07T{clock}:00-05:00"}
                for key, (clock, status) in receipts.items()}
    before = deepcopy(receipts)
    slots = build_lineup(snapshot(MONDAY), receipts, MONDAY)["slots"]
    assert receipts == before
    assert len(slots) == 7
    assert {row["draft_key"]: row["time"] for row in slots if "draft_key" in row} == {
        key: receipt["scheduled_for"] for key, receipt in receipts.items()
        if receipt["release_status"] == "reserved"
    }
    assert all(_utc(b["time"]) - _utc(a["time"]) >= timedelta(minutes=20)
               for a, b in zip(slots, slots[1:]))
    assert not any(s["title"] == "Price Watch" for s in slots)


def test_missing_price_uses_factual_fallback_at_same_time():
    slots = build_lineup(snapshot(MONDAY), {}, MONDAY)["slots"]
    slot = next(s for s in slots if s["time"].startswith("2026-12-07T19:30"))
    assert slot["fills_slot_for"] == "Price Watch"
    assert slot["title"] != "Confirmed Price Changes"
    assert "caption" in slot
