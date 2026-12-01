"""Strict entry point for the approved FPL VORTEX image renderer."""
from __future__ import annotations

from copy import copy
from dataclasses import is_dataclass, replace
from pathlib import Path
from typing import Optional

from src.rendering import MasterGraphicRenderer
from src.rendering.assets import (
    _fpl_data,
    resolve_club_logo,
    resolve_player_image,
    resolve_player_metadata,
)
from .models import EventType, VerificationDecision
from .official_transfer_gate import validate_official_transfer
from .presentation import injury_graphic_facts
from .press_conference_gate import validate_official_press_conference
from .reported_transfer_gate import is_reported_transfer, validate_reported_transfer
from .source_registry import SourceRegistry


class RenderingAuthorizationError(RuntimeError):
    pass


class UnverifiedTransferError(RenderingAuthorizationError):
    pass


class UnverifiedPressConferenceError(RenderingAuthorizationError):
    pass


def create_verified_card(
    decision: VerificationDecision,
    sources: SourceRegistry,
    output_path: str | Path,
    *,
    fpl_data: Optional[dict] = None,
    require_fpl_visuals: bool = False,
) -> str:
    if not decision.may_publish:
        raise RenderingAuthorizationError("cannot render an unauthorized decision")

    if require_fpl_visuals:
        # Live FPL VORTEX posts are restricted to facts published by the official
        # FPL API. Preview rendering remains available for the other supported
        # design templates, but production publication must opt into this gate.
        authority_ids = set(decision.authority_source_ids or decision.source_ids)
        if authority_ids != {"official.fpl"}:
            raise RenderingAuthorizationError(
                "live post blocked: only official FPL API authority is permitted"
            )
        if decision.event_type not in {EventType.INJURY, EventType.SUSPENSION}:
            raise RenderingAuthorizationError(
                f"live post blocked: {decision.event_type.value} is not supported by FPL API news"
            )

        # Every live card must contain an authentic FPL portrait and current
        # club crest resolved against the same bootstrap-static response.
        data = _fpl_data(fpl_data)
        if not data:
            raise RenderingAuthorizationError("live post blocked: FPL API data unavailable")
        facts = decision.verified_facts
        subject = str(facts.get("subject_name") or "").strip()
        if not subject:
            raise RenderingAuthorizationError("live post blocked: FPL player identity missing")
        metadata = resolve_player_metadata(subject, fpl_data=data)
        club = str(facts.get("club_name") or metadata.get("club_name") or "").strip()
        if not metadata or not metadata.get("club_name") or not club:
            raise RenderingAuthorizationError("live post blocked: player/club not verified by FPL API")
        if str(metadata["club_name"]).casefold() != club.casefold():
            raise RenderingAuthorizationError("live post blocked: player club conflicts with FPL API")
        portrait, portrait_source = resolve_player_image(subject, facts, fpl_data=data)
        if portrait is None or portrait_source != "FPL API":
            raise RenderingAuthorizationError("live post blocked: official FPL player portrait unavailable")
        crest = resolve_club_logo(club, fpl_data=data)
        if crest is None:
            raise RenderingAuthorizationError("live post blocked: current FPL club crest unavailable")
        fpl_data = data

    if decision.event_type == EventType.TRANSFER:
        validation = (
            validate_reported_transfer(decision, sources)
            if is_reported_transfer(decision)
            else validate_official_transfer(decision, sources)
        )
        if not validation.ok:
            raise UnverifiedTransferError(validation.reason)
    elif decision.event_type == EventType.PRESS_CONFERENCE:
        validation = validate_official_press_conference(decision, sources)
        if not validation.ok:
            raise UnverifiedPressConferenceError(validation.reason)

    # Keep the verification decision/fingerprint immutable.  The renderer gets a
    # presentation-only copy so the card cannot disagree with the fixed post text.
    render_decision = decision
    if decision.event_type == EventType.INJURY:
        projected_facts = injury_graphic_facts(decision.verified_facts)
        if is_dataclass(decision) and not isinstance(decision, type):
            render_decision = replace(decision, verified_facts=projected_facts)
        else:
            render_decision = copy(decision)
            render_decision.verified_facts = projected_facts

    return MasterGraphicRenderer(sources, fpl_data=fpl_data).render(
        render_decision, output_path
    )
