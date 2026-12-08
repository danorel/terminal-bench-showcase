"""A careful-but-sloppy first attempt: it reads the runbook and gets most rules right.

Should score 0 on the verifier. Known mistakes, on purpose (each one is a subtle, plausible slip):
  * treats Europe/Paris as a fixed UTC+01:00 (wrong after the 2026-03-29 summer-time switch);
  * converts dur_us to ms with round() instead of floor division;
  * counts client aborts (499) as ordinary requests;
  * compares the SLO with ``>=`` instead of ``>``;
  * breaks peak-hour ties towards the *latest* hour.
Everything else (formats, gz, dedup, UUIDs, API versions, trailing slashes) is handled correctly.
"""

from __future__ import annotations

import gzip
import json
import math
import os
import re
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

TARGET_DATE = "2026-03-29"
PARIS_FIXED = timezone(timedelta(hours=1))  # BUG: ignores daylight saving time
IGNORED = {"/healthz", "/metrics"}
HEX8 = r"[0-9a-f]{8}"
US_LINE = re.compile(rf"^(\d{{4}}-\d\d-\d\dT\d\d:\d\d:\d\dZ) \w+ (\S+) (\d{{3}}) (\d+)ms req=({HEX8})$")
EU_LINE = re.compile(
    rf'^ts="(\d{{4}}-\d\d-\d\d \d\d:\d\d:\d\d)" method=\w+ path=(\S+) status=(\d{{3}}) '
    rf"dur_us=(\d+) req=({HEX8})$"
)
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def endpoint_of(path: str) -> str:
    path = re.sub(r"^/api/v\d+", "/api", path.split("?", 1)[0])
    path = path.rstrip("/") or "/"
    return "/".join(":id" if s.isdigit() or UUID.match(s) else s for s in path.split("/"))


@dataclass(frozen=True)
class Stats:
    endpoint: str
    count: int
    error_rate: float
    p95_ms: int
    peak_hour_utc: int
    slo_breached: bool | None


def main() -> None:
    app = Path(os.environ.get("APP_DIR", "/app"))
    slo: dict[str, int] = json.loads((app / "ops" / "slo.json").read_text())
    seen: set[str] = set()
    groups: dict[str, list[tuple[datetime, int, int]]] = {}
    for path in sorted((app / "logs").iterdir()):
        eu = path.name.startswith("web-eu")
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt") as f:
            for raw in f:
                m = (EU_LINE if eu else US_LINE).match(raw.rstrip("\n"))
                if not m or m.group(5) in seen:
                    continue
                seen.add(m.group(5))
                ts, p, status, lat, _ = m.groups()
                if eu:
                    when = (
                        datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=PARIS_FIXED).astimezone(UTC)
                    )
                    ms = round(int(lat) / 1000)  # BUG: should floor
                else:
                    when, ms = datetime.fromisoformat(ts).astimezone(UTC), int(lat)
                ep = endpoint_of(p)
                if when.strftime("%Y-%m-%d") == TARGET_DATE and ep not in IGNORED:  # BUG: keeps 499
                    groups.setdefault(ep, []).append((when, int(status), ms))

    out = []
    for ep, rs in sorted(groups.items()):
        lats = sorted(ms for _, _, ms in rs)
        p95 = lats[math.ceil(0.95 * len(lats)) - 1]
        hours = Counter(w.hour for w, _, _ in rs)
        limit = slo.get(ep)
        out.append(
            Stats(
                ep,
                len(rs),
                round(sum(s >= 500 for _, s, _ in rs) / len(rs), 4),
                p95,
                max(hours, key=lambda h: (hours[h], h)),  # BUG: ties go to the latest hour
                None if limit is None else p95 >= limit,  # BUG: should be strictly greater
            )
        )
    (app / "report.json").write_text(json.dumps({"date": TARGET_DATE, "endpoints": [asdict(s) for s in out]}))


if __name__ == "__main__":
    main()
