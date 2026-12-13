# File:         zixi_feed.py
# Purpose:      Reads the Zixi Broadcaster that sends the feed on to Site C (a Raspberry Pi on the studio network) DIRECTLY, and judges the Zixi Feed from what the Zixi itself says: its two UDP
#               inputs (the encoder's multicast streams), its two outputs to Site C, and its own health. The ladder the owner set on 2026-11-18 applies to this feed only: a stream that has
#               been faulty for 45 seconds is AMBER, for 60 seconds RED (never later than 90). Core reads the device; the standby shows and judges the same numbers through a relay.
# Inputs:       The device's own JSON pages (read-only GETs through ZixiLink), the login in two settings (WATCHDOG_ZIXI_USER, WATCHDOG_ZIXI_PASSWORD, Core only), a clock passed in.
# Outputs:      A card block for the dashboard (Feed.snapshot), a verdict per stream for site_c_feed's alarm machinery (Judge.verdict), and mail rows (Feed.details). Nothing here sends mail.
# Dependencies: Python standard library, app.site_c_feed (Verdict, the stream names), app.words. the unpublished design notes says why each rule is what it is.
"""Four rules this file keeps (each has a test):

1. READ ONLY. The device's page has buttons that remove, edit, reset and restart. ZixiLink.get_json refuses any path that is not one of the eight read-only pages in READ_ENDPOINTS, so no
   fault in this file can ever change the device. The one POST is the sign-in form, to LOGIN_PATH.
2. UNKNOWN IS ITS OWN ANSWER. The device answers 200 to everything, even when it means "sign in again" (a short redirect script) or "wrong page" (an empty list beside count 2). A reply that is
   not exactly the expected shape is a failed reading, never a zero and never "fine".
3. NOTHING SECRET OR ADDRESS-LIKE LEAVES THIS FILE. The login is held in memory only; the outputs' host and remote id, the licence, and the device's own address are never copied into a
   block, a log line or a mail row.
4. A REFUSED LOGIN IS A MONITORING PROBLEM, NOT A FAULT OF THE FEED. When the device's password is changed and Core's setting is not, the card says LOGIN REFUSED and the alarm goes back to
   the studio PCs' multicast readings; it does not raise a red alarm about a feed that may be fine.
"""
import copy
import http.client
import json
import logging
import math
import re
import threading
import time
import urllib.parse
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Optional

from app import site_c_feed
from app.words import noun, plural

logger = logging.getLogger("zixi_feed")

HOST, PORT = "192.168.7.113", 4444            # the only device this can ever talk to; no request and no setting can name another
POLL_SECONDS = 5.0
REQUEST_TIMEOUT_SECONDS = 6.0
MAX_BODY_BYTES = 262144                       # the biggest real reply is 51 KB (the hour of history)
LOGIN_PATH = "/login.htm"
LOGIN_RETRY_SECONDS = 60                      # a refused login is not asked again for this long, so a wrong password is not hammered
MISSED_FOR_NO_ANSWER = 2                      # one missed reading is tolerated; two in a row is "no answer"
HISTORY_STEP_SECONDS = 5                      # the device keeps one reading every 5 seconds for an hour
HISTORY_POINTS = 720
SHOWN_BUCKET_POINTS = 6                       # the card shows the LOWEST reading of each 30 seconds, so a dip stays visible: 720 points become 120
FULL_REFRESH_SECONDS = 600                    # the hour of history is re-read now and then so the card's line cannot drift from the device's own
WINDOW_SECONDS = 300                          # a cumulative counter (lost packets) is shown as what it grew by in the last five minutes
RELAY_STALE_SECONDS = 20.0                    # the standby judges from Core's numbers only while the last good answer is this recent
RELAY_MISSES_FOR_NOTICE = 2
MAX_LABEL_CHARS = 40
KBPS_CAP = 100_000_000.0
AMBER_SECONDS, RED_SECONDS, RED_CAP_SECONDS = 45.0, 60.0, 90.0
FLOOR_KBPS = 1000.0                           # "below 1 mb" (his words, 2026-11-08): an input or an output under this carries no feed

# The eight pages this file may ever read. Every other page the device has (add, edit, remove, reset, retrain, restart, set, save, toggle ...) is out of reach by construction.
READ_ENDPOINTS = ("/status.json", "/sys_load.json", "/network_data.json", "/query_udp_stats.json", "/zixi/streams.json", "/zixi/outputs.json", "/input_stream_stats.json", "/output_stream_stats.json")
STREAMS_PATH = "/zixi/streams.json?page=1&pagesize=1000&metadata=1"      # pages count from 1 (the device's own page asks for page 1); page 0 answers an EMPTY list beside count 2
OUTPUTS_PATH = "/zixi/outputs.json?page=1&pagesize=1000"
_SAFE_ID = re.compile(r"[A-Za-z0-9 ._:-]{1,64}")
_SAFE_TEXT = re.compile(r"[^A-Za-z0-9 ._:+/-]")
_SAFE_LOGIN = re.compile(r"[A-Za-z0-9._@+:,!^*()%-]{1,64}")
_PORT_OF = re.compile(r":(\d{1,5})$")
# the stream alert bits the device's own page names (inputs_presentation.js)
INPUT_ALERT_WORDS = ((2, "Low bitrate"), (4, "Maximum bitrate exceeded"), (8, "Unrecovered packets"), (16, "Congested"), (32, "Not RIST"), (64, "High input jitter"))
UDP_COUNTERS = {"UdpInErrors": "in_errors", "UdpRcvbufErrors": "rcvbuf_errors", "UdpSndbufErrors": "sndbuf_errors", "UdpNoPorts": "no_ports"}

