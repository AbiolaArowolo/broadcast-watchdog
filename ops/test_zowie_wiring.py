# File:         test_zowie_wiring.py
# Purpose:      Tests of how core-listener/app/main.py USES the ZowieBox reader (the unpublished design notes): the ZowieBox is one more row of the Encoders card in the live frame, it never counts in the
#               card's "n of 4 online" summary or its colour (information only), it is ALWAYS there (NO LOGIN where there is no ZowieBox login, WAITING on a standby Core has not handed one), the standby shows the row Core hands it even when the studio PCs'
#               reports win the card, Core's internal-key door carries it, and nothing secret or address-like is in a frame.
# Inputs:       None (a throwaway database, a fake link serving the masked real replies, made-up requests). Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/main.py (loaded the way ops/test_control_wiring.py loads it), zowie_feed.py; ops/test_encoder_feed_wiring.py (scaffold), ops/zowie_status_fixtures.
"""Run: python ops/test_zowie_wiring.py"""
import copy
import inspect
import json
import sys
import unittest
from pathlib import Path

OPS = Path(__file__).resolve().parent
sys.path.insert(0, str(OPS))
sys.path.insert(0, str(OPS.parent / "core-listener"))
import test_control_wiring as tcw  # noqa: E402
import test_encoder_feed_wiring as tew  # noqa: E402
from app import zowie_feed as z  # noqa: E402

listener, run = tcw.listener, tcw.run
FIXTURE = json.loads((OPS / "zowie_status_fixtures" / "replies.json").read_text(encoding="utf-8"))
LOGIN_WORD = "a-zowie-login-that-must-never-leave-core"
SESSION = "99999999-8888-7777-6666-555555555555"


class FixtureLink:
    """Serves the masked real replies the way ZowieLink would, with a session."""

    def login(self, ip, user, password):
        return z.Reply("ok", session=SESSION)

    def read(self, ip, session, read):
        reply = FIXTURE.get(read.name)
        return z.Reply("ok", data=z._strip_secrets(read, z._unwrap(copy.deepcopy(reply)))) if reply else z.Reply("error", note="not in the fixtures")


class Snap:
    """A stand-in for the PC reports or the relay: it only hands over a block."""

    def __init__(self, block):
        self.block = block

    def snapshot(self):
        return copy.deepcopy(self.block)


class ZowieWiring(tew.EncoderWiring):
    def setUp(self):
        super().setUp()
        self.zowie_saved = (listener.ZOWIE_FEED, listener.ENCODER_REPORTS, listener.ENCODER_RELAY)

    def tearDown(self):
        listener.ZOWIE_FEED, listener.ENCODER_REPORTS, listener.ENCODER_RELAY = self.zowie_saved
        super().tearDown()

    def zowie(self):
        listener.ZOWIE_FEED = z.Feed(z.Settings("watchdog", LOGIN_WORD), FixtureLink(), ip="127.0.0.1")
        listener.ZOWIE_FEED.poll_once()
        return listener.ZOWIE_FEED


