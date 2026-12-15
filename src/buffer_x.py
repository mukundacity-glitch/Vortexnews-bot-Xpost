"""Official Buffer transport, pinned to the one approved X channel."""
from __future__ import annotations

import asyncio
import base64
import re
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

import requests
from PIL import Image

from src.x_delivery import PostReceipt
from src import account_safety

API = "https://api.buffer.com"
UPLOAD = "https://uploads.buffer.com/uploads"
ORGANIZATION = "6b10c7324e7d59d54ca59304"
CHANNEL = "6b1777ab5ead0a865d5189de"
HANDLE = "fplvortexm"
NOT_BEFORE = datetime(2026, 12, 8, 2, 34, tzinfo=timezone.utc)
MAX_IMAGE = 5_000_000
POST_FIELDS = "id channelId channelService status externalLink"
CHANNEL_QUERY = """query Channel($input: ChannelsInput!) {
 channels(input: $input) { id service name isDisconnected isLocked }
}"""
CREATE = """mutation Send($input: CreatePostInput!) {
 createPost(input: $input) { __typename ... on PostActionSuccess { post { %s } } }
}""" % POST_FIELDS
LOOKUP = """query Receipt($input: PostInput!) { post(input: $input) { %s } }""" % POST_FIELDS


class BufferError(RuntimeError):
    """A sanitized failure without token, post body, or provider response body."""


class BufferRejected(BufferError):
    """Buffer explicitly rejected creation without creating an accepted post."""


class BufferDeferred(BufferRejected):
    """Local policy prevented any request. Leave the obligation queued."""


def _card(path):
    raw = Path(path).read_bytes()
    if len(raw) <= MAX_IMAGE:
        return "card.png", raw
    with Image.open(path) as image:
        image = image.convert("RGB")
        for limits in ((3840, 2160), (2560, 1440), (1920, 1080), (1280, 720)):
            image.thumbnail(limits, Image.Resampling.LANCZOS)
            out = BytesIO()
            image.save(out, "JPEG", quality=92, optimize=True, subsampling=0)
            if out.tell() <= MAX_IMAGE:
                return "card.jpg", out.getvalue()
    raise BufferError("Card exceeds the X attachment size limit")


def _encoded(value):
    return base64.b64encode(value.encode("utf-8")).decode("ascii")


def receipt(post):
    if post.get("channelId") != CHANNEL or post.get("channelService") != "twitter":
        raise BufferError("Buffer returned a post from the wrong channel")
    state = post.get("status")
    if state == "error":
        raise BufferError("Buffer reports that X rejected the queued post; inspect the Buffer post")
    if state != "sent":
        return None
    # A Buffer ID is never an X receipt. Prefer a numeric status ID tied to the approved handle.
    try:
        permalink = urlsplit(post.get("externalLink") or "")
        match = re.fullmatch(r"/(?:fplvortexm/status|i/web/status)/([1-9][0-9]*)/?",
                             permalink.path, re.IGNORECASE)
        if (permalink.scheme == "https" and permalink.netloc in {"x.com", "twitter.com",
                "www.x.com", "www.twitter.com"} and match):
            return PostReceipt(match.group(1))
    except (ValueError, TypeError):
        pass
    return None


