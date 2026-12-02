---
worth: yes
added: 2026-12-02
finding_key: design-source-file-cleanup
priority: P2
---
# Remove the design file that `design start` leaves in the source checkout

## Context

`design start` copies `docs/designs/<file>.md` into the `epic/<slug>` worktree and commits it there. The original stays untracked in the user's checkout, and it differs from the committed copy (the committed copy has the story table). After the final PR merges, a `git pull` in that checkout can fail with "untracked working tree files would be overwritten". `design start` also says no other file of the checkout moves, so decide first whether the driver may remove the file.

## Acceptance criteria

- [ ] A design records whether `design start` removes the source file or the worker writes the epic outside the repository.
- [ ] After a successful `design start` the source checkout has no untracked copy of the epic.
- [ ] A second `design start` still finds the approved revision.
- [ ] A test covers the clean checkout after `design start` and after the final merge.
