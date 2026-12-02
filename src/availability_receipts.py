"""Identity shared by official FPL alerts and combined availability drafts."""
import hashlib
import re


def update_id(player):
    """Use the existing breaking-alert identity for an unchanged official update."""
    news = " ".join((player.get("news") or "").casefold().split())
    status = player.get("status")
    player_id = player.get("id")
    if type(player_id) is not int or player_id <= 0 or not news or status not in {"i", "s", "d", "u", "n"}:
        return None
    chance = player.get("chance_of_playing_this_round")
    digest = hashlib.sha256(f"{player_id}|{status}|{chance}|{news}".encode("utf-8")).hexdigest()
    return "fpl_" + digest[:24]


def published_updates(ledger):
    """Only accept receipts with a confirmed X identifier, never drafts or attempts."""
    updates = ledger.get("published_fpl_updates", {})
    if not isinstance(updates, dict):
        raise ValueError("Invalid breaking-alert receipt ledger")
    return {
        key for key, post_id in updates.items()
        if isinstance(key, str) and re.fullmatch(r"fpl_[a-f0-9]{24}", key)
        and re.fullmatch(r"[1-9][0-9]*", str(post_id))
    }
