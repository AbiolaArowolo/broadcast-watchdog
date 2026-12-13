# File:         test_zowie_feed.py
# Purpose:      Tests for the ZowieBox reader (core-listener/app/zowie_feed.py, the unpublished design notes): the fixed read-only list, the card made from real (masked) replies in Decoder mode and
#               in Encoder mode, the login and session against a stand-in device on the loopback address, the four states, and hostile input.
# Inputs:       ops/zowie_status_fixtures/replies.json (masked replies from the owner's own capture of 2026-12-08).
# Outputs:      unittest result.
# Dependencies: Python standard library.
import copy
import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "core-listener"))
from app import zowie_feed as z  # noqa: E402

FIXTURE = json.loads((HERE / "zowie_status_fixtures" / "replies.json").read_text(encoding="utf-8"))
USER, PASSWORD, SESSION = "watchdog", "test-password-1", "11111111-2222-3333-4444-555555555555"


def unwrapped() -> dict:
    """The fixture the way the feed holds it: each reply cut down by the same rule the link uses."""
    return {name: z._strip_secrets(next(item for item in z.READS if item.name == name), z._unwrap(reply)) for name, reply in copy.deepcopy(FIXTURE).items()}


def card_of(replies: dict) -> dict:
    return z.analyse(replies)


class ReadListTests(unittest.TestCase):
    def test_every_read_is_a_getinfo_call_and_none_can_change_or_expose_anything(self):
        self.assertEqual(len(z.READS), 25)
        self.assertEqual(len(set(item.name for item in z.READS)), 25)
        for item in z.READS:
            with self.subTest(read=item.name):
                body = item.json().lower()
                self.assertTrue(item.path in ("/system", "/video", "/audio", "/network", "/stream", "/streamplay", "/ptzctrl", "/storage"))
                for banned in ("set_", "_set", "login", "account", "license", "get_hardware_info", "get_ap_info", "wifi_list", "ndi_find", "reboot", "reset", "shutdown", "power_off", "add_", "del_", "update_", "modify"):
                    self.assertNotIn(banned, body)

    def test_the_link_refuses_anything_that_is_not_on_the_list_before_any_request(self):
        link = z.ZowieLink(port=1)                        # nothing listens there: if a request were made it would fail as "unreachable", not raise
        for body in ((("group", "syscontrol"), ("opt", "power_off")), (("group", "syscontrol"), ("opt", "set_reboot_info")), (("group", "ap"), ("opt", "get_ap_info"))):
            with self.subTest(body=body):
                with self.assertRaises(ValueError):
                    link.read("127.0.0.1", SESSION, z.Read("x", "/system", body))

    def test_the_device_address_is_fixed_in_the_code(self):
        self.assertEqual(z.IP, "192.168.7.165")
        self.assertEqual(z.Feed.__init__.__defaults__[0], z.IP)


