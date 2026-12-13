# File:         encoder_feed.py
# Purpose:      The live view of the four stream ENCODERS for the dashboard's Encoders card (the unpublished design notes): one read-only request to each encoder every few seconds
#               (GET /get_status, the same one the encoder's own status page makes), the reply understood and worked out into what a person wants to see (CPU, temperature, memory,
#               inputs, every stream and where it goes, the Zixi multicast feed, rates, amber and red rules), and the four states an encoder can be in.
# Inputs:       The fixed list of encoders (app.encoders.ENCODERS), the encoder login (the same two settings the restart buttons use, Core only) and a link that does the request.
# Outputs:      A plain, JSON-safe dict (snapshot()) for the dashboard's live frame. Nothing is written anywhere.
# Dependencies: Python standard library, app.encoders (the Digest login and the fixed list). Only Core is on the studio network, so only Core ever runs this.
"""What is asked, and what is never asked or sent.

Asked: ONE path, /get_status, on the four fixed encoders, and never anything else (not /get_sys, which holds the admin password in clear, not /reboot, not any set_* address). The
addresses come from the fixed list and nothing a request or a setting says can change them. Core asks every few seconds in the background; the dashboards are pushed what Core
last read, so ten open pages cost the encoders what none does.

Sent to a page: names, states, numbers, and for each push only the service and the host. Never a stream key or any query string, the login, the admin password, an encoder's own
address or a page's address. Every host and label is cut to safe characters and a length, because the encoder is a small device on a network and its text is not trusted.

A reply that is not a status page (not XML, too big, a DOCTYPE or an entity, the wrong root) is refused whole and counts as a failed reading. The XML is only parsed after those
checks, so nothing in it can expand.
"""
import concurrent.futures
import copy
import http.client
import logging
import re
import threading
import time
import xml.etree.ElementTree as ET  # nosec B405 -- only ever fed text that parse_status has checked: no DOCTYPE, no entity, a size limit, from a fixed device on the studio network
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from app import encoders
from app.words import noun

logger = logging.getLogger("watchdog.encoder_feed")

STATUS_PATH = "/get_status"
HTTP_PORT = 80
POLL_SECONDS = 5.0
REQUEST_TIMEOUT_SECONDS = 5.0
MAX_BODY_BYTES = 262144                  # the biggest real reply is 21 KB
MISSED_FOR_NO_ANSWER = 2                 # one missed reading is tolerated; two in a row is "no answer"
LOGIN_RETRY_SECONDS = 60                 # a refused login is not asked again for this long, so a wrong login is not hammered
RATE_MIN_SECONDS, RATE_MAX_SECONDS = 1.0, 60.0
CPU_WARN, TEMP_WARN, TEMP_CRIT, MEM_USED_WARN = 85, 85, 95, 90
FPS_LOW_RATIO = 0.8
HOST_CHARS, LABEL_CHARS = 60, 40

TITLES = {"site_c": "Site C encoder", "usa_roku": "USA Roku encoder", "caribbean_roku": "Caribbean Roku encoder", "usa_backup": "Backup encoder"}
NET_WORDS = {1: "Internet reachable", 2: "Internet addresses reachable", 3: "Local network only", 4: "Local network only"}
STREAM_NAMES = ("main", "sub 1", "sub 2", "sub 3")
CODECS = {96: "H.264", 265: "H.265"}
REPORT_ONLINE_SECONDS = 45.0              # a reading sent by a studio PC counts as live for this long (MAIN's heartbeat alone can be 18 s apart, and its reading up to 5 s older than that)
REPORT_MAX_AGE_SECONDS = 600.0           # a reading older than this when it arrives is not believed
REASON_CHARS = 40
RELAY_STALE_SECONDS = 20.0               # the standby shows Core's numbers as live for this long after the last good answer
RELAY_MISSES_FOR_NOTICE = 2              # with nothing ever read, two failed asks in a row put up a card that says Core cannot be reached
UNREACHABLE_TEXT = "Core is not reachable from this node, so the encoders cannot be read from here"
ZIXI_NOTE = "The studio PCs report what they receive of these groups in the Zixi Feed card."


class StatusError(ValueError):
    """A reply that cannot be used. The message is one short plain phrase and never holds any of the reply."""


@dataclass(frozen=True)
class FetchResult:
    state: str            # ok | unreachable | refused_login | error
    body: str = ""
    note: str = ""


