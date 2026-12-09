---
name: nightshift-sandbox
description: Use to create or change a nightshift sandbox profile (image, network allowlist, tools, resource limits).
---

# Define a sandbox profile

Profiles live in `sandboxes/<name>.yaml`; jobs select one with `sandbox: <name>`.

| Key | Meaning |
|---|---|
| `provider` | `rootless-sandbox` (default), `builtin` (both native on amd64 and arm64) or `external` (see `docs/external-sandbox.md`) |
| `engine` | `auto`, `podman`, `docker` |
| `command` | adapter for `external`; ask the user before adding or changing it |
| `image` | override the provider's image |
| `network` | `restricted` (allowlist proxy) or `open` |
| `allow_hosts`, `allow_ports` | what the proxy lets through (HTTPS CONNECT only) |
| `memory`, `cpus`, `pids` | resource limits |
| `allow_tools` | ceiling for the tools any job or planner may use |
| `env`, `pass_env` | fixed variables, and host variables passed by name |

Do not use the global `docker-sandbox` skill for this: it is for interactive use, runs on the host network and mounts the whole directory. Nightshift builds its own image from `sandbox/rootless.Dockerfile`.

Rules: start from `default.yaml` and add the minimum. Explain each added host. Always ask before `network: open`, `allow_private: true`, extra `pass_env` entries, or combining web tools with private data. Check with `python3 -m nightshift validate` on a job file that uses the profile.
