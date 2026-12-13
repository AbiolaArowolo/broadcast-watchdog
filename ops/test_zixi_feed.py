# File:         test_zixi_feed.py
# Purpose:      Tests of the Zixi Feed reader and judge (core-listener/app/zixi_feed.py, the unpublished design notes): the login settings, that nothing but the eight read-only pages can ever be asked
#               for, strict parsing of the device's replies (a wrong or odd reply is a failed reading, never a zero), what is wrong with each stream's chain, his 45 / 60 / 90 second ladder at its
#               exact boundaries, how the reader behaves in each failure, and the standby's relay of Core's block. The real HTTP side is in ops/test_zixi_link.py.
# Inputs:       The made-up replies and fake link of ops/zixi_fixtures.py. No network.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/zixi_feed.py, site_c_feed.py; ops/zixi_fixtures.py.
"""Run: python ops/test_zixi_feed.py"""
import copy
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zixi_fixtures as fx  # noqa: E402

zf = fx.zixi_feed
site_c_feed = zf.site_c_feed
ENV = {"WATCHDOG_ZIXI_USER": "admin", "WATCHDOG_ZIXI_PASSWORD": "pw-not-real"}


class Clock:
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now


def make(settings=None, link=None):
    clock = Clock()
    settings = settings or zf.settings_from_environ(ENV)[0]
    link = link or fx.FakeLink()
    return zf.Feed(settings, link, monotonic=clock), link, clock


def run(feed, clock, seconds, every=5.0):
    """Polls once now and then every `every` seconds for `seconds`."""
    feed.poll_once()
    for _ in range(int(seconds / every)):
        clock.now += every
        feed.poll_once()


# ---- 1. The login and the ladder settings --------------------------------------------------------------------------------------------------------------
class SettingsTests(unittest.TestCase):
    def test_no_login_means_the_reader_is_off_and_nothing_is_wrong(self):
        self.assertEqual(zf.settings_from_environ({}), (None, []))
        self.assertEqual(zf.settings_from_environ({"WATCHDOG_ZIXI_USER": " ", "WATCHDOG_ZIXI_PASSWORD": ""}), (None, []))

    def test_half_a_login_is_refused_with_a_problem_that_never_repeats_the_value(self):
        for env in ({"WATCHDOG_ZIXI_USER": "admin"}, {"WATCHDOG_ZIXI_PASSWORD": "x-pass"}):
            settings, problems = zf.settings_from_environ(env)
            self.assertIsNone(settings)
            self.assertEqual(len(problems), 1)
            for value in env.values():
                self.assertNotIn(value, problems[0])

    def test_an_unsafe_login_is_refused_and_never_echoed(self):
        for user, password in (('ad"min', "pw-one"), ("admin", "pw\ntwo"), ("a" * 65, "pw"), ("admin", "p" * 65), ("admin", "pw two")):
            settings, problems = zf.settings_from_environ({"WATCHDOG_ZIXI_USER": user, "WATCHDOG_ZIXI_PASSWORD": password})
            self.assertIsNone(settings)
            self.assertEqual(len(problems), 1)
            self.assertNotIn(password.strip(), problems[0])

    def test_the_password_is_not_in_the_printout(self):
        settings, _ = zf.settings_from_environ({"WATCHDOG_ZIXI_USER": "admin", "WATCHDOG_ZIXI_PASSWORD": "do-not-print-me"})
        self.assertNotIn("do-not-print-me", repr(settings) + str(settings))

    def test_the_ladder_defaults_to_his_numbers_and_red_can_never_pass_ninety_or_come_before_amber(self):
        settings, _ = zf.settings_from_environ(ENV)
        self.assertEqual((settings.amber_seconds, settings.red_seconds, settings.floor_kbps), (45.0, 60.0, 1000.0))
        for amber, red, want in (("30", "80", (30.0, 80.0)), ("45", "120", (45.0, 60.0)), ("70", "60", (45.0, 60.0)), ("45", "45", (45.0, 60.0)), ("x", "y", (45.0, 60.0)), ("45", "90", (45.0, 90.0))):
            got, _ = zf.settings_from_environ({**ENV, "WATCHDOG_ZIXI_AMBER_SECONDS": amber, "WATCHDOG_ZIXI_RED_SECONDS": red})
            self.assertEqual((got.amber_seconds, got.red_seconds), want, (amber, red))


