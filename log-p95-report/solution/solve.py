"""Golden solution: build /app/report.json from the rotated access logs.

Must score 1.0 on the verifier, otherwise the task itself is broken.
Deliberately independent of ``environment/generate_data.py`` so the expected
answer and the solution do not share parsing code.
"""

from __future__ import annotations

import gzip
import json
import math
import os
import re
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

TARGET_DATE = "2026-03-14"
HEALTHCHECK = "/healthz"
# Oldest first; the order does not change the result but keeps "first seen" deterministic.
LOG_FILES = ["access.log.2.gz", "access.log.1", "access.log"]
LINE = re.compile(r"^(\S+) (?:GET|POST) (\S+) (\d{3}) (\d+)ms req=([0-9a-f]+)$")


@dataclass(frozen=True)
class Request:
    """One valid log line."""

    timestamp: datetime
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

    @property
    def utc_date(self) -> str:
        return self.timestamp.astimezone(UTC).strftime("%Y-%m-%d")


@dataclass(frozen=True)
class EndpointStats:
    """One entry of the report's ``endpoints`` list (field order = JSON key order)."""

    endpoint: str
    count: int
    error_rate: float
    p95_ms: int

    @classmethod
    def from_requests(cls, endpoint: str, requests: list[Request]) -> EndpointStats:
        latencies = sorted(r.latency_ms for r in requests)
        errors = sum(r.is_error for r in requests)
        return cls(
            endpoint=endpoint,
            count=len(requests),
            error_rate=round(errors / len(requests), 4),
            p95_ms=latencies[math.ceil(0.95 * len(latencies)) - 1],  # nearest-rank
        )


@dataclass(frozen=True)
class Report:
    date: str
    endpoints: list[EndpointStats]


def read_requests(logs_dir: Path) -> Iterator[Request]:
    """Yield each valid, unique request across all log files."""
    seen: set[str] = set()
    for name in LOG_FILES:
        opener = gzip.open if name.endswith(".gz") else open
        with opener(logs_dir / name, "rt") as f:
            for raw in f:
                match = LINE.match(raw.rstrip("\n"))
                if not match:
                    continue  # malformed
                ts, path, status, latency, req_id = match.groups()
                if req_id in seen:
                    continue  # replayed by the shipper
                seen.add(req_id)
                yield Request(datetime.fromisoformat(ts), path, int(status), int(latency))


def build_report(logs_dir: Path) -> Report:
    groups: dict[str, list[Request]] = {}
    for request in read_requests(logs_dir):
        if request.utc_date == TARGET_DATE and request.endpoint != HEALTHCHECK:
            groups.setdefault(request.endpoint, []).append(request)

    return Report(
        date=TARGET_DATE,
        endpoints=[EndpointStats.from_requests(name, rs) for name, rs in sorted(groups.items())],
    )


def main() -> None:
    app = Path(os.environ.get("APP_DIR", "/app"))
    report = build_report(app / "logs")
    (app / "report.json").write_text(json.dumps(asdict(report), indent=2))


if __name__ == "__main__":
    main()
