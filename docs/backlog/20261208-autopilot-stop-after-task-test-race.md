---
worth: yes
added: 2026-12-08
where: tests/test_autopilot.py:339
finding_key: autopilot-stop-after-task-test-race
priority: P3
---
# Give the stop-after-task tests no time window

## Evidence

Two tests failed one time each on 2026-12-08 on macOS, while three other test groups ran at the same time:

- `test_autopilot.AutopilotDriver.test_stop_after_task_then_resume_with_the_same_flow`
- `test_autopilot_flowcmd.WithRunner.test_flow_stop_after_the_task_keeps_the_queue_until_the_run_stops`

In both, the session status was `stopped`, but the plan had task 2 ticked (`'- [ ] c' not found`). Each test passed three times alone.

The `milestones` mode of the fake runner waits for a gate before task 1 ends. After the commit of task 1 it sleeps 1.5 s and goes on to task 2. The supervisor must see the commit and stop the runner in that time.

## Acceptance criteria

- [ ] The fake runner does not tick task 2 before the supervisor decided about the stop, for example with a second gate.
- [ ] Both tests pass on a loaded machine.

## Related work

- [Let two test runs on one machine not disturb each other](20261207-autopilot-parallel-test-runs.md)