class DecoderModeCardTests(unittest.TestCase):
    """The box as the capture found it: Decoder mode, playing an SRT stream the device itself calls 'Running (no audio)'."""

    def setUp(self):
        self.card = card_of(unwrapped())

    def test_it_says_decoder_and_reports_what_it_is_playing(self):
        self.assertEqual(self.card["mode"], {"id": 1, "word": "Decoder"})
        stream = self.card["streams"][0]
        self.assertEqual((stream["direction"], stream["codec"], stream["size"], stream["fps"], stream["actual_kbps"]), ("in", "H.265", "1920x1080", 30, 1975))
        self.assertIn("SRT stream in", stream["label"])
        self.assertEqual(stream["status"], "Running (no audio)")
        self.assertEqual((stream["outputs"][0]["kind"], stream["outputs"][0]["state"]), ("video_out", "on"))

    def test_the_devices_own_not_ok_word_is_shown_as_information_and_is_never_a_reason_or_a_colour(self):
        self.assertIn("SRT stream in: Running (no audio)", self.card["notes"])
        self.assertEqual(self.card["problems"], [])
        self.assertEqual(self.card["level"], "ok")

    def test_the_device_figures(self):
        device = self.card["device"]
        self.assertEqual((device["model"], device["version"], device["cpu_pct"], device["temp_c"]), ("ZowieBox-SDI", "2.0.0.57", 5, 44.5))
        self.assertEqual(device["uptime"], "4 d 18 h")                     # 114:20:31
        self.assertEqual(device["mem_used_pct"], 44)
        self.assertIn("Ethernet", device["net"])

    def test_every_service_is_listed_with_a_state_and_the_encode_side_is_off(self):
        names = [row["name"] for row in self.card["services"]]
        for expected in ("Work mode", "Video input (HDMI)", "Video output", "Video encoder", "Audio", "Push to servers", "NDI", "Decoder (stream play)", "Servers", "Network", "Camera control (PTZ)",
                         "Storage and recording", "System"):
            self.assertIn(expected, names)
        rows = {row["name"]: row for row in self.card["services"]}
        self.assertEqual(rows["Video encoder"]["state"], "off")
        self.assertEqual(rows["Decoder (stream play)"]["state"], "on")
        self.assertEqual(rows["Work mode"]["line"], "Decoder")
        self.assertEqual(rows["Video output"]["state"], "on")
        self.assertTrue(any("Main" == item[0] and "H.265" in item[1] for item in rows["Video encoder"]["items"]))
        self.assertTrue(any(item[0] == "RTSP" and item[1] == "554" for item in rows["Servers"]["items"]))

    def test_the_hdmi_input_is_not_shown_as_an_input_in_decoder_mode_but_is_in_encoder_mode(self):
        self.assertEqual(self.card["inputs"], [])                               # not in use while it decodes; its audio would only be confused with the stream's "no audio"
        encoder = unwrapped()
        encoder["workmode"] = {"workmode_id": 0}
        self.assertEqual([item["name"] for item in card_of(encoder)["inputs"]], ["Video input (HDMI)"])

    def test_the_services_do_not_say_the_same_fact_twice(self):
        rows = {row["name"]: row for row in self.card["services"]}
        self.assertNotIn("Mode", [item[0] for item in rows["Work mode"]["items"]])
        self.assertNotIn("Format", [item[0] for item in rows["Video input (HDMI)"]["items"]])
        self.assertIn(("Encode sample rate", "48000 Hz"), [tuple(item) for item in rows["Audio"]["items"]])

    def test_the_headline_says_what_it_is_doing_and_the_detail_has_the_devices_own_word(self):
        self.assertEqual(self.card["headline"], self.card["activity"]["detail"])
        self.assertEqual(self.card["activity"]["word"], "Decoding")
        for part in ("SRT stream in", "H.265", "1920x1080", "30 fps", "1.98 Mbit/s", "Running (no audio)"):
            self.assertIn(part, self.card["activity"]["detail"])


class EncoderModeCardTests(unittest.TestCase):
    def setUp(self):
        replies = unwrapped()
        replies["workmode"] = {"workmode_id": 0}
        replies["srt"] = {**replies["srt"], "play_switch": 0}
        self.replies = replies

    def test_the_encode_streams_are_listed_and_the_decode_side_is_off(self):
        card = card_of(self.replies)
        self.assertEqual(card["mode"]["word"], "Encoder")
        self.assertEqual([item["label"] for item in card["streams"]], ["Main stream", "Sub stream"])
        main = card["streams"][0]
        self.assertEqual((main["codec"], main["size"], main["fps"], main["target_kbps"]), ("H.265", "1920x1080", 30, 12000))
        rows = {row["name"]: row for row in card["services"]}
        self.assertEqual(rows["Video encoder"]["state"], "on")
        self.assertEqual(rows["Decoder (stream play)"]["state"], "off")

    def test_a_push_that_is_not_online_is_a_note_and_a_chip_never_a_problem(self):
        self.replies["push"] = {"publish_status": [{"url": "rtmp://live.example.net/app/SECRETKEY123", "status": 3}, {"url": "rtmp://other.example.net/x", "status": 1}]}
        card = card_of(self.replies)
        self.assertIn("Push to live.example.net: URL connection failed", card["notes"])
        self.assertEqual((card["problems"], card["level"]), ([], "ok"))
        states = [out["state"] for out in card["streams"][0]["outputs"]]
        self.assertEqual(states, ["offline", "online"])                       # neutral words: this card has no yellow "not connected" chip
        self.assertNotIn("SECRETKEY123", json.dumps(card))                    # only the host ever leaves the module, never the path where a key sits
        self.assertEqual(card["activity"], {"word": "Encoding", "detail": "1 of 2 pushes online"})

    def test_no_video_signal_is_said_in_encoder_mode_only_and_as_information(self):
        self.replies["hdmi_in"] = {**self.replies["hdmi_in"], "hdmi_signal": 0}
        card = card_of(self.replies)
        self.assertIn("No video input signal", card["notes"])
        self.assertEqual(card["activity"], {"word": "Encoder idle", "detail": "No video input signal"})
        self.assertEqual((card["problems"], card["level"]), ([], "ok"))
        decoder = unwrapped()
        decoder["hdmi_in"] = {**decoder["hdmi_in"], "hdmi_signal": 0}
        self.assertNotIn("No video input signal", card_of(decoder)["notes"])


