#!/usr/bin/env python3
"""Official FPL bootstrap and fixture fetch helpers (no scheduling or publication)."""
from __future__ import annotations

import json
import urllib.request
from typing import Any

FPL_BOOTSTRAP_URL = "https://fantasy.premierleague.com/api/bootstrap-static/"
FPL_FIXTURES_URL = "https://fantasy.premierleague.com/api/fixtures/"
FPL_HEADERS = {
    "Accept": "application/json",
    "User-Agent": (
        "FPLVortexBot/2.0 "
        "(+https://github.com/mukundacity-glitch/football-news-bot)"
    ),
}


def fetch_fpl_bootstrap(timeout: int = 20) -> dict[str, Any]:
    request = urllib.request.Request(FPL_BOOTSTRAP_URL, headers=FPL_HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
        raise ValueError("official FPL payload is missing events")
    return payload


def fetch_fpl_fixtures(timeout: int = 20) -> list[dict[str, Any]]:
    request = urllib.request.Request(FPL_FIXTURES_URL, headers=FPL_HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, list):
        raise ValueError("official FPL payload is missing fixtures")
    return payload


