---
worth: yes
added: 2026-12-13
where: tests/test_autopilot_epic_scenario.py:131
finding_key: autopilot-epic-scenario-repeated-prompt
priority: P3
---
# Keep the NoChat epic scenario alive after a restart of its fake runner

## Evidence

`NoChat.test_each_recommendation_comes_at_its_time_and_free_text_waits` failed on Windows in the CI of pull request 40 on 2026-12-12: `no end of the flow in 600 s`. The second run of the same commit passed. On pull request 39 the test file took 156 s on Windows.

The record of the conductor shows two questions for the one free-text prompt of story 1. Its run session `20261212-054240-run-6c5f` has the prompt at event 3 (`q5`) and again at event 10 (`q6`), with the same hash. The test answers one question only, so the second one waits until the time limit.

A copy of the test with a fake runner that exits with code 1 one time after it reads the answer fails in the same way: the same prompt twice (events 3 and 9), then the time limit. The supervisor restarts the runner, and the fake asks again. So a failed first attempt is the probable cause. What failed on Windows is not known, because the message of the test has no session events. A failed `git add` or `git commit` of the fake is one candidate.

## Acceptance criteria

- [ ] When the time limit passes, the test prints the events and the last output of each session that did not end
- [ ] The fake runner asks its free-text prompt once: after a restart it uses the answer that it has in `FAKE_REPLY`
- [ ] The cause of the failed attempt on Windows is found, or the fake tries its Git command again
- [ ] The test passes with one simulated failure of the fake runner

## Related work

- None recorded.
