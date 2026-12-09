---
worth: later
added: 2026-12-09
where: autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/attention.py:27
finding_key: autopilot-done-flow-report-no-wake-up
priority: P3
---
# Wake the chat for a done flow with no final report

## Evidence

The publish makes the flow `done` before the chat writes the final report. From then on the supervisor, the hooks, the watchdog and `flow recover` are quiet. They do not read `reported` in `flow.json`. A usage limit or a closed chat between the publish and the report leaves the user with no report and no wake line.

Found on 2026-12-09 in the code review of the Story 18 plan. The plan sets the rule "a `done` flow gets no wake line", so the change needs an owner decision.

## Acceptance criteria

- [ ] A `done` flow with no `reported` time gets one reminder to write the report.
- [ ] A `done` flow with its report gets no line.
- [ ] A test covers both cases.
