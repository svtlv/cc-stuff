---
worth: later
added: 2026-12-02
where: autopilot/skills/autopilot/scripts/autopilot_driver/steps.py
finding_key: stale-story-branch-reuse
priority: P3
---
# Refuse a story branch that an earlier epic left behind

## Evidence

`design start` refuses an `epic/<slug>` branch that another flow made. `design worktree` still reuses any existing story branch with the computed name `{type}/<slug>-<id>-<title>`. This needs a deleted `epic/<slug>`, a kept story branch, and a new epic with the same slug, story ID and title.

A check must also keep the retry of an interrupted `design worktree`, which has a branch and no recorded `branch` in `flow.json`.

## Acceptance criteria

- [ ] `design worktree` does not reuse a story branch of another epic.
- [ ] A retry after an interrupted `design worktree` reuses its own branch.
- [ ] `python3 -m unittest discover -s tests` passes.

## Related work

- `check_epic_branch` in `steps.py`.
