"""Google Workspace desktop authorization for the loopback server."""
import base64
import hashlib
import json
import re
import secrets
from threading import Lock
from time import monotonic
from urllib.parse import urlencode

import requests
from google.oauth2.credentials import Credentials

from .store import DATA, load_private, write_private

AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/drive.readonly"
CLIENT_FILE = DATA / "drive-oauth-client.json"
TOKEN_FILE = DATA / "drive-oauth-token.json"
COOKIE = "openbank_google_signin"
SESSION_SECONDS = 600
lock = Lock()
pending = {}
generation = 0


class LoginError(ValueError):
    pass


def install_client(contents):
    global generation
    try:
        config = json.loads(contents)
        client = config["installed"]
        client_id, client_secret = client["client_id"], client["client_secret"]
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{10,250}\.apps\.googleusercontent\.com", client_id):
            raise ValueError
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,200}", client_secret):
            raise ValueError
    except (ValueError, TypeError, KeyError) as exc:
        raise LoginError("Selecciona el JSON de un cliente OAuth de tipo Aplicación de escritorio.") from exc
    values = {"client_id": client_id, "client_secret": client_secret}
    with lock:
        if load_private(CLIENT_FILE) != values:
            TOKEN_FILE.unlink(missing_ok=True)
            pending.clear()
            generation += 1
            write_private(CLIENT_FILE, values)


def status():
    with lock:
        config, token = load_private(CLIENT_FILE), load_private(TOKEN_FILE)
        return bool(config), bool(config and token and config["client_id"] == token.get("client_id"))


def start(port):
    with lock:
        client = load_private(CLIENT_FILE)
        if not client:
            raise LoginError("Carga primero el JSON del cliente OAuth de Google.")
        browser_key = secrets.token_urlsafe(32)
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        now = monotonic()
        for old in [key for key, value in pending.items() if value["expires"] <= now]:
            pending.pop(old)
        if len(pending) >= 8:
            pending.pop(next(iter(pending)))
        redirect = f"http://127.0.0.1:{port}"
        pending[browser_key] = {"state": state, "verifier": verifier, "redirect": redirect,
                                "expires": now + SESSION_SECONDS, "generation": generation}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode("ascii")
    authorization = AUTH + "?" + urlencode({
        "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code",
        "scope": SCOPE, "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent select_account",
    })
    return authorization, browser_key


def finish(browser_key, state, code, error):
    with lock:
        request = pending.get(browser_key)
        if not request or request["expires"] <= monotonic() or not secrets.compare_digest(
                request["state"].encode(), state.encode()):
            return "expired"
        pending.pop(browser_key)
        client = load_private(CLIENT_FILE)
    if error or not code:
        return "denied"
    if not client:
        return "expired"
    try:
        response = requests.post(TOKEN, data={"client_id": client["client_id"], "client_secret": client["client_secret"],
            "code": code, "code_verifier": request["verifier"], "grant_type": "authorization_code",
            "redirect_uri": request["redirect"]}, timeout=20, allow_redirects=False)
        response.raise_for_status()
        credentials = response.json()
        if not isinstance(credentials, dict) or not isinstance(credentials.get("scope"), str):
            return "scope"
        scopes = credentials["scope"].split()
        refresh = credentials.get("refresh_token")
        if SCOPE not in scopes or not isinstance(refresh, str) or not refresh:
            return "scope"
    except (ValueError, requests.RequestException):
        return "error"
    with lock:
        if request["generation"] != generation:
            return "expired"
        write_private(TOKEN_FILE, {"client_id": client["client_id"], "refresh_token": refresh})
    return "connected"


def credentials():
    with lock:
        config, token = load_private(CLIENT_FILE), load_private(TOKEN_FILE)
        if config and token and token.get("client_id") == config["client_id"]:
            return Credentials(token=None, refresh_token=token["refresh_token"], token_uri=TOKEN,
                               client_id=config["client_id"], client_secret=config["client_secret"], scopes=[SCOPE])
    return None


def disconnect():
    global generation
    with lock:
        pending.clear()
        generation += 1
        TOKEN_FILE.unlink(missing_ok=True)
