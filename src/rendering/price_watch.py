"""Price-watch-only graphic and official FPL transfer-pressure estimate."""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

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
    """Rank transfer pressure, not secret FPL thresholds or calibrated odds."""
    season = season_key(bootstrap)
    archive = json.loads(Path(history_path).read_text(encoding="utf-8"))
    if archive.get("schema_version") != 1 or not isinstance(archive.get("official_fpl_seasons"), dict):
        raise ValueError("Independent FPL archive unavailable")
    if archive["official_fpl_seasons"] and season not in archive["official_fpl_seasons"]:
        raise ValueError("Official fixture archive must be refreshed for this season")
    total = bootstrap.get("total_players")
    if type(total) is not int or total <= 0:
        raise ValueError("Official manager count unavailable")
    teams = {t["id"]: t for t in bootstrap["teams"]}
    players = bootstrap["elements"]
    if len({p["id"] for p in players}) != len(players):
        raise ValueError("Duplicate official player IDs")
    now = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
    if now.tzinfo is None:
        raise ValueError("Observation has no timezone")
    prior = state.get("price_snapshot", {})
    previous_at = state.get("price_snapshot_observed_at")
    comparable = False
    if previous_at and state.get("price_snapshot_season") == season:
        before = datetime.fromisoformat(previous_at.replace("Z", "+00:00"))
        comparable = before.tzinfo is not None and timedelta(0) < now-before <= timedelta(hours=48)
    rows, confirmed = [], []
    for p in players:
        club = teams.get(p.get("team"))
        cost, code = p.get("now_cost"), p.get("code")
        if not club or type(cost) is not int or cost <= 0 or type(code) is not int or code <= 0:
            continue
        if not p.get("web_name") or not club.get("code"):
            continue
        row = {"id": p["id"], "code": code, "name": p["web_name"],
               "club": club["name"], "club_code": club["code"], "cost": cost}
        old = prior.get(str(p["id"]), {})
        if comparable and old.get("code") == code and type(old.get("now_cost")) is int:
            delta = cost-old["now_cost"]
            if delta:
                confirmed.append({**row, "change_m": delta/10})
        bought, sold = p.get("transfers_in_event"), p.get("transfers_out_event")
        if any(type(v) is not int or v < 0 for v in (bought, sold)):
            continue
        try:
            owned = float(p["selected_by_percent"])
        except (KeyError, TypeError, ValueError):
            continue
        if not math.isfinite(owned) or not 0 < owned <= 100:
            continue
        net = bought-sold
        if abs(net) < 100:
            continue
        owners = max(1000, total*owned/100)
        rows.append({**row, "net": net, "pressure": round(net/owners*1000, 1)})
    rises = sorted((r for r in rows if r["net"] > 0), key=lambda r: (-r["pressure"], -r["net"], r["id"]))[:10]
    drops = sorted((r for r in rows if r["net"] < 0), key=lambda r: (r["pressure"], r["net"], r["id"]))[:10]
    if not rises and not drops:
        raise ValueError("No qualifying official transfer-pressure rows")
    return {"season": season, "observed_at": observed_at, "rises": rises, "drops": drops,
            "confirmed": confirmed, "confirmed_comparable": comparable}


def caption(report):
    def names(rows):
        return ", ".join(r["name"] for r in rows[:3]) or "None"
    rises, drops = names(report["rises"]), names(report["drops"])
    text = f"FPL PRICE WATCH | Transfer pressure\nRise watch: {rises}\nDrop watch: {drops}\nOfficial FPL data. Signals, not guaranteed price changes. #FPL #FPLVortex"
    if len(text) > 280:
        text = "FPL PRICE WATCH | Official FPL transfer pressure. Rise/drop watch is an estimate, not a guaranteed price change. #FPL #FPLVortex"
    return text


def official_media(row):
    code, club = row["code"], row["club_code"]
    portrait = assets._download_image(
        f"https://resources.premierleague.com/premierleague/photos/players/250x250/p{code}.png",
        assets._safe_name("fpl_player", code))
    badge = assets._download_image(
        f"https://resources.premierleague.com/premierleague/badges/100/t{club}.png",
        assets._safe_name("fpl_badge", club))
    return portrait, badge


def render_price_watch(report, destination, *, media=official_media, test_label=False):
    """Render the supplied two-column reference; no external graphic generator."""
    im = Image.new("RGB", SIZE, "#FFF0D8")
    d = ImageDraw.Draw(im)
    with Image.open(LOGO) as logo:
        paste_contain(im, logo.convert("RGBA"), (34, 24, 184, 96))
    d.text((205, 24), "PRICE CHANGE PREDICTIONS", font=font(50), fill=INK)
    stamp = datetime.fromisoformat(report["observed_at"].replace("Z", "+00:00")).astimezone(ZoneInfo("Europe/London"))
    d.text((208, 82), stamp.strftime("%A, %d %B %Y • %H:%M UK"), font=font(25), fill=INK)
    d.text((208, 115), "FPL transfer-pressure watch • not a calibrated probability", font=font(22, "regular"), fill=INK)
    if test_label:
        d.text((1880, 90), "TEST DATA", font=font(24), fill=RED, anchor="ra")
    for x, title, color, rows in ((24, "▲ PRICE RISES", GREEN, report["rises"]),
                                   (972, "▼ PRICE DROPS", RED, report["drops"])):
        d.rounded_rectangle((x, 157, x+924, 1018), radius=16, fill="white", outline="#C7BBA9", width=2)
        d.rounded_rectangle((x, 157, x+924, 214), radius=14, fill=color)
        d.text((x+20, 165), title, font=font(36), fill="white")
        d.text((x+102, 222), "PLAYER / CLUB", font=font(20), fill=INK)
        d.text((x+900, 222), "NET / 1K OWNERS", font=font(20), fill=INK, anchor="ra")
        for i, row in enumerate(rows):
            y = 255+75*i
            portrait, badge = media(row)
            if portrait is None or badge is None:
                raise ValueError(f"Official player portrait or club badge missing: {row['id']}")
            d.rounded_rectangle((x+10, y, x+914, y+69), radius=10, fill="#FFFFFF", outline="#D8D0C3", width=2)
            d.rectangle((x+10, y+1, x+17, y+68), fill=color)
            paste_contain(im, portrait, (x+24, y+4, x+98, y+66))
            name = row["name"]
            size = 31
            while size > 18 and d.textlength(name, font=font(size)) > 505:
                size -= 1
            d.text((x+106, y+3), name, font=font(size), fill=INK)
            paste_contain(im, badge, (x+106, y+39, x+132, y+64))
            d.text((x+139, y+41), f"{row['club']}  •  £{row['cost']/10:.1f}m", font=font(21), fill=INK)
            d.text((x+900, y+4), f"{row['pressure']:+,.1f}", font=font(34), fill=color, anchor="ra")
            d.text((x+900, y+43), f"GW net {row['net']:+,}", font=font(19, "regular"), fill=INK, anchor="ra")
        if not rows:
            d.text((x+25, 280), "No qualifying players", font=font(30), fill=INK)
    d.text((30, 1033), "FPL VORTEX  •  Official FPL API  •  Transfer pressure is a guide, not a guarantee  •  #FPL #FPLVortex", font=font(21), fill=INK)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_suffix(".tmp")
    im.save(temp, format="PNG")
    temp.replace(destination)
    return destination
