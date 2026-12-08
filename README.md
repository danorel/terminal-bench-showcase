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

## Harbor runs

Run with Harbor 0.28.0 (`uvx --from harbor harbor run -p log-p95-report ...`), one trial each,
models via OpenRouter (`OPENROUTER_API_KEY` in `.env`, not committed).

| Agent | Model | Result |
|---|---|---|
| oracle | – | reward 1.0 |
| terminus-2 | `openrouter/nvidia/nemotron-3.5-lightning:free` | reward 1.0 (1 trial) |
| terminus-2 | `openrouter/perplexity/sonar` | reward 1.0 (1 trial, 32 s) |
| terminus-2 | `openrouter/google/gemma-4-31b-it:free` | not evaluated: upstream `RateLimitError` in 2 attempts, 0 tokens used |

This is a single custom task in the Harbor/Terminal-Bench task format, not a run of the
Terminal-Bench benchmark, and one trial per model is not a statistically meaningful comparison.
