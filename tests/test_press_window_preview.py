from src.press_window_preview import preview_facts

def test_only_recent_official_flags_after_reported_conference():
    b = {"teams": [{"id": 1, "name": "Example"}, {"id": 2, "name": "Other"}],
         "elements": [{"team": 1, "status": "i", "web_name": "Player A",
                       "news": "Unavailable", "news_added": "2026-10-06T08:00:00Z"},
                      {"team": 2, "status": "s", "web_name": "Player B",
                       "news": "Suspended", "news_added": "2026-10-06T08:00:00Z"}]}
    window = {"clubs": [{"team_id": 1, "status": "done"},
                        {"team_id": 2, "status": "awaiting_confirmation"}]}
    facts = preview_facts(window, b, "2026-10-06T10:00:00Z", "America/New_York")
    assert facts["roundup"] == ["Example — Player A: out", "Other — Awaiting news"]
    assert facts["key_quotes"] == ["Awaiting verified manager quotes"]
