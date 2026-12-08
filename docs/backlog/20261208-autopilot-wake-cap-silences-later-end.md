---
worth: later
added: 2026-12-08
where: autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/attention.py:88
finding_key: autopilot-wake-cap-silences-later-end
priority: P3
---
# Send a line for a run end after the last wake line

## Evidence

From the wake time until a chat takes the wake record, only the watchdog sends the wake line. The supervisor sends a line only for a waiting question (`left_to_wake_up`). The watchdog stops after its 4th line, 90 minutes after the wake time. If no chat took the record then, a run that ends or fails later sends no line.

Found on 2026-12-08 in Task 4 of the Story 9 plan, which sets both rules. The value is open: a real flow must show that a user misses a run end after 4 wake lines.

## Acceptance criteria

- [ ] After the last wake line, a run that ends or fails sends one line to the chat.
- [ ] A test with a fake clock shows that line, and no extra line before the last wake line.

## Related work

- [Wake the chat at the reset and continue the flow (Story 9 of the epic)](../designs/20261206-autopilot-limit-recovery.md)
