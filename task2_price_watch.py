"""Task 2: fail-closed FPL price watch, five-player shortlist and fixture projections.

Official FPL facts are kept separate from third-party forecasts. This module
never publishes. Corrupt history, stale model data and missing integrations
produce explicit statuses instead of silently resetting or inventing data.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

FPL_BOOTSTRAP = "https://fantasy.premierleague.com/api/bootstrap-static/"
FPL_FIXTURES = "https://fantasy.premierleague.com/api/fixtures/"
SOLIO_URL = "https://fpl.solioanalytics.com/api/data/latest.json"
STATE_PATH = Path(os.getenv("TASK2_STATE_PATH", "data/task2_state.json"))
REPORT_PATH = Path(os.getenv("TASK2_REPORT_PATH", "artifacts/task2/status.json"))
TIMEOUT = 15
USER_AGENT = "FPLVORTEX-Task2/1.1 (+official FPL data reporting)"
STATE_SCHEMA_VERSION = 1
SOLIO_MAX_AGE = timedelta(hours=24)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_aware_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def fetch_json(url: str) -> tuple[Any | None, str | None]:
    try:
        response = requests.get(url, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
        return response.json(), None
    except (requests.RequestException, ValueError) as exc:
        return None, f"{type(exc).__name__}: {exc}"


def resolve_gameweeks(events: list[dict]) -> tuple[dict | None, dict | None]:
    """Return the current/next upcoming event pair without assuming a GW number."""
    valid = []
    for event in events:
        if not isinstance(event, dict):
            continue
        try:
            event_id = int(event["id"])
        except (KeyError, TypeError, ValueError):
            continue
        if event_id > 0:
            valid.append(event)
    ordered = sorted(valid, key=lambda event: int(event["id"]))
    current = next((event for event in ordered if event.get("is_current") is True), None)
    if current is None:
        current = next((event for event in ordered if event.get("is_next") is True), None)
    if current is None:
        current = next((event for event in ordered if event.get("finished") is not True), None)
    next_event = next(
        (
            event for event in ordered
            if current
            and int(event["id"]) > int(current["id"])
            and event.get("finished") is not True
        ),
        None,
    )
    return current, next_event


def load_state() -> tuple[dict, str | None]:
    """Distinguish a genuinely new installation from corrupt/unreadable history."""
    if not STATE_PATH.exists():
        return {}, None
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {}, f"Saved Task 2 history cannot be read ({type(exc).__name__}: {exc})."
    if not isinstance(data, dict):
        return {}, "Saved Task 2 history is not a JSON object."
    if data.get("schema_version") != STATE_SCHEMA_VERSION:
        return {}, "Saved Task 2 history has an unknown or missing schema_version; refusing an implicit reset."
    snapshot = data.get("price_snapshot")
    observed_at = parse_aware_datetime(data.get("price_snapshot_observed_at"))
    if not isinstance(snapshot, dict) or not snapshot or observed_at is None:
        return {}, "Saved Task 2 history is missing a non-empty price snapshot or timezone-aware observation timestamp."
    for player_id, row in snapshot.items():
        if not isinstance(player_id, str) or not isinstance(row, dict):
            return {}, "Saved Task 2 price snapshot contains an invalid player record."
        if type(row.get("now_cost")) is not int or row["now_cost"] <= 0:
            return {}, f"Saved Task 2 price snapshot contains an invalid price for player {player_id}."
    return data, None


def save_state(state: dict) -> None:
    """Atomically replace the state file after validating its top-level shape."""
    if state.get("schema_version") != STATE_SCHEMA_VERSION:
        raise ValueError("Refusing to save Task 2 state with an unsupported schema version.")
    if not isinstance(state.get("price_snapshot"), dict) or not state["price_snapshot"]:
        raise ValueError("Refusing to save Task 2 state without a non-empty price snapshot.")
    if parse_aware_datetime(state.get("price_snapshot_observed_at")) is None:
        raise ValueError("Refusing to save Task 2 state without a timezone-aware observation timestamp.")
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp = STATE_PATH.with_name(STATE_PATH.name + ".tmp")
    temp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temp.replace(STATE_PATH)


def status(label: str, value: str, reason: str = "") -> dict:
    return {"family": label, "status": value, "reason": reason}


def official_price_snapshot(elements: list[dict]) -> dict[str, dict]:
    snapshot = {}
    for player in elements:
        if not isinstance(player, dict) or player.get("id") is None:
            continue
        price = player.get("now_cost")
        if type(price) is not int or price <= 0:
            continue
        snapshot[str(player["id"])] = {
            "name": player.get("web_name"),
            "code": player.get("code"),
            "team": player.get("team"),
            "now_cost": price,
            "cost_change_event": player.get("cost_change_event"),
            "transfers_in_event": player.get("transfers_in_event"),
            "transfers_out_event": player.get("transfers_out_event"),
            "selected_by_percent": player.get("selected_by_percent"),
        }
    return snapshot


def price_families(
    elements: list[dict], state: dict, observed_at: str
) -> tuple[list[dict], list[dict], dict]:
    snapshot = official_price_snapshot(elements)
    previous = state.get("price_snapshot")
    confirmed = []
    if isinstance(previous, dict):
        for player_id, row in snapshot.items():
            old = previous.get(player_id)
            if isinstance(old, dict) and type(old.get("now_cost")) is int:
                delta = row["now_cost"] - old["now_cost"]
                if delta:
                    confirmed.append({
                        "player_id": player_id,
                        "name": row.get("name"),
                        "old_price_m": old["now_cost"] / 10,
                        "new_price_m": row["now_cost"] / 10,
                        "direction": "RISE" if delta > 0 else "FALL",
                        "change_m": delta / 10,
                    })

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
            "B) Confirmed Price Changes / accuracy",
            "BASELINE CREATED — ACCURACY NOT AVAILABLE",
            "This is the first valid official FPL observation. No historic change or forecast accuracy can be calculated yet.",
        )
    elif confirmed:
        confirmed_status = status(
            "B) Confirmed Price Changes / accuracy",
            "VERIFIED — NOT PUBLISHED",
            f"{len(confirmed)} official FPL price change(s) verified against the previous saved observation. No authenticated publisher or Task 2 branded graphic is connected; forecast accuracy remains unavailable without a timestamped prior forecast.",
        )
    else:
        confirmed_status = status(
            "B) Confirmed Price Changes / accuracy",
            "UNCHANGED — SKIPPED",
            "No now_cost differences against the previous saved official observation.",
        )
    return confirmed, [potential_status, confirmed_status], snapshot


def pick_five_players(elements: list[dict]) -> list[dict]:
    """Rank five available, established players from live FPL fields, one per club."""
    eligible = []
    for player in elements:
        if not isinstance(player, dict) or player.get("status") != "a":
            continue
        if type(player.get("minutes")) is not int or player["minutes"] < 180:
            continue
        if player.get("element_type") not in (1, 2, 3, 4):
            continue
        if type(player.get("now_cost")) is not int or player["now_cost"] <= 0:
            continue
        if player.get("team") is None:
            continue
        try:
            score = (
                float(player.get("form") or 0) * 2
                + float(player.get("points_per_game") or 0)
                + float(player.get("ep_next") or 0) * 1.5
                + float(player.get("total_points") or 0) / 100
            )
        except (TypeError, ValueError):
            continue
        eligible.append((score, player))
    eligible.sort(key=lambda item: item[0], reverse=True)

    selected = []
    used_teams = set()
    for score, player in eligible:
        team = player["team"]
        if team in used_teams:
            continue
        selected.append({
            "id": player["id"],
            "name": player.get("web_name"),
            "team": team,
            "position": player["element_type"],
            "price_m": player["now_cost"] / 10,
            "minutes": player["minutes"],
            "form": player.get("form"),
            "points_per_game": player.get("points_per_game"),
            "ep_next": player.get("ep_next"),
            "selection_score": round(score, 3),
        })
        used_teams.add(team)
        if len(selected) == 5:
            break
    return selected


def normalize_solio(
    payload: Any,
    observed_at: str | None = None,
    expected_gameweeks: set[int] | None = None,
) -> tuple[dict | None, str]:
    """Accept only timestamped, timezone-aware, fresh canonical fixture rows."""
    if not isinstance(payload, dict):
        return None, "Response is not a JSON object."
    version = payload.get("model_version") or payload.get("version")
    timestamp_raw = payload.get("timestamp") or payload.get("updated_at")
    timestamp = parse_aware_datetime(timestamp_raw)
    rows = payload.get("fixtures")
    if not version or timestamp is None or not isinstance(rows, list):
        return None, "Unrecognised schema: expected model_version/version, timezone-aware timestamp/updated_at and fixtures[]."

    now = parse_aware_datetime(observed_at) if observed_at else datetime.now(timezone.utc)
    if now is None:
        return None, "Local observation timestamp is invalid."
    age = now - timestamp
    if age < timedelta(minutes=-5):
        return None, "Solio timestamp is more than five minutes in the future."
    if age > SOLIO_MAX_AGE:
        return None, f"Solio data is stale ({int(age.total_seconds() // 3600)} hours old; maximum is 24 hours)."

    normalized = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        team = row.get("team")
        opponent = row.get("opponent")
        goals = row.get("projected_goals")
        clean_sheet = row.get("clean_sheet_probability")
        gameweek = row.get("gameweek")
        if (
            not isinstance(team, str) or not team.strip()
            or not isinstance(opponent, str) or not opponent.strip()
            or type(goals) not in (int, float) or not 0 <= goals <= 8
            or type(clean_sheet) not in (int, float) or not 0 <= clean_sheet <= 1
            or type(gameweek) is not int or gameweek <= 0
        ):
            continue
        if expected_gameweeks is not None and gameweek not in expected_gameweeks:
            continue
        normalized.append({
            "gameweek": gameweek,
            "team": team.strip(),
            "opponent": opponent.strip(),
            "projected_goals": float(goals),
            "clean_sheet_probability": float(clean_sheet),
            "source": "S",
            "model_version": str(version),
            "timestamp": timestamp.isoformat(),
        })
    if not normalized:
        return None, "No fixture rows matched the required canonical fields, valid ranges and expected Gameweek scope."
    return {"rows": normalized, "version": str(version), "timestamp": timestamp.isoformat()}, ""


def blocked_report(observed_at: str, reason: str) -> dict:
    return {
        "task": "FPLVORTEX TASK 2",
        "observed_at_utc": observed_at,
        "sources": [FPL_BOOTSTRAP, FPL_FIXTURES],
        "families": [
            status("A) Potential Price Changes", "BLOCKED", reason),
            status("B) Confirmed Price Changes / accuracy", "BLOCKED", reason),
            status("C) Five FPL Picks player comparison", "BLOCKED", reason),
            status("D) Projected Goals, Clean Sheets & FDR", "BLOCKED", reason),
        ],
        "details": {},
        "coordination": "COORDINATION NOT CONNECTED / HISTORY NOT DURABLE across tasks / EVENT TRIGGER NOT AVAILABLE",
        "publishing": "NOT CONFIGURED — no authenticated publisher is invoked by Task 2.",
        "next_check": "Repair or restore the saved history, then rerun Task 2.",
        "all_families_reported": True,
    }


def run() -> dict:
    observed_at = utc_now()
    bootstrap, boot_error = fetch_json(FPL_BOOTSTRAP)
    fixtures, fixture_error = fetch_json(FPL_FIXTURES)
    state, state_error = load_state()
    report = {
        "task": "FPLVORTEX TASK 2",
        "observed_at_utc": observed_at,
        "sources": [FPL_BOOTSTRAP, FPL_FIXTURES],
        "families": [],
        "details": {},
        "coordination": "COORDINATION NOT CONNECTED / HISTORY NOT DURABLE across tasks / EVENT TRIGGER NOT AVAILABLE",
        "publishing": "NOT CONFIGURED — no authenticated publisher is invoked by Task 2.",
    }

    if state_error:
        report = blocked_report(observed_at, state_error)
    elif not isinstance(bootstrap, dict) or not isinstance(bootstrap.get("elements"), list) or not bootstrap.get("elements") or not any(
            isinstance(player, dict) and player.get("id") is not None
            and type(player.get("now_cost")) is int and player["now_cost"] > 0
            for player in bootstrap["elements"]
        ):
        reason = boot_error or "Official FPL bootstrap payload is missing a usable player list or returned no valid player prices."
        report = blocked_report(observed_at, reason)
    else:
        elements = bootstrap["elements"]
        events = bootstrap.get("events", [])
        if not isinstance(events, list):
            events = []
        current, next_event = resolve_gameweeks(events)
        confirmed, price_statuses, snapshot = price_families(elements, state, observed_at)
        report["families"].extend(price_statuses)
        report["details"]["confirmed_price_changes"] = confirmed
        report["details"]["live_gameweek"] = current.get("id") if current else None
        report["details"]["next_gameweek"] = next_event.get("id") if next_event else None
        report["details"]["official_fpl_observed_at"] = observed_at
        report["details"]["official_fpl_fixture_count"] = len(fixtures) if isinstance(fixtures, list) else None

        # Prepare the price graphic only; other Task 2 families are unchanged.
        if bootstrap.get("teams") and bootstrap.get("total_players"):
            try:
                post = generate_price_post(bootstrap, state, observed_at, REPORT_PATH.parent)
                report["details"]["price_post"] = post
                price_reason = (
                    "Official FPL next-update targets and likelihood; predictions are not guaranteed."
                    if post["mode"] == "predictions"
                    else "Official FPL gameweek net transfers; no price predictions are available."
                )
                report["families"][0] = status("A) Potential Price Changes",
                    "DRAFT READY — NOT PUBLISHED",
                    price_reason)
                state["price_snapshot_season"] = post["season"]
            except (ValueError, OSError, KeyError, TypeError) as exc:
                report["details"]["price_post_error"] = str(exc)
        # Persist season identity even when official media is missing.
        if bootstrap.get("teams") and bootstrap.get("total_players"):
            from src.rendering.price_watch import season_key
            try:
                state["price_snapshot_season"] = season_key(bootstrap)
            except (ValueError, KeyError, TypeError):
                state.pop("price_snapshot_season", None)

        picks = pick_five_players(elements)
        if len(picks) == 5:
            report["details"]["five_fpl_picks"] = picks
            report["families"].append(status(
                "C) Five FPL Picks player comparison",
                "READY FOR GRAPHIC — NOT PUBLISHED",
                "Five live official-FPL candidates selected from available players with at least 180 season minutes, ranked by current form, points per game, ep_next and total points; at most one candidate per club. This is a shortlist, not a personalised squad recommendation. Branded comparison renderer and publisher are not connected.",
            ))
        else:
            report["families"].append(status(
                "C) Five FPL Picks player comparison",
                "NO VERIFIED DATA",
                f"Only {len(picks)} eligible distinct-club candidates passed the availability, minutes and position gates; five are required.",
            ))

        if fixture_error or not isinstance(fixtures, list) or not fixtures:
            report["families"].append(status(
                "D) Projected Goals, Clean Sheets & FDR",
                "BLOCKED",
                fixture_error or "Official FPL fixtures response is not a non-empty list.",
            ))
        else:
            from src.projected_goals import resolve_projection_rows
            if not bootstrap.get("teams") or not next_event:
                report["families"].append(status(
                    "D) Projected Goals, Clean Sheets & FDR", "BLOCKED",
                    "Official team identities or upcoming Gameweek missing.",
                ))
            else:
                try:
                    analysis = {"bootstrap": bootstrap, "fixtures": fixtures,
                                "next_gameweek": next_event["id"]}
                    gw, rows, stamp, source = resolve_projection_rows(
                        analysis, datetime.now(timezone.utc))
                    report["details"]["market_projections"] = {
                        "gameweek": gw, "rows": rows, "timestamp": stamp.isoformat(),
                        "source": source}
                    report["families"].append(status(
                        "D) Projected Goals, Clean Sheets & FDR", "DATA VERIFIED — NOT PUBLISHED",
                        f"{source}: complete validated projection rows; Solio is fallback only.",
                    ))
                except (ValueError, RuntimeError, requests.RequestException, KeyError, OSError, TypeError, StopIteration):
                    report["families"].append(status(
                        "D) Projected Goals, Clean Sheets & FDR", "NO VERIFIED DATA",
                        "No complete fresh projection inputs available; no values invented.",
                    ))

        # Save a new baseline only after a valid bootstrap and intact prior history.
        state["price_snapshot"] = snapshot
        state["price_snapshot_observed_at"] = observed_at
        state["schema_version"] = STATE_SCHEMA_VERSION
        save_state(state)

    report["next_check"] = report.get(
        "next_check",
        "Next scheduled daily catch-up check; no event-driven monitoring or exact price-change timing is available.",
    )
    report["all_families_reported"] = len(report["families"]) == 4
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for family in report["families"]:
        print(f'{family["family"]}: {family["status"]} — {family["reason"]}')
    print(f"REPORT: {REPORT_PATH}")
    return report


def generate_price_post(bootstrap, state, observed_at, output_dir, *, media=None, test_label=False):
    """Generate the price-only draft, with no X client or publication path."""
    from src.rendering.price_watch import caption, price_report, render_price_watch

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    graphic = output_dir / "price_watch.png"
    text_path = output_dir / "price_watch.txt"
    for path in (graphic, text_path):
        path.unlink(missing_ok=True)
    report = price_report(bootstrap, state, observed_at)
    options = {"test_label": test_label}
    if media is not None:
        options["media"] = media
    render_price_watch(report, graphic, **options)
    text = caption(report)
    text_path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return {"season": report["season"], "mode": report["mode"], "graphic": str(graphic),
            "caption": str(text_path), "confirmed": report["confirmed"],
            "confirmed_comparable": report["confirmed_comparable"]}


def price_dry_run():
    bootstrap, error = fetch_json(FPL_BOOTSTRAP)
    state, state_error = load_state()
    if state_error or error or not isinstance(bootstrap, dict):
        raise SystemExit(state_error or error or "Missing official FPL data")
    return generate_price_post(bootstrap, state, utc_now(), REPORT_PATH.parent)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--price-dry-run", action="store_true",
                        help="Generate only price draft; never publish or save history")
    args = parser.parse_args()
    if args.price_dry_run:
        price_dry_run()
    else:
        run()
