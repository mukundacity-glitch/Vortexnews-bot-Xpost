import os
import re
import json
import hashlib
import difflib
import random
import argparse
import asyncio
import subprocess
from datetime import datetime, timezone, timedelta
from pathlib import Path
from collections import Counter

# Connected to Core Engines & Ground Truth Caches
from src.fpl_feed import fetch_fpl_data, find_player_in_fpl, fpl_team_key
from src.squad_registry import is_known_player, resolve_player
from src.renderer import (
    club_color_emojis,
    create_transfer_image,
    create_injury_image,
    image_is_blank,
)
from src.rendering import MasterGraphicRenderer
from src.parser import extract_story_fallback, detect_historical, passes_safety_gate, _clean_source_text
from src.entity_guard import is_postable_player, is_staff_subject, staff_role_of, staff_action_of
from src import confidence as _conf
from src import direction as _direction
from src.verifier import reset_x_search_health, x_search_health
from src.rejection_log import log_rejection
from src.x_delivery import UnconfirmedPostError, create_tweet_confirmed
from src.buffer_x import BufferX, BufferError, BufferRejected, BufferDeferred, NOT_BEFORE as BUFFER_X_CUTOFF
from src.buffer_x import receipt as buffer_x_receipt
from src.availability_receipts import published_updates, update_id
from src import fotmob_confirmed, official_news
from src.verification.models import EventStatus, EventType
from types import SimpleNamespace
from requests import RequestException
from src.verification import (
    RuntimeUnavailable as V2RuntimeUnavailable,
    VerificationDecision as V2VerificationDecision,
    VerificationRuntime,
)
from src.verification.card import create_verified_card
from src.verification.config import VerificationConfig as V2VerificationConfig
from src.verification.reported_transfer_gate import is_reported_transfer
from src.verification.source_registry import SourceRegistry as V2SourceRegistry
from src.verification.consensus import normalize_fact as _normalize_verified_fact
from src.constants import (
    POSTED_FILE,
    PENDING_DIR,
    POSTED_DIR,
    JOURNALISTS,
    OFFICIAL_ACCOUNTS,
    OFFICIAL_INJURY_ACCOUNTS,
    ELITE_TRUSTED,
    TRUSTED_MEDIA,
    MANAGER_SURNAMES,
    CLUB_ALIASES,
    FPL_LOGO_IDS,
    CLUB_HASHTAG_MAP,
    STRONG_OFFICIAL_CUES,
    TRANSFER_CONFIRM_CUES,
)

# Use one tested runtime patch for news and tactical publishers.
from src.twikit_runtime import apply_twikit_transaction_patch
apply_twikit_transaction_patch()

from twikit import Client

# ── SECRETS ──────────────────────────────────────────────────────────────
X_AUTH_TOKEN = (os.getenv("X_AUTH_TOKEN") or "").strip()
X_CT0_TOKEN = (os.getenv("X_CT0_TOKEN") or "").strip()
# Posting cookies fall back to the read-only pair so the scheduled workflow can
# stay hands-off with a single maintained X cookie set. Dedicated posting
# secrets still win when provided.
X_POST_AUTH_TOKEN = (os.getenv("X_POST_AUTH_TOKEN") or X_AUTH_TOKEN or "").strip()
X_POST_CT0_TOKEN = (os.getenv("X_POST_CT0_TOKEN") or X_CT0_TOKEN or "").strip()

# Set once by main(); post_item uses the same verified decision ledger that
# authorized the draft. A missing runtime always blocks live publication.
_VERIFICATION_RUNTIME = None

def _env_int(name, default):
    """Read an int env var, falling back to default for unset OR empty values.
    (An unset GitHub Actions Variable is passed through as an empty string.)"""
    raw = (os.getenv(name) or "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        print(f"[CONFIG] {name}={raw!r} is not an int — using default {default}.")
        return default


def _env_flag(name, default=False):
    """Read a boolean env var. Unset or empty falls back to ``default``.

    GitHub passes an unconfigured repository Variable through as an empty
    string, so "" must mean "not configured" rather than "false".
    """
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


# ── DRY RUN ──────────────────────────────────────────────────────────────
# The scheduled workflow runs bare `python main.py`, so before this switch
# existed there was no way to exercise the full pipeline without publishing to
# X. DRY_RUN runs everything — ingest, verify, rank, render — and stops at the
# publish call. Default is live, matching the behaviour this replaces; set the
# repository Variable DRY_RUN=true to hold the bot without disabling it.
DRY_RUN = _env_flag("DRY_RUN", default=False)

# ── PATHS ────────────────────────────────────────────────────────────────
# Shared state paths come from src.constants so every pipeline stage uses the
# same committed ledger and queue directories.
RUN_STATUS_FILE = Path("data/last_run_status.json")
DRAFTS_DIR = Path("fpl_drafts")
for d in (PENDING_DIR, POSTED_DIR, Path("logos"), Path("players"), DRAFTS_DIR):
    d.mkdir(parents=True, exist_ok=True)

# Bump this string whenever extraction/validation logic changes.
# It auto-clears the 'extracted' cache so old tweets re-run through new code.
_LOGIC_VER = "2026-08-02-verification-engine-v2"

# Tier sets are compared on a normalised (alphanumeric-only) form so feed
# names like "BBC_Sport" / "Sky Sports" match their canonical handles
# ("bbcsport", "skysports") instead of silently dropping to tier 0.
def _norm_handle(h: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (h or "").lower())

_OFFICIAL_N = {_norm_handle(h) for h in OFFICIAL_ACCOUNTS}
_ELITE_N = {_norm_handle(h) for h in ELITE_TRUSTED}
_TRUSTED_N = {_norm_handle(h) for h in TRUSTED_MEDIA}
_OFFICIAL_INJURY_N = {_norm_handle(h) for h in OFFICIAL_INJURY_ACCOUNTS}

def source_tier(handle: str) -> int:
    h = _norm_handle(handle)
    if h in _OFFICIAL_N: return 1
    if h in _ELITE_N: return 2
    if h in _TRUSTED_N: return 3
    return 0

# Retained local variables required for cache wiring fallback
_SORTED_ALIASES = sorted(CLUB_ALIASES.keys(), key=len, reverse=True)
CLUB_WORD_FRAGMENTS: set = set()

NATIONALITY_ADJECTIVES = {
    "english", "french", "german", "spanish", "italian", "portuguese", "dutch",
    "brazilian", "argentinian", "belgian", "croatian", "danish", "swedish",
    "norwegian", "scottish", "welsh", "irish", "austrian", "swiss", "polish",
    "ukrainian", "turkish", "greek", "serbian", "canadian", "american", "mexican",
    "japanese", "korean", "senegalese", "nigerian", "ghanaian", "moroccan",
    "egyptian", "cameroonian", "colombian", "uruguayan", "chilean", "australian",
    "algerian", "tunisian", "ivorian", "congolese", "zambian",
}
POSITION_WORDS = {
    "goalkeeper", "defender", "midfielder", "striker", "winger",
    "forward", "keeper", "playmaker", "captain", "international",
}

# ── CLUBS_CACHE WIRING ───────────────────────────────────────────────────
CLUB_NAME_SET = set()
CLUB_HASHTAGS = {}
PL_CLUB_NAMES = set()
def resolve_club_key(name: str):
    if not name: return None
    # Canonical keys already use underscores (e.g. "Man_City", from this
    # function's own prior output -- see to_key/from_key assignment via
    # resolve_club_key(...) elsewhere in this file). Aliases are written
    # with spaces ("man city"), so without this normalisation this
    # function is not idempotent: feeding its own canonical output back
    # in (exactly what a downstream lookup on an already-resolved
    # to_key/from_key does) would silently fail to match and return None.
    n = name.replace("_", " ").lower()
    for alias in _SORTED_ALIASES:
        if re.search(r'(?<![a-z])' + re.escape(alias) + r'(?![a-z])', n):
            return CLUB_ALIASES[alias]
    return None

def init_club_data():
    global CLUB_NAME_SET, CLUB_HASHTAGS, PL_CLUB_NAMES
    CLUB_HASHTAGS = CLUB_HASHTAG_MAP.copy()
    PL_CLUB_NAMES = set(CLUB_ALIASES.keys())
    CLUB_NAME_SET = set(CLUB_HASHTAGS.keys()) | set(CLUB_ALIASES.keys())
    _build_club_word_fragments()
    print(f"[CLUBS] Loaded {len(PL_CLUB_NAMES)} clubs from CLUB_ALIASES.")
def _build_club_word_fragments():
    SKIP = {"fc", "the", "de", "af", "sc", "if", "bk", "ac", "as", "vv",
            "rb", "al", "el", "cf", "sk", "fk", "and", "du", "us"}
    for name in (set(CLUB_ALIASES.keys()) | CLUB_NAME_SET):
        for word in re.split(r'[\s\-&]+', name):
            w = word.lower().strip("'")
            if w and w not in SKIP and len(w) >= 3:
                CLUB_WORD_FRAGMENTS.add(w)

def looks_like_club(name: str) -> bool:
    if not name: return False
    n = name.lower().strip()
    if n in CLUB_NAME_SET or n in CLUB_ALIASES: return True
    return any(n == c or c in n for c in CLUB_NAME_SET if len(c) >= 5)

def hashtag_for(name_or_key: str):
    if not name_or_key: return None
    if name_or_key in CLUB_HASHTAG_MAP: return CLUB_HASHTAG_MAP[name_or_key]
    n = name_or_key.replace("_", " ").lower()
    return CLUB_HASHTAG_MAP.get(resolve_club_key(n) or "", CLUB_HASHTAGS.get(n))

# Full, broadcast-style club names for the tweet description AND the card, so the
# two never disagree (e.g. "Man_City" -> "Manchester City" in both places).
CLUB_FULL_NAME = {
    "Arsenal": "Arsenal", "Aston_Villa": "Aston Villa", "Bournemouth": "Bournemouth",
    "Brentford": "Brentford", "Brighton": "Brighton", "Burnley": "Burnley",
    "Chelsea": "Chelsea", "Coventry": "Coventry City", "Crystal_Palace": "Crystal Palace",
    "Everton": "Everton", "Fulham": "Fulham", "Hull": "Hull City",
    "Ipswich": "Ipswich Town", "Leeds": "Leeds United",
    "Leicester": "Leicester City", "Liverpool": "Liverpool", "Man_City": "Manchester City",
    "Man_Utd": "Manchester United", "Newcastle": "Newcastle United", "Nottm_Forest": "Nottingham Forest",
    "Southampton": "Southampton", "Spurs": "Tottenham", "Sunderland": "Sunderland",
    "West_Ham": "West Ham", "Wolves": "Wolves",
}

def club_display(key_or_name) -> str:
    """Resolve a club key or raw name to its full display name."""
    if not key_or_name:
        return ""
    if key_or_name in CLUB_FULL_NAME:
        return CLUB_FULL_NAME[key_or_name]
    k = resolve_club_key(key_or_name)
    if k and k in CLUB_FULL_NAME:
        return CLUB_FULL_NAME[k]
    # Foreign / unknown club: prettify the raw string (e.g. "real_madrid" -> "Real Madrid").
    return str(key_or_name).replace("_", " ").strip().title()

def is_reliable_source(sources) -> bool:
    """True if any source is an official account, elite reporter, or trusted media
    outlet (tiers 1-3). Reliable sources may post without an FPL-database match."""
    return any(source_tier(s) in (1, 2, 3) for s in (sources or []))

# Normalised handles of every account we scrape — used to catch the common
# misparse where a REPORTER'S name ("Alex Crook", "David Ornstein") gets picked
# up as the "player".
_SOURCE_HANDLES = {
    re.sub(r'[^a-z0-9]', '', h.lower())
    for h in (set(JOURNALISTS) | OFFICIAL_ACCOUNTS | ELITE_TRUSTED | TRUSTED_MEDIA)
}

def looks_like_reporter(name) -> bool:
    n = re.sub(r'[^a-z0-9]', '', (name or '').lower())
    return bool(n) and n in _SOURCE_HANDLES

# ── STATE ────────────────────────────────────────────────────────────────
# Daily post cap. Generous, but capped so a freak news day can't burst-flag us.
DAILY_POST_LIMIT = _env_int("DAILY_POST_LIMIT", 30)

class StateCorruptionError(RuntimeError):
    """Mutable publication state is unavailable; live posting must stop."""


class DedupStateUnavailableError(RuntimeError):
    """The latest shared publication ledger could not be verified safely."""


def load_data() -> dict:
    fresh = {"daily": {"date": "", "count": 0, "limit": DAILY_POST_LIMIT}, "stories": {}, "posted_ids": []}
    if POSTED_FILE.exists():
        try:
            with open(POSTED_FILE) as f: d = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            raise StateCorruptionError(
                f"{POSTED_FILE} unreadable ({e}); refusing to forget dedup history"
            ) from e
    else: d = fresh
    d.setdefault("daily", fresh["daily"])
    d.setdefault("stories", {})
    d.setdefault("posted_ids", [])
    d.setdefault("pending", {})
    d.setdefault("extracted", {})
    if d.get("_logic_ver") != _LOGIC_VER:
        print(f"[STATE] logic version changed -> clearing {len(d.get('extracted', {}))} cached extractions.")
        d["extracted"] = {}
        d["_logic_ver"] = _LOGIC_VER
    d.setdefault("posted_hashes", [])
    d.setdefault("posted_headlines", [])
    d.setdefault("posted_v2_fingerprints", [])
    d.setdefault("posted_v2_fact_signatures", [])
    d["posted_hashes"] = [h for h in d["posted_hashes"] if "|" not in h]

    return d

def save_data(data: dict):
    tmp = POSTED_FILE.with_suffix(".json.tmp")
    with open(tmp, "w") as f: json.dump(data, f, indent=2)
    tmp.replace(POSTED_FILE)


def resync_dedup_state_from_origin(data: dict) -> dict:
    """Read the latest committed dedup state immediately before posting.

    A run is checked out once at job start (see .github/workflows/bot.yml)
    but the posting loop can run long after that — long enough for a
    DIFFERENT run (queued behind this one under
    concurrency.cancel-in-progress: false) to have already posted the same
    story and pushed its updated data/posted_news.json to main in the
    meantime. Checking `data` as loaded at job start against that scenario
    always misses, because it was loaded before the other run's push
    existed. This is the actual mechanism behind repeat/duplicate posts of
    the same story minutes-to-hours apart, confirmed against real commit
    timing on data/posted_news.json (gaps regularly exceeding the 20-minute
    schedule interval, meaning overlapping runs are the normal case here,
    not an edge case).

    This does not change *what* counts as a duplicate — that logic lives
    entirely in is_duplicate_content()/record_content_dedup() and is
    untouched. It only makes sure the `data` dict that logic checks against
    is not stale by the time a real post is about to fire. No fixed
    interval or hardcoded delay is involved; this runs unconditionally
    right before every post attempt, so it is correct regardless of how
    long the run has been alive or how many other runs have completed
    since this job's own checkout.

    The refresh deliberately never pulls, rebases, stashes, or checks out
    anything. `scrape()` has already written this run's pending state to the
    working tree by the time posting begins; a pull/autostash at this point
    can merge two independently-written JSON documents and leave conflict
    markers or malformed JSON. Instead, fetch main into FETCH_HEAD and read
    that committed file directly with `git show`, leaving both the worktree
    and this run's file untouched.

    Best-effort: if git isn't available (e.g. local/manual runs outside the
    workflow, or no upstream configured), the fetch/show fails, or the
    remote JSON is invalid, the in-memory `data` already loaded at job start
    is kept as-is and posting proceeds on that — this must never block a post
    outright, only make its dedup check as fresh as possible when a refresh
    is actually available.
    """
    try:
        fetch = subprocess.run(
            ["git", "fetch", "--quiet", "origin", "main"],
            cwd=str(Path(__file__).resolve().parent),
            capture_output=True, text=True, timeout=30, check=False,
        )
        if fetch.returncode != 0:
            raise DedupStateUnavailableError(
                "git fetch before posting failed: " + fetch.stderr.strip()[:200]
            )
        shown = subprocess.run(
            ["git", "show", f"FETCH_HEAD:{POSTED_FILE.as_posix()}"],
            cwd=str(Path(__file__).resolve().parent),
            capture_output=True, text=True, timeout=30, check=False,
        )
        if shown.returncode != 0:
            raise DedupStateUnavailableError(
                "could not read remote dedup state: " + shown.stderr.strip()[:200]
            )
    except DedupStateUnavailableError:
        raise
    except Exception as exc:
        raise DedupStateUnavailableError(
            f"could not resync shared dedup state: {type(exc).__name__}: {exc}"
        ) from exc

    try:
        fresh = json.loads(shown.stdout)
        if not isinstance(fresh, dict):
            raise ValueError("remote dedup state is not a JSON object")
    except Exception as exc:
        raise DedupStateUnavailableError(
            f"remote dedup state is unreadable: {type(exc).__name__}: {exc}"
        ) from exc

    if not isinstance(fresh.get("stories", {}), dict):
        raise DedupStateUnavailableError("remote dedup stories field is malformed")
    if not isinstance(fresh.get("published_fpl_updates", {}), dict):
        raise DedupStateUnavailableError("remote official FPL receipts are malformed")
    for key in (
        "posted_ids", "posted_hashes", "posted_headlines",
        "posted_v2_fingerprints", "posted_v2_fact_signatures",
    ):
        if fresh.get(key) is not None and not isinstance(fresh.get(key), list):
            raise DedupStateUnavailableError(
                f"remote dedup field {key!r} is malformed"
            )

    # Merge rather than replace: this run's own in-memory progress this run
    # (anything staged in `data` but not yet saved/pushed) must not be lost
    # just because a pull happened. Only dedup-relevant fields are unioned;
    # everything else (daily counters, pending/extracted caches) stays
    # whatever this run already has, since those are this run's own
    # bookkeeping, not cross-run dedup memory.
    for key in (
        "posted_ids", "posted_hashes", "posted_headlines",
        "posted_v2_fingerprints", "posted_v2_fact_signatures",
    ):
        existing = set(data.get(key, []))
        existing.update(fresh.get(key, []))
        data[key] = list(existing)
    data.setdefault("stories", {})
    data.setdefault("published_fpl_updates", {}).update(fresh.get("published_fpl_updates", {}))
    for receipt_key in ("published_availability_states", "published_club_moves"):
        if not isinstance(fresh.get(receipt_key, {}), dict):
            raise DedupStateUnavailableError("remote official receipt ledger malformed")
        data.setdefault(receipt_key, {}).update(fresh.get(receipt_key, {}))
    for story_key, story_val in fresh.get("stories", {}).items():
        prev = data["stories"].get(story_key)
        if prev is None or story_val.get("last_updated", "") >= prev.get("last_updated", ""):
            data["stories"][story_key] = story_val
    return data


def write_run_status(status: dict):
    try:
        payload = dict(status or {})
        payload["updated_at"] = datetime.now(timezone.utc).isoformat()
        RUN_STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = RUN_STATUS_FILE.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        tmp.replace(RUN_STATUS_FILE)
    except Exception as exc:
        print(f"[STATUS] could not write run status: {exc}")


def check_daily_limit(data: dict) -> bool:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    previous = dict(data.get("daily") or {})
    count = int(previous.get("count", 0)) if previous.get("date") == today else 0
    # Always sync the current configured limit, even mid-day, so workflow/env
    # changes take effect immediately instead of waiting until tomorrow.
    data["daily"] = {"date": today, "count": count, "limit": DAILY_POST_LIMIT}
    limit = int(data["daily"].get("limit", DAILY_POST_LIMIT))
    return True if limit <= 0 else data["daily"]["count"] < limit

def increment_daily(data: dict):
    data["daily"]["count"] += 1



def _summarise(name, event, from_key, to_key, stage, collapsed):
    who = name or "The player"
    fc = from_key.replace("_", " ") if from_key else None
    tc = to_key.replace("_", " ") if to_key else None
    
    if event == "injury": 
        return f"{who} is being assessed and the club is monitoring the situation."
    if event == "suspension": 
        return f"{who} faces a suspension and is set to miss upcoming action."
    if event == "manager": 
        return f"{who} is linked with a managerial move{f' to {tc}' if tc else ''}."
    if event in ("renewal", "stay"):
        base = f"{who} is set to stay" + (f" at {fc or tc}" if (fc or tc) else "")
        return base + "; no exit is planned at this stage."
    if collapsed: 
        return f"A reported move for {who}{f' to {tc}' if tc else ''} has broken down."
        
    verb = {1: "is being linked with", 2: "is in advanced talks over", 3: "is close to", 4: "is set to complete"}[stage]
    
    if tc and fc: 
        return f"{who} {verb} a move from {fc} to {tc}."
    if tc: 
        return f"{who} {verb} a move to {tc}."
    return f"{who} {verb} a transfer."

_VIDEO_MARKERS = re.compile(
    r'(youtu\.be|youtube\.com|/video|watch\?v=|\bfull video\b|\bwatch:?\b|'
    r'\blive\s*stream\b|\bpodcast\b|\bepisode\b|\bclip\b|🎥|▶️|📺)', re.I)
    
_CLAIM_MARKERS = re.compile(
    r'\b(agree[d]?|sign[ed|ing]*|join[s|ed|ing]*|move[s|d]*|deal|bid|offer|'
    r'medical|here we go|loan|contract|talks|fee|ruled out|injur|suspend|'
    r'set to|close to|advanced|personal terms|confirmed|official)\b', re.I)

def looks_like_video_post(tweet_text: str) -> bool:
    return bool(_VIDEO_MARKERS.search(tweet_text or ""))

def has_written_claim(tweet_text: str) -> bool:
    cleaned = _clean_source_text(tweet_text)
    return bool(_CLAIM_MARKERS.search(cleaned)) and len(cleaned.split()) >= 5

# ── STORY BUILDER (COMBINED & CORRECTLY PLACED) ──────────────────────────
_PLAYER_EVENTS = ("transfer", "loan", "loan_option", "injury", "suspension", "renewal", "stay")

def build_story(tweet_text, fpl_data):
    s = extract_story_fallback(tweet_text, fpl_data)

    # ROLE-CUE ROUTING: if the subject is football staff (coach/director/etc.),
    # this is NOT a player transfer. Tag the role/action for accurate wording and
    # re-route any player event to STAFF/MANAGER news so it is classified
    # correctly and still posts — never as a fake player move.
    # fpl_data MUST be passed: it is the ground-truth guard that stops a real,
    # rostered PLAYER (e.g. Garnacho) being re-routed to the manager pipeline
    # just because role-cue words ("the ... job", "boss") sit near his name.
    if s.get("player") and is_staff_subject(s.get("player"), tweet_text, fpl_data):
        s["staff_role"] = staff_role_of(s.get("player"), tweet_text, fpl_data)
        s["staff_action"] = staff_action_of(tweet_text)
        if s.get("event") in _PLAYER_EVENTS:
            s["event"] = "manager"

    # DIRECTION RESOLUTION: the base parser only knows PL clubs, so it drops
    # foreign/EFL clubs and can invert direction. Re-resolve origin/destination
    # from the full club lexicon and correct the story before validation.
    if s.get("event") in ("transfer", "loan", "loan_option"):
        rf, rfk, rt, rtk = _direction.resolve(tweet_text)
        if rt:
            # Direction resolver only emits a destination when explicit transfer
            # grammar grounds it (movement verb, signing subject, or joint agreement).
            # That is stronger evidence than the legacy parser's positional club guess,
            # so always carry the grounded destination into V2.
            s["to_club"], s["to_key"] = rt, rtk
        if rf:
            # Direction module found explicit "from [club]" grammar — more
            # reliable than the parser's "2nd club in tweet" positional guess.
            s["from_club"] = rf
            s["from_key"] = rfk  # None for clubs not in the PL alias list

    if fpl_data and s.get("player") and s.get("event") in ("transfer", "loan", "loan_option"):
        el = find_player_in_fpl(s["player"], fpl_data)
        is_free_agent = bool(el and el.get("team", 0) == 0)
        actual_club = fpl_team_key(el, fpl_data) if el else None

        if actual_club and not is_free_agent:
            actual_name = actual_club.replace("_", " ")
            destination_is_actual = bool(
                s.get("to_key") == actual_club
                or str(s.get("to_club") or "").strip().lower().replace("_", " ")
                   == actual_name.lower()
            )

            if rf:
                # Explicit transfer grammar already established the origin.
                # Never overwrite it with the current FPL club: after a
                # completed move FPL may already list the player at destination.
                pass
            elif destination_is_actual:
                # The current FPL club is the grounded destination, so it cannot
                # also prove the origin. Clear only the parser's matching fallback
                # and fail closed until a real origin is grounded.
                if s.get("from_key") == actual_club:
                    s["from_key"] = None
                if (
                    str(s.get("from_club") or "").strip().lower().replace("_", " ")
                    == actual_name.lower()
                ):
                    s["from_club"] = None
            elif not (s.get("from_key") or s.get("from_club")):
                # Current FPL club remains a missing-origin fallback only when
                # it is distinct from the grounded destination.
                s["from_key"] = actual_club
                s["from_club"] = actual_name
    # Loan fee guard: the fee regex often captures a player's market value
    # mentioned in the same tweet (e.g. "€100M-rated Bouaddi on loan"), not an
    # actual loan fee payment. Clear it unless the tweet explicitly names a fee
    # for the loan itself — loan fees exist but are almost always < £20M.
    if s.get("event") in ("loan", "loan_option") and s.get("fee"):
        _raw_lower = (tweet_text or "").lower()
        # A fee tied to a buy clause ("obligation/option to buy for €X") is a
        # genuine, reportable number — keep it. Only a bare amount with no
        # loan-fee or buy-clause context is treated as a market-value misparse.
        _FEE_KEEP_CUES = ("loan fee", "loan payment", "season fee",
                          "obligation to buy", "option to buy", "buy clause",
                          "buy option", "obligation to sign", "future fee")
        if not any(p in _raw_lower for p in _FEE_KEEP_CUES):
            s["fee"] = None

    # 🛡️ FREE AGENT DETECTOR (100% Dynamic, No Hardcoding)
    # Detects if the article explicitly states the player is a free agent or out of contract.
    _raw_lower = (tweet_text or "").lower()
    free_cues = ("free agent", "free transfer", "out of contract", "bosman", "on a free", "released", "contract expired")
    
    # Also cross-references the official FPL database to see if they are unattached.
    is_fpl_free_agent = False
    if fpl_data and s.get("player"):
        el = find_player_in_fpl(s["player"], fpl_data)
        if el and el.get("team", 0) == 0:
            is_fpl_free_agent = True

    if any(c in _raw_lower for c in free_cues) or is_fpl_free_agent:
        s["is_free"] = True
        s["fee"] = "Free transfer"

    # CLUB-FIELD SANITATION: whatever path filled from_club/to_club, the value
    # printed on the card/tweet must be a club NAME, never a sentence fragment
    # ("Sporting. Negotiations"). Re-clean both raw fields as a last line of
    # defence; a field that cleans away to nothing is dropped entirely.
    for _f in ("from_club", "to_club"):
        if s.get(_f):
            s[_f] = _direction._clean_raw_club(s[_f])

    try:
        s["stage"] = max(1, min(4, int(s.get("stage", 1))))
    except Exception:
        s["stage"] = 1
        
    s["collapsed"] = bool(s.get("collapsed"))
    s["historical"] = detect_historical(tweet_text)

    if looks_like_video_post(tweet_text):
        s["from_video"] = True
        s["has_written_claim"] = has_written_claim(tweet_text)
        if s["stage"] > 2: 
            s["stage"] = 2
    else:
        s["from_video"] = False
        s["has_written_claim"] = True

    s["raw_text"] = tweet_text
    if len(s.get("body", "").split()) < 4:
        s["body"] = _summarise(s.get("player"), s.get("event"),
                               s.get("from_key"), s.get("to_key"),
                               s.get("stage"), s.get("collapsed"))
    else:
        s["body"] = _clean_source_text(s["body"])
    return s

# ── DEDUP / PROGRESSION ──────────────────────────────────────────────────
_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\u2190-\u21FF\u2B00-\u2BFF\uFE0F]")

