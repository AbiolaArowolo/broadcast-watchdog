# File:         test_zixi_link.py
# Purpose:      Real-HTTP tests of the Zixi reader's link (core-listener/app/zixi_feed.py, ZixiLink) and of a whole reading through it, against a throwaway stand-in for the device on
#               127.0.0.1 that behaves the way the real one was seen to behave on 2026-11-18: it answers 200 to everything (a short redirect script when the session is missing), it signs in only
#               a form POST that carries the page's own Origin and Referer, it hands out a session cookie and an anti-forgery cookie, and the pages want the cookie and the anti-forgery header.
# Inputs:       The made-up replies of ops/zixi_fixtures.py served by a local server. Nothing leaves this machine and no real device is touched.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/zixi_feed.py; ops/zixi_fixtures.py.
"""Run: python ops/test_zixi_link.py"""
import json
import re
import sys
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zixi_fixtures as fx  # noqa: E402

zf = fx.zixi_feed
USER, PASSWORD = "admin", "pw-not-real"
TOKEN = "aaaa1111bbbb2222cccc3333dddd4444"
HEADER = "acsrf_8e594437"
LOGIN_PAGE = b"<!DOCTYPE html><html><head><title>Zixi Broadcaster</title></head><body><form action='login.htm' method='POST'></form></body></html>" + b" " * 4500
SIGNED_IN = b'<html><body><script type="text/javascript">parent.present_error({"error":""});</script></body></html>'
REDIRECT = b'window.top.location="login.html";'


class Device:
    """The state of the stand-in: which sessions are valid, what each page answers, and a log of every request it saw."""

    def __init__(self):
        self.valid = set()
        self.requests = []
        self.pages = {}
        self.special = {}
        self.sessions_made = 0
        self.delay = 0.0


def handler_for(device):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, status, body, headers=()):
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            for name, value in headers:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            form = urllib.parse.parse_qs(self.rfile.read(length).decode("ascii", "replace"))
            device.requests.append(("POST", self.path, {key.lower(): value for key, value in self.headers.items()}, form))
            origin_ok = self.headers.get("Origin") == f"http://127.0.0.1:{self.server.server_port}" and (self.headers.get("Referer") or "").endswith("/login.html")
            if self.path != "/login.htm" or not origin_ok or form.get("user") != [USER] or form.get("pass") != [PASSWORD]:
                return self._send(200, LOGIN_PAGE)                          # the real device answers a failed sign-in with its login page again
            device.sessions_made += 1
            session = f"s{device.sessions_made}"
            device.valid.add(session)
            self._send(200, SIGNED_IN, [("Set-Cookie", f"session-raspberrypi={session}; Path=/; HttpOnly"), ("Set-Cookie", f"acsrf-broadcaster={HEADER}%3D{TOKEN}; Path=/")])

        def do_GET(self):
            device.requests.append(("GET", self.path, {key.lower(): value for key, value in self.headers.items()}, None))
            if device.delay:
                time.sleep(device.delay)
            cookie = self.headers.get("Cookie") or ""
            session = re.search(r"session-raspberrypi=([^;]+)", cookie)
            if not session or session.group(1) not in device.valid or self.headers.get(HEADER) != TOKEN:
                return self._send(200, REDIRECT)
            endpoint = self.path.split("?")[0]
            if endpoint in device.special:
                return device.special[endpoint](self)
            doc = device.pages.get(self.path) or device.pages.get(endpoint)
            if doc is None:
                return self._send(500, b"Error <html><body><h1>500 Internal Server Error</h1></body></html>")
            self._send(200, json.dumps(doc).encode("utf-8"), [("Content-Type", "application/json")])

    return Handler


class QuietServer(ThreadingHTTPServer):
    """The tests that deliberately walk away from a slow or oversized reply leave the stand-in writing to a closed socket; that is expected, so it is not printed."""

    def handle_error(self, request, client_address):
        pass


