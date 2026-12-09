---
name: nightshift-plan
description: Use in the evening to turn a list of wishes into a validated nightshift job file and queue it for the night.
---

# Plan tonight's jobs

1. Collect the tasks. For each, find out: what "done" looks like, which directory or git URL it works on, and whether it depends on another task. Ask only what you cannot infer.
2. Read `jobs/nightly.example.yaml` for the format, and list `skills/` and `sandboxes/`.
3. Write `jobs/<date>.yaml`. For each job:
   - `prompt`: self-contained. The night agent cannot ask questions and has not seen this chat.
   - `verify`: a command that proves the result, whenever one exists.
   - `mode`: `single` by default; `team` if the user names the roles; `auto` if the split is unclear.
   - `model`: `auto` by default; name one only if the user wants it. Add `advisor: opus` for long tasks where the plan matters.
   - `source`: `path`, `git`, or `from: <job-id>` to continue another job's files.
   - `skills` / `skill_set`: only skills that exist in `skills/`.
   - `budget_usd` and `timeout_minutes`: size them to the task.
4. Choose the narrowest sandbox that works. Warn the user before using one with web access on private code.
5. Run `python3 -m nightshift validate jobs/<date>.yaml` and fix errors.
6. Show the user the job table, total cost cap and deadline.
7. Only after they confirm, run `python3 -m nightshift submit jobs/<date>.yaml`.

Never run `drain` or `run` unless the user asks for an immediate run. Never put secrets in a job file.
