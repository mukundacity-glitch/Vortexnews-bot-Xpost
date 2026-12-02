"""Official X v2 transport. Not connected to live workflows until reviewed.

The caller must durably reserve each publication before calling publish_image,
serialize all publishers, and reconcile ambiguous delivery without blind retries.
Never log raw responses or credentials.
"""
import base64
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests


class XAPIError(RuntimeError):
    pass


class DeliveryUncertain(XAPIError):
    pass


@dataclass(frozen=True)
class Tokens:
    access: str
    refresh: str
    scopes: frozenset


class OfficialX:
    def __init__(self, access, *, session=None):
        if not access:
            raise ValueError("Missing X user access token")
        self.access = access
        self.session = session or requests.Session()

    def _request(self, method, path, *, payload=None, publication=False):
        try:
            response = self.session.request(
                method, "https://api.x.com/2/" + path,
                headers={"Authorization": "Bearer " + self.access},
                json=payload, timeout=(5, 25), allow_redirects=False,
            )
        except requests.RequestException:
            error = DeliveryUncertain if publication else XAPIError
            raise error("X transport failed; do not blindly retry") from None
        if not 200 <= response.status_code < 300:
            error = DeliveryUncertain if publication and response.status_code >= 500 else XAPIError
            raise error(f"X {path} returned HTTP {response.status_code}")
        try:
            result = response.json()
        except ValueError:
            error = DeliveryUncertain if publication else XAPIError
            raise error("X returned an unreadable response") from None
        if not isinstance(result, dict):
            raise (DeliveryUncertain if publication else XAPIError)("Unexpected X response")
        return result

    def verify_account(self, expected="FPLVORTEXM"):
        data = self._request("GET", "users/me").get("data") or {}
        if str(data.get("username", "")).casefold() != expected.casefold():
            raise XAPIError("Unexpected X account")
        return str(data.get("id", ""))

    def upload_image(self, path):
        path = Path(path)
        if not path.is_file() or not 0 < path.stat().st_size <= 5_000_000:
            raise XAPIError("Missing image or image exceeds 5 MB")
        from PIL import Image
        with Image.open(path) as im:
            if im.format not in {"PNG", "JPEG", "WEBP"}:
                raise XAPIError("Unsupported static image format")
            im.verify()
        result = self._request("POST", "media/upload", payload={
            "media": base64.b64encode(path.read_bytes()).decode("ascii"),
            "media_category": "tweet_image",
        })
        media_id = str((result.get("data") or {}).get("id", ""))
        if not media_id.isdigit() or int(media_id) <= 0 or result.get("errors"):
            raise XAPIError("No confirmed media ID")
        processing = (result.get("data") or {}).get("processing_info") or {}
        if processing and processing.get("state") != "succeeded":
            raise XAPIError("Media not ready")
        return media_id

    def publish_image(self, text, path, *, reserve: Callable[[], None],
                      confirm: Callable[[str], None]):
        """Caller owns durable deduplication; no retries and no text-only fallback."""
        if not isinstance(text, str) or not text.strip():
            raise XAPIError("Missing caption")
        self.verify_account()
        media_id = self.upload_image(path)
        reserve()
        result = self._request("POST", "tweets", payload={
            "text": text, "media": {"media_ids": [media_id]},
        }, publication=True)
        tweet_id = str((result.get("data") or {}).get("id", ""))
        if not tweet_id.isdigit() or int(tweet_id) <= 0:
            raise DeliveryUncertain("No confirmed post ID; reconcile before retry")
        confirm(tweet_id)
        return tweet_id


def refresh_tokens(client_id, client_secret, refresh, *,
                   persist: Callable[[Tokens], None], session=None):
    """Refresh once and persist rotated credentials before any publishing.

    Caller must preflight secure storage, serialize refresh operations, and
    prevent stale refresh-token reuse by queued or retried jobs.
    """
    if not all((client_id, client_secret, refresh)):
        raise XAPIError("Missing OAuth configuration")
    client = session or requests.Session()
    try:
        response = client.post("https://api.x.com/2/oauth2/token",
            auth=(client_id, client_secret),
            data={"grant_type": "refresh_token", "refresh_token": refresh},
            timeout=(5, 25), allow_redirects=False)
    except requests.RequestException:
        raise XAPIError("Refresh outcome uncertain; do not retry blindly") from None
    if response.status_code != 200:
        raise XAPIError(f"X token refresh returned HTTP {response.status_code}")
    try:
        result = response.json()
        access = result["access_token"]
        rotated = result["refresh_token"]
        scopes = frozenset(result.get("scope", "").split())
        if not access or not rotated:
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError):
        raise XAPIError("Refresh response incomplete; manual recovery may be needed") from None
    tokens = Tokens(access, rotated, scopes)
    persist(tokens)
    if not {"tweet.read", "tweet.write", "users.read", "offline.access"}.issubset(scopes):
        raise XAPIError("Refreshed credentials do not confirm required posting scopes")
    return tokens
