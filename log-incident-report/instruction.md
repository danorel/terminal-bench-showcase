The web tier runs on two hosts that log in different formats. Using the team's runbook at
`/app/ops/RUNBOOK.md`, write `/app/report.json` with the daily summary for **2026-03-29 (UTC)**.

Inputs are in `/app/logs/` (raw access logs) and `/app/ops/` (the runbook and the SLO limits).
Do not modify anything in those two directories.

Output format, endpoints sorted alphabetically by name:

    {"date": "2026-03-29",
     "endpoints": [{"endpoint": "/api/orders", "count": 1234, "error_rate": 0.0407,
                    "p95_ms": 310, "peak_hour_utc": 14, "slo_breached": true}, ...]}

`count`, `p95_ms` and `peak_hour_utc` are integers, `error_rate` is a number, and `slo_breached` is
`true`, `false` or `null`.
