"""Read-only publication readiness checks for official match-day results."""
from datetime import timedelta
from zoneinfo import ZoneInfo
import fpl_calendar as cal


def fixture_key(fixture, teams):
    return (teams[fixture["team_h"]],teams[fixture["team_a"]],cal.utc(fixture["kickoff_time"]))


def final_day_fixtures(window, bootstrap, fixtures, now, timezone="America/New_York"):
    """Hold until every fixture on the selected local date is officially final."""
    if not window["eligible"] or window["scheduled_matches"] < 2:
        raise ValueError("Fewer than two scheduled matches: skip review")
    expected={(m["home"],m["away"],cal.utc(m["kickoff_utc"])) for m in window["matches"]}
    zone=ZoneInfo(timezone)
    dates={k[2].astimezone(zone).date() for k in expected}
    if len(dates)!=1:
        raise ValueError("Invalid match day")
    teams={t["id"]:t["name"] for t in bootstrap["teams"]}
    actual=[f for f in fixtures if f.get("event")==window["gw"] and f.get("kickoff_time")
            and cal.utc(f["kickoff_time"]).astimezone(zone).date() in dates]
    if len(actual)!=len(expected) or {fixture_key(f,teams) for f in actual}!=expected:
        raise ValueError("Fixture moved or added: refresh before review")
    if not all(f.get("finished") is True for f in actual):
        raise ValueError("Hold review: not all matches officially finished")
    nominal=max(k[2] for k in expected)+timedelta(hours=2)
    if cal.utc(now)<nominal:
        raise ValueError("Hold review until expected end of last match")
    return actual


def scorecard_ready(gw, expected_calendar, fresh_calendar, bootstrap, fixtures,
                    now, *, final_completion_observed_utc=None):
    """No scorecard if a later fixture was moved/added or data is provisional.

    FPL doesn't expose actual final-whistle time. Require a recorded verified
    completion observation; 24h after it is a conservative safe lower bound.
    """
    old=cal._row(gw,expected_calendar);new=cal._row(gw,fresh_calendar)
    def sig(r):return {(m["home"],m["away"],m["kickoff_utc"]) for m in r["matches"]}
    if not new["matches"] or any(not m["kickoff_utc"] for m in new["matches"]) or sig(old)!=sig(new):
        raise ValueError("Hold scorecard: fixtures changed or unconfirmed; replan")
    event=next((e for e in bootstrap["events"] if e["id"]==gw),None)
    real=[f for f in fixtures if f.get("event")==gw]
    teams={t["id"]:t["name"] for t in bootstrap["teams"]}
    if (len(real)!=len(new["matches"]) or any(not f.get("kickoff_time") for f in real)
        or {fixture_key(f,teams) for f in real} != {(m["home"],m["away"],cal.utc(m["kickoff_utc"])) for m in new["matches"]}
        or not all(f.get("finished") is True for f in real)
        or not event or event.get("finished") is not True or event.get("data_checked") is not True):
        raise ValueError("Hold scorecard: all fixtures and final FPL results not verified")
    nominal=max(cal.utc(m["kickoff_utc"]) for m in new["matches"])+timedelta(hours=2)
    if not final_completion_observed_utc:
        raise ValueError("Record first verified final completion before scheduling scorecard")
    observed=cal.utc(final_completion_observed_utc)
    if observed<nominal or observed>cal.utc(now):
        raise ValueError("Invalid completion observation")
    return cal.stamp(observed+timedelta(hours=24))
