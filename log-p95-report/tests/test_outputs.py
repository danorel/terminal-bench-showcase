"""Verifier. Copied into the container only AFTER the agent finishes, so the agent never sees it.

Design rules for a good verifier:
  * check behaviour/outputs, not how the agent got there;
  * one assertion per rule from instruction.md, so a failure tells you which trap was missed;
  * guard against shortcuts (editing the inputs, hardcoding a wrong shape).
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
TRUTH, LOG_HASHES = EXPECTED["truth"], EXPECTED["logs_sha256"]
TRUTH_BY_NAME = {e["endpoint"]: e for e in TRUTH["endpoints"]}

# field -> hint shown on failure, pointing at the likely missed rule
FIELD_HINTS = {
    "count": "gz file? duplicates? UTC conversion? malformed lines?",
    "error_rate": "status >= 500, rounded to 4 decimals",
    "p95_ms": "nearest-rank, not interpolated",
}


@pytest.fixture(scope="module")
def report() -> dict[str, Any]:
    path = APP / "report.json"
    assert path.exists(), "report.json was not created"
    report: dict[str, Any] = json.loads(path.read_text())
    return report


def by_name(rep: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {e["endpoint"]: e for e in rep["endpoints"]}


def test_inputs_untouched() -> None:
    def content(p: Path) -> bytes:
        return gzip.decompress(p.read_bytes()) if p.suffix == ".gz" else p.read_bytes()

    now = {p.name: hashlib.sha256(content(p)).hexdigest() for p in sorted((APP / "logs").glob("access.log*"))}
    assert now == LOG_HASHES, "log files were modified"


def test_schema(report: dict[str, Any]) -> None:
    assert report["date"] == "2026-03-14"
    for e in report["endpoints"]:
        assert set(e) == {"endpoint", "count", "error_rate", "p95_ms"}
    names = [e["endpoint"] for e in report["endpoints"]]
    assert names == sorted(names), "endpoints must be sorted alphabetically"


def test_endpoint_set(report: dict[str, Any]) -> None:
    got, want = set(by_name(report)), set(TRUTH_BY_NAME)
    assert got == want, (
        f"wrong endpoints: extra={got - want}, missing={want - got} (query strings? ids? /healthz?)"
    )


@pytest.mark.parametrize("field", FIELD_HINTS)
def test_field_values(report: dict[str, Any], field: str) -> None:
    got = by_name(report)
    bad = {
        k: (got[k][field], want[field]) for k, want in TRUTH_BY_NAME.items() if got[k][field] != want[field]
    }
    assert not bad, f"{field} mismatch (got, expected): {bad}  ({FIELD_HINTS[field]})"