FAULT_WORDS = site_c_feed.ZIXI_KIND_WORDS


class ZixiError(Exception):
    """A reading that did not happen. `kind`: unreachable | refused | session | bad_reply | device_error."""

    def __init__(self, kind: str, note: str = ""):
        super().__init__(f"{kind}: {note}" if note else kind)
        self.kind, self.note = kind, note


# ---- Settings -------------------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Settings:
    user: str
    password: str = field(repr=False)                   # never in a printout
    amber_seconds: float = AMBER_SECONDS
    red_seconds: float = RED_SECONDS
    floor_kbps: float = FLOOR_KBPS


def _seconds(environ, name: str, default: float, low: float, high: float) -> float:
    try:
        value = float(str(environ.get(name, "")).strip())
    except ValueError:
        return default
    return value if math.isfinite(value) and low <= value <= high else default


def settings_from_environ(environ) -> tuple:
    """(Settings or None, [problems]). None when no login is stored (the Zixi reader is then simply off) or when it is unsafe to use. The ladder may be tuned but red can never be later
    than 90 seconds and never at or before amber (his rule, 2026-11-18). A problem sentence never repeats a value."""
    user, password = str(environ.get("WATCHDOG_ZIXI_USER", "")).strip(), str(environ.get("WATCHDOG_ZIXI_PASSWORD", ""))
    if not user and not password:
        return None, []
    if not user or not password:
        return None, ["WATCHDOG_ZIXI_USER and WATCHDOG_ZIXI_PASSWORD must both be set, so the Zixi reader is off"]
    for name, value in (("user name", user), ("password", password)):
        if not _SAFE_LOGIN.fullmatch(value):
            return None, [f"the Zixi {name} must be 1 to 64 characters from letters, digits and . _ @ + : , ! ^ * ( ) % - , so the Zixi reader is off"]
    base = ladder_from_environ(environ)
    return Settings(user, password, base.amber_seconds, base.red_seconds, base.floor_kbps), []


def ladder_from_environ(environ) -> Settings:
    """The ladder and the floor with no login (the standby judges Core's relayed readings and never signs in to the device): red is never later than 90 seconds and never at or before amber."""
    amber = _seconds(environ, "WATCHDOG_ZIXI_AMBER_SECONDS", AMBER_SECONDS, 5.0, RED_CAP_SECONDS - 1)
    red = _seconds(environ, "WATCHDOG_ZIXI_RED_SECONDS", RED_SECONDS, 6.0, RED_CAP_SECONDS)
    if red <= amber:
        amber, red = AMBER_SECONDS, RED_SECONDS
    return Settings("", "", amber, red, _seconds(environ, "WATCHDOG_ZIXI_FLOOR_KBPS", FLOOR_KBPS, 1.0, 100000.0))


# ---- Reading the device ---------------------------------------------------------------------------------------------------------------------------------
class ZixiLink:
    """The HTTP side: one session, signed in the way the device's own login form does it (a form POST with the page's Origin and Referer, which it insists on), then plain GETs that carry the
    session cookies and the anti-forgery header the device's own script adds. No redirect is followed and every reply is cut off at MAX_BODY_BYTES."""

    def __init__(self, host: str = HOST, port: int = PORT, timeout: float = REQUEST_TIMEOUT_SECONDS):
        self.host, self.port, self.timeout = host, port, timeout
        self._cookies: dict = {}
        self._csrf: Optional[tuple] = None

    @property
    def signed_in(self) -> bool:
        return self._csrf is not None

    def forget(self) -> None:
        self._cookies, self._csrf = {}, None

    def _request(self, method: str, path: str, headers: dict, body: Optional[bytes] = None):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        try:
            connection.request(method, path, body=body, headers={"Connection": "close", "User-Agent": "Mozilla/5.0 (X11; Linux aarch64) Chrome/120 Safari/537.36", **headers})
            reply = connection.getresponse()
            return reply.status, reply.getheaders(), reply.read(MAX_BODY_BYTES + 1)
        except (OSError, http.client.HTTPException) as exc:
            raise ZixiError("unreachable", type(exc).__name__) from exc
        finally:
            connection.close()

    def login(self, user: str, password: str) -> None:
        self.forget()
        origin = f"http://{self.host}:{self.port}"
        form = urllib.parse.urlencode({"user": user, "pass": password}).encode("ascii")
        status, headers, body = self._request("POST", LOGIN_PATH, {"Content-Type": "application/x-www-form-urlencoded", "Origin": origin, "Referer": origin + "/login.html"}, form)
        if status != 200 or len(body) > MAX_BODY_BYTES:
            raise ZixiError("bad_reply", f"HTTP {status}")
        for name, value in headers:
            if name.lower() == "set-cookie":
                pair = value.split(";", 1)[0]
                if "=" in pair:
                    key, _, cookie = pair.partition("=")
                    self._cookies[key.strip()] = cookie.strip()
        # success is the tiny script `parent.present_error({"error":""})` plus the anti-forgery cookie; anything else (the login page again, a message in `error`) is a refusal
        if b'"error":""' not in body or "acsrf-broadcaster" not in self._cookies:
            self.forget()
            raise ZixiError("refused")
        name, _, token = urllib.parse.unquote(self._cookies["acsrf-broadcaster"]).partition("=")
        if not name or not token:
            self.forget()
            raise ZixiError("bad_reply", "anti-forgery cookie not understood")
        self._csrf = (name, token)

    def get_json(self, path: str):
        endpoint = path.split("?", 1)[0]
        if endpoint not in READ_ENDPOINTS:                  # rule 1: this can read these eight pages and nothing else
            raise ZixiError("bad_reply", "not a read-only page")
        if self._csrf is None:
            raise ZixiError("session", "not signed in")
        headers = {"X-Requested-With": "XMLHttpRequest", "Referer": f"http://{self.host}:{self.port}/index.html", self._csrf[0]: self._csrf[1],
                   "Cookie": "; ".join(f"{key}={value}" for key, value in self._cookies.items())}
        status, _, body = self._request("GET", path, headers)
        if len(body) > MAX_BODY_BYTES:
            raise ZixiError("bad_reply", "reply too large")
        text = body.decode("utf-8", "replace")
        if text.startswith("window.top.location"):          # the device's way of saying "sign in again"
            raise ZixiError("session")
        if status == 500:
            raise ZixiError("device_error", "HTTP 500")
        if status != 200:
            raise ZixiError("bad_reply", f"HTTP {status}")
        try:
            doc = json.loads(text)
        except ValueError as exc:
            raise ZixiError("bad_reply", "not JSON") from exc
        if not isinstance(doc, dict):
            raise ZixiError("bad_reply", "not an object")
        return doc


