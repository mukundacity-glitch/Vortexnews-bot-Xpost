from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
import asyncio
import hashlib
import json
import zipfile

from PIL import Image
import pytest

from src.editorial_x import AGES, LEDGER, candidates, eligible, expiry, send
from src.routine_policy import LEDGERS

NOW = datetime(2026, 12, 16, 17, tzinfo=timezone.utc)


def job(kind="radar", **updates):
    return {"kind": kind, "key": "radar:2026-12-16", "status": "generated",
            "target": (NOW-timedelta(minutes=10)).isoformat(),
            "generated_at": (NOW-timedelta(minutes=5)).isoformat(),
            "cutoff": (NOW+timedelta(hours=1)).isoformat(),
            "content_key": "facts-sha256", **updates}


def archive(row, *, bad_hash=False):
    image = BytesIO()
    Image.new("RGB", (320, 320), "#dddddd").save(image, format="PNG")
    files = {"card.png": image.getvalue(), "caption.txt": b"Native player report #FPL #GW16 #Vortex"}
    row = {**row, "hashes": {k:hashlib.sha256(v).hexdigest() for k,v in files.items()}}
    if bad_hash:
        row["hashes"]["card.png"] = "0"*64
    data = BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr("manifest.json", json.dumps({"mode":"read_only_draft", "x_posts":0, "results":[row]}))
        for name, raw in files.items():
            z.writestr(row["key"].replace(":", "-")+"/"+name, raw)
    return data.getvalue()


def test_native_only_and_no_stale_replay():
    assert eligible(job(), {}, NOW)
    for kind in ("press", "availability_after", "availability_28h", "price"):
        assert not eligible(job(kind), {}, NOW)
    assert not eligible(job(generated_at=(NOW-timedelta(days=1)).isoformat()), {}, NOW)
    assert not eligible(job(target=(NOW+timedelta(minutes=1)).isoformat()), {}, NOW)
    assert not eligible(job(scheduled_for=(NOW+timedelta(minutes=1)).isoformat()), {}, NOW)
    assert not eligible(job(status="coalesced"), {}, NOW)
    assert not eligible(job(), {"radar:2026-12-16":{"status":"sent"}}, NOW)
    assert not eligible(job(), {"different":{"status":"awaiting","content_key":"facts-sha256"}}, NOW)
    assert LEDGER in LEDGERS


def test_deadline_reports_require_one_hour_buffer():
    row = job("players", cutoff=(NOW+timedelta(minutes=59)).isoformat())
    assert expiry(row) < NOW
    assert not eligible(row, {}, NOW)


def test_artifact_integrity_and_no_preview():
    assert len(list(candidates(archive(job()), {}, NOW))) == 1
    assert not list(candidates(archive(job("price")), {}, NOW))
    with pytest.raises(ValueError, match="hash mismatch"):
        list(candidates(archive(job(), bad_hash=True), {}, NOW))


def test_guard_blocks_without_external_calls():
    class NoClient:
        async def verify_account(self):
            raise AssertionError("Must not contact Buffer when account gate fails")
    assert not asyncio.run(send(NoClient(), job(), [], "test", {}, guard=lambda _:False, now_fn=lambda:NOW))


def test_production_schedule_and_safe_manual_tick():
    workflow = Path(".github/workflows/bot.yml").read_text()
    assert '3,13,23,33,43,53 * * * *' in workflow
    assert 'production_tick:' in workflow
    assert 'python -u -m src.editorial_x' in workflow
    assert "vars.DRY_RUN != 'true'" in workflow
    assert "vars.VERIFICATION_RECOVERY_COMPLETE == 'true'" in workflow


@pytest.mark.parametrize("matching", [True, False])
def test_terminal_editorial_receipt_releases_only_verified_rejections(tmp_path, monkeypatch, matching):
    from copy import deepcopy
    from src.buffer_x import CHANNEL, BufferError
    from src.editorial_x import reconcile
    from src.routine_policy import account_receipts
    monkeypatch.chdir(tmp_path)
    Path("data").mkdir()
    key = job()["key"]
    row = {"status": "awaiting", "buffer_id": "buffer-1",
           "content_key": job()["content_key"]}
    state = {key: row}
    saved = []

    def save(value):
        saved.append(deepcopy(value))
        Path(LEDGER).write_text(json.dumps(value))

    save(state)
    assert account_receipts()[0]
    result = {"id": "buffer-1", "channelId": CHANNEL if matching else "wrong",
              "channelService": "twitter", "status": "error"}
    with pytest.raises(BufferError):
        asyncio.run(reconcile(None, row, state, save=save, result=result))
    assert row["status"] == ("needs_review" if matching else "awaiting")
    assert account_receipts()[0] is not matching
    assert not eligible(job(), state, NOW)
    assert len(saved) == (2 if matching else 1)


def test_editorial_mismatched_post_id_stays_pending():
    from src.buffer_x import CHANNEL, BufferError
    from src.editorial_x import reconcile
    row = {"status": "awaiting", "buffer_id": "expected"}
    state = {"test": row}
    with pytest.raises(BufferError, match="no matching"):
        asyncio.run(reconcile(None, row, state, save=lambda _: pytest.fail("must not save"),
            result={"id": "other", "channelId": CHANNEL, "channelService": "twitter", "status": "error"}))
    assert row["status"] == "awaiting"


@pytest.mark.parametrize("kind", ["projected_pre", "projected_after", "players"])
def test_market_artifact_expiry_uses_actual_quote_timestamp(kind):
    row = job(kind, cutoff=(NOW+timedelta(hours=2)).isoformat(),
              market_as_of=(NOW-timedelta(minutes=29)).isoformat())
    assert eligible(row, {}, NOW)
    assert expiry(row) == NOW+timedelta(minutes=1)
    assert not eligible(row, {}, NOW+timedelta(minutes=1))
    assert not eligible({k:v for k,v in row.items() if k!="market_as_of"}, {}, NOW)
    assert not eligible({**row,"market_as_of":NOW.isoformat()}, {}, NOW)
