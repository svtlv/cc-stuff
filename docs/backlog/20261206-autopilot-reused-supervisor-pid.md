---
worth: yes
added: 2026-12-06
where: autopilot/skills/autopilot/scripts/autopilot_driver/common.py:397
finding_key: autopilot-reused-supervisor-pid
priority: P2
---
# See a lost session when another process has its supervisor pid

## Evidence

`common.session_active` checks only that the supervisor pid is alive. `sessions.session_lost` also compares `pid_token`, the recorded start token. After a reboot, another process can have the pid of a lost supervisor. Then the two functions disagree:

- `AP flow recover` gives the action `watch` for the lost session, not `resume`.
- `AP resume` refuses: `the session is still running`. With that check fixed alone, the launch still refuses: `session already active for this target` (`sessions.start_session` reads `alive` of `list_sessions`).

The user must run `AP stop` first, and that sends a signal to the other process (see the related item). Found on 2026-12-06 by a test with a live pid and another `pid_token`.

## Acceptance criteria

- [ ] `common.session_active` is false when the pid belongs to another process now. A session with no `pid_token` keeps the old check.
- [ ] The token lookup does not make the hooks and the polls slow: it runs only for a live pid of a session that has not ended.
- [ ] Tests: `AP resume` starts and `AP flow recover` gives `resume` for a session whose pid another process has.

## Related work

- [Check the process identity before `AP stop` sends a signal](20261206-autopilot-stop-checks-process-identity.md)