class BufferX:
    def __init__(self, token, session=None):
        if not token or not token.strip():
            raise BufferError("Missing GitHub Actions secret BUFFER_X_API_KEY")
        self.session = session if session is not None else requests.Session()
        self.headers = {"Authorization": "Bearer " + token.strip()}

    def _request(self, url, label, *, headers=None, **kwargs):
        try:
            r = self.session.post(url, headers={**self.headers, **(headers or {})},
                                  timeout=(8, 35), allow_redirects=False, **kwargs)
        except requests.RequestException:
            raise BufferError(f"Buffer {label} request did not return a response") from None
        if not 200 <= r.status_code < 300:
            if account_safety.enabled() and r.status_code in {401,403,429}:
                account_safety.note_failure(r.status_code, getattr(r,"headers",{}).get("Retry-After"))
            if label == "publish" and r.status_code in {400, 401, 403, 404, 422, 429}:
                raise BufferRejected(f"Buffer refused the publishing request (HTTP {r.status_code})")
            raise BufferError(f"Buffer {label} failed (HTTP {r.status_code})")
        try:
            payload = r.json()
        except ValueError:
            raise BufferError(f"Buffer {label} returned an unreadable result") from None
        if not isinstance(payload, dict):
            raise BufferError(f"Buffer {label} returned an invalid result")
        return payload

    async def _gql(self, query, inputs, label):
        payload = await asyncio.to_thread(self._request, API, label,
                                          json={"query": query, "variables": {"input": inputs}})
        if payload.get("errors") or not isinstance(payload.get("data"), dict):
            raise BufferError(f"Buffer {label} did not return operation data")
        return payload["data"]

    async def verify_account(self):
        data = await self._gql(CHANNEL_QUERY, {"organizationId": ORGANIZATION}, "channel check")
        rows = data.get("channels")
        if not isinstance(rows, list) or not any(
            isinstance(ch, dict) and ch.get("id") == CHANNEL and ch.get("service") == "twitter"
            and str(ch.get("name") or "").lstrip("@").casefold() == HANDLE
            and ch.get("isDisconnected") is False and ch.get("isLocked") is False
            for ch in rows
        ):
            raise BufferError("The approved @FPLVORTEXM channel is not available in this Buffer workspace")

    async def upload_media(self, path, *, media_type=None):
        name, data = await asyncio.to_thread(_card, path)
        asset = await asyncio.to_thread(self._request, UPLOAD, "image upload", data=data, headers={
            "Tus-Resumable": "1.0.0",
            "Content-Type": "application/offset+octet-stream",
            "Upload-Length": str(len(data)),
            "Upload-Metadata": f"filename {_encoded(name)},organizationId {_encoded(ORGANIZATION)}",
        })
        aid = asset.get("id")
        if asset.get("status") != "ready" or asset.get("type") != "image" or not isinstance(aid, str) or not aid:
            raise BufferError("Buffer did not return a ready card asset")
        return aid

    async def submit(self, text, media_id, *, expires_at=None):
        ids = [media_id] if isinstance(media_id, str) else list(media_id)
        if not 1 <= len(ids) <= 4 or len(set(ids)) != len(ids):
            raise BufferRejected("X requires one to four distinct images")
        policy=account_safety.enabled()
        if policy:
            try:
                account_safety.reserve(text)
            except account_safety.Deferred as exc:
                raise BufferDeferred(str(exc)) from None
        if policy:
            from src.routine_policy import window
            now=account_safety.clock()
            if not window(now) or (expires_at is not None and now>expires_at):
                account_safety.outcome("rejected")
                raise BufferDeferred("window_or_source_expired_after_checkpoint")
        try:
            post=await self._submit_request(text,ids)
        except BufferRejected:
            if policy:
                account_safety.outcome("rejected")
                account_safety.note_failure()
            raise
        except Exception:
            if policy:
                account_safety.outcome("uncertain")
            raise
        if policy:
            account_safety.outcome("accepted",post)
        return post

    async def _submit_request(self,text,ids):
        data = await self._gql(CREATE, {"channelId": CHANNEL, "text": text,
                                "schedulingType": "automatic", "mode": "shareNow",
                                "assets": [{"image": {"id": value}} for value in ids]}, "publish")
        result = data.get("createPost")
        if not isinstance(result, dict):
            raise BufferError("Buffer gave no publishing receipt; do not retry")
        if result.get("__typename") != "PostActionSuccess" and result.get("__typename"):
            typename = result["__typename"]
            if isinstance(typename, str) and typename.endswith("Error"):
                raise BufferRejected("Buffer refused the post; inspect channel access and publishing limits")
        post = result.get("post")
        if not isinstance(post, dict) or not isinstance(post.get("id"), str) or not post["id"]:
            raise BufferError("Buffer gave no post ID; do not retry")
        return post

    async def fetch(self, buffer_id):
        data = await self._gql(LOOKUP, {"id": buffer_id}, "receipt check")
        post = data.get("post")
        if not isinstance(post, dict) or post.get("id") != buffer_id:
            raise BufferError("Buffer returned no matching post to verify")
        return post
