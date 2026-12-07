---
worth: yes
added: 2026-12-06
where: autopilot/skills/autopilot/scripts/autopilot_driver/epicmerge.py:55
finding_key: autopilot-design-merge-stopped-story
priority: P3
---
# Let `design merge` take a stopped story that has a ready pull request

## Evidence

Since Story 11, `publish` opens a ready pull request for a run that is `stopped` when all tasks and reviews finished. `design merge` still refuses such a story. `epicmerge.check_run` needs the last run status `done`. It also needs `published_status == 'done'`. `publish` records `published_status` `stopped` for the run.

So the user sees a ready story pull request but cannot merge it with `design merge`. The error says "the last run of story ... is stopped, not done: finish or resume it, then publish and merge".

A `resume` that ends `done` clears the run status check. The story then needs a new `publish` too. `published_status` must be `done`, and the recorded session must be the finished run.

## Acceptance criteria

- [ ] `design merge` takes a story whose last run is `stopped` when its recorded `publish` had no `draft_reasons`, or the error tells the user the exact steps (`resume`, then `publish`).
- [ ] A test covers a stopped story with a ready pull request, and a stopped story with a draft.

## Related work

- [Open a ready pull request when a stopped run finished (Story 11)](../plans/20261206-autopilot-story-11-ready-pr-after-stopped-run.md): this story left the merge check unchanged.
