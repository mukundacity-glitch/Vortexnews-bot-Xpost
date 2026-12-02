"""#69 Five FPL Picks graphic using local official assets only."""
from functools import lru_cache
from pathlib import Path
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont, ImageOps
import requests

from src.rendering.layout import paste_contain, truncate
from src.rendering.brand import MASTER_ARTWORK
from src.players_to_consider import CATEGORIES, TIER_TAGS
from src.rendering.projected_goals import (
    ASSETS, BLACK, GOLD, GREY, NAVY, WHITE, _cell, local_badge,
)

SIZE = (1920, 1080)
TIER_FILL = ("#EFA8B7", "#F4C887", "#A4D7EE", "#A9DAB6", "#D8C3EA")
CARD_FILL = ("#FCE8EC", "#FFF2DE", "#E7F5FB", "#E7F5E9", "#F2EAFB")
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


def _text(draw, text, x, y, width, size, fill=NAVY, anchor="lm"):
    face = font(size)
    text = truncate(draw, text, face, width)
    draw.text((x, y), text, font=face, fill=fill, anchor=anchor)


def _fixtures(draw, strip, x, y, width):
    cell = width / len(strip)
    for i, (gw, fixtures) in enumerate(strip):
        left, right = x + round(i*cell), x + round((i+1)*cell)-3
        center = (left+right)//2
        draw.text((center, y+7), f"GW{gw}", font=font(15), fill=NAVY, anchor="mm")
        matches = fixtures or [(None, "BGW", "", None, None)]
        if len(matches) > 2:
            raise ValueError("More than two fixtures cannot fit the five-GW strip")
        height = 54//len(matches)
        for j, (_, opponent, venue, fdr, _) in enumerate(matches):
            top = y+17+j*height
            fill, ink = FDR[fdr]
            draw.rounded_rectangle((left, top, right, top+height-2), radius=4, fill=fill)
            label = f"{opponent} ({venue}) · {fdr}" if fdr else "BGW"
            _text(draw, label, center, top+(height-2)//2, right-left-4, 17 if len(matches)>1 else 21, ink, "mm")


def _card(image, draw, pick, photo, badge, x, y, width, height, tier):
    right, bottom = x+width, y+height
    draw.rounded_rectangle((x, y, right, bottom), radius=12, fill=CARD_FILL[tier], outline=TIER_FILL[tier], width=2)
    paste_contain(image, photo, (x+14, y+5, x+155, bottom-6))
    paste_contain(image, badge, (x+170, y+67, x+220, y+123))
    _text(draw, pick["name"], x+170, y+37, 420, 42)
    _text(draw, f"£{pick['price']:.1f}m • {pick['team']['short_name']}", x+232, y+82, 355, 30)
    _text(draw, f"{pick['ownership']:.1f}% owned", x+232, y+120, 350, 24)
    for index, (label, value) in enumerate((("xPts1", pick["xpts1"]), ("xPts5", pick["xpts5"]))):
        left = x+595+175*index
        draw.rounded_rectangle((left, y+26, left+158, y+136), radius=12, fill=NAVY)
        _text(draw, label, left+79, y+57, 145, 25, WHITE, "mm")
        _text(draw, f"{value:.1f}", left+79, y+105, 144, 40, GOLD, "mm")
    _text(draw, "NEXT FIVE GAMEWEEKS", x+960, y+38, right-(x+960)-14, 25)
    _fixtures(draw, pick["strip"], x+960, y+64, right-(x+960)-14)


def render(picks, gameweek, output, *, portrait_loader=player_asset, badge_loader=local_badge):
    if (len(picks) != len(CATEGORIES) or len({pick["id"] for pick in picks}) != len(CATEGORIES)
            or {pick["category"] for pick in picks} != set(CATEGORIES)):
        raise ValueError("Exactly one distinct verified player per tier is required")
    image = Image.new("RGB", SIZE, WHITE)
    # Exact owner artwork for logo header ends and footer; no recreated logo.
    with Image.open(MASTER_ARTWORK) as source:
        art = ImageOps.fit(source.convert("RGB"), SIZE, Image.Resampling.LANCZOS)
        image.paste(art.crop((0,1000,1920,1080)),(0,1000))
    for file, box in (("fpl_vortex_full.png",(18,8,390,118)),
                      ("premier_league.png",(1630,8,1902,118))):
        with Image.open(ASSETS / "branding" / file) as logo:
            paste_contain(image,logo.convert("RGBA"),box)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((400,10,1610,65),radius=16,fill=NAVY)
    _text(draw,"AVAILABILITY & TRANSFER DECISIONS",1005,37,1180,43,GOLD,"mm")
    _text(draw,f"GW{gameweek} • VERIFIED MINUTES • FIXTURES • DECISIONS",1005,82,1180,28,NAVY,"mm")
    _text(draw,"NEXT GW PRIORITY / FIVE GW OUTLOOK / VERIFIED PLAYER DATA",1005,110,1180,21,NAVY,"mm")
    for i,category in enumerate(CATEGORIES):
        y=133+i*171
        pick = next(row for row in picks if row["category"] == category)
        draw.rounded_rectangle((18,y,261,y+163),radius=13,fill=TIER_FILL[i])
        _text(draw,category.upper(),139,y+62,228,30,NAVY,"mm")
        _text(draw,TIER_TAGS[i],139,y+101,228,20,NAVY,"mm")
        _card(image, draw, pick, portrait_loader(pick["code"]), badge_loader(pick["team"]),
              271, y, 1631, 163, i)
    output=Path(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    temporary=output.with_suffix(".tmp")
    image.save(temporary,"PNG")
    temporary.replace(output)
