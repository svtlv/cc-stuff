# Backlog navigation

Deferred work, one file per item: `docs/backlog/<YYYYMMDD>-<slug>.md`. The linked records hold the requirements and priority decisions. A fixed item is removed with `git rm` in the commit that fixes it.

## Autopilot feature steps (`worth: yes`)

Do 3 before 2: the flow expert needs a partner that runs without a terminal tab.

1. [Route autopilot subagents through agrouter](20261201-autopilot-agrouter-subagent-model-routing.md) (P2).
   Pick the model and effort of each subagent with the agrouter decision.
2. [Use a partner agent as a flow expert](20261201-autopilot-partner-flow-expert.md) (P2).
   A second model checks each flow question before it is answered or shown.
3. [Add a background mode to the partner skill](20261201-partner-background-mode.md) (P2).
   Run a partner with no terminal tab. The mode is not decided yet.
4. [Use TypeSafe Jev for flow decisions](20261201-autopilot-jev-flow-decisions.md) (P2).
   Start with triage: one story with one plan, or an epic with a design and several plans.

## Autopilot 2 review follow-ups

1. [Remove the design file that `design start` leaves behind](20261202-autopilot-design-source-file-cleanup.md) (P2).
2. [Give a queued flow prompt a safety deadline](20261202-autopilot-flow-prompt-safety-deadline.md) (P2).
3. [Close the test gaps and small duplicates of the review](20261202-autopilot-review-test-gaps.md) (P3).
4. [Refuse a story branch that an earlier epic left behind](20261202-autopilot-stale-story-branch-reuse.md) (P3).
