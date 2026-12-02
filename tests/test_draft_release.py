from datetime import datetime, timedelta, timezone

from PIL import Image

from src.central_scheduler import new_state
from src.draft_release import DAILY_LIMIT, fingerprint, reserve
from tools.draft_scheduler import execute, expire_pending

SLOT = datetime(2026, 12, 2, 1, tzinfo=timezone.utc)


def job(kind, at, *, key=None, cutoff=None):
    return {"key": key or kind, "kind": kind, "gameweek": 14,
            "target": at.isoformat(), "cutoff": cutoff.isoformat() if cutoff else None}


def reserved(at, content=None):
    return {"release_status": "reserved", "scheduled_for": at.isoformat(), "content_key": content}


def test_daily_limit_and_minimum_gap_use_eastern_calendar_dates():
    seats = [reserved(SLOT - timedelta(hours=1, minutes=20*i)) for i in range(DAILY_LIMIT)]
    assert reserve(job("radar", SLOT), seats, SLOT, "a") == {"release_status": "daily_limit"}

    midnight = datetime(2026, 12, 2, 5, tzinfo=timezone.utc)
    prior = [reserved(midnight-timedelta(minutes=10))]
    assert reserve(job("radar", midnight), prior, midnight, "a")["release_status"] == "spacing_conflict"
    at = midnight + timedelta(minutes=10)
    assert reserve(job("radar", at), prior, at, "a")["scheduled_for"] == at.isoformat()


def test_only_the_personal_plan_can_move_around_an_existing_slot():
    slots = [reserved(SLOT)]
    with_cutoff = SLOT + timedelta(hours=1)
    proposal = job("manager_plan", SLOT, cutoff=with_cutoff)
    picked = reserve(proposal, slots, SLOT, "plan")
    assert picked["scheduled_for"] == (SLOT+timedelta(minutes=20)).isoformat()
    assert slots[0]["scheduled_for"] == SLOT.isoformat()
    blocked = reserve(job("price", SLOT, cutoff=with_cutoff), slots, SLOT, "price")
    assert blocked["release_status"] == "spacing_conflict"


def test_press_sequence_requires_verified_anchor_and_keeps_exact_offsets():
    press = job("press", SLOT)
    assert reserve(press, [], SLOT, "p")["release_status"] == "awaiting_verified_press_report"
    later = SLOT+timedelta(minutes=20)
    projected = job("projected_pre", later)
    projected["verified_press_report_at"] = SLOT.isoformat()
    assert reserve(projected, [reserved(SLOT)], later, "projection")["scheduled_for"] == later.isoformat()
    assert reserve(projected, [reserved(SLOT)], later+timedelta(seconds=1), "projection")[
        "release_status"] == "slot_expired"
    projected["target"] = (later+timedelta(minutes=1)).isoformat()
    assert reserve(projected, [reserved(SLOT)], later, "projection")["release_status"] == "invalid_protected_offset"


def test_complete_press_report_anchors_both_followups_without_moving_offsets(tmp_path):
    state = new_state()
    cutoff = SLOT + timedelta(hours=2)
    jobs = [job(kind, SLOT, key=f"season:gw14:{kind}", cutoff=cutoff)
            for kind in ("press", "projected_pre", "players")]
    complete = False

    def render(item, directory):
        Image.new("RGB", (400, 400), "white").save(directory / "report.png")
        (directory / "caption.txt").write_text(item["kind"])
        return {"press_report_verified": complete}

    partial = execute(jobs, state, tmp_path / "partial", render, clock=lambda: SLOT)
    assert all(row["release_status"] == "awaiting_verified_press_report" for row in partial)
    assert not state["done"]
    complete = True
    verified_at = SLOT + timedelta(minutes=20)
    results = execute(jobs, state, tmp_path / "complete", render, clock=lambda: verified_at)
    assert [row["scheduled_for"] for row in results] == [
        (verified_at + timedelta(minutes=offset)).isoformat() for offset in (0, 20, 40)
    ]
    assert state["done"][jobs[0]["key"]]["verified_press_report_at"] == verified_at.isoformat()
    assert not state["pending"]
    assert all("verified_press_report_at" not in row for row in jobs)


def test_preview_does_not_create_a_press_release_anchor(tmp_path):
    state = new_state()
    candidate = job("press", SLOT, key="season:gw14:press")

    def render(item, directory):
        Image.new("RGB", (400, 400), "white").save(directory / "report.png")
        (directory / "caption.txt").write_text(item["kind"])
        return {"press_report_verified": True}

    receipt, = execute([candidate], state, tmp_path, render, clock=lambda: SLOT, preview=True)
    assert receipt["release_status"] == "awaiting_verified_press_report"
    assert not state["done"]


def test_same_two_edition_facts_cannot_reserve_two_slots_across_runs(tmp_path):
    state = new_state()

    def graphic(job, directory):
        Image.new("RGB", (400, 400), "white").save(directory / "daily.png")
        (directory / "caption.txt").write_text("Different timestamp " + job["target"])
        return {"facts": [14, "same"]}

    earlier = job("availability_after", SLOT)
    later = SLOT+timedelta(hours=1)
    followup = job("availability_28h", later)
    first, = execute([earlier], state, tmp_path / "one", graphic, clock=lambda: SLOT)
    second, = execute([followup], state, tmp_path / "two", graphic, clock=lambda: later)
    assert first["release_status"] == "reserved"
    assert second["release_status"] == "duplicate_content"
    assert first["hashes"] != second["hashes"]
    assert first["content_key"] == second["content_key"] == fingerprint("availability", 14, [14, "same"])


def test_failed_draft_records_missed_window_without_consuming_capacity(tmp_path):
    state = new_state()
    cutoff = SLOT+timedelta(minutes=20)
    candidate = job("price", SLOT, cutoff=cutoff)
    def fail(*args):
        raise ValueError("Missing verified data")

    row, = execute([candidate], state, tmp_path, fail, clock=lambda: SLOT)
    assert row["status"] == "retry_required"
    assert not state["done"] and state["pending"]["price"]["last_error"] == "ValueError"
    expire_pending(state, cutoff)
    assert state["pending"] == {}
    assert state["missed"]["price"]["reason"] == "retry_window_closed"
