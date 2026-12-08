#!/bin/bash
# Harbor runs this after the agent is done. Contract: write 1 (pass) or 0 (fail) to /logs/verifier/reward.txt
mkdir -p /logs/verifier
# pytest is baked into the image; the install is only a fallback for images that lack it.
command -v pytest >/dev/null 2>&1 || pip install -q pytest==8.4.1 >/dev/null 2>&1
if pytest /tests/test_outputs.py -rA; then
  echo 1 > /logs/verifier/reward.txt
else
  echo 0 > /logs/verifier/reward.txt
fi
