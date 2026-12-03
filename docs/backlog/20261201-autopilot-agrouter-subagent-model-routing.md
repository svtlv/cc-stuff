---
worth: yes
added: 2026-12-01
finding_key: autopilot-agrouter-subagent-model-routing
priority: P2
---
# Route autopilot subagents through agrouter for model and effort

## Context

Autopilot 2 (plan `docs/plans/20261201-autopilot-2-orchestrator.md`) runs its work in subagents: a worker for the SIMPLE flow, a design worker, and one worker per design step. The orchestrator starts them with the host's default model and effort. Ralphex runs already route each call through agrouter, but the subagents do not.

`agrouter` without `exec` prints its decision (cli, model, effort, confidence) as JSON and starts nothing. Autopilot can call it with the subagent brief and the repository docs (`--doc` from `.ralphex/config` `claude_args`), then pass the model and effort to the host's subagent call (Claude Code: `Agent` `model` and `effort`; Codex: its subagent options).

## Acceptance criteria

- [ ] Before it starts a subagent, the orchestrator asks agrouter for a decision with the subagent brief as the prompt and the repository's routing docs.
- [ ] The chosen model and effort map to the host's subagent options. An unknown or unavailable value falls back to the host default, and the report says so.
- [ ] The decision is logged in the flow (`decisions.jsonl`, `by: agrouter`) and appears in the final report for each subagent.
- [ ] A failure of agrouter (no key, timeout, quota) never blocks the flow: the subagent starts with the host default.
- [ ] Tests cover the decision call, the mapping for Claude Code and Codex, and the fallback.

## Related work

- Feature step 1 of 3. [Partner as flow expert](20261201-autopilot-partner-flow-expert.md) and [Background partner mode](20261201-partner-background-mode.md) follow.
- The autopilot 2.0.0 plan adds the subagents this item routes.