class FrameTests(ZowieWiring):
    def test_with_no_zowie_login_the_row_is_still_there_and_says_no_login(self):
        self.configured()
        before = self.frame()[1]["encoders"]
        listener.ZOWIE_FEED = None
        _, frame = self.frame()
        block = frame["encoders"]
        self.assertEqual([e["key"] for e in block["encoders"]], [item.key for item in tew.encoders.ENCODERS] + ["zowie"])      # always visible (his rule, 2026-12-10)
        row = block["encoders"][-1]
        self.assertEqual((row["title"], row["state"], row["word"], row["level"], row["problems"], row["informational"]), ("ZowieBox SDI", "no_login", "NO LOGIN", "nodata", [], True))
        self.assertIn("No login", row["headline"])
        self.assertEqual((block["summary"], block["level"]), (before["summary"], before["level"]))        # and the four real encoders' words and colour did not move

    def test_the_zowiebox_is_a_fifth_row_after_the_four_encoders(self):
        self.configured()
        self.zowie()
        _, frame = self.frame()
        keys = [e["key"] for e in frame["encoders"]["encoders"]]
        self.assertEqual(keys, [item.key for item in tew.encoders.ENCODERS] + ["zowie"])
        row = frame["encoders"]["encoders"][-1]
        self.assertEqual((row["title"], row["state"], row["word"], row["informational"]), ("ZowieBox SDI", "online", "DECODING", True))
        self.assertTrue(len(row["services"]) >= 12)

    def test_the_row_never_counts_in_the_summary_and_never_changes_the_cards_level(self):
        self.configured()
        without = self.frame()[1]["encoders"]
        self.zowie()
        with_row = self.frame()[1]["encoders"]
        self.assertEqual((with_row["summary"], with_row["level"]), (without["summary"], without["level"]))
        self.assertEqual(with_row["summary"], "4 of 4 online, 5 of 8 pushes connected")

    def test_a_zowiebox_that_does_not_answer_never_alarms_the_card(self):
        self.configured()
        before = self.frame()[1]["encoders"]
        feed = self.zowie()
        feed._fails = 5                                                    # as if it had not answered for a long while
        block = self.frame()[1]["encoders"]
        row = block["encoders"][-1]
        self.assertEqual((row["state"], row["level"], row["problems"]), ("no_answer", "nodata", []))
        self.assertEqual((block["level"], block["summary"]), (before["level"], before["summary"]))      # the card's own colour and words did not move

    def test_with_no_encoder_login_the_zowiebox_still_shows_alone(self):
        listener.ENCODER_FEED = None
        self.zowie()
        block = self.frame()[1]["encoders"]
        self.assertEqual([e["key"] for e in block["encoders"]], ["zowie"])
        self.assertEqual(block["level"], "nodata")

    def test_with_no_login_for_anything_the_card_is_the_no_login_row_alone(self):
        listener.ENCODER_FEED = None
        listener.ZOWIE_FEED = None
        block = self.frame()[1]["encoders"]
        self.assertEqual([(e["key"], e["state"]) for e in block["encoders"]], [("zowie", "no_login")])
        self.assertEqual((block["level"], block["summary"]), ("nodata", "Information only"))

    def test_nothing_secret_and_no_device_address_is_in_a_frame(self):
        self.configured()
        self.zowie()
        raw, frame = self.frame()
        encoded = json.dumps(frame["encoders"]["encoders"][-1])
        for needle in (LOGIN_WORD, SESSION, "192.168.7.165", "uuid", "passphrase", "streamid", "license", "chipid", "psk", "<script", "?_="):
            self.assertNotIn(needle, encoded, needle)
        self.assertNotIn(LOGIN_WORD, raw)

    def test_two_frames_do_not_ask_the_zowiebox_anything(self):
        calls = []

        class Counting(FixtureLink):
            def read(self, ip, session, read):
                calls.append(read.name)
                return super().read(ip, session, read)
        listener.ZOWIE_FEED = z.Feed(z.Settings("watchdog", LOGIN_WORD), Counting(), ip="127.0.0.1")
        listener.ZOWIE_FEED.poll_once()
        asked = len(calls)
        self.frame()
        self.frame()
        self.assertEqual(len(calls), asked)


class StandbyTests(ZowieWiring):
    def block(self, with_row):
        self.configured()
        self.zowie()
        listener.IS_STANDBY = False
        core = listener._encoders_public()
        if not with_row:
            core = {**core, "encoders": [c for c in core["encoders"] if c["key"] != "zowie"]}
        return core

    def test_the_standby_takes_the_row_from_cores_block_even_when_the_pc_reports_win(self):
        core = self.block(with_row=True)
        reports = self.block(with_row=False)                               # what the studio PCs read: four cards, none unknown
        listener.ZOWIE_FEED = listener.ENCODER_FEED = None
        listener.IS_STANDBY = True
        listener.ENCODER_REPORTS, listener.ENCODER_RELAY = Snap(reports), Snap(core)
        shown = listener._encoders_public()
        self.assertEqual([c["key"] for c in shown["encoders"]][-1], "zowie")
        self.assertEqual(shown["summary"], reports["summary"])             # the PCs' own summary is kept; the row is only added

    def test_the_standby_shows_the_core_block_with_the_row_when_the_pcs_say_nothing(self):
        core = self.block(with_row=True)
        listener.ZOWIE_FEED = listener.ENCODER_FEED = None
        listener.IS_STANDBY = True
        listener.ENCODER_REPORTS = Snap({**core, "encoders": [{**c, "state": "unknown"} for c in core["encoders"] if c["key"] != "zowie"]})
        listener.ENCODER_RELAY = Snap(core)
        shown = listener._encoders_public()
        self.assertEqual([c["key"] for c in shown["encoders"]][-1], "zowie")
        self.assertEqual(len([c for c in shown["encoders"] if c["key"] == "zowie"]), 1)

    def test_an_older_core_with_no_row_gives_the_standby_a_waiting_row_and_nothing_else_changes(self):
        core = self.block(with_row=False)
        listener.ZOWIE_FEED = listener.ENCODER_FEED = None
        listener.IS_STANDBY = True
        listener.ENCODER_REPORTS, listener.ENCODER_RELAY = Snap(core), Snap(core)
        shown = listener._encoders_public()
        self.assertEqual([c["key"] for c in shown["encoders"]], [item.key for item in tew.encoders.ENCODERS] + ["zowie"])
        self.assertEqual((shown["encoders"][-1]["state"], shown["encoders"][-1]["word"], shown["encoders"][-1]["informational"]), ("waiting", "WAITING", True))
        self.assertEqual((shown["summary"], shown["level"]), (core["summary"], core["level"]))

    def test_cores_no_login_row_reaches_the_standby_as_it_is(self):
        self.configured()
        listener.ZOWIE_FEED = None                                          # Core has no ZowieBox login
        listener.IS_STANDBY = False
        core = listener._encoders_public()
        listener.ENCODER_FEED = None
        listener.IS_STANDBY = True
        listener.ENCODER_REPORTS, listener.ENCODER_RELAY = Snap(None), Snap(core)
        row = listener._encoders_public()["encoders"][-1]
        self.assertEqual((row["key"], row["state"], row["word"]), ("zowie", "no_login", "NO LOGIN"))

    def test_a_standby_with_nothing_at_all_still_shows_the_row_as_waiting(self):
        listener.ZOWIE_FEED = listener.ENCODER_FEED = None
        listener.IS_STANDBY = True
        listener.ENCODER_REPORTS, listener.ENCODER_RELAY = Snap(None), Snap(None)
        block = listener._encoders_public()
        self.assertEqual([(c["key"], c["state"]) for c in block["encoders"]], [("zowie", "waiting")])


