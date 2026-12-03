---
worth: yes
added: 2026-12-02
finding_key: autopilot-task-line-after-all-done
priority: P3
---
# Do not post a task start when every task is already done

## Evidence

After every resume of the autopilot 2.0.0 run with all 126 checkboxes ticked (for example sessions `20261202-080045-run-f092`, `20261202-142000-run-9615`, `20261202-184044-run-c7df`), the chat got `▶ Task ?/17 started: ? · ... · steps 126/126`. The runner always starts a new process in the task phase; its agent finds no open box and prints `ALL_TASKS_DONE` within about 30 seconds, then the review starts. The driver still reports the section as a task start with no task number or title.

## Acceptance criteria

- [ ] When the plan has no open checkbox, a `task iteration` section posts `▶ All tasks done; checking the plan, then reviews` (or nothing), not `Task ?/N started: ?`.
- [ ] The `Task ?` form never appears in an update line; an unknown task is named as unknown in words.
- [ ] Tests: a task section with all boxes ticked gives the new line; a task section with open boxes keeps today's line.
