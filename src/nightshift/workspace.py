"""Prepare per-job workspaces and record what the agent changed.

The workspace is writable by the agent, so the host treats it as untrusted:
change tracking uses a git directory kept *outside* the workspace, so hooks or
config planted by an agent are never read or run on the host.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

DEFAULT_EXCLUDE = [".git", ".env", ".env.*", "*.pem", "*.key", "id_rsa*", "node_modules", ".venv"]


class WorkspaceError(RuntimeError):
    pass


def _git(args: list, cwd: Path | None = None) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_TERMINAL_PROMPT": "0"}
    proc = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True)
    if proc.returncode:
        raise WorkspaceError(f"git {args[0]} failed: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout.decode(errors="replace")


def _tracked(gitdir: Path, workspace: Path, *args: str) -> str:
    return _git([f"--git-dir={gitdir}", f"--work-tree={workspace}", "-c", "core.hooksPath=/dev/null",
                 "-c", "user.name=nightshift", "-c", "user.email=nightshift@localhost", *args],
                cwd=workspace)


def prepare(job_dir: Path, source: dict, upstream: Path | None = None) -> Path:
    """Create a fresh workspace from a *copy* of the source and snapshot it."""
    workspace, gitdir = job_dir / "workspace", job_dir / "baseline.git"
    for path in (workspace, gitdir):
        shutil.rmtree(path, ignore_errors=True)
    job_dir.mkdir(parents=True, exist_ok=True)

    if "git" in source:
        clone = ["clone", "--quiet"]
        _git([*clone, "--", source["git"], str(workspace)])
        if source.get("ref"):
            _git(["checkout", "--quiet", source["ref"]], cwd=workspace)
        # The agent gets files only: no remotes, credentials or history.
        shutil.rmtree(workspace / ".git")
    elif "path" in source:
        patterns = DEFAULT_EXCLUDE + list(source.get("exclude") or [])
        shutil.copytree(source["path"], workspace, symlinks=True,
                        ignore=shutil.ignore_patterns(*patterns))
    elif upstream:
        shutil.copytree(upstream, workspace, symlinks=True,
                        ignore=shutil.ignore_patterns(".git"))
    else:
        workspace.mkdir()

    _git(["init", "--quiet", "--bare", str(gitdir)])
    _tracked(gitdir, workspace, "add", "--all", "--force")
    _tracked(gitdir, workspace, "commit", "--quiet", "--allow-empty", "-m", "baseline")
    return workspace


def neutralize_git(workspace: Path) -> None:
    """Rename any .git an agent created: host-side git would read a nested repo's config."""
    for base, dirs, files in os.walk(workspace):
        for name in [n for n in dirs + files if n.lower() == ".git"]:
            target = os.path.join(base, "_git.quarantined")
            while os.path.lexists(target):
                target += "_"
            os.rename(os.path.join(base, name), target)
            if name in dirs:
                dirs.remove(name)


def collect(job_dir: Path) -> list:
    """Write changes.patch (apply with `git apply`) and return changed file names."""
    workspace, gitdir = job_dir / "workspace", job_dir / "baseline.git"
    neutralize_git(workspace)
    _tracked(gitdir, workspace, "add", "--all")
    names = _tracked(gitdir, workspace, "diff", "--cached", "--name-only", "-z", "HEAD")
    patch = subprocess.run(
        ["git", f"--git-dir={gitdir}", f"--work-tree={workspace}", "diff", "--cached",
         "--binary", "--no-ext-diff", "--no-textconv", "HEAD"],
        cwd=workspace, capture_output=True, check=True,
        env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
    (job_dir / "changes.patch").write_bytes(patch.stdout)
    return [n for n in names.split("\0") if n]
