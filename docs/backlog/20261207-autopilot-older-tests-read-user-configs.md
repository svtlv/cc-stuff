---
worth: yes
added: 2026-12-07
where: tests/test_autopilot_restore.py
finding_key: autopilot-older-tests-read-user-configs
priority: P3
---
# Keep the older autopilot tests away from the configs of the user

## Evidence

A traced run of the full suite (2026-12-07, macOS) showed that older tests open the global configs of the person who runs them: `~/.config/ralphex`, `~/.config/agrouter`, `~/.config/autopilot` and `~/.codex/config.toml`. Examples are `test_autopilot_restore.py`, `test_autopilot_taskcommit.py`, `test_autopilot_questions.py` and some classes of `test_autopilot.py`. So a user config can change a test result. The tests of Story 20 set their own folders.

Since Story 18, `tests/autopilot_fence.py` gives each autopilot test module a temporary home. A set `RALPHEX_CONFIG_DIR`, `AGROUTER_CONFIG_DIR` or `AUTOPILOT_CONFIG` of the person still reaches the older tests. No traced run was made after that change.

## Acceptance criteria

- [ ] Each autopilot test module sets its own `HOME`, `USERPROFILE`, `AGROUTER_CONFIG_DIR`, `RALPHEX_CONFIG_DIR`, `AUTOPILOT_CONFIG` and `CODEX_HOME`, for example through `tests/autopilot_fence.py`.
- [ ] A traced run of the full suite opens no config below the real home folder.

## Related work

- Task 25 of the Story 20 plan found this.