# ---- 2. Read only --------------------------------------------------------------------------------------------------------------------------------------
class ReadOnlyTests(unittest.TestCase):
    def test_the_pages_it_may_ask_for_are_eight_and_none_of_them_changes_anything(self):
        self.assertEqual(len(zf.READ_ENDPOINTS), 8)
        for page in zf.READ_ENDPOINTS:
            self.assertNotRegex(page, r"(?i)add|edit|remove|del|reset|retrain|restart|reboot|set_|save|apply|toggle|activate|clear|leave|switch|redirect|record|upload|ssh|vpn|dpdk|ntp")

    def test_the_link_refuses_every_other_page_before_any_request_is_made(self):
        link = zf.ZixiLink(host="127.0.0.1", port=9)                      # nothing listens there: a refusal must come BEFORE any connection
        link._csrf = ("acsrf_x", "y")
        for page in ("/zixi/remove_stream.json?id=a", "/reset_input_stats.json?id=a", "/retrain_output.json?id=a", "/reset_output_stream_stats.json?id=a", "/zixi/edit_stream.json",
                     "/apply_settings.json", "/index.html", "/login.htm", "//status.json", "/status.json/../zixi/remove_stream.json", "status.json"):
            with self.assertRaises(zf.ZixiError) as caught:
                link.get_json(page)
            self.assertEqual((caught.exception.kind, caught.exception.note), ("bad_reply", "not a read-only page"), page)

    def test_a_whole_reading_asks_only_for_the_read_only_pages(self):
        feed, link, clock = make()
        run(feed, clock, 10)
        self.assertTrue(link.calls)
        for path in link.calls:
            self.assertIn(path.split("?")[0], zf.READ_ENDPOINTS, path)
        self.assertEqual(link.logins, 1)                                    # one sign-in, then the session is held

    def test_the_stats_are_asked_for_with_the_ids_the_device_gave_and_only_when_they_are_safe(self):
        feed, link, clock = make()
        feed.poll_once()
        asked = [path for path in link.calls if "stream_stats" in path]
        self.assertEqual(len(asked), 4)                                     # two inputs, two outputs
        self.assertTrue(any(path.startswith("/output_stream_stats.json?id=zixi_push.1729400233&stream=MAIN%20STREAM") for path in asked))
        link.docs[zf.STREAMS_PATH]["streams"][0]["id"] = "bad;id<script>"
        feed2, link2, _ = make(link=link)
        link2.calls.clear()
        feed2.poll_once()
        self.assertEqual(len([path for path in link2.calls if path.startswith("/input_stream_stats")]), 1)   # the unsafe id is not asked for at all


