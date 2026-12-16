import json
from pathlib import Path

from tools.native_delivery_summary import snapshot, summarize

URL = "https://x.com/i/web/status/123"


def test_native_summary_counts_only_new_confirmed_permalink(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("data").mkdir()
    path = Path("data/editorial_x_receipts.json")
    path.write_text(json.dumps({"old": {"status": "sent", "x_url": URL,
                                       "sent_at": "2026-12-16T12:00:00Z"}}))
    before = snapshot()
    path.write_text(json.dumps({
        "old": {"status": "sent", "x_url": URL, "sent_at": "2026-12-16T12:00:00Z"},
        "new": {"status": "sent", "x_url": URL + "4", "sent_at": "2026-12-16T13:00:00Z"},
        "pending": {"status": "awaiting", "buffer_id": "abc"},
        "rejected": {"status": "needs_review"},
        "invalid": {"status": "sent", "x_url": "https://buffer.com/abc",
                    "sent_at": "2026-12-16T13:00:00Z"},
        "bad_time": {"status": "sent", "x_url": URL + "5", "sent_at": "not-a-date"},
    }))
    after = snapshot()
    report = summarize(before, after)
    assert "New confirmed native X receipts this run: **1**" in report
    assert URL + "4" in report
    assert URL + "5" not in report
    assert "editorial_x_receipts | 1 | 1 | 1 | 2 |" in report
    assert "buffer.com" not in report


def test_native_summary_noop_and_cross_lane_dedup(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    before = snapshot()
    assert "No new confirmed native X receipt" in summarize(before, before)
    Path("data").mkdir()
    row = {"status": "sent", "x_url": URL, "sent_at": "2026-12-16T13:00:00Z"}
    for name in ("editorial_x_receipts", "xg8_receipts"):
        Path("data", name + ".json").write_text(json.dumps({"new": row}))
    assert "New confirmed native X receipts this run: **1**" in summarize(before, snapshot())
