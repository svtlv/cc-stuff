---
worth: yes
added: 2026-12-11
where: autopilot/skills/autopilot/scripts/autopilot_driver/rebuild.py:183
finding_key: autopilot-rebuild-has-no-conductor
priority: P3
---
# Let the conductor continue a flow that `flow rebuild` made from the branches

## Evidence

`AP flow rebuild` makes a lost flow again from the Git branches when the state folder and the state mirror are both gone ("A Lost State Folder" in `recovery.md`). It writes `flow.json` and one state for each story. It writes no `conductor.json`, and `rebuild.py` does not name the conductor.

With no record, `conductrec.owns` is false. So the watchdog starts no conductor for the flow, and `flow recover` gives the items of the old worker path (`new-worker` and a worker brief) for each story that is not done. Story 14 removed that path from the docs: no chat starts a worker now. A plain `AP flow conduct --flow <flow>` with no record starts at the design stage, so it is no safe way to continue either.

`recovery.md` now says that no conductor runs a rebuilt flow, and that the chat runs and publishes each story that is not done by hand. A rebuild with the mirror is not affected: the mirror keeps `conductor.json`.

Found in Task 3 of Story 14 (plan `20261211-autopilot-story-14-rewrite-the-orchestrator-and-the-docs-and-turn-the-driver-on.md`).

## Acceptance criteria

- [ ] `flow rebuild` writes a conductor record whose story records match the rebuilt story states (`done`, `running`, `planning`, `queued`), and starts the conductor as `flow kind` does.
- [ ] The conductor continues each story at its stage, with no second design session and no second plan of a story that has one.
- [ ] `flow recover` for a rebuilt flow gives no worker item.
- [ ] `recovery.md` describes the rebuilt flow with no step that the chat runs by hand.
- [ ] A test rebuilds a flow in a temporary repository with no mirror and checks the conductor record and the start.

## Related work

- Story 14 of `docs/designs/completed/20261209-autopilot-ralphex-design-step.md`: the conductor on by default
- [Remove the worker-path code of the driver](20261211-autopilot-remove-the-worker-path-code.md): the worker items that a rebuilt flow still gets
