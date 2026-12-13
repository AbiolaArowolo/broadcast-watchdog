# File:         test_encoder_reports_wiring.py
# Purpose:      Tests of how core-listener/app/main.py USES the studio PCs' encoder readings (the unpublished design notes part 8): the heartbeat hands them over and they are NEVER stored
#               or pushed on to a viewer, only the two named PCs may supply them, rubbish changes nothing and never costs a heartbeat, and the standby shows the PCs' card first, Core's
#               relayed card when the PCs say nothing, and nothing when neither has anything.
# Inputs:       None (a throwaway database, made-up heartbeats built from the masked real replies). Nothing leaves this machine.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/main.py (loaded the way ops/test_staff_wiring.py loads it), encoder_feed.py; ops/test_encoder_reports.py, ops/test_encoder_feed_relay.py,
#               ops/test_encoder_feed_wiring.py (helpers), ops/encoder_fixtures.py.
"""Run: python ops/test_encoder_reports_wiring.py"""
import importlib
import inspect
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_encoder_feed_relay as ter  # noqa: E402
import test_encoder_feed_wiring as tew  # noqa: E402
import test_encoder_reports as trp  # noqa: E402
import test_control_wiring as tcw  # noqa: E402

listener = tcw.listener
feed = importlib.import_module("app.encoder_feed")
run, FakeRequest = tcw.run, tcw.FakeRequest


class ReportWiring(tew.EncoderWiring):
    def setUp(self):
        super().setUp()
        self.saved_reports = (listener.ENCODER_REPORTS, listener.ENCODER_RELAY, listener.ENCODER_FEED, listener.IS_STANDBY)
        self.clock = trp.Clock()
        listener.ENCODER_REPORTS = feed.Reports(monotonic=self.clock)
        listener.ENCODER_RELAY, listener.ENCODER_FEED, listener.IS_STANDBY = None, None, False

    def tearDown(self):
        listener.ENCODER_REPORTS, listener.ENCODER_RELAY, listener.ENCODER_FEED, listener.IS_STANDBY = self.saved_reports
        super().tearDown()

    def heartbeat(self, source, encoder_status="absent", **extra):
        body = {"hostname": source, **extra}
        if encoder_status != "absent":
            body["encoder_status"] = encoder_status
        return run(listener.heartbeat(FakeRequest({"content-type": "application/json"}, json.dumps(body).encode())))


class HeartbeatTests(ReportWiring):
    def test_a_report_from_a_named_pc_is_taken_and_the_heartbeat_is_accepted(self):
        self.assertEqual(self.heartbeat("MAIN", trp.everything(1)).status_code, 200)
        self.assertEqual(listener.ENCODER_REPORTS.snapshot()["summary"], "4 of 4 online, 5 of 8 pushes connected (read by the studio PCs)")

    def test_the_names_are_matched_without_regard_to_case_and_both_pcs_are_named_by_default(self):
        self.assertEqual(listener.ENCODER_REPORTERS, frozenset({"MAIN", "BACKUP-SERVER"}))
        self.assertEqual(self.heartbeat("main", trp.everything(1)).status_code, 200)
        self.assertIsNotNone(listener.ENCODER_REPORTS.snapshot())

    def test_a_report_from_any_other_sender_is_ignored_and_the_heartbeat_still_accepted(self):
        for source in ("SITE-B", "SITE-A", "SOMEONE-ELSE"):
            self.assertEqual(self.heartbeat(source, trp.everything(1)).status_code, 200)
        self.assertIsNone(listener.ENCODER_REPORTS.snapshot())

    def test_rubbish_is_accepted_changes_nothing_and_costs_no_heartbeat(self):
        self.heartbeat("MAIN", trp.everything(1))
        before = json.dumps(listener.ENCODER_REPORTS.snapshot(), sort_keys=True)
        for raw in ("rubbish", 7, [], {}, {"units": 5}, {"units": {"site_c": "x"}}, None):
            with self.subTest(raw):
                self.assertEqual(self.heartbeat("MAIN", raw).status_code, 200)
        self.assertEqual(json.dumps(listener.ENCODER_REPORTS.snapshot(), sort_keys=True), before)
        with listener.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sources WHERE source_id = 'MAIN'").fetchone()[0], 1)

    def test_a_heartbeat_with_no_report_is_exactly_as_before(self):
        self.assertEqual(self.heartbeat("MAIN").status_code, 200)
        self.assertIsNone(listener.ENCODER_REPORTS.snapshot())

    def test_the_readings_are_never_stored_with_the_heartbeat_and_so_never_pushed_to_a_viewer(self):
        self.heartbeat("MAIN", trp.everything(1))
        with listener.db() as conn:
            stored = conn.execute("SELECT last_payload_json FROM sources WHERE source_id = 'MAIN'").fetchone()[0]
        for needle in ("encoder_status", "get_status", "cpuusage", "KEY-MASKED", "<status"):
            self.assertNotIn(needle, stored, needle)
        raw, _ = self.frame()                                                                  # and not in what a dashboard is pushed either
        for needle in ("encoder_status", "<status", "cpuusage\\", "KEY-MASKED", "rtmp://"):
            self.assertNotIn(needle, raw, needle)

    def test_the_field_is_taken_out_before_anything_is_stored_or_judged(self):
        source = inspect.getsource(listener.heartbeat)
        self.assertRegex(source, r'_take_encoder_report\(source_id, payload\)')
        self.assertLess(source.index("_take_encoder_report("), source.index("_with_pause_marks("))

    def test_core_takes_and_drops_the_reports_too_but_keeps_showing_its_own_reading(self):
        self.configured()
        self.heartbeat("MAIN", trp.everything(1))
        self.assertNotIn("via", listener._encoders_public())


