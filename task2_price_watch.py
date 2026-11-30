"""Task 2: fail-closed FPL price watch, player comparison and fixture projections.

This module intentionally separates verified official FPL facts from third-party
forecasts. It never publishes. Missing provider schemas/assets produce explicit
status lines instead of fabricated graphics or figures.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

FPL_BOOTSTRAP = "https://fantasy.premierleague.com/api/bootstrap-static/"
FPL_FIXTURES = "https://fantasy.premierleague.com/api/fixtures/"
SOLIO_URL = "https://fpl.solioanalytics.com/api/data/latest.json"
STATE_PATH = Path(os.getenv("TASK2_STATE_PATH", "data/task2_state.json"))
REPORT_PATH = Path(os.getenv("TASK2_REPORT_PATH", "artifacts/task2/status.json"))
TIMEOUT = 15
USER_AGENT = "FPLVORTEX-Task2/1.0 (+official FPL data reporting)"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def fetch_json(url: str) -> tuple[Any | None, str | None]:
    try:
        response = requests.get(url, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
        return response.json(), None
    except (requests.RequestException, ValueError) as exc:
        return None, f"{type(exc).__name__}: {exc}"


def resolve_gameweeks(events: list[dict]) -> tuple[dict | None, dict | None]:
    """Return active GW (or next upcoming when between GWs) and next GW."""
    ordered = sorted(events, key=lambda e: int(e.get("id", 0)))
    current = next((e for e in ordered if e.get("is_current")), None)
    if current is None:
        current = next((e for e in ordered if not e.get("finished")), None)
    next_event = next(
        (e for e in ordered if current and int(e["id"]) > int(current["id"]) and not e.get("finished")),
        None,
    )
    if current is None:
        next_event = next((e for e in ordered if not e.get("finished")), None)
    return current, next_event


def load_state() -> dict:
    try:
        data = json.loads(STATE_PATH.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp = STATE_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    temp.replace(STATE_PATH)


def status(label: str, value: str, reason: str = "") -> dict:
    return {"family": label, "status": value, "reason": reason}


def official_price_snapshot(elements: list[dict]) -> dict[str, dict]:
    return {
        str(p["id"]): {
            "name": p.get("web_name"),
            "team": p.get("team"),
            "now_cost": p.get("now_cost"),
            "cost_change_event": p.get("cost_change_event"),
            "transfers_in_event": p.get("transfers_in_event"),
            "transfers_out_event": p.get("transfers_out_event"),
            "selected_by_percent": p.get("selected_by_percent"),
        }
        for p in elements if p.get("id") is not None
    }


def price_families(elements: list[dict], state: dict, observed_at: str) -> tuple[list[dict], list[dict], dict]:
    snapshot = official_price_snapshot(elements)
    previous = state.get("price_snapshot")
    confirmed = []
    if isinstance(previous, dict):
        for pid, row in snapshot.items():
            old = previous.get(pid)
            if isinstance(old, dict) and isinstance(row.get("now_cost"), int) and isinstance(old.get("now_cost"), int):
                delta = row["now_cost"] - old["now_cost"]
                if delta:
                    confirmed.append({
                        "player_id": pid, "name": row.get("name"),
                        "old_price_m": old["now_cost"] / 10,
                        "new_price_m": row["now_cost"] / 10,
                        "direction": "RISE" if delta > 0 else "FALL",
                        "change_m": delta / 10,
                    })
    # A prediction feed is deliberately opt-in and must be named by deployment.
    projection_source = (os.getenv("FPL_PRICE_PROJECTION_URL") or "").strip()
    potential_status = status(
        "A) Potential Price Changes",
        "NO VERIFIED DATA" if not projection_source else "BLOCKED",
        "No named, validated player-level price-projection provider is configured."
        if not projection_source else
        "A provider URL is configured but this build has no verified adapter for its schema.",
    )
    if not isinstance(previous, dict):
        confirmed_status = status(
            "B) Confirmed Price Changes / accuracy", "NO VERIFIED DATA",
            "No prior official price snapshot or timestamped forecast ledger exists; baseline and forecast accuracy are unavailable.",
        )
    elif confirmed:
        confirmed_status = status(
            "B) Confirmed Price Changes / accuracy", "BLOCKED",
            f"{len(confirmed)} official FPL price change(s) verified against the saved observation, but no post-specific branded graphic can be rendered until the approved brand assets and renderer are available. Forecast accuracy remains unavailable without a timestamped prior forecast.",
        )
    else:
        confirmed_status = status(
            "B) Confirmed Price Changes / accuracy", "UNCHANGED — SKIPPED",
            "No now_cost differences against the previous saved official observation.",
        )
    return confirmed, [potential_status, confirmed_status], snapshot


def pick_player_pair(elements: list[dict]) -> tuple[dict | None, dict | None]:
    """Choose same-position, broadly comparable price-band options from FPL data."""
    eligible = []
    for p in elements:
        if p.get("status") != "a" or p.get("minutes", 0) < 180:
            continue
        if p.get("element_type") not in (1, 2, 3, 4):
            continue
        if not isinstance(p.get("now_cost"), int):
            continue
        eligible.append(p)
    eligible.sort(
        key=lambda p: (
            float(p.get("form") or 0) * 2
            + float(p.get("points_per_game") or 0)
            + float(p.get("ep_next") or 0) * 1.5
            + float(p.get("total_points") or 0) / 100
        ),
        reverse=True,
    )
    for i, first in enumerate(eligible):
        rivals = [
            p for p in eligible[i + 1:]
            if p.get("element_type") == first.get("element_type")
            and abs(p["now_cost"] - first["now_cost"]) <= 15
        ]
        if rivals:
            return first, rivals[0]
    return None, None


def normalize_solio(payload: Any) -> tuple[dict | None, str]:
    """Accept only an explicit, timestamped canonical schema; do not guess fields."""
    if not isinstance(payload, dict):
        return None, "Response is not a JSON object."
    version = payload.get("model_version") or payload.get("version")
    timestamp = payload.get("timestamp") or payload.get("updated_at")
    rows = payload.get("fixtures")
    if not version or not timestamp or not isinstance(rows, list):
        return None, "Unrecognised schema: expected model_version/version, timestamp/updated_at and fixtures[]."
    normalized = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        team = row.get("team")
        opponent = row.get("opponent")
        goals = row.get("projected_goals")
        cs = row.get("clean_sheet_probability")
        gw = row.get("gameweek")
        if (isinstance(team, str) and isinstance(opponent, str)
                and isinstance(goals, (int, float)) and 0 <= goals <= 8
                and isinstance(cs, (int, float)) and 0 <= cs <= 1
                and isinstance(gw, int)):
            normalized.append({
                "gameweek": gw, "team": team, "opponent": opponent,
                "projected_goals": float(goals),
                "clean_sheet_probability": float(cs),
                "source": "S", "model_version": str(version), "timestamp": str(timestamp),
            })
    if not normalized:
        return None, "No fixture rows matched the required canonical fields and valid probability ranges."
    return {"rows": normalized, "version": str(version), "timestamp": str(timestamp)}, ""


def run() -> dict:
    observed_at = utc_now()
    bootstrap, boot_error = fetch_json(FPL_BOOTSTRAP)
    fixtures, fixture_error = fetch_json(FPL_FIXTURES)
    state = load_state()
    report = {
        "task": "FPLVORTEX TASK 2",
        "observed_at_utc": observed_at,
        "sources": [FPL_BOOTSTRAP, FPL_FIXTURES],
        "families": [],
        "details": {},
        "coordination": "COORDINATION NOT CONNECTED / HISTORY NOT DURABLE beyond repository state commits / EVENT TRIGGER NOT AVAILABLE",
        "publishing": "NOT CONFIGURED — no authenticated publisher is invoked by Task 2.",
    }

    if not isinstance(bootstrap, dict) or not isinstance(bootstrap.get("elements"), list):
        reason = boot_error or "Official FPL bootstrap payload missing required elements."
        report["families"] = [
            status("A) Potential Price Changes", "BLOCKED", reason),
            status("B) Confirmed Price Changes / accuracy", "BLOCKED", reason),
            status("C) Five FPL Picks player comparison", "BLOCKED", reason),
            status("D) Projected Goals, Clean Sheets & FDR", "BLOCKED", reason),
        ]
    else:
        elements = bootstrap["elements"]
        events = bootstrap.get("events", [])
        current, next_event = resolve_gameweeks(events)
        confirmed, price_statuses, snapshot = price_families(elements, state, observed_at)
        report["families"].extend(price_statuses)
        report["details"]["confirmed_price_changes"] = confirmed
        report["details"]["live_gameweek"] = current.get("id") if current else None
        report["details"]["next_gameweek"] = next_event.get("id") if next_event else None
        report["details"]["official_fpl_observed_at"] = observed_at

        first, second = pick_player_pair(elements)
        if first and second:
            report["details"]["comparison_candidates"] = [
                {"id": first.get("id"), "name": first.get("web_name"), "team": first.get("team"),
                 "position": first.get("element_type"), "price_m": first.get("now_cost", 0) / 10},
                {"id": second.get("id"), "name": second.get("web_name"), "team": second.get("team"),
                 "position": second.get("element_type"), "price_m": second.get("now_cost", 0) / 10},
            ]
            report["families"].append(status(
                "C) Five FPL Picks player comparison", "BLOCKED",
                "Live FPL comparison candidates selected, but the existing FPLVORTEX brand backgrounds are not yet wired into a Task 2 comparison renderer, and the report-specific comparison layout is not implemented; no graphic or post caption was created.",
            ))
        else:
            report["families"].append(status(
                "C) Five FPL Picks player comparison", "NO VERIFIED DATA",
                "Could not identify two active same-position players in a comparable price band from official FPL data.",
            ))

        if fixture_error:
            report["families"].append(status("D) Projected Goals, Clean Sheets & FDR", "BLOCKED", fixture_error))
        else:
            solio, solio_error = fetch_json(SOLIO_URL)
            normalized, schema_error = normalize_solio(solio)
            if normalized:
                report["details"]["solio"] = normalized
                report["families"].append(status(
                    "D) Projected Goals, Clean Sheets & FDR", "BLOCKED",
                    "Solio data matched its explicit schema, but the existing FPLVORTEX portrait background is not yet wired into a Task 2 projection renderer; values are retained for a future validated renderer, not published.",
                ))
            else:
                report["families"].append(status(
                    "D) Projected Goals, Clean Sheets & FDR", "NO VERIFIED DATA",
                    f"Solio fallback unavailable or unrecognised ({solio_error or schema_error}); no configured odds-provider adapter. No goals or clean-sheet figures were invented.",
                ))

        # Keep official snapshot for future comparisons. First run intentionally has no baseline.
        state["price_snapshot"] = snapshot
        state["price_snapshot_observed_at"] = observed_at
        state["schema_version"] = 1
        save_state(state)

    report["next_check"] = "Next scheduled daily evening catch-up check; no event-driven monitoring or exact price-change timing is available."
    report["all_families_reported"] = len(report["families"]) == 4
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    for family in report["families"]:
        print(f'{family["family"]}: {family["status"]} — {family["reason"]}')
    print(f"REPORT: {REPORT_PATH}")
    return report


if __name__ == "__main__":
    run()
