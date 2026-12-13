---
worth: yes
added: 2026-12-12
where: autopilot/skills/autopilot/scripts/autopilot_driver/recover.py:537
finding_key: autopilot-adopt-a-flow-from-2-1-0
priority: P3
---
# Let the conductor continue a flow that autopilot 2.1.0 started

## Evidence

Story 14 turned `driver_steps` on by default. A flow that 2.1.0 started ran on the worker path, so it has no `conductor.json`. After the upgrade nothing gives it a conductor:

- `flowcmd.start_conductor` runs only at `flow start --kind` and `flow kind`.
- The watchdog (`conductwatch.work_left`) needs `conductrec.pending`, which is `None` with no record.
- `conductrec.owns` is false, so `recover.conducted` is `None` and `flow recover` gives `new-worker` and `continue` items with worker briefs.

Story 14 removed the docs of the worker path, so no chat starts that worker. `orchestrator.md` ("Recover the Flow") now tells the chat to run and publish each story that is not done by hand, as for a rebuilt flow. `change add` refuses such a flow (`changes.add` checks `conductrec.pending`). The 2.2.0 upgrade notes (Story 8) tell the user to end each active flow before the upgrade.

Found in the second review pass of Story 14 (plan `20261211-autopilot-story-14-rewrite-the-orchestrator-and-the-docs-and-turn-the-driver-on.md`).

## Acceptance criteria

- [ ] An active simple or complex flow with no conductor record gets a record whose stage and story records match `flow.json`, and the conductor starts for it (at `flow recover`, at the watchdog pass, or with one explicit command).
- [ ] The conductor continues each story at its stage, with no second design session and no second plan of a story that has one.
- [ ] `flow recover` for such a flow gives no worker item.
- [ ] A test takes over a flow made with the old worker path in a temporary state folder.

## Related work

- [Let the conductor continue a flow that `flow rebuild` made from the branches](20261211-autopilot-rebuild-has-no-conductor.md): the same record from the flow state
- [Remove the worker-path code of the driver and the value `off` of `driver_steps`](20261211-autopilot-remove-the-worker-path-code.md): the worker items that such a flow still gets
