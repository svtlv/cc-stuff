---
worth: yes
added: 2026-12-06
finding_key: runner-env-carries-state-root
priority: P1
---
# A runner agent can delete the whole autopilot state root

## Evidence

On 2026-12-06 at 10:58:00 the runner agent of Story 1 (epic `docs/designs/20261206-autopilot-limit-recovery.md`, run session `20261206-100626-run-a385`) deleted the whole autopilot state root `/Users/svtlv/.local/state/autopilot`.

The agent first ran a smoke test in one Bash call:

```
export AUTOPILOT_STATE_DIR=$(mktemp -d) AUTOPILOT_LAUNCH_METHOD=popen ... && ap probe host-lifetime ...
```

Then, in a new Bash call (a new shell, so the export was gone), it cleaned up:

```
rm -rf "$AUTOPILOT_STATE_DIR" 2>/dev/null; python3 - <<'EOF' ...
```

The runner inherits `AUTOPILOT_STATE_DIR=/Users/svtlv/.local/state/autopilot` from the worker that started it (the brief puts the env line in front of every `AP` command). So the `rm -rf` removed every flow (`flow.json`, questions, design state, leases) and every session folder of all projects. Evidence: the agent transcript in `~/.claude/projects/-Users-svtlv-Projects-workspaces-cc-stuff-Autopilot-limit-recovery-and-backlog-fixes-1/d5d85555-....jsonl` (tool call at `2026-12-06T08:58:00.164Z`).

Effects seen right after:

- Every supervisor process exited. The `ralphex` processes of Stories 1, 2 and 3 exited a minute later; their `agrouter` and `claude -p` children stayed as orphans.
- `AP flow status --flow flow-20261206-085231-4afd` returns `unknown flow ...: it has no flow.json`.
- The other flow `flow-20261203-143539-9fab` (ralphex repository) lost its state too.
- No copy exists (no local snapshot).

The runner agent has a real reason to touch the state root when the repository is autopilot itself, but any agent can run such a cleanup. The state root has no guard against a delete from a child process.

## Acceptance criteria

- [ ] The runner and its agent do not get the real AUTOPILOT_STATE_DIR in their environment, or they get a value that a cleanup cannot use to remove other sessions
- [ ] The supervisor survives a removed session folder or state root and reports it, instead of exiting
- [ ] A flow can be rebuilt from its Git branches and the epic after a lost state root (or a documented manual recovery exists)
- [ ] A test covers a runner environment without the real state root

## Related work

- None recorded.
