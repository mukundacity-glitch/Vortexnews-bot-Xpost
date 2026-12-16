"""Source-controlled promotion and shared publisher pacing.

The previous canary mode was a one-time rollout, now approved for live
scheduled operation. Require its actual confirmed X receipt before promoting
that legacy setting. Unknown/off settings never publish.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from src.account_safety import GAP


def effective_buffer_mode(configured: str, state: dict) -> str:
    if configured != "canary":
        return configured if configured == "live" else "off"
    post_id = state.get("buffer_x_canary_post_id")
    if (isinstance(post_id, str) and post_id.isdecimal() and int(post_id) > 0
            and any(row.get("x_post_id") == post_id
                    and row.get("x_post_url") == f"https://x.com/i/web/status/{post_id}"
                    for row in state.get("stories", {}).values()
                    if isinstance(row, dict))):
        return "live"
    return "canary"


def news_hold_reason(fdr_state: dict, now: datetime, *, reserved_gap: bool = False) -> str | None:
    if any(row["status"] in {"reserved", "awaiting"} for row in fdr_state.values()):
        return "fdr_receipt_pending"
    if reserved_gap:
        return "fdr_validated_slot_waiting_for_gap"
    for row in fdr_state.values():
        if row["status"] == "sent" and row.get("sent_at"):
            sent = datetime.fromisoformat(row["sent_at"].replace("Z", "+00:00"))
            if sent.tzinfo is None:
                raise ValueError("FDR receipt timestamp lacks timezone")
            if now - sent < GAP:
                return "fdr_posting_gap"
    return None


def legacy_recovery_required(state: dict, *, event: str, recovery_complete: bool) -> bool:
    """Preserve explicit recovery and manual diagnostics; no legacy poll on a clean tick."""
    return event != "schedule" or not recovery_complete or bool(state.get("buffer_x_pending"))


def main():
    state = json.loads(Path("data/posted_news.json").read_text(encoding="utf-8"))
    mode = effective_buffer_mode(os.getenv("CONFIGURED_BUFFER_MODE", ""), state)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        out.write(f"mode={mode}\n")
        event = "schedule" if os.getenv("PRODUCTION_TICK") == "true" else os.getenv("GITHUB_EVENT_NAME", "")
        required = legacy_recovery_required(state, event=event,
                                            recovery_complete=os.getenv("VERIFICATION_RECOVERY_COMPLETE") == "true")
        out.write(f"legacy_required={str(required).lower()}\n")
    print(f"Effective Buffer publishing mode: {mode}")


if __name__ == "__main__":
    main()