# ---- Reading the reply ------------------------------------------------------------------------------------------------------------------------------------
_DECLARATION = re.compile(r"<!(?!--)")
_INT = re.compile(r"-?\d{1,18}")
_SAFE_TEXT = re.compile(r"[^A-Za-z0-9 ._:+/-]")
_HOST_UNSAFE = re.compile(r"[^A-Za-z0-9.:_-]")
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/\s]*@)?([^/?#\s]*)")
_MULTICAST = re.compile(r"^udp://@?(\d{1,3}(?:\.\d{1,3}){3}):(\d{1,5})")
_PORT = re.compile(r":(\d{1,5})(?:[/?#].*)?$")
_UPTIME = re.compile(r"^(\d+)-(\d+)-(\d+) (\d+):(\d+):(\d+)$")


def _int(text) -> Optional[int]:
    text = (text or "").strip()
    return int(text) if _INT.fullmatch(text) else None


def _text(text, limit: int = 40) -> Optional[str]:
    cleaned = _SAFE_TEXT.sub("", (text or "").strip())[:limit].strip()
    return cleaned or None


def _child_int(node, tag) -> Optional[int]:
    return _int(node.findtext(tag))


def _id(node, fallback: int) -> int:
    found = _int(node.get("id"))
    return found if found is not None and 0 <= found < 64 else fallback


def parse_status(text) -> dict:
    """The reply as a plain dict of numbers and short strings, or StatusError. Unknown or garbled values become None; they are never a reason to fail the whole reading."""
    if not isinstance(text, str) or not text.strip():
        raise StatusError("empty reply")
    if len(text) > MAX_BODY_BYTES:
        raise StatusError("reply too large")
    if _DECLARATION.search(text):
        raise StatusError("reply has a declaration")
    try:
        root = ET.fromstring(text)  # nosec B314 -- no DOCTYPE and no entity can be in `text` (checked above), so there is nothing to expand
    except ET.ParseError:
        raise StatusError("reply is not XML") from None
    if root.tag != "status":
        raise StatusError("reply is not a status page")
    reading = {name: _child_int(root, tag) for name, tag in (("cpu", "cpuusage"), ("temp", "cpu_junction_temperature"), ("mem_free", "memoryfree"), ("mem_total", "memorytotal"),
                                                              ("net_status", "net_status"), ("net_sent", "net_packet_sent"), ("net_dropped", "net_packet_dropped"),
                                                              ("udp_sent", "udp_packet_sent"), ("udp_dropped", "udp_packet_dropped"), ("udp_unsent", "udp_packet_unsent"), ("audio_hz", "aisamplerate"))}
    reading.update({"version": _text(root.findtext("version"), 16), "build": _text(root.findtext("buildtime"), 32), "model": _text(root.findtext("cpuinfo"), 40), "runtime": (root.findtext("runtime") or "").strip()[:24]})
    audio = {_id(node, i): _child_int(node, "samplerate") for i, node in enumerate(root.findall("ai"))}
    reading["inputs"] = [_input(node, i, audio) for i, node in enumerate(root.findall("vi"))]
    speeds = {"stream": {}, "rtmp": {}, "srt": {}}
    for node in root.findall("stream_speeds/stream"):
        speeds["stream"][_id(node, -1)] = _child_int(node, "push_speed")
    for node in root.findall("rtmp_push_speeds/stream"):
        speeds["rtmp"][(_id(node, -1), _int(node.get("rtmp_index")))] = _child_int(node, "push_speed")
    for node in root.findall("srt_push_speeds/stream"):
        speeds["srt"][_id(node, -1)] = _child_int(node, "push_speed")
    reading["speeds"], reading["has_speeds"] = speeds, root.find("stream_speeds") is not None
    return reading


def _input(node, index: int, audio: dict) -> dict:
    number = _id(node, index)
    return {"id": number, "fps": _child_int(node, "framerate"), "frames": _child_int(node, "int_cnt"), "lost": _child_int(node, "lost_int"), "width": _child_int(node, "width"),
            "height": _child_int(node, "height"), "interlaced": _child_int(node, "interlaced"), "ok": _child_int(node, "video_ok"), "audio_hz": audio.get(number),
            "vencs": [_venc(child, i) for i, child in enumerate(node.findall("venc"))]}


def _venc(node, index: int) -> dict:
    pushes = []
    for suffix in ("", "_0", "_1", "_2"):
        url = (node.findtext("rtmp_publish_url" + suffix) or "").strip()
        if url:
            pushes.append({"index": int(suffix[1:]) if suffix else 0, "url": url, "status": _child_int(node, "rtmp_status" + suffix)})
    return {"id": _id(node, index), "enable": _child_int(node, "enable"), "no_use": _child_int(node, "no_use"), "codec": _child_int(node, "codec"), "width": _child_int(node, "width"),
            "height": _child_int(node, "height"), "fps": _child_int(node, "framerate"), "bitrate": _child_int(node, "bitrate"), "backlog_bytes": _child_int(node, "left_stream_bytes"),
            "backlog_frames": _child_int(node, "left_stream_frames"), "pushes": pushes, "multicast": (node.findtext("multicast_url0") or "").strip(),
            "srt_listen": (node.findtext("srt_url0") or "").strip(), "srt_call": (node.findtext("srt_publish_url0") or "").strip(), "srt_status": _child_int(node, "srt_publish_status")}


# ---- Working out the view ---------------------------------------------------------------------------------------------------------------------------------
def _host_of(url: str) -> str:
    found = _URL.match(url or "")
    host = _HOST_UNSAFE.sub("", found.group(1)) if found else ""
    return host[:HOST_CHARS] or "?"


def _service(host: str) -> str:
    name = host.lower().split(":")[0]
    for tail, label in (("castr.io", "Castr"), ("live-video.net", "Twitch"), ("twitch.tv", "Twitch"), ("livepush.io", "LivePush"), ("youtube.com", "YouTube"), ("facebook.com", "Facebook")):
        if name == tail or name.endswith("." + tail):
            return label
    return host[:LABEL_CHARS]


def _uptime(runtime: str):
    found = _UPTIME.match(runtime or "")
    if not found:
        return None, None
    years, months, days, hours, minutes, seconds = (int(part) for part in found.groups())
    total = ((years * 365 + months * 30 + days) * 86400) + hours * 3600 + minutes * 60 + seconds
    whole_days, rest = divmod(total, 86400)
    if whole_days:
        return total, f"{whole_days} d {rest // 3600} h"
    if rest >= 3600:
        return total, f"{rest // 3600} h {(rest % 3600) // 60} min"
    return total, f"{rest // 60} min {rest % 60} s"


def _size(width, height, interlaced) -> Optional[str]:
    if not width or not height:
        return None
    return f"{width}x{height}" + ("" if interlaced is None else ("i" if interlaced else "p"))


def _kbps(value) -> Optional[int]:
    return value if isinstance(value, int) and value >= 0 else None


def _state_word(status) -> str:
    if status is None:
        return "configured"
    return "connected" if status == 0 else "not_connected"


def _outputs(venc: dict, sid: int, speeds: dict, has_speeds: bool, actual) -> list:
    out = []
    found = _MULTICAST.match(venc["multicast"])
    if found:
        out.append({"kind": "multicast", "label": "Multicast", "where": f"{found.group(1)}:{found.group(2)}", "state": "configured" if actual is None else ("sending" if actual > 0 else "silent"), "kbps": actual})
    for push in venc["pushes"]:
        host = _host_of(push["url"])
        out.append({"kind": "rtmp", "label": _service(host), "where": host, "state": _state_word(push["status"]), "kbps": _kbps(speeds["rtmp"].get((sid, push["index"]))) if has_speeds else None})
    if venc["srt_listen"]:
        port = _PORT.search(venc["srt_listen"])
        out.append({"kind": "srt_listener", "label": "SRT listener", "where": f"port {port.group(1)}" if port else "listening", "state": "listening", "kbps": None})
    if venc["srt_call"]:
        host = _host_of(venc["srt_call"])
        out.append({"kind": "srt_caller", "label": "SRT caller", "where": host, "state": _state_word(venc["srt_status"]), "kbps": _kbps(speeds["srt"].get(sid)) if has_speeds else None})
    return out


def analyse(key: str, reading: dict, previous: Optional[dict] = None, seconds: Optional[float] = None) -> dict:
    """The page's view of one encoder from one reading and, when there is one from 1 to 60 seconds earlier, the rates and changes between the two."""
    ranged = previous is not None and seconds is not None and RATE_MIN_SECONDS <= seconds <= RATE_MAX_SECONDS
    before = {item["id"]: item for item in (previous or {}).get("inputs", [])}

    def rate(now, then) -> Optional[float]:
        return round((now - then) / seconds, 1) if ranged and now is not None and then is not None and now >= then else None

    def change(now, then) -> Optional[int]:
        return now - then if ranged and now is not None and then is not None and now >= then else None

    problems = []
    inputs, streams, shown_inputs = [], [], set()
    multi = len(reading["inputs"]) > 1
    flagged = any(v["no_use"] is not None for i in reading["inputs"] for v in i["vencs"])
    total_streams = 0
    for item in reading["inputs"]:
        number = item["id"] + 1
        old = before.get(item["id"], {})
        nominal = None if not item["fps"] else float(item["fps"] / 2 if item["interlaced"] else item["fps"])
        measured, lost_change = rate(item["frames"], old.get("frames")), change(item["lost"], old.get("lost"))
        inputs.append({"n": number, "locked": None if item["ok"] is None else bool(item["ok"]), "size": _size(item["width"], item["height"], item["interlaced"]), "fps_nominal": nominal,
                       "fps_measured": measured, "lost": item["lost"], "lost_delta": lost_change, "audio_hz": item["audio_hz"] or reading["audio_hz"]})
        for venc in item["vencs"]:
            total_streams += 1
            sid = item["id"] * 4 + venc["id"]
            actual = _kbps(reading["speeds"]["stream"].get(sid)) if reading["has_speeds"] else None
            outs = _outputs(venc, sid, reading["speeds"], reading["has_speeds"], actual)
            if not outs and not (venc["enable"] != 0 and venc["no_use"] == 0 and flagged):
                continue
            name = STREAM_NAMES[venc["id"]] if 0 <= venc["id"] < 4 else f"stream {venc['id'] + 1}"
            label = f"Input {number} {name}" if multi else name.capitalize()
            level = "warning" if any(o["state"] == "not_connected" for o in outs) or (outs and actual == 0) else "ok"
            shown_inputs.add(number)
            streams.append({"label": label, "input": number, "codec": CODECS.get(venc["codec"], "?" if venc["codec"] is None else f"codec {venc['codec']}"), "size": _size(venc["width"], venc["height"], None),
                            "fps": venc["fps"], "target_kbps": venc["bitrate"], "actual_kbps": actual, "backlog_kb": None if venc["backlog_bytes"] is None else round(venc["backlog_bytes"] / 1024),
                            "backlog_frames": venc["backlog_frames"], "level": level, "outputs": outs})
            for o in outs:
                if o["state"] == "not_connected":
                    problems.append(f"{o['label']} push not connected" if o["kind"] == "rtmp" else f"SRT caller to {o['where']} not connected")
            if outs and actual == 0:
                problems.append(f"{label} sends nothing")
        if item["ok"] == 0 and number in shown_inputs:
            problems.append(f"Input {number} has no signal lock")
        if lost_change:
            problems.append(f"Input {number} lost {lost_change} frame{'' if lost_change == 1 else 's'} since the last reading")
        if measured is not None and nominal and item["ok"] != 0 and measured < nominal * FPS_LOW_RATIO:
            problems.append(f"Input {number} frame rate {measured:.1f} where {nominal:.1f} is due")

    free, total = reading["mem_free"], reading["mem_total"]
    used = round((total - free) * 100 / total) if free is not None and total and 0 <= free <= total else None
    up_s, up_text = _uptime(reading["runtime"])
    udp = None
    if reading["udp_sent"] is not None or reading["udp_dropped"] is not None:
        udp = {"sent_per_s": None if previous is None else rate(reading["udp_sent"], previous.get("udp_sent")), "dropped": reading["udp_dropped"],
               "dropped_delta": None if previous is None else change(reading["udp_dropped"], previous.get("udp_dropped")), "unsent": reading["udp_unsent"]}
        if udp["dropped_delta"]:
            problems.append(f"{udp['dropped_delta']} UDP packet{'' if udp['dropped_delta'] == 1 else 's'} dropped since the last reading")
    device = {"model": reading["model"], "version": reading["version"], "build": reading["build"], "uptime_s": up_s, "uptime": up_text, "cpu_pct": reading["cpu"], "temp_c": reading["temp"],
              "mem_used_pct": used, "mem_free_kb": free, "mem_total_kb": total, "net": NET_WORDS.get(reading["net_status"]), "net_per_s": None if previous is None else rate(reading["net_sent"], previous.get("net_sent")),
              "net_dropped": reading["net_dropped"], "udp": udp}
    if reading["cpu"] is not None and reading["cpu"] >= CPU_WARN:
        problems.append(f"CPU at {reading['cpu']}%")
    if reading["temp"] is not None and reading["temp"] >= TEMP_WARN:
        problems.append(f"Temperature {reading['temp']} C")
    if used is not None and used > MEM_USED_WARN:
        problems.append(f"Memory {used}% used")
    level = "critical" if reading["temp"] is not None and reading["temp"] >= TEMP_CRIT else ("warning" if problems else "ok")
    return {"level": level, "headline": _headline(reading, inputs, streams), "problems": problems, "device": device, "inputs": inputs, "streams": streams, "hidden_streams": total_streams - len(streams),
            "zixi": _zixi(streams, device)}


def _pushes(streams: list) -> tuple:
    pushes = [o for s in streams for o in s["outputs"] if o["kind"] in ("rtmp", "srt_caller")]
    return sum(1 for o in pushes if o["state"] == "connected"), len(pushes)


def _headline(reading: dict, inputs: list, streams: list) -> str:
    parts = []
    if reading["cpu"] is not None:
        parts.append(f"CPU {reading['cpu']}%")
    if reading["temp"] is not None:
        parts.append(f"{reading['temp']} C")
    if len(inputs) > 1 and all(i["locked"] is not None for i in inputs):
        parts.append(f"{sum(1 for i in inputs if i['locked'])} of {len(inputs)} {noun(len(inputs), 'input')} locked")
    connected, total = _pushes(streams)
    if total:
        parts.append(f"{connected} of {total} {noun(total, 'push')} connected")
    return ", ".join(parts) or "No data"


def _zixi(streams: list, device: dict) -> Optional[dict]:
    feeds = [{"address": o["where"], "input": s["input"], "label": s["label"], "target_kbps": s["target_kbps"], "actual_kbps": s["actual_kbps"]}
             for s in streams for o in s["outputs"] if o["kind"] == "multicast"]
    if not feeds:
        return None
    udp = device["udp"] or {}
    return {"feeds": sorted(feeds, key=lambda f: f["address"]), "packets_per_s": udp.get("sent_per_s"), "dropped": udp.get("dropped"), "dropped_delta": udp.get("dropped_delta"), "unsent": udp.get("unsent"), "note": ZIXI_NOTE}


# ---- The request ------------------------------------------------------------------------------------------------------------------------------------------
class HttpStatusLink:
    """The real way to read an encoder: GET /get_status, answering the Digest login the encoder asks for. The first request gets the challenge, the second carries the login, and both
    name exactly the same address (the login covers it). One path only; no redirect is followed; the reply is cut off at MAX_BODY_BYTES."""

    def __init__(self, port: int = HTTP_PORT, timeout: float = REQUEST_TIMEOUT_SECONDS):
        self.port, self.timeout = port, timeout

    def _get(self, ip: str, uri: str, headers: dict):
        connection = http.client.HTTPConnection(ip, self.port, timeout=self.timeout)
        try:
            connection.request("GET", uri, headers=headers)
            reply = connection.getresponse()
            return reply.status, reply.getheader("WWW-Authenticate"), reply.read(MAX_BODY_BYTES + 1)
        finally:
            connection.close()

    @staticmethod
    def _body(status: int, body: bytes) -> FetchResult:
        if status != 200:
            return FetchResult("error", "", f"HTTP {status}")
        if len(body) > MAX_BODY_BYTES:
            return FetchResult("error", "", "reply too large")
        return FetchResult("ok", body.decode("utf-8", "replace"))

    def fetch(self, ip: str, user: str, password: str) -> FetchResult:
        uri = f"{STATUS_PATH}?_={int(time.time() * 1000)}"
        base = {"Connection": "close", "Accept": "application/xml, text/xml, */*"}
        try:
            status, header, body = self._get(ip, uri, base)
            if status == 200:
                return self._body(status, body)                       # an encoder that asks for no login
            if status != 401:
                return FetchResult("error", "", f"HTTP {status}")
            challenge = encoders.parse_challenge(header)
            if challenge is None:
                return FetchResult("error", "", "login challenge not understood")
            status, _, body = self._get(ip, uri, {**base, "Authorization": encoders.authorization(user, password, challenge, "GET", uri), "X-Requested-With": "XMLHttpRequest"})
        except (OSError, http.client.HTTPException) as exc:
            return FetchResult("unreachable", "", type(exc).__name__)
        if status == 401:
            return FetchResult("refused_login", "", "")
        return self._body(status, body)


# ---- The four states of an encoder, and the card as a whole -------------------------------------------------------------------------------------------------
@dataclass
class _Slot:
    reading: Optional[dict] = None
    reading_at: float = 0.0
    view: Optional[dict] = None
    wall_at: Optional[str] = None
    seq: int = 0
    fails: int = 0
    refused: bool = False
    retry_at: float = 0.0
    last_state: str = "waiting"


WORDS = {"online": "ONLINE", "no_answer": "NO ANSWER", "login_refused": "LOGIN REFUSED", "waiting": "WAITING"}
RANK = {"nodata": 0, "ok": 1, "warning": 2, "critical": 3}


def _card_summary(cards: list) -> tuple:
    """(the one line, the card's level) from the four encoder cards: how many are online and how many pushes are connected, and the worst level of any."""
    online = [card for card in cards if card["state"] == "online"]
    connected = total = 0
    for card in online:
        found, count = _pushes(card["streams"])
        connected, total = connected + found, total + count
    if all(card["state"] == "waiting" for card in cards):
        return "Waiting for the first reading", "nodata"
    return (f"{len(online)} of {len(cards)} online" + (f", {connected} of {total} {noun(total, 'push')} connected" if total else ""), max((card["level"] for card in cards), key=lambda value: RANK[value]))


class Feed:
    """Reads the encoders in the background and holds the newest reading of each. poll_once() runs in one thread; snapshot() may be called from any."""

    def __init__(self, encoder_list, settings, link, monotonic=None, wall=None):
        self._encoders, self._settings, self._link = tuple(encoder_list), settings, link
        self._mono = monotonic or time.monotonic
        self._wall = wall or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self._slots = {item.key: _Slot() for item in self._encoders}

    def _fetch(self, item) -> FetchResult:
        try:
            return self._link.fetch(item.ip, self._settings.user, self._settings.password)
        except Exception as exc:  # noqa: BLE001 -- a broken link must be a failed reading, never a stopped loop
            return FetchResult("error", "", type(exc).__name__)

    def poll_once(self) -> None:
        now = self._mono()
        due = [item for item in self._encoders if self._slots[item.key].retry_at <= now]
        if not due:
            return
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(due)) as pool:
            results = list(pool.map(lambda item: (item, self._fetch(item)), due))
        stamp = self._wall().isoformat()
        for item, result in results:
            self._apply(item, result, now, stamp)

    def _apply(self, item, result: FetchResult, now: float, stamp: str) -> None:
        with self._lock:
            slot = self._slots[item.key]
            before = self._public_state(slot)
            parsed = None
            if result.state == "ok":
                try:
                    parsed = parse_status(result.body)
                except StatusError:
                    parsed = None
            if parsed is not None:
                seconds = now - slot.reading_at if slot.reading is not None else None
                slot.view = analyse(item.key, parsed, slot.reading, seconds)
                slot.reading, slot.reading_at, slot.wall_at, slot.seq, slot.fails, slot.refused = parsed, now, stamp, slot.seq + 1, 0, False
            elif result.state == "refused_login":
                slot.refused, slot.retry_at = True, now + LOGIN_RETRY_SECONDS
            else:
                slot.fails += 1
            after = self._public_state(slot)
        if after != before:
            logger.log(logging.WARNING if after in ("no_answer", "login_refused") else logging.INFO, "[encoder_feed] %s is now %s", item.key, after)

    @staticmethod
    def _public_state(slot: _Slot) -> str:
        if slot.refused:
            return "login_refused"
        if slot.fails >= MISSED_FOR_NO_ANSWER:
            return "no_answer"
        return "online" if slot.reading is not None else "waiting"

    def _one(self, item, slot: _Slot, now: float) -> dict:
        state = self._public_state(slot)
        view = slot.view or {"level": "ok", "headline": "", "problems": [], "device": None, "inputs": [], "streams": [], "hidden_streams": 0, "zixi": None}
        level = {"waiting": "nodata", "no_answer": "critical", "login_refused": "warning"}.get(state, view["level"])
        headline = {"waiting": "Waiting for the first reading", "no_answer": "No answer", "login_refused": "Login refused"}.get(state, view["headline"])
        return {"key": item.key, "title": TITLES.get(item.key, item.name), "role": item.carries, "state": state, "word": WORDS[state], "level": level, "headline": headline, "problems": view["problems"],
                "device": view["device"], "inputs": view["inputs"], "streams": view["streams"], "hidden_streams": view["hidden_streams"], "zixi": view["zixi"],
                "stale": slot.reading is not None and (slot.fails > 0 or slot.refused), "age_s": int(now - slot.reading_at) if slot.reading is not None else None, "seq": slot.seq}

    def snapshot(self) -> dict:
        now = self._mono()
        with self._lock:
            cards = [self._one(item, self._slots[item.key], now) for item in self._encoders]
            stamps = [slot.wall_at for slot in self._slots.values() if slot.wall_at]
        summary, level = _card_summary(cards)
        return {"configured": True, "level": level, "summary": summary, "updated_at": max(stamps) if stamps else None, "poll_s": POLL_SECONDS, "encoders": cards}


# ---- The standby's card: Core's block, relayed ------------------------------------------------------------------------------------------------------------
def _is_block(block) -> bool:
    return isinstance(block, dict) and isinstance(block.get("encoders"), list) and len(block["encoders"]) <= 8 and all(isinstance(item, dict) for item in block["encoders"])


class Relay:
    """The Encoders card on the STANDBY. The standby is not on the studio network and cannot read the encoders, so it asks Core (over the internal-key door, every few seconds) for the
    block Core's own feed made and shows it with a note that it came through Core. It reads nothing from an encoder itself. When Core cannot be reached it says so and marks every
    number as old, instead of showing old numbers as live or the encoders as down (they may be fine; it is the way to them that is not). `ask` returns (status, data) like the peer call."""

    def __init__(self, ask, monotonic=None):
        self._ask = ask
        self._mono = monotonic or time.monotonic
        self._lock = threading.Lock()
        self._block: Optional[dict] = None
        self._at = 0.0
        self._fails = 0
        self._none = False                    # Core answered that it has no feed (or no card): there is nothing to show

    def poll_once(self) -> None:
        try:
            status, data = self._ask()
        except Exception:  # noqa: BLE001 -- a broken call is a failed ask, never a stopped loop
            status, data = None, {}
        now = self._mono()
        with self._lock:
            if status == 404 or (status == 200 and isinstance(data, dict) and "encoders" in data and data["encoders"] is None):
                self._none, self._block, self._fails = True, None, 0
            elif status == 200 and isinstance(data, dict) and _is_block(data.get("encoders")):
                self._none, self._block, self._at, self._fails = False, copy.deepcopy(data["encoders"]), now, 0
            else:
                self._fails += 1

    def _unreachable(self, block: Optional[dict], age: float) -> dict:
        cards = []
        if block is not None:
            for card in block["encoders"]:
                old = card.get("age_s")
                cards.append({**copy.deepcopy(card), "state": "unknown", "word": "UNKNOWN", "level": "nodata", "headline": "Core not reachable", "stale": True,
                              "age_s": int(age + (old if isinstance(old, (int, float)) else 0))})
        else:
            for item in encoders.ENCODERS:
                cards.append({"key": item.key, "title": TITLES.get(item.key, item.name), "role": item.carries, "state": "unknown", "word": "UNKNOWN", "level": "nodata", "headline": "Core not reachable",
                              "problems": [], "device": None, "inputs": [], "streams": [], "hidden_streams": 0, "zixi": None, "stale": False, "age_s": None, "seq": 0})
        return {"configured": True, "level": "nodata", "summary": UNREACHABLE_TEXT, "updated_at": None if block is None else block.get("updated_at"), "poll_s": POLL_SECONDS, "via": "core", "encoders": cards}

    def snapshot(self) -> Optional[dict]:
        now = self._mono()
        with self._lock:
            if self._none:
                return None
            if self._block is None:
                return self._unreachable(None, 0.0) if self._fails >= RELAY_MISSES_FOR_NOTICE else None
            age = now - self._at
            if age > RELAY_STALE_SECONDS:
                return self._unreachable(self._block, age)
            out = copy.deepcopy(self._block)
            out["via"] = "core"
            out["summary"] = f"{out.get('summary', '')} (via Core)".strip()
            return out


# ---- The studio PCs' readings (the unpublished design notes part 8) --------------------------------------------------------------------------------------
def parse_report(raw) -> dict:
    """The `encoder_status` field of a PC's heartbeat as {encoder key: {n, ok, age, xml, reason}}, or {} when it is not one. Only the four fixed keys are ever taken; a unit with a wrong type
    or an impossible number is dropped alone; a reading too big, not text or with no text at all is a FAILED reading, never a reading. Nothing here raises."""
    units = raw.get("units") if isinstance(raw, dict) else None
    if not isinstance(units, dict):
        return {}
    found = {}
    for key in (item.key for item in encoders.ENCODERS):
        unit = units.get(key)
        if not isinstance(unit, dict):
            continue
        n, age, ok = unit.get("n"), unit.get("age_seconds"), unit.get("ok")
        if isinstance(n, bool) or not isinstance(n, int) or not 0 <= n < 2 ** 31 or isinstance(age, bool) or not isinstance(age, (int, float)) or not 0 <= age <= REPORT_MAX_AGE_SECONDS or not isinstance(ok, bool):
            continue
        reason = _SAFE_TEXT.sub("", str(unit.get("reason") or ""))[:REASON_CHARS].strip()
        xml = unit.get("xml")
        if ok and (not isinstance(xml, str) or len(xml) > MAX_BODY_BYTES):
            ok, reason, xml = False, "unreadable reply", None
        found[key] = {"n": n, "ok": ok, "age": float(age), "xml": xml if ok else None, "reason": reason}
    return found


@dataclass
class _ReportSlot:
    reading: Optional[dict] = None
    read_at: float = 0.0
    view: Optional[dict] = None
    wall_at: Optional[str] = None
    seq: int = 0
    fail_at: Optional[float] = None
    fail_reason: str = ""
    seen: Optional[dict] = None


class Reports:
    """The Encoders card made from what the studio PCs read. MAIN and BACKUP-SERVER can reach the encoders and send what they read inside their heartbeat to BOTH servers, so the standby
    needs neither Core nor a way in to the studio network. Each reading is understood by the very same rules as Core's own (parse_status, analyse). The state comes from how recent
    a reading is: live for REPORT_ONLINE_SECONDS; a PC saying it cannot reach the encoder makes it NO ANSWER; and when the PCs say nothing it is UNKNOWN (grey), never down."""

    def __init__(self, encoder_list=None, monotonic=None, wall=None):
        self._encoders = tuple(encoder_list or encoders.ENCODERS)
        self._mono = monotonic or time.monotonic
        self._wall = wall or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self._slots = {item.key: _ReportSlot(seen={}) for item in self._encoders}
        self._any = False

    def ingest(self, source: str, raw) -> int:
        """Takes one PC's report; returns how many units changed something (a repeat of a reading already taken counts for nothing)."""
        units = parse_report(raw)
        if not units:
            return 0
        now, stamp, taken = self._mono(), self._wall().isoformat(), 0
        with self._lock:
            for key, unit in units.items():
                slot = self._slots.get(key)
                if slot is None or slot.seen.get(source) == unit["n"]:
                    continue
                slot.seen[source] = unit["n"]
                read_at = now - unit["age"]
                reading = None
                if unit["ok"]:
                    try:
                        reading = parse_status(unit["xml"])
                    except StatusError:
                        unit = {**unit, "ok": False, "reason": "unreadable reply"}
                if reading is not None:
                    if slot.reading is not None and read_at <= slot.read_at:
                        continue                                               # older than the reading already held: out of order, ignored
                    seconds = read_at - slot.read_at if slot.reading is not None else None
                    slot.view = analyse(key, reading, slot.reading, seconds)
                    slot.reading, slot.read_at, slot.wall_at, slot.seq = reading, read_at, stamp, slot.seq + 1
                else:
                    slot.fail_at, slot.fail_reason = max(read_at, slot.fail_at if slot.fail_at is not None else read_at), unit["reason"]
                self._any = True
                taken += 1
        return taken

    def _card(self, item, slot: _ReportSlot, now: float) -> dict:
        age = None if slot.reading is None else now - slot.read_at
        failed_recently = slot.fail_at is not None and now - slot.fail_at <= REPORT_ONLINE_SECONDS
        if age is not None and age <= REPORT_ONLINE_SECONDS:
            state = "online"
        elif failed_recently:
            state = "login_refused" if slot.fail_reason == "login refused" else "no_answer"
        else:
            state = "unknown"
        view = slot.view or {"level": "ok", "headline": "", "problems": [], "device": None, "inputs": [], "streams": [], "hidden_streams": 0, "zixi": None}
        level = {"no_answer": "critical", "login_refused": "warning", "unknown": "nodata"}.get(state, view["level"])
        headline = {"no_answer": "No answer", "login_refused": "Login refused", "unknown": "No report from the studio PCs"}.get(state, view["headline"])
        return {"key": item.key, "title": TITLES.get(item.key, item.name), "role": item.carries, "state": state, "word": {"online": "ONLINE", "no_answer": "NO ANSWER", "login_refused": "LOGIN REFUSED", "unknown": "UNKNOWN"}[state],
                "level": level, "headline": headline, "problems": view["problems"] if state == "online" else [], "device": view["device"], "inputs": view["inputs"], "streams": view["streams"],
                "hidden_streams": view["hidden_streams"], "zixi": view["zixi"], "stale": slot.reading is not None and state != "online", "age_s": None if age is None else int(age), "seq": slot.seq}

    def snapshot(self) -> Optional[dict]:
        """The card, or None while no report has ever been taken (the standby then falls back to asking Core)."""
        now = self._mono()
        with self._lock:
            if not self._any:
                return None
            cards = [self._card(item, self._slots[item.key], now) for item in self._encoders]
            stamps = [slot.wall_at for slot in self._slots.values() if slot.wall_at]
        summary, level = _card_summary(cards)
        return {"configured": True, "level": level, "summary": f"{summary} (read by the studio PCs)", "updated_at": max(stamps) if stamps else None, "poll_s": POLL_SECONDS, "via": "pcs", "encoders": cards}
