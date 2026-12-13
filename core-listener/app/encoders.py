# File:         encoders.py
# Purpose:      Restarting the four stream ENCODERS from the control panel (the unpublished design notes): the fixed list of encoders, the HTTP Digest login the encoders ask for, the one request that
#               restarts one (GET /reboot, captured from the owner's own browser on 2026-11-16), the rules around it (one restart at a time, a cooldown for each encoder, honest results),
#               the settings that hold the encoder login, and the small audit table.
# Inputs:       The encoder login from two settings (WATCHDOG_ENCODER_USER, WATCHDOG_ENCODER_PASSWORD, Core only) and a key naming ONE encoder from the fixed list. Never an address.
# Outputs:      Plain dicts for the panel (status) and an Outcome for each restart press. Nothing here reads or writes anything but the encoder's own web port.
# Dependencies: Python standard library, app.matrix (clean_text only). Core is the only node on the studio network, so this is only ever switched on there.
"""A restart is ONE authenticated GET to the encoder's own web page, the same request its Reboot button makes. The encoder asks for an HTTP Digest login (realm "pbox"); the first request
is a harmless look at the front page to get that challenge, the second carries the login and does the restart. The login is held only in Core's settings, is never logged, never put in
a result and never leaves Core except as the Digest answer to the encoder it was made for.

Results are plain and never optimistic: "done" only when the encoder ANSWERED the restart; "unverified" when the request went out and the encoder then said nothing (it may already be
restarting, which is also what a real restart looks like from outside); "refused", "unreachable" and "failed" say exactly why nothing happened. The panel shows each encoder's real state
(a connection to its web port), so a restart is proven by the encoder going away and coming back.
"""
import concurrent.futures
import hashlib
import http.client
import json
import math
import re
import secrets
import socket
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from app import matrix
from app.words import plural

HTTP_PORT = 80
CHALLENGE_PATH = "/"                 # a harmless page: asking for it only gets the login challenge
RESTART_PATH = "/reboot"             # what the encoder's own Reboot button requests (captured 2026-11-16 from the Site C encoder and the USA backup)
CONNECT_TIMEOUT_SECONDS = 4.0
REPLY_TIMEOUT_SECONDS = 8.0          # a restarting encoder may drop the connection instead of answering: that is "unverified", not an error
PROBE_TIMEOUT_SECONDS = 1.5
COOLDOWN_SECONDS = 180               # an encoder that was just sent a restart is not sent another for this long (a double press or a loop must not keep rebooting it)
STATUS_MAX_AGE_SECONDS = 3.0         # several open pages share one reading this old, so they cannot flood the encoders
LOG_KEEP_ROWS = 2000
MAX_LOGIN_CHARS = 64
NOTE_CHARS = 80                      # how much of an encoder's reply is kept in the audit row


@dataclass(frozen=True)
class Encoder:
    key: str
    name: str
    ip: str
    carries: str
    warning: str


# The only encoders this can ever talk to. A request names one by key; no address ever comes from a request or a setting, so nothing can point this at another device.
ENCODERS = (
    Encoder("site_c", "Site C encoder", "192.168.7.166", "4-in-1 encoder: the USA stream to Zixi to Site C",
            "Restarting it stops the stream to Site C until it is back, and the Zixi Feed alarm will probably go off."),
    Encoder("usa_roku", "USA to Roku", "192.168.7.168", "USA stream to Castr (Roku)", "Restarting it stops the USA stream to Roku until it is back."),
    Encoder("caribbean_roku", "Caribbean stream (Roku)", "192.168.7.167", "Caribbean stream to Castr (Roku)", "Restarting it stops the Caribbean stream to Roku until it is back."),
    Encoder("usa_backup", "USA backup", "192.168.7.169", "Backup encoder for the USA stream", "Restarting it stops whatever it carries until it is back."),
)
KEYS = tuple(item.key for item in ENCODERS)


# ---- HTTP Digest (RFC 2617, MD5): the login the encoders ask for ----------------------------------------------------------------------------------------------
def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8"), usedforsecurity=False).hexdigest()  # the encoder speaks Digest-MD5; this is the protocol, not a way to store a secret (declared so bandit B324 accepts it)


def digest_response(user: str, realm: str, password: str, method: str, uri: str, nonce: str, nc: str, cnonce: str, qop: str) -> str:
    """The `response` value of a Digest login. Proven against the worked example in RFC 2617 and against two real requests from the owner's encoders (tests)."""
    first = _md5(f"{user}:{realm}:{password}")
    second = _md5(f"{method}:{uri}")
    if qop:
        return _md5(f"{first}:{nonce}:{nc}:{cnonce}:{qop}:{second}")
    return _md5(f"{first}:{nonce}:{second}")


