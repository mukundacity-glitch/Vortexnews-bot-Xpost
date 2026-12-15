"""Live account-wide publication rules. Fixture uncertainty never authorizes routine posts."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import requests

ET = ZoneInfo("America/New_York")
FIXTURES = "https://fantasy.premierleague.com/api/fixtures/"
GAP = timedelta(minutes=30)
LIVE_LEDGER = "data/live_match_receipts.json"
LEDGERS = ("data/fdr_x_receipts.json", "data/xg8_receipts.json", "data/telegram_x_mirror.json", LIVE_LEDGER)


def stamp(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Naive publication time")
    return result


def window(now):
    local = now.astimezone(ET)
    return 7 <= local.hour < 20


def matchday(fixtures, now):
    if not isinstance(fixtures, list) or not fixtures:
        raise ValueError("Missing official fixture schedule")
    day = now.astimezone(ET).date()
    for f in fixtures:
        if not isinstance(f, dict) or "kickoff_time" not in f:
            raise ValueError("Invalid fixture record")
        kickoff = f["kickoff_time"]
        if kickoff is None:
            if f.get("started") and not f.get("finished"):
                raise ValueError("Active fixture lacks kickoff")
            continue  # unscheduled/postponed fixture
        if stamp(kickoff).astimezone(ET).date() == day:
            return True
    return False


def routine_allowed(now=None):
    now = now or datetime.now(timezone.utc)
    if not window(now):
        return False
    try:
        response = requests.get(FIXTURES, timeout=(5, 15), headers={"User-Agent":"FPL Vortex official scheduler"})
        response.raise_for_status()
        fixtures = response.json()
        if not isinstance(fixtures, list) or len(fixtures) < 100 or len({f["id"] for f in fixtures}) != len(fixtures):
            raise ValueError("Incomplete or duplicate official fixture schedule")
        return not matchday(fixtures, now)
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        print(f"::warning::Routine publication deferred: official fixture schedule unavailable ({type(exc).__name__})")
        return False


def read_ledger(path):
    p = Path(path)
    if not p.exists():
        return {}
    rows = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(rows, dict) or any(not isinstance(r, dict) for r in rows.values()):
        raise ValueError(f"Malformed receipt ledger: {path}")
    return rows


def account_receipts(exclude=None):
    p = Path("data/posted_news.json")
    news = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    if not isinstance(news, dict) or not isinstance(news.get("stories", {}), dict):
        raise ValueError("Malformed news receipt ledger")
    pending = bool(news.get("buffer_x_pending")) if exclude != "news" else False
    times = [stamp(r["last_updated"]) for r in news.get("stories", {}).values()
             if r.get("x_post_id") and r.get("last_updated")]
    for path in LEDGERS:
        rows = read_ledger(path)
        for row in rows.values():
            if path != exclude and row.get("status") in {"reserved", "awaiting", "submitted", "pending"}:
                pending = True
            if row.get("status") == "sent" and row.get("sent_at"):
                times.append(stamp(row["sent_at"]))
    return pending, times


def routine_gap(now, exclude=None):
    pending, times = account_receipts(exclude)
    return pending or any(now - t < GAP for t in times)


def cap_reached(now, times, daily=16, hourly=4):
    today = now.astimezone(ET).date()
    return (sum(t.astimezone(ET).date() == today for t in times) >= daily
            or sum(timedelta(0) <= now-t < timedelta(hours=1) for t in times) >= hourly)


def live_backlog(now=None):
    now = now or datetime.now(timezone.utc)
    return any(row.get("status") in {"queued", "retry"} and row.get("at") and row.get("expires")
               and timedelta(0) <= now - stamp(row["at"]) <= timedelta(hours=24)
               and now <= stamp(row["expires"])
               for row in read_ledger(LIVE_LEDGER).values())


def routine_send_allowed(exclude=None):
    now = datetime.now(timezone.utc)
    pending, times = account_receipts(exclude)
    return (not pending and not cap_reached(now, times)
            and not any(now-t < GAP for t in times) and not live_backlog(now) and routine_allowed(now))


def news_hold(now):
    if not window(now):
        return "outside_posting_window"
    pending,times=account_receipts("news")
    if pending:
        return "routine_receipt_pending"
    if cap_reached(now,times):
        return "account_posting_cap"
    for path in LEDGERS:
        for row in read_ledger(path).values():
            gap = timedelta(minutes=5) if path == LIVE_LEDGER else GAP
            if row.get("status")=="sent" and row.get("sent_at") and now-stamp(row["sent_at"])<gap:
                return "live_posting_gap" if path == LIVE_LEDGER else "routine_posting_gap"
    return None
