# File:         zowie_feed.py
# Purpose:      The live, READ-ONLY view of the ZowieBox SDI (the Zowietek encoder and decoder, the unpublished design notes) as one more row of the dashboard's Encoders card: what it is doing
#               as an ENCODER (video and audio encode, push to servers, NDI, the RTMP and SRT servers) and as a DECODER (the stream it plays, from where, what it reports), its input and
#               output, its device health and every other service it offers, each with its own state in words.
# Inputs:       The fixed device (ZOWIE), its web login (WATCHDOG_ZOWIE_USER and WATCHDOG_ZOWIE_PASSWORD, Core only) and a link that does the requests.
# Outputs:      One plain, JSON-safe card (Feed.card()) in the same shape the other encoder rows have, plus `mode`, `activity` and `services`. Nothing is written to the device or anywhere else.
#               It is INFORMATION ONLY (his words, 2026-12-10: no alarm, "just always show what is happening", it is not critical broadcast equipment): its level is never warning or critical,
#               it never sounds the siren or sends mail, and it does not count in the Encoders card's "online" summary or colour.
# Dependencies: Python standard library, app.words. Only Core is on the studio network, so only Core ever runs this; the standby shows Core's card.
"""What is asked, and what is never asked or sent.

The device is a JSON-over-POST web API (the same one its own web page uses). Every call that reads is `?option=getinfo`; every call that changes something is `?option=setinfo`. This
module sends exactly ONE setinfo call, the login (`account` / `login_account`, which makes a session and changes no setting), and otherwise ONLY the reads in READS below. READS is a
fixed list of the calls the device's own page was seen making (a HAR the owner captured, 2026-12-08); the link refuses any call that is not in it, so nothing a setting or a reply says
can make this send anything else. Never asked for, because the reply holds a secret: the NDI license key and serial (`get_hardware_info`), the Wi-Fi hotspot password (`get_ap_info`),
the account list, the NDI and Wi-Fi scans. The SRT reply does carry a passphrase and the web page's own reply carries nothing else we need, so that one field is dropped the moment the
reply is read, never kept, never logged, never sent on.

Sent to a page: names, states, numbers and, for a stream, only its host. Never a stream id, a passphrase, a query string, the login, the session id, the device's own address, its serial
number or its MAC. Every label is cut to safe characters and a length, because the device is a small box on a network and its text is not trusted.
"""
import copy
import http.client
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from app.words import noun

logger = logging.getLogger("watchdog.zowie_feed")

KEY = "zowie"
TITLE = "ZowieBox SDI"
IP = "192.168.7.165"                      # fixed here: no request and no setting can name another device
HTTP_PORT = 80
POLL_SECONDS = 5.0
SLOW_EVERY_SECONDS = 60.0                 # settings that hardly ever change are read once a minute, not every poll
REQUEST_TIMEOUT_SECONDS = 5.0
MAX_BODY_BYTES = 262144
LOGIN_RETRY_SECONDS = 60                  # a refused login, or a session lost within this long of its start, is not signed in again for this long (a device can lock an account or keep one session)
MISSED_FOR_NO_ANSWER = 2
CPU_WARN, TEMP_WARN, TEMP_CRIT, MEM_USED_WARN = 85, 85, 95, 90
SAFE_TEXT = re.compile(r"[^A-Za-z0-9 ._:+/()-]")
HOST_UNSAFE = re.compile(r"[^A-Za-z0-9.:_-]")
IPV4_HOST = re.compile(r"^(\d{1,3})\.(\d{1,3})\.\d{1,3}\.\d{1,3}((?::\d{1,5})?)$")
LABEL_CHARS, HOST_CHARS = 40, 60
STATUS_OK = "00000"
STATUS_NOT_LOGGED_IN = "80003"            # what the device says to a read without a session (measured 2026-12-09 22:30 UTC from Core)

# The device's own words for its states (taken from the language table of its web page, 2026-12-08).
DECODE_WORDS = {1: "Running", 2: "Stream stopped", 3: "Running (no video)", 4: "Running (video format not supported)", 5: "Running (no audio)", 6: "Running (audio format not supported)",
                8: "Reconnecting", 9: "Data received", 10: "Waiting for connection", 11: "Device resolutions differ", 12: "B-frames present, decoding may fail"}
DECODE_GOOD = (1, 9)
PUSH_WORDS = {1: "Online", 2: "Offline", 3: "URL connection failed", 4: "Disconnected from the server", 5: "Reconnecting", 6: "No network cable", 7: "Invalid URL",
              8: "Media data transmission stopped", 9: "Shutting down", 10: "Starting up", 11: "RTMP needs 44.1 kHz audio", 12: "Connecting"}
PUSH_GOOD = (1,)
NAS_WORDS = {0: "Not opened", 1: "Mounting", 2: "Mounted", 3: "Mount failed", 4: "Unmounting"}
MODES = {0: "Encoder", 1: "Decoder"}      # 1 = decoder is read from the device's own menu logic (it hides the encoder pages when the id is 1); 0 = encoder is the other side of that switch
PTZ_PROTOCOLS = {0: "None", 1: "VISCA over IP", 2: "ONVIF", 3: "VISCA (USB serial)", 4: "Pelco D", 5: "Pelco P", 6: "VISCA (internal serial)", 7: "NDI"}
CODEC_NAMES = {"H264": "H.264", "H265": "H.265", "MJPEG": "MJPEG", "H.264": "H.264", "H.265": "H.265"}


