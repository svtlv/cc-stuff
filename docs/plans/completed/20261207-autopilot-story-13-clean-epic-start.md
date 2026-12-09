# Start the epic clean and guard story branches (Story 13)

## Overview

Story 13 of the epic `docs/designs/completed/20261206-autopilot-limit-recovery.md`. It depends on Story 2 (merged). It reuses the journals and the durable writes of Story 2.

```
source checkout ──design start──▶ epic/<slug> worktree ──▶ story worktrees ──merge──▶ removed
  (clean again)                      (flow files)

state root ──each write──▶ <git common dir>/autopilot-mirror/ ──restore──▶ state root
                                      │ mirror lost too
                                      └──▶ AP flow rebuild (from the branches)
```

**Note:** the flow files leave the source checkout and go to a flow worktree. The mirror protects the state. The Git branches protect the flow when the mirror is gone.

### Choices of this plan

| Topic | Choice |
|---|---|
| Test rule in runner prompts | The driver adds a fixed rules section to the plan file at each run launch. The plan context line asks the planner for it too (user answer). |
| Runner environment | `AUTOPILOT_STATE_DIR` is a throwaway folder in the system temp folder, not unset. Unset gives the live default folder. `AUTOPILOT_SESSION` is removed. The shims live in the throwaway folder, so `PATH` does not name the session folder. They hold the session folder in their own text. |
| Configs at `design start` | `.ralphex/config`, `.agrouter/config`, `.autopilot/config` and `.ralphex/scripts/` stay in the source checkout and are copied, as today. Story worktrees copy them from there. |
| `.ralphex/progress/` | No file move takes it. |
| Different base | A file stays when its committed version differs between the source checkout and the epic branch. The output names it. |
| Story branch with no owner mark | Refused, unless `flow.json` records it for this story. |
| Simple flow clean-up | New command `AP flow cleanup --flow ID`. The user merges that pull request outside autopilot. |
| `flow rebuild` with no owner mark | An optional `--epic epic/<slug>` names the branch. |
| Mirror in tests | Test-only variable `AUTOPILOT_MIRROR_FENCE`: the driver writes a mirror only into a Git folder below it. Only the mirror and kill tests turn the mirror on. |
| Open questions of section 7 | Section 7 has no row for Story 13. |

## Rules for every task

1. Tests and smoke tests never change, write or delete the files the flow works from. Never run `rm` on `AUTOPILOT_STATE_DIR` or on any variable that the runner set. To unset it is not enough: `/Users/svtlv/.local/state/autopilot` is the live default. A test uses its own fresh temp folder (`tempfile` in Python, `mktemp -d` in the shell) in a variable with a NEW name (for example `TMP_STATE`), inside ONE shell call.
2. Never touch `/Users/svtlv/.local/state/autopilot`, `/Users/svtlv/Projects/cc-stuff/.git/autopilot-mirror`, a plan file of another worktree or another story's worktree. Never delete the folder you work from. A kill test deletes only a temp state root and a temp repository that the same test made.
3. Write nothing in the master checkout `/Users/svtlv/Projects/cc-stuff`. Every file, also a backlog item, goes to this story worktree.
4. Autopilot must not depend on Orca: no feature or test needs the `orca` command, an `ORCA_*` variable or an Orca profile.
5. Tests pass on Ubuntu, Windows and macOS, with no Claude or Codex login and no network. Keep them fast: reuse the fixtures and prefer in-process calls to subprocesses. A test that starts a real supervisor sets `AUTOPILOT_LAUNCH_METHOD=popen`.
6. Code is Python 3.9, standard library only. No change to ralphex, agrouter or the config keys.
7. From Task 5 on, a shell command or smoke test that runs the driver sets `AUTOPILOT_MIRROR_FENCE` in the same shell call, to its own temp folder (`AUTOPILOT_MIRROR_FENCE="$TMP_STATE"`). Without it, the driver writes into the real mirror `/Users/svtlv/Projects/cc-stuff/.git/autopilot-mirror`, also with a temp state root.

## Context

