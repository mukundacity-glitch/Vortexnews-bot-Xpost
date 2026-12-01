"""#69 Five FPL Picks graphic using local official assets only."""
from functools import lru_cache
from pathlib import Path
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont
import requests

from src.rendering.layout import paste_contain
from src.rendering.projected_goals import (
    ASSETS, BLACK, GOLD, GREY, NAVY, WHITE, _cell, local_badge,
)

SIZE = (1920, 1080)
CARDS = ((24, 119, 616), (652, 119, 616), (1280, 119, 616), (24, 566, 930), (966, 566, 930))
STATS = (
    (("SEASON PTS", "total_points", ",.0f"), ("FORM", "form", ".1f")),
    (("SEASON MIN", "minutes", ",.0f"), ("LAST 3 GW PTS", "last_points", ",.0f")),
    (("xG", "expected_goals", ".2f"), ("xA", "expected_assists", ".2f")),
    (("GOALS", "goals_scored", ",.0f"), ("ASSISTS", "assists", ",.0f")),
    (("CLEAN SHEETS", "clean_sheets", ",.0f"), ("LAST 3 GW MIN", "last_minutes", ",.0f")),
    (("GW TRANS IN", "transfers_in_event", ",.0f"), ("GW TRANS OUT", "transfers_out_event", ",.0f")),
)
FDR = {fdr: _cell(-fdr, -2, -3, -4) for fdr in range(1, 6)}
FDR[None] = ("#EEF0F3", BLACK)


@lru_cache(maxsize=48)
def font(size):
    return ImageFont.truetype("DejaVuSansCondensed-Bold.ttf", size)


def player_asset(code, assets=ASSETS, *, official=False):
    if type(code) is not int or code <= 0:
        raise ValueError("Invalid official FPL photo identity")
    for stem in (f"p{code}", str(code)):
        for extension in (".png", ".webp", ".jpg", ".jpeg"):
            path = assets / "players" / (stem + extension)
            if path.is_file():
                with Image.open(path) as portrait:
                    return portrait.convert("RGBA")
    if official:
        base = "https://resources.premierleague.com/"
        for path in (f"premierleague25/photos/players/250x250/{code}.png",
                     f"premierleague25/photos/players/110x140/{code}.png",
                     f"premierleague/photos/players/250x250/p{code}.png"):
            try:
                response = requests.get(base + path, timeout=(5, 12))
                response.raise_for_status()
                if not 0 < len(response.content) <= 2_000_000:
                    continue
                with Image.open(BytesIO(response.content)) as portrait:
                    if portrait.format == "PNG" and min(portrait.size) >= 70 and max(portrait.size) <= 300:
                        rgba = portrait.convert("RGBA")
                        if rgba.getbbox():
                            return rgba
            except (OSError, requests.RequestException):
                continue
        raise ValueError(f"Official PNG portrait unavailable for FPL code {code}")
    raise ValueError(f"Official photo missing from local assets for FPL code {code}")


def _fitted(draw, text, size, width, minimum=19):
    while size > minimum and draw.textlength(text, font=font(size)) > width:
        size -= 1
    if draw.textlength(text, font=font(size)) > width:
        raise ValueError(f"Graphic text exceeds available width: {text}")
    return font(size)


