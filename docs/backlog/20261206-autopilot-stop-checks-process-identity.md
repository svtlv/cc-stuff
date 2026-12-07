---
worth: yes
added: 2026-12-06
where: autopilot/skills/autopilot/scripts/autopilot_driver/control.py:42
finding_key: autopilot-stop-checks-process-identity
priority: P2
---
# Check the process identity before `AP stop` sends a signal

## Evidence

`control.stop_session` stops the recorded `pid` and `child_pid` of a session when `common.pid_alive` is true. It does not check that the pid still belongs to the supervisor or the runner. The stop goes to the whole process group (`common.kill_tree`).

A lost session keeps both pids in `state.json`. After a reboot, or after many new processes, another process can have one of these pids. `AP stop` of that old session then stops the other process. Found on 2026-12-06 by reading the code; not reproduced.

`AP resume` has the check already: `control.stop_orphan_runner` compares the start token and the command line.

## Acceptance criteria

- [ ] `AP stop` sends no signal to a pid whose start token or command is not the recorded one.
- [ ] It compares `pid_token` (supervisor) and `child_token` (runner), which `state.json` records.
- [ ] A test with a reused pid proves that the other process stays alive.

## Related work

- None recorded.
