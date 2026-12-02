"""Build a provisional daily draft lineup from official FPL data and receipts."""
from datetime import datetime, timedelta, time

from src.central_scheduler import ET
from src.draft_release import DAILY_LIMIT, MIN_GAP
from src.fpl_feed import num
from src.market_odds import _utc

SLOTS = (time(8), time(10), time(11, 30), time(14, 45), time(17), time(19, 30), time(21, 30))
TOPICS = (
    ("Gameweek Recap", "Team Form", "Player Radar", "Transfer Watch", "Budget Picks", "Price Watch", "Fixture Watch"),
    ("Fixture Watch", "Budget Defenders", "Player Radar", "Wildcard Watch", "Midfield Picks", "Price Watch", "Forward Picks"),
    ("Fixture Watch", "One to Watch", "Player Radar", "Six Differentials", "Captaincy Watch", "Price Watch", "Budget Picks"),
    ("Captaincy Shortlist", "Defensive Picks", "Player Radar", "Transfer Watch", "Differential Spotlight", "Price Watch", "Bench Picks"),
    ("Deadline Checklist", "Fixture Watch", "Captaincy Shortlist", "Transfer Watch", "Budget Picks", "Price Watch", "Deadline Reminder"),
    ("Matchday Preview", "Players to Watch", "Player Radar", "Matchday Takeaways", "Standout Player", "Price Watch", "Weekend Talking Points"),
    ("Matchday Preview", "Players to Watch", "Player Radar", "Matchday Takeaways", "Standout Player", "Price Watch", "Gameweek Talking Points"),
)
REPORT_TITLES = {
    "press": "Press Conference Team News",
    "projected_pre": "Projected Goals & Clean Sheets",
    "projected_after": "Projected Goals & Clean Sheets",
    "availability_after": "Injury & Availability Roundup",
    "availability_28h": "Injury & Availability Roundup",
    "players": "Players to Consider",
    "manager_review": "My Gameweek Review",
    "wildcard": "Wildcard Fixture Intelligence",
    "radar": "Player Radar",
    "price": "Confirmed Price Changes",
    "six_differentials": "Six Differentials",
}
PLAYER_TOPICS = {
    "Players to Watch": ("form", "FPL form", None, None, None),
    "Standout Player": ("event_points", "current gameweek FPL points", None, None, None),
    "One to Watch": ("form", "FPL form", None, None, None),
    "Transfer Watch": ("transfers_in_event", "transfers in this gameweek", None, None, None),
    "Budget Picks": ("points_per_game", "FPL points per game", None, 55, None),
    "Bench Picks": ("total_points", "FPL season points", None, 45, None),
    "Budget Defenders": ("points_per_game", "FPL points per game", 2, 50, None),
    "Defensive Picks": ("points_per_game", "FPL points per game", 2, None, None),
    "Midfield Picks": ("points_per_game", "FPL points per game", 3, None, None),
    "Forward Picks": ("points_per_game", "FPL points per game", 4, None, None),
    "Captaincy Watch": ("ep_next", "official next-GW expected points", None, None, None),
    "Captaincy Shortlist": ("ep_next", "official next-GW expected points", None, None, None),
    "Differential Spotlight": ("form", "FPL form", None, None, 10),
    "Most Selected": ("selected_by_percent", "% selected", None, None, None),
    "Top FPL Scorers": ("total_points", "FPL season points", None, None, None),
    "Goal Threat": ("goals_scored", "league goals", None, None, None),
    "Assist Leaders": ("assists", "FPL assists", None, None, None),
}
BACKUPS = ("Fixture Watch", "Team Form", "Most Selected", "Top FPL Scorers", "Goal Threat", "Assist Leaders")


def players_caption(topic, elements):
    metric, label, position, max_cost, max_owned = PLAYER_TOPICS[topic]
    rows = []
    for player in elements:
        value = num(player.get(metric))
        cost = num(player.get("now_cost"))
        owned = num(player.get("selected_by_percent"))
        if (value is None or value <= 0 or not cost or player.get("status") != "a"
            or (position and player["element_type"] != position)
            or (max_cost and cost > max_cost)
            or (max_owned and (owned is None or owned >= max_owned))):
            continue
        rows.append((value, player["id"], player["web_name"], cost))
    rows.sort(key=lambda row: (-row[0], row[1]))
    return ", ".join(f"{name} ({value:g}, £{cost / 10:.1f}m)" for value, _, name, cost in rows[:3]) + (
        f". Ranked by {label}." if rows else ""
    )


