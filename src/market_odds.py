"""Independent market inputs for projections only, never FPL news.

Requires an ODDS_API_KEY (free-tier key is sufficient for h2h and totals).
Solio Analytics is a fallback only when complete fresh market inputs fail.
"""
from __future__ import annotations

import math
import os
import re
from datetime import datetime, timedelta, timezone

import requests

ODDS_URL = "https://api.the-odds-api.com/v4/sports/soccer_epl/odds/"
SOLIO_URL = "https://fpl.solioanalytics.com/api/data/latest.md"
MARKET_MAX_AGE = timedelta(minutes=30)
MARKET_REPORT_KINDS = frozenset({"projected_pre", "projected_after", "players"})


# Copied from DO_NOT_DELETE.ipynb market-model cell; math replaces NumPy.
def no_vig_prob(decimal_odds_list):
    """Proportional devigging for mutually-exclusive decimal prices."""
    try:
        vals = [float(o) for o in decimal_odds_list]
    except (TypeError, ValueError):
        return None
    if not vals or any((not math.isfinite(o)) or o <= 1.0 for o in vals):
        return None
    raw = [1.0 / o for o in vals]
    margin = sum(raw)
    return [p / margin for p in raw] if margin > 0 else None


def _mean_prob_vectors(rows):
    if not rows:
        return None
    out = [sum(col) / len(rows) for col in zip(*rows)]
    total = sum(out)
    return [p / total for p in out] if total > 0 else None


def _market_from_book(book, key):
    return next((m for m in (book.get("markets") or []) if m.get("key") == key), None)


def _aggregate_h2h(bookmakers, home, away):
    vectors = []
    for book in bookmakers or []:
        market = _market_from_book(book, "h2h")
        if not market:
            continue
        prices = {str(o.get("name")): o.get("price") for o in market.get("outcomes", [])}
        probs = no_vig_prob([prices.get(home), prices.get("Draw"), prices.get(away)])
        if probs:
            vectors.append(probs)
    return _mean_prob_vectors(vectors)


def _aggregate_total(bookmakers):
    by_line = {}
    for book in bookmakers or []:
        market = _market_from_book(book, "totals")
        if not market:
            continue
        grouped = {}
        for o in market.get("outcomes", []):
            try:
                line = float(o.get("point"))
            except (TypeError, ValueError):
                continue
            # Whole/quarter lines include pushes or half settlements and are
            # not ordinary two-outcome probabilities.
            if not math.isfinite(line) or line < 0 or line % 1 != 0.5:
                continue
            grouped.setdefault(line, {})[str(o.get("name", "")).lower()] = o.get("price")
        for line, prices in grouped.items():
            probs = no_vig_prob([prices.get("over"), prices.get("under")])
            if probs:
                by_line.setdefault(line, []).append(probs)
    if not by_line:
        return None, None
    line = min(by_line, key=lambda x: abs(x - 2.5))
    probs = _mean_prob_vectors(by_line[line])
    return (float(line), float(probs[0])) if probs else (None, None)


def _utc(value):
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Missing timezone")
    return dt.astimezone(timezone.utc)


def fetch_market_odds(*, api_key=None):
    """Fetch current EPL market quotes without exposing the API key in errors."""
    key = api_key or os.environ.get("ODDS_API_KEY")
    if not key:
        raise ValueError("ODDS_API_KEY is required for market data")
    try:
        response = requests.get(
            ODDS_URL, params={"apiKey": key, "regions": "uk",
                              "markets": "h2h,totals", "oddsFormat": "decimal"},
            timeout=(8, 25),
        )
    except requests.RequestException:
        raise RuntimeError("Market odds request failed") from None
    if response.status_code != 200:
        raise RuntimeError(f"Market odds request returned HTTP {response.status_code}")
    data = response.json()
    if not isinstance(data, list) or not data:
        raise ValueError("No usable market odds")
    return data


# Provider names only; official FPL team codes remain the canonical identity.
_NAME_ALIASES = {
    "afcbournemouth": "bournemouth",
    "brightonandhovealbion": "brighton",
    "brightonhovealbion": "brighton",
    "coventry": "coventrycity",
    "hull": "hullcity",
    "ipswich": "ipswichtown",
    "leeds": "leedsunited",
    "manutd": "manchesterunited",
    "manunited": "manchesterunited",
    "mancity": "manchestercity",
    "newcastle": "newcastleunited",
    "nottmforest": "nottinghamforest",
    "spurs": "tottenhamhotspur",
    "tottenham": "tottenhamhotspur",
    "westham": "westhamunited",
    "wolves": "wolverhamptonwanderers",
}


def _team_key(name):
    key = re.sub(r"[^a-z0-9]", "", str(name).lower())
    return _NAME_ALIASES.get(key, key)


