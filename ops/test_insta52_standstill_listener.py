# File:         test_insta52_standstill_listener.py
# Purpose:      The standstill events MAIN's sender posts (the unpublished design notes section 10) run through Core's OWN code: are they recognised (an unrecognised event name is a silent
#               no-alarm), do they reach the right tile, do they climb the 45 s yellow and 60 s red ladder at the right moments, and does the closing event clear them.
#               The events are not typed in here: a PowerShell scenario drives the sender's real planner and sender code (the same functions the loop calls) and its output is what
#               is fed to Core, so the two sides cannot drift apart unseen.
# Inputs:       edge/main/insta_heartbeat_sender.ps1, run in Windows PowerShell. No network.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: core-listener/app/main.py (through ops/test_control_wiring.py), powershell.exe.
"""Run: python ops/test_insta52_standstill_listener.py"""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_control_wiring as tcw  # noqa: E402

listener = tcw.listener
REPO = Path(__file__).resolve().parent.parent
SENDER = REPO / "edge" / "main" / "insta_heartbeat_sender.ps1"
T0 = datetime(2026, 12, 10, 1, 0, 0, tzinfo=timezone.utc)

# One scenario, run through the sender's real code: usa freezes at T+0 and is fixed at T+130; caribbean pauses at T+20 for 40 s. Every 10 s the sender is given the verdict
# the detector would give (a fault that is as old as the time since it began), as the loop does.
SCENARIO = r'''
$ErrorActionPreference = "Stop"
. "__SENDER__" -StateDir "__STATE__" -Insta52Root "__STATE__\unused"
function Write-Log { param([string]$Message) }
$script:Insta52Open = @{}
$script:Insta52OpenPath = $null
$t0 = [datetime]::new(2026, 12, 10, 1, 0, 0, [DateTimeKind]::Utc)
$out = New-Object System.Collections.ArrayList
$script:clock = $t0
$poster = { param($type, $detail) [void]$out.Add([ordered]@{ at = $script:clock.ToString("o"); type = $type; detail = $detail }); $true }
function Verdict($v, $type, $cause, $age) { return [ordered]@{ verdict = $v; type = $type; cause = $cause; age_s = $age; reason = "x" } }
for ($s = 0; $s -le 150; $s += 10) {
    $script:clock = $t0.AddSeconds($s)
    $verdicts = [ordered]@{}
    if ($s -lt 130) { $verdicts["usa"] = Verdict "fault" "playout_frozen" "position_still" $s } else { $verdicts["usa"] = Verdict "ok" "" "" 0 }
    if ($s -ge 20 -and $s -lt 60) { $verdicts["caribbean"] = Verdict "fault" "playout_paused" "paused" ($s - 20) } else { $verdicts["caribbean"] = Verdict "ok" "" "" 0 }
    Invoke-Insta52Events -Verdicts $verdicts -NowUtc $script:clock -Poster $poster
}
ConvertTo-Json -InputObject @($out) -Depth 6
'''


def run_scenario():
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "scenario.ps1"
        text = SCENARIO.replace("__SENDER__", str(SENDER)).replace("__STATE__", tmp)
        script.write_text(text, encoding="utf-8-sig")
        done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)], capture_output=True, text=True, timeout=120)
    if done.returncode != 0:
        raise RuntimeError(done.stdout + done.stderr)
    return json.loads(done.stdout)


def as_event(posted: dict) -> dict:
    """The row Core stores for one POST /event from MAIN (the handler stores the detail as JSON text and stamps the arrival time)."""
    return {"source_id": "MAIN", "event_type": posted["type"], "severity": "warning", "detail": json.dumps(posted["detail"]),
            "timestamp_utc": datetime.fromisoformat(posted["at"].replace("Z", "+00:00")).isoformat()}


def endpoint(endpoint_id: str) -> dict:
    return next(e for e in listener.PLAYOUT_ENDPOINTS if e["endpoint_id"] == endpoint_id)


class StandstillThroughCoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.posted = run_scenario()
        cls.usa = [p for p in cls.posted if p["detail"]["feed"] == "usa"]
        cls.car = [p for p in cls.posted if p["detail"]["feed"] == "caribbean"]

    def status_at(self, posted: dict, seconds_after_post: float):
        event = as_event(posted)
        now = datetime.fromisoformat(event["timestamp_utc"]) + timedelta(seconds=seconds_after_post)
        return listener._event_status(event, now)

    def test_the_sender_posts_the_open_the_refreshes_and_the_close(self):
        phases = [p["detail"]["phase"] for p in self.usa]
        self.assertEqual(phases[0], "ongoing")
        self.assertEqual(phases[-1], "end")
        self.assertEqual(phases.count("end"), 1, "one close, no stray ones")
        ongoing = [p["detail"]["ongoing_s"] for p in self.usa if p["detail"]["phase"] == "ongoing"]
        self.assertEqual(ongoing, [20, 50, 80, 110], "first post once the fault is 15 s old, then every 30 s, with its real age")
        self.assertEqual(self.usa[-1]["detail"]["duration_s"], 130)
        self.assertEqual([p["detail"]["phase"] for p in self.car], ["ongoing", "end"], "a 40 s pause: opened once it was 15 s old (at 35 s of fault), closed when it ended")

    def test_every_event_carries_what_core_needs_to_find_the_tile(self):
        for posted in self.posted:
            self.assertIn(posted["detail"]["feed"], ("usa", "caribbean"))
            self.assertEqual(posted["type"] in ("playout_frozen", "playout_paused"), True)

    def test_the_ladder_first_post_is_silent_then_yellow_at_45_then_red_at_60(self):
        first, second, third = self.usa[0], self.usa[1], self.usa[2]
        self.assertIsNone(self.status_at(first, 1), "20 s of fault: below the yellow line, nothing on the tile")
        yellow = self.status_at(second, 1)
        self.assertEqual(yellow["level"], "warning", "50 s of fault: yellow")
        red = self.status_at(third, 1)
        self.assertEqual(red["level"], "critical", "80 s of fault: red")
        self.assertIn("Playout Frozen", red["root_cause"])

    def test_the_close_clears_the_tile(self):
        self.assertIsNone(self.status_at(self.usa[-1], 0))
        self.assertIsNone(self.status_at(self.car[-1], 0))

    def test_a_marker_nobody_refreshes_fades_to_unconfirmed_not_to_red_forever(self):
        # The sender died after the third post: Core must not hold red for hours.
        late = self.status_at(self.usa[2], 200)
        self.assertEqual(late["label"], "Unconfirmed")
        self.assertFalse(late["email_eligible"])

    def test_every_event_name_the_sender_can_post_is_recognised_by_core(self):
        # An event name Core does not know is a silent no-alarm. These are all the types and causes get_Insta52Verdict can produce.
        for name, cause in (("playout_paused", "paused"), ("playout_frozen", "position_still"), ("playout_frozen", "state_not_saved"),
                            ("playout_not_advancing", "stopped"), ("playout_not_advancing", "overrun")):
            event = {"source_id": "MAIN", "event_type": name, "severity": "warning", "timestamp_utc": T0.isoformat(),
                     "detail": json.dumps({"phase": "ongoing", "ongoing_s": 70, "feed": "usa", "cause": cause})}
            status = listener._event_status(event, T0)
            self.assertIsNotNone(status, f"{name}/{cause} is not recognised")
            self.assertEqual(status["level"], "critical", f"{name}/{cause} at 70 s of fault is red")

    def test_the_event_lands_on_its_own_tile_only(self):
        usa_event, car_event = as_event(self.usa[0]), as_event(self.car[0])
        self.assertTrue(listener._event_matches_endpoint(usa_event, endpoint("MAIN-USA")))
        self.assertFalse(listener._event_matches_endpoint(usa_event, endpoint("MAIN-Caribbean")))
        self.assertTrue(listener._event_matches_endpoint(car_event, endpoint("MAIN-Caribbean")))
        self.assertFalse(listener._event_matches_endpoint(car_event, endpoint("MAIN-USA")))
        self.assertFalse(listener._event_matches_endpoint(usa_event, endpoint("BACKUP-USA")), "another machine's tile is never touched")

    def test_a_red_from_these_events_is_not_held_after_they_close(self):
        # MAIN's 5.2 sender sends no activity_monitor, so the hold (red until the edge confirms steady playout) does not apply: the red ends with the close.
        critical = {"level": "critical", "label": "Critical Alarm", "root_cause": "Playout Frozen > 60s"}
        cleared = {"level": "ok", "label": "OK", "root_cause": ""}
        stored = {"alert_level": "critical", "root_cause": "Playout Frozen > 60s"}
        payload_without_monitor = {"hostname": "MAIN", "instances": []}
        result, held = listener._apply_hold(endpoint("MAIN-USA"), cleared, stored, payload_without_monitor, None)
        self.assertFalse(held)
        self.assertEqual(result["level"], "ok")
        self.assertEqual(critical["level"], "critical")


if __name__ == "__main__":
    unittest.main(verbosity=2)
