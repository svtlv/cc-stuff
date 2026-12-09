---
worth: later
added: 2026-12-08
where: autopilot/skills/autopilot/scripts/autopilot_driver/sessions.py:508
finding_key: autopilot-standalone-run-no-orca-chat
priority: P3
---
# Give a run with no flow the Orca chat target

## Evidence

Only `flow start` and `flow next` record an Orca chat (`agent` in `flow.json`). A session with no `flow.json` (a standalone `AP plan` or `AP run`) keeps only a terminal tab in `session.json`. In an Orca chat, which has no tab, its wake line becomes a desktop notification.

Found on 2026-12-08 in Task 2 of the Story 9 plan, which records the target for flows only.

## Acceptance criteria

- [ ] A session with no flow records the Orca chat at its start, at `next` and `wait`, and at `resume`.
- [ ] A test with a fake `orca` command shows that its wake line reaches the chat.

## Related work

- [Wake the chat at the reset and continue the flow (Story 9 of the epic)](../designs/completed/20261206-autopilot-limit-recovery.md)
