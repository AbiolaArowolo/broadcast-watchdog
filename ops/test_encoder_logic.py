# File:         test_encoder_logic.py
# Purpose:      Tests of core-listener/app/encoders.py: the Digest login against the RFC's worked example and three REAL requests captured from the owner's encoders, the restart exchange
#               against a stand-in encoder that speaks real HTTP (accepted, wrong login, no answer, an error, an encoder that asks for no login, nothing listening), the settings, the rules
#               (one restart at a time, a cooldown for each encoder, honest results) and the small audit table.
# Inputs:       None (a stand-in encoder on the loopback address, a fake link, a fake clock and an in-memory database). Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/encoders.py and ops/encoder_fixtures.py.
"""Run: python ops/test_encoder_logic.py

What is proven here, in plain words (the unpublished design notes): the login is computed exactly as the encoders' own web page computes it; a restart is sent only after the encoder's login
challenge was read and only with the right login; a wrong login restarts nothing; an encoder that asks for no login is never sent a restart; "done" is reported only when the encoder
answered, an encoder that goes quiet after the request is "unverified" and never "done", and an unreachable one says so; only the fixed list of encoders can be reached; two restarts
cannot run at once; an encoder just sent a restart is not sent another for the cooldown; and the login never appears in a result, a log row or a setting's printout.
"""
import socket
import sqlite3
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import encoder_fixtures as fx  # noqa: E402

encoders = fx.encoders
LOGIN = (fx.FACTORY_USER, fx.FACTORY_PASSWORD)


def closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class DigestTests(unittest.TestCase):
    def test_the_worked_example_of_rfc_2617_comes_out_exactly(self):
        got = encoders.digest_response("Mufasa", "testrealm@host.com", "Circle Of Life", "GET", "/dir/index.html", "dcd98b7102dd2f0e8b11d0f600bfb0c093", "00000001", "0a4f113b", "auth")
        self.assertEqual(got, "6629fae49393a05397450978507c4ef1")

    def test_the_md5_is_declared_as_protocol_use_so_the_security_scan_in_ci_accepts_it_and_it_is_still_plain_md5(self):
        # CI runs bandit over the service code and fails on medium or high findings. hashlib.md5 without usedforsecurity=False is rule B324 (high). The encoders speak HTTP Digest (MD5), so
        # the hash must stay MD5 (the known value below is the standard test vector) but is declared as not used to protect a secret. A "noqa" comment is for another tool and is ignored.
        import inspect
        self.assertIn("usedforsecurity=False", inspect.getsource(encoders._md5))
        self.assertEqual(encoders._md5("abc"), "900150983cd24fb0d6963f7d28e17f72")

    def test_each_real_request_the_owner_captured_is_reproduced_byte_for_byte(self):
        challenge = encoders.parse_challenge(fx.CHALLENGE_HEADER)
        for capture in fx.CAPTURED:
            with self.subTest(capture["ip"]):
                header = encoders.authorization(*LOGIN, challenge, "GET", capture["uri"], nc=int(capture["nc"], 16), cnonce=capture["cnonce"])
                self.assertEqual(header, f'Digest username="admin", realm="pbox", nonce="tick", uri="{capture["uri"]}", response="{capture["response"]}", qop=auth, nc={capture["nc"]}, cnonce="{capture["cnonce"]}"')

    def test_a_wrong_password_gives_a_different_answer(self):
        challenge = encoders.parse_challenge(fx.CHALLENGE_HEADER)
        capture = fx.CAPTURED[0]
        header = encoders.authorization("admin", "not-the-password", challenge, "GET", capture["uri"], nc=int(capture["nc"], 16), cnonce=capture["cnonce"])
        self.assertNotIn(capture["response"], header)

    def test_the_password_is_never_in_the_header_and_each_request_gets_a_fresh_client_nonce(self):
        challenge = encoders.parse_challenge(fx.CHALLENGE_HEADER)
        first, second = (encoders.authorization("admin", "a-very-secret-word", challenge, "GET", "/reboot?_=1") for _ in range(2))
        self.assertNotIn("a-very-secret-word", first)
        self.assertNotEqual(first, second)

    def test_a_challenge_is_read_and_anything_this_cannot_answer_is_refused(self):
        self.assertEqual(encoders.parse_challenge(fx.CHALLENGE_HEADER), {"realm": "pbox", "nonce": "tick", "qop": "auth"})
        self.assertEqual(encoders.parse_challenge('Digest realm="a", nonce=abc, qop="auth,auth-int"')["qop"], "auth")
        self.assertEqual(encoders.parse_challenge('digest realm="a", nonce="b"')["qop"], "")                              # an old-style challenge without qop
        for bad in (None, 5, "", "Basic realm=x", 'Digest nonce="b"', 'Digest realm="a"', 'Digest realm="a", nonce="b", algorithm=SHA-256', 'Digest realm="a", nonce="b", qop="auth-int"', "Digestrealm=x"):
            self.assertIsNone(encoders.parse_challenge(bad), bad)

    def test_a_challenge_without_qop_is_answered_the_old_way(self):
        challenge = encoders.parse_challenge('Digest realm="r", nonce="n"')
        header = encoders.authorization("u", "p", challenge, "GET", "/x")
        self.assertNotIn("qop=", header)
        self.assertNotIn("cnonce", header)
        self.assertEqual(encoders.digest_response("u", "r", "p", "GET", "/x", "n", "", "", ""), header.split('response="')[1].split('"')[0])


