from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import main
from src import fotmob_confirmed as fm

NOW = datetime(2026, 12, 7, 20, tzinfo=timezone.utc)


def row(**values):
    return {
        "playerId": 301, "name": "Test Forward",
        "fromClubId": 999, "fromClubFullName": "Outside FC",
        "toClubId": 8, "toClubFullName": "Arsenal",
        "transferType": {"localizationKey": "contract"},
        "transferDate": (NOW - timedelta(hours=1)).isoformat(),
        "fee": {"localizedFeeText": "transfer_fee", "value": 4_000_000},
        **values,
    }


def page(rows, *, league=47, list_type="league"):
    props = {"details": {"id": league, "selectedSeason": "2026/2027"},
             "transfers": {"type": list_type, "data": rows},
             "table": [{"data": {"leagueId": league, "table": {"all": [
                 {"id": i} for i in range(1, 21)
             ]}}}]}
    return '<script id="__NEXT_DATA__">' + json.dumps({"props": {"pageProps": props}}) + "</script>"


def test_uses_confirmed_league_list_alone_and_keeps_verified_details():
    move, = fm.parse_confirmed(page([row(toDate="2028-06-30T00:00:00Z")]), NOW)
    assert move.caption().startswith("Test Forward: Outside FC → Arsenal (permanent transfer)")
    assert "€4,000,000" in move.caption()
    assert "Through Jun 2028" in move.caption()
    assert "FotMob Confirmed" in move.caption()
    assert len(move.caption()) <= 280 and move.caption().count("#") == 3
    duplicate = row(fee={"localizedFeeText": "transfer_fee", "value": 9_000_000})
    assert len(fm.parse_confirmed(page([row(), duplicate]), NOW)) == 1


def test_filters_rumours_stale_future_and_non_league_records():
    rows = [
        row(isRumor=True), row(isConfirmed=False), row(status="medical"),
        row(contractExtension=True), row(toClubId=998),
        row(transferDate=(NOW - timedelta(hours=25)).isoformat()),
        row(transferDate=(NOW + timedelta(minutes=1)).isoformat()),
    ]
    assert fm.parse_confirmed(page(rows), NOW) == []
    for invalid in (page([row()], league=4), page([row()], list_type="rumours")):
        with pytest.raises(ValueError):
            fm.parse_confirmed(invalid, NOW)


def test_free_loan_and_estimated_fees_do_not_become_confirmed_amounts():
    moves = fm.parse_confirmed(page([
        row(fee={"localizedFeeText": "transfer_type_free_transfer"}),
        row(playerId=302, transferType={"localizationKey": "on_loan"}, amountEuroEstimated=3_000_000),
    ]), NOW)
    assert {move.kind for move in moves} == {"Free transfer", "Loan"}
    assert all(move.fee is None for move in moves)


def test_untrusted_item_cannot_use_fotmob_lane(monkeypatch):
    monkeypatch.setattr(main, "_LIVE_FOTMOB_MOVES", {})
    client = SimpleNamespace(upload_media=AsyncMock())
    item = {"id": "unregistered", "_fotmob_confirmed": True}
    assert not asyncio.run(main.post_item(client, item, {}))
    client.upload_media.assert_not_awaited()


def test_two_source_queue_and_confirmed_receipt_without_corroboration(monkeypatch, tmp_path):
    move, = fm.parse_confirmed(page([row(transferDate=datetime.now(timezone.utc).isoformat())]),
                              datetime.now(timezone.utc))
    monkeypatch.setenv("FOTMOB_CONFIRMED_TRANSFERS", "true")
    monkeypatch.setattr(fm, "fetch_confirmed", lambda: [move])
    monkeypatch.setattr(main, "_LIVE_FOTMOB_MOVES", {})
    runtime = SimpleNamespace(sources=object(), config=SimpleNamespace(threshold=lambda _: 72))
    monkeypatch.setattr(main, "_VERIFICATION_RUNTIME", runtime)
    monkeypatch.setattr(main, "save_data", lambda data: None)
    monkeypatch.setattr(main, "move_to_posted", lambda item: None)
    monkeypatch.setattr(main, "resync_dedup_state_from_origin", lambda data: data)
    monkeypatch.setattr(main, "PENDING_DIR", tmp_path)
    monkeypatch.setattr(main, "SAVE_DRAFTS_TO_DISK", False)
    monkeypatch.setattr(main, "DRY_RUN", False)
    monkeypatch.setattr(main, "image_is_blank", lambda path: False)
    monkeypatch.setattr(main, "_render_fotmob_move", lambda m, path, fpl=None: Path(path).write_bytes(b"g" * 2000))
    data = main.load_data()
    data.update(posted_ids=[], stories={}, daily={"date": "", "count": 0, "limit": 16})
    item, = asyncio.run(main.scrape(data, fpl={"teams": [], "elements": []}, verification_runtime=runtime))
    assert main._live_event_allowed(item)
    assert not main._live_event_allowed({"event": "transfer"})
    item = asyncio.run(main.build_draft(item, data, None))
    item["draft_caption"] = "mutable draft injection"
    client = SimpleNamespace(upload_media=AsyncMock(return_value="media"))
    receipt = SimpleNamespace(tweet_id="123", url="https://x.com/i/status/123")
    send = AsyncMock(return_value=receipt)
    monkeypatch.setattr(main, "create_tweet_confirmed", send)
    assert asyncio.run(main.post_item(client, item, data))
    assert send.await_args.kwargs["text"] == move.caption()
    assert data["stories"][move.key]["x_post_id"] == "123"
    assert not asyncio.run(main.post_item(client, item, data))
    assert send.await_count == 1


def test_fotmob_failures_do_not_turn_into_posts(monkeypatch):
    def unavailable():
        raise ValueError("unexpected provider schema")
    monkeypatch.setenv("FOTMOB_CONFIRMED_TRANSFERS", "true")
    monkeypatch.setattr(fm, "fetch_confirmed", unavailable)
    monkeypatch.setattr(main, "save_data", lambda data: None)
    rt = SimpleNamespace(config=SimpleNamespace(threshold=lambda _: 72))
    data = {}
    assert not asyncio.run(main.scrape(data, fpl={"teams": [], "elements": []}, verification_runtime=rt))
    assert data["last_read_health"]["feeds_failed"] == 1


def test_confirmed_queue_survives_poll_and_expires():
    from src import fotmob_confirmed as f
    ledger={}
    move=f.ConfirmedMove("fotmob47-test","Player","A","B","Loan",NOW)
    f.remember_confirmed(ledger,[move])
    assert f.queued_confirmed(ledger,NOW+timedelta(hours=1))==[move]
    assert f.queued_confirmed(ledger,NOW+timedelta(hours=25))==[]
    assert ledger["confirmed_move_queue"]=={}
