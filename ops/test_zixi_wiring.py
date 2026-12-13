# File:         test_zixi_wiring.py
# Purpose:      Tests of how core-listener/app/main.py USES the Zixi reader (the unpublished design notes): the Zixi block is in the live frame beside the Site C block, it is absent where there is no
#               Zixi login, the alarm runs between heartbeats on the Zixi's own readings (one event, one e-mail that says what the Zixi says, one staff failure), Core's internal-key door for the
#               standby, the standby's relay and loop, and that nothing secret or address-like is in a frame or a mail.
# Inputs:       None (a throwaway database, a fake link serving made-up replies, a fake mail server, made-up requests). Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/main.py (loaded the way ops/test_staff_wiring.py loads it), zixi_feed.py; ops/test_control_wiring.py, ops/test_staff_wiring.py, ops/zixi_fixtures.py.
"""Run: python ops/test_zixi_wiring.py"""
import inspect
import json
import sys
import unittest
from pathlib import Path

OPS = Path(__file__).resolve().parent
sys.path.insert(0, str(OPS))
import test_control_wiring as tcw  # noqa: E402
import test_staff_wiring as tsw  # noqa: E402
import zixi_fixtures as fx  # noqa: E402

listener, run, FakeRequest, FakeSmtp = tcw.listener, tcw.run, tcw.FakeRequest, tcw.FakeSmtp
zf = fx.zixi_feed
ENV = {"WATCHDOG_ZIXI_USER": "admin", "WATCHDOG_ZIXI_PASSWORD": "pw-not-real"}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class ZixiWiring(tsw.StaffWiring):
    def setUp(self):
        super().setUp()
        self.zixi_saved = (listener.ZIXI_FEED, listener.ZIXI_BASIS, listener.ZIXI_RELAY, listener.IS_STANDBY)
        listener.IS_STANDBY = False
        self.clock, self.link = Clock(), fx.FakeLink()

    def tearDown(self):
        listener.ZIXI_FEED, listener.ZIXI_BASIS, listener.ZIXI_RELAY, listener.IS_STANDBY = self.zixi_saved
        super().tearDown()

    def configured(self):
        listener.ZIXI_FEED = zf.Feed(zf.settings_from_environ(ENV)[0], self.link, monotonic=self.clock)
        listener.ZIXI_BASIS = listener.ZIXI_FEED
        listener.ZIXI_FEED.poll_once()
        return listener.ZIXI_FEED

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

    def events(self, event_type):
        with listener.db() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM events WHERE event_type = ? ORDER BY id", (event_type,)).fetchall()]

    def mails(self):
        return [text for _recipients, text in FakeSmtp.sent]

    def read_and_judge(self, seconds):
        for _ in range(int(seconds / 5)):
            self.clock.t += 5
            listener.ZIXI_FEED.poll_once()
            run(listener._site_c_evaluate_now())


class FrameTests(ZixiWiring):
    def test_a_node_with_no_zixi_login_sends_a_null_zixi_block_and_the_alarm_stays_on_the_pcs(self):
        listener.ZIXI_FEED = listener.ZIXI_BASIS = None
        _, frame = self.frame()
        self.assertIsNone(frame["site_c_feed"]["zixi"])
        self.assertEqual(frame["site_c_feed"]["basis"], "multicast")

    def test_a_node_with_the_login_sends_the_zixi_block_beside_the_site_c_one_and_the_basis_is_zixi(self):
        self.configured()
        _, frame = self.frame()
        block = frame["site_c_feed"]["zixi"]
        self.assertEqual((block["state"], block["basis"]), ("online", "zixi"))
        self.assertEqual([item["stream"] for item in block["streams"]], ["5005", "5004"])
        self.assertEqual(frame["site_c_feed"]["basis"], "zixi")
        self.assertEqual({item["via"] for item in frame["site_c_feed"]["streams"]}, {"zixi"})
        self.assertIn("encoders", frame)                                                    # beside the Encoders block, which is untouched

    def test_nothing_secret_and_no_address_is_in_a_frame(self):
        self.configured()
        raw, _ = self.frame()
        for needle in (ENV["WATCHDOG_ZIXI_PASSWORD"], "203.0.113", "made-up", fx.LICENCE_ID, "remote_ip", "acsrf", "192.168.7.113"):
            self.assertNotIn(needle, raw, needle)

    def test_two_frames_do_not_ask_the_device_anything(self):
        self.configured()
        asked = len(self.link.calls)
        self.frame()
        self.frame()
        self.assertEqual(len(self.link.calls), asked)                                      # pages are pushed what was read; they never reach the device

    def test_the_status_answer_carries_the_block_too(self):
        source = Path(listener.__file__).read_text(encoding="utf-8")
        self.assertGreaterEqual(source.count('"site_c_feed": site_c'), 2)                 # the live frame and the status answer both use _site_c_snapshot, which adds the Zixi block