_PARAM = re.compile(r'([A-Za-z][A-Za-z0-9_-]*)\s*=\s*(?:"([^"\\]*)"|([^\s,"]+))')


def parse_challenge(header) -> Optional[dict]:
    """The parameters of a `WWW-Authenticate: Digest ...` header (lower-cased names), or None when it is not a usable Digest challenge (no realm or no nonce, another scheme, an
    algorithm other than MD5, or no qop this code can answer)."""
    if not isinstance(header, str):
        return None
    text = header.strip()
    if text[:6].lower() != "digest" or text[6:7] not in (" ", "\t"):
        return None
    params = {name.lower(): (quoted or bare) for name, quoted, bare in _PARAM.findall(text[7:])}          # findall gives "" (not None) for the group that did not match
    if not params.get("realm") or not params.get("nonce"):
        return None
    if params.get("algorithm", "MD5").upper() != "MD5":
        return None
    qops = [item.strip().lower() for item in params.get("qop", "").split(",") if item.strip()]
    if qops and "auth" not in qops:
        return None
    params["qop"] = "auth" if qops else ""
    return params


def authorization(user: str, password: str, challenge: dict, method: str, uri: str, nc: int = 1, cnonce: Optional[str] = None) -> str:
    """The `Authorization: Digest ...` header that answers `challenge` for one request. `cnonce` is random unless a test supplies it."""
    cnonce = cnonce or secrets.token_hex(8)
    count = f"{nc:08x}"
    qop = challenge["qop"]
    response = digest_response(user, challenge["realm"], password, method, uri, challenge["nonce"], count, cnonce, qop)
    parts = [f'username="{user}"', f'realm="{challenge["realm"]}"', f'nonce="{challenge["nonce"]}"', f'uri="{uri}"', f'response="{response}"']
    if qop:
        parts += [f"qop={qop}", f"nc={count}", f'cnonce="{cnonce}"']
    return "Digest " + ", ".join(parts)


# ---- The encoder's own web port ---------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class LinkResult:
    state: str            # accepted | no_reply | refused_login | unreachable | error
    status: Optional[int] = None
    note: str = ""


def _plain(text) -> str:
    return matrix.clean_text(str(text), NOTE_CHARS).strip()


class HttpLink:
    """The real way to reach an encoder: a TCP connect to see if it is up, and the two-step Digest restart. `port` is 80 on the studio network; a test points it at a stand-in."""

    def __init__(self, port: int = HTTP_PORT, connect_timeout: float = CONNECT_TIMEOUT_SECONDS, reply_timeout: float = REPLY_TIMEOUT_SECONDS, probe_timeout: float = PROBE_TIMEOUT_SECONDS):
        self.port, self.connect_timeout, self.reply_timeout, self.probe_timeout = port, connect_timeout, reply_timeout, probe_timeout

    def is_up(self, ip: str) -> bool:
        try:
            with socket.create_connection((ip, self.port), timeout=self.probe_timeout):
                return True
        except OSError:
            return False

    def restart(self, ip: str, user: str, password: str) -> LinkResult:
        """Step 1: ask for the front page without a login and read the challenge (nothing is restarted by this). Step 2: the same kind of request to the restart address, with the login."""
        try:
            first = http.client.HTTPConnection(ip, self.port, timeout=self.connect_timeout)
            try:
                first.request("GET", CHALLENGE_PATH, headers={"Connection": "close", "Accept": "*/*"})
                reply = first.getresponse()
                header, status = reply.getheader("WWW-Authenticate"), reply.status
                reply.read(2048)
            finally:
                first.close()
        except (OSError, http.client.HTTPException) as exc:
            return LinkResult("unreachable", None, _plain(type(exc).__name__))
        if status != 401:
            return LinkResult("error", status, "The encoder did not ask for a login, so nothing was sent.")
        challenge = parse_challenge(header)
        if challenge is None:
            return LinkResult("error", status, "The encoder's login challenge could not be read, so nothing was sent.")
        uri = f"{RESTART_PATH}?_={int(time.time() * 1000)}"
        headers = {"Authorization": authorization(user, password, challenge, "GET", uri), "Accept": "text/plain, */*", "X-Requested-With": "XMLHttpRequest",
                   "Referer": f"http://{ip}/RebootE.html", "Connection": "close"}
        second = http.client.HTTPConnection(ip, self.port, timeout=self.connect_timeout)
        try:
            second.connect()
        except OSError as exc:
            second.close()
            return LinkResult("unreachable", None, _plain(type(exc).__name__))
        try:
            second.sock.settimeout(self.reply_timeout)
            second.request("GET", uri, headers=headers)
            reply = second.getresponse()
            body = reply.read(512).decode("utf-8", "replace")
            code = reply.status
        except (OSError, http.client.HTTPException) as exc:
            return LinkResult("no_reply", None, _plain(type(exc).__name__))        # the request went out and the encoder then said nothing: it may be restarting already
        finally:
            second.close()
        if code == 401:
            return LinkResult("refused_login", code, "")
        if 200 <= code < 300:
            return LinkResult("accepted", code, _plain(body))
        return LinkResult("error", code, _plain(body))


