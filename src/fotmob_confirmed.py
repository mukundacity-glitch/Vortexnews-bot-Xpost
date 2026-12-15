"""Single-source adapter for the public FotMob Confirmed PL transfer list.

The source's structured Confirmed dataset is the authority. Never use
rumour feeds, general news, market values, or wording as confirmation.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
import re
from zoneinfo import ZoneInfo

import requests

URL = "https://www.fotmob.com/leagues/47/transfers/premier-league/players"
SOURCE_ID = "data.fotmob.confirmed"
LEAGUE_ID = 47
AGE = timedelta(hours=24)
UK = ZoneInfo("Europe/London")
MAX_BYTES = 8_000_000
CONFIRMED_STATES = {"", "confirmed", "official", "completed", "done"}


@dataclass(frozen=True)
class ConfirmedMove:
    key: str
    name: str
    origin: str
    destination: str
    kind: str
    published: datetime
    fee: str | None = None
    term: str | None = None
    source_id: str = SOURCE_ID

    def is_fresh(self, now: datetime) -> bool:
        return timedelta(0) <= now - self.published <= (timedelta(hours=24) if self.source_id == "official.fpl" else AGE)

    def caption(self) -> str:
        from src.editorial_copy import compose
        tags=["#FPL","#PremierLeague","#Transfers"]
        if self.kind == "Contract extension":
            fact=f"{self.name}: confirmed contract extension with {self.destination}."
            if self.term:
                fact+=f" {self.term}."
            return compose(fact,"A new deal alone doesn't change expected FPL minutes. (FotMob Confirmed)",tags)
        if self.source_id == "official.fpl":
            fact=f"{self.name}: {self.origin} → {self.destination}. FPL club registration updated; deal terms not disclosed."
            return compose(fact,"Check his new role and price before buying. (FPL API)",tags)
        fact=f"{self.name}: {self.origin} → {self.destination} ({self.kind.lower()})."
        extras=" ".join(v for v in (self.fee,self.term) if v)
        fact+=" (FotMob Confirmed)"
        return compose(fact,"Wait for evidence of a starting role before spending a transfer.",tags,[extras+"."] if extras else ())

    def facts(self) -> dict:
        if self.kind == "Contract extension":
            return {"subject_name":self.name,"club_name":self.destination,"contract_status":"Confirmed extension","contract_length":self.term}
        return {"subject_name": self.name, "club_from_name": self.origin,
                "club_to_name": self.destination, "transfer_kind": self.kind,
                "fee": self.fee, "contract_length": self.term}


class _NextData(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inside = False
        self.matches = 0
        self.fragments: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("id") == "__NEXT_DATA__":
            self.inside = True
            self.matches += 1

    def handle_endtag(self, tag):
        if tag == "script":
            self.inside = False

    def handle_data(self, data):
        if self.inside:
            self.fragments.append(data)


def _time(value):
    if not isinstance(value, str):
        raise ValueError("Missing FotMob transfer time")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("Missing FotMob transfer timezone")
    return stamp


def _text(value, limit):
    if not isinstance(value, str) or re.search(r"[<>\x00-\x1f\x7f#@]", value) or "://" in value:
        return ""
    clean = " ".join(value.split())
    return clean if 0 < len(clean) <= limit else ""


def parse_confirmed(html: str, now: datetime) -> list[ConfirmedMove]:
    parser = _NextData()
    parser.feed(html)
    if parser.matches != 1:
        raise ValueError("Missing FotMob Confirmed page data")
    root = json.loads("".join(parser.fragments))["props"]["pageProps"]
    detail = root.get("details") or {}
    data = root.get("transfers") or {}
    season = detail.get("selectedSeason")
    if (detail.get("id") != LEAGUE_ID or data.get("type") != "league"
            or not isinstance(data.get("data"), list)
            or not isinstance(season, str) or not re.fullmatch(r"20\d\d/20\d\d", season)):
        raise ValueError("Missing Confirmed Premier League transfer dataset")
    league = next((r["data"] for r in (root.get("table") or [])
                   if (r.get("data") or {}).get("leagueId") == LEAGUE_ID), {})
    clubs = {row["id"] for row in (league.get("table") or {}).get("all", [])
             if type(row.get("id")) is int and row["id"] > 0}
    if len(clubs) != 20:
        raise ValueError("FotMob Premier League team list is incomplete")

    moves = {}
    for row in data["data"]:
        if (not isinstance(row, dict)
                or row.get("isRumour") is True or row.get("isRumor") is True
                or row.get("isConfirmed") is False
                or str(row.get("status") or "").strip().casefold() not in CONFIRMED_STATES):
            continue
        raw_kind = row.get("transferType")
        kind = raw_kind.get("localizationKey") if isinstance(raw_kind, dict) else None
        extension = row.get("contractExtension") is True
        if kind not in {"on_loan", "contract"} and not extension:
            continue
        player, origin, dest = (row.get(k) for k in ("playerId", "fromClubId", "toClubId"))
        if extension and origin is None:
            origin = dest
        if (any(type(n) is not int or n <= 0 for n in (player, origin, dest))
                or (origin != dest if extension else origin == dest) or not ({origin, dest} & clubs)):
            continue
        try:
            date = _time(row.get("transferDate"))
        except ValueError:
            continue
        if not timedelta(0) <= now - date <= AGE:
            continue
        name = _text(row.get("name"), 65)
        source = _text(row.get("fromClubFullName"), 65)
        target = _text(row.get("toClubFullName"), 65)
        if extension and not source and origin == dest:
            source = target
        if not name or not source or not target or (source.casefold() == target.casefold() and not extension):
            continue
        loan = kind == "on_loan"
        fee_data = row.get("fee")
        fee_data = fee_data if isinstance(fee_data, dict) else {}
        fee_type, amount = fee_data.get("localizedFeeText"), fee_data.get("value")
        free = not loan and fee_type == "transfer_type_free_transfer"
        fee = None
        if (fee_type == "transfer_fee" and type(amount) is int and 0 < amount <= 2_000_000_000
                and row.get("amountEuroEstimated") is None and fee_data.get("isEstimate") is not True):
            fee = f"€{amount:,}"
        term = None
        try:
            end = _time(row.get("toDate"))
            if date < end <= date + timedelta(days=365 * 12):
                term = f"Through {end.astimezone(UK):%b %Y}"
        except ValueError:
            pass
        try:
            effective = _time(row.get("fromDate")).astimezone(UK).date()
        except ValueError:
            effective = date.astimezone(UK).date()
        ident = "fotmob47-" + sha256(f"{effective}|{player}|{origin}|{dest}|{loan}".encode()).hexdigest()[:28]
        deal = "Contract extension" if extension else "Loan" if loan else "Free transfer" if free else "Permanent transfer"
        if extension:
            ident = "fotmob47-extension-" + sha256(f"{player}|{dest}|{effective}".encode()).hexdigest()[:24]
            fee = None
        moves.setdefault(ident, ConfirmedMove(ident, name, source, target, deal, date, fee, term))
    return sorted(moves.values(), key=lambda move: (move.published, move.key), reverse=True)


def fetch_confirmed(now: datetime | None = None) -> list[ConfirmedMove]:
    with requests.get(URL, timeout=(10, 15), stream=True, allow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError(f"FotMob Confirmed returned HTTP {response.status_code}")
        payload = bytearray()
        for chunk in response.iter_content(65_536):
            payload.extend(chunk)
            if len(payload) > MAX_BYTES:
                raise ValueError("FotMob Confirmed page too large")
    return parse_confirmed(payload.decode("utf-8"), now or datetime.now(timezone.utc))


def remember_confirmed(ledger, moves):
    """Persist only rows returned by the structured Confirmed adapter."""
    queue=ledger.setdefault("confirmed_move_queue", {})
    for move in moves:
        if move.source_id!=SOURCE_ID:
            continue
        row=asdict(move)
        row["published"]=move.published.isoformat()
        queue[move.key]=row


def queued_confirmed(ledger, now):
    queue=ledger.setdefault("confirmed_move_queue", {})
    ready=[]
    from .official_news import move_duplicate
    for key,row in list(queue.items()):
        try:
            move=ConfirmedMove(**(row | {"published":_time(row["published"])}))
            if move.key!=key or move.source_id!=SOURCE_ID or not key.startswith("fotmob47-") or move.kind not in {"Contract extension","Loan","Free transfer","Permanent transfer"}:
                raise ValueError("Invalid queued confirmation")
            if move.is_fresh(now) and not move_duplicate(move,ledger,now):
                ready.append(move)
                continue
        except (TypeError,ValueError,KeyError,AttributeError):
            pass
        queue.pop(key,None)
    return sorted(ready,key=lambda m:(m.published,m.key))