class AlarmTests(ZixiWiring):
    def test_a_dead_zixi_input_raises_one_event_one_mail_that_says_what_the_zixi_says_and_one_staff_failure_between_heartbeats(self):
        self.add("ada")
        self.start_shift()
        self.configured()
        self.link.docs[zf.STREAMS_PATH] = fx.streams_doc(main_kbps=0)
        self.read_and_judge(40)
        self.assertEqual(self.events("site_c_feed_critical"), [])                          # 40 s in: not even amber yet, let alone red
        self.read_and_judge(40)
        events = self.events("site_c_feed_critical")
        self.assertEqual(len(events), 1)
        detail = json.loads(events[0]["detail"])
        self.assertEqual((detail["stream"], detail["kind"], detail["via"]), ("5005", "zixi_input", "zixi"))
        mail = " ".join(self.mails())
        for text in ("Zixi Feed main stream (UDP 5005)", "Zixi input has no signal for", "Judged by", "the Zixi's own readings", "Zixi input", "Connected, 0.00 Mbit/s", "Zixi output to Site C"):
            self.assertIn(text, mail, text)
        for needle in ("203.0.113", ENV["WATCHDOG_ZIXI_PASSWORD"], "made-up"):
            self.assertNotIn(needle, mail, needle)
        failures = list(self.failures().values())
        self.assertEqual([(f["studio"], f["display"]) for f in failures], [("SITE_C-5005", "Zixi Feed main stream (UDP 5005)")])
        self.read_and_judge(30)
        self.assertEqual(len(self.events("site_c_feed_critical")), 1)                      # still one: never repeated

    def test_a_working_zixi_with_the_encoder_multicast_lost_at_the_pcs_raises_nothing(self):
        self.configured()
        for _ in range(3):
            run(listener.heartbeat(FakeRequest({"content-type": "application/json"}, json.dumps({"hostname": "MAIN", "site_c_feed": {
                "listening": True, "window_seconds": 10.0, "error": "", "streams": {s: {"mbit_per_s": 0, "packets": 0, "idle_seconds": 300} for s in ("5004", "5005")}}}).encode())))
        self.read_and_judge(60)
        self.assertEqual(self.events("site_c_feed_critical"), [])

    def test_a_refused_login_leaves_the_alarm_to_the_pcs_and_a_real_loss_still_alarms(self):
        self.link.login_error = "refused"
        self.configured()
        run(listener.heartbeat(FakeRequest({"content-type": "application/json"}, json.dumps({"hostname": "MAIN", "site_c_feed": {
            "listening": True, "window_seconds": 10.0, "error": "", "streams": {s: {"mbit_per_s": 0, "packets": 0, "idle_seconds": 30} for s in ("5004", "5005")}}}).encode())))
        details = [json.loads(e["detail"]) for e in self.events("site_c_feed_critical")]
        self.assertEqual({(d["stream"], d["via"], d["kind"]) for d in details}, {("5004", "multicast", "lost"), ("5005", "multicast", "lost")})
        self.assertIn("the studio PCs' multicast readings (the Zixi could not be read)", " ".join(self.mails()))

    def test_the_loop_reads_and_judges_again_and_again_and_a_failing_round_never_stops_it(self):
        class Stub:
            polls = 0

            def poll_once(self):
                Stub.polls += 1
                if Stub.polls == 1:
                    raise RuntimeError("the link fell over")
        run(listener.zixi_feed_loop(feed=Stub(), pause=0, rounds=3))
        self.assertEqual(Stub.polls, 3)

    def test_the_loop_waits_the_rest_of_the_five_seconds_between_rounds(self):
        slept = []

        async def record(seconds):
            slept.append(seconds)

        class Quick:
            def poll_once(self):
                pass
        run(listener.zixi_feed_loop(feed=Quick(), pause=5.0, rounds=2, sleep=record))
        self.assertTrue(len(slept) == 2 and all(4.5 < seconds <= 5.0 for seconds in slept), slept)


class DoorTests(ZixiWiring):
    def get(self, headers):
        return run(listener.zixi_live(tcw.FakeRequest(headers)))

    def test_a_caller_with_the_internal_key_gets_the_block(self):
        self.configured()
        reply = self.get({"x-watchdog-control": tcw.KEY})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual((reply.content["zixi"]["state"], len(reply.content["zixi"]["streams"])), ("online", 2))
        for needle in (ENV["WATCHDOG_ZIXI_PASSWORD"], "203.0.113", "made-up", fx.LICENCE_ID):
            self.assertNotIn(needle, json.dumps(reply.content), needle)

    def test_nobody_else_gets_anything_with_the_same_answer_whether_or_not_there_is_a_reader(self):
        for configured in (True, False):
            if configured:
                self.configured()
            else:
                listener.ZIXI_FEED = listener.ZIXI_BASIS = None
            for headers in ({}, {"x-watchdog-control": "wrong-key-0123456789"}, {"x-watchdog-token": "a-sender-key"}):
                self.assertEqual(self.get(headers).status_code, 401, (configured, headers))

    def test_a_node_without_a_reader_answers_not_found_to_the_key_holder_and_there_is_no_door_with_the_control_phase_off(self):
        listener.ZIXI_FEED = listener.ZIXI_BASIS = None
        self.assertEqual(self.get({"x-watchdog-control": tcw.KEY}).status_code, 404)
        self.configured()
        listener.CONTROL_KEY = ""
        self.assertEqual(self.get({"x-watchdog-control": tcw.KEY}).status_code, 404)