def match_market_fixtures(snapshot, events, *, now=None):
    """Require an exact home/away and kickoff match against upcoming FPL fixtures.

    Missing, ambiguous or stale quotes block the projection lane. Never infer
    market prices from FPL stats or treat predicted goals as observed results.
    """
    now = now or datetime.now(timezone.utc)
    teams = {t["id"]: t["name"] for t in snapshot["bootstrap"]["teams"]}
    fixtures = [f for f in snapshot["fixtures"]
                if f.get("event") == snapshot["next_gameweek"] and not f.get("started")]
    if not fixtures:
        raise ValueError("No upcoming official FPL fixtures")
    result = []
    for f in fixtures:
        h, a = teams[f["team_h"]], teams[f["team_a"]]
        kickoff = _utc(f["kickoff_time"])
        matches = [e for e in events if
                   _team_key(e.get("home_team")) == _team_key(h) and
                   _team_key(e.get("away_team")) == _team_key(a) and
                   abs(_utc(e["commence_time"]) - kickoff) <= timedelta(minutes=15)]
        if len(matches) != 1 or kickoff <= now:
            raise ValueError(f"Market fixture missing, ambiguous or started: {f['id']}")
        e = matches[0]
        books = []
        for book in e.get("bookmakers", []):
            # Market-level last_update is authoritative; bookmaker-level
            # timestamps are deprecated and may be absent.
            markets = [m for m in book.get("markets", [])
                       if m.get("last_update") and timedelta(0) <=
                       now - _utc(m["last_update"]) <= timedelta(minutes=30)]
            if markets:
                books.append({**book, "markets": markets})
        h2h = _aggregate_h2h(books, e["home_team"], e["away_team"])
        line, over = _aggregate_total(books)
        if h2h is None or line is None:
            raise ValueError(f"Fresh complete markets missing: {f['id']}")
        result.append({"fixture_id": f["id"], "home_id": f["team_h"],
                       "away_id": f["team_a"], "h2h": h2h, "total_line": line,
                       "over_probability": over, "source": "The Odds API"})
    return result


def fetch_solio_reference(gameweek, *, now=None):
    """Validate the publicly documented Solio Markdown feed before comparison."""
    requested_at = now or datetime.now(timezone.utc)
    # Request a fresh public reference instead of accepting an old CDN copy.
    response = requests.get(
        SOLIO_URL, timeout=(8, 25),
        headers={"Cache-Control": "no-cache", "Pragma": "no-cache"},
        params={"_": int(requested_at.timestamp())},
    )
    response.raise_for_status()
    now = now or datetime.now(timezone.utc)
    body = response.text
    gw = re.search(r"^# FPL Gameweek (\d+) ", body, re.M)
    stamp = re.search(r"^- Generated: (\S+)", body, re.M)
    if not gw or int(gw.group(1)) != gameweek or not stamp:
        raise ValueError("Solio gameweek or timestamp missing/mismatched")
    generated = _utc(stamp.group(1))
    if not timedelta(0) <= now - generated <= timedelta(hours=5):
        raise ValueError(f"Solio reference is stale or future-dated: generated={generated.isoformat()}, checked={now.isoformat()}")
    return {"gameweek": gameweek, "generated_at": generated.isoformat(),
            "source": "Solio Analytics", "text": body}


def check_solio_team_projections(reference, rows, *, goals_tolerance=0.35,
                                 clean_sheet_tolerance=0.12):
    """Compare only explicitly published team values; missing teams block.

    Rows contain official FPL team names, GW total projected goals scored, and
    probability of at least one clean sheet in the GW (0..1). Do not compare a
    single-fixture clean sheet probability to a double-GW aggregate.
    """
    if not rows:
        raise ValueError("No team projections to verify")
    sections = {}
    active = None
    for line in reference["text"].splitlines():
        if line.startswith("## "):
            active = "goals" if "Best attacking fixtures" in line else (
                "cs" if "Best clean sheet odds" in line else None)
            if active:
                sections[active] = {}
        elif active and line.startswith("|"):
            parts = [p.strip() for p in line.strip("|").split("|")]
            if len(parts) == 5 and parts[0].isdigit():
                value = float(parts[3] if active == "goals" else parts[4].rstrip("%"))
                value = value if active == "goals" else value / 100
                key = _team_key(parts[1])
                if key in sections[active] or not math.isfinite(value):
                    raise ValueError("Invalid or duplicate Solio team projection")
                sections[active][key] = value
    for row in rows:
        key = _team_key(row["team"])
        if key not in sections.get("goals", {}) or key not in sections.get("cs", {}):
            raise ValueError(f"Solio has incomplete public coverage for {row['team']}")
        goals, cs = float(row["projected_goals"]), float(row["clean_sheet_probability"])
        if not math.isfinite(goals) or goals < 0 or not 0 <= cs <= 1:
            raise ValueError("Invalid model projection")
        if (abs(goals - sections["goals"][key]) > goals_tolerance or
                abs(cs - sections["cs"][key]) > clean_sheet_tolerance):
            raise ValueError(f"Projection discrepancy for {row['team']}")
    return True


def load_market_inputs():
    """Read-only check: never query Solio if the market input is usable."""
    from src.fpl_feed import fetch_analysis_snapshot
    from src.projected_goals import solio_rows

    snapshot = fetch_analysis_snapshot()
    try:
        matches = match_market_fixtures(snapshot, fetch_market_odds())
    except (RuntimeError, ValueError, requests.RequestException):
        gw, rows, stamp = solio_rows(snapshot, datetime.now(timezone.utc))
        if gw != snapshot["next_gameweek"]:
            raise ValueError("Fallback Gameweek does not match the requested market slate")
        return {"snapshot": snapshot, "markets": [], "solio": {
            "gameweek": gw, "generated_at": stamp.isoformat(), "rows": rows,
        }, "source": "Solio Analytics"}
    return {"snapshot": snapshot, "markets": matches, "solio": None,
            "source": "The Odds API"}
