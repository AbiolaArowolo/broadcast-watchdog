# File:         test_encoder_feed_link.py
# Purpose:      Tests of the REAL request that reads an encoder's status (core-listener/app/encoder_feed.py, HttpStatusLink) against a stand-in encoder on the loopback address that asks for
#               the same Digest login the owner's encoders ask for: the login is answered, only one path is ever requested, a wrong login is said so, a silent or odd encoder is an
#               honest failure, and the whole thing works end to end through the Feed.
# Inputs:       None (a stand-in encoder on 127.0.0.1, the masked real replies). Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/encoder_feed.py, encoders.py; ops/encoder_fixtures.py.
"""Run: python ops/test_encoder_feed_link.py"""
import importlib
import re
import socket
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import encoder_fixtures as fx  # noqa: E402

feed = importlib.import_module("app.encoder_feed")
encoders = fx.encoders


def closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class RealRequestTests(unittest.TestCase):
    def setUp(self):
        self.encoder = fx.StandInEncoder(status_xml=fx.status_xml("usa_roku"))
        self.link = feed.HttpStatusLink(port=self.encoder.port, timeout=2.0)
        self.addCleanup(self.encoder.close)

    def test_the_login_is_answered_and_the_reply_comes_back_whole(self):
        result = self.link.fetch("127.0.0.1", fx.FACTORY_USER, fx.FACTORY_PASSWORD)
        self.assertEqual((result.state, result.body), ("ok", fx.status_xml("usa_roku")))
        self.assertEqual(feed.parse_status(result.body)["cpu"], 14)

    def test_only_the_status_path_is_ever_requested_first_without_a_login_then_with_it_for_the_very_same_address(self):
        self.link.fetch("127.0.0.1", fx.FACTORY_USER, fx.FACTORY_PASSWORD)
        paths = [path for path, _ in self.encoder.requests]
        self.assertEqual(len(paths), 2)
        for path in paths:
            self.assertRegex(path, r"^/get_status\?_=\d{13}$")
        self.assertEqual(paths[0], paths[1])                                                 # the Digest answer covers the address, so both name the same one
        self.assertNotIn("Authorization", self.encoder.requests[0][1])
        self.assertTrue(self.encoder.requests[1][1]["Authorization"].startswith("Digest "))
        self.assertEqual(self.encoder.restarts, [])                                          # and it never touched the restart address

    def test_the_login_never_travels_in_the_clear(self):
        odd_word = "an-unusual-login-word"                                                 # not the user name: the factory login is admin and admin, and the name does travel
        encoder = fx.StandInEncoder(password=odd_word, status_xml=fx.status_xml("usa_roku"))
        self.addCleanup(encoder.close)
        result = feed.HttpStatusLink(port=encoder.port, timeout=2.0).fetch("127.0.0.1", fx.FACTORY_USER, odd_word)
        self.assertEqual(result.state, "ok")                                                 # it was accepted, so the answer was right without sending the password itself
        for path, headers in encoder.requests:
            self.assertNotIn(odd_word, path + " ".join(headers.values()))

    def test_a_wrong_login_is_refused_and_says_so(self):
        result = self.link.fetch("127.0.0.1", fx.FACTORY_USER, "wrong-password")
        self.assertEqual((result.state, result.body), ("refused_login", ""))
        self.assertEqual(self.encoder.logins_refused, 1)

    def test_an_encoder_that_asks_for_no_login_is_read_with_one_request(self):
        self.encoder.mode = "open"
        result = self.link.fetch("127.0.0.1", fx.FACTORY_USER, fx.FACTORY_PASSWORD)
        self.assertEqual(result.state, "ok")
        self.assertEqual(len(self.encoder.requests), 1)

    def test_an_encoder_that_is_not_there_is_unreachable(self):
        result = feed.HttpStatusLink(port=closed_port(), timeout=1.0).fetch("127.0.0.1", fx.FACTORY_USER, fx.FACTORY_PASSWORD)
        self.assertEqual(result.state, "unreachable")

    def test_an_error_from_the_encoder_is_an_error_with_its_code_and_none_of_its_text(self):
        self.encoder.status_code = 500
        result = self.link.fetch("127.0.0.1", fx.FACTORY_USER, fx.FACTORY_PASSWORD)
        self.assertEqual((result.state, result.body, result.note), ("error", "", "HTTP 500"))

    def test_a_reply_that_is_far_too_big_is_cut_off_and_refused(self):
        self.encoder.status_xml = "<status>" + "<x>1</x>" * 80000 + "</status>"            # about 560 KB
        result = self.link.fetch("127.0.0.1", fx.FACTORY_USER, fx.FACTORY_PASSWORD)
        self.assertEqual((result.state, result.note), ("error", "reply too large"))

    def test_the_failure_note_never_holds_the_login_or_the_reply(self):
        self.encoder.status_code = 500
        self.encoder.status_xml = "secret-text-from-the-encoder"
        result = self.link.fetch("127.0.0.1", fx.FACTORY_USER, fx.FACTORY_PASSWORD)
        self.assertNotIn("secret-text", repr(result))
        self.assertNotIn(fx.FACTORY_PASSWORD, repr(result))


class EndToEndTests(unittest.TestCase):
    def test_the_feed_reads_a_stand_in_encoder_over_real_http_and_shows_it_online_with_its_streams(self):
        encoder = fx.StandInEncoder(status_xml=fx.status_xml("usa_roku"))
        self.addCleanup(encoder.close)
        item = encoders.Encoder("usa_roku", "USA to Roku", "127.0.0.1", "USA stream to Castr (Roku)", "w")
        f = feed.Feed([item], encoders.Settings(fx.FACTORY_USER, fx.FACTORY_PASSWORD), feed.HttpStatusLink(port=encoder.port, timeout=2.0))
        f.poll_once()
        card = f.snapshot()["encoders"][0]
        self.assertEqual((card["state"], card["title"]), ("online", "USA Roku encoder"))
        self.assertEqual([s["label"] for s in card["streams"]], ["Main", "Sub 2"])

    def test_a_wrong_stored_login_shows_login_refused_and_is_not_hammered(self):
        encoder = fx.StandInEncoder(status_xml=fx.status_xml("usa_roku"))
        self.addCleanup(encoder.close)
        item = encoders.Encoder("usa_roku", "USA to Roku", "127.0.0.1", "x", "w")
        clock = [100.0]
        f = feed.Feed([item], encoders.Settings(fx.FACTORY_USER, "wrong"), feed.HttpStatusLink(port=encoder.port, timeout=2.0), monotonic=lambda: clock[0])
        for _ in range(6):
            f.poll_once()
            clock[0] += 5
        self.assertEqual(f.snapshot()["encoders"][0]["state"], "login_refused")
        self.assertEqual(encoder.logins_refused, 1)                                          # six polls over thirty seconds, one real attempt


if __name__ == "__main__":
    unittest.main(verbosity=2)
