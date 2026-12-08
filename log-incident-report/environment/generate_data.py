"""Deterministic generator for the two-host access logs of the incident-report task.

Runs at image build time (see Dockerfile). Besides the logs it writes ``ops/slo.json`` and copies
``ops/RUNBOOK.md`` next to itself into the app directory. It also returns the *ground truth*.

The ground truth never depends on parsing the log lines the solver has to parse: every endpoint
name is derived from the route template the request was generated from, and every timestamp
starts out as a UTC ``datetime`` before it is rendered into a host-specific format.

The order of RNG calls is part of the contract: changing it changes the generated logs and
invalidates ``tests/expected.json`` (re-run ``tools/make_expected.py`` if that is ever intended).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import random
import shutil
import sys
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

# Europe/Paris switches to summer time on this day (01:00 UTC), so a fixed offset is wrong for
# part of the web-eu lines inside the UTC window.
TARGET_DATE = "2026-03-29"
PARIS = ZoneInfo("Europe/Paris")
US, EU = "web-us", "web-eu"
HOSTS = [US, EU]

# (template, belongs to the /api tree). Reported endpoint = "/api" + template with {id} -> :id.
ROUTES = [
    ("/orders", True),
    ("/orders/{id}", True),
    ("/users/{id}", True),
    ("/search", True),
    ("/healthz", False),
    ("/metrics", False),
]
IGNORED_ENDPOINTS = {"/healthz", "/metrics"}
API_PREFIXES = ["/api", "/api/v2"]
METHODS = ["GET", "POST"]
STATUSES = [200, 201, 204, 301, 404, 499, 500, 502, 503]
STATUS_WEIGHTS = [58, 8, 4, 3, 10, 5, 5, 4, 3]
CLIENT_ABORT = 499
SERVER_ERROR_FROM = 500
# SLO limit = that day's p95 + offset, so the boundary rules are exercised on purpose:
#   offset 0  -> p95 is exactly at the limit (not a breach: the comparison is strict);
#   offset -1 -> one millisecond over the limit (a breach);
#   offset 40 -> comfortably inside the limit.
# /api/search deliberately has no entry (slo_breached must be null).
SLO_OFFSETS_MS = {"/api/orders": 0, "/api/orders/:id": -1, "/api/users/:id": 40}

# Seed chosen on purpose (see tools/mutation_check.py): with it, /api/orders has a tie for the peak hour
# and /api/search has a count divisible by 20, the only case where nearest-rank p95
# (ceil(0.95 n) - 1) differs from int(0.95 n). Changing the seed can silently remove those cases.
DEFAULT_SEED = 2030
DEFAULT_N_RECORDS = 20000
WINDOW_START = datetime(2026, 3, 28, 12, tzinfo=UTC)
WINDOW_HOURS = 48
UUID_PROB = 0.3
TRAILING_SLASH_PROB = 0.1
QUERY_STRING_PROB = 0.15
DUPLICATE_FRACTION = 0.05  # share of a host's lines the shipper replays
N_JUNK_LINES_PER_HOST = 25

JUNK_LINES = {
    US: [
        "-- logrotate: rotated at 2026-03-29T03:00:01Z --",
        "",
        "2026-03-29T09:15:02Z GET /api/ord",
        "2026-03-29T09:15:02Z GET /api/search 200 ms req=zz",
        "kernel: oom-killer invoked",
    ],
    EU: [
        "systemd[1]: Started Rotate log files.",
        "",
        'ts="2026-03-29 10:15:02" method=GET path=/api/orders status=200',
        'ts="2026-03-29 10:15:02" method=GET path=/api/search status=abc dur_us=1000 req=zz',
        'ts="2026-03-29 10:1',
    ],
}

EXPECTED_HASH_KEY = "files_sha256"


@dataclass(frozen=True)
class Record:
    """One clean request, before it is rendered into a (possibly corrupted) log line."""

    ts_utc: datetime
    host: str
    method: str
    path: str  # as logged: prefix, id, trailing slash and query string included
    endpoint: str  # ground-truth name taken from the route template
    status: int
    dur_us: int
    req: str

    @property
    def latency_ms(self) -> int:
        return self.dur_us // 1000

    @property
    def line(self) -> str:
        if self.host == US:
            return (
                f"{self.ts_utc:%Y-%m-%dT%H:%M:%SZ} {self.method} {self.path} "
                f"{self.status} {self.latency_ms}ms req={self.req}"
            )
        local = self.ts_utc.astimezone(PARIS)
        return (
            f'ts="{local:%Y-%m-%d %H:%M:%S}" method={self.method} path={self.path} '
            f"status={self.status} dur_us={self.dur_us} req={self.req}"
        )


@dataclass(frozen=True)
class EndpointStats:
    """One entry of the expected report's ``endpoints`` list."""

    endpoint: str
    count: int
    error_rate: float
    p95_ms: int
    peak_hour_utc: int
    slo_breached: bool | None

    @classmethod
    def from_records(cls, endpoint: str, records: list[Record], slo: dict[str, int]) -> EndpointStats:
        latencies = sorted(r.latency_ms for r in records)
        errors = sum(r.status >= SERVER_ERROR_FROM for r in records)
        p95 = latencies[math.ceil(0.95 * len(latencies)) - 1]  # nearest-rank
        per_hour = Counter(r.ts_utc.hour for r in records)
        peak_hour = min(per_hour, key=lambda h: (-per_hour[h], h))  # ties: earliest hour
        limit = slo.get(endpoint)
        return cls(
            endpoint=endpoint,
            count=len(records),
            error_rate=round(errors / len(records), 4),
            p95_ms=p95,
            peak_hour_utc=peak_hour,
            slo_breached=None if limit is None else p95 > limit,
        )


