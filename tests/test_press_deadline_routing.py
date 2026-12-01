from __future__ import annotations

from pathlib import Path

import main


def test_press_conferences_are_outside_the_fpl_api_only_event_scope():
    assert main._parse_live_event_scope("injury,suspension") == {
        "injury", "suspension",
    }
    assert main._live_event_allowed({"event": "press_conference"}) is False
    assert main._live_event_allowed({"event": "injury"}) is True


def test_external_press_conference_workflow_is_removed():
    general = Path(".github/workflows/bot.yml").read_text(encoding="utf-8")
    assert not Path(".github/workflows/fpl-deadline-news.yml").exists()
    assert "name: 01 - FPL VORTEX Three Post Dry Run" in general
    assert "LIVE_EVENT_SCOPE" not in general
    assert "python -m tools.three_post_dryrun" in general
    assert "tools/press_collection.py" not in general
    assert "Google News" not in general


def test_combined_roundup_caption_reports_every_included_manager():
    story = {
        "event": "press_conference",
        "player": "Dynamic Manager",
        "to_key": "Arsenal",
        "roundup": [f"Club {n} — Manager {n}: Update" for n in range(1, 21)],
    }

    caption = main.format_press_conference_post(story)

    assert "20 verified manager updates" in caption
    assert "All clubs and key quotes" in caption
