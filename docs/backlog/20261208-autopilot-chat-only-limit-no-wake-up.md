---
worth: later
added: 2026-12-08
where: autopilot/skills/autopilot/scripts/autopilot_driver/wakeplan.py:313
finding_key: autopilot-chat-only-limit-no-wake-up
priority: P3
---
# Wake a chat that hits a limit while no runner is limited

## Evidence

A wake-up comes from a limit episode of a runner session (`open_episodes` in `wakeplan.py`). The chat or a story worker can hit its limit while no runner has such an episode. Examples are the design stage, or a runner on another account. `flow next` then prints no `LIMIT` line, and the watchdog arms no wake-up. The flow continues only when the user sends a message, or when a line of the idle wake-up (`idlewake.py`, Story 18) comes after the reset. The idle wake-up does not know the reset time. It sends at most 4 lines, in about 100 minutes, and none while a session of the flow runs.

The chat cannot arm the wake-up after the limit, because it has no quota. Found on 2026-12-08 while the Story 9 plan was made. The value is open: a real flow must stop this way, and a source for the reset time of the chat must be known.

## Acceptance criteria

- [ ] A flow whose chat is limited, with no limited runner, gets a wake-up for the reset of the chat account.
- [ ] The source of the reset time reads no token and makes no paid call.
- [ ] With no known reset time, autopilot arms nothing and works as today.
- [ ] A test covers a limited chat with no runner limit episode.

## Related work

- [Wake the chat at the reset and continue the flow (Story 9 of the epic)](../designs/completed/20261206-autopilot-limit-recovery.md)
