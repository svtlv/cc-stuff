---
worth: later
added: 2026-12-08
where: autopilot/skills/autopilot/scripts/autopilot_driver/wakeplan.py:415
finding_key: wake-cancel-separate-runner-account
priority: P3
---
# Keep the wake-up of a limited runner on a separate account

## Evidence

The review of Story 9 found this. `cancel_reason` in `wakeplan.py` cancels a pending wake-up when the
account of the chat changes. The plan of Story 9 wants this: a chat on a new account waits for no old
reset. But the limit can belong to a runner with its own account (a separate runner account), which
does not move with the chat. Then the cancelled reset goes to `handled`, and the watchdog does not arm
it again. The run itself still continues at its reset; only the wake line for the chat is lost.

## Acceptance criteria

- [ ] An account change of the chat does not cancel a wake-up whose limited session keeps its own account.
- [ ] A wake-up of a session that moves with the chat is still cancelled.

## Related work

- None recorded.
