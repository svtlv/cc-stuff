---
worth: yes
added: 2026-12-02
finding_key: design-source-file-cleanup
priority: P2
---
# Move the design-stage changes to the epic branch and leave the source checkout clean

## Context

`design start` copies `docs/designs/<file>.md` into the `epic/<slug>` worktree and commits it there. The original stays untracked in the user's checkout, and it differs from the committed copy (the committed copy has the story table). After the final PR merges, a `git pull` in that checkout can fail with "untracked working tree files would be overwritten".

The design worker also writes other files in the source checkout before `design start`, and they stay there. Seen on 2026-12-03 in ralphex flow `flow-20261203-143539-9fab`: after `design start` the `windows` checkout still had the untracked `docs/designs/` folder, a new backlog item `docs/backlog/20261203-restart-repeats-finished-phases.md` and a changed `docs/backlog/README.md`. Only a later story merge or `design publish` brings a backlog item onto the epic branch, and the source checkout keeps its copy.

User decision (2026-12-03): every file that the flow changed, created or deleted during triage and design moves to the epic branch, and the source checkout ends clean. This is the same rule that `run --new-worktree --flow` already applies to a SIMPLE run: the flow `baseline` tells which files had changes before the flow; those are copied and kept, every other flow change moves.

## Acceptance criteria

- [ ] `design start` moves every file changed, created or deleted since the flow started (the flow `baseline`, as in `run --new-worktree --flow`) into the `epic/<slug>` worktree and commits it there with the design, in one commit (for example "add epic and design changes: <slug>").
- [ ] The source checkout gets those files back as in HEAD, so it is clean of the flow's work after `design start`. Files that had changes before the flow are copied and kept, as in the SIMPLE path.
- [ ] Backlog items written during the design stage get their README links in that commit, and the flow backlog record marks them `merged`, so `design publish` does not write them a second time.
- [ ] The `design start` output and the flow decision log list what moved and what was kept.
- [ ] A second `design start` still finds the approved revision (the accepted blob hash) after the source file is gone.
- [ ] Tests cover a clean source checkout after `design start`, a file with changes from before the flow, and a clean `git pull` after the final merge.
