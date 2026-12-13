# File:         test_encoder_reports.py
# Purpose:      Tests of the readings the studio PCs (MAIN and BACKUP-SERVER) send inside their heartbeat (the unpublished design notes part 8) and what the listener makes of them: the
#               report is checked, each reading is understood by the very same rules as Core's own, two PCs reading in turn make one card, the four states are worked out from how
#               recent a reading is, and nothing hostile, old or out of order can change the card.
# Inputs:       The four masked real replies (ops/encoder_status_fixtures), made-up reports built from them. No network.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/encoder_feed.py; ops/encoder_fixtures.py.
"""Run: python ops/test_encoder_reports.py"""
import importlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import encoder_fixtures as fx  # noqa: E402

feed = importlib.import_module("app.encoder_feed")
encoders = fx.encoders
KEYS = ("site_c", "usa_roku", "caribbean_roku", "usa_backup")


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def good(n, key, age=1.0, **edits):
    xml = fx.edit_status(fx.status_xml(key), edits) if edits else fx.status_xml(key)
    return {"n": n, "ok": True, "age_seconds": age, "xml": xml}


def bad(n, reason="unreachable", age=1.0):
    return {"n": n, "ok": False, "age_seconds": age, "reason": reason}


def report(units):
    return {"version": 1, "units": units}


def everything(n, age=1.0):
    return report({key: good(n, key, age) for key in KEYS})


def make():
    clock = Clock()
    return feed.Reports(monotonic=clock), clock


def by_key(snapshot):
    return {card["key"]: card for card in snapshot["encoders"]}


# ---- 1. Checking a report ----------------------------------------------------------------------------------------------------------------------------
class ParseReportTests(unittest.TestCase):
    def test_a_good_report_is_taken_unit_by_unit(self):
        parsed = feed.parse_report(everything(7, 2.5))
        self.assertEqual(sorted(parsed), sorted(KEYS))
        self.assertEqual((parsed["site_c"]["n"], parsed["site_c"]["ok"], parsed["site_c"]["age"]), (7, True, 2.5))

    def test_only_the_four_fixed_encoders_are_ever_taken_and_anything_else_is_dropped(self):
        units = {**everything(1)["units"], "evil": good(1, "site_c"), "../etc": good(1, "site_c"), "": good(1, "site_c")}
        self.assertEqual(sorted(feed.parse_report(report(units))), sorted(KEYS))

    def test_a_report_that_is_not_a_report_gives_nothing_and_never_an_error(self):
        for raw in (None, "text", 5, [], {}, {"units": []}, {"units": "x"}, {"version": 1}, {"units": {"site_c": "x"}}, {"units": {"site_c": None}}):
            with self.subTest(raw):
                self.assertEqual(feed.parse_report(raw), {})

    def test_a_unit_with_wrong_types_or_out_of_range_numbers_is_dropped_alone(self):
        units = {"site_c": good(1, "site_c"), "usa_roku": {**good(2, "usa_roku"), "n": "2"}, "caribbean_roku": {**good(3, "caribbean_roku"), "age_seconds": -5},
                 "usa_backup": {**good(4, "usa_backup"), "age_seconds": 100000}}
        self.assertEqual(sorted(feed.parse_report(report(units))), ["site_c"])

    def test_a_reply_too_big_or_not_xml_is_a_failure_unit_never_a_reading(self):
        big = {**good(1, "site_c"), "xml": "<status>" + "<x>1</x>" * 100000 + "</status>"}
        parsed = feed.parse_report(report({"site_c": big, "usa_roku": {**good(1, "usa_roku"), "xml": 5}}))
        self.assertEqual(parsed["site_c"]["ok"], False)
        self.assertEqual(parsed["usa_roku"]["ok"], False)

    def test_the_reason_is_cut_to_safe_plain_text(self):
        parsed = feed.parse_report(report({"site_c": bad(1, "a <script>alert(1)</script> reason " + "x" * 200)}))
        self.assertLessEqual(len(parsed["site_c"]["reason"]), 40)
        self.assertNotIn("<", parsed["site_c"]["reason"])


