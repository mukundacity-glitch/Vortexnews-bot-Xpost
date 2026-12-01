"""Dry-run press window preview using the existing master renderer and official FPL.
Never makes a publishable decision available to the posting pipeline.
"""
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw
from src.press_schedule import parse_time
from src.rendering import CANVAS, MasterGraphicRenderer
from src.rendering.layout import font
from src.verification.models import (
    DecisionType, EventStatus, EventType, GateResult, GateState, VerificationDecision,
)
from src.verification.source_registry import SourceRegistry


def preview_facts(window, bootstrap, observed_at, timezone_name):
    now = parse_time(observed_at)
    teams = {t["id"]: t["name"] for t in bootstrap["teams"]}
    rows = []
    latest = []
    for entry in window["clubs"]:
        name = teams[entry["team_id"]]
        facts = []
        if entry["status"] == "done":
            for player in bootstrap["elements"]:
                if player.get("team") != entry["team_id"] or player.get("status") not in ("i", "d", "s"):
                    continue
                try:
                    added = parse_time(player.get("news_added"))
                except (ValueError, TypeError):
                    continue
                if not now - timedelta(days=7) <= added <= now:
                    continue
                if not player.get("news") or not player.get("web_name"):
                    continue
                status = {"i": "out", "d": "doubt", "s": "suspended"}[player["status"]]
                # Official FPL status, not a fabricated manager quotation.
                facts.append(f"{player['web_name']}: {status}")
        if facts:
            latest.append(f"{name} — " + "; ".join(facts[:3]))
        rows.append(f"{name} — " + ("; ".join(facts[:2]) if facts else "Awaiting news"))
    return {
        "subject_name": "Press Conference Update",
        "club_name": "Matchday",
        "latest_news": latest[:8] or ["Awaiting verified availability news"],
        "key_quotes": ["Awaiting verified manager quotes"],
        "manager_notes": [
            "Source: official FPL API; availability flags",
            "Checked " + now.astimezone(ZoneInfo(timezone_name)).strftime("%d %b · %I:%M %p %Z"),
            "Dry run — not manager quotations",
        ],
        "roundup": rows,
    }


def render_window(window, bootstrap, observed_at, timezone_name, root):
    # Nothing is rendered for an entirely unverified window.
    if not any(c["status"] == "done" for c in window["clubs"]):
        return {"status": "skipped", "reason": "No reported completed conferences"}
    facts = preview_facts(window, bootstrap, observed_at, timezone_name)
    if facts["latest_news"] == ["Awaiting verified availability news"]:
        return {"status": "skipped", "reason": "No recent verified FPL availability flags"}
    safe_id = window["window_id"].replace(":", "_")
    output = Path(root) / f"press_{safe_id}_preview.png"
    temp = output.with_suffix(".tmp.png")
    # Stale PNG must not survive a failed regeneration.
    output.unlink(missing_ok=True)
    decision = VerificationDecision(
        decision=DecisionType.PUBLISH, story_id="dry-run-" + safe_id,
        family_id="preview-only", event_type=EventType.PRESS_CONFERENCE,
        status=EventStatus.OFFICIAL, verified_facts=facts,
        source_ids=[], publisher_groups=[],
        gates=[GateResult("fixture-preview", GateState.PASS, "preview only")],
        reasons=[], confidence=1.0, confidence_dimensions={},
        evidence_document_ids=["dry-run"], fingerprint="dry-run-" + safe_id,
        source_url=None, authority_kind="fixture_preview", authority_source_ids=[],
    )
    renderer = MasterGraphicRenderer(SourceRegistry.load(), fpl_data=bootstrap)
    renderer.strict_press_crests = True
    try:
        renderer.render(decision, temp)
        with Image.open(temp) as rendered:
            image = rendered.convert("RGB")
        if image.size != CANVAS:
            raise ValueError("wrong preview size")
        # Clearly mark the preview inside content, not over the brand artwork.
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((1220, 370, 2620, 410), radius=8, fill=(10, 7, 14))
        draw.text((1920, 390), "DRY RUN — NOT FOR PUBLICATION", font=font(28, "bold"),
                  fill=(255, 255, 255), anchor="mm")
        image.save(temp, "PNG", optimize=True)
        temp.replace(output)
        return {"status": "preview_generated", "path": str(output)}
    except (ValueError, OSError, RuntimeError) as exc:
        temp.unlink(missing_ok=True)
        return {"status": "skipped", "reason": type(exc).__name__ + ": " + str(exc)}
