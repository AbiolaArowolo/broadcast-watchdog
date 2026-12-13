# File:         test_encoder_feed_relay.py
# Purpose:      Tests of the Encoders card on the STANDBY (the backup VPS dashboard, asked for 2026-11-17: "the backup should also be included"; the unpublished design notes part 7):
#               Core hands the card's data over a small read-only door that needs the internal key, the standby asks for it every few seconds and shows it marked as coming through Core,
#               and when Core cannot be reached it says so and marks every number as old instead of showing stale numbers as live or the encoders as down.
# Inputs:       The masked real replies through the real feed (on Core's side), a fake peer (on the standby's side), made-up requests. Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/main.py (loaded the way ops/test_control_wiring.py loads it), encoder_feed.py; ops/test_control_wiring.py, ops/test_encoder_feed_wiring.py,
#               ops/test_encoder_dashboard.py (helpers), ops/encoder_fixtures.py.
"""Run: python ops/test_encoder_feed_relay.py"""
import importlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import encoder_fixtures as fx  # noqa: E402
import test_control_wiring as tcw  # noqa: E402
import test_encoder_dashboard as ted  # noqa: E402
import test_encoder_feed_wiring as tew  # noqa: E402

listener = tcw.listener
feed = importlib.import_module("app.encoder_feed")
encoders = fx.encoders
run = tcw.run
UNREACHABLE = "Core is not reachable from this node, so the encoders cannot be read from here"


def core_block():
    """What Core's own feed says (the real feed over the masked real replies)."""
    return ted.snapshot()


class FakePeer:
    """The standby's way of asking Core: the same (status, data) answer as the real peer call, scripted by the test."""

    def __init__(self, *steps):
        self.steps, self.calls = list(steps), 0

    def __call__(self):
        self.calls += 1
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        return step


def good(block=None):
    return 200, {"encoders": core_block() if block is None else block}


DOWN = (None, {})


class Clock:
    def __init__(self):
        self.now = 500.0

    def __call__(self):
        return self.now


def relay(*steps):
    clock = Clock()
    return feed.Relay(FakePeer(*steps), monotonic=clock), clock


# ---- 1. The relay's own rules -------------------------------------------------------------------------------------------------------------------------
class RelayRuleTests(unittest.TestCase):
    def test_before_anything_was_asked_there_is_no_card(self):
        r, _ = relay(good())
        self.assertIsNone(r.snapshot())

    def test_what_core_says_is_shown_as_it_is_with_a_note_that_it_came_through_core(self):
        r, _ = relay(good())
        r.poll_once()
        snap = r.snapshot()
        self.assertEqual(snap["summary"], "4 of 4 online, 5 of 8 pushes connected (via Core)")
        self.assertEqual(snap["via"], "core")
        self.assertEqual([e["title"] for e in snap["encoders"]], ["Site C encoder", "USA Roku encoder", "Caribbean Roku encoder", "Backup encoder"])
        self.assertEqual({e["state"] for e in snap["encoders"]}, {"online"})
        self.assertEqual((snap["level"], snap["encoders"][0]["streams"][0]["label"]), ("warning", "Input 1 main"))

    def test_core_without_a_feed_means_there_is_nothing_to_show_not_an_error(self):
        r, clock = relay((404, {"error": "not found"}))
        r.poll_once()
        clock.now += 5
        r.poll_once()                                                                        # twice: two failed asks would put up the "Core is not reachable" card, and this is not a failure
        self.assertIsNone(r.snapshot())

    def test_core_answering_with_a_null_block_is_nothing_to_show_too(self):
        r, _ = relay((200, {"encoders": None}))
        r.poll_once()
        self.assertIsNone(r.snapshot())

    def test_a_missed_poll_or_two_still_shows_the_numbers_as_live_and_a_longer_silence_marks_every_encoder_unknown_and_old(self):
        r, clock = relay(good(), DOWN)
        r.poll_once()
        clock.now += 5
        r.poll_once()
        self.assertEqual(r.snapshot()["encoders"][0]["state"], "online")                     # 5 seconds: one poll missed, still live
        clock.now += 20
        r.poll_once()
        snap = r.snapshot()                                                                  # 25 seconds since the last good answer
        self.assertEqual(snap["summary"], UNREACHABLE)
        self.assertEqual((snap["level"], snap["via"]), ("nodata", "core"))
        for e in snap["encoders"]:
            self.assertEqual((e["state"], e["word"], e["level"], e["stale"], e["headline"]), ("unknown", "UNKNOWN", "nodata", True, "Core not reachable"))
            self.assertGreaterEqual(e["age_s"], 25)
        self.assertEqual(snap["encoders"][0]["streams"][0]["label"], "Input 1 main")         # the last numbers are still there, marked old

    def test_when_core_comes_back_the_card_is_live_again(self):
        r, clock = relay(good(), DOWN, good())
        r.poll_once()
        clock.now += 30
        r.poll_once()
        self.assertEqual(r.snapshot()["encoders"][0]["state"], "unknown")
        clock.now += 5
        r.poll_once()
        self.assertEqual(r.snapshot()["encoders"][0]["state"], "online")

    def test_never_reaching_core_shows_a_card_that_says_so_after_two_tries_and_not_before(self):
        r, clock = relay(DOWN)
        r.poll_once()
        self.assertIsNone(r.snapshot())
        clock.now += 5
        r.poll_once()
        snap = r.snapshot()
        self.assertEqual(snap["summary"], UNREACHABLE)
        self.assertEqual([e["title"] for e in snap["encoders"]], ["Site C encoder", "USA Roku encoder", "Caribbean Roku encoder", "Backup encoder"])
        for e in snap["encoders"]:
            self.assertEqual((e["state"], e["streams"], e["age_s"], e["stale"]), ("unknown", [], None, False))          # nothing was ever read, so there are no old numbers to mark

    def test_an_answer_that_is_not_a_card_block_counts_as_a_failed_poll_never_an_error(self):
        for bad in ((200, "text"), (200, {}), (200, {"encoders": "x"}), (200, {"encoders": {"encoders": "x"}}), (200, {"encoders": {"encoders": [1, 2]}}), (500, {}), (401, {"error": "x"})):
            with self.subTest(bad):
                r, clock = relay(bad)
                r.poll_once()
                clock.now += 5
                r.poll_once()
                snap = r.snapshot()
                self.assertEqual(snap["summary"], UNREACHABLE)

    def test_a_peer_call_that_raises_is_a_failed_poll_and_the_loop_can_go_on(self):
        def boom():
            raise RuntimeError("the tunnel fell over")
        r = feed.Relay(boom, monotonic=Clock())
        r.poll_once()
        r.poll_once()
        self.assertEqual(r.snapshot()["summary"], UNREACHABLE)

    def test_asking_does_not_change_what_was_stored_and_the_snapshot_is_strict_json(self):
        r, _ = relay(good())
        r.poll_once()
        first = r.snapshot()
        first["encoders"][0]["title"] = "changed by a caller"
        self.assertEqual(r.snapshot()["encoders"][0]["title"], "Site C encoder")
        json.dumps(r.snapshot(), allow_nan=False)


