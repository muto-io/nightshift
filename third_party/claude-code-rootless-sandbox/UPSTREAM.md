# Third-party code: claude-code-rootless-sandbox

- Source: https://github.com/ZPascal/claude-code-rootless-sandbox
- Commit: ae4f8521f376230f3f4c22a7a1274b701c938772 (2026-12-09), Apache License 2.0 (see LICENSE)
- Copied unchanged: `.claude-sandbox/` and `.claude/skills/docker-sandbox/`.
- Not copied: docs, tests, examples, so some links inside the skill do not resolve here.

## How nightshift uses it

- **Night jobs** (`provider: rootless-sandbox`): the image is built from `.claude-sandbox/Dockerfile.extended`
  plus Claude Code (`sandbox/rootless.Dockerfile`). nightshift starts the containers itself, because the
  launch script has no way to mount skills and job inputs, name a container for timeouts, or run read-only.
- **Interactive use**: the `docker-sandbox` skill and its script, as published.

## Behavior of the launch script (since upstream PR #11)

- Environment variables override `config-defaults.env`.
- `SANDBOX_ENV_EXTRA` is split on commas.
- Files named `.env`, `.env.*`, `*.key`, `*.pem`, `id_rsa*`, `id_ed25519*`, `.npmrc`, `.netrc` (up to
  4 levels deep, not `*.example` or `*.pub`) are masked with /dev/null. Disable with
  `SANDBOX_EXPOSE_SECRETS=true`. Secrets under other names are still visible.
- A warning is printed for network mode `host`, the default, which has no isolation.

The default network is `host`, and the script does not pass an API key or install
Claude Code; the image has neither. Use `SANDBOX_NETWORK=none` for untrusted work.
