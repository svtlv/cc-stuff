---
worth: yes
added: 2026-12-03
where: autopilot/skills/autopilot/scripts/autopilot_driver/publish.py:447
finding_key: autopilot-ready-pr-after-stopped-run
priority: P3
---
# Open a ready pull request when a stopped run finished its work

## Evidence

In the Windows run of ATH-2391 (autopilot before 2.0), the publish step opened a draft pull request because the run had stopped, but every task was done. The same rule is in v2: `publish` uses `draft = args.draft or st.get('status') != 'done'`, so all sessions that are not `done` get a draft.

"Every task is checked" does not mean that the work is done. When a run stops during the review phase, the reviews did not finish, and a draft is correct. So the rule must look at the tasks and at the reviews, not only at the session status.

## Acceptance criteria

- [ ] `publish` opens a ready pull request when the plan has no open checkbox and the review phase finished (or the user skipped it), even if the session status is `stopped`.
- [ ] When `publish` opens a draft, the pull request body and the command output say why: open tasks, or reviews that did not finish.
- [ ] `--draft` still forces a draft.
- [ ] Tests: a stopped run with all tasks and reviews done gives a ready pull request; a run that stopped during the reviews gives a draft with the reason.

## Related work

- [Stop after a task only when its commit exists](20261202-autopilot-stop-after-task-before-commit.md): ticked boxes without a commit must not count as done here either.
- [No task start line when every task is done](20261202-autopilot-task-line-after-all-done.md): the same "all tasks done" state, in the update lines.
