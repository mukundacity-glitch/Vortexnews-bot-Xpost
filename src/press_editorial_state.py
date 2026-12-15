"""Read existing source-linked editorial state; no new publisher scraping."""
from datetime import datetime, timedelta
from unicodedata import normalize
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
import re
import requests
from src.routine_policy import stamp

URL = "https://raw.githubusercontent.com/mukundacity-glitch/Telegram-Bot/main/state/matchday_press.json"
UK = ZoneInfo("Europe/London")
ALIASES = {
    "manutd": ("manchesterunited", "manunited"),
    "mancity": ("manchestercity",),
    "spurs": ("tottenhamhotspur", "tottenham"),
    "nottmforest": ("nottinghamforest",),
    "brighton": ("brightonandhovealbion", "brightonhovealbion"),
    "coventry": ("coventrycity",), "hull": ("hullcity",),
    "ipswich": ("ipswichtown",), "leeds": ("leedsunited",),
    "newcastle": ("newcastleunited",), "westham": ("westhamunited",),
    "wolves": ("wolverhamptonwanderers",), "leicester": ("leicestercity",),
    "sheffieldutd": ("sheffieldunited",),
}
def key(text):
    return re.sub(r"[^a-z0-9]", "", normalize("NFKD", str(text)).casefold())

def reports(raw, board, now):
    """Same season/GW, observed before deadline, with dated attribution."""
    dl = stamp(board["deadline"])
    local = dl.astimezone(UK)
    year = local.year if local.month >= 7 else local.year - 1
    edition = raw.get(f"{year}:GW{board['gw']}", {})
    if not isinstance(edition, dict) or now >= dl:
        return {}
    clubs = {key(c["club"]): c["club"] for c in board["clubs"]}
    for short, variants in ALIASES.items():
        match = next((clubs[k] for k in (short, *variants) if k in clubs), None)
        if match:
            clubs.update({k: match for k in (short, *variants)})
    result = {}
    lower = max(dl-timedelta(days=4), now-timedelta(hours=72))
    try:
        checked = stamp(edition["schedule_checked"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return {}
    if not lower <= checked <= now:
        return {}
    days = edition.get("timetable", {})
    if not isinstance(days, dict):
        return {}
    for day, record in sorted(days.items()):
        try:
            date = datetime.fromisoformat(day).replace(tzinfo=UK)
            url = record["url"]
            parsed = urlsplit(url)
            if not lower <= date <= now or date.date() > checked.astimezone(UK).date():
                continue
            if parsed.scheme != "https" or parsed.username or parsed.password or parsed.hostname not in {"fantasyfootballscout.co.uk", "www.fantasyfootballscout.co.uk"}:
                continue
            if not re.search(r"gameweek-"+str(board["gw"])+r"(?:-|/|$)", parsed.path):
                continue
            for line in record.get("summary", []):
                if not isinstance(line, str):
                    continue
                name, sep, note = line.partition(":")
                club = clubs.get(key(name))
                note = " ".join(note.split())
                if not club or not sep or not note or len(note)>240 or re.search(r"coming soon|updates? to follow|awaiting|^t[bc]d?$", note, re.I):
                    continue
                result[club] = {"note":note, "date":day, "source":"Fantasy Football Scout", "url":url}
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return result

def load(board, now, session=requests):
    try:
        rsp = session.get(URL, timeout=(3, 8), headers={"User-Agent":"FPL-Vortex editorial state reader"}, allow_redirects=False, stream=True)
        with rsp:
            rsp.raise_for_status()
            if rsp.status_code != 200:
                raise ValueError("Unexpected state response")
            body = bytearray()
            for chunk in rsp.iter_content(65536):
                body.extend(chunk)
                if len(body)>1_000_000:
                    raise ValueError("Press state exceeds size bound")
        import json
        raw=json.loads(body)
        if not isinstance(raw,dict):
            raise ValueError("Invalid press state")
        return reports(raw,board,now)
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(f"::warning::Press summary unavailable ({type(exc).__name__}); official FPL fallback")
        return {}