class HttpLinkTests(unittest.TestCase):
    def setUp(self):
        self.encoder = fx.StandInEncoder()
        self.addCleanup(self.encoder.close)
        self.link = encoders.HttpLink(self.encoder.port, connect_timeout=2, reply_timeout=2, probe_timeout=0.5)

    def test_a_right_login_restarts_it_once_and_it_answers(self):
        result = self.link.restart("127.0.0.1", *LOGIN)
        self.assertEqual((result.state, result.status), ("accepted", 200))
        self.assertEqual(len(self.encoder.restarts), 1)

    def test_the_first_request_is_the_harmless_front_page_and_the_restart_comes_second(self):
        self.link.restart("127.0.0.1", *LOGIN)
        paths = [path for path, _headers in self.encoder.requests]
        self.assertEqual(paths[0], "/")
        self.assertTrue(paths[1].startswith("/reboot?_="), paths)
        self.assertEqual(len(paths), 2)

    def test_the_restart_looks_like_the_encoders_own_reboot_button(self):
        self.link.restart("127.0.0.1", *LOGIN)
        headers = {name.lower(): value for name, value in self.encoder.restarts[0][1].items()}
        self.assertEqual(headers["x-requested-with"], "XMLHttpRequest")
        self.assertEqual(headers["referer"], "http://127.0.0.1/RebootE.html")
        self.assertTrue(headers["authorization"].startswith("Digest "))

    def test_the_password_itself_never_travels_only_the_digest_answer(self):
        other = fx.StandInEncoder(password="pwpw-pwpw-pwpw")
        self.addCleanup(other.close)
        result = encoders.HttpLink(other.port, connect_timeout=2, reply_timeout=2).restart("127.0.0.1", "admin", "pwpw-pwpw-pwpw")
        self.assertEqual(result.state, "accepted")
        for _path, headers in other.requests:
            self.assertNotIn("pwpw-pwpw-pwpw", str(headers))

    def test_a_wrong_login_restarts_nothing_and_says_the_login_was_refused(self):
        result = self.link.restart("127.0.0.1", "admin", "wrong")
        self.assertEqual((result.state, result.status), ("refused_login", 401))
        self.assertEqual(self.encoder.restarts, [])
        self.assertEqual(self.encoder.logins_refused, 1)

    def test_an_encoder_that_goes_quiet_after_the_request_is_no_reply_never_accepted(self):
        self.encoder.mode = "drop"
        result = self.link.restart("127.0.0.1", *LOGIN)
        self.assertEqual(result.state, "no_reply")
        self.assertEqual(len(self.encoder.restarts), 1)                                      # the request did arrive: it may well be restarting

    def test_an_error_answer_is_an_error_with_its_code(self):
        self.encoder.mode = "error"
        result = self.link.restart("127.0.0.1", *LOGIN)
        self.assertEqual((result.state, result.status), ("error", 500))

    def test_an_encoder_that_asks_for_no_login_is_never_sent_a_restart(self):
        self.encoder.mode = "open"
        result = self.link.restart("127.0.0.1", *LOGIN)
        self.assertEqual(result.state, "error")
        self.assertIn("nothing was sent", result.note)
        self.assertEqual(self.encoder.restarts, [])

    def test_nothing_listening_is_unreachable(self):
        result = encoders.HttpLink(closed_port(), connect_timeout=1).restart("127.0.0.1", *LOGIN)
        self.assertEqual((result.state, result.status), ("unreachable", None))

    def test_up_means_the_web_port_answers(self):
        self.assertTrue(self.link.is_up("127.0.0.1"))
        self.assertFalse(encoders.HttpLink(closed_port(), probe_timeout=0.3).is_up("127.0.0.1"))


