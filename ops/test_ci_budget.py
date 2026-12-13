"""Checks of ops/ci_budget.py, the meter for GitHub Actions minutes: the billing rules (round up, Windows double, nothing for a job that never ran), the traffic light and its boundaries,
the sums by kind of run, and above all that a month that cannot be read comes out as UNKNOWN and never as zero.

The GitHub calls are replaced by a fake that answers from a table, so nothing here touches the network.

Run:  python ops/test_ci_budget.py
"""
import io
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_budget as budget  # noqa: E402

REPO = "OWNER/NAME"
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)          # ten and a half days into December


def job(seconds=300, labels=("ubuntu-latest",), conclusion="success", runner_id=1, started="2026-12-02T10:00:00Z"):
    start = datetime.fromisoformat(started.replace("Z", "+00:00"))
    done = start.timestamp() + seconds
    return {"conclusion": conclusion, "runner_id": runner_id, "started_at": started,
            "completed_at": datetime.fromtimestamp(done, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "labels": list(labels)}


class FakeGitHub:
    """Answers the two requests the meter makes. `runs` is a list of (run dict, [jobs]); `fail` makes every call raise."""

    def __init__(self, runs, fail=None):
        self.runs = runs
        self.fail = fail
        self.calls = []

    def __call__(self, path, jq):
        self.calls.append(path)
        if self.fail:
            raise self.fail
        if path.startswith(f"repos/{REPO}/actions/runs?"):
            return [run for run, _ in self.runs]
        for run, jobs in self.runs:
            if path.startswith(f"repos/{REPO}/actions/runs/{run['id']}/jobs"):
                return jobs
        raise AssertionError(f"the fake was asked for something unexpected: {path}")


def ci_run(run_id, *jobs):
    return ({"id": run_id, "name": "CI", "event": "push"}, list(jobs))


def dependabot_run(run_id, *jobs):
    return ({"id": run_id, "name": "pip in /ops - Update #1", "event": "dynamic"}, list(jobs))


def run_main(fake, *argv, now=NOW):
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = budget.main(["--repo", REPO, *argv], fetch=fake, now=now, out=lambda text: print(text))
    return code, buffer.getvalue()


class JobMinutesTests(unittest.TestCase):
    def test_a_job_is_rounded_up_to_a_whole_minute(self):
        self.assertEqual(budget.job_minutes(job(seconds=59)), 1)
        self.assertEqual(budget.job_minutes(job(seconds=60)), 1)            # exactly one minute is one minute
        self.assertEqual(budget.job_minutes(job(seconds=61)), 2)            # one second over costs a whole extra minute
        self.assertEqual(budget.job_minutes(job(seconds=600)), 10)

    def test_a_job_that_ran_for_no_time_still_costs_one_minute(self):
        self.assertEqual(budget.job_minutes(job(seconds=0)), 1)

    def test_a_windows_job_counts_double_and_a_mac_job_ten_times(self):
        self.assertEqual(budget.job_minutes(job(seconds=61, labels=("windows-latest",))), 4)
        self.assertEqual(budget.job_minutes(job(seconds=61, labels=("macos-latest",))), 20)
        self.assertEqual(budget.job_minutes(job(seconds=61, labels=("self-hosted", "Windows", "X64"))), 4)     # the label is read in any case

    def test_a_job_that_never_got_a_machine_costs_nothing(self):
        self.assertEqual(budget.job_minutes(job(conclusion="skipped")), 0)
        self.assertEqual(budget.job_minutes(job(runner_id=0)), 0)          # refused by the billing check: runner_id 0, no steps
        self.assertEqual(budget.job_minutes(job(runner_id=None)), 0)

    def test_a_job_that_has_not_finished_is_not_counted_yet(self):
        unfinished = job()
        unfinished["completed_at"] = None
        self.assertEqual(budget.job_minutes(unfinished), 0)
        unstarted = job()
        unstarted["started_at"] = None
        self.assertEqual(budget.job_minutes(unstarted), 0)

    def test_a_job_with_no_labels_is_counted_as_a_linux_job(self):
        no_labels = job(seconds=61)
        no_labels["labels"] = None
        self.assertEqual(budget.job_minutes(no_labels), 2)


class TrafficLightTests(unittest.TestCase):
    def test_the_boundaries_belong_to_the_stricter_state(self):
        self.assertEqual(budget.state_for(0), "OK")
        self.assertEqual(budget.state_for(999), "OK")
        self.assertEqual(budget.state_for(1000), "THROTTLE")
        self.assertEqual(budget.state_for(1499), "THROTTLE")
        self.assertEqual(budget.state_for(1500), "STOP")
        self.assertEqual(budget.state_for(2640), "STOP")

    def test_the_limits_are_the_agreed_ones_and_leave_a_margin_under_the_allowance(self):
        self.assertEqual((budget.ALLOWANCE, budget.THROTTLE_AT, budget.STOP_AT), (2000, 1000, 1500))
        self.assertLess(budget.STOP_AT, budget.ALLOWANCE)

    def test_every_state_has_advice_and_an_exit_code(self):
        for state in ("OK", "THROTTLE", "STOP", "UNKNOWN"):
            self.assertIn(state, budget.ADVICE)
            self.assertIn(state, budget.STATE_EXIT)
        self.assertEqual(sorted(budget.STATE_EXIT.values()), [0, 1, 2, 3])

    def test_the_throttle_advice_names_the_skip_marker_and_the_local_gate(self):
        self.assertIn("[skip ci]", budget.ADVICE["THROTTLE"])
        self.assertIn("run_all_tests.py", budget.ADVICE["THROTTLE"])
        self.assertIn("[skip ci]", budget.ADVICE["STOP"])


class MonthTests(unittest.TestCase):
    def test_a_month_becomes_the_first_instant_of_it(self):
        self.assertEqual(budget.month_start("2026-12"), "2026-12-01T00:00:00Z")
        self.assertEqual(budget.month_start("2027-01"), "2027-01-01T00:00:00Z")

    def test_something_that_is_not_a_month_is_refused(self):
        for bad in ("2026-13", "2026-00", "December", "2026", "2026-1-1", ""):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    budget.month_start(bad)

    def test_the_projection_is_the_pace_so_far_over_the_whole_month(self):
        self.assertEqual(budget.projection(105, "2026-12", NOW), 310)            # 105 min in 10.5 days = 10 a day, 31 days in December
        self.assertEqual(budget.projection(0, "2026-12", NOW), 0)

    def test_there_is_no_projection_for_another_month_or_before_three_days_have_passed(self):
        self.assertIsNone(budget.projection(500, "2026-11", NOW))
        self.assertIsNone(budget.projection(5, "2026-12", datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)))
        self.assertIsNone(budget.projection(70, "2026-12", datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc)))      # day 1.3: the case that said 1751 for 70 minutes
        self.assertIsNone(budget.projection(90, "2026-12", datetime(2026, 12, 3, 23, 0, tzinfo=timezone.utc)))     # 2 days 23 hours: still too early

    def test_the_projection_starts_at_exactly_three_days(self):
        self.assertEqual(budget.PROJECTION_MIN_DAYS, 3)
        self.assertEqual(budget.projection(90, "2026-12", datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc)), 930)   # 90 min in 3 days = 30 a day, 31 days in December


