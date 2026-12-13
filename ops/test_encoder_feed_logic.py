# File:         test_encoder_feed_logic.py
# Purpose:      Tests of the rules of the Encoders card on the dashboard (the unpublished design notes): reading an encoder's /get_status reply, what is worked out from it (inputs,
#               streams and their outputs, the Zixi multicast feed, rates, the amber and red rules), the four states of an encoder, and that nothing secret and nothing hostile gets through.
# Inputs:       The four masked real replies in ops/encoder_status_fixtures (taken from the owner's HAR files), edited a number at a time. No network.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/encoder_feed.py, encoders.py; ops/encoder_fixtures.py.
"""Run: python ops/test_encoder_feed_logic.py"""
import importlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import encoder_fixtures as fx  # noqa: E402

feed = importlib.import_module("app.encoder_feed")
encoders = fx.encoders
LOGIN = ("admin", "not-a-real-password")


def reading(name, **edits):
    return feed.parse_status(fx.edit_status(fx.status_xml(name), edits) if edits else fx.status_xml(name))


def view(name, previous=None, seconds=None, **edits):
    return feed.analyse(name, reading(name, **edits), previous, seconds)


def output(stream, kind):
    return next(item for item in stream["outputs"] if item["kind"] == kind)


def stream_by(v, label):
    return next(item for item in v["streams"] if item["label"] == label)


# ---- 1. Reading the reply -----------------------------------------------------------------------------------------------------------------------------
class ParseTests(unittest.TestCase):
    def test_all_four_real_replies_are_understood(self):
        for name in fx.STATUS_NAMES:
            with self.subTest(name):
                self.assertTrue(feed.parse_status(fx.status_xml(name)))

    def test_a_reply_that_is_not_a_status_page_is_refused_with_a_short_reason(self):
        bomb = '<?xml version="1.0"?><!DOCTYPE s [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]><status><cpuusage>&b;</cpuusage></status>'
        for label, text in (("a DOCTYPE with entities", bomb), ("a DOCTYPE alone", "<!DOCTYPE status><status/>"), ("empty", ""), ("not XML", "<html>login needed"), ("the wrong root", "<sys><ip>1</ip></sys>"),
                            ("too big", "<status>" + "<x>1</x>" * 100000 + "</status>"), ("not text", None), ("bytes", b"<status/>"), ("a number", 5)):
            with self.subTest(label):
                with self.assertRaises(feed.StatusError) as raised:
                    feed.parse_status(text)
                self.assertLess(len(str(raised.exception)), 80)

    def test_values_that_are_not_numbers_become_unknown_never_an_error_and_never_nan(self):
        v = feed.analyse("site_c", feed.parse_status("<status><cpuusage>abc</cpuusage><memoryfree>nan</memoryfree><memorytotal>inf</memorytotal><vi id='0'><width>x</width></vi></status>"))
        self.assertIsNone(v["device"]["cpu_pct"])
        self.assertIsNone(v["device"]["mem_used_pct"])
        json.dumps(v, allow_nan=False)                                                       # nothing in it that JSON cannot carry

    def test_an_empty_status_page_gives_a_view_with_nothing_known_and_no_error(self):
        v = feed.analyse("usa_roku", feed.parse_status("<status></status>"))
        self.assertEqual((v["inputs"], v["streams"], v["problems"]), ([], [], []))
        self.assertEqual(v["level"], "ok")


