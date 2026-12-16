"""Publish fresh native X editorial artifacts through the serialized account worker.

The generation workflow remains credential-free. Never publish manual previews,
retired digest families, old artifacts, or an unconfirmed duplicate.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path

from PIL import Image
from src.buffer_x import CHANNEL, BufferX, BufferDeferred, BufferRejected, BufferError, receipt
from src.routine_policy import read_ledger, routine_send_allowed, stamp
from src.market_odds import MARKET_MAX_AGE, MARKET_REPORT_KINDS
from src.weekly_xg import api, download, MAX_ZIP

LEDGER = "data/editorial_x_receipts.json"
CUTOVER = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
# Dedicated production workers already own press, availability and price digests.
AGES = {"radar": timedelta(hours=2), "six_differentials": timedelta(hours=3),
        "manager_review": timedelta(hours=24), "wildcard": timedelta(hours=6),
        "projected_pre": timedelta(minutes=30), "projected_after": timedelta(minutes=30),
        "players": timedelta(minutes=30)}
DEADLINE_REPORTS = {"projected_pre", "projected_after", "players", "wildcard"}


def clock():
    return datetime.now(timezone.utc)


def checkpoint(state):
    path = Path(LEDGER)
    path.parent.mkdir(exist_ok=True)
    body = json.dumps(state, indent=2, sort_keys=True) + "\n"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(body, encoding="utf-8")
    tmp.replace(path)
    subprocess.run(["git", "add", "--", LEDGER], check=True, timeout=30)
    subprocess.run(["git", "-c", "user.name=FPL Vortex editorial X",
                    "-c", "user.email=bot@users.noreply.github.com", "commit",
                    "-m", "Record native editorial delivery state [skip ci]", "--", LEDGER],
                   check=True, timeout=30)
    for _ in range(3):
        subprocess.run(["git", "pull", "--rebase", "--autostash", "origin", "main"],
                       check=True, timeout=60)
        if subprocess.run(["git", "push", "origin", "HEAD:main"], timeout=60).returncode == 0:
            return
    raise BufferError("Editorial receipt persistence failed; no blind retry")


def expiry(job):
    generated = stamp(job["generated_at"])
    end = generated + AGES[job["kind"]]
    if job["kind"] in MARKET_REPORT_KINDS and job.get("market_as_of"):
        end = min(end, stamp(job["market_as_of"]) + MARKET_MAX_AGE)
    if job.get("cutoff"):
        cutoff = stamp(job["cutoff"])
        if job["kind"] in DEADLINE_REPORTS:
            cutoff -= timedelta(hours=1)
        end = min(end, cutoff)
    return end


def eligible(job, state, now):
    if job.get("kind") not in AGES or job.get("status") != "generated":
        return False
    key = job["key"]
    if not re.fullmatch(r"[A-Za-z0-9:_-]+", key):
        return False
    generated = stamp(job["generated_at"])
    if job["kind"] in MARKET_REPORT_KINDS:
        if not job.get("market_as_of") or stamp(job["market_as_of"]) > generated:
            return False
    # Actual release timing belongs to the single production account scheduler.
    # An expired/conflicting draft reservation does not invalidate verified facts.
    if not CUTOVER <= generated <= now < expiry(job) or now < stamp(job["target"]):
        return False
    if job.get("scheduled_for") and now < stamp(job["scheduled_for"]):
        return False
    row = state.get(key, {})
    if row.get("status") in {"sent", "reserved", "awaiting", "needs_review"}:
        return False
    if row.get("retry_at") and now < stamp(row["retry_at"]):
        return False
    content_key = job.get("content_key")
    return bool(content_key) and not any(
        r.get("content_key") == content_key and r.get("status") in {"sent", "reserved", "awaiting", "needs_review"}
        for r in state.values())


def candidates(raw, state, now):
    with zipfile.ZipFile(BytesIO(raw)) as z:
        names = z.namelist()
        if len(names) != len(set(names)) or sum(i.file_size for i in z.infolist()) > MAX_ZIP:
            raise ValueError("Invalid editorial archive size or duplicate entries")
        manifest = json.loads(z.read("manifest.json"))
        if manifest.get("mode") != "read_only_draft" or manifest.get("x_posts") != 0:
            raise ValueError("Wrong draft manifest")
        for job in manifest["results"]:
            if not eligible(job, state, now):
                continue
            folder = job["key"].replace(":", "-") + "/"
            hashes = job["hashes"]
            if not isinstance(hashes, dict) or not hashes:
                raise ValueError("Missing file hashes")
            images, captions = [], []
            for name, digest in sorted(hashes.items()):
                if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
                    raise ValueError("Unsafe artifact filename")
                content = z.read(folder + name)
                if hashlib.sha256(content).hexdigest() != digest:
                    raise ValueError("Editorial artifact hash mismatch")
                if name.endswith(".png"):
                    with Image.open(BytesIO(content)) as im:
                        if im.format != "PNG" or min(im.size) < 300:
                            raise ValueError("Invalid editorial graphic")
                        im.verify()
                    images.append(content)
                elif name.endswith(".txt") and not name.endswith(".audit.txt"):
                    captions.append(content.decode("utf-8").strip())
            if not 1 <= len(images) <= 4 or len(captions) != 1:
                raise ValueError("Expected one caption and one to four verified graphics")
            caption = captions[0]
            if not caption or sum(2 if ord(c) > 0xffff else 1 for c in caption) > 280:
                raise ValueError("Invalid editorial caption")
            yield job, images, caption


def artifacts(now):
    rows = api("/actions/artifacts", per_page=100)["artifacts"]
    for row in sorted(rows, key=lambda r: r["created_at"], reverse=True):
        run_id = row.get("workflow_run", {}).get("id")
        if (type(run_id) is not int or row.get("name") != f"verified-drafts-{run_id}"
                or row.get("expired") or not CUTOVER <= stamp(row["created_at"]) <= now
                or now - stamp(row["created_at"]) > timedelta(hours=24)
                or not 0 < row.get("size_in_bytes", 0) <= MAX_ZIP
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", row.get("digest") or "")):
            continue
        run = api(f"/actions/runs/{run_id}")
        if (run.get("head_branch") == "main" and run.get("path", "").split("@")[0] == ".github/workflows/draft-scheduler.yml"
                and run.get("event") == "schedule" and run.get("status") == "completed"
                and run.get("conclusion") == "success"
                and run.get("head_repository", {}).get("full_name") == os.environ["GITHUB_REPOSITORY"]):
            yield row


async def reconcile(client, row, state, save=checkpoint, result=None):
    if not row.get("buffer_id"):
        raise BufferError("Uncertain editorial submission; inspect Buffer before retry")
    result = result if result is not None else await client.fetch(row["buffer_id"])
    # A verified terminal rejection is not an unresolved submission. Preserve
    # the failed edition and content key, but release the shared pending hold.
    # Unknown IDs/channels must remain pending for manual reconciliation.
    if (result.get("id") == row["buffer_id"]
            and result.get("channelId") == CHANNEL
            and result.get("channelService") == "twitter"
            and result.get("status") == "error"):
        row["status"] = "needs_review"
        save(state)
        raise BufferError("Buffer reported editorial rejection; inspect before retry")
    if result.get("id") != row["buffer_id"]:
        raise BufferError("Buffer returned no matching editorial post")
    link = receipt(result)
    if not link:
        print("Editorial X receipt pending; no replay")
        return False
    row.update(status="sent", sent_at=clock().isoformat(), x_url=link.url)
    save(state)
    print("Confirmed native editorial X post:", link.url)
    return True


async def send(client, job, images, caption, state, save=checkpoint,
               guard=routine_send_allowed, now_fn=clock):
    if not eligible(job, state, now_fn()) or not guard(LEDGER):
        return False
    await client.verify_account()
    with tempfile.TemporaryDirectory() as td:
        assets = []
        for i, raw in enumerate(images):
            path = Path(td) / f"{i}.png"
            path.write_bytes(raw)
            assets.append(await client.upload_media(path))
        if not eligible(job, state, now_fn()) or not guard(LEDGER):
            return False
        row = state[job["key"]] = {"status": "reserved", "kind": job["kind"],
                                   "content_key": job["content_key"], "expires_at": expiry(job).isoformat()}
        save(state)
        if now_fn() >= expiry(job) or not guard(LEDGER):
            row.update(status="retry")
            save(state)
            return False
        try:
            result = await client.submit(caption, assets, expires_at=expiry(job))
        except BufferDeferred as exc:
            row.update(status="retry", retry_at=(now_fn()+timedelta(minutes=45)).isoformat())
            save(state)
            print("Editorial deferred by account policy:", str(exc))
            return False
        except BufferRejected:
            row.update(status="retry", retry_at=(now_fn()+timedelta(hours=1)).isoformat())
            save(state)
            raise
        row.update(status="awaiting", buffer_id=result["id"])
        save(state)
        return await reconcile(client, row, state, save, result)


async def run():
    state = read_ledger(LEDGER)
    pending = [r for r in state.values() if r.get("status") in {"reserved", "awaiting"}]
    if pending:
        if len(pending) != 1:
            raise BufferError("Multiple unresolved editorial receipts")
        client = BufferX(os.getenv("BUFFER_X_API_KEY"))
        await client.verify_account()
        await reconcile(client, pending[0], state)
        return
    if not routine_send_allowed(LEDGER):
        print("Editorial publishing deferred by shared account/window/fixture policy")
        return
    now = clock()
    ready = []
    for row in artifacts(now):
        try:
            ready.extend(candidates(download(row), state, now))
        except (ValueError, KeyError, TypeError, zipfile.BadZipFile) as exc:
            print(f"::warning::Editorial artifact rejected ({type(exc).__name__})")
    if not ready:
        print("No fresh verified native editorial report due")
        return
    job, images, caption = min(ready, key=lambda x: (expiry(x[0]), stamp(x[0]["target"])))
    await send(BufferX(os.getenv("BUFFER_X_API_KEY")), job, images, caption, state)


if __name__ == "__main__":
    asyncio.run(run())
