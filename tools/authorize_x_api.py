"""One-time interactive OAuth2 setup. Run in a private terminal, never Actions.
No posts are created. Credentials and tokens are never printed or committed.
"""
import base64
import getpass
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import urllib.parse
import urllib.request
import urllib.error

REPO = "mukundacity-glitch/Vortexnews-bot-Xpost"
CALLBACK = "http://localhost:8080/callback"
SCOPES = "tweet.read tweet.write users.read media.write offline.access"
EXPECTED = "fplvortexm"

def request(url, headers, form=None):
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=25) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"X API returned HTTP {exc.code}. No response credentials printed.")
    except (OSError, ValueError):
        raise SystemExit("X request failed. Check connectivity and try again.")

def begin():
    client_id = getpass.getpass("OAuth 2.0 Client ID (hidden): ").strip()
    if not client_id:
        raise SystemExit("Client ID is required.")
    verifier = secrets.token_urlsafe(64)
    state = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    url = "https://x.com/i/oauth2/authorize?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": CALLBACK,
        "scope": SCOPES, "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    folder = Path.home() / ".fpl-vortex-oauth"
    folder.mkdir(mode=0o700, exist_ok=True)
    folder.chmod(0o700)
    pending = folder / "pending.json"
    # Store only the short-lived PKCE transaction, not the client secret.
    temp = folder / ("pending-" + secrets.token_hex(8) + ".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump({"client_id": client_id, "verifier": verifier, "state": state}, stream)
    temp.replace(pending)
    print("\nOpen this link in a browser signed into @FPLVORTEXM:\n" + url, flush=True)
    print("\nTransaction saved. Run python /tmp/authorize_x.py --finish in the terminal BEFORE approving X, then follow the prompts.")

def main():
    if "--begin" in sys.argv:
        begin()
        return
    pending = Path.home() / ".fpl-vortex-oauth" / "pending.json"
    if "--finish" not in sys.argv:
        raise SystemExit("Run with --begin first, then --finish.")
    if not pending.is_file():
        raise SystemExit("No pending transaction. Run --begin first.")
    transaction = json.loads(pending.read_text())
    client_id = transaction["client_id"]
    verifier = transaction["verifier"]
    state = transaction["state"]
    client_secret = getpass.getpass("OAuth 2.0 Client Secret (hidden): ").strip()
    if not client_secret:
        raise SystemExit("Client Secret is required.")
    print("Approve the app in your browser, then copy the entire localhost URL.")
    callback = urllib.parse.urlsplit(getpass.getpass("Redirect URL (hidden): ").strip())
    if (callback.scheme, callback.netloc, callback.path) != ("http", "localhost:8080", "/callback"):
        raise SystemExit("Unexpected callback URL. Check the registered callback.")
    query = urllib.parse.parse_qs(callback.query)
    if not secrets.compare_digest(query.get("state", [""])[0], state) or not query.get("code"):
        raise SystemExit("Authorization declined or state mismatch. Start again.")
    basic = base64.b64encode((urllib.parse.quote_plus(client_id) + ":" + urllib.parse.quote_plus(client_secret)).encode()).decode()
    tokens = request("https://api.x.com/2/oauth2/token", {
        "Authorization": "Basic " + basic, "Content-Type": "application/x-www-form-urlencoded"
    }, {"grant_type": "authorization_code", "code": query["code"][0],
        "redirect_uri": CALLBACK, "code_verifier": verifier})
    pending.unlink(missing_ok=True)
    if not tokens.get("refresh_token") or not tokens.get("access_token"):
        raise SystemExit("Required user tokens missing; authorization incomplete.")
    # Keep recovery material outside the checkout, with owner-only permissions.
    folder = Path.home() / ".fpl-vortex-oauth"
    folder.mkdir(mode=0o700, exist_ok=True)
    folder.chmod(0o700)
    path = folder / ("tokens-" + secrets.token_hex(8) + ".json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(tokens, stream)
    print("Authorization exchanged. Private recovery file:", path, flush=True)
    if not set(SCOPES.split()).issubset(set(tokens.get("scope", "").split())):
        raise SystemExit("Required scopes were not confirmed; no repository secret changed.")
    account = request("https://api.x.com/2/users/me", {"Authorization": "Bearer " + tokens["access_token"]})
    if account.get("data", {}).get("username", "").lower() != EXPECTED:
        raise SystemExit("Unexpected account; no repository secret changed.")
    print("Verified @FPLVORTEXM. No posts made.")
    try:
        result = subprocess.run(["gh", "secret", "set", "X_REFRESH_TOKEN", "--repo", REPO],
                                input=tokens["refresh_token"], text=True, capture_output=True)
    except OSError:
        result = None
    if result is None or result.returncode:
        raise SystemExit("GitHub secret write unavailable from this terminal. Token retained in private file; do not share it.")
    path.unlink()
    print("X_REFRESH_TOKEN stored in GitHub. No workflow or publishing settings changed.")

if __name__ == "__main__":
    main()