- Driver package: `autopilot/skills/autopilot/scripts/autopilot_driver/` (paths below are short names from it).
- `steps.py`: `start_epic` commits only the design today. `open_step` reuses any branch with the story name.
- `place.py`: `worktree_plan`, `move_to_worktree`, `copy_into_worktree`. `worktree.py`: `session_changes`, `restore_paths`.
- `backlog.py`: `add_item`, `land_items`, `publish_backlog`. `epicmerge.py`: `MERGE_STEPS`.
- `common.py`: `atomic_write`, `append_jsonl`, `state_root`, `session_dir`. `flows.py`: `load_flow`, `edit_flow`.
- `supervisor/core.py`: `spawn`, `attempt`, `run`. `sessions.py`: `write_shims`, `launch_session`.
- Line limit of 600: `common.py` has 596, `flows.py` 595, `steps.py` 556. Move code out before you add code.
- A new module goes into the Code Layout diagram and table of `autopilot/skills/autopilot/references/driver.md` in the same task.
- Related test fixtures: `FlowRepo`, `EpicRepo`, the fake `gh` and `glab`, `KillCase`.
- Side findings: fix a small issue inside this scope now. Record any other real issue as one file in `docs/backlog/`. Read `CLAUDE.md` and `AGENTS.md` first.

## Development Approach

- **Testing approach**: Regular (code first, then tests)
- Complete each task fully before the next one
- **CRITICAL: every task MUST include new or updated tests**
- **CRITICAL: all tests must pass before the next task starts**
- Test command: `python3 -m unittest discover -s tests`

## Implementation Steps

### Task 1: Test-safety rule and a safe runner environment

**Files:**
- Modify: `layout.py`, `sessions.py`, `supervisor/core.py`, `control.py`, `cli.py`
- Modify: `autopilot/skills/autopilot/references/{orchestrator,worker,driver}.md`
- Modify: `tests/test_autopilot_launch.py` and the layout or rules tests

Test rules (key rules of "Rules for every task"):
- Never change, write or delete a file that the flow works from. Never `rm` `AUTOPILOT_STATE_DIR` or a variable that the runner set. To unset it is not enough.
- Use your own fresh temp folder: `tempfile`, or `mktemp -d` in a new variable such as `TMP_STATE`, in ONE shell call.
- Never touch `/Users/svtlv/.local/state/autopilot`, `/Users/svtlv/Projects/cc-stuff/.git/autopilot-mirror`, a plan of another worktree or another story's worktree. Never delete the folder you work from.
- Write nothing in `/Users/svtlv/Projects/cc-stuff`.
- No Orca, login or network. Fast tests for Ubuntu, Windows and macOS. Python 3.9, standard library only.
- Use temp folders only.

- [x] In `layout.py`, add the fixed section `## Safety rules for every task (autopilot)` and `ensure_safety_rules(plan)`. The text says: own `mktemp -d` folder, new variable name, one shell call; never delete or write the live state folder, a flow file, the mirror or another story's worktree; never `rm` the worktree, the state root or the mirror
- [x] The function puts the section before the first task header, with no checkboxes. It keeps the line ends and adds the section only once
- [x] Call it in `launch_session` for each `run` session (also on `resume`). Add one sentence to `context_block` that asks the planner for the rule
- [x] In `spawn`, make a new per-session temp folder. Set `AUTOPILOT_STATE_DIR` to its `state/` folder and remove `AUTOPILOT_SESSION`. Remove the temp folder when the supervisor ends
- [x] `spawn` writes the shims into `<temp folder>/bin` and puts that folder on `PATH`, not `<sdir>/bin`. Remove the `write_shims` call of the launch
- [x] `write_shims` writes the session folder into the `fzf` and `autopilot-editor` shims, and `cmd_shim` reads it from its argument
- [x] Put the same rule into the orchestrator brief and the worker brief
- [x] Tests: no value of the runner environment, also not `PATH`, holds the real state root or session folder (update the old `AUTOPILOT_SESSION` and `PATH` assertions); the shims work without those variables; the plan gets the section once and `check-plan` still accepts it; both briefs and the context line carry the rule
- [x] Run the test suite: it must pass

### Task 2: Refuse a story branch of another epic

**Files:**
- Modify: `steps.py`
- Modify: `tests/test_autopilot_steps.py`, `tests/test_autopilot_kill.py`

