# File:         test_now_playing_individual.py
# Purpose:      Tests of the owner's rule for the playout bars (the unpublished design notes, 2026-11-19): EACH PLAYER IS REPORTED INDIVIDUALLY, from the clip it says it is playing and the timing it says it has,
#               and never compared with, corrected by or hidden because of another player (his words: "dont focus on the clips to coincide, only focus on the exact clips playing on each player to be
#               reported on the dashboard individually"). Also the per-player wording of a clip whose length is known but whose start is not (SITE-B after a detector restart mid-clip). The page
#               function is run for real in Node.
# Inputs:       Made-up heartbeats through the listener's real endpoint builder; the dashboard page text; Node for the page script. No network.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/main.py and dashboard.py; ops/test_control_wiring.py, ops/test_staff_critical.py, ops/test_staff_pages.py.
"""Run: python ops/test_now_playing_individual.py"""
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_control_wiring as tcw  # noqa: E402
import test_staff_critical as tsc  # noqa: E402
import test_staff_pages as tsp  # noqa: E402

listener = tcw.listener
PAGE = tsc.DASH_PAGE
TITLE = "R_Delogatum Pasesujuk Hed 2.mp4"
NOW = datetime(2026, 11, 18, 19, 40, 0, tzinfo=timezone.utc)


def source(source_id, instances, seen_ago=2.0):
    stamp = NOW - timedelta(seconds=seen_ago)
    payload = {"hostname": source_id, "timestamp": stamp.isoformat().replace("+00:00", "Z"), "expected_interval_seconds": 10, "instances": instances}
    return {"source_id": source_id, "last_seen_utc": stamp.isoformat(), "last_payload_json": json.dumps(payload), "expected_interval_seconds": 10, "state": "healthy"}


def playing(feed, filename, elapsed, duration, estimated=False):
    started = NOW - timedelta(seconds=elapsed + 2.0)
    item = {"filename": filename, "duration_s": duration, "started_utc": started.isoformat().replace("+00:00", "Z")}
    if estimated:
        item.update(result="Block schedule (estimated)", estimated=True, duration="")
    return {"feed": feed, "now_playing": item, "pause_monitoring_model": "media_read_activity", "pause_quiet": False, "pause_quiet_age_seconds": 0}


def shown(sources):
    return {snap["endpoint_id"]: snap["now_playing"] for snap in listener._endpoint_snapshots(sources, [], NOW)}


class EachPlayerIsItsOwnTests(unittest.TestCase):
    def test_two_players_on_the_same_clip_at_positions_53_minutes_apart_are_each_shown_exactly_as_they_report(self):
        # The case from the live system on 2026-11-19: MAIN's schedule estimate said 25 minutes in, BACKUP's own log said 1 hour 18 minutes in, same clip, same length.
        result = shown([source("MAIN", [playing("usa", TITLE, 1504.9, 7259.2, estimated=True)]), source("BACKUP-SERVER", [playing("usa", TITLE, 4708.0, 7259.2)])])
        main, backup = result["MAIN-USA"], result["BACKUP-USA"]
        self.assertAlmostEqual(main["elapsed_s"], 1504.9 + 2.0 + 2.0, delta=3)               # MAIN's own estimate, untouched (its bar says "~ ... est.")
        self.assertAlmostEqual(backup["elapsed_s"], 4708.0 + 2.0 + 2.0, delta=3)             # BACKUP's own reading, untouched
        self.assertEqual((main["title"], backup["title"]), (TITLE, TITLE))
        self.assertTrue(main["estimated"])
        self.assertFalse(backup["estimated"])
        for block in (main, backup):
            self.assertNotIn("position_unconfirmed", block)
            self.assertNotIn("unconfirmed_gap_s", block)

    def test_each_player_names_its_own_clip_and_the_other_players_clip_never_leaks_in(self):
        result = shown([source("MAIN", [playing("usa", "C_BOFU RI WETU Wut 1.mp4", 2162.0, 3532.5, estimated=True), playing("caribbean", "C_Fah.mp4", 3038.0, 5905.0)]),
                        source("BACKUP-SERVER", [playing("usa", "R_Likuvume Zat Luzemoliv 113.mp4", 1793.0, 7196.1), playing("caribbean", "NOTAW LUZIC.mp4", 49.0, 71.0)])])
        self.assertEqual({key: value["title"] for key, value in result.items() if key not in ("SITE-A", "SITE-B")},
                         {"MAIN-USA": "C_BOFU RI WETU Wut 1.mp4", "MAIN-Caribbean": "C_Fah.mp4", "BACKUP-USA": "R_Likuvume Zat Luzemoliv 113.mp4", "BACKUP-Caribbean": "NOTAW LUZIC.mp4"})

    def test_changing_one_player_changes_nothing_about_any_other(self):
        base = [source("MAIN", [playing("usa", TITLE, 1504.9, 7259.2, estimated=True)]), source("BACKUP-SERVER", [playing("usa", TITLE, 4708.0, 7259.2)])]
        before = shown(base)
        moved = [base[0], source("BACKUP-SERVER", [playing("usa", "A completely different clip.mp4", 10.0, 90.0)])]
        after = shown(moved)
        self.assertEqual(after["MAIN-USA"], before["MAIN-USA"])                               # MAIN does not move when BACKUP's clip changes
        self.assertNotEqual(after["BACKUP-USA"], before["BACKUP-USA"])

    def test_the_listener_has_no_cross_player_check_left(self):
        for name in ("_confirm_estimates", "UNCONFIRMED_AFTER_SECONDS", "SIBLING_FRESH_SECONDS", "_feed_of"):
            self.assertFalse(hasattr(listener, name), name)
        self.assertNotIn("Position unconfirmed", PAGE)
        self.assertNotIn("position_unconfirmed", PAGE)