def _norm_text(s: str) -> str:
    s = (s or "").lower()
    s = _EMOJI_RE.sub(" ", s)
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()

def _story_club_signature(story: dict) -> str:
    """Order-independent identity for the club(s) involved in a story: the
    SET of resolved clubs, not an ordered from->to pair. Two reports of the
    same transfer that disagree on direction (a real recurring failure mode —
    different sources, or a misparse, swap which club is "from" and which is
    "to") still produce the SAME signature here, so they are recognised as
    the same underlying story instead of minting a second, contradictory one."""
    keys = sorted({k for k in (story.get("to_key"), story.get("from_key")) if k})
    if keys:
        return "_".join(k.lower() for k in keys)
    names = sorted({n for n in (
        _norm_text(story.get("to_club")), _norm_text(story.get("from_club"))) if n})
    if names:
        return "_".join(n.replace(" ", "_") for n in names)
    return "unknown"

def content_hash(story: dict) -> str:
    fam = _event_family(story.get("event"))
    club_part = (_story_club_signature(story) if fam == "transfer"
                 else _norm_text(story.get("to_key") or story.get("to_club")
                                 or story.get("from_key") or story.get("from_club")))
    parts = [
        fam,
        _norm_text(story.get("player")),
        club_part,
        _norm_text(story.get("headline")),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()

def _same_person(a: str, b: str) -> bool:
    """True when two extracted names refer to the same person despite variant
    forms — 'Alejandro Garnacho' vs 'Alejandro Garnacho Ferreyra'. One name's
    tokens being a subset of the other's, or sharing 2+ tokens, is a match."""
    ta, tb = set(_norm_text(a).split()), set(_norm_text(b).split())
    if not ta or not tb:
        return False
    return ta <= tb or tb <= ta or len(ta & tb) >= 2

def is_duplicate_content(story: dict, data: dict, threshold: float = 0.90):
    v2_fingerprint, v2_fact_signature = _v2_dedup_signatures(story)
    if (
        v2_fingerprint
        and v2_fingerprint in data.get("posted_v2_fingerprints", [])
    ):
        return True, "v2_fingerprint"
    if (
        v2_fact_signature
        and v2_fact_signature in data.get("posted_v2_fact_signatures", [])
    ):
        return True, "v2_verified_facts"

    h = content_hash(story)
    if h in data.get("posted_hashes", []): return True, "content_hash"

    # V2 has already compared this decision with the publication ledger and
    # authorizes PUBLISH only for new material facts/progression. The legacy
    # stage/name guards below pre-date that ledger and are deliberately broad;
    # applying them to a signed V2 decision suppresses genuine same-player
    # updates (for example OUT -> RETURNING) merely because both render at
    # legacy stage 4. Exact verified facts remain protected above, including
    # across scheduled runs via the committed signatures resynced before post.
    if v2_fingerprint or v2_fact_signature:
        return False, ""

    # CROSS-STORY GUARDS against already-POSTED stories. Two failure modes the
    # plain hash can't see, both real incidents:
    #  1. The SAME person posted under two different event families (a loan AND
    #     a "manager" story) — contradictory posts about one piece of news.
    #  2. The SAME story re-posted under a name variant ('Garnacho' vs
    #     'Garnacho Ferreyra'), which mints a different key and hash.
    fam = _event_family(story.get("event"))
    my_clubs = {k for k in (story.get("to_key"), story.get("from_key")) if k}
    for prev in data.get("stories", {}).values():
        if not _same_person(prev.get("player"), story.get("player")):
            continue
        prev_fam = _event_family(prev.get("event"))
        prev_clubs = {k for k in (prev.get("to_key"),) if k}
        overlap = (bool(my_clubs & prev_clubs) if (my_clubs and prev_clubs)
                   else True)
        if not overlap:
            continue
        if {prev_fam, fam} == {"transfer", "manager"}:
            return True, "conflicting_event_family_same_person"
        if (prev_fam == fam and prev.get("status") == "active"
                and my_clubs and prev_clubs and (my_clubs & prev_clubs)
                and int(story.get("stage", 1)) <= int(prev.get("stage", 0))):
            return True, "same_story_name_variant"

    head = _dedup_headline_key(story)

    if head:
        for prev in data.get("posted_headlines", []):
            if difflib.SequenceMatcher(None, head, prev).ratio() >= threshold:
                return True, f"fuzzy_headline>={threshold:.2f}"
    return False, ""

def _dedup_headline_key(story: dict) -> str:
    """Wording-independent identity for the fuzzy duplicate layer.

    content_hash() folds the source headline in, so the same move reported by
    two feeds in different words produces two different hashes and passes. This
    key deliberately drops the wording and keeps only what makes a story the
    same story: who, what kind of event, how far along, and whether it collapsed.

    ONE function feeds both the recorder and the checker. They previously built
    the string separately — the recorder stored the raw headline text while the
    checker compared against "player_event_stageN_active" — so the two could
    never match (measured similarity 0.48 against a 0.90 threshold) and this
    entire layer was dead. Sharing the function is what stops that recurring.
    """
    player_name = _norm_text(story.get("player") or "")
    if not player_name:
        return ""
    event_type = _norm_text(story.get("event") or "")
    stage_num = str(story.get("stage", 1))
    is_collapsed = "collapsed" if story.get("collapsed") else "active"
    return f"{player_name}_{event_type}_stage{stage_num}_{is_collapsed}"


def record_content_dedup(story: dict, data: dict):
    h = content_hash(story)
    if h not in data.setdefault("posted_hashes", []):
        data["posted_hashes"].append(h)
    head = _dedup_headline_key(story)
    if head and head not in data.setdefault("posted_headlines", []):
        data["posted_headlines"].append(head)
    v2_fingerprint, v2_fact_signature = _v2_dedup_signatures(story)
    if (
        v2_fingerprint
        and v2_fingerprint not in data.setdefault("posted_v2_fingerprints", [])
    ):
        data["posted_v2_fingerprints"].append(v2_fingerprint)
    if (
        v2_fact_signature
        and v2_fact_signature not in data.setdefault("posted_v2_fact_signatures", [])
    ):
        data["posted_v2_fact_signatures"].append(v2_fact_signature)
    if len(data["posted_hashes"]) > 2000: data["posted_hashes"] = data["posted_hashes"][-2000:]
    if len(data["posted_headlines"]) > 2000: data["posted_headlines"] = data["posted_headlines"][-2000:]
    if len(data.get("posted_v2_fingerprints", [])) > 2000:
        data["posted_v2_fingerprints"] = data["posted_v2_fingerprints"][-2000:]
    if len(data.get("posted_v2_fact_signatures", [])) > 2000:
        data["posted_v2_fact_signatures"] = data["posted_v2_fact_signatures"][-2000:]


def _v2_dedup_signatures(story: dict) -> tuple[str, str]:
    """Return authority-bound and source-independent V2 duplicate keys.

    The engine fingerprint proves the exact signed decision was already used.
    The fact signature intentionally omits authority/source IDs, so the same
    verified news discovered through another official feed is still one post.
    A material fact change produces a new signature and may be published after
    the V2 progression gate authorizes it.
    """
    decision = story.get("_v2_decision")
    if not story.get("_v2_verified") or not isinstance(decision, dict):
        return "", ""
    fingerprint = str(decision.get("fingerprint") or "").strip()
    facts = decision.get("verified_facts")
    if not isinstance(facts, dict):
        return fingerprint, ""
    payload = {
        "family_id": str(decision.get("family_id") or ""),
        "event_type": str(decision.get("event_type") or ""),
        "status": str(decision.get("status") or ""),
        "facts": {
            str(field): _normalize_verified_fact(value)
            for field, value in sorted(facts.items())
        },
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return fingerprint, hashlib.sha256(raw.encode("utf-8")).hexdigest()

def build_story_key(player, club_key, event) -> str:
    p = (player or "unknown").lower().replace(" ", "_")
    c = (club_key or "unknown").lower()
    fam = _event_family(event)
    return f"{p}_{c}_{fam}"

def _event_family(event):
    normalized = _norm_text(str(event or "")).replace(" ", "_")
    if normalized in {"transfer", "loan", "loan_option"}:
        return "transfer"
    if normalized in {
        "injury", "suspension", "press_conference", "manager",
        "renewal", "stay", "collapse", "official_statement",
    }:
        return normalized
    # Unknown categories must never collapse into TRANSFER. Keeping their
    # normalized name prevents unrelated news about the same person/club from
    # being silently treated as the same transfer story.
    return normalized or "other"

def story_anchor(story: dict) -> str:
    """Identity anchor used to key a story. Transfer/loan events use the
    UNORDERED club-pair signature (see _story_club_signature) so a direction
    mix-up between two reports of the same move can't create two separate,
    contradictory story keys. Other event families keep the single-club
    anchor, since those don't carry a from/to pair to get reversed."""
    if _event_family(story.get("event")) == "transfer":
        return _story_club_signature(story)
    return story.get("to_key") or story.get("from_key") or "unknown"

def reconcile_key(player, anchor, event, *maps):
    p = (player or "unknown").lower().replace(" ", "_")
    fam = _event_family(event)
    natural = build_story_key(player, anchor, event)
    natural_is_unknown = natural.endswith(f"_unknown_{fam}")
    prefix = f"{p}_"
    suffix = f"_{fam}"
    candidates = set()
    for mp in maps:
        if not mp: continue
        for k in mp.keys():
            if k.startswith(prefix) and k.endswith(suffix):
                candidates.add(k)
    candidates.discard(natural)
    real_club_keys = [k for k in candidates if not k.endswith(f"_unknown{suffix}")]
    if natural_is_unknown and real_club_keys: return sorted(real_club_keys)[0]
    if not natural_is_unknown: return natural
    if candidates: return sorted(candidates)[0]
    return natural

def absorb_unknown_variant(player, event, canonical_key, *maps):
    p = (player or "unknown").lower().replace(" ", "_")
    fam = _event_family(event)
    unknown_key = f"{p}_unknown_{fam}"
    if unknown_key == canonical_key: return None
    for mp in maps:
        if mp and unknown_key in mp: return unknown_key
    return None

def should_post(data, key, new_stage, collapsed):
    existing = data["stories"].get(key)
    if collapsed:
        if not existing or existing["status"] == "active": return True, "collapse"
        return False, "already_collapsed"
    if not existing: return True, "new"
    if existing["status"] == "collapsed": return False, "story_collapsed"
    if new_stage <= existing["stage"]: return False, "no_progression"
    return True, "progression"

# ── SAFETY + ACCURACY GATES ──────────────────────────────────────────────
# Single source of truth (src.constants.STRONG_OFFICIAL_CUES) shared with
# parser.py's stage grading — keeps "is this officially completed" language
# consistent across the extraction and confirmation-gate layers.
STRONG_OFFICIAL = STRONG_OFFICIAL_CUES

def detect_mixed_story(story, raw_text, fpl_data=None) -> str:
    text = (raw_text or "")
    tl = text.lower()
    player = (story.get("player") or "").lower()
    ev = story.get("event")
    if ev != "manager" and player and (player in MANAGER_SURNAMES or any(m in player for m in MANAGER_SURNAMES)):
        return "player_is_manager"

    has_clear_direction = bool(
        (story.get("to_key") or story.get("to_club")) or
        (story.get("from_key") or story.get("from_club")))
    if ev in ("transfer", "loan", "loan_option", "stay", "renewal") and not has_clear_direction:
        subject_is_manager = any(m in player for m in MANAGER_SURNAMES)
        if not subject_is_manager:
            clauses = re.split(r'[.;]|\bmeanwhile\b|\balso\b|\bplus\b|\belsewhere\b|\bseparately\b', tl)
            player_first = player.split()[0] if player else ""
            for clause in clauses:
                has_manager_here = any(
                    re.search(r'(?<![a-z])' + re.escape(m) + r'(?![a-z])', clause)
                    for m in MANAGER_SURNAMES)
                player_in_clause = bool(player_first and player_first in clause)
                if has_manager_here and not player_in_clause:
                    return "manager_and_player_mixed"

    clauses = re.split(r'[.;]|\bmeanwhile\b|\balso\b|\bplus\b|\belsewhere\b|\bseparately\b', tl)
    clubbed_clauses = 0
    for c in clauses:
        if any(re.search(r'(?<![a-z])' + re.escape(a) + r'(?![a-z])', c) for a in _SORTED_ALIASES):
            clubbed_clauses += 1
    if clubbed_clauses >= 4: return "multiple_stories_suspected"
    if ev in ("transfer", "loan", "loan_option"):
        if re.search(r'\bno\s+(move|exit|transfer|deal)\b', tl) or \
           re.search(r'\b(not?|never)\s+(?:moving|leaving|for sale)\b', tl):
            dests = sum(1 for a in _SORTED_ALIASES if re.search(r'(?<![a-z])' + re.escape(a) + r'(?![a-z])', tl))
            if dests >= 1: return "negated_move_misread_as_transfer"
    name_candidates = set()
    for mm in re.findall(r'\b([A-ZÀ-ÖØ-Þ][a-zà-ÿ]+(?:\s+[A-ZÀ-ÖØ-Þ][a-zà-ÿ]+){1,2})\b', text):
        low = mm.lower()
        if any(m in low for m in MANAGER_SURNAMES): continue
        if looks_like_club(low): continue
        name_candidates.add(low)
    deduped = set()
    for n in sorted(name_candidates, key=len, reverse=True):
        if not any(n != o and n in o for o in deduped): deduped.add(n)
    if fpl_data is not None:
        distinct = {n for n in deduped if find_player_in_fpl(n, fpl_data) is not None}
    else:
        distinct = deduped
    if len(distinct) >= 2:
        coordinated = bool(re.search(r'\b[A-ZÀ-ÖØ-Þ][a-zà-ÿ]+ [A-ZÀ-ÖØ-Þ][a-zà-ÿ]+\s+(?:and|&)\s+[A-ZÀ-ÖØ-Þ][a-zà-ÿ]+ [A-ZÀ-ÖØ-Þ][a-zà-ÿ]+', text))
        if coordinated or len(distinct) >= 3: return "multiple_players_suspected"
    return ""

def player_already_at_club(story, fpl_data) -> bool:
    if story.get("event") not in ("transfer", "loan", "loan_option"): return False
    el = find_player_in_fpl(story.get("player"), fpl_data)
    cur = fpl_team_key(el, fpl_data)
    to_key = story.get("to_key")
    if el is None or cur is None: return False
    return bool(cur and to_key and cur == to_key)

def classify_post(story, sources):
    # Collapsed/rejected deals are NEVER posted — they describe a move that
    # did NOT happen. Previously these returned "rumour" which caused the bot
    # to post factually wrong cards ("TRANSFER RUMOUR" for a dead bid).
    if story.get("collapsed"): return None

    tiers = [source_tier(s) for s in sources]
    has_official = 1 in tiers
    n_elite = sum(1 for t in tiers if t == 2)
    has_media = 3 in tiers
    tl = (story.get("body", "") + " " + (story.get("headline", "") or "")).lower()
    # NOTE: this is read ONLY by the transfer/loan branch below — the injury
    # branch immediately above returns before ever consulting it, and
    # parser.py's `stage` field (injury's own wording source) is untouched by
    # TRANSFER_CONFIRM_CUES. Broadening transfer-confirmation recall here can
    # never change injury classification or wording.
    strong_words = (story["stage"] >= 4
                     or any(re.search(r'\b' + re.escape(w) + r'\b', tl) for w in STRONG_OFFICIAL)
                     or any(re.search(r'\b' + re.escape(w) + r'\b', tl) for w in TRANSFER_CONFIRM_CUES))

    if story["event"] == "injury":
        if has_official or n_elite >= 1: return "confirmed"
        return None

    # Manager / staff: only a concrete appointment or departure is posted.
    # Pure "linked with the job" speculation returns None — pending, not posted.
    # All three conditions must hold: concrete action type, reliable source tier,
    # AND actual confirmation language in the text. An elite reporter saying
    # "linked with the job" is NOT enough — the appointment must be real.
    if story.get("event") == "manager":
        action = story.get("staff_action")
        tl_mgr = (story.get("body", "") + " " + (story.get("headline", "") or "")
                  + " " + (story.get("raw_text", "") or "")).lower()
        _MGR_CONFIRM_CUES = (
            "appoint", "appointed", "confirmed", "official", "announced", "signed",
            "here we go", "completed", "agreed", "sacked", "dismissed",
            "left the club", "departure confirmed", "leaves as",
        )
        has_mgr_confirm = any(c in tl_mgr for c in _MGR_CONFIRM_CUES)
        if (action in ("appointment", "departure")
                and (has_official or n_elite >= 1)
                and has_mgr_confirm):
            return "confirmed"
        return None

    # Transfer/loan without a resolved destination club: never post.
    if story.get("event") in ("transfer", "loan", "loan_option") and not (
            story.get("to_key") or story.get("to_club")):
        return None

    # A trusted source (tier 1/2/3) WITH strong confirmation language
    # ("signed", "confirmed", "here we go", stage≥4) = CONFIRMED post.
    # Without strong language, even from a good source, the story waits
    # for more verification before being published.
    trusted_strong = strong_words and (has_official or n_elite >= 1 or has_media)
    video_only = story.get("from_video") and not has_official
    if (has_official or trusted_strong or n_elite >= 2) and not video_only:
        return "confirmed"

    # Everything that falls through here is unconfirmed speculation.
    # It goes to pending for re-verification on the next run, not published.
    return None

def score_confidence(story, fpl_data=None, sources=None):
    """Run the confidence engine on a validated story and emit a structured audit
    log line. Returns the confidence result dict (score/decision/breakdown).

    The signals it needs are already computed by the pipeline:
      - player_verified: FPL/trusted-DB match OR a reliable-source-reported signing
      - official_source: a tier-1 (official club/league) source is present
      - n_sources:       number of distinct sources
    """
    sources = sources or story.get("sources", []) or []
    tiers = [source_tier(s) for s in sources]
    player = story.get("player") or ""
    fpl_match = bool(fpl_data and find_player_in_fpl(player, fpl_data) is not None)
    player_verified = fpl_match or is_reliable_source(sources)
    result = _conf.evaluate(
        story,
        player_verified=player_verified,
        official_source=(1 in tiers),
        elite_source=(2 in tiers),
        trusted_source=(3 in tiers),
        n_sources=len(set(s.lower() for s in sources if s)),
        fpl_data=fpl_data,
    )
    print("  " + _conf.decision_log_line(story, result))
    return result


def validate_story(story, fpl_data=None, sources=None):
    ev = story.get("event")
    player = (story.get("player") or "").strip()
    if not player: return False, "missing_player"
    if sources is None: sources = story.get("sources", [])

    # RECENCY GATE: never publish news older than 3 days. (Ingestion fail-closes
    # on an unknown date; here we also reject a story that carries a parseable but
    # stale timestamp — e.g. a re-surfaced old tweet re-run from cache.)
    _created = story.get("created_at")
    if _created and tweet_too_old(_created, unknown_is_old=False):
        return False, f"older_than_{MAX_TWEET_AGE_DAYS}d"

    # ENTITY SAFETY GATE (hard reject): the subject must be a real player, never a
    # journalist, company/sponsor, stadium, or a coach filed as a player transfer.
    _ent_text = " . ".join(str(story.get(k, "") or "") for k in ("raw_text", "body", "headline"))
    _ent_ok, _ent_reason = is_postable_player(player, _ent_text, ev, fpl_data)
    if not _ent_ok:
        return False, _ent_reason

    # PLAYER-IS-NOT-A-MANAGER GATE: a name the live FPL feed confirms as a
    # rostered player can NEVER be the subject of manager/staff news. Kills
    # the "ALEJANDRO GARNACHO LINKED WITH THE ASTON VILLA JOB" failure where
    # role-cue words near a player's name re-routed a transfer to the staff
    # pipeline and produced a second, contradictory post.
    if ev == "manager" and fpl_data and find_player_in_fpl(player, fpl_data) is not None:
        return False, "manager_subject_is_active_player"
    _ptokens = [t for t in re.split(r"[\s\-']+", player) if t]
    _plow = player.lower()
    if ev != "manager" and (_plow in MANAGER_SURNAMES or any(m in _plow for m in MANAGER_SURNAMES)): return False, "player_is_manager_name"
    if ev == "manager" and len(_ptokens) < 2: return False, "manager_name_single_token"

    # MANAGER SPECULATION GATE: pure speculation without actual appointment/departure
    # language is blocked here rather than waiting for classify_post(). "Linked with",
    # "frontrunner", "in the frame" etc. from even elite sources must NOT auto-post —
    # the appointment itself must be real. This killed the Iraola-to-Liverpool false post
    # where speculation language ("linked with") yielded staff_action="appointment".
    if ev == "manager":
        _mgr_blob = (story.get("raw_text", "") + " " + story.get("body", "") + " "
                     + (story.get("headline") or "")).lower()
        _MGR_SPEC_CUES = (
            "linked with", "could be appointed", "in the frame", "in contention",
            "shortlisted", "being considered", "candidate for",
            "frontrunner", "favourite for the job", "interviewed for",
            "could take charge", "being lined up", "lined up as",
            "set to hold talks", "approach made", "interest in",
        )
        _MGR_CONFIRM_CUES = (
            "appointed", "confirmed", "signed", "official", "announced",
            "here we go", "completed", "agreed", "left the club", "sacked",
            "dismissed", "departure confirmed", "leaves as",
        )
        if (any(c in _mgr_blob for c in _MGR_SPEC_CUES)
                and not any(c in _mgr_blob for c in _MGR_CONFIRM_CUES)):
            return False, "manager_speculation_language"

    if ev in ("transfer", "loan", "loan_option", "injury", "suspension", "renewal", "stay") and len(_ptokens) < 2: return False, "player_name_single_token"
    if re.search(r"\b(under|u\d{1,2}|u-\d{1,2})$", _plow): return False, "player_name_truncated_fragment"

    # IDENTITY GATE: the subject must resolve against the squad registry. There
    # is NO reliable-source exemption. The previous rule ("a tier-1-3 source may
    # post a player the FPL feed has never heard of") disabled this gate for
    # every story the bot ingests — every account it scrapes is tier 1-3 by
    # construction, which is why it scrapes them — and that is the hole every
    # invented subject walked through, "Manchester United Website" included.
    #
    # A genuinely new signing the FPL feed has not listed yet is handled by
    # data/squad_overrides.json: a human vouches for the player with first-party
    # evidence and an expiry date. Slower by design, and it cannot hallucinate.
    PERSON_EVENTS = ("transfer", "loan", "loan_option", "renewal", "stay", "injury", "suspension", "manager")
    if ev in PERSON_EVENTS and ev != "manager" and not is_known_player(player, fpl_data):
        return False, "not_in_squad_registry"

    PLACEHOLDERS = ("player name", "example", "xxx", "[", "]", "tbd", "to follow",
                    "lorem", "duration & details", "updated heading", "from club", "to club")
    blob = " ".join(str(story.get(k, "") or "") for k in
                    ("player", "headline", "body", "from_club", "to_club", "fee",
                     "contract", "conditional", "diagnosis", "expected_return")).lower()
    for ph in PLACEHOLDERS:
        if ph in blob: return False, f"placeholder_text:{ph!r}"
    if looks_like_club(player): return False, "player_is_club"
    if looks_like_reporter(player): return False, "player_is_reporter_name"
    if re.search(r'\bRT\s+@|@\w+|https?://', story.get("body", "")): return False, "raw_source_text_in_body"
    if player_already_at_club(story, fpl_data): return False, "already_at_destination"
    if ev in ("renewal", "stay"):
        _blob = (story.get("raw_text", "") + " " + story.get("body", "") + " "
                 + (story.get("headline") or "")).lower()
        _EXIT_CUES = ("leav", "exit", "depart", "release", "for sale", "up for sale",
                      "wants out", "wants a move", "wants to go", "could go",
                      "transfer listed", "axed", "let go", "on his way out",
                      "set to go", "seeking a move", "open to leaving",
                      "available for transfer", "verbal agreement", "agreed a fee",
                      "agreed a deal", "reached an agreement", "in talks with",
                      "interested in", "eyeing a move")
        if any(c in _blob for c in _EXIT_CUES):
            return False, "stay_contradicted_by_exit_language"

    if ev in ("transfer", "loan", "loan_option"):
        fk = story.get("from_key"); tk = story.get("to_key")
        fc = (story.get("from_club") or "").strip().lower()
        tc = (story.get("to_club") or "").strip().lower()
        if (fk and tk and fk == tk) or (fc and tc and fc == tc): return False, "from_equals_to"

        # SPECULATION GATE: stage-1 stories containing pure "linked with" /
        # "interest" / "could move" language are never published. They require
        # confirmation language (stage ≥ 2: agreed/advanced/personal terms) or
        # an official source first. This blocked the Sterling "LINKED WITH A
        # PERMANENT TRANSFER" false post — that was stage-1 speculation with no
        # confirmation language whatsoever.
        if story.get("stage", 1) <= 1:
            _SPEC_CUES = (
                "linked with", "could join", "could move", "weighing up",
                "considering a move", "potential move", "showing interest",
                "interest in signing", "rumoured to be", "in the frame",
                "keeping tabs", "a permanent transfer", "might join",
                "keen to sign", "want to sign", "wants to sign",
                "eyeing a move", "eyeing a swoop", "monitoring",
                "tracking the", "set to hold talks", "in talks over a move",
                "% chance", "chance of joining", "chance of a move", "likelihood of",
            )
            _blob = (story.get("raw_text", "") + " " + story.get("body", "")).lower()
            if any(c in _blob for c in _SPEC_CUES):
                return False, "speculation_stage1_language"

        # PLAYER-IDENTITY GATE: a "transfer" of someone NOT in the FPL player
        # database must carry positive evidence they are actually a PLAYER — a
        # club-to-club origin (players move between clubs) or a free-agent cue.
        # Without that, the subject is likely staff/coach/executive announced by
        # a club (e.g. a goalkeeping coach "joining" Arsenal) and must NOT be
        # published as a player transfer. Staff with a role cue are already
        # re-routed to the manager/staff pipeline upstream.
        _fpl_match = bool(fpl_data and find_player_in_fpl(player, fpl_data) is not None)
        if not _fpl_match:
            _has_origin = bool(fk or fc)
            _idblob = (story.get("raw_text", "") + " " + story.get("body", "") + " "
                       + (story.get("headline") or "")).lower()
            _free_cue = any(c in _idblob for c in
                            ("free agent", "free transfer", "released", "on a free",
                             "out of contract", "pre-contract", "bosman"))
            if not (_has_origin or _free_cue):
                return False, "unconfirmed_player_identity"
        
        # Require at least one RESOLVED real club — a PL key OR a raw foreign/
        # EFL club name (fc/tc). build_story sets from_key to the player's real
        # FPL club, so verified players always keep their true origin; a
        # foreign-to-PL or PL-to-foreign move keeps its origin/destination as
        # a raw club name instead, which must count here too.
        if not (tk or fk or tc or fc):
            return False, "no_resolved_club"

        # Destination-less transfer: only post if there's a genuine departure cue
        # (kills "linked to his own club" misparses like Onana->Man Utd). A
        # non-PL destination resolved by the direction module (to_club without a
        # to_key, e.g. Sheffield Wednesday / Bolton) DOES count as a destination.
        if not (tk or tc):
            _blob = (story.get("raw_text", "") + " " + story.get("body", "") + " "
                     + (story.get("headline") or "")).lower()
            _EXIT_CUES = ("leav", "exit", "depart", "released", "for sale", "up for sale",
                          "wants out", "wants a move", "wants to go", "could go", "transfer listed",
                          "axed", "let go", "on his way out", "set to go", "seeking a move",
                          "open to leaving", "available for transfer")
            if not any(c in _blob for c in _EXIT_CUES):
                return False, "no_destination"
        leak = (story.get("body", "") + " " + story.get("headline", "")).lower()
        if re.search(r'\b(head coach|sacked|appointed as manager|hamstring|ruled out for)\b', leak): return False, "event_data_mismatch"
    # Manager/staff news needs a club, but a DEPARTURE only has an origin club.
    if ev == "manager" and not (story.get("to_key") or story.get("to_club")
                                or story.get("from_key") or story.get("from_club")): return False, "manager_no_club"
    return True, "ok"

# ── PRE-RENDER ACCURACY DOUBLE-CHECK ─────────────────────────────────────
# Card fields whose value is printed verbatim onto the player card. If any of
# these still carries placeholder/blank text we must NOT render a card.
_CARD_PLACEHOLDERS = (
    "player name", "example", "xxx", "tbd", "to follow", "lorem",
    "from club", "to club", "updated heading", "duration & details",
    "n/a", "none", "null", "undefined", "[", "]",
)

def verify_card_data(item: dict, fpl_data=None):
    """Final accuracy gate run IMMEDIATELY before a player card is rendered.

    This is the "double check" step: it re-resolves the player and clubs against
    the live FPL feed and normalises the item so the card shows verified, accurate
    data (correct display name, true origin club, real crest). Returns
    ``(ok, reason, report)`` where ``report`` is a list of human-readable lines
    describing what was checked. A failed check means the card is NOT created.
    """
    report = []
    ev = item.get("event")
    PERSON_EVENTS = ("transfer", "loan", "loan_option", "renewal", "stay",
                     "injury", "suspension", "manager")

    # 1. Player identity — resolve against the FPL feed and pin ONE display name
    #    used by both the card and the tweet (so they can never disagree).
    #    A player the FPL feed has not listed yet (e.g. a signing announced
    #    hours ago) is accepted ONLY via a vouched-for entry in
    #    data/squad_overrides.json — never on the strength of the source alone.
    if ev in PERSON_EVENTS and ev != "manager":
        el = find_player_in_fpl(item.get("player"), fpl_data) if fpl_data else None
        if el:
            full = f"{el.get('first_name', '')} {el.get('second_name', '')}".strip()
            item["display_name"] = full or el.get("web_name") or item.get("player")
            item["verified_player_code"] = el.get("code")
            report.append(f"player ✓ '{item.get('player')}' → FPL '{item['display_name']}' (code {el.get('code')})")

            # 2. Club anchoring — attach the player's TRUE current FPL club.
            true_from = fpl_team_key(el, fpl_data)
            if true_from and el.get("team", 0) != 0:
                if ev in ("transfer", "loan", "loan_option"):
                    # Origin is the player's real club, never a stale guess.
                    if item.get("from_key") != true_from:
                        report.append(f"origin corrected: {item.get('from_key')!r} → {true_from!r} (player's real FPL club)")
                    item["from_key"] = true_from
                    # 3. Destination sanity — never claim a move to the club the
                    #    player is already at.
                    if item.get("to_key") and item.get("to_key") == item.get("from_key"):
                        return False, "destination_equals_current_club", report
                elif not item.get("from_key") and not item.get("to_key"):
                    # Injury/suspension/contract: show the player's club on the card.
                    item["from_key"] = true_from
                    report.append(f"club ✓ {true_from!r} (player's FPL club)")
        elif record := resolve_player(item.get("player"), fpl_data):
            # Not in the FPL feed, but a human has vouched for this player in
            # data/squad_overrides.json with first-party evidence. That is the
            # ONLY non-FPL route onto a card — "the source is trusted" is not
            # one, because a trusted account can still publish a phrase that is
            # not a person.
            item["display_name"] = record.name
            if record.club_key and not (item.get("from_key") or item.get("to_key")):
                item["from_key"] = record.club_key
            report.append(f"player ✓ '{item.get('player')}' → override '{record.name}' "
                          f"(evidence {record.evidence_url})")
        else:
            return False, "player_not_in_squad_registry", report
    else:
        item["display_name"] = item.get("player")
        report.append(f"player ✓ '{item.get('player')}' (event={ev})")

    # Normalise club fields to full broadcast names so the card and tweet match
    # exactly (e.g. card 'MANCHESTER CITY' == tweet 'MANCHESTER CITY').
    if item.get("to_key"):
        item["to_club"] = club_display(item["to_key"])
    if item.get("from_key"):
        item["from_club"] = club_display(item["from_key"])

    # 4. Injury / suspension cards must come from an approved medical source.
    if ev in ("injury", "suspension"):
        sources = item.get("sources", []) or []
        tiers = [source_tier(s) for s in sources]
        approved = any(t in (1, 2) for t in tiers) or any(
            _norm_handle(s) in _OFFICIAL_INJURY_N for s in sources)
        if not approved:
            return False, "injury_source_not_approved", report
        report.append(f"injury source ✓ approved ({', '.join('@' + s for s in sources[:2]) or 'n/a'})")

    # 5. Club crest resolvability — for a known PL/aliased club we expect a crest.
    #    Missing crest for a real club is a soft warning (the card still renders a
    #    branded fallback); a foreign club legitimately has no crest.
    anchor = item.get("to_key") or item.get("from_key")
    if anchor:
        safe = anchor.replace(" ", "_").replace("'", "")
        if FPL_LOGO_IDS.get(safe) or Path(f"logos/{safe}.png").exists():
            report.append(f"crest ✓ available for {anchor!r}")
        else:
            report.append(f"crest ⚠ no PL crest for {anchor!r} (branded fallback will be used)")

    # 6. No placeholder/blank text leaking onto the card surface.
    card_fields = ("player", "from_club", "to_club", "fee", "diagnosis",
                   "expected_return", "next_match")
    blob = " ".join(str(item.get(k, "") or "") for k in card_fields).lower()
    for ph in _CARD_PLACEHOLDERS:
        if ph in blob:
            return False, f"placeholder_on_card:{ph!r}", report

    report.append("data accuracy ✓ all card fields verified")
    return True, "ok", report

# ── LABELS ───────────────────────────────────────────────────────────────
APPROVED_LABELS = {
    "TRANSFER", "RUMOUR", "AGREED", "INJURY", "SUSPENSION", "CONTRACT EXTENSION",
    "LOAN", "MANAGER NEWS", "PRESS CONFERENCE", "OFFICIAL", "HISTORICAL",
}
EVENT_PREFIX = {
    "transfer": "TRANSFER", "loan": "LOAN", "loan_option": "LOAN",
    "renewal": "CONTRACT EXTENSION", "stay": "CONTRACT EXTENSION",
    "injury": "INJURY", "suspension": "SUSPENSION", "manager": "MANAGER NEWS",
    "press_conference": "PRESS CONFERENCE",
    "collapse": "TRANSFER",
}

def status_label(story, mode):
    if story.get("historical"): return "HISTORICAL"
    if story.get("collapsed"): return "RUMOUR"
    if mode == "rumour": return "RUMOUR"
    ev = story.get("event")
    tl = (story.get("body", "") + " " + (story.get("headline", "") or "")).lower()
    if ev in ("transfer", "loan", "loan_option") and (story.get("to_key") or story.get("to_club")):
        stage = story.get("stage", 1)
        if stage >= 4 or any(w in tl for w in ("official", "here we go", "completed", "confirmed")):
            return "OFFICIAL"
        # Stage 2-3: verbal agreement reached, medical/paperwork pending → AGREED
        if stage >= 2 or any(w in tl for w in ("agreement", "agreed", "personal terms", "medical", "deal agreed")):
            return "AGREED"
    label = EVENT_PREFIX.get(ev)
    return label if label in APPROVED_LABELS else None

# ── HASHTAGS ─────────────────────────────────────────────────────────────

def build_hashtags(story):
    """SEO hashtag set matching the approved reference format (Aug 2026):
    always-present branded base tags, one category tag, club tag(s), and
    a player tag when available. Confirmed against 3 real reference
    examples the user provided -- #FPL/#FPL2026/#FantasyPremierLeague/
    #FPLVortex appeared in 2 of 3 (the third omitted them, read as an
    incomplete outlier rather than the intended rule, since "same
    language every time" was explicit), and the category-specific tag
    style (#FPLTransfer / #FPLInjury) matches the transfer/injury
    examples' own #TransferNews-adjacent tags reworked into the
    consistent #FPL<Category> family.
    """
    ev = story["event"]
    base = ["#FPL", "#FPL2026", "#FantasyPremierLeague", "#FPLVortex"]

    if ev in ("injury", "suspension"):
        cat = "#FPLNews"  # matches the user's suspension reference exactly
    elif ev in ("transfer", "loan", "loan_option"):
        cat = "#TransferNews"  # matches both transfer references exactly
    elif ev in ("renewal", "stay"):
        cat = "#TransferNews"
    elif ev == "manager":
        cat = "#FPLNews"
    elif ev == "press_conference":
        cat = "#FPLNews"
    else:
        cat = "#FPLNews"

    club_tags = []
    for key, name in ((story.get("to_key"), story.get("to_club")),
                       (story.get("from_key"), story.get("from_club"))):
        ht = hashtag_for(key) or hashtag_for(name)
        if ht and ht not in club_tags:
            club_tags.append(ht)
        if len(club_tags) >= 2:  # both clubs for a transfer, one otherwise
            break

    player_tag = ""
    player = (story.get("display_name") or story.get("player") or "").strip()
    if player:
        # Last name only, matching the reference's #Saka style (not the
        # full "#BukayoSaka") -- short enough to read as a name tag
        # rather than a sentence fragment.
        last = player.split()[-1] if player.split() else player
        player_tag = "#" + re.sub(r"[^A-Za-z0-9]", "", last)

    out = list(base)
    out.append(cat)
    out.extend(club_tags)
    if player_tag and player_tag not in out:
        out.append(player_tag)
    # De-duplicate while preserving order (a club/player tag could
    # coincidentally match a base tag for an unusual name).
    seen = set()
    deduped = []
    for tag in out:
        if tag not in seen:
            seen.add(tag)
            deduped.append(tag)
    return " ".join(deduped)

# ── TWEET TEXT ───────────────────────────────────────────────────────────
# Structured 3-line description that mirrors the player card exactly. No source
# and no date here — those already live on the card. Emojis add appeal; the body
# always fits a free (non-premium) X account's 280-char limit.

def tweet_player_name(story) -> str:
    """The single display name used by BOTH the card and the tweet (no mismatch)."""
    return (story.get("display_name") or story.get("player") or "Player").strip()

def _avail_text(stage) -> str:
    return {4: "FIT AGAIN", 3: "RULED OUT", 2: "MAJOR DOUBT", 1: "BEING ASSESSED"}.get(stage, "BEING ASSESSED")

def _source_line(sources, source_url) -> str:
    """One 'SOURCE — @handle (+N more) [link]' line for transfer/loan posts.
    Always renders a source even with no URL (a URL isn't always available —
    e.g. a Bluesky post the AT-URI couldn't be parsed for); never fabricates
    one that wasn't actually captured from the feed."""
    names = [s for s in (sources or []) if s]
    if not names:
        return "📡 SOURCE — Unverified"
    label = "@" + names[0].lstrip("@")
    if len(names) > 1:
        label += f" +{len(names) - 1} more"
    return f"📡 SOURCE — {label} {source_url}" if source_url else f"📡 SOURCE — {label}"

# ── FIXED-FORMAT POST BODIES (Aug 2026 reference style) ──────────────────
# Same language/structure every time per category, matching the 3 real
# examples the user provided directly. Fields adapt to what the story
# actually has -- a missing field shows "TBD" (per the user's explicit
# instruction), never a skipped line or an invented substitute value.
# Club colour circles come from club_color_emojis() (src/renderer.py),
# derived from the real CLUB_COLORS RGB data -- not a hand-typed mapping.

def _tbd(value):
    return str(value) if value else "TBD"


def format_suspension_post(story) -> str:
    """Verified against the user's own example almost verbatim -- only the
    ⚽🏟️/emoji choices and exact wording were reproduced from what they
    wrote, with real data substituted for Saka/Arsenal.
    """
    player = tweet_player_name(story)
    club_key = story.get("to_key") or story.get("from_key")
    club_name = club_display(club_key) or _tbd(None)
    # CLUB_COLORS (src/constants.py) is keyed on the canonical capitalised
    # form (e.g. "Arsenal"), but story club keys are lowercase -- the same
    # gap hashtag_for() already bridges via resolve_club_key().
    club_emoji = club_color_emojis(resolve_club_key(club_key) or club_key) if club_key else "⚽"
    lines = [
        f"🚨🔴 SUSPENDED! {player} ❌ unavailable for {club_name} due to suspension. ⚽🏟️",
        f"{club_emoji} {club_name.upper()} | Player: {player} | Status: SUSPENDED 🚫",
        "📉 A major FPL blow — check your squad before the deadline! ⏰",
    ]
    return "\n".join(lines) + "\n\n" + build_hashtags(story)


def format_transfer_post(story) -> str:
    """Two real reference examples covered two different transfer shapes
    (a contract renewal at the same club vs a move between two named
    clubs) -- both patterns are built here and selected by which fields
    the story actually has, exactly matching the "adapt to available
    data" instruction.
    """
    player = tweet_player_name(story)
    to_key = story.get("to_key")
    from_key = story.get("from_key")
    to_name = club_display(to_key) or ""
    from_name = club_display(from_key) or ""
    club_emoji = club_color_emojis(resolve_club_key(to_key or from_key) or to_key or from_key) if (to_key or from_key) else "⚽"
    fee = story.get("fee")
    contract = story.get("contract")
    wages = story.get("wages")

    same_club_renewal = (to_key and from_key and to_key == from_key) or (not to_key and from_key)
    if same_club_renewal:
        club_name = to_name or from_name or _tbd(None)
        lines = [
            f"{club_emoji} TRANSFER CONFIRMED! {player} commits their future to {club_name} with a new long-term contract. ✍️",
            f"💰 Contract: {_tbd(contract)} | Wages: {_tbd(wages)} | Transfer Fee: {fee if fee else '£0'}",
            f"🔒 {player} stays at {club_name} — huge news for the club! 🔥",
        ]
    else:
        lines = [
            f"{club_emoji} TRANSFER CONFIRMED! {player} joins {_tbd(to_name)} from {_tbd(from_name)}! 🔥",
            f"🔄 FROM: {_tbd(from_name)} → TO: {_tbd(to_name)} 🏟️",
            f"💰 Fee: {_tbd(fee)} | 📝 Contract: {_tbd(contract)}",
        ]
    return "\n".join(lines) + "\n\n" + build_hashtags(story)


def format_injury_post(story) -> str:
    """No direct reference example was given for injury -- this follows
    the SAME structural pattern as format_suspension_post (the closest
    reference category: also an availability-impact post, same 3-line
    shape) with injury-specific wording and fields, rather than a
    genuinely new, unverified format.
    """
    player = tweet_player_name(story)
    club_key = story.get("to_key") or story.get("from_key")
    club_name = club_display(club_key) or _tbd(None)
    club_emoji = club_color_emojis(resolve_club_key(club_key) or club_key) if club_key else "⚽"
    diagnosis = story.get("diagnosis") or "an injury"
    avail = _avail_text(story.get("stage", 1))

    lines = [
        f"🚨🩹 INJURY! {player} ❌ a doubt for {club_name} with {diagnosis}. ⚽🏟️",
        f"{club_emoji} {club_name.upper()} | Player: {player} | Status: {avail.upper()}",
        "📉 Keep an eye on this one before the FPL deadline! ⏰",
    ]
    return "\n".join(lines) + "\n\n" + build_hashtags(story)


def format_press_conference_post(story) -> str:
    """Build the approved press caption from verified roundup facts."""
    roundup = [
        str(item).strip() for item in (story.get("roundup") or [])
        if str(item).strip()
    ]
    if len(roundup) > 1:
        lines = [
            "🎙️ PREMIER LEAGUE PRESS CONFERENCE ROUND-UP",
            f"{len(roundup)} verified manager updates before the FPL deadline.",
            "All clubs and key quotes are included in the graphic.",
        ]
        return "\n".join(lines) + "\n\n" + build_hashtags(story)

    player = tweet_player_name(story)
    club_key = story.get("to_key") or story.get("from_key")
    club_name = club_display(club_key) or _tbd(None)
    club_emoji = club_color_emojis(resolve_club_key(club_key) or club_key) if club_key else "⚽"
    topic = story.get("quote_topic") or "the upcoming fixture"
    quote = story.get("quote_summary") or _tbd(None)

    lines = [
        f"🎙️ PRESS CONFERENCE! {player} speaks ahead of {club_name}'s next match on {topic}. 📰",
        f"{club_emoji} {club_name.upper()} | Speaker: {player} | Topic: {topic}",
        f'💬 "{quote}"',
    ]
    return "\n".join(lines) + "\n\n" + build_hashtags(story)


def build_tweet_body(story, sources, mode) -> str:
    ev = story.get("event")
    # Fixed-format posts (Aug 2026 reference style) for the 4 categories
    # with an approved format, confirmed/official news only -- rumours
    # and agreed-not-yet-official stages keep the existing richer,
    # stage-aware wording below, since the new formats are written for
    # definite, confirmed news only (matching what every reference
    # example actually was) and would overstate an unconfirmed story if
    # used for one.
    if mode == "confirmed" and not story.get("collapsed"):
        if ev in ("transfer", "loan", "loan_option") and not story.get("is_staff"):
            return format_transfer_post(story)
        if ev == "injury":
            return format_injury_post(story)
        if ev == "suspension":
            return format_suspension_post(story)
        if ev == "press_conference":
            return format_press_conference_post(story)

    player = tweet_player_name(story).upper()
    to_full = club_display(story.get("to_key") or story.get("to_club"))
    from_full = club_display(story.get("from_key") or story.get("from_club"))
    label = status_label(story, mode)

    headline = ""
    details = []   # each entry is one "EMOJI LABEL — VALUE" line

    if ev in ("transfer", "loan", "loan_option"):
        if ev in ("loan", "loan_option"):
            move = "LOAN MOVE"
        elif story.get("is_free"):
            move = "FREE TRANSFER"
        else:
            move = "PERMANENT TRANSFER"
        if story.get("collapsed"):
            headline = f"❌ TRANSFER- {player} MOVE TO {to_full or 'NEW CLUB'} HAS COLLAPSED."
        else:
            if label == "OFFICIAL":
                emoji, status = "✅", "CONFIRMED"
            elif label == "AGREED":
                emoji, status = "🤝", "AGREEMENT REACHED —"
            elif label == "RUMOUR":
                emoji, status = "👀", "LINKED WITH A"
            else:
                emoji, status = ("🔄" if move == "LOAN MOVE" else "🔵"), "CONFIRMED"
            if from_full and to_full:
                route = f" FROM {from_full.upper()} TO {to_full.upper()}"
            elif to_full:
                route = f" TO {to_full.upper()}"
            elif from_full:
                route = f" — SET TO LEAVE {from_full.upper()}"
            else:
                route = ""
            prefix = "LOAN" if move == "LOAN MOVE" else "TRANSFER"
            headline = f"{emoji} {prefix}- {player} {status} {move}{route}."
        # Unambiguous machine- and human-readable status, independent of the
        # headline wording above (which varies by stage/label) — a reader
        # scanning only this line always sees exactly CONFIRMED or RUMOUR.
        details.append("✅ STATUS — CONFIRMED" if mode == "confirmed" else "🔄 STATUS — RUMOUR")
        # Always exactly 2 detail lines (no "undisclosed" filler).
        fee_text = story.get("fee")
        contract_text = story.get("contract")
        stage_labels = {4: "COMPLETED & OFFICIAL", 3: "PAPERWORK UNDERWAY",
                        2: "AGREEMENT REACHED", 1: "IN PROGRESS"}
        stage_text = stage_labels.get(story.get("stage", 1), "CONFIRMED")
        if fee_text:
            details.append(f"💰 FEE — {fee_text}")
        else:
            details.append(f"🔄 DEAL TYPE — {move}")
        if contract_text:
            details.append(f"📝 CONTRACT — {contract_text}")
        else:
            details.append(f"📊 STAGE — {stage_text}")
        details.append(_source_line(sources, story.get("source_url")))

    elif ev in ("injury", "suspension"):
        club = (to_full or from_full).upper()
        club_part = f" ({club})" if club else ""
        if ev == "suspension":
            headline = f"🟥 SUSPENSION- {player}{club_part} IS SUSPENDED."
            details.append(f"⛔ REASON — {story['diagnosis'] if story.get('diagnosis') else 'Red card / disciplinary'}")
            details.append(f"📅 STATUS — {_avail_text(story.get('stage', 1))}")
        else:
            headline = f"🚑 INJURY- {player}{club_part} {_avail_text(story.get('stage', 1))}."
            details.append(f"🏥 DIAGNOSIS — {story['diagnosis'] if story.get('diagnosis') else 'Injury confirmed — full assessment pending'}")
            details.append(f"⏱️ RETURN — {story.get('expected_return') or 'Exact return date to be announced'}")

    elif ev in ("renewal", "stay"):
        club = (from_full or to_full).upper()
        headline = f"📝 CONTRACT- {player} SIGNS A NEW DEAL" + (f" AT {club}" if club else "") + "."
        details.append(f"📝 TERMS — {story['contract'] if story.get('contract') else 'Contract length to be confirmed'}")
        details.append(f"🏟️ CLUB — {club if club else 'To be announced'}")

    elif ev == "manager":
        club = (to_full or from_full).upper()
        role = story.get("staff_role")
        if role and role != "staff":
            role_u = role.upper()
            action = story.get("staff_action")
            if action == "departure":
                headline = f"👔 STAFF- {player} LEAVES {club} AS {role_u}." if club else f"👔 STAFF- {player} LEAVES ROLE AS {role_u}."
            elif action == "appointment":
                headline = f"👔 STAFF- {player} APPOINTED {club} {role_u}." if club else f"👔 STAFF- {player} APPOINTED AS {role_u}."
            else:
                headline = (f"👀 STAFF- {player} LINKED WITH A {role_u} ROLE"
                            + (f" AT {club}" if club else "") + ".")
            details.append(f"📝 CONTRACT — {story['contract'] if story.get('contract') else 'Details pending'}")
        else:
            headline = f"🎩 MANAGER- {player} LINKED WITH THE {club or 'CLUB'} JOB."
            details.append(f"🏟️ CLUB — {club if club else 'To be confirmed'}")
        details.append(f"🔄 ROLE — {role.upper() if role and role != 'staff' else 'HEAD COACH'}")

    else:
        headline = f"🔵 NEWS- {player}."
        details.append("📰 UPDATE — Latest football news.")
        details.append("🏴󠁧󠁢󠁥󠁮󠁧󠁿 LEAGUE — PREMIER LEAGUE")

    lines = [headline] + details
    return "\n".join(lines) + "\n\n" + build_hashtags(story)

def twitter_len(text: str) -> int:
    url_re = re.compile(r'https?://\S+|www\.\S+')
    urls = url_re.findall(text)
    stripped = url_re.sub("", text)
    weight = 23 * len(urls)
    for ch in stripped:
        o = ord(ch)
        weight += 1 if (o <= 0x10FF or 0x2000 <= o <= 0x200D or 0x2010 <= o <= 0x201F or 0x2032 <= o <= 0x2037) else 2
    return weight

def trim_for_twitter(body: str, limit: int = 278) -> str:
    if twitter_len(body) <= limit: return body
    parts = body.rsplit("\n\n", 1)
    if len(parts) == 2 and parts[1].strip().startswith("#"):
        head, tags = parts[0], parts[1].split()
        while tags and twitter_len(head + "\n\n" + " ".join(tags)) > limit: tags.pop()
        cand = head + ("\n\n" + " ".join(tags) if tags else "")
        if twitter_len(cand) <= limit: return cand
        body = head
    out = ""
    for ch in body:
        if twitter_len(out + ch) > limit - 1: break
        out += ch
    return out.rstrip() + "…"



# ── QUEUE ARCHIVE MANAGEMENT ─────────────────────────────────────────────

def _slug(item: dict) -> str:
    return re.sub(r'[^a-z0-9_]', '', item["key"]) + f"_s{item['stage']}"

def save_draft(item: dict, body: str, image_path: str) -> str:
    # Safely creates and organizes drafts folder path hierarchies
    import shutil
    to_key = item.get("to_key") or ""
    from_key = item.get("from_key") or ""
    anchor_key = to_key or from_key
    ev = item.get("event", "transfer")
    
    if ev in ("loan", "loan_option"): event_folder = "Loans"
    elif ev == "injury": event_folder = "Injuries"
    elif ev == "suspension": event_folder = "Suspensions"
    elif ev == "manager": event_folder = "Managers"
    elif ev in ("renewal", "stay"): event_folder = "Contracts"
    elif ev == "official_statement": event_folder = "Official Statements"
    else: event_folder = "Transfers"

    raw_folder = club_display(anchor_key) if anchor_key else "Miscellaneous"
    club_folder = re.sub(r"[^A-Za-z0-9 ._-]", "", raw_folder).strip() or "Miscellaneous"

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    folder = Path("fpl_drafts") / today / club_folder / event_folder
    folder.mkdir(parents=True, exist_ok=True)
    base_name = _slug(item)

    final_image = folder / f"{base_name}.png"
    if Path(image_path).exists():
        shutil.copy2(image_path, final_image)
        print(f"✅ Image saved: {final_image}")
    else:
        print(f"  [WARN] Image missing for {base_name}")

    txt_path = folder / f"{base_name}.txt"
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(body)
        f.write(f"\n\n---\nSources: {', '.join(item.get('sources', []))}")
        f.write(f"\nGenerated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
        f.write(f"\nSlug: {base_name}")

    print(f"✅ DRAFT READY ➔ {folder}/{base_name}.png")
    return str(final_image)

def move_to_posted(item: dict):
    src = PENDING_DIR / f"{_slug(item)}.json"
    dst = POSTED_DIR / f"{_slug(item)}.json"
    try:
        if src.exists(): src.rename(dst)
        else: json.dump(item, open(dst, "w", encoding="utf-8"), indent=2, default=str)
    except Exception as e:
        print(f"  [QUEUE] Could not archive tracking payload json file: {e}")


def record_posted(item, data):
    if item.get("id") and item["id"] not in data["posted_ids"]:
        data["posted_ids"].append(item["id"])
    data["stories"][item["key"]] = {
        "stage": item["stage"], "player": item["player"],
        "to_key": item.get("to_key"), "event": item["event"],
        "status": "collapsed" if item.get("collapsed") else "active",
        "sources": item["sources"], "last_updated": datetime.now(timezone.utc).isoformat(),
    }
    if item.get("x_post_id"):
        data["stories"][item["key"]].update({
            "x_post_id": item["x_post_id"], "x_post_url": item["x_post_url"],
        })
        if item.get("fpl_update_id"):
            data.setdefault("published_fpl_updates", {})[item["fpl_update_id"]] = item["x_post_id"]
        if item.get("fpl_state_key"):
            data.setdefault("published_availability_states", {})[item["fpl_state_key"]] = item["x_post_id"]
        if item.get("club_move_key"):
            data.setdefault("published_club_moves", {})[item["club_move_key"]] = {"source_at":item["created_at"],"x_post_id":item["x_post_id"]}
    record_content_dedup(item, data)
    increment_daily(data)
    save_data(data)
    move_to_posted(item)

def checkpoint_news_receipt(data):
    """Persist the write-ahead receipt on main before the external side effect.
    Enabled only for the production Actions publisher, not local tests/previews.
    A failed push blocks submission; never force-push or forget an uncertain send.
    """
    save_data(data)
    if not _env_flag("NEWS_DURABLE_RECEIPTS"):
        return
    path = POSTED_FILE.as_posix()
    try:
        subprocess.run(["git","add","--",path],check=True,timeout=30,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        diff = subprocess.run(["git","diff","--cached","--quiet","--",path],timeout=30)
        if diff.returncode not in (0,1):
            raise RuntimeError("cannot inspect staged state")
        if diff.returncode == 1:
            subprocess.run(["git","-c","user.name=fpl-vortex-bot","-c",
                            "user.email=bot@users.noreply.github.com","commit",
                            "-m","persist X receipt [skip ci]","--",path],
                           check=True,timeout=30,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        for _ in range(3):
            subprocess.run(["git","pull","--rebase","--autostash","origin","main"],
                           check=True,timeout=60,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            pushed = subprocess.run(["git","push","origin","HEAD:main"],timeout=60,
                                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            if pushed.returncode == 0:
                break
        else:
            raise RuntimeError("cannot persist news receipt after three attempts")
    except (OSError,RuntimeError,subprocess.SubprocessError) as exc:
        raise XBackoffError("receipt_checkpoint_failed",
                            "Unable to persist X receipt on main; inspect before retrying") from exc


def _save_confirmed_buffer_post(item, data, delivery):
    item["x_post_id"] = delivery.tweet_id
    item["x_post_url"] = delivery.url
    decision = item.get("_v2_decision")
    if decision and _VERIFICATION_RUNTIME is not None and not item.get("_fotmob_confirmed"):
        try:
            _VERIFICATION_RUNTIME.repository.mark_published(
                V2VerificationDecision.from_dict(decision), platform_post_id=delivery.tweet_id,
            )
        except Exception:
            print("[BUFFER-X] V2 receipt update failed; preserving the confirmed X ID in the posting ledger.")
    if data.get("buffer_x_pending", {}).get("canary"):
        data["buffer_x_canary_post_id"] = delivery.tweet_id
    data.pop("buffer_x_pending", None)
    record_posted(item, data)
    checkpoint_news_receipt(data)
    print(f"[BUFFER-X] Confirmed on X: {delivery.url}")


def _scheduled_news_hold():
    if os.getenv("ENFORCE_X_WINDOW") == "true":
        from src.routine_policy import news_hold
        return news_hold(datetime.now(timezone.utc))
    return None


async def _submit_buffer_x(client, caption, image, item, data):
    if _scheduled_news_hold():
        return False
    asset = await client.upload_media(image, media_type="image/png")
    if item.get("_direct_fpl") and not official_news.fresh(item.get("created_at"), datetime.now(timezone.utc)):
        print("  POST BLOCKED (official update expired before Buffer submission)")
        return False
    if item.get("_fotmob_confirmed") and _fotmob_move(item) is None:
        print("  POST BLOCKED (confirmed move expired before Buffer submission)")
        return False
    if _scheduled_news_hold():
        return False
    pending = {"item": dict(item), "canary": os.getenv("BUFFER_X_MODE") == "canary"}
    data["buffer_x_pending"] = pending
    checkpoint_news_receipt(data)
    # The durable checkpoint may itself take time.
    if (_scheduled_news_hold() or (item.get("_direct_fpl") and not official_news.fresh(item.get("created_at"), datetime.now(timezone.utc)))
            or (item.get("_fotmob_confirmed") and _fotmob_move(item) is None)):
        data.pop("buffer_x_pending", None)
        checkpoint_news_receipt(data)
        return False
    try:
        post = await client.submit(caption, asset, expires_at=official_news.parse_stamp(item.get("created_at"))+timedelta(hours=24)) if os.getenv("X_ACCOUNT_POLICY_REQUIRED")=="true" and official_news.parse_stamp(item.get("created_at")) else await client.submit(caption, asset)
    except BufferDeferred as exc:
        data.pop("buffer_x_pending", None)
        checkpoint_news_receipt(data)
        print(f"[X POLICY] News retained while eligible: {exc}")
        return False
    except BufferRejected:
        data.pop("buffer_x_pending", None)
        checkpoint_news_receipt(data)
        raise
    pending["id"] = post["id"]
    checkpoint_news_receipt(data)
    delivery = buffer_x_receipt(post)
    for delay in (3, 7, 15):
        if delivery is not None:
            break
        await asyncio.sleep(delay)
        delivery = buffer_x_receipt(await client.fetch(pending["id"]))
    if delivery is None:
        print("[BUFFER-X] Accepted by Buffer; no X permalink yet. Waiting without resubmitting.")
        raise XBackoffError("buffer_receipt_pending", "Buffer accepted the post but X has not confirmed it")
    _save_confirmed_buffer_post(item, data, delivery)
    return True


# ── X SAFETY: ERROR CLASSIFICATION & BACK-OFF ────────────────────────────
# X returns numeric error codes when it doesn't like our activity. Retrying on
# the wrong one is what gets an account locked. We classify the error and react:
#   duplicate (187)         -> tweet already exists; record dedup, never retry.
#   flagged   (226/326/64)  -> automation/spam/locked/suspended; STOP + cooldown.
#   rate_limited (429/88)   -> too many requests; STOP + short cooldown.
#   transient               -> network/parse blip; one cautious retry is allowed.
_X_DUPLICATE_CODES = {"187"}
_X_FLAG_CODES = {"226", "326", "334", "64", "261"}   # automated / locked / suspended
_X_RATELIMIT_CODES = {"429", "88"}
_X_AUTH_CODES = {"32", "89", "99", "135", "215", "401"}  # bad/expired posting cookies

class XBackoffError(Exception):
    """Raised when X signals automation/rate-limit. The posting run must abort
    immediately and back off — these are never safe to retry."""
    def __init__(self, kind, original):
        super().__init__(f"{kind}: {original}")
        self.kind = kind

def classify_x_error(exc) -> str:
    s = str(exc).lower()
    cls = type(exc).__name__.lower()
    # Pull any explicit "code": NNN values out of the error payload.
    codes = set(re.findall(r'code["\']?\s*[:=]\s*["\']?(\d+)', s))
    if codes & _X_DUPLICATE_CODES or "duplicate" in s or "duplicatetweet" in cls:
        return "duplicate"
    if codes & _X_RATELIMIT_CODES or "toomanyrequests" in cls or "rate limit" in s:
        return "rate_limited"
    if (codes & _X_FLAG_CODES or "automated" in s or "spam" in s or "locked" in s
            or "suspend" in s or "accountlocked" in cls or "accountsuspended" in cls):
        return "flagged"
    if (codes & _X_AUTH_CODES or "could not authenticate" in s or "unauthorized" in cls
            or "bad authentication" in s or "invalid or expired token" in s):
        return "auth"
    return "transient"

def _set_cooldown(data, kind):
    """Persist a back-off window so subsequent runs don't keep hitting X while flagged."""
    mins = COOLDOWN_FLAGGED_MIN if kind == "flagged" else COOLDOWN_RATELIMIT_MIN
    until = datetime.now(timezone.utc) + timedelta(minutes=mins)
    data["cooldown_until"] = until.isoformat()
    save_data(data)
    print(f"  [X-SAFETY] {kind.upper()} detected — backing off {mins} min "
          f"(until {until.isoformat()}). No further posts will be attempted until then.")

def in_cooldown(data) -> bool:
    cu = data.get("cooldown_until")
    if not cu:
        return False
    try:
        return datetime.now(timezone.utc) < datetime.fromisoformat(cu)
    except Exception:
        return False

_LIVE_FOTMOB_MOVES: dict[str, fotmob_confirmed.ConfirmedMove] = {}


def _fotmob_move(item):
    if item.get("_fotmob_confirmed") is not True:
        return None
    move = _LIVE_FOTMOB_MOVES.get(item.get("id"))
    return move if move and move.is_fresh(datetime.now(timezone.utc)) else None


def _fotmob_item(move):
    return {
        "id": move.key, "key": move.key, "player": move.name, "display_name": move.name,
        "from_club": move.origin, "to_club": move.destination,
        "from_key": resolve_club_key(move.origin), "to_key": resolve_club_key(move.destination),
        "event": "loan" if move.kind == "Loan" else "renewal" if move.kind == "Contract extension" else "transfer",
        "stage": 4, "sources": [move.source_id], "mode": "confirmed",
        "source_url": official_news.API if move.source_id == "official.fpl" else fotmob_confirmed.URL,
        "created_at": move.published.isoformat(), "club_move_key": official_news.route_key(move),
        "fee": move.fee, "contract": move.term, "transfer_kind": move.kind,
        "_fotmob_confirmed": True,
    }


def _render_fotmob_move(move, path, fpl=None):
    # Only called with a move from this process's fetched Confirmed list.
    # No legacy source, confidence score, waiting period or corroborator.
    preview = SimpleNamespace(
        may_publish=True, event_type=EventType.CONTRACT if move.kind == "Contract extension" else EventType.TRANSFER, status=EventStatus.COMPLETED,
        verified_facts=move.facts(), authority_kind="fotmob_confirmed" if move.source_id == fotmob_confirmed.SOURCE_ID else "fpl_registration",
        authority_source_ids=[move.source_id], source_ids=[move.source_id],
        created_at=move.published.isoformat(),
    )
    return MasterGraphicRenderer(_VERIFICATION_RUNTIME.sources, fpl_data=fpl).render(preview, path)


async def post_item(post_client, item, data):
    if _env_flag("CONDITIONAL_DIGESTS_ONLY"):
        return False
    if _env_flag("DAILY_AVAILABILITY_ONLY") and not item.get("_fotmob_confirmed"):
        return False
    transfer = _fotmob_move(item)
    v2_decision = None
    if item.get("_fotmob_confirmed"):
        if transfer is None or _VERIFICATION_RUNTIME is None:
            print("  POST BLOCKED (missing fresh FotMob Confirmed decision)")
            return False
        item.update(_fotmob_item(transfer))
        item["draft_caption"] = transfer.caption()
    else:
        # HARD AUTHORITY BOUNDARY: legacy candidates can never reach X. The signed
        # V2 decision object must still have every critical gate in PASS state.
        if not item.get("_v2_verified") or _VERIFICATION_RUNTIME is None:
            print(f"  POST BLOCKED (missing_v2_authority): {item.get('player')!r}")
            return False
        try:
            v2_decision = V2VerificationDecision.from_dict(item["_v2_decision"])
        except Exception as exc:
            print(f"  POST BLOCKED (invalid_v2_decision:{exc}): {item.get('player')!r}")
            return False
        if not v2_decision.may_publish:
            print(f"  POST BLOCKED (v2_critical_gate_not_passed): {item.get('player')!r}")
            return False
        if not _VERIFICATION_RUNTIME.decision_integrity_ok(v2_decision):
            print(f"  POST BLOCKED (v2_decision_integrity): {item.get('player')!r}")
            return False
        if (set(v2_decision.authority_source_ids or v2_decision.source_ids) != {"official.fpl"}
                or v2_decision.event_type not in {EventType.INJURY, EventType.SUSPENSION}
                or v2_decision.source_url != "https://fantasy.premierleague.com/api/bootstrap-static/"):
            print("  POST BLOCKED (source or event outside live FPL/FotMob policy)")
            return False
        if v2_decision.authority_kind != "direct_fpl_availability":
            print("  POST BLOCKED (legacy availability decision; refresh direct API)")
            return False
        if v2_decision.authority_kind == "direct_fpl_availability":
            if not official_news.fresh(v2_decision.verified_facts.get("fpl_source_at"), datetime.now(timezone.utc)):
                print("  POST BLOCKED (official update expired before submission)")
                return False
            item["_direct_fpl"] = True
            item["fpl_state_key"] = v2_decision.verified_facts["fpl_state_key"]
            item["fpl_update_id"] = v2_decision.verified_facts["fpl_update_id"]
            item["created_at"] = v2_decision.verified_facts["fpl_source_at"]
        if _VERIFICATION_RUNTIME.repository.has_publication_fingerprint(v2_decision.fingerprint):
            print(f"  POST BLOCKED (v2_database_duplicate): {item.get('player')!r}")
            return False
        # Never trust a caption carried from a mutable queue file; deterministically
        # regenerate it from the verified fact set immediately before posting.
        try:
            item["draft_caption"] = _VERIFICATION_RUNTIME.renderer.render(v2_decision)
        except Exception as exc:
            print(f"  POST BLOCKED (v2_render:{exc}): {item.get('player')!r}")
            return False

    # Refresh dedup memory from origin/main right before checking — a long
    # or queued run can be posting minutes-to-hours after job start, and
    # another run may have already posted (and pushed) this exact story in
    # the meantime. See resync_dedup_state_from_origin() docstring.
    try:
        data = resync_dedup_state_from_origin(data)
    except DedupStateUnavailableError as exc:
        # Never post against a stale or unverifiable duplicate ledger.
        raise XBackoffError("dedup_state_unavailable", exc) from exc

    if item.get("_direct_fpl") and (not official_news.fresh(item.get("created_at"), datetime.now(timezone.utc))
            or official_news.availability_duplicate(item, data)):
        print("  POST BLOCKED (stale or duplicate direct official state)")
        return False
    if item.get("fpl_update_id") in published_updates(data):
        print(f"  POST BLOCKED (official_fpl_update_already_published): {item.get('player')!r}")
        return False

    if transfer is not None:
        # A precise event key covers repeat polls, fee corrections and reruns
        # without suppressing a different move for that same player.
        dup, dreason = official_news.move_duplicate(transfer, data, datetime.now(timezone.utc)), "confirmed_move_already_published"
    elif item.get("_direct_fpl"):
        dup, dreason = official_news.availability_duplicate(item, data), "official_state_already_published"
    else:
        dup, dreason = is_duplicate_content(item, data)
    if dup:
        print(f"  POST BLOCKED (duplicate:{dreason}): {item.get('player')!r}")
        if item.get("id") and item["id"] not in data["posted_ids"]:
            data["posted_ids"].append(item["id"]); save_data(data)
        return False
    image_path = (str(PENDING_DIR / f"{_slug(item)}.png") if transfer is not None
                  else item.get("draft_image") or str(PENDING_DIR / f"{_slug(item)}.png"))
    caption = item["draft_caption"]
    from src.verification.renderer import twitter_weight
    if not caption or len(caption) > 280 or twitter_weight(caption) > 280:
        print("  POST BLOCKED (caption exceeds standard X limit)")
        return False

    def _img_ok():
        path = Path(image_path)
        if not path.is_file() or path.stat().st_size < 1000:
            return False
        return transfer is None or hashlib.sha256(path.read_bytes()).hexdigest() == item.get("_fotmob_image_sha256")

    if not _img_ok():
        print(f"  [IMG] V2 card missing — regenerating from verified facts: {item.get('player')!r}")
        try:
            if transfer is not None:
                _render_fotmob_move(transfer, image_path)
                item["_fotmob_image_sha256"] = hashlib.sha256(Path(image_path).read_bytes()).hexdigest()
            else:
                create_verified_card(
                    v2_decision, _VERIFICATION_RUNTIME.sources, image_path,
                    require_fpl_visuals=True,
                )
        except Exception as e:
            print(f"  [IMG] verified-card regeneration raised: {e}")
    if not _img_ok():
        print(f"  POST BLOCKED (no image could be produced): {item.get('player')!r}")
        return False

    # A render failure does not raise — it writes a flat 3840x2160 rectangle,
    # which is several hundred KB of solid colour and sails through every size
    # check above. image_is_blank() is the only thing that can tell the two
    # apart, and until now it ran solely inside run_dry_run(), so a failed
    # render on the live path published an empty card.
    if image_is_blank(image_path):
        print(f"  POST BLOCKED (card rendered blank): {item.get('player')!r}")
        return False

    if (item.get("_direct_fpl") and not official_news.fresh(item.get("created_at"), datetime.now(timezone.utc))) or (transfer is not None and not transfer.is_fresh(datetime.now(timezone.utc))):
        print("  POST BLOCKED (source expired during rendering)")
        return False

    if DRY_RUN:
        print(f"  [DRY RUN] would post: {item.get('player')!r} — {item.get('event')} "
              f"| card {image_path} | {len(caption)} chars. No X call made.")
        return False

    if isinstance(post_client, BufferX):
        try:
            return await _submit_buffer_x(post_client, caption, image_path, item, data)
        except BufferError as exc:
            raise XBackoffError("buffer_delivery_error", exc) from exc

    receipt = None
    try:
        media_id = await post_client.upload_media(image_path, media_type="image/png")
        if item.get("_direct_fpl") and not official_news.fresh(item.get("created_at"), datetime.now(timezone.utc)):
            return False
        if transfer is not None and not transfer.is_fresh(datetime.now(timezone.utc)):
            return False
        receipt = await create_tweet_confirmed(
            post_client, text=caption, media_ids=[media_id],
        )

    except UnconfirmedPostError as exc:
        print(f"  [X-DELIVERY] {exc}. Stopping without marking this story posted.")
        raise XBackoffError("unconfirmed", exc) from exc

    except Exception as exc:
        kind = classify_x_error(exc)
        if kind == "duplicate":
            # X already has this tweet. Record dedup so we NEVER try it again,
            # but don't count it against today's quota (nothing new was posted).
            print(f"  [X-SAFETY] DUPLICATE (187) — already on X; recording dedup, will not retry: {item.get('player')!r}")
            if item.get("id") and item["id"] not in data["posted_ids"]:
                data["posted_ids"].append(item["id"])
            if v2_decision is not None:
                try:
                    _VERIFICATION_RUNTIME.repository.mark_published(v2_decision)
                except Exception:
                    pass
            record_content_dedup(item, data)
            save_data(data)
            move_to_posted(item)
            return False
        if kind in ("flagged", "rate_limited"):
            # Automation/spam/rate-limit flag — abort the whole run, do not retry.
            _set_cooldown(data, kind)
            raise XBackoffError(kind, exc) from exc
        if kind == "auth":
            # Posting cookies are invalid/expired — EVERY post will fail the same
            # way, so abort once with an actionable message (no cooldown; a re-run
            # works immediately after the cookies are refreshed).
            print("  [X-AUTH] ❌ X rejected the login (code 32 / 401 'Could not "
                  "authenticate you'). The posting cookies are expired or wrong.\n"
                  "          Refresh the GitHub Secrets X_POST_AUTH_TOKEN and "
                  "X_POST_CT0_TOKEN, then re-run. Nothing was posted; account is NOT flagged.")
            raise XBackoffError("auth", exc) from exc
        # transient -> let the caller's single cautious retry handle it.
        raise

    if receipt is not None:
        item["x_post_id"] = receipt.tweet_id
        item["x_post_url"] = receipt.url
        if v2_decision is not None:
            try:
                _VERIFICATION_RUNTIME.repository.mark_published(
                    v2_decision, platform_post_id=receipt.tweet_id,
                )
            except Exception as exc:
                # X already confirmed acceptance. Never retry this item in the same run.
                print(f"  [V2-LEDGER] publication ledger failed after X success: {exc}")
        record_posted(item, data)
        label = transfer.source_id if transfer is not None else f"V2 {v2_decision.status.value}"
        print(f"  ✅ POSTED [{label}]: {item['player']} — {item['event']} | {receipt.url}")
        return True

    return False
  # ── SCRAPER CORE (100% FREE RSS) ─────────────────────────────────────────
MAX_TWEET_AGE_DAYS = 3

# SETTLE-TIME GATE: a transfer/loan story from a non-official/non-elite
# source (tier 3 trusted media or an unrecognized account) must have been
# sitting in the pipeline for at least this long before it's allowed to
# actually post, even once classify_post() calls it "confirmed" — many
# reported deals get denied within the hour, and this gives that a chance
# to happen before publishing rather than after. Official (tier 1) and
# elite (tier 2: Romano/Ornstein/Sky/BBC/Athletic) sources bypass this —
# their "here we go"/official wording is already about as final as
# football reporting gets, so an artificial delay adds latency without
# reducing the false-positive rate for those tiers specifically.
MIN_CONFIRM_SETTLE_MINUTES = _env_int("MIN_CONFIRM_SETTLE_MINUTES", 45)

def _age_minutes(first_seen) -> float:
    """Minutes since `first_seen` (an ISO timestamp), or 0 if unparseable —
    fails toward "not yet settled" (0 minutes old), never toward posting."""
    dt = _parse_rss_date(first_seen)
    if dt is None:
        return 0.0
    return (datetime.now(timezone.utc) - dt).total_seconds() / 60


def settle_time_ok(story: dict) -> bool:
    """True if a 'confirmed' transfer/loan story is allowed to actually post
    right now. Official (tier 1) and elite (tier 2) sources bypass the wait
    entirely; everything else must have been seen for at least
    MIN_CONFIRM_SETTLE_MINUTES first — see the constant's docstring for why.
    Non-transfer/loan events (injury, manager, renewal, ...) are untouched by
    this gate and always return True."""
    if story.get("event") not in ("transfer", "loan", "loan_option"):
        return True
    tiers = [source_tier(s) for s in (story.get("sources") or [])]
    if any(t in (1, 2) for t in tiers):
        return True
    return _age_minutes(story.get("first_seen")) >= MIN_CONFIRM_SETTLE_MINUTES

def fetch_fpl_injury_news(fpl_data, ledger=None) -> list:
    """Direct API records; strict 24h freshness, no third-party confirmation."""
    out = []
    now = datetime.now(timezone.utc)
    for row in official_news.observe(fpl_data, ledger if ledger is not None else {}, now):
        player = row["player"]
        club = row["club"]
        if not club:
            continue
        club_key = resolve_club_key(club)
        status, chance, news_text = row["status"], row["chance"], row["news"]
        event = row["event"]
        display = {"i":"OUT","s":"SUSPENDED","d":"DOUBTFUL","u":"OUT","n":"OUT","a":"AVAILABLE"}[status]
        text = f"{player}: {news_text}"
        out.append({"id":row["id"],"text":text,"media_url":None,
                    "created_at":row["source_at"],"username":"officialfpl",
                    "_fpl_pre_built":{"fpl_update_id":row["id"],"fpl_state_key":row["state"],
                        "_direct_fpl":True,"_official_record":row,
                        "player":player,"display_name":player,"verified_player_code":row["code"],
                        "event":event,"stage":4,"from_key":club_key,"to_key":None,
                        "from_club":club,"to_club":"","diagnosis":news_text,"expected_return":None,
                        "fee":None,"contract":None,"is_free":False,"collapsed":False,"historical":False,
                        "headline":text,"body":news_text,"raw_text":text,"from_video":False,
                        "has_written_claim":True,"chance_of_playing":chance,
                        "availability_status":display,"sources":["official.fpl"]}})
    print(f"  [FPL-INJURY] {len(out)} fresh official availability item(s).")
    return out


def _parse_rss_date(raw):
    """Parse a date string in RFC 2822 (RSS) or ISO 8601 (FPL API, Bluesky) format."""
    if not raw: return None
    # RFC 2822 — standard RSS/Atom pubDate: "Mon, 23 Jul 2026 10:00:00 +0000"
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        pass
    # ISO 8601 — FPL bootstrap-static news_added, Bluesky createdAt:
    # "2026-07-23T10:00:00Z" / "2026-07-23T10:00:00.123Z" / "2026-07-23T10:00:00+00:00"
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None

def tweet_too_old(created_at, max_days=MAX_TWEET_AGE_DAYS, unknown_is_old=True):
    """Checks if an item is older than max_days. 
    Kept the name tweet_too_old so the internal validation gates do not break."""
    dt = _parse_rss_date(created_at)
    if dt is None: return unknown_is_old
    age = datetime.now(timezone.utc) - dt
    return age.total_seconds() > max_days * 86400

# Alias mapping so both function name variations work cleanly across your script
item_too_old = tweet_too_old

# ── VERIFICATION ENGINE V2 LIVE PIPELINE ─────────────────────────────────
def _v2_refine_candidate_hint(story: dict, source_item: dict, runtime) -> None:
    """Replace the legacy default only when V2 finds a grounded event predicate."""
    try:
        document = runtime.documents.from_item(_v2_document_item(source_item))
        classified = runtime.extractor.classifier.classify(document, None)
    except Exception:
        return
    mapping = {
        "TRANSFER": "transfer", "INJURY": "injury", "SUSPENSION": "suspension",
        "PRESS_CONFERENCE": "press_conference",
        "MANAGER": "manager", "CONTRACT": "renewal",
        "OFFICIAL_STATEMENT": "official_statement",
    }
    if (
        classified.event_type.value in mapping
        and classified.event_certainty >= runtime.config.threshold("event_certainty_min")
    ):
        story["event"] = mapping[classified.event_type.value]
        if classified.event_type.value == "OFFICIAL_STATEMENT":
            story["player"] = None


def _v2_group_key(story: dict, item_id: str) -> str:
    """Group competing claims by subject + event family, deliberately excluding
    destination club so Arsenal/Chelsea claims about one player are compared as
    conflicts rather than becoming unrelated stories."""
    player = _norm_text(story.get("player") or "")
    event = str(story.get("event") or "unknown").lower()
    family = (
        "transfer" if event in {"transfer", "loan", "loan_option", "free_transfer", "release"}
        else "contract" if event in {"renewal", "stay", "contract_extension"}
        else "manager" if event in {"manager", "managerial_change", "staff_appointment", "staff_departure"}
        else event
    )
    return f"{player or 'unknown-' + item_id}|{family}"


def _v2_document_item(item: dict) -> dict:
    """Copy only immutable source-document fields into an observation."""
    keys = (
        "id", "document_id", "title", "summary", "full_text", "text", "source_url",
        "publisher_url", "publisher_name", "source_id", "source_hint",
        "source_handle", "username", "transport", "configured_direct_feed",
        "declared_sport", "created_at", "published_at", "fetched_at", "feed_id",
        "metadata", "_fpl_pre_built",
    )
    return {key: item.get(key) for key in keys if key in item}


def _v2_project_verified_facts(item: dict, decision: V2VerificationDecision) -> None:
    """Project only verified facts back onto the legacy card/post envelope."""
    facts = decision.verified_facts
    item["player"] = facts.get("subject_name") or facts.get("club_name") or item.get("player")
    item["display_name"] = item["player"]
    item["event"] = {
        "TRANSFER": "loan" if facts.get("transfer_kind") == "loan" else "transfer",
        "INJURY": "injury",
        "SUSPENSION": "suspension",
        "PRESS_CONFERENCE": "press_conference",
        "MANAGER": "manager",
        "CONTRACT": "renewal",
        "OFFICIAL_STATEMENT": "official_statement",
    }.get(decision.event_type.value, item.get("event"))
    transfer_kind = str(facts.get("transfer_kind") or "").strip().casefold()
    is_free_transfer = (
        decision.event_type.value == "TRANSFER"
        and transfer_kind in {"free", "free transfer"}
    )
    if is_free_transfer:
        item["is_free"] = True
        # Do not let an unverified legacy/parser origin leak back into the
        # posting envelope when V2 intentionally verified a free-agent move.
        if not facts.get("club_from_name"):
            item["from_club"] = None
            item["from_key"] = None
    if facts.get("club_from_name"):
        item["from_club"] = facts["club_from_name"]
        item["from_key"] = resolve_club_key(facts["club_from_name"])
    if facts.get("club_to_name"):
        item["to_club"] = facts["club_to_name"]
        item["to_key"] = resolve_club_key(facts["club_to_name"])
    if facts.get("club_name"):
        item["from_club"] = facts["club_name"]
        item["from_key"] = resolve_club_key(facts["club_name"])
    item["fee"] = facts.get("fee")
    item["contract"] = facts.get("contract_length")
    item["market_value"] = facts.get("market_value")
    item["position"] = facts.get("position")
    item["diagnosis"] = facts.get("injury_status") or facts.get("suspension_status")
    item["expected_return"] = facts.get("return_date")
    item["staff_action"] = facts.get("manager_action")
    item["quote_summary"] = facts.get("quote_summary")
    item["quote_topic"] = facts.get("quote_topic")
    if decision.event_type.value == "PRESS_CONFERENCE":
        for field in ("latest_news", "key_quotes", "manager_notes", "roundup"):
            if facts.get(field):
                item[field] = facts[field]
    is_reported = is_reported_transfer(decision)
    item["stage"] = (
        {"TALKS": 1, "NEGOTIATION": 1, "BID": 1,
         "AGREEMENT": 2, "MEDICAL": 3, "HERE_WE_GO": 3}.get(
            decision.status.value, 4
        )
        if is_reported else 4
    )
    item["collapsed"] = False
    item["historical"] = False
    item["mode"] = "reported" if is_reported else "confirmed"
    item["rumour"] = False
    item["sources"] = decision.authority_source_ids or decision.source_ids
    item["source_url"] = decision.source_url
    item["confidence_score"] = round(decision.confidence * 100)
    item["confidence_decision"] = _conf.AUTO_POST
    item["_v2_verified"] = True
    item["_v2_decision"] = decision.to_dict()
    item["_v2_caption"] = decision.rendered_text
    item["key"] = f"v2_{decision.story_id}"
    item["id"] = decision.evidence_document_ids[0] if decision.evidence_document_ids else decision.story_id


def _v2_log_decision(decision: V2VerificationDecision) -> None:
    failed = [f"{g.name}={g.state.value}" for g in decision.gates if g.state.value != "PASS"]
    print(
        f"  [V2] decision={decision.decision.value} event={decision.event_type.value} "
        f"status={decision.status.value} confidence={decision.confidence:.3f} "
        f"story={decision.story_id}"
        + (f" gates=[{', '.join(failed)}]" if failed else "")
    )
    for reason in decision.reasons[:5]:
        print(f"       {reason}")


def _v2_collection_priority(item: dict, runtime) -> tuple:
    """Spend bounded collection work on target news before unrelated headlines.

    This only orders discovery work; it cannot authorize publication or change
    a claim. Stable sorting retains feed order when priorities and dates match.
    """
    target = False
    try:
        document = runtime.documents.from_item(_v2_document_item(item))
        classification = runtime.extractor.classifier.classify(document, None)
        event = classification.event_type.value.lower()
        target = (
            event in LIVE_POST_EVENT_NAMES
            and classification.event_certainty >= runtime.config.threshold("event_certainty_min")
        )
    except Exception:
        pass
    created = _parse_rss_date(item.get("created_at") or item.get("published_at"))
    return (not target, -created.timestamp() if created else 0)


async def scrape(data, fpl=None, verification_runtime=None):
    """Read official FPL availability and, when enabled, FotMob Confirmed transfers."""
    _LIVE_FOTMOB_MOVES.clear()
    runtime = verification_runtime
    if runtime is None:
        print("  [V2] verification runtime unavailable — fail closed, no candidates")
        data["last_read_health"] = {
            "fail_ratio": 1.0,
            "at": datetime.now(timezone.utc).isoformat(),
            "reason": "verification_runtime_unavailable",
            "source_policy": "official_fpl_api_only",
        }
        save_data(data)
        return []

    if fpl is None:
        fpl = fetch_fpl_data()

    # No media, social searches, club sites or corroboration sources are polled.
    # The only separate adapter reads FotMob Confirmed transfers.
    fpl_items = [] if _env_flag("DAILY_AVAILABILITY_ONLY") else fetch_fpl_injury_news(fpl, data)
    now = datetime.now(timezone.utc).isoformat()
    items = []
    for item in fpl_items:
        item.update({
            "title": item.get("text", ""),
            "summary": item.get("_fpl_pre_built", {}).get("body", ""),
            "source_url": "https://fantasy.premierleague.com/api/bootstrap-static/",
            "source_id": "official.fpl",
            "source_hint": "official.fpl",
            "source_handle": "officialfpl",
            "transport": "DIRECT_API",
            "configured_direct_feed": True,
            "declared_sport": "football",
            "feed_id": "official.fpl.bootstrap",
            "fetched_at": now,
            "metadata": {
                "structured_official": True,
                "competition_id": "competition:premier-league",
                "structured_source": "FPL_BOOTSTRAP",
            },
        })
        items.append(item)

    health = {
        "feeds_total": 1,
        "feeds_succeeded": 1 if fpl is not None else 0,
        "feeds_failed": 0 if fpl is not None else 1,
        "fail_ratio": 0.0 if fpl is not None else 1.0,
        "failures": [] if fpl is not None else [{
            "feed_id": "official.fpl.bootstrap",
            "error": "FPL API/cache unavailable",
        }],
        "at": now,
        "source_policy": "official_fpl_api_only",
    }
    data["last_read_health"] = health
    print(f"  [FPL-READ] {len(items)} official FPL API news item(s).")

    groups = {}
    outcomes = Counter()
    decisions = Counter()
    failed_gates = Counter()
    ready_sources = Counter()
    confirmed_updates = published_updates(data)

    for source_item in items:
        item_id = source_item["id"]
        if item_id in data.get("posted_ids", []) or item_id in confirmed_updates:
            outcomes["already_posted_item"] += 1
            continue

        created = _parse_rss_date(source_item.get("created_at"))
        if created is None:
            outcomes["unknown_publication_time"] += 1
            continue
        if not official_news.fresh(source_item.get("created_at"), datetime.now(timezone.utc)):
            outcomes["stale_item"] += 1
            continue

        # Only structured records generated from elements[].news are accepted.
        story = source_item.get("_fpl_pre_built")
        if not isinstance(story, dict) or not story.get("player"):
            outcomes["invalid_fpl_record"] += 1
            continue
        story = dict(story)
        # Official API records already establish the event and identity.
        story["media_url"] = None
        story["created_at"] = source_item.get("created_at")
        story["source_url"] = source_item["source_url"]

        groups[item_id] = {"representative": story}

    ready = []
    pending_v2 = data.setdefault("pending_v2", {})
    for key, group in groups.items():
        try:
            decision = runtime.verify_official_availability(group["representative"]["_official_record"], now=datetime.now(timezone.utc))
        except Exception as exc:
            print(f"  [V2-ERROR] {key}: {exc} — fail closed")
            outcomes["verification_error"] += 1
            continue

        decisions[f"{decision.decision.value}:{decision.event_type.value}"] += 1
        failed_gates.update(
            gate.name for gate in decision.gates if gate.state.value == "FAIL"
        )
        _v2_log_decision(decision)
        pending_v2[decision.story_id] = {
            "decision": decision.decision.value,
            "event": decision.event_type.value,
            "status": decision.status.value,
            "reasons": decision.reasons[:10],
            "last_seen": datetime.now(timezone.utc).isoformat(),
        }
        if not decision.may_publish:
            continue

        item = dict(group["representative"])
        _v2_project_verified_facts(item, decision)
        duplicate = official_news.availability_duplicate(item, data)
        reason = "official_state_already_published"
        if duplicate:
            outcomes["duplicate_suppressed"] += 1
            print(f"  [FPL-DUPLICATE] {item.get('player')!r}: {reason}")
            continue

        pending_v2.pop(decision.story_id, None)
        ready.append(item)
        ready_sources.update(decision.authority_source_ids)

    if len(pending_v2) > 500:
        oldest = sorted(pending_v2, key=lambda key: pending_v2[key].get("last_seen", ""))
        for key in oldest[:-500]:
            pending_v2.pop(key, None)

    health["pipeline"] = {
        "items_read": len(items),
        "items_by_feed": {"official.fpl.bootstrap": len(items)} if items else {},
        "items_by_source": {"official.fpl": len(items)} if items else {},
        "outcomes": dict(outcomes),
        "groups_verified": sum(decisions.values()),
        "decisions": dict(decisions),
        "failed_gates": dict(failed_gates),
        "ready_count": len(ready),
        "ready_authority_sources": dict(ready_sources),
        "source_policy": "official_fpl_api_only",
    }
    if _env_flag("FOTMOB_CONFIRMED_TRANSFERS") and not _env_flag("CONDITIONAL_DIGESTS_ONLY"):
        health["source_policy"] = health["pipeline"]["source_policy"] = "fpl_api_and_fotmob_confirmed"
        health["feeds_total"] += 1
        try:
            moves = fotmob_confirmed.fetch_confirmed()
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RequestException) as exc:
            # Availability still posts independently when FotMob is unavailable.
            health["feeds_failed"] += 1
            health["failures"].append({"feed_id": fotmob_confirmed.SOURCE_ID, "error": type(exc).__name__})
            print(f"  [FOTMOB] No transfer drafts this run: {type(exc).__name__}.")
        else:
            health["feeds_succeeded"] += 1
            fotmob_confirmed.remember_confirmed(data, moves)
            health["pipeline"]["items_by_source"][fotmob_confirmed.SOURCE_ID] = len(moves)
        for move in fotmob_confirmed.queued_confirmed(data, datetime.now(timezone.utc)):
            if not official_news.move_duplicate(move, data, datetime.now(timezone.utc)):
                _LIVE_FOTMOB_MOVES[move.key] = move
                ready.append(_fotmob_item(move))
        print(f"  [FOTMOB] {len(_LIVE_FOTMOB_MOVES)} fresh confirmed move(s), including queued source receipts.")
        health["fail_ratio"] = health["feeds_failed"] / health["feeds_total"]
        health["pipeline"]["ready_count"] = len(ready)

    # FPL registration updates are independent, not corroboration of FotMob.
    # Prefer the richer confirmed deal when both arrive in the same poll.
    if _env_flag("FOTMOB_CONFIRMED_TRANSFERS"):
        fotmob_routes = {official_news.route_key(move) for move in _LIVE_FOTMOB_MOVES.values()}
        for move in official_news.roster_moves(fpl, data, datetime.now(timezone.utc)):
            if official_news.route_key(move) not in fotmob_routes and not official_news.move_duplicate(move, data, datetime.now(timezone.utc)):
                _LIVE_FOTMOB_MOVES[move.key] = move
                ready.append(_fotmob_item(move))
        health["pipeline"]["ready_count"] = len(ready)

    print(
        f"  [FPL-PIPELINE] read={len(items)} verified={sum(decisions.values())} "
        f"ready={len(ready)} outcomes={dict(outcomes)} decisions={dict(decisions)}"
    )
    save_data(data)
    return ready


async def build_draft(item, data, fpl):
    if item.get("_fotmob_confirmed"):
        move = _fotmob_move(item)
        if move is None or _VERIFICATION_RUNTIME is None:
            return None
        item.update(_fotmob_item(move))
        image_path = PENDING_DIR / f"{_slug(item)}.png"
        try:
            _render_fotmob_move(move, image_path, fpl)
            if not image_path.is_file() or image_is_blank(str(image_path)):
                return None
            item["draft_caption"] = move.caption()
            item["draft_image"] = str(image_path)
            item["_fotmob_image_sha256"] = hashlib.sha256(image_path.read_bytes()).hexdigest()
            if SAVE_DRAFTS_TO_DISK:
                save_draft(item, item["draft_caption"], str(image_path))
            return item
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"  [FOTMOB] Card preparation failed: {type(exc).__name__}")
            return None

    if item.get("_v2_verified"):
        if _VERIFICATION_RUNTIME is None:
            print("  [V2] draft blocked: verification runtime missing")
            return None
        try:
            decision = V2VerificationDecision.from_dict(item["_v2_decision"])
            if not decision.may_publish:
                raise ValueError("decision no longer satisfies all critical gates")
            if not _VERIFICATION_RUNTIME.decision_integrity_ok(decision):
                raise ValueError("decision fingerprint/ledger integrity failed")
            body = decision.rendered_text or _VERIFICATION_RUNTIME.renderer.render(decision)
            image_path = PENDING_DIR / f"{_slug(item)}.png"
            create_verified_card(
                decision, _VERIFICATION_RUNTIME.sources, image_path,
                fpl_data=fpl, require_fpl_visuals=True,
            )
            if not image_path.exists() or image_path.stat().st_size < 1000:
                raise RuntimeError("verified card missing or empty")
            if SAVE_DRAFTS_TO_DISK:
                save_draft(item, body, image_path)
            item["draft_caption"] = body
            item["draft_image"] = str(image_path)
            print(
                f"  QUEUED [V2 {decision.status.value}]: {item.get('player')} — "
                f"{decision.event_type.value} ({decision.confidence:.3f})"
            )
            return item
        except Exception as exc:
            print(f"  [V2] verified draft blocked: {exc}")
            return None

    valid, why = validate_story(item, fpl)
    if not valid:
        print(f"  VALIDATION FAILED ({why}) — not drafting: {item.get('player')!r}")
        log_rejection("validate_story_predraft", item, why,
                      sources=item.get("sources"), fpl_data=fpl)
        if item.get("id") and item["id"] not in data["posted_ids"]:
            data["posted_ids"].append(item["id"])
        return None
        
    mode = item.get("mode", "rumour")
    label = status_label(item, mode)
    
    if label is None or label not in APPROVED_LABELS:
        print(f"  HELD (no approved label for event={item.get('event')!r}): {item.get('player')!r}")
        if item.get("id") and item["id"] not in data["posted_ids"]:
            data["posted_ids"].append(item["id"])
        return None

    # DOUBLE-CHECK: verify every fact on the card against the live FPL feed
    # BEFORE we render it. No card is created from inaccurate/unverified data.
    ok, why, report = verify_card_data(item, fpl)
    print(f"  [VERIFY] {item.get('player')!r}:")
    for line in report:
        print(f"           {line}")
    if not ok:
        print(f"  VERIFY FAILED ({why}) — card NOT created: {item.get('player')!r}")
        log_rejection("verify_card_data", item, why,
                      sources=item.get("sources"), fpl_data=fpl)
        if item.get("id") and item["id"] not in data["posted_ids"]:
            data["posted_ids"].append(item["id"])
        return None

    image_path = PENDING_DIR / f"{_slug(item)}.png"
    try:
        if item.get("event") == "injury":
            create_injury_image(item, item["sources"], str(image_path))
        else:
            # ARCHITECT FIX: Removed invalid 'await'
            create_transfer_image(item, item["sources"], str(image_path), collapsed=item.get("collapsed", False))
        
        if not image_path.exists() or image_path.stat().st_size < 1000:
            raise RuntimeError("image missing or empty")
    except Exception as e:
        import traceback, sys
        print(f"  [IMG] generation FAILED ({e}) — draft skipped: {item.get('player')!r}")
        traceback.print_exc()
        sys.stdout.flush()
        sys.stderr.flush()
        return None
        
    body = trim_for_twitter(build_tweet_body(item, item["sources"], mode), limit=278)
    if SAVE_DRAFTS_TO_DISK:
        save_draft(item, body, image_path)

    item["draft_caption"] = body
    item["draft_image"] = str(image_path)

    print(f"  QUEUED [{label}]: {item['player']} — {item['event']} "
          f"(stage {item['stage']}, {len(item['sources'])} src) -> {image_path.name}")
    return item

# ── MAIN ─────────────────────────────────────────────────────────────────

# ================== AUTO-POST SAFETY CONFIG ==================
# Local/manual runs default to draft-only; the scheduled GitHub workflow can
# opt into live posting through environment variables. --draft-only always wins.
#
# Policy: comply with X's published rules. The production account gate uses
# a durable minimum gap, rolling caps and provider backoff. No evasion or
# claim of guaranteed protection from enforcement.
# Any cap set to 0 or a negative number means "unlimited".
ENABLE_AUTOPOST = ((os.getenv("ENABLE_AUTOPOST") or "false").strip().lower() == "true")
MAX_POSTS_PER_RUN = _env_int("MAX_POSTS_PER_RUN", 10)
MAX_POSTS_PER_HOUR = _env_int("MAX_POSTS_PER_HOUR", 12)
# Optional local processing delay; production uses the shared durable account gap.
POST_JITTER_RANGE_S = (
    _env_int("POST_JITTER_MIN_S", 60),
    _env_int("POST_JITTER_MAX_S", 150),
)
# Back-off windows after X flags us, so we stop hammering a flagged account.
COOLDOWN_FLAGGED_MIN = _env_int("COOLDOWN_FLAGGED_MIN", 180)     # 3h after 226/326
COOLDOWN_RATELIMIT_MIN = _env_int("COOLDOWN_RATELIMIT_MIN", 30)  # 30m after 429

# Set SAVE_DRAFTS_TO_DISK=False to skip writing draft files to fpl_drafts/
# (images in queue/pending/ are always kept — they are needed for posting).
SAVE_DRAFTS_TO_DISK = ((os.getenv("SAVE_DRAFTS_TO_DISK") or "true").strip().lower() != "false")
DRAFTS_FOLDER = "fpl_drafts"
# ============================================================

# Posting order when there's a queue — PLAYER news goes out first so the most
# valuable stories are live before any cap/cooldown could ever bite.
# Injuries and transfers lead; manager/contract news is lowest.
EVENT_PRIORITY = {"injury": 0, "suspension": 1}
ALL_LIVE_POST_EVENT_NAMES = frozenset({"injury", "suspension"})


def _parse_live_event_scope(raw: str | None) -> frozenset[str]:
    """Resolve a workflow's live category scope without creating new routes."""
    if not str(raw or "").strip():
        return ALL_LIVE_POST_EVENT_NAMES
    requested = frozenset(
        token.strip().lower()
        for token in re.split(r"[,\s]+", str(raw))
        if token.strip()
    )
    unsupported = requested-ALL_LIVE_POST_EVENT_NAMES
    if unsupported:
        raise ValueError(
            "LIVE_EVENT_SCOPE contains unsupported categories: "
            + ", ".join(sorted(unsupported))
        )
    return requested


LIVE_POST_EVENT_NAMES = _parse_live_event_scope(os.getenv("LIVE_EVENT_SCOPE"))

def _cap_label(value) -> str:
    try:
        return "unlimited" if int(value) <= 0 else str(int(value))
    except Exception:
        return str(value)


def _positive_cap(value):
    try:
        ivalue = int(value)
    except Exception:
        return None
    return ivalue if ivalue > 0 else None


def _live_event_allowed(item: dict) -> bool:
    if _env_flag("CONDITIONAL_DIGESTS_ONLY"):
        return False
    if item.get("_fotmob_confirmed"):
        return _fotmob_move(item) is not None
    return not _env_flag("DAILY_AVAILABILITY_ONLY") and str(item.get("event") or "").lower() in LIVE_POST_EVENT_NAMES


def _recent_post_count(data, within_seconds):
    now = datetime.now(timezone.utc)
    n = 0
    for st in data.get("stories", {}).values():
        ts = st.get("last_updated")
        if not ts: continue
        try: t = datetime.fromisoformat(ts)
        except Exception: continue
        if (now - t).total_seconds() <= within_seconds: n += 1
    return n

def _dry_run_event(story: dict) -> str:
    """Fixture story event -> the event name the V2 card renders."""
    return {
        "transfer": "TRANSFER", "loan": "TRANSFER", "loan_option": "TRANSFER",
        "injury": "INJURY", "suspension": "SUSPENSION",
        "press_conference": "PRESS_CONFERENCE",
    }.get(str(story.get("event") or "").lower(), "TRANSFER")


def _dry_run_facts(story: dict) -> dict:
    """Project a fixture story onto the V2 verified-facts shape.

    Only for --dry-run: it lets the pre-flight render the real posting card
    from fixture data. Nothing here reaches a live post, which is built from
    the verification engine's own facts.
    """
    facts = {"subject_name": story.get("player", "")}
    if _dry_run_event(story) == "TRANSFER":
        facts["club_to_name"] = story.get("to_club") or ""
        facts["club_from_name"] = story.get("from_club") or ""
        for key, source in (("fee", "fee"), ("contract_length", "contract"),
                            ("transfer_kind", "transfer_kind")):
            if story.get(source):
                facts[key] = story[source]
    else:
        facts["club_name"] = story.get("to_club") or story.get("from_club") or ""
        if story.get("diagnosis"):
            facts["injury_status"] = story["diagnosis"]
        if story.get("expected_return"):
            facts["return_date"] = story["expected_return"]
    return facts


def _dry_run_decision(story: dict, source_id: str) -> V2VerificationDecision:
    """Build an authorized preview envelope for fixture-only card rendering.

    This object never enters the posting pipeline. Live cards continue to use
    decisions produced by Verification Engine V2 and its integrity checks.
    """
    event = _dry_run_event(story)
    story_id = str(story.get("id") or story.get("key") or "dry-run-preview")
    return V2VerificationDecision.from_dict({
        "decision": "PUBLISH",
        "story_id": story_id,
        "family_id": f"dry-run:{story_id}",
        "event_type": event,
        "status": "COMPLETED" if event == "TRANSFER" else "OFFICIAL",
        "verified_facts": _dry_run_facts(story),
        "source_ids": [source_id],
        "publisher_groups": [source_id],
        "gates": [{
            "name": "dry_run_preview",
            "state": "PASS",
            "reason": "fixture-only renderer pre-flight",
        }],
        "reasons": [],
        "confidence": 1.0,
        "confidence_dimensions": {},
        "evidence_document_ids": [story_id],
        "fingerprint": f"dry-run:{story_id}",
        "source_url": story.get("source_url"),
        "authority_kind": "dry_run_preview",
        "authority_source_ids": [source_id],
        "created_at": story.get("created_at") or datetime.now(timezone.utc).isoformat(),
    })


async def run_dry_run(fixtures_path="fixtures/tweets.json", runs=1):
    print(f"\n[DRY-RUN] Using fixtures: {fixtures_path} (x{runs} pass(es))")
    init_club_data()
    fpl = fetch_fpl_data()
    fx = Path(fixtures_path)
    if not fx.exists():
        print(f"[DRY-RUN] FIXTURE FILE NOT FOUND: {fixtures_path}")
        return 1
    try: fixtures = json.loads(fx.read_text())
    except Exception as e:
        print(f"[DRY-RUN] could not parse fixtures: {e}")
        return 1
    data = {"daily": {"date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                      "count": 0, "limit": 24},
            "stories": {}, "posted_ids": [], "pending": {}, "extracted": {},
            "posted_hashes": [], "posted_headlines": []}
    total_accepted = total_dup_blocked = total_img_ok = total_img_fail = 0
    dryrun_dir = Path("queue/dryrun")
    dryrun_dir.mkdir(parents=True, exist_ok=True)
    source_registry = V2SourceRegistry.load()
    card_renderer = MasterGraphicRenderer(source_registry, fpl_data=fpl)

    for run_i in range(1, runs + 1):
        print(f"\n[DRY-RUN] ===== PASS {run_i}/{runs} =====")
        accepted_this_pass = 0
        for fxt in fixtures:
            username = fxt.get("source", "FabrizioRomano")
            text = fxt.get("text", "")
            tid = str(fxt.get("id") or hashlib.sha256(text.encode()).hexdigest()[:16])
            story = build_story(text, fpl)
            story["media_url"] = fxt.get("media_url")
            story["created_at"] = fxt.get("created_at")
            safe, why = passes_safety_gate(story, text, fpl, sources=[username], source_tier_func=source_tier)
            if not safe:
                print(f"  [DRY] skip ({why}): {text[:60]!r}")
                continue
            valid, vwhy = validate_story(story, fpl, sources=[username])
            if not valid:
                print(f"  [DRY] invalid ({vwhy}): {text[:60]!r}")
                continue
            dup, dreason = is_duplicate_content(story, data)
            if dup:
                total_dup_blocked += 1
                print(f"  [DRY] DUPLICATE BLOCKED ({dreason}): {story.get('player')!r}")
                continue
            story.update({"id": tid, "key": build_story_key(
                story["player"], story.get("to_key") or story.get("from_key") or "unknown",
                story["event"]), "sources": [username], "mode": "rumour"})
            ok, vwhy, _ = verify_card_data(story, fpl)
            if not ok:
                print(f"  [DRY] VERIFY FAILED ({vwhy}) — card skipped: {story.get('player')!r}")
                continue
            slug = re.sub(r'[^a-z0-9_]', '', story['key'])
            img_path = dryrun_dir / f"{slug}.png"
            # Render the exact card engine used by verified production drafts.
            # The removed legacy compatibility stubs are intentionally excluded.
            profile = source_registry.profile_for_handle(username)
            source_id = profile.id if profile else username
            try:
                card_renderer.render(_dry_run_decision(story, source_id), img_path)
                # Size alone cannot see a blank card: a flat fallback can still
                # be several KB and pass a naive file-size check.
                if image_is_blank(img_path):
                    total_img_fail += 1
                    print(f"  [DRY] IMAGE BLANK: {story['key']}")
                else:
                    total_img_ok += 1
            except Exception as e:
                total_img_fail += 1
                print(f"  [DRY] IMAGE EXCEPTION: {e}")
            record_content_dedup(story, data)
            data["stories"][story["key"]] = {
                "stage": story.get("stage", 1), "player": story["player"],
                "event": story["event"], "status": "active",
                "last_updated": datetime.now(timezone.utc).isoformat(),
            }
            accepted_this_pass += 1
            total_accepted += 1
            print(f"  [DRY] ACCEPTED: {story['player']} — {story['event']} -> {img_path.name}")
        print(f"[DRY-RUN] pass {run_i}: {accepted_this_pass} new accepted")

    print("\n[DRY-RUN] ================ SUMMARY ================")
    print(f"  Fixtures processed : {len(fixtures)} x {runs} pass(es)")
    print(f"  Unique accepted    : {total_accepted}")
    print(f"  Duplicates blocked : {total_dup_blocked}  (should be > 0 if runs>1)")
    print(f"  Cards with content : {total_img_ok}")
    print(f"  Blank/failed cards : {total_img_fail}  (MUST be 0)")
    print(f"  Daily cap          : {_cap_label(data['daily']['limit'])}")
    est = total_accepted if int(data['daily']['limit']) <= 0 else min(total_accepted, data['daily']['limit'])
    print(f"  Est. posts/day     : ~{est} (capped at {_cap_label(data['daily']['limit'])}; "
          f"1/run × 20-min cron, hour cap {_cap_label(MAX_POSTS_PER_HOUR)})")
    print("  Classifier         : regex-only (no LLM)")
    print(f"  Cards written to   : {dryrun_dir}/")
    # ... (End of run_dry_run function)
    print("[DRY-RUN] ==========================================")
    if total_img_fail == 0: 
        print("[DRY-RUN] PASS: no blank/broken images.")
    else: 
        print("[DRY-RUN] FAIL: some images did not render — investigate above.")
    return 0 if total_img_fail == 0 else 1


async def main(post: bool = True):
    global _VERIFICATION_RUNTIME
    started_at = datetime.now(timezone.utc).isoformat()
    data = None
    queue = []
    drafts = []
    postable = []
    held = []
    posted = 0
    target = 0
    status = {
        "started_at": started_at,
        "requested_live_posting": bool(post),
        "autopost_env_enabled": ENABLE_AUTOPOST,
        "live_authorized": False,
        "posting_enabled": False,
        "mode": None,
        "queue_count": 0,
        "draft_count": 0,
        "postable_count": 0,
        "held_count": 0,
        "posted_count": 0,
        "posting_target": 0,
        "daily_limit_ok": None,
        "daily_count": None,
        "daily_limit": None,
        "cooldown_until": None,
        "feed_fail_ratio": None,
        "feeds_total": None,
        "feeds_failed": None,
        "feed_failures": [],
        "no_post_reason": None,
        "auth_expired": False,
        "x_backoff": None,
        "posting_failures": [],
        "published_posts": [],
        "run_exit": "running",
    }

    try:
        # ================== POSTING MODE ==================
        # Live posting only when ENABLE_AUTOPOST=true AND the run wasn't forced to
        # draft-only (--draft-only). Otherwise we save drafts and post nothing.
        # A rebuilt-from-nothing V2 database has no memory of what has already
        # been published, so this run must not publish. The workflow already
        # threads VERIFICATION_V2_ALLOW_DB_REBUILD through as an escape hatch
        # for a deliberate first run; until now nothing read it.
        if (_VERIFICATION_RUNTIME is not None
                and getattr(_VERIFICATION_RUNTIME, "database_was_empty", False)
                and not _env_flag("VERIFICATION_V2_ALLOW_DB_REBUILD")):
            post = False
            status["no_post_reason"] = "v2_database_rebuilt_from_empty"
            print("[BOT] V2 story database was missing and had to be created empty — "
                  "duplicate suppression has no history this run, so nothing will be "
                  "published. It will repopulate and post normally on the next run. "
                  "Set VERIFICATION_V2_ALLOW_DB_REBUILD=true to override deliberately.")

        if DRY_RUN:
            # Everything runs — ingest, verify, rank, render — and stops at the
            # publish call. Announced up front so a dry run is never mistaken
            # for a live one when reading the log after the fact.
            mode_str = "DRY RUN — full pipeline, no X calls (set DRY_RUN=false to post live)"
        elif not ENABLE_AUTOPOST:
            post = False
            mode_str = "DRAFT-ONLY (set ENABLE_AUTOPOST=true to post live)"
        elif not post:
            mode_str = "DRAFT-ONLY (--draft-only)"
        else:
            mode_str = (
                "LIVE AUTO-POST — safety caps: "
                f"{_cap_label(MAX_POSTS_PER_RUN)}/run, "
                f"{_cap_label(MAX_POSTS_PER_HOUR)}/hr, "
                f"{_cap_label(DAILY_POST_LIMIT)}/day, "
                f"jitter {POST_JITTER_RANGE_S[0]}-{POST_JITTER_RANGE_S[1]}s"
            )
        status["mode"] = mode_str
        print(f"\n[BOT] Run — {started_at} (classifier=regex, mode={mode_str})")
        # One run per process, but reset explicitly so the counters can never
        # carry over and understate an outage.
        reset_x_search_health()
        # ==================================================

        init_club_data()
        fpl = fetch_fpl_data()
        data = load_data()
        try:
            bootstrap_config = V2VerificationConfig.load()
            db_path = Path(bootstrap_config.database_config["path"])
            rollout = bootstrap_config.rollout_config
            rebuild_allowed = (
                os.getenv(rollout["database_rebuild_environment_variable"], "")
                == rollout["database_rebuild_required_value"]
            )
            if data.get("v2_database_initialized") and not db_path.exists() and not rebuild_allowed:
                raise V2RuntimeUnavailable(
                    "V2 database history is missing although the compatibility ledger "
                    "says it was initialized; restore the Actions cache or use the "
                    "explicit audited rebuild acknowledgement"
                )
            _VERIFICATION_RUNTIME = VerificationRuntime(fpl_data=fpl)
            data["v2_database_initialized"] = True
            data["v2_database_schema"] = bootstrap_config.database_config["schema_version"]
            status["live_authorized"] = bool(_VERIFICATION_RUNTIME.live_enabled)
            print(
                f"[V2] verification engine ready — entity_registry="
                f"{_VERIFICATION_RUNTIME.entities.health_reason}, "
                f"live_authorized={_VERIFICATION_RUNTIME.live_enabled}"
            )
        except Exception as exc:
            _VERIFICATION_RUNTIME = None
            post = False
            status["no_post_reason"] = "verification_runtime_unavailable"
            print(f"[V2] FAIL-CLOSED: {exc}. Live posting disabled.")
        if _VERIFICATION_RUNTIME is not None and not _VERIFICATION_RUNTIME.live_enabled:
            post = False
            status["no_post_reason"] = status["no_post_reason"] or "shadow_mode"
            print(
                "[V2] SHADOW MODE — decisions and verified drafts may be created, "
                "but X publishing is disabled."
            )

        # X safety: if a previous run was flagged/rate-limited, stay off X until the
        # cooldown expires.
        if post and in_cooldown(data):
            status["x_backoff"] = "cooldown"
            status["no_post_reason"] = status["no_post_reason"] or "x_cooldown_active"
            print(f"[BOT] X safety cooldown active until {data.get('cooldown_until')} — "
                  f"not posting this run.")
            post = False

        status["daily_limit_ok"] = check_daily_limit(data)
        if not status["daily_limit_ok"]:
            status["no_post_reason"] = status["no_post_reason"] or "daily_limit_reached"
            print("[BOT] Daily limit reached — nothing will post today.")

        # Reconcile an already accepted submission even on a quiet news poll.
        # A missing new candidate must not strand an in-flight Buffer receipt.
        buffer_enabled = os.getenv("X_PUBLISHER") == "buffer"
        pending = data.get("buffer_x_pending") if buffer_enabled else None
        if pending and post and not DRY_RUN:
            try:
                if not pending.get("id") or not isinstance(pending.get("item"), dict):
                    raise BufferError("The preceding submission has no Buffer ID; reconcile it before another send")
                client = BufferX(os.getenv("BUFFER_X_API_KEY"))
                await client.verify_account()
                delivery = buffer_x_receipt(await client.fetch(pending["id"]))
                if delivery is None:
                    status["no_post_reason"] = "x_buffer_receipt_pending"
                    print("[BUFFER-X] Still waiting for the existing post; nothing new submitted.")
                    return
                _save_confirmed_buffer_post(pending["item"], data, delivery)
                posted = 1
                status["published_posts"].append(delivery.url)
                return
            except BufferError as exc:
                print(f"[BUFFER-X] {exc}")
                status["x_backoff"] = "buffer_reconciliation_required"
                status["no_post_reason"] = "x_buffer_reconciliation_required"
                return

        # Execute V2. Legacy extraction supplies hints only; V2 owns publication.
        queue = await scrape(data, fpl=fpl, verification_runtime=_VERIFICATION_RUNTIME)
        if not queue:
            rh = data.get("last_read_health", {})
            xh = x_search_health()
            status["x_search_health"] = xh
            # An empty run has two very different causes and they must never
            # look alike: genuinely quiet news, or the sources being unreadable.
            # RSS/Bluesky health alone cannot tell them apart — the X searches
            # that supply journalist corroboration are counted separately, and a
            # total X outage leaves feed health untouched. Report BOTH, and only
            # claim a quiet news day when both are actually healthy.
            if rh.get("fail_ratio", 0) >= 0.15:
                status["no_post_reason"] = status["no_post_reason"] or "feed_read_failures"
                print(f"[BOT] No postable stories — {rh.get('feeds_failed')}/{rh.get('feeds_total')} "
                      f"feeds failed to read. Likely a network/cookie issue, not a quiet news day. "
                      f"Check whether the official FPL API or FotMob Confirmed page is reachable.")
            elif xh["attempted"] and xh["fail_ratio"] >= 0.5:
                # Cross-verification is down: stories will stall at PENDING for
                # want of corroboration no matter how much news breaks.
                status["no_post_reason"] = status["no_post_reason"] or "x_search_failures"
                print(f"[BOT] No postable stories — X SOURCE OUTAGE: "
                      f"{xh['failed']}/{xh['attempted']} journalist searches failed. "
                      f"Stories cannot be corroborated, so nothing will clear the gates. "
                      f"This is NOT a quiet news day.")
                for err in xh["errors"][:3]:
                    print(f"       └─ {err}")
                print("       Fix: re-export X_AUTH_TOKEN/X_CT0_TOKEN cookies, "
                      "or bump twikit if the error is a 404 (stale GraphQL query IDs).")
            else:
                status["no_post_reason"] = status["no_post_reason"] or "no_v2_publishable_stories"
                _read_note = (f"{xh['attempted'] - xh['failed']}/{xh['attempted']} X searches OK"
                              if xh["attempted"] else "no X searches attempted")
                print(f"[BOT] Quiet run — no new stories cleared all gates "
                      f"({rh.get('feeds_succeeded', '?')}/{rh.get('feeds_total', '?')} feeds OK, "
                      f"{_read_note}).")
            save_data(data)
            return

        for item in queue:
            built = await build_draft(item, data, fpl)
            if built is not None:
                drafts.append(built)
        save_data(data)

        if not post:
            status["no_post_reason"] = status["no_post_reason"] or "draft_only_mode"
            print(f"\n[BOT] DRAFT-ONLY mode — {len(drafts)} item(s) prepared. "
                  f"Images in {PENDING_DIR}/"
                  + (f", text in {DRAFTS_FOLDER}/" if SAVE_DRAFTS_TO_DISK else "")
                  + ". Set ENABLE_AUTOPOST=true to enable live posting.")
            return

        # The shared workflow has already offered the oldest due FDR slot a turn.
        # Continue collecting/rendering news, but do not send over an unresolved
        # FDR receipt or a validated edition reserving the next shared gap.
        if buffer_enabled and _scheduled_news_hold():
            status["no_post_reason"] = _scheduled_news_hold()
            print(f"[BUFFER-X] {status['no_post_reason']}; eligible news retained for the next poll.")
            return
        if buffer_enabled and os.getenv("FDR_NEWS_HOLD_FILE"):
            from src.fdr_x import load_state as load_fdr_state
            from src.publishing_schedule import news_hold_reason
            hold_reason = news_hold_reason(
                load_fdr_state(), datetime.now(timezone.utc),
                reserved_gap=Path(os.environ["FDR_NEWS_HOLD_FILE"]).exists(),
            )
            if hold_reason:
                status["no_post_reason"] = hold_reason
                print(f"[BUFFER-X] {hold_reason}; fresh news remains eligible on the next poll.")
                return

        if buffer_enabled and os.getenv("BUFFER_X_MODE") == "canary" and data.get("buffer_x_canary_post_id"):
            status["no_post_reason"] = "buffer_canary_already_confirmed"
            print("[BUFFER-X] The one-post verification is already recorded; no additional post.")
            return
        if buffer_enabled and not (os.getenv("BUFFER_X_API_KEY") or "").strip():
            status["no_post_reason"] = "missing_posting_credentials"
            print("[BUFFER-X] Missing GitHub Actions secret BUFFER_X_API_KEY.")
            return

        if not drafts:
            status["no_post_reason"] = status["no_post_reason"] or "no_items_passed_draft_build"
            print("[BOT] No items passed all validation gates this run.")
            return

        if not buffer_enabled and not (X_POST_AUTH_TOKEN and X_POST_CT0_TOKEN):
            status["no_post_reason"] = status["no_post_reason"] or "missing_posting_credentials"
            print("[BOT] ENABLE_AUTOPOST=true but posting credentials are missing. "
                  "Set X_POST_AUTH_TOKEN/X_POST_CT0_TOKEN or X_AUTH_TOKEN/X_CT0_TOKEN. "
                  "Nothing was posted.")
            return

        print(f"\n[BOT] {len(drafts)} item(s) prepared — evaluating for live post…")

        # Only direct official availability and independent confirmed move records.
        def _conf_ok(d):
            if d.get("_fotmob_confirmed"):
                return _fotmob_move(d) is not None
            return (
                d.get("_direct_fpl") is True
                and d.get("_v2_verified") is True
                and official_news.fresh(d.get("created_at"), datetime.now(timezone.utc))
                and bool(d.get("_v2_decision"))
            )

        authorized = [d for d in drafts if d.get("mode") in {"confirmed", "reported"}]
        postable = [d for d in authorized if _conf_ok(d) and _live_event_allowed(d)]
        if buffer_enabled:
            # Do not replay articles from the failed website-publishing batch.
            postable = [d for d in postable if (dt := _parse_rss_date(d.get("created_at")))
                        and BUFFER_X_CUTOFF <= dt <= datetime.now(timezone.utc)]
        held = [d for d in authorized if not _conf_ok(d)]
        non_target = [d for d in authorized if _conf_ok(d) and not _live_event_allowed(d)]
        if held:
            print(f"[BOT] {len(held)} source record(s) no longer eligible; refresh on the next run.")
        if non_target:
            print(f"[BOT] {len(non_target)} story(ies) outside the allowed FPL/FotMob scope were skipped.")

        if not postable:
            status["no_post_reason"] = status["no_post_reason"] or "no_confirmed_target_stories_after_post_filters"
            print("[BOT] No new official FPL availability or FotMob-confirmed transfers to post.")
            return

        # Give injuries, suspensions and confirmed transfers fair turns.
        _CATEGORY = {
            "injury": "injury",
            "suspension": "suspension",
            "transfer": "transfer",
            "loan": "transfer",
        }
        _buckets = {}
        for s in postable:
            cat = _CATEGORY.get(s.get("event"), "other")
            _buckets.setdefault(cat, []).append(s)
        for bucket in _buckets.values():
            bucket.sort(key=lambda s: (
                0 if s.get("collapsed") else 1,
                -int(s.get("stage", 1)),
            ))
        _order = ["injury", "suspension", "transfer", "other"]
        _round_robin = []
        _idx = 0
        while any(_buckets.get(c) for c in _order):
            cat = _order[_idx % len(_order)]
            if _buckets.get(cat):
                _round_robin.append(_buckets[cat].pop(0))
            _idx += 1
        postable = _round_robin

        posted_last_hour = _recent_post_count(data, 3600)
        hour_cap = _positive_cap(MAX_POSTS_PER_HOUR)
        if hour_cap is not None and posted_last_hour >= hour_cap:
            status["no_post_reason"] = status["no_post_reason"] or "hourly_cap_reached"
            print(f"[BOT] Per-hour cap reached ({posted_last_hour}/{hour_cap}) "
                  f"— skipping posting this run.")
            return

        try:
            if buffer_enabled:
                post_client = BufferX(os.getenv("BUFFER_X_API_KEY"))
                await post_client.verify_account()
            else:
                post_client = Client("en-US")
                post_client.set_cookies({"auth_token": X_POST_AUTH_TOKEN, "ct0": X_POST_CT0_TOKEN})
        except Exception as e:
            status["no_post_reason"] = status["no_post_reason"] or "posting_client_init_failed"
            print(f"[BOT] could not init posting client: {e}")
            return

        daily_limit = _positive_cap(data["daily"].get("limit", DAILY_POST_LIMIT))
        remaining_today = (None if daily_limit is None
                           else max(0, daily_limit - int(data["daily"].get("count", 0))))
        remaining_hour = None if hour_cap is None else max(0, hour_cap - posted_last_hour)
        run_cap = _positive_cap(MAX_POSTS_PER_RUN)
        # PRIORITY 2 — success cap, not attempt cap. We walk the FULL ranked list
        # and stop only after target successful posts or when candidates run out.
        # A duplicate (post_item -> False) is skipped, not run-ending.
        target = len(postable)
        for cap in (run_cap, remaining_today, remaining_hour):
            if cap is not None:
                target = min(target, cap)
        print(f"[BOT] Up to {target} post(s) this run from {len(postable)} ranked "
              f"candidate(s) (run cap {_cap_label(MAX_POSTS_PER_RUN)}, "
              f"{_cap_label(data['daily'].get('limit', DAILY_POST_LIMIT))} daily, "
              f"{_cap_label(MAX_POSTS_PER_HOUR)} hourly).")
        if target <= 0:
            status["no_post_reason"] = status["no_post_reason"] or "posting_cap_reached"
            print("[BOT] Posting caps leave no remaining slots this run.")
            return

        for item in postable:
            if posted >= target:
                break
            if not check_daily_limit(data):
                status["no_post_reason"] = status["no_post_reason"] or "daily_limit_reached_mid_batch"
                print("[BOT] Hit daily limit mid-batch — stopping.")
                break

            jitter = random.randint(*POST_JITTER_RANGE_S)
            if jitter:
                print(f"  [PACING] processing delay {jitter}s")
                await asyncio.sleep(jitter)

            try:
                if await post_item(post_client, item, data):
                    posted += 1
                    status["published_posts"].append(item["x_post_url"])
                else:
                    # Blocked as duplicate/invalid — advance to next candidate
                    # instead of ending the run at zero.
                    print(f"  [SKIP] {item.get('key')} not posted — trying next ranked candidate.")
                    continue
            except XBackoffError as be:
                # X flagged automation / rate-limit — stop the ENTIRE run now.
                # Never retry; the cooldown is already persisted.
                if be.kind == "auth":
                    status["auth_expired"] = True
                    status["no_post_reason"] = "x_auth_expired"
                else:
                    if be.kind != "buffer_receipt_pending":
                        status["x_backoff"] = be.kind
                    status["no_post_reason"] = f"x_{be.kind}"
                print(f"[BOT] X-SAFETY STOP ({be}) — aborting posting run, no retries.")
                break
            except Exception as e:
                if buffer_enabled:
                    status["posting_failures"].append({
                        "key": item.get("key"), "error_type": type(e).__name__,
                    })
                    print(f"[BUFFER-X] Stopped after {type(e).__name__}; no automatic retry.")
                    break
                if item.get("id") and item["id"] in data["posted_ids"]:
                    print(f"  [ERROR] {item['key']}: {e} — already recorded, NOT retrying")
                else:
                    print(f"  [ERROR] {item['key']} (attempt 1): {e} — retrying once")
                    try:
                        await asyncio.sleep(10)
                        if await post_item(post_client, item, data):
                            posted += 1
                            status["published_posts"].append(item["x_post_url"])
                    except XBackoffError as be:
                        if be.kind == "auth":
                            status["auth_expired"] = True
                            status["no_post_reason"] = "x_auth_expired"
                        else:
                            status["x_backoff"] = be.kind
                            status["no_post_reason"] = f"x_{be.kind}"
                        print(f"[BOT] X-SAFETY STOP ({be}) on retry — aborting posting run.")
                        break
                    except Exception as e2:
                        print(f"  [ERROR] {item['key']} (attempt 2): {e2} — leaving unposted")
                        status["posting_failures"].append({
                            "key": item["key"], "error_type": type(e2).__name__,
                        })

        if posted == 0 and status["no_post_reason"] is None:
            status["no_post_reason"] = "no_post_succeeded"

        print(f"\n[BOT] {posted} post(s) published; {data['daily']['count']}/"
              f"{_cap_label(data['daily'].get('limit', DAILY_POST_LIMIT))} used today.")
    finally:
        status["posting_enabled"] = bool(post)
        status["queue_count"] = len(queue)
        status["draft_count"] = len(drafts)
        status["postable_count"] = len(postable)
        status["held_count"] = len(held)
        status["posted_count"] = posted
        status["posting_target"] = target
        if data is not None:
            rh = data.get("last_read_health", {})
            status["feed_fail_ratio"] = rh.get("fail_ratio")
            status["feeds_total"] = rh.get("feeds_total") or rh.get("accounts_total")
            status["feeds_failed"] = rh.get("feeds_failed") or rh.get("accounts_failed")
            status["feed_failures"] = list(rh.get("failures") or [])[:10]
            status["pipeline"] = rh.get("pipeline", {})
            # Recorded on every run, not just empty ones, so a partial X outage
            # is visible in the status file even when a few stories still post.
            status["x_search_health"] = x_search_health()
            status["cooldown_until"] = data.get("cooldown_until")
            status["daily_count"] = data.get("daily", {}).get("count")
            status["daily_limit"] = data.get("daily", {}).get("limit")
        if status["auth_expired"]:
            status["run_exit"] = "auth_expired"
        elif posted > 0:
            status["run_exit"] = "posted"
        elif status["no_post_reason"]:
            status["run_exit"] = "no_post"
        else:
            status["run_exit"] = "completed"
        write_run_status(status)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="FPL VORTEX news bot.")
    parser.add_argument("--draft-only", action="store_true",
                        help="Force draft-only mode (no posting). Default is LIVE.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Fixture pre-flight: verify dedup and render cards without X.")
    parser.add_argument("--fixtures", default="fixtures/tweets.json",
                        help="Path to fixture tweets JSON for --dry-run.")
    parser.add_argument("--runs", type=int, default=2,
                        help="How many passes over fixtures in --dry-run (>=2 proves dedup).")
    args = parser.parse_args()
    if args.dry_run:
        raise SystemExit(asyncio.run(
            run_dry_run(fixtures_path=args.fixtures, runs=args.runs)
        ))
    else:
        asyncio.run(main(post=not args.draft_only))