Test rules (key rules of "Rules for every task"):
- Never change, write or delete a file that the flow works from. Never `rm` `AUTOPILOT_STATE_DIR` or a variable that the runner set. To unset it is not enough.
- Use your own fresh temp folder: `tempfile`, or `mktemp -d` in a new variable such as `TMP_STATE`, in ONE shell call.
- Never touch `/Users/svtlv/.local/state/autopilot`, `/Users/svtlv/Projects/cc-stuff/.git/autopilot-mirror`, a plan of another worktree or another story's worktree. Never delete the folder you work from.
- Write nothing in `/Users/svtlv/Projects/cc-stuff`.
- No Orca, login or network. Fast tests for Ubuntu, Windows and macOS. Python 3.9, standard library only.
- Use temp repositories only.

- [x] `open_step` sets the owner mark (`owner_key`) on the story branch before it creates the branch, as `own_worktree` does for the epic branch
- [x] An existing branch is reused only when its owner is this flow, or `flow.json` records it for this story. Else raise `FlowError` that names the branch and the fix (delete or rename it)
- [x] The refusal changes nothing: the story goes back to `queued`
- [x] Tests: a branch of another epic is refused; the own branch is reused after a kill between the steps of `design worktree`
- [x] Run the test suite: it must pass

### Task 3: Keep flow files out of the base checkout

**Files:**
- Modify: `backlog.py`, `runcmd.py`, `place.py`, `report.py`
- Modify: `autopilot/skills/autopilot/references/{backlog,orchestrator,worker,report}.md`
- Modify: `tests/test_autopilot_backlog.py`, `tests/test_autopilot_report.py`

Test rules (key rules of "Rules for every task"):
- Never change, write or delete a file that the flow works from. Never `rm` `AUTOPILOT_STATE_DIR` or a variable that the runner set. To unset it is not enough.
- Use your own fresh temp folder: `tempfile`, or `mktemp -d` in a new variable such as `TMP_STATE`, in ONE shell call.
- Never touch `/Users/svtlv/.local/state/autopilot`, `/Users/svtlv/Projects/cc-stuff/.git/autopilot-mirror`, a plan of another worktree or another story's worktree. Never delete the folder you work from.
- Write nothing in `/Users/svtlv/Projects/cc-stuff`.
- No Orca, login or network. Fast tests for Ubuntu, Windows and macOS. Python 3.9, standard library only.
- Use temp repositories only.

- [x] Record the run worktree in `flow.json` (`run`: path, branch, base) in `run --new-worktree`
- [x] `backlog add --flow` in the base checkout (`flow.json` `repo`): refuse when the epic or run worktree exists, and name it in the error
- [x] Before that worktree exists, write the item to `<flow folder>/backlog/` with `common.write_text_atomic` and record it as `pending`. Do not change the README. A pending item is never `lost`
- [x] A simple flow that runs in this checkout writes there after its run starts, as today. A flow without `flow.json` does not change
- [x] `run --new-worktree` writes the pending items and their README lines into the new worktree, inside its one commit
- [x] `publish` of a run writes the pending items that are left before its backlog commit
- [x] `report` names each item that is still `pending`, and the folder `<flow folder>/backlog/` (a flow that ends with no run, or `publish --mode off`)
- [x] Update `backlog.md`, `orchestrator.md` and `worker.md` with the same rule
- [x] Tests: each place of the rule, the refusal text, the move of pending items by `run --new-worktree` and `publish`, and the pending items in the report
- [x] Run the test suite: it must pass

### Task 4: `design start` moves the flow changes to the epic branch

**Files:**
- Create: `designstart.py` (`start_epic`, `settle_start`, `cmd_design_start`, moved from `steps.py`)
- Modify: `steps.py`, `place.py`, `worktree.py`, `backlog.py`, `cli.py`, `flows.py`, `design.py`
- Modify: `autopilot/skills/autopilot/references/{driver,orchestrator}.md`, `autopilot/skills/autopilot-design/SKILL.md`
- Modify: `tests/test_autopilot_steps.py`, `tests/test_autopilot_kill.py`

Test rules (key rules of "Rules for every task"):
- Never change, write or delete a file that the flow works from. Never `rm` `AUTOPILOT_STATE_DIR` or a variable that the runner set. To unset it is not enough.
- Use your own fresh temp folder: `tempfile`, or `mktemp -d` in a new variable such as `TMP_STATE`, in ONE shell call.
- Never touch `/Users/svtlv/.local/state/autopilot`, `/Users/svtlv/Projects/cc-stuff/.git/autopilot-mirror`, a plan of another worktree or another story's worktree. Never delete the folder you work from.
- Write nothing in `/Users/svtlv/Projects/cc-stuff`.
- No Orca, login or network. Fast tests for Ubuntu, Windows and macOS. Python 3.9, standard library only.
- Use temp repositories and temp remotes only.

