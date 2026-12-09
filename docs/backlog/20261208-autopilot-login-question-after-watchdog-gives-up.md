---
worth: later
added: 2026-12-08
where: autopilot/skills/autopilot/scripts/autopilot_driver/watchdog.py:413
finding_key: autopilot-login-question-after-watchdog-gives-up
priority: P3
---
# Cancel the login question when the watchdog gives up on a paused run

## Evidence

A login pause ends its question when the pause ends, and `stop` does so for a lost session. The watchdog marks a session `failed` after 3 restarts with no progress (`give_up`). It does not cancel the login question of that session, so the question stays open with no run that waits for it. An answer to it changes nothing.

Found on 2026-12-08 in Task 9 of the Story 9 plan. The case needs 3 lost supervisors during one pause. `watchdog` is below `loginwait` in the module layout, so it cannot call it directly.

## Acceptance criteria

- [ ] A run that the watchdog gives up leaves no open login question when no other session waits for it.
- [ ] A test with a fake session shows this.

## Related work

- [Expired login (Story 9 of the epic)](../designs/completed/20261206-autopilot-limit-recovery.md)
