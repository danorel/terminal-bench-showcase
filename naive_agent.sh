#!/bin/bash
# Entrypoint for the naive candidate; the logic lives in naive_agent.py next to this file.
set -euo pipefail
exec python3 "$(dirname "$0")/naive_agent.py"