@dataclass(frozen=True)
class Report:
    """The ground-truth report the verifier compares against."""

    date: str
    endpoints: list[EndpointStats]


def _random_id(rng: random.Random) -> str:
    if rng.random() < UUID_PROB:
        return str(uuid.UUID(int=rng.getrandbits(128), version=4))
    return str(rng.randrange(1, 99999))


def _generate_records(rng: random.Random, n: int) -> list[Record]:
    records: list[Record] = []
    used_ids: set[str] = set()
    for _ in range(n):
        ts = WINDOW_START + timedelta(seconds=rng.randrange(0, WINDOW_HOURS * 3600))
        host = rng.choice(HOSTS)
        template, in_api = rng.choice(ROUTES)
        prefix = rng.choice(API_PREFIXES) if in_api else ""
        path = prefix + template.replace("{id}", _random_id(rng))
        endpoint = ("/api" if in_api else "") + template.replace("{id}", ":id")
        if rng.random() < TRAILING_SLASH_PROB:
            path += "/"
        if rng.random() < QUERY_STRING_PROB:
            path += f"?page={rng.randrange(1, 5)}"
        status = rng.choices(STATUSES, STATUS_WEIGHTS)[0]
        latency_ms = max(1, int(rng.lognormvariate(4.6, 0.7)))
        dur_us = latency_ms * 1000 + rng.randrange(1000)  # sub-millisecond part: floor vs round matters
        req = f"{rng.getrandbits(32):08x}"
        while req in used_ids:  # request ids are unique; only the shipper creates duplicates
            req = f"{rng.getrandbits(32):08x}"
        used_ids.add(req)
        records.append(Record(ts, host, rng.choice(METHODS), path, endpoint, status, dur_us, req))
    return records


def _ground_truth(records: list[Record]) -> tuple[Report, dict[str, int]]:
    """Return the expected report and the ``ops/slo.json`` limits derived from it."""
    groups: dict[str, list[Record]] = {}
    for r in records:
        counted = (
            r.ts_utc.strftime("%Y-%m-%d") == TARGET_DATE
            and r.endpoint not in IGNORED_ENDPOINTS
            and r.status != CLIENT_ABORT
        )
        if counted:
            groups.setdefault(r.endpoint, []).append(r)
    p95 = {name: EndpointStats.from_records(name, rs, {}).p95_ms for name, rs in groups.items()}
    slo = {name: p95[name] + offset for name, offset in SLO_OFFSETS_MS.items()}
    report = Report(
        date=TARGET_DATE,
        endpoints=[EndpointStats.from_records(name, rs, slo) for name, rs in sorted(groups.items())],
    )
    return report, slo


def _host_files(rng: random.Random, host: str, records: list[Record]) -> tuple[bytes, bytes]:
    """Return ``(older, newer)`` file contents for one host: split, replayed duplicates, junk, shuffle."""
    records = sorted((r for r in records if r.host == host), key=lambda r: r.ts_utc)
    half = len(records) // 2
    files = [[r.line for r in records[:half]], [r.line for r in records[half:]]]
    for r in rng.sample(records, int(len(records) * DUPLICATE_FRACTION)):
        files[rng.randrange(2)].append(r.line)
    for _ in range(N_JUNK_LINES_PER_HOST):
        files[rng.randrange(2)].append(rng.choice(JUNK_LINES[host]))
    for lines in files:
        rng.shuffle(lines)
    older, newer = (("\n".join(lines) + "\n").encode() for lines in files)
    return older, newer


def _write_logs(logs_dir: Path, rng: random.Random, records: list[Record]) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    us_older, us_newer = _host_files(rng, US, records)
    eu_older, eu_newer = _host_files(rng, EU, records)
    (logs_dir / "web-us.log").write_bytes(us_newer)
    # mtime=0 keeps the gzip bytes deterministic.
    with (
        open(logs_dir / "web-us.log.1.gz", "wb") as raw,
        gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz,
    ):
        gz.write(us_older)
    (logs_dir / "web-eu.log").write_bytes(eu_newer)
    (logs_dir / "web-eu.log.1").write_bytes(eu_older)


def build_app(app: Path, seed: int = DEFAULT_SEED, n: int = DEFAULT_N_RECORDS) -> Report:
    """Create ``logs/`` and ``ops/`` under ``app`` and return the ground-truth :class:`Report`."""
    rng = random.Random(seed)
    records = _generate_records(rng, n)
    truth, slo = _ground_truth(records)
    _write_logs(app / "logs", rng, records)
    ops = app / "ops"
    ops.mkdir(parents=True, exist_ok=True)
    (ops / "slo.json").write_text(json.dumps(slo, indent=2) + "\n")
    shutil.copyfile(Path(__file__).parent / "ops" / "RUNBOOK.md", ops / "RUNBOOK.md")
    return truth


def file_hashes(app: Path) -> dict[str, str]:
    """sha256 of every input file's *decompressed* content, keyed by ``<dir>/<name>``."""

    def content(p: Path) -> bytes:
        return gzip.decompress(p.read_bytes()) if p.suffix == ".gz" else p.read_bytes()

    files = [*sorted((app / "logs").glob("*")), *sorted((app / "ops").glob("*"))]
    return {f"{p.parent.name}/{p.name}": hashlib.sha256(content(p)).hexdigest() for p in files}


def is_junk(host: str, line: str) -> bool:
    """True for the lines the runbook calls malformed (used by ``run_local.py inspect``)."""
    return line in JUNK_LINES[host]


if __name__ == "__main__":
    build_app(Path(sys.argv[1] if len(sys.argv) > 1 else "/app"))
