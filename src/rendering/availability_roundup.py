"""Render the Step 4 white, two-column FPL VORTEX board."""
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

from src.availability_roundup import POSITIONS
from src.rendering.layout import fit_wrapped_text, paste_contain, truncate
from src.rendering.projected_goals import ASSETS, GOLD, GREY, NAVY, WHITE, _cell, local_badge

SIZE = (1920, 1080)
ET = ZoneInfo("America/New_York")
INK = "#071426"
RED = "#A0192E"
ORANGE = "#A34A05"
GREEN = "#146345"
STATUS_STYLE = {"i": ("OUT", RED), "s": ("SUSP.", RED), "d": ("DOUBT", ORANGE), "a": ("LIKELY", GREEN)}


@lru_cache(maxsize=16)
def _font(size):
    return ImageFont.truetype("DejaVuSansCondensed-Bold.ttf", size)


def _fitted(draw, value, width, size, minimum=19):
    for candidate in range(size, minimum, -1):
        if draw.textlength(value, font=_font(candidate)) <= width:
            return value, _font(candidate)
    face = _font(minimum)
    return truncate(draw, value, face, width), face


def _text(draw, where, value, width, size, *, fill=INK, anchor="lm"):
    value, face = _fitted(draw, value, width, size)
    draw.text(where, value, font=face, fill=fill, anchor=anchor)


def _fdr(draw, x, center, fixtures):
    for i in range(3):
        if i >= len(fixtures):
            left = x + i*50
            draw.rounded_rectangle((left, center-21, left+46, center+22), radius=7, fill=GREY)
            draw.text((left+23, center), "—", font=_font(20), fill=INK, anchor="mm")
            continue
        _, opponent, venue, fdr = fixtures[i]
        left = x + i*50
        fill, ink = _cell(-fdr, -2, -3, -4)
        draw.rounded_rectangle((left, center-21, left+46, center+22), radius=7, fill=fill)
        draw.text((left+23, center-10), opponent+venue, font=_font(12), fill=ink, anchor="mm")
        draw.text((left+23, center+10), str(fdr), font=_font(20), fill=ink, anchor="mm")


