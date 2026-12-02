"""FPL-only press conference availability draft."""
from __future__ import annotations

import json
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

from .brand import MASTER_ARTWORK
from .layout import truncate

SIZE = (1920, 1080)
PANELS = ((24, 164, 948, 968), (972, 164, 1896, 968))
ROWS_PER_COLUMN = 6
STATUS = {"i": "Injured", "d": "Doubt", "s": "Suspended", "a": "Available"}
ARTWORK = MASTER_ARTWORK.with_name("file_000000000bac81f99f529f38efcd282a.png")
EASTERN = ZoneInfo("America/New_York")

# Palette, typography, and panel treatment from Telegram-Bot/vortex/press_graphic.py (13/51).
WHITE = "#f8f7ff"
GOLD = "#ffed38"
MUTED = "#c2c2e3"
PURPLE = "#b950ff"
CORAL = "#ff6978"
STATUS_COLOR = {"i": CORAL, "d": GOLD, "s": CORAL, "a": "#8ce6ae"}


def _timestamp(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return result if result.tzinfo is not None else None


def press_updates(bootstrap, fixtures, event, now, history_path, *, since=None, limit=ROWS_PER_COLUMN, include_available=False):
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
        if (status not in STATUS or (status == "a" and not include_available)
                or team not in opponents or not player.get("web_name")
                or not news or updated is None or updated > now
                or (since is not None and updated < since)):
            continue
        chance = player.get("chance_of_playing_next_round")
        rows.append({
            "name": player["web_name"], "club": teams[team]["name"], "team_id": team,
            "opponents": ", ".join(opponents[team]), "status": status,
            "chance": chance if type(chance) is int and 0 <= chance <= 100 else None,
            "news": news, "updated": updated, "id": player["id"],
        })
    rows.sort(key=lambda row: (row["updated"], -row["id"]), reverse=True)
    return (
        [row for row in rows if row["status"] != "d"][:limit],
        [row for row in rows if row["status"] == "d"][:limit],
    )


@lru_cache(maxsize=128)
def _font(size, *, bold=False, italic=False):
    suffix = "-BoldOblique" if bold and italic else "-Bold" if bold else "-Oblique" if italic else ""
    try:
        return ImageFont.truetype("DejaVuSansCondensed" + suffix + ".ttf", size)
    except OSError:
        return ImageFont.truetype("DejaVuSans" + suffix + ".ttf", size)


def _broadcast_canvas():
    width, height = SIZE
    gradient = Image.new("RGB", (1, height))
    gradient.putdata([(int(7 + 8*y/height), int(7 + 3*y/height), int(22 + 30*y/height))
                      for y in range(height)])
    glow = Image.new("RGB", SIZE)
    draw = ImageDraw.Draw(glow)
    draw.ellipse((-430, 260, 470, 1160), fill="#480391")
    draw.ellipse((1450, -180, 2370, 1220), fill="#004ac0")
    draw.ellipse((390, -350, 1500, 200), fill="#7100bf")
    return ImageChops.screen(gradient.resize((width, height)), glow.filter(ImageFilter.GaussianBlur(120)))


def _card(draw, box, radius=18, *, strong=False, banner=False):
    x, y, right, bottom = box
    for offset in (12, 8, 4):
        edge = ("#36156b" if offset > 4 else "#7937d0") if strong else "#24103d"
        draw.rounded_rectangle((x-offset, y-offset, right+offset, bottom+offset),
                               radius=radius+offset, outline=edge, width=2)
    draw.rounded_rectangle(box, radius=radius, fill="#381193" if banner else "#100b2b",
                           outline=PURPLE, width=3 if strong else 1)
    draw.line((x+radius, y+2, right-radius, y+2), fill="#e4baff" if strong else "#7852b9", width=2)
    if banner:
        draw.rounded_rectangle((x+3, y+3, right-3, y+max(5, (bottom-y)//2)),
                               radius=max(5, radius-3), fill="#5820d0")
        draw.line((x+radius, y+3, right-radius, y+3), fill="#f0c6ff", width=2)


def _body_lines(draw, text, face, width):
    words = text.split()
    current = []
    for index, word in enumerate(words):
        line = " ".join([*current, word])
        if current and draw.textlength(line, font=face) > width:
            return [truncate(draw, " ".join(current), face, width),
                    truncate(draw, " ".join(words[index:]), face, width)]
        current.append(word)
    return [truncate(draw, " ".join(current), face, width)]


def render_press_preview(event, columns, observed_at, destination, *, team_news_only=False, page=None):
    image = _broadcast_canvas()
    with Image.open(ARTWORK) as artwork:
        artwork = ImageOps.fit(artwork.convert("RGB"), SIZE, Image.Resampling.LANCZOS)
        for box in ((0, 0, 698, 151), (1580, 0, 1920, 151), (0, 984, 1920, 1080)):
            image.paste(artwork.crop(box), box[:2])
    draw = ImageDraw.Draw(image)
    _card(draw, (710, 14, 1563, 111), 24, strong=True, banner=True)
    draw.text((1136, 35), "PRE-DEADLINE TEAM NEWS" if team_news_only else "PRESS CONFERENCE", anchor="mt",
              font=_font(43 if team_news_only else 57, bold=True, italic=True), fill=WHITE)
    stamp = observed_at.astimezone(EASTERN).strftime("%d %b %Y • %I:%M %p ET")
    page_text = f"  •  {page}" if page else ""
    draw.text((1136, 126), f"GW{event['event_id']}  •  OFFICIAL FPL  •  {stamp}{page_text}",
              anchor="mt", font=_font(22, bold=True), fill=GOLD)
    draw.line((16, 151, 1904, 151), fill="#8e44ff", width=3)

    headings = ("INJURIES, RETURNS & SUSPENSIONS", "FITNESS DOUBTS")
    for box, rows, heading in zip(PANELS, columns, headings, strict=True):
        x, y, right, _ = box
        _card(draw, box, 26, strong=True)
        _card(draw, (x+15, y+13, right-15, y+70), 17, strong=True, banner=True)
        draw.text((x+35, y+29), heading, anchor="lt", font=_font(33, bold=True, italic=True), fill=WHITE)
        if not rows:
            draw.text((x+30, y+98), "No flagged updates in the FPL feed.", font=_font(28), fill=MUTED)
        for index, row in enumerate(rows):
            top = y+85+index*117
            _card(draw, (x+15, top, right-15, top+105), 15)
            status = row["status"]
            label = STATUS[status]
            if status == "d" and row["chance"] is not None:
                label += f"  •  {row['chance']}%"
            label_font = _font(27, bold=True)
            draw.text((right-31, top+10), label, anchor="rt", font=label_font, fill=STATUS_COLOR[status])
            name_font = _font(32, bold=True)
            name_width = int(right-x-76-draw.textlength(label, font=label_font))
            draw.text((x+30, top+9), truncate(draw, row["name"], name_font, name_width),
                      anchor="lt", font=name_font, fill="#d3b9ff")
            club = f"{row['club']}  •  {row['opponents']}"
            club_font = _font(22, bold=True)
            draw.text((x+30, top+41), truncate(draw, club, club_font, right-x-60),
                      anchor="lt", font=club_font, fill=MUTED)
            note_font = _font(23)
            for line_index, line in enumerate(_body_lines(draw, row["news"], note_font, right-x-60)):
                draw.text((x+30, top+66+line_index*22), line, anchor="lt", font=note_font, fill=WHITE)

    temp = destination.with_suffix(".tmp")
    image.save(temp, "PNG")
    temp.replace(destination)