class EstimateTests(unittest.TestCase):
    def test_the_minutes_of_every_job_of_every_run_are_added_and_grouped_by_kind(self):
        fake = FakeGitHub([
            ci_run(1, job(seconds=270), job(seconds=61, labels=("windows-latest",)), job(seconds=30)),       # 5 + 4 + 1 = 10
            ci_run(2, job(seconds=61)),                                                                         # 2
            dependabot_run(3, job(seconds=45)),                                                                 # 1
        ])
        result = budget.estimate(fake, REPO, "2026-12-01T00:00:00Z")
        self.assertEqual(result["runs"], 3)
        self.assertEqual(result["minutes"], 13)
        self.assertEqual(result["groups"], {"CI": {"runs": 2, "minutes": 12}, "Dependabot's own runs": {"runs": 1, "minutes": 1}})

    def test_the_runs_are_asked_for_by_creation_time_not_by_a_fixed_count(self):
        fake = FakeGitHub([ci_run(1, job())])
        budget.estimate(fake, REPO, "2026-12-01T00:00:00Z")
        first = fake.calls[0]
        self.assertIn("created=%3E%3D2026-12-01T00:00:00Z", first)
        self.assertIn("per_page=100", first)

    def test_a_run_whose_jobs_never_started_adds_a_run_but_no_minutes(self):
        fake = FakeGitHub([ci_run(1, job(runner_id=0, seconds=3), job(runner_id=0, seconds=3))])
        result = budget.estimate(fake, REPO, "2026-12-01T00:00:00Z")
        self.assertEqual((result["runs"], result["minutes"]), (1, 0))

    def test_a_month_with_no_runs_is_zero_runs_and_zero_minutes(self):
        result = budget.estimate(FakeGitHub([]), REPO, "2026-12-01T00:00:00Z")
        self.assertEqual((result["runs"], result["minutes"], result["groups"]), (0, 0, {}))

    def test_a_failed_call_is_an_error_and_never_a_sum(self):
        with self.assertRaises(budget.BudgetError):
            budget.estimate(FakeGitHub([ci_run(1, job())], fail=budget.BudgetError("gh api failed (exit 1): not logged in")), REPO, "2026-12-01T00:00:00Z")

    def test_reaching_the_apis_run_cap_is_an_error_because_runs_are_missing(self):
        many = [ci_run(number, job(seconds=1)) for number in range(budget.RUN_LIST_CAP)]
        with self.assertRaises(budget.BudgetError) as caught:
            budget.estimate(FakeGitHub(many), REPO, "2026-12-01T00:00:00Z")
        self.assertIn("cap", str(caught.exception))
        just_under = [ci_run(number, job(seconds=1)) for number in range(budget.RUN_LIST_CAP - 1)]
        self.assertEqual(budget.estimate(FakeGitHub(just_under), REPO, "2026-12-01T00:00:00Z")["runs"], budget.RUN_LIST_CAP - 1)