# ---- Settings ------------------------------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Settings:
    user: str
    password: str = field(repr=False)          # never printed, never logged


def _login_problem(name: str, value: str) -> Optional[str]:
    if not value or len(value) > MAX_LOGIN_CHARS or any(ord(c) < 32 or ord(c) == 127 for c in value) or (name == "USER" and ('"' in value or "\\" in value)):
        return f"WATCHDOG_ENCODER_{name} must be 1 to {MAX_LOGIN_CHARS} characters on one line" + (" with no quote or backslash" if name == "USER" else "") + ", so encoder restart is off"
    return None


def settings_from_environ(environ) -> tuple:
    """(Settings or None, [problems]). Neither setting means the feature is off, which is not a problem. One without the other, or a value that is not safe to use, is reported (and
    the feature stays off). The problem text names the setting and never its value."""
    user, password = str(environ.get("WATCHDOG_ENCODER_USER", "")).strip(), str(environ.get("WATCHDOG_ENCODER_PASSWORD", ""))
    if not user and not password.strip():
        return None, []
    if not user or not password.strip():
        return None, ["WATCHDOG_ENCODER_USER and WATCHDOG_ENCODER_PASSWORD must both be set, so encoder restart is off"]
    for name, value in (("USER", user), ("PASSWORD", password)):
        problem = _login_problem(name, value)
        if problem:
            return None, [problem]
    return Settings(user, password), []


# ---- The restart rules ---------------------------------------------------------------------------------------------------------------------------------------
@dataclass
class Outcome:
    encoder: str
    name: str
    state: str                 # done | unverified | refused | unreachable | failed | busy | not_set
    message: str
    started_at: str
    finished_at: str
    http_status: Optional[int] = None
    note: str = ""

    @property
    def reached(self) -> bool:
        """True when a request really went to the encoder (so it is logged and mailed); busy and not_set touched nothing."""
        return self.state not in ("busy", "not_set")

    def as_dict(self) -> dict:
        return {"ok": self.state == "done", "state": self.state, "encoder": self.encoder, "name": self.name, "message": self.message, "started_at": self.started_at,
                "finished_at": self.finished_at, "http_status": self.http_status}


