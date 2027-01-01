"""Read-only Buffer connection/queue check; never create, edit or delete posts."""
import json
import os
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError
from urllib.request import Request, urlopen

WINDOWS = {"15m", "24h", "30d"}
LIMIT_CODE = "RATE_LIMIT_EXCEEDED"


def retry_seconds(value):
    """Parse a trusted HTTP header without echoing its raw contents."""
    if not value:
        return None
    if str(value).isdigit():
        return int(value)
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            return None
        return max(0, int((dt - datetime.now(timezone.utc)).total_seconds()) + 1)
    except (ValueError, TypeError, OverflowError):
        return None


def rate_diagnostic(exc):
    """Only log allowlisted window and numeric wait, never credentials/body."""
    wait = retry_seconds(exc.headers.get("Retry-After") if exc.headers else None)
    window = None
    try:
        data = json.loads(exc.read(65536))
        for error in data.get("errors", []):
            ext = error.get("extensions") or {}
            if ext.get("code") == LIMIT_CODE and ext.get("window") in WINDOWS:
                window = ext["window"]
                break
    except (ValueError, TypeError, AttributeError, OSError):
        pass
    if window is None and exc.headers:
        for raw in exc.headers.get_all("RateLimit", []):
            for match in re.finditer(r'"(15m|24h|30d)"\s*;\s*r=0\s*;\s*t=(\d+)',raw):
                window = match[1]
                if wait is None:
                    wait = int(match[2])
                break
            if window is not None:
                break
    return {"status":"rate_limited","http_status":429,"window":window,
            "retry_after_seconds":wait,"retried":False,"write_attempted":False}


def graphql(query, token, *, stage):
    if not query.lstrip().startswith("query"):
        raise ValueError("Health check may issue only GraphQL queries")
    request = Request("https://api.buffer.com", data=json.dumps({"query": query}).encode(),
                      headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=25) as response:
            result = json.load(response)
    except HTTPError as exc:
        if exc.code == 429:
            print("Buffer rate-limit diagnostic: "+json.dumps({"stage":stage,**rate_diagnostic(exc)},sort_keys=True),flush=True)
            raise SystemExit("Buffer HTTP 429; stop until reset; no retry or write") from None
        raise SystemExit(f"Buffer check failed at {stage}: HTTP {exc.code}") from None
    if result.get("errors") or "data" not in result:
        raise SystemExit(f"Buffer returned GraphQL errors at {stage}; check permissions")
    return result["data"]


def health():
    token = os.environ.get("BUFFER_X_API_KEY")
    if not token:
        raise SystemExit("BUFFER_X_API_KEY not configured")
    orgs = graphql("query { account { organizations { id limits { scheduledPosts } } } }", token, stage="account")["account"]["organizations"]
    if not orgs:
        raise SystemExit("No Buffer organizations available")
    # One batched channel discovery, not one request per organization.
    fields = []
    for i,org in enumerate(orgs):
        fields.append("o"+str(i)+":channels(input:{organizationId:"+json.dumps(org["id"])+"}){id name service isDisconnected isLocked isQueuePaused}")
    result = graphql("query { "+" ".join(fields)+" }",token,stage="channel_discovery")
    matches=[]
    for i,org in enumerate(orgs):
        matches.extend((org,c) for c in result["o"+str(i)] if c["service"]=="twitter" and c["name"].lstrip("@").casefold()=="fplvortexm")
    if len(matches)!=1:
        raise SystemExit("Expected exactly one connected X channel @FPLVortexM; no mutation attempted")
    org,channel=matches[0]
    if channel["isDisconnected"] or channel["isLocked"] or channel["isQueuePaused"]:
        raise SystemExit("Target X channel disconnected, locked, or paused")
    q="query { posts(first:20,input:{organizationId:"+json.dumps(org["id"])+",filter:{status:[scheduled],channelIds:["+json.dumps(channel["id"])+"]}}){edges{node{id}} pageInfo{hasNextPage}}}"
    queue=graphql(q,token,stage="queue_count")["posts"]
    count=len(queue["edges"]);limit=min(10,org["limits"]["scheduledPosts"])
    print(f"Verified @FPLVortexM: {count}{'+' if queue['pageInfo']['hasNextPage'] else ''} scheduled posts; cap {limit}.")
    if queue["pageInfo"]["hasNextPage"] or count>=limit:
        raise SystemExit("Queue full; no mutation attempted")
    print("Read-only health check passed. No post was created.")


if __name__=="__main__":
    health()