class MainTests(unittest.TestCase):
    def fake_with_minutes(self, minutes):
        """A month whose runs add up to exactly this many billed minutes (one-minute-per-job Linux jobs, spread over runs of ten)."""
        runs, left, number = [], minutes, 0
        while left > 0:
            take = min(10, left)
            number += 1
            runs.append(ci_run(number, *[job(seconds=30) for _ in range(take)]))
            left -= take
        return FakeGitHub(runs)

    def test_each_state_gives_its_word_and_its_exit_code(self):
        for minutes, word, code in ((10, "OK", 0), (999, "OK", 0), (1000, "THROTTLE", 1), (1499, "THROTTLE", 1), (1500, "STOP", 2), (2640, "STOP", 2)):
            with self.subTest(minutes=minutes):
                got, text = run_main(self.fake_with_minutes(minutes))
                self.assertEqual(got, code)
                self.assertIn(f"\n{word}  ", text)
                self.assertIn(f"{minutes} min of 2000", text)

    def test_an_unreadable_month_is_unknown_exit_3_and_prints_no_total(self):
        got, text = run_main(FakeGitHub([], fail=budget.BudgetError("gh api failed (exit 1): not logged in")))
        self.assertEqual(got, 3)
        self.assertIn("UNKNOWN  gh api failed", text)
        self.assertNotIn("Total", text)
        self.assertNotIn(" of 2000", text)

    def test_an_unexpected_crash_is_also_unknown_and_not_exit_1(self):
        # A raised KeyError would otherwise end the program with exit 1, which in this script means THROTTLE.
        got, text = run_main(FakeGitHub([], fail=KeyError("id")))
        self.assertEqual(got, 3)
        self.assertIn("UNKNOWN", text)
        self.assertIn("KeyError", text)

    def test_the_month_can_be_chosen_and_a_wrong_one_is_refused_with_exit_4(self):
        fake = self.fake_with_minutes(50)
        got, text = run_main(fake, "--month", "2026-11")
        self.assertEqual(got, 0)
        self.assertIn("2026-11", text)
        self.assertIn("created=%3E%3D2026-11-01T00:00:00Z", fake.calls[0])
        got, text = run_main(self.fake_with_minutes(1), "--month", "2026-13")
        self.assertEqual(got, 4)
        self.assertIn("FAIL", text)

    def test_the_limits_must_be_in_order(self):
        for argv in (["--throttle-at", "1600"], ["--stop-at", "2500"], ["--throttle-at", "0"], ["--throttle-at", "1500", "--stop-at", "1500"]):
            with self.subTest(argv=argv):
                got, text = run_main(self.fake_with_minutes(1), *argv)
                self.assertEqual(got, 4)
                self.assertIn("FAIL", text)

    def test_the_limits_can_be_moved(self):
        got, _ = run_main(self.fake_with_minutes(120), "--throttle-at", "100", "--stop-at", "200", "--allowance", "300")
        self.assertEqual(got, 1)

    def test_an_unknown_flag_exits_4_and_not_2(self):
        # argparse's own exit code for a bad flag is 2, which here would mean STOP.
        with mock.patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                budget.main(["--nonsense"], fetch=FakeGitHub([]), now=NOW, out=lambda text: None)
        self.assertEqual(caught.exception.code, 4)

    def test_the_report_shows_no_pace_early_in_the_month(self):
        _, text = run_main(self.fake_with_minutes(70), now=datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc))
        self.assertNotIn("by month end", text)
        self.assertIn("70 min of 2000", text)

    def test_the_report_shows_the_pace_for_the_current_month_only(self):
        _, text = run_main(self.fake_with_minutes(105))
        self.assertIn("about 310 min by month end", text)
        _, text = run_main(self.fake_with_minutes(105), "--month", "2026-11")
        self.assertNotIn("by month end", text)


