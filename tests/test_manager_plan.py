from datetime import datetime, timezone, timedelta
import pytest
from src.day3_manager_plan import build_day3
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


def day3_package(snapshot, team):
    by_id = {player["id"]: player for player in snapshot["bootstrap"]["elements"]}
    rows = [
        {"player_id": i, "selling_price": 5.0, "player_code": by_id[i]["code"],
         "team_id": by_id[i]["team"]}
        for i in [1, 3, 4, 5, 6, 8, 9, 10, 11, 13, 14, 2, 7, 12, 15]
    ]
    return {
        "schema_version": 11, "phase11_version": "VORTEX-V3.2-FPL-DECISION-ENGINE-CORRELATED-SCENARIOS",
        "output_mode": "ACTIONABLE_VALIDATED_MODEL", "actionable": True,
        "upstream_phase10_released": True, "before_deadline": True, "squad_state_fresh": True,
        "gameweek": 14, "deadline_time": snapshot["bootstrap"]["events"][0]["deadline_time"],
        "forecast_timestamp": NOW.isoformat(), "bank": team["transfers"]["bank"] / 10,
        "free_transfers": 1, "recommended_lineup": rows[:11], "bench_order": rows[11:],
        "best_captain": rows[0], "best_vice_captain": rows[1],
        "best_free_transfer": {"out_player_id": 8, "in_player_id": 16,
                               "normal_transfer_context_active": True,
                               "transfer_point_cost": 0, "bank_after": 0.0, "gain_next_5": 8.5},
        "best_minus4_hit": None,
        "chip_scenarios": [
            {"chip": "TRIPLE_CAPTAIN", "incremental_expected_points": 7.2,
             "comparison_basis": "ONE_EXTRA_CAPTAIN_MULTIPLE"},
            {"chip": "WILDCARD", "incremental_expected_points": 5,
             "comparison_basis": "WEIGHTED_NEXT5_OPTIMISED_XI_PLUS_CAPTAIN_MINUS_CURRENT_STATIC_SQUAD"},
        ],
        "wildcard_squad": [{"player_id": i} for i in range(1, 16)],
    }


def test_day3_consumes_original_decisions_for_matching_live_team():
    snapshot, team = fixture()
    plan = build_day3(snapshot, team, NOW, day3_package(snapshot, team))
    assert plan["free_transfer"]["moves"] == [{"out": 8, "in": 16}]
    assert plan["free_transfer"]["gross_gain_next_five"] == 8.5
    assert [row["chip"] for row in plan["chip_scenarios"]] == ["WILDCARD"]
    assert plan["captain"] == 1 and plan["vice_captain"] == 3
    assert plan["x_posts"] == plan["transfers_submitted"] == 0


@pytest.mark.parametrize(("change", "error"), [
    ({"forecast_timestamp": (NOW - timedelta(minutes=46)).isoformat()}, "stale"),
    ({"upstream_phase10_released": False}, "not approved"),
    ({"bank": 0.5}, "squad or budget"),
])
def test_day3_rejects_unreleased_stale_or_mismatched_inputs(change, error):
    snapshot, team = fixture()
    package = day3_package(snapshot, team)
    package.update(change)
    with pytest.raises(ValueError, match=error):
        build_day3(snapshot, team, NOW, package)


def test_day3_rejects_changed_selling_or_purchase_prices():
    snapshot, team = fixture()
    package = day3_package(snapshot, team)
    team["picks"][0]["selling_price"] = 51
    with pytest.raises(ValueError, match="squad or budget"):
        build_day3(snapshot, team, NOW, package)
    team["picks"][0]["selling_price"] = 50
    snapshot["bootstrap"]["elements"][-1]["now_cost"] = 51
    with pytest.raises(ValueError, match="prices changed"):
        build_day3(snapshot, team, NOW, package)
