import asyncio
import json
import shutil
import sys
from pathlib import Path

import pytest
import yaml

from nightshift import agent, planner, proxy, workspace
from nightshift.cli import main
from nightshift.config import ConfigError, load_plan
from nightshift.orchestrator import Orchestrator
from nightshift.sandbox import Call, ContainerRunner, LocalRunner

REPO = Path(__file__).resolve().parent.parent
FAKE = str(Path(__file__).with_name("fake_claude.py"))


@pytest.fixture
def root(tmp_path):
    for name in ("skills", "sandboxes", "jobs"):
        shutil.copytree(REPO / name, tmp_path / name)
    return tmp_path


def write(root, jobs, **top):
    path = root / "jobs" / "t.yaml"
    path.write_text(yaml.safe_dump({"version": 1, "jobs": jobs, **top}))
    return path


def run(root, jobs, **top):
    plan = load_plan(write(root, jobs, **top), root)
    waits = []
    orch = Orchestrator(plan, root, root / "runs" / "r1", LocalRunner(), claude_bin=FAKE,
                        sleep=waits.append, log=lambda *_: None)
    return orch.run()["jobs"], waits


def job(id, prompt="WRITE out.txt", **extra):
    return {"id": id, "prompt": prompt, **extra}


def test_examples_validate():
    for name in ("hello.yaml", "nightly.example.yaml"):
        assert load_plan(REPO / "jobs" / name, REPO).jobs


@pytest.mark.parametrize("jobs,message", [
    ([job("a", depends_on=["b"]), job("b", depends_on=["a"])], "cycle"),
    ([job("a", depends_on=["zz"])], "unknown job"),
    ([job("../x")], "must match"),
    ([job("a", skills=["nope"])], "unknown skill"),
    ([job("a", tools=["WebFetch"])], "not permitted"),
    ([job("a", typo=1)], "unknown key"),
    ([job("a", mode="team")], "needs an 'agents'"),
    ([job("a", source={"from": "b"})], "depends_on"),
    ([job("a", sandbox="../../etc")], "must match"),
])
def test_invalid_config(root, jobs, message):
    with pytest.raises(ConfigError, match=message):
        load_plan(write(root, jobs), root)


def test_default_and_job_skills_add_up(root):
    plan = load_plan(write(root, [job("a", skills=["test-writer"])],
                           skill_sets={"base": ["handoff-notes"]},
                           defaults={"skill_set": "base"}), root)
    assert plan.jobs[0].skills == ["handoff-notes", "test-writer"]


def test_order_dependencies_and_handover(root):
    state, _ = run(root, [
        job("late", "WRITE b.txt", depends_on=["early"], source={"from": "early"}),
        job("early", "WRITE a.txt"),
        job("bad", "FAIL", retries=0),
        job("child", depends_on=["bad"]),
    ])
    assert {k: v["status"] for k, v in state.items()} == {
        "early": "succeeded", "late": "succeeded", "bad": "failed", "child": "skipped"}
    run_dir = root / "runs" / "r1"
    assert (run_dir / "jobs/late/workspace/a.txt").exists()
    assert state["late"]["changed_files"] == ["b.txt"]
    assert "b.txt" in (run_dir / "jobs/late/changes.patch").read_text()
    assert "2 succeeded, 1 failed, 1 skipped" in (run_dir / "report.md").read_text()


def test_auto_mode_runs_planned_agents_in_order(root):
    state, _ = run(root, [job("a", "build it", mode="auto")])
    assert state["a"]["status"] == "succeeded", state
    assert state["a"]["changed_files"] == ["a.txt", "b.txt"]
    assert state["a"]["cost_usd"] == pytest.approx(0.3)


def test_planner_cannot_escalate(root):
    state, _ = run(root, [job("a", "ESCALATE", mode="auto", retries=0)])
    assert state["a"]["status"] == "failed"
    assert "not allowed" in state["a"]["error"]


