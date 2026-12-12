---
worth: yes
added: 2026-12-11
where: autopilot/README.md:7
finding_key: autopilot-readme-describes-workers
priority: P2
---
# Rewrite the body of the autopilot README for the driver

## Evidence

Story 14 of the epic `docs/designs/20261209-autopilot-ralphex-design-step.md` turned `driver_steps` on by default and rewrote the skills and the references. The plan of Story 14 removed only the README row of the story worker agent and left the rest of `autopilot/README.md` to Story 8.

But Story 8 adds only the version, "What Is New in 2.2.0" and the upgrade notes. The body of the README still describes the 2.1.0 worker model:

- the intro (line 7) and the diagram (lines 13 to 18): a SIMPLE worker, a design worker, story workers and a final worker;
- "The Orchestrator and Its Workers" (line 77): worker subagents, a worker that waits and hands off, a lost worker and its brief, 3 restarts of one story;
- the model row (line 253): `AP route-agent` before each worker start, not the routing of each decision model start;
- the gate diagram (line 719) and the rows of `flow claim`, `flow handoff` and `flow recover` (lines 553 to 561): the worker path.

A user who reads the README of 2.2.0 then expects subagents that no flow starts. Found in Task 8 of Story 14 (plan `20261211-autopilot-story-14-rewrite-the-orchestrator-and-the-docs-and-turn-the-driver-on.md`).

## Acceptance criteria

- [ ] The intro, the diagram and its **Note:** show the conductor: the chat starts the flow, watches `flow next`, shows the queue questions and the update lines, and takes the change requests.
- [ ] "The Orchestrator and Its Workers" describes the conductor, the decision model (`claude -p` or `codex exec`, routed at each start), the watchdog restart and `flow recover`, as `orchestrator.md` does.
- [ ] No README text names a design, story, final or SIMPLE worker, `WORKER NEEDED` or the handoff as the path of a flow.
- [ ] The gate diagram says `conductor` in place of `story worker`, as `preflight.md` does, and `ReadmeSetup.test_only_new_work_waits` of `tests/test_autopilot_setup_hosts.py` checks the new line.
- [ ] Do it in Story 8 with "What Is New in 2.2.0", or before it.

## Related work

- Story 8 of docs/designs/20261209-autopilot-ralphex-design-step.md: the release text of 2.2.0
- 20261211-autopilot-remove-the-worker-path-code.md: it removes the commands `flow claim` and `flow handoff` of the worker path