# ---- 2. The Site C encoder (four inputs, actual bitrates) -----------------------------------------------------------------------------------------------
class SiteCEncoderTests(unittest.TestCase):
    def setUp(self):
        self.v = view("site_c")

    def test_the_device_line_has_cpu_temperature_memory_uptime_and_the_network_state(self):
        d = self.v["device"]
        self.assertEqual((d["model"], d["version"], d["cpu_pct"], d["temp_c"], d["mem_used_pct"]), ("Hi3531DV200 INPUTx4", "2.10", 5, 55, 32))
        self.assertEqual((d["uptime_s"], d["uptime"]), (9 * 3600 + 37 * 60 + 58, "9 h 37 min"))
        self.assertEqual(d["net"], "Internet reachable")
        self.assertIsNone(d["net_per_s"])                                                   # one reading is not a rate

    def test_four_inputs_each_with_size_lock_and_the_frame_rate_it_should_give(self):
        inputs = self.v["inputs"]
        self.assertEqual([i["n"] for i in inputs], [1, 2, 3, 4])
        self.assertEqual([i["locked"] for i in inputs], [True] * 4)
        self.assertEqual([i["size"] for i in inputs], ["1920x1080i", "1920x1080i", "1920x1080p", "1920x1080p"])
        self.assertEqual([i["fps_nominal"] for i in inputs], [30.0, 30.0, 60.0, 60.0])        # an interlaced 60 gives 30 frames a second (measured on the real unit: 30.2)
        self.assertEqual([i["lost"] for i in inputs], [2] * 4)
        self.assertEqual(inputs[0]["audio_hz"], 48000)

    def test_only_the_streams_that_are_in_use_are_listed_and_the_others_are_counted(self):
        labels = [s["label"] for s in self.v["streams"]]
        self.assertEqual(labels, ["Input 1 main", "Input 1 sub 1", "Input 2 main", "Input 3 main", "Input 4 main"])
        self.assertEqual(self.v["hidden_streams"], 11)                                      # 16 streams, 5 in use

    def test_each_stream_has_its_codec_size_target_and_the_actual_bitrate_the_encoder_reports(self):
        main, sub = stream_by(self.v, "Input 1 main"), stream_by(self.v, "Input 1 sub 1")
        self.assertEqual((main["codec"], main["size"], main["fps"], main["target_kbps"], main["actual_kbps"]), ("H.264", "1920x1080", 30, 5000, 1226))
        self.assertEqual((sub["codec"], sub["target_kbps"], sub["actual_kbps"]), ("H.265", 1500, 1143))
        self.assertEqual(stream_by(self.v, "Input 4 main")["actual_kbps"], 2218)

    def test_outputs_multicast_push_and_both_kinds_of_srt_with_the_state_the_encoder_gives(self):
        main, sub = stream_by(self.v, "Input 1 main"), stream_by(self.v, "Input 1 sub 1")
        multicast = output(main, "multicast")
        self.assertEqual((multicast["where"], multicast["state"], multicast["kbps"]), ("224.1.1.1:5005", "sending", 1226))
        push = output(sub, "rtmp")
        self.assertEqual((push["label"], push["where"], push["state"], push["kbps"]), ("Castr", "us-east.castr.io", "connected", 1271))
        self.assertEqual((output(sub, "srt_listener")["where"], output(sub, "srt_listener")["state"]), ("port 10001", "listening"))
        caller = output(sub, "srt_caller")
        self.assertEqual((caller["where"], caller["state"]), ("203.0.113.9", "not_connected"))

    def test_the_zixi_multicast_feed_lists_both_groups_with_their_input_and_bitrate(self):
        zixi = self.v["zixi"]
        self.assertEqual([(f["address"], f["input"], f["target_kbps"], f["actual_kbps"]) for f in zixi["feeds"]],
                         [("224.1.1.1:5004", 2, 5000, 1238), ("224.1.1.1:5005", 1, 5000, 1226)])
        self.assertEqual((zixi["dropped"], zixi["unsent"]), (0, 0))
        self.assertIsNone(zixi["packets_per_s"])
        self.assertIn("studio PCs", zixi["note"])                                           # the receiving side is the other card

    def test_the_one_dead_srt_caller_is_the_one_problem_and_makes_the_encoder_amber(self):
        self.assertEqual(self.v["problems"], ["SRT caller to 203.0.113.9 not connected"])
        self.assertEqual(self.v["level"], "warning")

    def test_the_headline_is_the_one_line_for_the_collapsed_row(self):
        self.assertEqual(self.v["headline"], "CPU 5%, 55 C, 4 of 4 inputs locked, 1 of 2 pushes connected")

    def test_nothing_secret_and_no_encoder_address_is_in_what_the_page_is_given(self):
        dump = json.dumps(self.v)
        for needle in ("KEY-MASKED", "rtmp://", "srt://", "http://", "192.168.7.166", "udp://", "password", "?_="):
            self.assertNotIn(needle, dump, needle)


