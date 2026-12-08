"""Hand-verified worked example of the runbook: 17 log lines, every answer computed on paper.

Purpose: the big generated dataset is checked by an independent implementation (and by mutation
testing). This file is the human layer: a reviewer can redo the arithmetic below with a pencil and
confirm that the *rules* are understood the same way by the author, the golden solution and the
verifier. The golden solution must reproduce HAND_ANSWER exactly.

Paris switches to summer time on 2026-03-29 at 02:00 local (01:00 UTC): before it UTC+1, after it UTC+2.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

TASK_DIR = Path(__file__).resolve().parents[1]

US_LINES = [
    # counted: orders, hour 0, 100 ms
    "2026-03-29T00:30:00Z GET /api/orders 200 100ms req=00000001",
    # exact replay: same req id, once
    "2026-03-29T00:30:00Z GET /api/orders 200 100ms req=00000001",
    "2026-03-28T23:59:59Z GET /api/orders 200 900ms req=00000002",  # one second before the window
    "2026-03-30T00:00:00Z GET /api/orders 200 900ms req=00000003",  # window end is exclusive
    # /api/v2 + trailing slash -> /api/orders; error
    "2026-03-29T10:00:00Z POST /api/v2/orders/ 503 120ms req=00000004",
    # client abort: dropped entirely
    "2026-03-29T10:05:00Z GET /api/users/42?page=2 499 5ms req=00000005",
    "2026-03-29T10:10:00Z GET /healthz 200 1ms req=00000006",  # never reported
    # uuid -> :id
    "2026-03-29T10:15:00Z GET /api/users/3f2b8c1e-5d4a-4b6f-9c3e-1a2b3c4d5e6f 200 40ms req=00000007",
    "2026-03-29T10:20:00Z GET /api/orders 200 ms req=00000008",  # malformed (no latency digits)
    "2026-03-29T15:00:00Z GET /api/search 200 77ms req=00000010",  # search, hour 15
    # search, hour 9: ties with 15, earliest wins
    "2026-03-29T09:00:00Z GET /api/search 200 80ms req=00000011",
]
EU_LINES = [
    # 01:30 is before the switch (UTC+1): 00:30Z, hour 0.
    # dur_us 100999 -> floor -> 100 ms (round would give 101).
    'ts="2026-03-29 01:30:00" method=GET path=/api/orders status=200 dur_us=100999 req=0000000a',
    # 03:30 is after the switch (UTC+2): 01:30Z, hour 1.
    'ts="2026-03-29 03:30:00" method=GET path=/api/orders status=200 dur_us=110000 req=0000000b',
    # 01:59:59 on the 30th is UTC+2: 23:59:59Z on the 29th, still inside the window; 500 is an error.
    'ts="2026-03-30 01:59:59" method=GET path=/api/orders status=500 dur_us=130500 req=0000000c',
    # 02:00:00 on the 30th is 00:00:00Z on the 30th: outside the window.
    'ts="2026-03-30 02:00:00" method=GET path=/api/orders status=200 dur_us=140000 req=0000000d',
    # 12:00 is UTC+2: 10:00Z, hour 10. 60500 us -> 60 ms.
    'ts="2026-03-29 12:00:00" method=GET path=/api/users/7 status=200 dur_us=60500 req=0000000e',
    'ts="2026-03-29 12:30:00" method=GET path=/metrics status=200 dur_us=1000 req=0000000f',  # never reported
]
SLO = {"/api/orders": 129, "/api/users/:id": 60}

# --- the arithmetic, endpoint by endpoint -------------------------------------------------------
# /api/orders: counted requests 00000001 (100 ms, hour 0), 00000004 (120 ms, 503, hour 10),
#   0000000a (100 ms, hour 0), 0000000b (110 ms, hour 1), 0000000c (130 ms, 500, hour 23).
#   count 5; errors 2 -> 2/5 = 0.4; sorted latencies 100,100,110,120,130;
#   rank ceil(0.95*5) = ceil(4.75) = 5 -> 130; hour 0 has 2 requests, the others 1 -> peak 0;
#   limit 129, 130 > 129 -> breached (by one millisecond).
# /api/search: 00000010 (77 ms, hour 15), 00000011 (80 ms, hour 9). count 2; errors 0 -> 0.0;
#   rank ceil(0.95*2) = ceil(1.9) = 2 -> 80; hours 9 and 15 tie with 1 each -> earliest, 9;
#   no entry in slo.json -> null.
# /api/users/:id: 00000007 (40 ms, hour 10), 0000000e (60 ms, hour 10); 00000005 is a 499, dropped.
#   count 2; errors 0 -> 0.0; rank 2 -> 60; peak 10; limit 60, 60 > 60 is false -> not breached.
HAND_ANSWER = {
    "date": "2026-03-29",
    "endpoints": [
        {
            "endpoint": "/api/orders",
            "count": 5,
            "error_rate": 0.4,
            "p95_ms": 130,
            "peak_hour_utc": 0,
            "slo_breached": True,
        },
        {
            "endpoint": "/api/search",
            "count": 2,
            "error_rate": 0.0,
            "p95_ms": 80,
            "peak_hour_utc": 9,
            "slo_breached": None,
        },
        {
            "endpoint": "/api/users/:id",
            "count": 2,
            "error_rate": 0.0,
            "p95_ms": 60,
            "peak_hour_utc": 10,
            "slo_breached": False,
        },
    ],
}


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        app = Path(tmp)
        (app / "logs").mkdir()
        (app / "ops").mkdir()
        (app / "logs" / "web-us.log").write_text("\n".join(US_LINES) + "\n")
        (app / "logs" / "web-eu.log").write_text("\n".join(EU_LINES) + "\n")
        (app / "ops" / "slo.json").write_text(json.dumps(SLO))
        env = {**os.environ, "APP_DIR": str(app)}
        subprocess.run([sys.executable, str(TASK_DIR / "solution" / "solve.py")], env=env, check=True)
        got = json.loads((app / "report.json").read_text())
    if got == HAND_ANSWER:
        print("OK: the golden solution reproduces the hand-computed answer")
        return 0
    print("MISMATCH\n got:      ", json.dumps(got), "\n hand-made:", json.dumps(HAND_ANSWER))
    return 1


if __name__ == "__main__":
    sys.exit(main())
