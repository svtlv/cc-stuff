---
worth: yes
added: 2026-12-13
where: autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/progress.py:102
finding_key: autopilot-false-stall-in-a-long-command
priority: P3
---
# Do not report a stall while the agent waits for a long command

## Evidence

Seen four times on 2026-12-09 in flow `flow-20261209-093049-5a40` (driver 2.1.0): Story 1 at 11:13 and 12:27, Story 7 at 11:16, Story 6 at 14:30. Each time the update line was `No output for 20 min` or more, and each time the agent waited for a full test suite. The process tree `ralphex > agrouter > claude > bash > run_tests` was alive.

The idle time is the smaller of two ages: the last output of the runner, and `agent_activity_age`, the last write of the agent transcript. The agent writes nothing to its transcript while one command runs. So each command longer than `STALL_S` (20 min) looks like a stall. The code in 2.2.0 is the same.

## Acceptance criteria

- [ ] A command of the agent that still runs counts as activity, or the line says that a command runs and for how long
- [ ] An agent with no running command and no output still gives the `stalled` event
- [ ] It works on Linux, macOS and Windows, or it keeps the present rule where the process tree cannot be read
- [ ] Tests cover both cases with a fake process tree

## Related work

- [End an agent process that hangs after its session ended](20261213-autopilot-agent-hangs-after-its-session.md): the true stall that this false line hides.
