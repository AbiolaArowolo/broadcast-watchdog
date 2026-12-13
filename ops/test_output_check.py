# File:         test_output_check.py
# Purpose:      Tests of the output settings check (the unpublished design notes, his choice of 2026-12-08): Core judges the DeckLink output block each playout's sender reports
#               against the agreed table, shows an orange line per difference on the tile (a grey one when the settings are unknown), writes one orange event when a difference
#               starts and one green event when it is fixed, never repeats while it lasts, writes nothing while the playout is in maintenance, and never changes a tile's status,
#               hold or e-mail. Unknown is never wrong and never "fixed".
# Inputs:       The real code (a throwaway database, the golden MAIN heartbeat of edge/tests/fixtures/insta52), the spec's own table, and the dashboard page's own functions run in Node.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/output_check.py, main.py and dashboard.py (loaded the way ops/test_control_wiring.py loads them); Node.
"""Run: python ops/test_output_check.py"""
import copy
import importlib
import json
import re
import shutil
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

OPS = Path(__file__).resolve().parent
sys.path.insert(0, str(OPS))
import test_control_wiring as tcw  # noqa: E402
import test_maintenance_page as tmp  # noqa: E402 -- cuts the page's own functions out of the rendered page

listener = tcw.listener
oc = importlib.import_module("app.output_check")
REPO = OPS.parent
GOLDEN = REPO / "edge" / "tests" / "fixtures" / "insta52" / "payload_sequence.json"
SPEC = REPO / "docs" / "OUTPUT_SETTINGS_CHECK.md"
OUTPUT_TYPES = ("output_setting_wrong", "output_setting_fixed")

# MAIN USA's real settings (the sender's block from the real decklink-output.json of 2026-12-08).
AGREED = {"status": "ok", "enabled": True, "device": "DeckLink Mini Monitor", "connection": "SDI", "video_mode": "1080i60", "video_mode_code": "Hi60",
          "pixel_format": "8-bit YUV 4:2:2", "embedded_audio": True, "audio_channels": 2, "program_format": "HD1080P5994"}


def usa(**changes):
    block = dict(AGREED)
    block.update(changes)
    return block


def car(**changes):
    return usa(**{"device": "DeckLink Duo (1)", **changes})


def site_b(**changes):
    return usa(**{"video_mode": "720p59.94", "video_mode_code": "hp59", **changes})


class JudgeTests(unittest.TestCase):
    """The pure rules: what counts as a difference and how it is said."""

    def test_the_agreed_settings_are_ok_with_no_line(self):
        for endpoint_id, block, siblings in (("MAIN-USA", usa(), [("Caribbean", car())]), ("MAIN-Caribbean", car(), [("USA", usa())]), ("SITE-B", site_b(), [])):
            check = oc.judge(endpoint_id, block, siblings)
            self.assertEqual((check["state"], check["lines"]), ("ok", []), endpoint_id)

    def test_each_difference_is_its_own_plain_line(self):
        cases = (
            ({"device": "DeckLink Duo (2)"}, "Output: device DeckLink Duo (2), expected DeckLink Mini Monitor"),
            ({"enabled": False}, "Output: DeckLink output is switched off"),
            ({"connection": "connection 4"}, "Output: connection 4, expected SDI"),
            ({"connection": "HDMI"}, "Output: connection HDMI, expected SDI"),
            ({"video_mode": "1080p59.94"}, "Output: video mode 1080p59.94, expected 1080i60"),
            ({"video_mode": "mode 7"}, "Output: video mode 7, expected 1080i60"),
            ({"pixel_format": "format 3"}, "Output: pixel format 3, expected 8-bit YUV 4:2:2"),
            ({"embedded_audio": False}, "Output: embedded audio is off, expected on"),
            ({"audio_channels": 8}, "Output: 8 audio channels, expected 2"),
            ({"audio_channels": 1}, "Output: 1 audio channel, expected 2"),        # a count and its noun agree
        )
        for change, line in cases:
            check = oc.judge("MAIN-USA", usa(**change))
            self.assertEqual((check["state"], check["lines"]), ("wrong", [line]), change)

    def test_switched_off_comes_first_and_every_other_difference_still_shows(self):
        check = oc.judge("MAIN-USA", usa(device="DeckLink Duo (2)", enabled=False))
        self.assertEqual(check["lines"], ["Output: DeckLink output is switched off", "Output: device DeckLink Duo (2), expected DeckLink Mini Monitor"])

    def test_the_video_mode_is_judged_against_each_sites_own_row(self):
        self.assertEqual(oc.judge("MAIN-USA", usa(video_mode="1080i59.94"))["lines"], ["Output: video mode 1080i59.94, expected 1080i60"])
        self.assertEqual(oc.judge("SITE-B", site_b(video_mode="1080i60"))["lines"], ["Output: video mode 1080i60, expected 720p59.94"])
        self.assertEqual(oc.judge("MAIN-Caribbean", car(video_mode="720p59.94"))["lines"], ["Output: video mode 720p59.94, expected 1080i60"])

    def test_a_field_the_sender_could_not_fill_is_unknown_never_wrong(self):
        for field in ("enabled", "device", "connection", "video_mode", "pixel_format", "embedded_audio", "audio_channels"):
            block = usa()
            block[field] = None
            self.assertEqual(oc.judge("MAIN-USA", block)["state"], "ok", field)
            del block[field]
            self.assertEqual(oc.judge("MAIN-USA", block)["state"], "ok", field)
        for field, odd in (("enabled", "false"), ("enabled", 0), ("embedded_audio", "off"), ("audio_channels", "8"), ("audio_channels", True),
                           ("device", 5), ("device", ""), ("video_mode", ["x"]), ("connection", {"a": 1})):
            self.assertEqual(oc.judge("MAIN-USA", usa(**{field: odd}))["state"], "ok", (field, odd))

    def test_settings_that_cannot_be_read_are_a_grey_line_never_wrong(self):
        self.assertEqual(oc.judge("MAIN-USA", {"status": "unreadable"}), {"state": "unreadable", "lines": ["Output settings not readable"]})
        self.assertEqual(oc.judge("MAIN-USA", {"status": "missing"}), {"state": "unreadable", "lines": ["Output settings not found"]})
        for odd in ({"status": "later"}, {"enabled": False}, {"status": None}, {"status": "OK", "enabled": False}):
            self.assertEqual(oc.judge("MAIN-USA", odd)["state"], "unreadable", odd)

    def test_no_block_or_no_agreed_row_gives_nothing_at_all(self):
        for endpoint_id, block in (("MAIN-USA", None), ("MAIN-USA", "text"), ("MAIN-USA", ["ok"]), ("BACKUP-USA", usa(device="X")),
                                   ("BACKUP-Caribbean", {"status": "unreadable"}), ("SITE-A", usa()), ("NOT-A-PLAYOUT", usa())):
            self.assertEqual(oc.judge(endpoint_id, block), {"state": "none", "lines": []}, (endpoint_id, block))

    def test_two_channels_on_one_device_is_a_difference_on_both_tiles(self):
        on_mini = car(device="DeckLink Mini Monitor")
        self.assertEqual(oc.judge("MAIN-Caribbean", on_mini, [("USA", usa())])["lines"], [
            "Output: device DeckLink Mini Monitor, expected DeckLink Duo (1)",         # its own line is kept: the clash only adds
            "Output: USA and Caribbean are both set to DeckLink Mini Monitor",
        ])
        self.assertEqual(oc.judge("MAIN-USA", usa(), [("Caribbean", on_mini)]), {"state": "wrong", "lines": ["Output: USA and Caribbean are both set to DeckLink Mini Monitor"]})

    def test_the_clash_is_skipped_when_the_other_side_is_unknown(self):
        for other in ({"status": "unreadable"}, {"status": "missing"}, car(device=None), car(device=""), None, "text"):
            self.assertEqual(oc.judge("MAIN-USA", usa(), [("Caribbean", other)])["state"], "ok", other)

    pass  # a test that needs an unpublished document was removed
