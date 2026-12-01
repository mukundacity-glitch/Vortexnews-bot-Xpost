"""FPL-only press conference availability draft."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageOps

from .brand import CYAN, DEEP_PURPLE, GOLD, MINT, MUTED, WHITE, MASTER_ARTWORK
from .layout import alpha_panel, fit_wrapped_text, font, truncate

SIZE = (1920, 1080)
PANELS = ((24, 164, 948, 968), (972, 164, 1896, 968))
ROWS_PER_COLUMN = 6
STATUS = {"i": "Injured", "d": "Doubt", "s": "Suspended"}
ARTWORK = MASTER_ARTWORK.with_name("file_000000000bac81f99f529f38efcd282a.png")
EASTERN = ZoneInfo("America/New_York")


def _timestamp(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return result if result.tzinfo is not None else None


def press_updates(bootstrap, fixtures, event, now, history_path):
    archive = json.loads(Path(history_path).read_text(encoding="utf-8"))
    seasons = archive.get("official_fpl_seasons")
    if archive.get("schema_version") != 1 or not isinstance(seasons, dict):
        raise ValueError("Invalid independent FPL match archive")
    first = next((e for e in bootstrap["events"] if e.get("id") == 1), {})
    first_deadline = _timestamp(first.get("deadline_time"))
    if first_deadline is None:
        raise ValueError("Missing official season deadline")
    year = first_deadline.year if first_deadline.month >= 7 else first_deadline.year - 1
    season = f"{year}-{(year + 1) % 100:02d}"
    archived_matches = seasons.get(season, {}).get("matches", {})
    if not isinstance(archived_matches, dict):
        raise ValueError("Invalid current-season match archive")

    teams = {t["id"]: t for t in bootstrap["teams"]}
    opponents = {}
    for match in fixtures:
        if (str(match.get("event")) != event["event_id"] or match.get("started") is True
                or match.get("finished") is True or str(match.get("id")) in archived_matches):
            continue
        kickoff = _timestamp(match.get("kickoff_time"))
        if kickoff is None or kickoff <= now:
            continue
        home, away = teams[match["team_h"]], teams[match["team_a"]]
        for club, other, venue in ((home, away, "H"), (away, home, "A")):
            opponents.setdefault(club["id"], []).append(f"{other['short_name']} ({venue})")
    if not opponents:
        raise ValueError(f"No upcoming official fixtures for GW{event['event_id']}")

    rows = []
    for player in bootstrap["elements"]:
        status = player.get("status")
        updated = _timestamp(player.get("news_added"))
        news = " ".join(str(player.get("news") or "").split())
        team = player.get("team")
        if (status not in STATUS or team not in opponents or not player.get("web_name")
                or not news or updated is None or updated > now):
            continue
        chance = player.get("chance_of_playing_next_round")
        rows.append({
            "name": player["web_name"], "club": teams[team]["name"],
            "opponents": ", ".join(opponents[team]), "status": status,
            "chance": chance if type(chance) is int and 0 <= chance <= 100 else None,
            "news": news, "updated": updated, "id": player["id"],
        })
    rows.sort(key=lambda row: (row["updated"], -row["id"]), reverse=True)
    return (
        [row for row in rows if row["status"] != "d"][:ROWS_PER_COLUMN],
        [row for row in rows if row["status"] == "d"][:ROWS_PER_COLUMN],
    )


def render_press_preview(event, columns, observed_at, destination):
    with Image.open(ARTWORK) as artwork:
        image = ImageOps.fit(artwork.convert("RGB"), SIZE, Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(image)
    draw.text((742, 18), "PRESS CONFERENCE", font=font(61, "condensed"), fill=WHITE,
              stroke_width=2, stroke_fill=DEEP_PURPLE)
    draw.text((744, 88), f"GW{event['event_id']}  •  OFFICIAL FPL TEAM NEWS",
              font=font(34, "condensed"), fill=MINT)
    draw.text((744, 126), observed_at.astimezone(EASTERN).strftime("FPL data checked %d %b, %I:%M %p ET"),
              font=font(24, "regular"), fill=WHITE)

    headings = ("INJURIES, RETURNS & SUSPENSIONS", "FITNESS DOUBTS")
    for box, rows, heading, accent in zip(PANELS, columns, headings, (GOLD, CYAN), strict=True):
        x, y, right, _ = box
        alpha_panel(image, box, fill=(12, 4, 28, 238), outline=(*accent, 255),
                    width=3, radius=22, glow=True)
        draw.text((x + 26, y + 15), heading, font=font(43, "condensed"), fill=accent)
        draw.line((x + 24, y + 67, right - 24, y + 67), fill=accent, width=2)
        if not rows:
            draw.text((x + 26, y + 93), "No flagged updates in the FPL feed.",
                      font=font(29, "regular"), fill=WHITE)
        for index, row in enumerate(rows):
            top = y + 80 + index * 119
            draw.rounded_rectangle((x + 15, top, right - 15, top + 109), radius=13,
                                   fill=(21, 10, 43), outline=(103, 52, 147), width=2)
            label = STATUS[row["status"]]
            if row["status"] == "d" and row["chance"] is not None:
                label += f"  •  {row['chance']}%"
            draw.text((right - 31, top + 10), label, anchor="ra", font=font(27), fill=accent)
            name_font = font(32)
            draw.text((x + 29, top + 7), truncate(draw, row["name"], name_font, 600),
                      font=name_font, fill=WHITE)
            draw.text((x + 29, top + 42), f"{row['club']}  •  {row['opponents']}",
                      font=font(22), fill=MUTED)
            note_font, lines, line_height = fit_wrapped_text(
                draw, row["news"], 864, 43, 2, max_size=24, min_size=19, role="regular",
            )
            for n, line in enumerate(lines):
                draw.text((x + 29, top + 65 + n * line_height), line, font=note_font, fill=WHITE)

    temp = destination.with_suffix(".tmp")
    image.save(temp, "PNG")
    temp.replace(destination)
