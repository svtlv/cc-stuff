---
worth: yes
added: 2026-12-02
finding_key: autopilot-stop-after-task-before-commit
priority: P2
---
# Stop after a task only when the task's commit exists

## Evidence

On 2026-12-01 at 22:09 `AP stop <session> --after-task` was queued during Task 12 of the autopilot 2.0.0 run (session `20261201-220417-run-b2f8`). The runner ticked all Task 12 checkboxes in the plan, then waited for the full test suite before its commit. The supervisor treated the ticked boxes as the end of the task and interrupted the runner (`error: runner: task phase: claude execution: context canceled`). The update line said `✓ Task 12/16 done ... · no commit yet`. The work stayed uncommitted; the chat had to run the suite and commit it by hand (`ddef580`). A resume would have skipped the task, because its boxes were ticked, and its work would have landed in the next task's commit.

## Acceptance criteria

- [ ] A queued after-task stop fires only after the task is done and committed: a new commit on the run branch after the last box of the task was ticked, or the runner's next `--- task iteration` section, whichever comes first.
- [ ] When the runner is killed anyway with ticked boxes and changes not committed, the `stopped` event says so (`uncommitted: true`, the changed files), and `resume` refuses to skip the task until the changes are committed or discarded.
- [ ] The `✓ Task N done` line is posted only with a commit, or it says `waiting for the commit` instead of `done`.
- [ ] Tests: a stop queued while the boxes are ticked but the commit is pending waits for the commit; a stop after the commit fires at once; a killed runner with uncommitted ticked work is reported.

## Related work

- `20261202-autopilot-supervisor-dies-with-chat.md`: another cause of lost work in the same run.
