"""Verifier. Copied into the container only AFTER the agent finishes, so the agent never sees it.

Design rules for a good verifier:
  * check behaviour/outputs, not how the agent got there;
  * one assertion per rule of the runbook, so a failure tells you which rule was missed;
  * guard against shortcuts (editing the inputs, hardcoding the wrong shape).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest

APP = Path(os.environ.get("APP_DIR", "/app"))
EXPECTED_PATH = Path(os.environ.get("EXPECTED_JSON", Path(__file__).parent / "expected.json"))
EXPECTED = json.loads(EXPECTED_PATH.read_text())
TRUTH, INPUT_HASHES = EXPECTED["truth"], EXPECTED["files_sha256"]
TRUTH_BY_NAME = {e["endpoint"]: e for e in TRUTH["endpoints"]}

# field -> hint shown on failure, pointing at the runbook rule that was likely missed
FIELD_HINTS = {
    "count": "dedup? client aborts (499)? UTC window / Europe/Paris DST? endpoint names? malformed lines?",
    "error_rate": "status >= 500 among counted requests, rounded to 4 decimals",
    "p95_ms": "nearest-rank; web-eu latency is dur_us // 1000 (floor), not rounded",
    "peak_hour_utc": "UTC hour with most counted requests; tie -> earliest hour; Paris DST",
    "slo_breached": "strictly greater than the limit; null when the endpoint has no entry",
}
INT_FIELDS = ("count", "p95_ms", "peak_hour_utc")


@pytest.fixture(scope="module")
def report() -> dict[str, Any]:
    path = APP / "report.json"
    assert path.exists(), "report.json was not created"
    loaded: dict[str, Any] = json.loads(path.read_text())
    return loaded


def by_name(rep: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {e["endpoint"]: e for e in rep["endpoints"]}


def test_inputs_untouched() -> None:
    def content(p: Path) -> bytes:
        return gzip.decompress(p.read_bytes()) if p.suffix == ".gz" else p.read_bytes()

    files = [*sorted((APP / "logs").glob("*")), *sorted((APP / "ops").glob("*"))]
    now = {f"{p.parent.name}/{p.name}": hashlib.sha256(content(p)).hexdigest() for p in files}
    assert now == INPUT_HASHES, "files in /app/logs or /app/ops were modified (or are missing)"


def test_schema(report: dict[str, Any]) -> None:
    assert report["date"] == TRUTH["date"]
    for e in report["endpoints"]:
        assert set(e) == {"endpoint", "count", "error_rate", "p95_ms", "peak_hour_utc", "slo_breached"}
        assert all(isinstance(e[f], int) and not isinstance(e[f], bool) for f in INT_FIELDS), e
        assert isinstance(e["error_rate"], int | float) and not isinstance(e["error_rate"], bool), e
        assert e["slo_breached"] is None or isinstance(e["slo_breached"], bool), e
    names = [e["endpoint"] for e in report["endpoints"]]
    assert names == sorted(names), "endpoints must be sorted alphabetically"


def test_endpoint_set(report: dict[str, Any]) -> None:
    got, want = set(by_name(report)), set(TRUTH_BY_NAME)
    assert got == want, (
        f"wrong endpoints: extra={got - want}, missing={want - got} "
        "(query strings? uuids? /api/v2? trailing slash? /healthz, /metrics?)"
    )


@pytest.mark.parametrize("field", FIELD_HINTS)
def test_field_values(report: dict[str, Any], field: str) -> None:
    got = by_name(report)
    bad = {
        k: (got[k][field], want[field]) for k, want in TRUTH_BY_NAME.items() if got[k][field] != want[field]
    }
    assert not bad, f"{field} mismatch (got, expected): {bad}  ({FIELD_HINTS[field]})"
