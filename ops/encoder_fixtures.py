# File:         encoder_fixtures.py
# Purpose:      Shared test material for the encoder restart tests: a STAND-IN encoder that speaks real HTTP on the loopback address with the same login the owner's encoders ask for
#               (Digest, realm "pbox", a fixed nonce, quality of protection "auth") and counts the restarts it is asked for, a fake link with the same two methods as the real one, and
#               the two REAL requests captured from the owner's encoders on 2026-11-16.
# Inputs:       None (nothing here talks to a real encoder).
# Outputs:      Constants, a server class and a fake link imported by test_encoder_logic.py, test_encoder_wiring.py and test_encoder_panel.py.
# Dependencies: core-listener/app/encoders.py (only for LinkResult, so the fake returns what the real link returns). Python standard library otherwise.
import hashlib
import importlib
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

LISTENER_DIR = Path(__file__).resolve().parent.parent / "core-listener"
sys.path.insert(0, str(LISTENER_DIR))
encoders = importlib.import_module("app.encoders")

# Three real requests captured from the owner's own browser (Chrome, "Copy as cURL") when he pressed Reboot on the USA backup (.169), the Site C encoder (.166) and the Caribbean
# Roku encoder (.167). The factory login is the one he named; each response value is what his browser computed, so a Digest implementation that reproduces them is the encoder's own
# algorithm, and the same /reboot path on three encoders is why the fourth (.168) is expected to behave the same.
FACTORY_USER, FACTORY_PASSWORD = "admin", "admin"
CAPTURED = (
    {"ip": "192.168.7.169", "uri": "/reboot?_=1794821735522", "nonce": "tick", "nc": "0000005f", "cnonce": "e62b899028700f5f", "response": "3d038927c19d409d0aa2cf007578f3e0"},
    {"ip": "192.168.7.166", "uri": "/reboot?_=1794821991186", "nonce": "tick", "nc": "0000006c", "cnonce": "11c8c39bfe3240a3", "response": "1710da08ac45f2093e118ae1292f4bd5"},
    {"ip": "192.168.7.167", "uri": "/reboot?_=1794822144175", "nonce": "tick", "nc": "00000040", "cnonce": "d810302f9eaf1fda", "response": "c0f67c9b14d957d2f876f482ce9a790c"},
)
CHALLENGE_HEADER = 'Digest realm="pbox", nonce="tick", qop="auth"'


def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()  # noqa: S324


class StandInEncoder:
    """An encoder on the loopback address. Front page and /reboot both need the Digest login. `mode` decides what a correct restart request gets: "ok" (200), "drop" (the connection
    is closed without an answer, as a device that is restarting may do), "error" (500) or "open" (no login asked at all). It records every restart it is really asked for."""

    def __init__(self, user: str = FACTORY_USER, password: str = FACTORY_PASSWORD, mode: str = "ok", status_xml=None, status_code: int = 200, delay: float = 0.0):
        self.user, self.password, self.mode = user, password, mode
        self.delay = delay                                                   # seconds the encoder takes to answer GET /get_status once the login is right (a slow device)
        self.status_xml, self.status_code = status_xml, status_code        # what GET /get_status answers (text), and with which code; None = the front page text for every path
        self.restarts, self.logins_refused, self.requests = [], 0, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def _send(self, code, body=b"", extra=None):
                self.send_response(code)
                for name, value in (extra or {}).items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _login_ok(self):
                header = self.headers.get("Authorization", "")
                if not header.startswith("Digest "):
                    return False
                fields = {name: (quoted or bare) for name, quoted, bare in re.findall(r'(\w+)=(?:"([^"]*)"|([^\s,]+))', header[7:])}
                if fields.get("username") != outer.user or fields.get("realm") != "pbox" or fields.get("nonce") != "tick":
                    return False
                first, second = _md5(f"{outer.user}:pbox:{outer.password}"), _md5(f"GET:{fields.get('uri', '')}")
                want = _md5(f"{first}:tick:{fields.get('nc', '')}:{fields.get('cnonce', '')}:auth:{second}")
                return fields.get("uri") == self.path and fields.get("response") == want

            def do_GET(self):
                outer.requests.append((self.path, dict(self.headers)))
                if outer.mode != "open" and not self._login_ok():
                    if self.headers.get("Authorization"):
                        outer.logins_refused += 1
                    self._send(401, b"login needed", {"WWW-Authenticate": CHALLENGE_HEADER})
                    return
                if self.path.startswith("/reboot"):
                    outer.restarts.append((self.path, dict(self.headers)))
                    if outer.mode == "drop":
                        self.close_connection = True
                        self.connection.close()
                        return
                    if outer.mode == "error":
                        self._send(500, b"internal error")
                        return
                    self._send(200, b"OK")
                    return
                if self.path.startswith("/get_status") and outer.status_xml is not None:
                    if outer.delay:
                        import time
                        time.sleep(outer.delay)
                    self._send(outer.status_code, outer.status_xml.encode("utf-8"), {"Content-Type": "text/xml"})
                    return
                self._send(200, b"<html>front page</html>")

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class FakeLink:
    """The same two methods as encoders.HttpLink, with answers set by the test and a record of every call (including the login it was handed)."""

    def __init__(self, up=None, result=None):
        self.up = {} if up is None else up                      # ip -> bool; an ip not listed is up
        self.result = result or encoders.LinkResult("accepted", 200, "OK")
        self.restarts, self.probes = [], []
        self.hold = None                                        # a threading.Event: restart() waits for it (to test two presses at once)
        self.entered = threading.Event()

    def is_up(self, ip):
        self.probes.append(ip)
        return self.up.get(ip, True)

    def restart(self, ip, user, password):
        self.restarts.append((ip, user, password))
        self.entered.set()
        if self.hold is not None:
            self.hold.wait(5)
        return self.result


# ---- The masked /get_status replies (the unpublished design notes) --------------------------------------------------------------------------------------
# One real reply from each encoder, taken from the owner's HAR files on 2026-11-16 through a masking script (every URL cut to scheme, host and first path segment, public addresses
# replaced, password-like fields blanked). They hold no stream key and no login.
STATUS_FIXTURES = Path(__file__).resolve().parent / "encoder_status_fixtures"
STATUS_NAMES = ("site_c", "usa_roku", "caribbean_roku", "usa_backup")


def status_xml(name: str) -> str:
    return (STATUS_FIXTURES / f"status_{name}.xml").read_text(encoding="utf-8")


def edit_status(xml: str, edits: dict) -> str:
    """The same reply with some values changed. `edits` maps an ElementTree path ("cpuusage", "vi[@id='0']/int_cnt") to the new text."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml)
    for path, value in edits.items():
        node = root.find(path)
        if node is None:
            raise KeyError(path)
        node.text = str(value)
    return '<?xml version="1.0" encoding="UTF-8"?>' + ET.tostring(root, encoding="unicode")
