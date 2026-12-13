# File:         test_encoder_feed_wiring.py
# Purpose:      Tests of how core-listener/app/main.py USES the encoder feed (the unpublished design notes): the Encoders block is in the live frame and the status answer, it is
#               absent on a node that is not on the studio network or has no encoder login, the background loop keeps going whatever a reading does, and nothing secret is in a frame.
# Inputs:       None (a throwaway database, a fake link serving the masked real replies, made-up requests). Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/main.py (loaded the way ops/test_control_wiring.py loads it), encoder_feed.py; ops/test_control_wiring.py (helpers), ops/encoder_fixtures.py.
"""Run: python ops/test_encoder_feed_wiring.py"""
import asyncio
import importlib
import inspect
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import encoder_fixtures as fx  # noqa: E402
import test_control_wiring as tcw  # noqa: E402

listener = tcw.listener
feed = importlib.import_module("app.encoder_feed")
encoders = fx.encoders
run = tcw.run
LOGIN_WORD = "a-login-that-must-never-leave-core"


class FixtureLink:
    def fetch(self, ip, user, password):
        key = next(item.key for item in encoders.ENCODERS if item.ip == ip)
        return feed.FetchResult("ok", fx.status_xml(key))


class Stub:
    """A feed that only counts how often it was read, and can be made to fail."""

    def __init__(self, fail_first=False):
        self.polls, self.fail_first = 0, fail_first

    def poll_once(self):
        self.polls += 1
        if self.fail_first and self.polls == 1:
            raise RuntimeError("the link fell over")


class EncoderWiring(tcw.Wiring):
    def setUp(self):
        super().setUp()
        self.saved_feed, self.saved_standby = listener.ENCODER_FEED, listener.IS_STANDBY
        listener.IS_STANDBY = False

    def tearDown(self):
        listener.ENCODER_FEED, listener.IS_STANDBY = self.saved_feed, self.saved_standby
        super().tearDown()

    def configured(self):
        listener.ENCODER_FEED = feed.Feed(encoders.ENCODERS, encoders.Settings("admin", LOGIN_WORD), FixtureLink())
        listener.ENCODER_FEED.poll_once()

    def frame(self):
        listener.STREAM_PUSH_SECONDS = 0

        async def scenario():
            stream = (await listener.stream(tcw.FakeRequest({}), token=listener.VIEW_TOKEN)).body_iterator
            first = await stream.__anext__()
            await stream.aclose()
            return first
        try:
            raw = run(scenario())
        finally:
            listener.STREAM_PUSH_SECONDS = 5
        self.assertTrue(raw.startswith("data: "))
        return raw, json.loads(raw[len("data: "):])


class FrameTests(EncoderWiring):
    def test_a_node_with_no_encoder_login_sends_only_the_zowiebox_row_and_no_encoder_cards(self):
        listener.ENCODER_FEED = None
        _, frame = self.frame()
        self.assertIn("encoders", frame)
        self.assertEqual([e["key"] for e in frame["encoders"]["encoders"]], ["zowie"])           # the row is always on the card; the four real encoders are not invented

    def test_the_standby_never_sends_the_encoder_feeds_cards_even_if_a_feed_were_somehow_set(self):
        self.configured()
        listener.IS_STANDBY = True
        shown = listener._encoders_public()
        self.assertEqual([e["key"] for e in shown["encoders"]], ["zowie"])                       # only the waiting row, never the four encoders the feed would have read
        _, frame = self.frame()
        self.assertEqual([e["key"] for e in frame["encoders"]["encoders"]], ["zowie"])

    def test_a_configured_node_sends_the_four_encoders_in_the_live_frame(self):
        self.configured()
        _, frame = self.frame()
        block = frame["encoders"]
        self.assertTrue(block["configured"])
        # the four real encoders, then the ZowieBox's information-only row (always there, NO LOGIN when it has no login; the unpublished design notes)
        self.assertEqual([e["title"] for e in block["encoders"]], ["Site C encoder", "USA Roku encoder", "Caribbean Roku encoder", "Backup encoder", "ZowieBox SDI"])
        self.assertEqual(block["summary"], "4 of 4 online, 5 of 8 pushes connected")             # the row never counts in it
        self.assertIn("site_c_feed", frame)                                                 # beside the Site C block, which is untouched

    def test_nothing_secret_nothing_unsafe_and_no_encoder_address_is_in_a_frame(self):
        self.configured()
        raw, frame = self.frame()
        encoded = json.dumps(frame["encoders"])
        for needle in (LOGIN_WORD, "KEY-MASKED", "rtmp://", "srt://", "192.168.7.16", "?_=", "get_sys", "<script"):
            self.assertNotIn(needle, encoded, needle)

    def test_two_frames_do_not_ask_the_encoders_anything(self):
        calls = []

        class Counting(FixtureLink):
            def fetch(self, ip, user, password):
                calls.append(ip)
                return super().fetch(ip, user, password)
        listener.ENCODER_FEED = feed.Feed(encoders.ENCODERS, encoders.Settings("admin", LOGIN_WORD), Counting())
        listener.ENCODER_FEED.poll_once()
        asked = len(calls)
        self.frame()
        self.frame()
        self.assertEqual(len(calls), asked)                                                  # the pages are pushed what was read; they never reach the encoders


class SourceWiringTests(unittest.TestCase):
    SOURCE = Path(listener.__file__).read_text(encoding="utf-8")

    def test_both_the_live_frame_and_the_status_answer_carry_the_block(self):
        self.assertGreaterEqual(self.SOURCE.count('"encoders": _encoders_public()'), 2)

    def test_the_feed_exists_only_on_a_node_with_the_login_that_is_not_the_standby(self):
        self.assertRegex(self.SOURCE, r"ENCODER_FEED = encoder_feed\.Feed\(encoders\.ENCODERS, ENCODER_SETTINGS, encoder_feed\.HttpStatusLink\(\)\) if ENCODER_SETTINGS and not IS_STANDBY else None")
        self.assertIsNone(listener.ENCODER_FEED)                                             # this machine has no encoder login

    def test_the_background_loop_is_started_only_when_there_is_a_feed(self):
        source = inspect.getsource(listener.on_startup)
        self.assertRegex(source, r"if ENCODER_FEED is not None:\s+asyncio\.create_task\(encoder_feed_loop\(\)\)")


class LoopTests(unittest.TestCase):
    def test_the_loop_reads_again_and_again_and_a_failing_read_never_stops_it(self):
        stub = Stub(fail_first=True)
        run(listener.encoder_feed_loop(feed=stub, pause=0, rounds=3))
        self.assertEqual(stub.polls, 3)

    def test_the_loop_waits_between_reads(self):
        slept = []

        async def record(seconds):
            slept.append(seconds)
        run(listener.encoder_feed_loop(feed=Stub(), pause=5.0, rounds=2, sleep=record))
        self.assertEqual(len(slept), 2)
        self.assertTrue(all(4.5 < seconds <= 5.0 for seconds in slept), slept)          # the rest of the five seconds: a slow reading shortens the wait, it never doubles the cycle


if __name__ == "__main__":
    unittest.main(verbosity=2)
