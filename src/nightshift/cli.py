"""Command line: validate, submit (evening), drain (night), report (morning)."""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import json
import os
import shlex
import shutil
import sys
import time
from pathlib import Path

import yaml

from .config import ConfigError, load_plan, read_yaml
from .dashboard import serve as serve_dashboard
from .orchestrator import Orchestrator, next_occurrence
from .sandbox import LocalRunner, SandboxDispatcher, SandboxError
from .workspace import WorkspaceError


def home(args) -> Path:
    return Path(args.root or os.environ.get("NIGHTSHIFT_HOME") or
                Path(__file__).resolve().parents[2]).resolve()  # repo root: src/nightshift/cli.py


def new_dir(parent: Path, name: str) -> Path:
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in name)[:40]
    parent.mkdir(parents=True, exist_ok=True)
    for n in range(1000):
        path = parent / f"{stamp}-{safe}" if not n else parent / f"{stamp}-{safe}-{n}"
        with contextlib.suppress(FileExistsError):
            path.mkdir()
            return path
    raise RuntimeError("could not create a unique directory")


def freeze(job_file: Path, root: Path, target: Path) -> Path:
    """Validate, then save a self-contained copy (prompts inlined, paths absolute)."""
    plan = load_plan(job_file, root)
    data = read_yaml(Path(job_file))
    for raw, job in zip(data["jobs"], plan.jobs):
        if "prompt_file" in raw:
            del raw["prompt_file"]
            raw["prompt"] = job.prompt
        if "path" in job.source:
            raw["source"]["path"] = job.source["path"]
    data.setdefault("name", plan.name)
    target.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return target


@contextlib.contextmanager
def single_instance(root: Path):
    (root / "runs").mkdir(exist_ok=True)
    with open(root / "runs" / ".lock", "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SandboxError("another nightshift run is already active") from None
        yield


def make_runner(args):
    if args.engine == "local":
        if not args.allow_unsandboxed:
            raise SandboxError("--engine local has NO isolation; add --allow-unsandboxed")
        return LocalRunner()
    return SandboxDispatcher(args.engine)


def execute(args, root: Path, run_dir: Path, since: dt.datetime | None = None) -> int:
    plan = load_plan(run_dir / "plan.yaml", root)
    state = Orchestrator(plan, root, run_dir, make_runner(args),
                         claude_bin=os.environ.get("NIGHTSHIFT_CLAUDE_BIN", "claude"),
                         since=since).run()
    print(f"report: {run_dir / 'report.md'}")
    return 0 if all(j["status"] == "succeeded" for j in state["jobs"].values()) else 1


def cmd_validate(args, root):
    plan = load_plan(args.file, root)
    print(f"OK: {plan.name}: {len(plan.jobs)} job(s), cap ${plan.max_total_usd:.2f}")
    for job in plan.jobs:
        print(f"  {job.id:20} mode={job.mode:6} sandbox={job.sandbox:10} "
              f"after={','.join(job.depends_on) or '-'} skills={','.join(job.skills) or '-'}")
    return 0


def cmd_run(args, root):
    with single_instance(root):
        run_dir = new_dir(root / "runs", Path(args.file).stem)
        freeze(args.file, root, run_dir / "plan.yaml")
        if args.at:
            now = dt.datetime.now()
            delay = (next_occurrence(args.at, now) - now).total_seconds()
            print(f"waiting until {args.at} ({delay / 3600:.1f} h)")
            time.sleep(delay)
        return execute(args, root, run_dir)


def cmd_resume(args, root):
    run_dir = Path(args.run_dir).resolve()
    if not (run_dir / "plan.yaml").is_file():
        raise ConfigError(f"not a run directory: {run_dir}")
    with single_instance(root):
        return execute(args, root, run_dir)


def cmd_submit(args, root):
    queue = root / "queue"
    queue.mkdir(exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = queue / f"{stamp}-{Path(args.file).stem}.yaml"
    tmp = target.with_suffix(".tmp")
    freeze(args.file, root, tmp)
    os.replace(tmp, target)
    print(f"queued: {target}")
    return 0


def cmd_drain(args, root):
    """Run everything in the queue, oldest first. This is what the nightly timer calls."""
    worst = 0
    since = dt.datetime.now()  # one shared deadline for the whole night
    with single_instance(root):
        for item in sorted((root / "queue").glob("*.yaml")):
            run_dir = new_dir(root / "runs", item.stem[23:] or "job")
            shutil.move(str(item), run_dir / "plan.yaml")  # claimed: never runs twice
            try:
                worst = max(worst, execute(args, root, run_dir, since))
            except (ConfigError, SandboxError, WorkspaceError, OSError) as exc:
                (run_dir / "report.md").write_text(f"# Run did not start\n\n{exc}\n")
                print(f"error: {item.name}: {exc}", file=sys.stderr)
                worst = 2
    return worst


def cmd_report(args, root):
    runs = sorted((p for p in (root / "runs").glob("*") if p.is_dir()), key=lambda p: p.name)
    if args.run_dir:
        runs = [Path(args.run_dir)]
    if not runs:
        print("no runs yet")
        return 0
    path = runs[-1] / "report.md"
    if path.is_file():
        print(path.read_text())
    else:
        state = runs[-1] / "state.json"
        print(json.dumps(json.loads(state.read_text()), indent=2) if state.is_file()
              else f"{runs[-1]}: not started yet")
    print(f"run directory: {runs[-1]}")
    return 0


def cmd_schedule(args, root):
    """Print (never install) a crontab line for the nightly drain."""
    hour, minute = map(int, args.at.split(":"))
    env_file = root / ".env"
    inner = (f"cd {shlex.quote(str(root))} && set -a && . {shlex.quote(str(env_file))} && set +a && "
             f"{shlex.quote(sys.executable)} -m nightshift --engine {args.engine} drain "
             f">> runs/cron.log 2>&1")
    print("# add with: crontab -e")
    print(f"{minute} {hour} * * * {inner.replace('%', chr(92) + '%')}")
    return 0


def cmd_dashboard(args, root):
    serve_dashboard(root, args.port)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="nightshift", description=__doc__)
    parser.add_argument("--root", help="project directory (skills/, sandboxes/, runs/, queue/)")
    parser.add_argument("--engine", default="auto", choices=["auto", "docker", "podman", "local"])
    parser.add_argument("--allow-unsandboxed", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func in (("validate", cmd_validate), ("run", cmd_run), ("submit", cmd_submit)):
        p = sub.add_parser(name)
        p.add_argument("file")
        if name == "run":
            p.add_argument("--at", help="wait until HH:MM before starting")
        p.set_defaults(func=func)
    sub.add_parser("drain").set_defaults(func=cmd_drain)
    p = sub.add_parser("resume")
    p.add_argument("run_dir")
    p.set_defaults(func=cmd_resume)
    p = sub.add_parser("report")
    p.add_argument("run_dir", nargs="?")
    p.set_defaults(func=cmd_report)
    p = sub.add_parser("cron-line")
    p.add_argument("--at", default="22:47")
    p.set_defaults(func=cmd_schedule)
    p = sub.add_parser("dashboard", help="local status web page")
    p.add_argument("--port", type=int, default=8787)
    p.set_defaults(func=cmd_dashboard)
    args = parser.parse_args(argv)
    try:
        return args.func(args, home(args))
    except (ConfigError, SandboxError, WorkspaceError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
