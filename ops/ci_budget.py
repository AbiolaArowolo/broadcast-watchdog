# File:         ci_budget.py
# Purpose:      The meter for GitHub Actions minutes. A private repository on the free plan gets 2000 minutes a month; when they are spent GitHub refuses to start jobs (that is what ended CI
#               on 2026-11-19). This script adds up the minutes the month's runs used, from the runs' own timings, and says OK, THROTTLE, STOP or UNKNOWN. Read-only: it changes nothing.
#               Run it before merging to main and before starting CI by hand.
# Inputs:       Optional: --month YYYY-MM (default: this month, UTC), --repo OWNER/NAME, --allowance, --throttle-at, --stop-at (minutes). Needs the GitHub CLI (`gh`), signed in.
# Outputs:      A table of runs and minutes by kind, the total against the allowance, and the advice for that state.
#               Exit code: 0 OK, 1 THROTTLE, 2 STOP, 3 UNKNOWN (usage could not be read), 4 bad arguments.
# Dependencies: Python standard library only.
"""Usage: python ops/ci_budget.py [--month YYYY-MM] [--repo OWNER/NAME] [--allowance N] [--throttle-at N] [--stop-at N]

How the minutes are counted (GitHub's own rule): each job is rounded UP to a whole minute (a 61 second job is 2), a Windows job counts double and a macOS job ten times, and a job that
never got a machine (skipped, or refused by the billing check) counts nothing. Dependabot's own update runs are counted too: they run on the same machines, and counting them keeps the
estimate on the safe side of the real bill.

Why UNKNOWN is its own answer and not zero: if the runs cannot be read (no network, gh signed out, the API's 1000-run cap reached), "nothing used" would be a guess that lets spending
carry on unseen. The script says UNKNOWN and exits 3 instead.

The month is the calendar month in UTC. If GitHub's billing page shows a different cycle date, pass --month for the month you want to check; the estimate is only as exact as that."""
import argparse
import calendar
import concurrent.futures
import json
import math
import subprocess
import sys
from datetime import datetime, timezone

DEFAULT_REPO = "AbiolaArowolo/broadcast-watchdog"
ALLOWANCE = 2000          # minutes a month that a private repository on the free plan includes
THROTTLE_AT = 1000        # half of it: from here merges to main skip the automatic run
STOP_AT = 1500            # three quarters: from here no hosted run is started at all (the rest is the safety margin for the estimate's error)
RUN_LIST_CAP = 1000       # the runs endpoint returns at most this many results for one query; reaching it means some runs are missing from the sum
PROJECTION_MIN_DAYS = 3   # earlier in the month the pace is one burst of runs stretched over a whole month (it said 1751 on day 1.4 for 70 minutes), so no projection is shown
WINDOWS_FACTOR = 2
MACOS_FACTOR = 10
WORKERS = 8               # how many run-detail requests at once

EXIT_OK, EXIT_THROTTLE, EXIT_STOP, EXIT_UNKNOWN, EXIT_USAGE = 0, 1, 2, 3, 4

ADVICE = {
    "OK": "Normal. Merge as usual; the push to main starts one CI run (about 12 minutes).",
    "THROTTLE": ("Throttle. Run `python ops/run_all_tests.py` first, then merge with [skip ci] in the merge commit message so the push to main starts no run; "
                 "start one CI run by hand for a batch of merges, not one per merge."),
    "STOP": ("Stop. Start no hosted run for the rest of the month (no manual runs, no re-running Dependabot pull requests). Merge only after the local gate passes, "
             "with [skip ci], and tell the owner the month's allowance is nearly spent."),
    "UNKNOWN": "Usage could not be read, so nothing is known. Do not treat this as zero: fix the error above or check github.com/settings/billing/summary by eye.",
}
STATE_EXIT = {"OK": EXIT_OK, "THROTTLE": EXIT_THROTTLE, "STOP": EXIT_STOP, "UNKNOWN": EXIT_UNKNOWN}


class BudgetError(Exception):
    """The month's usage could not be read. Never turned into a number."""


def parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def job_minutes(job: dict) -> int:
    """The billed minutes of one job: whole minutes rounded up (at least one) times the machine's multiplier; zero for a job that never got a machine."""
    if job.get("conclusion") == "skipped" or not job.get("runner_id") or not job.get("started_at") or not job.get("completed_at"):
        return 0
    seconds = (parse_time(job["completed_at"]) - parse_time(job["started_at"])).total_seconds()
    minutes = max(1, math.ceil(seconds / 60))
    labels = " ".join(job.get("labels") or []).lower()
    if "macos" in labels:
        return minutes * MACOS_FACTOR
    if "windows" in labels:
        return minutes * WINDOWS_FACTOR
    return minutes


def state_for(used: int, throttle_at: int = THROTTLE_AT, stop_at: int = STOP_AT) -> str:
    """The traffic light. The boundaries belong to the stricter state: exactly 1000 is THROTTLE, exactly 1500 is STOP."""
    if used >= stop_at:
        return "STOP"
    if used >= throttle_at:
        return "THROTTLE"
    return "OK"


def month_start(month: str) -> str:
    """'2026-12' -> '2026-12-01T00:00:00Z'. Raises ValueError for anything that is not a real month."""
    parsed = datetime.strptime(month, "%Y-%m")
    return parsed.strftime("%Y-%m-01T00:00:00Z")