- [x] Move `blob_hash`, `design_rel` and `design_problem` to `design.py`, and import them in `flows.py`
- [x] Add the journal step `restore` after `commit`. Compute the move list once with `session_changes` and the flow `baseline`, and store it in the journal
- [x] When `flow.json` holds the epic already (the `record` step ran), compute no move list. A second `design start` then commits and pushes only the accepted design, as today. It commits, pushes and removes no other file of the source checkout
- [x] Take `REPO_CONFIGS` and `.ralphex/scripts/` out of the move and keep lists. They stay in the source checkout, `copy_configs` copies them as today, and the output lists them as `stayed`
- [x] `session_changes` skips `.ralphex/progress/`, so `design start` and `run --new-worktree` never move or commit it, also with no `.ralphex/.gitignore`
- [x] Different base: before the first copy, compare the committed version of each listed file in the source HEAD and in the epic branch HEAD. When they differ, and the epic version is not equal to the working file, do not copy or restore the file: list it as `stayed`. Store this result in the journal
- [x] For a `docs/backlog/README.md` that stays, add only the item lines with `readme_add`, so the epic branch loses no committed line
- [x] Use `copy_into_worktree` (also deletions), then render the design table, then write the pending and design-stage backlog items with their README lines
- [x] Make one commit with the epic. Run `git add` only on the copied and written files, as `move_to_worktree` does. `git rm` staged the deletions already, and `git add` of such a path fails (so `commit_paths` does not fit). Make no commit when nothing is staged. Then mark those items `merged` in the flow record
- [x] After the commit, `restore_paths` gives the source checkout the moved files as in HEAD. Files that had changes before the flow are copied and kept. No baseline (an old flow): move only the design, as today
- [x] Save the accepted bytes to `<flow folder>/accepted-design.md`. A second `design start` uses them when the source file is gone, or is back at its HEAD version
- [x] `restore_paths` also removes an empty `docs/designs/` folder. So resolve a missing design path against the flow `repo`, and do not stop at `src.parent.is_dir()`
- [x] The output and the flow decision log list `moved`, `removed`, `kept` and `stayed`
- [x] Tests: a clean source checkout; a kept file with changes from before the flow; a deleted file; a clean `git pull` after the final merge; the kill matrix with the new step
- [x] Tests: a second `design start` after the source file and its folder are gone; a user edit made after the first start stays, with no commit or push of it
- [x] Tests: a config that is new since the baseline stays, is not committed, and a later story worktree gets it; a `.ralphex/progress/` file with no `.gitignore` stays and is not committed
- [x] Tests: a different base keeps the committed `docs/backlog/README.md` lines of the epic branch, gets the new item lines and lists the file as `stayed`
- [x] Run the test suite: it must pass

### Task 5: Mirror the state in the Git folder and restore it

**Files:**
- Create: `mirror.py`, `tests/test_autopilot_mirror.py`, `tests/autopilot_fence.py`
- Modify: `common.py`, `journal.py`, `flows.py`, `worktree.py`, `sessions.py`, `flowwatch.py`, `cli.py`
- Modify: every `tests/test_autopilot*.py` (import the fence)
- Modify: `autopilot/skills/autopilot/references/{recovery,driver}.md`

Test rules (key rules of "Rules for every task"):
- Never change, write or delete a file that the flow works from. Never `rm` `AUTOPILOT_STATE_DIR` or a variable that the runner set. To unset it is not enough.
- Use your own fresh temp folder: `tempfile`, or `mktemp -d` in a new variable such as `TMP_STATE`, in ONE shell call.
- Never touch `/Users/svtlv/.local/state/autopilot`, `/Users/svtlv/Projects/cc-stuff/.git/autopilot-mirror`, a plan of another worktree or another story's worktree. Never delete the folder you work from.
- Write nothing in `/Users/svtlv/Projects/cc-stuff`.
- No Orca, login or network. Fast tests for Ubuntu, Windows and macOS. Python 3.9, standard library only.
- A shell command that runs the driver sets `AUTOPILOT_MIRROR_FENCE` to its own temp folder in the same call.
- Do the fence step FIRST, before any test run with mirror code. Never list or change the real mirror folder from a test.

