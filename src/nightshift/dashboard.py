"""Local, read-only status page. Binds to 127.0.0.1 and only ever reads files."""
from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

PAGE = Path(__file__).with_name("dashboard.html")
MAX_RUNS = 15
AGENT_TOOLS = ("Agent", "Task")


class Transcript:
    """Follows one stream-json file incrementally: current action and subagents."""

    def __init__(self):
        self.offset = 0
        self.activity = ""
        self.subagents: dict = {}  # tool_use id -> {name, task, status, activity}

    def feed(self, path: Path) -> None:
        try:
            if path.stat().st_size < self.offset:  # file was recreated
                self.__init__()
            with open(path, "rb") as handle:
                handle.seek(self.offset)
                chunk = handle.read()
        except OSError:
            return
        complete = chunk[:chunk.rfind(b"\n") + 1]  # leave a half-written line for later
        self.offset += len(complete)
        for line in complete.splitlines():
            try:
                self._event(json.loads(line))
            except (ValueError, AttributeError, TypeError):
                continue

    def _event(self, event: dict) -> None:
        if event.get("type") not in ("assistant", "user"):
            return
        parent = event.get("parent_tool_use_id")
        content = (event.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            kind = block.get("type")
            if kind == "tool_use":
                args = block.get("input") or {}
                if block.get("name") in AGENT_TOOLS:
                    self.subagents[block.get("id")] = {
                        "name": str(args.get("subagent_type") or "agent")[:60],
                        "task": str(args.get("description") or "")[:120],
                        "status": "running", "activity": ""}
                self._note(parent, describe(block.get("name"), args))
            elif kind == "tool_result" and block.get("tool_use_id") in self.subagents:
                done = self.subagents[block["tool_use_id"]]
                done["status"] = "failed" if block.get("is_error") else "succeeded"
            elif kind == "text" and event["type"] == "assistant" and block.get("text"):
                self._note(parent, " ".join(str(block["text"]).split())[:160])

    def _note(self, parent, text: str) -> None:
        if parent in self.subagents:
            self.subagents[parent]["activity"] = text
        else:
            self.activity = text


def describe(name, args: dict) -> str:
    for key in ("file_path", "command", "pattern", "skill", "description", "query", "url"):
        if args.get(key):
            return f"{name}: {' '.join(str(args[key]).split())}"[:160]
    return str(name)


def alive(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class Collector:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.cache: dict = {}
        self.lock = threading.Lock()

    def snapshot(self) -> dict:
        with self.lock:
            runs_dir = self.root / "runs"
            dirs = sorted((p for p in runs_dir.glob("*") if p.is_dir()),
                          key=lambda p: p.stat().st_mtime, reverse=True)[:MAX_RUNS]
            runs = [r for r in (self._run(d) for d in dirs) if r]
            queue = [self._queued(p) for p in sorted((self.root / "queue").glob("*.yaml"))]
            return {"now": time.time(), "runs": runs, "queue": queue}

    def _queued(self, path: Path) -> dict:
        data = _read_yaml(path)
        return {"file": path.name, "name": str(data.get("name") or path.stem),
                "jobs": [str(j.get("id")) for j in data.get("jobs") or []]}

    def _run(self, run_dir: Path):
        plan = _read_yaml(run_dir / "plan.yaml")
        try:
            state = json.loads((run_dir / "state.json").read_text())
        except (OSError, ValueError):
            state = {}
        if not plan and not state:
            return None
        if not state:
            status = "failed" if (run_dir / "report.md").exists() else "waiting"
        elif state.get("finished"):
            status = "finished"
        else:
            status = "running" if alive(state.get("pid")) else "interrupted"
        jobs = []
        for spec in plan.get("jobs") or []:
            job_id = str(spec.get("id"))
            info = (state.get("jobs") or {}).get(job_id, {})
            job_status = info.get("status", "pending")
            if status == "interrupted" and job_status == "running":
                job_status = "interrupted"
            team = spec.get("agents") or {}
            jobs.append({
                "id": job_id,
                "mode": spec.get("mode") or (plan.get("defaults") or {}).get("mode", "single"),
                "depends_on": spec.get("depends_on") or [],
                "status": job_status, "error": str(info.get("error") or "")[:400],
                "cost_usd": info.get("cost_usd", 0), "attempts": info.get("attempts", 0),
                "agents": self._agents(run_dir / "jobs" / job_id, info, team, status),
            })
        return {"id": run_dir.name, "name": str(state.get("name") or plan.get("name") or ""),
                "status": status, "jobs": jobs}

    def _agents(self, job_dir: Path, info: dict, team: dict, run_status: str) -> list:
        rows = []
        steps = info.get("steps") or []
        current = f"attempt-{info.get('attempts', 1)}/"
        for step in steps:
            key = step.get("key", "")
            if key != "verify" and not key.startswith(current):
                continue
            status = step.get("status", "pending")
            if run_status == "interrupted" and status == "running":
                status = "interrupted"
            log = job_dir / (key if key != "verify" else "") / "transcript.jsonl"
            follow = Transcript()
            if key != "verify":
                follow = self.cache.setdefault(str(log), follow)
                follow.feed(log)
            row = {"name": step.get("name", ""), "role": step.get("role", ""), "status": status,
                   "started": step.get("started"), "ended": step.get("ended"),
                   "activity": follow.activity, "level": 0,
                   "model": step.get("model", ""), "advisor": step.get("advisor", "")}
            rows.append(row)
            seen = set()
            for sub in follow.subagents.values():
                seen.add(sub["name"])
                sub_status = sub["status"]
                if sub_status == "running" and status != "running":
                    sub_status = "interrupted"
                rows.append({"name": sub["name"], "role": sub["task"], "status": sub_status,
                             "activity": sub["activity"], "level": 1})
            for name, spec in (team.items() if key.endswith("/main") else ()):  # not called (yet)
                if name not in seen:
                    rows.append({"name": name, "role": str(spec.get("description", ""))[:120],
                                 "status": "idle", "activity": "", "level": 1})
        return rows


def _read_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def make_server(root: Path, port: int) -> ThreadingHTTPServer:
    collector = Collector(root)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            port_now = self.server.server_address[1]
            # Reject foreign Host headers so a web page cannot reach us via DNS rebinding.
            if self.headers.get("Host") not in (f"127.0.0.1:{port_now}", f"localhost:{port_now}"):
                return self._send(403, "text/plain", b"forbidden")
            if self.path == "/":
                return self._send(200, "text/html; charset=utf-8", PAGE.read_bytes())
            if self.path == "/api/status":
                body = json.dumps(collector.snapshot(), default=str).encode()
                return self._send(200, "application/json", body)
            return self._send(404, "text/plain", b"not found")

        def _send(self, code, ctype, body):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; style-src 'unsafe-inline'; "
                             "script-src 'unsafe-inline'; connect-src 'self'")
            self.end_headers()
            self.wfile.write(body)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(root: Path, port: int) -> None:
    server = make_server(root, port)
    print(f"dashboard: http://127.0.0.1:{server.server_address[1]}  (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
