# File:         run_all_tests.py
# Purpose:      The one-command test gate for a machine, used while GitHub CI is switched off (the Actions budget ran out, 2026-11-23). Runs every ops/test_*.py file in its own process, several at
#               a time, shows the end of the output of any file that does not pass, gives a failing file one more run alone (live tests can clash when run side by side) and flags a pass that
#               needed it, and exits 1 if anything did not pass. Run it before every merge and after every
#               Dependabot bump. A bump of a locked package also needs `python ops/lock_requirements.py` first, or ops/test_container_hardening.py fails on the lock.
# Inputs:       Optional: --only TEXT (only files whose name contains TEXT), --jobs N (how many at once, default 6), --timeout SECONDS (per file, default 900).
# Outputs:      One line per file, then a summary line. The exit code is 0 only when every file passed.
# Dependencies: Python standard library only.
"""Usage: python ops/run_all_tests.py [--only TEXT] [--jobs N] [--timeout SECONDS]

Why one process per file: each test file is written to be run alone (`python ops/test_x.py`), starts its own fake servers and sets up its own module state, so running them in one
interpreter would let one file's setup leak into another's. Why several at once: the whole set takes about 10 minutes one after another and about 4 in parallel.
Why only the exit code decides: some live checks print no unittest summary, and a file that prints nothing must not look like a pass."""
import argparse
import concurrent.futures
import os
import subprocess
import sys
import time
from pathlib import Path

OPS = Path(__file__).resolve().parent
TAIL_LINES = 12                  # how much of a file's output is shown when it does not pass


def discover(ops_dir: Path, only: str = "") -> list:
    """The test files to run, in name order. This runner's own test file is run like any other."""
    return sorted(path for path in ops_dir.glob("test_*.py") if only in path.name)


def run_one(path: Path, timeout: int) -> dict:
    """Runs one test file alone from the repo root. Returns {name, status, seconds, ran, tail}; status is PASS, FAIL or TIMEOUT."""
    started = time.time()
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    try:
        done = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, cwd=str(path.parent.parent), env=env)
    except subprocess.TimeoutExpired:
        return {"name": path.name, "status": "TIMEOUT", "seconds": time.time() - started, "ran": "", "tail": [f"no answer after {timeout} s"]}
    lines = (done.stdout + done.stderr).strip().splitlines()
    ran = next((line for line in lines if line.startswith("Ran ")), "")
    return {"name": path.name, "status": "PASS" if done.returncode == 0 else "FAIL", "seconds": time.time() - started, "ran": ran, "tail": lines[-TAIL_LINES:]}


def retry_failures(results: list, ops_dir: Path, timeout: int) -> list:
    """Gives every file that did not pass ONE more run, alone, after the rest have finished. Why: the live tests start local servers, and with six files at once a connection can be
    reset by a clash (on 2026-12-02 a live test that passes alone every time failed once in a parallel pass). A file that passes on its own retry is marked `retried` so it is never
    mistaken for a clean pass; a file that fails again on its own is a real failure."""
    final = []
    for result in results:
        if result["status"] == "PASS":
            final.append(result)
            continue
        print(f"RETRY   {result['name']} did not pass in the parallel run; running it again alone", flush=True)
        again = run_one(ops_dir / result["name"], timeout)
        again["retried"] = again["status"] == "PASS"
        final.append(again)
    return final


def report(result: dict) -> str:
    """One line per file; a file that does not pass is followed by the end of its output so the reason is on screen. A pass that needed its retry says so."""
    line = f"{result['status']:<8}{result['name']:<42}{result['ran'][:32]:<32} ({result['seconds']:.0f}s)"
    if result.get("retried"):
        line += "  <- passed only on a second run alone: look at it"
    if result["status"] != "PASS":
        line += "\n" + "\n".join("        " + text[:200] for text in result["tail"])
    return line


def exit_code(results: list) -> int:
    """0 only when at least one file ran and every file passed (an empty list is a failure, so a wrong folder can never look like success)."""
    return 0 if results and all(result["status"] == "PASS" for result in results) else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run every ops/test_*.py file, one process each, several at a time.")
    parser.add_argument("--only", default="", help="only files whose name contains this text")
    parser.add_argument("--jobs", type=int, default=6, help="how many files at once")
    parser.add_argument("--timeout", type=int, default=900, help="seconds allowed per file")
    args = parser.parse_args(argv)
    files = discover(OPS, args.only)
    if not files:
        print("no test files matched: nothing was run")
        return 1
    started = time.time()
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        for result in pool.map(lambda path: run_one(path, args.timeout), files):      # map keeps the name order while the files run side by side
            if result["status"] == "PASS":
                print(report(result), flush=True)
            results.append(result)
    results = retry_failures(results, OPS, args.timeout)
    for result in results:
        if result["status"] != "PASS" or result.get("retried"):
            print(report(result), flush=True)                                          # the files that needed attention, with their reason, together at the end
    failed = [result["name"] for result in results if result["status"] != "PASS"]
    retried = [result["name"] for result in results if result.get("retried")]
    ending = f" | NOT PASSING: {', '.join(failed)}" if failed else " | ALL PASS"
    ending += f" | passed only on a retry: {', '.join(retried)}" if retried else ""
    print(f"\n{len(results) - len(failed)} of {len(results)} files passed in {time.time() - started:.0f} s{ending}")
    return exit_code(results)


if __name__ == "__main__":
    sys.exit(main())
