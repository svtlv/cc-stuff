---
worth: later
added: 2026-12-08
where: autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/core.py
finding_key: autopilot-restart-config-change-not-reported
priority: P3
---
# Report a config change between two attempts of one supervisor

## Evidence

A code review of Story 15 found a restart that says nothing. The supervisor restarts the runner after a transient failure or a limit wait. The runner reads its configs again at each start. If the user changes `executor`, `claude_command` or `codex_command` between two attempts, the new attempt cannot resume the session.

- Only the Claude to Codex fallback calls `runner_of` and `resumematch.executor_change`.
- `session.json` keeps the old `executor` and `runner_command`, so a later `AP resume` compares with old values.

## Acceptance criteria

- [ ] Each attempt after the first one compares the executor and the command with `session.json`.
- [ ] When they differ, the supervisor logs `session not resumable: executor changed` and updates `session.json`.
- [ ] A test changes the config between two attempts.

## Related work

- Story 15 plan, Task 3.