@dataclass(frozen=True)
class Read:
    name: str
    path: str
    body: tuple          # the JSON body as ((key, value), ...) so the whole read is hashable and cannot be changed
    slow: bool = False

    def json(self) -> str:
        return json.dumps(dict(self.body), separators=(",", ":"))


def _read(name: str, path: str, group: str, opt: Optional[str] = None, slow: bool = False) -> Read:
    body = (("group", group),) + ((("opt", opt),) if opt else ())
    return Read(name, path, body, slow)


# The whole list of what is ever read. Every item is a call seen in the device's own page (and answered 00000 there); none of them changes anything.
READS = (
    _read("dashboard", "/system", "get_dashboard_info"),
    _read("workmode", "/system", "workmode", "get_workmode_id"),
    _read("run_status", "/system", "syscontrol", "get_run_status"),
    _read("power", "/system", "syscontrol", "get_power_info"),
    _read("hdmi_in", "/video", "hdmi", "get_input_info"),
    _read("hdmi_out", "/video", "hdmi", "get_output_info"),
    _read("push", "/stream", "getStreamStatus"),
    _read("srt", "/streamplay", "streamplay_srtserver", "get_srt_server_info"),
    _read("play", "/streamplay", "streamplay", "streamplay_get_all"),
    _read("rtmp_srv", "/streamplay", "streamplay_servers", "get_servers_info"),
    _read("ndi_found", "/streamplay", "streamplay_ndi", "ndi_get_all"),
    _read("sys_attr", "/system", "sys_attr", "get_sys_attr_info", slow=True),
    _read("hw_version", "/system", "get_hardware_version", slow=True),
    _read("fan", "/system", "fan", "get_fan_mode", slow=True),
    _read("dc_out", "/system", "get_dcout_status", slow=True),
    _read("log_flag", "/system", "log", "get_logsave_flag", slow=True),
    _read("video_all", "/video", "all", slow=True),
    _read("ndi", "/video", "ndi", "get_ndi_info", slow=True),
    _read("audio_all", "/audio", "all", slow=True),
    _read("ports", "/network", "ports", "get_ports_info", slow=True),
    _read("lan", "/network", "lan", "get_lan_info", slow=True),
    _read("wifi", "/network", "wifi", "get_wifi_info", slow=True),
    _read("webview", "/stream", "webview", slow=True),
    _read("ptz_client", "/ptzctrl", "client", "get_client_info", slow=True),
    _read("nas", "/storage", "nas", "get_nas_info_list", slow=True),
)
READ_NAMES = tuple(item.name for item in READS)
LOGIN_PATH = "/system?option=setinfo"


@dataclass(frozen=True)
class Settings:
    user: str
    password: str


def _login_problem(name: str, value: str) -> Optional[str]:
    if len(value) > 64 or any(ord(char) < 33 or ord(char) > 126 for char in value):
        return f"WATCHDOG_ZOWIE_{name} must be 1 to 64 printable characters with no spaces, so the ZowieBox reader is off"
    return None


def settings_from_environ(environ) -> tuple:
    """(Settings or None, [problems]). Neither setting means the reader is off, which is not a problem; one without the other, or an unsafe value, is reported (and it stays off). The problem
    text names the setting and never its value."""
    user, password = str(environ.get("WATCHDOG_ZOWIE_USER", "")).strip(), str(environ.get("WATCHDOG_ZOWIE_PASSWORD", ""))
    if not user and not password.strip():
        return None, []
    if not user or not password.strip():
        return None, ["WATCHDOG_ZOWIE_USER and WATCHDOG_ZOWIE_PASSWORD must both be set, so the ZowieBox reader is off"]
    for name, value in (("USER", user), ("PASSWORD", password)):
        problem = _login_problem(name, value)
        if problem:
            return None, [problem]
    return Settings(user, password), []


# ---- Small safe readers -----------------------------------------------------------------------------------------------------------------------------------
def _dig(data, *path):
    for step in path:
        if isinstance(data, dict):
            data = data.get(step)
        elif isinstance(data, list) and isinstance(step, int) and 0 <= step < len(data):
            data = data[step]
        else:
            return None
    return data


def _num(value) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value == value and abs(value) < 1e15 else None
    if isinstance(value, str):
        try:
            found = float(value.strip())
        except ValueError:
            return None
        return found if found == found and abs(found) < 1e15 else None
    return None


def _int(value) -> Optional[int]:
    found = _num(value)
    return None if found is None else int(found)


def _text(value, limit: int = LABEL_CHARS) -> Optional[str]:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    cleaned = SAFE_TEXT.sub("", str(value).strip())[:limit].strip()
    return cleaned or None


