"""Create a daily two-player Radar from settled official FPL gameweeks."""
import argparse
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from PIL import Image

from src.fpl_feed import fetch_analysis_snapshot
from src.six_differentials import SOURCE_REV

KIND = "radar"


def recent_players(state, day):
    """Rotate away from players used in the preceding six Eastern dates."""
    used = set()
    for offset in range(1, 7):
        prior = day - timedelta(days=offset)
        receipt = state["done"].get(f"{KIND}:{prior.isoformat()}", {})
        if isinstance(receipt, dict) and receipt.get("status") == "generated":
            used.update(receipt.get("player_ids", ()))
    return used


def generate(raw, gameweek, directory, *, exclude=()):
    from vortex.autonomous_content import Evidence
    from vortex.autonomous_schedule import Slot
    from vortex.fpl import FplSnapshot
    from vortex.radar_comparison import METRICS, build_radar
    from src.rendering.radar import render_radar

    now = datetime.now(timezone.utc)
    fetched = datetime.fromisoformat(raw["fetched_at"])
    if not timedelta(0) <= now - fetched <= timedelta(minutes=10):
        raise ValueError("Official FPL snapshot is stale")
    bootstrap = raw["bootstrap"]
    fixtures = raw["fixtures"]
    settled = {
        event["id"] for event in bootstrap["events"]
        if event.get("finished") is True and event.get("data_checked") is True
        and (matches := [match for match in fixtures if match["event"] == event["id"]])
        and all(match.get("finished") is True for match in matches)
    }
    if len(settled) < 5:
        raise ValueError("Five officially settled gameweeks are required")
    events = [dict(event, finished=event["id"] in settled) for event in bootstrap["events"]]
    snapshot = FplSnapshot(bootstrap["elements"], {t["id"]: t for t in bootstrap["teams"]},
                           events, fixtures, fetched)
    if snapshot.gameweek() != gameweek or raw["next_gameweek"] != gameweek:
        raise ValueError("Official upcoming gameweek mismatch")

    # The source ranks same-position players with comparable prices and verified
    # histories. Filter prior editions before ranking so each day's pair is new.
    rotation = replace(snapshot, players=[player for player in snapshot.players if player["id"] not in exclude])
    evidence = Evidence(rotation, now)
    slot = Slot("task1", "player-radar-comparison", 11, 30, series_gw=max(settled))
    report = build_radar(slot, rotation, now, evidence)
    ids = [player["id"] for player in report.players]
    if len(ids) != 2 or len(set(ids)) != 2 or set(ids).intersection(exclude):
        raise ValueError("Player Radar needs a fresh pair of distinct players")
    rounds = sorted(settled)[-5:]
    if report.extra["rounds"] != rounds or report.extra["metrics"] != [label for label, _ in METRICS]:
        raise ValueError("Player Radar history is incomplete")
    fixture_rows = report.extra["fixtures"]
    expected_weeks = set(range(gameweek, min(gameweek + 5, max(event["id"] for event in events) + 1)))
    if len(fixture_rows) != 2 or any(
        {row["gw"] for row in rows} != expected_weeks
        or any(not row["blank"] and (not row["opponent"] or row["fdr"] not in range(1, 6)) for row in rows)
        for rows in fixture_rows
    ):
        raise ValueError("Player Radar fixtures or official difficulty ratings are incomplete")
    if len(report.caption) > 275:
        raise ValueError("Player Radar exceeds the caption length limit")

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / "player-radar.png"
    pending = output.with_suffix(".tmp.png")
    try:
        render_radar(report, snapshot, pending, evidence.session)
        with Image.open(pending) as graphic:
            if graphic.size != (1920, 1080):
                raise ValueError("Invalid Player Radar dimensions")
            graphic.verify()
        checked = datetime.now(timezone.utc)
        if checked - fetched > timedelta(minutes=10) or snapshot.gameweek() != gameweek:
            raise ValueError("FPL data expired during Radar generation")
        pending.replace(output)
    finally:
        pending.unlink(missing_ok=True)
    (directory / "caption.txt").write_text(report.caption + "\n", encoding="utf-8")
    (directory / "source.json").write_text(json.dumps({
        "source_revision": SOURCE_REV, "gameweek": gameweek, "settled_gameweeks": rounds,
        "player_ids": ids, "fetched_at": fetched.isoformat(), "generated_at": checked.isoformat(),
        "media_policy": "official_current_club_kit_or_crest",
        "mode": "draft_only", "x_posts": 0, "telegram_posts": 0,
    }, indent=2) + "\n", encoding="utf-8")
    print(report.caption)
    return ids


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    incoming = fetch_analysis_snapshot()
    generate(incoming, incoming["next_gameweek"], args.output_dir)
