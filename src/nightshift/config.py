"""Load and strictly validate job files and sandbox profiles."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
MODES = ("single", "team", "auto")
TIERS = ("simple", "standard", "hard")
# Used by 'model: auto'. Aliases follow whatever your Claude Code version resolves them to.
DEFAULT_MODEL_POLICY = {"router": "haiku", "simple": "haiku", "standard": "sonnet", "hard": "opus"}
# provider -> default image. 'external' hands the call to your own adapter command.
PROVIDERS = {"rootless-sandbox": "nightshift-rootless:latest",
             "builtin": "nightshift-sandbox:latest", "external": ""}
DEFAULT_TOOLS = ["Read", "Write", "Edit", "Bash", "Glob", "Grep", "Skill"]


class ConfigError(ValueError):
    pass


@dataclass
class Sandbox:
    name: str
    provider: str = "rootless-sandbox"
    engine: str = "auto"  # auto (podman, else docker) | podman | docker
    command: list = field(default_factory=list)  # provider 'external' only
    image: str = ""
    network: str = "restricted"  # restricted | open
    allow_hosts: list = field(default_factory=lambda: ["api.anthropic.com"])
    allow_ports: list = field(default_factory=lambda: [443])
    allow_private: bool = False
    memory: str = "4g"
    cpus: float = 2.0
    pids: int = 512
    allow_tools: list = field(default_factory=lambda: list(DEFAULT_TOOLS) + ["Agent"])
    env: dict = field(default_factory=dict)
    pass_env: list = field(
        default_factory=lambda: ["ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"])


@dataclass
class Agent:
    description: str
    prompt: str
    tools: list = field(default_factory=list)
    skills: list = field(default_factory=list)
    model: str = ""


@dataclass
class Job:
    id: str
    prompt: str
    mode: str
    sandbox: str
    model: str
    skills: list
    tools: list
    agents: dict
    depends_on: list
    priority: int
    timeout_minutes: float
    budget_usd: float
    max_turns: int
    max_agents: int
    retries: int
    verify: str
    source: dict
    advisor: str = ""


@dataclass
class Plan:
    name: str
    jobs: list
    sandboxes: dict
    max_parallel: int
    max_total_usd: float
    deadline: str
    retry_wait_minutes: float
    model_policy: dict = field(default_factory=lambda: dict(DEFAULT_MODEL_POLICY))

    def to_dict(self) -> dict:
        return asdict(self)


JOB_DEFAULT_KEYS = {
    "mode", "sandbox", "model", "advisor", "skills", "skill_set", "tools", "timeout_minutes",
    "budget_usd", "max_turns", "max_agents", "retries"}
JOB_KEYS = JOB_DEFAULT_KEYS | {
    "id", "prompt", "prompt_file", "agents", "depends_on", "priority", "verify", "source"}
TOP_KEYS = {"version", "name", "run", "defaults", "skill_sets", "jobs", "model_policy"}
RUN_KEYS = {"max_parallel", "max_total_usd", "deadline", "retry_wait_minutes"}


def _mapping(value, where: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{where}: expected a mapping")
    return value


def _check_keys(data: dict, allowed: set, where: str) -> None:
    unknown = sorted(str(k) for k in set(data) - allowed)
    if unknown:
        raise ConfigError(f"{where}: unknown key(s): {', '.join(unknown)}")


def _strings(value, where: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{where}: expected a list of strings")
    return list(dict.fromkeys(value))


def _name(value, where: str) -> str:
    if not isinstance(value, str) or not NAME_RE.match(value):
        raise ConfigError(f"{where}: {value!r} must match {NAME_RE.pattern}")
    return value


def _number(value, where: str, minimum: float, kind=float):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < minimum:
        raise ConfigError(f"{where}: expected a number >= {minimum}")
    return kind(value)


def read_yaml(path: Path) -> dict:
    try:
        return _mapping(yaml.safe_load(path.read_text(encoding="utf-8")), str(path))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc


def load_sandbox(root: Path, name: str) -> Sandbox:
    path = root / "sandboxes" / f"{_name(name, 'sandbox')}.yaml"
    if not path.is_file():
        raise ConfigError(f"sandbox profile not found: {path}")
    data = read_yaml(path)
    _check_keys(data, set(Sandbox.__dataclass_fields__) - {"name"}, str(path))
    box = Sandbox(name=name, **data)
    if box.provider not in PROVIDERS:
        raise ConfigError(f"{path}: provider must be one of {sorted(PROVIDERS)}")
    if box.engine not in ("auto", "podman", "docker"):
        raise ConfigError(f"{path}: engine must be auto, podman or docker")
    _strings(box.command, f"{path}: command")
    if (box.provider == "external") != bool(box.command):
        raise ConfigError(f"{path}: 'command' is required for, and only for, provider 'external'")
    if box.command and "/" in box.command[0]:
        # Relative adapter paths are relative to the project, not the job workspace.
        box.command = [str((root / box.command[0]).resolve()), *box.command[1:]]
    box.image = box.image or PROVIDERS[box.provider]
    if box.network not in ("restricted", "open"):
        raise ConfigError(f"{path}: network must be 'restricted' or 'open'")
    for key in ("allow_hosts", "allow_tools", "pass_env"):
        _strings(getattr(box, key), f"{path}: {key}")
    box.env = {str(k): str(v) for k, v in _mapping(box.env, f"{path}: env").items()}
    return box


def check_skill(root: Path, name: str, where: str) -> None:
    _name(name, where)
    if not (root / "skills" / name / "SKILL.md").is_file():
        raise ConfigError(f"{where}: unknown skill {name!r} (no skills/{name}/SKILL.md)")


def find_cycle(deps: dict) -> list:
    """Return one dependency cycle as a list of ids, or [] if the graph is acyclic."""
    done: set = set()

    def visit(node, stack):
        if node in stack:
            return stack[stack.index(node):] + [node]
        if node in done:
            return []
        for nxt in deps.get(node, []):
            found = visit(nxt, stack + [node])
            if found:
                return found
        done.add(node)
        return []

    for key in deps:
        found = visit(key, [])
        if found:
            return found
    return []


def _build_agent(root: Path, raw, where: str) -> Agent:
    raw = _mapping(raw, where)
    _check_keys(raw, set(Agent.__dataclass_fields__), where)
    if not raw.get("description") or not raw.get("prompt"):
        raise ConfigError(f"{where}: 'description' and 'prompt' are required")
    agent = Agent(
        description=str(raw["description"]), prompt=str(raw["prompt"]),
        tools=_strings(raw.get("tools"), f"{where}.tools"),
        skills=_strings(raw.get("skills"), f"{where}.skills"),
        model=str(raw.get("model") or ""))
    for skill in agent.skills:
        check_skill(root, skill, where)
    return agent


def _build_job(root: Path, base: Path, raw: dict, defaults: dict, skill_sets: dict,
               sandboxes: dict, index: int) -> Job:
    where = f"jobs[{index}]"
    raw = _mapping(raw, where)
    _check_keys(raw, JOB_KEYS, where)
    job_id = _name(raw.get("id"), f"{where}.id")
    where = f"job {job_id}"
    merged = {**defaults, **raw}

    if ("prompt" in raw) == ("prompt_file" in raw):
        raise ConfigError(f"{where}: set exactly one of 'prompt' or 'prompt_file'")
    if "prompt_file" in raw:
        try:
            prompt = (base / str(raw["prompt_file"])).read_text(encoding="utf-8")
        except OSError as exc:
            raise ConfigError(f"{where}: {exc}") from exc
    else:
        prompt = str(raw["prompt"] or "")
    if not prompt.strip():
        raise ConfigError(f"{where}: prompt is empty")

    mode = merged.get("mode", "single")
    if mode not in MODES:
        raise ConfigError(f"{where}: mode must be one of {MODES}")

    # Skills add up: default set, then the job's set, then the job's own list.
    skills: list = []
    for layer in (defaults, raw):
        set_name = layer.get("skill_set")
        if set_name:
            if set_name not in skill_sets:
                raise ConfigError(f"{where}: unknown skill_set {set_name!r}")
            skills += _strings(skill_sets[set_name], f"skill_sets.{set_name}")
        skills += _strings(layer.get("skills"), f"{where}.skills")

    agents = {}
    for name, spec in _mapping(raw.get("agents"), f"{where}.agents").items():
        agents[_name(name, f"{where}.agents")] = _build_agent(root, spec, f"{where}.agents.{name}")
    if mode == "team" and not agents:
        raise ConfigError(f"{where}: mode 'team' needs an 'agents' mapping")
    if agents and mode != "team":
        raise ConfigError(f"{where}: 'agents' is only used with mode 'team'")
    for agent in agents.values():
        skills += agent.skills
    skills = list(dict.fromkeys(skills))
    for skill in skills:
        check_skill(root, skill, where)

    box_name = merged.get("sandbox", "default")
    if box_name not in sandboxes:
        sandboxes[box_name] = load_sandbox(root, box_name)
    allowed = sandboxes[box_name].allow_tools

    tools = _strings(merged.get("tools"), f"{where}.tools") or [
        t for t in DEFAULT_TOOLS if t in allowed]
    if mode == "team" and "Agent" not in tools:
        tools.append("Agent")
    if mode != "team" and "Agent" in tools:
        tools.remove("Agent")
    requested = tools + [t for a in agents.values() for t in a.tools]
    denied = sorted({t for t in requested if t not in allowed})
    if denied:
        raise ConfigError(
            f"{where}: tool(s) {denied} not permitted by sandbox {box_name!r}")

    source = _mapping(raw.get("source"), f"{where}.source")
    _check_keys(source, {"path", "git", "ref", "exclude", "from"}, f"{where}.source")
    if sum(key in source for key in ("path", "git", "from")) > 1:
        raise ConfigError(f"{where}: source takes only one of 'path', 'git' or 'from'")
    if "from" in source and source["from"] not in (raw.get("depends_on") or []):
        raise ConfigError(f"{where}: source.from must also be listed in depends_on")
    source = dict(source)
    if "path" in source:
        resolved = (base / str(source["path"])).expanduser().resolve()
        if not resolved.is_dir():
            raise ConfigError(f"{where}: source.path is not a directory: {resolved}")
        source["path"] = str(resolved)
    for key in ("git", "ref"):
        if str(source.get(key, "")).startswith("-"):
            raise ConfigError(f"{where}: source.{key} must not start with '-'")

    return Job(
        id=job_id, prompt=prompt, mode=mode, sandbox=box_name,
        model=str(merged.get("model") or ""), skills=skills, tools=tools, agents=agents,
        depends_on=_strings(raw.get("depends_on"), f"{where}.depends_on"),
        priority=int(raw.get("priority", 0)),
        timeout_minutes=_number(merged.get("timeout_minutes", 45), f"{where}.timeout_minutes", 0.01),
        budget_usd=_number(merged.get("budget_usd", 5), f"{where}.budget_usd", 0.01),
        max_turns=_number(merged.get("max_turns", 60), f"{where}.max_turns", 1, int),
        max_agents=_number(merged.get("max_agents", 4), f"{where}.max_agents", 1, int),
        retries=_number(merged.get("retries", 1), f"{where}.retries", 0, int),
        verify=str(raw.get("verify") or ""), source=source,
        advisor=str(merged.get("advisor") or ""))


def load_plan(path: Path, root: Path) -> Plan:
    path = Path(path).resolve()
    data = read_yaml(path)
    _check_keys(data, TOP_KEYS, str(path))
    if data.get("version") != 1:
        raise ConfigError(f"{path}: 'version: 1' is required")
    run = _mapping(data.get("run"), "run")
    _check_keys(run, RUN_KEYS, "run")
    defaults = _mapping(data.get("defaults"), "defaults")
    _check_keys(defaults, JOB_DEFAULT_KEYS, "defaults")
    skill_sets = _mapping(data.get("skill_sets"), "skill_sets")
    raw_jobs = data.get("jobs")
    if not isinstance(raw_jobs, list) or not raw_jobs:
        raise ConfigError("jobs: expected a non-empty list")

    policy = _mapping(data.get("model_policy"), "model_policy")
    _check_keys(policy, set(DEFAULT_MODEL_POLICY), "model_policy")
    policy = {**DEFAULT_MODEL_POLICY, **policy}
    if not all(isinstance(v, str) and v and v != "auto" and not v.startswith("-")
               for v in policy.values()):
        raise ConfigError("model_policy: every value must be a model name")

    sandboxes: dict = {}
    jobs = [_build_job(root, path.parent, raw, defaults, skill_sets, sandboxes, i)
            for i, raw in enumerate(raw_jobs)]
    ids = [j.id for j in jobs]
    if len(set(ids)) != len(ids):
        raise ConfigError("jobs: ids must be unique")
    for job in jobs:
        for dep in job.depends_on:
            if dep not in ids:
                raise ConfigError(f"job {job.id}: depends_on unknown job {dep!r}")
    cycle = find_cycle({j.id: j.depends_on for j in jobs})
    if cycle:
        raise ConfigError(f"dependency cycle: {' -> '.join(cycle)}")

    deadline = str(run.get("deadline") or "")
    if deadline and not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", deadline):
        raise ConfigError("run.deadline must be a quoted \"HH:MM\"")
    total = _number(run.get("max_total_usd", 25), "run.max_total_usd", 0.01)
    for job in jobs:
        if job.budget_usd > total:
            raise ConfigError(f"job {job.id}: budget_usd exceeds run.max_total_usd")
    return Plan(
        name=str(data.get("name") or path.stem), jobs=jobs, sandboxes=sandboxes,
        max_parallel=_number(run.get("max_parallel", 2), "run.max_parallel", 1, int),
        max_total_usd=total, deadline=deadline, model_policy=policy,
        retry_wait_minutes=_number(run.get("retry_wait_minutes", 15), "run.retry_wait_minutes", 0))