- [x] Write the fence first: `tests/autopilot_fence.py` sets `AUTOPILOT_MIRROR_FENCE` to a new empty temp folder, so the mirror is off. Each autopilot test module imports it
- [x] Only the mirror and kill tests set the fence to the temp folder that holds their temp repository. This keeps the synced mirror writes out of the other tests
- [x] Free lines in `common.py` (move one self-contained block out, keep its names in `common`). Add the hooks after `atomic_write`, `append_jsonl`, the journal delete, and for a missing `flow.json` or session folder
- [x] No import cycle: the hooks are callbacks in `common` that do nothing by default. `mirror.py` imports `common` and registers its functions at import. `common` and `journal` never import `mirror`
- [x] `cli.py` imports `mirror`. Each driver process (a command, the supervisor, a shim) starts through `autopilot.py` and `cli`, so each one loads the callbacks
- [x] `mirror.py` mirrors to `<git common dir>/autopilot-mirror/`: flow folder (`flow.json`, `questions/`, `decisions.jsonl`, `backlog.json`, `ops/`, `seen.json`, `accepted-design.md`, `backlog/`) and session folder (`session.json`, `state.json`, `decisions.jsonl`, `ops/`). No leases, no locks
- [x] Find the Git common folder once for each flow or session folder, and cache it
- [x] A log line is appended to the mirror log, so a new short log never replaces the long one. A mirror error never fails the state write. A session folder that the driver removes on purpose leaves the mirror too
- [x] Restore under one lock: add only missing files, and a log that is shorter than its mirror. A flow restore also brings its sessions
- [x] `load_flow`, `edit_flow` (before its `is_file()` check), `flow_baseline` and `session_dir` restore. The trigger is a missing `flow.json` or `session.json`, not only a missing folder. Log one `recovery` decision, and `flow next` posts one update line once
- [x] Document the automatic restore in `recovery.md`
- [x] Tests: the mirrored files; restore after a deleted state root through `flow status`, `flow next` and a worker command; a finished journal does not come back; the fence blocks a Git folder outside it
- [x] Tests: `flow.json` alone is deleted, and `set_step` and `flow_baseline` still work; one `autopilot.py` process writes the mirror
- [x] Run the test suite: it must pass

### Task 6: The supervisor survives a lost state folder or worktree

**Files:**
- Create: `supervisor/survive.py`
- Modify: `supervisor/{__init__,core,attention}.py`, `events.py`
- Modify: `autopilot/skills/autopilot/references/{recovery,driver}.md`
- Modify: `tests/test_autopilot_mirror.py`, `tests/test_autopilot_layout.py`

Test rules (key rules of "Rules for every task"):
- Never change, write or delete a file that the flow works from. Never `rm` `AUTOPILOT_STATE_DIR` or a variable that the runner set. To unset it is not enough.
- Use your own fresh temp folder: `tempfile`, or `mktemp -d` in a new variable such as `TMP_STATE`, in ONE shell call.
- Never touch `/Users/svtlv/.local/state/autopilot`, `/Users/svtlv/Projects/cc-stuff/.git/autopilot-mirror`, a plan of another worktree or another story's worktree. Never delete the folder you work from.
- Write nothing in `/Users/svtlv/Projects/cc-stuff`.
- No Orca, login or network. Fast tests for Ubuntu, Windows and macOS. Python 3.9, standard library only.
- A shell command that runs the driver sets `AUTOPILOT_MIRROR_FENCE` to its own temp folder in the same call.
- The kill test deletes only the temp state root and temp repository that it made. Check the path before the delete.

- [x] In the run loop, check about once a second that `session.json` and the flow `flow.json` exist
- [x] On a loss: keep the runner alive, restore from the mirror, else write the session records from memory. Make `inbox/` again, and open `output.log` again. The shims are outside the state root (Task 1): write them again only when they are gone
- [x] Report one event with an update line. Stop the runner cleanly only when the folder cannot be written again
- [x] When the worktree is gone: report at once, stop the runner, set `failed`, log a `recovery` decision and start no new attempt
- [x] After the run ends, the supervisor leaves the worktree folder, so Windows can remove it
- [x] Add the new mixin `survive` and its methods to `SUPERVISOR_METHODS` in `tests/test_autopilot_layout.py`
- [x] Tests: a live fake run, delete the whole temp state root, the flow and the session come back, and the run ends `done` at the same task
- [x] Tests: the mirror is lost too (the supervisor reports and goes on); a removed temp worktree gives the report and no restart
- [x] Windows refuses these live deletes: the supervisor holds `output.log` and `supervisor.log` open, and the worktree is the working folder of live processes. Skip the live delete tests on Windows only
- [x] Tests for all systems: call the loss check in-process on a supervisor object with no live runner. Delete `session.json` and `flow.json` (no process holds them), and remove a temp worktree that no process uses
- [x] Run the test suite: it must pass

