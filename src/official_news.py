"""Direct official FPL state transitions, independent of V2 corroboration."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import datetime, timedelta
from .availability_receipts import update_id

AGE = timedelta(hours=24)
API = "https://fantasy.premierleague.com/api/bootstrap-static/"
# Classification only: an ambiguous unavailable flag is not proof of injury.
# Transition detection does not depend on these words.
MEDICAL = ("injur", "illness", "hamstring", "knee", "ankle", "calf", "groin",
           "muscle", "knock", "sore", "surgery", "rehab", "recovery",
           "fitness issue", "fitness test", "back in training", "concussion", "fracture")


def parse_stamp(raw):
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else None
    except (AttributeError, TypeError, ValueError):
        return None


def fresh(raw, now):
    dt = parse_stamp(raw)
    return dt is not None and timedelta(0) <= now - dt <= AGE


def norm(value):
    value = unicodedata.normalize("NFKD", str(value or "").casefold())
    return " ".join(re.findall(r"\w+", "".join(c for c in value if not unicodedata.combining(c))))


def digest(*values):
    return hashlib.sha256("|".join(map(str, values)).encode()).hexdigest()[:24]


def observe(payload, ledger, now):
    """Return fresh structured candidates; save observed state, not publication receipts."""
    if not payload:
        return []
    teams = {t["id"]: t for t in payload.get("teams", []) if type(t.get("id")) is int}
    previous = ledger.setdefault("official_availability_observed", {})
    output = []
    for el in payload.get("elements", []):
        pid = el.get("id")
        status = el.get("status")
        team = teams.get(el.get("team"))
        name = " ".join(f"{el.get('first_name', '')} {el.get('second_name', '')}".split())
        if type(pid) is not int or pid <= 0 or status not in {"a","d","i","s","u","n"} or not team or not name:
            continue
        identity = str(el.get("code") or pid)
        old = previous.get(identity, {})
        old_event = old.get("event")
        news = " ".join(str(el.get("news") or "").split())
        chance = el.get("chance_of_playing_this_round")
        if type(chance) is not int or not 0 <= chance <= 100:
            chance = None
        event = ("suspension" if status == "s" else
                 "injury" if status == "i" or (status in {"d","u","n"} and
                 ((old_event == "injury" and old.get("status") != "a") or any(c in news.casefold() for c in MEDICAL))) else
                 old_event if status == "a" and old_event in {"injury","suspension"} else None)
        # The complete official note and structured availability are the state.
        # A timestamp-only, case-only or punctuation-only edit is not a new update.
        # An available player has no injury forecast; do not reuse stale injury text.
        content = digest(identity, event, status, chance if status != "a" else None,
                         norm(news) if status != "a" else "")
        changed = content != old.get("content", old.get("state"))
        source_at = el.get("news_added")
        if status == "a":
            if changed and old.get("status") in {"i","d","u","n","s"} and old_event and fresh(old.get("seen_at"), now):
                source_at = now.isoformat()
            elif not changed:
                source_at = old.get("source_at")
            else:
                source_at = None
            news = "Official FPL status changed to available."
        elif not changed:
            source_at = old.get("source_at") or source_at
        elif not fresh(source_at, now) and old and fresh(old.get("seen_at"), now) and (
                old.get("status") != status or old.get("chance") != chance):
            # An observed structured transition can be fresh while its old note
            # is not. Never quote that old note as new injury news.
            source_at = now.isoformat()
            label = {"i":"injured","s":"suspended","d":"doubtful","u":"unavailable","n":"not in squad"}[status]
            news = f"Official FPL status: {label}." + (f" Chance of playing: {chance}%." if chance is not None else "")
        if changed:
            # Distinguish a genuine later recurrence from the same unchanged
            # record being polled repeatedly. Initial IDs preserve old receipts.
            state = digest(content, old["state"], source_at) if old.get("state") else content
            legacy = update_id(el)
            tid = legacy if not old and legacy and status != "a" else "fpl_" + state
        else:
            state = old["state"]
            tid = old.get("id") or update_id(el) or "fpl_" + state
            news = old.get("published_note", news)
        previous[identity] = {"state":state,"content":content,"id":tid,"status":status,
                              "chance":chance,"event":event,"seen_at":now.isoformat(),
                              "source_at":source_at,"published_note":news}
        if not event or not news or not fresh(source_at, now):
            continue
        output.append({"id":tid,"state":state,"player_id":pid,"code":el.get("code"),
                       "player":name,"club":team.get("name"),"team_code":team.get("code"),
                       "status":status,"event":event,"chance":chance,"news":news,
                       "source_at":source_at})
    return output


def availability_duplicate(item, data):
    if item.get("fpl_state_key") in data.get("published_availability_states", {}):
        return True
    from .availability_receipts import published_updates
    return (item.get("fpl_update_id") in published_updates(data) or
            item.get("id") in data.get("posted_ids", []))


def route_key(move):
    """Same player+direction across independent sources; extensions are separate."""
    from .fpl_feed import resolve_club_key
    origin = resolve_club_key(move.origin) or norm(move.origin)
    dest = resolve_club_key(move.destination) or norm(move.destination)
    return digest(norm(move.name), origin, dest, move.kind == "Contract extension")


def move_duplicate(move, data, now):
    if move.key in data.get("posted_ids", []):
        return True
    row = data.get("published_club_moves", {}).get(route_key(move))
    if not isinstance(row, dict):
        return False
    then = parse_stamp(row.get("source_at"))
    # The registration can lag the confirmed deal; never require it to match.
    # This is a publication-receipt dedup check, not a corroboration gate.
    return then is not None and abs(move.published - then) <= timedelta(days=30)


def roster_moves(payload, ledger, now):
    """FPL proves a change of registration, not loan/permanent/contract terms.
    Only existing PL player IDs moving between two known PL clubs qualify.
    A fresh baseline is required; newly added players have no known origin.
    """
    if not payload:
        return []
    from .fotmob_confirmed import ConfirmedMove
    teams = {t["id"]: t for t in payload.get("teams", [])}
    if len(teams) != 20 or len(payload.get("elements", [])) < 100:
        return []
    if len({t.get("code") for t in teams.values()}) != 20 or any(not t.get("code") for t in teams.values()):
        return []
    old = ledger.setdefault("official_registration_observed", {})
    moves = []
    for p in payload["elements"]:
        team = teams.get(p.get("team"))
        code = p.get("code")
        name = " ".join(f"{p.get('first_name', '')} {p.get('second_name', '')}".split())
        if type(code) is not int or code <= 0 or not team or not name:
            continue
        key = str(code)
        prior = old.get(key, {})
        current = team["code"]
        row = {"team_code":current,"team":team["name"],"seen_at":now.isoformat()}
        if prior.get("team_code") == current:
            if prior.get("move"):
                row["move"] = prior["move"]
        elif prior.get("team_code") in {t["code"] for t in teams.values()} and fresh(prior.get("seen_at"), now):
            row["move"] = {"origin":prior["team"],"source_at":now.isoformat()}
        old[key] = row
        move = row.get("move")
        if move and fresh(move["source_at"], now):
            at = parse_stamp(move["source_at"])
            ident = "fpl-reg-" + digest(code, norm(move["origin"]), current, move["source_at"])
            moves.append(ConfirmedMove(ident,name,move["origin"],team["name"],
                                       "Club registration",at,source_id="official.fpl"))
    return moves
