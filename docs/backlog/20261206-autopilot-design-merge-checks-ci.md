---
worth: yes
added: 2026-12-06
where: autopilot/skills/autopilot/scripts/autopilot_driver/epicmerge.py
finding_key: autopilot-design-merge-checks-ci
priority: P2
---
# Check the CI result before a story merge

## Evidence

`design merge` merges a story when its pull request exists. It does not read the CI result. In the epic `autopilot-limit-recovery`, CI failed on the pull requests #5 to #10, and all of them were merged. Nobody saw it, because the local tests ran only on macOS. Two real Windows defects went in that way: a lock file that stayed after its release, and a `design start` that failed with "nothing to commit".

## Acceptance criteria

- [ ] `design merge` reads the checks of the story pull request (`gh`, `glab`) and refuses a merge while a check fails or runs.
- [ ] A repository with no checks, and a host with no tool, merge as today.
- [x] The worker rules tell the story worker to wait for the checks and to fix a failure. (Story 9: "Story Worker" in `worker.md`.)
- [ ] Tests cover passed, failed, running and missing checks.

## Related work

- `ciwait.look_up` reads the checks of a pull or merge request (Story 9, `flow handoff --ci`). `design merge` can use it.
- After a failed CI wait, `flow recover` gives no merge command. But the claim of the new worker removes that result. If this worker is then lost, `flow recover` gives the merge command again.
