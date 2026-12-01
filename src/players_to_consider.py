"""#69 live FPL Five Picks dry run with verified fixture-level forecast inputs."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path

import requests

from src.fpl_feed import MATCH_HISTORY_PATH, fetch_analysis_snapshot
from src.market_odds import _utc, fetch_market_odds
from src.projected_goals import _archive_matches, market_rows

FPL_PLAYER_URL = "https://fantasy.premierleague.com/api/element-summary/{}/"
CATEGORIES = ("Premium attacker", "Premium attacker", "Budget attacker", "Budget attacker", "Defensive pick")
PRIORITY_OPPONENTS = {"HUL", "COV", "IPS"}
PREMIUM_PRICE = 80
MODEL_VERSION = "fpl-minutes-market-and-results-v1"
FREE_MINUTES = (10, 30, 50)


def number(value):
    value = float(value)
    if not math.isfinite(value) or value < 0:
        raise ValueError("Invalid FPL numeric field")
    return value


def upcoming(snapshot):
    return [e["id"] for e in sorted(snapshot["bootstrap"]["events"], key=lambda e: e["id"])
            if e["id"] >= snapshot["next_gameweek"]][:5]


def eligible_post_slots(snapshot, now, seen):
    """Return previously unposted slots when the caller runs a free-minute tick.

    The target is rounded to the first free trigger at or after it. Late
    runners may execute inside the same ten-minute interval. The end of that
    interval leaves room before the availability workflow is triggered.
    """
    now = now.astimezone(timezone.utc)
    if now.minute % 20 < 10:
        return []
    event = snapshot["next_gameweek"]
    fixtures = snapshot["fixtures"]
    next_kickoffs = [_utc(f["kickoff_time"]) for f in fixtures if f.get("event") == event
                     and f.get("kickoff_time") and not f.get("finished")]
    if not next_kickoffs:
        return []
    kickoff = min(next_kickoffs)
    first = next(e for e in snapshot["bootstrap"]["events"] if e["id"] == 1)
    season = _utc(first["deadline_time"]).date().isoformat()
    targets = []
    previous = next((e for e in snapshot["bootstrap"]["events"] if e["id"] == event-1), None)
    previous_fixtures = [f for f in fixtures if f.get("event") == event-1 and f.get("kickoff_time")]
    if (previous and previous.get("finished") is True and previous_fixtures
            and all(f.get("finished") is True for f in previous_fixtures)
            and now < kickoff):
        targets.append("gw-finished")
    lead = kickoff - timedelta(hours=24)
    planned = next(lead.replace(second=0, microsecond=0) + timedelta(minutes=offset)
                   for offset in range(22)
                   if (lead.minute+offset) % 60 in FREE_MINUTES
                   and lead.replace(second=0, microsecond=0)+timedelta(minutes=offset) >= lead)
    if planned <= now < planned + timedelta(minutes=10):
        targets.insert(0, "24h-before-kickoff")
    return [f"{season}:gw{event}:{slot}" for slot in targets if f"{season}:gw{event}:{slot}" not in seen]


def forecast_lookup(payload, now):
    """Validate the existing FPL VORTEX player/fixture model snapshot contract."""
    if not isinstance(payload, dict) or not payload.get("model_version"):
        raise ValueError("Verified fixture-level model version is required")
    if not timedelta(0) <= now - _utc(payload.get("generated_at")) <= timedelta(hours=30):
        raise ValueError("Fixture-level player projections are stale or future-dated")
    lookup = {}
    for item in payload.get("projections", []):
        player, fixture, gw = (item.get(k) for k in ("player_id", "fixture_id", "gw"))
        points = item.get("xpts")
        if (any(type(value) is not int or value <= 0 for value in (player, fixture, gw))
                or type(points) not in (int, float) or not 0 <= points <= 40
                or (player, fixture) in lookup):
            raise ValueError("Invalid or duplicate player-fixture projection")
        lookup[player, fixture] = (gw, points)
    if not lookup:
        raise ValueError("Verified fixture-level player projection coverage is empty")
    return lookup


def verified_eo(payload, gameweek, now):
    """EO uses ownership plus captaincy over a stated manager sample."""
    if (payload.get("gameweek") != gameweek or not payload.get("source")
            or not payload.get("sample_definition")
            or type(payload.get("sample_size")) is not int or payload["sample_size"] <= 0
            or not timedelta(0) <= now - _utc(payload.get("generated_at")) <= timedelta(hours=24)):
        raise ValueError("Effective ownership source, sample or timing is unverified")
    sample_size = payload["sample_size"]
    result = {}
    for row in payload.get("players", []):
        pid, owned, captained, tripled = (row.get(key) for key in ("player_id", "owned", "captained", "triple_captained"))
        if (any(type(value) is not int for value in (pid, owned, captained, tripled))
                or pid <= 0 or pid in result or not 0 <= tripled <= captained <= owned <= sample_size):
            raise ValueError("Invalid effective ownership counts")
        result[pid] = 100 * (owned + captained + tripled) / sample_size
    return result


def fixture_strip(team, events, fixtures, teams, archived):
    result = []
    for gw in events:
        games = []
        for f in fixtures:
            if f.get("event") != gw or team not in (f["team_h"], f["team_a"]):
                continue
            if f.get("finished") or str(f["id"]) in archived:
                raise ValueError("Upcoming player fixture is already completed")
            home = f["team_h"] == team
            opponent = teams[f["team_a"] if home else f["team_h"]]["short_name"]
            fdr = f.get("team_h_difficulty" if home else "team_a_difficulty")
            if type(fdr) is not int or not 1 <= fdr <= 5 or not f.get("kickoff_time"):
                raise ValueError("Official fixture difficulty or kickoff is missing")
            games.append((f["id"], opponent, "H" if home else "A", fdr, _utc(f["kickoff_time"])))
        result.append((gw, sorted(games, key=lambda game: (game[4], game[0]))))
    return result


def fixture_forecast(player_id, strip, forecasts):
    weekly = []
    for gw, games in strip:
        points = 0
        for fixture, *_ in games:
            projection = forecasts.get((player_id, fixture))
            if projection is None or projection[0] != gw:
                raise ValueError("Missing verified player forecast for an official fixture")
            points += projection[1]
        weekly.append(points)
    return weekly[0], sum(weekly)


def build_forecasts(snapshot, history, market_rows, now, archive_path=MATCH_HISTORY_PATH):
    """Estimate fixture xPts from official minutes/xG/xA and team scoring rates.

    Use live market goal rates where supplied. For later gameweeks, blend
    each club's scoring and conceding record at its fixture venue, shrunk
    towards the league average. Verified totals come from official results
    and the Step 2 fixture archive. xPts are model estimates, not FPL ep_next.
    """
    bootstrap = snapshot["bootstrap"]
    archive = _archive_matches(bootstrap, archive_path)
    teams = {team["id"]: team for team in bootstrap["teams"]}
    fixtures = snapshot["fixtures"]
    by_fixture = {fixture["id"]: fixture for fixture in fixtures}
    events = upcoming(snapshot)
    if not events:
        raise ValueError("No official gameweeks for the xPts model")
    current = events[0]
    finalized = {f["id"]: f for f in fixtures if f.get("finished") and f.get("event")
                 and f["event"] < current and f.get("kickoff_time")}
    results = {}
    for fid, f in finalized.items():
        scores = f["team_h_score"], f["team_a_score"]
        if any(type(score) is not int or score < 0 for score in scores):
            raise ValueError("Invalid official completed fixture score")
        saved = archive.get(str(fid))
        if saved and (saved["home_code"], saved["away_code"], saved["home_goals"], saved["away_goals"]) != (
                teams[f["team_h"]]["code"], teams[f["team_a"]]["code"], *scores):
            raise ValueError(f"Step 2 fixture archive disagrees with FPL fixture {fid}")
        results[fid] = scores
    if not results:
        raise ValueError("Official completed fixtures are required for future xPts")

    home_avg, away_avg = (math.fsum(goals) / len(results) for goals in zip(*results.values()))
    if min(home_avg, away_avg) <= 0:
        raise ValueError("Insufficient scoring evidence for the five-gameweek model")
    venues = {}
    for fid, (home_goals, away_goals) in results.items():
        fixture = finalized[fid]
        venues.setdefault((fixture["team_h"], "H"), []).append((home_goals, away_goals))
        venues.setdefault((fixture["team_a"], "A"), []).append((away_goals, home_goals))

    def rates(team, opponent, venue):
        other = "A" if venue == "H" else "H"
        average = home_avg if venue == "H" else away_avg
        concede_average = away_avg if venue == "H" else home_avg
        club = venues.get((team, venue), [])
        rival = venues.get((opponent, other), [])
        # Three league-average games regularize small venue samples.
        goals = (sum(x for x, _ in club) + sum(y for _, y in rival) + 3*average) / (len(club)+len(rival)+3)
        conceded = (sum(y for _, y in club) + sum(x for x, _ in rival) + 3*concede_average) / (len(club)+len(rival)+3)
        return goals, conceded

    market = {(row["team"]["id"], row["fixture"]): (row["goals"], -math.log(row["cs"]))
              for row in market_rows if row["opponent"] is not None and 0 < row["cs"] <= 1}
    strips = {team: fixture_strip(team, events, fixtures, teams, archive) for team in teams}
    projections = []
    for player in bootstrap["elements"]:
        pid, team, pos = player["id"], player["team"], player["element_type"]
        if pos not in (2, 3, 4) or player.get("status") != "a":
            continue
        matches = sorted((row for row in history.get(pid, []) if row.get("fixture") in finalized),
                         key=lambda row: _utc(finalized[row["fixture"]]["kickoff_time"]))[-5:]
        if len(matches) < 3 or any(row.get("element") != pid or type(row.get("minutes")) is not int
                                   or not 0 <= row["minutes"] <= 90 for row in matches):
            continue
        minutes = [row["minutes"] for row in matches]
        fraction = math.fsum(minutes) / (90*len(minutes))
        appearance = math.fsum(2 if minute >= 60 else bool(minute) for minute in minutes) / len(minutes)
        goal_points, clean_points = {2: (6, 4), 3: (5, 1), 4: (4, 0)}[pos]
        base = (goal_points*number(player["expected_goals_per_90"])
                + 3*number(player["expected_assists_per_90"])) * fraction
        for gw, games in strips[team]:
            for fid, _, venue, _, _ in games:
                if gw == current and (team, fid) not in market:
                    continue
                fixture = by_fixture[fid]
                opponent = fixture["team_a"] if venue == "H" else fixture["team_h"]
                goals, conceded = market.get((team, fid)) or rates(team, opponent, venue)
                baseline = home_avg if venue == "H" else away_avg
                clean = (sum(math.exp(-conceded*minute/90) for minute in minutes if minute >= 60)
                         / len(minutes))
                # Defender conceding deductions are assessed in pairs of goals.
                risk = sum(
                    (conceded*minute/90 - (1-math.exp(-2*conceded*minute/90))/2)/2
                    for minute in minutes
                ) / len(minutes) if pos == 2 else 0
                points = max(0, appearance + base*goals/baseline + clean_points*clean - risk)
                projections.append({"player_id": pid, "fixture_id": fid, "gw": gw, "xpts": round(points, 4)})
    return {"model_version": MODEL_VERSION, "generated_at": now.isoformat(), "projections": projections}


def recent_stats(history, fixtures, target_gw, finished_gameweeks):
    completed = []
    for row in history:
        fixture = fixtures.get(row.get("fixture"))
        if (not fixture or not fixture.get("finished") or row.get("round") != fixture.get("event")
                or row.get("round", target_gw) >= target_gw):
            continue
        if row.get("opponent_team") != fixture["team_a" if row.get("was_home") else "team_h"]:
            raise ValueError("Player history and fixture opponent disagree")
        if any(type(row.get(key)) is not int for key in ("minutes", "total_points", "starts")):
            raise ValueError("Incomplete match minutes, starts or points")
        completed.append(row)
    if len({row["fixture"] for row in completed}) != len(completed):
        raise ValueError("Duplicate player match history")
    appearances = sorted((row for row in completed if row["minutes"] > 0),
                         key=lambda row: (_utc(fixtures[row["fixture"]]["kickoff_time"]), row["fixture"]))[-3:]
    if (len(appearances) != 3 or any(row["starts"] != 1 or row["minutes"] < 70 for row in appearances)
            or sum(row["minutes"] for row in appearances) < 240):
        raise ValueError("Recent full-match starts are unverified")
    recent = [row for row in completed if row["round"] in finished_gameweeks]
    return sum(row["total_points"] for row in recent), sum(row["minutes"] for row in recent)


def _stat_fields(player):
    raw = ("total_points", "minutes", "expected_goals", "goals_scored", "clean_sheets",
           "transfers_in_event", "form", "expected_assists", "assists", "transfers_out_event")
    result = {key: number(player[key]) for key in raw if key != "total_points"}
    if type(player["total_points"]) is not int:
        raise ValueError("Official total points must be an integer")
    result["total_points"] = player["total_points"]
    return result


def select(snapshot, history, projections, verified_markets, now, archive_path=MATCH_HISTORY_PATH, eo=None):
    bootstrap = snapshot["bootstrap"]
    teams = {team["id"]: team for team in bootstrap["teams"]}
    players = bootstrap["elements"]
    fixtures = {fixture["id"]: fixture for fixture in snapshot["fixtures"]}
    games = upcoming(snapshot)
    if not games:
        raise ValueError("Official upcoming gameweek unavailable")
    gw = games[0]
    archive = _archive_matches(bootstrap, archive_path)
    forecast = forecast_lookup(projections, now)
    # EO input must be validated upstream against the publication's manager sample.
    eo = eo or {}
    finished = sorted(e["id"] for e in bootstrap["events"] if e["id"] < gw and e.get("finished"))[-3:]
    demand = sorted((p for p in players if p.get("status") == "a" and p.get("element_type") in (2, 3, 4)),
                    key=lambda p: (-number(p["transfers_in_event"]), p["id"]))[:25]
    high_demand = {p["id"] for p in demand if p["transfers_in_event"] > 0}
    high_eo = {pid for pid, ev in eo.items() if ev >= 30}
    strips = {team: fixture_strip(team, games, fixtures.values(), teams, archive) for team in teams}
    market = {(row["team"]["id"], row["fixture"]): row
              for row in verified_markets if row["opponent"] is not None}
    candidates = {"premium": [], "budget": [], "defensive": []}

    for p in players:
        pid, pos = p["id"], p.get("element_type")
        chance = p.get("chance_of_playing_next_round")
        if p.get("status") != "a" or pos not in (2, 3, 4) or (chance is not None and chance < 100):
            continue
        try:
            strip = strips[p["team"]]
            next_fixtures = strip[0][1]
            if not next_fixtures:
                continue
            next_markets = [market[p["team"], fixture] for fixture, *_ in next_fixtures]
            stats = _stat_fields(p)
            xpts1, xpts5 = fixture_forecast(pid, strip, forecast)
            last_points, last_minutes = recent_stats(history[pid], fixtures, gw, finished)
            ownership = number(p["selected_by_percent"])
            price = number(p["now_cost"]) / 10
            if not price or ownership > 100 or type(p["code"]) is not int or p["code"] <= 0:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        if last_minutes < 220:
            continue
        target = any(opponent in PRIORITY_OPPONENTS for _, opponent, *_ in next_fixtures)
        attack = sum(row["goals"] for row in next_markets)
        cs = sum(row["cs"] for row in next_markets)
        fdr = sum(fixture[3] for fixture in next_fixtures) / len(next_fixtures)
        threat = (stats["expected_goals"] + stats["expected_assists"]) * 90 / max(90, stats["minutes"])
        group = "defensive" if pos == 2 else ("premium" if p["now_cost"] >= PREMIUM_PRICE else "budget")
        market_value = cs if pos == 2 else attack / 4
        value = xpts1 / price if group == "budget" else 0
        score = (xpts1 + .15*xpts5 + .16*stats["form"] + .35*threat
                 + market_value + .25*value + .3*(5-fdr) + .8*target
                 + .45*(pid in high_demand) + .35*(pid in high_eo) + last_minutes/270)
        candidates[group].append({
            **stats, "id": pid, "code": p["code"], "team": teams[p["team"]], "name": p["web_name"],
            "price": price, "ownership": ownership, "eo": eo.get(pid), "xpts1": xpts1, "xpts5": xpts5,
            "last_points": last_points, "last_minutes": last_minutes, "strip": strip,
            "net": int(stats["transfers_in_event"]-stats["transfers_out_event"]),
            "rank": score, "reason": "priority fixture" if target else ("clean sheets" if pos == 2 else "form and fixtures"),
        })

    groups = ("premium", "premium", "budget", "budget", "defensive")
    slots = [sorted(candidates[group], key=lambda row: (-row["rank"], row["id"])) for group in groups]
    # Pin high-demand/EO candidates and fill remaining slots in quality order.
    # Trying both required tags together also handles separate category slots.
    required = [high_demand] + ([high_eo] if high_eo else [])
    best = None

    def fill(pins):
        nonlocal best
        chosen = [pins.get(i) for i in range(len(slots))]
        used = {row["id"] for row in pins.values()}
        for i, options in enumerate(slots):
            if chosen[i] is None:
                chosen[i] = next((row for row in options if row["id"] not in used), None)
                if chosen[i] is None:
                    return
                used.add(chosen[i]["id"])
        quality = math.fsum(row["rank"] for row in chosen)
        if best is None or quality > best[0]:
            best = quality, chosen

    def place(index, pins):
        if index == len(required):
            fill(pins)
            return
        if any(row["id"] in required[index] for row in pins.values()):
            place(index+1, pins)
            return
        used = {row["id"] for row in pins.values()}
        for i, options in enumerate(slots):
            if i not in pins:
                for row in options:
                    if row["id"] in required[index] and row["id"] not in used:
                        place(index+1, {**pins, i: row})

    place(0, {})
    if best is None:
        raise ValueError("No five distinct verified picks meet category, minutes and transfer/EO requirements")
    chosen = best[1]
    for start in (0, 2):
        chosen[start:start+2] = sorted(chosen[start:start+2], key=lambda row: (-row["rank"], row["id"]))
    return gw, [{**row, "category": title} for title, row in zip(CATEGORIES, chosen, strict=True)]


def fetch_history(player_id):
    try:
        response = requests.get(FPL_PLAYER_URL.format(player_id), timeout=(5, 15))
        response.raise_for_status()
        return response.json()["history"]
    except (requests.RequestException, KeyError, ValueError):
        raise ValueError(f"Official FPL history unavailable for player {player_id}") from None


def caption(gameweek, picks):
    footer = "\n#FPL #FPLVORTEX"
    for name_limit in (24, 14, 12, 10):
        lines = [f"GW{gameweek} FIVE FPL PICKS | xPts1"]
        for label, player in zip(("P", "P", "B", "B", "D"), picks, strict=True):
            opponent = player["strip"][0][1][0][1]
            name = player["name"]
            if len(name) > name_limit:
                name = name[:name_limit-1] + "…"
            demand = f"+{player['transfers_in_event']/1000:.0f}k" if player["transfers_in_event"] >= 1000 else f"+{player['transfers_in_event']:.0f}"
            eo_text = f" EO{player['eo']:.0f}%" if player["eo"] is not None and player["eo"] >= 30 else ""
            lines.append(f"{label} {name} £{player['price']:.1f} {player['xpts1']:.1f} "
                         f"{opponent} {player['last_minutes']}m {demand}{eo_text}")
        text = "\n".join(lines) + footer
        if len(text) <= 280:
            return text
    raise ValueError("Five-pick X caption exceeds 280 characters")


def main():
    import argparse
    from src.rendering.players_to_consider import player_asset, render

    parser = argparse.ArgumentParser(description="Render a read-only #69 Five FPL Picks draft")
    parser.add_argument("--projections", type=Path, help="Optional trusted fixture-level xPts snapshot JSON")
    parser.add_argument("--snapshot-output", type=Path, help="Write the validated fixture-level xPts snapshot")
    parser.add_argument("--eo", type=Path, help="Optional verified gameweek EO counts JSON")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.unlink(missing_ok=True)
    projections = json.loads(args.projections.read_text(encoding="utf-8")) if args.projections else None
    lookup = forecast_lookup(projections, datetime.now(timezone.utc)) if projections else None
    snapshot = fetch_analysis_snapshot()
    desired = snapshot["next_gameweek"]
    _archive_matches(snapshot["bootstrap"], MATCH_HISTORY_PATH)
    live_quotes = fetch_market_odds()
    # The board always follows the official upcoming gameweek.
    upcoming_snapshot = {**snapshot, "bootstrap": {**snapshot["bootstrap"],
                         "events": [{**e, "is_current": False} for e in snapshot["bootstrap"]["events"]]}}
    gw, market, stamp = market_rows(upcoming_snapshot, live_quotes, datetime.now(timezone.utc))
    if gw != desired:
        raise ValueError("Player forecast and verified market gameweeks disagree")
    player_ids = {pid for (pid, _), (event, _) in lookup.items() if event == desired} if lookup else None
    eligible = [p["id"] for p in snapshot["bootstrap"]["elements"]
                if (player_ids is None or p["id"] in player_ids)
                and p.get("status") == "a" and p.get("element_type") in (2, 3, 4)
                and p.get("minutes", 0) >= 240 and p.get("chance_of_playing_next_round") in (None, 100)]
    with ThreadPoolExecutor(max_workers=8) as executor:
        jobs = {pid: executor.submit(fetch_history, pid) for pid in eligible}
        evidence = {}
        for pid, job in jobs.items():
            try:
                evidence[pid] = job.result()
            except ValueError:
                continue
    checked = datetime.now(timezone.utc)
    if checked - stamp > timedelta(minutes=30):
        raise ValueError("Market odds expired while checking player history")
    if projections is None:
        projections = build_forecasts(snapshot, evidence, market, checked)
    eo = verified_eo(json.loads(args.eo.read_text(encoding="utf-8")), gw, checked) if args.eo else {}
    _, picks = select(snapshot, evidence, projections, market, checked, eo=eo)
    text = caption(gw, picks)
    render(picks, gw, args.output, portrait_loader=lambda code: player_asset(code, official=True))
    if args.snapshot_output:
        args.snapshot_output.parent.mkdir(parents=True, exist_ok=True)
        args.snapshot_output.write_text(json.dumps(projections, indent=2) + "\n", encoding="utf-8")
    print(f"Verified market odds as of {stamp.isoformat()} • EO {'verified' if eo else 'unavailable'}")
    print(text)


if __name__ == "__main__":
    main()
