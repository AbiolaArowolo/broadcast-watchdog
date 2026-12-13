"""Tests for ops/live_state.py: the one-call live re-read behind the Freshness Rule. Run: python ops/test_live_state.py"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_state as ls  # noqa: E402

READ = "2026-12-07T22:10:00+00:00"


def status(**over):
    """A /status shaped like Core's (2026-12-07): one MAIN feed held red in maintenance, SITE-B healthy, and the events list."""
    main_payload = {"instances": [{"feed": "usa", "now_playing": {"filename": "R_BOFU RI WETU Wut 3.mp4"}}, {"feed": "caribbean", "now_playing": {}}]}
    base = {
        "clock": {"server_time_utc": READ},
        "sources": [{"source_id": "MAIN", "last_payload_json": json.dumps(main_payload)},
                    {"source_id": "SITE-B", "last_payload_json": json.dumps({"current_item": "C_VOP NAVUBOCO WUT.8.mp4"})}],
        "endpoints": [
            {"endpoint_id": "MAIN-USA", "source_id": "MAIN", "kind": "feed", "feed": "usa", "status_level": "critical", "status_label": "Critical Alarm",
             "root_cause": "Engine Halted", "held": True, "maintenance": {"by": "someone@example.com", "since": READ}, "last_seen_utc": "2026-12-07T22:09:55+00:00"},
            {"endpoint_id": "SITE-B", "source_id": "SITE-B", "kind": "source", "status_level": "healthy", "status_label": "Healthy",
             "root_cause": "Normal", "held": False, "maintenance": None, "last_seen_utc": "2026-12-07T22:09:30+00:00"},
        ],
        "recent_events": [
            {"timestamp_utc": "2026-12-07T21:34:45+00:00", "event_type": "endpoint_recovered", "source_id": "SITE-B",
             "detail": json.dumps({"endpoint": "SITE-B", "root_cause": "Player Not Running"})},
            {"timestamp_utc": "2026-12-07T21:30:00+00:00", "event_type": "maintenance_off", "source_id": "MAIN",
             "detail": json.dumps({"endpoint": "MAIN - USA", "by": "someone@example.com"})},
            {"timestamp_utc": "2026-12-07T13:42:51+00:00", "event_type": "endpoint_critical", "source_id": "MAIN", "detail": json.dumps({"endpoint": "MAIN - USA"})},
            {"timestamp_utc": "2026-12-07T22:00:00+00:00", "event_type": "heartbeat_lost", "source_id": "MAIN", "detail": "x"},
        ],
    }
    base.update(over)
    return base


class LiveStateTests(unittest.TestCase):
    def test_one_line_per_playout_with_what_a_report_needs(self):
        lines = ls.format_report(ls.compact(status()), "Core")
        self.assertEqual(lines[0], "Core live state, read 2026-12-07 22:10:00 UTC")
        usa = next(line for line in lines if "MAIN-USA" in line)
        self.assertIn("critical Critical Alarm (HELD) - Engine Halted | IN MAINTENANCE", usa)
        self.assertIn("seen 5s ago", usa)
        self.assertIn("R_BOFU RI WETU Wut 3.mp4", usa)
        site_b = next(line for line in lines if "SITE-B" in line and "live state" not in line and "recovered" not in line)
        self.assertIn("healthy Healthy | seen 30s ago | C_VOP NAVUBOCO WUT.8.mp4", site_b)
        self.assertNotIn("Normal", site_b)                       # the cause is shown only when there is one

    def test_only_the_last_hours_alarm_and_maintenance_events(self):
        lines = ls.format_report(ls.compact(status()), "Core")
        events = [line for line in lines if line.startswith("  2") or line.startswith("  1")]
        self.assertEqual(events, ["  21:34:45 endpoint_recovered SITE-B (Player Not Running)", "  21:30:00 maintenance_off MAIN - USA"])

    def test_no_maintenance_name_or_payload_leaves_core(self):
        text = json.dumps(ls.compact(status()))
        self.assertNotIn("someone@example.com", text)            # the 'by' name is never copied (control: it IS in the input)
        self.assertIn("someone@example.com", json.dumps(status()))
        self.assertNotIn("instances", text)

    def test_unknown_is_shown_as_unknown_never_as_fine(self):
        odd = status(clock={}, endpoints=[{"endpoint_id": "MAIN-USA", "source_id": "MAIN", "kind": "feed", "feed": "usa"}])
        lines = ls.format_report(ls.compact(odd), "Core")
        self.assertEqual(lines[0], "Core live state, read at an UNKNOWN time")
        self.assertIn("UNKNOWN", lines[1])
        self.assertIn("seen: never or unknown", lines[1])
        self.assertEqual(lines[-1], "  alarm and maintenance events in the last hour: none")
        broken = status(sources=[{"source_id": "MAIN", "last_payload_json": "{not json"}])
        self.assertTrue(ls.format_report(ls.compact(broken), "Core"))   # a broken payload never crashes the read

    def test_the_code_sent_to_core_is_the_tested_function(self):
        self.assertIn("def compact(status: dict) -> dict:", ls.CONTAINER_CODE)
        self.assertIn("X-Watchdog-Token", ls.CONTAINER_CODE)
        namespace = {}
        exec(ls.CONTAINER_CODE.split("req = urllib.request.Request")[0], namespace)   # the function part runs on its own, as it must in the container
        self.assertEqual(namespace["compact"](status()), ls.compact(status()))

    def test_unreadable_is_exit_1(self):
        original = ls.read_core
        ls.read_core = lambda: None
        try:
            self.assertEqual(ls.main([]), 1)
        finally:
            ls.read_core = original


if __name__ == "__main__":
    unittest.main()
