from src.press_reports import parse_reports

def test_requires_explicit_prematch_report():
    b = {"teams": [{"id": 1, "name": "Example"}, {"id": 2, "name": "Other"}]}
    f = [{"event": 4, "id": 9, "team_h": 1, "team_a": 2}]
    html = """<h1>Gameweek 4 press conferences</h1>
    <h2>Example v Other</h2><h3>Example</h3>
    <p>Said at Monday's press conference, a day before the visit.</p>
    <h3>Other</h3><p>Said after last match.</p>"""
    rows = parse_reports(html, b, f, "https://fpltilt.com/news/press-conferences")
    assert len(rows) == 1 and rows[0]["team_id"] == 1
    assert rows[0]["scheduled_at_utc"] is None
    assert rows[0]["summary"] is None