class EscalationRuleTests(unittest.TestCase):
    """The 5-minute rule on its own (output_check.escalation): no database, no clock but the one passed in."""

    NOW = datetime(2026, 12, 8, 4, 0, tzinfo=timezone.utc)

    def clock(self, seconds_ago, lines=("Output: DeckLink output is switched off",)):
        return {"since": self.NOW - timedelta(seconds=seconds_ago), "lines": list(lines)}

    def test_nothing_before_five_minutes_and_red_from_five_minutes(self):
        wrong = {"state": "wrong", "lines": ["Output: DeckLink output is switched off"]}
        self.assertIsNone(oc.escalation(wrong, self.clock(oc.ESCALATE_AFTER_SECONDS - 1), self.NOW))
        red = oc.escalation(wrong, self.clock(oc.ESCALATE_AFTER_SECONDS), self.NOW)
        self.assertEqual((red["level"], red["root_cause"], red["email_eligible"]), ("critical", oc.ROOT_CAUSE, True))
        self.assertEqual(red["detail"], "Output settings still wrong after 5 minutes: DeckLink output is switched off")

    def test_fixed_or_never_wrong_is_never_red_and_unknown_keeps_the_stored_lines(self):
        self.assertIsNone(oc.escalation({"state": "ok", "lines": []}, self.clock(900), self.NOW))
        self.assertIsNone(oc.escalation({"state": "wrong", "lines": ["Output: x"]}, None, self.NOW))
        unknown = oc.escalation({"state": "unreadable", "lines": ["Output settings not readable"]}, self.clock(61 * 60), self.NOW)
        self.assertEqual(unknown["detail"], "Output settings still wrong after 61 minutes: DeckLink output is switched off")


def main_payload(usa_block, car_block, top_level=None):
    """The first heartbeat of the golden sequence (the sender's real shape) with the two output blocks set; None leaves a channel's block out (an older sender)."""
    payload = copy.deepcopy(json.loads(GOLDEN.read_text(encoding="utf-8-sig"))[0])
    for instance in payload["instances"]:
        block = usa_block if instance["feed"] == "usa" else car_block
        instance.pop("output", None)
        if block is not None:
            instance["output"] = block
    payload["activity_monitor"] = None   # as the 5.2 sender sends it (Get-ActivityMonitorBlock): it cannot confirm playout, so Core must never hold its alarms
    if top_level is not None:
        payload["output"] = top_level
    return payload


