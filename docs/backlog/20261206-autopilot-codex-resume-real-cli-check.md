---
worth: yes
added: 2026-12-06
finding_key: autopilot-codex-resume-real-cli-check
priority: P3
---
# Check a Codex session resume through the wrapper with the real CLIs

## Evidence

Story 14 carried Codex session resumes through the generated wrappers. Its tests use a fake `agrouter` and a fake `codex`. The real check (`AP probe codex-resume`) did not run: on 2026-12-06 the Codex subscription quota was exhausted, and the probe stopped before the first session (`agrouter: routing skipped: codex subscription quota exhausted`). The tools were codex 0.174.0 and agrouter v1.0.2.

## Acceptance criteria

- [ ] `AP probe codex-resume` with the real `codex` and `agrouter` prints `same_session: true`.
- [ ] If agrouter puts its own flags where `codex exec resume` refuses them, the wrapper is fixed, or the problem is written down for agrouter.
- [ ] The "Real-CLI check: not verified yet" paragraph in `autopilot/skills/autopilot-setup/references/config-recipes.md` and the Limitations line in `autopilot/README.md` name the checked versions instead.

## Related work

- Plan `docs/plans/20261206-autopilot-story-14-carry-codex-session-resumes-through-the-generated-wrappers.md` (the open "Done when" item).
