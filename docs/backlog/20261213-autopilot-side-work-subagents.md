---
worth: yes
added: 2026-12-13
where: autopilot/skills/autopilot/references/orchestrator.md
finding_key: autopilot-side-work-subagents
priority: P2
---
# Run the side work of the user in a routed subagent, so the chat only orchestrates

## Goal

Owner decision of 2026-12-13: during a flow, the chat is only an orchestrator. When the user asks for side work, the chat starts a subagent for it. agrouter selects the model and the effort from the complexity of that task.

Side work is a request that is not a step of the flow and not a change of its plan. Examples are a fix in another repository, a search for the cause of a warning, or a config change.

```
message of the user during a flow
   ├─ question reply, status, stop ──────► the chat answers, as now
   ├─ change of the plan of a story ─────► AP change add, as now
   └─ side work ─► brief ─► agrouter ─► subagent in the background ─► short result ─► the chat reports
```
**Note:** the chat keeps the watch of the flow during the side work. Only the last path is new.

## Evidence

No rule covers side work. `SKILL.md` ("Rules") and `orchestrator.md` forbid a subagent for the flow. The "Subagents" row of `hosts.md` allows only a read-only helper. So the chat does the side work itself, with its own model.

Seen on 2026-12-13 in the flow `flow-20261213-093002-6bc7` (autopilot 2.2.0). While story 3 ran, the user asked why a route failed, then for a fix of autopilot in this repository, a config change on the epic branch and a check of the base of that branch. The chat did all of it:

- The context of the chat filled with code, diffs and test output that the flow does not need.
- Update lines of the flow waited until the side work gave control back. The Stop hook had to ask for the watch again.
- Each task used the model of the chat, also the small ones.

`AP route-agent` already routes a subagent from a brief file. No flow calls it now, and the item [Remove the worker-path code](20261211-autopilot-remove-the-worker-path-code.md) removes it. Keep it, or replace it, for this feature.

## Open questions for the design

- The limit between a short answer, which the chat gives itself, and side work. A proposal: the chat does a task alone only when it needs no file change and at most a few reads.
- The host: the Agent tool of Claude Code takes a model family, and an effort only in some versions. Codex has its own subagents. Decide what a host with no subagents does: a headless `claude -p` or `codex exec`, as for a decision model, or the chat.
- The record: if the side work belongs to the flow log and to the final report.

## Acceptance criteria

- [ ] During an active flow, the chat starts a background subagent for side work. It does not edit files, run builds or read large outputs for that work itself.
- [ ] agrouter selects the model and the effort of each subagent from a brief of that task. A router failure, or a repository with "No router", gives the host default and never stops the work.
- [ ] The brief holds the request of the user in their own words, the repository, the limits (for example no merge and no push without a yes) and the expected result. It holds no secret.
- [ ] The subagent never works in a worktree that a run of the flow uses. Side work with file changes gets its own worktree.
- [ ] The watch of the flow (`AP flow next`) and its questions continue during the side work. An update line or a question does not wait for the subagent.
- [ ] A question of the subagent reaches the user through the chat, one at a time, and never hides an open question of the flow.
- [ ] The chat gives the result in a few lines: what changed, the checks and the open decisions. More than one side task can run at the same time, and the status names each one.
- [ ] A request that changes the plan of a story still goes to `AP change add`, not to a subagent.
- [ ] Claude Code and Codex both work, and `hosts.md` has the fallback of a host with no subagents.
- [ ] `SKILL.md`, `orchestrator.md`, `control.md` and `hosts.md` describe the rule. The steps of the flow still start no subagent.

## Related work

- [Remove the worker-path code of the driver](20261211-autopilot-remove-the-worker-path-code.md): it removes `AP route-agent`, which this feature can use.
- [Use a partner as a flow expert](20261201-autopilot-partner-flow-expert.md): a partner answers questions of the flow. It does no side work.
- [Extract the autopilot driver as a CLI tool](20261213-autopilot-extract-the-cli-to-its-own-repository.md): the routing command moves with the driver. The rule of the chat stays in the skills.
