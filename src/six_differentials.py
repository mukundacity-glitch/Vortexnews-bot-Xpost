"""Wednesday Six Differentials draft; reuse the pinned Telegram generator."""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from src.fpl_feed import fetch_analysis_snapshot
from src.rendering.six_differentials import render

SOURCE_REV = "f5a3223b5326c5af9e98c1846169c8b61fea2e52"
ET = ZoneInfo("America/New_York")


def caption(report, snapshot, now):
    names = " / ".join(snapshot.name(p) for p in report.players)
    lead = report.players[0]
    detail = report.extra["details"][str(lead["id"])]
    text = (f"GW{report.gw} • SIX DIFFERENTIALS · {now.astimezone(ET):%d %b %Y}\n"
            f"{names}\n"
            f"Top FPL forecast: {snapshot.name(lead)} {detail['fpl_ep_next']:.2f} pts.\n"
            "Under 10% owned. Official FPL forecasts; not guarantees.\n"
            f"#FPL #GW{report.gw} #FPLVORTEX #FPLDifferentials")
    if len(text) > 280:
        raise ValueError("Six-player caption exceeds the standard X length")
    return text


def generate(raw, gameweek, directory):
    from vortex.autonomous_content import Evidence
    from vortex.autonomous_schedule import Slot
    from vortex.fpl import FplSnapshot
    from vortex.low_owned_six import build_low_owned
    from vortex.publication_rules import required_footer_handles

    now = datetime.now(timezone.utc)
    fetched = datetime.fromisoformat(raw["fetched_at"])
    if not timedelta(0) <= now - fetched <= timedelta(minutes=10):
        raise ValueError("Official FPL snapshot stale or future-dated")
    bootstrap = raw["bootstrap"]
    snapshot = FplSnapshot(bootstrap["elements"], {t["id"]: t for t in bootstrap["teams"]},
                           bootstrap["events"], raw["fixtures"], fetched)
    if snapshot.gameweek() != gameweek or raw["next_gameweek"] != gameweek:
        raise ValueError("Official upcoming gameweek mismatch")
    evidence = Evidence(snapshot, now)
    slot = Slot("task2", "afternoon-rotation", 14, 45, weekday=2)
    report = build_low_owned(slot, snapshot, now, evidence)
    if len(report.players) != 6 or len({p["id"] for p in report.players}) != 6:
        raise ValueError("Six distinct verified differential candidates required")
    for p in report.players:
        row = report.extra["details"][str(p["id"])]
        if row["appearances"] != 3 or row["l3_points"] is None or row["l3_minutes"] is None:
            raise ValueError("Incomplete recent official player evidence")
        fields = {1: ("saves", "clean_sheets"), 2: ("clean_sheets", "defensive_contribution"),
                  3: ("expected_goals", "expected_assists"), 4: ("expected_goals", "expected_assists")}
        if (any(p.get(k) in (None, "", "N/A") for k in fields[p["element_type"]])
                or (p["element_type"] in (3, 4) and p["minutes"] <= 0)):
            raise ValueError("Incomplete role-specific official statistics")
        if any(f[0] == "TBD" or f[3] is None for f in row["fixtures"]):
            raise ValueError("Unverified official opponent")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / "six-differentials.png"
    text = caption(report, snapshot, now)
    render(report, snapshot, output, required_footer_handles())
    checked = datetime.now(timezone.utc)
    if checked - fetched > timedelta(minutes=10) or snapshot.gameweek() != gameweek:
        output.unlink(missing_ok=True)
        raise ValueError("Official data expired during rendering")
    (directory / "caption.txt").write_text(text + "\n", encoding="utf-8")
    (directory / "source.json").write_text(json.dumps({
        "source_revision": SOURCE_REV, "gameweek": gameweek, "fetched_at": fetched.isoformat(),
        "generated_at": checked.isoformat(), "player_ids": [p["id"] for p in report.players],
        "mode": "draft_only", "x_posts": 0, "telegram_posts": 0
    }, indent=2) + "\n", encoding="utf-8")
    print(text)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    data = fetch_analysis_snapshot()
    generate(data, data["next_gameweek"], args.output_dir)
