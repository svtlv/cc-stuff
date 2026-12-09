# Count a task as done only with its commit (Story 10)

## Overview

Today the supervisor treats ticked plan boxes as the end of a task. A queued `stop --after-task` then kills the runner before its commit, and `resume` skips the task.

This plan makes a task count as done only with its commit. It has four parts:

- A queued stop waits for the commit.
- A stop that still leaves uncommitted ticked work is reported, and `resume` refuses to skip that work.
- The `✓ Task N done` line needs a commit.
- A task section with no open box posts its own line, and `Task ?` never appears.

The plan also removes the two backlog items that this story fixes.

Source: "### Story 10" of `docs/designs/completed/20261206-autopilot-limit-recovery.md`.

## Context

- Files involved:
  - `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/progress.py` (`plan_progress`, `announce_step`, `track_progress`, `flush_done`, `emit_done`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/core.py` (`done_pending`, `safe_point`, `run`, `sleep_interruptible`: the `stopped` events)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/scan.py` (the section handler calls `flush_done(force=True)`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/events.py` (`event_line`: `task-done`, `task-start`, `stopped`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/common.py` (`WAKE_EVENTS`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/control.py` (`cmd_resume`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/place.py` (`plan_branch`)
  - `tests/test_autopilot_layout.py` (the `SUPERVISOR_METHODS` table must list every new method)
  - `tests/test_autopilot.py` (`test_milestones_report_each_task_with_its_model_and_commit`, `test_stop_after_task_then_resume_with_the_same_flow`: both assert the `✓ Task N/M done` line)
  - `autopilot/skills/autopilot/references/driver.md`, `control.md` and `monitoring.md`
  - `autopilot/skills/autopilot-run/SKILL.md` (the event response table)
  - `docs/backlog/` (two deletions, one new item)
- Related patterns:
  - Supervisor mixins by concern.
  - Helpers shared by modules are called through their module, so tests patch one name.
  - Python 3.9 compatible, standard library only.
  - Modules stay under 600 lines.
  - Git calls go through `common.run_quiet`.
- Dependencies: none. This story has no dependency on other stories.

## Development Approach

- **Testing approach**: Regular (code first, then tests). Tests go in a new file `tests/test_autopilot_taskcommit.py`. Each test uses its own `tempfile` repo and never touches the live state folder.
- **Hard rule for tests and smoke tests**: never change, write or delete the files the flow works from. Never run `rm` on `$AUTOPILOT_STATE_DIR`, on `/Users/svtlv/.local/state/autopilot` or on any variable the runner set. A smoke test uses its own fresh `mktemp -d` folder in a variable with a new name (for example `TMP_STATE`), inside one shell call. Never touch another story's worktree or plan files, and never delete the folder the run works in.
- Complete each task fully before moving to the next.
- Decisions made in this plan:
  - A pending task stays pending until its commit shows up. A later commit posts the real `✓ done` line.
  - Any new runner section header after the ticks also ends the wait, because the runner moved on. This covers the spec's "next `task iteration` section" and the last task, where a review section follows.
  - When a section header ends the wait with no commit, the supervisor removes the pending entry from `done_pending`. A later commit (for example a review fix) is then a plain `commit` line, never paired with the old task.
  - The waiting line is its own event kind, `task-waiting`. It is not `task-done` with no commit. It does not wake the chat; the real `task-done` line does. `all-tasks-done` wakes the chat, like `phase-start`.
  - "Uncommitted ticked work" means a task whose boxes are all ticked in the working copy of the plan but not all ticked in the plan at `HEAD`. A plan file that is not yet tracked at `HEAD` counts as having no ticked task at `HEAD`. The changed files come from `git status --porcelain`.
  - `resume` recomputes this from git, so it also works when the supervisor never wrote the `stopped` event. The supervisor does not store the result in `state`.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**

## Implementation Steps

### Task 1: Find uncommitted ticked work

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/uncommitted.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/progress.py`
- Create: `tests/test_autopilot_taskcommit.py`

- [x] add `locate_plan(meta, target)` to `uncommitted.py`. It holds the candidate logic now inline in `plan_progress`: the run worktree copy `.ralphex/worktrees/<plan_branch>/<rel>`, then the repo copy. It returns the absolute plan path
- [x] make `plan_progress` call `locate_plan`, with no change in behavior
- [x] add `finished_tasks(text)` (titles whose boxes are all ticked, the same `###` and checkbox grammar as `plan_progress`)
- [x] add `uncommitted_work(plan_path)`. Run every git call with `cwd` set to the plan folder (`plan_path.parent`), so it works in a run worktree and in the repo. Read the committed plan with `git show HEAD:./<plan name>`, the path form relative to that `cwd`
- [x] in `uncommitted_work`, compare the finished tasks of the working plan with those of the committed plan. When `git show` fails because the plan is not tracked at `HEAD`, but `git rev-parse --is-inside-work-tree` succeeds, use an empty committed plan. Then every finished task counts as uncommitted
- [x] `uncommitted_work` returns `{'tasks': [...], 'files': [...], 'dir': <repo top>}`. The files come from `git status --porcelain` in that `cwd`, and `dir` from `git rev-parse --show-toplevel`. It returns `None` when nothing is uncommitted, or when the folder is not in a git work tree
- [x] write tests with a real temp git repo: a ticked plan with no commit gives the task and files; after a commit gives `None`; a partly ticked task gives `None`; a plan outside git gives `None`; a new plan not yet tracked at `HEAD` with a ticked task gives that task; a plan in a nested worktree folder (`.ralphex/worktrees/<branch>/docs/plans/x.md`, made with `git worktree add`) gives the task and the worktree files
- [x] run project test suite - must pass before task 2

### Task 2: Make a queued stop wait for the commit

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/progress.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/scan.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/core.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/events.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/common.py`
- Modify: `tests/test_autopilot_layout.py`
- Modify: `tests/test_autopilot_taskcommit.py`

- [x] split the commit-less path out of `emit_done`. With no commit, the supervisor emits a `task-waiting` event, does not call `safe_point` and does not post `✓ done`. The line reads `… Task N/M: title: boxes ticked, waiting for the commit`
- [x] the waiting path writes no `done`, `minutes`, `did`, `changes` or `commit` field into `state['task_log']`. Only `emit_done` with a commit sets them, so `report.py` sees a task as done only with its commit
- [x] each `done_pending` entry gets a `waiting_posted` flag. `flush_done` keeps the pending task after one minute and posts the waiting line once, then sets the flag. A later commit pairs with it and posts the real `✓ Task N done` line. Then `safe_point` fires
- [x] the section handler in `scan.py` marks the pending tasks as `section_seen` instead of popping them. `track_progress` pairs commits first. Then it removes the pending tasks that saw a new section, posts the waiting line for each one whose flag is not set, and fires `safe_point`
- [x] guard `done_pending` against the two threads: `scan_line` (reader thread) and `track_progress` and `flush_done` (main thread) change the list only while they hold `state_lock`
- [x] at the end of an attempt, post the waiting line for each pending task whose flag is not set, and do not fire a stop. Then clear `done_pending`, so a pending task of a crashed attempt never pairs with the first commit of the next attempt
- [x] add a `report_stop` method in the progress mixin. It emits the `stopped` event with `after` and, from `uncommitted_work`, `uncommitted=True`, `files` and `tasks`. It does not write to `state`. Use it in `core.run` and in `sleep_interruptible`
- [x] `event_line` for `stopped` with `uncommitted` names the task and the files, and says to commit or discard the changes before `resume`
- [x] in `event_line`, remove the `no commit yet` text from the `task-done` branch (`events.py:238`): a `task-done` event always has a commit now. Add a `task-waiting` branch for the waiting line
- [x] do not add `task-waiting` to `WAKE_EVENTS` in `common.py`
- [x] add the new method names to `SUPERVISOR_METHODS` in `tests/test_autopilot_layout.py`
- [x] tests: a stop queued while boxes are ticked and no commit exists does not fire, even after the one-minute flush; the commit then fires it at once with the task label; a new section header without a commit fires it and removes the pending entry; a review-fix commit after that section gives a plain `commit` line, not a `task-done` line; the waiting line posts once only; a new attempt starts with an empty `done_pending`; the waiting path leaves `done`, `minutes`, `did` and `changes` out of `task_log`; a killed runner with ticked uncommitted work gives `stopped` with `uncommitted: true` and the files; a clean stop has no `uncommitted` key; the `done` line has a commit and the waiting line does not say `done`
- [x] re-run `test_milestones_report_each_task_with_its_model_and_commit` (line 616) and `test_stop_after_task_then_resume_with_the_same_flow` (line 688) in `tests/test_autopilot.py`. Both assert the `✓ Task N/M done` line
- [x] run project test suite - must pass before task 3

### Task 3: Make resume refuse to skip uncommitted work

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/control.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/uncommitted.py`
- Modify: `tests/test_autopilot_taskcommit.py`

- [x] add `resume_block(meta)` to `uncommitted.py`. It uses `locate_plan` and `uncommitted_work` and returns an error text or `None`. The text names the task, the files and the directory. It gives both ways out: commit (`git -C <dir> add -A && git -C <dir> commit`) or discard only the listed files (`git -C <dir> restore --staged --worktree -- <files>` for tracked files, and `git -C <dir> clean -f -- <files>` for untracked files). It never advises a discard of the whole directory or a repo-wide clean. It also says that `resume` skips a task whose boxes are ticked
- [x] call it in `cmd_resume` after the `session_active` check and before `refuse_launch`/`write_json(reported.json)`, so a refused resume changes no state, and `die()` with the text
- [x] tests: `resume` on a stopped run with ticked uncommitted work exits with an error that names the task, the files and both fixes, and starts no session; the discard advice lists only those files and has no `.` path and no `-d` flag; after a commit, `resume` starts; after the listed changes are discarded, `resume` starts
- [x] run project test suite - must pass before task 4

### Task 4: Say when all tasks are done and never print `Task ?`

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/progress.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/events.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/common.py`
- Modify: `tests/test_autopilot_taskcommit.py`

- [x] in `announce_step`, when the plan has boxes and none is open (`done == total`), emit an `all-tasks-done` event instead of `task-start`, and do not write a `task_log` entry. `event_line` prints `▶ All tasks done; checking the plan, then reviews`
- [x] add `all-tasks-done` to `WAKE_EVENTS` in `common.py`
- [x] in `event_line`, build the task label in one helper and replace the `task` and `title` lines (`events.py:225` and `227`). With a known number it gives `Task n/m` (or `Task n` when the count is unknown). Without a number it gives `An unknown task`, and a missing title gives `title unknown`. No line contains `Task ?` or a bare `?`. The `heartbeat`, `stalled` and `router-fallback` branches use the same `task` variable, so this one helper fixes them too
- [x] tests: a `task iteration` section on a plan with every box ticked gives the new line and no `task-start`; a section with open boxes keeps today's `task-start` line; an event with no task number and no title has no `?` in its line, for `task-start`, `heartbeat`, `stalled` and `router-fallback`
- [x] run project test suite - must pass before task 5

### Task 5: Update backlog and documentation

**Files:**
- Delete: `docs/backlog/20261202-autopilot-stop-after-task-before-commit.md`
- Delete: `docs/backlog/20261202-autopilot-task-line-after-all-done.md`
- Modify: `docs/backlog/README.md`
- Create: `docs/backlog/20261206-autopilot-restart-skips-uncommitted-task.md`
- Modify: `autopilot/skills/autopilot/references/driver.md`
- Modify: `autopilot/skills/autopilot/references/control.md`
- Modify: `autopilot/skills/autopilot/references/monitoring.md`
- Modify: `autopilot/skills/autopilot-run/SKILL.md`
- Modify: `autopilot/README.md` (only if it describes the stop or update lines)

- [x] delete the two backlog items and their README lines, then renumber the README list if it is numbered
- [x] add one backlog item in the same format as the other items (front matter `worth`, `added`, `finding_key`, `priority`; add its README line). The item is: after a runner crash (not a stop) the supervisor restarts the runner with a ticked task whose commit is missing, and the runner skips that task. The fix would reuse `uncommitted_work`. Do not fix it in this plan
- [x] update the `stop --after-task` and `resume` rows and the `stopped` event fields (`uncommitted`, `files`, `tasks`) in `references/driver.md`, and the "after this task" text in `references/control.md`. Mention the `waiting for the commit` line and the all-done line where the update lines are listed
- [x] add `task-waiting` and `all-tasks-done` to the event table in `references/monitoring.md` (near line 192): `task-waiting` starts with `…`, `all-tasks-done` with `▶`, no extra from the agent
- [x] add `task-waiting` and `all-tasks-done` to the response table in `autopilot-run/SKILL.md` (near line 163), in the "The line only." row
- [x] update `autopilot/README.md` if it describes the stop or update lines
- [x] update AGENTS.md only if an internal pattern changed (none expected)
- [x] grep the repo for the two deleted file names and fix any dangling reference
- [x] run project test suite - must pass before task 6

### Task 6: Verify acceptance criteria

- [x] run full test suite: `python3 -m unittest discover -s tests`
- [x] run `python3 scripts/validate_plugins.py`, `claude plugin validate .` and `claude plugin validate ./autopilot`
- [x] confirm the four "Done when" tests exist and pass: stop queued before the commit waits; stop after the commit fires at once; killed runner with uncommitted ticked work is reported; an all-done task section gives the new line
- [x] confirm no module in `autopilot_driver` is over 600 lines and `test_autopilot_layout.py` passes
