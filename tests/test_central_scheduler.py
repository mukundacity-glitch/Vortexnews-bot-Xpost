from datetime import datetime, timedelta, timezone

import pytest

from src.central_scheduler import Candidate, plan

NOW = datetime(2026, 12, 1, 15, tzinfo=timezone.utc)


def candidate(kind, start=NOW, end=NOW + timedelta(hours=3), key="gw12"):
    return Candidate(kind, key, start, end, "snapshot")


def test_collisions_priority_and_gap():
    rows = plan([candidate("price_change"), candidate("projected_goals"),
                 candidate("press_conference")], now=NOW)
    assert [r["post_type"] for r in rows] == ["press_conference", "projected_goals", "price_change"]
    assert [r["scheduled_at"] for r in rows] == [
        (NOW + timedelta(minutes=n)).isoformat() for n in (0, 20, 40)]
    assert {r["snapshot_id"] for r in rows} == {"snapshot"}


def test_actual_delivery_and_duplicate():
    c = candidate("price_change")
    assert plan([c], now=NOW, published=[(c.key, NOW)])[0]["status"] == "duplicate_or_unresolved"
    assert plan([c], now=NOW, blocked_keys=[c.key])[0]["scheduled_at"] is None
    assert plan([c], now=NOW, published=[("another", NOW)])[0]["scheduled_at"] == (
        NOW + timedelta(minutes=20)).isoformat()


def test_expired_collision():
    rows = plan([candidate("price_change", end=NOW + timedelta(minutes=10)),
                 candidate("press_conference")], now=NOW)
    assert rows[1]["status"] == "no_valid_slot"


def test_time_shift():
    c = candidate("press_conference", start=NOW + timedelta(minutes=50))
    assert plan([c], now=NOW)[0]["scheduled_at"] == (NOW + timedelta(minutes=50)).isoformat()


@pytest.mark.parametrize("month,utc_hour", [(1,13),(7,12)])
def test_daytime_dst(month, utc_hour):
    start = datetime(2026, month, 1, 9, tzinfo=timezone.utc)
    row = plan([candidate("price_change", start, start + timedelta(hours=10))], now=start)[0]
    assert datetime.fromisoformat(row["scheduled_at"]).hour == utc_hour


def test_after_close_and_invalid():
    now = datetime(2026, 12, 2, 2, tzinfo=timezone.utc)
    assert plan([candidate("price_change", now, now + timedelta(hours=1))], now=now)[0]["status"] == "no_valid_slot"
    with pytest.raises(ValueError):
        plan([], now=NOW, gap_minutes=0)
    with pytest.raises(KeyError):
        plan([candidate("injury")], now=NOW)


def test_mixed_snapshots_are_rejected():
    other = Candidate("price_change", "gw12", NOW, NOW + timedelta(hours=1), "other")
    with pytest.raises(ValueError, match="one snapshot"):
        plan([candidate("press_conference"), other], now=NOW)


def test_configurable_gap():
    rows = plan([candidate("press_conference"), candidate("price_change")],
                now=NOW, gap_minutes=30)
    assert rows[1]["scheduled_at"] == (NOW + timedelta(minutes=30)).isoformat()
