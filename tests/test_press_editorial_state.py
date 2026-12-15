from datetime import datetime, timezone, timedelta
from src.press_editorial_state import reports
from src.rendering.press_conference import build_html

NOW=datetime(2026,12,19,0,30,tzinfo=timezone.utc)
BOARD={"gw":16,"deadline":"2026-12-19T11:00:00Z","clubs":[{"club":"Man Utd","updates":[]},{"club":"Hull","updates":[]}]}
URL="https://www.fantasyfootballscout.co.uk/2026/12/18/fpl-gameweek-16-team-news-fridays-live-injury-updates"

def test_press_state_current_round_only_and_labelled():
    raw={"2026:GW16":{"schedule_checked":NOW.isoformat(),"timetable":{"2026-12-18":{"url":URL,"summary":["Manchester United: Player returning to training","Hull City: Updates to follow","Unlisted FC: No issues"]}}}}
    result=reports(raw,BOARD,NOW)
    assert set(result)=={"Man Utd"}
    html=build_html(BOARD|{"manager_reports":result},NOW)
    assert "KEY MANAGER UPDATES" in html and "Press report pending" in html
    assert "Fantasy Football Scout" in html and "1/2 clubs with press reports" in html
    assert reports({"2026:GW15":raw["2026:GW16"]},BOARD,NOW)=={}
    assert reports(raw,BOARD,NOW+timedelta(hours=12))=={}
    assert "PRE-DEADLINE TEAM NEWS" in build_html(BOARD,NOW)

def test_source_date_future_and_wrong_gameweek():
    raw={"2026:GW16":{"schedule_checked":NOW.isoformat(),"timetable":{"2026-12-20":{"url":URL,"summary":["Man Utd: Fit"]},"2026-12-18":{"url":URL.replace("gameweek-16","gameweek-15"),"summary":["Man Utd: Fit"]}}}}
    assert not reports(raw,BOARD,NOW)


def test_overnight_deadline_preserves_evening_gap(monkeypatch):
    from src import conditional_digests as d, routine_policy
    dl=datetime(2026,12,19,11,tzinfo=timezone.utc)
    start,end=d.press_target(dl)
    assert (start.weekday(),start.hour,start.minute)==(4,18,30)
    assert end<dl-timedelta(minutes=150)
    assert (start+timedelta(minutes=45)).hour==19
    press={"key":"press:2026-08-15:16","start":start.isoformat(),"end":end.isoformat(),"expires":end.isoformat()}
    price={"key":"price:2026-12-18","start":start.replace(hour=18,minute=0).isoformat(),"end":end.isoformat(),"expires":end.isoformat()}
    state={"_plans":{"items":{"press":press,"price":price}}}
    monkeypatch.setattr(d,"account_receipts",lambda *a:(False,[]))
    monkeypatch.setattr(d,"cap_reached",lambda *a:False)
    monkeypatch.setattr(d,"hold",lambda *a:False)
    monkeypatch.setattr(routine_policy,"availability_hold",lambda n:False)
    assert d.guard(start.replace(hour=18,minute=0),state,price)
    assert not d.guard(start.replace(hour=18,minute=20),state,price)
    assert d.guard(start,state,press)
    assert d.reserved(start+timedelta(minutes=75),state,"press")
    state[press["key"]]={"status":"sent"}
    assert not d.reserved(start+timedelta(minutes=75),state,"press")
