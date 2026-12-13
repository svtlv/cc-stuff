---
worth: yes
added: 2026-12-10
where: tests/test_autopilot.py:750
finding_key: autopilot-recommend-test-deadline-race
priority: P3
---
# Give the recommend test time before its auto answer

## Evidence

`AutopilotDriver.test_unanswered_prompts_take_recommendation_then_fallback` sets `AUTOPILOT_TIMEOUTS='question=2,draft=2'`. The first `wait` returns the question with `auto_answer_in_s: 1`. The next driver process, `recommend --choice 2`, starts after the deadline has passed, so the driver answers:

```
a response time answered prompt 4: nothing done. Add --prompt with the id this is for (open now: 6)
```

The test then fails with `KeyError: 'recommended'`. It fails on the commit `559c244` too, also when it runs alone, so it is older than Story 11. Found in Task 1 of Story 11 (plan `20261210-autopilot-story-11-run-the-plan-and-the-run-of-each-story.md`).

## Acceptance criteria

- [ ] The test gives the recommendation before the question deadline on a slow machine: for example, it holds the prompt or sets the recommendation with no race, and it still checks that the response time takes the recommended answer.
- [ ] The test passes alone and in `python3 scripts/run_tests.py --integration`.

## Related work

- `ALONE` in `scripts/run_tests.py` is for tests that fail only under load; this one fails alone too.