class SettingsTests(unittest.TestCase):
    def test_nothing_set_is_off_and_not_a_problem(self):
        self.assertEqual(encoders.settings_from_environ({}), (None, []))
        self.assertEqual(encoders.settings_from_environ({"WATCHDOG_ENCODER_USER": "  ", "WATCHDOG_ENCODER_PASSWORD": ""}), (None, []))

    def test_both_set_gives_the_login(self):
        settings, problems = encoders.settings_from_environ({"WATCHDOG_ENCODER_USER": " admin ", "WATCHDOG_ENCODER_PASSWORD": "s3cret word"})
        self.assertEqual((settings.user, settings.password, problems), ("admin", "s3cret word", []))

    def test_one_without_the_other_is_a_problem_and_off(self):
        for env in ({"WATCHDOG_ENCODER_USER": "admin"}, {"WATCHDOG_ENCODER_PASSWORD": "x"}):
            settings, problems = encoders.settings_from_environ(env)
            self.assertIsNone(settings)
            self.assertEqual(len(problems), 1)

    def test_unsafe_values_are_refused_and_the_problem_never_shows_the_value(self):
        for env in ({"WATCHDOG_ENCODER_USER": 'ad"min', "WATCHDOG_ENCODER_PASSWORD": "pw-one"}, {"WATCHDOG_ENCODER_USER": "admin", "WATCHDOG_ENCODER_PASSWORD": "pw\ntwo"},
                    {"WATCHDOG_ENCODER_USER": "a" * 65, "WATCHDOG_ENCODER_PASSWORD": "pw-three"}, {"WATCHDOG_ENCODER_USER": "admin", "WATCHDOG_ENCODER_PASSWORD": "p" * 65}):
            settings, problems = encoders.settings_from_environ(env)
            self.assertIsNone(settings, env)
            self.assertEqual(len(problems), 1)
            for value in env.values():
                self.assertNotIn(value.strip(), problems[0])

    def test_the_password_is_not_in_the_printout(self):
        settings, _ = encoders.settings_from_environ({"WATCHDOG_ENCODER_USER": "admin", "WATCHDOG_ENCODER_PASSWORD": "do-not-print-me"})
        self.assertNotIn("do-not-print-me", repr(settings))
        self.assertNotIn("do-not-print-me", str(settings))


class FixedListTests(unittest.TestCase):
    def test_the_four_encoders_and_their_addresses(self):
        self.assertEqual([(item.key, item.ip) for item in encoders.ENCODERS], [("site_c", "192.168.7.166"), ("usa_roku", "192.168.7.168"), ("caribbean_roku", "192.168.7.167"), ("usa_backup", "192.168.7.169")])
        self.assertEqual(len(set(encoders.KEYS)), 4)

    def test_every_address_is_a_private_studio_address_and_every_text_is_plain(self):
        for item in encoders.ENCODERS:
            self.assertRegex(item.ip, r"^192.168.7.\d{1,3}$")
            for text in (item.name, item.carries, item.warning):
                self.assertTrue(text.isascii() and text == text.strip() and len(text) >= 8, text)
                self.assertNotIn(chr(0x2014), text)
                self.assertNotIn(chr(0xA7), text)
        self.assertIn("Zixi Feed alarm", encoders.ENCODERS[0].warning)                  # the one restart that is expected to raise an alarm says so before it is pressed


