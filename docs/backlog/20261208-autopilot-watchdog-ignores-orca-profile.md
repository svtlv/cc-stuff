---
worth: later
added: 2026-12-08
where: autopilot/skills/autopilot/scripts/autopilot_driver/watchdog.py:269
finding_key: autopilot-watchdog-ignores-orca-profile
priority: P3
---
# Let the watchdog compare the selected Orca profile

## Evidence

The "Detection" rule of Story 6 in the limit-recovery epic has two parts for the watchdog. It compares the account that the flow recorded last, and with Orca also the selected profile. The second part does not exist. `account_point` in `watchdog.py` moves sessions only after a chat recorded its account switch. No driver code reads the selected profile from Orca.

So a user can select another profile and start no chat. The watchdog then waits for the reset of the old account. The next watch call or hook of a chat records the switch and moves the runs.

Found on 2026-12-08 while the Story 9 plan was made. The value is open: a real flow must lose time between a profile switch and the next chat call.

## Acceptance criteria

- [ ] With Orca present, the watchdog reads the selected profile and moves the sessions of a flow that is on another account.
- [ ] With no Orca, or when the read fails, the watchdog works as today.
- [ ] The read records only the profile id. It reads no token, name or email.
- [ ] Tests use a fake `orca` command.

## Related work

- [Follow an account switch at any stage (Story 6 of the epic)](../designs/completed/20261206-autopilot-limit-recovery.md)