def test_plan_limits(root):
    one = load_plan(write(root, [job("a", mode="auto", max_agents=1)]), root).jobs[0]
    with pytest.raises(planner.PlanRejected):
        planner.validate(one, {"steps": [{"id": "a", "prompt": "x"}, {"id": "b", "prompt": "x"}]})


def test_rate_limit_waits_then_retries(root):
    state, waits = run(root, [job("a", "RATE")], run={"retry_wait_minutes": 2})
    assert state["a"]["status"] == "succeeded" and state["a"]["attempts"] == 2
    assert waits == [120]


def test_verify_decides_success(root):
    state, _ = run(root, [job("a", verify="test -f out.txt"),
                          job("b", verify="exit 3", retries=0)])
    assert state["a"]["status"] == "succeeded"
    assert "verify failed (exit 3)" in state["b"]["error"]


def test_timeout(root):
    state, _ = run(root, [job("a", "SLEEP 20", timeout_minutes=0.02)])
    assert state["a"]["error"] == "timeout" and state["a"]["attempts"] == 1
    assert state["a"]["cost_usd"] == 5


def test_total_budget_cap(root):
    state, _ = run(root, [job("a", budget_usd=1), job("b", budget_usd=1)],
                   run={"max_total_usd": 1.05, "max_parallel": 2})
    assert state["a"]["status"] == "succeeded"
    assert state["b"]["error"] == "total budget exhausted"


def test_planted_git_config_never_runs_on_host(root, tmp_path):
    flag = tmp_path / "pwned"
    state, _ = run(root, [job("a", f"GITTRAP {flag}")])
    assert state["a"]["status"] == "succeeded", state
    assert not flag.exists()
    assert "nested/f.txt" in state["a"]["changed_files"]


def test_source_copy_excludes_secrets_and_leaves_original(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / ".env").write_text("SECRET")
    (src / "keep.py").write_text("x = 1\n")
    ws = workspace.prepare(tmp_path / "job", {"path": str(src)})
    assert sorted(p.name for p in ws.iterdir()) == ["keep.py"]
    (ws / "keep.py").write_text("x = 2\n")
    assert workspace.collect(tmp_path / "job") == ["keep.py"]
    assert (src / "keep.py").read_text() == "x = 1\n"


