"""Portrait redraw of the #68 market board using the shared Pillow layout."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

from src.market_odds import _team_key
from src.projected_goals import MAX_AGE
from .layout import paste_contain

SIZE = (1080, 1920)
WHITE, BLACK, GOLD, NAVY = "#FFFFFF", "#000000", "#D4AF37", "#071426"
GREEN, CYAN, GREY, RED = "#86D993", "#67DDE8", "#D1D5DB", "#E53935"
SCORE_PROB = "#C7F2B3"
EASTERN = ZoneInfo("America/New_York")
ASSETS = Path(__file__).resolve().parents[2] / "assets"


def _round(value, places):
    return Decimal(str(value)).quantize(Decimal(places), rounding=ROUND_HALF_UP)


def _cell(value, high, mid, low):
    if value >= high:
        return GREEN, BLACK
    if value >= mid:
        return CYAN, BLACK
    if value >= low:
        return GREY, BLACK
    return RED, WHITE


def clean_sheet_cell(probability):
    value = _round(Decimal(str(probability)) * 100, "1")
    return f"{value}%", *_cell(value, 38, 30, 25)


def goals_cell(goals):
    value = _round(goals, "0.01")
    return f"{value:.2f}", *_cell(value, 2, Decimal("1.50"), 1)


def _order(row):
    if row["opponent"] is None:
        return 1, 0, 0, row["team"]["short_name"], 0
    return (0, -row["cs"], -row["goals"], row["team"]["short_name"], row["fixture"])


def caption(rows, gameweek, stamp):
    ranked = [row for row in sorted(rows, key=_order) if row["opponent"] is not None]

    def leaders(order, metric):
        seen, result = set(), []
        for row in order:
            team = row["team"]["short_name"]
            if team in seen:
                continue
            seen.add(team)
            result.append(f"{team} {metric(row)[0]}")
            if len(result) == 3:
                break
        return ", ".join(result)

    clean = leaders(ranked, lambda row: clean_sheet_cell(row["cs"]))
    attack = leaders(sorted(ranked, key=lambda row: -row["goals"]), lambda row: goals_cell(row["goals"]))
    stamp = stamp.astimezone(EASTERN).strftime("%b %d, %I:%M %p %Z")
    return (f"GW{gameweek} LIVE MARKET ODDS | Projected goals & clean sheets\n"
            f"Clean sheets: {clean}\nGoals: {attack}\n"
            f"The Odds API | Odds as of {stamp}\n#FPL #FPLCommunity #FPLVORTEX")


def local_badge(team, assets=ASSETS):
    roots = [assets / "crests" / "official", assets / "crests", assets / "badges"]
    name = re.sub(r"[^a-z0-9]+", "-", team["name"].lower()).strip("-")
    names = [f"t{team['code']}", str(team["code"]), name, _team_key(team["name"]),
             team["short_name"].lower()]
    for root in roots:
        for stem in names:
            for ext in (".png", ".webp", ".svg"):
                path = root / (stem + ext)
                if not path.is_file():
                    continue
                if ext == ".svg":
                    try:
                        import cairosvg
                    except ImportError:
                        raise ValueError("CairoSVG is required for checked-in SVG crests") from None
                    with Image.open(BytesIO(cairosvg.svg2png(url=str(path), output_width=120, output_height=120))) as badge:
                        return badge.convert("RGBA")
                with Image.open(path) as badge:
                    return badge.convert("RGBA")
    raise ValueError(f"Official club badge missing from local assets: {team['short_name']}")


@lru_cache(maxsize=32)
def _font(size):
    return ImageFont.truetype("DejaVuSansCondensed-Bold.ttf", size)


def render(rows, gameweek, stamp, output, *, now=None, badge_loader=local_badge):
    now = now or datetime.now(timezone.utc)
    if not timedelta(0) <= now - stamp <= MAX_AGE:
        raise ValueError("Market odds are stale or future-dated")
    if not rows:
        raise ValueError("No market projections to render")
    row_height = min(76, 1518 // len(rows))
    if row_height < 32:
        raise ValueError("Too many fixtures to fit the portrait board legibly")

    badges = {}
    for row in rows:
        for team in (row["team"], row["opponent"]):
            if team is not None and team["id"] not in badges:
                badges[team["id"]] = badge_loader(team)
    image = Image.new("RGB", SIZE, WHITE)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((34, 32, 1046, 113), radius=21, fill=NAVY, outline=GOLD, width=3)
    draw.text((540, 73), "FANTASY PREMIER LEAGUE", font=_font(62), fill=GOLD, anchor="mm")
    draw.rounded_rectangle((115, 123, 965, 190), radius=17, fill=NAVY, outline=GOLD, width=2)
    draw.text((540, 157), f"LIVE MARKET ODDS - GW{gameweek}", font=_font(49), fill=WHITE, anchor="mm")
    draw.rounded_rectangle((88, 199, 992, 260), radius=18, fill=GOLD)
    draw.text((540, 230), "PROJECTED GOALS & CLEAN SHEETS", font=_font(43), fill=NAVY, anchor="mm")

    columns = (24, 180, 232, 431, 589, 742, 879, 1056)
    labels = ("TEAM", "VS", "OPPONENT", "CLEAN\nSHEET %", "PROJECTED\nGOALS", "PREDICTED\nSCORE", "EXACT SCORE\nPROBABILITY %")
    for left, right, label in zip(columns[:-1], columns[1:], labels, strict=True):
        draw.rounded_rectangle((left+1, 278, right-1, 331), radius=8, fill=NAVY)
        draw.multiline_text(((left+right)//2, 305), label, anchor="mm", align="center",
                            font=_font(20), fill=WHITE, spacing=1)

    for index, row in enumerate(sorted(rows, key=_order)):
        top = 332 + index * row_height
        center = top + row_height // 2
        face = _font(min(36, row_height - 8))
        team, opponent = row["team"], row["opponent"]
        size = min(61, row_height - 6)
        paste_contain(image, badges[team["id"]], (34, center-size//2, 34+size, center+size//2))
        draw.text((101, center), team["short_name"], anchor="lm", font=face, fill=BLACK)
        if opponent is None:
            draw.text((331, center), "BLANK GW", anchor="mm", font=_font(24), fill=NAVY)
            metrics = [("—", WHITE, BLACK)] * 4
        else:
            draw.text((206, center), "VS", anchor="mm", font=_font(21), fill=NAVY)
            paste_contain(image, badges[opponent["id"]], (239, center-size//2, 239+size, center+size//2))
            draw.text((305, center), f"{opponent['short_name']} ({row['venue']})",
                      anchor="lm", font=_font(min(29, row_height-8)), fill=BLACK)
            score = "-".join(map(str, row["score"]))
            exact = _round(Decimal(str(row["exact"])) * 100, "1")
            metrics = [clean_sheet_cell(row["cs"]), goals_cell(row["goals"]),
                       (score, WHITE, BLACK), (f"{exact}%", SCORE_PROB, BLACK)]
        for left, right, (value, background, ink) in zip(columns[3:-1], columns[4:], metrics, strict=True):
            draw.rounded_rectangle((left+3, top+3, right-3, top+row_height-3), radius=11, fill=background)
            draw.text(((left+right)//2, center), value, anchor="mm", font=face, fill=ink)
        draw.line((24, top+row_height-1, 1056, top+row_height-1), fill="#D1D5DB", width=1)
    draw.rounded_rectangle((24, 1852, 1056, 1907), radius=13, fill=NAVY)
    with Image.open(ASSETS / "branding" / "fpl_vortex_full.png") as logo:
        paste_contain(image, logo.convert("RGBA"), (34, 1856, 211, 1903))
    draw.text((227, 1880), "THE ODDS API • OFFICIAL FPL FIXTURES", font=_font(23), fill=WHITE, anchor="lm")
    draw.text((1040, 1880), "@FPLVORTEXM", font=_font(25), fill=GOLD, anchor="rm")
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".tmp")
    image.save(temporary, "PNG")
    temporary.replace(output)