class RuleTests(unittest.TestCase):
    def test_heat_cpu_memory_and_lost_mains_are_notes_only_the_row_stays_calm(self):
        replies = unwrapped()
        replies["dashboard"] = {**replies["dashboard"], "cpu_payload": 91.2, "cpu_temp": 96.0, "memory_info": {"total": "1000", "used": "950", "free": "50"}}
        replies["power"] = {**replies["power"], "acin_available": 0}
        card = card_of(replies)
        self.assertEqual((card["level"], card["problems"]), ("ok", []))
        for text in ("CPU at 91%", "Temperature 96.0 C", "Memory 95% used", "Mains power lost, running on battery"):
            self.assertIn(text, card["notes"])

    def test_a_healthy_decode_has_no_notes(self):
        replies = unwrapped()
        replies["srt"] = {**replies["srt"], "streamplay_status": 1}
        card = card_of(replies)
        self.assertEqual((card["problems"], card["notes"], card["level"]), ([], [], "ok"))

    def test_unknown_status_numbers_and_odd_types_do_not_break_the_card(self):
        replies = unwrapped()
        replies["srt"] = {**replies["srt"], "streamplay_status": 99, "bandwidth": "lots", "width": None}
        replies["dashboard"] = {"cpu_payload": "x", "memory_info": "no"}
        replies["hdmi_in"] = {"hdmi_signal": "yes"}
        card = card_of(replies)
        self.assertIn("SRT stream in: Status 99", card["notes"])
        self.assertIsNone(card["device"]["cpu_pct"])

    def test_text_from_the_device_is_cut_to_safe_characters(self):
        replies = unwrapped()
        replies["sys_attr"] = {**replies["sys_attr"], "model": "<script>alert(1)</script>Zowie" + "x" * 80}
        self.assertNotIn("<", json.dumps(card_of(replies)))
        self.assertLessEqual(len(card_of(replies)["device"]["model"]), 40)

    def test_the_card_never_carries_a_secret_or_the_devices_own_identity(self):
        replies = unwrapped()
        replies["srt"] = {**replies["srt"], "passphrase": "TOPSECRETPASS", "streamId": "STREAMSECRET", "play_url": "srt://h:1?streamid=STREAMSECRET&passphrase=TOPSECRETPASS"}
        replies = {name: z._strip_secrets(next(item for item in z.READS if item.name == name), dict(data)) for name, data in replies.items()}
        text = json.dumps(card_of(replies))
        for forbidden in ("TOPSECRETPASS", "STREAMSECRET", "passphrase", "streamid", "uuid", "license", "chipid"):
            self.assertNotIn(forbidden, text)