# ---- 3. Parsing: strict and bounded --------------------------------------------------------------------------------------------------------------------
class ParsingTests(unittest.TestCase):
    def test_a_real_shaped_reading_is_understood(self):
        status = zf.parse_status(fx.status_doc())
        self.assertEqual(status["totals"], {"inputs": 2, "outputs": 2, "in_kbps": 10033.0, "out_kbps": 10041.0})
        self.assertEqual((status["hardware"]["model"], status["hardware"]["cores"], status["hardware"]["ram_gb"], status["hardware"]["cpu"]), ("Raspberry Pi 5 Model B Rev 1.0", 4, 7.9, "Cortex-A76"))
        load = zf.parse_sys_load(fx.sys_load_doc())
        self.assertEqual((load["cpu_pct"], load["mem_pct"], load["disk_used_pct"], load["up_s"], load["cpu_limit"]), (14.9, 30.5, 17.1, 26134000, 90))
        inputs = zf.parse_streams(fx.streams_doc())
        self.assertEqual([(row["label"], row["port"], row["status"], row["kbps"]) for row in inputs], [("BACKUP STREAM", "5004", "Connected", 5010.4), ("MAIN STREAM", "5005", "Connected", 5111.8)])
        outputs = zf.parse_outputs(fx.outputs_doc())
        self.assertEqual([(row["name"], row["stream_id"], row["status"], row["kbps"], row["latency_ms"]) for row in outputs],
                         [("To Zixi Primary", "MAIN STREAM", "Connected", 4997.2, 4000), ("To Zixi Backup", "BACKUP STREAM", "Connected", 5051.2, 4000)])

    def test_the_input_alert_bits_are_said_in_the_devices_own_words(self):
        doc = fx.streams_doc()
        doc["streams"][0]["stream_alerts"] = 2 | 8 | 64
        self.assertEqual(zf.parse_streams(doc)[0]["alerts"], ["Low bitrate", "Unrecovered packets", "High input jitter"])

    def test_the_stats_are_in_plain_units(self):
        stats = zf.parse_input_stats(fx.input_stats_doc(dropped=7))
        self.assertEqual((stats["packets_per_s"], stats["jitter_ms"], stats["dropped"], stats["gap_max_ms"], stats["loss_pct"], stats["tr101_ok"]), (491, 2, 7, 79.8, 0.0, True))
        out = zf.parse_output_stats(fx.output_stats_doc(rtt=73, loss_millipercent=1500))
        self.assertEqual((out["rtt_ms"], out["loss_pct"], out["arq_lost"], out["arq_recovered"], out["congestion_pct"]), (73, 1.5, 923, 949781, 0))

    def test_a_list_that_does_not_match_its_count_is_a_failed_reading_never_no_streams(self):
        # The device answers a wrong page number with an EMPTY list beside the real count (found on 2026-11-18). That must never read as "the feed has no inputs".
        doc = fx.streams_doc()
        doc["streams"] = []
        with self.assertRaises(zf.ZixiError) as caught:
            zf.parse_streams(doc)
        self.assertEqual(caught.exception.kind, "bad_reply")
        for bad in ({"count": 2}, {"count": "2", "outputs": []}, {"count": True, "outputs": []}, {"outputs": []}):
            with self.assertRaises(zf.ZixiError):
                zf.parse_outputs(bad)
        self.assertEqual(zf.parse_outputs({"count": 0, "outputs": []}), [])    # an honest empty list is fine; it then reads as 'output missing', which is a fault

    def test_missing_or_hostile_numbers_are_refused_and_text_is_cut_to_safe_plain_text(self):
        for broken in ({}, {"inputs": 2}, {**fx.status_doc(), "local_in_kbps": "10"}, {**fx.status_doc(), "local_in_kbps": True}, {**fx.status_doc(), "outputs": -1}, {**fx.status_doc(), "remote_out_kbps": float("nan")}):
            with self.assertRaises(zf.ZixiError):
                zf.parse_status(broken)
        for broken in ({"cpu_load": 150, "memory_use": 3, "disk_space": 0.5, "up_time": 1}, {"cpu_load": 5, "memory_use": 3, "disk_space": 2, "up_time": 1}, {"cpu_load": 5}):
            with self.assertRaises(zf.ZixiError):
                zf.parse_sys_load(broken)
        doc = fx.streams_doc()
        doc["streams"][0]["status"] = "<img src=x onerror=alert(1)>" + "A" * 100
        row = zf.parse_streams(doc)[0]
        self.assertNotIn("<", row["status"])
        self.assertLessEqual(len(row["status"]), 20)

    def test_the_udp_counters_and_the_network_page_are_read_and_odd_lines_are_ignored(self):
        self.assertEqual(zf.parse_udp(fx.udp_doc(rcvbuf=77)), {"in_errors": 10126, "no_ports": 851834, "rcvbuf_errors": 77, "sndbuf_errors": 2381})
        self.assertIsNone(zf.parse_udp({"stats": ["junk", "UdpInErrors\tabc"]}))
        self.assertIsNone(zf.parse_udp({"stats": "x"}))
        self.assertEqual(zf.parse_network(fx.network_doc()), {"speed_mbit": 1000, "full_duplex": True, "mtu": 1500, "active": True})
        self.assertIsNone(zf.parse_network({"devices": []}))

    def test_the_hour_of_history_needs_two_whole_equal_lists(self):
        good = zf.parse_history(fx.history_doc())
        self.assertEqual((len(good["in_kbps"]), len(good["out_kbps"]), good["in_kbps"][0]), (720, 720, 9944.0))
        self.assertLess(good["ago_s"][0], -3590)
        broken = fx.history_doc()
        broken["output_bitrate_history"] = broken["output_bitrate_history"][:5]
        self.assertIsNone(zf.parse_history(broken))
        self.assertIsNone(zf.parse_history(fx.status_doc()))
        bad_pair = fx.history_doc()
        bad_pair["input_bitrate_history"][3] = [1, "x"]
        self.assertIsNone(zf.parse_history(bad_pair))


# ---- 4. What is wrong with each stream's chain ---------------------------------------------------------------------------------------------------------
class FactTests(unittest.TestCase):
    def facts(self, streams=None, outputs=None, floor=1000.0):
        return zf.stream_facts(zf.parse_streams(streams or fx.streams_doc()), zf.parse_outputs(outputs or fx.outputs_doc()), floor)

    def test_a_healthy_feed_is_ok_on_both_streams(self):
        self.assertEqual(self.facts(), {"5004": {"input": "ok", "output": "ok"}, "5005": {"input": "ok", "output": "ok"}})

    def test_an_input_that_is_connected_but_carries_nothing_is_no_signal_because_the_device_itself_calls_it_listening(self):
        self.assertEqual(self.facts(fx.streams_doc(main_kbps=0))["5005"]["input"], "no_signal")
        self.assertEqual(self.facts(fx.streams_doc(main_kbps=999.9))["5005"]["input"], "no_signal")          # under 1 Mbit/s is no feed
        self.assertEqual(self.facts(fx.streams_doc(main_kbps=1000.0))["5005"]["input"], "ok")

    def test_an_input_that_is_not_connected_is_down_and_one_that_is_gone_is_missing(self):
        self.assertEqual(self.facts(fx.streams_doc(backup_status="Offline"))["5004"]["input"], "down")
        doc = fx.streams_doc()
        doc["streams"], doc["count"] = doc["streams"][:1], 1
        self.assertEqual(self.facts(doc)["5005"]["input"], "missing")

    def test_an_output_is_judged_from_the_output_list_and_each_state_has_its_own_word(self):
        self.assertEqual(self.facts(outputs=fx.outputs_doc(main_status="Connecting"))["5005"]["output"], "disconnected")
        self.assertEqual(self.facts(outputs=fx.outputs_doc(backup_kbps=0))["5004"]["output"], "no_data")
        gone = fx.outputs_doc()
        gone["outputs"], gone["count"] = gone["outputs"][:1], 1
        self.assertEqual(self.facts(outputs=gone)["5004"]["output"], "missing")

    def test_the_two_streams_are_independent(self):
        found = self.facts(outputs=fx.outputs_doc(main_status="Offline"))
        self.assertEqual((found["5005"]["output"], found["5004"]["output"]), ("disconnected", "ok"))


