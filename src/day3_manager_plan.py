"""Verify and consume the Day 3 Phase 11 decisions for the authenticated squad."""
from collections import Counter
from datetime import timedelta
import math

from src.manager_plan import POSITIONS, verified_inputs
from src.market_odds import _utc

CHIPS = {
    "bboost": "BENCH_BOOST",
    "3xc": "TRIPLE_CAPTAIN",
    "freehit": "FREE_HIT",
    "wildcard": "WILDCARD",
}


def money(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Invalid Day 3 budget")
    tenths = round(value * 10)
    if not math.isclose(value * 10, tenths, rel_tol=0, abs_tol=1e-6):
        raise ValueError("Invalid Day 3 budget precision")
    return tenths


def validate_squad(ids, players):
    if (
        len(ids) != 15 or not ids <= players.keys()
        or Counter(players[i]["element_type"] for i in ids) != POSITIONS
        or max(Counter(players[i]["team"] for i in ids).values()) > 3
    ):
        raise ValueError("Invalid Day 3 squad")


def preview_move(row, pairs, players, prices, bank, hit_cost, hit_key, five_week_key):
    if row is None:
        return None
    outgoing = [row[out] for out, _ in pairs]
    incoming = [row[new] for _, new in pairs]
    if (
        len(set(outgoing)) != len(pairs) or len(set(incoming)) != len(pairs)
        or any(out not in prices or new not in players or new in prices for out, new in zip(outgoing, incoming))
        or row.get("normal_transfer_context_active") is not True
        or row.get(hit_key) != hit_cost
    ):
        raise ValueError("Day 3 transfer does not match authenticated squad")
    validate_squad(set(prices).difference(outgoing).union(incoming), players)
    balance = bank + sum(prices[i] for i in outgoing) - sum(players[i]["now_cost"] for i in incoming)
    if balance < 0 or balance != money(row["bank_after"]):
        raise ValueError("Day 3 transfer prices changed")
    return {
        "moves": [{"out": out, "in": new} for out, new in zip(outgoing, incoming)],
        "bank_after": balance,
        "hit_cost": hit_cost,
        "gross_gain_next_five": row[five_week_key],
    }


def build_day3(snapshot, team, now, package):
    event, players, prices, bank, free = verified_inputs(snapshot, team, now)
    gw = int(event["event_id"])
    if (
        package.get("schema_version") != 11
        or package.get("phase11_version") != "VORTEX-V3.2-FPL-DECISION-ENGINE-CORRELATED-SCENARIOS"
        or package.get("output_mode") != "ACTIONABLE_VALIDATED_MODEL"
        or any(package.get(key) is not True for key in (
            "actionable", "upstream_phase10_released", "before_deadline", "squad_state_fresh",
        ))
        or package.get("gameweek") != gw
        or _utc(package["deadline_time"]) != event["deadline"]
        or not timedelta(0) <= now - _utc(package["forecast_timestamp"]) <= timedelta(minutes=45)
    ):
        raise ValueError("Day 3 decision package is stale, mismatched or not approved")
    xi = package["recommended_lineup"]
    bench = package["bench_order"]
    squad = xi + bench
    if (
        len(xi) != 11 or len(bench) != 4
        or {row["player_id"]: money(row["selling_price"]) for row in squad} != prices
        or any(row.get("player_code") != players[row["player_id"]]["code"]
               or row.get("team_id") != players[row["player_id"]]["team"] for row in squad)
        or money(package["bank"]) != bank or package["free_transfers"] != free
    ):
        raise ValueError("Day 3 decisions do not match the authenticated squad or budget")
    xi_ids = [row["player_id"] for row in xi]
    captain = package["best_captain"]["player_id"]
    vice = package["best_vice_captain"]["player_id"]
    counts = Counter(players[i]["element_type"] for i in xi_ids)
    if counts[1] != 1 or counts[2] < 3 or counts[3] < 2 or counts[4] < 1 or (
        captain not in xi_ids or vice not in xi_ids or captain == vice
    ):
        raise ValueError("Invalid Day 3 lineup or captaincy")

    move = preview_move(package["best_free_transfer"], [("out_player_id", "in_player_id")],
                        players, prices, bank, 0, "transfer_point_cost", "gain_next_5")
    hit = preview_move(package["best_minus4_hit"], [
        ("out_1_id", "in_1_id"), ("out_2_id", "in_2_id"),
    ], players, prices, bank, 4, "expected_hit_cost", "gross_gain_next_5")
    if (move and free < 1) or (hit and free != 1):
        raise ValueError("Day 3 transfer allowance changed")

    available = {CHIPS.get(chip["name"]) for chip in team["chips"]
                 if chip["status_for_entry"] == "available"}
    scenarios = []
    for row in package["chip_scenarios"]:
        chip = row["chip"]
        estimate = row.get("incremental_expected_points")
        if chip not in available or type(estimate) not in (int, float) or not math.isfinite(estimate):
            continue
        scenario = {
            "chip": chip, "incremental_expected_points": estimate,
            "comparison_basis": row["comparison_basis"],
        }
        if chip in {"FREE_HIT", "WILDCARD"}:
            key = f"{chip.lower()}_squad"
            ids = {p["player_id"] for p in package[key]}
            validate_squad(ids, players)
            cost = sum(players[i]["now_cost"] for i in ids.difference(prices))
            budget = bank + sum(prices[i] for i in prices.keys() - ids)
            if cost > budget:
                raise ValueError("Day 3 chip squad exceeds the current budget")
            scenario["squad"] = sorted(ids)
        scenarios.append(scenario)
    return {
        "gameweek": gw, "deadline": event["deadline"].isoformat(),
        "forecast_source": package["phase11_version"],
        "forecast_timestamp": package["forecast_timestamp"],
        "bank": bank, "free_transfers": free,
        "xi": xi_ids, "bench": [row["player_id"] for row in bench],
        "captain": captain, "vice_captain": vice,
        "free_transfer": move, "minus4_alternative": hit, "chip_scenarios": scenarios,
        "x_posts": 0, "transfers_submitted": 0,
    }
