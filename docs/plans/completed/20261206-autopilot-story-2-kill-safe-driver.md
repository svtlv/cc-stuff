# Make the driver state and operations kill-safe (Story 2)

## Overview

Story 2 of the epic `docs/designs/completed/20261206-autopilot-limit-recovery.md`. A kill at any moment (SIGKILL, reboot, power loss) of any autopilot process must leave no half state. A new run of the same command then continues at the step where the kill came and repeats no finished side effect.

The plan has four parts:

- Every state write is atomic and durable. Append-only logs survive a torn last line.
- A shared journal helper (`journal.py`) keeps step markers for each multi-step operation. Stories 6, 7 and 9 reuse it for the account switch, the session carry and the wake-up arming.
- Six operations get a journal: the file move of `run --new-worktree`, `publish`, `design start`, the story state changes, `design merge` and the delivery of a queue answer.
- A test-only crash hook (`AUTOPILOT_CRASH_AT=<point>`) and a kill matrix that kills the real CLI at every crash point.

Answers to the open questions of this story:

- **Q4, where the journals live.** Flow operations use `flows/<flow>/ops/<kind>[-<key>].json`. Session operations use `sessions/<id>/ops/<kind>[-<key>].json`. One case has neither: the file move of a `run --new-worktree` that has no flow starts before its session folder exists. It uses `<state>/ops/new-worktree-<hash of repo and plan>.json`. These paths are built-in defaults, not config keys.
- **Q5, folder fsync on Windows.** Skip it: Windows has no folder fsync. The file fsync and `os.replace` stay. On other systems a folder that cannot be opened for fsync is also skipped, not an error.

## Context

- Files involved:
  - `autopilot/skills/autopilot/scripts/autopilot_driver/common.py`: `write_json`, `log_decision`, `read_json`, `file_lock`, `run_quiet`. The crash hook and the durable helpers go here.
  - `autopilot_driver/supervisor/core.py`: `save` and `event` write `state.json` and `events.jsonl`. The supervisor modules that hold `process_inbox`, `deliver` and `send` handle the inbox (Task 8). `extract_draft` and `_shim` write session files (Task 1).
  - `autopilot_driver/answers.py`, `control.py`, `updates.py`: raw writes of inbox messages and update records.
  - `autopilot_driver/watch.py` (`events_since`) and `report.py` (`session_steps`, `read_decisions`): readers of the jsonl logs.
  - `autopilot_driver/place.py` (`prepare_worktree`, `restore_paths`) and `sessions.py` (`cmd_run`, `launch_session`): the file move of `run --new-worktree` and the `run --step` state change.
  - `autopilot_driver/publish.py` (`push_run`, `open_pr`, `open_pr_of`, `publish_backlog`) and `gitlock.py`: `publish`.
  - `autopilot_driver/steps.py` (`start_epic`, `open_step`, the merge functions, `publish_epic`) and `flows.py` (`set_step`, `record_step`).
  - `autopilot_driver/questions.py` (`settle`, `sweep`) and `answers.py` (`post_answer`): the delivery of a queue answer.
  - `autopilot/skills/autopilot/references/driver.md` and `recovery.md`.
  - `tests/test_autopilot_steps.py` (`EpicRepo` with a fake `gh` and a bare remote), `tests/test_autopilot_flows.py` (`FlowRepo`), `tests/test_autopilot_flowwatch.py` (patches `steps.merge_step`), `tests/test_autopilot_layout.py` (module size and layering rules).
- Related patterns:
  - Tests patch a name in the module that looks it up. Helpers that many modules share are called through their module (`common.run_quiet(...)`), so one patch reaches every caller.
  - Each module has 600 lines or fewer. `steps.py` has 594 and `flows.py` has 597. So the merge code moves out of `steps.py` in Task 3, and `flows.py` gets no new code.
  - The driver imports only the standard library. It parses as Python 3.9 (no `match`, no `X | Y` types).
  - The existing operations already skip some finished parts. `merge_locked` skips a merge that is already an ancestor. `push_branch` checks the remote sha. `open_pr` reuses an open GitHub pull request. The journal makes the step markers explicit and closes the gaps: a GitLab non-strict publish does not look up an open request, the `run --new-worktree` restore is lost after a kill, and an answer can be posted twice.
