"""Official FPL deadline calendar. No posting or external account credentials."""
from __future__ import annotations

import argparse
import json
import logging
import os
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
API = "https://fantasy.premierleague.com/api/"
SOURCES = {"bootstrap-static": API + "bootstrap-static/", "fixtures": API + "fixtures/"}
UTC = timezone.utc
WINDOWS = {"T-48h": -48, "T-24h": -24, "T-3h": -3, "T-1h": -1, "T+0–24h": 0}
LOG = logging.getLogger(__name__)


class CalendarError(ValueError):
    """Invalid or unavailable calendar; callers must not plan posts."""


def utc(value: str | datetime) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
        if not isinstance(parsed, datetime) or parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("timezone absent")
        return parsed.astimezone(UTC)
    except (ValueError, TypeError, AttributeError) as exc:
        raise CalendarError(f"Invalid timestamp: {value!r}") from exc


def stamp(value: datetime) -> str:
    return utc(value).isoformat(timespec="seconds").replace("+00:00", "Z")


def read_config(root: Path = ROOT) -> dict:
    """Read the small scalar config; no third-party YAML dependency."""
    path = root / "config.yaml"
    values = {"timezone": "America/New_York", "use_player_images": True,
              "approval_mode": True, "use_day_names": True, "entry_id": None,
              "chip_strategy_peak_hour": 19,
              "label_order": {"t48": 1, "t24": 2, "t3": 3, "t1": 4, "live": 5, "day_review": 6, "transfer_decision": 7, "buy_or_roll": 8, "recap": 9, "chip_strategy": 10},
              "label_total": None}
    if not path.exists():
        return values
    seen = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        k, sep, v = line.partition(":")
        key = k.strip()
        if not sep or key not in values or key in seen:
            raise CalendarError("config.yaml has an unknown, invalid or duplicate key")
        seen.add(key)
        value = v.strip().strip(chr(34) + chr(39))
        if key in ("use_player_images", "approval_mode", "use_day_names"):
            if value.lower() not in ("true", "false"):
                raise CalendarError(f"{key} must be true or false")
            values[key] = value.lower() == "true"
        elif key in ("label_total", "entry_id"):
            if value in ("", "null", "~"):
                values[key] = None
            elif value.isdigit() and int(value) > 0:
                values[key] = int(value)
            else:
                raise CalendarError(f"{key} must be a positive integer or blank")
        elif key == "chip_strategy_peak_hour":
            if not value.isdigit() or not 0 <= int(value) <= 23:
                raise CalendarError("chip_strategy_peak_hour must be a local hour")
            values[key] = int(value)
        elif key == "label_order":
            try:
                order = json.loads(v.strip())
            except (ValueError, TypeError) as exc:
                raise CalendarError("label_order must be an inline JSON mapping") from exc
            if (not isinstance(order, dict) or set(order) != set(values[key])
                    or any(type(n) is not int or n <= 0 for n in order.values())
                    or len(set(order.values())) != len(order)):
                raise CalendarError("Invalid series label order")
            values[key] = order
        else:
            values[key] = value
    if values["label_total"] is not None and values["label_total"] < max(values["label_order"].values()):
        raise CalendarError("label_total is less than the largest series label")
    if "timezone" not in seen or not values["timezone"]:
        raise CalendarError("config.yaml timezone is missing")
    return values


def timezone_from_config(root: Path = ROOT) -> ZoneInfo:
    return ZoneInfo(read_config(root)["timezone"])


