"""
rrkiosk_api.py - shared client for the RRdev Kiosk REST API (/kiosk/api/v1).

Reference copy for all kiosk firmwares (transponder, presenter, checkin,
relay, dualslalom). Every server call goes through this module so pairing,
the token, headers and retries are written once.

Rules (from "Kiosk firmware: REST API and pairing migration"):
  * HTTPS only, certificate checking always on (never verify=False).
  * Every call has timeout=(5, 15).
  * The token never goes into a URL, log line, screen or error report.
    Only token_prefix() (first 12 characters) may be logged.
  * The token file is written atomically with mode 0600.
"""

import json
import os
import random
import threading
import time
import uuid

import requests

API_BASE = "https://rrdev.brycelongacre.com/kiosk/api/v1"
TIMEOUT = (5, 15)

DEVICE_ID = None
DEVICE_TYPE = None
DEVICE_FW = None
DEVICE_HW = None

TOKEN_FILE = "/etc/rrkiosk/token"
SETTINGS_CACHE = "settings_cache.json"

VALID_TYPES = ("transponder", "presenter", "checkin", "relay", "dualslalom")

_token = None
_token_lock = threading.Lock()
_session = requests.Session()
_cache_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def configure(device_id, device_type, fw, hw, token_file=None,
              settings_cache=None, api_base=None):
    global DEVICE_ID, DEVICE_TYPE, DEVICE_FW, DEVICE_HW
    global TOKEN_FILE, SETTINGS_CACHE, API_BASE

    if device_type not in VALID_TYPES:
        raise ValueError(f"Unknown device type: {device_type}")

    DEVICE_ID = device_id
    DEVICE_TYPE = device_type
    DEVICE_FW = fw
    DEVICE_HW = hw or "unknown"
    if token_file:
        TOKEN_FILE = token_file
    if settings_cache:
        SETTINGS_CACHE = settings_cache
    if api_base:
        API_BASE = api_base.rstrip("/")

    _session.headers.update({
        "X-Device-ID": DEVICE_ID,
        "X-Device-Type": DEVICE_TYPE,
        "User-Agent": f"rrkiosk-{DEVICE_TYPE}/{DEVICE_FW}",
    })
    load_token()


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------

class ApiError(Exception):
    """An error reply from the server, or no reply at all (status None)."""

    def __init__(self, status, code, message="", retry_after=None):
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after

    @property
    def retryable(self):
        """5xx, 429 and network failures are worth retrying."""
        return self.status is None or self.status >= 500 or self.status == 429


class AuthError(ApiError):
    """401: token missing, invalid or revoked. Delete the token and pair."""


class DeviceMismatch(ApiError):
    """403 device_mismatch: the token belongs to another device."""


class RateLimited(ApiError):
    """429: wait retry_after seconds."""


def _raise_for(resp):
    code, message = "http_error", resp.reason or ""
    try:
        err = resp.json().get("error", {})
        code = err.get("code", code)
        message = err.get("message", message)
    except ValueError:
        pass

    retry_after = None
    if "Retry-After" in resp.headers:
        try:
            retry_after = float(resp.headers["Retry-After"])
        except ValueError:
            retry_after = None

    if resp.status_code == 401:
        raise AuthError(401, code, message)
    if resp.status_code == 403 and code == "device_mismatch":
        raise DeviceMismatch(403, code, message)
    if resp.status_code == 429:
        raise RateLimited(429, code, message, retry_after or 60)
    raise ApiError(resp.status_code, code, message, retry_after)


def backoff_delays(start=5, cap=300):
    """Yield growing waits: 5, 10, 20 ... capped at 5 min, with +-20% jitter."""
    delay = start
    while True:
        yield delay * random.uniform(0.8, 1.2)
        delay = min(delay * 2, cap)


# ---------------------------------------------------------------------------
# Token
# ---------------------------------------------------------------------------

def load_token():
    global _token
    with _token_lock:
        try:
            with open(TOKEN_FILE, "r") as f:
                _token = f.read().strip() or None
        except FileNotFoundError:
            _token = None
        except PermissionError:
            print(f"rrkiosk: cannot read {TOKEN_FILE}")
            _token = None
    return _token


def save_token(token):
    global _token
    directory = os.path.dirname(TOKEN_FILE) or "."
    os.makedirs(directory, exist_ok=True)
    tmp = TOKEN_FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, TOKEN_FILE)
    with _token_lock:
        _token = token


def clear_token():
    global _token
    with _token_lock:
        _token = None
    try:
        os.remove(TOKEN_FILE)
    except FileNotFoundError:
        pass


def has_token():
    return _token is not None


def token_prefix():
    """The only part of the token that may appear in logs."""
    return _token[:12] if _token else "(none)"


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

def _request(method, path, auth=True, **kwargs):
    headers = kwargs.pop("headers", {})
    if auth:
        with _token_lock:
            token = _token
        if not token:
            raise AuthError(401, "token_missing", "No token on this device")
        headers["Authorization"] = f"Bearer {token}"
    try:
        resp = _session.request(method, API_BASE + path, headers=headers,
                                timeout=TIMEOUT, **kwargs)
    except requests.RequestException as e:
        # Never include the request (it carries the token) in the error.
        raise ApiError(None, "network_error", type(e).__name__) from None
    if resp.status_code >= 400:
        _raise_for(resp)
    return resp


