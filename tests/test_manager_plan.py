from datetime import datetime, timezone, timedelta
import pytest
from src.manager_plan import build,read_team

NOW=datetime(2026,12,2,12,tzinfo=timezone.utc)

def fixture():
    players=[]
    positions=[1]*2+[2]*5+[3]*5+[4]*3+[3]
    for i,pos in enumerate(positions,1):
        players.append({"id":i,"code":100+i,"element_type":pos,"team":(i-1)%6+1,
                        "web_name":f"Player {i}","ep_next":"12" if i==16 else "2",
                        "status":"a","now_cost":50})
    snapshot={"fetched_at":NOW.isoformat(),"bootstrap":{"elements":players,
        "events":[{"id":14,"deadline_time":(NOW+timedelta(days=1)).isoformat()}]},
        "fixtures":[{"event":14,"team_h":i,"team_a":i+1} for i in (1,3,5)]}
    team={"picks":[{"element":i,"position":i,"selling_price":50} for i in range(1,16)],
          "transfers":{"bank":0,"limit":1,"made":0},
          "chips":[{"name":"wildcard","status_for_entry":"available"}]}
    return snapshot,team

def test_plan_uses_authenticated_selling_prices_and_free_transfer():
    s,t=fixture()
    p=build(s,t,NOW)
    assert p["move"]["in"]=="Player 16" and p["estimated_gain"]>0
    assert len(p["xi"])==11 and p["x_posts"]==p["transfers_submitted"]==0
    t["transfers"]["made"]=1
    assert build(s,t,NOW)["move"] is None
    t["transfers"]["made"]=0
    s["bootstrap"]["elements"][-1]["now_cost"]=51
    assert build(s,t,NOW)["move"] is None

def test_unlimited_chip_or_wrong_identity_fail_closed():
    s,t=fixture()
    t["transfers"]["limit"]=None
    with pytest.raises(ValueError,match="allowance"):
        build(s,t,NOW)
    with pytest.raises(ValueError,match="does not match"):
        read_team(1,"test-only",fetch=lambda path,cookie:{"player":{"entry":2}})