class StandbyTests(ZixiWiring):
    def relay(self, answer):
        return zf.Relay(lambda: answer, zf.ladder_from_environ({}), monotonic=self.clock)

    def core_block(self):
        feed = zf.Feed(zf.settings_from_environ(ENV)[0], self.link, monotonic=self.clock)
        feed.poll_once()
        return json.loads(json.dumps(feed.snapshot()))

    def test_the_standby_draws_the_zixi_block_from_the_relay_and_its_alarm_basis_is_the_relay(self):
        listener.IS_STANDBY = True
        listener.ZIXI_FEED = None
        relay = self.relay((200, {"zixi": self.core_block()}))
        relay.poll_once()
        listener.ZIXI_RELAY = listener.ZIXI_BASIS = relay
        _, frame = self.frame()
        self.assertEqual((frame["site_c_feed"]["zixi"]["via"], frame["site_c_feed"]["basis"]), ("core", "zixi"))

    def test_when_core_goes_quiet_the_standby_falls_back_to_the_pcs_and_says_so(self):
        listener.IS_STANDBY = True
        listener.ZIXI_FEED = None
        answers = [(200, {"zixi": self.core_block()})]
        relay = zf.Relay(lambda: answers[0], zf.ladder_from_environ({}), monotonic=self.clock)
        relay.poll_once()
        listener.ZIXI_RELAY = listener.ZIXI_BASIS = relay
        answers[0] = (None, {})
        self.clock.t += 30
        relay.poll_once()
        _, frame = self.frame()
        self.assertEqual(frame["site_c_feed"]["basis"], "multicast")
        self.assertEqual((frame["site_c_feed"]["zixi"]["via"], frame["site_c_feed"]["zixi"]["word"]), ("core-lost", "UNKNOWN"))

    def test_the_standbys_question_to_core_is_one_read_only_get_with_a_short_wait(self):
        calls = []
        saved = listener._peer_request
        listener._peer_request = lambda method, path, payload=None, timeout=10: calls.append((method, path, payload, timeout)) or (200, {"zixi": None})
        try:
            listener._peer_zixi()
        finally:
            listener._peer_request = saved
        self.assertEqual(calls, [("GET", "/control/zixi/live", None, 5)])


class SourceWiringTests(unittest.TestCase):
    SOURCE = Path(listener.__file__).read_text(encoding="utf-8")

    def test_the_reader_exists_only_on_a_node_with_the_login_that_is_not_the_standby(self):
        self.assertIn("ZIXI_FEED = zixi_feed.Feed(ZIXI_SETTINGS, zixi_feed.ZixiLink()) if ZIXI_SETTINGS and not IS_STANDBY else None", self.SOURCE)
        self.assertIsNone(listener.ZIXI_FEED)                                              # this machine has no Zixi login

    def test_the_relay_exists_only_on_a_standby_that_has_the_internal_key(self):
        self.assertIn("ZIXI_RELAY = zixi_feed.Relay(_peer_zixi, zixi_feed.ladder_from_environ(os.environ)) if IS_STANDBY and CONTROL_KEY else None", self.SOURCE)
        self.assertIsNone(listener.ZIXI_RELAY)

    def test_the_background_loop_starts_for_whichever_basis_exists(self):
        source = inspect.getsource(listener.on_startup)
        self.assertRegex(source, r"if ZIXI_BASIS is not None:\s+asyncio\.create_task\(zixi_feed_loop\(\)\)")

    def test_both_the_heartbeat_and_the_loop_judge_with_the_same_basis(self):
        self.assertIn("site_c_feed.evaluate_locked(conn, now_dt, SITE_C_SETTINGS, ZIXI_BASIS)", inspect.getsource(listener._site_c_step_locked))
        self.assertIn("site_c_feed.evaluate_locked(conn, now_dt, SITE_C_SETTINGS, ZIXI_BASIS)", inspect.getsource(listener._site_c_evaluate_now))

    def test_the_container_gets_the_zixi_settings_and_the_standby_is_not_given_the_login(self):
        compose = (Path(listener.__file__).resolve().parent.parent / "docker-compose.yml").read_text(encoding="utf-8")
        for name in ("WATCHDOG_ZIXI_USER", "WATCHDOG_ZIXI_PASSWORD", "WATCHDOG_ZIXI_AMBER_SECONDS", "WATCHDOG_ZIXI_RED_SECONDS"):
            self.assertIn(f"{name}: ${{{name}:-}}", compose)


if __name__ == "__main__":
    unittest.main(verbosity=2)
