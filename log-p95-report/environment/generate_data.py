"""Deterministic generator for the messy access logs the agent has to analyse.

Runs at image build time (see Dockerfile). Also returns the *ground truth*,
computed from the clean records BEFORE they are corrupted, so the expected
answer never depends on the same parsing code the solver has to write.

The order of RNG calls is part of the contract: changing it changes the
generated logs and invalidates ``tests/expected.json`` (re-run
``tools/make_expected.py`` if that is ever intended).
"""

from __future__ import annotations

import gzip
import hashlib
import math
import random
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

TARGET_DATE = "2026-03-14"
HEALTHCHECK = "/healthz"
ENDPOINTS = ["/api/orders", "/api/orders/{id}", "/api/users/{id}", "/api/search", HEALTHCHECK]
OFFSETS_H = [0, 2, -5, 9]  # log lines carry a local timestamp with this UTC offset
METHODS = ["GET", "POST"]
STATUSES = [200, 201, 204, 301, 404, 500, 502, 503]
STATUS_WEIGHTS = [60, 8, 4, 3, 10, 6, 5, 4]

DEFAULT_SEED = 1337
DEFAULT_N_RECORDS = 3000
WINDOW_START = datetime(2026, 3, 13, 12, tzinfo=UTC)
WINDOW_HOURS = 48
QUERY_STRING_PROB = 0.15
DUPLICATE_FRACTION = 0.05  # share of records the "shipper" replays
N_JUNK_LINES = 40
N_FILES = 3  # access.log.2.gz (oldest), access.log.1, access.log (newest)

# Lines the parser must skip: rotation notices, blanks, truncated/garbled lines.
JUNK_LINES = [
    "-- logrotate: rotated at 2026-03-14T03:00:01Z --",
    "",
    "2026-03-14T09:15:02+02:00 GET /api/ord",
    "kernel: oom-killer invoked",
    "2026-03-14T09:15:02+02:00 GET /api/search 200 ms req=zz",
]


@dataclass(frozen=True)
class Record:
    """One clean request, before it is rendered into a (possibly corrupted) log line."""

    ts_utc: datetime
    line: str
    path: str
    status: int
    latency_ms: int

    @property
    def endpoint(self) -> str:
        """Path without query string, all-digit segments replaced by ``:id``."""
        path = self.path.split("?", 1)[0]
        return "/".join(":id" if seg.isdigit() else seg for seg in path.split("/"))

    @property
    def is_error(self) -> bool:
        return self.status >= 500


@dataclass(frozen=True)
class EndpointStats:
    """One entry of the expected report's ``endpoints`` list."""

    endpoint: str
    count: int
    error_rate: float
    p95_ms: int

    @classmethod
    def from_records(cls, endpoint: str, records: list[Record]) -> EndpointStats:
        latencies = sorted(r.latency_ms for r in records)
        errors = sum(r.is_error for r in records)
        return cls(
            endpoint=endpoint,
            count=len(records),
            error_rate=round(errors / len(records), 4),
            p95_ms=latencies[math.ceil(0.95 * len(latencies)) - 1],  # nearest-rank
        )


@dataclass(frozen=True)
class Report:
    """The ground-truth report the verifier compares against."""

    date: str
    endpoints: list[EndpointStats]


def _generate_records(rng: random.Random, n: int) -> list[Record]:
    records = []
    for _ in range(n):
        ts = WINDOW_START + timedelta(seconds=rng.randrange(0, WINDOW_HOURS * 3600))
        local = ts.astimezone(timezone(timedelta(hours=rng.choice(OFFSETS_H))))
        path = rng.choice(ENDPOINTS).replace("{id}", str(rng.randrange(1, 99999)))
        if rng.random() < QUERY_STRING_PROB:
            path += f"?page={rng.randrange(1, 5)}"
        status = rng.choices(STATUSES, STATUS_WEIGHTS)[0]
        latency = max(1, int(rng.lognormvariate(4.6, 0.7)))
        line = (
            f"{local.isoformat()} {rng.choice(METHODS)} {path} "
            f"{status} {latency}ms req={rng.getrandbits(32):08x}"
        )
        records.append(Record(ts, line, path, status, latency))
    return records


def _ground_truth(records: list[Record]) -> Report:
    groups: dict[str, list[Record]] = {}
    for r in records:
        if r.ts_utc.strftime("%Y-%m-%d") == TARGET_DATE and r.endpoint != HEALTHCHECK:
            groups.setdefault(r.endpoint, []).append(r)

    return Report(
        date=TARGET_DATE,
        endpoints=[EndpointStats.from_records(name, rs) for name, rs in sorted(groups.items())],
    )


def _split_and_corrupt(rng: random.Random, records: list[Record]) -> list[list[str]]:
    """Split records into rotated files, then add replayed duplicates, junk and shuffling."""
    records = sorted(records, key=lambda r: r.ts_utc)
    size = len(records) // N_FILES
    files = [[r.line for r in records[i * size : (i + 1) * size]] for i in range(N_FILES - 1)]
    files.append([r.line for r in records[(N_FILES - 1) * size :]])

    for r in rng.sample(records, int(len(records) * DUPLICATE_FRACTION)):
        files[rng.randrange(N_FILES)].append(r.line)
    for _ in range(N_JUNK_LINES):
        files[rng.randrange(N_FILES)].append(rng.choice(JUNK_LINES))
    for lines in files:
        rng.shuffle(lines)
    return files


def _write_logs(outdir: Path, files: list[list[str]]) -> None:
    oldest, middle, newest = (("\n".join(lines) + "\n").encode() for lines in files)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "access.log").write_bytes(newest)
    (outdir / "access.log.1").write_bytes(middle)
    # mtime=0 keeps the gzip bytes (and so the sha256 check in the verifier) deterministic.
    with (
        open(outdir / "access.log.2.gz", "wb") as raw,
        gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz,
    ):
        gz.write(oldest)


def build(outdir: Path, seed: int = DEFAULT_SEED, n: int = DEFAULT_N_RECORDS) -> Report:
    """Write the three log files into ``outdir`` and return the ground-truth :class:`Report`."""
    rng = random.Random(seed)
    records = _generate_records(rng, n)
    truth = _ground_truth(records)
    _write_logs(outdir, _split_and_corrupt(rng, records))
    return truth


def logs_sha256(outdir: Path) -> dict[str, str]:
    """sha256 of each log file's *decompressed* content, keyed by file name."""

    def content(p: Path) -> bytes:
        return gzip.decompress(p.read_bytes()) if p.suffix == ".gz" else p.read_bytes()

    return {p.name: hashlib.sha256(content(p)).hexdigest() for p in sorted(outdir.glob("access.log*"))}


if __name__ == "__main__":
    build(Path(sys.argv[1] if len(sys.argv) > 1 else "/app/logs"))
