# terminal-bench-showcase

Two agent tasks in the [Terminal-Bench](https://www.tbench.ai/) / [Harbor](https://github.com/harbor-framework/harbor)
format, both about turning messy web-server access logs into a JSON report. The second one is meant to be
harder than the first. So far it is not.

| | `log-p95-report` | `log-incident-report` |
|---|---|---|
| Job | Per-endpoint count, error rate and p95 latency for one day | The same, plus peak hour and SLO breach, from two hosts |
| Rules are in | `instruction.md` | `/app/ops/RUNBOOK.md` (the instruction only points to it) |
| Log files | 3 (plain, rotated, gzip) | 4 (two hosts, each plain + rotated, one of them gzip) |
| Verifier | 6 tests | 8 tests |

## The tasks

`log-p95-report` has duplicate (replayed) lines, timestamps with a UTC offset, query strings, numeric path
segments that become `:id`, an excluded `/healthz`, and nearest-rank p95. All of it is written in the instruction.

`log-incident-report` moves the difficulty into the data and a runbook:

- `web-us` logs ISO timestamps in UTC; `web-eu` logs Europe/Paris wall-clock time with no offset, latency in microseconds.
- The report day is 2026-03-29, when Paris switches to summer time, so a fixed UTC+1 is wrong for part of the day.
- Latency is `dur_us // 1000` (floor). Status 499 is dropped from everything.
- `/api/v2/...` becomes `/api/...`, UUID segments become `:id`, trailing slashes are ignored, `/healthz` and `/metrics` are skipped.
- Peak hour: ties go to the earliest hour. SLO: breached only if p95 is strictly above the limit.
- Replayed lines are deduplicated by request id across hosts and files.

## Running it

Needs [uv](https://docs.astral.sh/uv/) and Python 3.12. Docker is only needed for Harbor runs.

    uv sync

Checks that run without Docker (`run_local.py` rebuilds the container's `/app` in a temp directory):

    uv run python run_local.py check                              # golden solution passes, naive one fails
    uv run python run_local.py check --task log-incident-report
    uv run python run_local.py inspect                            # what the agent sees, plus the ground truth
    uv run python log-incident-report/tools/spec_examples.py
    uv run python log-incident-report/tools/mutation_check.py
    uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run mypy log-incident-report

Running a model through Harbor (the examples use OpenRouter; put `OPENROUTER_API_KEY` in a `.env`, which is git-ignored):

    set -a; source .env; set +a
    uvx --from harbor harbor run -p log-incident-report -a terminus-2 \
      -m openrouter/<model> -k 5 --ak max_turns=25 --ak suppress_max_turns_warning=true \
      --job-name <name>

Output goes to `jobs/<name>/` (git-ignored). `uvx --from harbor harbor view jobs` opens the trajectories in a browser.
After a run, `uv run python collect_results.py` rewrites `results/trials.csv` from `jobs/`.

## Layout

| Path | What it is |
|---|---|
| `<task>/instruction.md`, `task.toml` | Prompt for the agent; metadata, timeouts, resources |
| `<task>/environment/` | `Dockerfile` and the seeded log generator, which also computes the ground truth |
| `<task>/solution/` | Golden solution, must score 1 |
| `<task>/tests/` | `test.sh` writes `/logs/verifier/reward.txt`; `test_outputs.py`; frozen `expected.json` |
| `<task>/tools/` | Regenerates `expected.json`. The second task also has a naive agent, hand-checked examples and the mutation check |
| `run_local.py`, `naive_agent.*` | Docker-free harness and a failing candidate for the first task |
| `collect_results.py`, `results/` | Script and CSV with one row per Harbor trial |

Tasks do not share code. The Dockerfile copies only the generator, runs it with a fixed seed during the build and
deletes it, so the agent cannot read how the answer was computed. The tests are copied in after the agent finishes.

## Checking the expected values

The answers for `log-incident-report` come from three checks that do not depend on each other:

1. The generator derives the truth from its own parameters (route template, UTC time), never by parsing the log
   lines. `solution/solve.py` parses the lines and shares no code with the generator.
2. `tools/spec_examples.py` has 17 log lines with answers worked out by hand in comments: the DST edge, day
   boundaries, floor vs round, a tie, an SLO equal to its limit.
3. `tools/mutation_check.py` breaks the golden solution one runbook rule at a time. The verifier has to fail for
   all 18 variants. The seed was picked so that a peak-hour tie and a count divisible by 20 exist; without them
   two variants survive.

## Results

`terminus-2` on Harbor 0.28.0, free OpenRouter models, 5 trials per cell. Cells are passed / scored trials.
All 43 trials, including the early single runs, are in [`results/trials.csv`](results/trials.csv).

| Model | `log-p95-report` | `log-incident-report` |
|---|---|---|
| `nvidia/nemotron-3-ultra-550b-a55b:free` | 5/5 | 5/5 |
| `meta/muse-ember-1.1:free` | 5/5 | 5/5 |
| `recursive/flint-v1.1:free` | 5/5 | 5/5 |
| `nvidia/nemotron-3.5-lightning:free` | 1/1 | 1/1 |
| `perplexity/sonar` (paid) | 1/1 | not scored |
| `google/gemma-4-26b-a4b-it:free`, `google/gemma-4-31b-it:free` | not scored | not scored |

"Not scored" means the provider failed before the agent did anything (rate limit, or the $3 key limit), so the
trial says nothing about the model. All gemma trials hit a rate limit. The `perplexity/sonar` run on
`log-incident-report` is the runaway described below.

The golden solution passes and the naive candidate fails in the local harness (Harbor's oracle agent was run only
on `log-p95-report`), so the verifiers do tell right from wrong. But every model that got to run passed every
trial, including on the task meant to land at 10-30%. The runbook is one readable file and the rules do not
conflict, so a model that reads it and writes a script gets there. A harder version needs something that following
the rules in order does not resolve.

Three free models on two tasks is a smoke test, not a benchmark result.

## Run limits

Always pass `--ak max_turns=25`. terminus-2 has no turn limit by default (1,000,000). One `perplexity/sonar` trial
on `log-incident-report` ran 137 turns and almost never ran a command: it kept answering that it had no terminal output
(it ran `cat` and `head` once). The whole history is resent each turn, so it sent 2.4M input tokens and cost $3.14 before
the key limit stopped it.

The 25 is about 1.25x the longest normal trial so far: 13 turns on `log-p95-report`, 20 on `log-incident-report`.
A trial stopped by the limit counts as a failure, so recheck the number when adding a task or a slower model.

Time is capped separately by `[agent] timeout_sec` in each `task.toml` (900 s and 1200 s). For slow models this is
the cap that matters: `flint-v1.1` takes 520-850 s per `log-incident-report` trial, and one trial hit the 1200 s
timeout. It still passed, because the report was already written when the agent was stopped.
