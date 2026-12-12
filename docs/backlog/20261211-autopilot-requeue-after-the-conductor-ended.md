---
worth: yes
added: 2026-12-11
where: autopilot/skills/autopilot/scripts/autopilot_driver/conductrec.py:245
finding_key: autopilot-requeue-after-the-conductor-ended
priority: P3
---
# Start the conductor again for a story that the user queues after the conductor ended

## Evidence

The conductor record of an epic becomes `done` when each story ended in `flow.json`: `done`, `failed`, or `blocked` with no merge conflict ("The Story Stages" in `driver.md`). A record in `conductrec.FINAL` never starts again.

The user can queue a failed story again with `AP design step <id> --flow <flow> --state queued`. After the record is `done`, nothing runs that story:

- the watchdog starts no conductor for a `done` record (`conductwatch.watch_pass`)
- `AP flow conduct --flow <flow>` prints `conductor: idle` for a `done` record
- `conductrec.owns` is false, so `flow recover` gives the items of the old worker path (`new-worker` and a worker brief) for the story. No chat starts a worker now: Story 14 removed that path from the docs.

Story 12 found the gap (a re-queued failed story after the conductor ended has no conductor). Story 14 turned the key `driver_steps` on by default, so each epic meets it now. `driver.md` names this item.

Found in Task 6 of Story 14 (plan `20261211-autopilot-story-14-rewrite-the-orchestrator-and-the-docs-and-turn-the-driver-on.md`).

## Acceptance criteria

- [ ] A story that goes back to `queued` while the conductor record is `done` opens the record again (`state: running`, the step `stories`) and starts the conductor, as `flow kind` does. Or `design step --state queued` refuses with a text that names the right command.
- [ ] The conductor starts the story at `worktree` with a new plan session, and runs the end stages and the epic step again: the epic pull request takes the new merge.
- [ ] `flow recover` for such a flow gives no worker item.
- [ ] `driver.md` ("The Story Stages") and `recovery.md` describe the path with no worker.
- [ ] A test queues a failed story again after the record is `done` and checks the new record and the start, with a fake `conductlaunch.start`.

## Related work

- [Remove the worker-path code of the driver](20261211-autopilot-remove-the-worker-path-code.md): the worker items that this flow still gets
- [Let the conductor continue a flow that `flow rebuild` made from the branches](20261211-autopilot-rebuild-has-no-conductor.md): the same missing start for a rebuilt flow
- [Check the worktree of a requeued story for an open merge](20261210-autopilot-requeue-open-merge.md)
