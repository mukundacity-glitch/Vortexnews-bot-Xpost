"""White-and-gold Six Differentials board for the Wednesday FPL VORTEX draft."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from src.availability_roundup import official_portrait
from src.rendering.brand import REPO_ROOT
from src.rendering.layout import paste_contain
from src.rendering.projected_goals import local_badge

BRANDING = REPO_ROOT / "assets/branding"
NAVY = "#071934"
WHITE = "#ffffff"
GOLD = "#f9ce4b"
INK = "#0d1925"
FDR_COLORS = {1: "#5be993", 2: "#83ed45", 3: "#67e5ef", 4: "#fbe36a", 5: "#ff9696"}


@lru_cache(maxsize=64)
def _font(size):
    return ImageFont.truetype("DejaVuSansCondensed-Bold.ttf", size)


def _text(draw, label, x, y, width, size, fill=WHITE, anchor="lm"):
    label = str(label)
    while size > 20 and draw.textlength(label, font=_font(size)) > width:
        size -= 1
    if draw.textlength(label, font=_font(size)) > width:
        raise ValueError(f"Six Differentials label too wide: {label}")
    draw.text((x, y), label, font=_font(size), fill=fill, anchor=anchor)


def _panel(draw, box, fill=NAVY, rim=GOLD, *, radius=15, weight=3):
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=rim, width=weight)


def _gold_frame(draw, box, radius=21):
    _panel(draw, box, NAVY, "#98600f", radius=radius, weight=8)
    inset = tuple(value + delta for value, delta in zip(box, (3, 3, -3, -3)))
    _panel(draw, inset, NAVY, GOLD, radius=radius-3, weight=4)


def _brand(canvas, filename, box, crop=None):
    with Image.open(BRANDING / filename) as source:
        artwork = source.crop(crop) if crop else source
        paste_contain(canvas, artwork.convert("RGBA"), box)


def _stat_cells(draw, x, y, player, detail):
    stats = detail["metrics"]
    position = stats["POSITION"]
    if position == "GK":
        role = (("SAVES", stats["SAVES"]), ("CLEAN SHEETS", stats["CS"]))
    elif position == "DEF":
        role = (("CLEAN SHEETS", stats["CS"]), ("DEF ACTIONS", stats["DC ACTIONS"]))
    else:
        per90 = 90 / player["minutes"]
        role = (("xG / 90", f"{float(player['expected_goals']) * per90:.2f}"),
                ("xA / 90", f"{float(player['expected_assists']) * per90:.2f}"))
    rows = [
        (("FORM", stats["FORM"]), ("SEASON PTS", stats["TOTAL PTS"])),
        (("LAST 3 PTS", int(detail["l3_points"])), ("LAST 3 MIN", int(detail["l3_minutes"]))),
        role,
    ]
    for row, pair in enumerate(rows):
        for column, (label, value) in enumerate(pair):
            left = x + 160 + column * 219
            top = y + 220 + row * 36
            draw.rectangle((left, top, left+215, top+34), fill="#f0f4f8")
            if column == 0:
                draw.rectangle((left+160, top, left+215, top+34), fill="#c0f2ae")
            _text(draw, label, left+9, top+17, 151, 20, INK)
            _text(draw, value, left+206, top+17, 48, 23, INK, "rm")


def _card(canvas, draw, index, player, detail, snapshot, portrait, crest):
    x = 12 + (index % 3) * 636
    y = 153 + (index // 3) * 407
    _gold_frame(draw, (x, y, x+624, y+393))
    stats = detail["metrics"]
    fixtures = detail["fixtures"]
    opponents = " / ".join(f"{club} ({venue})" for club, venue, _, _ in fixtures)
    difficulties = [fixture[2] for fixture in fixtures]
    venue = "/".join(fixture[1] for fixture in fixtures)
    _panel(draw, (x+24, y+15, x+370, y+49), radius=13)
    _text(draw, f"{index+1:02d}  |  {stats['POSITION']}  |  {snapshot.team(player)} ({venue})",
          x+39, y+32, 316, 28, GOLD)
    name = snapshot.name(player)
    if player.get("second_name") == name and player.get("first_name"):
        name = f"{player['first_name']} {name}"
    _text(draw, name, x+23, y+80, 478, 51)
    paste_contain(canvas, crest, (x+513, y+15, x+608, y+108))
    crop = portrait.getbbox()
    if not crop:
        raise ValueError(f"Empty official portrait for player {player['id']}")
    paste_contain(canvas, portrait.crop(crop), (x+13, y+110, x+156, y+332))

    _panel(draw, (x+160, y+115, x+400, y+215), "#10405a", "#cdfaff")
    _panel(draw, (x+160, y+153, x+400, y+215), "#83ed45", "#bdffbe", radius=7)
    _text(draw, "FPL FORECAST", x+280, y+134, 225, 27, anchor="mm")
    _text(draw, f"{detail['fpl_ep_next']:.2f}", x+280, y+183, 225, 49, INK, "mm")
    _panel(draw, (x+407, y+115, x+594, y+215), "#164b82", "#dceaff")
    _panel(draw, (x+407, y+167, x+594, y+215), "#f9ea47", "#f9ea47", radius=7)
    _text(draw, stats["PRICE"], x+500, y+141, 175, 40, anchor="mm")
    _text(draw, f"{stats['OWNERSHIP']} OWNED", x+500, y+190, 175, 26, INK, "mm")
    _stat_cells(draw, x, y, player, detail)

    _panel(draw, (x+14, y+337, x+214, y+381), "#10405a", "#dceaff", radius=9)
    _panel(draw, (x+219, y+337, x+489, y+381), NAVY, "#dceaff", radius=9)
    _panel(draw, (x+494, y+337, x+608, y+381), FDR_COLORS[max(difficulties)], "#dceaff", radius=9)
    _text(draw, f"{int(stats['MINUTES']):,} SEASON MIN", x+114, y+359, 195, 25, anchor="mm")
    _text(draw, f"NEXT {opponents}", x+354, y+359, 257, 27, anchor="mm")
    _text(draw, "FDR " + "/".join(map(str, difficulties)), x+551, y+359, 102, 26, INK, "mm")


def render(report, snapshot, output, handles):
    """Render six verified picks in the supplied three-column, two-row layout."""
    canvas = Image.new("RGBA", (1920, 1080), WHITE)
    draw = ImageDraw.Draw(canvas)
    _gold_frame(draw, (14, 12, 1906, 133), radius=33)
    draw.polygon([(460, 17), (489, 17), (419, 126), (390, 126)], fill=GOLD)
    draw.polygon([(1499, 17), (1528, 17), (1458, 126), (1429, 126)], fill=GOLD)
    _brand(canvas, "fpl_vortex_full.png", (38, 25, 376, 117))
    _brand(canvas, "premier_league.png", (1530, 25, 1624, 117), (43, 0, 109, 80))
    _text(draw, "Premier", 1625, 56, 235, 37)
    _text(draw, "League", 1625, 93, 235, 37)
    _text(draw, "SIX DIFFERENTIALS", 955, 52, 920, 73, GOLD, "mm")
    _text(draw, f"GW{report.gw}  •  UNDER 10% OWNED  •  NEXT GAMEWEEK",
          955, 103, 920, 33, anchor="mm")

    detail_by_id = report.extra["details"]
    with ThreadPoolExecutor(max_workers=6) as workers:
        portraits = workers.map(official_portrait, (p["code"] for p in report.players))
        for index, (player, portrait) in enumerate(zip(report.players, portraits)):
            crest = local_badge(snapshot.teams[player["team"]])
            _card(canvas, draw, index, player, detail_by_id[str(player["id"])], snapshot, portrait, crest)

    _gold_frame(draw, (14, 983, 1906, 1065), radius=30)
    draw.line((990, 1000, 990, 1048), fill=GOLD, width=3)
    telegram, discord = handles
    _text(draw, "TELEGRAM", 41, 1024, 217, 37, GOLD)
    _text(draw, "t.me/" + telegram.removeprefix("@"), 276, 1024, 694, 38)
    _text(draw, "DISCORD", 1020, 1024, 194, 37, GOLD)
    _text(draw, discord, 1235, 1024, 348, 38)
    _text(draw, "@FPLVORTEXM", 1881, 1024, 293, 30, GOLD, "rm")
    temporary = output.with_suffix(".tmp.png")
    try:
        canvas.convert("RGB").save(temporary, "PNG", optimize=True)
        with Image.open(temporary) as check:
            check.verify()
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