- Dependencies: none. Stories 4, 11, 12 and 13 depend on this story.
- Boundary with Story 4: Story 4 restarts a dead supervisor with its own state and re-queues an open prompt. This story covers the commands and the files. It also changes the order inside `process_inbox` (Task 8): the inbox message stays until the runner receipt is logged. Story 4 relies on that order.
- Token budget: journals and checks are plain code. They never call a model.
- Backlog: this story fixes no backlog item, so it deletes none. Record any other real issue found on the way as a new file in `docs/backlog/` with its line in `docs/backlog/README.md`. Do not fix it here.

## Development Approach

- **Testing approach**: Regular (code first, then tests). The kill matrix is the main test. It runs the real CLI in a subprocess with `AUTOPILOT_CRASH_AT`, so the process ends like a SIGKILL and its `finally` blocks do not run.
- Complete each task fully before the next.
- Crash points have the form `<kind>.<step>.before` (before the side effect) and `<kind>.<step>.done` (side effect done, marker not written), plus `<kind>.begin`, `<kind>.end` (before the journal is deleted) and `<kind>.closed` (after the journal is deleted, before the command returns). The journal derives them from the `STEPS` tuple of the operation, so the matrix lists every point.
- A second run reads the journal and checks each side effect (branch pushed, pull request exists, merge commit exists, answer reached the runner). It skips a step whose side effect is visible, then continues at the first open step.
- A journal is deleted when the operation ends. A visible result of an operation (a decision line, a flow record) carries a deterministic operation id (a hash of the kind, the key and the `params`). The step that writes it checks for that id first, so the evidence outlives the journal.
- A journal with marked steps is never discarded when the `params` change. The operation first reconciles it (Task 2), then the replacement is logged.
- Locks: each operation takes one operation lock (`journal.op_lock`) from its first lookup until `finish`. It takes `git_lock` only inside the operation lock, never the other way round. Task 2 holds the table.
- Test-only hooks: `AUTOPILOT_CRASH_AT` and `AUTOPILOT_LOCK_STALE` (the lock stale time in seconds, for the matrix). Add no config key and no user-facing environment variable.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**
- Python 3.9 compatible code. Tests run with `python3 -m unittest discover -s tests`.
- **HARD RULE (from the user): tests and smoke tests never change, write or delete the files the flow works from.** Never run `rm` on `$AUTOPILOT_STATE_DIR` or on any variable the runner set. A test or smoke test uses its own fresh `mktemp -d` path in a variable with a NEW name (for example `TMP_STATE`) inside ONE shell call, and sets `AUTOPILOT_STATE_DIR` only for its own child processes. Never touch `/Users/svtlv/.local/state/autopilot`, the plan files of the worktrees or the worktrees of other stories from a test.

## Implementation Steps

