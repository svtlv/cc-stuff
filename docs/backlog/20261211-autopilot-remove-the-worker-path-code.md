---
worth: yes
added: 2026-12-11
where: autopilot/skills/autopilot/scripts/autopilot_driver/timing.py:92
finding_key: autopilot-remove-the-worker-path-code
priority: P3
---
# Remove the worker-path code of the driver and the value `off` of `driver_steps`

## Evidence

Story 14 turned `driver_steps` on by default (`timing.driver_steps`). The conductor runs each epic flow and each SIMPLE flow, with no chat worker. Only the value `off` keeps the old worker path. It is an internal switch for the tests of the old code: no skill, reference or config template names it.

The driver still holds the code of that path:

- the claims of chat workers in `flows` (`flow claim`, `flow release`, the restart count of a lost worker); the conductor keeps its own claim `driver` (`conductrec.LABEL`)
- `handoff.py` (`flow handoff`, `handoff.needed`) and the `WORKER NEEDED` line of `flowtext.py`
- the worker briefs of `recoverbrief.py` and the worker items of `recover.py` (the items that `recoverchat.py` gives to the chat stay)
- `AP route-agent` (`cli.py`) for the model of a worker subagent. [Side work in a routed subagent](20261213-autopilot-side-work-subagents.md) can use it: decide that item first
- the value `off` in `timing.driver_steps`, and the idle reason `driver_steps is off` of `simplestory.idle_reason` and `conductor.conduct`

The tests of that path set the key off in their own config with `autopilot_ready.driver_off` or a direct `driver_steps = off` write. Some subprocess tests that only read the flow file use `driver_off` too, because a subprocess cannot fake the conductor launch.

Found in Task 1 of Story 14 (plan `20261211-autopilot-story-14-rewrite-the-orchestrator-and-the-docs-and-turn-the-driver-on.md`).

## Acceptance criteria

- [ ] `timing.driver_steps` has no value `off`, or the function goes and each caller takes the driver path.
- [ ] The chat worker code above goes, with its tests. The claim `driver` of the conductor stays.
- [ ] Each test that calls `autopilot_ready.driver_off` is removed (a test of the old worker path) or starts no conductor in another way: a fake `conductlaunch.start` in process, or a test-only variable that the fence sets, as `AUTOPILOT_WATCHDOG=off` does.
- [ ] `AGENTS.md` no longer names the value `off`.

## Related work

- Story 14 of `docs/designs/completed/20261209-autopilot-ralphex-design-step.md`: the key on by default, the docs with no worker path
- [Restart a lost conductor in flow recover](20261210-autopilot-recover-lost-conductor.md): the restart action that replaces the worker restart
