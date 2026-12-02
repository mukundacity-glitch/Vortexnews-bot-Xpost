"""Price-watch-only graphic from official FPL data."""
from __future__ import annotations

import io
import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from PIL import Image, ImageDraw

from src.fpl_feed import MATCH_HISTORY_PATH
from src.rendering import assets
from src.rendering.layout import font, paste_contain

LOGO = Path(__file__).resolve().parents[2] / "assets/branding/fpl_vortex_full.png"
SIZE = (1920, 1080)
GREEN, RED, INK = "#008751", "#BC2043", "#17202A"


def season_key(bootstrap):
    events = [e for e in bootstrap.get("events", []) if e.get("id") == 1]
    if len(events) != 1:
        raise ValueError("Official season identity unavailable")
    date = datetime.fromisoformat(events[0]["deadline_time"].replace("Z", "+00:00"))
    if date.tzinfo is None:
        raise ValueError("Season deadline has no timezone")
    year = date.year if date.month >= 7 else date.year - 1
    return f"{year}-{(year+1)%100:02d}"


def price_report(bootstrap, state, observed_at, history_path=MATCH_HISTORY_PATH):
    """Compare same-season official prices from two independently saved snapshots."""
    season = season_key(bootstrap)
    archive = json.loads(Path(history_path).read_text(encoding="utf-8"))
    if archive.get("schema_version") != 1 or not isinstance(archive.get("official_fpl_seasons"), dict):
        raise ValueError("Independent FPL archive unavailable")
    if archive["official_fpl_seasons"] and season not in archive["official_fpl_seasons"]:
        raise ValueError("Official fixture archive must be refreshed for this season")
    teams = {team["id"]: team for team in bootstrap["teams"]}
    players = bootstrap["elements"]
    if not players or len({player["id"] for player in players}) != len(players):
        raise ValueError("Official FPL player identities missing or duplicated")
    now = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
    if now.tzinfo is None:
        raise ValueError("Observation has no timezone")

    comparable = False
    prior = state.get("price_snapshot", {})
    previous_at = state.get("price_snapshot_observed_at")
    if previous_at and state.get("price_snapshot_season") == season:
        before = datetime.fromisoformat(previous_at.replace("Z", "+00:00"))
        if before.tzinfo is None or now <= before:
            raise ValueError("Saved price observation must precede the current snapshot")
        comparable = now-before <= timedelta(hours=48)

    confirmed = []
    if comparable:
        for player in players:
            old = prior.get(str(player["id"]), {})
            previous_cost = old.get("now_cost")
            cost = player.get("now_cost")
            code = player.get("code")
            if (player.get("has_temporary_code") or type(code) is not int or code <= 0
                    or old.get("code") != code or type(cost) is not int or cost <= 0
                    or type(previous_cost) is not int or previous_cost <= 0 or previous_cost == cost):
                continue
            club = teams.get(player.get("team"))
            if not club or not club.get("code") or not player.get("web_name"):
                raise ValueError("Missing official identity for a confirmed price change")
            confirmed.append({"id": player["id"], "code": code, "name": player["web_name"],
                              "club": club["name"], "club_code": club["code"], "cost": cost,
                              "old_cost": previous_cost, "change_m": (cost-previous_cost)/10})
    rises = sorted((row for row in confirmed if row["change_m"] > 0),
                   key=lambda row: (-row["change_m"], row["name"], row["id"]))
    drops = sorted((row for row in confirmed if row["change_m"] < 0),
                   key=lambda row: (row["change_m"], row["name"], row["id"]))
    return {"season": season, "observed_at": observed_at, "rises": rises, "drops": drops,
            "mode": "confirmed", "confirmed": confirmed, "confirmed_comparable": comparable}


def caption(report):
    def names(rows):
        return ", ".join(row["name"] for row in rows[:3]) or "None"

    header = "FPL CONFIRMED PRICE CHANGES"
    footer = "Official FPL prices • #FPL #FPLVORTEX"
    rises, drops = report["rises"], report["drops"]
    text = f"{header}\nRises ({len(rises)}): {names(rises)}\nFalls ({len(drops)}): {names(drops)}\n{footer}"
    if len(text) > 280:
        return f"{header}\n{len(rises)} rises, {len(drops)} falls\n{footer}"
    return text


