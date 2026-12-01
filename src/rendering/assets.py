"""Identity-safe image and crest resolution for the broadcast renderer."""
from __future__ import annotations

import hashlib
import io
import re
import unicodedata
from pathlib import Path
from typing import Any, Mapping, Optional

import requests
from PIL import Image, ImageDraw

from src.constants import CLUB_ALIASES, CLUB_COLORS
from src.fpl_feed import fetch_fpl_data, find_player_in_fpl

CACHE = Path(".cache/render_assets")


def _norm(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text)).strip()


def _safe_name(prefix: str, key: object, suffix: str = ".png") -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(str(key).encode("utf-8")).hexdigest()[:20]
    return CACHE / f"{prefix}_{digest}{suffix}"


def _download_image(url: str, cache_path: Path) -> Optional[Image.Image]:
    try:
        if cache_path.exists() and cache_path.stat().st_size > 1000:
            return Image.open(cache_path).convert("RGBA")
        response = requests.get(
            url,
            headers={"User-Agent": "FPLVortexRenderer/1.0"},
            timeout=15,
        )
        response.raise_for_status()
        image = Image.open(io.BytesIO(response.content)).convert("RGBA")
        if image.width < 100 or image.height < 100:
            return None
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(cache_path, "PNG")
        return image
    except Exception:
        return None


def _fpl_data(value: Optional[dict]) -> Optional[dict]:
    if isinstance(value, dict) and value.get("teams") and value.get("elements"):
        return value
    try:
        return fetch_fpl_data()
    except Exception:
        return None


def _club_terms(club_name: str) -> set[str]:
    """Normalise FPL club aliases for legacy identity checks; no network access."""
    wanted = _norm(club_name)
    if not wanted:
        return set()
    canonical = CLUB_ALIASES.get(wanted)
    terms = {wanted}
    if canonical:
        terms.add(_norm(str(canonical).replace("_", " ")))
        terms.update(
            _norm(alias)
            for alias, target in CLUB_ALIASES.items()
            if target == canonical
        )
    return {term for term in terms if len(term) >= 4}


def _mentions_club(text: object, club_name: str) -> bool:
    """Check text against FPL's canonical club aliases without external lookup."""
    context = _norm(text)
    return bool(context) and any(term in context for term in _club_terms(club_name))


def _wikipedia_image(
    subject: str,
    expected_club: str = "",
) -> Optional[Image.Image]:
    """Disabled compatibility stub: player portraits must come from FPL only."""
    return None


def resolve_player_metadata(subject: str, *, fpl_data: Optional[dict] = None) -> dict[str, Any]:
    data = _fpl_data(fpl_data)
    if not data:
        return {}
    player = find_player_in_fpl(subject, data)
    if not player:
        return {}
    result: dict[str, Any] = {}
    element_types = {row.get("id"): row for row in data.get("element_types", [])}
    role = element_types.get(player.get("element_type")) or {}
    result["position"] = role.get("singular_name") or role.get("singular_name_short")
    birth = str(player.get("birth_date") or "").strip()
    if birth:
        try:
            from datetime import date
            born = date.fromisoformat(birth[:10])
            today = date.today()
            result["age"] = today.year - born.year - (
                (today.month, today.day) < (born.month, born.day)
            )
        except Exception:
            pass
    teams = {team.get("id"): team for team in data.get("teams", [])}
    team = teams.get(player.get("team")) or {}
    result["club_name"] = team.get("name")
    return {key: value for key, value in result.items() if value not in (None, "")}


def _fpl_player_image(
    subject: str,
    data: Optional[dict],
) -> Optional[Image.Image]:
    if not data:
        return None
    player = find_player_in_fpl(subject, data)
    if not player or not player.get("code"):
        return None
    try:
        code = int(player["code"])
    except (TypeError, ValueError):
        return None
    if code <= 0:
        return None
    cache = _safe_name("fpl_player", code)
    # Current official CDN paths first; retain the older official path only
    # as a fallback for players whose images have not migrated.
    for path in (
        f"premierleague25/photos/players/250x250/{code}.png",
        f"premierleague25/photos/players/110x140/{code}.png",
        f"premierleague/photos/players/250x250/p{code}.png",
    ):
        image = _download_image(f"https://resources.premierleague.com/{path}", cache)
        if image is not None:
            return image
    return None


def resolve_player_image(
    subject: str,
    facts: Mapping[str, Any],
    *,
    fpl_data: Optional[dict] = None,
) -> tuple[Optional[Image.Image], str]:
    """Resolve player-card images from official FPL assets only.

    The real FPL player portrait is preferred. If it is unavailable, the
    verified current-team FPL shirt is used; no third-party player image is
    substituted. Native image proportions are preserved by the renderer.
    """
    data = _fpl_data(fpl_data)

    # Only use official FPL/Premier League assets. Prefer the real player
    # portrait; if it is missing, use the verified FPL club shirt rather than
    # an unrelated third-party photograph.
    image = _fpl_player_image(subject, data)
    if image:
        return image, "FPL API"

    shirt = resolve_team_shirt(subject, facts, fpl_data=data)
    if shirt:
        return shirt, "FPL team kit"
    return None, ""

