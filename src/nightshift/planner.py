"""mode: auto. A planner agent proposes the team; the orchestrator checks and runs it."""
from __future__ import annotations

from pathlib import Path

from .config import NAME_RE, TIERS, Job, find_cycle
from .routing import GUIDE

PLANNER_TOOLS = ["Read", "Glob", "Grep"]

SCHEMA = {
    "type": "object",
    "required": ["rationale", "steps"],
    "properties": {
        "rationale": {"type": "string"},
        "steps": {"type": "array", "minItems": 1, "items": {
            "type": "object",
            "required": ["id", "role", "prompt"],
            "properties": {
                "id": {"type": "string"}, "role": {"type": "string"},
                "prompt": {"type": "string"},
                "depends_on": {"type": "array", "items": {"type": "string"}},
                "skills": {"type": "array", "items": {"type": "string"}},
                "tools": {"type": "array", "items": {"type": "string"}},
                "tier": {"type": "string", "enum": list(TIERS)},
            }}},
    },
}


class PlanRejected(ValueError):
    pass


def skill_summary(root: Path, name: str) -> str:
    text = (root / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.startswith("description:"):
            return f"- {name}: {line.split(':', 1)[1].strip()}"
    return f"- {name}"


def planner_prompt(root: Path, job: Job) -> str:
    skills = "\n".join(skill_summary(root, s) for s in job.skills) or "(none)"
    tiers = (f"\n- Give every step a 'tier', the cheapest that does it well:\n{GUIDE}"
             if job.model == "auto" else "")
    return f"""Plan how to carry out the task below. Do not do the task yourself.
Look at /workspace if it helps, then return a list of agent steps.

Rules:
- Use as few agents as the task needs, at most {job.max_agents}. One is often right.
- Steps share /workspace and run one after another in dependency order.
- Each step prompt must be self-contained; that agent sees nothing of this planning.
- Step ids: lowercase letters, digits, '-' or '_'.{tiers}
- Allowed tools: {", ".join(job.tools)}
- Available skills:
{skills}

TASK:
{job.prompt}
"""


def validate(job: Job, data: object) -> list:
    """Reject anything beyond what the job already allows; return steps in run order."""
    if not isinstance(data, dict) or not isinstance(data.get("steps"), list):
        raise PlanRejected("planner returned no step list")
    steps = data["steps"]
    if not 1 <= len(steps) <= job.max_agents:
        raise PlanRejected(f"{len(steps)} steps; allowed 1..{job.max_agents}")
    by_id: dict = {}
    for step in steps:
        if not isinstance(step, dict):
            raise PlanRejected("step is not an object")
        step_id = step.get("id")
        if not isinstance(step_id, str) or not NAME_RE.match(step_id) or step_id in by_id:
            raise PlanRejected(f"bad or duplicate step id {step_id!r}")
        if not str(step.get("prompt") or "").strip():
            raise PlanRejected(f"step {step_id}: empty prompt")
        for key, allowed in (("skills", job.skills), ("tools", job.tools)):
            values = step.get(key) or []
            extra = [v for v in values if v not in allowed]
            if extra:
                raise PlanRejected(f"step {step_id}: {key} not allowed for this job: {extra}")
        if step.get("tier", "standard") not in TIERS:
            raise PlanRejected(f"step {step_id}: unknown tier")
        by_id[step_id] = step
    deps = {i: list(s.get("depends_on") or []) for i, s in by_id.items()}
    if any(d not in by_id for ds in deps.values() for d in ds):
        raise PlanRejected("step depends on an unknown step")
    if find_cycle(deps):
        raise PlanRejected("steps form a cycle")
    ordered: list = []
    while len(ordered) < len(by_id):
        done = {s["id"] for s in ordered}
        ordered += [s for i, s in by_id.items() if i not in done and set(deps[i]) <= done]
    return ordered
