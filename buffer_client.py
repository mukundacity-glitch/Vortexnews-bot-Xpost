"""Small Buffer client: bounded read coverage, exact scheduling, no retries."""
import base64
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from buffer_health import rate_diagnostic


class BufferError(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


class BufferClient:
    def __init__(self, token):
        if not token:
            raise BufferError("BUFFER_X_API_KEY is not configured")
        self.token = token

    def request(self, url, body, headers=None):
        req = Request(url, data=body, headers={
            "Authorization": "Bearer " + self.token,
            "Content-Type": "application/json", **(headers or {})})
        try:
            # Never forward the token to a redirect destination or retry writes.
            with build_opener(NoRedirect()).open(req, timeout=30) as response:
                raw = response.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise BufferError("Buffer response too large; stop and reconcile")
                return json.loads(raw)
        except HTTPError as exc:
            code = exc.code
            diagnostic = rate_diagnostic(exc) if code == 429 else None
            if diagnostic:
                diagnostic.pop("write_attempted", None)
            exc.close()
            if diagnostic:
                raise BufferError("Buffer rate limited; no retry: " + json.dumps(diagnostic)) from None
            raise BufferError(f"Buffer HTTP {code}; no retry; check permissions or reconcile") from None
        except (URLError, TimeoutError, OSError, json.JSONDecodeError):
            raise BufferError("Buffer response unavailable; no retry; reconcile before another write") from None

    def graphql(self, query):
        result = self.request("https://api.buffer.com", json.dumps({"query": query}).encode())
        if not isinstance(result, dict) or result.get("errors") or not isinstance(result.get("data"), dict):
            raise BufferError("Buffer GraphQL response invalid; no retry; reconcile before another write")
        return result["data"]

    def target(self):
        orgs = self.graphql("query { account { organizations { id limits { scheduledPosts } } } }")["account"]["organizations"]
        if not orgs:
            raise BufferError("No Buffer organizations available")
        query = "query { " + " ".join(
            f"o{i}:channels(input:{{organizationId:{json.dumps(org['id'])}}})"
            "{id name service isDisconnected isLocked isQueuePaused}"
            for i, org in enumerate(orgs)) + " }"
        result = self.graphql(query)
        matches = [(org, c) for i, org in enumerate(orgs) for c in result[f"o{i}"]
                   if c["service"] == "twitter" and c["name"].lstrip("@").casefold() == "fplvortexm"]
        if len(matches) != 1:
            raise BufferError("Expected exactly one X channel @FPLVortexM")
        org, channel = matches[0]
        if any(channel[k] is not False for k in ("isDisconnected", "isLocked", "isQueuePaused")):
            raise BufferError("X channel disconnected, locked or paused")
        limit = org["limits"]["scheduledPosts"]
        if type(limit) is not int or limit < 1:
            raise BufferError("Invalid Buffer channel capacity")
        return org, channel, min(10, limit)

    def posts(self, org_id, channel_id, statuses):
        """Read complete retained history; never claim partial data is complete."""
        if not set(statuses) <= {"sent", "scheduled", "sending", "error"}:
            raise ValueError("Unsupported post status")
        rows, cursors, cursor = [], set(), None
        for _ in range(20):
            after = ",after:" + json.dumps(cursor) if cursor else ""
            query = ("query { posts(first:100" + after + ",input:{organizationId:"
                     + json.dumps(org_id) + ",filter:{status:[" + ",".join(statuses)
                     + "],channelIds:[" + json.dumps(channel_id) + "]},"
                     "sort:[{field:createdAt,direction:desc}]}){edges{node{"
                     "id text dueAt sentAt channelId status assets{id}}}"
                     "pageInfo{hasNextPage endCursor}}}")
            page = self.graphql(query)["posts"]
            rows.extend(edge["node"] for edge in page["edges"])
            if not page["pageInfo"]["hasNextPage"]:
                if len({r["id"] for r in rows}) != len(rows):
                    raise BufferError("Buffer pagination changed; repeat a read-only review")
                return rows
            cursor = page["pageInfo"].get("endCursor")
            if not cursor or cursor in cursors:
                raise BufferError("Buffer pagination incomplete")
            cursors.add(cursor)
        raise BufferError("Buffer history exceeds bounded coverage; no post scheduled")

    def upload(self, org_id, image):
        encode = lambda s: base64.b64encode(s.encode()).decode()
        asset = self.request("https://uploads.buffer.com/uploads", image, {
            "Tus-Resumable": "1.0.0", "Content-Type": "application/offset+octet-stream",
            "Upload-Length": str(len(image)),
            "Upload-Metadata": "filename " + encode("fpl-vortex.png")
                               + ",organizationId " + encode(org_id)})
        if (asset.get("status"), asset.get("type"), asset.get("mimeType")) != ("ready", "image", "image/png") or not asset.get("id"):
            raise BufferError("Buffer image not ready; stop before creating a post")
        return asset["id"]

    def create(self, channel_id, caption, due_at, asset_id):
        query = ("mutation { createPost(input:{channelId:" + json.dumps(channel_id)
                 + ",text:" + json.dumps(caption) + ",dueAt:" + json.dumps(due_at)
                 + ",schedulingType:automatic,mode:customScheduled,assets:[{image:{id:"
                 + json.dumps(asset_id) + "}}]}){__typename ... on PostActionSuccess {"
                 "post{id text dueAt channelId status assets{id}}} ... on MutationError {__typename}}}")
        result = self.graphql(query)["createPost"]
        if result.get("__typename") != "PostActionSuccess" or not result.get("post"):
            raise BufferError("Buffer rejected scheduling; no retry; inspect the reserved attempt")
        return result["post"]


def inspect():
    """Exercise the publisher's actual read schema without a post or upload."""
    client = BufferClient(os.environ.get("BUFFER_X_API_KEY"))
    org, channel, cap = client.target()
    pending = client.posts(org["id"], channel["id"], ["scheduled", "sending", "error"])
    sent = client.posts(org["id"], channel["id"], ["sent"])
    print(f"Verified publisher read contract for @FPLVortexM: {len(pending)} pending/error records, "
          f"{len(sent)} retained sent records; queue cap {cap}. No upload or post attempted.")


if __name__ == "__main__":
    try:
        inspect()
    except (ValueError, KeyError, OSError) as exc:
        raise SystemExit(str(exc)) from None
