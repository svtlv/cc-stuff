---
worth: yes
added: 2026-12-13
where: autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/progress.py:205
finding_key: autopilot-agent-hangs-after-its-session
priority: P2
---
# End an agent process that hangs after its session ended

## Evidence

Seen on 2026-12-12 in the run of Story 14 (flow `flow-20261209-093049-5a40`, driver 2.1.0). The code review session of `claude -p` was complete: its transcript ended at 00:29:55 with the Stop hooks. The process did not exit. ralphex waited for it, so the run stood still for about 20 min.

The chat found the hang by hand and sent SIGTERM to that one process. ralphex then saw exit code 143, and the supervisor restarted the runner. The tasks and the commits were kept. Why the process did not exit is not known.

In 2.2.0 nothing ends such a process:

- The supervisor writes one `stalled` event after `STALL_S` (20 min). The update line says `Checking the log.`, but nothing checks it.
- No `conduct*.py` module reads `stalled`. With no chat, the flow waits with no end.
- `idle_timeout` of ralphex can end it, but this repository does not set it. It also counts a long test command as no output, so it can end good work.

## Acceptance criteria

- [ ] The driver tells a finished session with a live process apart from an agent that still works, for example with the last entry of the transcript and the child processes
- [ ] After a short grace time the driver ends only that agent process, and the run continues with its tasks and commits kept
- [ ] The flow log has one line about it
- [ ] An agent that waits for a long command is not ended
- [ ] Tests use a fake agent that ends its transcript and does not exit

## Related work

- [A long command gives a false stall line](20261213-autopilot-false-stall-in-a-long-command.md): both need to know what the agent process does.
