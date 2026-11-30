from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = ROOT / "config" / "task1_gw_reports.json"
DOC_PATH = ROOT / "docs" / "TASK1_GW_REPORTS.md"


def load_spec() -> dict:
    return json.loads(SPEC_PATH.read_text(encoding="utf-8"))


def test_task1_is_documented_as_the_existing_task_not_a_duplicate() -> None:
    spec = load_spec()
    assert spec["task_id"] == "task1_fplvortex_gw_reports"
    assert spec["task_owner"] == "existing ChatGPT Scheduled Task 1"
    assert spec["create_duplicate_task"] is False


def test_report_deliverables_and_timing_contract_are_explicit() -> None:
    spec = load_spec()
    deliverables = {item["id"]: item for item in spec["deliverables"]}
    assert set(deliverables) == {
        "pre_gameweek_deep_research",
        "chip_strategy",
        "press_conference_team_news",
        "post_gameweek_review",
    }
    assert deliverables["chip_strategy"]["target_offset_hours_before_first_kickoff"] == 6
    assert deliverables["press_conference_team_news"]["target_offset_hours_before_first_kickoff"] == 4
    assert deliverables["press_conference_team_news"]["requires_explicit_authoritative_readiness"] is True
    assert deliverables["post_gameweek_review"]["minimum_hours_after_last_confirmed_final_whistle"] == 29
    assert deliverables["post_gameweek_review"]["requires_all_fixtures_complete"] is True


def test_live_fpl_data_and_dynamic_gameweek_resolution_are_required() -> None:
    data = load_spec()["data"]
    assert data["primary"] == "official_fpl_api"
    assert {"bootstrap-static", "fixtures", "events", "event-live"} <= set(data["required_endpoints"])
    assert data["dynamic_gameweek_resolution"] is True
    assert data["hard_coded_fixtures_or_players"] is False


def test_post_format_and_brand_safety_are_machine_checked() -> None:
    spec = load_spec()
    post = spec["post_format"]
    assert post["caption_lines"] == 6
    assert post["hashtags"] == 3
    assert post["hashtags_on_final_line"] is True
    assert post["caption_and_hashtags_in_one_fenced_code_block"] is True
    assert post["dedicated_png_per_actual_post"] is True
    assert post["status_only_posts_have_no_graphic_or_caption"] is True
    assert spec["brand_assets"]["preserve_original_pixels"] is True
    assert spec["brand_assets"]["placeholders_allowed"] is False


def test_publishing_and_unconnected_runtime_integrations_are_not_overclaimed() -> None:
    spec = load_spec()
    assert spec["publishing"]["claim_published_only_with_post_id"] is True
    coordination = spec["coordination"]
    assert coordination == {
        "shared_lock_assumed": False,
        "shared_queue_assumed": False,
        "durable_ledger_assumed": False,
        "event_trigger_assumed": False,
        "new_chat_mode_assumed": False,
    }
    assert spec["implementation_status"] == "specification_only"


def test_human_readable_spec_covers_the_safety_critical_requirements() -> None:
    doc = DOC_PATH.read_text(encoding="utf-8")
    required_phrases = (
        "29 hours",
        "explicitly signals readiness",
        "HISTORY NOT DURABLE",
        "COORDINATION NOT CONNECTED",
        "READY TO POST / NOT PUBLISHED",
        "exactly six non-empty caption lines",
        "exactly three relevant SEO hashtags",
        "all fixtures",
    )
    for phrase in required_phrases:
        assert phrase.casefold() in doc.casefold(), f"Missing requirement in TASK1_GW_REPORTS.md: {phrase}"
