# File:         test_zixi_alarm.py
# Purpose:      Tests that the Zixi's own readings now decide the Zixi Feed's alarm (the unpublished design notes): the alarm machinery of site_c_feed.py (raise once, clear after 30 s, never repeat) is
#               driven by the 45 / 60 second ladder while the Zixi can be read, and goes back to the studio PCs' multicast readings, exactly as before, when it cannot.
# Inputs:       An in-memory database, a fake clock, made-up PC reports (ops/test_site_c_feed_logic.py) and a Zixi reader over a fake link (ops/zixi_fixtures.py). No network.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/site_c_feed.py, zixi_feed.py; ops/test_site_c_feed_logic.py, ops/zixi_fixtures.py.
"""Run: python ops/test_zixi_alarm.py"""
import logging
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_site_c_feed_logic as tvl  # noqa: E402
import zixi_fixtures as fx  # noqa: E402

zf, vf = fx.zixi_feed, fx.zixi_feed.site_c_feed
ENV = {"WATCHDOG_ZIXI_USER": "admin", "WATCHDOG_ZIXI_PASSWORD": "pw-not-real"}


class Run:
    """One Zixi reader and one database on one shared clock, so a test can say 'at second 60'."""

    def __init__(self):
        self.conn = tvl.database()
        self.link = fx.FakeLink()
        self.t = 0.0
        self.feed = zf.Feed(zf.settings_from_environ(ENV)[0], self.link, monotonic=lambda: 1000.0 + self.t)

    def evaluate(self, basis="feed"):
        return vf.evaluate_locked(self.conn, tvl.at(self.t), tvl.S, self.feed if basis == "feed" else basis)

    def tick(self, seconds, basis="feed"):
        """Reads the Zixi and judges, every 5 seconds, for `seconds`; returns every alarm action that came out, as (second, action dict)."""
        found = []
        for _ in range(int(seconds / 5)):
            self.t += 5
            self.feed.poll_once()
            found += [(self.t, item) for item in self.evaluate(basis)]
        return found

    def start(self):
        self.feed.poll_once()
        self.evaluate()

    def snapshot(self, basis="feed"):
        return vf.snapshot(self.conn, tvl.at(self.t), tvl.S, self.feed if basis == "feed" else basis)


class ZixiDecidesTests(unittest.TestCase):
    def test_a_healthy_zixi_beats_pcs_that_say_the_multicast_is_lost_because_the_zixi_is_what_sends_the_feed_on(self):
        run = Run()
        run.start()
        vf.ingest_locked(run.conn, "MAIN", tvl.report(mbit=0.0, idle=500.0), tvl.at(0), tvl.S)
        self.assertEqual(run.tick(120), [])
        snap = run.snapshot()
        self.assertEqual(snap["basis"], "zixi")
        self.assertEqual([(s["stream"], s["via"], s["level"]) for s in snap["streams"]], [("5005", "zixi", "ok"), ("5004", "zixi", "ok")])

    def test_a_dead_zixi_input_raises_one_red_alarm_at_sixty_seconds_with_the_zixis_own_words_and_no_repeat(self):
        run = Run()
        run.start()
        run.link.docs[zf.STREAMS_PATH] = fx.streams_doc(main_kbps=0)
        raised = run.tick(100)
        self.assertEqual([(second, item["action"], item["stream"], item["kind"], item["via"]) for second, item in raised], [(65.0, "raise", "5005", "zixi_input", "zixi")])
        # the fault began at the first reading that showed it (second 5), so 60 s later is second 65
        item = raised[0][1]
        self.assertEqual(item["cause"], "Zixi input has no signal for 60 s")
        self.assertIn(["Zixi input", "Connected, 0.00 Mbit/s"], item["details"])
        self.assertTrue(any(label == "Zixi output to Site C" for label, _ in item["details"]))
        self.assertNotIn("203.0.113", str(item))

    def test_amber_shows_at_forty_five_seconds_without_any_alarm(self):
        run = Run()
        run.start()
        run.link.docs[zf.OUTPUTS_PATH] = fx.outputs_doc(backup_status="Connecting")
        self.assertEqual(run.tick(50), [])                                       # 45 s into the fault: amber, never an alarm
        backup = next(s for s in run.snapshot()["streams"] if s["stream"] == "5004")
        self.assertEqual((backup["level"], backup["word"], backup["via"]), ("warning", "WARNING", "zixi"))
        self.assertEqual(backup["cause"], "Zixi output to Site C is down for 45 s")
        self.assertEqual(next(s for s in run.snapshot()["streams"] if s["stream"] == "5005")["level"], "ok")

    def test_a_fifteen_second_outage_like_the_one_in_the_devices_own_hour_raises_nothing(self):
        run = Run()
        run.start()
        run.link.docs[zf.STREAMS_PATH] = fx.streams_doc(main_kbps=0, backup_kbps=0)
        self.assertEqual(run.tick(15), [])
        run.link.docs[zf.STREAMS_PATH] = fx.streams_doc()
        self.assertEqual(run.tick(300), [])

    def test_the_alarm_clears_after_thirty_seconds_of_a_healthy_stream_and_not_before(self):
        run = Run()
        run.start()
        run.link.docs[zf.OUTPUTS_PATH] = fx.outputs_doc(main_status="Offline")
        self.assertEqual([item["action"] for _, item in run.tick(70)], ["raise"])
        run.link.docs[zf.OUTPUTS_PATH] = fx.outputs_doc()
        found = run.tick(60)
        self.assertEqual([(second, item["action"]) for second, item in found], [(105.0, "restore")])      # healthy from 75; 30 s later is 105
        self.assertEqual(run.snapshot()["streams"][0]["level"], "ok")

    def test_a_zixi_that_stops_answering_for_a_minute_raises_both_streams_as_no_answer(self):
        run = Run()
        run.start()
        run.link.fail["/status.json"] = "unreachable"
        raised = run.tick(70)
        self.assertEqual(sorted((item["stream"], item["kind"]) for _, item in raised), [("5004", "zixi_device"), ("5005", "zixi_device")])
        self.assertEqual({item["cause"] for _, item in raised}, {"Zixi device is not answering for 60 s"})
        self.assertEqual({s["word"] for s in run.snapshot()["streams"]}, {"NO ANSWER"})
        self.assertIn(("Zixi device", "not answering (the numbers below are the last it gave)"), [tuple(row) for row in raised[0][1]["details"]])

    def test_a_stored_critical_alarm_shows_the_zixi_words_and_which_basis_judged(self):
        run = Run()
        run.start()
        run.link.docs[zf.OUTPUTS_PATH] = fx.outputs_doc(main_status="Offline")
        run.tick(70)
        main = run.snapshot()["streams"][0]
        self.assertEqual((main["level"], main["word"], main["via"], main["alarm"]["kind"]), ("critical", "OUTPUT DOWN", "zixi", "zixi_output"))
        self.assertEqual(vf.stream_title("5005"), "Zixi Feed main stream (UDP 5005)")


