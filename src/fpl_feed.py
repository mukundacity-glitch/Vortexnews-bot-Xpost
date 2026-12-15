"""
FPL VORTEX — Official FPL Data Feed & Verification Module.

Handles all interactions with the fantasy.premierleague.com bootstrap-static API.
Caches data locally to prevent rate-limiting and provides robust player/club 
verification functions to enforce data integrity across the bot's logic.
"""

import json
import math
import os
import urllib.request
import re
import unicodedata
from pathlib import Path
from datetime import datetime, timezone
from src.constants import CLUB_ALIASES


try:
    FPL_CACHE_TTL_SECONDS = min(1800, max(60, int(os.getenv("FPL_CACHE_TTL_SECONDS", "1800"))))
except ValueError:
    FPL_CACHE_TTL_SECONDS = 1800


def _strip(s: str) -> str:
    """Lowercase + remove diacritics so 'Álvarez' matches 'alvarez', 'Guimarães' matches 'guimaraes'."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", str(s))
    return "".join(c for c in s if not unicodedata.combining(c)).lower().strip()

# Sort aliases by length for safe regex matching (longest first) to prevent partial word overrides
_SORTED_ALIASES = sorted(CLUB_ALIASES.keys(), key=len, reverse=True)

def resolve_club_key(name: str) -> str | None:
    """
    Resolves a raw string name into our standardized CLUB_ALIASES key.
    """
    if not name:
        return None
    
    n = _strip(name)
    for alias in _SORTED_ALIASES:
        if re.search(r'(?<![a-z])' + re.escape(alias) + r'(?![a-z])', n):
            return CLUB_ALIASES[alias]
    return None

def _valid_fpl_payload(data) -> bool:
    return bool(
        isinstance(data, dict)
        and isinstance(data.get("teams"), list) and data.get("teams")
        and isinstance(data.get("elements"), list) and data.get("elements")
    )


def _sync_squad_registry(data: dict | None) -> None:
    """Keep the closed-world squad allowlist in step with the feed.

    Done here rather than at each of the eight ``fetch_fpl_data()`` call sites so
    the registry can never drift out of sync with the roster it is built from —
    a stale registry silently narrows or widens what the bot may publish.
    """
    from src import squad_registry  # local: squad_registry reads this module

    squad_registry.refresh_registry(data)


def fetch_fpl_data() -> dict | None:
    """Fetch a fresh, schema-validated FPL registry and cache it atomically.

    A missing/corrupt/stale cache never weakens validation: if the official API
    cannot provide a valid payload, ``None`` is returned and V2 blocks publishing.
    """
    cache = Path("data/fpl_cache.json")
    now = datetime.now(timezone.utc).timestamp()
    if cache.exists() and 0 <= now - cache.stat().st_mtime < FPL_CACHE_TTL_SECONDS:
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if _valid_fpl_payload(data):
                _sync_squad_registry(data)
                return data
            print("  [FEED ERROR] FPL cache schema invalid, forcing re-fetch.")
        except (json.JSONDecodeError, OSError) as e:
            print(f"  [FEED ERROR] Cache unreadable, forcing re-fetch: {e}")

    try:
        req = urllib.request.Request(
            "https://fantasy.premierleague.com/api/bootstrap-static/",
            headers={"User-Agent": "FPLVortexBot/2.0"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if not _valid_fpl_payload(data):
            raise ValueError("official FPL payload missing teams/elements")
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(cache)
        _sync_squad_registry(data)
        return data
    except Exception as e:
        print(f"  [FEED ERROR] Failed syncing with FPL API: {e}")
        return None

def find_player_in_fpl(player_name: str, fpl_data: dict) -> dict | None:
    """
    Queries the FPL cache to return verified element token data.
    Uses progressive matching (Exact -> Multi-Token -> Web Name) to ensure high hit rates.
    """
    if not fpl_data or not player_name: 
        return None
        
    q = _strip(player_name)
    tokens = [t for t in re.split(r'[\s\-]+', q) if t]
    
    if not tokens: 
        return None
        
    for el in fpl_data.get("elements", []):
        web = _strip(el["web_name"])
        full = _strip(f"{el['first_name']} {el['second_name']}")
        
        # Priority 1: Exact match on full name or web name
        if q == full or q == web: 
            return el
            
        # Priority 2: All tokens found in the full name (e.g., 'Bruno' and 'Guimaraes')
        if len(tokens) >= 2 and all(re.search(r'(?<![a-z])' + re.escape(t) + r'(?![a-z])', full) for t in tokens):
            return el
            
        # Priority 3: Single token exactly matches the web name
        if len(tokens) == 1 and tokens[0] == web: 
            return el
            
    return None

def fpl_team_key(el: dict, fpl_data: dict) -> str | None:
    """
    Cross-references an FPL element's team ID against the master team list 
    to return our standardized FPL VORTEX club key.
    """
    if not el or not fpl_data: 
        return None
        
    team_id = el.get("team")
    for t in fpl_data.get("teams", []):
        if t.get("id") == team_id:
            raw_name = f"{t.get('name', '')} {t.get('short_name', '')}".lower()
            return resolve_club_key(raw_name)
            
    return None

def is_big_player(player_name: str, fpl_data: dict) -> bool:
    """
    Determines if a player is high-profile based on FPL cost (>= 6.5m) 
    or total points (>= 90). This logic acts as a relevance safety net.
    """
    el = find_player_in_fpl(player_name, fpl_data)
    if not el: 
        return False
        
    return el.get("now_cost", 0) >= 65 or el.get("total_points", 0) >= 90


# Copied from MY-FPL-DATA/dashboard.py (official FPL-only validation and form).
def num(v):
    try:
        n=float(v); return n if math.isfinite(n) else None
    except (TypeError,ValueError): return None

def validate_live(data,fixtures):
    nxt=[x for x in data['events'] if x.get('is_next')]; done=[x['id'] for x in data['events'] if x.get('finished')]
    if len(nxt)!=1 or len(data['teams'])!=20 or len(data['elements'])<100 or len(fixtures)<300: raise ValueError('Incomplete API or ambiguous upcoming GW; prior reports preserved')
    return nxt[0]['id'],max(done,default=0)

def team_form(teams,fixtures):
    rows=[]
    for tid,name in teams.items():
        games=sorted((f for f in fixtures if f.get('finished') and num(f.get('team_h_score')) is not None and num(f.get('team_a_score')) is not None and tid in (f['team_h'],f['team_a'])),key=lambda f:f.get('kickoff_time') or '',reverse=True)[:5]
        w=d=l=gf=ga=cs=0
        for f in games:
            a,b=(f['team_h_score'],f['team_a_score']) if tid==f['team_h'] else (f['team_a_score'],f['team_h_score']); gf+=a; ga+=b; w+=a>b; d+=a==b; l+=a<b; cs+=b==0
        rows.append([name,len(games),w,d,l,gf,ga,3*w+d,cs])
    return [[i+1,*r] for i,r in enumerate(sorted(rows,key=lambda r:(-r[7],-(r[5]-r[6]),-r[5],r[0])))]

# Copied from DO_NOT_DELETE.ipynb, model data collection cell.
def _season_stage_from_counts(completed_gameweeks, completed_fixtures=0):
    """Season stage contract used by the model and its validation gate."""
    completed_gameweeks = max(0, int(completed_gameweeks or 0))
    completed_fixtures = max(0, int(completed_fixtures or 0))
    if completed_fixtures == 0:
        return "PRESEASON"
    if completed_gameweeks <= 5:
        return "EARLY_SEASON"
    if completed_gameweeks >= 25:
        return "LATE_SEASON"
    return "IN_SEASON"


def fetch_analysis_snapshot():
    """Fetch fresh official FPL player and fixture data; reject incomplete snapshots.

    Intentionally bypass the publishing registry cache for time-sensitive analysis.
    No external news provider or Drive dependency.
    """
    base = "https://fantasy.premierleague.com/api/"

    def get(endpoint):
        request = urllib.request.Request(
            base + endpoint, headers={"User-Agent": "FPLVortexBot/2.0"}
        )
        with urllib.request.urlopen(request, timeout=25) as response:
            return json.loads(response.read().decode("utf-8"))

    bootstrap, fixtures = get("bootstrap-static/"), get("fixtures/")
    if not _valid_fpl_payload(bootstrap) or not isinstance(fixtures, list):
        raise ValueError("Incomplete official FPL data")
    next_gw, last_gw = validate_live(bootstrap, fixtures)
    teams = {team["id"]: team["name"] for team in bootstrap["teams"]}
    if len(teams) != 20 or len({p["id"] for p in bootstrap["elements"]}) != len(bootstrap["elements"]):
        raise ValueError("Duplicate official FPL identities")
    if any(p["team"] not in teams for p in bootstrap["elements"]):
        raise ValueError("Unmatched player team")
    if any(f["team_h"] not in teams or f["team_a"] not in teams for f in fixtures):
        raise ValueError("Unmatched fixture team")
    completed = sum(1 for f in fixtures if f.get("finished"))
    return {
        "bootstrap": bootstrap,
        "fixtures": fixtures,
        "next_gameweek": next_gw,
        "last_finished_gameweek": last_gw,
        "season_stage": _season_stage_from_counts(last_gw, completed),
        "team_form": team_form(teams, fixtures),
        "source": base,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }


MATCH_HISTORY_PATH = Path(__file__).resolve().parents[1] / "data" / "fpl_match_history.json"


def update_match_history(bootstrap, fixtures, path=MATCH_HISTORY_PATH):
    """Archive final official FPL scores locally, with season-scoped fixture IDs.

    Historical OpenFootball seed data is immutable and never fetched at runtime.
    A correction from the official FPL API replaces the matching season/fixture
    record. Incomplete or invalid input must not replace the saved archive.
    """
    if not _valid_fpl_payload(bootstrap) or not isinstance(fixtures, list) or len(fixtures) < 300:
        raise ValueError("Incomplete official season data")
    teams = {t["id"]: t for t in bootstrap["teams"]}
    if len(teams) != 20 or len({t["code"] for t in teams.values()}) != 20:
        raise ValueError("Incomplete or duplicate official team identities")
    first = [e for e in bootstrap["events"] if e.get("id") == 1]
    if len(first) != 1:
        raise ValueError("Missing first gameweek")
    deadline = datetime.fromisoformat(first[0]["deadline_time"].replace("Z", "+00:00"))
    if deadline.tzinfo is None:
        raise ValueError("Missing first gameweek timezone")
    year = deadline.year if deadline.month >= 7 else deadline.year - 1
    season = f"{year}-{(year + 1) % 100:02d}"
    path = Path(path)
    archive = json.loads(path.read_text(encoding="utf-8"))
    if (archive.get("schema_version") != 1
            or not isinstance(archive.get("historical_seasons"), dict)
            or not isinstance(archive.get("official_fpl_seasons"), dict)):
        raise ValueError("Invalid match archive; refusing to overwrite")
    all_ids = set()
    incoming = {}
    for f in fixtures:
        fid = f["id"]
        if type(fid) is not int or fid in all_ids:
            raise ValueError("Invalid or duplicate official fixture ID")
        all_ids.add(fid)
        h, a = teams[f["team_h"]], teams[f["team_a"]]
        if h["id"] == a["id"]:
            raise ValueError("Fixture has identical home and away teams")
        if f.get("finished") is not True:
            continue
        hs, aw = f.get("team_h_score"), f.get("team_a_score")
        if any(type(n) is not int or n < 0 for n in (hs, aw)):
            raise ValueError("Finished fixture lacks final score")
        kickoff = datetime.fromisoformat(f["kickoff_time"].replace("Z", "+00:00"))
        if kickoff.tzinfo is None:
            raise ValueError("Missing fixture timezone")
        incoming[str(fid)] = {
            "gameweek": f.get("event"), "kickoff_utc": kickoff.astimezone(timezone.utc).isoformat(),
            "home_code": h["code"], "away_code": a["code"],
            "home": h["name"], "away": a["name"],
            "home_goals": hs, "away_goals": aw,
        }
    existing = archive["official_fpl_seasons"].get(season, {})
    if not isinstance(existing, dict) or not isinstance(existing.get("matches", {}), dict):
        raise ValueError("Invalid archived season")
    saved = existing.get("matches", {})
    if not set(saved).issubset(incoming):
        raise ValueError("Official response omits previously finished fixtures")
    if season in archive["official_fpl_seasons"] and saved == incoming:
        return {"season": season, "finished": len(saved), "changed": False}
    archive["official_fpl_seasons"][season] = {"source": "Official FPL API", "matches": incoming}
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(archive, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temp.replace(path)
    return {"season": season, "finished": len(incoming), "changed": True}


def refresh_match_history():
    """Daily maintenance; no odds credits and no third-party runtime calls."""
    from urllib.request import Request, urlopen

    def get(endpoint):
        request = Request("https://fantasy.premierleague.com/api/" + endpoint,
                          headers={"User-Agent": "FPLVortexBot/2.0"})
        with urlopen(request, timeout=25) as response:
            return json.loads(response.read().decode("utf-8"))

    return update_match_history(get("bootstrap-static/"), get("fixtures/"))


def finalized_gameweek(event, matches):
    """Require official results validation and every assigned fixture finished."""
    return (event.get("finished") is True and event.get("data_checked") is True
            and bool(matches) and all(fixture.get("finished") is True for fixture in matches))