# ---- 3. The three smaller encoders (target bitrate only, send backlog) --------------------------------------------------------------------------------------
class SmallEncoderTests(unittest.TestCase):
    def test_the_usa_roku_encoder_has_a_castr_push_that_is_up_and_a_twitch_push_that_is_not(self):
        v = view("usa_roku")
        self.assertEqual([s["label"] for s in v["streams"]], ["Main", "Sub 2"])
        main, sub2 = v["streams"]
        self.assertEqual((main["target_kbps"], main["actual_kbps"]), (7000, None))          # these units do not report an actual bitrate, and the page says so instead of showing zero
        self.assertEqual((output(main, "rtmp")["label"], output(main, "rtmp")["state"]), ("Castr", "connected"))
        twitch = output(sub2, "rtmp")
        self.assertEqual((twitch["label"], twitch["where"], twitch["state"]), ("Twitch", "cdg.contribute.live-video.net", "not_connected"))
        self.assertEqual((sub2["backlog_kb"], sub2["backlog_frames"]), (445, 172))          # what it could not send: the sign that the push is not keeping up
        self.assertEqual(v["problems"], ["Twitch push not connected"])
        self.assertEqual(v["level"], "warning")
        self.assertEqual(v["hidden_streams"], 2)

    def test_the_small_unit_reports_one_input_without_a_lock_signal(self):
        v = view("usa_roku")
        self.assertEqual(len(v["inputs"]), 1)
        self.assertEqual((v["inputs"][0]["size"], v["inputs"][0]["locked"], v["inputs"][0]["fps_nominal"]), ("1920x1080i", None, 30.0))
        self.assertEqual((v["device"]["cpu_pct"], v["device"]["temp_c"], v["device"]["mem_used_pct"]), (14, None, 8))
        self.assertIsNone(v["zixi"])                                                        # no multicast on this unit

    def test_the_caribbean_encoder_has_srt_both_ways_and_two_pushes_that_are_up(self):
        v = view("caribbean_roku")
        by = {s["label"]: s for s in v["streams"]}
        self.assertEqual(sorted(by), ["Main", "Sub 1", "Sub 2"])
        self.assertEqual(output(by["Sub 1"], "srt_listener")["where"], "port 10002")
        caller = output(by["Sub 1"], "srt_caller")
        self.assertEqual((caller["where"], caller["state"]), ("192.168.1.169:10002", "not_connected"))
        self.assertEqual((output(by["Main"], "rtmp")["label"], output(by["Sub 2"], "rtmp")["label"]), ("Castr", "Twitch"))
        self.assertIsNotNone(v["device"]["temp_c"])

    def test_the_backup_encoder_is_healthy_with_one_push_up(self):
        v = view("usa_backup")
        self.assertEqual(v["level"], "ok")
        self.assertEqual(v["problems"], [])
        self.assertEqual([(s["label"], output(s, "rtmp")["label"]) for s in v["streams"]], [("Sub 1", "LivePush")])
        self.assertEqual(v["headline"], "CPU 42%, 1 of 1 push connected")       # one push is "1 push", not "1 pushes" (his words, 2026-11-18)

    def test_none_of_the_small_units_leaks_a_key_or_an_address(self):
        for name in ("usa_roku", "caribbean_roku", "usa_backup"):
            dump = json.dumps(view(name))
            for needle in ("KEY-MASKED", "rtmp://", "srt://", "http://", "192.168.7.167", "192.168.7.168", "192.168.7.169", "?_="):
                self.assertNotIn(needle, dump, f"{name}: {needle}")


# ---- 4. Rates from two readings ---------------------------------------------------------------------------------------------------------------------
class RateTests(unittest.TestCase):
    def test_the_frame_rate_is_counted_from_the_frame_counter(self):
        before = reading("site_c", **{"vi[@id='0']/int_cnt": 1040338 - 150})              # 150 frames in 5 seconds
        v = feed.analyse("site_c", reading("site_c"), before, 5.0)
        self.assertEqual(v["inputs"][0]["fps_measured"], 30.0)

    def test_lost_frames_since_the_last_reading_and_packets_per_second_come_from_the_counters(self):
        now = reading("site_c")
        top = {"udp_packet_sent": 34077802 - 5000, "udp_packet_dropped": 0, "net_packet_sent": 520 - 10, "vi[@id='1']/lost_int": 1}
        before = reading("site_c", **top)
        v = feed.analyse("site_c", now, before, 5.0)
        self.assertEqual(v["device"]["udp"]["sent_per_s"], 1000.0)
        self.assertEqual(v["device"]["net_per_s"], 2.0)
        self.assertEqual(v["inputs"][1]["lost_delta"], 1)
        self.assertEqual(v["inputs"][0]["lost_delta"], 0)
        self.assertEqual(v["zixi"]["packets_per_s"], 1000.0)

    def test_a_counter_that_went_backwards_after_a_restart_gives_no_rate_not_a_negative_one(self):
        before = reading("site_c", **{"udp_packet_sent": 99999999999, "vi[@id='0']/int_cnt": 99999999999})
        v = feed.analyse("site_c", reading("site_c"), before, 5.0)
        self.assertIsNone(v["device"]["udp"]["sent_per_s"])
        self.assertIsNone(v["inputs"][0]["fps_measured"])

    def test_readings_too_close_or_too_far_apart_give_no_rate(self):
        before = reading("site_c", **{"vi[@id='0']/int_cnt": 1040338 - 150})
        for seconds in (None, 0, 0.4, 61, 600):
            self.assertIsNone(feed.analyse("site_c", reading("site_c"), before, seconds)["inputs"][0]["fps_measured"], seconds)

    def test_packets_dropped_since_the_last_reading_are_a_problem(self):
        before = reading("site_c", **{"udp_packet_dropped": 0})
        v = feed.analyse("site_c", reading("site_c", udp_packet_dropped=7), before, 5.0)
        self.assertEqual(v["zixi"]["dropped_delta"], 7)
        self.assertIn("7 UDP packets dropped since the last reading", v["problems"])
        self.assertEqual(v["level"], "warning")

    def test_lost_frames_still_rising_and_a_low_frame_rate_are_problems(self):
        before = reading("site_c", **{"vi[@id='0']/int_cnt": 1040338 - 100, "vi[@id='2']/lost_int": 0})      # 20 a second where 30 is due
        v = feed.analyse("site_c", reading("site_c"), before, 5.0)
        self.assertIn("Input 1 frame rate 20.0 where 30.0 is due", v["problems"])
        self.assertIn("Input 3 lost 2 frames since the last reading", v["problems"])


