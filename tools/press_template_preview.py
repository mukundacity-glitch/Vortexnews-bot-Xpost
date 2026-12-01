"""Render the existing press template offline; clearly labelled fixture, never publish."""
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw
from src.rendering import CANVAS, MasterGraphicRenderer
from src.rendering.layout import font
from src.verification.models import (
    DecisionType, EventStatus, EventType, GateResult, GateState,
    VerificationDecision,
)
from src.verification.source_registry import SourceRegistry


def run():
    output = Path("queue/dryrun/02_press_conference_fixture.png")
    facts = {
        "subject_name": "Preview only", "club_name": "Fixture",
        "quote_topic": "Layout test — no real statements",
        "quote_summary": "No verified quote loaded",
        "latest_news": ["No live news — layout fixture"],
        "key_quotes": ["No verified quote loaded"],
        "manager_notes": ["No verified manager notes loaded"],
        "roundup": ["Fixture club — No verified update loaded"],
    }
    # Test-only render authority, never written to the live ledger.
    decision = VerificationDecision(
        decision=DecisionType.PUBLISH, story_id="fixture-preview",
        family_id="fixture-preview", event_type=EventType.PRESS_CONFERENCE,
        status=EventStatus.OFFICIAL, verified_facts=facts,
        source_ids=[], publisher_groups=[],
        gates=[GateResult("fixture-only", GateState.PASS, "preview only")],
        reasons=[], confidence=1.0, confidence_dimensions={},
        evidence_document_ids=["fixture-preview"], fingerprint="fixture-preview",
        source_url=None, authority_kind="fixture_preview", authority_source_ids=[],
    )
    with patch("src.rendering.engine.resolve_club_logo", return_value=None), \
            patch("src.rendering.engine.resolve_player_image", return_value=(None, "")), \
            patch("src.rendering.engine.resolve_player_metadata", return_value={}):
        MasterGraphicRenderer(SourceRegistry.load()).render(decision, output)
    with Image.open(output) as rendered:
        image = rendered.convert("RGB")
    assert image.size == CANVAS
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, CANVAS[0], 125), fill=(10, 7, 14))
    draw.text((CANVAS[0] // 2, 62), "TEST FIXTURE — NOT FOR PUBLICATION",
              font=font(76, "bold"), fill=(255, 255, 255), anchor="mm")
    image.save(output, "PNG", optimize=True)
    return output


if __name__ == "__main__":
    print(run())
