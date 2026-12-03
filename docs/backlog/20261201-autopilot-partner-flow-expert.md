---
worth: yes
added: 2026-12-01
finding_key: autopilot-partner-flow-expert
priority: P2
---
# Use a partner agent as an expert for autopilot flow questions

## Context

During an autopilot run, the orchestrator picks a recommendation for every question (ralphex prompts, worker questions from the queue, triage, recovery, limits) on its own, and answers trivial ones at once. A second model through the partner-agents `partner` skill could check each recommendation first, so the user gets a recommendation that two models agree on, and fewer critical questions need the user.

## Acceptance criteria

- [ ] An optional partner joins the autopilot flow. The orchestrator sends it each question with the context and its own recommendation, and records the partner's answer and reason.
- [ ] When both agree on a trivial question, the answer goes out at once. When they disagree, the question is treated as critical and shown to the user with both views.
- [ ] The partner never changes files and never answers the runner directly. The orchestrator stays the only one that answers.
- [ ] The response times do not grow: a partner that does not reply in time is skipped, and the report says so.
- [ ] The final report lists each question the partner checked, with agree or disagree.
- [ ] The partner-agents plugin is an optional dependency. Without it, the flow works as today.

## Related work

- Feature step 2 of 3. Depends on [Background partner mode](20261201-partner-background-mode.md): a partner in a new terminal tab does not fit an unattended run.
- [Route subagents through agrouter](20261201-autopilot-agrouter-subagent-model-routing.md) can pick the partner's model.
