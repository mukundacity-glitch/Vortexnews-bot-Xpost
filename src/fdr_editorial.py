"""Evidence-based FDR captions: verified numerical facts and a concise decision takeaway."""
from collections import defaultdict
from datetime import datetime, timedelta
from math import isfinite
from statistics import mean
from zoneinfo import ZoneInfo
import re

ET = ZoneInfo("America/New_York")
DISCOVERY = {"03": "FPLTips", "04": "FPLTransfers", "05": "FPLCaptaincy"}


def stamp(s):
    value = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("Missing evidence timezone")
    return value


def current_gw(payload, now):
    candidates = [e["id"] for e in payload["events"] if not e.get("finished")
                  and e.get("deadline_time") and stamp(e["deadline_time"]) > now]
    if not candidates or not 1 <= min(candidates) <= 38:
        raise ValueError("No upcoming official deadline")
    return min(candidates)


def code(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Z]{2,4}", value):
        raise ValueError("Invalid official team code")
    return value


def number(value, lo, hi):
    if type(value) not in (int, float) or not isfinite(value) or not lo <= value <= hi:
        raise ValueError("Invalid forecast metric")
    return value


def facts(board, payload, market, weeks, now):
    gw = current_gw(payload, now)
    if payload.get("execution_mode") != "live" or payload.get("preview_gw") != gw:
        raise ValueError("FDR generation no longer matches the upcoming deadline")
    clubs = {t["id"]: code(t["short_name"]) for t in payload["teams"]}
    if len(clubs) != 20:
        raise ValueError("Incomplete team roster")
    if board == "05":
        if market.get("gameweek") != gw or market.get("covered", 0) <= 0:
            raise ValueError("No current market evidence")
        accepted = [m for m in market["matches"] if m.get("estimate") is not None]
        if len(accepted) != market["covered"] or not all(
                timedelta(0) <= now - stamp(m["quote_as_of"]) <= timedelta(hours=18)
                for m in accepted):
            raise ValueError("Missing or stale market quote evidence")
        ranked = [(number(r["goals"], 0, 30), number(r["cs"], 0, 1), clubs[r["team_id"]], r["fixtures"])
                  for r in market["rows"] if r.get("goals") is not None and r.get("cs") is not None]
        if not ranked:
            raise ValueError("No fully covered market teams")
        attack = max(ranked, key=lambda r: (r[0], r[2]))
        defence = max(ranked, key=lambda r: (r[1], r[2]))
        fixture_note = f" ({attack[3]} games)" if attack[3] != 1 else ""
        return gw, (f"{attack[2]} lead covered teams with {attack[0]:.2f} projected goals{fixture_note}. "
                    f"{defence[2]} lead clean-sheet odds ({defence[1]:.0%} per match). "
                    f"Market: {len(accepted)}/{len(market['matches'])} fixtures.")
    if board == "04":
        expected = [w for w in sorted(payload["gameweeks"]) if gw <= w < gw + 6]
        if weeks != expected:
            raise ValueError("Six-GW board no longer matches the deadline horizon")
        groups = defaultdict(list)
        for r in payload["rows"]:
            if r["gameweek"] in weeks and not r.get("finished") and not r.get("started"):
                groups[r["team_id"]].append(r)
        ranked = []
        for tid, rows in groups.items():
            rating = mean(number(r["overall_fdr"], 0, 10) for r in rows)
            goals = sum(number(r["projected_goals"], 0, 15) for r in rows)
            cs = sum(number(r["cs_probability"], 0, 1) for r in rows)
            ranked.append((rating, clubs[tid], goals, cs, len(rows)))
        if not ranked:
            raise ValueError("No six-GW projections")
        rating, club, goals, cs, count = min(ranked)
        return gw, (f"GW{gw}-{weeks[-1]}: {club} lead on avg FDR ({rating:.2f}). "
                    f"{goals:.2f} projected goals, {cs:.2f} expected clean sheets in {count} games.")
    if board != "03":
        raise ValueError("Unknown board")
    generation = stamp(payload["generated_at_utc"]).astimezone(ET)
    cutoff = datetime.combine(generation.date() + timedelta(days=1), datetime.min.time(), ET)
    queue = defaultdict(dict)
    events = {e["id"]: e for e in payload["events"]}
    for r in payload["rows"]:
        if (r.get("finished") or r.get("started") or events.get(r["gameweek"], {}).get("finished")
                or not r.get("kickoff")):
            continue
        at = stamp(r["kickoff"])
        if at >= cutoff:
            queue[clubs[r["team_id"]]][("PL", str(r["fixture_id"]))] = at
    for e in payload.get("supplemental_schedule", {}).get("events", []):
        at = stamp(e["start_utc"])
        if at < cutoff or e["type"] in {"BREAK", "INTERNATIONAL"}:
            continue
        for c in set(e["team_codes"]) & set(clubs.values()):
            queue[c][(e["type"], str(e["id"]))] = at
    gaps = []
    for c, matches in queue.items():
        selected = sorted((at, kind, ident) for (kind, ident), at in matches.items())[:6]
        for a, b in zip(selected, selected[1:]):
            gap = (b[0] - a[0]).total_seconds() / 3600
            if 0 < gap < 336:
                gaps.append((gap, c, len(selected), a[0].astimezone(ET).strftime("%d %b").lstrip("0"),
                             b[0].astimezone(ET).strftime("%d %b").lstrip("0")))
    if not gaps:
        raise ValueError("No verified competition recovery interval")
    gap, club, count, first, last = min(gaps)
    return gw, (f"{club} have a {gap:.1f}h kickoff gap ({first}-{last}) across their "
                f"next {count} known club fixtures. Shortest dated gap on this board.")


def render(board, payload, market, weeks, now):
    from src.editorial_copy import compose
    gw, fact = facts(board, payload, market, weeks, now)
    advice={
        "03":"If you're buying from a congested side, favour secure minutes and keep bench cover.",
        "04":"Shortlist their nailed assets and compare the six-GW gain against your current squad.",
        "05":"Use the odds to shortlist captains and defenders; check individual minutes before locking in."
    }[board]
    return compose(fact,advice,["#FPL",f"#GW{gw}",f"#{DISCOVERY[board]}"])
