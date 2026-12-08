# terminal-bench-showcase

Two hand-built [Terminal-Bench](https://www.tbench.ai/)-style tasks in the [Harbor](https://github.com/harbor-framework/harbor)
task format, plus the tooling to check that they are well made: a golden solution, a failing "naive"
candidate, a hand-verified example set and a mutation check for the verifier.

The goal is not a leaderboard. It is to show what a *good* agent task looks like (self-contained, deterministic,
graded by behaviour, hard to pass by accident) and how to find out whether it really is.

| | `log-p95-report` | `log-incident-report` |
|---|---|---|
| Idea | Summarise rotated, messy access logs into per-endpoint count / error rate / p95 | Same report from two hosts with different formats, driven by an ops runbook |
| Where the rules live | All in `instruction.md` | In `/app/ops/RUNBOOK.md`; the instruction only points to it |
| Log sources | 3 files (plain, rotated, gzip) | 2 hosts, 4 files (plain, rotated, gzip) |
| Metrics | `count`, `error_rate`, `p95_ms` | the above + `peak_hour_utc`, `slo_breached` |
| Verifier checks | 6 tests | 8 tests |

## The tasks

**`log-p95-report`**: replayed (duplicate) lines, UTC conversion from offset timestamps, query strings,
numeric path segments to `:id`, `/healthz` excluded, nearest-rank p95 (not interpolated). Every rule is
spelled out for the agent.

**`log-incident-report`**: the same kind of work, with the traps moved into the data and a runbook:

- two hosts, two line formats; `web-eu` logs wall-clock **Europe/Paris** time with no offset, in microseconds;
- the day is **2026-03-29**, when Paris switches to summer time, so a fixed UTC+1 offset is wrong;
- latency is `dur_us // 1000` (floor, not round); status `499` (client hang-up) is dropped entirely;
- `/api/v2/...` prefixes, UUID segments and trailing slashes are normalised; `/healthz` and `/metrics` are ignored;
- peak hour with ties (earliest wins) and an SLO comparison that is strict at the exact boundary;
- the shipper replays lines, so a request id counts once across hosts and files.

## Quick start

Requirements: [uv](https://docs.astral.sh/uv/), Python 3.12. Docker is only needed to run through Harbor.

    uv sync

Docker-free checks (a local harness re-creates the container's `/app`):

    uv run python run_local.py check                              # golden solution passes, naive fails
    uv run python run_local.py check --task log-incident-report   # same for the harder task
    uv run python run_local.py inspect                            # what the agent sees + ground truth
    uv run python log-incident-report/tools/spec_examples.py      # hand-computed examples
    uv run python log-incident-report/tools/mutation_check.py     # 18/18 mutants must be killed
    uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run mypy log-incident-report

Run an agent on a task through Harbor (needs Docker and a model key; the examples use OpenRouter, with
`OPENROUTER_API_KEY` in a `.env` that is not committed):

    set -a; source .env; set +a
    uvx --from harbor harbor run -p log-incident-report -a terminus-2 \
      -m openrouter/<model> -k 5 --ak max_turns=25 --ak suppress_max_turns_warning=true \
      --job-name <name>

Results land in `jobs/<name>/` (git-ignored); `uvx --from harbor harbor view jobs` opens a browser view of the
trajectories.

## Repository layout

| Path | Role |
|---|---|
| `<task>/instruction.md` | What the agent is told |
| `<task>/task.toml` | Metadata, agent / verifier timeouts, resources |
| `<task>/environment/` | `Dockerfile` and `generate_data.py` (seeded generator; also computes the ground truth) |
| `<task>/solution/` | Golden solution (`solve.sh` runs `solve.py`); must score 1 |
| `<task>/tests/` | Verifier (`test.sh` writes `/logs/verifier/reward.txt`, `test_outputs.py`) and frozen `expected.json` |
| `<task>/tools/` | Regenerate `expected.json`; for the harder task also the naive candidate, spec examples, mutation check |
| `run_local.py`, `naive_agent.*` | Docker-free harness and a typical failing candidate for `log-p95-report` |

Each task is self-contained (no shared package). The Dockerfile copies only the generator, runs it with a fixed
seed at build time and deletes it, so the agent cannot read the ground-truth logic. The verifier is copied in
only after the agent finishes.

## Why trust the expected values

Nobody sums thousands of log lines by hand, so `log-incident-report` stacks three independent checks:

1. **Independent derivation.** The generator computes the truth from the *generation parameters* (route
   template, UTC timestamp), never by parsing the log lines. `solution/solve.py` parses the lines and shares no
   code with it. `tests/expected.json` is frozen from the generator.
2. **Hand-verified example.** `tools/spec_examples.py` has 17 log lines whose answers are worked out on paper in
   comments (DST edge, window boundaries, floor vs round, tie, SLO equal to the limit).
3. **Mutation check.** `tools/mutation_check.py` breaks the golden solution one runbook rule at a time and requires
   the verifier to fail for each of the 18 mutants. The seed is chosen so that a peak-hour tie and a count divisible
   by 20 exist; without them two mutants survive.

## Results

`terminus-2` agent through Harbor 0.28.0, free OpenRouter models, 5 trials each (`-k 5`).
The cell is passed trials / valid trials.

| Model | `log-p95-report` | `log-incident-report` |
|---|---|---|
| `nvidia/nemotron-3-ultra-550b-a55b:free` | 5/5 | 5/5 |
| `meta/muse-ember-1.1:free` | 5/5 | pending |
| `recursive/flint-v1.1:free` | 5/5 | pending |
| `google/gemma-4-26b-a4b-it:free` | not evaluated | not run |

`not evaluated`: all 5 trials failed with an upstream `RateLimitError` before the agent produced anything, which
says nothing about the model, so they are not counted as failures.

What this shows, and what it does not:

- The oracle solution scores 1 on both tasks and the naive candidate scores 0, so the verifiers separate right from wrong.
- **Neither task is hard for these models yet.** Every model that ran passed every trial, including the one
  designed to land around 10-30%. The harder task adds many rules, but they are all stated in one readable file;
  a stronger trap would need ambiguity that cannot be resolved by following the rules in order.
- These are three small-to-medium free models on two tasks. This is not a run of the Terminal-Bench benchmark and
  proves nothing about model quality.

## Run limits

Use `--ak max_turns=25` for every experiment on these two tasks. terminus-2 has no turn limit by default
(1,000,000), so a model that cannot follow the output format can loop and bill for hours: one
`perplexity/sonar` trial ran 137 turns, sent 2.4M input tokens (the whole history is resent each turn) and
cost $3.14 without doing any work.

Where 25 comes from: across 31 trials, the slowest normal trial used 11 turns (`log-p95-report`) and 8
(`log-incident-report`); 25 is about 2x the maximum. A trial cut off by the limit is scored as a failure, so
a slow or weak model can lose reward to it; recheck the number if a new task or model needs more turns.
Time is bounded separately by `[agent] timeout_sec` in each `task.toml` (900 s / 1200 s).
