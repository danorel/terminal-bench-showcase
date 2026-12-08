"""Author-time tool: run the generator once and freeze the answer into tests/expected.json."""

from __future__ import annotations

import json
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

TASK_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK_DIR / "environment"))
import generate_data as g  # noqa: E402

OUTPUT = TASK_DIR / "tests" / "expected.json"


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        logs_dir = Path(tmp)
        truth = g.build(logs_dir)
        hashes = g.logs_sha256(logs_dir)
    OUTPUT.write_text(json.dumps({"truth": asdict(truth), "logs_sha256": hashes}, indent=2))
    print("wrote", OUTPUT)


if __name__ == "__main__":
    main()
