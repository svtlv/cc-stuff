---
worth: yes
added: 2026-12-06
where: autopilot/skills/autopilot/scripts/autopilot_driver/steps.py:519
finding_key: autopilot-design-publish-orphan-create
priority: P3
---
# Wait for an orphan pull request create in `design publish`

## Evidence

`design publish` opens the final pull request of an epic with `publish.open_pr`. Its `gh pr create` (`glab mr create`) is a labelled child (`pr-create`): after a kill it runs on. `design publish` has no journal, so nothing stores the pid of that child.

A rerun of `design publish` at once, while the orphan child still runs, finds no open request and runs a second create. GitHub and GitLab refuse a second open request for the same branch, so the rerun reports `pull request not created: ...` and records no `pr` in `flow.json`. The next rerun finds the request and reuses it. No request is made twice, but the user sees a false error.

The journaled `publish` of a story or a single run does not have this problem: its journal stores the pid of the child, and the rerun waits for it (Story 2, Task 10).

## Acceptance criteria

- [ ] A rerun of `design publish` while the orphan create of a killed run still runs reports the request that the orphan opened, not an error.
- [ ] The rerun runs no second create.
- [ ] A test kills `design publish` at `proc.pr-create.started` with a slow fake `gh` and runs it again at once and after the child ended.

## Related work

- [Make the driver state and operations kill-safe (Story 2)](../plans/completed/20261206-autopilot-story-2-kill-safe-driver.md): Task 10 added the labelled children and the wait in `Journal.step`.
