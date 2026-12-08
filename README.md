# terminal-bench-showcase

Showcase of two Terminal-Bench-style tasks in the Harbor task format: `log-p95-report` (every rule is
spelled out in the instruction) and the harder `log-incident-report` (the rules live in a runbook the
agent must read, and the data has traps that only show up when you look at it).

Task: summarise rotated, messy access logs into per-endpoint count / error rate / nearest-rank p95
for 2026-03-14 UTC. The agent-facing statement is in `log-p95-report/instruction.md`.

## Tasks

| Task | What makes it hard |
|---|---|
| `log-p95-report` | Rotated + gz logs, replayed lines, UTC conversion, query strings, nearest-rank p95. All rules are in `instruction.md`. |
| `log-incident-report` | Two hosts with different formats; Europe/Paris wall-clock time across the 2026-03-29 DST switch; microsecond latencies (floor, not round); client aborts (499) excluded; `/api/v2` prefixes, UUIDs and trailing slashes; peak-hour ties; SLO comparison at the exact boundary. Rules are in `/app/ops/RUNBOOK.md`, not in the instruction. |

## Layout

| Path | Role |
|---|---|
| `log-p95-report/environment/` | `Dockerfile` + `generate_data.py` (seeded log generator, also computes ground truth) |
| `log-p95-report/solution/` | Golden solution (`solve.sh` -> `solve.py`), must score 1 |
| `log-p95-report/tests/` | Verifier (`test_outputs.py`) and frozen `expected.json` |
| `log-p95-report/tools/make_expected.py` | Regenerates `expected.json`; run after any change to the generator |
| `log-incident-report/` | Same layout, plus `environment/ops/RUNBOOK.md` and `tools/` (naive candidate, mutation check, hand-verified example) |
| `run_local.py`, `naive_agent.*` | Docker-free harness and a typical failing candidate (should score 0) |

## Usage

    uv sync
    uv run python run_local.py solution   # reward = 1
    uv run python run_local.py naive      # reward = 0
    uv run python run_local.py inspect    # what the agent sees + ground truth
    uv run python run_local.py check      # solution must pass AND naive must fail
    uv run python run_local.py check --task log-incident-report   # same for the harder task
    uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run mypy log-incident-report

(mypy runs once per task because both tasks have a `generate_data.py`.)

Task files stay self-contained (no shared package): the Dockerfile copies only `generate_data.py`,
and the verifier runs from `/tests`. `solve.py` intentionally duplicates `normalise`/p95 so the
solution is independent of the ground-truth code.

## How the expected values are trusted

Nobody sums thousands of log lines by hand. Instead `log-incident-report` stacks three checks:

1. **Independent derivation.** `generate_data.py` computes the truth from the *generation parameters*
   (route template, UTC timestamp), never by parsing the log lines. `solution/solve.py` parses the lines
   and shares no code with it. `tests/expected.json` is frozen from the generator.
2. **Hand-verified example.** `tools/spec_examples.py` has 17 log lines whose answers are worked out on
   paper in comments (DST edge, window boundaries, floor vs round, tie, SLO equal to the limit). The golden
   solution must reproduce them.
3. **Mutation check.** `tools/mutation_check.py` breaks the golden solution one runbook rule at a time
   (18 mutants) and requires the verifier to fail for each. The seed is chosen so that a peak-hour tie and a
   count divisible by 20 exist; without them two of the mutants survive.

Run `python log-incident-report/tools/spec_examples.py` and `python log-incident-report/tools/mutation_check.py`.

## Calibration (not run yet)

`log-incident-report` has not been run against a model. Before claiming a difficulty, run several trials
per model and compare with the 10-30% target, for example:

    uvx --from harbor harbor run -p log-incident-report -a terminus-2 -m <model> -k 5

The Dockerfile of this task was written to the Harbor docs but has not been built here: the sandbox it was
authored in had no Docker daemon.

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