def _atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + "-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _json_write(path: Path, obj: Any) -> None:
    _atomic(path, json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def _read(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CalendarError(f"Invalid JSON: {path}") from exc


def fetch_json(url: str, attempts: int = 4) -> Any:
    """Retry transient failures exponentially; never substitute old raw data."""
    for attempt in range(attempts):
        try:
            request = Request(url, headers={"User-Agent": "FPL-Vortex-Calendar/1.0 (public FPL calendar)", "Accept": "application/json"})
            with urlopen(request, timeout=25) as response:
                return json.load(response)
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            if attempt == attempts - 1:
                raise CalendarError(f"FPL fetch failed: {url} ({type(exc).__name__})") from exc
            LOG.warning("FPL fetch failed (%s); retry %s", type(exc).__name__, attempt + 2)
            time.sleep(2 ** attempt)
    raise AssertionError("unreachable")


def _id(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise CalendarError(f"Invalid {label}: {value!r}")
    return value


def normalize(bootstrap: dict, fixtures: list, zone: ZoneInfo, now: datetime | None = None) -> dict:
    """Only bootstrap events define deadline timestamps; fixtures are metadata."""
    now = utc(now or datetime.now(UTC))
    if not isinstance(bootstrap, dict) or not isinstance(fixtures, list):
        raise CalendarError("FPL API response types changed")
    events = bootstrap.get("events")
    teams = bootstrap.get("teams")
    if not isinstance(events, list) or not events or not isinstance(teams, list) or not teams:
        raise CalendarError("Missing or empty FPL events/teams")
    team_names = {}
    for team in teams:
        tid = _id(team.get("id"), "team id")
        if tid in team_names or not isinstance(team.get("name"), str) or not team["name"]:
            raise CalendarError(f"Invalid or duplicated team: {tid}")
        team_names[tid] = team["name"]
    gameweeks = {}
    warnings = []
    for event in events:
        gw = _id(event.get("id"), "GW id")
        if gw in gameweeks:
            raise CalendarError(f"Duplicate GW {gw}")
        if not event.get("deadline_time"):
            raise CalendarError(f"GW {gw} has no official FPL deadline")
        dt = utc(event["deadline_time"])
        if not isinstance(event.get("name"), str) or not event["name"]:
            raise CalendarError(f"GW {gw} has no name")
        for field in ("is_current", "is_next", "finished"):
            if not isinstance(event.get(field), bool):
                raise CalendarError(f"GW {gw}: missing boolean {field}")
        gameweeks[gw] = {
            "gw": gw, "name": event["name"], "fpl_deadline_utc": stamp(dt),
            "fpl_deadline_local": dt.astimezone(zone).isoformat(),
            **{k: event[k] for k in ("is_current", "is_next", "finished")},
            "matches": [],
        }
    seen = set()
    for f in fixtures:
        fid = f.get("id")
        if fid is not None:
            if fid in seen:
                raise CalendarError(f"Duplicate fixture: {fid}")
            seen.add(fid)
        gw = f.get("event")
        if gw is None:
            warnings.append(f"Unassigned fixture {fid}; not used for windows")
            continue
        if gw not in gameweeks:
            raise CalendarError(f"Fixture {fid} references unknown GW {gw}")
        home, away = f.get("team_h"), f.get("team_a")
        if home not in team_names or away not in team_names or home == away:
            raise CalendarError(f"Fixture {fid} has invalid teams")
        kickoff = utc(f["kickoff_time"]) if f.get("kickoff_time") else None
        if kickoff is None:
            warnings.append(f"GW {gw}, fixture {fid}: kickoff unconfirmed")
        gameweeks[gw]["matches"].append({
            "kickoff_utc": stamp(kickoff) if kickoff else None,
            "kickoff_local": kickoff.astimezone(zone).isoformat() if kickoff else None,
            "home": team_names[home], "away": team_names[away],
        })
    rows = sorted(gameweeks.values(), key=lambda row: row["gw"])
    previous = None
    for row in rows:
        row["matches"].sort(key=lambda m: (m["kickoff_utc"] is None, m["kickoff_utc"] or "", m["home"], m["away"]))
        kickoff_times = [utc(m["kickoff_utc"]) for m in row["matches"] if m["kickoff_utc"]]
        deadline = utc(row["fpl_deadline_utc"])
        if kickoff_times and deadline > min(kickoff_times):
            raise CalendarError(f"GW {row['gw']}: FPL deadline after first match kickoff")
        if previous is not None:
            if deadline <= utc(previous["fpl_deadline_utc"]):
                raise CalendarError(f"GW {row['gw']}: deadlines not strictly increasing")
            prev_times = [utc(m["kickoff_utc"]) for m in previous["matches"] if m["kickoff_utc"]]
            if prev_times and max(prev_times) >= deadline:
                warnings.append(f"GW {previous['gw']} match overlaps GW {row['gw']} deadline; check official rescheduling")
        previous = row
    if sum(row["is_current"] for row in rows) > 1 or sum(row["is_next"] for row in rows) > 1:
        raise CalendarError("Multiple current or next gameweeks")
    for warning in warnings:
        LOG.warning("%s", warning)
    return {"schema_version": 1, "fetched_at_utc": stamp(now), "timezone": zone.key, "sources": SOURCES, "warnings": warnings, "gameweeks": rows}


def load_calendar(root: Path = ROOT, now: datetime | None = None, *, require_fresh: bool = True) -> dict:
    data = _read(root / "data/fpl_calendar.json")
    if not isinstance(data, dict) or data.get("schema_version") != 1 or not data.get("gameweeks"):
        raise CalendarError("No validated FPL calendar; run refresh first")
    if data.get("timezone") != timezone_from_config(root).key:
        raise CalendarError("Calendar timezone changed; refresh first")
    if require_fresh and refresh_due(data, now=now):
        raise CalendarError("FPL calendar is stale; refresh before drafting or scheduling")
    return data


def next_deadline(calendar: dict | None = None, now: datetime | None = None) -> dict | None:
    """First unfinished event with a future FPL deadline, not current match GW."""
    now = utc(now or datetime.now(UTC))
    if calendar is None:
        calendar = load_calendar(now=now)
    return min((row for row in calendar["gameweeks"] if not row["finished"] and utc(row["fpl_deadline_utc"]) > now),
               key=lambda row: utc(row["fpl_deadline_utc"]), default=None)


def hours_until_deadline(calendar: dict | None = None, now: datetime | None = None) -> float | None:
    now = utc(now or datetime.now(UTC))
    row = next_deadline(calendar, now)
    return (utc(row["fpl_deadline_utc"]) - now).total_seconds() / 3600 if row else None


def refresh_due(calendar: dict | None, now: datetime | None = None) -> bool:
    now = utc(now or datetime.now(UTC))
    if not calendar:
        return True
    fetched = utc(calendar["fetched_at_utc"])
    if fetched > now:
        return True
    if all(row["finished"] for row in calendar["gameweeks"]):
        frequency = 24
    else:
        hours = hours_until_deadline(calendar, now)
        # Also poll hourly if the last-known deadline has just passed: API may
        # update current/next flags; daily cadence only after every event finishes.
        frequency = 1 if hours is None or hours <= 72 else 6
    return now - fetched >= timedelta(hours=frequency)


def _row(gw: int, calendar: dict) -> dict:
    for row in calendar["gameweeks"]:
        if row["gw"] == gw:
            return row
    raise CalendarError(f"Gameweek {gw} is not in official FPL calendar")


def posting_windows(gw: int, calendar: dict | None = None) -> dict:
    calendar = calendar if calendar is not None else load_calendar()
    row = _row(gw, calendar)
    deadline = utc(row["fpl_deadline_utc"])
    zone = ZoneInfo(calendar["timezone"])
    windows = {}
    for name, hours in WINDOWS.items():
        start = deadline + timedelta(hours=hours)
        end = deadline + timedelta(hours=24) if name.startswith("T+") else start
        windows[name] = {
            "gw": gw, "fpl_deadline_utc": stamp(deadline), "window": name,
            "scheduled_utc": stamp(start), "scheduled_local": start.astimezone(zone).isoformat(),
            "window_end_utc": stamp(end), "window_end_local": end.astimezone(zone).isoformat(),
        }
    return windows


def draft_metadata(gw: int, window: str, calendar: dict | None = None,
                   *, scheduled_utc: str | None = None, now: datetime | None = None) -> dict:
    """Every downstream draft/scheduler must call this; past slots are rejected."""
    now = utc(now or datetime.now(UTC))
    calendar = calendar if calendar is not None else load_calendar(now=now)
    row = _row(gw, calendar)
    if row["finished"]:
        raise CalendarError(f"GW {gw} finished; do not schedule a new post")
    try:
        result = dict(posting_windows(gw, calendar)[window])
    except KeyError as exc:
        raise CalendarError(f"Unknown deadline window: {window}") from exc
    begin, end = utc(result["scheduled_utc"]), utc(result["window_end_utc"])
    chosen = utc(scheduled_utc) if scheduled_utc else begin
    if window.startswith("T+") and scheduled_utc is None:
        chosen = max(begin, now)
    if not begin <= chosen <= end or chosen < now:
        raise CalendarError(f"GW {gw}, {window}: scheduled time is outside its window or in the past")
    result["scheduled_utc"] = stamp(chosen)
    result["scheduled_local"] = chosen.astimezone(ZoneInfo(calendar["timezone"])).isoformat()
    return result


def match_day_windows(gw: int, calendar: dict | None = None) -> list[dict]:
    """LIVE REPLIES ONLY; never pass these to the post drafting function."""
    calendar = calendar if calendar is not None else load_calendar()
    return [{**m, "gw": gw, "purpose": "live_reply_only"} for m in _row(gw, calendar)["matches"] if m["kickoff_utc"]]


def matchday_post_windows(gw: int, calendar: dict | None = None) -> list[dict]:
    """Match-day context is grouped in the user's local timezone.

    The fantasy deadline remains the only lock time. Slot 1 is sixty minutes
    before the first real kickoff, slot 2 is two hours after the final kickoff.
    Slot 2 eligibility here is scheduled-match count only; the generator must
    independently confirm actual completion before any content is produced.
    """
    calendar = calendar if calendar is not None else load_calendar()
    row = _row(gw, calendar)
    zone = ZoneInfo(calendar["timezone"])
    deadline = utc(row["fpl_deadline_utc"])
    deadline_day = deadline.astimezone(zone).date()
    days = {}
    for match in row["matches"]:
        if not match["kickoff_utc"]:
            continue
        kickoff = utc(match["kickoff_utc"])
        if kickoff <= deadline:
            raise CalendarError("Match kickoff is not after fantasy deadline")
        day = kickoff.astimezone(zone).date()
        days.setdefault(day, []).append(match)
    windows = []
    for number, (day, matches) in enumerate(sorted(days.items()), 1):
        matches = sorted(matches, key=lambda m: utc(m["kickoff_utc"]))
        first = utc(matches[0]["kickoff_utc"])
        last = utc(matches[-1]["kickoff_utc"])
        offset = (day - deadline_day).days
        lead = first - timedelta(minutes=60)
        if lead < deadline:
            lead = first - timedelta(minutes=30)
        if lead < deadline:
            raise CalendarError("No valid post-deadline watchlist window")
        for slot, kind, scheduled in ((1, "live", lead), (2, "day_review", last + timedelta(hours=2))):
            windows.append({"gw": gw, "fpl_deadline_utc": stamp(deadline), "window": kind,
                            "day_offset": offset, "anchor": f"D+{offset}", "slot": slot,
                            "match_date": day.isoformat(), "day_name": day.strftime("%A"), "match_day_number": number,
                            "kickoff_utc": stamp(first), "last_kickoff_utc": stamp(last),
                            "scheduled_utc": stamp(scheduled),
                            "scheduled_local": scheduled.astimezone(zone).isoformat(),
                            "scheduled_matches": len(matches), "eligible": slot == 1 or len(matches) >= 2,
                            "matches": matches})
    return windows


def matchday_gameweek(calendar: dict, now: datetime | None = None) -> dict | None:
    """Default anchor for a relative D+N request without an explicit GW.

    Only an elapsed fantasy deadline can anchor it. Date requests instead
    resolve fixtures by their own event, and never use is_current/is_next.
    """
    now = utc(now or datetime.now(UTC))
    return max((row for row in calendar["gameweeks"]
                if utc(row["fpl_deadline_utc"]) <= now),
               key=lambda row: utc(row["fpl_deadline_utc"]), default=None)


def fixture_gameweeks_on(local_date: date, calendar: dict) -> list[dict]:
    """Each normalized GW row contains only fixtures assigned via fixture.event."""
    zone = ZoneInfo(calendar["timezone"])
    return [row for row in calendar["gameweeks"] if any(
        m["kickoff_utc"] and utc(m["kickoff_utc"]).astimezone(zone).date() == local_date
        for m in row["matches"])]


def next_fixture_gameweek(row: dict, calendar: dict, now: datetime) -> dict | None:
    """Informational only, never a fallback for a post request."""
    candidates = []
    for r in calendar["gameweeks"]:
        if utc(r["fpl_deadline_utc"]) <= utc(row["fpl_deadline_utc"]):
            continue
        upcoming = [utc(m["kickoff_utc"]) for m in r["matches"]
                    if m["kickoff_utc"] and utc(m["kickoff_utc"]) >= now]
        if upcoming:
            candidates.append((min(upcoming), r))
    if not candidates:
        return None
    kickoff, r = min(candidates, key=lambda pair: pair[0])
    zone = ZoneInfo(calendar["timezone"])
    return {"gw": r["gw"], "fpl_deadline_utc": r["fpl_deadline_utc"],
            "fpl_deadline_local": utc(r["fpl_deadline_utc"]).astimezone(zone).isoformat(),
            "first_kickoff_local": kickoff.astimezone(zone).isoformat()}


def date_post_plans(local_date: date, calendar: dict, posts: list | None = None,
                    *, now: datetime | None = None) -> dict:
    """Plan each event with matches on the selected local date independently."""
    zone = ZoneInfo(calendar["timezone"])
    groups = []
    for row in fixture_gameweeks_on(local_date, calendar):
        offset = (local_date - utc(row["fpl_deadline_utc"]).astimezone(zone).date()).days
        groups.append(day_post_plan(row["gw"], offset, calendar, posts, now=now))
    return {"match_date": local_date.isoformat(), "gameweeks": groups,
            "multiple_gameweeks": len(groups) > 1,
            "scheduled_matches": sum(p["scheduled_matches"] for p in groups)}


def day_post_plan(gw: int, day_offset: int, calendar: dict, posts: list | None = None,
                  *, now: datetime | None = None) -> dict:
    """Plan D+N only; actual results, template checks and approval are separate gates."""
    if type(day_offset) is not int or day_offset < 0:
        raise CalendarError("D+N must be a nonnegative integer")
    row = _row(gw, calendar)
    now = utc(now or datetime.now(UTC))
    zone = ZoneInfo(calendar["timezone"])
    deadline = utc(row["fpl_deadline_utc"])
    day = deadline.astimezone(zone).date() + timedelta(days=day_offset)
    windows = matchday_post_windows(gw, calendar)
    selected = [w for w in windows if w["day_offset"] == day_offset]
    plan = {"gw": gw, "fpl_deadline_utc": stamp(deadline),
            "fpl_deadline_local": deadline.astimezone(zone).isoformat(),
            "anchor": f"D+{day_offset}", "match_date": day.isoformat(),
            "day_name": day.strftime("%A"), "scheduled_matches": 0, "posts": []}
    if not selected:
        if row["finished"]:
            plan["next_fixture_gameweek"] = next_fixture_gameweek(row, calendar, now)
        return plan
    plan["scheduled_matches"] = selected[0]["scheduled_matches"]
    later_deadlines = [utc(r["fpl_deadline_utc"]) for r in calendar["gameweeks"]
                       if utc(r["fpl_deadline_utc"]) > deadline]
    next_lock = min(later_deadlines, default=None)
    review = selected[1]
    if review["eligible"]:
        transfer_time = utc(review["scheduled_utc"]) + timedelta(hours=1)
        if next_lock and transfer_time < next_lock:
            selected.append({**review, "window": "transfer_decision", "slot": 3,
                             "scheduled_utc": stamp(transfer_time),
                             "scheduled_local": transfer_time.astimezone(zone).isoformat(),
                             "requires_completed_review": True})
    if day_offset == max(w["day_offset"] for w in windows):
        # End is estimated as kickoff + 2h; actual final whistle needs confirmation.
        recap_time = utc(review["last_kickoff_utc"]) + timedelta(hours=26)
        selected.append({**review, "window": "recap", "slot": None, "eligible": True,
                         "scheduled_utc": stamp(recap_time),
                         "scheduled_local": recap_time.astimezone(zone).isoformat(),
                         "requires_all_matches_complete": True, "estimated_end": True})
    for w in selected:
        if not w["eligible"] or utc(w["scheduled_utc"]) < now:
            continue
        already = any(p.get("gw") == gw and p.get("window") == w["window"]
                      and ((p.get("anchor") == w["anchor"] and
                            p.get("fpl_deadline_utc") == w["fpl_deadline_utc"])
                           or p.get("match_date") == w["match_date"]
                           or p.get("scheduled_utc") == w["scheduled_utc"])
                      and (p.get("created") is True or p.get("png") or
                           p.get("status") in {"draft", "scheduled", "queued", "published"})
                      for p in (posts or []))
        if not already:
            plan["posts"].append({**w, "requires_actual_results": w["window"] != "live"})
    return plan


def live_watchlist_window(gw: int, calendar: dict | None = None, *,
                          now: datetime | None = None, day_offset: int | None = None) -> tuple[dict, list[dict]]:
    now = utc(now or datetime.now(UTC))
    calendar = calendar if calendar is not None else load_calendar(now=now)
    if _row(gw, calendar)["finished"]:
        raise CalendarError("Cannot draft a live watchlist for a completed gameweek")
    windows = [w for w in matchday_post_windows(gw, calendar) if w["slot"] == 1
               and (day_offset is None or w["day_offset"] == day_offset) and utc(w["scheduled_utc"]) >= now]
    if not windows:
        raise CalendarError("No valid future live watchlist slot")
    window = windows[0]
    return ({k: v for k, v in window.items() if k != "matches"}, window["matches"])


def calendar_changes(old: dict | None, new: dict) -> list[dict]:
    if not old:
        return []
    prev = {row["gw"]: row for row in old["gameweeks"]}
    curr = {row["gw"]: row for row in new["gameweeks"]}
    rollover = (1 in prev and 1 in curr and prev[1]["finished"] and not curr[1]["finished"]
                and utc(curr[1]["fpl_deadline_utc"]) > utc(prev[1]["fpl_deadline_utc"]) + timedelta(days=120))
    if rollover:
        return [{"type": "season_rollover", "old_first_deadline_utc": prev[1]["fpl_deadline_utc"],
                 "new_first_deadline_utc": curr[1]["fpl_deadline_utc"]}]
    changes = []
    for gw in sorted(prev.keys() | curr.keys()):
        before = prev.get(gw, {}).get("fpl_deadline_utc")
        after = curr.get(gw, {}).get("fpl_deadline_utc")
        if before != after:
            changes.append({"type": "deadline_changed" if before and after else "gameweek_set_changed",
                            "gw": gw, "old_fpl_deadline_utc": before, "new_fpl_deadline_utc": after})
        if gw in prev and gw in curr:
            def signature(row):
                return sorted((m["home"], m["away"], m["kickoff_utc"] or "") for m in row["matches"])
            if signature(prev[gw]) != signature(curr[gw]):
                changes.append({"type": "fixtures_changed", "gw": gw,
                                "old_matches": signature(prev[gw]), "new_matches": signature(curr[gw])})
    return changes


def flagged_posts(posts: list, calendar: dict, changes: list[dict]) -> list[dict]:
    """Flag persisted pending post metadata; no external post or schedule mutation."""
    rows = {row["gw"]: row for row in calendar["gameweeks"]}
    rollover = any(c["type"] == "season_rollover" for c in changes)
    flags = []
    for post in posts:
        if post.get("status") not in {"scheduled", "queued", "draft", "needs_reschedule"}:
            continue
        gw = post.get("gw")
        current = rows.get(gw, {}).get("fpl_deadline_utc")
        old = post.get("fpl_deadline_utc")
        affected_fixture_post = (post.get("window") in {"live", "day_review", "transfer_decision", "buy_or_roll", "recap"}
                                 and any(c.get("gw") == gw and c["type"] == "fixtures_changed" for c in changes))
        if rollover or not old or current != old or affected_fixture_post:
            flags.append({"post_id": post.get("id"), "gw": gw, "window": post.get("window"),
                          "old_fpl_deadline_utc": old, "new_fpl_deadline_utc": current,
                          "reason": ("season_rollover" if rollover else "deadline_missing_or_changed"
                                     if not old or current != old else "fixtures_changed"),
                          "status": "needs_reschedule"})
    return flags


def refresh(root: Path = ROOT, *, if_due: bool = False, now: datetime | None = None) -> tuple[dict, bool]:
    now = utc(now or datetime.now(UTC))
    data_dir = root / "data"
    old = _read(data_dir / "fpl_calendar.json")
    zone = timezone_from_config(root)
    if if_due and old and old.get("timezone") == zone.key and not refresh_due(old, now):
        return old, False
    bootstrap = fetch_json(SOURCES["bootstrap-static"])
    fixtures = fetch_json(SOURCES["fixtures"])
    new = normalize(bootstrap, fixtures, zone, now)
    pending = _read(data_dir / "scheduled_posts.json", [])
    if not isinstance(pending, list) or any(not isinstance(p, dict) for p in pending):
        raise CalendarError("scheduled_posts.json must be a list of post metadata")
    changes = calendar_changes(old, new)
    flags = flagged_posts(pending, new, changes)
    previous_flags = _read(data_dir / "reschedule_required.json", [])
    # Preserve outstanding flags across refreshes until a human/consumer resolves them.
    merged = {json.dumps(f, sort_keys=True): f for f in [*previous_flags, *flags]}
    if changes:
        log_path = data_dir / "changes.log"
        old_log = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
        records = [{"detected_at_utc": stamp(now), **c} for c in changes]
        _atomic(log_path, old_log + "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records))
        LOG.warning("%s official calendar change(s), %s post(s) need review", len(changes), len(flags))
    _json_write(data_dir / "reschedule_required.json", list(merged.values()))
    _json_write(data_dir / "raw/bootstrap-static.json", bootstrap)
    _json_write(data_dir / "raw/fixtures.json", fixtures)
    _json_write(data_dir / "fpl_calendar.json", new)
    return new, True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["refresh", "next", "windows", "day-plan"])
    parser.add_argument("--if-due", action="store_true")
    parser.add_argument("--gw", type=int)
    parser.add_argument("--day-offset", type=int)
    parser.add_argument("--date", type=date.fromisoformat, help="ET calendar date; group by fixture event")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.command == "refresh":
        _, did_refresh = refresh(args.root, if_due=args.if_due)
        print("Calendar refreshed" if did_refresh else "Refresh not due")
    else:
        calendar = load_calendar(args.root)
        if args.command == "next":
            now = datetime.now(UTC)
            upcoming = [r for r in calendar["gameweeks"] if not r["finished"] and utc(r["fpl_deadline_utc"]) > now]
            for row in sorted(upcoming, key=lambda r: r["fpl_deadline_utc"])[:3]:
                print(f"GW{row['gw']} | {row['fpl_deadline_utc']} | {row['fpl_deadline_local']}")
        elif args.command == "day-plan":
            if (args.day_offset is None) == (args.date is None):
                parser.error("Specify exactly one of --day-offset or --date")
            if args.date is not None and args.gw is not None:
                parser.error("--date resolves all fixture gameweeks; do not pass --gw")
            path = args.root / "data/posts.log"
            records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
                       if line.strip()] if path.exists() else []
            if args.date is not None:
                result = date_post_plans(args.date, calendar, records)
            else:
                row = _row(args.gw, calendar) if args.gw is not None else matchday_gameweek(calendar)
                if row is None:
                    raise CalendarError("No elapsed fantasy deadline; specify --gw explicitly")
                result = day_post_plan(row["gw"], args.day_offset, calendar, records)
            print(json.dumps(result, indent=2))
        else:
            if args.gw is None:
                parser.error("--gw required for windows")
            print(json.dumps(posting_windows(args.gw, calendar), indent=2))


if __name__ == "__main__":
    main()







