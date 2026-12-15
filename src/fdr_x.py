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

from src.buffer_x import BufferError, BufferRejected, BufferX, CHANNEL, receipt

ET = ZoneInfo("America/New_York")
SOURCE = "mukundacity-glitch/FPL-VORTEX-YOUTUBE-POST"
API = "https://api.github.com/repos/" + SOURCE
BOARDS = {"03": "03-all-competitions", "04": "04-pl-six-gw", "05": "05-market-intelligence"}
LEDGER = Path("data/fdr_x_receipts.json")
MAX_ZIP = 180_000_000
TAGS = {
    "03": "#FPL #FantasyPremierLeague #FPLTips",
    "04": "#FPL #FantasyPremierLeague #FPLTransfers",
    "05": "#FPL #FantasyPremierLeague #FPLCaptaincy",
}
TIPS = {
    "03": (
        "I'd check the recovery gaps before buying a player with a great league fixture.",
        "I'm looking for secure minutes, not just green fixtures. Check cup and European commitments.",
        "I'd keep a playable bench where the calendar looks congested.",
    ),
    "04": (
        "I'd prioritise secure minutes and a strong six-GW run over last week's points.",
        "I'm targeting repeatable returns, not one tempting fixture. Plan transfers in blocks.",
        "I'd use this to time transfers and avoid spending hits on short-term punts.",
    ),
    "05": (
        "I'd use the odds to shortlist captains and defenders, then check minutes.",
        "I'm looking for attacking upside and clean-sheet potential, not chasing last week's points.",
        "I'd compare the market with expected minutes before committing a transfer.",
        "Use these probabilities as a shortlist, not a promise of points.",
        "I'd weigh captaincy upside against minutes and team news before locking my XI.",
        "I'd look for a route to points at both ends of the pitch before taking a hit.",
        "For me, the edge is combining fixture odds with secure starts.",
    ),
}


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


def make_caption(board, source, weeks, now, summary):
    """Keep verified facts from the exact graphic generation; vary editorial advice."""
    local = now.astimezone(ET)
    prefix = local.strftime("%b %d").replace(" 0", " ") + " | "
    if weeks and all(type(w) is int and 1 <= w <= 38 for w in weeks):
        prefix += f"GW{min(weeks)}" + (f"-{max(weeks)}" if min(weeks) != max(weeks) else "") + " "
    hook = {"03": "My rotation check.", "04": "My six-GW transfer plan.", "05": "My morning market check."}[board]
    fact = ""
    if board == "04":
        match = re.search(r"\b([A-Z]{2,4}) leads the displayed future fixtures at (\d{1,2}\.\d{2}) average FDR \((\d{1,2}) matches\)\.", source)
        if match:
            fact = f"{match[1]} lead on average FDR ({match[2]} across {match[3]} matches)."
    elif board == "05":
        match = re.search(r"\b([A-Z]{2,4}) top the market: (\d{1,2}\.\d{2}) projected goals and (\d{1,3}%) clean-sheet odds\.", source)
        separate = re.search(r"\b([A-Z]{2,4}) lead with (\d{1,2}\.\d{2}) projected goals\. ([A-Z]{2,4}) top clean-sheet odds \((\d{1,3}%)\)\.", source)
        if match:
            fact = f"{match[1]}: {match[2]} projected goals, {match[3]} clean-sheet odds."
        elif separate:
            fact = f"{separate[1]}: {separate[2]} projected goals; {separate[3]}: {separate[4]} clean-sheet odds."
        fact = " ".join(filter(None, (fact, f"Market coverage {summary['market_board_covered']}/{summary['market_board_scheduled']} fixtures.")))
    tips = TIPS[board]
    short = {"03": "Check recovery gaps and minutes before transfers.",
             "04": "Target sustained returns, not one green fixture.",
             "05": "Shortlist captains and defenders; check minutes."}[board]
    for advice in (tips[local.toordinal() % len(tips)], short):
        text = " ".join(filter(None, (prefix + hook, fact, advice, TAGS[board])))
        if len(text) <= 280 and len(text.encode("utf-16-le")) // 2 <= 280:
            return text
    raise ValueError("Caption exceeds X limit")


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
        if summary.get("status") != "generated" or summary.get("season") != manifest.get("season"):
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
        caption = checked(stem + "-caption.txt", 4096).decode("utf-8")
        return raw, make_caption(board, caption, row.get("weeks", []), now, summary)


def load_state():
    if not LEDGER.exists():
        return {}
    state = json.loads(LEDGER.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or any(not isinstance(r, dict) or r.get("status") not in
            {"reserved", "awaiting", "sent", "rejected"} for r in state.values()):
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
    row.update(status="sent", x_url=link.url)
    save(state)
    print("Confirmed FDR X post:", link.url)
    return True


async def publish(client, key, board, raw, caption, run_id, artifact_id, state, save=checkpoint):
    if key in state:
        return
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "board.png"
        path.write_bytes(raw)
        asset = await client.upload_media(path)
        row = state[key] = {"status": "reserved", "board": board, "source_run": run_id,
                            "artifact_id": artifact_id, "graphic_sha256": _sha(raw)}
        save(state)
        try:
            post = await client.submit(caption, asset)
        except BufferRejected:
            row["status"] = "rejected"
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
    slot = due_slot(now)
    if not slot or slot[0] in state:
        print("No new FDR slot due.")
        return
    key, board = slot
    with tempfile.TemporaryDirectory() as temp:
        archive = Path(temp) / "fdr.zip"
        run_id, artifact_id = await asyncio.to_thread(download_latest, token, archive)
        raw, caption = prepare(archive, board, now)
    client = BufferX(os.getenv("BUFFER_X_API_KEY"))
    await client.verify_account()
    await publish(client, key, board, raw, caption, run_id, artifact_id, state)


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