# ---- 5. The ladder -------------------------------------------------------------------------------------------------------------------------------------
class LadderTests(unittest.TestCase):
    def setUp(self):
        self.judge = zf.Judge(zf.settings_from_environ(ENV)[0])
        self.good = {"5004": {"input": "ok", "output": "ok"}, "5005": {"input": "ok", "output": "ok"}}

    def levels(self, seconds):
        return [(self.judge.verdict("5005", at).level, self.judge.verdict("5005", at).word) for at in seconds]

    def test_nothing_wrong_is_ok_and_clear_to_clear_an_alarm(self):
        self.judge.update(0.0, True, True, self.good)
        verdict = self.judge.verdict("5005", 100.0)
        self.assertEqual((verdict.level, verdict.word, verdict.any_fine), ("ok", "OK", True))

    def test_a_stream_faulty_for_under_45_seconds_is_still_ok_and_at_45_it_is_amber_and_at_60_it_is_red(self):
        bad = {**self.good, "5005": {"input": "no_signal", "output": "ok"}}
        self.judge.update(0.0, True, True, bad)
        self.assertEqual(self.levels((10, 44.9)), [("ok", "OK"), ("ok", "OK")])
        self.assertEqual(self.levels((45.0, 52, 59.9)), [("warning", "WARNING"), ("warning", "WARNING"), ("warning", "WARNING")])
        self.assertEqual(self.levels((60.0, 75, 90, 400)), [("critical", "NO INPUT")] * 4)

    def test_a_stream_still_inside_the_waiting_time_must_not_start_clearing_an_alarm(self):
        self.judge.update(0.0, True, True, {**self.good, "5005": {"input": "no_signal", "output": "ok"}})
        self.assertFalse(self.judge.verdict("5005", 10.0).any_fine)
        self.assertTrue(self.judge.verdict("5004", 10.0).any_fine)

    def test_the_words_and_causes_say_what_is_wrong_in_plain_english(self):
        self.judge.update(0.0, True, True, {**self.good, "5005": {"input": "ok", "output": "disconnected"}})
        verdict = self.judge.verdict("5005", 62.0)
        self.assertEqual((verdict.kind, verdict.word, verdict.cause), ("zixi_output", "OUTPUT DOWN", "Zixi output to Site C is down for 62 s"))
        self.assertLessEqual(len(verdict.cause), 80)                                 # short enough for the staff failure
        amber = self.judge.verdict("5005", 47.0)
        self.assertEqual((amber.level, amber.cause), ("warning", "Zixi output to Site C is down for 47 s"))

    def test_a_dip_of_fifteen_seconds_like_the_one_in_the_devices_own_hour_never_alarms(self):
        bad = {**self.good, "5005": {"input": "no_signal", "output": "no_data"}}
        self.judge.update(0.0, True, True, bad)
        self.judge.update(15.0, True, True, self.good)                               # back after 15 s
        self.assertEqual(self.levels((16, 100, 500)), [("ok", "OK")] * 3)

    def test_the_clock_restarts_when_a_stream_comes_back_and_goes_bad_again(self):
        bad = {**self.good, "5005": {"input": "no_signal", "output": "ok"}}
        self.judge.update(0.0, True, True, bad)
        self.judge.update(40.0, True, True, self.good)
        self.judge.update(50.0, True, True, bad)
        self.assertEqual(self.levels((95.0, 110.0)), [("warning", "WARNING"), ("critical", "NO INPUT")])      # 45 s and 60 s after 50, not after 0

    def test_the_kind_may_change_inside_one_fault_and_the_clock_keeps_its_start(self):
        self.judge.update(0.0, True, True, {**self.good, "5005": {"input": "no_signal", "output": "ok"}})
        self.judge.update(30.0, True, True, {**self.good, "5005": {"input": "ok", "output": "disconnected"}})
        verdict = self.judge.verdict("5005", 61.0)
        self.assertEqual((verdict.level, verdict.kind), ("critical", "zixi_output"))

    def test_a_device_that_does_not_answer_is_a_fault_of_both_streams_on_the_same_ladder(self):
        self.judge.update(0.0, True, False, None)
        for stream in ("5004", "5005"):
            self.assertEqual(self.judge.verdict(stream, 46.0).level, "warning")
            verdict = self.judge.verdict(stream, 61.0)
            self.assertEqual((verdict.level, verdict.kind, verdict.word), ("critical", "zixi_device", "NO ANSWER"))
            self.assertEqual(verdict.cause, "Zixi device is not answering for 61 s")

    def test_the_two_streams_have_their_own_clocks(self):
        self.judge.update(0.0, True, True, {**self.good, "5005": {"input": "no_signal", "output": "ok"}})
        self.assertEqual(self.judge.verdict("5005", 70.0).level, "critical")
        self.assertEqual(self.judge.verdict("5004", 70.0).level, "ok")

    def test_when_the_zixi_is_not_a_usable_basis_there_is_no_verdict_at_all_so_the_pcs_decide(self):
        self.judge.update(0.0, False, False, None)
        self.assertIsNone(self.judge.verdict("5005", 100.0))
        self.judge.update(0.0, True, True, {**self.good, "5005": {"input": "down", "output": "ok"}})
        self.judge.update(10.0, False, False, None)                                  # becoming unusable forgets the clocks: they must not carry into the next episode
        self.judge.update(20.0, True, True, {**self.good, "5005": {"input": "down", "output": "ok"}})
        self.assertEqual(self.judge.verdict("5005", 70.0).level, "warning")          # the new episode began at 20, so 70 is 50 s into it: amber, not red
        self.assertEqual(self.judge.verdict("5005", 80.0).level, "critical")         # and 60 s into it: red

    def test_the_ladder_follows_the_settings(self):
        settings, _ = zf.settings_from_environ({**ENV, "WATCHDOG_ZIXI_AMBER_SECONDS": "20", "WATCHDOG_ZIXI_RED_SECONDS": "30"})
        judge = zf.Judge(settings)
        judge.update(0.0, True, False, None)
        self.assertEqual([judge.verdict("5005", at).level for at in (19, 20, 29, 30)], ["ok", "warning", "warning", "critical"])


