"""Draft a personalized review from finalized official FPL entry and fixture data."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path

import requests

from src.fpl_feed import fetch_analysis_snapshot, finalized_gameweek

FPL_API = "https://fantasy.premierleague.com/api/"


def _get(path):
    response = requests.get(FPL_API + path, timeout=(5, 15),
                            headers={"User-Agent": "FPLVortexBot/2.0", "Accept": "application/json"})
    response.raise_for_status()
    return response.json()


def _only_event(rows, gameweek, key):
    matches = [row for row in rows if row.get(key) == gameweek]
    if len(matches) != 1:
        raise ValueError(f"One official gameweek record required for GW{gameweek}")
    return matches[0]


def build(snapshot, gameweek, entry_id, *, fetch=_get):
    if type(entry_id) is not int or entry_id <= 0:
        raise ValueError("A valid FPL manager ID is needed")
    bootstrap = snapshot["bootstrap"]
    event = _only_event(bootstrap["events"], gameweek, "id")
    matches = [fixture for fixture in snapshot["fixtures"] if fixture["event"] == gameweek]
    if not finalized_gameweek(event, matches):
        raise ValueError("Official fixtures and gameweek results must be finalized")

    paths = (f"entry/{entry_id}/", f"entry/{entry_id}/history/",
             f"entry/{entry_id}/event/{gameweek}/picks/", f"event/{gameweek}/live/")
    with ThreadPoolExecutor(max_workers=4) as workers:
        profile, history, selection, live = workers.map(fetch, paths)
    if profile.get("id") != entry_id or not isinstance(profile.get("name"), str) or not profile["name"].strip():
        raise ValueError("Official FPL entry identity mismatch")
    result = _only_event(history["current"], gameweek, "event")
    selected_result = selection["entry_history"]
    if selected_result.get("event") != gameweek:
        raise ValueError("Official FPL lineup is for a different gameweek")
    fields = ("points", "rank", "overall_rank", "total_points", "event_transfers_cost", "points_on_bench")
    if any(type(result.get(field)) is not int or result[field] != selected_result.get(field)
           for field in fields) or min(result["rank"], result["overall_rank"]) <= 0:
        raise ValueError("Official FPL entry result and lineup disagree")
    average = event["average_entry_score"]
    if type(average) is not int or average < 0:
        raise ValueError("The official gameweek average is missing")
    prior = max((row for row in history["current"] if row["event"] < gameweek and row.get("overall_rank")),
                key=lambda row: row["event"], default=None)

    picks = sorted(selection["picks"], key=lambda row: row["position"])
    if [row["position"] for row in picks] != list(range(1, 16)) or len({row["element"] for row in picks}) != 15:
        raise ValueError("The official submitted squad must contain 15 distinct players")
    players = {player["id"]: player for player in bootstrap["elements"]}
    clubs = {club["id"]: club for club in bootstrap["teams"]}
    stats = {player["id"]: player["stats"] for player in live["elements"]}
    if len(stats) != len(live["elements"]):
        raise ValueError("Official player statistics contain duplicate identities")
    squad = []
    for pick in picks:
        pid, count = pick["element"], pick["multiplier"]
        player = players[pid]
        points = stats[pid]["total_points"]
        if (type(count) is not int or count not in (0, 1, 2, 3) or type(points) is not int
                or not player.get("web_name")):
            raise ValueError("Official lineup points or multiplier is invalid")
        label = "CAPTAIN" if count > 1 else "BENCH" if count == 0 else "COUNTED"
        squad.append({"name": player["web_name"], "code": player["code"], "club": clubs[player["team"]],
                      "points": points, "contribution": points * count, "label": label})
    total = sum(player["contribution"] for player in squad)
    if result["points"] not in (total, total - result["event_transfers_cost"]):
        raise ValueError("Official squad points do not reconcile with the entry result")
    return {"entry_id": entry_id, "team": profile["name"], "gameweek": gameweek, "result": result,
            "rank_gain": prior["overall_rank"] - result["overall_rank"] if prior else None,
            "average": average, "squad": squad, "chip": selection.get("active_chip")}


def caption(review):
    result = review["result"]
    line = f"{result['points']} pts • GW average {review['average']} • Overall rank {result['overall_rank']:,}"
    return (f"GW{review['gameweek']} MY GAMEWEEK REVIEW\n{line}\n"
            f"GW rank {result['rank']:,} • Official FPL results\n#FPL #GW{review['gameweek']} #FPLVORTEX")


def generate(snapshot, gameweek, entry_id, directory):
    from src.rendering.gameweek_review import render

    fetched = datetime.fromisoformat(snapshot["fetched_at"])
    if not timedelta(0) <= datetime.now(timezone.utc) - fetched <= timedelta(minutes=10):
        raise ValueError("Official FPL snapshot is stale")
    review = build(snapshot, gameweek, entry_id)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    graphic = directory / "gameweek-review.png"
    render(review, graphic)
    checked = datetime.now(timezone.utc)
    if checked - fetched > timedelta(minutes=10):
        graphic.unlink(missing_ok=True)
        raise ValueError("Official FPL snapshot expired during review generation")
    text = caption(review)
    (directory / "caption.txt").write_text(text + "\n", encoding="utf-8")
    (directory / "source.json").write_text(json.dumps({
        "entry_id": entry_id, "gameweek": gameweek, "fetched_at": fetched.isoformat(),
        "generated_at": checked.isoformat(), "mode": "draft_only", "x_posts": 0,
    }, indent=2) + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manager-id", type=int, default=os.getenv("FPL_MANAGER_ID"), required="FPL_MANAGER_ID" not in os.environ)
    parser.add_argument("--gameweek", type=int)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    fresh = fetch_analysis_snapshot()
    gameweek = args.gameweek
    if gameweek is None:
        gameweek = max(
            event["id"] for event in fresh["bootstrap"]["events"]
            if finalized_gameweek(event, [match for match in fresh["fixtures"] if match["event"] == event["id"]])
        )
    generate(fresh, gameweek, args.manager_id, args.output_dir)
