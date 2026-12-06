---
worth: yes
added: 2026-12-06
finding_key: autopilot-restart-skips-uncommitted-task
priority: P2
---
# Do not skip a ticked task whose commit is missing after a runner crash

## Evidence

Story 10 of the limit-recovery epic made `stop --after-task` wait for the task commit, and made `resume` refuse to skip uncommitted ticked work. The automatic restart after a runner crash has no such check.

When the runner dies after it ticked every box of a task and before it committed, the supervisor starts the runner again. The new runner reads the plan, sees the task as done and moves on. The work of that task stays uncommitted and lands in the commit of a later task, or in no commit.

## Acceptance criteria

- [ ] Before the supervisor restarts the runner after a crash, it checks the plan with `uncommitted_work` (`autopilot_driver/uncommitted.py`).
- [ ] With ticked uncommitted work, the supervisor does not start a runner that skips the task. It reports the task and the files, as the `stopped` event does, and waits for the user.
- [ ] A crash with no uncommitted ticked work restarts as before.
- [ ] Tests: a crash with a ticked task and no commit is reported and not skipped; a crash after the commit restarts as before.

## Related work

- `resume_block` in `autopilot_driver/uncommitted.py`: the same check for a manual `resume`.