# ---- 2. Core's door and the standby's wiring ---------------------------------------------------------------------------------------------------------
class DoorTests(tew.EncoderWiring):
    def get(self, headers):
        return run(listener.encoder_live(tcw.FakeRequest(headers)))

    def test_a_caller_with_the_internal_key_gets_the_cards_block(self):
        self.configured()
        reply = self.get({"x-watchdog-control": tcw.KEY})
        self.assertEqual(reply.status_code, 200)
        body = reply.content
        self.assertEqual(body["encoders"]["summary"], "4 of 4 online, 5 of 8 pushes connected")           # the ZowieBox row never counts in it
        self.assertEqual(len(body["encoders"]["encoders"]), 5)
        self.assertEqual(body["encoders"]["encoders"][-1]["key"], "zowie")                                # its row is the fifth, and says NO LOGIN until a login is set
        self.assertEqual(body["encoders"]["encoders"][-1]["state"], "no_login")

    def test_nobody_else_gets_anything_with_the_same_answer_whether_or_not_there_is_a_feed(self):
        for configured in (True, False):
            if configured:
                self.configured()
            else:
                listener.ENCODER_FEED = None
            for headers in ({}, {"x-watchdog-control": "wrong-key-0123456789"}, {"x-watchdog-token": "a-sender-key"}):
                reply = self.get(headers)
                self.assertEqual(reply.status_code, 401, (configured, headers))

    def test_a_core_without_an_encoder_login_still_hands_over_the_zowiebox_row_alone(self):
        listener.ENCODER_FEED = None
        reply = self.get({"x-watchdog-control": tcw.KEY})
        self.assertEqual(reply.status_code, 200)
        rows = reply.content["encoders"]["encoders"]
        self.assertEqual([(row["key"], row["state"]) for row in rows], [("zowie", "no_login")])
        self.assertEqual(reply.content["encoders"]["summary"], "Information only")

    def test_a_standby_answers_not_found_to_the_key_holder_whatever_it_holds(self):
        self.configured()
        listener.IS_STANDBY = True
        self.assertEqual(self.get({"x-watchdog-control": tcw.KEY}).status_code, 404)

    def test_there_is_no_door_where_the_control_phase_is_off(self):
        self.configured()
        listener.CONTROL_KEY = ""
        self.assertEqual(self.get({"x-watchdog-control": tcw.KEY}).status_code, 404)

    def test_the_block_it_hands_over_holds_nothing_secret(self):
        self.configured()
        text = json.dumps(self.get({"x-watchdog-control": tcw.KEY}).content)
        for needle in (tew.LOGIN_WORD, "KEY-MASKED", "rtmp://", "srt://", "192.168.7.16", "?_="):
            self.assertNotIn(needle, text, needle)


