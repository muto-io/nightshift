import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / ".claude-sandbox" / "run-claude-sandbox.sh"


@pytest.fixture
def project(tmp_path):
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "podman").write_text("#!/bin/sh\nexit 0\n")
    (stub / "podman").chmod(0o755)
    proj = tmp_path / "proj"
    (proj / "sub").mkdir(parents=True)
    for name in (".env", "sub/server.key", ".env.example", "keep.py"):
        (proj / name).write_text("x")
    return proj, stub


def dry_run(project, **env):
    proj, stub = project
    full = {"PATH": f"{stub}:/usr/bin:/bin", "HOME": str(proj), "SANDBOX_DRY_RUN": "true", **env}
    out = subprocess.run(["bash", str(SCRIPT), str(proj)], env=full, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return next(l for l in out.stdout.splitlines() if "Dry run" in l), out.stderr


def test_environment_overrides_config_file(project):
    line, _ = dry_run(project, SANDBOX_NETWORK="none", SANDBOX_MEMORY="1g")
    assert "--network=none" in line and "--memory=1g" in line
    assert "--network=host" in dry_run(project)[0]


def test_secret_files_are_masked(project):
    line, _ = dry_run(project)
    assert "/dev/null:/project/.env:ro" in line and "/dev/null:/project/sub/server.key:ro" in line
    assert ".env.example" not in line and "keep.py" not in line
    assert "/dev/null" not in dry_run(project, SANDBOX_EXPOSE_SECRETS="true")[0]


def test_extra_env_is_split(project):
    line, _ = dry_run(project, SANDBOX_ENV_EXTRA="A=1,B=2")
    assert "-e A=1 -e B=2" in line


def test_host_network_warns(project):
    assert "no network isolation" in dry_run(project)[1]
    assert "no network isolation" not in dry_run(project, SANDBOX_NETWORK="none")[1]