# ---- 5. The amber and red rules ----------------------------------------------------------------------------------------------------------------------
class RuleTests(unittest.TestCase):
    def test_a_busy_hot_or_short_of_memory_encoder_is_amber_or_red_in_words(self):
        for edits, text, level in (({"cpuusage": 90}, "CPU at 90%", "warning"), ({"cpu_junction_temperature": 86}, "Temperature 86 C", "warning"), ({"cpu_junction_temperature": 96}, "Temperature 96 C", "critical"),
                                   ({"memoryfree": 20000}, "Memory 96% used", "warning")):
            with self.subTest(text):
                v = view("site_c", **edits)
                self.assertIn(text, v["problems"])
                self.assertEqual(v["level"], level)

    def test_the_values_just_under_the_limits_are_fine(self):
        v = view("caribbean_roku", cpuusage=84, cpu_junction_temperature=84)
        self.assertFalse([p for p in v["problems"] if p.startswith(("CPU", "Temperature"))])

    def test_an_input_without_lock_that_carries_a_stream_is_a_problem(self):
        v = view("site_c", **{"vi[@id='2']/video_ok": 0})
        self.assertIn("Input 3 has no signal lock", v["problems"])
        self.assertEqual(v["inputs"][2]["locked"], False)

    def test_a_stream_that_is_on_with_an_output_but_sends_nothing_is_a_problem(self):
        v = view("site_c", **{"stream_speeds/stream[@id='0']/push_speed": 0})
        self.assertIn("Input 1 main sends nothing", v["problems"])

    def test_a_push_that_is_not_connected_names_the_service_and_a_connected_one_is_not_a_problem(self):
        v = view("usa_roku", **{"vi[@id='0']/venc[@id='2']/rtmp_status": 0})
        self.assertEqual(v["problems"], [])
        self.assertEqual(v["level"], "ok")


# ---- 6. The four states of an encoder, and the card as a whole ---------------------------------------------------------------------------------------------
class FakeLink:
    """The same method as the real status link. `script` maps an address to a list of results handed out one at a time (the last one repeats)."""

    def __init__(self, script=None):
        self.script, self.calls = script or {}, []

    def fetch(self, ip, user, password):
        self.calls.append((ip, user, password))
        steps = self.script.get(ip) or [feed.FetchResult("ok", fx.status_xml(next(item.key for item in encoders.ENCODERS if item.ip == ip)))]
        return steps.pop(0) if len(steps) > 1 else steps[0]


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def make(script=None):
    clock = Clock()
    link = FakeLink(script)
    return feed.Feed(encoders.ENCODERS, encoders.Settings(*LOGIN), link, monotonic=clock), link, clock


def by_key(snapshot):
    return {item["key"]: item for item in snapshot["encoders"]}


