---
worth: yes
added: 2026-12-09
where: autopilot/skills/autopilot/scripts/autopilot_driver/epicmerge.py:361
finding_key: autopilot-design-merge-after-publish-commits
priority: P2
---
# Merge the story commits that came after the publish

## Evidence

Seen on 2026-12-09 in Story 18 of the limit-recovery epic. The story worker published the run (`published_sha` 3b81bb1). Then CI found two test problems, and the worker pushed two fix commits (f90c3d8, aabfdb4) to the same pull request. Three CI runs of aabfdb4 passed.

`AP design merge 18` merged `published_sha` (3b81bb1), not the tip of the story branch (`epicmerge.py`, `step.get('published_sha')`). It reported `merged: true` and gave no warning. The two fix commits were not in the epic branch, and the pull request stayed open. The worker merged them by hand.

The rule "publish again after a new commit" is not in `worker.md`, and the merge does not check it.

Seen again on 2026-12-11 in Story 9 of the ralphex design step epic. Two test fixes (ec8406e, 28e01e0) went to pull request 36 with `git push`, not with `AP publish`. `AP design merge 9` merged the older `published_sha` (d9b54cf) with no warning. Pull request 37 brought the two commits into the epic later. In 2.2.0 `conductpush.py` compares the remote tip with `published_sha` for the conductor, but `design merge` by hand has no such check (`check_run` and `merge_locked` in `epicmerge.py`).

## Acceptance criteria

- [ ] design merge stops with a clear line when the remote story branch has commits after published_sha, and names AP publish as the next step
- [ ] worker.md says: after a fix commit to a published story, run AP publish again before design merge
- [ ] A test covers a story branch with a commit after the publish

## Related work

- None recorded.
