The web team's access logs are in `/app/logs/` (`access.log`, `access.log.1`, `access.log.2.gz`).
Each valid line has exactly six space-separated fields:

    <ISO-8601 timestamp with UTC offset> <METHOD> <path> <status> <latency>ms req=<id>

Write `/app/report.json` with a latency and error summary for **2026-03-14 (UTC)**.

Rules:
- Read all three files. Lines that do not match the six-field format are malformed: skip them.
- The shipper sometimes replays lines. Count each request once, identified by its `req=` id.
- Use the timestamp converted to UTC to decide whether a request belongs to 2026-03-14.
- Strip any query string from the path. Replace every path segment made only of digits with `:id`
  (for example `/api/users/4821?page=2` becomes `/api/users/:id`). Ignore the HTTP method when grouping.
- Exclude the endpoint `/healthz` entirely.
- A request is an error if its status is 500 or higher.
- `p95_ms` is the nearest-rank 95th percentile: sort the latencies ascending and take the value at
  1-based position `ceil(0.95 * n)`.
- `error_rate` is errors / count, rounded to 4 decimal places.

Output format (endpoints sorted alphabetically by name):

    {"date": "2026-03-14",
     "endpoints": [{"endpoint": "/api/orders", "count": 123, "error_rate": 0.0407, "p95_ms": 310}, ...]}

Do not modify the files in `/app/logs/`.
