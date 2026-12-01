"""Conservative adapter for public FPL Tilt pre-match reports.

An article is a reported source, not official FPL fact. No estimate is
promoted to confirmed; previous-match remarks are not completion evidence.
"""
import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from src.constants import CLUB_ALIASES


def norm(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value).lower()).strip()


def team_key(value):
    name = norm(value)
    return CLUB_ALIASES.get(name, name)


def parse_reports(html, bootstrap, fixtures, source_url):
    if urlparse(source_url).hostname != "fpltilt.com":
        raise ValueError("unexpected report source")
    soup = BeautifulSoup(html, "html.parser")
    title = soup.find("h1", string=re.compile(r"Gameweek\s+\d+\s+press conferences", re.I))
    if title is None:
        return []
    event = int(re.search(r"Gameweek\s+(\d+)", title.get_text()).group(1))
    # Match club headings to both the official names and shared club aliases.
    team_names = {}
    for team in bootstrap.get("teams", []):
        for name in (team.get("name"), team.get("short_name")):
            if name:
                team_names[team_key(name)] = team["id"]
    event_fixtures = [f for f in fixtures if f.get("event") == event]
    rows = []
    for heading in soup.find_all("h3"):
        club_id = team_names.get(team_key(heading.get_text(" ", strip=True)))
        if club_id is None:
            continue
        match = [f for f in event_fixtures if club_id in (f["team_h"], f["team_a"])]
        if len(match) != 1:
            continue
        # Read only until next club or fixture heading, even when nested.
        text_parts = []
        for node in heading.next_elements:
            if getattr(node, "name", None) in ("h2", "h3"):
                break
            if getattr(node, "name", None) == "p":
                text_parts.append(node.get_text(" ", strip=True))
        text = " ".join(text_parts)
        # Explicit upcoming-match phrasing is required. The source does not
        # expose exact conference start times: leave them null.
        report = next((p for p in text_parts if re.search(
            r"said at .*?press conference.*?before", p, re.I)), None)
        if not report or re.search(r"post.match|said after|previous match", report, re.I):
            continue
        if "no press conference reported yet" in text.lower():
            continue
        rows.append({"fixture_id": match[0]["id"], "team_id": club_id,
                     "status": "done", "scheduled_at_utc": None,
                     "source_url": source_url,
                     "summary": None,
                     "note": "Reported pre-match conference; exact start and facts not independently verified"})
    return rows