def identity_safe_portrait(image: Image.Image, source: str) -> Image.Image:
    """Preserve the verified source image without cropping or reshaping it."""
    return image.convert("RGBA")


def _team_from_fpl(club_name: str, data: Optional[dict]) -> Optional[dict]:
    if not data:
        return None
    wanted = _norm(club_name)
    canonical = CLUB_ALIASES.get(wanted)
    for team in data.get("teams", []):
        values = {
            _norm(team.get("name")),
            _norm(team.get("short_name")),
        }
        team_canonical = CLUB_ALIASES.get(_norm(team.get("name")))
        if wanted in values or (canonical and team_canonical == canonical):
            return team
    return None


def resolve_club_logo(
    club_name: str,
    *,
    provider_id: object = None,
    fpl_data: Optional[dict] = None,
) -> Optional[Image.Image]:
    data = _fpl_data(fpl_data)
    team = _team_from_fpl(club_name, data)
    if team:
        badge_id = team.get("code") or team.get("id")
        if badge_id:
            image = _download_image(
                f"https://resources.premierleague.com/premierleague/badges/100/t{badge_id}.png",
                _safe_name("fpl_badge", badge_id),
            )
            if image:
                return image


    # No third-party badge fallback: use an FPL badge or leave the slot empty.
    return None


def _verified_shirt_club(
    subject: str,
    facts: Mapping[str, Any],
    data: Optional[dict],
) -> tuple[str, object]:
    """Return a truth-anchored club name and optional structured provider ID."""
    if data:
        player = find_player_in_fpl(subject, data)
        teams = {team.get("id"): team for team in data.get("teams", [])}
        team = teams.get((player or {}).get("team")) or {}
        if team.get("name"):
            return str(team["name"]), team.get("code") or team.get("id")

    # A current/owning club is safer than a destination for an incomplete
    # transfer. Destination remains the last resort for completed/new signings.
    for name_key, id_key in (
        ("club_name", "provider_club_id"),
        ("club_from_name", "provider_from_club_id"),
        ("club_to_name", "provider_to_club_id"),
    ):
        value = str(facts.get(name_key) or "").strip()
        if value:
            return value, facts.get(id_key)
    return "", None


def _club_palette(club_name: str) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    key = CLUB_ALIASES.get(_norm(club_name), club_name)
    primary = CLUB_COLORS.get(key, (31, 93, 173))
    luminance = (
        (0.2126 * primary[0])
        + (0.7152 * primary[1])
        + (0.0722 * primary[2])
    )
    secondary = (16, 18, 28) if luminance > 165 else (246, 248, 252)
    return primary, secondary


def _paste_badge(
    base: Image.Image,
    badge: Image.Image,
    box: tuple[int, int, int, int],
) -> None:
    x1, y1, x2, y2 = box
    asset = badge.convert("RGBA")
    scale = min(
        (x2 - x1) / max(1, asset.width),
        (y2 - y1) / max(1, asset.height),
    )
    asset = asset.resize(
        (
            max(1, round(asset.width * scale)),
            max(1, round(asset.height * scale)),
        ),
        Image.Resampling.LANCZOS,
    )
    x = x1 + (x2 - x1 - asset.width) // 2
    y = y1 + (y2 - y1 - asset.height) // 2
    base.paste(asset, (x, y), asset)


def resolve_team_shirt(
    subject: str,
    facts: Mapping[str, Any],
    *,
    fpl_data: Optional[dict] = None,
) -> Optional[Image.Image]:
    """Fetch the official FPL kit for the resolved player's current team.

    Bootstrap data supplies the current team code and selects the goalkeeper
    variation where required. If FPL has no usable asset, no generic drawn kit
    is substituted.
    """
    data = _fpl_data(fpl_data)
    if not data:
        return None
    player = find_player_in_fpl(subject, data)
    if not player:
        return None
    teams = {team.get("id"): team for team in data.get("teams", [])}
    team = teams.get(player.get("team")) or {}
    team_code = team.get("code")
    if not str(team_code or "").isdigit():
        return None
    goalkeeper_suffix = "_1" if player.get("element_type") == 1 else ""
    kit_key = f"{team_code}{goalkeeper_suffix}"
    return _download_image(
        "https://fantasy.premierleague.com/dist/img/shirts/standard/"
        f"shirt_{kit_key}-220.png",
        _safe_name("fpl_team_kit", kit_key),
    )
