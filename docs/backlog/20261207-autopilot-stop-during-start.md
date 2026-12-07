---
worth: yes
added: 2026-12-07
where: autopilot/skills/autopilot/scripts/autopilot_driver/control.py:60
finding_key: autopilot-stop-during-start
priority: P3
---
# Let `AP stop` stop a session whose supervisor has not registered yet

## Evidence

A new session has the status `starting` and no pid until its supervisor registers. `AP stop` of such a session prints `"status": "stopped"`, but it does nothing: `control.stop_here` finds no pid, puts no message in the inbox and changes no state. The supervisor then registers and starts the runner.

Checked on 2026-12-07 with `stop_session` on such a state file: the status stays `starting`, and the inbox stays empty. The time window is short: a job start takes at most 60 s (`REGISTER_WAIT_S`).

A session that an account switch started has the fix already: `stop_here(moved=True)` waits for the registration, else it leaves the stop in the inbox.

## Acceptance criteria

- [ ] `AP stop` of a `starting` session leaves no runner behind.
- [ ] It does not print `stopped` before that is true.
- [ ] `flow stop` gives the same result for a session that starts.

## Related work

- [Check the process identity before `AP stop` sends a signal](20261206-autopilot-stop-checks-process-identity.md): the same function.
