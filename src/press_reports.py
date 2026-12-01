"""Conservative public pre-match source adapters; no unverified news claims."""
import re
import unicodedata
from datetime import datetime, timezone
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from src.constants import CLUB_ALIASES
from src.press_schedule import parse_time


def norm(value):
    value = unicodedata.normalize("NFKD", str(value))
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def team_key(value):
    name = norm(value)
    return CLUB_ALIASES.get(str(value).lower(), CLUB_ALIASES.get(name, name))


def parse_reports(html, bootstrap, fixtures, source_url):
    if urlparse(source_url).hostname != "fpltilt.com":
        raise ValueError("unexpected report source")
    soup = BeautifulSoup(html, "html.parser")
    title = next((h.get_text(" ", strip=True) for h in soup.find_all("h1")
                  if re.search(r"Gameweek\s+\d+\s+press conferences", h.get_text(), re.I)), "")
    if not title:
        return []
    event = int(re.search(r"Gameweek\s+(\d+)", title, re.I).group(1))
    team_names = {}
    for team in bootstrap.get("teams", []):
        for name in (team.get("name"), team.get("short_name")):
            if name:
                team_names[team_key(name)] = team["id"]
    event_fixtures = [f for f in fixtures if f.get("event") == event]
    rows = []
    for heading in soup.find_all("h3"):
        club_id = team_names.get(team_key(heading.get_text(" ", strip=True)))
        parent = heading.find_previous("h2")
        if club_id is None or not parent:
            continue
        # Tie the article section to both official clubs AND the date, not only
        # a gameweek number that can recur in another season.
        parts = parent.get_text(" ", strip=True).split(",", 1)
        sides = re.split(r"\s+v(?:s\.?)?\s+", parts[0], flags=re.I)
        if len(parts) != 2 or len(sides) != 2:
            continue
        ids = [team_names.get(team_key(s)) for s in sides]
        match = [f for f in event_fixtures
                 if [f["team_h"], f["team_a"]] == ids and club_id in ids and f.get("kickoff_time")]
        if len(match) != 1:
            continue
        kickoff = parse_time(match[0]["kickoff_time"]).astimezone(ZoneInfo("Europe/Paris"))
        date_label = f"{kickoff.day} {kickoff:%b}"
        if not re.search(r"\b" + re.escape(date_label) + r"\b", parts[1], re.I):
            continue
        text_parts = []
        for node in heading.next_elements:
            if getattr(node, "name", None) in ("h2", "h3"):
                break
            if getattr(node, "name", None) == "p":
                text_parts.append(node.get_text(" ", strip=True))
        text = " ".join(text_parts)
        report = next((p for p in text_parts if re.search(
            r"said at .*?press conference.*?before", p, re.I)), None)
        if not report or re.search(r"post.match|said after|previous match", report, re.I):
            continue
        if "no press conference reported yet" in text.lower():
            continue
        manager, report_day = None, None
        for p in text_parts[:3]:
            found = re.fullmatch(r"(.+?),\s+\w+\s+(\d{1,2}\s+[A-Za-z]+)", p)
            if found:
                try:
                    date = datetime.strptime(found.group(2) + f" {kickoff.year}", "%d %B %Y").date()
                    if 0 <= (kickoff.date() - date).days <= 7:
                        manager, report_day = found.group(1), date.isoformat()
                except ValueError:
                    pass
        if not manager:
            continue
        rows.append({"fixture_id": match[0]["id"], "team_id": club_id,
                     "status": "done", "scheduled_at_utc": None,
                     "source_url": source_url, "manager": manager, "report_day": report_day,
                     "summary": None,
                     "note": "Reported pre-match conference; actual start and facts not independently verified"})
    return rows


def attach_published_times(html, article_url, rows, event_ids):
    """Match an explicitly dated FFS daily list to unique reported managers.

    Scheduled start is not actual start. Only attach to a same-day completed
    report already bound to an official fixture. A corrected time overrides
    the original. Unknown/ambiguous entries remain null.
    """
    parsed = urlparse(article_url)
    if parsed.hostname not in ("fantasyfootballscout.co.uk", "www.fantasyfootballscout.co.uk"):
        return rows
    match = re.match(r"/(\d{4})/(\d{2})/(\d{2})/", parsed.path)
    if not match:
        return rows
    try:
        day = datetime(*map(int, match.groups())).date()
    except ValueError:
        return rows
    soup = BeautifulSoup(html, "html.parser")
    heading = next((h for h in soup.find_all(["h1", "h2"])
                    if re.search(r"gameweek\s+\d+\s+team news", h.get_text(), re.I)), None)
    if not heading:
        return rows
    event = int(re.search(r"gameweek\s+(\d+)", heading.get_text(), re.I).group(1))
    if event not in event_ids:
        return rows
    section = next((h for h in soup.find_all(["h2", "h3"])
                    if "press conference times" in h.get_text().lower()), None)
    if not section:
        return rows
    lines = []
    for node in section.next_elements:
        if getattr(node, "name", None) in ("h2", "h3"):
            break
        if getattr(node, "name", None) == "p":
            lines.extend(node.get_text("\n", strip=True).splitlines())
    regular = re.compile(r"(\d{1,2}(?:[.:]\d{2})?\s*(?:am|pm))\s*[–—-]\s*([^\n]+)", re.I)
    correction = re.compile(r"\*?\s*(.+?)\s+is now at\s+(\d{1,2}(?:[.:]\d{2})?\s*(?:am|pm))", re.I)
    times = {}
    corrections = {}
    for line in lines:
        if m := regular.search(line):
            times[norm(m.group(2).split("https://")[0])] = m.group(1)
        if m := correction.fullmatch(line.strip()):
            corrections[norm(m.group(1))] = m.group(2)
    times.update(corrections)
    for row in rows:
        if row.get("report_day") != day.isoformat() or row.get("scheduled_at_utc"):
            continue
        manager = norm(row.get("manager", ""))
        matches = [(key, clock) for key, clock in times.items()
                   if key and (manager == key or manager.endswith(" " + key))]
        if len(matches) != 1:
            continue
        key, clock = matches[0]
        owners = [other for other in rows if other.get("report_day") == day.isoformat()
                  and (norm(other.get("manager", "")) == key or
                       norm(other.get("manager", "")).endswith(" " + key))]
        if len(owners) != 1:
            continue
        try:
            clock = clock.lower().replace(" ", "").replace(".", ":")
            if ":" not in clock:
                clock = clock[:-2] + ":00" + clock[-2:]
            local = datetime.combine(day, datetime.strptime(clock, "%I:%M%p").time(),
                                     tzinfo=ZoneInfo("Europe/London"))
            row["scheduled_at_utc"] = local.astimezone(timezone.utc).isoformat()
            row["schedule_source_url"] = article_url
            row["actual_start_verified"] = False
        except ValueError:
            continue
    return rows
