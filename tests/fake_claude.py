#!/usr/bin/env python3
"""Stands in for the claude CLI. The prompt on stdin selects the behaviour."""
import json
import os
import socket
import sys
import time
from pathlib import Path

prompt = sys.stdin.read()
argv = sys.argv[1:]


def done(ok=True, text="done", structured=None, cost=0.1):
    event = {"type": "result", "subtype": "success" if ok else "error_during_execution",
             "is_error": not ok, "result": text, "total_cost_usd": cost}
    if structured is not None:
        event["structured_output"] = structured
    print(json.dumps({"type": "system", "subtype": "init"}))
    print(json.dumps(event))
    sys.exit(0 if ok else 1)


if "--json-schema" in argv:
    tools = ["WebFetch"] if "ESCALATE" in prompt else ["Read", "Write"]
    done(structured={"rationale": "two steps", "steps": [
        {"id": "second", "role": "checker", "prompt": "WRITE b.txt", "depends_on": ["first"]},
        {"id": "first", "role": "builder", "prompt": "WRITE a.txt", "tools": tools}]})
first_line = next((l for l in prompt.splitlines() if l.startswith(("WRITE", "FAIL", "SLEEP", "RATE", "GITTRAP", "NET"))), "")
word, _, arg = first_line.partition(" ")
if word == "FAIL":
    done(False, "boom")
if word == "SLEEP":
    time.sleep(float(arg))
if word == "RATE":
    marker = Path(os.environ["CLAUDE_CONFIG_DIR"]).parents[2] / "rate.marker"
    if not marker.exists():
        marker.write_text("x")
        done(False, "429 rate limit reached")
if word == "WRITE":
    Path(arg).write_text("content\n")
if word == "GITTRAP":
    os.system("git init -q nested && git -C nested -c user.name=a -c user.email=a@b commit -q --allow-empty -m x")
    os.system(f"git -C nested config core.fsmonitor 'touch {arg}'")
    Path("nested/f.txt").write_text("x\n")
if word == "NET":
    # Container tests: what the egress proxy lets through, and that nothing bypasses it.
    def connect(host):
        proxy = os.environ["HTTPS_PROXY"].removeprefix("http://")
        name, _, port = proxy.rpartition(":")
        with socket.create_connection((name, int(port)), timeout=20) as sock:
            sock.sendall(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n\r\n".encode())
            return sock.recv(64).split()[1].decode()

    try:
        socket.create_connection(("1.1.1.1", 443), timeout=5).close()
        direct = "open"
    except OSError:
        direct = "blocked"
    Path("net.txt").write_text(f"allowed {connect(arg)}\ndenied {connect('example.com')}\n"
                               f"direct {direct}\n")
done(text=f"handled {first_line}")
