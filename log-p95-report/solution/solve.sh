#!/bin/bash
# Golden solution entrypoint; the logic lives in solve.py next to this file.
set -euo pipefail
exec python3 "$(dirname "$0")/solve.py"
