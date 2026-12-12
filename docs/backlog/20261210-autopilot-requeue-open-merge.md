---
worth: yes
added: 2026-12-11
where: autopilot/skills/autopilot/scripts/autopilot_driver/conductend.py:219
finding_key: autopilot-requeue-open-merge
priority: P3
---
# Check the worktree of a requeued story for an open merge

## Evidence

A `merge-conflict` decision model merges `epic/<slug>` in the worktree of the story. When the user queues the story again (`design step <id> --state queued`), `conductend.release` stops that model. The stop can come in the middle of the merge.

`steps.open_step` then uses the same worktree again (`reused`). It does not look for `MERGE_HEAD` or for conflict markers. So the new plan and run can start with an open merge, and the first commit of the run ends it with the conflict markers.

A start that ends at its time limit leaves the same state for the next attempt. That is no fault: the next model gets the conflict as its job.

Found in the code review of Story 12 (plan `20261210-autopilot-story-12-publish-wait-for-ci-merge-and-finish-from-the-driver.md`) by reading the code. No test shows it yet.

## Acceptance criteria

- [ ] A story that is queued again with an open merge in its worktree starts no plan on top of it: the driver aborts the merge, or it asks one driver question.
- [ ] No uncommitted work of the user is lost without a note in the flow log.
- [ ] A test with a real repository covers the case.

## Related work

- Story 12 of docs/designs/completed/20261209-autopilot-ralphex-design-step.md
