# Access-log runbook (web tier)

How the ops team turns raw access logs into the daily report. Follow it exactly: the numbers
feed the on-call dashboard.

## Sources

| Host | Files in `/app/logs/` | Line format | Timestamp | Latency |
|---|---|---|---|---|
| `web-us` | `web-us.log`, `web-us.log.1.gz` | `<ts> <METHOD> <path> <status> <N>ms req=<id>` | ISO-8601 UTC with trailing `Z` | integer milliseconds |
| `web-eu` | `web-eu.log`, `web-eu.log.1` | `ts="<YYYY-MM-DD HH:MM:SS>" method=<METHOD> path=<path> status=<status> dur_us=<N> req=<id>` | wall-clock time in **Europe/Paris**, no offset in the line | integer microseconds |

A line is **valid** only if it matches its host's format exactly: every field present, `status` is
3 digits, `req` is 8 lowercase hex characters. Anything else (blank lines, rotation notices,
truncated or garbled lines) is malformed and is ignored.

## Counting rules

1. A request belongs to a day by its **UTC** time.
2. Each request id counts once across all hosts and files (the log shipper replays lines).
3. Status `499` means the client hung up: it is not server work. Leave those requests out of
   `count`, errors and latency altogether.
4. Endpoint name: drop the query string; ignore a trailing slash; rewrite a leading `/api/v<digits>`
   to `/api`; replace every path segment that is all digits, or a lowercase UUID
   (`8-4-4-4-12` hex digits), with `:id`. The HTTP method is not part of the name.
5. `/healthz` and `/metrics` are not reported.

## Metrics per endpoint

- `count`: number of counted requests.
- `error_rate`: requests with status >= 500, divided by `count`, rounded to 4 decimal places.
- `p95_ms`: nearest-rank 95th percentile of `latency_ms`: sort ascending, take the value at
  1-based position `ceil(0.95 * n)`.
- `latency_ms` for `web-eu` is `dur_us // 1000` (floor, not rounding).
- `peak_hour_utc`: the UTC hour (0-23) with the most counted requests for that endpoint; on a tie
  take the earliest hour.
- `slo_breached`: compare `p95_ms` with the limit for that endpoint in `/app/ops/slo.json`.
  `true` if `p95_ms` is strictly greater than the limit, `false` otherwise, `null` if the endpoint
  has no entry in the file.