### Task 7: Remove story and run worktrees after the merge

**Files:**
- Create: `cleanup.py`
- Modify: `epicmerge.py`, `flows.py`, `publish.py`, `flowcmd.py`, `cli.py`, `report.py`
- Modify: `autopilot/skills/autopilot/references/{orchestrator,worker,driver,report}.md`
- Modify: `tests/test_autopilot_steps.py`, `tests/test_autopilot_kill.py`

Test rules (key rules of "Rules for every task"):
- Never change, write or delete a file that the flow works from. Never `rm` `AUTOPILOT_STATE_DIR` or a variable that the runner set. To unset it is not enough.
- Use your own fresh temp folder: `tempfile`, or `mktemp -d` in a new variable such as `TMP_STATE`, in ONE shell call.
- Never touch `/Users/svtlv/.local/state/autopilot`, `/Users/svtlv/Projects/cc-stuff/.git/autopilot-mirror`, a plan of another worktree or another story's worktree. Never delete the folder you work from.
- Write nothing in `/Users/svtlv/Projects/cc-stuff`.
- No Orca, login or network. Fast tests for Ubuntu, Windows and macOS. Python 3.9, standard library only.
- A shell command that runs the driver sets `AUTOPILOT_MIRROR_FENCE` to its own temp folder in the same call.
- Remove only temp worktrees and temp remote branches that the test made.

- [x] `cleanup.py` removes nothing when the worktree has changes or untracked files, or the remote branch tip is not merged. It reports them and logs a `recovery` decision. A config copy that is equal to the source file does not count: delete that copy first, because `git worktree remove` without `--force` refuses untracked files. It also removes nothing while a live session of the flow works in the worktree
- [x] Else: `git worktree remove` (no `--force`), `git push <remote> --delete`, then `git branch -d`. A refused `-d` keeps the branch with a `note` decision and no error
- [x] Add the merge step `cleanup` after `done`. A second `design merge` of a done story tries the clean-up again
- [x] Record `worktree_removed: true` in the step record and show it in `flow status`. `report` accepts a removed worktree
- [x] `publish` of a simple flow records the pull request in `flow.json`. `flow cleanup --flow ID` asks `gh` or `glab` if it is merged, then does the same removal for the run worktree
- [x] A squash or rebase merge leaves no ancestor. So `flow cleanup` also counts the remote branch as merged when the pull request is merged and its head SHA equals the remote tip (`headRefOid` of `gh`, `sha` of `glab`)
- [x] `worker.md` says: run `design merge` from the epic worktree. `orchestrator.md` says when to run `flow cleanup`
- [x] Tests: clean worktree and merged branches removed; refused `-d` kept; uncommitted file keeps the worktree; unmerged remote branch kept; simple flow open and merged; a squash-merged simple flow is removed, and a remote tip that moved after the merge stays; kill matrix with the new step
- [x] Run the test suite: it must pass

### Task 8: `AP flow rebuild`

**Files:**
- Create: `rebuild.py`
- Modify: `cli.py` (also `--epic` and `--base`), `autopilot/skills/autopilot/references/{recovery,driver}.md`
- Modify: `tests/test_autopilot_mirror.py`

Test rules (key rules of "Rules for every task"):
- Never change, write or delete a file that the flow works from. Never `rm` `AUTOPILOT_STATE_DIR` or a variable that the runner set. To unset it is not enough.
- Use your own fresh temp folder: `tempfile`, or `mktemp -d` in a new variable such as `TMP_STATE`, in ONE shell call.
- Never touch `/Users/svtlv/.local/state/autopilot`, `/Users/svtlv/Projects/cc-stuff/.git/autopilot-mirror`, a plan of another worktree or another story's worktree. Never delete the folder you work from.
- Write nothing in `/Users/svtlv/Projects/cc-stuff`.
- No Orca, login or network. Fast tests for Ubuntu, Windows and macOS. Python 3.9, standard library only.
- A shell command that runs the driver sets `AUTOPILOT_MIRROR_FENCE` to its own temp folder in the same call.
- Delete only the temp state root and temp mirror that the test made.

