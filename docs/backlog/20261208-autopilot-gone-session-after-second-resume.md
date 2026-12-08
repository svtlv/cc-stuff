---
worth: later
added: 2026-12-08
where: autopilot/skills/autopilot/scripts/autopilot_driver/sessioncarry.py
finding_key: autopilot-gone-session-after-second-resume
priority: P3
---
# Log a missing session after a second resume on the new account

## Evidence

`sessioncarry.log_not_found` compares the account of a session with the account of the session that it resumes only. The Story 7 plan set this rule.

A run switches from account A to account B. The new session stops before the review phase. A second `resume` stays on B. Then the runner can say that the review session no longer exists. The report gets no `exact resume lost` line, because the last resume changed no folder.

## Acceptance criteria

- [ ] The line is logged when a folder change earlier in the resume chain is the possible cause.
- [ ] A session that the CLI removed for another reason on the same account stays without the line.

## Related work

- Story 7 plan, the design decision "CLI does not find the session".
