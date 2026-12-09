---
worth: later
added: 2026-12-09
where: autopilot/skills/autopilot/scripts/autopilot_driver/idlewake.py:89
finding_key: autopilot-question-never-shown-no-wake-up
priority: P3
---
# Wake the chat for a question that it never showed

## Evidence

A worker adds a question to the queue. The chat ends before it runs `question shown`, for example on a network error. The user never sees the question, and its timer does not start. `question add` sends no notification. The idle wake-up sends no line, because an open question counts as one that waits for the user (`busy` in `idlewake.py`). With no live session, no supervisor sends a line. So the flow stops until the user writes in the chat.

Found on 2026-12-09 in Task 6 of the Story 18 plan, which sets the rule "no open question". The value is open: a real flow must stop this way.

## Acceptance criteria

- [ ] A flow with an open question that no chat showed gets the idle lines.
- [ ] A question that the chat showed still holds the idle lines back.
- [ ] A test covers both cases.

## Related work

- [Close the review test gaps and duplicates (Story 18 of the epic)](../designs/completed/20261206-autopilot-limit-recovery.md)
