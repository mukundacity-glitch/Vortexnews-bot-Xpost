from datetime import datetime,timedelta,timezone
from unittest.mock import Mock,AsyncMock
import asyncio
import pytest
from src import account_safety as p,buffer_x
from src.editorial_copy import availability,report_caption,REPORT_ADVICE

NOW=datetime(2026,12,16,18,tzinfo=timezone.utc)
def state(): return {"schema":1,"attempts":[]}
def attempt(at,text="news",status="accepted"):
    return {"at":at.isoformat(),"caption":p.normalized(text),"status":status}

def test_minimum_gap_and_rolling_caps():
    s=state()
    assert p.hold(NOW,[NOW-timedelta(minutes=44)],s)=="account_minimum_gap"
    assert p.hold(NOW,[NOW-timedelta(minutes=45)],s) is None
    s["attempts"]=[attempt(NOW-timedelta(hours=2*i)) for i in range(1,7)]
    assert p.hold(NOW,[],s)=="account_rolling_24h_cap"
    s["attempts"]=[attempt(NOW-timedelta(hours=26+3*i)) for i in range(35)]
    assert p.hold(NOW,[],s)=="account_rolling_7d_cap"

def test_same_fact_does_not_become_new_from_tags_or_punctuation():
    s=state();s["attempts"]=[attempt(NOW-timedelta(days=2),"Alpha leads with 5.4 xG. #FPL")]
    assert p.duplicate("ALPHA leads with 5.4 xG! #GW16",s,NOW)
    assert not p.duplicate("Alpha leads with 6.4 xG.",s,NOW)
    assert not p.duplicate("Beta leads with 5.4 xG.",s,NOW)
    assert p.hold(NOW,[],s) is None

def test_policy_defer_is_not_a_network_request(monkeypatch):
    monkeypatch.setenv("X_ACCOUNT_POLICY_REQUIRED","true")
    monkeypatch.setattr(p,"reserve",Mock(side_effect=p.Deferred("account_minimum_gap")))
    session=Mock()
    with pytest.raises(buffer_x.BufferDeferred):
        asyncio.run(buffer_x.BufferX("test",session).submit("news","image"))
    session.post.assert_not_called()

def test_429_and_auth_pause(monkeypatch):
    s=state();monkeypatch.setattr(p,"load",lambda:s)
    p.note_failure(429,"28800",now=NOW,save=lambda s:None)
    assert p.stamp(s["cooldown_until"])==NOW+timedelta(hours=8)
    assert p.hold(NOW,[],s)=="account_cooldown"
    p.note_failure(403,now=NOW,save=lambda s:None)
    assert p.hold(NOW+timedelta(days=2),[],s)=="account_manual_review"

def test_facts_and_caption_limit():
    facts={"subject_name":"Test Player","club_name":"Test Club","fpl_status":"d","chance_of_playing":75,
           "injury_status":"Back in training","fpl_source_at":NOW.isoformat()}
    cap=availability(facts,"INJURY")
    assert "75%" in cap and "Own him?" in cap and "FPL" in cap and len(cap)<=280
    facts.update(fpl_status="a",chance_of_playing=None)
    assert "available again" in availability(facts,"INJURY")
    for report in REPORT_ADVICE:
        cap=report_caption(report,"GW16: Alpha has 5.2 projected points. Provisional. #FPL #Stats #PremierLeague")
        assert "5.2" in cap and "Provisional" in cap and cap.count("#")==3 and len(cap)<=280