# ---- Parsing: strict, bounded, never trusting (rule 2) -------------------------------------------------------------------------------------------------------
def _num(value, low: float = 0.0, high: float = 1e15) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and low <= number <= high else None


def _int(value, low: int = 0, high: int = 10**15) -> Optional[int]:
    number = _num(value, low, high)
    return int(number) if number is not None else None


def _label(value, limit: int = MAX_LABEL_CHARS) -> str:
    return _SAFE_TEXT.sub("", value)[:limit].strip() if isinstance(value, str) else ""


def _port(source) -> Optional[str]:
    found = _PORT_OF.search(source) if isinstance(source, str) else None
    return found.group(1) if found else None


def _kbps(bps) -> Optional[float]:
    number = _num(bps, 0, KBPS_CAP * 1000)
    return None if number is None else round(number / 1000.0, 1)


def _need(doc: dict, *names) -> None:
    for name in names:
        if name not in doc:
            raise ZixiError("bad_reply", f"missing {name}")


def parse_status(doc: dict) -> dict:
    _need(doc, "inputs", "outputs", "local_in_kbps", "remote_out_kbps")
    totals = {"inputs": _int(doc["inputs"]), "outputs": _int(doc["outputs"]), "in_kbps": _num(doc["local_in_kbps"], 0, KBPS_CAP), "out_kbps": _num(doc["remote_out_kbps"], 0, KBPS_CAP)}
    if None in totals.values():
        raise ZixiError("bad_reply", "totals out of range")
    machine = doc.get("machine") if isinstance(doc.get("machine"), dict) else {}
    os_info = doc.get("os") if isinstance(doc.get("os"), dict) else {}
    ram = _num(machine.get("ram_installed"), 0, 1e15)
    return {"totals": totals, "hardware": {"model": _label(machine.get("machine_model"), 48) or None, "cpu": _label(machine.get("cpu_brand")) or None,
                                           "cores": _int(machine.get("number_of_cores"), 0, 1024), "ram_gb": round(ram / 1073741824, 1) if ram else None,
                                           "os": _label(os_info.get("caption"), 48) or None}}


def parse_sys_load(doc: dict) -> dict:
    _need(doc, "cpu_load", "memory_use", "disk_space", "up_time")
    cpu, memory, free_fraction, uptime = _num(doc["cpu_load"], 0, 100), _num(doc["memory_use"], 0, 100), _num(doc["disk_space"], 0, 1), _int(doc["up_time"])
    if None in (cpu, memory, free_fraction, uptime):
        raise ZixiError("bad_reply", "load out of range")
    return {"cpu_pct": round(cpu, 1), "mem_pct": round(memory, 1), "disk_used_pct": round((1 - free_fraction) * 100, 1), "up_s": uptime,
            "disk_free_gb": round(_num(doc.get("disk_available"), 0, 1e18) / 1e9, 1) if _num(doc.get("disk_available"), 0, 1e18) is not None else None,
            "cpu_limit": _int(doc.get("cpu_limit"), 0, 100), "mem_limit": _int(doc.get("mem_limit"), 0, 100), "disk_limit": _int(doc.get("disk_limit"), 0, 100)}


def parse_network(doc: dict) -> Optional[dict]:
    devices = doc.get("devices")
    if not isinstance(devices, list) or not devices or not isinstance(devices[0], dict):
        return None
    first = devices[0]
    return {"speed_mbit": _int(first.get("speed_value"), 0, 1_000_000), "full_duplex": first.get("full_duplex") if isinstance(first.get("full_duplex"), bool) else None,
            "mtu": _int(first.get("mtu"), 0, 100000), "active": first.get("active") if isinstance(first.get("active"), bool) else None}