class Restarter:
    """Status and restarts for the fixed list of encoders. One restart request at a time across all encoders, and a cooldown for each encoder that was just sent one."""

    def __init__(self, link, settings: Optional[Settings], encoders=ENCODERS, clock=None, monotonic=None, cooldown: float = COOLDOWN_SECONDS, max_age: float = STATUS_MAX_AGE_SECONDS):
        self._link, self._settings, self._encoders = link, settings, tuple(encoders)
        self._by_key = {item.key: item for item in self._encoders}
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._monotonic = monotonic or time.monotonic
        self._cooldown, self._max_age = cooldown, max_age
        self._lock = threading.Lock()
        self._sent_at: dict = {}
        self._reading: Optional[tuple] = None          # (monotonic time, {key: online}, checked_at)

    @property
    def configured(self) -> bool:
        return self._settings is not None

    def _cooldown_left(self, key: str) -> int:
        sent = self._sent_at.get(key)
        if sent is None:
            return 0
        left = self._cooldown - (self._monotonic() - sent)
        return math.ceil(left) if left > 0 else 0

    def status(self, fresh: bool = False) -> dict:
        """Each encoder with whether its web port answers now (read in parallel, shared for a few seconds), how long its cooldown still has to run, and whether a restart is being sent."""
        now = self._monotonic()
        if fresh or self._reading is None or now - self._reading[0] >= self._max_age or now < self._reading[0]:
            with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(self._encoders))) as pool:
                online = dict(zip((item.key for item in self._encoders), pool.map(lambda item: bool(self._link.is_up(item.ip)), self._encoders)))
            self._reading = (self._monotonic(), online, self._clock().isoformat())
        _, online, checked_at = self._reading
        return {"configured": self.configured, "checked_at": checked_at, "busy": self._lock.locked(),
                "encoders": [{"key": item.key, "name": item.name, "ip": item.ip, "carries": item.carries, "warning": item.warning, "online": online[item.key],
                              "cooldown_s": self._cooldown_left(item.key)} for item in self._encoders]}

    def _outcome(self, encoder: Encoder, state: str, message: str, began: str, status=None, note: str = "") -> Outcome:
        return Outcome(encoder.key, encoder.name, state, message, began, self._clock().isoformat(), status, note)

    def restart(self, key) -> Outcome:
        """Sends one restart. `key` must be one of KEYS (the caller checks and answers 400 otherwise; here a wrong key raises ValueError)."""
        encoder = self._by_key.get(key)
        if encoder is None:
            raise ValueError("unknown encoder")
        began = self._clock().isoformat()
        if self._settings is None:
            return self._outcome(encoder, "not_set", "Encoder restart is not set up on Core (no encoder login is stored there). Nothing was sent.", began)
        if not self._lock.acquire(blocking=False):
            return self._outcome(encoder, "busy", "Another encoder restart is being sent. Wait for it to finish, then try again. Nothing was sent.", began)
        try:
            left = self._cooldown_left(key)
            if left:
                return self._outcome(encoder, "busy", f"{encoder.name} was sent a restart a moment ago. Give it {plural(left, 'second')} before restarting it again. Nothing was sent.", began)
            result = self._link.restart(encoder.ip, self._settings.user, self._settings.password)
            if result.state in ("accepted", "no_reply"):
                self._sent_at[key] = self._monotonic()
                self._reading = None                                   # the next status reads the encoders again, so the restart shows up
            return self._map(encoder, result, began)
        finally:
            self._lock.release()

    def _map(self, encoder: Encoder, result: LinkResult, began: str) -> Outcome:
        name = encoder.name
        if result.state == "accepted":
            return self._outcome(encoder, "done", f"{name} accepted the restart. It goes down now and takes a minute or two to come back: watch its status in the table.", began, result.status, result.note)
        if result.state == "no_reply":
            return self._outcome(encoder, "unverified", f"The restart was sent to {name} but it did not answer. That is also what a restart looks like from outside, so it may already be restarting: "
                                 "check its status in a moment.", began, result.status, result.note)
        if result.state == "refused_login":
            return self._outcome(encoder, "refused", f"{name} refused the login stored on Core, so nothing was restarted. The encoder login on Core needs correcting.", began, result.status)
        if result.state == "unreachable":
            return self._outcome(encoder, "unreachable", f"Core could not reach {name} ({encoder.ip}), so nothing was restarted.", began, None, result.note)
        return self._outcome(encoder, "failed", f"{name} did not do the restart" + (f" (it answered with code {result.status})" if result.status else "") + ". " + (result.note or "Nothing was changed."),
                             began, result.status, result.note)


# ---- The audit table -----------------------------------------------------------------------------------------------------------------------------------------
def init_table(conn: sqlite3.Connection) -> None:
    """The audit log of every restart that reached an encoder. Like the matrix log it is NOT the events table, which the public dashboard shows: this one names the person."""
    conn.execute("CREATE TABLE IF NOT EXISTS encoder_log (id INTEGER PRIMARY KEY AUTOINCREMENT, at_utc TEXT NOT NULL, operator TEXT NOT NULL, encoder TEXT NOT NULL, "
                 "result TEXT NOT NULL, via TEXT NOT NULL, detail TEXT NOT NULL)")


def insert_log(conn: sqlite3.Connection, at: str, operator: str, encoder: str, result: str, via: str, detail: dict) -> None:
    conn.execute("INSERT INTO encoder_log (at_utc, operator, encoder, result, via, detail) VALUES (?, ?, ?, ?, ?, ?)",
                 (matrix.clean_text(at, 40), matrix.clean_text(operator, 80) or "unknown", matrix.clean_text(encoder, 20), matrix.clean_text(result, 20), matrix.clean_text(via, 20),
                  json.dumps(detail, sort_keys=True)))


def recent(conn: sqlite3.Connection, limit: int) -> list:
    rows = conn.execute("SELECT at_utc, operator, encoder, result, via, detail FROM encoder_log ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    return [{"at": row[0], "operator": row[1], "encoder": row[2], "result": row[3], "via": row[4], "detail": json.loads(row[5])} for row in rows]


def last_by_encoder(conn: sqlite3.Connection) -> dict:
    """{encoder key: {"at", "operator", "result"}} for the newest restart of each encoder that really went out (done or unverified); an encoder never restarted from here is absent."""
    found: dict = {}
    for row in conn.execute("SELECT at_utc, operator, encoder, result FROM encoder_log WHERE result IN ('done', 'unverified') ORDER BY id DESC").fetchall():
        found.setdefault(row[2], {"at": row[0], "operator": row[1], "result": row[3]})
    return found


def prune(conn: sqlite3.Connection, keep: int = LOG_KEEP_ROWS) -> int:
    return conn.execute("DELETE FROM encoder_log WHERE id NOT IN (SELECT id FROM encoder_log ORDER BY id DESC LIMIT ?)", (int(keep),)).rowcount
