"""Regression tests for the user-approved FPL VORTEX master renderer."""
from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageStat

from src.rendering import CANVAS, MasterGraphicRenderer
from src.rendering.engine import TEMPLATE_FILES
from src.verification.card import create_verified_card
from src.verification.models import (
    DecisionType, EventStatus, EventType, GateResult, GateState,
    VerificationDecision,
)
from src.verification.source_registry import SourceRegistry


@pytest.fixture
def sources():
    return SourceRegistry.load()


def decision(event: EventType, facts: dict, *, status=EventStatus.OFFICIAL,
             source_ids=None, authority_kind="first_party_official"):
    source_ids = source_ids or ["official.fpl"]
    return VerificationDecision(
        decision=DecisionType.PUBLISH,
        story_id="preview-" + event.value,
        family_id="preview",
        event_type=event,
        status=status,
        verified_facts=facts,
        source_ids=list(source_ids),
        publisher_groups=list(source_ids),
        gates=[GateResult("authorized", GateState.PASS, "ok")],
        reasons=[], confidence=1.0, confidence_dimensions={},
        evidence_document_ids=["preview"], fingerprint="preview-" + event.value,
        source_url=(
            "https://www.chelseafc.com/en/news/example"
            if source_ids == ["club.chelsea"] else "https://fantasy.premierleague.com/"
        ),
        authority_kind=authority_kind,
        authority_source_ids=list(source_ids),
    )


@pytest.fixture
def no_network_assets(monkeypatch):
    import src.rendering.engine as engine
    monkeypatch.setattr(engine, "resolve_player_image", lambda *a, **k: (None, ""))
    monkeypatch.setattr(engine, "resolve_club_logo", lambda *a, **k: None)
    monkeypatch.setattr(engine, "resolve_player_metadata", lambda *a, **k: {})


@pytest.mark.parametrize("event,facts", [
    (EventType.INJURY, {
        "subject_name": "Dynamic Player", "club_name": "Arsenal",
        "injury_status": "Hamstring injury", "availability_status": "Out",
        "return_date": "Gameweek 5", "severity": "Moderate",
    }),
    (EventType.SUSPENSION, {
        "subject_name": "Dynamic Player", "club_name": "Chelsea",
        "suspension_status": "Red card", "suspension_length": "1 match",
        "matches_to_miss": "Gameweek 12", "return_date": "Gameweek 13",
    }),
    (EventType.PRESS_CONFERENCE, {
        "subject_name": "Dynamic Manager", "club_name": "Arsenal",
        "quote_topic": "Squad fitness", "quote_summary": "The squad is ready.",
    }),
])
def test_categories_render_4k_rgb(tmp_path, sources, no_network_assets, event, facts):
    path = tmp_path / f"{event.value}.png"
    MasterGraphicRenderer(sources).render(decision(event, facts), path)
    with Image.open(path) as image:
        assert image.size == CANVAS
        assert image.mode == "RGB"
        assert max(ImageStat.Stat(image.resize((96, 54))).stddev) > 8


def test_transfer_direction_and_dynamic_values_render(tmp_path, sources, no_network_assets):
    facts = {
        "subject_name": "Dynamic Player", "position": "Midfielder", "age": 23,
        "club_from_name": "Arsenal", "club_to_name": "Chelsea",
        "fee": "£25m", "contract_length": "5 years", "transfer_kind": "permanent",
    }
    path = tmp_path / "transfer.png"
    d = decision(EventType.TRANSFER, facts, status=EventStatus.COMPLETED,
                 source_ids=["club.chelsea"])
    create_verified_card(d, sources, path)
    assert path.exists() and path.stat().st_size > 100_000
    with Image.open(path) as image:
        assert image.size == (3840, 2160)


def test_press_reference_layout_renders_every_roundup_entry(
    tmp_path, sources, no_network_assets, monkeypatch,
):
    roundup = [
        f"Club {index} — Manager {index}: Verified update {index}"
        for index in range(1, 21)
    ]
    renderer = MasterGraphicRenderer(sources)
    seen = []
    original = renderer._draw_press_roundup_row

    def capture(image, draw, row, index, item):
        seen.append((index, item))
        return original(image, draw, row, index, item)

    monkeypatch.setattr(renderer, "_draw_press_roundup_row", capture)
    facts = {
        "subject_name": "Dynamic Manager",
        "club_name": "Club 1",
        "quote_topic": "Squad fitness",
        "quote_summary": "The squad is ready.",
        "latest_news": [f"Verified latest update {n}" for n in range(1, 9)],
        "key_quotes": [f"Verified manager quote {n}" for n in range(1, 5)],
        "manager_notes": [f"Verified manager note {n}" for n in range(1, 4)],
        "roundup": roundup,
    }
    path = tmp_path / "press-all-managers.png"

    renderer.render(decision(EventType.PRESS_CONFERENCE, facts), path)

    assert seen == list(enumerate(roundup, start=1))
    with Image.open(path) as image:
        assert image.size == CANVAS
        assert image.mode == "RGB"


