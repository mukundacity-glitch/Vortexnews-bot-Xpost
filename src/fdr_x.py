"""Publish only the approved FPL-FDR boards from a read-only source."""
from __future__ import annotations

import argparse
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
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests
from PIL import Image

from src.buffer_x import BufferError, BufferRejected, BufferDeferred, BufferX, CHANNEL, receipt
from src.fdr_editorial import render as render_caption, current_gw
from src.routine_policy import routine_allowed, routine_send_allowed, routine_gap, live_backlog

ET = ZoneInfo("America/New_York")
SOURCE = "mukundacity-glitch/FPL-VORTEX-YOUTUBE-POST"
API = "https://api.github.com/repos/" + SOURCE
BOARDS = {"03": "03-all-competitions", "04": "04-pl-six-gw", "05": "05-market-intelligence"}
LEDGER = Path("data/fdr_x_receipts.json")
MAX_ZIP = 180_000_000
START_DATE = datetime(2026, 12, 16).date()  # earliest approved schedule, no pre-activation backfill
from src.account_safety import GAP as MIN_GAP


def due_slot(now):
    if now.tzinfo is None:
        raise ValueError("Timezone required")
    local = now.astimezone(ET)
    minute = local.hour * 60 + local.minute
    board = None
    if 420 <= minute < 540:
        board = "05"
    elif 900 <= minute < 1020:
        board = {0: "03", 1: "04"}.get(local.weekday())
    return (f"{local.date().isoformat()}:{board}", board) if board else None


def scheduled_slots(now, start=START_DATE):
    """Reconstruct every slot from activation; missed Actions ticks cannot erase work."""
    local = now.astimezone(ET)
    day = start
    while day <= local.date():
        for board, hour in (("05", 7), ("03", 15), ("04", 15)):
            if board == "03" and day.weekday() != 0:
                continue
            if board == "04" and day.weekday() != 1:
                continue
            due = datetime.combine(day, datetime.min.time(), ET).replace(hour=hour)
            if due <= local:
                yield f"{day.isoformat()}:{board}", board, due
        day += timedelta(days=1)


def recovery_slots(now, state, start=START_DATE):
    """Retain weekly obligations through the next weekly slot; daily through next morning.
    Older slots are explicitly reported, not replayed using a misleading current graphic.
    """
    ready, expired = [], []
    for key, board, due in scheduled_slots(now, start):
        row = state.get(key)
        if row and row["status"] != "retry":
            continue
        next_due = due + timedelta(days=1 if board == "05" else 7)
        if now >= next_due:
            expired.append((key, board))
        elif not row or _time(row["retry_at"]) <= now:
            ready.append((key, board))
    return ready, expired


def recent_publication(now, state, news):
    stamps = [_time(r["sent_at"]) for r in state.values()
              if r.get("status") == "sent" and r.get("sent_at")]
    stamps.extend(_time(r["last_updated"]) for r in news.get("stories", {}).values()
                  if r.get("x_post_id") and r.get("last_updated"))
    return bool(stamps and now - max(stamps) < MIN_GAP)


