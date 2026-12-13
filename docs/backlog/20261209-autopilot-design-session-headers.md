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

## Findings

- 2026-12-10, Story 3 (`docs/plans/20261210-autopilot-story-3-read-the-prompts-and-the-result-of-the-design-session.md`): the ralphex source of tag `v1.7.0-windows.8` confirms both headers. `--design` runs the plan creation phase (`pkg/processor/runner.go` `runDesign`), which prints `plan iteration N` for each iteration (`pkg/processor/phase/plan_creation.go`, `status.NewPlanIterationSection` of `pkg/status/section.go`). The review of both design modes prints `plan review round N` (`plan_review_phase.go`, a generic section). `--design-review` prints no `plan iteration N`.
- The `FAKE` runner of `tests/test_autopilot.py` (`FAKE_MODE=design`) now prints these headers in the order of `runDesign`. The `DesignContract` tests run it under a real supervisor.
- The chat line of a phase names the design: `▶ Designing: plan iteration 1` and `▶ Design review: plan review round 1`. The phase itself stays `planning` and `plan review`, because the model chain (`design_model`) reads it.
- The source is not a log. The item stays open until a real log of `ralphex --design` and `ralphex --design-review` confirms the headers.

## Acceptance criteria

- [ ] A real log of `ralphex --design` and `ralphex --design-review` is read (Story 3 reads these sessions anyway).
- [ ] The driver and the fake runner use the headers of that log, and the model line names `design_model`.

## Related work

- [Design step of the runner (epic)](../designs/completed/20261209-autopilot-ralphex-design-step.md): Story 2 and Story 3.
