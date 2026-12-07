---
worth: yes
added: 2026-12-07
where: tests/test_autopilot_launch.py:1733
finding_key: autopilot-tests-run-alone
priority: P3
---
# Let each autopilot test class run alone

## Evidence

The full suite passes, but two groups of tests depend on the tests that run before them:

- `test_autopilot_launch.ProbeStart` fails when it runs alone (10 of 11 tests, `AttributeError: __enter__`). It patches `subprocess.Popen`. The first `file_lock` of the process calls `procinfo.own_token`, which starts `ps` through the patched `Popen`. In the full suite an earlier test has cached the token.
- `test_autopilot_wrapper.py` and `test_autopilot_router_context.py` do not import `tests/temp_home.py`. When one of these files runs alone, a `claude` command that it starts uses the real home folder.

A run of one class or one file is the fast way to check a change, and a parallel run of the suite needs it.

## Acceptance criteria

- [ ] `python3 -m unittest tests.test_autopilot_launch.ProbeStart` passes.
- [ ] Each test file that can start a host CLI uses the temporary home, also when it runs alone.
- [ ] A run of each test class in its own process passes.

## Related work

- [Follow an account switch at any stage (Story 6)](../plans/20261207-autopilot-story-6-follow-an-account-switch-at-any-stage.md): Tasks 1 and 2 found this.
