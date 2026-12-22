"""Tests for edge/main/insta_audio_log_cleanup.ps1, MAIN's 7-day delete of Insta 5.2's decklink-audio.log (approved by the owner, 2026-12-08).

The script runs for real in powershell.exe against a throw-away folder tree shaped like Insta's. Open handles are real Windows handles:
Python's open() shares read and write but not delete, the same refusal a delete meets while Insta's File.AppendAllText is mid-append.
Skipped, loudly, where PowerShell is not available.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "edge" / "main" / "insta_audio_log_cleanup.ps1"
SENDER = REPO_ROOT / "edge" / "main" / "insta_heartbeat_sender.ps1"
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
ONE_MB = 1024 * 1024


@unittest.skipUnless(POWERSHELL and os.name == "nt", "PowerShell on Windows is needed to run the cleaner")
class AudioLogCleanupTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="audiolog-"))
        self.diagnostics = self.folder / "Insta Playout" / "Diagnostics"
        self.diagnostics.mkdir(parents=True)
        self.target = self.diagnostics / "decklink-audio.log"
        self.state = self.folder / "state" / "audio_log_cleanup_state.json"
        self.log = self.folder / "logs" / "audio_log_cleanup.jsonl"

    def tearDown(self):
        junction = self.folder / "Insta Playout" / "Diagnostics"
        if self._is_junction(junction):
            os.rmdir(junction)                   # remove the junction itself, never what it points at
        shutil.rmtree(self.folder, ignore_errors=True)

    @staticmethod
    def _is_junction(path: Path) -> bool:
        try:
            return bool(os.lstat(path).st_file_attributes & 0x400)   # FILE_ATTRIBUTE_REPARSE_POINT
        except OSError:
            return False

    def write_log(self, size=ONE_MB, path=None):
        path = path or self.target
        path.write_bytes(b"WriteAudioSamplesSync requested=1024 written=508 HRESULT=0x00000000\n" * (size // 70 + 1))
        return path.stat().st_size

    def record_delete(self, days_ago: float):
        self.state.parent.mkdir(parents=True, exist_ok=True)
        when = datetime.now(timezone.utc) - timedelta(days=days_ago)
        self.state.write_text(json.dumps({"last_delete_utc": when.isoformat(), "bytes_deleted": 1}), encoding="utf-8")

    def run_cleaner(self, *extra, target=None):
        args = [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT), "-Target", str(target or self.target),
                "-State", str(self.state), "-Log", str(self.log), "-InstaProcessName", "no-such-process-here", *extra]
        done = subprocess.run(args, capture_output=True, text=True, timeout=120)
        lines = [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines() if x.strip()] if self.log.exists() else []
        return done.returncode, (lines[-1] if lines else None), len(lines), done.stderr

    # -- the delete and its record -----------------------------------------------------------------------------------------------------

    def test_the_first_run_deletes_the_log_permanently_and_records_it(self):
        size = self.write_log()
        code, line, count, err = self.run_cleaner()
        self.assertEqual(code, 0, err)
        self.assertFalse(self.target.exists())
        self.assertEqual((line["outcome"], line["bytes_deleted"], line["attempts"], count), ("deleted", size, 1, 1))
        self.assertIs(line["insta_running"], False)
        self.assertIsNone(line["new_log_seen"])                # Insta not running: nothing to wait for
        record = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(record["last_delete_utc"], line["last_delete_utc"])

    def test_a_second_run_inside_the_seven_days_leaves_the_new_log_alone(self):
        self.write_log()
        self.run_cleaner()
        self.write_log()                                       # Insta started a new log
        code, line, count, err = self.run_cleaner()
        self.assertEqual((code, line["outcome"], count), (0, "not_due", 2), err)
        self.assertTrue(self.target.exists())

    def test_its_own_record_decides_not_the_files_dates(self):
        # File tunnelling: a log re-created within 15 s of the delete keeps the OLD creation date, so a 30-day-old date proves nothing.
        self.write_log()
        old = time.time() - 30 * 86400
        os.utime(self.target, (old, old))
        self.record_delete(days_ago=1)
        code, line, _, err = self.run_cleaner()
        self.assertEqual((code, line["outcome"]), (0, "not_due"), err)
        self.assertTrue(self.target.exists())

    def test_after_seven_days_it_deletes_again(self):
        self.write_log()
        self.record_delete(days_ago=7.01)
        code, line, _, err = self.run_cleaner()
        self.assertEqual((code, line["outcome"]), (0, "deleted"), err)
        self.assertFalse(self.target.exists())

    def test_the_seventh_daily_run_deletes_though_it_starts_a_little_early(self):
        # The task runs at one time each day, so on day 7 it can start seconds before (an hour, when the clocks change) a full 7 days.
        for short_of_seven in (5 / 86400, 1 / 24):
            self.write_log()
            self.record_delete(days_ago=7 - short_of_seven)
            code, line, _, err = self.run_cleaner()
            self.assertEqual((code, line["outcome"]), (0, "deleted"), err)

    def test_the_sixth_daily_run_still_leaves_the_log_alone(self):
        self.write_log()
        self.record_delete(days_ago=6.01)
        code, line, _, err = self.run_cleaner()
        self.assertEqual((code, line["outcome"]), (0, "not_due"), err)
        self.assertTrue(self.target.exists())

    def test_force_deletes_even_when_not_due(self):
        self.write_log()
        self.record_delete(days_ago=1)
        code, line, _, err = self.run_cleaner("-Force")
        self.assertEqual((code, line["outcome"], line["forced"]), (0, "deleted", True), err)

    def test_nothing_there_is_logged_and_leaves_no_record(self):
        code, line, _, err = self.run_cleaner()
        self.assertEqual((code, line["outcome"]), (0, "absent"), err)
        self.assertFalse(self.state.exists())

    # -- refusals: it deletes this one file and nothing else -------------------------------------------------------------------------

    def test_it_refuses_any_other_file_in_the_folder(self):
        other = self.diagnostics / "dispatcher-stalls.log"
        self.write_log(path=other)
        code, line, _, err = self.run_cleaner(target=other)
        self.assertEqual((code, line["outcome"]), (2, "refused"), err)
        self.assertTrue(other.exists())

    def test_it_refuses_the_right_name_in_the_wrong_folders(self):
        for wrong in (self.folder / "Insta Playout" / "Logs" / "decklink-audio.log", self.folder / "Other" / "Diagnostics" / "decklink-audio.log"):
            with self.subTest(wrong=str(wrong)):
                wrong.parent.mkdir(parents=True, exist_ok=True)
                self.write_log(path=wrong)
                code, line, _, err = self.run_cleaner(target=wrong)
                self.assertEqual((code, line["outcome"]), (2, "refused"), err)
                self.assertTrue(wrong.exists())

    def test_it_refuses_a_folder_named_like_the_log(self):
        self.target.mkdir()
        code, line, _, err = self.run_cleaner()
        self.assertEqual((code, line["outcome"]), (2, "refused"), err)
        self.assertTrue(self.target.is_dir())

    def test_it_refuses_a_diagnostics_folder_that_is_a_junction_and_never_touches_what_it_points_at(self):
        elsewhere = self.folder / "elsewhere"
        elsewhere.mkdir()
        precious = elsewhere / "decklink-audio.log"
        self.write_log(path=precious)
        shutil.rmtree(self.diagnostics)
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(self.diagnostics), str(elsewhere)], capture_output=True, text=True)
        self.assertEqual(made.returncode, 0, made.stdout + made.stderr)
        code, line, _, err = self.run_cleaner()
        self.assertEqual((code, line["outcome"]), (2, "refused"), err)
        self.assertIn("reparse point", line["reason"])
        self.assertTrue(precious.exists())
        os.rmdir(self.diagnostics)                              # the junction only

    # -- Insta appending at the moment of the delete ------------------------------------------------------------------------------------

    def hold_open(self, seconds: float, started: threading.Event):
        with open(self.target, "ab") as handle:                 # shares read and write, not delete: a delete now meets a sharing violation
            started.set()
            time.sleep(seconds)
            handle.flush()

    def test_a_file_held_open_briefly_is_retried_then_deleted(self):
        self.write_log()
        started = threading.Event()
        # Held for 6 s from before PowerShell even starts (its start-up alone can take seconds under load), with a 20 s retry window.
        holder = threading.Thread(target=self.hold_open, args=(6.0, started))
        holder.start()
        started.wait(5)
        code, line, _, err = self.run_cleaner("-RetryAttempts", "400")
        holder.join()
        self.assertEqual((code, line["outcome"]), (0, "deleted"), err)
        self.assertGreater(line["attempts"], 1)
        self.assertFalse(self.target.exists())

    def test_a_file_held_open_too_long_fails_and_writes_no_record(self):
        self.write_log()
        started = threading.Event()
        holder = threading.Thread(target=self.hold_open, args=(8.0, started))    # held well past a 0.5 s retry window
        holder.start()
        started.wait(5)
        code, line, _, err = self.run_cleaner("-RetryAttempts", "10")
        holder.join()
        self.assertEqual((code, line["outcome"]), (1, "failed"), err)
        self.assertTrue(self.target.exists())
        self.assertFalse(self.state.exists())                   # no record, so tomorrow's run tries again

    def test_with_insta_running_it_waits_to_see_a_new_log(self):
        # The python running this test stands in for InstaPlayout.exe; a thread re-creates the log as Insta's next append would.
        self.write_log()

        def recreate_after_delete():
            deadline = time.time() + 30
            while self.target.exists() and time.time() < deadline:
                time.sleep(0.05)
            time.sleep(0.5)
            self.target.write_bytes(b"WriteAudioSamplesSync requested=1024 written=1024 HRESULT=0x00000000\n")

        writer = threading.Thread(target=recreate_after_delete)
        writer.start()
        args = [POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT), "-Target", str(self.target),
                "-State", str(self.state), "-Log", str(self.log), "-InstaProcessName", Path(sys.executable).stem]
        done = subprocess.run(args, capture_output=True, text=True, timeout=120)
        writer.join()
        line = json.loads(self.log.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((done.returncode, line["outcome"], line["insta_running"], line["new_log_seen"]), (0, "deleted", True, True), done.stderr)

    # -- scope -------------------------------------------------------------------------------------------------------------------------

    def test_the_cleaner_is_the_only_code_on_main_that_deletes_and_it_deletes_in_one_place(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("[int]$RetryAttempts = 40,", text)                          # SITE-B's window by default: 40 x 50 ms, about 2 s
        self.assertIn("[int]$RetryDelayMs = 50", text)
        self.assertEqual(text.count("[System.IO.File]::Delete("), 1)
        self.assertNotIn("Remove-Item", text)
        self.assertNotIn("decklink-audio", SENDER.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
