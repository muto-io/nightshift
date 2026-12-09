"""model: auto. A cheap model rates the task; the plan's policy decides which model runs it."""
from __future__ import annotations

from .config import TIERS, Job

SCHEMA = {
    "type": "object",
    "required": ["tier", "reason"],
    "properties": {"tier": {"type": "string", "enum": list(TIERS)},
                   "reason": {"type": "string"}},
}

GUIDE = """- simple: mechanical, clearly specified, easy to check (renames, formatting, small files)
- standard: everyday engineering with a clear scope (features, tests, reviews)
- hard: unclear cause, architecture decisions, security work, or costly if subtly wrong"""


def router_prompt(job: Job) -> str:
    return f"""Rate how demanding the task below is. Do not do the task.
Look at /workspace if it helps. Choose the cheapest tier that will do it well.

{GUIDE}

TASK:
{job.prompt}
"""


def choose(structured: object, attempt: int) -> tuple:
    """Return (tier, reason). Each failed attempt moves one tier up."""
    tier, reason = "standard", "router gave no usable answer"
    if isinstance(structured, dict) and structured.get("tier") in TIERS:
        tier, reason = structured["tier"], str(structured.get("reason") or "")[:200]
    return escalate(tier, attempt), reason


def escalate(tier: str, attempt: int) -> str:
    return TIERS[min(TIERS.index(tier) + attempt - 1, len(TIERS) - 1)]