class FallBackTests(unittest.TestCase):
    def test_with_no_basis_at_all_the_pcs_decide_exactly_as_before(self):
        run = Run()
        vf.ingest_locked(run.conn, "MAIN", tvl.report(mbit=0.0, idle=30.0), tvl.at(0), tvl.S)
        actions = vf.evaluate_locked(run.conn, tvl.at(1), tvl.S)
        self.assertEqual([(a["action"], a["via"], a["kind"], a["details"]) for a in actions], [("raise", "multicast", "lost", []), ("raise", "multicast", "lost", [])])
        self.assertEqual(vf.snapshot(run.conn, tvl.at(1), tvl.S)["basis"], "multicast")

    def test_a_refused_login_gives_no_zixi_verdict_so_the_pcs_decide_and_a_real_loss_still_alarms(self):
        run = Run()
        run.link.login_error = "refused"
        run.feed.poll_once()
        vf.ingest_locked(run.conn, "MAIN", tvl.report(mbit=0.0, idle=30.0), tvl.at(0), tvl.S)
        actions = vf.evaluate_locked(run.conn, tvl.at(1), tvl.S, run.feed)
        self.assertEqual({(a["stream"], a["via"], a["kind"]) for a in actions}, {("5004", "multicast", "lost"), ("5005", "multicast", "lost")})
        self.assertEqual(run.feed.snapshot()["state"], "login_refused")

    def test_a_basis_that_raises_is_logged_and_the_pcs_decide_so_the_alarm_is_never_lost(self):
        class Broken:
            def verdict(self, stream):
                raise RuntimeError("surprise")

            def details(self, stream):
                raise RuntimeError("surprise")
        run = Run()
        vf.ingest_locked(run.conn, "MAIN", tvl.report(mbit=0.0, idle=30.0), tvl.at(0), tvl.S)
        logging.disable(logging.CRITICAL)
        try:
            actions = vf.evaluate_locked(run.conn, tvl.at(1), tvl.S, Broken())
            snap = vf.snapshot(run.conn, tvl.at(1), tvl.S, Broken())
        finally:
            logging.disable(logging.NOTSET)
        self.assertEqual({(a["stream"], a["via"]) for a in actions}, {("5004", "multicast"), ("5005", "multicast")})
        self.assertEqual(snap["basis"], "multicast")

    def test_details_that_fail_leave_the_zixi_alarm_going_without_them(self):
        class NoDetails:
            def verdict(self, stream):
                return vf.Verdict("critical", "zixi_input", "NO INPUT", "Zixi input has no signal for 60 s", (), False)

            def details(self, stream):
                raise RuntimeError("surprise")
        run = Run()
        logging.disable(logging.CRITICAL)
        try:
            actions = vf.evaluate_locked(run.conn, tvl.at(1), tvl.S, NoDetails())
        finally:
            logging.disable(logging.NOTSET)
        self.assertEqual([(a["action"], a["via"], a["details"]) for a in actions], [("raise", "zixi", []), ("raise", "zixi", [])])

    def test_an_alarm_raised_by_the_pcs_clears_when_the_zixi_takes_over_and_is_healthy_for_thirty_seconds(self):
        run = Run()
        vf.ingest_locked(run.conn, "MAIN", tvl.report(mbit=0.0, idle=30.0), tvl.at(0), tvl.S)
        self.assertEqual(len(vf.evaluate_locked(run.conn, tvl.at(1), tvl.S)), 2)          # raised on the multicast basis
        run.t = 1.0
        run.feed.poll_once()                                                               # the Zixi becomes readable and says all is well
        found = run.tick(40)
        self.assertEqual(sorted((item["action"], item["stream"]) for _, item in found), [("restore", "5004"), ("restore", "5005")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