def parse_udp(doc: dict) -> Optional[dict]:
    lines, found = doc.get("stats"), {}
    if not isinstance(lines, list):
        return None
    for line in lines:
        name, _, value = str(line).partition("\t")
        value = value.strip()
        if name in UDP_COUNTERS and value.isdigit() and len(value) <= 18:
            found[UDP_COUNTERS[name]] = int(value)
    return found or None


def _counted(doc: dict, key: str) -> list:
    """The list under `key`, proven to be the whole list: the device answers a wrong page number with an empty list beside the real count, which must never read as 'no streams'."""
    items, count = doc.get(key), doc.get("count")
    if not isinstance(items, list) or not isinstance(count, int) or isinstance(count, bool) or count != len(items):
        raise ZixiError("bad_reply", f"{key} do not match their count")
    return items


def _alerts(bits) -> list:
    number = _int(bits, 0, 1 << 30) or 0
    return [word for bit, word in INPUT_ALERT_WORDS if number & bit]


def parse_streams(doc: dict) -> list:
    out = []
    for item in _counted(doc, "streams"):
        if not isinstance(item, dict):
            raise ZixiError("bad_reply", "an input is not an object")
        source = item.get("source")
        out.append({"id": item.get("id") if isinstance(item.get("id"), str) and _SAFE_ID.fullmatch(item["id"]) else None, "label": _label(item.get("id")), "source": _label(source, 32),
                    "port": _port(source), "type": _label(item.get("type_string") or item.get("type"), 16), "status": _label(item.get("status"), 20), "error": _label(item.get("error"), 30),
                    "kbps": _kbps(item.get("bitrate")), "max_kbps": _kbps(item.get("maxbitrate")), "alerts": _alerts(item.get("stream_alerts")), "up_s": _int(item.get("up_time_seconds")),
                    "connections": _int(item.get("connections")), "disconnections": _int(item.get("disconnections")), "clients": _int(item.get("clients"))})
    return out


def parse_outputs(doc: dict) -> list:
    out = []
    for item in _counted(doc, "outputs"):
        if not isinstance(item, dict):
            raise ZixiError("bad_reply", "an output is not an object")
        out.append({"id": item.get("id") if isinstance(item.get("id"), str) and _SAFE_ID.fullmatch(item["id"]) else None, "name": _label(item.get("name")).replace("_", " "),
                    "stream_id": item.get("stream_id") if isinstance(item.get("stream_id"), str) and _SAFE_ID.fullmatch(item["stream_id"]) else None, "type": _label(item.get("type"), 16),
                    "status": _label(item.get("status"), 20), "kbps": _kbps(item.get("bitrate")), "latency_ms": _int(item.get("latency"), 0, 600000), "up_s": _int(item.get("up_time_seconds")),
                    "connections": _int(item.get("connections")), "disconnections": _int(item.get("disconnections")), "error": _label(item.get("error_string"), 30),
                    "alert_code": _int(item.get("alerts"), 0, 1 << 30) or 0})
    return out


def parse_input_stats(doc: dict) -> dict:
    net, arq = doc.get("net") if isinstance(doc.get("net"), dict) else {}, doc.get("arq") if isinstance(doc.get("arq"), dict) else {}
    ipg_max = _num(net.get("ipg_max"), 0, 1e12)
    analysis = doc.get("tr101_status") if isinstance(doc.get("tr101_status"), dict) else {}
    return {"packets_per_s": _int(net.get("packet_rate")), "jitter_ms": _int(net.get("jitter")), "loss_pct": round(_num(net.get("loss_millipercent"), 0, 1e9) / 1000.0, 3) if _num(net.get("loss_millipercent"), 0, 1e9) is not None else None,
            "dropped": _int(net.get("dropped")), "out_of_order": _int(net.get("out_of_order")), "duplicates": _int(net.get("duplicates")), "burst_loss": _int(net.get("burst_loss")),
            "gap_max_ms": round(ipg_max / 90.0, 1) if ipg_max is not None else None,                  # the device counts gaps in 90 kHz ticks (its own page divides by 90)
            "arq_lost": _int(arq.get("lost")), "arq_recovered": _int(arq.get("recovered")),
            "tr101_ok": (analysis.get("p1_ok") and analysis.get("p2_ok")) if isinstance(analysis.get("p1_ok"), bool) and isinstance(analysis.get("p2_ok"), bool) else None}


def parse_output_stats(doc: dict) -> dict:
    net, arq = doc.get("net") if isinstance(doc.get("net"), dict) else {}, doc.get("arq") if isinstance(doc.get("arq"), dict) else {}
    loss = _num(net.get("loss_millipercent"), 0, 1e9)
    return {"packets_per_s": _int(net.get("packet_rate")), "rtt_ms": _int(net.get("rtt")), "jitter_ms": _int(net.get("jitter")), "loss_pct": round(loss / 1000.0, 3) if loss is not None else None,
            "dropped": _int(net.get("dropped")), "burst_loss": _int(net.get("burst_loss")), "congestion_pct": _int(arq.get("congestion"), 0, 100),
            "arq_lost": _int(arq.get("lost")), "arq_recovered": _int(arq.get("recovered")), "arq_resent": _int(arq.get("resent"))}


