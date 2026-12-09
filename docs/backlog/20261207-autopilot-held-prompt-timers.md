---
worth: later
added: 2026-12-07
where: autopilot/skills/autopilot/scripts/autopilot_driver/answers.py:191
finding_key: autopilot-held-prompt-timers
priority: P3
---
# Keep the prompt timer and its queue question together

## Evidence

The Story 12 worker reported two small findings from the code review of 2026-12-07 and left them open. They were not reproduced again for this item.

- A queue question holds a prompt, and its own timer decides. `AP extend` on that prompt does not change the timer of the queue question, so the question can be answered before the extended time.
- `AP next` can say `still needs input` (`watch.py:344`) for a prompt that a later question already holds.

The value is not decided: both cases need a manual `extend`, or a second question for one prompt.

## Acceptance criteria

- [ ] `AP extend` on a held prompt moves the timer of its queue question, or refuses and names `AP question extend`.
- [ ] `AP next` does not report a held prompt as `still needs input`.

## Related work

- [PR #12](https://github.com/svtlv/cc-stuff/pull/12), Story 12 of the epic.