class GhFetchTests(unittest.TestCase):
    """gh_fetch is the one place that talks to GitHub. Its failures must all be BudgetError."""

    def completed(self, returncode=0, stdout="", stderr=""):
        return subprocess.CompletedProcess(args=["gh"], returncode=returncode, stdout=stdout, stderr=stderr)

    def test_json_lines_become_a_list_of_dicts(self):
        with mock.patch("subprocess.run", return_value=self.completed(stdout='{"id": 1}\n\n{"id": 2}\n')) as run:
            self.assertEqual(budget.gh_fetch("repos/o/n/actions/runs?x=1", ".workflow_runs[]"), [{"id": 1}, {"id": 2}])
        command = run.call_args.args[0]
        self.assertEqual(command[:2], ["gh", "api"])
        self.assertIn("--paginate", command)

    def test_a_nonzero_exit_is_a_budget_error_that_carries_gh_s_message(self):
        with mock.patch("subprocess.run", return_value=self.completed(returncode=4, stderr="gh: not logged in")):
            with self.assertRaises(budget.BudgetError) as caught:
                budget.gh_fetch("repos/o/n/actions/runs?x=1", ".x")
        self.assertIn("not logged in", str(caught.exception))
        self.assertIn("exit 4", str(caught.exception))

    def test_a_missing_gh_program_is_a_budget_error(self):
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("gh")):
            with self.assertRaises(budget.BudgetError):
                budget.gh_fetch("repos/o/n/actions/runs", ".x")

    def test_output_that_is_not_json_is_a_budget_error(self):
        with mock.patch("subprocess.run", return_value=self.completed(stdout="<html>rate limited</html>\n")):
            with self.assertRaises(budget.BudgetError):
                budget.gh_fetch("repos/o/n/actions/runs", ".x")

    def test_a_hung_call_is_a_budget_error(self):
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("gh", 120)):
            with self.assertRaises(budget.BudgetError):
                budget.gh_fetch("repos/o/n/actions/runs", ".x")


if __name__ == "__main__":
    unittest.main(verbosity=2)