def parse_history(doc: dict) -> Optional[dict]:
    """The device's own last hour of total bitrate, from `status.json?full=1`: two lists of [milliseconds before now, kbit/s], oldest first. None unless both lists are whole and equal."""
    lists = []
    for key in ("input_bitrate_history", "output_bitrate_history"):
        raw = doc.get(key)
        if not isinstance(raw, list) or not raw:
            return None
        values = []
        for pair in raw[-HISTORY_POINTS:]:
            if not isinstance(pair, list) or len(pair) != 2 or _num(pair[1], 0, KBPS_CAP) is None or _num(pair[0], -1e9, 1e9) is None:
                return None
            values.append((float(pair[0]) / 1000.0, float(pair[1])))
        lists.append(values)
    if len(lists[0]) != len(lists[1]):
        return None
    return {"ago_s": [point[0] for point in lists[0]], "in_kbps": [point[1] for point in lists[0]], "out_kbps": [point[1] for point in lists[1]]}


# ---- What each stream's chain is doing (pure) -----------------------------------------------------------------------------------------------------------
def input_for(inputs: list, stream: str) -> Optional[dict]:
    return next((row for row in inputs if row["port"] == stream), None)


def output_for(outputs: list, input_row: Optional[dict]) -> Optional[dict]:
    return None if input_row is None or not input_row["id"] else next((row for row in outputs if row["stream_id"] == input_row["id"]), None)


def input_fact(row: Optional[dict], floor_kbps: float) -> str:
    """ok | missing | down (not Connected) | no_signal (Connected but under the floor: the device itself calls a UDP input with no bitrate 'Listening', so the bitrate decides, not the status)."""
    if row is None:
        return "missing"
    if row["status"] != "Connected":
        return "down"
    return "ok" if row["kbps"] is not None and row["kbps"] >= floor_kbps else "no_signal"


def output_fact(row: Optional[dict], floor_kbps: float) -> str:
    """ok | missing | disconnected | no_data. Taken from the output LIST (its status and bitrate), never from the per-output stats call, whose wrong-parameter answer is a believable all-zero."""
    if row is None:
        return "missing"
    if row["status"] != "Connected":
        return "disconnected"
    return "ok" if row["kbps"] is not None and row["kbps"] >= floor_kbps else "no_data"


def stream_facts(inputs: list, outputs: list, floor_kbps: float) -> dict:
    facts = {}
    for stream in site_c_feed.STREAMS:
        row = input_for(inputs, stream)
        facts[stream] = {"input": input_fact(row, floor_kbps), "output": output_fact(output_for(outputs, row), floor_kbps)}
    return facts


# ---- The ladder: how long a stream has been faulty (pure apart from its own memory) ---------------------------------------------------------------------------
class Judge:
    """Turns "what is wrong with each stream now" into the 45 / 60 second ladder. Any fault on a stream (its Zixi input without a signal, its Zixi output to Site C down, or the Zixi device not
    answering) starts that stream's clock; a healthy reading stops it. Under the amber time the stream is still OK (a 15 second dip, which the device's own hour shows now and then, is
    ignored); at the amber time it is a WARNING; at the red time it is CRITICAL, which raises the alarm. `active` False means the Zixi is not a usable basis (not set up, a refused login,
    nothing read yet, the relay gone quiet), and verdict() then returns None so the studio PCs' multicast judge decides."""

    def __init__(self, settings: Settings):
        self._settings = settings
        self._lock = threading.Lock()
        self._active = False
        self._since: dict = {}

    @staticmethod
    def _kind(reachable: bool, fact: Optional[dict]) -> Optional[str]:
        if not reachable:
            return "zixi_device"
        if fact is None or fact["input"] != "ok":
            return "zixi_input"
        return "zixi_output" if fact["output"] != "ok" else None

    def update(self, now: float, active: bool, reachable: bool, facts: Optional[dict]) -> None:
        with self._lock:
            self._active = active
            if not active:
                self._since.clear()
                return
            for stream in site_c_feed.STREAMS:
                kind = self._kind(reachable, (facts or {}).get(stream))
                if kind is None:
                    self._since.pop(stream, None)
                elif stream in self._since:
                    self._since[stream] = (kind, self._since[stream][1])      # the kind may change inside one fault; the clock keeps its start
                else:
                    self._since[stream] = (kind, now)

    def seconds_faulty(self, stream: str, now: float) -> Optional[float]:
        with self._lock:
            held = self._since.get(stream)
        return None if held is None else max(0.0, now - held[1])

    def verdict(self, stream: str, now: float) -> Optional[site_c_feed.Verdict]:
        with self._lock:
            active, held = self._active, self._since.get(stream)
        if not active:
            return None
        if held is None:
            return site_c_feed.Verdict("ok", None, "OK", "", (), True)
        kind, since = held
        lasted = max(0.0, now - since)
        cause = f"{default_cause(kind)} for {site_c_feed._duration(lasted)}"
        if lasted >= self._settings.red_seconds:
            return site_c_feed.Verdict("critical", kind, FAULT_WORDS[kind], cause[:80], (), False)
        if lasted >= self._settings.amber_seconds:
            return site_c_feed.Verdict("warning", None, "WARNING", cause[:120], (), False)
        return site_c_feed.Verdict("ok", None, "OK", cause[:120] + f" (watching: amber at {int(self._settings.amber_seconds)} s)", (), False)


def default_cause(kind: str) -> str:
    return {"zixi_input": "Zixi input has no signal", "zixi_output": "Zixi output to Site C is down", "zixi_device": "Zixi device is not answering"}[kind]