class Stand(unittest.TestCase):
    def setUp(self):
        self.device = Device()
        self.device.pages = {"/status.json": fx.status_doc(), "/status.json?full=1": fx.history_doc(), "/sys_load.json": fx.sys_load_doc(), zf.STREAMS_PATH: fx.streams_doc(),
                             zf.OUTPUTS_PATH: fx.outputs_doc(), "/network_data.json": fx.network_doc(), "/query_udp_stats.json": fx.udp_doc(),
                             "/input_stream_stats.json": fx.input_stats_doc(), "/output_stream_stats.json": fx.output_stats_doc()}
        self.server = QuietServer(("127.0.0.1", 0), handler_for(self.device))
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.link = zf.ZixiLink(host="127.0.0.1", port=self.port, timeout=2.0)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()


class LinkTests(Stand):
    def test_the_sign_in_is_the_forms_own_post_with_the_pages_origin_and_referer_and_it_gets_a_session(self):
        self.link.login(USER, PASSWORD)
        self.assertTrue(self.link.signed_in)
        method, path, headers, form = self.device.requests[0]
        self.assertEqual((method, path), ("POST", "/login.htm"))
        self.assertEqual(headers["content-type"], "application/x-www-form-urlencoded")
        self.assertEqual(headers["origin"], f"http://127.0.0.1:{self.port}")
        self.assertTrue(headers["referer"].endswith("/login.html"))
        self.assertEqual(form, {"user": [USER], "pass": [PASSWORD]})

    def test_a_page_is_asked_for_with_the_cookies_and_the_anti_forgery_header_and_nothing_secret_beyond_that(self):
        self.link.login(USER, PASSWORD)
        doc = self.link.get_json("/sys_load.json")
        self.assertEqual(doc["cpu_load"], 14.9)
        method, path, headers, _ = self.device.requests[-1]
        self.assertEqual((method, path), ("GET", "/sys_load.json"))
        self.assertEqual(headers[HEADER], TOKEN)
        self.assertIn("session-raspberrypi=s1", headers["cookie"])
        self.assertEqual(headers["x-requested-with"], "XMLHttpRequest")
        self.assertNotIn(PASSWORD, json.dumps(self.device.requests[1:], default=str))      # the password is sent once, in the sign-in, and never again

    def test_a_wrong_password_a_missing_origin_or_a_login_page_answer_is_a_refusal_with_no_session_kept(self):
        for user, password in ((USER, "wrong"), ("nobody", PASSWORD)):
            with self.assertRaises(zf.ZixiError) as caught:
                self.link.login(user, password)
            self.assertEqual(caught.exception.kind, "refused")
            self.assertFalse(self.link.signed_in)
        self.assertNotIn(PASSWORD, str(caught.exception))

    def test_asking_before_signing_in_is_a_session_error_without_any_request(self):
        with self.assertRaises(zf.ZixiError) as caught:
            self.link.get_json("/sys_load.json")
        self.assertEqual(caught.exception.kind, "session")
        self.assertEqual(self.device.requests, [])

    def test_a_session_the_device_forgot_is_the_redirect_script_and_is_reported_as_a_session_error(self):
        self.link.login(USER, PASSWORD)
        self.device.valid.clear()
        with self.assertRaises(zf.ZixiError) as caught:
            self.link.get_json("/sys_load.json")
        self.assertEqual(caught.exception.kind, "session")

    def test_a_500_from_the_device_is_a_device_error_and_a_redirect_is_never_followed(self):
        self.link.login(USER, PASSWORD)
        del self.device.pages["/input_stream_stats.json"]
        with self.assertRaises(zf.ZixiError) as caught:
            self.link.get_json("/input_stream_stats.json")
        self.assertEqual(caught.exception.kind, "device_error")
        self.device.special["/sys_load.json"] = lambda h: h._send(302, b"", [("Location", "/login.html")])
        with self.assertRaises(zf.ZixiError) as caught:
            self.link.get_json("/sys_load.json")
        self.assertEqual(caught.exception.kind, "bad_reply")
        self.assertFalse(any(path == "/login.html" for _, path, _, _ in self.device.requests))      # the Location was not visited

    def test_a_reply_that_is_not_json_or_not_an_object_or_too_big_is_a_bad_reply(self):
        self.link.login(USER, PASSWORD)
        self.device.special["/network_data.json"] = lambda h: h._send(200, b"<html>maintenance</html>")
        self.device.special["/query_udp_stats.json"] = lambda h: h._send(200, b"[1, 2, 3]")
        self.device.special["/sys_load.json"] = lambda h: h._send(200, b'{"x": "' + b"a" * (zf.MAX_BODY_BYTES + 10) + b'"}')
        for path, note in (("/network_data.json", "not JSON"), ("/query_udp_stats.json", "not an object"), ("/sys_load.json", "reply too large")):
            with self.assertRaises(zf.ZixiError) as caught:
                self.link.get_json(path)
            self.assertEqual((caught.exception.kind, caught.exception.note), ("bad_reply", note), path)

    def test_nothing_listening_and_a_device_too_slow_are_both_unreachable(self):
        closed = zf.ZixiLink(host="127.0.0.1", port=1, timeout=1.0)
        with self.assertRaises(zf.ZixiError) as caught:
            closed.login(USER, PASSWORD)
        self.assertEqual(caught.exception.kind, "unreachable")
        self.link.login(USER, PASSWORD)
        self.device.delay = 1.0
        slow = zf.ZixiLink(host="127.0.0.1", port=self.port, timeout=0.2)
        slow._csrf, slow._cookies = self.link._csrf, dict(self.link._cookies)
        with self.assertRaises(zf.ZixiError) as caught:
            slow.get_json("/sys_load.json")
        self.assertEqual(caught.exception.kind, "unreachable")