# ---- 6. The reader, in each way the device can answer --------------------------------------------------------------------------------------------------
class FeedTests(unittest.TestCase):
    def test_a_good_reading_makes_a_block_with_the_device_the_inputs_the_outputs_and_the_hour(self):
        feed, link, clock = make()
        feed.poll_once()
        block = json.loads(json.dumps(feed.snapshot(), allow_nan=False))
        self.assertEqual((block["state"], block["word"], block["basis"], block["age_s"], block["configured"]), ("online", "ONLINE", "zixi", 0, True))
        self.assertEqual(block["hardware"]["model"], "Raspberry Pi 5 Model B Rev 1.0")
        self.assertEqual((block["load"]["cpu_pct"], block["totals"]["in_kbps"], block["totals"]["out_kbps"]), (14.9, 10033.0, 10041.0))
        self.assertEqual([row["label"] for row in block["inputs"]], ["BACKUP STREAM", "MAIN STREAM"])
        self.assertEqual([row["name"] for row in block["outputs"]], ["To Zixi Primary", "To Zixi Backup"])
        self.assertEqual([(item["stream"], item["role"], item["label"], item["input"], item["output"], item["level"]) for item in block["streams"]],
                         [("5005", "main", "Main stream", "ok", "ok", "ok"), ("5004", "backup", "Backup stream", "ok", "ok", "ok")])      # main first, as on the card
        self.assertEqual(block["inputs"][block["streams"][0]["input_index"]]["port"], "5005")
        self.assertEqual(block["outputs"][block["streams"][0]["output_index"]]["stats"]["rtt_ms"], 5)
        self.assertEqual(block["ladder"], {"amber_s": 45, "red_s": 60, "floor_kbps": 1000.0})
        self.assertEqual(block["history"]["step_s"], 30)

    def test_nothing_that_identifies_a_device_or_a_customer_or_the_login_is_in_the_block(self):
        feed, link, clock = make()
        run(feed, clock, 20)
        dump = json.dumps(feed.snapshot())
        for needle in ("203.0.113", "made-up", fx.LICENCE_ID, "dead-beef", "remote_ip", "remote_id", "127.0.0.1", "pw-not-real", "zixi_push.", "192.168.", "admin", "acsrf", "session"):
            self.assertNotIn(needle, dump, needle)
        for row in feed.snapshot()["inputs"] + feed.snapshot()["outputs"]:
            self.assertIsNone(row.get("id"))                                # the device's own ids are not sent on

    def test_one_missed_reading_is_tolerated_and_two_in_a_row_is_no_answer(self):
        feed, link, clock = make()
        feed.poll_once()
        link.fail["/status.json"] = "unreachable"
        clock.now += 5
        feed.poll_once()
        self.assertEqual(feed.snapshot()["state"], "online")
        clock.now += 5
        feed.poll_once()
        block = feed.snapshot()
        self.assertEqual((block["state"], block["word"]), ("no_answer", "NO ANSWER"))
        self.assertEqual(block["age_s"], 10)                                 # the last numbers are kept and say how old they are
        self.assertEqual(block["inputs"][1]["label"], "MAIN STREAM")

    def test_a_device_that_stays_silent_climbs_the_ladder_and_one_good_reading_ends_it(self):
        feed, link, clock = make()
        feed.poll_once()
        link.fail["/status.json"] = "unreachable"
        run(feed, clock, 44)                                                              # the fault began at the first missed reading: 40 s in
        self.assertEqual(feed.verdict("5005").level, "ok")
        clock.now += 5
        feed.poll_once()                                                                  # 45 s in: exactly his amber
        self.assertEqual(feed.verdict("5005").level, "warning")
        run(feed, clock, 15)
        verdict = feed.verdict("5005")
        self.assertEqual((verdict.level, verdict.kind, verdict.word), ("critical", "zixi_device", "NO ANSWER"))
        link.fail.clear()
        clock.now += 5
        feed.poll_once()
        self.assertEqual((feed.verdict("5005").level, feed.verdict("5005").any_fine), ("ok", True))

    def test_a_dead_input_on_one_stream_is_that_streams_fault_only(self):
        feed, link, clock = make()
        link.docs[zf.STREAMS_PATH] = fx.streams_doc(main_kbps=0)
        run(feed, clock, 60)
        self.assertEqual(feed.verdict("5005").level, "critical")
        self.assertEqual(feed.verdict("5004").level, "ok")
        block = feed.snapshot()
        self.assertEqual([(item["stream"], item["input"], item["word"], item["faulty_s"]) for item in block["streams"]], [("5005", "no_signal", "NO INPUT", 60), ("5004", "ok", "OK", None)])

    def test_a_refused_login_is_a_monitoring_problem_not_a_fault_of_the_feed(self):
        feed, link, clock = make()
        link.login_error = "refused"
        feed.poll_once()
        block = feed.snapshot()
        self.assertEqual((block["state"], block["word"]), ("login_refused", "LOGIN REFUSED"))
        self.assertIsNone(feed.verdict("5005"))                              # no Zixi basis: the studio PCs' multicast judge decides
        run(feed, clock, 50)
        self.assertEqual(link.logins, 1)                                     # not asked again for a minute, so a wrong password is not hammered
        self.assertIsNone(feed.verdict("5005"))
        clock.now += 15
        feed.poll_once()
        self.assertEqual(link.logins, 2)
        link.login_error = None                                              # the setting was put right
        clock.now += 61
        feed.poll_once()
        self.assertEqual(feed.snapshot()["state"], "online")
        self.assertEqual(feed.verdict("5005").level, "ok")

    def test_a_session_the_device_forgot_is_signed_in_again_once_and_the_reading_still_succeeds(self):
        feed, link, clock = make()
        feed.poll_once()
        link.expire()
        clock.now += 5
        feed.poll_once()
        self.assertEqual((feed.snapshot()["state"], link.logins, feed.snapshot()["age_s"]), ("online", 2, 0))

    def test_one_stats_page_that_fails_leaves_that_detail_out_and_never_fails_the_reading(self):
        feed, link, clock = make()
        link.fail["/output_stream_stats.json"] = "device_error"
        feed.poll_once()
        block = feed.snapshot()
        self.assertEqual(block["state"], "online")
        self.assertTrue(all(row["stats"] is None for row in block["outputs"]))            # left out, not invented as zeros
        self.assertEqual(block["inputs"][0]["stats"]["packets_per_s"], 491)
        self.assertEqual(feed.verdict("5005").level, "ok")                                # and the verdict does not depend on the stats at all

    def test_a_reply_that_is_wrong_is_a_failed_reading_never_zero_inputs(self):
        feed, link, clock = make()
        broken = fx.streams_doc()
        broken["streams"] = []
        link.docs[zf.STREAMS_PATH] = broken
        run(feed, clock, 10)
        self.assertNotEqual(feed.snapshot()["state"], "online")                           # never reads as a healthy empty device
        self.assertIsNone(feed.snapshot()["inputs"])
        self.assertEqual(feed.verdict("5005").level, "ok")                                # ten seconds into the fault: not yet amber
        run(feed, clock, 60)
        self.assertEqual((feed.verdict("5005").level, feed.verdict("5005").kind), ("critical", "zixi_device"))

    def test_the_first_poll_takes_the_devices_own_hour_and_a_dip_stays_visible_in_the_thirty_second_steps(self):
        feed, link, clock = make()
        link.docs["/status.json?full=1"] = fx.history_doc(dip=(433, 3))
        feed.poll_once()
        history = feed.snapshot()["history"]
        self.assertEqual(history["step_s"], 30)
        self.assertGreaterEqual(len(history["in_kbps"]), 120)
        self.assertLessEqual(len(history["in_kbps"]), 122)
        self.assertIn(0.0, history["in_kbps"])                                       # the 15 second dip is the lowest reading of its 30 s step
        self.assertIn(0.0, history["out_kbps"])
        self.assertIn(9944.0, history["in_kbps"])
        self.assertEqual(len(history["in_kbps"]), len(history["out_kbps"]))

    def test_older_steps_do_not_change_when_a_new_reading_arrives_so_the_line_does_not_shimmer(self):
        feed, link, clock = make()
        link.docs["/status.json?full=1"] = fx.history_doc(dip=(433, 3))
        feed.poll_once()
        before = feed.snapshot()["history"]["in_kbps"]
        clock.now += 5
        feed.poll_once()
        after = feed.snapshot()["history"]["in_kbps"]
        self.assertEqual(before[1:-1], after[1:len(before) - 1])                          # every step except the oldest (it loses a reading) and the newest (it gains one) is unchanged

    def test_the_history_is_taken_again_only_every_ten_minutes_and_new_readings_are_added_between(self):
        feed, link, clock = make()
        run(feed, clock, 20)
        self.assertEqual(len([path for path in link.calls if path == "/status.json?full=1"]), 1)
        clock.now += 600
        feed.poll_once()
        self.assertEqual(len([path for path in link.calls if path == "/status.json?full=1"]), 2)

    def test_lost_packets_are_shown_as_what_they_grew_by_in_five_minutes_and_a_counter_reset_starts_again(self):
        feed, link, clock = make()
        feed.poll_once()
        self.assertIsNone(feed.snapshot()["outputs"][0]["lost_5m"])                       # one reading is not a rate
        link.docs["output"] = fx.output_stats_doc(lost=930)
        clock.now += 5
        feed.poll_once()
        self.assertEqual(feed.snapshot()["outputs"][0]["lost_5m"], 7)
        link.docs["output"] = fx.output_stats_doc(lost=2)                                 # the device was restarted: the counter went DOWN
        clock.now += 5
        feed.poll_once()
        self.assertIsNone(feed.snapshot()["outputs"][0]["lost_5m"])
        link.docs["output"] = fx.output_stats_doc(lost=40)
        clock.now += 400
        feed.poll_once()
        link.docs["output"] = fx.output_stats_doc(lost=45)
        clock.now += 5
        feed.poll_once()
        self.assertEqual(feed.snapshot()["outputs"][0]["lost_5m"], 5)

    def test_the_mail_rows_say_what_the_zixi_says_and_carry_no_address(self):
        feed, link, clock = make()
        link.docs[zf.OUTPUTS_PATH] = fx.outputs_doc(main_status="Reconnecting", main_kbps=0)
        feed.poll_once()
        rows = dict(feed.details("5005"))
        self.assertEqual(rows["Zixi input"], "Connected, 5.11 Mbit/s")
        self.assertEqual(rows["Zixi output to Site C"], "Reconnecting, 0.00 Mbit/s, round trip 5 ms")
        self.assertNotIn("203.0.113", json.dumps(rows))
        never, _, _ = make()
        self.assertEqual(never.details("5005"), [("Zixi device", "never read since Core started")])

    def test_before_the_first_reading_there_is_no_block_content_and_no_basis(self):
        feed, link, clock = make()
        block = feed.snapshot()
        self.assertEqual((block["state"], block["word"], block["inputs"], block["streams"], block["history"]), ("waiting", "WAITING", None, [], None))
        self.assertIsNone(feed.verdict("5005"))


