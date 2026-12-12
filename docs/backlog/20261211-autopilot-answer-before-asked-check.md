---
worth: yes
added: 2026-12-11
where: autopilot/skills/autopilot/scripts/autopilot_driver/decidecheck.py:88
finding_key: autopilot-answer-before-asked-check
priority: P3
---
# Keep an answer that comes before the driver checks the outcome `asked`

## Evidence

A decision model adds its critical question with `AP question add`. Then it writes `result.json` and ends. The conductor checks the outcome `asked` in its next pass after that end.

`decidecheck.question_open` needs a question that is still open. When the user answers it before the check, the check gives `question-closed`. This reason is not in `decidecheck.NOT_FINAL`, so `decide.ended` settles the decision `gave-up`. The user then gets the driver question (`Stop the story`, `Try the decision again`). The answer is lost: a new decision can ask the same question again.

The time window is short: from `question add` to the end of the model, and one poll of the conductor. `flow next` shows the question at the start of this window.

Found in Task 5 of Story 15 (plan `20261211-autopilot-story-15-run-the-simple-flow-from-the-driver.md`). A test with a fake model that answered the question before the pass gave `gave-up`, `question-closed`.

## Acceptance criteria

- [ ] An answer of the user to the question of the model settles the decision `asked` when the question is of this decision, is newer than its start and has a recommendation.
- [ ] A cancelled or stale question still gives `question-closed`.
- [ ] Each caller (`conductor.check`, `conductfail`, `changerun`, `simpledecide`) applies the answer with its follow-up decision.
- [ ] A test covers the answer before the check.

## Related work

- docs/backlog/20261210-autopilot-decision-check-inbox-answer.md (the same kind of fault for the outcome `answered`)