# ---- The reader that holds the newest reading (Core) -------------------------------------------------------------------------------------------------------
class _Counter:
    """A cumulative device counter shown as what it grew by in the last five minutes. A counter that goes DOWN (the device was restarted or its stats were reset) starts the window again."""

    def __init__(self):
        self._points: deque = deque()

    def add(self, now: float, value: Optional[int]) -> Optional[int]:
        if value is None:
            return None
        if self._points and value < self._points[-1][1]:
            self._points.clear()
        self._points.append((now, value))
        while len(self._points) > 1 and now - self._points[0][0] > WINDOW_SECONDS:
            self._points.popleft()
        return value - self._points[0][1] if len(self._points) > 1 else None


STATE_WORDS = {"online": "ONLINE", "no_answer": "NO ANSWER", "login_refused": "LOGIN REFUSED", "waiting": "WAITING"}


class Feed:
    """Reads the Zixi in the background and holds the newest reading. poll_once() runs in one thread; snapshot(), verdict() and details() may be called from any."""

    def __init__(self, settings: Settings, link, monotonic: Optional[Callable] = None, wall: Optional[Callable] = None):
        self._settings, self._link = settings, link
        self._mono = monotonic or time.monotonic
        self._wall = wall or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self.judge = Judge(settings)
        self._view: Optional[dict] = None
        self._read_at = 0.0
        self._wall_at: Optional[str] = None
        self._seq = 0
        self._fails = 0
        self._refused = False
        self._retry_at = 0.0
        self._history = {"in": deque(maxlen=HISTORY_POINTS), "out": deque(maxlen=HISTORY_POINTS)}
        self._full_at = -1e9
        self._counters: dict = {}

    # -- reading
    def _fetch_all(self, want_full: bool) -> dict:
        link, got = self._link, {}
        got["status"] = parse_status(link.get_json("/status.json"))
        got["load"] = parse_sys_load(link.get_json("/sys_load.json"))
        got["inputs"] = parse_streams(link.get_json(STREAMS_PATH))
        got["outputs"] = parse_outputs(link.get_json(OUTPUTS_PATH))
        got["input_stats"], got["output_stats"] = {}, {}
        for row in got["inputs"]:
            got["input_stats"][row["id"]] = self._optional(lambda row=row: parse_input_stats(link.get_json("/input_stream_stats.json?id=" + urllib.parse.quote(row["id"])))) if row["id"] else None
        for row in got["outputs"]:
            if row["id"] and row["stream_id"]:
                path = "/output_stream_stats.json?id=" + urllib.parse.quote(row["id"]) + "&stream=" + urllib.parse.quote(row["stream_id"])
                got["output_stats"][row["id"]] = self._optional(lambda path=path: parse_output_stats(link.get_json(path)))
        got["udp"] = self._optional(lambda: parse_udp(link.get_json("/query_udp_stats.json")))
        got["network"] = self._optional(lambda: parse_network(link.get_json("/network_data.json")))
        got["history"] = self._optional(lambda: parse_history(link.get_json("/status.json?full=1"))) if want_full else None
        return got

    @staticmethod
    def _optional(read):
        """A detail that fails (a 500 from one stats page, an odd reply) leaves that detail out; it never fails the reading, and it is never invented."""
        try:
            return read()
        except ZixiError as exc:
            if exc.kind in ("session", "unreachable"):
                raise
            return None

    def poll_once(self) -> None:
        now = self._mono()
        if self._refused and now < self._retry_at:
            return
        try:
            got = self._read_with_session(now)
        except ZixiError as exc:
            self._failed(exc, now)
            return
        self._apply(got, now, self._wall().isoformat())

    def _read_with_session(self, now: float) -> dict:
        want_full = now - self._full_at >= FULL_REFRESH_SECONDS or not self._history["in"]
        for attempt in (1, 2):
            if not self._link.signed_in:
                self._link.login(self._settings.user, self._settings.password)
            try:
                return self._fetch_all(want_full)
            except ZixiError as exc:
                if exc.kind == "session" and attempt == 1:
                    self._link.forget()                              # signed out by the device: sign in again once, then read
                    continue
                raise
        raise ZixiError("session")

    def _failed(self, exc: ZixiError, now: float) -> None:
        with self._lock:
            before = self._public_state()
            if exc.kind == "refused":
                self._refused, self._retry_at = True, now + LOGIN_RETRY_SECONDS
            else:
                self._fails += 1
            after = self._public_state()
        # rule 4: a refused login is not a fault of the feed (no Zixi basis, the studio PCs decide); anything else that stops a reading counts as the device not answering
        self.judge.update(now, after != "login_refused", False, None)
        if after != before:
            logger.log(logging.WARNING if after in ("no_answer", "login_refused") else logging.INFO, "[zixi_feed] the Zixi is now %s (%s)", after, exc.kind)

    def _apply(self, got: dict, now: float, stamp: str) -> None:
        facts = stream_facts(got["inputs"], got["outputs"], self._settings.floor_kbps)
        view = self._build_view(got, now, facts)
        with self._lock:
            before = self._public_state()
            self._view, self._read_at, self._wall_at, self._seq, self._fails, self._refused = view, now, stamp, self._seq + 1, 0, False
            self._remember_history(got, now)
            after = self._public_state()
        self.judge.update(now, True, True, facts)
        if after != before:
            logger.info("[zixi_feed] the Zixi is now %s", after)

    def _remember_history(self, got: dict, now: float) -> None:
        full = got.get("history")
        if full:
            self._full_at = now
            self._history["in"].clear()
            self._history["out"].clear()
            for ago, i_kbps, o_kbps in zip(full["ago_s"], full["in_kbps"], full["out_kbps"]):
                self._history["in"].append((now + ago, i_kbps))
                self._history["out"].append((now + ago, o_kbps))
        totals = got["status"]["totals"]
        if not self._history["in"] or now - self._history["in"][-1][0] >= HISTORY_STEP_SECONDS - 0.5:
            self._history["in"].append((now, totals["in_kbps"]))
            self._history["out"].append((now, totals["out_kbps"]))

    def _delta(self, key: str, now: float, value) -> Optional[int]:
        return self._counters.setdefault(key, _Counter()).add(now, value)

    def _build_view(self, got: dict, now: float, facts: dict) -> dict:
        inputs = []
        for row in got["inputs"]:
            stats = got["input_stats"].get(row["id"]) or {}
            lost_5m = self._delta("in-dropped:" + str(row["id"]), now, stats.get("dropped"))
            inputs.append({**row, "stats": stats or None, "dropped_5m": lost_5m, "id": None})                    # the device's own ids are not sent on: the card names inputs by role
        outputs = []
        for row in got["outputs"]:
            stats = got["output_stats"].get(row["id"]) or {}
            outputs.append({**row, "stats": stats or None, "lost_5m": self._delta("out-lost:" + str(row["id"]), now, stats.get("arq_lost")),
                            "recovered_5m": self._delta("out-rec:" + str(row["id"]), now, stats.get("arq_recovered")), "id": None, "stream_id": None})
        udp = got.get("udp")
        udp_view = None
        if udp:
            udp_view = {**udp, "rcvbuf_errors_5m": self._delta("udp-rcvbuf", now, udp.get("rcvbuf_errors")), "in_errors_5m": self._delta("udp-in", now, udp.get("in_errors"))}
        return {"hardware": got["status"]["hardware"], "totals": got["status"]["totals"], "load": got["load"], "network": got.get("network"), "udp": udp_view, "inputs": inputs, "outputs": outputs,
                "streams": [self._stream_view(stream, got, facts) for stream in site_c_feed.DISPLAY_ORDER]}

    @staticmethod
    def _stream_view(stream: str, got: dict, facts: dict) -> dict:
        role, label = site_c_feed.STREAM_ROLES[stream]
        row = input_for(got["inputs"], stream)
        out = output_for(got["outputs"], row)
        return {"stream": stream, "role": role, "label": label, "input": facts[stream]["input"], "output": facts[stream]["output"],
                "input_index": None if row is None else got["inputs"].index(row), "output_index": None if out is None else got["outputs"].index(out)}

    # -- answering
    def _public_state(self) -> str:
        if self._refused:
            return "login_refused"
        if self._fails >= MISSED_FOR_NO_ANSWER:
            return "no_answer"
        return "online" if self._view is not None else "waiting"

    def _shown_history(self, now: float) -> dict:
        """The hour as 30 second steps, each the LOWEST reading inside it (a dip must stay visible on a small chart). The steps are anchored to the clock, not to the newest reading, so an
        older step never changes when a new reading arrives and the line does not shimmer."""
        step = HISTORY_STEP_SECONDS * SHOWN_BUCKET_POINTS

        def lowest(points) -> list:
            buckets: dict = {}
            for at, value in points:
                key = int(at // step)
                buckets[key] = min(buckets.get(key, value), value)
            if not buckets:
                return []
            return [round(buckets[key], 1) if key in buckets else None for key in range(min(buckets), max(buckets) + 1)]
        newest = self._history["in"][-1][0] if self._history["in"] else None
        return {"step_s": step, "in_kbps": lowest(self._history["in"]), "out_kbps": lowest(self._history["out"]), "newest_age_s": None if newest is None else int(now - newest)}

    def snapshot(self) -> dict:
        now = self._mono()
        with self._lock:
            state, view = self._public_state(), copy.deepcopy(self._view)
            age = None if self._view is None else int(now - self._read_at)
            history = self._shown_history(now) if self._view is not None else None
            seq, stamp = self._seq, self._wall_at
        streams = []
        for item in (view or {}).get("streams", []):
            verdict = self.judge.verdict(item["stream"], now)
            lasted = self.judge.seconds_faulty(item["stream"], now)
            streams.append({**item, "level": verdict.level if verdict else None, "word": verdict.word if verdict else None, "cause": verdict.cause if verdict else "",
                            "faulty_s": None if lasted is None else int(lasted)})
        block = {"configured": True, "state": state, "word": STATE_WORDS[state], "age_s": age, "seq": seq, "updated_at": stamp, "poll_s": POLL_SECONDS, "basis": "zixi", "history": history,
                 "ladder": {"amber_s": int(self._settings.amber_seconds), "red_s": int(self._settings.red_seconds), "floor_kbps": self._settings.floor_kbps}}
        block.update({key: (view or {}).get(key) for key in ("hardware", "totals", "load", "network", "udp", "inputs", "outputs")})
        block["streams"] = streams
        return block

    def verdict(self, stream: str, now: Optional[float] = None) -> Optional[site_c_feed.Verdict]:
        return self.judge.verdict(stream, self._mono() if now is None else now)

    def details(self, stream: str) -> list:
        """Rows for the alarm e-mail: what the Zixi itself says about this stream. No address, no id, no host."""
        with self._lock:
            view, state = self._view, self._public_state()
        if view is None:
            return [("Zixi device", "never read since Core started")]
        rows = []
        if state == "no_answer":
            rows.append(("Zixi device", "not answering (the numbers below are the last it gave)"))
        item = next((entry for entry in view["streams"] if entry["stream"] == stream), None)
        if item and item["input_index"] is not None:
            row = view["inputs"][item["input_index"]]
            rows.append(("Zixi input", f"{row['status'] or 'unknown'}, {_mbit(row['kbps'])}"))
        else:
            rows.append(("Zixi input", "not found on the device"))
        if item and item["output_index"] is not None:
            row = view["outputs"][item["output_index"]]
            rows.append(("Zixi output to Site C", f"{row['status'] or 'unknown'}, {_mbit(row['kbps'])}" + (f", round trip {row['stats']['rtt_ms']} ms" if row["stats"] and row["stats"].get("rtt_ms") is not None else "")))
        else:
            rows.append(("Zixi output to Site C", "not found on the device"))
        return rows


def _mbit(kbps) -> str:
    return "no reading" if kbps is None else f"{kbps / 1000:.2f} Mbit/s"


# ---- The standby's copy: Core's block, relayed -------------------------------------------------------------------------------------------------------------
def _is_block(block) -> bool:
    return (isinstance(block, dict) and block.get("state") in STATE_WORDS and isinstance(block.get("streams"), list) and len(block["streams"]) <= 4
            and all(isinstance(item, dict) and item.get("stream") in site_c_feed.STREAMS and item.get("input") in ("ok", "missing", "down", "no_signal")
                    and item.get("output") in ("ok", "missing", "disconnected", "no_data") for item in block["streams"]))


class Relay:
    """The Zixi Feed on the STANDBY. The standby is not on the studio network and cannot read the device, so it asks Core (the internal-key door, every few seconds) for the block Core's
    own reader made, shows it, and judges it with its own 45 / 60 second clocks. When Core's answer is older than RELAY_STALE_SECONDS (Core is down) there is NO Zixi basis: the studio
    PCs' multicast readings decide, exactly as before. `ask` returns (status, data) like the peer call."""

    def __init__(self, ask: Callable, settings: Settings, monotonic: Optional[Callable] = None):
        self._ask, self._settings = ask, settings
        self._mono = monotonic or time.monotonic
        self._lock = threading.Lock()
        self.judge = Judge(settings)
        self._block: Optional[dict] = None
        self._at = 0.0
        self._fails = 0
        self._none = False

    def poll_once(self) -> None:
        try:
            status, data = self._ask()
        except Exception:  # noqa: BLE001 -- a broken call is a failed ask, never a stopped loop
            status, data = None, {}
        now = self._mono()
        with self._lock:
            if status == 404 or (status == 200 and isinstance(data, dict) and "zixi" in data and data["zixi"] is None):
                self._none, self._block, self._fails = True, None, 0
            elif status == 200 and isinstance(data, dict) and _is_block(data.get("zixi")):
                self._none, self._block, self._at, self._fails = False, copy.deepcopy(data["zixi"]), now, 0
            else:
                self._fails += 1
            block, none = self._block, self._none
        if none or block is None or now - self._at > RELAY_STALE_SECONDS:
            self.judge.update(now, False, False, None)
            return
        state = block["state"]
        facts = {item["stream"]: {"input": item["input"], "output": item["output"]} for item in block["streams"]}
        self.judge.update(now, state in ("online", "no_answer"), state == "online", facts)

    def snapshot(self) -> Optional[dict]:
        now = self._mono()
        with self._lock:
            if self._none:
                return None
            if self._block is None:
                return None
            age = now - self._at
            block = copy.deepcopy(self._block)
        if age > RELAY_STALE_SECONDS:
            return {**block, "state": "no_answer", "word": "UNKNOWN", "stale": True, "via": "core-lost", "age_s": int(age + (block.get("age_s") or 0)),
                    "streams": [{**item, "level": None, "word": None, "cause": "", "faulty_s": None} for item in block["streams"]]}
        streams = []
        for item in block["streams"]:
            verdict = self.judge.verdict(item["stream"], now)
            lasted = self.judge.seconds_faulty(item["stream"], now)
            streams.append({**item, "level": verdict.level if verdict else None, "word": verdict.word if verdict else None, "cause": verdict.cause if verdict else "",
                            "faulty_s": None if lasted is None else int(lasted)})
        return {**block, "streams": streams, "via": "core"}

    def verdict(self, stream: str, now: Optional[float] = None) -> Optional[site_c_feed.Verdict]:
        now = self._mono() if now is None else now
        with self._lock:
            usable = self._block is not None and not self._none and now - self._at <= RELAY_STALE_SECONDS
        return self.judge.verdict(stream, now) if usable else None

    def details(self, stream: str) -> list:
        block = self.snapshot()
        if not block or block.get("via") != "core":
            return [("Zixi device", "Core, which reads it, is not reachable from the standby")]
        item = next((entry for entry in block["streams"] if entry["stream"] == stream), None)
        rows = [("Zixi device", "not answering (as Core reports)")] if block["state"] == "no_answer" else []
        if item:
            rows += [("Zixi input", item["input"].replace("_", " ")), ("Zixi output to Site C", item["output"].replace("_", " "))]
        return rows


__all__ = ["Feed", "Relay", "Judge", "ZixiLink", "ZixiError", "Settings", "settings_from_environ", "ladder_from_environ", "stream_facts", "noun", "plural"]
