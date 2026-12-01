from datetime import datetime, timezone
from src.press_schedule import event_windows

POLICY = {"timezone": "America/New_York", "post_offset_hours": 1.5,
          "daytime_start": "08:00", "daytime_end": "21:00", "minimum_gap_minutes": 20}


def dt(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def sample():
    b = {"events": [{"id": 4, "is_next": True, "deadline_time": "2026-10-06T16:30:00Z"}]}
    f = [{"id": 1, "event": 4, "team_h": 1, "team_a": 2, "kickoff_time": "2026-10-06T18:00:00Z"},
         {"id": 2, "event": 4, "team_h": 3, "team_a": 4, "kickoff_time": "2026-10-07T18:00:00Z"}]
    return b, f


def run(b, f, **kwargs):
    return event_windows(b, f, now=kwargs.pop("now", dt("2026-10-06T10:00:00")),
                         snapshot_id="same", policy=POLICY, **kwargs)


def test_first_kickoff_and_multiday():
    b, f = sample()
    w, s = run(b, f)
    assert len(w) == len(s) == 2
    assert w[0]["target_eastern"] == "2026-10-06T11:00:00-04:00"
    assert w[1]["target_eastern"] == "2026-10-07T12:30:00-04:00"
    assert not w[0]["deadline_discrepancy"]
    assert all(x["readiness"] == "awaiting_news" for x in w)


def test_after_deadline_later_matchday():
    b, f = sample()
    b["events"][0].update(is_next=False, is_current=True)
    w, _ = run(b, f, now=dt("2026-10-07T10:00:00"))
    assert [x["fixture_ids"] for x in w] == [[2]]
    assert w[0]["reference_type"] == "first_kickoff"


def test_deadline_change_and_duplicate():
    b, f = sample()
    w, _ = run(b, f)
    b["events"][0]["deadline_time"] = "2026-10-06T17:00:00Z"
    changed, planned = run(b, f, blocked_keys=["press_conference:" + w[0]["window_id"]])
    assert changed[0]["window_id"] == w[0]["window_id"]
    assert changed[0]["deadline_discrepancy"]
    assert planned[0]["status"] == "duplicate_or_unresolved"


def test_reschedule_previously_published_fixture_not_repeated():
    b, f = sample()
    f[0]["kickoff_time"] = f[1]["kickoff_time"]
    w, _ = run(b, f, published_fixture_ids=[1])
    assert w[0]["active_fixture_ids"] == [2]


def test_night_shift_and_cutoff():
    b, f = sample()
    b["events"][0]["deadline_time"] = "2026-10-06T12:30:00Z"
    f[0]["kickoff_time"] = "2026-10-06T14:00:00Z"
    w, s = run(b, f)
    assert w[0]["adjustment_reason"] == "nearest_safe_daytime_slot"
    assert s[0]["scheduled_at"] == "2026-10-06T12:00:00+00:00"


def test_missing_kickoff_omitted():
    b, f = sample()
    f[1]["kickoff_time"] = None
    assert len(run(b, f)[0]) == 1