def _official_asset(kind, code):
    """Use the current official FPL CDN, with only same-ID official fallbacks."""
    cache = assets._safe_name("price_" + kind, code)
    if cache.exists():
        try:
            with Image.open(cache) as im:
                return im.convert("RGBA")
        except OSError:
            cache.unlink(missing_ok=True)
    base = "https://resources.premierleague.com/"
    if kind == "player":
        urls = [f"{base}premierleague25/photos/players/110x140/{code}.png",
                f"{base}premierleague/photos/players/110x140/p{code}.png"]
    else:
        urls = [f"{base}premierleague/badges/100/t{code}.png",
                f"{base}premierleague/badges/70/t{code}.png",
                f"{base}premierleague25/badges/{code}.svg"]
    for url in urls:
        try:
            response = requests.get(url, timeout=(4, 8), headers={"User-Agent": "FPLVortexRenderer/1.0"})
            response.raise_for_status()
            raw = response.content
            if len(raw) > 2000000:
                continue
            if url.endswith(".svg"):
                import cairosvg
                raw = cairosvg.svg2png(bytestring=raw, output_width=100, output_height=100)
            with Image.open(io.BytesIO(raw)) as src:
                image = src.convert("RGBA")
            if min(image.size) < 10:
                continue
            image.save(cache, format="PNG")
            return image
        except (requests.RequestException, OSError, ValueError, ImportError):
            continue
    return None


def official_media(row):
    return _official_asset("player", row["code"]), _official_asset("club", row["club_code"])


def render_price_watch(report, destination, *, media=official_media, test_label=False):
    """Render the supplied two-column reference; no external graphic generator."""
    # Render only rows with the correct player and club assets. Missing media
    # never substitutes another identity. Require every player shown in the graphic and caption.
    selected = {}
    for side in ("rises", "drops"):
        ready = []
        for row in report[side][:10]:
            portrait, badge = media(row)
            if portrait is None or badge is None:
                raise ValueError(f"Official portrait or club badge missing for player {row['id']}")
            ready.append((row, portrait, badge))
        selected[side] = ready
    im = Image.new("RGB", SIZE, "#FFF0D8")
    d = ImageDraw.Draw(im)
    with Image.open(LOGO) as logo:
        paste_contain(im, logo.convert("RGBA"), (34, 24, 184, 96))
    heading = "CONFIRMED PRICE CHANGES"
    d.text((205, 24), heading, font=font(50), fill=INK)
    stamp = datetime.fromisoformat(report["observed_at"].replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
    d.text((208, 82), stamp.strftime("%A, %d %B %Y • %I:%M %p %Z"), font=font(25), fill=INK)
    subtitle = "Official FPL prices compared with the prior verified observation"
    d.text((208, 115), subtitle, font=font(22, "regular"), fill=INK)
    if test_label:
        d.text((1880, 90), "TEST DATA", font=font(24), fill=RED, anchor="ra")
    rise_title, drop_title = "▲ PRICE RISES", "▼ PRICE FALLS"
    for x, title, color, rows in ((24, rise_title, GREEN, selected["rises"]),
                                   (972, drop_title, RED, selected["drops"])):
        d.rounded_rectangle((x, 157, x+924, 1018), radius=16, fill="white", outline="#C7BBA9", width=2)
        d.rounded_rectangle((x, 157, x+924, 214), radius=14, fill=color)
        d.text((x+20, 165), title, font=font(36), fill="white")
        d.text((x+102, 222), "PLAYER / CLUB", font=font(20), fill=INK)
        d.text((x+680, 222), "OLD PRICE", font=font(20), fill=INK, anchor="ma")
        d.text((x+900, 222), "CHANGE", font=font(20), fill=INK, anchor="ra")
        for i, (row, portrait, badge) in enumerate(rows):
            y = 255+75*i
            d.rounded_rectangle((x+10, y, x+914, y+69), radius=10, fill="#FFFFFF", outline="#D8D0C3", width=2)
            d.rectangle((x+10, y+1, x+17, y+68), fill=color)
            paste_contain(im, portrait, (x+24, y+4, x+98, y+66))
            name = row["name"]
            size = 31
            while size > 18 and d.textlength(name, font=font(size)) > 420:
                size -= 1
            d.text((x+106, y+3), name, font=font(size), fill=INK)
            paste_contain(im, badge, (x+106, y+39, x+132, y+64))
            d.text((x+139, y+41), f"{row['club']}  •  £{row['cost']/10:.1f}m", font=font(21), fill=INK)
            d.text((x+680, y+30), f"£{row['old_cost']/10:.1f}m", font=font(28), fill=INK, anchor="mm")
            sign = "+" if row["change_m"] > 0 else "−"
            d.text((x+900, y+13), f"{sign}£{abs(row['change_m']):.1f}m", font=font(33), fill=color, anchor="ra")
        if not rows:
            d.text((x+25, 280), "No confirmed changes", font=font(30), fill=INK)
    note = "Largest changes shown first"
    d.text((30, 1033), f"FPL VORTEX  •  Official FPL API  •  {note}  •  @FPLVORTEXM", font=font(21), fill=INK)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_suffix(".tmp")
    im.save(temp, format="PNG")
    temp.replace(destination)
    return destination