class InformationOnlyTests(unittest.TestCase):
    """His rule, 2026-12-10: the ZowieBox is not critical broadcast equipment, so it never alarms. It only always shows what it is doing."""

    LEVELS_THAT_ALARM = ("warning", "critical", "error", "attention")

    def test_no_state_the_card_can_be_in_ever_carries_an_alarming_level_or_a_problem(self):
        loud = unwrapped()
        loud["dashboard"] = {**loud["dashboard"], "cpu_payload": 99, "cpu_temp": 99.0}
        loud["power"] = {**loud["power"], "acin_available": 0}
        waiting = z.Feed(z.Settings(USER, PASSWORD), z.ZowieLink(port=1)).card()
        for label, card in (("waiting", waiting), ("loud", {**card_of(loud), "state": "online"})):
            with self.subTest(case=label):
                self.assertNotIn(card["level"], self.LEVELS_THAT_ALARM)
                self.assertEqual(card["problems"], [])

    def test_every_card_says_it_is_informational_and_every_service_state_is_a_plain_activity_word(self):
        feed = z.Feed(z.Settings(USER, PASSWORD), z.ZowieLink(port=1))
        self.assertTrue(feed.card()["informational"])
        for row in card_of(unwrapped())["services"]:
            self.assertIn(row["state"], ("on", "idle", "off", "unknown"))

    def test_the_module_has_no_alarm_vocabulary_left_in_its_code(self):
        source = (HERE.parent / "core-listener" / "app" / "zowie_feed.py").read_text(encoding="utf-8")
        code_lines = [line for line in source.splitlines() if not line.lstrip().startswith("#")]
        for line in code_lines:
            for banned in ('"warning"', '"critical"', '"attention"'):
                self.assertNotIn(banned, line)

    def test_a_login_that_is_refused_or_a_box_that_does_not_answer_is_a_quiet_word_not_an_alarm(self):
        for state, word in (("login_refused", "LOGIN REFUSED"), ("no_answer", "NO ANSWER"), ("waiting", "WAITING")):
            with self.subTest(state=state):
                self.assertEqual(z.WORDS[state], word)

    def test_what_it_is_doing_in_each_mode(self):
        decoding = card_of(unwrapped())["activity"]
        self.assertEqual(decoding["word"], "Decoding")
        idle = unwrapped()
        idle["srt"] = {**idle["srt"], "play_switch": 0}
        self.assertEqual(card_of(idle)["activity"], {"word": "Decoder idle", "detail": "No stream is switched on"})
        encoder = unwrapped()
        encoder["workmode"] = {"workmode_id": 0}
        self.assertEqual(card_of(encoder)["activity"]["word"], "Encoder ready")
        encoder["ndi"] = {**encoder["ndi"], "switch": 1}
        self.assertEqual(card_of(encoder)["activity"], {"word": "Encoding", "detail": "NDI output on"})
        unknown = unwrapped()
        unknown["workmode"] = {}
        self.assertEqual(card_of(unknown)["activity"]["word"], "Mode unknown")


# ---- A stand-in device on the loopback address -------------------------------------------------------------------------------------------------------------
class StandIn(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, replies: dict):
        super().__init__(("127.0.0.1", 0), StandInHandler)
        self.replies, self.log = replies, []
        self.session_ok = True
        self.password = PASSWORD
        self.raw_override = {}


class StandInHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def do_POST(self):  # noqa: N802 -- the name http.server asks for
        server = self.server
        body = self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode("utf-8")
        parsed_url = urlparse(self.path)
        option = parse_qs(parsed_url.query).get("option", [""])[0]
        request = json.loads(body)
        server.log.append({"path": parsed_url.path, "option": option, "group": request.get("group"), "opt": request.get("opt"), "uuid": self.headers.get("uuid"), "has_password": "password" in body})
        if request.get("opt") == "login_account":
            ok = request["data"]["username"] == USER and request["data"]["password"] == server.password
            reply = {"rsp": "succeed", "status": "00000", "data": {"uuid": SESSION, "type": 1}} if ok else {"rsp": "login failed", "status": "80004"}
        elif self.headers.get("uuid") != SESSION or not server.session_ok:
            reply = {"rsp": "not login", "status": "80003"}
        else:
            name = next((item.name for item in z.READS if item.path == parsed_url.path and item.json() == json.dumps(request, separators=(",", ":"))), None)
            reply = server.raw_override.get(name) or (FIXTURE.get(name) if name else None) or {"rsp": "error", "status": "00001"}
        raw = json.dumps(reply).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class LinkTests(unittest.TestCase):
    def setUp(self):
        self.server = StandIn(FIXTURE)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.link = z.ZowieLink(port=self.server.server_address[1], timeout=3.0)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def feed(self, password=PASSWORD, clock=None):
        return z.Feed(z.Settings(USER, password), self.link, ip="127.0.0.1", monotonic=clock)

    def test_one_poll_signs_in_once_then_reads_every_call_with_the_session(self):
        feed = self.feed()
        feed.poll_once()
        card = feed.card()
        self.assertEqual((card["state"], card["word"], card["mode"]["word"]), ("online", "DECODING", "Decoder"))     # the row says what it is doing, not just that it answers
        logins = [item for item in self.server.log if item["opt"] == "login_account"]
        reads = [item for item in self.server.log if item["opt"] != "login_account"]
        self.assertEqual(len(logins), 1)
        self.assertEqual(len(reads), 25)                                    # the first poll reads the fast and the slow calls
        self.assertTrue(all(item["option"] == "getinfo" and item["uuid"] == SESSION for item in reads))
        self.assertEqual(sum(1 for item in self.server.log if item["has_password"]), 1)   # the password is sent exactly once, in the login, and never with a read

    def test_the_slow_calls_are_read_once_a_minute_not_every_poll(self):
        now = [100.0]
        feed = self.feed(clock=lambda: now[0])
        feed.poll_once()
        self.server.log.clear()
        now[0] += 5
        feed.poll_once()
        self.assertEqual(len(self.server.log), sum(1 for item in z.READS if not item.slow))
        self.server.log.clear()
        now[0] += 61
        feed.poll_once()
        self.assertEqual(len(self.server.log), len(z.READS))

    def test_a_wrong_login_is_refused_and_not_asked_again_for_a_minute(self):
        now = [100.0]
        feed = self.feed(password="wrong-password", clock=lambda: now[0])
        feed.poll_once()
        self.assertEqual(feed.card()["state"], "login_refused")
        self.assertEqual(feed.card()["headline"], "Login refused")
        for _ in range(5):
            now[0] += 5
            feed.poll_once()
        self.assertEqual(sum(1 for item in self.server.log if item["opt"] == "login_account"), 1)     # the account is never hammered: a device can lock it
        now[0] += 60
        feed.poll_once()
        self.assertEqual(sum(1 for item in self.server.log if item["opt"] == "login_account"), 2)

    def logins(self):
        return sum(1 for item in self.server.log if item["opt"] == "login_account")

    def test_a_session_that_ended_after_a_long_time_is_signed_in_again_on_the_next_poll(self):
        now = [100.0]
        feed = self.feed(clock=lambda: now[0])
        feed.poll_once()
        now[0] += 600                                                       # a long session, so an ordinary timeout or a restart of the box
        self.server.session_ok = False
        feed.poll_once()
        self.server.session_ok = True
        now[0] += 5
        feed.poll_once()
        self.assertEqual(self.logins(), 2)
        self.assertEqual(feed.card()["state"], "online")

    def test_a_session_lost_within_a_minute_of_signing_in_is_not_fought_over_every_five_seconds(self):
        # A box that keeps one session per account drops the older one at each new sign-in. If a person's browser and this reader took turns, each poll would end the person's session.
        now = [100.0]
        feed = self.feed(clock=lambda: now[0])
        feed.poll_once()
        self.server.session_ok = False                                      # lost 5 seconds after it began
        now[0] += 5
        feed.poll_once()
        self.server.session_ok = True
        for _ in range(10):                                                 # ten polls in the next 50 seconds: none may sign in
            now[0] += 5
            feed.poll_once()
        self.assertEqual(self.logins(), 1, "signed in again inside the minute")
        self.assertEqual(feed.card()["state"], "no_answer")                 # the waiting row ages into a quiet word, it does not look fresh
        now[0] += 15                                                        # past the minute
        feed.poll_once()
        self.assertEqual(self.logins(), 2)
        self.assertEqual(feed.card()["state"], "online")

    def test_a_stream_address_is_shown_as_its_first_two_parts_and_a_name_as_it_is(self):
        self.assertEqual(z._host("srt://198.51.100.5:10002?streamid=SECRET"), "198.51.x.x:10002")
        self.assertEqual(z._host("203.0.113.9"), "203.0.x.x")
        self.assertEqual(z._host("srt://user:pw@203.0.113.9:9000/live"), "203.0.x.x:9000")
        self.assertEqual(z._host("rtmp://live.example.com:1935/app/KEY"), "live.example.com:1935")
        self.assertIsNone(z._host(None))
        feed = self.feed()
        feed.poll_once()
        text = json.dumps(feed.card())
        self.assertNotIn("198.51.100.5", text)                              # the decoder's SRT sender, in the card as the page gets it
        self.assertIn("198.51.x.x:10002", text)

    def test_the_ndi_machine_name_never_reaches_the_card_because_the_real_box_builds_it_from_its_serial(self):
        reply = copy.deepcopy(FIXTURE["ndi"])
        reply["data"]["machinename"] = "ZowieBox-SDI-SERIAL4711"
        self.server.raw_override["ndi"] = reply
        feed = self.feed()
        feed.poll_once()
        self.assertNotIn("SERIAL4711", json.dumps(feed.card()))

    def test_a_dead_device_is_no_answer_after_two_misses_and_the_last_numbers_are_kept(self):
        feed = self.feed()
        feed.poll_once()
        self.server.shutdown()
        self.server.server_close()
        feed.poll_once()
        self.assertEqual(feed.card()["state"], "online")                    # one miss is tolerated
        feed.poll_once()
        card = feed.card()
        self.assertEqual((card["state"], card["level"], card["headline"], card["stale"]), ("no_answer", "nodata", "No answer", True))
        self.assertEqual(card["mode"]["word"], "Decoder")                   # the last reading is still there, marked old

    def test_the_srt_passphrase_in_a_real_reply_never_reaches_the_card(self):
        reply = copy.deepcopy(FIXTURE["srt"])
        reply["data"]["passphrase"] = "TOPSECRETPASS"
        reply["data"]["streamId"] = "STREAMSECRET"
        self.server.raw_override["srt"] = reply
        feed = self.feed()
        feed.poll_once()
        text = json.dumps(feed.card())
        self.assertNotIn("TOPSECRETPASS", text)
        self.assertNotIn("STREAMSECRET", text)

    def test_a_reply_that_is_not_json_or_too_big_is_a_failed_reading(self):
        self.server.raw_override["dashboard"] = {"junk": "x" * (z.MAX_BODY_BYTES + 10)}
        feed = self.feed()
        feed.poll_once()
        self.assertEqual(feed.card()["state"], "waiting")                   # no dashboard reading, so no card yet
        feed.poll_once()
        self.assertEqual(feed.card()["state"], "no_answer")


