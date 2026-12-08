"""Collect every Harbor trial under ``jobs/`` into ``results/trials.csv`` and print a summary table.

``jobs/`` is git-ignored (37 MB of recordings and trajectories); the CSV keeps one row per trial so the
numbers in the README can be checked and rebuilt.

    uv run python collect_results.py            # rewrite results/trials.csv, print the summary
"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parent
JOBS = ROOT / "jobs"
OUT = ROOT / "results" / "trials.csv"

# The provider failed before the agent could work: the trial says nothing about the model.
INFRA_ERRORS = {"RateLimitError", "APIError"}
COLUMNS = [
    "job", "task", "agent", "model", "reward", "exception", "scored",
    "agent_steps", "agent_seconds", "input_tokens", "output_tokens", "cost_usd", "started_at",
]  # fmt: skip


def seconds(block: dict[str, Any] | None) -> float | None:
    if not block or not block.get("started_at") or not block.get("finished_at"):
        return None
    start = datetime.fromisoformat(block["started_at"])
    return (datetime.fromisoformat(block["finished_at"]) - start).total_seconds()


def agent_steps(trial_dir: Path) -> int | None:
    path = trial_dir / "agent" / "trajectory.json"
    if not path.exists():
        return None
    return sum(1 for s in json.loads(path.read_text())["steps"] if s["source"] == "agent")


def row(job: str, trial_dir: Path) -> dict[str, Any]:
    r = json.loads((trial_dir / "result.json").read_text())
    info = r.get("agent_info") or {}
    usage = r.get("agent_result") or {}
    exception = (r.get("exception_info") or {}).get("exception_type")
    reward = ((r.get("verifier_result") or {}).get("rewards") or {}).get("reward")
    secs = seconds(r.get("agent_execution"))
    return {
        "job": job,
        "task": r["task_name"],
        "agent": info.get("name"),
        "model": (info.get("model_info") or {}).get("name"),
        "reward": reward,
        "exception": exception,
        "scored": exception not in INFRA_ERRORS and reward is not None,
        "agent_steps": agent_steps(trial_dir),
        "agent_seconds": None if secs is None else round(secs),
        "input_tokens": usage.get("n_input_tokens"),
        "output_tokens": usage.get("n_output_tokens"),
        "cost_usd": usage.get("cost_usd"),
        "started_at": r.get("started_at"),
    }


def collect() -> list[dict[str, Any]]:
    rows = [
        row(trial.parent.parent.name, trial.parent)
        for trial in sorted(JOBS.glob("*/*/result.json"))
        if (trial.parent / "config.json").exists()
    ]
    return sorted(rows, key=lambda r: (r["task"], str(r["model"]), r["job"], r["started_at"] or ""))


def summary(rows: list[dict[str, Any]]) -> str:
    cells: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        cells[(str(r["model"]), r["task"])].append(r)
    tasks = sorted({r["task"] for r in rows})
    lines = ["| Agent / model | " + " | ".join(tasks) + " |", "|---|" + "---|" * len(tasks)]
    for model in sorted({m for m, _ in cells}):
        parts = []
        for task in tasks:
            trials = cells.get((model, task), [])
            scored = [t for t in trials if t["scored"]]
            infra = len(trials) - len(scored)
            passed = sum(1 for t in scored if t["reward"] == 1.0)
            text = f"{passed}/{len(scored)}" if scored else "-"
            parts.append(text + (f" (+{infra} not scored)" if infra else ""))
        agent = next(r["agent"] for r in rows if str(r["model"]) == model)
        lines.append(f"| {agent}{'' if model == 'None' else ' / ' + model} | " + " | ".join(parts) + " |")
    return "\n".join(lines)


def main() -> None:
    rows = collect()
    OUT.parent.mkdir(exist_ok=True)
    with OUT.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} trials -> {OUT.relative_to(ROOT)}\n")
    print(summary(rows))


if __name__ == "__main__":
    main()
