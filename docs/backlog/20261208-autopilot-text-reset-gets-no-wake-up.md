---
worth: later
added: 2026-12-08
where: autopilot/skills/autopilot/scripts/autopilot_driver/limits.py:8
finding_key: autopilot-text-reset-gets-no-wake-up
priority: P3
---
# Arm a wake-up for a limit that gives its reset only as text

## Evidence

`parse_reset` gives a time only for ISO text. A limit line such as `resets 3pm` gives the text and no time. `flow next` then prints no `flow wake` command. The watchdog arms a wake-up only when the disk record of the CLI has the reset time.

Found on 2026-12-08 in Task 5 of the Story 9 plan, which asks for a wake-up on a limit with a known reset. The value is open: a real flow must show a limit with a text reset and no disk record.

## Acceptance criteria

- [ ] A limit with a text reset and no disk record gives a wake-up, or a line that asks the chat to arm one.
- [ ] A test covers a limit episode with `resets` and no `resets_at`.

## Related work

- [Wake the chat at the reset and continue the flow (Story 9 of the epic)](../designs/completed/20261206-autopilot-limit-recovery.md)