def _fixtures(draw, strip, x, y, width):
    cell = (width - 20) / len(strip)
    for i, (gw, fixtures) in enumerate(strip):
        left, right = x + 8 + round(i*cell), x + 5 + round((i+1)*cell)
        center = (left+right)//2
        draw.text((center, y+8), f"GW{gw}", fill=NAVY, font=font(18), anchor="mm")
        matches = fixtures or [(None, "BGW", "", None, None)]
        height = 52 // len(matches)
        if height < 20:
            raise ValueError("More than two fixtures in a gameweek cannot fit the card")
        for j, (_, opponent, venue, fdr, _) in enumerate(matches):
            top = y + 19 + j*height
            fill, ink = FDR[fdr]
            draw.rounded_rectangle((left, top, right, top+height-2), radius=6, fill=fill)
            label = f"{opponent}({venue}) {fdr}" if fdr else "BGW"
            draw.text((center, top+(height-2)//2), label, font=_fitted(draw, label, 22, right-left-6, 17),
                      fill=ink, anchor="mm")


def _card(image, draw, pick, photo, badge, x, y, width):
    right, bottom = x+width, y+433
    draw.rounded_rectangle((x, y, right, bottom), radius=19, fill=WHITE, outline=GOLD, width=3)
    draw.rounded_rectangle((x+3, y+3, right-3, y+41), radius=14, fill=GOLD)
    draw.rectangle((x+3, y+40, right-3, y+116), fill=NAVY)
    draw.text(((x+right)//2, y+22), pick["category"].upper(), fill=NAVY, font=font(27), anchor="mm")
    draw.text((x+16, y+63), pick["name"], fill=WHITE, anchor="lm",
              font=_fitted(draw, pick["name"], 37, width-112, 25))
    draw.text((x+16, y+96), f"£{pick['price']:.1f}m  /  {pick['ownership']:.1f}% OWNED",
              font=font(25), fill=WHITE, anchor="lm")
    paste_contain(image, badge, (right-82, y+46, right-13, y+111))

    panel_x = x + (180 if width > 700 else 112)
    paste_contain(image, photo, (x+6, y+128, panel_x-8, y+342))
    draw.rounded_rectangle((panel_x, y+122, right-10, y+165), radius=10, fill=NAVY, outline=GOLD, width=2)
    text = f"xPts1  {pick['xpts1']:.1f}    /    xPts5  {pick['xpts5']:.1f}"
    draw.text(((panel_x+right-10)//2, y+143), text, fill=GOLD, anchor="mm",
              font=_fitted(draw, text, 34, right-panel_x-28, 25))
    half = (right-panel_x-12)//2
    draw.line((panel_x+half, y+169, panel_x+half, y+323), fill=GREY, width=1)
    for i, pair in enumerate(STATS):
        center = y+181+i*25
        draw.line((panel_x, center+12, right-11, center+12), fill=GREY, width=1)
        for j, (label, key, fmt) in enumerate(pair):
            left = panel_x+j*half
            value = format(pick[key], fmt)
            width_for_label = half-16-draw.textlength(value, font=font(25))
            draw.text((left+5, center), label, fill=BLACK, anchor="lm",
                      font=_fitted(draw, label, 21, width_for_label, 16))
            draw.text((left+half-6, center), value, font=font(25), fill=BLACK, anchor="rm")
    extra = f"GW NET {pick['net']:+,}"
    if pick["eo"] is not None:
        extra = f"EO {pick['eo']:.1f}%  •  {extra}"
    draw.text((panel_x+5, y+337), extra,
              font=_fitted(draw, extra, 21, right-panel_x-18), fill=NAVY, anchor="lm")
    _fixtures(draw, pick["strip"], x, y+353, width)


def render(picks, gameweek, output, *, portrait_loader=player_asset, badge_loader=local_badge):
    if len(picks) != 5 or len({pick["id"] for pick in picks}) != 5:
        raise ValueError("Exactly five unique verified players are required")
    photos = [portrait_loader(pick["code"]) for pick in picks]
    badges = [badge_loader(pick["team"]) for pick in picks]
    image = Image.new("RGB", SIZE, WHITE)
    draw = ImageDraw.Draw(image)
    for file, box in (("fpl_vortex_full.png", (24, 10, 310, 108)),
                      ("premier_league.png", (1692, 8, 1890, 108))):
        with Image.open(ASSETS / "branding" / file) as logo:
            paste_contain(image, logo, box)
    draw.rounded_rectangle((391, 12, 1529, 70), radius=23, fill=NAVY, outline=GOLD, width=3)
    draw.text((960, 41), f"GW{gameweek} | FIVE FPL PICKS", fill=GOLD, font=font(49), anchor="mm")
    draw.rounded_rectangle((460, 72, 1460, 109), radius=16, fill=GOLD)
    draw.text((960, 90), "TWO PREMIUM / TWO BUDGET / ONE DEFENSIVE PICK",
              fill=NAVY, font=font(27), anchor="mm")
    for card, pick, photo, badge in zip(CARDS, picks, photos, badges, strict=True):
        _card(image, draw, pick, photo, badge, *card)
    draw.rounded_rectangle((24, 1012, 1896, 1064), radius=17, fill=NAVY, outline=GOLD, width=2)
    for i, (channel, handle) in enumerate((
        ("TELEGRAM", "t.me/FPLVortexDailyBot"), ("YOUTUBE", "@FPLVORTEX"),
        ("DISCORD", "@fplvortex"), ("X", "@FPLVORTEXM"),
    )):
        x = 48+i*466
        draw.text((x, 1038), channel, fill=GOLD, font=font(23), anchor="lm")
        advance = draw.textlength(channel, font=font(23))
        draw.text((x+advance+12, 1038), handle, fill=WHITE, font=font(23), anchor="lm")
        if i < 3:
            draw.line((x+446, 1025, x+446, 1050), fill=GOLD, width=1)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".tmp")
    image.save(temporary, "PNG")
    temporary.replace(output)
