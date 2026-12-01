"""Dry-run scheduling core. No X client or publication side effects."""
from dataclasses import dataclass
from datetime import datetime, timedelta, time, timezone
from zoneinfo import ZoneInfo

PRIORITY = {"press_conference": 0, "projected_goals": 1, "players_to_consider": 2, "price_change": 3, "expert_consensus": 4, "xgi_review": 5}
UTC = timezone.utc


@dataclass(frozen=True)
class Candidate:
    post_type: str
    window_id: str
    ready_at: datetime
    expires_at: datetime
    snapshot_id: str

    @property
    def key(self):
        return self.post_type + ":" + self.window_id


def aware(value):
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timezone-aware timestamps required")
    return value.astimezone(UTC)


def daytime_slot(value, zone, opens, closes):
    local = value.astimezone(zone)
    start = datetime.combine(local.date(), opens, tzinfo=zone)
    end = datetime.combine(local.date(), closes, tzinfo=zone)
    if local >= end:
        start = datetime.combine(local.date() + timedelta(days=1), opens, tzinfo=zone)
    return max(value, start.astimezone(UTC))


def plan(candidates, *, now, published=(), blocked_keys=(), gap_minutes=20,
         timezone_name="America/New_York", opens=time(8), closes=time(21)):
    """Place priority candidates without violating event/daytime windows.
    published is an iterable of (unique window key, actual UTC delivery time).
    blocked_keys includes unresolved/uncertain reservations.
    """
    if gap_minutes < 20 or opens >= closes:
        raise ValueError("invalid scheduling policy")
    candidates = tuple(candidates)
    if len({c.snapshot_id for c in candidates}) > 1:
        raise ValueError("candidates must share one snapshot")
    now = aware(now)
    zone = ZoneInfo(timezone_name)
    gap = timedelta(minutes=gap_minutes)
    receipts = [(key, aware(ts)) for key, ts in published]
    seen = set(blocked_keys) | {key for key, _ in receipts}
    occupied = [ts for _, ts in receipts]
    rows = []
    for c in sorted(candidates, key=lambda c: (PRIORITY[c.post_type], aware(c.ready_at), c.key)):
        ready, expires = aware(c.ready_at), aware(c.expires_at)
        if ready >= expires:
            raise ValueError("invalid event window")
        row = {"post_type": c.post_type, "window_id": c.window_id,
               "snapshot_id": c.snapshot_id, "scheduled_at": None}
        if c.key in seen:
            row["status"] = "duplicate_or_unresolved"
        else:
            seen.add(c.key)
            slot = daytime_slot(max(now, ready), zone, opens, closes)
            while slot < expires:
                conflicts = [t for t in occupied if abs(slot - t) < gap]
                if not conflicts:
                    break
                slot = daytime_slot(max(conflicts) + gap, zone, opens, closes)
            if slot >= expires:
                row["status"] = "no_valid_slot"
            else:
                occupied.append(slot)
                row["status"] = "preview_only"
                row["scheduled_at"] = slot.isoformat()
        rows.append(row)
    return rows
