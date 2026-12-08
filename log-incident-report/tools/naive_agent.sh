#!/bin/bash
# Sloppy-but-plausible candidate for the verifier (should score 0); the logic lives in naive_agent.py.
set -euo pipefail
exec python3 "$(dirname "$0")/naive_agent.py"
