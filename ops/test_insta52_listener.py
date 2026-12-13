# File:         test_insta52_listener.py
# Purpose:      The Insta 5.2.0 heartbeats MAIN's sender produces (the unpublished design notes), run through Core's OWN code: the pause marks it stores, the now-playing bar it draws and
#               the Player Down judgement. The heartbeats are the golden file edge/tests/Test-Insta52.ps1 proves the sender still produces from the real MAIN files of 2026-12-07,
#               so the two tests together pin the sender to the listener without either side guessing the other's shape.
# Inputs:       edge/tests/fixtures/insta52/payload_sequence.json (USA plays, pauses 30 s with Insta still saving, resumes; Caribbean plays throughout).
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/main.py (through ops/test_control_wiring.py). No network.
"""Run: python ops/test_insta52_listener.py"""
import copy
import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_control_wiring as tcw  # noqa: E402

listener = tcw.listener
REPO = Path(__file__).resolve().parent.parent
GOLDEN = REPO / "edge" / "tests" / "fixtures" / "insta52" / "payload_sequence.json"

# The true clip positions behind the golden file. Each heartbeat is sent 2 s after a save; USA's position stops at +20 s from the third save to the sixth (a 30 s pause) and moves
# again from the seventh. Positions in seconds into the clip at the moment each heartbeat was sent.
USA_START_POS = 172.8380641
USA_TRUE = [USA_START_POS + 2, USA_START_POS + 12, USA_START_POS + 20, USA_START_POS + 20, USA_START_POS + 20, USA_START_POS + 20, USA_START_POS + 32, USA_START_POS + 42]
USA_PAUSE_STARTED_AT_STEP = 2       # the save that first shows the position standing still
CAR_TRUE = [3101.2017504 + 10 * k + 2 for k in range(8)]
TOLERANCE_S = 1.5