def _host(value) -> Optional[str]:
    """Only the host (and port) of a URL, cut to safe characters: never a path, a stream id or a query string, which is where a key or a passphrase would sit.
    A bare IPv4 address is shown as its first two parts ("203.0.x.x:9000"): enough to tell which network a stream comes from, without handing every viewer the exact endpoint of a sender
    (the Zixi card shows no addresses at all). A name (a DNS host) is shown as it is."""
    if not isinstance(value, str):
        return None
    found = re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/\s]*@)?([^/?#\s]*)", value.strip())
    cleaned = HOST_UNSAFE.sub("", found.group(1) if found else value.strip().split("/")[0].split("?")[0])[:HOST_CHARS]
    address = IPV4_HOST.match(cleaned)
    if address:
        cleaned = f"{address.group(1)}.{address.group(2)}.x.x{address.group(3)}"
    return cleaned or None


def _codec(value) -> Optional[str]:
    text = _text(value, 16)
    return None if text is None else CODEC_NAMES.get(text.upper().replace(" ", ""), text)


def _selected(node) -> Optional[str]:
    """The chosen item of a {selected_id, <anything>_list} option, or None."""
    if not isinstance(node, dict):
        return None
    index = _int(node.get("selected_id"))
    lists = [value for key, value in node.items() if key.endswith("_list") and isinstance(value, list)]
    if index is None or not lists or not 0 <= index < len(lists[0]):
        return None
    return _text(lists[0][index])


def _hertz(text) -> Optional[str]:
    """'48000' as '48000 Hz'; any other text as it is."""
    return f"{text} Hz" if text and str(text).isdigit() else text


def _mbps(value) -> Optional[str]:
    found = _num(value)
    return None if found is None else f"{found:.1f}"


def _kbps(bits_per_second) -> Optional[int]:
    found = _num(bits_per_second)
    return None if found is None or found < 0 else int(round(found / 1000))


def _uptime(text) -> tuple:
    """(seconds, '4 d 18 h') from the device's 'HHH:MM:SS' running time."""
    found = re.match(r"^(\d{1,6}):(\d{1,2}):(\d{1,2})$", str(text or "").strip())
    if not found:
        return None, None
    hours, minutes, seconds = (int(part) for part in found.groups())
    total = hours * 3600 + minutes * 60 + seconds
    days, rest = divmod(total, 86400)
    if days:
        return total, f"{days} d {rest // 3600} h"
    if rest >= 3600:
        return total, f"{rest // 3600} h {(rest % 3600) // 60} min"
    return total, f"{rest // 60} min {rest % 60} s"


# ---- Working out the card ---------------------------------------------------------------------------------------------------------------------------------
def _item(label: str, value) -> Optional[list]:
    return None if value is None or value == "" else [label, str(value)]


def _service(name: str, state: str, line: str, items: list) -> dict:
    """One service row: state is on | idle | off | unknown (what it is doing, never a warning), `line` is the one-line summary, `items` the labelled facts."""
    return {"name": name, "state": state, "line": line, "items": [item for item in items if item]}


def _size(width, height) -> Optional[str]:
    return f"{width}x{height}" if width and height else None


def _decode_state(code) -> tuple:
    """(word, good?) for the device's decode status number."""
    code = _int(code)
    if code is None:
        return "No status", False
    return DECODE_WORDS.get(code, f"Status {code}"), code in DECODE_GOOD


def _decoder_streams(replies: dict) -> list:
    """What the box is decoding right now: the SRT stream and every entry of its stream-play list that is switched on, each with the device's own status word."""
    streams = []
    srt = replies.get("srt") or {}
    if _int(srt.get("play_switch")) == 1:
        word, good = _decode_state(srt.get("streamplay_status"))
        host, port = _host(srt.get("hostname")), _int(srt.get("port"))
        where = f"{host}:{port}" if host and port else (host or (f"listening on port {port}" if port else "SRT"))
        streams.append({"label": "SRT stream in", "where": where, "word": word, "good": good, "codec": _codec(srt.get("video_format")), "size": _size(_int(srt.get("width")), _int(srt.get("height"))),
                        "fps": _int(srt.get("framerate")), "kbps": _int(srt.get("bandwidth")), "audio": _text(srt.get("audio_format"), 16)})
    for entry in (replies.get("play") or {}).get("items", []):
        if _int(entry.get("switch")) == 1:
            word, good = _decode_state(entry.get("streamplay_status"))
            streams.append({"label": _text(entry.get("name")) or "Stream", "where": _host(entry.get("url")) or "?", "word": word, "good": good, "codec": _codec(entry.get("video_format")),
                            "size": _size(_int(entry.get("width")), _int(entry.get("height"))), "fps": _int(entry.get("framerate")), "kbps": _int(entry.get("bandwidth")),
                            "audio": _text(entry.get("audio_format"), 16)})
    for entry in (replies.get("rtmp_srv") or {}).get("items", []):
        if _int(entry.get("switch")) == 1:
            word, good = _decode_state(entry.get("streamplay_status"))
            streams.append({"label": "RTMP server in", "where": f"port {_int(entry.get('port'))}" if _int(entry.get("port")) else "RTMP", "word": word, "good": good,
                            "codec": _codec(entry.get("video_format")), "size": _size(_int(entry.get("width")), _int(entry.get("height"))), "fps": _int(entry.get("framerate")),
                            "kbps": _int(entry.get("bandwidth")), "audio": _text(entry.get("audio_format"), 16)})
    return streams


def _output_chip(replies: dict) -> dict:
    out = replies.get("hdmi_out") or {}
    device = _selected(out.get("disp_dev")) or "Output"
    sdi_mode = _int(out.get("sdimode"))
    label = device if device != "HDMI" or sdi_mode != 1 else "HDMI / SDI"
    on = _int(out.get("switch")) == 1
    return {"kind": "video_out", "label": label, "where": _text(out.get("format")) or "", "state": "on" if on else "off", "kbps": None}


def _encoder_streams(replies: dict, mode_id: Optional[int]) -> list:
    """The encode streams the box is set up to make (main and sub), each with the places they go: only meaningful as live in Encoder mode, so in Decoder mode they are not listed as streams."""
    if mode_id == 1:
        return []
    out = []
    for venc in (_dig(replies, "video_all", "venc") or []):
        if not isinstance(venc, dict) or _int(venc.get("stream_id")) not in (0, 1):
            continue
        number = _int(venc.get("stream_id"))
        out.append({"label": "Main stream" if number == 0 else "Sub stream", "codec": _selected(venc.get("codec")), "size": _size(_int(venc.get("width")), _int(venc.get("height"))), "fps": _int(venc.get("framerate")),
                    "target_kbps": _kbps(venc.get("bitrate")), "actual_kbps": None, "backlog_kb": None, "backlog_frames": None, "level": "ok", "outputs": []})
    return out


def _notes(device: dict, mode_id, replies: dict, decoder: list, pushes: list, power: dict) -> list:
    """What the device itself is saying that a person would want to know, as plain information lines. These are NOT alarms and never change the row's colour."""
    problems = []
    if device.get("cpu_pct") is not None and device["cpu_pct"] >= CPU_WARN:
        problems.append(f"CPU at {device['cpu_pct']}%")
    if device.get("temp_c") is not None and device["temp_c"] >= TEMP_WARN:
        problems.append(f"Temperature {device['temp_c']} C")
    if device.get("mem_used_pct") is not None and device["mem_used_pct"] > MEM_USED_WARN:
        problems.append(f"Memory {device['mem_used_pct']}% used")
    if _int(power.get("acin_available")) == 0:
        problems.append("Mains power lost, running on battery")
    if mode_id == 1:
        for stream in decoder:
            if not stream["good"]:
                problems.append(f"{stream['label']}: {stream['word']}")
    if mode_id == 0:
        if _int(_dig(replies, "hdmi_in", "hdmi_signal")) == 0:
            problems.append("No video input signal")
        for push in pushes:
            if not push["good"]:
                problems.append(f"Push to {push['where']}: {push['word']}")
    return problems


def _pushes(replies: dict) -> list:
    """The push destinations the device reports (its publish status list). The reply was empty in the capture, so the shape of an entry is read tolerantly: a number in `status` or `state`
    is the device's push state, a url (cut to its host) says where."""
    out = []
    listed = (replies.get("push") or {}).get("publish_status")
    for entry in (listed if isinstance(listed, list) else [])[:16]:
        if not isinstance(entry, dict):
            continue
        code = _int(entry.get("status", entry.get("state", entry.get("publish_status"))))
        host = _host(entry.get("url") or entry.get("publish_url") or entry.get("rtmp_url") or "") or _text(entry.get("name")) or "server"
        out.append({"where": host, "word": PUSH_WORDS.get(code, "No status") if code is not None else "No status", "good": code in PUSH_GOOD, "code": code})
    return out


def _device(replies: dict) -> dict:
    dash, attr = replies.get("dashboard") or {}, replies.get("sys_attr") or {}
    memory = dash.get("memory_info") if isinstance(dash.get("memory_info"), dict) else {}
    total, used, free = _num(memory.get("total")), _num(memory.get("used")), _num(memory.get("free"))
    percent = round(used * 100 / total) if total and used is not None and 0 <= used <= total else None
    uptime_s, uptime = _uptime(dash.get("persistent_time"))
    eth = _dig(dash, "network_info", "eth0") or {}
    rx, tx = _mbps(eth.get("rx_mbps")), _mbps(eth.get("tx_mbps"))
    cpu = _num(dash.get("cpu_payload"))
    return {"model": _text(attr.get("model")), "version": _text(attr.get("firmware_version"), 16), "build": None, "uptime_s": uptime_s, "uptime": uptime,
            "cpu_pct": None if cpu is None else int(round(cpu)), "temp_c": _num(dash.get("cpu_temp")), "mem_used_pct": percent, "mem_free_kb": None if free is None else int(free),
            "mem_total_kb": None if total is None else int(total), "net": f"Ethernet {rx} down, {tx} up Mbit/s" if rx and tx else None, "net_per_s": None, "net_dropped": None, "udp": None}


def _services(replies: dict, mode_id, decoder: list, pushes: list, power: dict) -> list:
    """Every service the box offers, each with its own state and the facts the device gives about it. In Decoder mode the encode side reads 'off'; in Encoder mode the decode side does."""
    attr, ports = replies.get("sys_attr") or {}, replies.get("ports") or {}
    inp, out = replies.get("hdmi_in") or {}, replies.get("hdmi_out") or {}
    audio, ndi, lan, wifi = replies.get("audio_all") or {}, replies.get("ndi") or {}, replies.get("lan") or {}, replies.get("wifi") or {}
    rows = []
    mode_word = MODES.get(mode_id, "Unknown")
    rows.append(_service("Work mode", "on" if mode_id in MODES else "unknown", mode_word, [_item("Run status", "Running" if _int(_dig(replies, "run_status", "run_status")) == 1 else None)]))
    signal = _int(inp.get("hdmi_signal"))
    rows.append(_service("Video input (HDMI)", "unknown" if signal is None else ("on" if signal else "idle"), "No signal" if signal == 0 else (_text(inp.get("desc")) or "Signal present"),
                         [_item("Size", _size(_int(inp.get("width")), _int(inp.get("height")))), _item("Frame rate", _int(inp.get("framerate"))),
                          _item("Audio", f"{_int(inp.get('audio_signal')) // 1000} kHz" if _int(inp.get("audio_signal")) and _int(inp.get("audio_signal")) > 0 else None)]))
    chip = _output_chip(replies)
    rows.append(_service("Video output", chip["state"], f"{chip['label']} {chip['where']}".strip(),
                         [_item("Audio on output", "on" if _int(out.get("audio_switch")) == 1 else ("off" if _int(out.get("audio_switch")) == 0 else None)),
                          _item("Loop out", "on" if _int(out.get("loop_out_switch")) == 1 else ("off" if _int(out.get("loop_out_switch")) == 0 else None))]))
    encoder_active = mode_id == 0
    venc = [v for v in (_dig(replies, "video_all", "venc") or []) if isinstance(v, dict) and _int(v.get("stream_id")) in (0, 1)]
    enc_items = []
    for venc_item in venc:
        label = "Main" if _int(venc_item.get("stream_id")) == 0 else "Sub"
        kbps = _kbps(venc_item.get("bitrate"))
        enc_items.append(_item(label, ", ".join(part for part in (_selected(venc_item.get("codec")), _size(_int(venc_item.get("width")), _int(venc_item.get("height"))),
                                                                    f"{_int(venc_item.get('framerate'))} fps" if _int(venc_item.get("framerate")) else None,
                                                                    f"{kbps} kbit/s" if kbps else None, _selected(venc_item.get("ratecontrol"))) if part)))
    rows.append(_service("Video encoder", "on" if encoder_active else "off", ("Encoding" if encoder_active else "Set up, not running in Decoder mode") if venc else "No settings read", enc_items))
    source = _selected(audio.get("ai_type"))
    rows.append(_service("Audio", "on" if audio else "unknown", source or "Audio settings",
                         [_item("Encode codec", _selected(audio.get("codec"))), _item("Encode sample rate", _hertz(_selected(audio.get("sample_rate")))),
                          _item("Output volume", _int(audio.get("ao_volume")))]))
    rows.append(_service("Push to servers", "on" if any(p["good"] for p in pushes) else ("idle" if encoder_active or pushes else "off"),
                         f"{sum(1 for p in pushes if p['good'])} of {len(pushes)} {noun(len(pushes), 'push')} online" if pushes else "No pushes reported",
                         [_item(p["where"], p["word"]) for p in pushes[:8]]))
    ndi_on = _int(ndi.get("switch")) == 1
    found = (replies.get("ndi_found") or {}).get("items", [])
    rows.append(_service("NDI", "on" if ndi_on else "off", ("NDI output on" if ndi_on else "NDI output off") if _int(ndi.get("activate")) == 1 else "NDI not activated",
                         [_item("Activated", "yes" if _int(ndi.get("activate")) == 1 else ("no" if _int(ndi.get("activate")) == 0 else None)), _item("Group", _text(ndi.get("groups"))),
                          _item("Multicast", "on" if _int(_dig(ndi, "multicast", "enable")) == 1 else ("off" if _int(_dig(ndi, "multicast", "enable")) == 0 else None)), _item("NDI sources found", len(found))]))
    decoder_active = mode_id == 1
    if decoder:
        worst = next((s for s in decoder if not s["good"]), decoder[0])
        dec_state, dec_line = "on", f"{len(decoder)} {noun(len(decoder), 'stream')} playing: {worst['word']}"
    else:
        dec_state, dec_line = ("idle" if decoder_active else "off"), "No stream switched on" if decoder_active else "Not running in Encoder mode"
    dec_items = []
    for stream in decoder:
        dec_items.append(_item(stream["label"], ", ".join(part for part in (stream["word"], stream["where"], stream["codec"], stream["size"], f"{stream['fps']} fps" if stream["fps"] else None,
                                                                              f"{stream['kbps']} kbit/s" if stream["kbps"] else None, "audio " + stream["audio"] if stream["audio"] else "no audio reported") if part)))
    rows.append(_service("Decoder (stream play)", dec_state, dec_line, dec_items))
    rows.append(_service("Servers", "on", "RTMP, RTSP, HLS, WebSocket, ONVIF",
                         [_item("Web (HTTP / HTTPS)", f"{_int(ports.get('http'))} / {_int(ports.get('https'))}" if _int(ports.get("http")) else None), _item("RTMP", _int(ports.get("rtmp"))), _item("RTSP", _int(ports.get("rtsp"))),
                          _item("HLS", _int(ports.get("hls"))), _item("WebSocket", _int(ports.get("websocket"))), _item("NDI", _int(ports.get("ndi"))),
                          _item("ONVIF", "on" if _int(ports.get("onvif_switch")) == 1 else ("off" if _int(ports.get("onvif_switch")) == 0 else None))]))
    rows.append(_service("Network", "on" if _int(lan.get("net_card_exist")) == 1 else "unknown", "Ethernet " + ("DHCP" if _int(lan.get("ip_dhcp_switch")) == 1 else "fixed address"),
                         [_item("Ethernet addressing", "DHCP" if _int(lan.get("ip_dhcp_switch")) == 1 else ("fixed" if _int(lan.get("ip_dhcp_switch")) == 0 else None)),
                          _item("Wi-Fi client", "on" if _int(wifi.get("switch")) == 1 else ("off" if _int(wifi.get("switch")) == 0 else None))]))
    ptz = replies.get("ptz_client") or {}
    protocol = PTZ_PROTOCOLS.get(_int(ptz.get("protocol")))
    rows.append(_service("Camera control (PTZ)", "idle" if protocol in (None, "None") else "on", protocol or "Not read", [_item("Protocol", protocol)]))
    nas = replies.get("nas") or {}
    nas_items = nas.get("items", []) if isinstance(nas, dict) else []
    rows.append(_service("Storage and recording", "idle", f"{len(nas_items)} network {noun(len(nas_items), 'drive')} set up", [_item(_text(n.get("name")) or "Drive", NAS_WORDS.get(_int(n.get("status")), "Unknown")) for n in nas_items[:4] if isinstance(n, dict)]))
    rows.append(_service("System", "on", f"Firmware {_text(attr.get('firmware_version'), 16) or '?'}",
                         [_item("Firmware", _text(attr.get("firmware_version"), 16)), _item("Web", _text(attr.get("web_version"), 16)), _item("NDI library", _text(attr.get("ndi_version"), 16)), _item("MCU", _text(attr.get("mcu_version"), 16)),
                          _item("ISP", _text(attr.get("isp_version"), 16)), _item("Device name", _text(attr.get("device_name"))), _item("Fan mode", _int(_dig(replies, "fan", "mode"))),
                          _item("Mains power", "present" if _int(power.get("acin_available")) == 1 else ("LOST" if _int(power.get("acin_available")) == 0 else None)),
                          _item("Log saving", "on" if _int(_dig(replies, "log_flag", "save_flag")) == 1 else ("off" if _int(_dig(replies, "log_flag", "save_flag")) == 0 else None))]))
    return rows


def analyse(replies: dict) -> dict:
    """The page's view of the box from the replies read so far (a dict of read name to the reply's `data`, with list replies as {"items": [...]}). Pure: no clock, no network."""
    mode_id = _int(_dig(replies, "workmode", "workmode_id"))
    power = replies.get("power") or {}
    device = _device(replies)
    decoder = _decoder_streams(replies)
    pushes = _pushes(replies)
    notes = _notes(device, mode_id, replies, decoder, pushes, power)
    streams = []
    if mode_id == 1:
        chip = _output_chip(replies)
        for item in decoder:
            streams.append({"label": item["label"] + (f" ({item['where']})" if item["where"] else ""), "direction": "in", "codec": item["codec"], "size": item["size"], "fps": item["fps"], "target_kbps": None,
                            "actual_kbps": item["kbps"], "backlog_kb": None, "backlog_frames": None, "level": "ok", "status": item["word"], "outputs": [chip]})
    else:
        streams = _encoder_streams(replies, mode_id)
        for stream in streams:
            stream["outputs"] = [{"kind": "push", "label": "Push", "where": p["where"], "state": "online" if p["good"] else "offline", "kbps": None} for p in pushes]
    signal = _int(_dig(replies, "hdmi_in", "hdmi_signal"))
    inputs = [] if mode_id == 1 else [{"n": 1, "name": "Video input (HDMI)", "locked": None if signal is None else bool(signal), "size": _text(_dig(replies, "hdmi_in", "desc")) or _size(_int(_dig(replies, "hdmi_in", "width")), _int(_dig(replies, "hdmi_in", "height"))),
               "fps_nominal": _num(_dig(replies, "hdmi_in", "framerate")), "fps_measured": None, "lost": None, "lost_delta": None,
               "audio_hz": _int(_dig(replies, "hdmi_in", "audio_signal")) if (_int(_dig(replies, "hdmi_in", "audio_signal")) or 0) > 0 else None}]
    activity = _activity(mode_id, decoder, pushes, replies)
    return {"level": "ok", "headline": activity["detail"] or activity["word"], "problems": [], "notes": notes, "activity": activity, "device": device, "inputs": inputs, "streams": streams, "hidden_streams": 0, "zixi": None,
            "mode": {"id": mode_id, "word": MODES.get(mode_id, "Unknown")}, "services": _services(replies, mode_id, decoder, pushes, power)}


def _activity(mode_id, decoder: list, pushes: list, replies: dict) -> dict:
    """What the box is doing right now, in one word and one line. This is the row's verdict: it describes, it never judges."""
    if mode_id == 1:
        if not decoder:
            return {"word": "Decoder idle", "detail": "No stream is switched on"}
        first = decoder[0]
        detail = ", ".join(part for part in (first["label"], first["codec"], first["size"], f"{first['fps']} fps" if first["fps"] else None, f"{first['kbps'] / 1000:.2f} Mbit/s" if first["kbps"] else None, first["word"]) if part)
        return {"word": "Decoding", "detail": detail + (f" (and {len(decoder) - 1} more)" if len(decoder) > 1 else "")}
    if mode_id == 0:
        if _int(_dig(replies, "hdmi_in", "hdmi_signal")) == 0:
            return {"word": "Encoder idle", "detail": "No video input signal"}
        online = sum(1 for p in pushes if p["good"])
        ndi_on = _int(_dig(replies, "ndi", "switch")) == 1
        if pushes or ndi_on:
            parts = ([f"{online} of {len(pushes)} {noun(len(pushes), 'push')} online"] if pushes else []) + (["NDI output on"] if ndi_on else [])
            return {"word": "Encoding", "detail": ", ".join(parts)}
        return {"word": "Encoder ready", "detail": "No push or NDI output is on"}
    return {"word": "Mode unknown", "detail": ""}


# ---- The requests ------------------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Reply:
    state: str                # ok | not_logged_in | refused_login | error | unreachable
    data: Optional[dict] = None
    session: str = ""
    note: str = ""


def _unwrap(parsed) -> Optional[dict]:
    """The useful part of a reply: its `data` (or `all` or `webview`, the other names the device uses), a list wrapped as {"items": [...]}, or the whole reply for the few that have no wrapper."""
    if not isinstance(parsed, dict):
        return None
    for name in ("data", "all", "webview"):
        if name in parsed:
            inner = parsed[name]
            return {"items": inner[:64]} if isinstance(inner, list) else (inner if isinstance(inner, dict) else {})
    return {key: value for key, value in parsed.items() if key not in ("rsp", "status")}


def _strip_secrets(read: Read, data: dict) -> dict:
    """Takes the one secret the allowed replies carry (the SRT passphrase) out before anything else sees the reply."""
    if read.name == "srt":
        for key in [key for key in data if re.search(r"pass|streamid|key", key, re.I)]:
            data.pop(key, None)
    return data


class ZowieLink:
    """The real way to talk to the box: JSON over POST on its web port. `login` makes a session; `read` sends one of READS with that session. Nothing else can be sent."""

    def __init__(self, port: int = HTTP_PORT, timeout: float = REQUEST_TIMEOUT_SECONDS):
        self.port, self.timeout = port, timeout

    def _post(self, ip: str, path: str, body: str, session: str = ""):
        headers = {"Content-Type": "application/json", "Accept": "application/json", "Connection": "close"}
        if session:
            headers["uuid"] = session
        connection = http.client.HTTPConnection(ip, self.port, timeout=self.timeout)
        try:
            connection.request("POST", path, body=body, headers=headers)
            reply = connection.getresponse()
            return reply.status, reply.read(MAX_BODY_BYTES + 1)
        finally:
            connection.close()

    @staticmethod
    def _json(status: int, raw: bytes):
        if status != 200 or len(raw) > MAX_BODY_BYTES:
            return None
        try:
            return json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            return None

    def login(self, ip: str, user: str, password: str) -> Reply:
        body = json.dumps({"group": "account", "opt": "login_account", "data": {"username": user, "password": password}}, separators=(",", ":"))
        try:
            status, raw = self._post(ip, LOGIN_PATH, body)
        except (OSError, http.client.HTTPException) as exc:
            return Reply("unreachable", note=type(exc).__name__)
        parsed = self._json(status, raw)
        if not isinstance(parsed, dict):
            return Reply("error", note="login reply not understood")
        if str(parsed.get("status")) != STATUS_OK:
            return Reply("refused_login")
        session = _dig(parsed, "data", "uuid")
        return Reply("ok", session=session) if isinstance(session, str) and 8 <= len(session) <= 80 else Reply("error", note="no session in the login reply")

    def read(self, ip: str, session: str, read: Read) -> Reply:
        if read not in READS:
            raise ValueError("not an allowed read")            # a hard stop: nothing that is not on the fixed list is ever sent
        try:
            status, raw = self._post(ip, f"{read.path}?option=getinfo&t={int(time.time() * 1000)}", read.json(), session)
        except (OSError, http.client.HTTPException) as exc:
            return Reply("unreachable", note=type(exc).__name__)
        parsed = self._json(status, raw)
        if not isinstance(parsed, dict):
            return Reply("error", note=f"HTTP {status}")
        code = str(parsed.get("status"))
        if code == STATUS_NOT_LOGGED_IN:
            return Reply("not_logged_in")
        if code != STATUS_OK:
            return Reply("error", note=f"device status {_text(code, 8)}")
        data = _unwrap(parsed)
        return Reply("ok", data=_strip_secrets(read, data)) if data is not None else Reply("error", note="reply not understood")


# ---- The feed ---------------------------------------------------------------------------------------------------------------------------------------------------
WORDS = {"online": "ONLINE", "no_answer": "NO ANSWER", "login_refused": "LOGIN REFUSED", "waiting": "WAITING", "no_login": "NO LOGIN"}
# What the row says when there is nothing to show of what the box is doing. Plain words, never an alarm.
HEADLINES = {"waiting": "Waiting for the first reading", "no_answer": "No answer", "login_refused": "Login refused",
             "no_login": "No login is set up, so the Watchdog is not reading this box"}
ROLE = "Encoder and decoder: encodes the video input or decodes a stream to SDI and HDMI, with NDI, RTMP, SRT and RTSP"
EMPTY_VIEW = {"level": "ok", "headline": "", "problems": [], "notes": [], "activity": None, "device": None, "inputs": [], "streams": [], "hidden_streams": 0, "zixi": None, "mode": None, "services": []}


class Feed:
    """Reads the ZowieBox in the background. poll_once() runs in one thread; card() may be called from any."""

    def __init__(self, settings, link, ip: str = IP, monotonic=None, wall=None):
        self._settings, self._link, self._ip = settings, link, ip
        self._mono = monotonic or time.monotonic
        self._wall = wall or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self._session = ""
        self._replies: dict = {}
        self._slow_at = -1e9
        self._retry_at = 0.0
        self._signed_in_at: Optional[float] = None
        self._fails = 0
        self._refused = False
        self._reading_at: Optional[float] = None
        self._wall_at: Optional[str] = None
        self._view: Optional[dict] = None
        self._seq = 0
        self._last_state = "waiting"

    def _public_state(self) -> str:
        if self._refused:
            return "login_refused"
        if self._fails >= MISSED_FOR_NO_ANSWER:
            return "no_answer"
        return "online" if self._reading_at is not None else "waiting"

    def _ensure_session(self, now: float) -> Optional[str]:
        """The session, signing in when there is none. Returns a state word when it could not (and the poll stops there), else None."""
        if self._session:
            return None
        if self._retry_at > now:
            return "wait"
        result = self._link.login(self._ip, self._settings.user, self._settings.password)
        with self._lock:
            if result.state == "ok":
                self._session, self._refused, self._signed_in_at = result.session, False, now
                return None
            if result.state == "refused_login":
                self._refused, self._retry_at = True, now + LOGIN_RETRY_SECONDS
                return "refused"
        return "failed"

    def poll_once(self) -> None:
        now = self._mono()
        with self._lock:
            before = self._public_state()
        try:
            self._poll(now)
        except Exception as exc:  # noqa: BLE001 -- a broken link must be a failed reading, never a stopped loop
            logger.error("[zowie_feed] poll error (the loop goes on): %r", type(exc).__name__)
            with self._lock:
                self._fails += 1
        with self._lock:
            after = self._public_state()
        if after != before:
            logger.log(logging.WARNING if after in ("no_answer", "login_refused") else logging.INFO, "[zowie_feed] the ZowieBox is now %s", after)

    def _poll(self, now: float) -> None:
        problem = self._ensure_session(now)
        if problem == "wait":
            with self._lock:
                self._fails += 1                         # still no reading while it waits, so the row ages into "no answer" instead of looking fresh
            return
        if problem is not None:
            if problem == "failed":
                with self._lock:
                    self._fails += 1
            return
        slow_due = now - self._slow_at >= SLOW_EVERY_SECONDS
        replies, worked = dict(self._replies), False
        for read in READS:
            if read.slow and not slow_due:
                continue
            reply = self._link.read(self._ip, self._session, read)
            if reply.state == "not_logged_in":
                self._session = ""                       # the session ended (a restart, a timeout): sign in again on the next poll ...
                if self._signed_in_at is not None and now - self._signed_in_at < LOGIN_RETRY_SECONDS:
                    # LEARN: a box that keeps ONE session per account drops the older one when a new sign-in arrives. If a person's own browser and this reader take turns
                    # signing in, each would end the other's session every 5 seconds. A session lost this soon is treated as that fight: wait a minute before signing in again.
                    self._retry_at = now + LOGIN_RETRY_SECONDS
                break
            if reply.state == "unreachable":
                with self._lock:
                    self._fails += 1
                return
            if reply.state == "ok":
                replies[read.name] = reply.data
                worked = worked or read.name == "dashboard"
        else:
            if slow_due:
                self._slow_at = now
        if not worked:
            with self._lock:
                self._fails += 1
            return
        view = analyse(replies)
        with self._lock:
            self._replies, self._view, self._reading_at, self._wall_at, self._seq, self._fails = replies, view, now, self._wall().isoformat(), self._seq + 1, 0

    def snapshot(self) -> dict:
        """The same as card(): the name the dashboard's helpers call a feed's reading by."""
        return self.card()

    def card(self) -> dict:
        now = self._mono()
        with self._lock:
            state = self._public_state()
            view = copy.deepcopy(self._view) if self._view is not None else dict(EMPTY_VIEW)
            level = "ok" if state == "online" else "nodata"                       # information only: never amber, never red
            headline = HEADLINES.get(state, view["headline"])
            word = view["activity"]["word"].upper() if state == "online" and view["activity"] else WORDS[state]      # online: the row says what the box is doing, not just that it answers
            return {"key": KEY, "title": TITLE, "role": ROLE, "informational": True, "state": state, "word": word, "level": level, "headline": headline, "problems": [], "notes": view["notes"],
                    "activity": view["activity"], "device": view["device"],
                    "inputs": view["inputs"], "streams": view["streams"], "hidden_streams": view["hidden_streams"], "zixi": None, "mode": view["mode"], "services": view["services"],
                    "stale": self._reading_at is not None and (self._fails > 0 or self._refused), "age_s": None if self._reading_at is None else int(now - self._reading_at), "seq": self._seq,
                    "updated_at": self._wall_at}


def placeholder_card(state: str, headline: Optional[str] = None) -> dict:
    """The row for a node that has no reading of the box to show, so the row is ALWAYS on the card (his rule, 2026-12-10: "always make it visible even if I don't login the ZowieBox").
    `no_login`: Core has no ZowieBox login, so nothing is read. `waiting`: the standby has no row from Core yet (Core is older, or not reached). Same shape as Feed.card(), nothing in it
    but words, and never an alarm: level is "nodata", problems is empty."""
    if state not in ("no_login", "waiting"):
        raise ValueError("a placeholder is only for no_login or waiting")
    return {"key": KEY, "title": TITLE, "role": ROLE, "informational": True, "state": state, "word": WORDS[state], "level": "nodata", "headline": headline or HEADLINES[state], "problems": [],
            "notes": [], "activity": None, "device": None, "inputs": [], "streams": [], "hidden_streams": 0, "zixi": None, "mode": None, "services": [], "stale": False, "age_s": None, "seq": 0,
            "updated_at": None}
