---
worth: yes
added: 2026-12-09
where: autopilot/skills/autopilot/scripts/autopilot_driver/events.py
finding_key: autopilot-design-session-headers
priority: P3
---
# Check the headers of a real design session against a real ralphex log

## Evidence

Story 2 of the design-step epic starts `--design` and `--design-review` as sessions of kind `plan`. The phase names, the model line and the progress text of these sessions assume that the runner prints the headers `plan iteration N` and `plan review round N`. The ralphex binary holds both strings, but no real log of a design session confirms them. The fake runner of `tests/test_autopilot.py` prints the headers that the test author chose, so no test proves this.

If the real runner prints other headers, the model line of a design session falls back to the wrong phase, or shows none.

## Acceptance criteria

- [ ] A real log of `ralphex --design` and `ralphex --design-review` is read (Story 3 reads these sessions anyway).
- [ ] The driver and the fake runner use the headers of that log, and the model line names `design_model`.

## Related work

- [Design step of the runner (epic)](../designs/20261209-autopilot-ralphex-design-step.md): Story 2 and Story 3.
