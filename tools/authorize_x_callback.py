"""One-time X OAuth2 authorization via a PRIVATE Codespaces forwarded port."""
import base64
import getpass
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
from urllib.parse import urlencode, urlsplit, parse_qs, quote_plus
from urllib.request import Request, urlopen
from urllib.error import HTTPError

REPO = "mukundacity-glitch/Vortexnews-bot-Xpost"
PORT = 8080
SCOPES = "tweet.read tweet.write users.read media.write offline.access"

def api(url, headers, form=None):
    req = Request(url, headers=headers,
                  data=None if form is None else urlencode(form).encode())
    try:
        with urlopen(req, timeout=15) as response:
            return json.load(response)
    except HTTPError as exc:
        error = ""
        try:
            error = json.loads(exc.read()).get("error", "")
        except (ValueError, AttributeError):
            pass
        allowed = {"invalid_client", "invalid_grant", "invalid_request",
                   "unauthorized_client", "invalid_scope", "access_denied"}
        raise RuntimeError(f"X API HTTP {exc.code}: {error if isinstance(error, str) and error in allowed else 'see X app settings'}") from None

def main():
    name = os.environ.get("CODESPACE_NAME")
    domain = os.environ.get("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", "app.github.dev")
    if not name:
        raise SystemExit("Run this helper inside your Codespace.")
    origin = f"https://{name}-{PORT}.{domain}"
    callback = origin + "/callback"
    print("Register this exact additional callback URL in X Developer Console:", callback, sep="\n")
    client_id = getpass.getpass("OAuth 2.0 Client ID (hidden): ").strip()
    client_secret = getpass.getpass("OAuth 2.0 Client Secret (hidden): ").strip()
    if not client_id or not client_secret:
        raise SystemExit("Both credentials are required.")
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    auth = "https://x.com/i/oauth2/authorize?" + urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": callback,
        "scope": SCOPES, "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    outcome = {}
    import html
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def reply(self, message, status=200, raw=False):
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            body = message if raw else html.escape(message)
            self.wfile.write(("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><h2>FPL Vortex authorization</h2><p>" + body + "</p>").encode())
        def do_GET(self):
            parsed = urlsplit(self.path)
            if parsed.path == "/":
                self.reply('<a href="' + html.escape(auth, quote=True) + '">Authorize on X</a><p>Approve the correct X account. Return here automatically.</p>', raw=True)
                return
            if parsed.path != "/callback":
                self.reply("Not found", 404)
                return
            query = parse_qs(parsed.query)
            if not hmac.compare_digest(query.get("state", [""])[0], state):
                self.reply("State mismatch. Use the original authorization page.", 400)
                return
            if outcome:
                self.reply("This authorization has already been handled.", 409)
                return
            if not query.get("code"):
                outcome["error"] = "Authorization declined or code missing."
                self.reply(outcome["error"], 400)
                return
            try:
                basic = base64.b64encode((quote_plus(client_id) + ":" + quote_plus(client_secret)).encode()).decode()
                tokens = api("https://api.x.com/2/oauth2/token",
                    {"Authorization": "Basic " + basic, "Content-Type": "application/x-www-form-urlencoded"},
                    {"grant_type": "authorization_code", "code": query["code"][0],
                     "redirect_uri": callback, "code_verifier": verifier})
                if not tokens.get("refresh_token") or not tokens.get("access_token"):
                    raise RuntimeError("X did not return both user tokens.")
                folder = Path.home() / ".fpl-vortex-oauth"
                folder.mkdir(mode=0o700, exist_ok=True)
                folder.chmod(0o700)
                path = folder / ("tokens-" + secrets.token_hex(8) + ".json")
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w") as stream:
                    json.dump(tokens, stream)
                outcome["path"] = path
                if not set(SCOPES.split()).issubset(set(tokens.get("scope", "").split())):
                    raise RuntimeError("Required scopes were not confirmed.")
                me = api("https://api.x.com/2/users/me", {"Authorization": "Bearer " + tokens["access_token"]})
                if me.get("data", {}).get("username", "").lower() != "fplvortexm":
                    raise RuntimeError("Wrong X account. No GitHub secret updated.")
                outcome["verified"] = True
                self.reply("Authorization successful. Return to the Codespaces terminal. No posts were made.")
            except RuntimeError as exc:
                outcome["error"] = str(exc)
                self.reply(str(exc) + " Return to the terminal.", 400)
            except Exception:
                outcome["error"] = "Unexpected callback failure. No credentials printed."
                self.reply(outcome["error"], 500)

    with HTTPServer(("0.0.0.0", PORT), Handler) as server:
        server.timeout = 1
        print("Listening at http://localhost:8080", flush=True)
        print("In Codespaces PORTS, verify port 8080 is PRIVATE before opening it.", flush=True)
        print("Open this page in the same browser signed into GitHub:", origin, sep="\n", flush=True)
        until = time.monotonic() + 1200
        while not outcome and time.monotonic() < until:
            server.handle_request()
    if not outcome:
        raise SystemExit("Authorization timed out. No posts made.")
    if not outcome.get("verified"):
        if outcome.get("path"):
            print("Private recovery file:", outcome["path"])
        raise SystemExit(outcome.get("error", "Account not verified."))
    path = outcome["path"]
    print("Verified @FPLVORTEXM. No posts made.")
    try:
        result = subprocess.run(["gh", "secret", "set", "X_REFRESH_TOKEN", "--repo", REPO],
            input=json.loads(path.read_text())["refresh_token"], text=True, capture_output=True)
    except OSError:
        result = None
    if result is None or result.returncode:
        print("GitHub secret write unavailable. Private verified recovery file:", path)
        raise SystemExit("Do not share the token. No publishing settings changed.")
    path.unlink()
    print("X_REFRESH_TOKEN stored in GitHub. No publishing settings changed.")

if __name__ == "__main__":
    main()
