---
worth: later
added: 2026-12-06
where: autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/core.py:216
finding_key: autopilot-stop-with-ignored-sigint
priority: P3
---
# Stop the runner gracefully when SIGINT is ignored by the parent shell

## Evidence

A shell starts a background job (`cmd &`, `nohup cmd &`) with SIGINT ignored, and child processes inherit this. The graceful stop sends SIGINT first (`common.py`, `supervisor/core.py`). A runner that inherits the ignored signal does not stop and continues with the next task until the later signals.

Reproduced on 2026-12-06 in the test suite on macOS: with `trap '' INT` in the parent shell, `test_stop_after_task_then_resume_with_the_same_flow` and `test_flow_stop_after_the_task_keeps_the_queue_until_the_run_stops` fail, because task 2 runs. Without the trap both pass. The effect on a real ralphex run was not tested.

## Acceptance criteria

- [ ] The runner child starts with the default SIGINT action on macOS and Linux.
- [ ] The two stop tests pass when the parent shell ignores SIGINT.

## Related work

- None recorded.