class StateTests(unittest.TestCase):
    def test_before_the_first_reading_every_encoder_is_waiting_and_nothing_is_claimed(self):
        f, link, _ = make()
        snap = f.snapshot()
        self.assertEqual([(e["key"], e["state"], e["word"], e["level"]) for e in snap["encoders"]], [(k, "waiting", "WAITING", "nodata") for k in ("site_c", "usa_roku", "caribbean_roku", "usa_backup")])
        self.assertEqual((snap["level"], snap["summary"], link.calls), ("nodata", "Waiting for the first reading", []))

    def test_the_card_lists_the_four_encoders_in_his_order_with_his_names(self):
        f, _, _ = make()
        f.poll_once()
        self.assertEqual([e["title"] for e in f.snapshot()["encoders"]], ["Site C encoder", "USA Roku encoder", "Caribbean Roku encoder", "Backup encoder"])

    def test_after_a_good_poll_each_encoder_is_online_with_its_numbers_and_the_card_has_a_summary(self):
        f, link, _ = make()
        f.poll_once()
        snap = f.snapshot()
        self.assertEqual({e["state"] for e in snap["encoders"]}, {"online"})
        self.assertEqual(snap["summary"], "4 of 4 online, 5 of 8 pushes connected")        # Site C 1 of 2, USA Roku 1 of 2, Caribbean 2 of 3, Backup 1 of 1
        self.assertEqual(snap["level"], "warning")                                          # three encoders have a push that is down
        self.assertEqual(sorted(ip for ip, _, _ in link.calls), ["192.168.7.166", "192.168.7.167", "192.168.7.168", "192.168.7.169"])
        self.assertEqual({(user, pw) for _, user, pw in link.calls}, {LOGIN})
        self.assertIsNotNone(snap["updated_at"])

    def test_one_missed_reading_is_tolerated_two_in_a_row_is_no_answer_and_the_old_numbers_are_kept_and_marked(self):
        down = feed.FetchResult("unreachable", "", "timed out")
        f, _, clock = make({"192.168.7.168": [feed.FetchResult("ok", fx.status_xml("usa_roku")), down, down, feed.FetchResult("ok", fx.status_xml("usa_roku"))]})
        f.poll_once()
        clock.now += 5
        f.poll_once()
        e = by_key(f.snapshot())["usa_roku"]
        self.assertEqual((e["state"], e["stale"]), ("online", True))
        clock.now += 5
        f.poll_once()
        e = by_key(f.snapshot())["usa_roku"]
        self.assertEqual((e["state"], e["word"], e["level"], e["stale"]), ("no_answer", "NO ANSWER", "critical", True))
        self.assertEqual(e["streams"][0]["label"], "Main")                                  # the last known numbers are still there, to be shown as old
        self.assertGreaterEqual(e["age_s"], 10)
        clock.now += 5
        f.poll_once()
        e = by_key(f.snapshot())["usa_roku"]
        self.assertEqual((e["state"], e["stale"], e["age_s"]), ("online", False, 0))

    def test_an_encoder_never_heard_from_that_fails_twice_is_no_answer_with_nothing_to_show(self):
        down = feed.FetchResult("unreachable", "", "")
        f, _, clock = make({"192.168.7.169": [down]})
        f.poll_once()
        self.assertEqual(by_key(f.snapshot())["usa_backup"]["state"], "waiting")
        clock.now += 5
        f.poll_once()
        e = by_key(f.snapshot())["usa_backup"]
        self.assertEqual((e["state"], e["streams"], e["headline"]), ("no_answer", [], "No answer"))

    def test_a_refused_login_is_said_at_once_and_the_encoder_is_not_asked_again_for_a_minute(self):
        f, link, clock = make({"192.168.7.166": [feed.FetchResult("refused_login", "", "")]})
        f.poll_once()
        e = by_key(f.snapshot())["site_c"]
        self.assertEqual((e["state"], e["word"], e["level"]), ("login_refused", "LOGIN REFUSED", "warning"))
        asked = sum(1 for ip, _, _ in link.calls if ip == "192.168.7.166")
        for _ in range(5):
            clock.now += 5
            f.poll_once()
        self.assertEqual(sum(1 for ip, _, _ in link.calls if ip == "192.168.7.166"), asked)       # 25 seconds later: not asked again
        clock.now += 40
        f.poll_once()
        self.assertEqual(sum(1 for ip, _, _ in link.calls if ip == "192.168.7.166"), asked + 1)   # past the minute: asked once more
        self.assertEqual(sum(1 for ip, _, _ in link.calls if ip == "192.168.7.168"), 7)           # the others were read every time

    def test_a_reply_that_is_not_a_status_page_counts_as_a_failed_reading(self):
        f, _, clock = make({"192.168.7.167": [feed.FetchResult("ok", "<html>login needed</html>")]})
        f.poll_once()
        clock.now += 5
        f.poll_once()
        self.assertEqual(by_key(f.snapshot())["caribbean_roku"]["state"], "no_answer")

    def test_rates_appear_from_the_second_good_reading_and_not_across_a_long_gap(self):
        first = fx.status_xml("site_c")
        second = fx.edit_status(first, {"udp_packet_sent": 34077802 + 5000})
        f, _, clock = make({"192.168.7.166": [feed.FetchResult("ok", first), feed.FetchResult("ok", second)]})
        f.poll_once()
        clock.now += 5
        f.poll_once()
        self.assertEqual(by_key(f.snapshot())["site_c"]["device"]["udp"]["sent_per_s"], 1000.0)
        g, _, clock2 = make({"192.168.7.166": [feed.FetchResult("ok", first), feed.FetchResult("ok", second)]})
        g.poll_once()
        clock2.now += 300
        g.poll_once()
        self.assertIsNone(by_key(g.snapshot())["site_c"]["device"]["udp"]["sent_per_s"])

    def test_the_card_goes_red_when_an_encoder_does_not_answer_and_the_summary_says_how_many_do(self):
        down = feed.FetchResult("unreachable", "", "")
        f, _, clock = make({"192.168.7.168": [down]})
        f.poll_once()
        clock.now += 5
        f.poll_once()
        snap = f.snapshot()
        self.assertEqual(snap["level"], "critical")
        self.assertTrue(snap["summary"].startswith("3 of 4 online"))

    def test_the_sample_number_changes_with_every_good_reading_so_the_page_can_skip_repeats(self):
        f, _, clock = make()
        f.poll_once()
        a = by_key(f.snapshot())["site_c"]["seq"]
        f.snapshot()
        self.assertEqual(by_key(f.snapshot())["site_c"]["seq"], a)
        clock.now += 5
        f.poll_once()
        self.assertEqual(by_key(f.snapshot())["site_c"]["seq"], a + 1)