def _panel(image, left, top, width, title, color, rows, row_height, badges, *, likely=False):
    draw = ImageDraw.Draw(image)
    right = left+width
    bottom = top+91+max(1, len(rows))*row_height
    draw.rounded_rectangle((left, top, right, bottom), radius=16, fill=WHITE, outline=GOLD, width=2)
    draw.rounded_rectangle((left+2, top+2, right-2, top+55), radius=14, fill=color)
    draw.text((left+20, top+27), title, fill=WHITE, font=_font(31), anchor="lm")
    draw.text((right-20, top+27), str(len(rows)), fill=WHITE, font=_font(25), anchor="rm")
    draw.rectangle((left+2, top+57, right-2, top+91), fill="#F0F2F4")
    draw.text((left+12, top+74), "PLAYER · CLUB · POS · PRICE", fill=INK, font=_font(19), anchor="lm")
    draw.text((left+392, top+74), "STATUS", fill=INK, font=_font(19), anchor="mm")
    draw.text((left+455, top+74), "LAST 3 MATCHES" if likely else "OFFICIAL FPL NEWS",
              fill=INK, font=_font(19), anchor="lm")
    draw.text((right-89, top+74), "NEXT 3 FDR", fill=INK, font=_font(19), anchor="mm")
    if not rows:
        draw.text((left+18, top+91+row_height//2), "No qualifying recent updates",
                  fill=INK, font=_font(22), anchor="lm")
        return bottom
    for i, row in enumerate(rows):
        begin = top+91+i*row_height
        center = begin+row_height//2
        right_status = right-171
        player = row["player"]
        draw.line((left+2, begin, right-2, begin), fill=GREY, width=1)
        draw.line((left+330, begin, left+330, begin+row_height), fill=GREY, width=1)
        draw.line((left+447, begin, left+447, begin+row_height), fill=GREY, width=1)
        draw.line((right_status, begin, right_status, begin+row_height), fill=GREY, width=1)
        paste_contain(image, row["portrait"], (left+5, begin+3, left+67, begin+row_height-3))
        paste_contain(image, badges[row["team"]["id"]], (left+71, center-20, left+112, center+20))
        _text(draw, (left+119, center-11), player["web_name"], 198, 26)
        club = row["team"]["short_name"]
        price = player["now_cost"]/10
        _text(draw, (left+119, center+13), f"{club} {POSITIONS[player['element_type']]} £{price:.1f}m",
              198, 19)
        label, status_color = STATUS_STYLE[player["status"]]
        chance = player.get("chance_of_playing_next_round")
        if player["status"] == "d":
            label = f"{chance}% DOUBT" if type(chance) is int and 0 <= chance <= 100 else "DOUBT"
        draw.rounded_rectangle((left+336, center-18, left+441, center+18), radius=7, fill=status_color)
        _text(draw, (left+388, center), label, 100, 19, fill=WHITE, anchor="mm")
        if likely:
            _text(draw, (left+457, center-12), f"{row['recent_minutes']} / 270 mins", right_status-left-468, 26)
            _text(draw, (left+457, center+13), "3 starts · FPL available", right_status-left-468, 19)
        else:
            note_font, lines, height = fit_wrapped_text(
                draw, row["news"], right_status-left-468, row_height-10,
                2, max_size=23, min_size=18, role="regular")
            for n, line in enumerate(lines):
                draw.text((left+457, center-height*len(lines)/2+n*height),
                          line, fill=INK, font=note_font, anchor="lt")
        _fdr(draw, right_status+9, center, row["fixtures"])
    return bottom


def render(report, output):
    image = Image.new("RGB", SIZE, WHITE)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((22, 24, 1898, 114), radius=17, fill=NAVY, outline=GOLD, width=3)
    for file, box in (("fpl_vortex_full.png", (41, 27, 299, 111)),
                      ("premier_league.png", (1762, 27, 1880, 111))):
        with Image.open(ASSETS/"branding"/file) as logo:
            paste_contain(image, logo, box)
    draw.text((974, 69), "INJURY & AVAILABILITY UPDATE", fill=WHITE, font=_font(52), anchor="mm")
    draw.rounded_rectangle((370, 121, 1550, 156), radius=13, fill=GOLD)
    stamp = report["observed_at"].astimezone(ET).strftime("%d %b %Y %I:%M %p ET")
    draw.text((960, 139), f"GW{report['gameweek']}  •  OFFICIAL FPL  •  {stamp}", fill=NAVY,
              font=_font(23), anchor="mm")

    rows = report["rows"]
    badges = {team["id"]: local_badge(team) for team in
              {row["team"]["id"]: row["team"] for group in rows.values() for row in group}.values()}
    out = rows["i"] + rows["s"]
    expected = max(1, len(out)) + max(1, len(rows["d"]))
    left_row_height = min(104, (800-190)//expected)
    bottom = _panel(image, 22, 177, 928, "INJURED & SUSPENDED", RED, out,
                    left_row_height, badges)
    _panel(image, 22, bottom+14, 928, "FITNESS DOUBTS", ORANGE, rows["d"],
           left_row_height, badges)
    _panel(image, 970, 177, 928, "AVAILABLE / LIKELY STARTERS", GREEN, rows["likely"],
           min(115, 700//max(1, len(rows["likely"]))), badges, likely=True)

    draw.rounded_rectangle((22, 999, 1898, 1059), radius=14, fill=NAVY, outline=GOLD, width=2)
    draw.text((45, 1029), "FPL VORTEX", fill=GOLD, font=_font(24), anchor="lm")
    draw.text((270, 1029), "Recent updates only · Doubt % = FPL playing chance · Lineups unconfirmed",
              fill=WHITE, font=_font(19), anchor="lm")
    draw.text((1270, 1029), "FDR", fill=WHITE, font=_font(21), anchor="rm")
    for index, (number, label) in enumerate(((2, "1–2 Easy"), (3, "3 Moderate"), (4, "4 Difficult"), (5, "5 Very hard"))):
        x = 1282 + index * 148
        fill, ink = _cell(-number, -2, -3, -4)
        draw.rounded_rectangle((x, 1012, x+139, 1046), radius=6, fill=fill)
        draw.text((x+69, 1029), label, fill=ink, font=_font(19), anchor="mm")
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".tmp")
    image.save(temporary, "PNG")
    temporary.replace(output)
