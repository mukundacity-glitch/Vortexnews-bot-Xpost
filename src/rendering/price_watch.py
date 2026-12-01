"""Price-watch-only graphic from official FPL data."""
from __future__ import annotations

import io
import json
import math
from datetime import datetime, timedelta, timezone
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
    """Prefer official predictions and show observed transfers during calibration."""
    season = season_key(bootstrap)
    archive = json.loads(Path(history_path).read_text(encoding="utf-8"))
    if archive.get("schema_version") != 1 or not isinstance(archive.get("official_fpl_seasons"), dict):
        raise ValueError("Independent FPL archive unavailable")
    if archive["official_fpl_seasons"] and season not in archive["official_fpl_seasons"]:
        raise ValueError("Official fixture archive must be refreshed for this season")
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
    rows, transfers, confirmed = [], [], []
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
        transfers_in, transfers_out = p.get("transfers_in_event"), p.get("transfers_out_event")
        if (not p.get("has_temporary_code") and type(transfers_in) is int
                and type(transfers_out) is int and min(transfers_in, transfers_out) >= 0
                and transfers_in != transfers_out):
            transfers.append({**row, "net_transfers": transfers_in - transfers_out})
        if p.get("price_change_calibrating") is not False or p.get("has_temporary_code"):
            continue
        lock = p.get("price_change_locked_until")
        if lock:
            try:
                locked_until = datetime.fromisoformat(lock.replace("Z", "+00:00"))
                if locked_until.tzinfo is None or locked_until > now:
                    continue
            except (TypeError, ValueError):
                continue
        projections = p.get("price_change_projections")
        if not isinstance(projections, list):
            continue
        next_update = [v for v in projections if isinstance(v, dict) and v.get("offset") == 0]
        if len(next_update) != 1:
            continue
        v = next_update[0]
        try:
            target = float(v["projected_percent"])
            progress = float(p["price_change_percent"])
            likelihood = v["likelihood"]
        except (KeyError, ValueError, TypeError):
            continue
        if (not math.isfinite(target) or not math.isfinite(progress)
                or type(likelihood) is not int or not -5 <= likelihood <= 5
                or target == 0 or target*likelihood <= 0):
            continue
        label = {5: "Very Likely", 4: "Likely", 3: "Possible", 2: "Possible", 1: "Low"}[abs(likelihood)]
        rows.append({**row, "target": target, "progress": progress,
                     "likelihood": likelihood, "label": label})
    mode = "predictions" if rows else "transfers"
    if mode == "transfers":
        if not transfers:
            raise ValueError("No official FPL price projections or net transfer activity available")
        rows = transfers
    metric = "target" if mode == "predictions" else "net_transfers"
    rises = sorted((r for r in rows if r[metric] > 0), key=lambda r: (-r[metric], r["id"]))
    drops = sorted((r for r in rows if r[metric] < 0), key=lambda r: (r[metric], r["id"]))
    return {"season": season, "observed_at": observed_at, "rises": rises, "drops": drops,
            "mode": mode, "confirmed": confirmed, "confirmed_comparable": comparable}


def caption(report):
    def names(rows):
        return ", ".join(r["name"] for r in rows[:3]) or "None"
    rises, drops = names(report["rises"]), names(report["drops"])
    if report["mode"] == "transfers":
        header = "FPL PRICE WATCH | Gameweek net transfers"
        footer = "Official FPL data. No official price predictions available. #FPL #FPLVortex"
        text = f"{header}\nNet in: {rises}\nNet out: {drops}\n{footer}"
        return text if len(text) <= 280 else f"{header}\n{footer}"
    text = f"FPL PRICE WATCH | Official predictions\nRise watch: {rises}\nDrop watch: {drops}\nOfficial FPL predictor. Targets are not guaranteed price changes. #FPL #FPLVortex"
    if len(text) > 280:
        text = "FPL PRICE WATCH | Official FPL price-change predictor. Targets are a guide, not guaranteed changes. #FPL #FPLVortex"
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
    # never substitutes another identity. Refill the top ten from the ranked list.
    selected = {}
    for side in ("rises", "drops"):
        ready = []
        for row in report[side]:
            portrait, badge = media(row)
            if portrait is not None and badge is not None:
                ready.append((row, portrait, badge))
                if len(ready) == 10:
                    break
        if report[side] and not ready:
            raise ValueError(f"Official player portrait or club badge missing for every {side} candidate")
        selected[side] = ready
    predictions = report["mode"] == "predictions"
    im = Image.new("RGB", SIZE, "#FFF0D8")
    d = ImageDraw.Draw(im)
    with Image.open(LOGO) as logo:
        paste_contain(im, logo.convert("RGBA"), (34, 24, 184, 96))
    heading = "PRICE CHANGE PREDICTIONS" if predictions else "FPL PRICE WATCH"
    d.text((205, 24), heading, font=font(50), fill=INK)
    stamp = datetime.fromisoformat(report["observed_at"].replace("Z", "+00:00")).astimezone(ZoneInfo("Europe/London"))
    d.text((208, 82), stamp.strftime("%A, %d %B %Y • %H:%M UK"), font=font(25), fill=INK)
    subtitle = ("Official FPL next-update predictions • target progress, not probability" if predictions
                else "Official FPL gameweek transfer activity • no price predictions available")
    d.text((208, 115), subtitle, font=font(22, "regular"), fill=INK)
    if test_label:
        d.text((1880, 90), "TEST DATA", font=font(24), fill=RED, anchor="ra")
    rise_title, drop_title = ("▲ PRICE RISES", "▼ PRICE DROPS") if predictions else ("▲ NET TRANSFERS IN", "▼ NET TRANSFERS OUT")
    for x, title, color, rows in ((24, rise_title, GREEN, selected["rises"]),
                                   (972, drop_title, RED, selected["drops"])):
        d.rounded_rectangle((x, 157, x+924, 1018), radius=16, fill="white", outline="#C7BBA9", width=2)
        d.rounded_rectangle((x, 157, x+924, 214), radius=14, fill=color)
        d.text((x+20, 165), title, font=font(36), fill="white")
        d.text((x+102, 222), "PLAYER / CLUB", font=font(20), fill=INK)
        if predictions:
            d.text((x+655, 222), "LIKELIHOOD", font=font(20), fill=INK, anchor="ma")
        d.text((x+900, 222), "PREDICTION" if predictions else "NET TRANSFERS", font=font(20), fill=INK, anchor="ra")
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
            if predictions:
                d.rounded_rectangle((x+555, y+17, x+755, y+52), radius=17,
                                    fill="#D8F2E5" if color == GREEN else "#F9DFE5")
                d.text((x+655, y+34), row["label"], font=font(21), fill=color, anchor="mm")
                d.text((x+900, y+4), "TARGET %", font=font(17), fill=INK, anchor="ra")
                d.text((x+900, y+27), f"{abs(row['target']):.1f}%", font=font(33), fill=color, anchor="ra")
            else:
                d.text((x+900, y+13), f"{row['net_transfers']:+,}", font=font(33), fill=color, anchor="ra")
        if not rows:
            d.text((x+25, 280), "No qualifying players", font=font(30), fill=INK)
    note = "Predictions may change" if predictions else "Net transfers are for the current gameweek"
    d.text((30, 1033), f"FPL VORTEX  •  Official FPL API  •  {note}  •  #FPL #FPLVortex", font=font(21), fill=INK)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_suffix(".tmp")
    im.save(temp, format="PNG")
    temp.replace(destination)
    report["rises"] = [row for row, _, _ in selected["rises"]]
    report["drops"] = [row for row, _, _ in selected["drops"]]
    return destination
