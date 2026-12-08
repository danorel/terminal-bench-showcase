"""Author-time tool: does the verifier notice when the golden solution is broken one rule at a time?

Each mutant is a one-line change to ``solution/solve.py`` that violates one runbook rule. A good
verifier kills every mutant (some test fails). A surviving mutant means that rule is not tested.
Exit code is 1 if any mutant survives.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

TASK_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK_DIR / "environment"))
import generate_data as g  # noqa: E402

# name -> (text in solve.py, replacement). The text must occur exactly once.
MUTANTS: dict[str, tuple[str, str]] = {
    "paris as fixed UTC+1 (ignores DST)": ("replace(tzinfo=PARIS)", 'replace(tzinfo=ZoneInfo("Etc/GMT-1"))'),
    "paris as fixed UTC+2 (ignores DST)": ("replace(tzinfo=PARIS)", 'replace(tzinfo=ZoneInfo("Etc/GMT-2"))'),
    "dur_us rounded instead of floored": ("int(dur_us) // 1000", "round(int(dur_us) / 1000)"),
    "client aborts (499) counted": ("\n                and request.status != CLIENT_ABORT", ""),
    "SLO compared with >=": (
        "None if limit is None else p95 > limit",
        "None if limit is None else p95 >= limit",
    ),
    "SLO missing entry gives false": ("None if limit is None else", "False if limit is None else"),
    "peak-hour tie goes to the latest hour": ("-per_hour[h], h)", "-per_hour[h], -h)"),
    "peak hour in Paris time": ("Counter(r.ts_utc.hour ", "Counter(r.ts_utc.astimezone(PARIS).hour "),
    "day window by Paris date": ("request.ts_utc.strftime", "request.ts_utc.astimezone(PARIS).strftime"),
    "/api/v2 prefix kept": ('path = API_VERSION.sub("/api", path)', "pass"),
    "trailing slash kept": ('path = path.rstrip("/")', "pass"),
    "uuid segments kept": (" or UUID_SEGMENT.match(seg)", ""),
    "replayed lines counted twice": ("if req_id in seen:", "if False:"),
    "gz file skipped": (
        'for path in sorted((app / "logs").iterdir()):',
        'for path in sorted(p for p in (app / "logs").iterdir() if p.suffix != ".gz"):',
    ),
    "/healthz reported": ('IGNORED = {"/healthz", "/metrics"}', 'IGNORED = {"/metrics"}'),
    "/metrics reported": ('IGNORED = {"/healthz", "/metrics"}', 'IGNORED = {"/healthz"}'),
    "error threshold > 500": (
        "r.status >= SERVER_ERROR_FROM for r in requests",
        "r.status > SERVER_ERROR_FROM for r in requests",
    ),
    "p95 by int(0.95*n)": ("math.ceil(0.95 * len(latencies)) - 1", "int(0.95 * len(latencies))"),
}


def killed_by(solve_source: str, app: Path, expected: Path) -> list[str] | None:
    """Run a (mutated) solution and the verifier. Return the failing tests, or [] if all passed."""
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "solve.py"
        script.write_text(solve_source)
        env = {**os.environ, "APP_DIR": str(app), "EXPECTED_JSON": str(expected)}
        (app / "report.json").unlink(missing_ok=True)
        run = subprocess.run([sys.executable, str(script)], env=env, capture_output=True, text=True)
        if run.returncode != 0:
            return ["<solution crashed>"]
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                str(TASK_DIR / "tests" / "test_outputs.py"),
                "-q",
                "--tb=no",
                "-p",
                "no:cacheprovider",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
    return re.findall(r"^FAILED \S+::(\S+)", result.stdout, flags=re.MULTILINE)


def main() -> int:
    source = (TASK_DIR / "solution" / "solve.py").read_text()
    with tempfile.TemporaryDirectory() as tmp:
        app = Path(tmp) / "app"
        expected = Path(tmp) / "expected.json"
        import json
        from dataclasses import asdict

        truth = g.build_app(app)
        expected.write_text(json.dumps({"truth": asdict(truth), g.EXPECTED_HASH_KEY: g.file_hashes(app)}))

        baseline = killed_by(source, app, expected)
        assert baseline == [], f"unmutated solution must pass, but failed: {baseline}"

        survivors = []
        for name, (old, new) in MUTANTS.items():
            assert source.count(old) == 1, f"mutant {name!r}: pattern must occur exactly once"
            failed = killed_by(source.replace(old, new), app, expected)
            status = "killed by " + ", ".join(failed) if failed else "SURVIVED"
            print(f"{'x' if failed else '!'} {name:42} {status}")
            if not failed:
                survivors.append(name)
    print(f"\n{len(MUTANTS) - len(survivors)}/{len(MUTANTS)} mutants killed")
    return 1 if survivors else 0


if __name__ == "__main__":
    sys.exit(main())
