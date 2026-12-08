---
worth: yes
added: 2026-12-07
where: tests/test_autopilot_resume.py:28
finding_key: autopilot-resume-tests-match-other-checkouts
priority: P3
---
# Isolate the resume tests from test runs of other checkouts

## Evidence

`refuse_unrecorded_runner` refuses a resume while any process of the computer has `--no-color` and the plan path of the session. The resume tests use one fixed plan path, `docs/plans/20261206-catalog.md`. So a test runner of another checkout matches too.

Seen on 2026-12-07 on macOS: the test suite of a second worktree ran at the same time. `KilledInsideSpawn.test_a_runner_with_no_recorded_pid_stops_the_resume_until_it_is_gone` then failed in the full suite and in each of 5 runs alone, with "this runner command runs now". The match was a runner process of the other worktree. The same test passed with another plan path.

## Acceptance criteria

- [ ] Each resume test case uses a plan path of its own.
- [ ] The test passes while a second checkout runs the same test.

## Related work

- None recorded.