def _time(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Missing source timezone")
    return result


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _request(session, path, **params):
    response = session.get(API + path, params=params, timeout=(10, 35), allow_redirects=False)
    if response.status_code != 200:
        raise ValueError(f"FDR source API HTTP {response.status_code}; check Actions read access")
    return response.json()


def download_latest(token, destination):
    """Select the latest successful main run, not failed or preview artifacts."""
    with requests.Session() as session:
        session.headers.update({"Accept": "application/vnd.github+json"})
        if token:
            session.headers["Authorization"] = "Bearer " + token.strip()
        runs = _request(session, "/actions/workflows/fpl-fdr.yml/runs",
                        branch="main", status="success", per_page=10)["workflow_runs"]
        valid = [r for r in runs if r.get("head_branch") == "main"
                 and r.get("status") == "completed" and r.get("conclusion") == "success"
                 and (r.get("head_repository") or {}).get("full_name") == SOURCE
                 and type(r.get("id")) is int and type(r.get("run_attempt")) is int
                 and r.get("event") in {"schedule", "workflow_dispatch", "push"}]
        if not valid:
            raise ValueError("No successful production FDR run")
        run = max(valid, key=lambda r: (r["created_at"], r["id"], r["run_attempt"]))
        rid = run["id"]
        name = f"FPL-FDR-{rid}-{run['run_attempt']}"
        rows = _request(session, f"/actions/runs/{rid}/artifacts", name=name)["artifacts"]
        matches = [r for r in rows if r.get("name") == name and r.get("expired") is False]
        if len(matches) != 1:
            raise ValueError("Latest successful FDR run has no unique current artifact")
        a = matches[0]
        if (type(a.get("id")) is not int or type(a.get("size_in_bytes")) is not int
                or not 0 < a["size_in_bytes"] <= MAX_ZIP
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", a.get("digest") or "")):
            raise ValueError("Invalid artifact metadata")
        response = session.get(f"{API}/actions/artifacts/{a['id']}/zip",
                               timeout=(10, 35), allow_redirects=False)
        if response.status_code != 302:
            raise ValueError(f"FDR download HTTP {response.status_code}; configure FDR_ARTIFACT_READER with Actions: read")
        location = response.headers.get("Location", "")
        p = urlsplit(location)
        if (p.scheme != "https" or p.username or p.password or not p.hostname
                or not p.hostname.endswith((".blob.core.windows.net", ".actions.githubusercontent.com"))):
            raise ValueError("Unrecognised GitHub artifact redirect")
        # Do not forward the GitHub credential to the signed storage URL.
        total, digest = 0, hashlib.sha256()
        with requests.get(location, stream=True, timeout=(10, 60), allow_redirects=False) as archive:
            if archive.status_code != 200:
                raise ValueError("FDR archive download failed")
            with destination.open("wb") as out:
                for block in archive.iter_content(131072):
                    total += len(block)
                    if total > MAX_ZIP:
                        raise ValueError("FDR archive exceeds limit")
                    digest.update(block)
                    out.write(block)
        if "sha256:" + digest.hexdigest() != a["digest"]:
            raise ValueError("FDR archive checksum mismatch")
        return rid, a["id"]


def prepare(archive, board, now):
    stem = BOARDS[board]
    with zipfile.ZipFile(archive) as z:
        members = z.infolist()
        names = {m.filename: m for m in members}
        if (len(names) != len(members) or len(members) > 500
                or sum(m.file_size for m in members) > 650_000_000):
            raise ValueError("Unsafe FDR archive")
        def read(name, limit):
            m = names.get(name)
            if m is None or not 0 < m.file_size <= limit:
                raise ValueError(f"Missing or oversized FDR file: {name}")
            return z.read(m)
        manifest = json.loads(read("manifest.json", 1_000_000))
        summary = json.loads(read("run_summary.json", 2_000_000))
        age = now - _time(manifest["as_of_utc"])
        if not timedelta(0) <= age <= timedelta(hours=18 if board == "05" else 24):
            raise ValueError("FDR source is stale or in the future; no publication")
        # The source marks a completed generation as delivered after Drive export.
        if summary.get("status") not in {"generated", "delivered"} or summary.get("season") != manifest.get("season"):
            raise ValueError("FDR source is not a completed matching generation")
        if set(summary.get("feeds_stale", [])) & {"bootstrap", "fixtures", "player_news"}:
            raise ValueError("Official FPL source is stale")
        if board == "05":
            covered, scheduled = summary.get("market_board_covered"), summary.get("market_board_scheduled")
            if type(covered) is not int or type(scheduled) is not int or not 0 < covered <= scheduled:
                raise ValueError("No verified current market coverage")
        def checked(name, limit):
            raw = read(name, limit)
            if _sha(raw) != manifest["sha256"].get(name):
                raise ValueError(f"FDR manifest checksum mismatch: {name}")
            return raw
        images = json.loads(checked("image_manifest.json", 500_000))
        selected = [r for r in images if r.get("file") == stem + ".png"]
        if len(selected) != 1:
            raise ValueError("Board missing from current image manifest")
        row = selected[0]
        if len(set(row.get("team_ids", []))) != 20:
            raise ValueError("FDR board lacks full 20-club roster")
        if board == "05" and row.get("view") != "market-only":
            raise ValueError("Board 05 is not market-only")
        raw = checked(stem + ".png", 30_000_000)
        with Image.open(BytesIO(raw)) as image:
            if (image.format != "PNG" or image.size != (row["width"], row["height"])
                    or min(image.size) < 1080 or max(image.size) > 7680):
                raise ValueError("Invalid FDR board dimensions or format")
            image.verify()
        checked(stem + "-caption.txt", 4096)
        payload = json.loads(checked("forecasts.json", 60_000_000))
        market = json.loads(checked("market_intelligence.json", 5_000_000)) if board == "05" else None
        return raw, render_caption(board, payload, market, row.get("weeks", []), now)


def load_state():
    if not LEDGER.exists():
        return {}
    state = json.loads(LEDGER.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or any(not isinstance(r, dict) or r.get("status") not in
            {"reserved", "awaiting", "sent", "rejected", "retry", "missed"} for r in state.values()):
        raise ValueError("Invalid FDR receipt ledger")
    return state


def checkpoint(state):
    """Persist reservation before external submission; never force-push."""
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    tmp = LEDGER.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(LEDGER)
    subprocess.run(["git", "add", "--", str(LEDGER)], check=True, timeout=30)
    subprocess.run(["git", "-c", "user.name=FPL Vortex FDR X",
                    "-c", "user.email=bot@users.noreply.github.com", "commit",
                    "-m", "Record FDR X receipt [skip ci]", "--", str(LEDGER)], check=True, timeout=30)
    for _ in range(3):
        subprocess.run(["git", "pull", "--rebase", "origin", "main"], check=True, timeout=60)
        if subprocess.run(["git", "push", "origin", "HEAD:main"], timeout=60).returncode == 0:
            return
    raise ValueError("Could not persist FDR receipt; no automatic replay")


async def reconcile(client, row, state, post=None, save=checkpoint):
    if not row.get("buffer_id"):
        raise ValueError("Uncertain submission without Buffer ID; reconcile manually, do not replay")
    post = post if post is not None else await client.fetch(row["buffer_id"])
    if post.get("status") == "error":
        if post.get("channelId") != CHANNEL or post.get("channelService") != "twitter":
            raise BufferError("Unexpected Buffer channel")
        row["status"] = "rejected"
        save(state)
        raise ValueError("Buffer reports rejected FDR post; no blind retry")
    link = receipt(post)
    if link is None:
        print("FDR submission awaiting a verified X permalink; no replay.")
        return False
    row.update(status="sent", x_url=link.url, sent_at=datetime.now(timezone.utc).isoformat())
    save(state)
    print("Confirmed FDR X post:", link.url)
    return True


async def publish(client, key, board, raw, caption, run_id, artifact_id, state, save=checkpoint, guard=None):
    if key in state and state[key]["status"] != "retry":
        return
    if guard is not None and not guard():
        return
    attempts = state.get(key, {}).get("attempts", 0) + 1
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "board.png"
        path.write_bytes(raw)
        asset = await client.upload_media(path)
        if guard is not None and not guard():
            return
        row = state[key] = {"status": "reserved", "board": board, "source_run": run_id,
                            "artifact_id": artifact_id, "graphic_sha256": _sha(raw), "attempts": attempts}
        save(state)
        if guard is not None and not guard():
            row.update(status="retry", retry_at=datetime.now(timezone.utc).isoformat())
            save(state)
            return
        try:
            post = await client.submit(caption, asset)
        except BufferDeferred as exc:
            row.update(status="retry", attempts=attempts-1, reason=str(exc),
                       retry_at=(datetime.now(timezone.utc)+MIN_GAP).isoformat())
            save(state)
            print(f"[X POLICY] FDR retained: {exc}")
            return
        except BufferRejected:
            row.update(status="retry" if attempts < 3 else "rejected",
                       retry_at=(datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat())
            save(state)
            raise
        row.update(status="awaiting", buffer_id=post["id"])
        save(state)
        await reconcile(client, row, state, post, save)


async def main(preview=False):
    now = datetime.now(timezone.utc)
    token = os.getenv("FDR_ARTIFACT_READER") or os.getenv("GITHUB_TOKEN")
    if preview:
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / "fdr.zip"
            run_id, artifact_id = await asyncio.to_thread(download_latest, token, archive)
            for board in BOARDS:
                raw, caption = prepare(archive, board, now)
                print(f"PREVIEW ONLY {board} source {run_id}/{artifact_id} bytes={len(raw)}: {caption}")
        return
    state = load_state()
    pending = [r for r in state.values() if r["status"] in {"reserved", "awaiting"}]
    if pending:
        if len(pending) != 1:
            raise ValueError("Multiple unresolved FDR receipts")
        client = BufferX(os.getenv("BUFFER_X_API_KEY"))
        await client.verify_account()
        await reconcile(client, pending[0], state)
        return
    if not routine_allowed(now) or live_backlog(now):
        print("Routine FDR deferred by matchday/window/live-match priority guard.")
        return
    ready, expired = recovery_slots(now, state)
    if expired:
        for key, board in expired:
            state[key] = {"board": board, "status": "missed", "reason": "next edition due; no stale replay"}
            print(f"::error::FDR slot {key} missed before its next scheduled edition; inspect source/publishing health")
        checkpoint(state)
    if not ready:
        if expired:
            raise ValueError("Expired FDR slots recorded; review the receipt ledger")
        print("No new FDR slot due.")
        return
    news = json.loads(Path("data/posted_news.json").read_text(encoding="utf-8"))
    if news.get("buffer_x_pending"):
        print("Pending news receipt; FDR slots remain due for recovery.")
        return
    # A bad individual board must not block unrelated due editions.
    with tempfile.TemporaryDirectory() as temp:
        archive = Path(temp) / "fdr.zip"
        run_id, artifact_id = await asyncio.to_thread(download_latest, token, archive)
        for key, board in ready:
            try:
                raw, caption = prepare(archive, board, datetime.now(timezone.utc))
            except (ValueError, KeyError, TypeError) as exc:
                print(f"::warning::FDR slot {key} remains due ({type(exc).__name__}); checking other slots")
                continue
            if recent_publication(datetime.now(timezone.utc), state, news) or routine_gap(datetime.now(timezone.utc), exclude=str(LEDGER)):
                # Only a validated current board may reserve the next shared posting gap.
                hold = os.getenv("FDR_NEWS_HOLD_FILE")
                if hold:
                    Path(hold).touch()
                print("Validated FDR edition waiting for shared posting gap; retain due slot.")
                return
            client = BufferX(os.getenv("BUFFER_X_API_KEY"))
            await client.verify_account()
            await publish(client, key, board, raw, caption, run_id, artifact_id, state,
                          guard=lambda: routine_send_allowed(str(LEDGER)))
            return
    raise ValueError("No due FDR edition has valid current evidence; all remain eligible for recovery")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    try:
        asyncio.run(main(args.preview))
    except (ValueError, BufferError) as exc:
        print(f"::error::{exc}")
        raise SystemExit(1) from None
    except Exception as exc:
        print(f"::error::FDR X stopped safely ({type(exc).__name__}); no blind retry")
        raise SystemExit(1) from None
