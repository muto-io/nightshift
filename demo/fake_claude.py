#!/usr/bin/env python3
"""A slow, free stand-in for claude so you can watch the dashboard. Calls no model."""
import json
import random
import sys
import time

prompt = sys.stdin.read()
argv = sys.argv[1:]


def emit(**event):
    print(json.dumps(event), flush=True)


def tool(uid, name, parent=None, **args):
    emit(type="assistant", parent_tool_use_id=parent,
         message={"content": [{"type": "tool_use", "id": uid, "name": name, "input": args}]})


def finish(uid, parent=None):
    emit(type="user", parent_tool_use_id=parent,
         message={"content": [{"type": "tool_result", "tool_use_id": uid}]})


def work(prefix, parent=None):
    for number, (name, key, value) in enumerate([
            ("Read", "file_path", "calc.py"), ("Grep", "pattern", "def "),
            ("Bash", "command", "python3 -m pytest -q"), ("Edit", "file_path", "calc.py")]):
        tool(f"{prefix}-{number}", name, parent, **{key: value})
        time.sleep(random.uniform(1.5, 3.5))
        finish(f"{prefix}-{number}", parent)


structured = None
if "--json-schema" in argv and '"tier", "reason"' in argv[argv.index("--json-schema") + 1]:
    time.sleep(2)
    structured = {"tier": "simple", "reason": "demo"}
elif "--json-schema" in argv:
    time.sleep(4)
    structured = {"rationale": "demo", "steps": [
        {"id": "analyse", "role": "finds the defect", "prompt": "analyse"},
        {"id": "fix", "role": "fixes and tests it", "prompt": "fix", "depends_on": ["analyse"]}]}
elif "--agents" in argv:
    for agent in ("tester", "critic"):
        tool(agent, "Agent", subagent_type=agent, description=f"demo task for {agent}")
        work(agent, parent=agent)
        finish(agent)
else:
    work("main")

for name in ("REVIEW.md", "demo.txt"):
    with open(name, "w") as handle:
        handle.write("demo output\n")
emit(type="result", subtype="success", is_error=False, result="Demo finished.",
     total_cost_usd=0.0, structured_output=structured)