class WiringTests(tcw.Wiring):
    """How main.py uses the rules: the tile, the events, maintenance, and what it must never touch."""

    def setUp(self):
        super().setUp()
        listener.MAINTENANCE.clear()

    def tearDown(self):
        listener.MAINTENANCE.clear()
        super().tearDown()

    def heartbeat(self, payload, source_id="MAIN", interval=10):
        now = datetime.now(timezone.utc).isoformat()
        with listener.db() as conn:
            conn.execute("INSERT OR REPLACE INTO sources (source_id, last_seen_utc, last_payload_json, state, state_changed_utc, expected_interval_seconds) VALUES (?, ?, ?, 'healthy', ?, ?)",
                         (source_id, now, json.dumps(payload), now, interval))

    def evaluate(self):
        now = datetime.now(timezone.utc)
        with listener.db() as conn:
            _sources, _events, endpoints, emails = listener._evaluate_and_sync_locked(conn, now, now.isoformat())
        return {endpoint["endpoint_id"]: endpoint for endpoint in endpoints}, emails

    def output_events(self):
        with listener.db() as conn:
            rows = conn.execute("SELECT event_type, severity, source_id, detail FROM events WHERE event_type IN (?, ?) ORDER BY id", OUTPUT_TYPES).fetchall()
        return [{**dict(row), "detail": json.loads(row["detail"])} for row in rows]

    def maintenance(self, endpoint_id, on):
        stamp = datetime.now(timezone.utc).isoformat()
        listener.MAINTENANCE[endpoint_id] = {"on": on, "since": stamp if on else None, "by": "super user", "changed": stamp}

    def test_agreed_settings_show_no_line_and_write_no_event(self):
        self.heartbeat(main_payload(usa(), car()))
        for _ in range(2):
            endpoints, _emails = self.evaluate()
        self.assertEqual(endpoints["MAIN-USA"]["output_check"], {"state": "ok", "lines": []})
        self.assertIn({"label": "Output", "value": "as agreed"}, endpoints["MAIN-USA"]["diagnostics"])
        self.assertEqual(self.output_events(), [])

    def test_a_difference_is_one_orange_event_and_a_line_and_is_not_repeated_while_it_lasts(self):
        self.heartbeat(main_payload(usa(device="DeckLink Duo (2)"), car()))
        for _ in range(3):
            endpoints, _emails = self.evaluate()
        line = "Output: device DeckLink Duo (2), expected DeckLink Mini Monitor"
        self.assertEqual(endpoints["MAIN-USA"]["output_check"], {"state": "wrong", "lines": [line]})
        self.assertEqual(endpoints["MAIN-Caribbean"]["output_check"]["state"], "ok")
        events = self.output_events()
        self.assertEqual([(e["event_type"], e["severity"], e["source_id"]) for e in events], [("output_setting_wrong", "warning", "MAIN")])
        self.assertEqual((events[0]["detail"]["endpoint_id"], events[0]["detail"]["message"], events[0]["detail"]["lines"]), ("MAIN-USA", "MAIN - USA: " + line, [line]))

    def test_fixing_it_is_one_green_event(self):
        self.heartbeat(main_payload(usa(enabled=False), car()))
        self.evaluate()
        self.heartbeat(main_payload(usa(), car()))
        for _ in range(2):
            self.evaluate()
        events = self.output_events()
        self.assertEqual([(e["event_type"], e["severity"]) for e in events], [("output_setting_wrong", "warning"), ("output_setting_fixed", "info")])
        self.assertEqual(events[1]["detail"]["endpoint_id"], "MAIN-USA")

    def test_a_different_difference_is_announced_and_the_same_one_is_not(self):
        self.heartbeat(main_payload(usa(device="X"), car()))
        self.evaluate()
        self.heartbeat(main_payload(usa(device="X", embedded_audio=False), car()))
        self.evaluate()
        self.evaluate()
        self.assertEqual([e["event_type"] for e in self.output_events()], ["output_setting_wrong", "output_setting_wrong"])

    def test_unknown_holds_the_last_judgement_so_it_is_never_announced_twice_or_fixed(self):
        wrong = usa(device="X")
        for block in (wrong, None, wrong, {"status": "unreadable"}, wrong, {"status": "missing"}):
            self.heartbeat(main_payload(block, car()))
            endpoints, _emails = self.evaluate()
        self.assertEqual(endpoints["MAIN-USA"]["output_check"], {"state": "unreadable", "lines": ["Output settings not found"]})
        self.assertEqual([e["event_type"] for e in self.output_events()], ["output_setting_wrong"])
        self.heartbeat(main_payload(usa(), car()))
        self.evaluate()
        self.assertEqual([e["event_type"] for e in self.output_events()], ["output_setting_wrong", "output_setting_fixed"])

    def test_unknown_between_two_agreed_readings_writes_nothing(self):
        for block in (usa(), {"status": "unreadable"}, None, usa()):
            self.heartbeat(main_payload(block, car()))
            self.evaluate()
        self.assertEqual(self.output_events(), [])

    def test_maintenance_shows_the_line_but_writes_no_event_until_it_ends(self):
        self.maintenance("MAIN-USA", True)
        self.heartbeat(main_payload(usa(enabled=False), car()))
        endpoints, _emails = self.evaluate()
        self.assertEqual(endpoints["MAIN-USA"]["status_level"], "maintenance")
        self.assertEqual(endpoints["MAIN-USA"]["output_check"]["lines"], ["Output: DeckLink output is switched off"])
        self.assertEqual(self.output_events(), [])
        self.maintenance("MAIN-USA", False)
        self.evaluate()
        self.assertEqual([(e["event_type"], e["detail"]["endpoint_id"]) for e in self.output_events()], [("output_setting_wrong", "MAIN-USA")])

    def test_maintenance_freezes_the_stored_state_so_a_fix_during_it_is_told_when_it_ends(self):
        self.heartbeat(main_payload(usa(enabled=False), car()))
        self.evaluate()
        self.maintenance("MAIN-USA", True)
        self.heartbeat(main_payload(usa(), car()))
        self.evaluate()
        self.assertEqual([e["event_type"] for e in self.output_events()], ["output_setting_wrong"])
        self.maintenance("MAIN-USA", False)
        self.evaluate()
        self.assertEqual([e["event_type"] for e in self.output_events()], ["output_setting_wrong", "output_setting_fixed"])

    def test_the_event_reaches_only_its_own_tile(self):
        self.heartbeat(main_payload(usa(device="X"), car()))
        self.evaluate()
        endpoints, _emails = self.evaluate()
        usa_rows = [row["event_type"] for row in endpoints["MAIN-USA"]["recent_events"]]
        car_rows = [row["event_type"] for row in endpoints["MAIN-Caribbean"]["recent_events"]]
        self.assertIn("Output Setting Wrong", usa_rows)
        self.assertNotIn("Output Setting Wrong", car_rows)
        for other in ("BACKUP-USA", "SITE-B", "SITE-A"):
            self.assertNotIn("Output Setting Wrong", [row["event_type"] for row in endpoints[other]["recent_events"]], other)

    def test_the_incident_row_names_the_channel_for_the_difference_and_the_fix(self):
        # The incident list names only the machine ("MAIN: ..."), and MAIN carries two channels, so the row the team reads must say which one.
        self.heartbeat(main_payload(usa(enabled=False), car()))
        self.evaluate()
        self.heartbeat(main_payload(usa(), car()))
        self.evaluate()
        with listener.db() as conn:
            rows = [dict(row) for row in conn.execute("SELECT timestamp_utc, source_id, event_type, severity, detail FROM events WHERE event_type IN (?, ?) ORDER BY id", OUTPUT_TYPES)]
        texts = run_page(["parseJson", "firstText", "eventPhase", "eventSummary", "incidentTextFromEvent"],
                         "return " + json.dumps(rows) + ".map(incidentTextFromEvent);")
        self.assertEqual(len(texts), 2)
        self.assertIn("MAIN - USA: Output: DeckLink output is switched off", texts[0])
        self.assertIn("MAIN - USA: output settings match the agreed assignment again", texts[1])
        for text in texts:
            self.assertNotIn("Caribbean", text)

    def test_a_clash_writes_one_event_per_tile_each_naming_both_channels(self):
        self.heartbeat(main_payload(usa(), car(device="DeckLink Mini Monitor")))
        self.evaluate()
        events = self.output_events()
        self.assertEqual(sorted(e["detail"]["endpoint_id"] for e in events), ["MAIN-Caribbean", "MAIN-USA"])
        for event in events:
            self.assertIn("Output: USA and Caribbean are both set to DeckLink Mini Monitor", event["detail"]["lines"])

    def view(self, endpoints):
        return {endpoint_id: (e["status_level"], e["status_label"], e["root_cause"], e["held"], e["email_eligible"]) for endpoint_id, e in endpoints.items()}

    def age_difference(self, endpoint_id, seconds):
        """Moves a playout's 'wrong since' back in time, as if the difference had lasted that long (the database is the clock the listener reads)."""
        then = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()
        with listener.db() as conn:
            changed = conn.execute("UPDATE output_alerts SET wrong_since_utc = ? WHERE endpoint_id = ?", (then, endpoint_id)).rowcount
        self.assertEqual(changed, 1, "there must be a stored difference to age")

    def critical_events(self):
        with listener.db() as conn:
            rows = conn.execute("SELECT event_type, detail FROM events WHERE event_type IN ('endpoint_critical', 'endpoint_recovered') ORDER BY id").fetchall()
        return [(row["event_type"], json.loads(row["detail"]).get("root_cause")) for row in rows]

    def test_under_five_minutes_status_hold_email_and_push_are_untouched(self):
        self.heartbeat(main_payload(usa(), car()))
        self.evaluate()
        self.heartbeat(main_payload(usa(enabled=False), car()))
        self.evaluate()
        self.age_difference("MAIN-USA", oc.ESCALATE_AFTER_SECONDS - 5)
        endpoints, emails = self.evaluate()
        self.assertEqual(endpoints["MAIN-USA"]["status_level"], "healthy")
        self.assertEqual((emails, tcw.FakeSmtp.sent, self.critical_events()), ([], [], []))

    def test_still_wrong_after_five_minutes_is_red_with_one_email_and_clears_by_itself_when_fixed(self):
        """His rule of 2026-12-08: "after 5 minutes if no changes change to red and the alarm and email"; and the red clears when it is fixed (his choice)."""
        self.heartbeat(main_payload(usa(), car()))
        self.evaluate()
        self.heartbeat(main_payload(usa(enabled=False), car()))
        self.evaluate()
        self.age_difference("MAIN-USA", oc.ESCALATE_AFTER_SECONDS + 1)
        endpoints, emails = self.evaluate()
        tile = endpoints["MAIN-USA"]
        self.assertEqual((tile["status_level"], tile["root_cause"], tile["email_eligible"]), ("critical", oc.ROOT_CAUSE, True))
        self.assertIn("DeckLink output is switched off", tile["status_detail"])
        self.assertEqual([e["endpoint_id"] for e in emails], ["MAIN-USA"])
        self.assertEqual(endpoints["MAIN-Caribbean"]["status_level"], "healthy")          # only its own playout
        _again, emails_again = self.evaluate()
        self.assertEqual(emails_again, [])                                                   # one e-mail per alarm, not one per pass
        self.heartbeat(main_payload(usa(), car()))
        fixed, _emails = self.evaluate()
        self.assertEqual(fixed["MAIN-USA"]["status_level"], "healthy")                     # not held: fixed is cleared
        self.assertEqual(self.critical_events(), [("endpoint_critical", oc.ROOT_CAUSE), ("endpoint_recovered", oc.ROOT_CAUSE)])

    def test_the_red_is_never_held_even_for_a_sender_that_measures_engine_activity(self):
        def with_monitor(payload):
            payload["activity_monitor"] = {"version": 1, "model": "insta52_session_state", "fresh_seconds": 15.0}   # the kind of sender whose alarms ARE held
            return payload
        self.heartbeat(with_monitor(main_payload(usa(enabled=False), car())))
        self.evaluate()
        self.age_difference("MAIN-USA", oc.ESCALATE_AFTER_SECONDS + 1)
        red, _emails = self.evaluate()
        self.assertEqual(red["MAIN-USA"]["status_level"], "critical")
        self.heartbeat(with_monitor(main_payload(usa(), car())))
        fixed, _emails = self.evaluate()
        self.assertEqual((fixed["MAIN-USA"]["status_level"], fixed["MAIN-USA"]["held"]), ("healthy", False))

    def test_a_different_difference_does_not_restart_the_count_and_unreadable_is_not_a_fix(self):
        self.heartbeat(main_payload(usa(enabled=False), car()))
        self.evaluate()
        self.age_difference("MAIN-USA", oc.ESCALATE_AFTER_SECONDS + 1)
        self.heartbeat(main_payload(usa(device="X"), car()))                               # a different wrong setting: still unfixed
        endpoints, _emails = self.evaluate()
        self.assertEqual(endpoints["MAIN-USA"]["status_level"], "critical")
        self.heartbeat(main_payload(usa(status="unreadable"), car()))                      # cannot be read: not a fix
        endpoints, _emails = self.evaluate()
        self.assertEqual(endpoints["MAIN-USA"]["output_check"]["state"], "unreadable")
        self.assertEqual((endpoints["MAIN-USA"]["status_level"], endpoints["MAIN-USA"]["root_cause"]), ("critical", oc.ROOT_CAUSE))

    def test_maintenance_never_goes_red_and_the_count_starts_again_when_it_ends(self):
        self.heartbeat(main_payload(usa(enabled=False), car()))
        self.evaluate()
        self.age_difference("MAIN-USA", oc.ESCALATE_AFTER_SECONDS + 60)
        self.maintenance("MAIN-USA", True)
        endpoints, emails = self.evaluate()
        self.assertEqual((endpoints["MAIN-USA"]["status_level"], emails), ("maintenance", []))
        self.maintenance("MAIN-USA", False)
        endpoints, emails = self.evaluate()
        self.assertEqual((endpoints["MAIN-USA"]["status_level"], emails), ("healthy", []))  # the count restarted when maintenance ended
        self.age_difference("MAIN-USA", oc.ESCALATE_AFTER_SECONDS + 1)
        endpoints, emails = self.evaluate()
        self.assertEqual((endpoints["MAIN-USA"]["status_level"], [e["endpoint_id"] for e in emails]), ("critical", ["MAIN-USA"]))

    def test_a_playout_that_is_already_critical_keeps_its_own_cause(self):
        self.heartbeat(main_payload(usa(enabled=False), car()))
        self.evaluate()
        self.age_difference("MAIN-USA", oc.ESCALATE_AFTER_SECONDS + 1)
        silent = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()      # the heartbeat stopped 15 minutes ago: critical on its own
        with listener.db() as conn:
            conn.execute("UPDATE sources SET last_seen_utc = ? WHERE source_id = 'MAIN'", (silent,))
        endpoints, _emails = self.evaluate()
        self.assertEqual(endpoints["MAIN-USA"]["status_level"], "critical")
        self.assertNotEqual(endpoints["MAIN-USA"]["root_cause"], oc.ROOT_CAUSE)

    def test_status_hold_email_and_push_are_untouched(self):
        self.heartbeat(main_payload(usa(), car()))
        before, _emails = self.evaluate()
        self.heartbeat(main_payload(usa(enabled=False, device="X"), car(device="DeckLink Mini Monitor", embedded_audio=False)))
        after, emails = self.evaluate()
        self.assertEqual(len(self.output_events()), 2)              # the differences really were seen
        self.assertEqual(self.view(after), self.view(before))
        self.assertEqual((emails, tcw.FakeSmtp.sent, self.pushes), ([], [], []))
        # Control: the same comparison DOES notice a real status change, so the equality above means something.
        stopped = main_payload(usa(), car())
        next(i for i in stopped["instances"] if i["feed"] == "usa")["engine_present"] = False
        self.heartbeat(stopped)
        changed, _emails = self.evaluate()
        self.assertNotEqual(self.view(changed)["MAIN-USA"], self.view(before)["MAIN-USA"])

    def site_b_status(self):
        endpoints, _emails = self.evaluate()
        return endpoints["SITE-B"]

    def test_the_five_minute_rule_covers_site_b_too(self):
        """His word of 2026-12-08: the rule is for MAIN and SITE-B. SITE-B is a whole-machine source (top-level block, status partly from its latest event)."""
        payload = {"timestamp": datetime.now(timezone.utc).isoformat(), "expected_interval_seconds": 300, "output": site_b()}
        self.heartbeat(payload, source_id="SITE-B", interval=300)
        self.evaluate()
        self.heartbeat({**payload, "output": site_b(video_mode="1080i60")}, source_id="SITE-B", interval=300)
        self.evaluate()
        self.age_difference("SITE-B", oc.ESCALATE_AFTER_SECONDS + 1)
        red, emails = self.evaluate()
        self.assertEqual((red["SITE-B"]["status_level"], red["SITE-B"]["root_cause"]), ("critical", oc.ROOT_CAUSE))
        self.assertIn("video mode 1080i60, expected 720p59.94", red["SITE-B"]["status_detail"])
        self.assertEqual([e["endpoint_id"] for e in emails], ["SITE-B"])
        self.heartbeat(payload, source_id="SITE-B", interval=300)
        fixed, _emails = self.evaluate()
        self.assertEqual((fixed["SITE-B"]["status_level"], fixed["SITE-B"]["held"]), ("healthy", False))
        self.assertEqual(self.critical_events(), [("endpoint_critical", oc.ROOT_CAUSE), ("endpoint_recovered", oc.ROOT_CAUSE)])

    def test_site_b_reads_its_top_level_block_and_the_event_never_turns_its_tile_yellow(self):
        # SITE-B has no instances: its tile is judged partly from its latest event, so this is where a new event type could leak into a status.
        payload = {"timestamp": datetime.now(timezone.utc).isoformat(), "expected_interval_seconds": 300, "output": site_b()}
        self.heartbeat(payload, source_id="SITE-B", interval=300)
        before = self.site_b_status()
        self.assertEqual(before["output_check"]["state"], "ok")
        self.heartbeat({**payload, "output": site_b(video_mode="1080i60")}, source_id="SITE-B", interval=300)
        after = self.site_b_status()
        self.assertEqual(after["output_check"]["lines"], ["Output: video mode 1080i60, expected 720p59.94"])
        self.assertEqual([e["event_type"] for e in self.output_events()], ["output_setting_wrong"])
        self.assertEqual((after["status_level"], after["root_cause"]), (before["status_level"], before["root_cause"]))
        # Control: without the event types on the internal list, that same warning event WOULD turn the tile yellow.
        saved = set(listener.INTERNAL_STATUS_EVENT_TYPES)
        try:
            listener.INTERNAL_STATUS_EVENT_TYPES.difference_update(OUTPUT_TYPES)
            leaked = self.site_b_status()
        finally:
            listener.INTERNAL_STATUS_EVENT_TYPES.clear()
            listener.INTERNAL_STATUS_EVENT_TYPES.update(saved)
        self.assertNotEqual(leaked["status_level"], before["status_level"])

    def test_a_feed_reads_only_its_own_instance_and_an_older_sender_gives_nothing(self):
        self.heartbeat(main_payload(None, None, top_level=usa(enabled=False)))
        endpoints, _emails = self.evaluate()
        for endpoint_id in ("MAIN-USA", "MAIN-Caribbean"):
            self.assertEqual(endpoints[endpoint_id]["output_check"], {"state": "none", "lines": []}, endpoint_id)
            self.assertIn({"label": "Output", "value": "not reported"}, endpoints[endpoint_id]["diagnostics"])
        self.assertEqual(self.output_events(), [])

    def test_both_event_types_never_drive_a_status(self):
        now = datetime.now(timezone.utc)
        for event_type in OUTPUT_TYPES:
            self.assertIn(event_type, listener.INTERNAL_STATUS_EVENT_TYPES)
            event = {"event_type": event_type, "severity": "warning", "timestamp_utc": now.isoformat(), "detail": "{}"}
            self.assertIsNone(listener._event_status(event, now), event_type)


