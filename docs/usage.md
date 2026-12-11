# nightshift

Queue Claude Code jobs in the evening, run them overnight in throwaway containers, review in the morning.

```
evening                      night                                  morning
jobs/*.yaml ── submit ──▶ queue/ ── drain (cron) ──▶ orchestrator ──▶ runs/<id>/report.md
                                                        │  order, parallelism, budget, deadline
                                                        ▼
                             ┌─ internal network ─────────────┐
                             │ agent container (claude -p)    │──▶ egress proxy ──▶ api.anthropic.com
                             │ /workspace  /inputs (ro)       │    (allowlist)
                             └────────────────────────────────┘
```

## Setup

Needs Linux or macOS, Python 3.10+, git, and Docker or Podman.

```bash
pip install -e .                          # installs PyYAML and the nightshift package (src/)
sandbox/build.sh                         # default sandbox: rootless-sandbox
cp .env.example .env && chmod 600 .env   # add an API key or setup-token
```

This works the same on Apple Silicon and other arm64 machines, see
[Apple Silicon and arm64](#apple-silicon-and-arm64).

## Sandbox solutions

Each profile in `sandboxes/` picks one with `provider`; a job picks a profile with `sandbox:`.

| provider | What it is | Build |
|---|---|---|
| `rootless-sandbox` (default) | image from [ZPascal/claude-code-rootless-sandbox](https://github.com/ZPascal/claude-code-rootless-sandbox) plus Claude Code | `sandbox/build.sh` |
| `builtin` | slim Node image | `sandbox/build.sh builtin` |
| `external` | your own adapter, see `docs/external-sandbox.md` | yours |

For both container providers, nightshift applies its own flags and egress proxy. `engine: auto` prefers
Podman. "Rootless" depends on your engine: rootless Podman is rootless, standard Docker has a root
daemon. Rootless Docker is currently not supported (file ownership).

The `rootless-sandbox` image builds on `ghcr.io/zpascal/claude-code-sandbox`, pinned by tag and digest
in `sandbox/rootless.Dockerfile`, for linux/amd64 and linux/arm64. To run Claude interactively in
that sandbox, use the launch script and `docker-sandbox` skill from
[the sandbox repository](https://github.com/ZPascal/claude-code-rootless-sandbox).

### What CI tests

Every push runs real jobs through real containers, with a stand-in for the `claude` CLI instead of the
API (`tests/test_containers.py`): dependent jobs with read-only inputs, `auto` mode, `verify`, the
read-only root filesystem, and the egress proxy (an allowed host gets through, any other host is
refused, a direct connection fails).

| | amd64 (Linux) | arm64 (Linux, stands in for Apple Silicon) |
|---|---|---|
| Docker, `rootless-sandbox` | runs | runs |
| Docker, `builtin` | runs | runs |
| Podman (rootless), `rootless-sandbox` | runs | runs |
| Podman (rootless), `builtin` | runs | runs |

Podman is tested rootless, as version 4.9.3 from Ubuntu 24.04, with cgroups v2 and netavark. The unit
tests also run on macOS (Apple Silicon). Not covered: hosted macOS runners cannot run Linux containers,
so Docker Desktop and Podman machine on a Mac are not tested directly. They run the same linux/arm64
containers as the arm64 column.

### Apple Silicon and arm64

Both providers build for your machine's own architecture, so nothing runs emulated. The steps are
the same as on amd64. `PLATFORM=linux/amd64 sandbox/build.sh` forces another architecture, if you
need one.

On a Mac, Docker Desktop and Podman run containers in a Linux VM. Give that VM enough memory for
your profiles (`memory: 4g` in `default.yaml`), and check that it can mount the nightshift directory
(by default, both share your home folder).

## First run

```bash
set -a; . ./.env; set +a
python3 -m nightshift run jobs/hello.yaml     # one tiny job, capped at $1
python3 -m nightshift report
```

## Daily use

```bash
python3 -m nightshift validate jobs/tonight.yaml
python3 -m nightshift submit   jobs/tonight.yaml   # evening
python3 -m nightshift cron-line --at 22:47         # once: prints a crontab line for you to add
python3 -m nightshift report                       # morning
python3 -m nightshift resume runs/<id>             # rerun what did not succeed
```

The machine must be on and awake at night. `submit` copies prompts into the queue, but `source.path`
directories are read when the job starts.

Or let Claude drive it: open Claude Code in this repo and use `/nightshift-plan`, `/nightshift-review`
or `/nightshift-sandbox`.

## Dashboard

```bash
python3 -m nightshift dashboard      # http://127.0.0.1:8787
./demo/run_demo.sh                   # second terminal: fake run, free, no Docker needed
```

Shows queue, runs, jobs and each agent (working, waiting, idle, done, failed) with its latest action,
refreshed every 2 seconds. The page labels are German. It is read-only, listens on 127.0.0.1 only and
has no login, so other users of the same machine can open it. It shows file paths and commands from
the agents. If an orchestrator process dies, its jobs show as aborted.

## Job file

See `jobs/nightly.example.yaml`.

| Key | Meaning |
|---|---|
| `run.max_parallel` / `max_total_usd` | concurrency, and cost cap per job file |
| `run.deadline` | `"HH:MM"`; nothing runs past it |
| `run.retry_wait_minutes` | pause after rate or usage limits |
| `skill_sets`, `defaults` | default skills and settings for all jobs |
| `jobs[].prompt` / `prompt_file` | the task |
| `mode` | `single`, `team`, `auto` |
| `depends_on`, `priority` | order. Upstream files appear read-only in `/inputs/<id>/` |
| `source` | `path` (copied), `git` + `ref`, or `from: <job-id>` |
| `skills`, `skill_set` | added on top of the defaults; names from `skills/` |
| `tools`, `sandbox` | limited by the sandbox profile |
| `model`, `advisor`, `model_policy` | see Model choice |
| `verify` | shell command run without network or credentials; non-zero fails the job |
| `timeout_minutes`, `budget_usd`, `max_turns`, `max_agents`, `retries` | limits |

### Modes

- **single**: one agent.
- **team**: you declare `agents`; the main agent delegates to them inside one container.
- **auto**: a read-only planner decides which agents are needed. The orchestrator rejects any plan that
  asks for more agents, tools or skills than the job allows, then runs each step in its own container,
  one after another, on a shared workspace. The plan is saved as `plan.json`.

## Model choice

| Setting | What happens |
|---|---|
| `model: <name>` | fixed model |
| `model: auto` (single, team) | a cheap router rates the task `simple`, `standard` or `hard`; `model_policy` maps that to a model. Each failed attempt moves one tier up |
| `model: auto` (mode auto) | the planner rates every step separately |
| `advisor: <name>` | Claude Code's [advisor tool](https://code.claude.com/docs/en/advisor): the working model decides itself when to consult a stronger one |

Without a `model` key, Claude Code's own default is used. `model` and `advisor` work per job or under `defaults`.

The advisor is experimental, needs the Anthropic API, and adds cost per consultation. It depends on a
feature flag, so jobs with an advisor run without `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`; other
hosts stay blocked by the proxy. Whether it activates behind the restricted proxy is untested: check
the transcript of your first run.

## Results

```
runs/<id>/report.md  state.json  plan.yaml
runs/<id>/jobs/<job>/workspace/  changes.patch  summary.md  verify.log
runs/<id>/jobs/<job>/attempt-N/<step>/transcript.jsonl  .stderr  .egress
```

Your original directories are never modified. Nothing is pushed or merged.

## Security model

What the sandbox does:

- non-root, all capabilities dropped, `no-new-privileges`, read-only root filesystem, resource limits
- internal network; the only way out is a proxy that allows listed hosts over HTTPS
- sources are copied; `.env`, key files and `.git` are left out of `source.path` copies
- hooks, settings and `CLAUDE.md` in the workspace are not loaded (`--setting-sources user`)
- tools are explicit (`--permission-mode dontAsk`); permission checks are never skipped
- `.git` folders created by an agent are renamed before the host runs git on the results

What it does **not** do:

- The agent can read its own API key or token. Use a dedicated key with a spend limit.
- An allowed host is a possible leak path, including the API itself with someone else's key.
- `WebSearch`/`WebFetch` run outside the proxy's control. Keep them away from private data.
- Secrets under other file names are copied along with the source. Check what you point jobs at.
- Containers share the host kernel. For hostile code, use a VM or a dedicated machine.
- Do not run result files on the host before reviewing them.

## Limits

- `budget_usd` relies on Claude Code's own cost estimate and can be overshot slightly.
  A timed-out call is counted at its full budget.
- A retry or resume restarts the job from a fresh workspace.
- To follow a project's `CLAUDE.md`, say so in the prompt ("read CLAUDE.md first").

## Development

```bash
pip install pytest PyYAML && python3 -m pytest -q
```

The container tests need a sandbox image with the stand-in `claude` added, and are skipped otherwise:

```bash
sandbox/build.sh builtin
podman build -t nightshift-test:latest --build-arg BASE=nightshift-sandbox:latest \
  -f tests/container/Containerfile tests
NIGHTSHIFT_TEST_ENGINE=podman NIGHTSHIFT_TEST_IMAGE=nightshift-test:latest \
  python3 -m pytest -v tests/test_containers.py
```

`--engine local --allow-unsandboxed` runs without containers, for debugging only.