class DoorTests(ZowieWiring):
    def get(self, headers):
        return run(listener.encoder_live(tcw.FakeRequest(headers)))

    def test_the_internal_key_gets_the_block_with_the_row(self):
        self.configured()
        self.zowie()
        reply = self.get({"x-watchdog-control": tcw.KEY})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual([c["key"] for c in reply.content["encoders"]["encoders"]][-1], "zowie")
        self.assertEqual(reply.content["encoders"]["summary"], "4 of 4 online, 5 of 8 pushes connected")

    def test_nobody_else_gets_anything(self):
        self.configured()
        self.zowie()
        for headers in ({}, {"x-watchdog-control": "wrong-key-0123456789"}, {"x-watchdog-token": "a-sender-key"}):
            self.assertEqual(self.get(headers).status_code, 401, headers)

    def test_core_always_has_a_door_because_the_row_is_always_there(self):
        listener.ENCODER_FEED = None
        listener.ZOWIE_FEED = None
        reply = self.get({"x-watchdog-control": tcw.KEY})
        self.assertEqual((reply.status_code, [(c["key"], c["state"]) for c in reply.content["encoders"]["encoders"]]), (200, [("zowie", "no_login")]))
        self.zowie()
        reply = self.get({"x-watchdog-control": tcw.KEY})
        self.assertEqual((reply.status_code, [(c["key"], c["state"]) for c in reply.content["encoders"]["encoders"]]), (200, [("zowie", "online")]))

    def test_the_standby_has_no_zowie_door_content_of_its_own(self):
        self.configured()
        self.zowie()
        listener.IS_STANDBY = True
        self.assertEqual(self.get({"x-watchdog-control": tcw.KEY}).status_code, 404)

    def test_the_block_it_hands_over_holds_nothing_secret(self):
        self.configured()
        self.zowie()
        text = json.dumps(self.get({"x-watchdog-control": tcw.KEY}).content)
        for needle in (LOGIN_WORD, SESSION, "192.168.7.165", "passphrase", "license"):
            self.assertNotIn(needle, text, needle)


class StartupTests(unittest.TestCase):
    def test_core_starts_the_zowie_loop_only_when_there_is_a_feed_and_with_its_own_pause(self):
        source = inspect.getsource(listener.on_startup)
        self.assertIn("if ZOWIE_FEED is not None:", source)
        self.assertIn("encoder_feed_loop(feed=ZOWIE_FEED, pause=zowie_feed.POLL_SECONDS)", source)

    def test_the_feed_exists_only_on_core_and_only_with_a_login(self):
        source = inspect.getsource(sys.modules[listener.__name__])
        self.assertIn("ZOWIE_FEED = zowie_feed.Feed(ZOWIE_SETTINGS, zowie_feed.ZowieLink()) if ZOWIE_SETTINGS and not IS_STANDBY else None", source)

    def test_a_wrong_login_setting_is_logged_by_name_and_never_by_value(self):
        for env in ({"WATCHDOG_ZOWIE_USER": "SecretUserValue"}, {"WATCHDOG_ZOWIE_USER": "SecretUserValue", "WATCHDOG_ZOWIE_PASSWORD": "has a space"}):
            settings, problems = z.settings_from_environ(env)
            self.assertIsNone(settings)
            self.assertTrue(problems and all("SecretUserValue" not in text and "has a space" not in text for text in problems))
            self.assertIn("WATCHDOG_ZOWIE", problems[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
