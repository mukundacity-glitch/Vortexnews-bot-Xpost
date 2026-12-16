"""#68 fixture projections from fresh, de-vigged The Odds API markets.

Independent-Poisson goal rates use the market over/under to fit the total
and the fair home-away win probability difference to fit its split. The
implied draw must also be within ten percentage points of the market.
The score and clean-sheet odds come from that same model.
"""
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path

import requests

from src.fpl_feed import MATCH_HISTORY_PATH, fetch_analysis_snapshot
from src.market_odds import (
    _aggregate_h2h, _aggregate_total, _team_key, _utc, fetch_market_odds,
    fetch_solio_reference, MARKET_MAX_AGE,
)

MAX_AGE = MARKET_MAX_AGE


def poisson(rate):
    values = [math.exp(-rate)]
    for goal in range(1, 51):
        values.append(values[-1] * rate / goal)
    return values


def _solve(target, high, function):
    low = 0.0
    if not function(low) <= target <= function(high):
        raise ValueError("Odds outside the supported model range")
    for _ in range(40):
        mid = (low + high) / 2
        if function(mid) < target:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def _outcomes(home_rate, away_rate):
    home, away = poisson(home_rate), poisson(away_rate)
    home_win = sum(p * sum(away[:i]) for i, p in enumerate(home))
    draw = sum(h * a for h, a in zip(home, away))
    return home_win, draw, 1 - home_win - draw


def fit_rates(h2h, line, over):
    total = _solve(over, 15, lambda rate: 1 - sum(poisson(rate)[:int(line) + 1]))

    def win_difference(home_rate):
        home, _, away = _outcomes(home_rate, total - home_rate)
        return home - away

    home_rate = _solve(h2h[0] - h2h[2], total, win_difference)
    away_rate = total - home_rate
    if abs(_outcomes(home_rate, away_rate)[1] - h2h[1]) > 0.10:
        raise ValueError("Model and market draw odds disagree")
    return home_rate, away_rate


def _archive_matches(bootstrap, path):
    archive = json.loads(Path(path).read_text(encoding="utf-8"))
    if archive.get("schema_version") != 1 or not isinstance(archive.get("official_fpl_seasons"), dict):
        raise ValueError("Invalid independent FPL fixture archive")
    first = next(e for e in bootstrap["events"] if e["id"] == 1)
    deadline = _utc(first["deadline_time"])
    year = deadline.year if deadline.month >= 7 else deadline.year - 1
    matches = archive["official_fpl_seasons"].get(f"{year}-{(year+1)%100:02d}", {}).get("matches", {})
    if not isinstance(matches, dict):
        raise ValueError("Invalid independent FPL season history")
    return matches


def _fresh_books(event, now):
    books = []
    for book in event.get("bookmakers", []):
        markets = []
        for market in book.get("markets", []):
            if market.get("key") not in {"h2h", "totals"}:
                continue
            try:
                stamp = _utc(market.get("last_update"))
            except ValueError:
                continue
            if timedelta(0) <= now - stamp <= MAX_AGE:
                markets.append(market)
        if markets:
            books.append({"markets": markets})
    return books


def eligible_slate(snapshot, now, history_path=MATCH_HISTORY_PATH):
    bootstrap = snapshot["bootstrap"]
    events = bootstrap["events"]
    current = next((e for e in events if e.get("is_current") and not e.get("finished")), None)
    eligible = [f for f in snapshot["fixtures"] if f.get("kickoff_time")
                and not f.get("started") and not f.get("finished") and _utc(f["kickoff_time"]) > now]
    archive = _archive_matches(bootstrap, history_path)
    eligible = [f for f in eligible if str(f["id"]) not in archive]
    current_id = current["id"] if current else None
    current_fixtures = [f for f in snapshot["fixtures"]
                        if current_id is not None and f["event"] == current_id and f.get("kickoff_time")]
    eligible_ids = {f["id"] for f in eligible}
    # A started slate has no full set of pre-match prices. Move to the
    # official upcoming gameweek rather than mislabel played clubs as blanks.
    gameweek = (current_id if current_fixtures and all(f["id"] in eligible_ids for f in current_fixtures)
                else snapshot["next_gameweek"])
    fixtures = [f for f in eligible if f["event"] == gameweek]
    if not fixtures or len({f["id"] for f in fixtures}) != len(fixtures):
        raise ValueError(f"Missing or duplicate official fixtures for GW{gameweek}")
    return gameweek, fixtures, {t["id"]: t for t in bootstrap["teams"]}


