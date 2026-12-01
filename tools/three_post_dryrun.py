"""Manual dry-run data audit for the three retained post families.

Never imports or invokes an X publisher. The local file lock and state are
only durable on a persistent filesystem; Actions artifacts are NOT a
production cross-run ledger. Missing inputs produce blocked statuses.
"""
from datetime import datetime, timezone
from pathlib import Path
import fcntl
import hashlib
import json
import os
from time import sleep

import task2_price_watch as task2
from src.press_schedule import event_windows
from src.press_window_preview import render_window
from src.press_reports import parse_reports, attach_published_times
import feedparser
import re
from urllib.parse import urlparse
import requests

ROOT = Path(os.getenv("VORTEX_DRYRUN_DIR", "queue/dryrun"))


def atomic_json(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temp.replace(path)


def fetch_with_backoff(url, attempts=3):
    for attempt in range(attempts):
        data, error = task2.fetch_json(url)
        if error is None:
            return data, None
        if attempt + 1 < attempts:
            sleep(2 ** attempt)
    return None, "Source unavailable after bounded retries"


def run():
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / "scheduler.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return locked_run()


def locked_run():
    now = datetime.now(timezone.utc)
    bootstrap, boot_error = fetch_with_backoff(task2.FPL_BOOTSTRAP)
    fixtures, fixture_error = fetch_with_backoff(task2.FPL_FIXTURES)
    report = {"mode": "dry_run_only", "observed_at": now.isoformat(),
              "publishing_enabled": False, "posts": {}, "schedule": []}
    if (boot_error or fixture_error or not isinstance(bootstrap, dict)
            or not isinstance(fixtures, list) or not fixtures
            or not isinstance(bootstrap.get("elements"), list)
            or not isinstance(bootstrap.get("events"), list)):
        report["posts"] = {kind: {"status": "blocked", "reason": "Missing official FPL data"}
                           for kind in ("price_change", "press_conference", "projected_goals")}
        atomic_json(ROOT / "schedule.json", report)
        return report
    snapshot = {"observed_at": now.isoformat(), "bootstrap": bootstrap, "fixtures": fixtures}
    solio, solio_error = fetch_with_backoff(task2.SOLIO_URL)
    snapshot["solio"] = solio
    policy = json.loads(Path("config/press_schedule.json").read_text(encoding="utf-8"))
    policy["post_offset_hours"] = float(os.getenv("POST_OFFSET_HOURS", policy["post_offset_hours"]))
    policy["minimum_gap_minutes"] = int(os.getenv("VORTEX_MIN_GAP_MINUTES", policy["minimum_gap_minutes"]))
    policy["timezone"] = os.getenv("VORTEX_TIMEZONE", policy["timezone"])
    policy["daytime_start"] = os.getenv("VORTEX_DAY_START", policy["daytime_start"])
    policy["daytime_end"] = os.getenv("VORTEX_DAY_END", policy["daytime_end"])
    evidence = []
    for attempt in range(3):
        try:
            response = requests.get(policy["press_source_url"], timeout=15)
            response.raise_for_status()
            if response.url != policy["press_source_url"]:
                raise ValueError("unexpected press source redirect")
            evidence = parse_reports(response.text, bootstrap, fixtures, response.url)
            break
        except (requests.RequestException, ValueError):
            if attempt < 2:
                sleep(2 ** attempt)
    # Public RSS discovery; no fixed article dates or Gameweek URLs.
    source_errors = []
    if not evidence:
        source_errors.append("No validated pre-match report rows")
    else:
        try:
            rss = requests.get(policy["press_schedule_rss"], timeout=15)
            rss.raise_for_status()
            entries = feedparser.parse(rss.content).entries
            active = {int(e["id"]) for e in bootstrap["events"]
                      if e.get("is_current") or e.get("is_next")}
            count = 0
            for entry in entries:
                title = entry.get("title", "")
                found = re.search(r"gameweek\s+(\d+)\s+team news", title, re.I)
                url = entry.get("link", "")
                if not found or int(found.group(1)) not in active:
                    continue
                if urlparse(url).hostname not in ("www.fantasyfootballscout.co.uk",
                                                   "fantasyfootballscout.co.uk"):
                    continue
                if count >= int(policy["max_schedule_articles"]):
                    break
                count += 1
                page = requests.get(url, timeout=15)
                page.raise_for_status()
                evidence = attach_published_times(page.text, page.url, evidence, active)
        except (requests.RequestException, ValueError):
            source_errors.append("Daily schedule RSS or article unavailable")
    snapshot["press_conferences"] = evidence
    snapshot["press_source_errors"] = source_errors
    snapshot_id = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    atomic_json(ROOT / "snapshot.json", snapshot)
    report["snapshot_id"] = snapshot_id
    previous, error = task2.load_state()
    confirmed, statuses, prices = task2.price_families(bootstrap["elements"], previous, now.isoformat())
    if error or not prices:
        report["posts"]["price_change"] = {"status": "blocked", "reason": error or "Invalid prices"}
    else:
        report["posts"]["price_change"] = {"status": "graphic_not_connected" if confirmed else "no_confirmed_change",
                                            "changes": confirmed, "source_statuses": statuses}
    windows, press_plan = event_windows(bootstrap, fixtures, now=now,
        snapshot_id=snapshot_id, policy=policy, conferences=evidence)
    report["posts"]["press_conference"] = {
        "status": "schedule_preview_only", "windows": windows,
        "reason": "Reported conference completion and published scheduled starts where matched; confirmed graphic facts not connected"}
    current, upcoming = task2.resolve_gameweeks(bootstrap["events"])
    gameweeks = {int(e["id"]) for e in (current, upcoming) if e}
    normalized, reason = (task2.normalize_solio(solio, observed_at=now.isoformat(),
                                                expected_gameweeks=gameweeks)
                          if not solio_error and gameweeks else (None, "Missing model or gameweek"))
    report["posts"]["projected_goals"] = {
        "status": "blocked", "reason": "No verified market-odds adapter or approved projection renderer",
        "model_data_available": bool(normalized), "model_validation": reason}
    # Price and odds adapters remain blocked as before. The press slots are
    # proposals only, not live reservations or proof of readiness.
    report["schedule"] = press_plan
    # Render only the due/future window proposals from the same fresh snapshot.
    # Remove prior-run generated previews before producing new ones.
    for previous_preview in ROOT.glob("press_*_preview.png"):
        previous_preview.unlink()
    eligible = {row["window_id"] for row in press_plan if row["status"] == "preview_only"}
    report["posts"]["press_conference"]["previews"] = [
        {"window_id": window["window_id"],
         **render_window(window, bootstrap, snapshot["observed_at"], policy["timezone"], ROOT)}
        for window in windows if window["window_id"] in eligible
    ]
    atomic_json(ROOT / "schedule.json", report)
    return report


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