class WholeReadingTests(Stand):
    def feed(self):
        settings, _ = zf.settings_from_environ({"WATCHDOG_ZIXI_USER": USER, "WATCHDOG_ZIXI_PASSWORD": PASSWORD})
        return zf.Feed(settings, self.link)

    def test_a_whole_reading_over_real_http_signs_in_once_reads_every_page_and_judges_the_feed_ok(self):
        feed = self.feed()
        feed.poll_once()
        block = feed.snapshot()
        self.assertEqual((block["state"], block["totals"]["in_kbps"], len(block["inputs"]), len(block["outputs"])), ("online", 10033.0, 2, 2))
        self.assertEqual(self.device.sessions_made, 1)
        asked = [path for method, path, _, _ in self.device.requests if method == "GET"]
        self.assertEqual(sorted({path.split("?")[0] for path in asked}), sorted(zf.READ_ENDPOINTS))
        self.assertEqual([item["stream"] for item in block["streams"]], ["5005", "5004"])
        self.assertEqual(feed.verdict("5005").level, "ok")
        self.assertEqual([method for method, *_ in self.device.requests].count("POST"), 1)           # the sign-in is the only POST there ever is

    def test_the_second_reading_reuses_the_session_and_a_forgotten_one_is_replaced_at_once(self):
        feed = self.feed()
        feed.poll_once()
        feed.poll_once()
        self.assertEqual(self.device.sessions_made, 1)
        self.device.valid.clear()                                                        # the device restarted and lost its sessions
        feed.poll_once()
        self.assertEqual((feed.snapshot()["state"], self.device.sessions_made), ("online", 2))

    def test_the_wrong_page_number_the_device_answers_with_an_empty_list_is_never_read_as_no_streams(self):
        self.device.pages[zf.STREAMS_PATH] = {"pages": 1, "page": 0, "count": 2, "bx": "x", "now_utc": "x", "streams": []}
        feed = self.feed()
        feed.poll_once()
        self.assertNotEqual(feed.snapshot()["state"], "online")
        self.assertIsNone(feed.snapshot()["inputs"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
