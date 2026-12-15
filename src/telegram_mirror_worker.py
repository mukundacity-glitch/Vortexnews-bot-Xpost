"""X-only import of verified Telegram deliveries. Never sends to Telegram."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import requests

from src.buffer_x import CHANNEL, BufferError, BufferRejected, BufferX, receipt, BufferDeferred
from src.telegram_mirror import MAX_ARCHIVE, preview

REPO = "mukundacity-glitch/Telegram-Bot"
API = "https://api.github.com/repos/" + REPO
LEDGER = Path("data/telegram_x_mirror.json")
CUTOVER = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)


def github(session, path, **params):
    r = session.get(API + path, params=params, timeout=20, allow_redirects=False)
    if r.status_code != 200:
        raise ValueError(f"Cannot read Telegram workflow artifacts from GitHub (HTTP {r.status_code})")
    return r.json()


def download(session, artifact, destination):
    artifact_id = artifact.get("id")
    if type(artifact_id) is not int or artifact_id < 1:
        raise ValueError("Invalid matched artifact")
    r = session.get(f"{API}/actions/artifacts/{artifact_id}/zip", timeout=20,
                    allow_redirects=False)
    location = r.headers.get("Location", "") if r.status_code == 302 else ""
    p = urlsplit(location)
    if (p.scheme != "https" or not p.hostname or p.username or p.password
            or not p.hostname.endswith((".blob.core.windows.net", ".actions.githubusercontent.com"))):
        raise ValueError("GitHub did not return a recognized artifact download")
    # The GitHub reader credential must never go to the separate download host.
    with requests.get(location, timeout=(8, 30), stream=True, allow_redirects=False) as z:
        if z.status_code != 200:
            raise ValueError("Telegram export ZIP could not be downloaded")
        total, digest = 0, hashlib.sha256()
        with destination.open("wb") as f:
            for chunk in z.iter_content(131072):
                total += len(chunk)
                if total > MAX_ARCHIVE:
                    raise ValueError("Telegram export ZIP exceeds the size limit")
                f.write(chunk)
                digest.update(chunk)
    if artifact.get("digest") != "sha256:" + digest.hexdigest():
        raise ValueError("Telegram export failed its GitHub checksum")


def inbox(key, now, start):
    picks = {}
    search = now - timedelta(hours=5)
    with requests.Session() as session, tempfile.TemporaryDirectory() as td:
        session.headers.update({"Authorization": "Bearer " + key,
                                "Accept": "application/vnd.github+json"})
        runs = github(session, "/actions/workflows/telegram-daily.yml/runs",
                      branch="main", event="schedule", created=">=" + search.isoformat(),
                      per_page=30)["workflow_runs"]
        for run in runs:
            if (type(run.get("id")) is not int or run.get("head_branch") != "main"
                    or run.get("event") != "schedule"
                    or (run.get("head_repository") or {}).get("full_name") != REPO):
                continue
            rid = run["id"]
            name = f"x-mirror-{rid}"
            arts = github(session, f"/actions/runs/{rid}/artifacts", name=name)["artifacts"]
            matches = [a for a in arts if a.get("name") == name and a.get("expired") is False]
            if len(matches) > 1:
                raise ValueError("Multiple exports for a single Telegram workflow run")
            if not matches:
                continue
            f = Path(td) / "edition.zip"
            download(session, matches[0], f)
            checked, held = preview(f, now)
            if held:
                print(f"Telegram export had {len(held)} ineligible edition(s); not replaying.")
            for edition in checked:
                if edition.delivered_at >= start:
                    prev = picks.setdefault(edition.dedup_key, edition)
                    if prev != edition:
                        raise ValueError("Conflicting exports for the same Telegram edition")
    return sorted(picks.values(), key=lambda p: (p.delivered_at, p.edition))


def checkpoint(ledger):
    """Require a pushed write-ahead reservation before the external mutation."""
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    tmp = LEDGER.with_suffix(".tmp")
    tmp.write_text(json.dumps(ledger, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    tmp.replace(LEDGER)
    for args in (("add", "--", str(LEDGER)),
                 ("-c", "user.name=FPL Vortex X mirror", "-c", "user.email=bot@users.noreply.github.com",
                  "commit", "-m", "Record mirror publication state [skip ci]", "--", str(LEDGER)),
                 ("pull", "--rebase", "origin", "main"),
                 ("push", "origin", "HEAD:main")):
        subprocess.run(("git", *args), check=True, timeout=60)


def load_ledger():
    if not LEDGER.exists():
        return {}
    state = json.loads(LEDGER.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or any(not isinstance(x, dict) for x in state.values()):
        raise ValueError("Invalid X mirror ledger, refusing to replay")
    return state


async def finish(client, row, state, save=checkpoint, result=None):
    if not row.get("buffer_id"):
        raise ValueError("An earlier post has no Buffer receipt. Reconcile before retrying.")
    post = result if result is not None else await client.fetch(row["buffer_id"])
    if (post.get("channelId") == CHANNEL and post.get("channelService") == "twitter"
            and post.get("status") == "error"):
        row["status"] = "failed"
        save(state)
        print(f"::warning::X rejected edition {row['edition']}/32; no replay.")
        return False
    link = receipt(post)
    if link is None:
        print("Buffer has the post, but no verified X permalink yet.")
        return False
    row.update(status="sent", x_url=link.url, sent_at=datetime.now(timezone.utc).isoformat())
    save(state)
    print(f"Verified Telegram edition {row['edition']}/32 on X: {link.url}")
    return True


async def publish(client, item, state, save=checkpoint):
    if item.dedup_key in state:
        return False
    with tempfile.TemporaryDirectory() as td:
        ids = []
        for index, image in enumerate(item.graphics):
            picture = Path(td) / f"board-{index}.png"
            picture.write_bytes(image)
            ids.append(await client.upload_media(picture))
        row = state[item.dedup_key] = {"status": "reserved", "edition": item.edition}
        save(state)
        try:
            post = await client.submit(item.caption, ids)
        except BufferDeferred as exc:
            state.pop(item.dedup_key,None)
            save(state)
            print(f"[X POLICY] Mirror edition deferred: {exc}")
            return False
        except BufferRejected:
            row["status"] = "failed"
            save(state)
            raise
        row.update(buffer_id=post["id"], status="awaiting")
        save(state)
    return await finish(client, row, state, save, post)


def superseded_digest(item):
    if os.getenv("CONDITIONAL_DIGESTS_ONLY")!="true":
        return False
    # The legacy export has a numbered caption rather than a task field.
    # Exclude only explicitly recognizable superseded news categories.
    import re
    title=item.caption.splitlines()[:3]
    return bool(re.search(r"\b(?:price (?:change|rise|drop|fall|prediction|watch)|projected price|press conference|pre.deadline team news|injury (?:news|update|roundup|and suspension)|injury & suspension|suspension (?:news|watch|update)|confirmed (?:transfer|loan|contract)|transfer news)\b"," ".join(title),re.I))


async def main():
    token = (os.getenv("TELEGRAM_X_ARTIFACT_READER") or "").strip()
    if not token:
        raise ValueError("Missing read-only GitHub Actions permission for the Telegram repository.")
    start = datetime.fromisoformat(os.environ["X_MIRROR_START_AT"].replace("Z", "+00:00"))
    if start.tzinfo is None:
        raise ValueError("X mirror start time needs a timezone.")
    state = load_ledger()
    pending = [r for r in state.values() if r.get("status") in {"reserved", "awaiting"}]
    if pending:
        if len(pending) != 1:
            raise ValueError("Uncertain earlier submissions; refusing to post a duplicate.")
        client = BufferX(os.environ.get("BUFFER_X_API_KEY"))
        await client.verify_account()
        await finish(client, pending[0], state)
        return
    now = datetime.now(timezone.utc)
    from src.routine_policy import routine_send_allowed
    if not routine_send_allowed(str(LEDGER)):
        print("Manual X mirror deferred by matchday/window/pacing policy.")
        return
    found = await asyncio.to_thread(inbox, token, now, max(start, CUTOVER))
    ready = [p for p in found if p.dedup_key not in state and not superseded_digest(p)]
    if not ready:
        print("No fresh confirmed numbered Telegram editions to post.")
        return
    client = BufferX(os.environ.get("BUFFER_X_API_KEY"))
    await client.verify_account()
    if routine_send_allowed(str(LEDGER)):
        await publish(client, ready[0], state)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (ValueError, BufferError) as exc:
        print(f"::error::{exc}")
        raise SystemExit(1) from None
    except Exception as exc:
        print(f"::error::Mirror stopped safely ({type(exc).__name__}); no automatic retry.")
        raise SystemExit(1) from None