# ---- The page: what one player's own bar says --------------------------------------------------------------------------------------------------------
def paint(now_playing, level="ok", blind=False, timing=None):
    """Runs the page's own paintProgress and returns [class name, width, text, title]."""
    state = {"status": {"level": level}, "nowPlaying": now_playing}
    timing = timing if timing is not None else {"elapsed": now_playing.get("elapsed_s"), "duration": now_playing.get("duration_s"), "stale": False, "paused": False}
    code = tsp.function_body(PAGE, "positionText") + "\n" + tsp.function_body(PAGE, "paintProgress") + f"\nvar uiState = {{blind: {str(blind).lower()}}};"
    call = (f"(function () {{ var parts = {{wrap: {{className: ''}}, fill: {{style: {{}}}}, time: {{title: '', textContent: ''}}, base: 'now-progress'}}; "
            f"paintProgress(parts, {json.dumps(state)}, {json.dumps(timing)}); return [parts.wrap.className, parts.fill.style.width, parts.time.textContent, parts.time.title]; }})()")
    return tsc.node_eval(code, [call])[0]


class BarWordsTests(unittest.TestCase):
    def test_a_clip_with_a_length_but_no_start_shows_the_length_and_says_the_start_is_not_reported(self):
        out = paint({"title": "C_BOFU RI WETU Wut 1.mp4", "elapsed_s": None, "duration_s": 3532.48})
        self.assertEqual((out[0], out[1], out[2]), ("now-progress is-unknown", "0.0%", "Length 58:52, start not reported"))

    def test_nothing_known_still_says_length_not_reported(self):
        out = paint({"title": "R_ZEPO.mp4", "elapsed_s": None, "duration_s": None})
        self.assertEqual((out[0], out[2]), ("now-progress is-unknown", "Length not reported"))

    def test_a_file_the_sender_did_not_name_says_no_file_reported_and_not_a_length(self):
        out = paint({"title": "Not reported by sender", "missing": True, "elapsed_s": None, "duration_s": 3000})
        self.assertEqual(out[2], "No file reported")

    def test_an_estimate_is_drawn_as_that_with_its_own_tilde_and_est_and_nothing_hides_it(self):
        estimated = paint({"title": TITLE, "elapsed_s": 303, "duration_s": 1602, "estimated": True}, timing={"elapsed": 303, "duration": 1602, "stale": False, "paused": False})
        self.assertEqual((estimated[0], estimated[1], estimated[2]), ("now-progress is-live is-estimated", "18.9%", "~5:03 / 26:42 est."))
        self.assertIn("Estimated from Insta's block schedule", estimated[3])

    def test_the_ordinary_bars_are_exactly_as_before(self):
        live = paint({"title": TITLE, "elapsed_s": 303, "duration_s": 1602}, timing={"elapsed": 303, "duration": 1602, "stale": False, "paused": False})
        self.assertEqual((live[0], live[1], live[2]), ("now-progress is-live", "18.9%", "5:03 / 26:42"))
        suspect = paint({"title": TITLE, "elapsed_s": None, "duration_s": None, "timing_suspect": True})
        self.assertEqual(suspect[2], "Start time looks wrong")
        off = paint({"title": TITLE, "elapsed_s": 5, "duration_s": 9}, level="critical")
        self.assertEqual((off[0], off[2]), ("now-progress is-off", "Off air"))

    def test_a_suspect_start_wins_over_the_length_only_wording(self):
        out = paint({"title": TITLE, "elapsed_s": None, "duration_s": 3000, "timing_suspect": True})
        self.assertEqual(out[2], "Start time looks wrong")


if __name__ == "__main__":
    unittest.main(verbosity=2)
