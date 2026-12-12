---
worth: yes
added: 2026-12-10
where: autopilot/skills/autopilot/scripts/autopilot_driver/conductfail.py:151
finding_key: autopilot-conductor-resume-limit-at-reset
priority: P2
---
# Resume a run of the conductor at the reset of a long usage limit

## Evidence

A run session that fails on a long usage limit (category `limit`, the reset more than 6 h away, `limit.handled_by = agent`) waits for the chat. "Long Limits" in `limits.md` has the chat resume the session at the reset. The wake line of the watchdog reaches only a chat that runs.

The conductor of Story 11 (`AP flow conduct`) runs the story stages with no chat. For such a run, `conductfail.handle` starts a `run-failed` decision. Its job text asks the user with the recommendation `Resume after the reset` and never waits in the model. A follow-up job for `Resume after the reset` before the reset time writes `gave-up`, so the driver asks the user again. When the user is away, the timer takes the recommendation of each question, and the run does not continue at the reset.

A plan session of a story with a long usage limit has the same gap: `conductstory.plan` logs one note and waits for a resume that only a chat or the user starts.

The conductor knows the reset time from `state.json` (`limit.resets`). It could resume the session at that time with no model and no chat (`AP resume <session>`, the same argv), as the watchdog resumes a lost session after its limit. With `driver_steps` off (the default until Story 14), no user sees this now. Found in Task 5 of Story 11 (plan `20261210-autopilot-story-11-run-the-plan-and-the-run-of-each-story.md`).

## Acceptance criteria

- [ ] A run or plan session of a story that failed on a long usage limit of another kind gets a resume from the conductor at the reset time (plus a margin), with no model and no chat.
- [ ] The resume makes no commit and no fetch, and it counts in the restart budget of the session.
- [ ] A limit with no known reset time keeps the present `run-failed` decision.
- [ ] A test covers the resume at the reset with a fake runner, a fake clock and no real process of the user.

## Related work

- Story 11 of docs/designs/completed/20261209-autopilot-ralphex-design-step.md: the story stages and the `run-failed` decision
- [Wake the chat at the reset and continue the flow](../designs/completed/20261206-autopilot-limit-recovery.md)
