---
worth: yes
added: 2026-12-10
where: autopilot/skills/autopilot/scripts/autopilot_driver/decidecheck.py:79
finding_key: autopilot-decision-check-inbox-answer
priority: P2
---
# Count an answer in the session inbox as not final in the prompt check of a decision

## Evidence

`decidecheck.prompt_closed` reads only `waiting.id` in the `state.json` of the subject session. It does not read the session inbox.

`AP answer --by agent` (`answers.post_answer`) only writes the answer into `<session>/inbox/`. The supervisor of the subject session sends it to the runner and clears `waiting` at its next poll.

The reason `prompt-open` is not in `decidecheck.NOT_FINAL` (`pending`, `lookup`). So `decide.ended` settles the decision `gave-up` at once, with no second check. When the decision session ends and `decide.advance` checks before the subject supervisor reads its inbox, a correct answer settles `gave-up`. The conductor then asks a driver question (`Try the decision again` or `Stop the story`) that the user does not need.

`conductprompt.prompt_state` already handles the same case: it reads `watch.answer_pending` and gives `pending`.

Not checked: the real timing. The end of the decision session takes some supervisor polls, so the subject supervisor often reads its inbox first. Found in Task 3 of Story 4 (plan `20261210-autopilot-story-4-let-the-driver-run-the-design-step.md`).

## Acceptance criteria

- [ ] prompt_closed gives a not-final reason when the answer to the subject prompt sits in the inbox (watch.answer_pending).
- [ ] The check settles answered after the supervisor takes the answer, and gave-up when no answer sits in the inbox and the prompt still waits after a short limit.
- [ ] A test with a fake session state and inbox covers both cases.

## Related work

- decide.py (ended, NOT_FINAL) and conductprompt.prompt_state
