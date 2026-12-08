---
worth: yes
added: 2026-12-07
where: tests/test_autopilot_resume.py:1001
finding_key: autopilot-parallel-test-runs
priority: P3
---
# Let two test runs on one machine not disturb each other

## Evidence

`KilledInsideSpawn.test_a_runner_with_no_recorded_pid_stops_the_resume_until_it_is_gone` calls `AP resume` after the supervisor of a session was killed while it started the runner. `control.refuse_unrecorded_runner` then refuses the resume while any process of the machine has the runner arguments of the session: `--no-color` and the plan path. Each test run uses the same relative plan path (`docs/plans/20261206-catalog.md`).

Seen on 2026-12-07 on macOS: a test run in the worktree of Story 8 left a fake runner behind (its parent was process 1, its temporary folder was gone). The test failed in the worktree of Story 6, also alone, until that runner ended (it sleeps 600 s). It passed after that.

The refusal of the driver is correct. Only the test depends on the other processes of the machine.

## Acceptance criteria

- [ ] The plan path of each case is unique (for example with the name of the temporary folder), so a runner of another test run never matches.
- [ ] The test passes while a process with `--no-color docs/plans/20261206-catalog.md` runs.

## Related work

- [Let each autopilot test class run alone](20261207-autopilot-tests-run-alone.md)