def projection(used: int, month: str, now: datetime) -> int | None:
    """At this month's pace so far, the minutes the whole month would use. None for a month that is not the current one, or before PROJECTION_MIN_DAYS days have passed (too little to go on)."""
    start = datetime.strptime(month, "%Y-%m").replace(tzinfo=timezone.utc)
    if (start.year, start.month) != (now.year, now.month):
        return None
    elapsed_days = (now - start).total_seconds() / 86400
    if elapsed_days < PROJECTION_MIN_DAYS:
        return None
    return round(used / elapsed_days * calendar.monthrange(start.year, start.month)[1])


def gh_fetch(path: str, jq: str) -> list:
    """Every page of one GitHub API list, reduced by a jq filter to a list of small dicts. Any failure is a BudgetError."""
    try:
        done = subprocess.run(["gh", "api", path, "--paginate", "--jq", jq], capture_output=True, text=True, encoding="utf-8", timeout=120)
    except (OSError, subprocess.TimeoutExpired) as problem:
        raise BudgetError(f"could not run gh: {problem}") from problem
    if done.returncode != 0:
        raise BudgetError(f"gh api {path.split('?')[0]} failed (exit {done.returncode}): {done.stderr.strip()[:200]}")
    try:
        return [json.loads(line) for line in done.stdout.splitlines() if line.strip()]
    except ValueError as problem:
        raise BudgetError(f"gh api {path.split('?')[0]} gave output that is not JSON lines: {problem}") from problem


def list_runs(fetch, repo: str, since: str) -> list:
    runs = fetch(f"repos/{repo}/actions/runs?created=%3E%3D{since}&per_page=100", ".workflow_runs[] | {id,name,event}")
    if len(runs) >= RUN_LIST_CAP:
        raise BudgetError(f"the month has {len(runs)} runs or more, which is the API's cap for one query, so some are missing from the sum")
    return runs


def list_jobs(fetch, repo: str, run_id) -> list:
    return fetch(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100", ".jobs[] | {conclusion,runner_id,started_at,completed_at,labels}")


def group_of(run: dict) -> str:
    """CI runs are named CI; Dependabot's own update and graph runs have the event 'dynamic'; anything else keeps its name."""
    if run.get("event") == "dynamic":
        return "Dependabot's own runs"
    return run.get("name") or "unnamed"


def estimate(fetch, repo: str, since: str, workers: int = WORKERS) -> dict:
    """{'runs': n, 'minutes': n, 'groups': {name: {'runs': n, 'minutes': n}}} for every run created since the given time. Any unreadable run makes the whole estimate fail."""
    runs = list_runs(fetch, repo, since)
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        per_run = list(pool.map(lambda run: sum(job_minutes(job) for job in list_jobs(fetch, repo, run["id"])), runs))
    groups: dict = {}
    for run, minutes in zip(runs, per_run):
        entry = groups.setdefault(group_of(run), {"runs": 0, "minutes": 0})
        entry["runs"] += 1
        entry["minutes"] += minutes
    return {"runs": len(runs), "minutes": sum(per_run), "groups": groups}


def render(result: dict, month: str, allowance: int, state: str, pace: int | None) -> str:
    lines = [f"GitHub Actions minutes for {month} (UTC), estimated from the runs' own timings", ""]
    for name, entry in sorted(result["groups"].items(), key=lambda item: -item[1]["minutes"]):
        lines.append(f"  {name:<28}{entry['runs']:>5} runs {entry['minutes']:>6} min")
    lines.append("  " + "-" * 46)
    lines.append(f"  {'Total':<28}{result['runs']:>5} runs {result['minutes']:>6} min of {allowance} ({round(100 * result['minutes'] / allowance)}%)")
    if pace is not None:
        lines.append(f"  At this month's pace so far: about {pace} min by month end")
    lines.append("")
    lines.append(f"{state}  {ADVICE[state]}")
    return "\n".join(lines)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(EXIT_USAGE, f"{self.prog}: error: {message}\n")


def main(argv=None, fetch=gh_fetch, now=None, out=print) -> int:
    parser = _Parser(description="Estimate this month's GitHub Actions minutes and say OK, THROTTLE, STOP or UNKNOWN.")
    parser.add_argument("--month", help="YYYY-MM, UTC (default: this month)")
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--allowance", type=int, default=ALLOWANCE)
    parser.add_argument("--throttle-at", type=int, default=THROTTLE_AT)
    parser.add_argument("--stop-at", type=int, default=STOP_AT)
    args = parser.parse_args(argv)
    if not 0 < args.throttle_at < args.stop_at <= args.allowance:
        out("FAIL  the limits must satisfy 0 < --throttle-at < --stop-at <= --allowance")
        return EXIT_USAGE
    now = now or datetime.now(timezone.utc)
    month = args.month or now.strftime("%Y-%m")
    try:
        since = month_start(month)
    except ValueError:
        out(f"FAIL  --month must be a real month written YYYY-MM, not {month!r}")
        return EXIT_USAGE
    try:
        result = estimate(fetch, args.repo, since)
    except Exception as problem:          # noqa: BLE001 - any failure to read is "unknown"; a crash would exit 1, which here means THROTTLE
        out(f"UNKNOWN  {problem if isinstance(problem, BudgetError) else type(problem).__name__ + ': ' + str(problem)}")
        out(f"UNKNOWN  {ADVICE['UNKNOWN']}")
        return EXIT_UNKNOWN
    state = state_for(result["minutes"], args.throttle_at, args.stop_at)
    out(render(result, month, args.allowance, state, projection(result["minutes"], month, now)))
    return STATE_EXIT[state]


if __name__ == "__main__":
    sys.exit(main())
