"""Deliver verified drafts to a Discord text channel for manual X publishing."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from datetime import datetime, timezone, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
import requests

LEDGER = Path("data/discord_draft_receipts.json")
ET = ZoneInfo("America/New_York")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def webhook_url(value):
    p = urlsplit(value)
    if (p.scheme != "https" or p.netloc != "discord.com" or p.query or p.fragment
            or not re.fullmatch(r"/api/(?:v[0-9]+/)?webhooks/[0-9]+/[A-Za-z0-9_-]+", p.path)):
        raise ValueError("Invalid Discord webhook URL")
    return value


def file_checked(root, name, expected):
    if Path(name).name != name:
        raise ValueError("Unsafe draft filename")
    path = root / name
    if path.is_symlink() or not path.is_file() or digest(path.read_bytes()) != expected:
        raise ValueError("Draft file hash mismatch")
    return path


def scheduled(root, now):
    manifest = json.loads((root / "manifest.json").read_text())
    if manifest.get("mode") != "read_only_draft" or manifest.get("x_posts") != 0:
        raise ValueError("Unexpected draft manifest")
    for row in manifest["results"]:
        if row.get("status") != "generated" or row.get("release_status") != "reserved":
            continue
        key = row["key"]
        if not re.fullmatch(r"[A-Za-z0-9:_-]+", key):
            raise ValueError("Invalid draft key")
        cutoff = row.get("cutoff")
        if cutoff and now >= datetime.fromisoformat(cutoff):
            continue
        directory = root / key.replace(":", "-")
        paths = [file_checked(directory, n, d) for n,d in sorted(row["hashes"].items())]
        images = [p for p in paths if p.suffix == ".png"]
        texts = [p for p in paths if p.suffix == ".txt"]
        if not images or not texts:
            raise ValueError("Draft is missing image or caption")
        caption = "\n\n".join(p.read_text(encoding="utf-8").strip() for p in texts)
        when = datetime.fromisoformat(row["scheduled_for"]).astimezone(ET)
        header = f"**{row['kind'].replace('_', ' ').title()} | GW{row['gameweek']}**\nSuggested X posting time: {when:%a %b %d, %I:%M %p %Z}"
        yield "scheduled:" + key, header, caption, images + texts


def breaking(root):
    for image in sorted(root.rglob("*.png")):
        caption_path = image.with_suffix(".txt")
        if image.parent.name not in {"Injuries", "Suspensions"} or not caption_path.is_file():
            continue
        caption = caption_path.read_text(encoding="utf-8").split("\n\n---\n", 1)[0].strip()
        if not caption:
            raise ValueError("Missing breaking news caption")
        key = digest((image.stem + "\n" + caption).encode())
        yield "breaking:" + key, "**Verified breaking FPL availability news**", caption, [image]


def persist(ledger):
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    tmp = LEDGER.with_suffix(".tmp")
    tmp.write_text(json.dumps(ledger, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    tmp.replace(LEDGER)
    for args in (["git", "add", "--", str(LEDGER)],
                 ["git", "commit", "-m", "chore: persist Discord draft receipt [skip ci]", "--", str(LEDGER)],
                 ["git", "push", "origin", "HEAD:main"]):
        result = subprocess.run(args, capture_output=True, text=True, timeout=30)
        if result.returncode:
            raise RuntimeError("Could not persist Discord receipt; no automatic retry")


def deliver(url, header, caption, paths):
    from contextlib import ExitStack
    if len(paths) > 10 or any(p.stat().st_size > 8*1024*1024 for p in paths):
        raise ValueError("Attachment exceeds conservative Discord size limits")
    if not caption or len(header + "\n\n" + caption) > 2000:
        raise ValueError("Discord caption exceeds message limit")
    with ExitStack() as stack:
        files = {f"files[{i}]": (p.name, stack.enter_context(p.open("rb")))
                 for i,p in enumerate(paths)}
        payload = {"content": header + "\n\n" + caption, "allowed_mentions": {"parse": []}}
        try:
            response = requests.post(url, params={"wait":"true"}, data={"payload_json":json.dumps(payload)},
                                     files=files, timeout=(5,45), allow_redirects=False)
        except requests.RequestException:
            raise RuntimeError("Discord delivery uncertain; check channel before retrying") from None
    if response.status_code != 200:
        raise RuntimeError(f"Discord returned HTTP {response.status_code}; check run artifact")
    message = response.json().get("id")
    if not isinstance(message, str) or not message.isdigit():
        raise RuntimeError("Discord message confirmation missing")
    return message


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["scheduled", "breaking"])
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    value = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    if not value:
        print("Discord webhook missing; drafts remain available in Actions artifacts.")
        return
    url = webhook_url(value)
    if os.getenv("GITHUB_REF") != "refs/heads/main":
        raise RuntimeError("Discord delivery allowed only from main")
    ledger = json.loads(LEDGER.read_text()) if LEDGER.exists() else {}
    if not isinstance(ledger, dict):
        raise ValueError("Invalid Discord ledger")
    now = datetime.now(timezone.utc)
    rows = scheduled(args.root, now) if args.mode == "scheduled" else breaking(args.root)
    day = now.astimezone(ET).date().isoformat()
    limit = 7 if args.mode == "scheduled" else 16
    count = sum(k.startswith(args.mode+":") and v.get("day")==day for k,v in ledger.items())
    for key,header,caption,paths in rows:
        if key in ledger or count >= limit:
            continue
        # A durable pre-send reservation prevents blind duplicate sends on runner failure.
        ledger[key] = {"status":"attempted","day":day,"run_id":os.getenv("GITHUB_RUN_ID")}
        persist(ledger)
        message = deliver(url, header, caption, paths)
        ledger[key].update(status="confirmed", message_id=message)
        persist(ledger)
        count += 1
        print("Confirmed Discord draft delivery:", message)
    print("Discord draft delivery finished; no X posts made.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Do not print raw HTTP exceptions or webhook credentials.
        print("Discord delivery failed:", type(exc).__name__)
        raise SystemExit(1) from None
