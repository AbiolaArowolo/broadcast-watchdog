# File:         test_run_all_tests.py
# Purpose:      Tests of ops/run_all_tests.py, the one-command local test gate. It decides whether a merge is safe while GitHub CI is off, so it must never say PASS by mistake: a failing file, a file that
#               runs too long, an empty folder and a file that prints strange characters are each checked, using small throwaway test files in a temporary folder (the real suite is never run here).
# Inputs:       Nothing outside the temporary folders this file makes.
# Outputs:      Printed unittest results; exit code 1 if anything fails.
# Dependencies: ops/run_all_tests.py, the standard library.
"""Run: python ops/test_run_all_tests.py"""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_all_tests as gate  # noqa: E402

PASSING = 'print("Ran 3 tests in 0.010s")\nprint("OK")\n'
FAILING = 'print("line one")\nprint("FAIL: test_something")\nraise SystemExit(1)\n'
SLOW = "import time\ntime.sleep(30)\n"
FLAKY = 'from pathlib import Path\nmarker = Path(__file__).with_name("seen.txt")\nif marker.exists():\n    raise SystemExit(0)\nmarker.write_text("1")\nraise SystemExit(1)\n'      # fails the first time it is run, passes after
STRANGE = "print(chr(233) + chr(0x2014) + chr(0x00a7))\nprint('Ran 1 test in 0.001s')\n"


class FolderCase(unittest.TestCase):
    """A throwaway repo-shaped folder: <temp>/ops/<files>, so the runner's 'run from the folder above' rule has somewhere to go."""
    def make(self, files: dict) -> Path:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        ops = Path(holder.name) / "ops"
        ops.mkdir()
        for name, text in files.items():
            (ops / name).write_text(text, encoding="utf-8")
        return ops


class DiscoveryTests(FolderCase):
    def test_only_test_files_are_found_in_name_order(self):
        ops = self.make({"test_b.py": PASSING, "test_a.py": PASSING, "helper.py": PASSING, "notes.txt": "x"})
        self.assertEqual([p.name for p in gate.discover(ops)], ["test_a.py", "test_b.py"])

    def test_only_keeps_the_files_whose_name_holds_the_text(self):
        ops = self.make({"test_matrix_logic.py": PASSING, "test_zixi_feed.py": PASSING})
        self.assertEqual([p.name for p in gate.discover(ops, "zixi")], ["test_zixi_feed.py"])
        self.assertEqual(gate.discover(ops, "no-such-part"), [])


class RunOneTests(FolderCase):
    def test_a_file_that_exits_zero_is_a_pass_and_keeps_its_ran_line(self):
        ops = self.make({"test_ok.py": PASSING})
        result = gate.run_one(ops / "test_ok.py", 30)
        self.assertEqual((result["status"], result["ran"]), ("PASS", "Ran 3 tests in 0.010s"))

    def test_a_file_that_exits_nonzero_is_a_fail_and_shows_the_end_of_its_output(self):
        ops = self.make({"test_bad.py": FAILING})
        result = gate.run_one(ops / "test_bad.py", 30)
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("FAIL: test_something", gate.report(result))

    def test_a_file_that_runs_too_long_is_a_timeout_not_a_pass(self):
        ops = self.make({"test_slow.py": SLOW})
        result = gate.run_one(ops / "test_slow.py", 1)
        self.assertEqual(result["status"], "TIMEOUT")
        self.assertIn("no answer after 1 s", gate.report(result))

    def test_strange_characters_in_the_output_do_not_crash_the_runner(self):
        ops = self.make({"test_odd.py": STRANGE})
        self.assertEqual(gate.run_one(ops / "test_odd.py", 30)["status"], "PASS")

    def test_a_file_that_prints_nothing_still_passes_on_its_exit_code(self):
        ops = self.make({"test_quiet.py": "pass\n"})
        self.assertEqual(gate.run_one(ops / "test_quiet.py", 30)["status"], "PASS")


class RetryTests(FolderCase):
    def test_a_file_that_fails_once_and_passes_alone_is_a_retried_pass_not_a_clean_one(self):
        ops = self.make({"test_flaky.py": FLAKY})
        first = gate.run_one(ops / "test_flaky.py", 30)
        self.assertEqual(first["status"], "FAIL")
        final = gate.retry_failures([first], ops, 30)[0]
        self.assertEqual(final["status"], "PASS")
        self.assertTrue(final["retried"])
        self.assertIn("passed only on a second run alone", gate.report(final))

    def test_a_file_that_keeps_failing_stays_a_failure_after_the_retry(self):
        ops = self.make({"test_bad.py": FAILING})
        final = gate.retry_failures([gate.run_one(ops / "test_bad.py", 30)], ops, 30)[0]
        self.assertEqual(final["status"], "FAIL")
        self.assertFalse(final["retried"])
        self.assertEqual(gate.exit_code([final]), 1)

    def test_a_clean_pass_is_not_run_again_and_is_not_marked(self):
        ops = self.make({"test_ok.py": PASSING})
        first = gate.run_one(ops / "test_ok.py", 30)
        final = gate.retry_failures([first], ops, 30)[0]
        self.assertIs(final, first)
        self.assertNotIn("retried", final)


class EndToEndTests(FolderCase):
    """The whole runner, pointed at a throwaway folder, the way a person runs it: what it prints and the exit code a merge decision rests on."""
    def run_main(self, files: dict):
        ops = self.make(files)
        with mock.patch.object(gate, "OPS", ops), contextlib.redirect_stdout(io.StringIO()) as printed:
            code = gate.main(["--jobs", "2", "--timeout", "30"])
        return code, printed.getvalue()

    def test_every_file_passing_gives_exit_zero_and_an_all_pass_line(self):
        code, text = self.run_main({"test_a.py": PASSING, "test_b.py": PASSING})
        self.assertEqual(code, 0)
        self.assertIn("2 of 2 files passed", text)
        self.assertIn("ALL PASS", text)

    def test_one_failing_file_gives_exit_one_and_is_named(self):
        code, text = self.run_main({"test_a.py": PASSING, "test_bad.py": FAILING})
        self.assertEqual(code, 1)
        self.assertIn("NOT PASSING: test_bad.py", text)
        self.assertIn("FAIL: test_something", text)

    def test_a_flaky_file_passes_the_run_but_is_named_as_needing_its_retry(self):
        code, text = self.run_main({"test_a.py": PASSING, "test_flaky.py": FLAKY})
        self.assertEqual(code, 0)
        self.assertIn("passed only on a retry: test_flaky.py", text)


class ExitCodeTests(unittest.TestCase):
    def test_zero_only_when_every_file_passed(self):
        self.assertEqual(gate.exit_code([{"status": "PASS"}, {"status": "PASS"}]), 0)
        self.assertEqual(gate.exit_code([{"status": "PASS"}, {"status": "FAIL"}]), 1)
        self.assertEqual(gate.exit_code([{"status": "PASS"}, {"status": "TIMEOUT"}]), 1)

    def test_nothing_run_is_a_failure(self):
        self.assertEqual(gate.exit_code([]), 1)

    def test_a_filter_that_matches_nothing_is_a_failure_not_a_silent_success(self):
        self.assertEqual(gate.main(["--only", "no-such-test-file-anywhere"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=1)
