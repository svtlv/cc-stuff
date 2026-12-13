---
worth: later
added: 2026-12-11
where: autopilot/skills/autopilot/scripts/autopilot_driver/runcmd.py:61
finding_key: autopilot-run-by-hand-during-a-revision
priority: P2
---
# Hand the plan over safely when a run by hand starts during a revision

## Evidence

A run that the user starts by hand has precedence over a `plan-change` decision. The conductor stops the model when its next pass sees the run (`simpledecide.revise`, `changerun.start_over`), and the run keeps its plan. This is the rule of Story 13 and Story 15.

The check of `AP run` (`runcmd.plan_checks`) can come while the model still writes the plan. The runner can then read a plan with half of the revision. The conductor cannot put the old plan back, because that would remove the ticks of the run.

Found in the external review of Story 15 (plan `20261211-autopilot-story-15-run-the-simple-flow-from-the-driver.md`).

## Acceptance criteria

- [ ] Decide the rule: `AP run` refuses while a model revises its plan, or it stops the model and puts the saved plan back before the launch.
- [ ] The rule is the same for an epic story (`run --step`) and a simple flow.
- [ ] A model that does not stop gives a refusal with the command to run later, and never a run on a plan that a model can still write.
- [ ] A decision that starts at the same time as the run does not write the plan.

## Related work

- docs/plans/20261211-autopilot-story-15-run-the-simple-flow-from-the-driver.md
