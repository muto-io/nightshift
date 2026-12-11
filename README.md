<p align="center">
  <img src="assets/logo.svg" alt="Nightshift logo: a crescent moon over three small lights" width="140">
</p>

<h1 align="center">Nightshift</h1>

<p align="center">Give Claude a list of jobs in the evening. Read the results in the morning.</p>

## What it is

Nightshift is a small tool for running [Claude Code](https://code.claude.com) jobs overnight.

You write a YAML file with your tasks. Before you go to bed, you queue it. During the night, Nightshift
runs each task in its own throwaway container, in the right order, and keeps an eye on cost and time.
In the morning you open a report and a set of patches. Nothing is merged or pushed for you.

It is for the kind of work you would hand to a colleague on the night shift: review this code, write
tests for that module, fix the bugs from the review.

## Why the name, and why the logo

Most of us have more work than daytime. Hospitals, bakeries and print shops solved that long ago with
a night shift: a second crew that works while the first one sleeps and leaves notes behind.

That is the idea here. You hand over the work, go home, and find a handover note when you return.

The logo shows that scene. The moon is the night. The three dots are three agents at their desks. Two
are grey, which means they are done. One is amber, which means it is still working. The dashboard shows
the same picture, only with more detail.

## What you get

- **Jobs in a YAML file.** Prompts, order, dependencies, and a cost and time limit for each.
- **Three ways to run a job.** One agent, a team you define, or `auto`, where a planner decides
  which agents the job needs. The orchestrator checks the plan before it runs.
- **Sandboxes.** Every agent runs in a fresh container with no root rights and no open network.
  The only way out is a proxy that allows the hosts you list. You can swap in another sandbox.
- **Model choice.** Cheap models for simple tasks, stronger ones for hard tasks. A router decides, or you do.
- **A local dashboard.** One page that shows which job and which agent is working right now.
- **A morning report.** What worked, what failed, what it cost, and a patch you can review and apply.
- **Skills.** Default skill sets per job, plus three skills for planning, reviewing and sandbox setup.

## A quick look

```yaml
version: 1
name: tonight
run: {max_total_usd: 10, deadline: "06:30"}
jobs:
  - id: review
    prompt: Review the code in this project. Do not change source files.
    source: {path: ./my-project}
    verify: test -s REVIEW.md
  - id: tests
    depends_on: [review]
    mode: auto
    model: auto
    prompt: Add tests for the problems found in /inputs/review/REVIEW.md.
    source: {from: review}
```

```bash
python3 -m nightshift submit jobs/tonight.yaml     # evening
python3 -m nightshift dashboard                    # optional: watch it work
python3 -m nightshift report                       # morning
```

Setup, every setting and the security notes are in [docs/usage.md](docs/usage.md).

## Honest limits

- CI runs real jobs through Docker and rootless Podman containers, on amd64 and arm64, but against a
  stand-in for the Claude API. Run `jobs/hello.yaml` first, with a key that has a spend limit.
- The agent can read its own API key inside the container. Use a dedicated key.
- Containers share your kernel. If you run code you do not trust, use a separate machine or a VM.
- Cost limits rely on Claude Code's own estimate and can be overshot a little.
- Your computer has to be on during the night.

## Credits and license

The default sandbox image comes from
[ZPascal/claude-code-rootless-sandbox](https://github.com/ZPascal/claude-code-rootless-sandbox),
which is Apache 2.0. `sandbox/build.sh` adds Claude Code on top of its published image
(`ghcr.io/zpascal/claude-code-sandbox`, pinned in `sandbox/rootless.Dockerfile`).

Nightshift is an independent project and is neither produced by Anthropic nor affiliated with Anthropic in any way.

Nightshift is licensed under the [Apache License 2.0](LICENSE).
