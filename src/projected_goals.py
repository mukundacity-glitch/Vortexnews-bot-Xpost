"""Validated fixture-grain projections; source labels never imply raw odds."""
import math
from datetime import timedelta
from statistics import median
from src.press_schedule import parse_time
from src.constants import CLUB_ALIASES


def club_key(value):
    s = str(value).strip().lower()
    if s in ("manchester united", "man utd", "man united"):
        s = "man united"
    if s in ("tottenham hotspur", "tottenham", "spurs"):
        s = "spurs"
    return CLUB_ALIASES.get(s, s).lower()


def finite(value, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError("invalid numeric source field")
    return float(value)


def fresh(value, now, max_age):
    stamp = parse_time(value)
    if not now - max_age <= stamp <= now + timedelta(minutes=5):
        raise ValueError("stale or future source timestamp")
    return stamp


def fixture_map(bootstrap, fixtures, event):
    teams = {t["id"]: t for t in bootstrap["teams"]}
    return {f["id"]: (f, teams[f["team_h"]], teams[f["team_a"]])
            for f in fixtures if f.get("event") == event and not f.get("finished")}


def sideline_rows(payload, bootstrap, fixtures, event, now, cfg):
    if not isinstance(payload, dict) or payload.get("gameweek") != event:
        raise ValueError("wrong Sideline gameweek")
    stamp = fresh(payload["generated_at"], now, timedelta(hours=cfg["max_model_age_hours"]))
    expected = fixture_map(bootstrap, fixtures, event)
    if not expected:
        raise ValueError("no upcoming fixtures")
    found = {}
    for raw in payload["rows"]:
        fid = raw["fixture_id"]
        if fid not in expected:
            continue
        f, home, away = expected[fid]
        if raw["gameweek"] != event or parse_time(raw["kickoff_time"]) != parse_time(f["kickoff_time"]):
            raise ValueError("fixture timestamp mismatch")
        if type(raw["was_home"]) is not bool:
            raise ValueError("invalid home/away flag")
        h, a = (raw["club"], raw["opponent"]) if raw["was_home"] else (raw["opponent"], raw["club"])
        if (club_key(h), club_key(a)) != (club_key(home["name"]), club_key(away["name"])):
            raise ValueError("fixture club mismatch")
        if raw.get("rates_source") != "odds":
            raise ValueError("non-market model row")
        row = {"fixture_id": fid, "kickoff_time": f["kickoff_time"], "home_id": home["id"], "away_id": away["id"],
               "home": home["name"], "away": away["name"],
               "goals_home": finite(raw["lambda_home"], 0, 10),
               "goals_away": finite(raw["lambda_away"], 0, 10),
               "cs_home": finite(raw["p_cs_home"], 0, 1),
               "cs_away": finite(raw["p_cs_away"], 0, 1)}
        if fid in found and found[fid] != row:
            raise ValueError("inconsistent repeated fixture")
        found[fid] = row
    if set(found) != set(expected):
        raise ValueError("incomplete fixture coverage")
    return {"source": "Sideline Quant", "url": "https://sidelinequant.com",
            "updated_at": stamp.isoformat(), "heading": "Market-Based Projections",
            "rows": list(found.values()), "raw_market": False}


def solio_check(payload, result, bootstrap, event, now, cfg):
    if not isinstance(payload, dict) or payload.get("gameweek") != event:
        return {"status": "unavailable", "matches": []}
    try:
        stamp = fresh(payload["generatedAt"], now, timedelta(hours=cfg["max_model_age_hours"]))
    except (ValueError, KeyError):
        return {"status": "stale", "matches": []}
    short = {t["id"]: t["short_name"] for t in bootstrap["teams"]}
    matches = {}
    for raw in payload.get("bestCleanSheets", []) + payload.get("bestAttackingFixtures", []):
        for row in result["rows"]:
            for side, other in (("home", "away"), ("away", "home")):
                if club_key(raw.get("team")) != club_key(row[side]):
                    continue
                fs = raw.get("fixtures", [])
                if len(fs) != 1 or fs[0].get("opponent") != short[row[other+"_id"]] or fs[0].get("isHome") != (side == "home"):
                    continue
                try:
                    goals = finite(raw["prGoalsFor"], 0, 10)
                    cs = finite(raw["csProb"], 0, 1)
                except (ValueError, KeyError):
                    continue
                matches[(row["fixture_id"], side)] = {
                    "fixture_id": row["fixture_id"], "side": side,
                    "goal_delta": abs(goals-row["goals_"+side]),
                    "cs_delta": abs(cs-row["cs_"+side])}
    values = list(matches.values())
    return {"status": "compared" if values else "no_matched_rows",
            "updated_at": stamp.isoformat(), "matches": values,
            "large_disagreement": any(v["goal_delta"] > 0.5 or v["cs_delta"] > 0.15 for v in values)}


def devig(prices):
    implied = [1 / finite(p, 1.001, 1000) for p in prices]
    total = sum(implied)
    return [p / total for p in implied]


def poisson(lam):
    p = math.exp(-lam)
    values = [p]
    for i in range(1, 31):
        p *= lam / i
        values.append(p)
    return values


def total_rate(over):
    lo, hi = 0., 15.
    for _ in range(60):
        mid = (lo+hi)/2
        p = 1-math.exp(-mid)*(1+mid+mid*mid/2)
        if p < over:
            lo = mid
        else:
            hi = mid
    return (lo+hi)/2


def home_rate(total, home_win):
    lo, hi = 0., total
    for _ in range(45):
        mid = (lo+hi)/2
        h, a = poisson(mid), poisson(total-mid)
        probability = sum(h[i]*sum(a[:i]) for i in range(1,len(h)))
        if probability < home_win:
            lo = mid
        else:
            hi = mid
    return (lo+hi)/2


def market_rows(payload, bootstrap, fixtures, event, now, cfg):
    expected = fixture_map(bootstrap, fixtures, event)
    result, stamps = [], []
    if not isinstance(payload, list) or not expected:
        raise ValueError("market feed unavailable")
    for fid, (f, h, a) in expected.items():
        games = [g for g in payload if club_key(g.get("home_team")) == club_key(h["name"])
                 and club_key(g.get("away_team")) == club_key(a["name"])
                 and abs((parse_time(g["commence_time"])-parse_time(f["kickoff_time"])).total_seconds()) <= 300]
        if len(games) != 1:
            raise ValueError("market fixture mismatch")
        estimates = []
        for book in games[0].get("bookmakers", []):
            markets = {m["key"]: m for m in book.get("markets", [])}
            try:
                stamp = min(fresh(markets[k]["last_update"], now,
                                  timedelta(minutes=cfg["max_market_age_minutes"])) for k in ("h2h","totals"))
                h2h = {club_key(o["name"]): o["price"] for o in markets["h2h"]["outcomes"]}
                totals = {o["name"]: o["price"] for o in markets["totals"]["outcomes"] if o.get("point")==2.5}
                home_win, draw, away_win = devig([h2h[club_key(h["name"])], h2h["draw"], h2h[club_key(a["name"])]])
                over = devig([totals["Over"],totals["Under"]])[0]
                total = total_rate(over)
                lh = home_rate(total, home_win)
                la = total-lh
                hp, ap = poisson(lh), poisson(la)
                implied_draw = sum(x*y for x,y in zip(hp,ap))
                if abs(implied_draw-draw) > .10 or abs(1-home_win-implied_draw-away_win) > .10:
                    continue
                estimates.append((lh,la,stamp))
            except (KeyError,ValueError,TypeError):
                continue
        if not estimates:
            raise ValueError("no fresh paired 1X2 and 2.5 totals markets")
        lh,la = median(x[0] for x in estimates),median(x[1] for x in estimates)
        stamps.extend(x[2] for x in estimates)
        result.append({"fixture_id":fid,"kickoff_time":f["kickoff_time"],"home_id":h["id"],"away_id":a["id"],"home":h["name"],"away":a["name"],
                       "goals_home":lh,"goals_away":la,"cs_home":math.exp(-la),"cs_away":math.exp(-lh)})
    return {"source":"The Odds API","url":"https://the-odds-api.com/","updated_at":min(stamps).isoformat(),
            "heading":"Live Market Odds","raw_market":True,"rows":result}


def injury_context(result, bootstrap, cfg):
    """Separate sensitivity estimate, not a market quote or a replacement of it.
    Risk is weighted by season minutes relative to the team's maximum minutes.
    Apply only to raw-market-derived rows; model inputs may already price injuries.
    """
    for row in result["rows"]:
        for side in ("home","away"):
            team = [p for p in bootstrap["elements"] if p.get("team")==row[side+"_id"]]
            max_minutes = max((p.get("minutes",0) or 0 for p in team),default=0)
            risk = 0.
            if max_minutes:
                for p in team:
                    if p.get("element_type") not in (1,2):
                        continue
                    weight = min(1., (p.get("minutes",0) or 0)/max_minutes)
                    if weight < .5:
                        continue
                    chance = p.get("chance_of_playing_next_round")
                    unavailable = 1. if p.get("status") in ("i","s","u") else (
                        1-finite(chance,0,100)/100 if chance is not None else 0.)
                    risk += weight*unavailable
            penalty = min(cfg["max_injury_lambda"],cfg["injury_risk_lambda"]*risk)
            row["risk_"+side] = penalty
            row["adjusted_cs_"+side] = row["cs_"+side]*math.exp(-penalty) if result["raw_market"] else None
    return result
