"""Schedule jobs by dependency and priority, within budget and deadline."""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from . import agent, planner, report, routing, workspace
from .config import Job, Plan
from .sandbox import Call

FINAL = ("succeeded", "failed", "skipped")


def next_occurrence(hhmm: str, now: dt.datetime) -> dt.datetime:
    hour, minute = map(int, hhmm.split(":"))
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return target if target > now else target + dt.timedelta(days=1)


class Orchestrator:
    def __init__(self, plan: Plan, root: Path, run_dir: Path, runner, claude_bin="claude",
                 sleep=time.sleep, log=print, since: dt.datetime | None = None):
        self.plan, self.root, self.run_dir = plan, Path(root), Path(run_dir)
        self.runner, self.claude_bin, self.sleep, self.log = runner, claude_bin, sleep, log
        self.lock = threading.Lock()
        self.deadline = (next_occurrence(plan.deadline, since or dt.datetime.now()).timestamp()
                         if plan.deadline else None)
        self.state = self._load_state()

    # ----- state -----------------------------------------------------------
    def _load_state(self) -> dict:
        path = self.run_dir / "state.json"
        state = json.loads(path.read_text()) if path.is_file() else {"jobs": {}}
        for job in self.plan.jobs:
            old = state["jobs"].get(job.id, {})
            if old.get("status") != "succeeded":
                # Fresh attempt on resume, but keep what was already spent.
                cost = old.get("cost_usd", 0.0)
                state["jobs"][job.id] = {"status": "pending", "cost_usd": cost, "prior_usd": cost}
        state["name"] = self.plan.name
        state["pid"] = os.getpid()  # lets the dashboard spot a dead run
        state.pop("finished", None)
        return state

    def save(self) -> None:
        with self.lock:
            tmp = self.run_dir / "state.json.tmp"
            tmp.write_text(json.dumps(self.state, indent=2))
            os.replace(tmp, self.run_dir / "state.json")

    def _set(self, job_id: str, **values) -> None:
        with self.lock:
            self.state["jobs"][job_id].update(values)
        self.save()

    def _step(self, job_id: str, key: str, **values) -> None:
        """Create or update one agent step; the dashboard reads these."""
        with self.lock:
            steps = self.state["jobs"][job_id].setdefault("steps", [])
            for step in steps:
                if step["key"] == key:
                    step.update(values)
                    break
            else:
                steps.append({"key": key, **values})
        self.save()

    def spent(self) -> float:
        return sum(j.get("cost_usd", 0.0) for j in self.state["jobs"].values())

    def _time_left(self) -> float:
        return float("inf") if self.deadline is None else self.deadline - time.time()

    # ----- scheduling ------------------------------------------------------
    def run(self) -> dict:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        for box in self.plan.sandboxes.values():
            self.runner.preflight(box)
        self.state["started"] = dt.datetime.now().isoformat(timespec="seconds")
        self.save()
        order = sorted(self.plan.jobs, key=lambda j: -j.priority)  # stable: file order ties
        running: dict = {}
        with ThreadPoolExecutor(max_workers=self.plan.max_parallel) as pool:
            while True:
                self._schedule(order, running, pool)
                if not running:
                    break
                done, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in done:
                    job = running.pop(future)
                    error = future.exception()
                    if error:
                        self._set(job.id, status="failed", error=f"{type(error).__name__}: {error}")
                    self.log(f"[{job.id}] {self.state['jobs'][job.id]['status']}")
        self.state["finished"] = dt.datetime.now().isoformat(timespec="seconds")
        self.save()
        report.write(self.run_dir, self.plan, self.state)
        return self.state

    def _schedule(self, order, running, pool) -> None:
        changed = True
        while changed:
            changed = False
            for job in order:
                status = {i: s["status"] for i, s in self.state["jobs"].items()}
                if status[job.id] != "pending" or job in running.values():
                    continue
                broken = [d for d in job.depends_on if status[d] in ("failed", "skipped")]
                if broken:
                    self._set(job.id, status="skipped", error=f"dependency failed: {broken}")
                    changed = True
                    continue
                if any(status[d] != "succeeded" for d in job.depends_on):
                    continue
                if len(running) >= self.plan.max_parallel:
                    continue
                if self._time_left() <= 0:
                    self._set(job.id, status="skipped", error="deadline reached")
                    changed = True
                    continue
                # Reserve the full budget of running jobs so parallel work cannot overshoot.
                reserved = sum(j.budget_usd + self.state["jobs"][j.id].get("prior_usd", 0)
                               for j in running.values())
                unrunning = self.spent() - sum(
                    self.state["jobs"][j.id].get("cost_usd", 0) for j in running.values())
                if unrunning + reserved + job.budget_usd > self.plan.max_total_usd + 1e-9:
                    if not running:
                        self._set(job.id, status="skipped", error="total budget exhausted")
                        changed = True
                    continue
                self._set(job.id, status="running")
                self.log(f"[{job.id}] started ({job.mode})")
                running[pool.submit(self._run_job, job)] = job

    # ----- one job ---------------------------------------------------------
    def _run_job(self, job: Job) -> None:
        job_dir = self.run_dir / "jobs" / job.id
        started = time.time()
        before = self.state["jobs"][job.id].get("cost_usd", 0.0)
        spent = [0.0]
        attempt = 0
        while True:
            attempt += 1
            self._set(job.id, attempts=attempt)
            upstream = (self.run_dir / "jobs" / job.source["from"] / "workspace"
                        if "from" in job.source else None)
            workspace.prepare(job_dir, job.source, upstream)
            inputs = {d: self.run_dir / "jobs" / d / "workspace" for d in job.depends_on}
            ends = time.time() + min(job.timeout_minutes * 60, max(self._time_left(), 0))

            def charge(amount: float) -> None:
                spent[0] += amount
                self._set(job.id, cost_usd=round(before + spent[0], 4))

            outcome = self._attempt(job, job_dir / f"attempt-{attempt}", job_dir / "workspace",
                                    inputs, ends, lambda: job.budget_usd - spent[0], charge,
                                    attempt)
            if outcome.ok and job.verify:
                outcome = self._verify(job, job_dir, inputs, ends, outcome)
            if outcome.ok:
                break
            pause = self.plan.retry_wait_minutes * 60 if outcome.retryable else 0
            if (attempt > job.retries or outcome.error == "timeout"
                    or job.budget_usd - spent[0] < 0.01 or self._time_left() <= pause):
                break
            self.log(f"[{job.id}] attempt {attempt} failed, retrying: {outcome.error[:120]}")
            self.sleep(pause)
        changed = workspace.collect(job_dir)
        (job_dir / "summary.md").write_text(outcome.text or outcome.error, encoding="utf-8")
        self._set(job.id, status="succeeded" if outcome.ok else "failed",
                  error="" if outcome.ok else outcome.error, changed_files=changed,
                  minutes=round((time.time() - started) / 60, 1))

    def _call_claude(self, job, step_dir, work, inputs, ends, prompt, tools, skills, budget,
                     agents=None, schema=None, model="", advisor="") -> agent.Outcome:
        remaining = ends - time.time()
        if remaining <= 0:
            return agent.Outcome(False, "", 0.0, error="timeout")
        if budget < 0.01:
            return agent.Outcome(False, "", 0.0, error="job budget exhausted")
        config_dir = step_dir / "config"
        agent.prepare_config(config_dir, self.root, skills, agents or {},
                             agent.system_prompt(skills))
        key = step_dir.relative_to(self.run_dir / "jobs" / job.id).as_posix()
        self._step(job.id, key, name=step_dir.name.removeprefix("step-"), status="running",
                   started=time.time(), model=model, advisor=advisor if advisor != model else "")
        call = Call(argv=agent.command(self.claude_bin, job, tools, budget, agents, schema,
                                       model, advisor),
                    advisor=bool(advisor and advisor != model),
                    workspace=work, stdin=prompt, timeout=remaining, config_dir=config_dir,
                    inputs=inputs, log=step_dir / "transcript.jsonl")
        try:
            result = self.runner.run(self.plan.sandboxes[job.sandbox], call)
        except Exception:
            self._step(job.id, key, status="failed", ended=time.time())
            raise
        outcome = agent.parse(result.code, result.stdout, result.stderr, result.timed_out)
        if result.timed_out and not outcome.cost_usd:
            outcome.cost_usd = budget  # unknown spend: assume the worst
        self._step(job.id, key, status="succeeded" if outcome.ok else "failed",
                   ended=time.time(), cost_usd=round(outcome.cost_usd, 4))
        return outcome

    def _route(self, job, attempt_dir, work, inputs, ends, budget_left, charge, attempt) -> str:
        """Pick the model for a single/team job with 'model: auto'."""
        rated = self._call_claude(
            job, attempt_dir / "router", work, inputs, ends, routing.router_prompt(job),
            planner.PLANNER_TOOLS, [], min(budget_left(), 0.25), schema=routing.SCHEMA,
            model=self.plan.model_policy["router"])
        charge(rated.cost_usd)
        tier, reason = routing.choose(rated.structured if rated.ok else None, attempt)
        model = self.plan.model_policy[tier]
        self._set(job.id, routing={"tier": tier, "model": model, "reason": reason})
        self.log(f"[{job.id}] router: {tier} -> {model}")
        return model

    def _attempt(self, job, attempt_dir, work, inputs, ends, budget_left, charge, attempt):
        auto_model = job.model == "auto"
        if job.mode != "auto":
            model = (self._route(job, attempt_dir, work, inputs, ends, budget_left, charge, attempt)
                     if auto_model else job.model)
            outcome = self._call_claude(
                job, attempt_dir / "main", work, inputs, ends, job.prompt, job.tools,
                job.skills, budget_left(), agents=job.agents or None, model=model,
                advisor=job.advisor)
            charge(outcome.cost_usd)
            return outcome

        planned = self._call_claude(
            job, attempt_dir / "planner", work, inputs, ends,
            planner.planner_prompt(self.root, job), planner.PLANNER_TOOLS, [],
            budget_left(), schema=planner.SCHEMA,
            model=self.plan.model_policy["standard"] if auto_model else job.model)
        charge(planned.cost_usd)
        if not planned.ok:
            return planned
        try:
            steps = planner.validate(job, planned.structured)
        except planner.PlanRejected as exc:
            return agent.Outcome(False, "", 0.0, error=f"plan rejected: {exc}")
        (attempt_dir / "plan.json").write_text(json.dumps(planned.structured, indent=2))

        for step in steps:  # show who is still waiting
            self._step(job.id, f"{attempt_dir.name}/step-{step['id']}", name=step["id"],
                       role=str(step["role"])[:120], status="pending")
        summaries: dict = {}
        for step in steps:
            handoff = "".join(f"\n\nResult of earlier step '{d}':\n{summaries[d][:4000]}"
                              for d in step.get("depends_on") or [])
            prompt = (f"Your role: {step['role']}\n\n{step['prompt']}\n\n"
                      f"This is one part of this overall task:\n{job.prompt}{handoff}")
            self.log(f"[{job.id}] agent '{step['id']}' ({step['role']})")
            model = job.model
            if auto_model:
                tier = routing.escalate(step.get("tier", "standard"), attempt)
                model = self.plan.model_policy[tier]
            outcome = self._call_claude(
                job, attempt_dir / f"step-{step['id']}", work, inputs, ends, prompt,
                step.get("tools") or job.tools, step.get("skills") or job.skills, budget_left(),
                model=model, advisor=job.advisor)
            charge(outcome.cost_usd)
            if not outcome.ok:
                outcome.error = f"step {step['id']}: {outcome.error}"
                return outcome
            summaries[step["id"]] = outcome.text
        text = "\n\n".join(f"## {i}\n{t}" for i, t in summaries.items())
        return agent.Outcome(True, text, 0.0)

    def _verify(self, job, job_dir, inputs, ends, outcome):
        """Run the check command in the sandbox with no network and no credentials."""
        call = Call(argv=["bash", "-c", job.verify], workspace=job_dir / "workspace",
                    timeout=max(ends - time.time(), 60), inputs=inputs, credentials=False,
                    network=False, log=job_dir / "verify.log")
        self._step(job.id, "verify", name="verify", role="check command", status="running",
                   started=time.time())
        result = self.runner.run(self.plan.sandboxes[job.sandbox], call)
        passed = result.code == 0 and not result.timed_out
        self._step(job.id, "verify", status="succeeded" if passed else "failed", ended=time.time())
        if passed:
            return outcome
        tail = (result.stdout + result.stderr)[-500:]
        return agent.Outcome(False, outcome.text, 0.0,
                             error=f"verify failed (exit {result.code}): {tail}")
