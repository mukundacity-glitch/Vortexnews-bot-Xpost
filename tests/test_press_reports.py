from src.press_reports import parse_reports, attach_published_times


def test_requires_explicit_prematch_report_and_correct_fixture():
    b = {"teams": [{"id": 1, "name": "Example"}, {"id": 2, "name": "Other"}]}
    f = [{"event": 4, "id": 9, "team_h": 1, "team_a": 2,
          "kickoff_time": "2026-10-06T18:00:00Z"}]
    html = """<h1>Gameweek 4 press conferences</h1>
    <h2>Example v Other, Tue 6 Oct, 20:00 CEST</h2><h3>Example</h3>
    <p>Alex Manager, Monday 5 October</p>
    <p>Said at Monday's press conference, a day before the visit.</p>
    <h3>Other</h3><p>Bob Coach, Monday 5 October</p><p>Said after last match.</p>"""
    rows = parse_reports(html, b, f, "https://fpltilt.com/news/press-conferences")
    assert len(rows) == 1 and rows[0]["team_id"] == 1
    assert rows[0]["scheduled_at_utc"] is None
    assert rows[0]["summary"] is None
    assert not parse_reports(html.replace("6 Oct", "7 Oct"), b, f,
                             "https://fpltilt.com/news/press-conferences")


def test_uk_time_and_correction():
    rows = [{"manager": "Alex Manager", "report_day": "2026-10-05",
             "scheduled_at_utc": None}]
    html = """<h1>FPL Gameweek 4 team news</h1><h2>PRESS CONFERENCE TIMES</h2>
    <blockquote><p>1.15pm – Manager</p></blockquote><p>*Manager is now at 3pm</p>
    <h2>Example</h2>"""
    result = attach_published_times(html,
        "https://www.fantasyfootballscout.co.uk/2026/10/05/example", rows, {4})
    assert result[0]["scheduled_at_utc"] == "2026-10-05T14:00:00+00:00"
    assert result[0]["actual_start_verified"] is False
