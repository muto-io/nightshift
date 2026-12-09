#!/usr/bin/env bash
# Usage: sandbox/build.sh [rootless-sandbox|builtin]     (RUNTIME=podman|docker to choose)
#
# Both images are built for the host's own architecture: linux/amd64 or linux/arm64
# (Apple Silicon, Linux on ARM). PLATFORM=linux/amd64 (or similar) overrides that.
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
runtime="${RUNTIME:-$(command -v podman >/dev/null && echo podman || echo docker)}"
case "${1:-rootless-sandbox}" in
  rootless-sandbox)
    "$runtime" build ${PLATFORM:+--platform "$PLATFORM"} -t nightshift-rootless:latest \
      -f "$repo/sandbox/rootless.Dockerfile" "$repo/sandbox" ;;
  builtin)
    "$runtime" build ${PLATFORM:+--platform "$PLATFORM"} -t nightshift-sandbox:latest "$repo/sandbox" ;;
  *) echo "unknown provider: $1" >&2; exit 2 ;;
esac
