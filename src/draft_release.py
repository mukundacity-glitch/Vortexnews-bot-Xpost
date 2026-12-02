"""Reserve non-overlapping slots for verified drafts in Eastern calendar time."""
from datetime import timedelta
from hashlib import sha256
import json

from src.central_scheduler import ET
from src.market_odds import _utc

DAILY_LIMIT = 7
MIN_GAP = timedelta(minutes=20)
PRESS_OFFSETS = {"press": 0, "projected_pre": 20, "players": 40}


def content_family(kind):
    for family in ("projected", "availability"):
        if kind.startswith(f"{family}_"):
            return family
    return kind


def fingerprint(family, gameweek, facts):
    payload = json.dumps([family, gameweek, facts], ensure_ascii=False, sort_keys=True)
    return sha256(payload.encode("utf-8")).hexdigest()


def reserve(job, receipts, ready_at, content_key):
    """Reserve a draft slot or return the specific reason to hold it."""
    if any(row.get("release_status") == "reserved" and row.get("content_key") == content_key
           for row in receipts if isinstance(row, dict)):
        return {"release_status": "duplicate_content"}
    desired = _utc(job["target"])
    cutoff = _utc(job["cutoff"]) if job["cutoff"] else None
    kind = job["kind"]
    if kind in PRESS_OFFSETS:
        anchor = job.get("verified_press_report_at")
        if not anchor:
            return {"release_status": "awaiting_verified_press_report"}
        if desired != _utc(anchor) + timedelta(minutes=PRESS_OFFSETS[kind]):
            return {"release_status": "invalid_protected_offset"}
        if ready_at > desired:
            return {"release_status": "slot_expired"}
        candidate = desired
    else:
        candidate = max(desired, ready_at)
    day = desired.astimezone(ET).date()

    slots = [_utc(row["scheduled_for"]) for row in receipts
             if isinstance(row, dict) and row.get("release_status") == "reserved"]
    if sum(slot.astimezone(ET).date() == day for slot in slots) >= DAILY_LIMIT:
        return {"release_status": "daily_limit"}

    clashes = [slot for slot in slots if abs(candidate - slot) < MIN_GAP]
    while clashes and kind == "manager_plan":
        candidate = max(slot + MIN_GAP for slot in clashes)
        clashes = [slot for slot in slots if abs(candidate - slot) < MIN_GAP]
    if clashes:
        return {"release_status": "spacing_conflict"}
    if candidate.astimezone(ET).date() != day or (cutoff is not None and candidate >= cutoff):
        return {"release_status": "slot_expired"}
    return {"release_status": "reserved", "scheduled_for": candidate.isoformat()}
