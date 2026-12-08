"""Mini 'harness' without Docker: build env -> run a candidate -> run verifier -> reward.

Usage:
  python run_local.py solution   golden solution (MUST give reward 1)
  python run_local.py naive      typical first-try agent (should give reward 0)
  python run_local.py inspect    build the data into ./workdir/app and show what the agent sees
Add --keep to leave ./workdir on disk after the run (to look at report.json).
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import shutil
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).parent.resolve()
TASK = ROOT / "log-p95-report"
WORKDIR = ROOT / "workdir"

sys.path.insert(0, str(TASK / "environment"))
import generate_data as g  # noqa: E402

CANDIDATES = {
    "solution": TASK / "solution" / "solve.sh",
    "naive": ROOT / "naive_agent.sh",
}
VERIFIER = TASK / "tests" / "test_outputs.py"
OUTPUT_TAIL_CHARS = 1800
INSPECT_PREVIEW_LINES = 5
INSPECT_JUNK_LINES = 6
VALID_FIELD_COUNT = 6


def build_workspace(app: Path) -> Path:
    """Generate the logs under ``app`` (the Dockerfile step) and freeze expectations next to it.

    Returns the path of the expected.json standing in for ``tests/expected.json``.
    """
    shutil.rmtree(app, ignore_errors=True)
    truth = g.build(app / "logs")
    expected = app.parent / "expected.json"
    expected.write_text(json.dumps({"truth": asdict(truth), "logs_sha256": g.logs_sha256(app / "logs")}))
    return expected


def read_all_lines(logs_dir: Path) -> list[tuple[str, str]]:
    """Return ``(file_name, line)`` for every line of every log file, gz included."""
    lines = []
    for path in sorted(logs_dir.iterdir()):
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt") as f:
            lines += [(path.name, line.rstrip("\n")) for line in f]
    return lines


def is_malformed(line: str) -> bool:
    fields = line.split()
    return len(fields) != VALID_FIELD_COUNT or not fields[-1].startswith("req=") or line.endswith("req=zz")


def inspect(app: Path) -> None:
    logs_dir = app / "logs"
    print("python:", sys.version.split()[0], "| files in", logs_dir)
    for path in sorted(logs_dir.iterdir()):
        print(f"  {path.name:18} {path.stat().st_size:>7} bytes")

    lines = read_all_lines(logs_dir)
    print(f"\ntotal lines (incl. junk and duplicates): {len(lines)}")

    print(f"\n--- {INSPECT_PREVIEW_LINES} lines from the start ---")
    for name, line in lines[:INSPECT_PREVIEW_LINES]:
        print(f"[{name}] {line}")

    print("\n--- junk lines (the malformed ones) ---")
    junk = [(name, line) for name, line in lines if is_malformed(line)]
    for name, line in junk[:INSPECT_JUNK_LINES]:
        print(f"[{name}] {line!r}")


def run_candidate(who: str, env: dict[str, str]) -> None:
    subprocess.run(["bash", str(CANDIDATES[who])], env=env, check=True)


def run_verifier(env: dict[str, str]) -> bool:
    """Run the verifier; return True on pass (reward 1)."""
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(VERIFIER),
            "-q",
            "--no-header",
            "-p",
            "no:cacheprovider",
            "--tb=line",
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    print(result.stdout[-OUTPUT_TAIL_CHARS:])
    if result.stderr.strip():
        print("STDERR:", result.stderr[-OUTPUT_TAIL_CHARS // 2 :])
    return result.returncode == 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("who", nargs="?", default="solution", choices=[*CANDIDATES, "inspect"])
    parser.add_argument("--keep", action="store_true", help="keep ./workdir after the run")
    args = parser.parse_args()

    try:
        import pytest  # noqa: F401
    except ImportError:
        print(f"pytest is not installed for {sys.executable}\nFix: uv sync", file=sys.stderr)
        return 1

    app = WORKDIR / "app"  # stands in for /app in the container
    expected = build_workspace(app)
    keep = args.keep or args.who == "inspect"  # inspect exists to be looked at afterwards
    try:
        if args.who == "inspect":
            inspect(app)
            print("\n--- ground truth (what the verifier expects) ---")
            print(json.dumps(json.loads(expected.read_text())["truth"], indent=2))
            return 0

        env = {**os.environ, "APP_DIR": str(app), "EXPECTED_JSON": str(expected)}
        run_candidate(args.who, env)  # == the agent runs
        passed = run_verifier(env)
        print(f"[{args.who}] reward =", int(passed))
        if args.keep:
            print("\nkept:", app / "report.json")
        return 0
    finally:
        if not keep:
            shutil.rmtree(WORKDIR, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
