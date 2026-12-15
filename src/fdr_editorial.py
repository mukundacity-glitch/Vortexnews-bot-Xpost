"""Evidence-based FDR captions: exactly 276-279 ASCII characters and three tags."""
from collections import defaultdict
from datetime import datetime, timedelta
from itertools import product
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


HOOKS = {
    "03": ("My rotation watch:", "My minutes watch:", "Fixture congestion:", "My squad planning:", "My fixture watch:"),
    "04": ("My transfer radar:", "My six-GW plan:", "My fixture targets:", "My transfer plan:", "Planning ahead:"),
    "05": ("My market read:", "My morning market:", "My captaincy radar:", "Today's market:", "My deadline watch:"),
}
ADVICE = {
    "03": ("I'd prioritise secure starters over rotation punts.",
           "I'd check minutes before committing to a crowded run.",
           "I'd avoid assuming every first-choice player starts.",
           "I'd favour nailed assets when fixtures pile up.",
           "I'd check manager updates before making a transfer.",
           "I'd weigh minutes risk alongside the league fixture.",
           "I'd use this to identify teams with rotation risk.",
           "I'd favour players with more secure expected minutes.",
           "I'd assess rotation risk before buying into a good fixture."),
    "04": ("I'd use this run to target nailed starters.",
           "I'd favour regular starters over short-term punts.",
           "I'd shortlist their attackers and compare minutes.",
           "I'd plan transfers over six deadlines, not one.",
           "I'd target secure minutes before chasing form.",
           "I'd compare price and minutes before buying in.",
           "I'd use this to plan transfers rather than chase points.",
           "I'd look at attackers and defenders with secure starts.",
           "I'd prioritise sustained upside over last week's points."),
    "05": ("I'd shortlist captains and defenders from these numbers.",
           "I'd pair the odds with expected minutes before buying.",
           "I'd compare captaincy upside with reliable minutes.",
           "I'd target secure starters in the strongest attacks.",
           "I'd check team news before locking the captaincy.",
           "I'd use the odds to compare my captaincy options.",
           "I'd weigh attacking upside against likely minutes.",
           "I'd use this as a shortlist, then check team news.",
           "I'd compare the odds with minutes and ownership."),
}
FOLLOW = (
    "Keep a playable bench.", "Wait for team news.", "Avoid unnecessary hits.",
    "Check expected minutes.", "Protect your rank.", "Think beyond one GW.",
    "Don't chase last week's points.", "Review the bench too.",
    "Compare price and minutes.", "Use the data, not the hype.",
    "Make each transfer count.", "Don't force a transfer.",
    "Check the deadline first.", "No need to rush a move.",
    "Look for a route to points.", "Plan your moves carefully.",
    "Keep an eye on late flags.", "Avoid a rushed transfer.",
    "Don't ignore the bench.", "Assess the risk first.",
    "Compare your alternatives.", "Make the captaincy count.",
    "Check the likely starting XI.", "Leave room to adapt.",
    "Choose upside with minutes.", "Think about your squad.",
    "Keep an eye on availability.", "Don't ignore minutes risk.",
    "Consider the opportunity cost.", "Look beyond the headline.",
)
CONTEXT = {
    "03": ("", "A league fixture alone doesn't tell the whole story.",
           "Fixture congestion can change a player's appeal even when the FDR looks good.",
           "Kickoff gaps are a rotation clue, not a prediction of the starting XI.",
           "Compare the full club calendar with your bench cover before the deadline."),
    "04": ("", "A good fixture run is only valuable if the player gets enough minutes.",
           "Projected goals and clean sheets are expectations, not guaranteed returns.",
           "Compare the whole fixture run with the cost of your proposed transfer.",
           "A strong run across several deadlines is more useful than one favourable match."),
    "05": ("", "These are market-implied expectations, not guaranteed FPL points.",
           "The strongest team projection isn't automatically the best individual captain.",
           "The market helps identify team upside; minutes determine who can benefit.",
           "Clean-sheet odds matter for defenders, but price and minutes matter too."),
}
CLOSE = (
    "", " What's your move?", " Who makes your XI?", " Who are you targeting?",
    " Who gets your armband?", " What's your priority?", " Who would you back?",
    " Are you holding or buying?", " Who's on your watchlist?", " What's your plan?",
    " Who starts for you?", " Where would you invest?", " Who are you watching?",
)


def render(board, payload, market, weeks, now):
    gw, fact = facts(board, payload, market, weeks, now)
    tags = f"#FPL #GW{gw} #{DISCOVERY[board]}"
    day = now.astimezone(ET).date().toordinal()
    # Full, independently meaningful clauses only; never pad with spaces or cut facts.
    options = []
    # Keep the numerical claim immutable. Vary complete natural clauses,
    # including shorter standalone alternatives and optional source context.
    hooks = HOOKS[board] + ("", f"GW{gw} watch:", f"My GW{gw} read:")
    followups = ("",) + FOLLOW + (
        "Rank gains need minutes.", "Secure starts matter.", "Minutes matter.",
        "Check your bench cover.", "Compare the latest team news.",
        "I'd hold a transfer if the upside is marginal.",
        "I'd rather roll a transfer than force a marginal move.",
        "Good team numbers don't guarantee individual returns.",
        "I'd balance the ceiling against the risk of an early substitution.",
    )
    contexts = CONTEXT[board] + ("Compare the alternatives first.",
        "This is a shortlist, not a guarantee of points.",
        "I'd use the board to compare upside and risk.",
        "A secure starter with upside is worth more than an uncertain punt.",
        "I'd take the fixture context into account before making any changes.")
    for hook, advice, follow, context, close in product(hooks, ADVICE[board], followups, contexts, CLOSE):
        if board != "05" and ("armband" in close or "captaincy" in follow):
            continue
        body = " ".join(part for part in (hook, fact, advice, follow, context, close.strip(), tags) if part)
        if body.isascii() and 276 <= len(body) <= 279:
            options.append(body)
            if len(options) >= 128:
                break
    if not options:
        raise ValueError("No evidence-led caption fits 276-279 characters")
    return options[day % len(options)]
