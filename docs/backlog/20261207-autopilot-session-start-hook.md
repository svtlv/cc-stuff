---
worth: later
added: 2026-12-07
where: autopilot/hooks/hooks.json:4
finding_key: autopilot-session-start-hook
priority: P3
---
# Register the `session-start` hook, or remove it

## Evidence

The driver has the hook event `session-start` (`autopilot.py hook session-start`, `hooks/hook.sh`), and `driver.md` says that it records the account of the chat. But `hooks/hooks.json` registers only `UserPromptSubmit` and `Stop`, so no host calls it. A new chat gets the `ACCOUNT CHANGED` line and the notes about unwatched runs with its first prompt.

The value is not decided: the first prompt comes before the first answer of the chat. The unknown is whether a host starts a turn with no prompt event, for example after a context compaction or a "continue" button.

## Acceptance criteria

- [ ] Either `hooks.json` registers the event for both hosts and a test covers it, or the event and its documents are gone.

## Related work

- [Follow an account switch at any stage (Story 6 of the epic)](../designs/completed/20261206-autopilot-limit-recovery.md): Task 7 of its plan found this.