class StandbyChoiceTests(ReportWiring):
    def setUp(self):
        super().setUp()
        listener.IS_STANDBY = True

    def relay(self):
        r, _ = ter.relay(ter.good())
        r.poll_once()
        return r

    def test_the_pcs_card_comes_first_even_when_core_could_be_asked(self):
        listener.ENCODER_RELAY = self.relay()
        self.heartbeat("MAIN", trp.everything(1))
        block = listener._encoders_public()
        self.assertEqual(block["via"], "pcs")
        self.assertTrue(block["summary"].endswith("(read by the studio PCs)"))

    def test_when_the_pcs_say_nothing_any_more_cores_relayed_card_is_shown_instead(self):
        listener.ENCODER_RELAY = self.relay()
        self.heartbeat("MAIN", trp.everything(1))
        self.clock.now += 60
        self.assertEqual(listener._encoders_public()["via"], "core")

    def test_with_the_pcs_silent_and_no_relay_the_card_says_unknown_and_with_nothing_at_all_only_the_waiting_zowiebox_row(self):
        nothing = listener._encoders_public()                                                  # nothing from the PCs and nothing relayed: only the ZowieBox row, waiting
        self.assertEqual([(row["key"], row["state"]) for row in nothing["encoders"]], [("zowie", "waiting")])
        self.heartbeat("MAIN", trp.everything(1))
        self.clock.now += 60
        block = listener._encoders_public()
        self.assertEqual({c["state"] for c in block["encoders"] if c["key"] != "zowie"}, {"unknown"})

    def test_a_standby_never_shows_the_reports_through_a_feed_of_its_own(self):
        self.heartbeat("MAIN", trp.everything(1))
        self.assertIsNone(listener.ENCODER_FEED)
        self.assertEqual(listener._encoders_public()["via"], "pcs")


class SourceWiringTests(unittest.TestCase):
    SOURCE = Path(listener.__file__).read_text(encoding="utf-8")

    def test_the_reporters_can_be_changed_by_a_setting_and_default_to_the_two_studio_pcs(self):
        self.assertRegex(self.SOURCE, r'WATCHDOG_ENCODER_REPORTERS", "MAIN,BACKUP-SERVER"')

    def test_a_fault_taking_a_report_is_logged_and_never_reaches_the_heartbeat(self):
        body = inspect.getsource(listener._take_encoder_report)
        self.assertIn("except Exception", body)
        self.assertRegex(body, r'payload\.pop\("encoder_status"')


if __name__ == "__main__":
    unittest.main(verbosity=2)