class SafetyTests(unittest.TestCase):
    def test_nothing_in_the_whole_snapshot_is_secret_unsafe_or_not_json(self):
        f, _, _ = make()
        f.poll_once()
        dump = json.dumps(f.snapshot(), allow_nan=False)
        for needle in ("KEY-MASKED", "rtmp://", "srt://", "not-a-real-password", "admin", "192.168.7.16", "?_=", "<", ">"):
            self.assertNotIn(needle, dump, needle)

    def test_a_hostile_host_name_or_label_is_cut_to_safe_characters_and_a_length(self):
        for hostile in ("rtmp://evil<script>alert(1)</script>.example.com/app/secret", "rtmp://" + "a" * 200 + ".example.com/app/secret", "rtmp://user:pass@" + "b" * 90 + ".example.com:1935/app/secret?key=secret"):
            with self.subTest(hostile[:30]):
                xml = fx.edit_status(fx.status_xml("usa_backup"), {"vi[@id='0']/venc[@id='1']/rtmp_publish_url": hostile})
                out = feed.analyse("usa_backup", feed.parse_status(xml))
                dump = json.dumps(out)
                for needle in ("<", ">", "secret", "user:pass", "key="):
                    self.assertNotIn(needle, dump, needle)
                push = output(out["streams"][0], "rtmp")
                self.assertLessEqual(len(push["where"]), 60)
                self.assertLessEqual(len(push["label"]), 40)
        long_one = feed.analyse("usa_backup", feed.parse_status(fx.edit_status(fx.status_xml("usa_backup"), {"vi[@id='0']/venc[@id='1']/rtmp_publish_url": "rtmp://" + "a" * 200 + ".example.com/app/k"})))
        self.assertEqual(len(output(long_one["streams"][0], "rtmp")["where"]), 60)                     # cut, not dropped
        self.assertEqual(len(output(long_one["streams"][0], "rtmp")["label"]), 40)

    def test_the_login_is_handed_only_to_the_link_and_never_stored_in_what_the_page_gets(self):
        f, link, _ = make()
        f.poll_once()
        self.assertEqual({(user, pw) for _, user, pw in link.calls}, {LOGIN})
        self.assertNotIn(LOGIN[1], repr(f.snapshot()))

    def test_it_only_ever_asks_the_four_fixed_addresses(self):
        f, link, _ = make()
        f.poll_once()
        self.assertEqual({ip for ip, _, _ in link.calls}, {item.ip for item in encoders.ENCODERS})


if __name__ == "__main__":
    unittest.main(verbosity=2)