# ---- 2. The card made from the PCs' readings ----------------------------------------------------------------------------------------------------------
class SnapshotTests(unittest.TestCase):
    def test_before_any_report_there_is_nothing_to_show(self):
        r, _ = make()
        self.assertIsNone(r.snapshot())

    def test_a_full_report_makes_the_same_card_cores_own_reading_makes_marked_as_read_by_the_pcs(self):
        r, _ = make()
        self.assertEqual(r.ingest("MAIN", everything(1)), 4)
        snap = r.snapshot()
        self.assertEqual(snap["summary"], "4 of 4 online, 5 of 8 pushes connected (read by the studio PCs)")
        self.assertEqual((snap["via"], snap["level"]), ("pcs", "warning"))
        self.assertEqual([c["title"] for c in snap["encoders"]], ["Site C encoder", "USA Roku encoder", "Caribbean Roku encoder", "Backup encoder"])
        own = feed.analyse("site_c", feed.parse_status(fx.status_xml("site_c")))
        card = by_key(snap)["site_c"]
        for field in ("streams", "inputs", "problems", "zixi", "headline", "device"):
            self.assertEqual(card[field], own[field], field)
        self.assertEqual(card["state"], "online")

    def test_a_reading_stays_live_for_forty_five_seconds_and_then_the_encoder_is_unknown_not_down(self):
        # 45 seconds, not 20 (2026-11-18): MAIN's heartbeat can be 18 seconds old before its next one (its own cycle is longer than the backup PC's) and the reading inside is up to 5 seconds older,
        # so 20 seconds flipped the standby's card between "read by the studio PCs" and "via Core". 45 seconds also rides over one missed copy to the standby.
        r, clock = make()
        r.ingest("MAIN", everything(1))
        clock.now += 44
        self.assertEqual(by_key(r.snapshot())["site_c"]["state"], "online")
        clock.now += 3
        card = by_key(r.snapshot())["site_c"]
        self.assertEqual((card["state"], card["word"], card["level"], card["stale"], card["headline"]), ("unknown", "UNKNOWN", "nodata", True, "No report from the studio PCs"))
        self.assertGreaterEqual(card["age_s"], 47)
        self.assertEqual(card["streams"][0]["label"], "Input 1 main")                       # the last numbers are kept, marked old

    def test_a_pc_that_says_it_cannot_reach_an_encoder_makes_that_one_no_answer_and_only_that_one(self):
        r, _ = make()
        r.ingest("MAIN", report({"site_c": good(1, "site_c"), "usa_roku": bad(1), "caribbean_roku": good(1, "caribbean_roku"), "usa_backup": good(1, "usa_backup")}))
        cards = by_key(r.snapshot())
        self.assertEqual([cards[k]["state"] for k in KEYS], ["online", "no_answer", "online", "online"])
        r2, clock = make()
        r2.ingest("MAIN", report({key: bad(1) for key in KEYS}))
        snap = r2.snapshot()
        self.assertEqual({c["state"] for c in snap["encoders"]}, {"no_answer"})
        self.assertEqual({c["level"] for c in snap["encoders"]}, {"critical"})
        self.assertEqual(snap["level"], "critical")

    def test_one_pc_failing_does_not_hide_that_the_other_pc_can_read_it(self):
        r, _ = make()
        r.ingest("MAIN", report({"usa_roku": bad(1)}))
        r.ingest("BACKUP-SERVER", report({"usa_roku": good(1, "usa_roku")}))
        self.assertEqual(by_key(r.snapshot())["usa_roku"]["state"], "online")                 # a good reading newer than the failure wins

    def test_a_refused_login_is_said_as_such(self):
        r, _ = make()
        r.ingest("MAIN", report({"site_c": bad(1, "login refused")}))
        card = by_key(r.snapshot())["site_c"]
        self.assertEqual((card["state"], card["word"], card["level"]), ("login_refused", "LOGIN REFUSED", "warning"))

    def test_when_the_pcs_go_silent_after_a_failure_it_is_unknown_not_still_down(self):
        r, clock = make()
        r.ingest("MAIN", report({"site_c": bad(1)}))
        clock.now += 50
        self.assertEqual(by_key(r.snapshot())["site_c"]["state"], "unknown")


# ---- 3. Two PCs, repeats, old and out-of-order readings -----------------------------------------------------------------------------------------------------
class SourcesTests(unittest.TestCase):
    def test_the_same_reading_sent_twice_counts_once(self):
        r, _ = make()
        r.ingest("MAIN", everything(5))
        seq = by_key(r.snapshot())["site_c"]["seq"]
        self.assertEqual(r.ingest("MAIN", everything(5)), 0)
        self.assertEqual(by_key(r.snapshot())["site_c"]["seq"], seq)

    def test_two_pcs_reading_in_turn_make_one_card_and_the_rates_come_from_whichever_reading_came_before(self):
        r, clock = make()
        r.ingest("MAIN", report({"site_c": good(1, "site_c", 0.5)}))
        clock.now += 5
        r.ingest("BACKUP-SERVER", report({"site_c": good(1, "site_c", 0.5, udp_packet_sent=34077802 + 5000)}))
        card = by_key(r.snapshot())["site_c"]
        self.assertEqual(card["device"]["udp"]["sent_per_s"], 1000.0)
        self.assertEqual(card["seq"], 2)

    def test_a_reading_older_than_the_one_already_held_is_ignored(self):
        r, clock = make()
        clock.now += 20
        r.ingest("MAIN", report({"site_c": good(1, "site_c", 1.0, cpuusage=11)}))
        r.ingest("BACKUP-SERVER", report({"site_c": good(1, "site_c", 15.0, cpuusage=99)}))     # read 15 seconds ago, arrived now: older than what is held
        self.assertEqual(by_key(r.snapshot())["site_c"]["device"]["cpu_pct"], 11)

    def test_a_sender_that_restarts_and_counts_from_one_again_is_still_heard(self):
        r, clock = make()
        r.ingest("MAIN", everything(900))
        clock.now += 5
        self.assertEqual(r.ingest("MAIN", everything(1)), 4)

    def test_a_hostile_reading_changes_nothing(self):
        r, clock = make()
        r.ingest("MAIN", everything(1))
        before = json.dumps(r.snapshot(), sort_keys=True)
        clock.now += 1
        r.ingest("MAIN", report({"site_c": {"n": 2, "ok": True, "age_seconds": 0.5, "xml": "<!DOCTYPE s [<!ENTITY a 'b'>]><status/>"}}))
        card = by_key(r.snapshot())["site_c"]
        self.assertEqual(card["streams"][0]["label"], "Input 1 main")                         # the numbers it already had are still there
        self.assertNotIn("DOCTYPE", json.dumps(r.snapshot()))

    def test_nothing_secret_nothing_unsafe_and_strict_json_in_what_is_sent_on(self):
        r, _ = make()
        r.ingest("MAIN", everything(1))
        dump = json.dumps(r.snapshot(), allow_nan=False)
        for needle in ("KEY-MASKED", "rtmp://", "srt://", "192.168.7.16", "<", ">", "?_="):
            self.assertNotIn(needle, dump, needle)


if __name__ == "__main__":
    unittest.main(verbosity=2)