class HeartbeatRouteTests(tcw.Wiring):
    """The path a real heartbeat takes: posted to the real /heartbeat handler (the same handler Core runs today, main.py being unchanged there since 39e3cec),
    the output blocks are stored as sent and reach the tile and the events."""

    def post(self, payload):
        body = json.dumps({"hostname": "MAIN", **payload}).encode()
        reply = tcw.run(listener.heartbeat(tcw.FakeRequest({"x-watchdog-token": "t"}, body)))
        self.assertEqual(reply.status_code, 200, reply.content)
        return body

    def stored_instances(self):
        with listener.db() as conn:
            row = conn.execute("SELECT last_payload_json FROM sources WHERE source_id = 'MAIN'").fetchone()
        return {instance["feed"]: instance for instance in json.loads(row["last_payload_json"])["instances"]}

    def test_the_blocks_survive_the_handler_and_reach_the_tile_and_the_events(self):
        body = self.post(main_payload(usa(), car()))
        stored = self.stored_instances()
        self.assertEqual((stored["usa"]["output"], stored["caribbean"]["output"]), (usa(), car()))
        self.post(main_payload(usa(enabled=False), car()))
        with listener.db() as conn:
            rows = conn.execute("SELECT event_type, detail FROM events WHERE event_type IN (?, ?)", OUTPUT_TYPES).fetchall()
        self.assertEqual([(row["event_type"], json.loads(row["detail"])["endpoint_id"]) for row in rows], [("output_setting_wrong", "MAIN-USA")])
        # The two blocks add about half a kilobyte; the heartbeat with them stays far inside the handler's size limit.
        self.assertLess(len(body), listener.MAX_BODY_BYTES // 8, len(body))


PAGE_STUBS = tmp.STUBS + r"""
var incidentList = el("div");
function coreTimestamp(value) { return String(value); }
function incidentTextFromEvent(event) { return event.event_type; }
"""


def run_page(names, body):
    binary = shutil.which("node")
    if not binary:
        raise AssertionError("Node is not installed: the page cannot be run, which is a failure and not a skip")
    program = PAGE_STUBS + "\n" + "\n".join(tmp.function_source(name) for name in names) + "\nconsole.log(JSON.stringify((function () {\n" + body + "\n})()));"
    done = subprocess.run([binary, "-"], input=program, capture_output=True, text=True, timeout=60, encoding="utf-8")
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


WRONG_EVENT = {"event_type": "output_setting_wrong", "severity": "warning", "source_id": "MAIN", "timestamp_utc": "2026-12-08T10:00:00+00:00",
               "detail": json.dumps({"endpoint_id": "MAIN-USA", "message": "Output: DeckLink output is switched off"})}
FIXED_EVENT = {**WRONG_EVENT, "event_type": "output_setting_fixed", "severity": "info", "timestamp_utc": "2026-12-08T10:05:00+00:00"}


class PageTests(unittest.TestCase):
    """What the team sees: the line on the tile and the colours in the incident list, from the page's own functions."""

    def test_the_tile_line_is_orange_for_a_difference_grey_for_unknown_and_absent_otherwise(self):
        got = run_page(["outputLine"], """return [
            outputLine({state:"wrong", lines:["Output: device X, expected DeckLink Mini Monitor", "Output: embedded audio is off, expected on"]}),
            outputLine({state:"unreadable", lines:["Output settings not readable"]}),
            outputLine({state:"ok", lines:[]}), outputLine({state:"none", lines:[]}), outputLine(null), outputLine("text"), outputLine({state:"wrong"})];""")
        self.assertEqual(got[0], {"text": "Output: device X, expected DeckLink Mini Monitor\nOutput: embedded audio is off, expected on", "cls": "now-output is-wrong", "hidden": False})
        self.assertEqual(got[1], {"text": "Output settings not readable", "cls": "now-output is-unknown", "hidden": False})
        for hidden in got[2:]:
            self.assertEqual(hidden, {"text": "", "cls": "now-output", "hidden": True})

    def test_the_backend_check_reaches_the_tile_state(self):
        got = run_page(["badgeClassForLevel", "statusClass", "endpointStateFromBackend"],
                       'return [endpointStateFromBackend({endpoint_id:"MAIN-USA", status_level:"healthy", output_check:{state:"wrong", lines:["Output: x"]}}).output,'
                       ' endpointStateFromBackend({endpoint_id:"MAIN-USA", status_level:"healthy"}).output];')
        self.assertEqual(got, [{"state": "wrong", "lines": ["Output: x"]}, None])

    def test_the_tile_builds_and_updates_the_line(self):
        self.assertIn('el("div", "", "now-output")', tmp.function_source("createTile"))
        self.assertIn("outputLine(state.output)", tmp.function_source("updateTile"))

    def test_the_incident_list_shows_the_difference_orange_and_the_fix_green_and_nothing_else_changes(self):
        plain_warning = {"event_type": "transition_stuck", "severity": "warning", "source_id": "SITE-B", "timestamp_utc": "2026-12-08T09:00:00+00:00", "detail": "{}"}
        plain_info = {"event_type": "heartbeat_recovered", "severity": "info", "source_id": "MAIN", "timestamp_utc": "2026-12-08T09:01:00+00:00", "detail": "{}"}
        names = ["parseJson", "eventPhase", "eventIsActive", "eventIsFailureLike", "statusClass", "incidentLevel", "incidentClass", "incidentWanted", "renderIncidentFeed"]
        got = run_page(names, "renderIncidentFeed([], {recent_events:" + json.dumps([FIXED_EVENT, WRONG_EVENT, plain_warning, plain_info]) + "});"
                       "return incidentList.kids.map(function (kid) { return kid.cls; });")
        self.assertEqual(got, ["incident-entry tone-output-fixed", "incident-entry tone-output-wrong", "incident-entry status-warning"])
        page = tmp.PAGE
        self.assertIn(".incident-entry.tone-output-wrong { border-left-color:var(--orange); }", page)
        self.assertIn(".incident-entry.tone-output-fixed { border-left-color:var(--green); }", page)
        self.assertIn(".now-output.is-wrong { color:var(--orange); }", page)
        self.assertIn(".now-output.is-unknown { color:var(--muted); }", page)

    def test_a_fix_alone_does_not_hide_a_playout_that_is_not_healthy(self):
        names = ["parseJson", "eventPhase", "eventIsActive", "eventIsFailureLike", "statusClass", "incidentLevel", "incidentClass", "incidentWanted", "renderIncidentFeed"]
        state = {"endpoint": {"label": "SITE-B"}, "status": {"level": "critical", "root_cause": "Player Not Running", "detail": "down"}, "source": {"last_seen_utc": "x"}}
        got = run_page(names, "renderIncidentFeed([" + json.dumps(state) + "], {recent_events:" + json.dumps([FIXED_EVENT]) + "});"
                       "return incidentList.kids.map(function (kid) { return kid.cls; });")
        self.assertEqual(got, ["incident-entry tone-output-fixed", "incident-entry status-critical"])


def strip_state(label, level, output):
    return {"endpoint": {"label": label}, "status": {"level": level}, "output": output}


STRIP_STUBS = r"""
globalThis.outputStrip = el("div"); outputStrip.hidden = true; outputStrip.textContent = "";
globalThis.overviewMain = { classes: {}, classList: { toggle: function (name, on) { overviewMain.classes[name] = !!on; } } };
"""


class TopStripTests(unittest.TestCase):
    """His request of 2026-12-08: the difference also shows at the top of the screen, as an orange strip under the status banner, so the person on duty sees it.
    Real differences only (grey unknowns stay on the tile), playouts in maintenance left out, a red alarm never hides it, no sound, no e-mail, no status change."""

    def test_each_real_difference_is_one_line_named_by_playout_and_unknown_and_maintenance_are_left_out(self):
        states = [
            strip_state("MAIN-Caribbean", "healthy", {"state": "wrong", "lines": ["Output: video mode 1080p29.97, expected 1080i60"]}),
            strip_state("MAIN-USA", "critical", {"state": "wrong", "lines": ["Output: DeckLink output is switched off", "Output: embedded audio is off, expected on"]}),
            strip_state("SITE-B", "healthy", {"state": "unreadable", "lines": ["Output settings not readable"]}),
            strip_state("BACKUP-USA", "maintenance", {"state": "wrong", "lines": ["Output: device X, expected DeckLink Mini Monitor"]}),
            strip_state("SITE-A", "healthy", {"state": "ok", "lines": []}),
            strip_state("BACKUP-Caribbean", "healthy", None),
        ]
        got = run_page(["outputStripLines"], "return outputStripLines(" + json.dumps(states) + ");")
        self.assertEqual(got, ["MAIN-Caribbean: video mode 1080p29.97, expected 1080i60",
                               "MAIN-USA: DeckLink output is switched off",
                               "MAIN-USA: embedded audio is off, expected on"])

    def test_the_strip_is_hidden_when_nothing_differs_and_counts_in_plain_words_when_something_does(self):
        one = [strip_state("MAIN-Caribbean", "healthy", {"state": "wrong", "lines": ["Output: video mode 1080p29.97, expected 1080i60"]})]
        two = one + [strip_state("MAIN-USA", "healthy", {"state": "wrong", "lines": ["Output: DeckLink output is switched off"]})]
        none = [strip_state("MAIN-USA", "healthy", {"state": "ok", "lines": []})]
        names = ["uiNoun", "uiPlural", "outputStripLines", "renderOutputStrip"]
        body = STRIP_STUBS + """
            function look() { return { hidden: outputStrip.hidden, roomMade: !!overviewMain.classes["has-output"],
                                        kids: outputStrip.kids.map(function (kid) { return [kid.cls, kid.text]; }) }; }
            var seen = [];
            renderOutputStrip(%s); seen.push(look());
            outputStrip.kids = []; renderOutputStrip(%s); seen.push(look());
            outputStrip.kids = []; renderOutputStrip(%s); seen.push(look());
            return seen;""" % (json.dumps(one), json.dumps(two), json.dumps(none))
        got = run_page(names, body)
        self.assertEqual(got[0], {"hidden": False, "roomMade": True, "kids": [["output-strip-title", "1 output setting is wrong"],
                                                                             ["output-strip-line", "MAIN-Caribbean: video mode 1080p29.97, expected 1080i60"]]})
        self.assertEqual(got[1]["kids"][0], ["output-strip-title", "2 output settings are wrong"])
        self.assertEqual(len(got[1]["kids"]), 3)
        self.assertEqual(got[2], {"hidden": True, "roomMade": False, "kids": []})

    def test_the_page_places_the_strip_under_the_banner_on_both_pages_and_draws_it_on_every_snapshot(self):
        page = tmp.PAGE
        banner_at = page.index('<div id="banner" class="banner"')
        strip_at = page.index('<div id="output-strip" class="output-strip" role="status" aria-live="polite" hidden></div>')
        counters_at = page.index('<section id="counters" class="counters"')
        self.assertTrue(banner_at < strip_at < counters_at, "the strip sits between the status banner and the counters, inside the part the topology page keeps")
        self.assertIn("renderOutputStrip(states);", tmp.function_source("renderAll"))
        self.assertIn(".output-strip[hidden] { display:none; }", page)
        self.assertIn(".overview-main.has-output { grid-template-rows:auto auto minmax(0, 1fr); }", page)
        self.assertIn("body.is-blind .output-strip", page)   # stale data is dimmed like every other piece of state

    def test_the_strip_makes_no_sound_and_changes_no_status(self):
        source = tmp.function_source("renderOutputStrip") + tmp.function_source("outputStripLines")
        for word in ("siren", "Siren", "audio", "Audio", "play(", "statusClass"):
            self.assertNotIn(word, source)
        self.assertIsNone(re.search(r"status\.level\s*=(?!=)", source), "the strip may read a status but never set one")


if __name__ == "__main__":
    unittest.main(verbosity=1)
