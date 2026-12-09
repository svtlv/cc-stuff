---
worth: yes
added: 2026-12-07
where: autopilot/skills/autopilot/scripts/autopilot_driver/sessions.py:421
finding_key: autopilot-resume-loses-owner
priority: P3
---
# Keep the owner chat when a process with no chat id resumes a session

## Evidence

A session with no flow takes its owner from the process that starts it (`owner or host_session_id()`). `resume` does not copy the owner of the old session (`owner` and `tab` are in `SESSION_KEYS`). So after a resume from a process with no chat id (a terminal, or the watchdog of Story 8), the new session has no owner:

- The hooks of the old owner chat do not know the session: no `Stop` block, and no record of the account. A change of that account is not found before the next `AP next`.
- The supervisor has no tab of the chat for its wake line.

Found on 2026-12-07 by reading the code; not reproduced. A session of a flow is not affected: it takes the owner of the flow.

## Acceptance criteria

- [ ] A resume from a process with no chat id keeps `owner` and `tab` of the old session.
- [ ] A resume from a chat still makes that chat the owner.

## Related work

- [Follow an account switch at any stage (Story 6 of the epic)](../designs/completed/20261206-autopilot-limit-recovery.md): point (b) and "Holder with no flow" of its plan.
