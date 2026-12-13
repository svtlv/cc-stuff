---
worth: later
added: 2026-12-11
where: autopilot/skills/autopilot/scripts/autopilot_driver/conductsimple.py:256
finding_key: autopilot-simple-draft-of-failed-run
priority: P3
---
# Publish a failed or stopped SIMPLE run as a draft from the driver

## Evidence

The conductor publishes a SIMPLE run only when it ended `done` (`conductsimple.publish_stage`). A failed run gets the decision `run-failed`. A stopped run, or a failed run with no decision start left, gets a driver question (`Stop the flow`, and `Try again` or `I resumed the run`). No answer publishes the commits that the run made.

With the chat worker, the user can publish such a run: `AP publish` opens a draft pull request (`draft_reasons` in its output gives the reason). With `driver_steps = on`, the user must run this command. The flow then stays open: only the publish of a done run ends it.

Found in Task 6 of Story 15 (plan `20261211-autopilot-story-15-run-the-simple-flow-from-the-driver.md`).

## Acceptance criteria

- [ ] The driver question of a failed or stopped run of a SIMPLE flow has a third option: publish the commits as a draft and stop the flow.
- [ ] The option calls `conductpush.publish_story` once, also after a kill, and the text of the request says that the run did not end.
- [ ] The option is not there when the run branch has no commit of its own.
- [ ] The timer of the question never takes this option.

## Related work

- docs/plans/20261211-autopilot-story-15-run-the-simple-flow-from-the-driver.md
