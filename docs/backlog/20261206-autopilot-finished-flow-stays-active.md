---
worth: yes
added: 2026-12-06
finding_key: autopilot-finished-flow-stays-active
priority: P2
---
# End a finished flow and its watcher

## Evidence

Autopilot 2.0.0, a complex flow with 7 of 7 stories done. The orchestrator ran `design publish` (the final pull request opened), wrote the final report and ran `mark-reported` for every session. Reported by another session of the same user on 2026-12-06.

1. A `flow next --flow <flow>` watcher that started before the publish kept running. No more events could come, but it waited for its full default timeout (6900 s). The user saw a background command that did nothing for 18 minutes and asked why.
2. After `design publish`, `flow status` still shows `state: active` and `stage: steps`. No command marks a finished flow as done. The hooks continue to treat the flow as live: the Stop hook asks for a running watcher, and the UserPromptSubmit hook says that no chat watches the flow.
3. `mark-reported` takes one session. A flow id gives `unknown session`, so the orchestrator calls it once for each session.

## Acceptance criteria

- [ ] A flow has a `done` state. `design publish` sets it when every story is `done` and the epic pull request exists. A simple flow gets it when its run is done and published. `flow done --flow ID` sets it by hand.
- [ ] `flow next` on a `done` flow (or on a flow that reaches `done` while it waits) prints one `FLOW done` line and exits at once.
- [ ] The Stop and UserPromptSubmit hooks ask for no watcher and report no missing watcher for a `done` flow.
- [ ] `mark-reported --flow ID` marks every session of the flow in one call.
- [ ] `orchestrator.md` ("Parallel Stories", the publish step) says: after `design publish` and the final report, stop the flow watcher and do not start a new one. The simple flow says the same after its publish.
- [ ] Tests: a watcher that waits when the last story publishes exits with `FLOW done`; the hooks stay quiet for a `done` flow; `mark-reported --flow` marks all sessions.

## Related work

- Story 18 of the epic `docs/designs/20261206-autopilot-limit-recovery.md` closes test gaps; this item can join a story of that epic or the next release.