class FeedStateTests(unittest.TestCase):
    def test_before_any_reading_the_card_waits_and_says_so(self):
        feed = z.Feed(z.Settings(USER, PASSWORD), z.ZowieLink(port=1))
        card = feed.card()
        self.assertEqual((card["state"], card["level"], card["headline"], card["services"]), ("waiting", "nodata", "Waiting for the first reading", []))
        self.assertEqual(card["key"], "zowie")


class SettingsTests(unittest.TestCase):
    def test_neither_setting_means_off_one_alone_is_a_problem_and_a_bad_value_is_refused(self):
        self.assertEqual(z.settings_from_environ({}), (None, []))
        self.assertIsNone(z.settings_from_environ({"WATCHDOG_ZOWIE_USER": "a"})[0])
        self.assertIn("must both be set", z.settings_from_environ({"WATCHDOG_ZOWIE_USER": "a"})[1][0])
        settings, problems = z.settings_from_environ({"WATCHDOG_ZOWIE_USER": "watchdog", "WATCHDOG_ZOWIE_PASSWORD": "pw 1"})
        self.assertIsNone(settings)
        self.assertNotIn("pw 1", problems[0])
        settings, problems = z.settings_from_environ({"WATCHDOG_ZOWIE_USER": "watchdog", "WATCHDOG_ZOWIE_PASSWORD": "good-pass"})
        self.assertEqual((settings, problems), (z.Settings("watchdog", "good-pass"), []))


if __name__ == "__main__":
    unittest.main(verbosity=2)