def test_long_values_fit_without_crashing(tmp_path, sources, no_network_assets):
    facts = {
        "subject_name": "A Very Long Dynamically Supplied Football Player Name",
        "club_from_name": "A Very Long Previous Football Club Name United",
        "club_to_name": "A Very Long Destination Football Club Association",
        "position": "Central Attacking Midfielder",
        "fee": "A dynamically supplied undisclosed performance-based package",
        "contract_length": "Until June 2032 with an optional extension",
        "transfer_kind": "permanent",
    }
    path = tmp_path / "long.png"
    MasterGraphicRenderer(sources).render(
        decision(EventType.TRANSFER, facts, status=EventStatus.COMPLETED,
                 source_ids=["club.chelsea"]),
        path,
    )
    assert path.exists()


def test_reference_and_brand_assets_exist():
    for name in ("injury", "press_conference", "suspension", "transfer"):
        path = Path(f"assets/reference/{name}_reference.png")
        assert path.exists()
        with Image.open(path) as image:
            assert image.size[0] / image.size[1] == pytest.approx(16/9, rel=0.01)
    for path in (
        Path("assets/branding/logo.png"), Path("assets/branding/fpl_lion.jpg"),
        Path("assets/branding/fpl_vortex_full.png"),
        Path("assets/branding/premier_league.png"),
        Path("assets/branding/stadium_texture.jpg"),
        Path("assets/branding/" + TEMPLATE_FILES["purple"]),
        Path("assets/branding/" + TEMPLATE_FILES["vertical"]),
    ):
        assert path.exists()


def test_press_roundup_footer_names_the_official_premier_league_source(sources):
    renderer = MasterGraphicRenderer(sources)
    press = decision(
        EventType.PRESS_CONFERENCE,
        {"subject_name": "Manager", "club_name": "Arsenal"},
        source_ids=["official.premier_league"],
    )

    assert renderer._visible_footer_source(press) == "PREMIERLEAGUE.COM"


def test_no_reference_player_is_hardcoded_in_renderer():
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in Path("src/rendering").glob("*.py")
    ).casefold()
    for forbidden in ("bukayo saka", "bruno fernandes", "pedri"):
        assert forbidden not in source


def test_transfer_logo_rule_coordinates_are_fixed():
    source = Path("src/rendering/engine.py").read_text(encoding="utf-8")
    # Left brand and right PL areas are explicit master-frame zones.
    assert "(55, 24, 320, 325)" in source
    assert "(3440, 28, 3745, 325)" in source
    assert "club_from_name" in source and "club_to_name" in source



@pytest.mark.parametrize(
    "event,template_key",
    [
        (EventType.INJURY, "purple"),
        (EventType.SUSPENSION, "purple"),
        (EventType.PRESS_CONFERENCE, "purple"),
        (EventType.TRANSFER, "purple"),
    ],
)
def test_uploaded_owner_template_is_the_actual_graphic_background(
    sources, event, template_key,
):
    from PIL import ImageOps

    path = Path("assets/branding") / TEMPLATE_FILES[template_key]
    with Image.open(path) as source:
        expected = ImageOps.fit(
            source.convert("RGB"), CANVAS,
            method=Image.Resampling.LANCZOS, centering=(0.5, 0.5),
        )
    actual = MasterGraphicRenderer(sources)._base(event)
    assert actual.tobytes() == expected.tobytes()




def test_shared_premium_palette_has_brand_anchor_and_accessible_light_accents():
    from src.rendering.brand import CYAN, DEEP_PURPLE, GOLD, MINT, WHITE

    assert DEEP_PURPLE == (55, 0, 60)
    assert CYAN == (4, 245, 255)
    assert MINT == (0, 255, 135)
    assert GOLD == (214, 181, 109)
    assert all(max(color) >= 181 for color in (CYAN, MINT, GOLD, WHITE))


def test_long_official_injury_field_fits_without_truncating(tmp_path, sources, no_network_assets, monkeypatch):
    import src.rendering.engine as engine

    note = "Ankle injury - 75% chance of playing – Unknown return date"
    facts = {"subject_name": "Dynamic Player", "club_name": "Arsenal",
             "injury_status": note, "availability_status": "Doubtful"}
    wrapped = engine.fit_wrapped_text
    seen = []

    def capture(draw, value, *args, **kwargs):
        result = wrapped(draw, value, *args, **kwargs)
        if value == note:
            seen.append(" ".join(result[1]))
        return result

    monkeypatch.setattr(engine, "fit_wrapped_text", capture)
    renderer = MasterGraphicRenderer(sources)
    renderer.render(decision(EventType.INJURY, facts), tmp_path / "injury.png")
    assert seen == [note]
