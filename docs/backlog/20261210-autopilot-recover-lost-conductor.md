---
worth: yes
added: 2026-12-10
where: autopilot/skills/autopilot/scripts/autopilot_driver/recover.py:124
finding_key: autopilot-recover-lost-conductor
priority: P2
---
# Restart a lost conductor in flow recover, not a chat design worker

## Evidence

`recover.Part.__init__` puts each active claim of a lapsed worker into `lost` and picks a new label with `new_label`. No `recover*` module names the conductor.

The conductor (Story 4) holds the claim of the label `driver` (`conductrec.LABEL`), stage `design` or `design-review`. When the conductor dies and its lease lapses, `flow recover` reads `driver` as a lost chat worker. It offers a new design worker (`driver-r1`, role `design`) for the chat to start.

The right action is a restart of the conductor (`conductlaunch.start(flow, 'user')`), which continues from `conductor.json`. The watchdog pass (`conductwatch`) also restarts a lost conductor. So a chat design worker from `flow recover` can run a second design session next to the restarted conductor.

With `driver_steps` off (the default until Story 14), no conductor runs, so no user sees this now. Found in Task 5 of Story 4 (plan `20261210-autopilot-story-4-let-the-driver-run-the-design-step.md`).

Story 11 removed the chat worker: `recover.conducted` (`conductrec.owns`) gives no item for a part of a flow that its conductor owns, only its `why`, and `handoff.needed` skips the label `driver`. A `refused` record names `conductor.log` and `AP flow conduct` in the `why`. What is left: `flow recover` gives no action that restarts a lost conductor, so only the watchdog restarts it.

## Acceptance criteria

- [ ] flow recover for a flow whose conductor.json is running or waiting with a dead pid gives one action that restarts the conductor (AP flow conduct, by user), not a chat worker.
- [ ] A flow with a done or stopped record, a quiet flow or driver_steps off keeps the present recovery.
- [ ] A test covers the lost conductor with a fake record and no real process.

## Related work

- Story 14 of docs/designs/completed/20261209-autopilot-ralphex-design-step.md: the watchdog restart becomes the only restart path
