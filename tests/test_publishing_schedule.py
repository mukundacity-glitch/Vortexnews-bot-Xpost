from datetime import datetime, timedelta, timezone

import pytest

from src.publishing_schedule import effective_buffer_mode, news_hold_reason


def test_only_confirmed_canary_promotes():
    state = {"buffer_x_canary_post_id": "123", "stories": {}}
    assert effective_buffer_mode("canary", state) == "canary"
    state["stories"]["example"] = {"x_post_id": "123", "x_post_url": "https://x.com/i/web/status/123"}
    assert effective_buffer_mode("canary", state) == "live"
    for value in ("", "off", "paused", "typo"):
        assert effective_buffer_mode(value, state) == "off"
    assert effective_buffer_mode("live", {}) == "live"


@pytest.mark.parametrize("status", ["reserved", "awaiting"])
def test_unresolved_fdr_receipt_blocks_new_news(status):
    now = datetime.now(timezone.utc)
    assert news_hold_reason({"slot": {"status": status}}, now) == "fdr_receipt_pending"


def test_validated_fdr_reserves_next_gap_and_news_resumes():
    now = datetime.now(timezone.utc)
    assert news_hold_reason({}, now, reserved_gap=True) == "fdr_validated_slot_waiting_for_gap"
    assert news_hold_reason({}, now) is None
    state = {"slot": {"status": "sent", "sent_at": (now-timedelta(minutes=44)).isoformat()}}
    assert news_hold_reason(state, now) == "fdr_posting_gap"
    assert news_hold_reason(state, now+timedelta(minutes=1)) is None


@pytest.mark.parametrize("event,complete,pending,expected", [
    ("schedule", True, None, False),
    ("schedule", True, {"id": "old"}, True),
    ("schedule", True, {"item": {}}, True),
    ("schedule", False, None, True),
    ("workflow_dispatch", True, None, True),
    ("", True, None, True),
])
def test_legacy_runner_only_for_recovery(event, complete, pending, expected):
    from src.publishing_schedule import legacy_recovery_required
    assert legacy_recovery_required({"buffer_x_pending": pending}, event=event,
                                    recovery_complete=complete) is expected

def test_live_schedule_keeps_all_dedicated_workers_and_recovery():
    from pathlib import Path
    workflow = Path(".github/workflows/bot.yml").read_text()
    assert "steps.rollout.outputs.legacy_required == 'true'" in workflow
    assert workflow.index("id: rollout") < workflow.index("id: restore_valid")
    for command in ("src.conditional_digests", "src.daily_availability", "src.fdr_x",
                    "src.weekly_xg publish", "src.live_matches collect", "src.live_matches publish"):
        assert "python -u -m " + command in workflow
    assert "python -u main.py" in workflow
    assert "python main.py --draft-only" in workflow


def test_generator_completion_recovers_only_trusted_scheduled_main_ticks():
    from pathlib import Path
    workflow = Path(".github/workflows/bot.yml").read_text()
    assert 'cron: "3,13,23,33,43,53 * * * *"' in workflow
    assert 'workflows: ["Central FPL draft scheduler", "Weekly XG eight-report generation"]' in workflow
    assert 'types: [completed]' in workflow and 'branches: [main]' in workflow
    run_bot = workflow.split("  run-bot:\n", 1)[1]
    admission = run_bot.split("    steps:", 1)[0]
    for condition in (
        "github.event.workflow_run.event == 'schedule'",
        """contains(fromJSON('["success","failure"]'), github.event.workflow_run.conclusion)""",
        "github.event.workflow_run.head_branch == 'main'",
        "github.event.workflow_run.head_repository.full_name == github.repository",
        "vars.BOT_PAUSED != 'true'",
    ):
        assert condition in admission
    assert "group: fpl-vortex-bot" in admission
    assert "github.event.workflow_run.conclusion == 'success'" not in admission
    assert "cancel-in-progress: false" in admission
    assert "(github.event_name == 'workflow_run' || inputs.production_tick)" in run_bot
    assert run_bot.count("(github.event_name == 'schedule' || github.event_name == 'workflow_run' || inputs.production_tick == true)") == 6
    assert "ref: main" in run_bot


@pytest.mark.parametrize("event,production_tick,pending,expected", [
    ("workflow_run", "true", None, "false"),
    ("workflow_run", "true", {"id": "old"}, "true"),
    ("workflow_dispatch", "false", None, "true"),
])
def test_production_tick_routes_recovery_without_legacy_poll(tmp_path, monkeypatch, event, production_tick, pending, expected):
    import json
    from src.publishing_schedule import main
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "posted_news.json").write_text(json.dumps({"buffer_x_pending": pending}))
    output = tmp_path / "github-output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv("PRODUCTION_TICK", production_tick)
    monkeypatch.setenv("VERIFICATION_RECOVERY_COMPLETE", "true")
    monkeypatch.setenv("CONFIGURED_BUFFER_MODE", "live")
    main()
    assert output.read_text().splitlines() == ["mode=live", "legacy_required=" + expected]
