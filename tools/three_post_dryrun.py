"""Manual dry-run data audit for the three retained post families.

Never imports or invokes an X publisher. The local file lock and state are
only durable on a persistent filesystem; Actions artifacts are NOT a
production cross-run ledger. Missing inputs produce blocked statuses.
"""
from datetime import datetime, timezone, time
from pathlib import Path
import fcntl
import hashlib
import json
import os
from time import sleep

import task2_price_watch as task2
from src.central_scheduler import plan
from src.fpl_deadline import next_fpl_deadline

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
    # Existing press collector requires a configured authoritative feed.
    # Do not treat cached articles as a verified press schedule.
    deadline = next_fpl_deadline(bootstrap, now=now)
    report["posts"]["press_conference"] = {
        "status": "blocked", "reason": "Verified press readiness feed/renderer integration required",
        "deadline": deadline.isoformat() if deadline else None}
    current, upcoming = task2.resolve_gameweeks(bootstrap["events"])
    gameweeks = {int(e["id"]) for e in (current, upcoming) if e}
    normalized, reason = (task2.normalize_solio(solio, observed_at=now.isoformat(),
                                                expected_gameweeks=gameweeks)
                          if not solio_error and gameweeks else (None, "Missing model or gameweek"))
    report["posts"]["projected_goals"] = {
        "status": "blocked", "reason": "No verified market-odds adapter or approved projection renderer",
        "model_data_available": bool(normalized), "model_validation": reason}
    # None of the existing renderers is yet connected for the three-family
    # scheduler. Do not schedule incomplete posts, invent odds or mark sent.
    report["schedule"] = plan([], now=now,
        gap_minutes=int(os.getenv("VORTEX_MIN_GAP_MINUTES", "20")),
        timezone_name=os.getenv("VORTEX_TIMEZONE", "America/New_York"),
        opens=time.fromisoformat(os.getenv("VORTEX_DAY_START", "08:00")),
        closes=time.fromisoformat(os.getenv("VORTEX_DAY_END", "21:00")))
    atomic_json(ROOT / "schedule.json", report)
    return report


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