class StandbyWiringTests(tew.EncoderWiring):
    def setUp(self):
        super().setUp()
        self.saved_relay = listener.ENCODER_RELAY

    def tearDown(self):
        listener.ENCODER_RELAY = self.saved_relay
        super().tearDown()

    def test_the_standby_draws_the_card_from_the_relay_and_never_from_a_feed_of_its_own(self):
        listener.IS_STANDBY = True
        listener.ENCODER_FEED = None
        r, _ = relay(good())
        r.poll_once()
        listener.ENCODER_RELAY = r
        _, frame = self.frame()
        self.assertEqual(frame["encoders"]["summary"], "4 of 4 online, 5 of 8 pushes connected (via Core)")
        self.assertEqual(frame["encoders"]["via"], "core")

    def test_a_standby_with_no_relay_answer_yet_sends_the_waiting_zowiebox_row_and_no_encoder_card(self):
        listener.IS_STANDBY = True
        listener.ENCODER_RELAY = relay(good())[0]
        block = listener._encoders_public()
        self.assertEqual([(row["key"], row["state"]) for row in block["encoders"]], [("zowie", "waiting")])
        self.assertEqual(block["summary"], "Information only")

    def test_core_never_uses_a_relay_even_if_one_were_set(self):
        self.configured()
        r, _ = relay(good())
        r.poll_once()
        listener.ENCODER_RELAY = r
        self.assertNotIn("via", listener._encoders_public())

    def test_the_relay_exists_only_on_a_standby_that_has_the_internal_key_and_a_peer_to_ask(self):
        source = Path(listener.__file__).read_text(encoding="utf-8")
        self.assertRegex(source, r"ENCODER_RELAY = encoder_feed\.Relay\(_peer_encoders\) if IS_STANDBY and CONTROL_KEY else None")
        self.assertIsNone(listener.ENCODER_RELAY)                                            # this machine is not a standby

    def test_the_standby_starts_the_same_background_loop_for_the_relay(self):
        import inspect
        self.assertRegex(inspect.getsource(listener.on_startup), r"if ENCODER_RELAY is not None:\s+asyncio\.create_task\(encoder_feed_loop\(feed=ENCODER_RELAY\)\)")

    def test_the_standbys_question_to_core_is_one_read_only_get_with_a_short_wait(self):
        calls = []
        saved = listener._peer_request
        listener._peer_request = lambda method, path, payload=None, timeout=10: calls.append((method, path, payload, timeout)) or (200, {"encoders": None})
        try:
            listener._peer_encoders()
        finally:
            listener._peer_request = saved
        self.assertEqual(calls, [("GET", "/control/encoders/live", None, 5)])


# ---- 3. What the dashboard does with it ---------------------------------------------------------------------------------------------------------------
class DrawingTests(unittest.TestCase):
    def test_a_card_that_came_through_core_is_drawn_like_any_other_with_the_note_in_its_line(self):
        r, _ = relay(good())
        r.poll_once()
        out = ted.eval_card([ted.draw(json.loads(json.dumps(r.snapshot()))), "document.getElementById('enc-headline').textContent", "document.getElementById('enc-body').children.length"])
        self.assertEqual(out[1], "4 of 4 online, 5 of 8 pushes connected (via Core)")
        self.assertEqual(out[2], 4)

    def test_when_core_is_not_reachable_every_row_is_grey_and_says_unknown_with_its_numbers_marked_old(self):
        r, clock = relay(good(), DOWN)
        r.poll_once()
        clock.now += 40
        r.poll_once()
        snap = json.loads(json.dumps(r.snapshot()))
        out = ted.eval_card([ted.draw(snap), "document.getElementById('enc-panel').className", "document.getElementById('enc-headline').textContent",
                             "document.getElementById('enc-body').children.map(function (i) { return i.className; })", "__text(document.getElementById('enc-body').children[0])"])
        self.assertEqual(out[1], "vz vz-nodata enc")
        self.assertEqual(out[2], UNREACHABLE)
        self.assertEqual(out[3], ["enc-item enc-nodata"] * 4)
        self.assertIn("UNKNOWN", out[4])
        self.assertIn("Last numbers are 40 s old", out[4])


if __name__ == "__main__":
    unittest.main(verbosity=2)