# ---------------------------------------------------------------------------
# Pairing
# ---------------------------------------------------------------------------

def pair_start():
    resp = _request("POST", "/pair/start", auth=False, json={
        "device_id": DEVICE_ID,
        "type": DEVICE_TYPE,
        "fw": DEVICE_FW,
        "hw": DEVICE_HW,
    })
    return resp.json()


def pair_poll(poll_secret):
    resp = _request("POST", "/pair/poll", auth=False,
                    json={"poll_secret": poll_secret})
    return resp.status_code, resp.json()


def format_code(code):
    """7K4Q9MXT -> 7K4Q-9MXT (leaves already formatted codes alone)."""
    code = (code or "").upper()
    if len(code) == 8 and "-" not in code:
        return f"{code[:4]}-{code[4:]}"
    return code


def pair(stop_event=None):
    """
    Generator that runs pairing until a token is saved.

    Yields UI states:
      ("code", "7K4Q-9MXT", expires_at_epoch)
      ("error", message, retry_in_seconds)
      ("paired", account_name, label)

    The poll secret stays in this generator's memory only.
    """
    delays = backoff_delays()
    while not (stop_event and stop_event.is_set()):
        try:
            start = pair_start()
        except ApiError as e:
            wait = e.retry_after if e.retry_after else next(delays)
            yield ("error", e.message or e.code, wait)
            _sleep(wait, stop_event)
            continue

        delays = backoff_delays()
        poll_secret = start["poll_secret"]
        expires_at = time.time() + float(start.get("expires_in", 600))
        interval = float(start.get("poll_interval", 5))
        yield ("code", format_code(start["code"]), expires_at)

        while time.time() < expires_at:
            if _sleep(interval, stop_event):
                return
            try:
                status, body = pair_poll(poll_secret)
            except ApiError as e:
                if e.status in (400, 404, 410):
                    break           # code expired or unknown: get a new one
                if e.retry_after:
                    _sleep(e.retry_after, stop_event)
                continue            # network trouble: keep polling the same code
            if status == 200 and body.get("status") == "paired":
                save_token(body["token"])
                yield ("paired", body.get("account_name", ""),
                       body.get("label", ""))
                return
        # Code expired: loop round and request a new one straight away.


def _sleep(seconds, stop_event):
    """Sleep; returns True if stop_event was set."""
    if stop_event:
        return stop_event.wait(seconds)
    time.sleep(seconds)
    return False


# ---------------------------------------------------------------------------
# Settings cache
# ---------------------------------------------------------------------------

def load_cached_settings():
    """Returns (settings, etag). settings is {} when there is no cache."""
    with _cache_lock:
        try:
            with open(SETTINGS_CACHE, "r") as f:
                data = json.load(f)
            return data.get("settings") or {}, data.get("etag")
        except (FileNotFoundError, ValueError):
            return {}, None


def _save_cached_settings(settings, etag):
    with _cache_lock:
        tmp = SETTINGS_CACHE + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"settings": settings, "etag": etag,
                       "saved": time.time()}, f)
        os.replace(tmp, SETTINGS_CACHE)


def _settings_reply(resp):
    """Handles 200 / 304 for /heartbeat and /settings. Returns (settings, changed)."""
    cached, etag = load_cached_settings()
    if resp.status_code == 304:
        return cached, False
    body = resp.json()
    settings = body.get("settings") or {}
    new_etag = resp.headers.get("ETag")
    _save_cached_settings(settings, new_etag)
    return settings, settings != cached


def _etag_header():
    _, etag = load_cached_settings()
    return {"If-None-Match": etag} if etag else {}


# ---------------------------------------------------------------------------
# Heartbeat / settings / logs / passings
# ---------------------------------------------------------------------------

def heartbeat(ip, file_id=None):
    """POST /heartbeat. Returns (settings, changed)."""
    body = {
        "fw": DEVICE_FW,
        "hw": DEVICE_HW,
        "ip": ip,
        "timestamp": time.time(),
    }
    if file_id is not None:
        body["fileID"] = file_id
    resp = _request("POST", "/heartbeat", json=body, headers=_etag_header())
    return _settings_reply(resp)


def get_settings():
    """GET /settings without recording a heartbeat. Returns (settings, changed)."""
    resp = _request("GET", "/settings", headers=_etag_header())
    return _settings_reply(resp)


def get_device():
    return _request("GET", "/device").json()


def new_idempotency_key():
    return str(uuid.uuid4())


def send_logs(lines, idempotency_key):
    """POST /logs. lines: list of log lines (max 100). Returns accepted count."""
    resp = _request("POST", "/logs",
                    data="\n".join(lines).encode("utf-8"),
                    headers={"Content-Type": "text/plain; charset=utf-8",
                             "Idempotency-Key": idempotency_key})
    return resp.json().get("accepted", len(lines))


def send_passings(file_id, lines, idempotency_key):
    """
    POST /passings/{fileId} (Relay and DualSlalom only, max 500 lines).
    201 and 202 both count as delivered: the server retries forwarding itself.
    Returns the reply body.
    """
    resp = _request("POST", f"/passings/{file_id}",
                    data="\n".join(lines).encode("utf-8"),
                    headers={"Content-Type": "text/plain; charset=utf-8",
                             "Idempotency-Key": idempotency_key})
    return resp.json()
