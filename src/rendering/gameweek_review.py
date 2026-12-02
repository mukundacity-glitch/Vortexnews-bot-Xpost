"""Render the personal FPL gameweek result and the submitted squad."""
from concurrent.futures import ThreadPoolExecutor

from PIL import Image, ImageDraw

from src.availability_roundup import official_portrait
from src.rendering.brand import REPO_ROOT, load_master_artwork
from src.rendering.layout import fit_font, paste_contain
from src.rendering.projected_goals import local_badge

SIZE = (1920, 1080)
WHITE, GOLD, MINT, MUTED = "#ffffff", "#f6d272", "#8cefcd", "#b6d4d0"
PANEL, EDGE = "#0a2828", "#2c6764"


def _text(draw, x, y, value, width, size, fill=WHITE, anchor="lm"):
    value = " ".join(str(value).split())
    face = fit_font(draw, value, width, max_size=size, min_size=19)
    if draw.textlength(value, font=face) > width:
        raise ValueError(f"Review label cannot fit: {value}")
    draw.text((x, y), value, font=face, fill=fill, anchor=anchor)


def _portrait_with_retry(code):
    try:
        return official_portrait(code)
    except ValueError:
        return official_portrait(code)


def render(review, output, *, portrait=_portrait_with_retry):
    canvas = load_master_artwork().resize(SIZE, Image.Resampling.LANCZOS).convert("RGBA")
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 0, 1580, 118), fill="#081d21")
    draw.rectangle((0, 118, 1920, 1080), fill="#051e20")
    with Image.open(REPO_ROOT / "assets/branding/fpl_vortex_full.png") as logo:
        paste_contain(canvas, logo.convert("RGBA"), (21, 8, 355, 110))
    draw.rounded_rectangle((355, 13, 1565, 105), radius=22, fill="#081d21", outline=EDGE, width=2)
    _text(draw, 960, 57, f"GW{review['gameweek']}  MY GAMEWEEK REVIEW", 1150, 53, GOLD, "mm")
    _text(draw, 38, 153, review["team"], 1844, 45)
    result = review["result"]
    tiles = (
        ("GW POINTS", result["points"], f"Average {review['average']}"),
        ("GW RANK", f"{result['rank']:,}", f"{result['total_points']:,} season points"),
        ("OVERALL RANK", f"{result['overall_rank']:,}", "First result" if review["rank_gain"] is None
         else f"{review['rank_gain']:+,} places"),
        ("BENCH POINTS", result["points_on_bench"], f"{result['event_transfers_cost']} transfer-hit points"),
    )
    for index, (label, value, detail) in enumerate(tiles):
        left = 38 + 466 * index
        draw.rounded_rectangle((left, 186, left+448, 332), radius=16, fill=PANEL, outline=EDGE, width=2)
        _text(draw, left+22, 217, label, 404, 26, MUTED)
        _text(draw, left+22, 264, value, 404, 55, GOLD)
        _text(draw, left+22, 306, detail, 404, 25, MINT)

    chip = "   •   CHIP " + review["chip"].upper() if review["chip"] else ""
    _text(draw, 38, 365, "FINAL SQUAD RETURNS   •   OFFICIAL FPL RESULTS" + chip, 1844, 28, MINT)
    with ThreadPoolExecutor(max_workers=6) as workers:
        photos = workers.map(portrait, [player["code"] for player in review["squad"]])
        crests = {}
        for index, (player, photo) in enumerate(zip(review["squad"], photos)):
            left = 38 + (index % 3) * 621
            top = 395 + (index // 3) * 118
            accent = GOLD if player["label"] == "CAPTAIN" else EDGE
            draw.rounded_rectangle((left, top, left+601, top+105), radius=13,
                                   fill=PANEL, outline=accent, width=2)
            paste_contain(canvas, photo, (left+8, top+5, left+111, top+100))
            club = player["club"]
            if club["id"] not in crests:
                crests[club["id"]] = local_badge(club)
            paste_contain(canvas, crests[club["id"]], (left+111, top+57, left+143, top+92))
            _text(draw, left+117, top+32, player["name"], 359, 35)
            _text(draw, left+152, top+76, club["short_name"] + " • " + player["label"], 345, 23, MUTED)
            bench = player["label"] == "BENCH"
            points = player["points"] if bench else player["contribution"]
            ink = MUTED if bench else GOLD if player["label"] == "CAPTAIN" else MINT
            _text(draw, left+582, top+51, f"{points} pts", 111, 30, ink, "rm")
    draw.line((38, 1013, 1882, 1013), fill=EDGE, width=2)
    _text(draw, 38, 1043, "OFFICIAL FPL DATA • FINALIZED GAMEWEEK", 1200, 25, MUTED)
    _text(draw, 1882, 1043, "@FPLVORTEXM", 400, 27, GOLD, "rm")

    temp = output.with_suffix(".tmp.png")
    try:
        canvas.convert("RGB").save(temp, "PNG", optimize=True)
        with Image.open(temp) as check:
            check.verify()
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)
