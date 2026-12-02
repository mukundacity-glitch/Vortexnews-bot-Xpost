"""Controlled one-time token renewal and secure repository secret persistence.

Run only from a trusted, serialized Actions job. Never print credentials.
No X post or media upload occurs here.
"""
import base64
from datetime import datetime
import json
import os
import subprocess
import time
from urllib.parse import quote_plus
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import urlencode

REPO = "mukundacity-glitch/Vortexnews-bot-Xpost"
REQUIRED = {"tweet.read", "tweet.write", "users.read", "media.write", "offline.access"}


def gh(args, *, data=None, token=None):
    env = os.environ.copy()
    if token is not None:
        env["GH_TOKEN"] = token
    return subprocess.run(["gh", *args], input=data, text=True,
                          capture_output=True, env=env, timeout=25)


def metadata(name):
    result = gh(["api", f"repos/{REPO}/actions/secrets/{name}"])
    if result.returncode:
        raise RuntimeError(f"Cannot read GitHub secret metadata for {name}.")
    return json.loads(result.stdout)


def set_secret(name, value, attempts=1):
    for attempt in range(attempts):
        try:
            result = gh(["secret", "set", name, "--repo", REPO], data=value)
            if result.returncode == 0:
                return
        except (OSError, subprocess.TimeoutExpired):
            pass
        if attempt + 1 < attempts:
            time.sleep(2 ** attempt)
    raise RuntimeError(f"GitHub secret write failed for {name}.")


def preflight():
    if os.environ.get("GITHUB_REPOSITORY") != REPO:
        raise RuntimeError("Unexpected repository.")
    if os.environ.get("GITHUB_RUN_ATTEMPT") != "1":
        raise RuntimeError("Do not rerun a renewal job; queue a fresh run.")
    names = ("X_CLIENT_ID", "X_CLIENT_SECRET", "X_ACCESS_TOKEN", "X_REFRESH_TOKEN", "GH_TOKEN", "RUN_READ_TOKEN")
    if any(not os.environ.get(n, "").strip() for n in names):
        raise RuntimeError("Required credentials missing.")
    result = gh(["api", f"repos/{REPO}/actions/runs/{os.environ['GITHUB_RUN_ID']}"],
                token=os.environ["RUN_READ_TOKEN"])
    if result.returncode:
        raise RuntimeError("Cannot verify workflow queue timestamp.")
    started = datetime.fromisoformat(json.loads(result.stdout)["created_at"].replace("Z", "+00:00"))
    for name in ("X_REFRESH_TOKEN", "X_ACCESS_TOKEN", "X_CLIENT_ID", "X_CLIENT_SECRET"):
        updated = datetime.fromisoformat(metadata(name)["updated_at"].replace("Z", "+00:00"))
        if updated >= started:
            raise RuntimeError("Credential changed after queueing; do not use a stale snapshot.")
    probe = "GH_X_RENEWAL_PROBE_" + os.environ["GITHUB_RUN_ID"]
    try:
        set_secret(probe, "permission-check-only")
        metadata(probe)
    finally:
        result = gh(["secret", "delete", probe, "--repo", REPO])
        if result.returncode:
            raise RuntimeError("Could not remove harmless temporary permission probe; renewal blocked.")
    print("GitHub secret write and cleanup verified.", flush=True)


def x_request(path, headers, form=None):
    req = Request("https://api.x.com/2/" + path, headers=headers,
                  data=None if form is None else urlencode(form).encode())
    try:
        with urlopen(req, timeout=20) as res:
            return json.load(res)
    except HTTPError as exc:
        known = {"invalid_client", "invalid_grant", "invalid_request", "unauthorized_client", "invalid_scope"}
        reason = ""
        try:
            value = json.loads(exc.read()).get("error")
            if isinstance(value, str) and value in known:
                reason = ": " + value
        except (ValueError, AttributeError):
            pass
        raise RuntimeError(f"X {path} returned HTTP {exc.code}{reason}.") from None
    except (OSError, ValueError):
        raise RuntimeError(f"X {path} outcome uncertain; do not retry blindly.") from None


def main():
    preflight()
    basic = base64.b64encode((quote_plus(os.environ["X_CLIENT_ID"].strip()) + ":" +
                              quote_plus(os.environ["X_CLIENT_SECRET"].strip())).encode()).decode()
    response = x_request("oauth2/token", {"Authorization": "Basic " + basic,
                         "Content-Type": "application/x-www-form-urlencoded"},
                         {"grant_type": "refresh_token", "refresh_token": os.environ["X_REFRESH_TOKEN"].strip()})
    access, refresh = response.get("access_token"), response.get("refresh_token")
    if not isinstance(access, str) or not isinstance(refresh, str) or not access or not refresh:
        raise RuntimeError("X refresh response incomplete; manual recovery may be required.")
    # Save the rotating credential first, then the access token; retry storage only,
    # never send another refresh request on the old token.
    set_secret("X_REFRESH_TOKEN", refresh, attempts=4)
    print("Rotated refresh token saved securely.", flush=True)
    set_secret("X_ACCESS_TOKEN", access, attempts=4)
    print("Renewed access token saved securely.", flush=True)
    scope = response.get("scope")
    granted = set(scope.split()) if isinstance(scope, str) else set()
    missing = REQUIRED - granted
    if missing:
        print("Required scopes not confirmed: " + ", ".join(sorted(missing)), flush=True)
    me = x_request("users/me", {"Authorization": "Bearer " + access})
    if me.get("data", {}).get("username", "").casefold() != "fplvortexm":
        raise RuntimeError("Refreshed account identity not confirmed.")
    print("Verified renewed credentials for @FPLVORTEXM. No posts or media uploads made.", flush=True)
    if missing:
        raise RuntimeError("Publishing blocked until required scopes are confirmed.")
    print("All five required scopes confirmed; live media upload remains untested.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    except Exception:
        raise SystemExit("Unexpected renewal failure; no credentials printed. Inspect before retrying.") from None
