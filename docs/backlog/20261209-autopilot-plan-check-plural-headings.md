---
worth: later
added: 2026-12-09
where: autopilot/skills/autopilot/scripts/autopilot_driver/plancheck.py:23
finding_key: autopilot-plan-check-plural-headings
priority: P3
---
# Do not read a heading such as `## Tasks` as a task in the wrong format

## Evidence

`NEAR_TASK_RE` finds the headings that look like tasks but do not use `### Task N:`. It needs a word character after the keyword, so the `s` of a plural counts as a task number. `## Tasks`, `## Steps`, `## Milestones`, `## Phased rollout` and the title `# Task tracker` all match (seen on 2026-12-09).

A correct plan with such a heading then gets the verdict `warnings` with "headings look like tasks but are not `### Task N:` and will be skipped". The chat shows that warning to the user for no reason. The run is not blocked.

## Acceptance criteria

- [ ] The headings above give no warning in a plan with `### Task N:` sections.
- [ ] `## Task 1`, `### Step 1 - store`, `### Phase 2: wire it`, `### Задача 1: Хранилище` and `### Step1` still match.
- [ ] A test covers both lists.
