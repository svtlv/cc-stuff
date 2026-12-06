---
worth: yes
added: 2026-12-06
where: tests/test_autopilot.py:489
finding_key: autopilot-plan-review-test-timing
priority: P3
---
# Make the plan review relay test independent of the machine load

## Evidence

One full local run of `python3 -m unittest discover -s tests` failed in `test_runner_plan_review_is_relayed_with_defaults`. The test saw two review prompts, not three: `('pick', 2, 'Skip review')` was missing. The same test then passed two times alone.

The likely cause is a race in the test. It sets `review_pick=1`, so a review prompt is open for about one second. The test sees a prompt only when a `wait` call returns it. On a loaded machine, a prompt can open and get its default answer between two calls.

## Acceptance criteria

- [ ] The test finds each review prompt also on a loaded machine. For example, it reads the `waiting` events in `events.jsonl`, which keep every prompt.
- [ ] The test adds no real wait longer than 2 seconds.