def parse(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def run_through_core(sequence):
    """What Core would draw for each heartbeat: stored with its pause marks (against the previous one), then timed at the moment it arrives."""
    previous = None
    drawn = []
    for step in sequence:
        payload = listener._with_pause_marks(copy.deepcopy(step), previous)
        now = parse(payload["timestamp"])
        source = {"source_id": "MAIN", "last_seen_utc": now.isoformat()}
        row = {}
        for instance in payload["instances"]:
            row[instance["feed"]] = listener._now_playing_timing(payload, instance, instance.get("now_playing"), source, now)
        drawn.append(row)
        previous = payload
    return drawn


class GoldenSequenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sequence = json.loads(GOLDEN.read_text(encoding="utf-8-sig"))
        cls.drawn = run_through_core(cls.sequence)

    def test_the_golden_file_is_the_eight_heartbeat_pause_story(self):
        self.assertEqual(len(self.sequence), 8)
        for step in self.sequence:
            self.assertEqual({i["feed"] for i in step["instances"]}, {"usa", "caribbean"}, "only USA and Caribbean: Insta 3 and 4 never give readings")

    def test_caribbean_bar_matches_the_true_position_all_the_way(self):
        for k, row in enumerate(self.drawn):
            with self.subTest(step=k):
                self.assertAlmostEqual(row["caribbean"]["elapsed_s"], CAR_TRUE[k], delta=TOLERANCE_S)
                self.assertFalse(row["caribbean"]["timing_suspect"])
                self.assertEqual(row["caribbean"]["timing_corrected_hours"], 0, "the start is in UTC, like the heartbeat's own timestamp: no hour repair")

    def test_usa_bar_is_right_while_playing_and_after_the_pause(self):
        for k in (0, 1, 6, 7):
            with self.subTest(step=k):
                self.assertAlmostEqual(self.drawn[k]["usa"]["elapsed_s"], USA_TRUE[k], delta=TOLERANCE_S)
                self.assertFalse(self.drawn[k]["usa"]["paused"])
                self.assertEqual(self.drawn[k]["usa"]["timing_corrected_hours"], 0)

    def test_usa_bar_stands_still_once_core_counts_the_pause(self):
        """Core counts a quiet spell as a pause from 15 s (PAUSE_MIN_SECONDS). From then on the bar must sit at the true position: the held start minus Core's own pause count."""
        for k in (4, 5):
            with self.subTest(step=k):
                self.assertTrue(self.drawn[k]["usa"]["paused"])
                self.assertAlmostEqual(self.drawn[k]["usa"]["elapsed_s"], USA_TRUE[k], delta=TOLERANCE_S)

    def test_a_pause_under_fifteen_seconds_is_not_yet_taken_off_which_is_cores_own_rule(self):
        # Steps 2 and 3 are 2 s and 12 s into the pause: Core does not count those yet, so the bar runs on by exactly that much. Pinned so a change on either side shows up here.
        for k, into_pause in ((2, 2.0), (3, 12.0)):
            with self.subTest(step=k):
                self.assertFalse(self.drawn[k]["usa"]["paused"])
                self.assertAlmostEqual(self.drawn[k]["usa"]["elapsed_s"], USA_TRUE[k] + into_pause, delta=TOLERANCE_S)

    def test_the_resumed_item_gets_a_new_key_so_the_old_pause_count_is_not_taken_off_twice(self):
        before = self.sequence[5]["instances"][0]["now_playing"]["started_utc"]
        after = self.sequence[6]["instances"][0]["now_playing"]["started_utc"]
        self.assertEqual((parse(after) - parse(before)).total_seconds(), 30.0, "the start moved on by the 30 s pause")
        stored = listener._with_pause_marks(copy.deepcopy(self.sequence[6]), listener._with_pause_marks(copy.deepcopy(self.sequence[5]), None))
        self.assertEqual(stored["_pause"]["usa"]["closed_s"], 0.0)
        self.assertEqual(stored["_pause"]["usa"]["open_s"], 0.0)

    def test_running_insta_is_not_player_down(self):
        for step in self.sequence:
            self.assertFalse(listener._feed_is_down(step, "usa"))
            self.assertFalse(listener._feed_is_down(step, "caribbean"))

    def test_engine_present_false_is_player_down_and_null_is_not(self):
        down = copy.deepcopy(self.sequence[0])
        down["instances"][0]["engine_present"] = False
        self.assertTrue(listener._feed_is_down(down, "usa"), "a closed Insta is Player Down")
        unknown = copy.deepcopy(self.sequence[0])
        unknown["instances"][0]["engine_present"] = None
        self.assertFalse(listener._feed_is_down(unknown, "usa"), "the counting rule's 'unknown' must never raise Player Down")
        gone = copy.deepcopy(self.sequence[0])
        gone["instances"] = [i for i in gone["instances"] if i["feed"] != "usa"]
        self.assertTrue(listener._feed_is_down(gone, "usa"), "a feed missing from the heartbeat is still Player Down")

    def test_no_freeze_alarm_is_confirmed_before_the_supervised_pause_test(self):
        for step in self.sequence:
            for instance in step["instances"]:
                self.assertIs(instance["advance_alarm_confirmed"], False)
                self.assertNotIn("launcher_present", instance)


class ControlsThatMustFail(unittest.TestCase):
    """A check never seen failing proves nothing. Each of these breaks the golden file the way a wrong sender would, and shows the checks above would catch it."""

    @classmethod
    def setUpClass(cls):
        cls.sequence = json.loads(GOLDEN.read_text(encoding="utf-8-sig"))

    def test_a_start_one_hour_out_is_caught(self):
        broken = copy.deepcopy(self.sequence)
        for step in broken:
            np = step["instances"][1]["now_playing"]
            np["started_utc"] = (parse(np["started_utc"]) + timedelta(hours=1)).isoformat()
        row = run_through_core(broken)[0]["caribbean"]
        self.assertTrue(row["timing_suspect"] or row["timing_corrected_hours"] != 0 or abs((row["elapsed_s"] or 0) - CAR_TRUE[0]) > TOLERANCE_S)

    def test_a_start_that_slides_during_the_pause_would_take_the_pause_off_twice(self):
        # What the latch prevents: working the start out afresh at every save (saved time minus position) while Insta keeps saving during a pause.
        broken = copy.deepcopy(self.sequence)
        for k in range(2, 6):
            instance = broken[k]["instances"][0]
            saved = parse(instance["state_saved_utc"])
            instance["now_playing"]["started_utc"] = (saved - timedelta(seconds=USA_START_POS + 20)).isoformat()
        drawn = run_through_core(broken)
        self.assertGreater(abs(drawn[5]["usa"]["elapsed_s"] - USA_TRUE[5]), 10.0, "a sliding start puts the paused bar out by the pause count")


if __name__ == "__main__":
    unittest.main(verbosity=2)