def nominations(snapshot, now):
    bootstrap = snapshot["bootstrap"]
    teams = {team["id"]: team["short_name"] for team in bootstrap["teams"]}
    fixtures = [row for row in snapshot["fixtures"] if row.get("kickoff_time")]
    upcoming = sorted((row for row in fixtures if _utc(row["kickoff_time"]) > now),
                      key=lambda row: (_utc(row["kickoff_time"]), row["id"]))
    finished = sorted(
        (row for row in fixtures if row.get("finished") and row.get("event")
         and row.get("team_h_score") is not None and row.get("team_a_score") is not None),
        key=lambda row: (_utc(row["kickoff_time"]), row["id"]), reverse=True,
    )
    matchups = ", ".join(f"{teams[row['team_h']]} v {teams[row['team_a']]}" for row in upcoming[:4])
    today_fixtures = [row for row in upcoming if _utc(row["kickoff_time"]).astimezone(ET).date()
                        == now.astimezone(ET).date()]
    today_matchups = ", ".join(
        f"{teams[row['team_h']]} v {teams[row['team_a']]}" for row in today_fixtures[:4]
    )
    scores = ", ".join(
        f"{teams[row['team_h']]} {row['team_h_score']}–{row['team_a_score']} {teams[row['team_a']]}"
        for row in finished[:4]
    )
    event = next((event for event in bootstrap["events"] if _utc(event["deadline_time"]) > now), None)
    for topic in sorted(set().union(*TOPICS, BACKUPS)):
        if topic in PLAYER_TOPICS:
            detail = players_caption(topic, bootstrap["elements"])
        elif topic == "Fixture Watch":
            detail = f"Next fixtures: {matchups}." if matchups else ""
        elif topic == "Matchday Preview":
            detail = f"Today's upcoming matches: {today_matchups}." if today_matchups else ""
        elif topic == "Wildcard Watch":
            best = [name for _, name, games, *stats in snapshot["team_form"] if games and stats[-1] >= 2][:3]
            detail = f"Defences with at least two clean sheets in their last five: {', '.join(best)}." if best else ""
        elif topic in {"Matchday Takeaways", "Gameweek Recap"}:
            detail = f"Latest final scores: {scores}." if scores else ""
        elif topic in {"Gameweek Talking Points", "Weekend Talking Points"}:
            detail = ""
            if finished:
                gameweek = finished[0]["event"]
                matches = [row for row in finished if row["event"] == gameweek]
                goals = sum(row["team_h_score"] + row["team_a_score"] for row in matches)
                shutouts = sum(int(row["team_h_score"] == 0) + int(row["team_a_score"] == 0) for row in matches)
                detail = (f"GW{gameweek} so far: {goals} goals and {shutouts} clean sheets "
                          f"across {len(matches)} finished matches.")
        elif topic == "Team Form":
            best = [row for row in snapshot["team_form"] if row[2] == 5][:3]
            detail = ", ".join(f"{row[1]} {row[8]} pts" for row in best)
            if detail:
                detail += " over the last five completed matches."
        elif topic in {"Deadline Checklist", "Deadline Reminder"} and event:
            deadline = _utc(event["deadline_time"]).astimezone(ET)
            action = ("Review your captain and bench order." if topic == "Deadline Checklist"
                      else "Check that any planned transfers are confirmed.")
            detail = f"GW{event['id']} deadline: {deadline:%a %I:%M %p %Z}. {action}"
        else:
            continue
        caption = f"{topic} | {detail} #FPL"
        if detail and sum(1 if ch.isascii() else 2 for ch in caption) <= 280:
            yield topic, caption


def report_kind(key):
    head, _, tail = key.rpartition(":")
    return head if head in {"radar", "price", "six_differentials"} else tail


def build_lineup(snapshot, receipts, now):
    """Supplement actual reservations without changing or creating any of them."""
    day = now.astimezone(ET).date()
    entries = []
    reserved_times = []
    for key, receipt in receipts.items():
        if receipt.get("release_status") != "reserved":
            continue
        when = _utc(receipt["scheduled_for"]).astimezone(ET)
        reserved_times.append(when)
        kind = report_kind(key)
        if when.date() == day and kind in REPORT_TITLES:
            entries.append((when, {"title": REPORT_TITLES[kind], "draft_key": key}))
    occupied_titles = {entry["title"] for _, entry in entries}
    candidates = dict(nominations(snapshot, now))
    used_captions = set()
    for slot, requested in zip(SLOTS, TOPICS[day.weekday()]):
        if len(entries) >= DAILY_LIMIT:
            break
        when = datetime.combine(day, slot, ET)
        if any(abs(when - reserved) < MIN_GAP for reserved in reserved_times):
            continue
        for topic in (requested, *BACKUPS, *TOPICS[day.weekday()]):
            caption = candidates.get(topic)
            if not caption or topic in occupied_titles:
                continue
            facts = caption.partition(" | ")[2]
            if facts in used_captions:
                continue
            entry = {"title": topic, "caption": caption}
            if topic != requested:
                entry["fills_slot_for"] = requested
            entries.append((when, entry))
            occupied_titles.add(topic)
            used_captions.add(facts)
            break
    return {
        "date": day.isoformat(), "timezone": str(ET), "target_count": DAILY_LIMIT,
        "data_observed_at": snapshot.get("fetched_at"), "mode": "provisional_drafts", "x_posts": 0,
        "slots": [{**entry, "time": when.isoformat()} for when, entry in sorted(entries, key=lambda row: row[0])],
    }