### Task 1: Durable atomic writes, torn-line readers, crash hook

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/common.py`
- Modify: `autopilot_driver/answers.py`, `autopilot_driver/control.py`, `autopilot_driver/updates.py`
- Modify: `autopilot_driver/supervisor/core.py`, `autopilot_driver/watch.py`, `autopilot_driver/report.py`
- Modify: the modules that hold `extract_draft` and `_shim`
- Create: `tests/test_autopilot_durable.py`
- Create (as built): `autopilot_driver/procinfo.py` (process start tokens and the child runner, split from `common.py` for its size)

- [x] add `common.crash_point(name)`. When `AUTOPILOT_CRASH_AT` equals `name`, flush stdout and end the process with `os._exit(137)`: no `finally`, no lock release, like SIGKILL
- [x] add `common.atomic_write(path, data)`: write a hidden temp file in the same folder, flush, `fsync`, `os.replace`, then `fsync` the folder. Use `F_FULLFSYNC` on macOS when it is available. Skip the folder fsync on Windows, and when the folder cannot be opened. Keep the Windows `PermissionError` retry of today's `write_json`. Put `crash_point('state-write.tmp')` after the durable temp file and `crash_point('state-write.renamed')` after the rename
- [x] add `common.make_dirs(path)`: create each missing level and `fsync` the parent folder of every new level (same skip rules as above). `atomic_write` and `append_jsonl` call it for their parent folder. Use it for every state folder that a command creates (a new session folder, a flow folder, an `ops/` folder), so a power loss cannot remove a new folder whose files were synced
- [x] make `write_json` use `atomic_write`. Add `write_text_atomic` for the other state writes
- [x] add `common.append_jsonl(path, obj)`: take `file_lock` on `<log>.lock` (so repair and append never interleave between writers). Under the lock, open the log in binary mode and look at the tail. When the file does not end with a newline (a torn last line), truncate the file back to the last newline (or to zero), `fsync`, and only then write the new record with a single `write` in append mode, flush and `fsync`. The log never keeps a torn record in its middle. Make `log_decision` and the `events.jsonl` write in `SupervisorCore.event` use it
- [x] add `common.read_jsonl(path)`: read bytes, decode each line with `errors='replace'`, and yield every parsable dict. Skip a torn or bad line, also one that ends inside a UTF-8 character. Use it in `watch.events_since`, `report.session_steps` and `report.read_decisions`
- [x] replace the raw writes of state: the inbox messages in `answers.post_answer`, `cmd_skip_review`, `cmd_extend` and in `control.py` (a torn inbox file would lose its message), and `updates.py`. Write each inbox message through `atomic_write` under its final name. Do not touch the git-tracked files that `steps.py` writes into worktrees. The two table files of Task 7 are the only exception
- [x] audit every other write of a session file: `extract_draft` (both draft files) and `_shim` (the prompt and option files) move to `atomic_write`. Add a test that scans the driver modules for a raw `open(..., 'w')`, `write_text` or `mkdir` of a state path outside `common` and fails on any hit that is not on a short allow-list (the git-tracked worktree files)
- [x] `SupervisorCore.event`: append the event to `events.jsonl` first, then save `state.json`. Give each event a counter `seq` (stored in `state.json` as `last_seq`) if it has none. At start, when the last `seq` of `events.jsonl` is newer than `last_seq`, replay the missing events from the log into the 40-entry buffer in `state.json`. `watch.events_since` reads the log, so an event that a kill left out of the state is never lost
- [x] check `file_lock`: a lock file that a kill left empty or torn is taken over after the stale time. A lock whose saved PID is live but belongs to another process (a PID reused after a reboot) is also taken over: the lock file stores the PID and a process start token (`ps -o lstart= -p <pid>` on POSIX, the process creation time on Windows with the standard library only), and a live PID with another token is not the owner. When the token cannot be read, fall back to the PID check plus the stale time. Take the stale time from `AUTOPILOT_LOCK_STALE` when it is set (test-only)
- [x] add the `run_quiet` hook for children: when a call passes `label=<name>` and `AUTOPILOT_CRASH_AT` equals `proc.<name>.started`, call `os._exit(137)` right after the child starts, without waiting. The child keeps running like a child of a killed CLI. Call sites get their labels in Task 10
- [x] write tests: `atomic_write` keeps the old content when killed at `state-write.tmp`, and holds the new content after `state-write.renamed` (a subprocess run with the hook); no empty or torn state file is left; `read_jsonl` skips a torn last line, also one cut inside a multi-byte UTF-8 character; `append_jsonl` after a torn line truncates the fragment and the log has no bad line afterwards; two writers that append at the same time keep every record; `make_dirs` syncs the parent of each new level (a patched fsync records the calls); the folder fsync is skipped when `common.WINDOWS` is true (patched); an empty lock file is taken over; a lock with a live PID and a different start token is taken over; `SupervisorCore.event` killed between the append and the save replays the event into the state at the next start; `crash_point` does nothing without the variable
- [x] run the project test suite - must pass before Task 2

### Task 2: Shared journal helper and the kill-test harness

**Files:**
- Create: `autopilot_driver/journal.py` (imports only `common`; it sits just above `common` in the layering)
- Create: `tests/test_autopilot_kill.py` (the harness and its first tests)
- Modify: `tests/test_autopilot_layout.py` only if it lists modules

- [x] write `journal.py` with this contract:
  - `ops_dir(flow=None, sdir=None)` gives the folder. A flow gives `flows/<flow>/ops/`, a session gives `sessions/<id>/ops/`, neither gives `<state>/ops/`. It is created with `common.make_dirs`
  - `begin(folder, kind, key=None, params=None, steps=(), reconcile=None)` opens or resumes `<kind>[-<key>].json`. It resumes on equal `params`. When an older journal has other `params` and no marked step, it replaces it and records `superseded`. When it has marked steps, it calls `reconcile(old)` first. `reconcile` must settle every recorded effect (roll the operation forward, or log the effect so no fact is lost). Without a `reconcile` the call raises `PendingOperation` and changes nothing. It calls `crash_point(f'{kind}.begin')`
  - `Journal.step(name, do, check=None)`: return the stored data when the step is marked. Otherwise call `crash_point('<kind>.<name>.before')`. When `check()` returns data, the side effect is already there: store that data and skip `do`. Else run `do()`. Then call `crash_point('<kind>.<name>.done')` and write the marker with its JSON data, time and `how` (`ran` or `found`) through `atomic_write`. A `check` that cannot decide (a lookup error) raises: the step never runs `do` after an unclear check
  - `Journal.finish()`: call `crash_point('<kind>.end')`, delete the file and fsync the folder, then call `crash_point('<kind>.closed')`. The window after the delete is covered by the deterministic operation id (`Journal.op_id`, a hash of the kind, the key and the `params`): the step that writes a visible result checks for it, so a rerun after `.closed` logs no second decision
  - `Journal.resumed` tells the caller that it continued an older run
  - `op_lock(folder, kind, key=None)`: a context manager over `common.file_lock` on `<journal path>.lock`. It is held from the first lookup of the journal until `finish`
  - `open_ops(folder)` lists unfinished journals (Story 4 `flow recover` uses it)
  - `crash_points(kind, steps)` gives every point name for the matrix
  - A step name outside `steps` raises
- [x] lock rules (one table in `driver.md`, one test per row): the operation lock is taken first, `git_lock` second, and the publish lock inside them. The operation lock protects the journal from lookup to completion:

  | Operation | Operation lock | Also held |
  |---|---|---|
  | `run --new-worktree` | the `new-worktree` journal lock (flow or `<state>/ops/`) | `git_lock` for each git step |
  | single-run `publish` | `sessions/<id>/ops/publish.lock` | `git_lock` for the push |
  | story `publish` | `flows/<flow>/ops/publish-<sid>.lock` | the story publish lock |
  | `design start`, `design worktree` | the journal lock | `git_lock` |
  | `run --step` | `run-step-<sid>.lock`, until `mark-running` is marked (the launch no longer lets go of `git_lock` early and then records `running` with no lock) | `git_lock` for the git steps |
  | `design merge` | `merge-<sid>.lock` | `git_lock` and the story publish lock |
  | queue answer | `answer-<qid>.lock` | none |
- [x] write the harness in `tests/test_autopilot_kill.py`: `run_killed(args, point)` runs the real CLI with `AUTOPILOT_CRASH_AT` and `AUTOPILOT_LOCK_STALE=1` and asserts the exit code 137. `assert_state_sound(state_dir)` checks that every non-hidden `.json` file in the state folder parses and is not empty, and that every `.jsonl` file parses with no bad line (Task 1 repairs a torn tail at the next append, so a bad line is allowed only as the last line before the next run). It also reacquires every lock that the killed run held (`file_lock` with a short timeout, after the short stale time) and fails when one stays held. A `Matrix` helper runs: kill at a point, check soundness, run again with no kill, compare the end state with a twin run that had no kill. The matrix also covers the `.closed` point of every operation
- [x] write unit tests of the journal with a small test operation: resume after a kill at each of its points (a counter proves that no `do` runs twice); `check` skips a step whose effect is visible; a `check` that raises runs no `do`; changed `params` with no marked step replace the journal; changed `params` with a marked step call `reconcile` first and raise `PendingOperation` without it; a finished operation leaves no journal; a kill at `.closed` logs no second visible result (the `op_id` check); a step name outside `steps` raises; the declared `steps` equal the steps a full run marks; `op_lock` blocks a second holder and a killed holder's lock is reacquired
- [x] run the project test suite - must pass before Task 3

### Task 3: Make room in `steps.py`: move `design merge` to `epicmerge.py`

**Files:**
- Create: `autopilot_driver/epicmerge.py`
- Modify: `autopilot_driver/steps.py`, `autopilot_driver/cli.py`, `tests/test_autopilot_steps.py`, `tests/test_autopilot_flowwatch.py`

- [x] move `last_run`, `check_run`, `begin_merge`, `abort_leftover`, `merge_commit`, `update_epic_files`, `finish_merge`, `merge_step`, `merge_locked` and `cmd_design_merge` from `steps.py` to the new `epicmerge.py`. The new module imports the shared helpers (`git`, `git_ok`, `tail`, `is_ancestor`, `require_*`, `commit_paths`, `push_branch`, `read_text`, `write_text`, `NAV`) from `steps`. `steps.py` does not import `epicmerge`, so there is no cycle
- [x] point `cli.py` at `epicmerge.cmd_design_merge`. Change no behavior
- [x] update the patches in `tests/test_autopilot_steps.py` (`steps.merge_commit`, `steps.update_epic_files`, `steps.push_branch`, `steps.finish_merge`, `steps.merge_step`) to the module that looks the name up, `epicmerge`. Keep `steps.push_branch` where `start_epic` calls it
- [x] update `tests/test_autopilot_flowwatch.py`: it patches `steps.merge_step` and calls `steps.cmd_design_merge`. Change both to `epicmerge`. Search all of `tests/` for the other moved names (`steps.<moved name>`) and fix each hit
- [x] check that `steps.py` and every module is 600 lines or fewer, with room for Tasks 6 and 7
- [x] run the project test suite (every existing merge test passes unchanged in behavior) - must pass before Task 4

### Task 4: Journal the file move of `run --new-worktree` and its session launch

**Files:**
- Modify: `autopilot_driver/place.py` (`prepare_worktree`), `autopilot_driver/sessions.py` (`cmd_run`, `launch_session`)
- Create (as built): `autopilot_driver/runcmd.py` (`cmd_run` moved out of `sessions.py`); `place.prepare_worktree` became `move_to_worktree` with the journal steps
- Modify: `tests/test_autopilot_kill.py`

- [x] declare `STEPS = ('worktree', 'copy', 'commit', 'restore', 'reserve', 'launch')`. Open the journal before the first change: in the flow folder when a flow is given, else in `<state>/ops/`. Hold its operation lock from the first lookup (see the lock table). `params` are the repo, the plan, the branch and the worktree path
- [x] `cmd_run` reads the journal first, before it checks that the plan path exists. After `restore`, `restore_paths` has deleted the moved untracked plan from the source checkout on purpose, so the same command would fail the plan check. With an open journal (or a journal that is done but whose launch is not marked), `cmd_run` takes the plan from the worktree path that the journal stores (`plan_rel`) and goes on. Without a journal it keeps today's check and error
- [x] store the lists `copied`, `removed` and `moved`, and `plan_rel`, in the journal when the `copy` step ends. Compute them once, from the baseline, before anything changes
- [x] `worktree` step: `git worktree add`. `check`: the worktree of the branch exists at the target
- [x] `copy` step: copy and `git rm` the files. It is idempotent: it overwrites a file that differs
- [x] `commit` step: stage and commit. `check`: the copied paths are not dirty in the new worktree and the branch is ahead of its base
- [x] `restore` step: `restore_paths` on the stored `moved` list. A second run takes the list from the journal. Today it sees an existing worktree, returns `reused` with an empty `moved` list, and never gives the source checkout its files back
- [x] `reserve` step: choose the session id once and store it in the journal. `launch` step: add `sessions.launch_reserved(sid, ...)`, which Task 6 reuses. `launch_session` writes `session.json` before it starts the supervisor, so `check` tells three cases apart: no `session.json` for the reserved id (start a session with that id), a `session.json` but no registered supervisor (an incomplete launch: start only the supervisor for that id, create no second session), and a registered live supervisor (done: store it). Sessions with another id, also an older run on the same plan, never count
- [x] on a second run, a worktree that exists and has an open journal continues the journal. Without a journal it keeps today's `reused` result
- [x] add the crash-point matrix for `run --new-worktree` with a baseline of moved files. After every kill the second run (the same command, with the plan path gone from the source checkout after `restore`) reaches the same end state as a run with no kill: one worktree, one `add plan` commit, the moved files restored in the source checkout, and exactly one started session with one supervisor. Include a kill after the supervisor starts but before the CLI returns (`.launch.done`): the harness stops leaked supervisors at the end of each case
- [x] run the project test suite - must pass before Task 5

### Task 5: Journal `publish`

**Files:**
- Modify: `autopilot_driver/publish.py` (`push_run`, `open_pr`, `open_pr_of`, `publish_backlog`), `autopilot_driver/gitlock.py` only if needed
- Create (as built): `autopilot_driver/remotes.py` (remote URL, host and branch lookups, split from `publish.py` for its size)
- Modify: `tests/test_autopilot_kill.py`, `tests/test_autopilot_steps.py` (the fake `gh`)

- [x] declare `STEPS = ('backlog', 'prepare', 'push', 'record-push', 'pull-request', 'record')`. A story publish keeps its journal in `flows/<flow>/ops/publish-<sid>.json`. A publish of a single run keeps it in `sessions/<id>/ops/publish.json`. Open the journal before `publish_backlog`, so a kill after the backlog commit keeps its decision entry and result. `params` are the branch, the mode and the base. The tip of the branch is data, not a param: the journal stores the tip before the backlog step and the tip after it, and a rerun continues when the branch tip is one of the two. Any other tip goes to `reconcile` (Task 2). Hold the operation lock from the first lookup (see the lock table)
- [x] `backlog`: `publish_backlog`. `check`: the backlog commit of this operation is on the branch (`commit_paths` already makes that commit once). Store the tip after it
- [x] `prepare`: record `drop pr` in `flow.json` (story only; a no-op for a single run). `push`: `git push`. `check`: `remote_sha(...)` equals the recorded tip. `record-push`: store `published_sha` (story)
- [x] `open_pr_of` returns three outcomes, not `None` for two cases: found (the request), none (the lookup worked and no open request exists), and error (the lookup failed, so `open_pr_of` raises). The `pull-request` `check` calls it. An error stops the step with a clear message and creates no request. Use the lookup on GitLab too (today only a strict publish looks up an open GitLab request, so a rerun opens a second one)
- [x] `pull-request`: `open_pr`. When `check` finds an open request, reuse it through the same path as today's GitHub reuse: the strict base check (a request on another base is an error) and the promotion of a draft request to ready both stay
- [x] `record`: write the flow record and the decision line. The decision line carries `op_id`, and the step checks for it first, so a rerun, also one after the journal is gone, does not log twice. Store the pushed flag and the pull request in the journal data, so the resumed run emits the same result with `resumed: true`
- [x] extend the fake `gh` of `EpicRepo` with persistent request state (a JSON file in the temp folder): `pr create` stores the request, `pr view` and `pr list` read it, and a flag makes the lookup fail. Add a fake `glab` with the same behavior for the GitLab path
- [x] the end state after any kill and a second run: one push, one pull request, the same `flow.json` record, no `pr` of an older commit
- [x] add the crash-point matrix for a story publish and a single-run publish, on GitHub and on GitLab (persistent fake request state, bare remote): count the `git push` calls, the `gh pr create` and `glab` create calls and the decision lines. Add tests: a failed lookup creates no request; a reused request on another base fails in strict mode; a reused draft request is promoted
- [x] run the project test suite - must pass before Task 6

### Task 6: Journal `design start` and the story state changes

**Files:**
- Modify: `autopilot_driver/steps.py` (`start_epic`, `open_step`), `autopilot_driver/runcmd.py` (`cmd_run` with `--step`; it was in `sessions.py`)
- Modify: `tests/test_autopilot_kill.py`

- [x] `design start`: declare `STEPS = ('branch', 'files', 'commit', 'push', 'record')`, journal in `flows/<flow>/ops/design-start.json`, `params` the design revision. `branch`: owner config plus worktree. `files`: write the design and copy the configs. `commit`: `commit_paths`; `check` finds the commit already made. `push`: `check` is the remote sha. `record`: `set_design` and the `epic` record in `flow.json`, the marker that the epic started
- [x] `design worktree`: a journal `design-worktree-<sid>.json` with the steps `reserve` (queued to planning), `worktree` (`check` the worktree exists), `record`. A kill after the reservation leaves the story in `planning` with no worktree; the second run goes on. The failed-create path still queues the story again
- [x] `run --step`: a journal `run-step-<sid>.json` with the steps `reserve` (a session id reserved by this operation and stored), `launch` and `mark-running`. `launch` calls `sessions.launch_reserved` of Task 4 with the reserved id, so a rerun starts no second runner: it tells an incomplete launch (a `session.json` and no supervisor), a registered supervisor and an older run of the same story apart. The operation lock `run-step-<sid>` stays held until `mark-running` is marked; `git_lock` is taken inside it for the git steps only
- [x] `mark-running`: `set_step` appends a history line even when the state stays `running`, so a blind retry doubles it. `check` reads the flow record: when the story state is `running` and its session is the reserved id, the step is done and `set_step` is not called again. Test a kill after `set_step` and before the marker: the history has one `running` line
- [x] add the crash-point matrices for the three operations. The end state equals a run with no kill: one epic branch, one design commit, one push, one worktree, one session, the right story state
- [x] run the project test suite - must pass before Task 7

### Task 7: Journal `design merge`; crash points for `design publish`

**Files:**
- Modify: `autopilot_driver/epicmerge.py`, `autopilot_driver/steps.py` (`publish_epic`)
- Modify: `tests/test_autopilot_kill.py`, `tests/test_autopilot_steps.py`

- [x] declare `STEPS = ('begin', 'merge', 'table', 'push', 'done')`. The journal is `flows/<flow>/ops/merge-<sid>.json`. `params` are the story and the published sha. It runs inside the operation lock, `git_lock` and the story publish lock. `begin`: store `merging` with the published sha. `merge`: `merge_commit`. `check`: `is_ancestor`, so a second run makes no second merge commit
- [x] `table`: `update_epic_files` and the commit. The integration worktree is clean right after `merge_commit`, so a "nothing left to commit" check would skip the table and the backlog updates before either happens. `check` instead verifies the result: the table commit exists (the commit message carries a trailer `autopilot-merge: <sid>`, and `check` finds it after the merge commit), or the epic file holds the expected row of the story and the backlog item file is gone. Compare content, not `git status`
- [x] `update_epic_files` and `readme_add` rewrite files in place, so a kill during a write can leave a truncated file for the retry. Write both files with `write_text_atomic`, and build each new text from a verified baseline (`git show HEAD:<path>`), never from the working file. A retry rebuilds the same text
- [x] `push`: `check` is the remote sha. `done`: `finish_merge`. `check`: the story state is already `done` with this published sha, so `finish_merge` adds no second history line. Keep `abort_leftover` for a merge that a kill left open in the worktree
- [x] `merge_locked` returns at once for a story that is `done`. Read the pending journal of the story first: a kill after `finish_merge` and before the marker or the delete then completes the cleanup (marker, delete) and adds no history line
- [x] before any merge changes the integration worktree, settle pending integration work in the same lock: list `merge-*.json` with `open_ops` and roll each other story forward first (`settle_pending`). A second story then never renders the first story as `merging` in its table. Test this: kill story A at `merge.push.done`, run the merge of story B, and check that A is completed first and no table commit shows A as `merging`
- [x] keep the existing `retry` logic and its checks (`check_run`). The journal adds the markers and the crash points on top of them
- [x] `design publish` (the final pull request): add `crash_point` calls between its push and its pull request, with no journal. Its `push_branch` and `open_pr` already check the remote state. A test proves that a kill between them gives one push and one pull request
- [x] add the crash-point matrix for `design merge`, for a merge with and without a backlog item: one merge commit, one table commit, one push, state `done`, and no `MERGE_HEAD` left. Add a kill inside `update_epic_files` (a torn write): the retry ends with the same file as a run with no kill
- [x] run the project test suite - must pass before Task 8

### Task 8: Journal the delivery of a queue answer

**Files:**
- Modify: `autopilot_driver/questions.py` (`settle`, `sweep`), `autopilot_driver/answers.py` (`post_answer`)
- Create (as built): `autopilot_driver/delivery.py` (the answer journal, split from `questions.py` for its size)
- Modify: the supervisor modules that hold `process_inbox`, `deliver` and `send`
- Modify: `tests/test_autopilot_kill.py`, `tests/test_autopilot_questions.py`

- [x] declare `STEPS = ('post', 'log', 'accept', 'save')`. The journal is `flows/<flow>/ops/answer-<qid>.json`, `params` the question id. At `begin`, store the resolved answer: `qid`, the chosen option, `action`, `send` (the text), `summary` and `by`. A resumed run delivers this stored answer, not a new one. The first answer wins
- [x] define the runner receipt. Today `process_inbox` unlinks the message before `deliver` sends it, and `deliver` logs after it sends, so a kill in the gap loses or repeats the answer. `send` also hides write errors. New order: `send` reports failure (it returns false or raises, never hides it). `deliver` first appends a `sending` decision with the `qid`, then calls `send`, and after a good `send` appends the `answer` decision with the `qid`. This `answer` line is the receipt. Only then `process_inbox` unlinks the message. A failed `send` leaves the message in the inbox and logs the error. When the supervisor starts, a message whose `qid` already has an `answer` receipt is unlinked with no send. A `sending` line with no receipt is settled by the prompt state: when the prompt of that `qid` is still open, send again; when it is closed, the runner got the answer, so log the receipt with `how: found`
- [x] `post` (a session question): write the inbox message once under the name `answer-<qid>.json` (an atomic replace), carrying the stored answer, then write `answered.json`. `check`: the session `decisions.jsonl` has the `answer` receipt of this `qid`, or the message is already in the inbox. A rerun then posts no second message
- [x] `log` (a flow question): `flow_log`. `check`: `decisions.jsonl` has an entry with this `qid`. `accept`: `accept_design` for a design-review question. `accept_design` takes the stored choice (not a fixed choice `1`) and its `qid`. `check`: the design record already holds an approval with this `qid`, so the same approval is never applied twice. `save`: mark the question `answered` with its `delivered` record
- [x] a question that stays `open` after a kill is settled by the next `question answer`, `poll` or the deadline sweep. Each of them continues the journal. `sweep` resumes every pending answer journal (`open_ops` of kind `answer`) before it makes any stale check, and also for a question that has no deadline. A question with a pending journal is never marked stale
- [x] add the crash-point matrix: a session question and a flow question (a design-review question with approval). One inbox message, one logged answer, one approval, and the question ends `answered`. A different second answer does not replace the first
- [x] add tests for the inbox: a kill between `send` and the receipt, and between the receipt and the unlink, gives one delivered answer (the prompt state check); a `send` write error keeps the message and the question open; `sweep` settles a pending journal of a question with no deadline and one with a past deadline
- [x] run the project test suite - must pass before Task 9

### Task 9: Update documentation

**Files:**
- Modify: `autopilot/skills/autopilot/references/driver.md`, `autopilot/skills/autopilot/references/recovery.md`

- [x] `driver.md`: add a section "Kill safety" (written in ASD-STE100 style). It covers the durable write rule and the torn-line readers, the journal folders, the step markers and the rule "check the side effect, never repeat it", the lock table of Task 2, the runner receipt of Task 8, and the list of the journaled operations with their `STEPS`. Document `AUTOPILOT_CRASH_AT` and `AUTOPILOT_LOCK_STALE` as test-only hooks that the tests use, and not as user settings. Add a short guide for Stories 6, 7 and 9: how to use `journal.begin`, `step`, `op_lock` and `finish` for the account switch, the session carry and the wake-up arming
- [x] `driver.md`: add `journal.py` and `epicmerge.py` to the Code Layout diagram and the module table. Keep the rule that each line imports only from the lines below it. Update the `steps.py` and `common.py` rows
- [x] `recovery.md`: add a short note. After a kill, run the same command again: it reads its journal and continues at the first open step. Do not remove an `ops/` file by hand. Update the row that tells the user to make a WIP commit when a worktree exists: first check for pending recovery (an open journal in an `ops/` folder, or `flow recover` once Story 4 exists) and run the same command again. Make the WIP commit only when no journal is pending, because a change in the worktree can break a pending step
- [x] do not add the crash hook or the lock stale hook to any skill, to `--help` or to the config template. Add a test that checks that no `SKILL.md` and no config template names `AUTOPILOT_CRASH_AT` or `AUTOPILOT_LOCK_STALE`
- [x] record each real side finding as a file in `docs/backlog/` with its line in `docs/backlog/README.md`, and fix only small issues inside this scope
- [x] run the project test suite - must pass before Task 10

### Task 10: Verify acceptance criteria

- [x] label the child calls and add the tests of a kill during a subprocess. Git and PR children keep running after the CLI dies, so a kill at a step boundary is not enough. Pass `label=` to `run_quiet` at three call sites: `git worktree add` (`proc.worktree-add.started`), the supervisor launch (`proc.supervisor.started`) and `gh`/`glab` create (`proc.pr-create.started`). Add matrix cases that run the same command again in two ways: at once while the orphan child still runs (a slow fake `git` or `gh` on `PATH`), and after the child ended. Both must reach the end state of a run with no kill. Add a case for the inbox delivery: a kill inside `process_inbox` after the child supervisor sent the answer (Task 8). The harness reaps orphan children at the end of each case
- [x] run `python3 -m unittest discover -s tests`: all pass, and the kill matrix covers every crash point of the six operations (613 tests pass, 1 skipped; a matrix covers each of the seven journal kinds, plus the `proc.*`, `state-write.*` and `inbox.*` points)
- [x] check the "Done when" of the story: the kill matrix passes for every crash point, and `assert_state_sound` finds no empty or half-written state file after any kill. One push, one pull request, one merge and one delivered answer in each end state
- [x] run `python3 scripts/validate_plugins.py`, `claude plugin validate ./autopilot` and `claude plugin validate .`
- [x] run the layout tests: every module has 600 lines or fewer, every module parses as Python 3.9, and the imports are the standard library or the package (the stdlib import test needs Python 3.10+ and is skipped on the local 3.9; an equal check with the 3.9 stdlib path found no other import, and CI runs it on 3.13)
- [x] check that the repository has no configured linter. The layout and parse tests are the static check. Check test coverage of the new modules (`common` durable helpers, `journal`, the six operations) is 80% or more by the matrix tests (no linter is configured; coverage.py over the kill and durable tests, child processes included: journal 98%, epicmerge 90%, steps 88%, delivery 86%, place 84%, publish 82%, runcmd 81%, the common durable helpers 81%)
- [x] check that no new config key and no new user-facing environment variable exists

## Post-Completion

- The real `SIGKILL`, a reboot and a power loss are not run in CI. The matrix ends the CLI with `os._exit(137)`, which skips every `finally` block like a SIGKILL. A manual check on Windows (no folder fsync) belongs to the release story.
- Story 4 uses `journal.open_ops` for `flow recover`. Stories 6, 7 and 9 use the journal helper for their own operations.
