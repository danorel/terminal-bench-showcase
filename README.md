# terminal-bench-showcase

Showcase of a Terminal-Bench-style task (`log-p95-report`) in the Harbor task format.

Task: summarise rotated, messy access logs into per-endpoint count / error rate / nearest-rank p95
for 2026-03-14 UTC. The agent-facing statement is in `log-p95-report/instruction.md`.

## Layout

| Path | Role |
|---|---|
| `log-p95-report/environment/` | `Dockerfile` + `generate_data.py` (seeded log generator, also computes ground truth) |
| `log-p95-report/solution/` | Golden solution (`solve.sh` -> `solve.py`), must score 1 |
| `log-p95-report/tests/` | Verifier (`test_outputs.py`) and frozen `expected.json` |
| `log-p95-report/tools/make_expected.py` | Regenerates `expected.json`; run after any change to the generator |
| `run_local.py`, `naive_agent.*` | Docker-free harness and a typical failing candidate (should score 0) |

## Usage

    uv sync
    uv run python run_local.py solution   # reward = 1
    uv run python run_local.py naive      # reward = 0
    uv run python run_local.py inspect    # what the agent sees + ground truth
    uv run ruff check . && uv run ruff format --check . && uv run mypy

Task files stay self-contained (no shared package): the Dockerfile copies only `generate_data.py`,
and the verifier runs from `/tests`. `solve.py` intentionally duplicates `normalise`/p95 so the
solution is independent of the ground-truth code.
