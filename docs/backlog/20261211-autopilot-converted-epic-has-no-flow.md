---
worth: yes
added: 2026-12-11
where: autopilot/skills/autopilot/scripts/autopilot_driver/conductor.py:126
finding_key: autopilot-converted-epic-has-no-flow
priority: P3
---
# Let a flow start from an existing epic file, such as a converted svtlv design

## Evidence

`autopilot-design --convert <file>` adds the missing `**Depends on:**` and `**Done when:**` lines of an svtlv design and runs `AP design check` until `ready`. Before Story 14, the converted text was the first draft of the design worker: the worker then wrote the epic, asked the design-review question and ran `design start`.

Story 14 removed that self-writing path. The conductor now starts an epic only from a task: `conductor.design_sessions` takes only the sessions of mode `design` (`design create`), and the conductor starts its own `ralphex --design` session from the task of the flow. `AP design review FILE --flow ID` needs a flow that is not `pending`, and `flow start --kind complex` starts that conductor. So a converted epic has no path to the runner's design review, the design-review question and `design start`. `autopilot-design/SKILL.md` says that a converted epic starts no flow yet.

Found in Task 7 of Story 14 (plan `20261211-autopilot-story-14-rewrite-the-orchestrator-and-the-docs-and-turn-the-driver-on.md`).

## Acceptance criteria

- [ ] A flow can start from an existing epic file, for example `AP flow start --kind complex --design-file FILE`. Its conductor runs the runner's design review of the file (`design review`) in place of `design create`, then the design check, the design-review question and `design start`.
- [ ] `autopilot-design --convert` starts that flow after the conversion, and its text names the command.
- [ ] A test runs a converted svtlv example from the start of the flow to `design start` with a fake runner.

## Related work

- Open question 4 of `docs/designs/completed/20261209-autopilot-ralphex-design-step.md`: the driver never starts `design review` on its own; the user names the file.
