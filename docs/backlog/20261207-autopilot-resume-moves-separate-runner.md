---
worth: yes
added: 2026-12-07
where: autopilot/skills/autopilot/scripts/autopilot_driver/control.py:157
finding_key: autopilot-resume-moves-separate-runner
priority: P2
---
# Keep a separate runner account on a manual `AP resume`

## Evidence

`limits.md` recommends a separate account for the chat and for the runner. But `AP resume` does not keep that account while the flow has no `account_switch` record. `chataccount.resume_account` gives nothing, so `resume_session` takes `account.current()`: the account of the command.

```
 runner on account C ─► stopped or lost ─► AP resume from a chat on account A ─► runner on account A
```
**Note:** the runner and the chat now share one account, which the advice wants to prevent.

After an account switch the result is the opposite: a part that does not follow the chat keeps its recorded account. So one command has two rules. Found on 2026-12-07 by reading the code, and checked with a test of `resume_account`.

## Acceptance criteria

- [ ] With no switch record, `AP resume` keeps the recorded account of a session that never ran on the account of the chat.
- [ ] A session on the account of the chat still resumes on the account of the chat.
- [ ] The user can still choose the account of the command, for a host that gives no chat id.
- [ ] `driver.md` and `limits.md` have the one rule.

## Related work

- [Follow an account switch at any stage (Story 6 of the epic)](../designs/completed/20261206-autopilot-limit-recovery.md): point (c) and Task 4 of its plan.
