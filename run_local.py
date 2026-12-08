"""Mini 'harness' without Docker: build env -> run a candidate -> run verifier -> reward.

Usage:
  python run_local.py solution   golden solution (MUST give reward 1)
  python run_local.py naive      typical first-try agent (should give reward 0)
  python run_local.py check      both of the above, exit code 1 if either expectation is violated
  python run_local.py inspect    build the data into ./workdir/app and show what the agent sees
Pick the task with --task (default: log-p95-report; the harder one is log-incident-report).
Add --keep to leave ./workdir on disk after the run (to look at report.json).
"""

from __future__ import annotations

import argparse
import gzip
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).parent.resolve()
WORKDIR = ROOT / "workdir"
OUTPUT_TAIL_CHARS = 1800
INSPECT_PREVIEW_LINES = 2  # per file
INSPECT_JUNK_LINES = 6
V1_VALID_FIELD_COUNT = 6


@dataclass(frozen=True)
class Task:
    """A task folder plus the Docker-free stand-ins for its pieces."""

    dir: Path
    naive: Path  # a plausible-but-wrong candidate that must score 0

    @property
    def solution(self) -> Path:
        return self.dir / "solution" / "solve.sh"

    @property
    def verifier(self) -> Path:
        return self.dir / "tests" / "test_outputs.py"

    def load_generator(self) -> ModuleType:
        path = self.dir / "environment" / "generate_data.py"
        name = f"{self.dir.name.replace('-', '_')}_generate_data"
        spec = importlib.util.spec_from_file_location(name, path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module  # dataclasses look their module up here
        spec.loader.exec_module(module)
        return module


TASKS = {
    "log-p95-report": Task(ROOT / "log-p95-report", ROOT / "naive_agent.sh"),
    "log-incident-report": Task(
        ROOT / "log-incident-report", ROOT / "log-incident-report" / "tools" / "naive_agent.sh"
    ),
}


def build_workspace(task: Task, g: ModuleType, app: Path) -> Path:
    """Do the Dockerfile's job under ``app`` and freeze expectations next to it.

    Returns the path of the expected.json standing in for ``tests/expected.json``.
    """
    shutil.rmtree(app, ignore_errors=True)
    if hasattr(g, "build_app"):  # log-incident-report: builds logs/ and ops/
        truth, hashes = g.build_app(app), g.file_hashes(app)
    else:  # log-p95-report: builds logs/ only
        truth, hashes = g.build(app / "logs"), g.logs_sha256(app / "logs")
    expected = app.parent / "expected.json"
    key = getattr(g, "EXPECTED_HASH_KEY", "logs_sha256")
    expected.write_text(json.dumps({"truth": asdict(truth), key: hashes}))
    return expected


def read_all_lines(logs_dir: Path) -> list[tuple[str, str]]:
    """Return ``(file_name, line)`` for every line of every log file, gz included."""
    lines = []
    for path in sorted(logs_dir.iterdir()):
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt") as f:
            lines += [(path.name, line.rstrip("\n")) for line in f]
    return lines


def v1_is_malformed(line: str) -> bool:
    fields = line.split()
    return len(fields) != V1_VALID_FIELD_COUNT or not fields[-1].startswith("req=") or line.endswith("req=zz")


def inspect(g: ModuleType, app: Path) -> None:
    logs_dir = app / "logs"
    print("python:", sys.version.split()[0])
    for directory in (logs_dir, app / "ops"):
        if directory.exists():
            print(f"files in {directory}:")
            for path in sorted(directory.iterdir()):
                print(f"  {path.name:18} {path.stat().st_size:>7} bytes")

    lines = read_all_lines(logs_dir)
    print(f"\ntotal log lines (incl. junk and duplicates): {len(lines)}")

    print(f"\n--- first {INSPECT_PREVIEW_LINES} lines of each file ---")
    for name in sorted({n for n, _ in lines}):
        for line in [text for n, text in lines if n == name][:INSPECT_PREVIEW_LINES]:
            print(f"[{name}] {line}")

    is_junk: Callable[[str, str], bool] = (
        (lambda name, line: g.is_junk(name.split(".")[0], line))  # log-incident-report
        if hasattr(g, "is_junk")
        else (lambda _name, line: v1_is_malformed(line))  # log-p95-report
    )
    print("\n--- junk lines (the malformed ones) ---")
    for name, line in [(n, text) for n, text in lines if is_junk(n, text)][:INSPECT_JUNK_LINES]:
        print(f"[{name}] {line!r}")


def run_candidate(script: Path, env: dict[str, str]) -> None:
    subprocess.run(["bash", str(script)], env=env, check=True)


def run_verifier(task: Task, env: dict[str, str]) -> bool:
    """Run the verifier; return True on pass (reward 1)."""
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(task.verifier),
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


def evaluate(task: Task, g: ModuleType, who: str) -> bool:
    """Fresh workspace -> candidate runs -> verifier. Returns True when reward is 1."""
    app = WORKDIR / "app"  # stands in for /app in the container
    expected = build_workspace(task, g, app)
    env = {**os.environ, "APP_DIR": str(app), "EXPECTED_JSON": str(expected)}
    run_candidate(task.solution if who == "solution" else task.naive, env)  # == the agent runs
    passed = run_verifier(task, env)
    print(f"[{who}] reward =", int(passed))
    return passed


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "who", nargs="?", default="solution", choices=["solution", "naive", "check", "inspect"]
    )
    parser.add_argument("--task", default="log-p95-report", choices=TASKS)
    parser.add_argument("--keep", action="store_true", help="keep ./workdir after the run")
    args = parser.parse_args()

    try:
        import pytest  # noqa: F401
    except ImportError:
        print(f"pytest is not installed for {sys.executable}\nFix: uv sync", file=sys.stderr)
        return 1

    task = TASKS[args.task]
    g = task.load_generator()
    keep = args.keep or args.who == "inspect"  # inspect exists to be looked at afterwards
    try:
        if args.who == "inspect":
            expected = build_workspace(task, g, WORKDIR / "app")
            inspect(g, WORKDIR / "app")
            print("\n--- ground truth (what the verifier expects) ---")
            print(json.dumps(json.loads(expected.read_text())["truth"], indent=2))
            return 0
        if args.who == "check":
            solution_ok = evaluate(task, g, "solution")
            naive_ok = evaluate(task, g, "naive")
            healthy = solution_ok and not naive_ok
            print(f"\n[{args.task}] golden solution passes: {solution_ok}; naive passes: {naive_ok}")
            print("OK" if healthy else "BROKEN: the golden solution must score 1 and the naive one 0")
            return 0 if healthy else 1
        passed = evaluate(task, g, args.who)
        if args.keep:
            print("\nkept:", WORKDIR / "app" / "report.json")
        return 0 if passed or args.who == "naive" else 1
    finally:
        if not keep:
            shutil.rmtree(WORKDIR, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
