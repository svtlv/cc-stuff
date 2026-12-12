---
worth: yes
added: 2026-12-10
where: autopilot/skills/autopilot/scripts/autopilot_driver/decidejob.py:74
finding_key: autopilot-decision-budget-per-story
priority: P2
---
# Make the decision budget of a flow fit an epic with many stories

## Evidence

`decidejob.MAX_FLOW_STARTS` is 30 for the whole flow. Story 11 counts each decision of the conductor in it: each `plan-prompt` of a story plan session, each `review-choice` (the reviewer pick and the findings question of a plan kind always go to a model when no `rule:` answers them), and each `run-failed`. The design stage spends some starts first.

A story plan with 2 to 5 planner questions and 2 or 3 review prompts spends about 4 to 8 starts. So the budget runs out after 4 to 6 stories. The epic `docs/designs/completed/20261209-autopilot-ralphex-design-step.md` has 14 stories.

When the budget is spent, each new plan prompt gives the driver question `Try the decision again` or `Stop the story` (recommendation 1). With no answer, its timer takes the stop, and `Conductor.stop` stops the whole flow, not one story. `Try the decision again` meets the same spent budget.

Found in the second review pass of Story 11 (plan `20261210-autopilot-story-11-run-the-plan-and-the-run-of-each-story.md`). The plan set the limit of 30 on purpose, so the review did not change it.

## Acceptance criteria

- [ ] An epic of 14 stories with typical plan prompts runs to its end with no answer of the user, or the budget design says why it must stop.
- [ ] A spent budget never makes the timer stop the whole flow for the prompt of one story.
- [ ] A test runs more stories and plan prompts than the old budget allows.

## Related work

- Story 10 (decision model) of docs/designs/completed/20261209-autopilot-ralphex-design-step.md: the budget `MAX_FLOW_STARTS`.
- Possible fixes: a budget per story, the Story 3 default answer for a review prompt of a plan with no rule, or the queue question with no model when the budget is spent.