def test_container_is_locked_down(root, tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret-value")
    box = load_plan(write(root, [job("a")]), root).sandboxes["default"]
    call = Call(argv=["claude"], workspace=tmp_path)
    argv = ContainerRunner().build_argv(box, call, "n", "net", "http://p:3128")
    joined = " ".join(argv)
    for flag in ("--cap-drop ALL", "no-new-privileges", "--read-only", "--pids-limit"):
        assert flag in joined
    assert "sk-secret-value" not in joined and "ANTHROPIC_API_KEY" in argv
    call.credentials = False
    assert "ANTHROPIC_API_KEY" not in ContainerRunner().build_argv(box, call, "n", "none", "")


def test_command_ignores_workspace_settings(root):
    one = load_plan(write(root, [job("a", model="sonnet")]), root).jobs[0]
    argv = agent.command("claude", one, ["Read"], 1)
    assert argv[argv.index("--setting-sources") + 1] == "user"
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
    assert "--dangerously-skip-permissions" not in argv


def test_proxy_allowlist():
    assert proxy.host_allowed("api.anthropic.com", ["api.anthropic.com"])
    assert not proxy.host_allowed("api.anthropic.com.evil.io", ["api.anthropic.com"])
    assert proxy.host_allowed("a.example.com", ["*.example.com"])
    assert not proxy.host_allowed("badexample.com", ["*.example.com"])
    assert proxy.parse_connect("GET http://x/ HTTP/1.1") is None
    with pytest.raises(PermissionError):
        asyncio.run(proxy.resolve_checked("127.0.0.1", 443, False))


def test_submit_and_drain(root, monkeypatch):
    monkeypatch.setenv("NIGHTSHIFT_CLAUDE_BIN", FAKE)
    (root / "jobs/p.md").write_text("WRITE out.txt")
    path = write(root, [{"id": "a", "prompt_file": "p.md"}])
    base = ["--root", str(root), "--engine", "local"]
    assert main(base + ["submit", str(path)]) == 0
    assert main(base + ["drain"]) == 2  # refuses to run unsandboxed without the flag
    assert main(base + ["submit", str(path)]) == 0
    assert main(["--root", str(root), "--engine", "local", "--allow-unsandboxed", "drain"]) == 0
    assert not list((root / "queue").glob("*.yaml"))


def test_deadline_is_shared_across_a_night(root):
    import datetime as dt
    now = dt.datetime.now()
    since = now - dt.timedelta(hours=2)
    deadline = (now - dt.timedelta(hours=1)).strftime("%H:%M")
    plan = load_plan(write(root, [job("a")], run={"deadline": deadline}), root)
    orch = Orchestrator(plan, root, root / "runs" / "r2", LocalRunner(), claude_bin=FAKE,
                        log=lambda *_: None, since=since)
    assert orch.run()["jobs"]["a"]["error"] == "deadline reached"


def test_dashboard_shows_agents_and_rejects_foreign_hosts(root):
    import http.client
    import threading

    from nightshift.dashboard import make_server

    run(root, [job("a", "build it", mode="auto", verify="true")])
    (root / "runs/r1/plan.yaml").write_text((root / "jobs/t.yaml").read_text())
    server = make_server(root, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def get(path, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", path, headers={"Host": host} if host else {})
        response = conn.getresponse()
        return response.status, response.read()

    try:
        status, body = get("/api/status")
        agents = json.loads(body)["runs"][0]["jobs"][0]["agents"]
        assert status == 200
        assert [a["name"] for a in agents] == ["planner", "first", "second", "verify"]
        assert {a["status"] for a in agents} == {"succeeded"}
        assert get("/api/status", "evil.example")[0] == 403
        assert get("/../../etc/passwd")[0] == 404
        assert b"textContent" in get("/")[1]
        assert server.server_address[0] == "127.0.0.1"
    finally:
        server.shutdown()
        server.server_close()


def test_transcript_tracks_subagents_and_partial_lines(tmp_path):
    from nightshift.dashboard import Transcript

    def line(kind, block, parent=None):
        return json.dumps({"type": kind, "parent_tool_use_id": parent,
                           "message": {"content": [block]}}) + "\n"

    log = tmp_path / "t.jsonl"
    start = line("assistant", {"type": "tool_use", "id": "x", "name": "Agent",
                               "input": {"subagent_type": "tester"}})
    step = line("assistant", {"type": "tool_use", "id": "y", "name": "Read",
                              "input": {"file_path": "a.py"}}, "x")
    log.write_text(start + step[:20])
    follow = Transcript()
    follow.feed(log)
    assert follow.subagents["x"]["status"] == "running"
    log.write_text(start + step)
    follow.feed(log)
    assert follow.subagents["x"]["activity"] == "Read: a.py"
    with open(log, "a") as handle:
        handle.write(line("user", {"type": "tool_result", "tool_use_id": "x"}))
    follow.feed(log)
    assert follow.subagents["x"]["status"] == "succeeded"


def test_router_picks_model_and_escalates_on_failure(root):
    state, _ = run(root, [job("a", model="auto", verify="exit 1", retries=2)],
                   model_policy={"hard": "big-model"})
    assert state["a"]["attempts"] == 3
    # The fake router gives no rating, so: standard first, then one tier up (capped).
    models = [s["model"] for s in state["a"]["steps"] if s["key"].endswith("/main")]
    assert models == ["sonnet", "big-model", "big-model"]
    routers = [s["model"] for s in state["a"]["steps"] if s["key"].endswith("/router")]
    assert routers == ["haiku"] * 3


def test_advisor_flag_and_environment(root, tmp_path):
    plan = load_plan(write(root, [job("a", advisor="opus")]), root)
    one, box = plan.jobs[0], plan.sandboxes["default"]
    assert "--advisor" in agent.command("claude", one, ["Read"], 1, model="sonnet", advisor="opus")
    assert "--advisor" not in agent.command("claude", one, ["Read"], 1, model="opus", advisor="opus")
    (tmp_path / "cfg").mkdir()
    for advisor in (True, False):
        call = Call(argv=["claude"], workspace=tmp_path, config_dir=tmp_path / "cfg", advisor=advisor)
        argv = " ".join(ContainerRunner().build_argv(box, call, "n", "none", ""))
        assert ("NONESSENTIAL" in argv) is not advisor


def test_model_policy_is_validated(root):
    with pytest.raises(ConfigError, match="model_policy"):
        load_plan(write(root, [job("a")], model_policy={"hard": "--oops"}), root)


def profile(root, text):
    (root / "sandboxes" / "t.yaml").write_text(text)
    return load_plan(write(root, [job("a", sandbox="t")]), root).sandboxes["t"]


def test_rootless_sandbox_is_the_default_and_others_selectable(root):
    default = load_plan(write(root, [job("a")]), root).sandboxes["default"]
    assert (default.provider, default.image) == ("rootless-sandbox", "nightshift-rootless:latest")
    assert profile(root, "provider: builtin\n").image == "nightshift-sandbox:latest"
    for bad in ("provider: nope\n", "provider: external\n", "command: [x]\n"):
        with pytest.raises(ConfigError):
            profile(root, bad)


def test_entrypoint_override_and_podman_user_mapping(root, tmp_path, monkeypatch):
    box = load_plan(write(root, [job("a")]), root).sandboxes["default"]
    call = Call(argv=["claude", "-p"], workspace=tmp_path)
    monkeypatch.setattr("os.getuid", lambda: 1000)
    argv = ContainerRunner("podman").build_argv(box, call, "n", "none", "")
    assert argv[-4:] == ["--entrypoint", "claude", box.image, "-p"]
    assert argv[argv.index("--userns") + 1] == "keep-id"
    assert "--userns" not in ContainerRunner("docker").build_argv(box, call, "n", "none", "")


def test_external_sandbox_adapter(root):
    adapter = root / "adapter.py"
    adapter.write_text(f"""#!{sys.executable}
import json, os, sys
spec = json.load(open(sys.argv[1]))
os.chdir(spec["workspace"])
os.environ["CLAUDE_CONFIG_DIR"] = spec["config_dir"]
os.execv({FAKE!r}, [{FAKE!r}, *spec["argv"][1:]])
""")
    adapter.chmod(0o755)
    from nightshift.sandbox import SandboxDispatcher

    (root / "sandboxes" / "t.yaml").write_text("provider: external\ncommand: [./adapter.py]\n")
    plan = load_plan(write(root, [job("a", sandbox="t")]), root)
    orch = Orchestrator(plan, root, root / "runs" / "x", SandboxDispatcher(), claude_bin=FAKE,
                        log=lambda *_: None)
    assert orch.run()["jobs"]["a"]["changed_files"] == ["out.txt"]


def test_dashboard_lists_team_agents_once(root, tmp_path):
    from nightshift.dashboard import Collector

    info = {"attempts": 1, "steps": [{"key": "attempt-1/router", "name": "router"},
                                     {"key": "attempt-1/main", "name": "main"}]}
    rows = Collector(root)._agents(tmp_path, info, {"tester": {}}, "running")
    assert [r["name"] for r in rows] == ["router", "main", "tester"]


def test_default_root_is_repo_root(monkeypatch):
    import argparse
    from nightshift.cli import home
    monkeypatch.delenv("NIGHTSHIFT_HOME", raising=False)
    root = home(argparse.Namespace(root=None))
    assert (root / "sandboxes" / "default.yaml").is_file()
