#!/usr/bin/env bash
# Fills the dashboard with a fake run (about a minute). Runs WITHOUT a sandbox,
# which is fine here only because the stand-in agent is demo/fake_claude.py.
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo"
PYTHONPATH="$repo/src${PYTHONPATH:+:$PYTHONPATH}" NIGHTSHIFT_CLAUDE_BIN="$repo/demo/fake_claude.py" \
  python3 -m nightshift --engine local --allow-unsandboxed run demo/demo.yaml
