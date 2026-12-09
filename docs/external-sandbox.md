# Bringing your own sandbox

```yaml
# sandboxes/mybox.yaml
provider: external
command: [./adapters/mybox.sh]
```

nightshift calls `<command> <spec.json>`, writes the prompt to its stdin and reads the agent's
`stream-json` output from its stdout. The exit code is passed through. On timeout it also calls
`<command> --stop <name>`.

`spec.json` holds `name`, `argv`, `workspace`, `config_dir`, `inputs`, `network`, `allow_hosts`,
`allow_ports`, `memory`, `cpus`, `pids`, `env`, `pass_env`, `advisor`.

The adapter **is** the security boundary; nightshift enforces none of the isolation for you. It must:

- run `argv` with `workspace` at `/workspace`, `config_dir` at `/agent-config` (set `CLAUDE_CONFIG_DIR`),
  and each input read-only at `/inputs/<id>`
- honour `network` (`none` means no network at all) and the allowlist
- pass only the variables named in `pass_env`
