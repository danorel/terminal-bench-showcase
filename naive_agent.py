"""What a typical model does on the first try (should score 0 on the verifier).

Known mistakes, on purpose:
  * reads access.log only (forgets the .1 and .gz rotations);
  * trusts the local date instead of converting to UTC;
  * keeps query strings in the endpoint and never excludes /healthz;
  * counts replayed lines;
  * uses linearly interpolated p95 (numpy-style) instead of nearest-rank.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path

TARGET_DATE = "2026-03-14"


@dataclass(frozen=True)
class Request:
    endpoint: str
    status: int
    latency_ms: int

    @classmethod
    def parse(cls, line: str) -> Request | None:
        parts = line.split()
        if len(parts) != 6:
            return None
        ts, _method, path, status, latency, _req = parts
        try:
            status_code, latency_ms = int(status), int(latency.rstrip("ms"))
        except ValueError:  # the agent adds this try after the first crash
            return None
        if not ts.startswith(TARGET_DATE):  # BUG: local date, not UTC
            return None
        return cls(re.sub(r"/\d+", "/:id", path), status_code, latency_ms)  # BUG: keeps ?page=2


@dataclass(frozen=True)
class EndpointStats:
    endpoint: str
    count: int
    error_rate: float
    p95_ms: int

    @classmethod
    def from_requests(cls, endpoint: str, requests: list[Request]) -> EndpointStats:
        latencies = sorted(r.latency_ms for r in requests)
        errors = sum(r.status >= 500 for r in requests)
        return cls(
            endpoint, len(requests), round(errors / len(requests), 4), round(interpolated_p95(latencies))
        )


def interpolated_p95(sorted_values: list[int]) -> float:  # BUG: should be nearest-rank
    k = 0.95 * (len(sorted_values) - 1)
    lo = int(k)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (k - lo) * (sorted_values[hi] - sorted_values[lo])


def main() -> None:
    app = Path(os.environ.get("APP_DIR", "/app"))
    groups: dict[str, list[Request]] = {}
    for line in (app / "logs" / "access.log").read_text().splitlines():
        if request := Request.parse(line):
            groups.setdefault(request.endpoint, []).append(request)

    endpoints = [EndpointStats.from_requests(name, rs) for name, rs in sorted(groups.items())]
    report = {"date": TARGET_DATE, "endpoints": [asdict(e) for e in endpoints]}
    (app / "report.json").write_text(json.dumps(report))


if __name__ == "__main__":
    main()
