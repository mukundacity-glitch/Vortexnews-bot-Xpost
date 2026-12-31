"""Read-only Buffer connection/queue check. Never create, edit or delete posts."""
import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen

def graphql(query, token):
    request = Request("https://api.buffer.com", data=json.dumps({"query": query}).encode(),
                      headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=25) as response:
            result = json.load(response)
    except HTTPError as exc:
        raise SystemExit(f"Buffer check failed: HTTP {exc.code}") from None
    if result.get("errors") or "data" not in result:
        raise SystemExit("Buffer returned GraphQL errors; check account/key permissions")
    return result["data"]

def health():
    token = os.environ.get("BUFFER_X_API_KEY")
    if not token:
        raise SystemExit("BUFFER_X_API_KEY not configured")
    orgs = graphql("query { account { organizations { id limits { scheduledPosts } } } }", token)["account"]["organizations"]
    matches = []
    for org in orgs:
        channels = graphql("query { channels(input: { organizationId: " + json.dumps(org["id"]) + " }) { id name service isDisconnected isLocked isQueuePaused } }", token)["channels"]
        matches.extend((org, c) for c in channels if c["service"] == "twitter" and c["name"].lstrip("@").casefold() == "fplvortexm")
    if len(matches) != 1:
        raise SystemExit("Expected exactly one connected X channel @FPLVortexM; no mutation attempted")
    org, channel = matches[0]
    if channel["isDisconnected"] or channel["isLocked"] or channel["isQueuePaused"]:
        raise SystemExit("Target X channel disconnected, locked, or paused")
    q = "query { posts(first: 20, input:{organizationId:" + json.dumps(org["id"]) + ",filter:{status:[scheduled],channelIds:[" + json.dumps(channel["id"]) + "]}}){edges{node{id}} pageInfo{hasNextPage}}}"
    queue = graphql(q, token)["posts"]
    count = len(queue["edges"])
    limit = min(10, org["limits"]["scheduledPosts"])
    print(f"Verified @FPLVortexM: {count}{'+' if queue['pageInfo']['hasNextPage'] else ''} scheduled posts; cap {limit}.")
    if queue["pageInfo"]["hasNextPage"] or count >= limit:
        raise SystemExit("Queue full; no mutation attempted")
    print("Read-only health check passed. No post was created.")
if __name__ == "__main__":
    health()