def market_rows(snapshot, market, now, history_path=MATCH_HISTORY_PATH):
    gameweek, fixtures, teams = eligible_slate(snapshot, now, history_path)
    rows, stamps, used_events = [], [], set()
    for f in fixtures:
        home, away = teams[f["team_h"]], teams[f["team_a"]]
        kickoff = _utc(f["kickoff_time"])
        matching = []
        for index, event in enumerate(market):
            if (_team_key(event.get("home_team")) != _team_key(home["name"])
                    or _team_key(event.get("away_team")) != _team_key(away["name"])):
                continue
            try:
                if abs(_utc(event.get("commence_time")) - kickoff) <= timedelta(minutes=5):
                    matching.append((index, event))
            except ValueError:
                continue
        if len(matching) != 1 or matching[0][0] in used_events:
            raise ValueError(f"Market kickoff or team mapping missing or ambiguous for fixture {f['id']}")
        index, event = matching[0]
        used_events.add(index)
        books = _fresh_books(event, now)
        h2h = _aggregate_h2h(books, event["home_team"], event["away_team"])
        line, over = _aggregate_total(books)
        if h2h is None or line is None:
            raise ValueError(f"Fresh 1X2 or goals-total odds missing for fixture {f['id']}")
        home_rate, away_rate = fit_rates(h2h, line, over)
        stamps.extend(_utc(m["last_update"]) for book in books for m in book["markets"])
        home_mass, away_mass = poisson(home_rate), poisson(away_rate)
        hs = max(range(len(home_mass)), key=home_mass.__getitem__)
        aws = max(range(len(away_mass)), key=away_mass.__getitem__)
        exact = home_mass[hs] * away_mass[aws]
        for team, opponent, venue, goals, rival_goals, score in (
            (home, away, "H", home_rate, away_rate, (hs, aws)),
            (away, home, "A", away_rate, home_rate, (aws, hs)),
        ):
            rows.append({"team": team, "opponent": opponent, "venue": venue, "goals": goals,
                         "cs": math.exp(-rival_goals), "score": score, "exact": exact, "fixture": f["id"]})
    active = {row["team"]["id"] for row in rows}
    rows.extend({"team": team, "opponent": None} for team in teams.values() if team["id"] not in active)
    return gameweek, rows, min(stamps)


def solio_rows(snapshot, now, history_path=MATCH_HISTORY_PATH):
    """Fallback only: accept complete single-fixture team projections.

    Do not split Gameweek totals into double-GW fixture estimates.
    Exact score probabilities are not supplied by these tables.
    """
    gameweek, fixtures, teams = eligible_slate(snapshot, now, history_path)
    if {f["id"] for f in fixtures} != {
            f["id"] for f in snapshot["fixtures"] if f.get("event") == gameweek}:
        raise ValueError("Solio aggregate values cannot identify a partial slate")
    ids = [team for f in fixtures for team in (f["team_h"], f["team_a"])]
    if len(ids) != len(set(ids)):
        raise ValueError("Solio aggregate values cannot identify double-GW fixtures")
    reference = fetch_solio_reference(gameweek, now=now)
    stamp = _utc(reference["generated_at"])
    sections, active = {}, None
    for line in reference["text"].splitlines():
        if line.startswith("## "):
            active = "goals" if "Best attacking fixtures" in line else (
                "cs" if "Best clean sheet odds" in line else None)
            if active:
                if active in sections:
                    raise ValueError("Duplicate Solio section")
                sections[active] = {}
        elif active and line.startswith("|"):
            parts = [part.strip() for part in line.strip("|").split("|")]
            if len(parts) != 5 or not parts[0].isdigit():
                continue
            key = _team_key(parts[1])
            value = float(parts[3]) if active == "goals" else float(parts[4].rstrip("%")) / 100
            if key in sections[active] or not math.isfinite(value) or not (
                    0 <= value <= (8 if active == "goals" else 1)):
                raise ValueError("Invalid or duplicate Solio team projection")
            sections[active][key] = value
    rows = []
    for f in fixtures:
        for team_id, other_id, venue in ((f["team_h"], f["team_a"], "H"),
                                         (f["team_a"], f["team_h"], "A")):
            team, opponent = teams[team_id], teams[other_id]
            key = _team_key(team["name"])
            if key not in sections.get("goals", {}) or key not in sections.get("cs", {}):
                raise ValueError("Incomplete Solio fallback coverage")
            rows.append({"team": team, "opponent": opponent, "venue": venue,
                         "goals": sections["goals"][key], "cs": sections["cs"][key],
                         "score": None, "exact": None, "fixture": f["id"]})
    rows.extend({"team": team, "opponent": None} for team in teams.values() if team["id"] not in ids)
    return gameweek, rows, stamp


def resolve_projection_rows(snapshot, now, history_path=MATCH_HISTORY_PATH):
    # Reject invalid official fixture data before querying either provider.
    eligible_slate(snapshot, now, history_path)
    try:
        gameweek, rows, stamp = market_rows(snapshot, fetch_market_odds(), now, history_path)
        return gameweek, rows, stamp, "The Odds API"
    except (ValueError, RuntimeError, requests.RequestException):
        gameweek, rows, stamp = solio_rows(snapshot, now, history_path)
        return gameweek, rows, stamp, "Solio Analytics"


def main():
    import argparse
    from src.rendering.projected_goals import caption, local_badge, render

    parser = argparse.ArgumentParser(description="Render a read-only #68 draft")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.unlink(missing_ok=True)
    snapshot = fetch_analysis_snapshot()
    badges = {}
    missing = []
    for team in snapshot["bootstrap"]["teams"]:
        try:
            badges[team["id"]] = local_badge(team)
        except ValueError as exc:
            missing.append(str(exc))
    if missing:
        raise SystemExit("\n".join(dict.fromkeys(missing)))
    gameweek, rows, stamp, source = resolve_projection_rows(snapshot, datetime.now(timezone.utc))
    # Fallback is for internal use until reuse rights are verified.
    if source == "Solio Analytics":
        raise SystemExit("Solio fallback data available internally; public graphic withheld pending reuse permission")
    render(rows, gameweek, stamp, args.output, badge_loader=lambda team: badges[team["id"]])
    print(caption(rows, gameweek, stamp))
    print(f"Graphic: {args.output}")


if __name__ == "__main__":
    main()
