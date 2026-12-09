"""Run one command inside a fresh, locked-down container."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .config import Sandbox

PROXY_SOURCE = Path(__file__).with_name("proxy.py")


class SandboxError(RuntimeError):
    pass


@dataclass
class Call:
    argv: list
    workspace: Path
    stdin: str = ""
    timeout: float = 600
    config_dir: Path | None = None
    inputs: dict = field(default_factory=dict)  # job id -> workspace, mounted read-only
    credentials: bool = True
    network: bool = True
    advisor: bool = False
    log: Path | None = None


@dataclass
class Result:
    code: int
    stdout: str
    stderr: str
    timed_out: bool = False


def _execute(argv, call: Call, env=None, cwd=None, on_timeout=None) -> Result:
    log = call.log
    log.parent.mkdir(parents=True, exist_ok=True)
    err = log.with_suffix(".stderr")
    timed_out = False
    # Stream to files so partial output survives a crash or timeout.
    with open(log, "wb") as out, open(err, "wb") as errf:
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=out, stderr=errf,
                                env=env, cwd=cwd, start_new_session=True)
        try:
            proc.communicate(call.stdin.encode(), timeout=call.timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            if on_timeout:
                on_timeout()
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
    return Result(proc.returncode, log.read_text(errors="replace"),
                  err.read_text(errors="replace"), timed_out)


class ContainerRunner:
    """docker or podman. One container per call, removed afterwards."""

    def __init__(self, engine: str = "docker"):
        self.engine = engine

    def _volume(self, source, target: str, read_only: bool = False) -> str:
        options = ["ro"] if read_only else []
        if self.engine == "podman" and Path("/sys/fs/selinux/enforce").exists():
            options.append("z")  # shared label: later steps and jobs read these too
        return f"{source}:{target}" + (f":{','.join(options)}" if options else "")

    def _cli(self, *args: str, check: bool = True) -> str:
        proc = subprocess.run([self.engine, *args], capture_output=True, text=True)
        if check and proc.returncode:
            raise SandboxError(f"{self.engine} {args[0]} failed: {proc.stderr.strip()}")
        return proc.stdout

    def preflight(self, box: Sandbox) -> None:
        if not shutil.which(self.engine):
            raise SandboxError(f"{self.engine} not found on PATH")
        self._cli("info")
        self._cli("image", "inspect", box.image)

    def _user(self) -> str:
        # Never root: Claude Code refuses some modes as root, and so should we.
        uid, gid = os.getuid(), os.getgid()
        return f"{uid}:{gid}" if uid else "10001:10001"

    def _hand_over(self, paths) -> None:
        """When the orchestrator itself is root, give writable mounts to the sandbox user."""
        if os.getuid():
            return
        for top in paths:
            os.chown(top, 10001, 10001, follow_symlinks=False)
            for base, dirs, files in os.walk(top):
                for name in dirs + files:
                    os.chown(os.path.join(base, name), 10001, 10001, follow_symlinks=False)

    def build_argv(self, box: Sandbox, call: Call, name: str, network: str, proxy: str) -> list:
        argv = [
            self.engine, "run", "--rm", "-i", "--init", "--name", name,
            "--user", self._user(), "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", "--read-only",
            "--tmpfs", "/tmp:rw,exec,mode=1777", "--tmpfs", "/home/agent:rw,exec,mode=1777",
            "--memory", box.memory, "--cpus", str(box.cpus), "--pids-limit", str(box.pids),
            "--network", network, "-w", "/workspace",
            "-v", self._volume(call.workspace.resolve(), "/workspace"),
            "-e", "HOME=/home/agent",
        ]
        if call.config_dir:
            cfg = call.config_dir.resolve()
            argv += ["-v", self._volume(cfg, "/agent-config"),
                     "-v", self._volume(cfg / "skills", "/agent-config/skills", True),
                     "-e", "CLAUDE_CONFIG_DIR=/agent-config",
                     "-e", "DISABLE_AUTOUPDATER=1",
                     # Keep subagents in the foreground so none is cut off at exit.
                     "-e", "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1"]
            if not call.advisor:
                # Also turns off feature-flag fetching, which the advisor depends on.
                argv += ["-e", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1"]
        for job_id, path in call.inputs.items():
            argv += ["-v", self._volume(path.resolve(), f"/inputs/{job_id}", True)]
        if proxy:
            for var in ("HTTPS_PROXY", "https_proxy"):
                argv += ["-e", f"{var}={proxy}"]
        for key, value in box.env.items():
            argv += ["-e", f"{key}={value}"]
        if call.credentials:
            # Name only: the value never appears in a process list or log.
            for key in box.pass_env:
                if os.environ.get(key):
                    argv += ["-e", key]
        if self.engine == "podman" and os.getuid():
            argv += ["--userns", "keep-id"]  # rootless: your user stays your user inside
        # Override the entrypoint: some images (ZPascal's among them) start bash by default.
        return argv + ["--entrypoint", call.argv[0], box.image, *call.argv[1:]]

    def run(self, box: Sandbox, call: Call) -> Result:
        token = uuid.uuid4().hex[:10]
        name, net, proxy_name = f"ns-agent-{token}", f"ns-net-{token}", f"ns-proxy-{token}"
        writable = [call.workspace] + ([call.config_dir] if call.config_dir else [])
        self._hand_over(writable)
        network, proxy = "none", ""
        try:
            if call.network and box.network == "open":
                network = "bridge"
            elif call.network:
                self._start_proxy(box, net, proxy_name)
                network, proxy = net, f"http://{proxy_name}:3128"
            argv = self.build_argv(box, call, name, network, proxy)
            result = _execute(argv, call,
                              on_timeout=lambda: self._cli("kill", name, check=False))
            if proxy:
                call.log.with_suffix(".egress").write_text(self._cli("logs", proxy_name, check=False))
            return result
        finally:
            self._cli("rm", "-f", name, check=False)
            if call.network and box.network == "restricted":
                self._cli("rm", "-f", proxy_name, check=False)
                self._cli("network", "rm", net, check=False)

    def _start_proxy(self, box: Sandbox, net: str, proxy_name: str) -> None:
        # --internal: the agent's network has no route out; only the proxy has two legs.
        self._cli("network", "create", "--internal", net)
        argv = ["create", "--name", proxy_name, "--network", "bridge", "--user", "10001:10001",
                "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
                "--memory", "256m", "--pids-limit", "128",
                "-v", self._volume(PROXY_SOURCE, "/opt/proxy.py", True),
                "--entrypoint", "python3", box.image, "/opt/proxy.py"]
        for host in box.allow_hosts:
            argv += ["--host", host]
        for port in box.allow_ports:
            argv += ["--port", str(port)]
        if box.allow_private:
            argv.append("--allow-private")
        self._cli(*argv)
        self._cli("network", "connect", net, proxy_name)
        self._cli("start", proxy_name)
        for _ in range(100):
            if "READY" in self._cli("logs", proxy_name, check=False):
                return
            time.sleep(0.1)
        raise SandboxError("egress proxy did not start")


class ExternalRunner:
    """Your own sandbox. The adapter command gets a JSON spec and must do the isolating."""

    def preflight(self, box: Sandbox) -> None:
        if not shutil.which(box.command[0]):
            raise SandboxError(f"sandbox adapter not found or not executable: {box.command[0]}")

    def run(self, box: Sandbox, call: Call) -> Result:
        spec = {
            "name": f"ns-ext-{uuid.uuid4().hex[:10]}",
            "argv": call.argv,
            "workspace": str(call.workspace.resolve()),
            "config_dir": str(call.config_dir.resolve()) if call.config_dir else None,
            "inputs": {k: str(v.resolve()) for k, v in call.inputs.items()},
            "network": box.network if call.network else "none",
            "allow_hosts": box.allow_hosts, "allow_ports": box.allow_ports,
            "memory": box.memory, "cpus": box.cpus, "pids": box.pids, "env": box.env,
            "pass_env": box.pass_env if call.credentials else [],
            "advisor": call.advisor,
        }
        call.log.parent.mkdir(parents=True, exist_ok=True)
        spec_file = call.log.with_suffix(".spec.json").resolve()
        spec_file.write_text(json.dumps(spec, indent=2))
        env = dict(os.environ)
        if not call.credentials:
            for key in box.pass_env:
                env.pop(key, None)
        argv = [*box.command, str(spec_file)]

        def stop():
            subprocess.run([*box.command, "--stop", spec["name"]], env=env,
                           capture_output=True, timeout=60, check=False)

        return _execute(argv, call, env=env, on_timeout=stop)


class SandboxDispatcher:
    """Picks the sandbox solution named by each profile."""

    def __init__(self, engine: str = "auto"):
        self.engine = engine  # command-line override, 'auto' = let the profile decide

    def for_box(self, box: Sandbox):
        if box.provider == "external":
            return ExternalRunner()
        engine = self.engine if self.engine != "auto" else box.engine
        if engine == "auto":
            engine = "podman" if shutil.which("podman") else "docker"
        return ContainerRunner(engine)

    def preflight(self, box: Sandbox) -> None:
        self.for_box(box).preflight(box)

    def run(self, box: Sandbox, call: Call) -> Result:
        return self.for_box(box).run(box, call)


class LocalRunner:
    """NO ISOLATION. Runs on the host; for tests and debugging only."""

    def preflight(self, box: Sandbox) -> None:
        pass

    def run(self, box: Sandbox, call: Call) -> Result:
        env = {k: v for k, v in os.environ.items()}
        env.update(box.env)
        if not call.credentials:
            for key in box.pass_env:
                env.pop(key, None)
        if call.config_dir:
            env["CLAUDE_CONFIG_DIR"] = str(call.config_dir.resolve())
        argv = [a.replace("/agent-config", str(call.config_dir.resolve()))
                if call.config_dir else a for a in call.argv]
        return _execute(argv, call, env=env, cwd=call.workspace)
