"""Export the WC-FH Wildcard roadmap as an FPL VORTEX static draft."""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from PIL import Image

from src.fpl_feed import fetch_analysis_snapshot
from src.market_odds import _utc
from src.rendering.brand import MASTER_ARTWORK

SOURCE_REVISION = "ecb350834cabb593ef134288659590aec6837160"


def generate(snapshot, gameweek, directory):
    from wc_fh.broadcast import graphic, scene_copy
    from wc_fh.controls import request_controls
    from wc_fh.model import MODEL, build_pool, make_catalog, make_plan

    fetched = _utc(snapshot["fetched_at"])
    now = datetime.now(timezone.utc)
    if not timedelta(0) <= now - fetched <= timedelta(minutes=10) or snapshot["next_gameweek"] != gameweek:
        raise ValueError("Fresh official FPL data for the requested gameweek is required")
    bootstrap = snapshot["bootstrap"]
    official = next(event for event in bootstrap["events"] if event["id"] == gameweek)
    deadline = _utc(official["deadline_time"])
    if now >= deadline:
        raise ValueError("The Wildcard planning deadline has passed")
    data = {**bootstrap, "next_gameweek": gameweek, "fixtures": snapshot["fixtures"],
            "deadline": official["deadline_time"]}
    weeks, candidates = build_pool(data)
    catalog = make_catalog(data, weeks, candidates)
    plan = make_plan(catalog, request_controls({"WC_FH_CHIP": "Wildcard"}), weeks, candidates)
    expected = list(range(gameweek, min(gameweek + 6, max(e["id"] for e in bootstrap["events"]) + 1)))
    if weeks != expected or plan["weeks"] != weeks or [row["gameweek"] for row in plan["lineups"]] != weeks:
        raise ValueError("Wildcard forecast does not cover the official planning horizon")
    scene_index, roadmap = next((index, scene) for index, scene in enumerate(scene_copy(plan))
                                if scene["kind"] == "roadmap")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / "wildcard-fixture-intelligence.png"
    temporary = output.with_suffix(".tmp.png")
    try:
        graphic(MASTER_ARTWORK, temporary, plan, roadmap, scene_index)
        with Image.open(temporary) as board:
            if board.format != "PNG" or board.size != (3840, 2160):
                raise ValueError("WC-FH roadmap must be a 4K PNG")
            board.verify()
        checked = datetime.now(timezone.utc)
        if checked >= deadline or checked - fetched > timedelta(minutes=10):
            raise ValueError("Official FPL data expired during Wildcard generation")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)

    title = f"GW{gameweek} WILDCARD FIXTURE INTELLIGENCE"
    line = f"GW{weeks[0]}–{weeks[-1]} • £{plan['cost']/10:.1f}m benchmark squad"
    text = (f"{title}\n{line}\nOfficial FPL next-GW forecast. Later rounds use fixture-adjusted estimates.\n"
            f"#FPL #GW{gameweek} #FPLVORTEX")
    (directory / "caption.txt").write_text(text + "\n", encoding="utf-8")
    (directory / "source.json").write_text(json.dumps({
        "source_revision": SOURCE_REVISION, "model": MODEL, "weeks": weeks,
        "fetched_at": fetched.isoformat(), "generated_at": checked.isoformat(),
        "lineups": [{"gameweek": row["gameweek"], "captain_id": row["captain_id"],
                     "estimated_points": row["captain_adjusted_xpts"]} for row in plan["lineups"]],
        "mode": "draft_only", "x_posts": 0, "youtube_uploads": 0,
    }, indent=2) + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gameweek", type=int)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    fresh = fetch_analysis_snapshot()
    generate(fresh, args.gameweek or fresh["next_gameweek"], args.output_dir)