- [x] `flow rebuild --flow ID` restores from the mirror first, and stops when that works
- [x] Else find the `epic/<slug>` branch (owner mark, or `--epic`), refuse a branch of another live flow, take the owner mark and reuse or make the epic worktree
- [x] The base branch is `--base B`, else the branch of the main checkout. Refuse no branch or an `epic/` branch
- [x] Find the design on the epic branch: the file in `docs/designs/` with the slug of the branch that `<base>..epic/<slug>` changes
- [x] Start the flow with the same ID. Write `kind: complex`, `base_branch`, `design` and the steps (`set_design`), `stage: steps` and the `epic` record (`started`, `branch`, `slug`, `worktree`, `base`, `path`, `remote`, `host`, `title`; `remote` and `host` from `publish_access`). `require_epic`, `design merge` and `design publish` need them
- [x] Record the approval of the committed epic blob, and write its bytes to `accepted-design.md`. This blob holds the story table, so it differs from the first approved blob: say this in the `recovery` decision
- [x] Mark each story: `done` for a `Merge story N:` commit (`worktree_removed` when no worktree); `running` for a branch with a plan with ticked boxes; `planning` for a branch without them; else `queued`
- [x] Search the merge commits only in `git log --first-parent <base>..epic/<slug>`, so a merge of an earlier epic does not count
- [x] Look only at the plans that the story branch adds or changes since its fork from the epic branch, and at the uncommitted plans of its worktree. Include `docs/plans/completed/`
- [x] Reuse the story worktrees, set their owner marks and log one `recovery` decision with an update line
- [x] Document the command in `recovery.md`
- [x] Tests: state and mirror lost, the flow comes back from the branches; a merged story with deleted branches is `done`; a branch of another flow is refused
- [x] Tests: `design merge` and `design publish` work after a rebuild; a `Merge story 1:` commit of an earlier epic and an inherited completed plan do not change a story state
- [x] Run the test suite: it must pass

### Task 9: Verify acceptance criteria

**Files:**
- Delete: `docs/backlog/20261202-autopilot-design-source-file-cleanup.md`
- Delete: `docs/backlog/20261202-autopilot-stale-story-branch-reuse.md`
- Delete: `docs/backlog/20261206-autopilot-runner-deletes-state-root.md`
- Modify: `docs/backlog/README.md`

Test rules (key rules of "Rules for every task"):
- Never change, write or delete a file that the flow works from. Never `rm` `AUTOPILOT_STATE_DIR` or a variable that the runner set. To unset it is not enough.
- Use your own fresh temp folder: `tempfile`, or `mktemp -d` in a new variable such as `TMP_STATE`, in ONE shell call.
- Never touch `/Users/svtlv/.local/state/autopilot`, `/Users/svtlv/Projects/cc-stuff/.git/autopilot-mirror`, a plan of another worktree or another story's worktree. Never delete the folder you work from.
- Write nothing in `/Users/svtlv/Projects/cc-stuff`.
- No Orca, login or network. Fast tests for Ubuntu, Windows and macOS. Python 3.9, standard library only.
- A shell command that runs the driver sets `AUTOPILOT_MIRROR_FENCE` to its own temp folder in the same call.
- A missing test that you add obeys the same rules.

- [x] Check each bullet and the "Done when" of "### Story 13" in the epic against the code and the tests. Add a missing test
- [x] Delete the three backlog files and their lines in `docs/backlog/README.md`, with correct list numbers
- [x] Run `python3 -m unittest discover -s tests`
- [x] Run `python3 scripts/validate_plugins.py`
- [x] Time the new tests (`python3 -m unittest -v` with `--durations 20` where Python has it) and make slow ones faster. Do not check out or run `master` for this

### Task 10: Update documentation

- [x] Update `autopilot/README.md`: the clean epic start, the worktree clean-up, the mirror, `flow rebuild` and `flow cleanup`
- [x] Check that `driver.md`, `recovery.md`, `orchestrator.md`, `worker.md` and `backlog.md` agree
- [x] Update `AGENTS.md` ("Autopilot Test Isolation") with `AUTOPILOT_MIRROR_FENCE`
- [x] Run the test suite: it must pass
