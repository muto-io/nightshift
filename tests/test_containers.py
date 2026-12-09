"""Full runs through real containers. Needs a built sandbox image, so off by default.

    NIGHTSHIFT_TEST_ENGINE=podman NIGHTSHIFT_TEST_IMAGE=nightshift-test:latest pytest tests/test_containers.py

tests/container/Containerfile builds the image: the sandbox image plus the stand-in claude.
"""
import os

import pytest

from nightshift.config import load_plan
from nightshift.orchestrator import Orchestrator
from nightshift.sandbox import SandboxDispatcher

from test_nightshift import job, root, write  # noqa: F401  (root is a fixture)

ENGINE = os.environ.get("NIGHTSHIFT_TEST_ENGINE", "")
IMAGE = os.environ.get("NIGHTSHIFT_TEST_IMAGE", "")
pytestmark = pytest.mark.skipif(not (ENGINE and IMAGE),
                                reason="set NIGHTSHIFT_TEST_ENGINE and NIGHTSHIFT_TEST_IMAGE")


def run(root, jobs):
    (root / "sandboxes" / "e2e.yaml").write_text(
        f"provider: builtin\nimage: {IMAGE}\nengine: {ENGINE}\n"
        "memory: 1g\ncpus: 1\nallow_hosts: [api.anthropic.com]\n")
    jobs = [{**j, "sandbox": "e2e", "timeout_minutes": 5} for j in jobs]
    plan = load_plan(write(root, jobs), root)
    orch = Orchestrator(plan, root, root / "runs" / "r1", SandboxDispatcher(ENGINE),
                        claude_bin="fake-claude", log=print)
    return orch.run()["jobs"]


def test_jobs_run_in_containers_and_hand_over_results(root):
    state = run(root, [
        job("first", verify="test -s out.txt"),
        job("second", "WRITE copy.txt", depends_on=["first"],
            verify="test -s /inputs/first/out.txt && ! touch /inputs/first/x"),
        job("planned", "build it", mode="auto"),
    ])
    for name in ("first", "second", "planned"):
        assert state[name]["status"] == "succeeded", state[name]
    assert state["planned"]["changed_files"] == ["a.txt", "b.txt"]
    out = root / "runs/r1/jobs/first/workspace/out.txt"
    assert out.stat().st_uid == os.getuid()  # written by the sandbox user, readable by us


def test_only_allowed_hosts_get_out(root):
    state = run(root, [job("net", "NET api.anthropic.com")])
    assert state["net"]["status"] == "succeeded", state["net"]
    lines = (root / "runs/r1/jobs/net/workspace/net.txt").read_text().splitlines()
    assert lines == ["allowed 200", "denied 403", "direct blocked"]


def test_container_cannot_write_outside_workspace(root):
    state = run(root, [job("ro", "WRITE /usr/x", retries=0)])
    assert state["ro"]["status"] == "failed"
