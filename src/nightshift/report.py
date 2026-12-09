"""The morning report."""
from __future__ import annotations

from pathlib import Path

ICON = {"succeeded": "✅", "failed": "❌", "skipped": "⏭️", "running": "⏳", "pending": "…"}


def render(run_dir: Path, plan, state: dict) -> str:
    jobs = state["jobs"]
    counts = {s: sum(1 for j in jobs.values() if j["status"] == s) for s in ICON}
    total = sum(j.get("cost_usd", 0) for j in jobs.values())
    lines = [
        f"# Night report: {plan.name}", "",
        f"{counts['succeeded']} succeeded, {counts['failed']} failed, {counts['skipped']} skipped. "
        f"Estimated cost ${total:.2f} of ${plan.max_total_usd:.2f}.",
        f"Started {state.get('started', '?')}, finished {state.get('finished', '?')}.", "",
        "| Job | Status | Mode | Minutes | Cost | Files changed |",
        "|---|---|---|---|---|---|",
    ]
    for job in plan.jobs:
        info = jobs[job.id]
        lines.append(
            f"| {job.id} | {ICON[info['status']]} {info['status']} | {job.mode} | "
            f"{info.get('minutes', '-')} | ${info.get('cost_usd', 0):.2f} | "
            f"{len(info.get('changed_files', []))} |")
    for job in plan.jobs:
        info = jobs[job.id]
        folder = run_dir / "jobs" / job.id
        lines += ["", f"## {job.id}"]
        models = list(dict.fromkeys(s["model"] for s in info.get("steps", []) if s.get("model")))
        if models:
            lines += ["", f"Models: {', '.join(models)}"]
        if info.get("error"):
            lines += ["", "**Problem:**", "", "```", info["error"].replace("```", "'''"), "```"]
        summary = folder / "summary.md"
        if summary.is_file() and info["status"] == "succeeded":
            text = summary.read_text(encoding="utf-8")
            lines += ["", text[:3000] + (" […]" if len(text) > 3000 else "")]
        if info.get("changed_files"):
            lines += ["", f"Review: `jobs/{job.id}/changes.patch` "
                          f"(apply with `git apply`), files in `jobs/{job.id}/workspace/`."]
    return "\n".join(lines) + "\n"


def write(run_dir: Path, plan, state: dict) -> Path:
    path = run_dir / "report.md"
    path.write_text(render(run_dir, plan, state), encoding="utf-8")
    return path