# ---- 7. The standby's copy -----------------------------------------------------------------------------------------------------------------------------
class RelayTests(unittest.TestCase):
    def setUp(self):
        self.settings = zf.settings_from_environ(ENV)[0]
        self.clock = Clock(5000.0)
        self.answer = [(200, {"zixi": self.block()})]
        self.relay = zf.Relay(lambda: self.answer[0], self.settings, monotonic=self.clock)

    def block(self, **edits):
        feed, link, clock = make()
        for path, doc in edits.items():
            link.docs[{"streams": zf.STREAMS_PATH, "outputs": zf.OUTPUTS_PATH}[path]] = doc
        feed.poll_once()
        return json.loads(json.dumps(feed.snapshot()))

    def test_before_the_first_answer_there_is_nothing_to_show_and_no_basis(self):
        self.assertIsNone(self.relay.snapshot())
        self.assertIsNone(self.relay.verdict("5005"))

    def test_a_good_answer_is_shown_as_coming_through_core_and_judged_ok(self):
        self.relay.poll_once()
        block = self.relay.snapshot()
        self.assertEqual((block["via"], block["state"]), ("core", "online"))
        verdict = self.relay.verdict("5005")
        self.assertEqual((verdict.level, verdict.any_fine), ("ok", True))

    def test_the_standby_judges_a_relayed_fault_with_its_own_clock_to_the_same_ladder(self):
        self.answer[0] = (200, {"zixi": self.block(streams=fx.streams_doc(main_kbps=0))})
        self.relay.poll_once()
        for second in range(5, 60, 5):
            self.clock.now += 5
            self.relay.poll_once()
        self.assertEqual(self.relay.verdict("5005").level, "warning")                       # 55 s
        self.clock.now += 5
        self.relay.poll_once()
        verdict = self.relay.verdict("5005")
        self.assertEqual((verdict.level, verdict.word), ("critical", "NO INPUT"))
        self.assertEqual(self.relay.snapshot()["streams"][0]["faulty_s"], 60)

    def test_when_core_goes_quiet_the_zixi_basis_is_gone_after_twenty_seconds_and_the_pcs_decide(self):
        self.relay.poll_once()
        self.answer[0] = (None, {})
        self.clock.now += 19
        self.relay.poll_once()
        self.assertIsNotNone(self.relay.verdict("5005"))
        self.clock.now += 2
        self.relay.poll_once()
        self.assertIsNone(self.relay.verdict("5005"))
        block = self.relay.snapshot()
        self.assertEqual((block["state"], block["word"], block["via"], block["stale"]), ("no_answer", "UNKNOWN", "core-lost", True))
        self.assertTrue(all(item["level"] is None for item in block["streams"]))
        self.assertEqual(self.relay.details("5005"), [("Zixi device", "Core, which reads it, is not reachable from the standby")])

    def test_a_clock_that_was_running_is_dropped_when_core_goes_quiet_and_does_not_leak_into_the_next_episode(self):
        self.answer[0] = (200, {"zixi": self.block(streams=fx.streams_doc(main_kbps=0))})
        self.relay.poll_once()
        self.clock.now += 40
        self.relay.poll_once()
        self.answer[0] = (None, {})
        self.clock.now += 30
        self.relay.poll_once()
        self.answer[0] = (200, {"zixi": self.block(streams=fx.streams_doc(main_kbps=0))})
        self.clock.now += 5
        self.relay.poll_once()
        self.assertEqual(self.relay.verdict("5005").level, "ok")                            # a fresh episode: 0 s old, not 75 s

    def test_a_404_means_core_has_no_zixi_reader_and_the_standby_shows_and_judges_nothing(self):
        self.answer[0] = (404, {})
        self.relay.poll_once()
        self.assertIsNone(self.relay.snapshot())
        self.assertIsNone(self.relay.verdict("5005"))
        self.answer[0] = (200, {"zixi": None})
        self.relay.poll_once()
        self.assertIsNone(self.relay.snapshot())

    def test_cores_refused_login_gives_the_standby_no_basis_either(self):
        feed, link, clock = make()
        link.login_error = "refused"
        feed.poll_once()
        self.answer[0] = (200, {"zixi": json.loads(json.dumps(feed.snapshot()))})
        self.relay.poll_once()
        self.assertEqual(self.relay.snapshot()["state"], "login_refused")
        self.assertIsNone(self.relay.verdict("5005"))

    def test_core_saying_the_device_does_not_answer_is_a_fault_on_the_standby_too(self):
        feed, link, clock = make()
        feed.poll_once()
        link.fail["/status.json"] = "unreachable"
        for _ in range(2):
            clock.now += 5
            feed.poll_once()
        self.answer[0] = (200, {"zixi": json.loads(json.dumps(feed.snapshot()))})
        self.relay.poll_once()
        self.clock.now += 61
        self.answer[0] = (200, {"zixi": json.loads(json.dumps(feed.snapshot()))})
        self.relay.poll_once()
        verdict = self.relay.verdict("5005")
        self.assertEqual((verdict.level, verdict.kind), ("critical", "zixi_device"))

    def test_an_answer_that_is_not_a_block_is_ignored_and_never_trusted(self):
        for junk in (None, "text", 5, [], {}, {"state": "online"}, {"state": "online", "streams": [{"stream": "9999", "input": "ok", "output": "ok"}]},
                     {"state": "online", "streams": [{"stream": "5005", "input": "great", "output": "ok"}]}, {"state": "bogus", "streams": []}):
            relay = zf.Relay(lambda junk=junk: (200, {"zixi": junk}), self.settings, monotonic=self.clock)
            relay.poll_once()
            self.assertIsNone(relay.snapshot(), junk)
            self.assertIsNone(relay.verdict("5005"), junk)

    def test_the_relayed_block_is_a_copy_so_a_viewer_cannot_change_what_is_judged(self):
        self.relay.poll_once()
        first = self.relay.snapshot()
        first["streams"][0]["input"] = "down"
        first["inputs"][0]["label"] = "CHANGED"
        again = self.relay.snapshot()
        self.assertEqual((again["streams"][0]["input"], again["inputs"][0]["label"]), ("ok", "BACKUP STREAM"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
