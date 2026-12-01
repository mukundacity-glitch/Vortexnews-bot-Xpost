"""Step 4 combined availability draft from official FPL fixtures and player history."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import math

from PIL import Image
import requests

from src.fpl_feed import fetch_analysis_snapshot
from src.market_odds import _utc

FPL_HISTORY = "https://fantasy.premierleague.com/api/element-summary/{}/"
OFFICIAL_MEDIA = "https://resources.premierleague.com/"
POSITIONS = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}
STATUS = {"i": "Injured", "s": "Suspended", "d": "Doubt"}
LIMITS = {"i": 4, "s": 2, "d": 3, "likely": 6}


def _request_json(url):
    response = requests.get(url, timeout=(5, 12), headers={"User-Agent": "FPLVortexBot/2.0"})
    response.raise_for_status()
    return response.json()


def official_history(player_id):
    return _request_json(FPL_HISTORY.format(player_id))["history"]


def official_portrait(code):
    if type(code) is not int or code <= 0:
        raise ValueError("Invalid official player photo code")
    for path in (f"premierleague25/photos/players/110x140/{code}.png",
                 f"premierleague25/photos/players/250x250/{code}.png",
                 f"premierleague/photos/players/250x250/p{code}.png"):
        try:
            response = requests.get(OFFICIAL_MEDIA + path, timeout=(5, 12))
            response.raise_for_status()
            if len(response.content) > 2_000_000:
                continue
            with Image.open(BytesIO(response.content)) as image:
                if image.format != "PNG" or min(image.size) < 70 or max(image.size) > 600:
                    continue
                portrait = image.convert("RGBA")
                if portrait.getbbox():
                    return portrait
        except (requests.RequestException, OSError):
            continue
    raise ValueError(f"Official portrait missing for player code {code}")


def _remaining_fixtures(snapshot, now):
    result = {}
    gw = snapshot["next_gameweek"]
    clubs = {team["id"]: team for team in snapshot["bootstrap"]["teams"]}
    ordered = sorted((f for f in snapshot["fixtures"] if f.get("kickoff_time")
                      and f.get("event") and f["event"] >= gw and not f.get("started")
                      and not f.get("finished") and _utc(f["kickoff_time"]) > now),
                     key=lambda f: (_utc(f["kickoff_time"]), f["id"]))
    for fixture in ordered:
        for side, opponent, venue in (("h", "a", "H"), ("a", "h", "A")):
            fdr = fixture.get(f"team_{side}_difficulty")
            if type(fdr) is not int or not 1 <= fdr <= 5:
                continue
            team_id = fixture[f"team_{side}"]
            result.setdefault(team_id, []).append(
                (fixture["event"], clubs[fixture[f"team_{opponent}"]]["short_name"], venue, fdr))
    return result


def _history_minutes(player, club_fixtures, rows):
    if len(club_fixtures) != 3:
        return None
    by_id = {}
    for row in rows:
        fixture = row.get("fixture")
        if fixture in by_id:
            return None
        by_id[fixture] = row
    minutes = []
    for fixture in club_fixtures:
        row = by_id.get(fixture["id"], {})
        home = fixture["team_h"] == player["team"]
        if (row.get("element") != player["id"] or row.get("round") != fixture["event"]
                or row.get("was_home") is not home
                or row.get("opponent_team") != fixture["team_a" if home else "team_h"]
                or row.get("starts") != 1 or type(row.get("minutes")) is not int
                or not 75 <= row["minutes"] <= 90):
            return None
        minutes.append(row["minutes"])
    return sum(minutes) if sum(minutes) >= 240 else None


def build_roundup(snapshot, now, *, history_loader=official_history, portrait_loader=official_portrait):
    """Rank recent flags and verified likely starters by official FPL ownership."""
    bootstrap = snapshot["bootstrap"]
    clubs = {team["id"]: team for team in bootstrap["teams"]}
    gw = snapshot["next_gameweek"]
    events = sorted((event for event in bootstrap["events"] if event["id"] < gw), key=lambda row: row["id"])
    if not events:
        raise ValueError("No preceding official FPL gameweeks")
    cutoff = _utc(events[max(0, len(events)-2)]["deadline_time"])
    upcoming = _remaining_fixtures(snapshot, now)
    clubs_recent = {}
    completed = sorted((f for f in snapshot["fixtures"] if f.get("finished")
                        and f.get("event") and f["event"] < gw and f.get("kickoff_time")),
                       key=lambda f: (_utc(f["kickoff_time"]), f["id"]), reverse=True)
    for fixture in completed:
        for club in (fixture["team_h"], fixture["team_a"]):
            clubs_recent.setdefault(club, []).append(fixture)
    candidates = {key: [] for key in LIMITS}
    for player in bootstrap["elements"]:
        club, status = player["team"], player.get("status")
        fixtures = upcoming.get(club, [])
        if not fixtures or fixtures[0][0] != gw:
            continue
        if player.get("element_type") not in POSITIONS or type(player.get("code")) is not int or player["code"] <= 0:
            continue
        try:
            ownership = float(player["selected_by_percent"])
        except (KeyError, TypeError, ValueError):
            continue
        if not math.isfinite(ownership) or not 0 <= ownership <= 100:
            continue
        row = {"player": player, "team": clubs[club], "ownership": ownership, "fixtures": fixtures[:3]}
        if status in STATUS:
            news = " ".join((player.get("news") or "").split())
            try:
                updated = _utc(player.get("news_added"))
            except (TypeError, ValueError):
                continue
            if news and cutoff <= updated <= now:
                candidates[status].append({**row, "news": news, "updated": updated})
        elif (status == "a" and player.get("chance_of_playing_next_round") in (None, 100)
              and not player.get("news") and player.get("minutes", 0) >= 240):
            candidates["likely"].append(row)
    for rows in candidates.values():
        rows.sort(key=lambda r: (-r["ownership"], r["player"]["id"]))

    def qualify(row, status):
        player = row["player"]
        try:
            if status == "likely":
                minutes = _history_minutes(player, clubs_recent.get(player["team"], [])[:3],
                                           history_loader(player["id"]))
                if minutes is None:
                    return None
                row = {**row, "recent_minutes": minutes}
            return {**row, "portrait": portrait_loader(player["code"])}
        except (requests.RequestException, ValueError, KeyError):
            return None

    result = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for status, limit in LIMITS.items():
            selected = []
            for start in range(0, len(candidates[status]), 8):
                batch = candidates[status][start:start+8]
                selected.extend(row for row in pool.map(lambda row: qualify(row, status), batch)
                                if row is not None)
                if len(selected) >= limit:
                    break
            if candidates[status] and not selected and status != "likely":
                raise ValueError(f"No official portraits available for {STATUS[status].lower()} players")
            result[status] = selected[:limit]
    if not any(result.values()):
        raise ValueError("No verified availability rows")
    return {"gameweek": gw, "observed_at": now, "rows": result}


def candidate_slot(snapshot, seen, now):
    """Find a free tick after the previous GW is officially complete."""
    utc_now = now.astimezone(timezone.utc)
    if utc_now.minute not in (10, 30, 50):
        return None
    event = snapshot["next_gameweek"]
    events = snapshot["bootstrap"]["events"]
    previous = next((e for e in events if e["id"] == event-1), None)
    next_event = next((e for e in events if e["id"] == event), None)
    if not previous or previous.get("finished") is not True or not next_event:
        return None
    matches = [f for f in snapshot["fixtures"] if f.get("event") == event-1]
    if not matches or any(f.get("finished") is not True for f in matches):
        return None
    kickoffs = [_utc(f["kickoff_time"]) for f in snapshot["fixtures"]
                if f.get("event") == event and f.get("kickoff_time") and not f.get("finished")]
    if not kickoffs or now >= min(_utc(next_event["deadline_time"]), min(kickoffs)):
        return None
    season = min(e["deadline_time"] for e in events)[:10]
    key = f"availability:{season}:gw{event}:after-gameweek"
    return key if key not in seen else None


def caption(report):
    parts = [f"GW{report['gameweek']} | Injury & Availability"]
    for key, label in (("i", "Injured"), ("s", "Suspended"), ("d", "Doubts"), ("likely", "Likely starters")):
        rows = report["rows"][key][:2]
        if rows:
            parts.append(f"{label}: " + ", ".join(row["player"]["web_name"] for row in rows))
    suffix = "Official FPL data • #FPL #FPLVortex"
    while len("\n".join(parts + [suffix])) > 280 and len(parts) > 1:
        parts.pop()
    return "\n".join(parts + [suffix])


def audit_text(report):
    """Retain full official news and all selected data outside the compact graphic."""
    lines = [f"GW{report['gameweek']} | {report['observed_at'].isoformat()}"]
    for key, rows in report["rows"].items():
        lines.append(f"\n{STATUS.get(key, 'Likely starters')} ({len(rows)} selected)")
        for row in rows:
            p = row["player"]
            fixtures = ", ".join(f"GW{gw} {club} ({venue}) FDR {fdr}"
                                 for gw, club, venue, fdr in row["fixtures"])
            chance = p.get("chance_of_playing_next_round")
            detail = (f"{row['recent_minutes']} minutes from three starts; not confirmed"
                      if key == "likely" else f"{row['news']} | FPL chance: {chance if chance is not None else 'not stated'}")
            lines.append(f"{p['web_name']} | {row['team']['short_name']} | "
                         f"{POSITIONS[p['element_type']]} | £{p['now_cost']/10:.1f}m | {detail} | {fixtures}")
    return "\n".join(lines) + "\n"


def main():
    import argparse
    from src.rendering.availability_roundup import render

    parser = argparse.ArgumentParser(description="Render the Step 4 official FPL roundup without publishing")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.unlink(missing_ok=True)
    audit = args.output.with_suffix(".audit.txt")
    audit.unlink(missing_ok=True)
    snapshot = fetch_analysis_snapshot()
    report = build_roundup(snapshot, datetime.now(timezone.utc))
    render(report, args.output)
    audit.write_text(audit_text(report), encoding="utf-8")
    print(caption(report))
    print(f"Graphic: {args.output}")


if __name__ == "__main__":
    main()
