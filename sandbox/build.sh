#!/usr/bin/env bash
# Usage: sandbox/build.sh [rootless-sandbox|builtin]     (RUNTIME=podman|docker to choose)
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
runtime="${RUNTIME:-$(command -v podman >/dev/null && echo podman || echo docker)}"
case "${1:-rootless-sandbox}" in
  rootless-sandbox)
    "$runtime" build -t claude-code-sandbox:extended \
      -f "$repo/.claude-sandbox/Dockerfile.extended" "$repo/.claude-sandbox"
    "$runtime" build -t nightshift-rootless:latest -f "$repo/sandbox/rootless.Dockerfile" "$repo/sandbox" ;;
  builtin)
    "$runtime" build -t nightshift-sandbox:latest "$repo/sandbox" ;;
  *) echo "unknown provider: $1" >&2; exit 2 ;;
esac
