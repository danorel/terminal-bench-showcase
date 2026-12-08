"""Golden solution: build /app/report.json from the two-host access logs, following the runbook.

Must score 1.0 on the verifier, otherwise the task itself is broken.
Deliberately independent of ``environment/generate_data.py`` so the expected answer and the
solution do not share parsing code.
"""

from __future__ import annotations

import gzip
import json
import math
import os
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TARGET_DATE = "2026-03-29"
PARIS = ZoneInfo("Europe/Paris")
IGNORED = {"/healthz", "/metrics"}
CLIENT_ABORT = 499
SERVER_ERROR_FROM = 500

HEX8 = r"[0-9a-f]{8}"
US_LINE = re.compile(
    rf"^(\d{{4}}-\d\d-\d\dT\d\d:\d\d:\d\dZ) (?:GET|POST) (\S+) (\d{{3}}) (\d+)ms req=({HEX8})$"
)
EU_LINE = re.compile(
    rf'^ts="(\d{{4}}-\d\d-\d\d \d\d:\d\d:\d\d)" method=(?:GET|POST) path=(\S+) status=(\d{{3}}) '
    rf"dur_us=(\d+) req=({HEX8})$"
)
UUID_SEGMENT = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
API_VERSION = re.compile(r"^/api/v\d+(?=/|$)")


@dataclass(frozen=True)
class Request:
    """One valid, deduplicated log line."""

    ts_utc: datetime
    path: str
    status: int
    latency_ms: int

    @property
    def endpoint(self) -> str:
        path = self.path.split("?", 1)[0]
        if len(path) > 1:
            path = path.rstrip("/")
        path = API_VERSION.sub("/api", path)
        return "/".join(":id" if seg.isdigit() or UUID_SEGMENT.match(seg) else seg for seg in path.split("/"))


@dataclass(frozen=True)
class EndpointStats:
    """One entry of the report's ``endpoints`` list (field order = JSON key order)."""

    endpoint: str
    count: int
    error_rate: float
    p95_ms: int
    peak_hour_utc: int
    slo_breached: bool | None

    @classmethod
    def from_requests(cls, endpoint: str, requests: list[Request], slo: dict[str, int]) -> EndpointStats:
        latencies = sorted(r.latency_ms for r in requests)
        p95 = latencies[math.ceil(0.95 * len(latencies)) - 1]  # nearest-rank
        per_hour = Counter(r.ts_utc.hour for r in requests)
        limit = slo.get(endpoint)
        return cls(
            endpoint=endpoint,
            count=len(requests),
            error_rate=round(sum(r.status >= SERVER_ERROR_FROM for r in requests) / len(requests), 4),
            p95_ms=p95,
            peak_hour_utc=min(per_hour, key=lambda h: (-per_hour[h], h)),
            slo_breached=None if limit is None else p95 > limit,
        )


def read_lines(path: Path) -> Iterator[str]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt") as f:
        for line in f:
            yield line.rstrip("\n")


def parse(host: str, line: str) -> tuple[str, Request] | None:
    """Return ``(req_id, request)`` for a valid line of ``host``, else None."""
    if host == "web-us":
        m = US_LINE.match(line)
        if not m:
            return None
        ts, path, status, ms, req = m.groups()
        return req, Request(datetime.fromisoformat(ts).astimezone(UTC), path, int(status), int(ms))
    m = EU_LINE.match(line)
    if not m:
        return None
    ts, path, status, dur_us, req = m.groups()
    local = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=PARIS)
    return req, Request(local.astimezone(UTC), path, int(status), int(dur_us) // 1000)


def main() -> None:
    app = Path(os.environ.get("APP_DIR", "/app"))
    slo: dict[str, int] = json.loads((app / "ops" / "slo.json").read_text())

    seen: set[str] = set()
    groups: dict[str, list[Request]] = {}
    for path in sorted((app / "logs").iterdir()):
        host = path.name.split(".")[0]  # web-us.log.1.gz -> web-us
        for line in read_lines(path):
            parsed = parse(host, line)
            if parsed is None:
                continue  # malformed
            req_id, request = parsed
            if req_id in seen:
                continue  # replayed by the shipper
            seen.add(req_id)
            counted = (
                request.ts_utc.strftime("%Y-%m-%d") == TARGET_DATE
                and request.endpoint not in IGNORED
                and request.status != CLIENT_ABORT
            )
            if counted:
                groups.setdefault(request.endpoint, []).append(request)

    endpoints = [EndpointStats.from_requests(name, rs, slo) for name, rs in sorted(groups.items())]
    report = {"date": TARGET_DATE, "endpoints": [asdict(e) for e in endpoints]}
    (app / "report.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