class RestarterTests(unittest.TestCase):
    def setUp(self):
        self.clock = {"now": 1000.0}
        self.link = fx.FakeLink()
        self.settings = encoders.Settings("admin", "hunter2-not-real")
        self.restarter = encoders.Restarter(self.link, self.settings, monotonic=lambda: self.clock["now"])

    def test_status_lists_the_four_with_whether_each_answers(self):
        self.link.up["192.168.7.168"] = False
        status = self.restarter.status()
        self.assertEqual([(item["key"], item["online"]) for item in status["encoders"]], [("site_c", True), ("usa_roku", False), ("caribbean_roku", True), ("usa_backup", True)])
        self.assertEqual((status["configured"], status["busy"]), (True, False))
        self.assertTrue(all(item["cooldown_s"] == 0 for item in status["encoders"]))
        self.assertNotIn("hunter2", repr(status))

    def test_several_pages_share_one_reading_under_a_few_seconds_but_fresh_reads_again(self):
        self.restarter.status()
        self.restarter.status()
        self.assertEqual(len(self.link.probes), 4)
        self.clock["now"] += 5
        self.restarter.status()
        self.assertEqual(len(self.link.probes), 8)
        self.restarter.status(fresh=True)
        self.assertEqual(len(self.link.probes), 12)

    def test_a_restart_sends_the_stored_login_to_that_one_encoder(self):
        outcome = self.restarter.restart("usa_backup")
        self.assertEqual(self.link.restarts, [("192.168.7.169", "admin", "hunter2-not-real")])
        self.assertEqual((outcome.state, outcome.encoder, outcome.name), ("done", "usa_backup", "USA backup"))
        self.assertTrue(outcome.as_dict()["ok"])
        self.assertTrue(outcome.reached)

    def test_the_login_is_in_no_result(self):
        for result in (encoders.LinkResult("accepted", 200, "OK"), encoders.LinkResult("no_reply"), encoders.LinkResult("refused_login", 401), encoders.LinkResult("unreachable"),
                       encoders.LinkResult("error", 500, "bad")):
            self.link.result = result
            self.restarter._sent_at.clear()
            outcome = self.restarter.restart("site_c")
            self.assertNotIn("hunter2", repr(outcome))
            self.assertNotIn("hunter2", str(outcome.as_dict()))

    def test_only_the_fixed_list_can_be_reached(self):
        for key in ("192.168.7.50", "", None, 5, "SITE-C", "site_c "):
            with self.assertRaises(ValueError, msg=key):
                self.restarter.restart(key)
        self.assertEqual(self.link.restarts, [])

    def test_without_a_stored_login_nothing_is_sent_and_it_says_so(self):
        off = encoders.Restarter(self.link, None)
        outcome = off.restart("site_c")
        self.assertEqual(outcome.state, "not_set")
        self.assertFalse(outcome.reached)
        self.assertEqual(self.link.restarts, [])
        self.assertFalse(off.status()["configured"])

    def test_each_link_result_becomes_one_plain_state(self):
        expected = {"accepted": "done", "no_reply": "unverified", "refused_login": "refused", "unreachable": "unreachable", "error": "failed"}
        for link_state, state in expected.items():
            self.link.result = encoders.LinkResult(link_state, 500 if link_state == "error" else None, "")
            self.restarter._sent_at.clear()
            self.assertEqual(self.restarter.restart("usa_roku").state, state, link_state)

    def test_the_messages_say_what_happened_and_never_claim_more(self):
        said = {}
        for link_state in ("accepted", "no_reply", "refused_login", "unreachable", "error"):
            self.link.result = encoders.LinkResult(link_state, 500 if link_state == "error" else None, "")
            self.restarter._sent_at.clear()
            said[link_state] = self.restarter.restart("site_c").message
        self.assertIn("accepted the restart", said["accepted"])
        self.assertIn("may already be restarting", said["no_reply"])
        self.assertNotIn("accepted", said["no_reply"])
        self.assertIn("refused the login", said["refused_login"])
        self.assertIn("nothing was restarted", said["refused_login"])
        self.assertIn("could not reach", said["unreachable"])
        self.assertIn("code 500", said["error"])

    def test_after_a_restart_went_out_that_encoder_waits_out_its_cooldown_and_the_others_do_not(self):
        self.assertEqual(self.restarter.restart("site_c").state, "done")
        again = self.restarter.restart("site_c")
        self.assertEqual(again.state, "busy")
        self.assertFalse(again.reached)
        self.assertIn("180 seconds", again.message)
        self.assertEqual(len(self.link.restarts), 1)                                          # the second press sent nothing
        self.assertEqual(self.restarter.restart("usa_roku").state, "done")                    # another encoder is not held back
        self.clock["now"] += 100
        self.assertEqual(self.restarter.status()["encoders"][0]["cooldown_s"], 80)
        self.clock["now"] += 80.5
        self.assertEqual(self.restarter.restart("site_c").state, "done")                     # the cooldown ended

    def test_an_unverified_restart_also_starts_the_cooldown_but_a_failure_that_sent_nothing_does_not(self):
        self.link.result = encoders.LinkResult("no_reply")
        self.assertEqual(self.restarter.restart("site_c").state, "unverified")
        self.assertEqual(self.restarter.restart("site_c").state, "busy")
        for link_state in ("refused_login", "unreachable", "error"):
            self.link.result = encoders.LinkResult(link_state, 500 if link_state == "error" else None)
            self.restarter._sent_at.clear()
            self.restarter.restart("usa_backup")
            self.assertEqual(self.restarter.status()["encoders"][3]["cooldown_s"], 0, link_state)

    def test_two_presses_at_once_send_only_one(self):
        self.link.hold = threading.Event()
        first = []
        thread = threading.Thread(target=lambda: first.append(self.restarter.restart("site_c")))
        thread.start()
        self.assertTrue(self.link.entered.wait(5))
        self.assertTrue(self.restarter.status()["busy"])
        second = self.restarter.restart("usa_roku")                                           # a different encoder, while one restart is being sent
        self.assertEqual(second.state, "busy")
        self.assertIn("Another encoder restart", second.message)
        self.link.hold.set()
        thread.join(5)
        self.assertEqual(first[0].state, "done")
        self.assertEqual(len(self.link.restarts), 1)

    def test_a_restart_makes_the_next_status_read_the_encoders_again(self):
        self.restarter.status()
        before = len(self.link.probes)
        self.restarter.restart("site_c")
        self.restarter.status()
        self.assertEqual(len(self.link.probes), before + 4)


class LogTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        encoders.init_table(self.conn)

    def test_a_row_keeps_who_what_and_how_and_comes_back_newest_first(self):
        encoders.insert_log(self.conn, "2026-11-16T10:00:00+00:00", "owner", "site_c", "done", "standby-site", {"http_status": 200})
        encoders.insert_log(self.conn, "2026-11-16T10:05:00+00:00", "owner", "usa_backup", "unreachable", "core-site", {})
        rows = encoders.recent(self.conn, 10)
        self.assertEqual([row["encoder"] for row in rows], ["usa_backup", "site_c"])
        self.assertEqual(rows[1]["detail"], {"http_status": 200})

    def test_only_restarts_that_really_went_out_count_as_the_last_one(self):
        encoders.insert_log(self.conn, "2026-11-16T10:00:00+00:00", "owner", "site_c", "done", "core-site", {})
        encoders.insert_log(self.conn, "2026-11-16T10:10:00+00:00", "owner", "site_c", "refused", "core-site", {})
        encoders.insert_log(self.conn, "2026-11-16T10:20:00+00:00", "owner2", "usa_roku", "unverified", "core-site", {})
        last = encoders.last_by_encoder(self.conn)
        self.assertEqual(last["site_c"], {"at": "2026-11-16T10:00:00+00:00", "operator": "owner", "result": "done"})
        self.assertEqual(last["usa_roku"]["result"], "unverified")
        self.assertNotIn("usa_backup", last)

    def test_text_is_cleaned_and_the_log_is_pruned(self):
        encoders.insert_log(self.conn, "t", "bad\nname\x00", "site_c", "done", "x", {})
        self.assertEqual(encoders.recent(self.conn, 1)[0]["operator"], "badname")
        for number in range(20):
            encoders.insert_log(self.conn, str(number), "o", "site_c", "done", "x", {})
        self.assertEqual(encoders.prune(self.conn, keep=5), 16)
        self.assertEqual(len(encoders.recent(self.conn, 100)), 5)


if __name__ == "__main__":
    unittest.main(verbosity=1)
