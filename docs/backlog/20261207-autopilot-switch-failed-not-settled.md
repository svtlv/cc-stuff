---
worth: later
added: 2026-12-07
where: autopilot/skills/autopilot/scripts/autopilot_driver/acctswitch.py:570
finding_key: autopilot-switch-failed-not-settled
priority: P3
---
# Settle an account switch after a resume of its half-started session

## Evidence

A move of an account switch can fail after its new session exists, for example when the new supervisor does not register in time. The outcome is `failed`, and the `resume` journal of the old session stays open. The user then has two ways to continue:

| Command | Result |
|---|---|
| `AP resume <old session>` (the block names it) | The journal finishes, and the outcome becomes `moved`. |
| `AP resume <new session>` | The work continues, but the old session stays `failed`: `acctswitch.resumed` waits for the open journal. |

In the second case the switch never gets `settled`. Each poll takes the lock of the switch, and each new chat gets the same `ACCOUNT CHANGED` block again. No work is lost. Checked on 2026-12-07 with the state files of this case.

The value is not decided: the case needs a failed start, and the user must resume the other session than the one that the block names.

## Acceptance criteria

- [ ] After a resume of the new session, the outcome of the old one is `moved`, and the switch is settled.
- [ ] An open `resume` journal with no live session still counts as open.

## Related work

- [Follow an account switch at any stage (Story 6 of the epic)](../designs/completed/20261206-autopilot-limit-recovery.md): Task 5 of its plan found this.
