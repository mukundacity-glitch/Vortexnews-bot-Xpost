from datetime import datetime, timedelta, timezone

import pytest

from src.publishing_schedule import effective_buffer_mode, news_hold_reason


def test_only_confirmed_canary_promotes():
    state = {"buffer_x_canary_post_id": "123", "stories": {}}
    assert effective_buffer_mode("canary", state) == "canary"
    state["stories"]["example"] = {"x_post_id": "123", "x_post_url": "https://x.com/i/web/status/123"}
    assert effective_buffer_mode("canary", state) == "live"
    for value in ("", "off", "paused", "typo"):
        assert effective_buffer_mode(value, state) == "off"
    assert effective_buffer_mode("live", {}) == "live"


@pytest.mark.parametrize("status", ["reserved", "awaiting"])
def test_unresolved_fdr_receipt_blocks_new_news(status):
    now = datetime.now(timezone.utc)
    assert news_hold_reason({"slot": {"status": status}}, now) == "fdr_receipt_pending"


def test_validated_fdr_reserves_next_gap_and_news_resumes():
    now = datetime.now(timezone.utc)
    assert news_hold_reason({}, now, reserved_gap=True) == "fdr_validated_slot_waiting_for_gap"
    assert news_hold_reason({}, now) is None
    state = {"slot": {"status": "sent", "sent_at": (now-timedelta(minutes=29)).isoformat()}}
    assert news_hold_reason(state, now) == "fdr_posting_gap"
    assert news_hold_reason(state, now+timedelta(minutes=1)) is None
