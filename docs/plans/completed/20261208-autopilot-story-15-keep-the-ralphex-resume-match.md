# Keep the ralphex resume match in configs and restarts (story 15)

## Overview
Autopilot keeps every input of the ralphex session resume the same, and says when it cannot.

- `doctor` reports `session_resume` and warns about settings that break the resume.
- No autopilot move or commit takes `.ralphex/progress/` or `.ralphex/worktrees/`.
- A restart that changes the executor or the command logs `session not resumable: executor changed`.
- A restart changes no HEAD, plan, base ref or base commit.
- The docs explain the resume support for Claude and Codex.

No new config key. `doctor` only warns: the setup gate and `setup_case` do not change.

## Context
- Epic: `docs/designs/completed/20261206-autopilot-limit-recovery.md`, "Story 15". Stories 4 and 14 are merged.
- New module (below `autopilot/skills/autopilot/scripts/autopilot_driver/`): `resumematch.py`.
- Existing modules with small changes: `worktree.py`, `uncommitted.py`, `place.py`, `designstart.py`, `steps.py`, `publish.py`, `readiness.py`, `capabilities.py`, `doctor.py`, `ini.py`, `sessions.py`, `supervisor/core.py`.
- Docs: `autopilot/README.md`, `skills/autopilot/references/{limits,reviews,recovery,driver}.md`, `skills/autopilot-setup/SKILL.md`, `skills/autopilot-setup/references/{config-recipes,repo-config}.md`. Also the epic (Task 6).
- Code to reuse: `RUNNER_PROGRESS` and `session_changes` (`worktree.py`), `runner_has_plan_review` and `review_resume` (`capabilities.py`), `wrapper_problems` (`doctor.py`, already warns about a hand-written wrapper without the forward).
- ralphex session resume is released in `ralphex.windows` v1.7.0-windows.6 (ralphex pull request #24).
- ralphex also matches the base ref and the base commit (merge base of base ref and HEAD).

## Decisions

| Topic | Decision |
|---|---|
| Open question 23: how `doctor` detects session resume | `SESSION_RESUME_MIN = (1, 7, 0, 6)`, as `PLAN_REVIEW_MIN`. Values: `yes`, `no`, `unknown` (version not readable). |
| Where the new code goes | The settings check, the version check, the executor comparison and the log lines go to `resumematch.py`. Existing modules only call it. |
| Imports of `resumematch.py` | Only `common`, `ini` and `patterns`, so it sits below `capabilities` and `sessions`. It imports neither one. The callers pass the values of `executor_of`, `base_command` and `list_sessions` into its functions. |
| Where the path filter goes | One helper in `worktree.py`, next to `RUNNER_PROGRESS`. `session_changes` and `changed_files` stay in their modules. |
| Where the findings go | Warnings go to `warnings`. The model pin goes to a new `notes` list. Neither one blocks work. |
| Text of the model pin note | ralphex still sends a configured pin on a resume. It does not keep the model of the interrupted session. A resume runs on the model that the config and the router give at that time. |
| A resume adds the safety rules to an old plan | Keep it, because the safety rules come first. Log `exact resume lost: the plan got the safety rules`. |
| Watchdog, account switch, chat | They all restart through `AP resume`. No extra code. |
| Config change of the executor between a stop and a resume | Log the line. Do not force the old executor. |
| Base ref and base commit | A restart does no fetch, pull, rebase or merge of the base. The driver has no such call on a restart path today. A test and the docs keep this rule. |
| `design merge` while a story waits | It moves the epic branch forward. The merge base of the story does not change, so the match stays. |

## Development Approach
- **Testing approach**: Regular (code first, then tests).
- Complete each task fully before moving to the next.
- Other stories run in parallel on the same files. Put new code in `resumematch.py` where possible, and keep each change to an existing module small.
- New tests go to `tests/test_autopilot_resume_match.py`. It imports `tests/autopilot_fence.py`. Tests that start new work use `tests/autopilot_ready.py`.
- Follow "Autopilot Test Isolation" in `AGENTS.md`: temporary state, home and config folders, and `AUTOPILOT_LAUNCH_METHOD=popen`.
- Tests and smoke tests never change, write or delete the files that the flow works from.
- Never run `rm` on `$AUTOPILOT_STATE_DIR` or on a variable that the runner set.
- A test uses its own fresh `mktemp -d` path in a variable with a NEW name (for example `TMP_STATE`), inside ONE shell call.
- Never touch `~/.local/state/autopilot`, the plan files of a worktree or the worktree of another story. Never delete the folder you work from.
- Write nothing in the main checkout `/Users/svtlv/Projects/cc-stuff`. All files go to this worktree.
- Add no dependency on Orca or on one agent host.
- New tests pass on Windows, Linux and macOS, also with no Claude or Codex login on the machine.
- Keep new tests fast: call functions in the test process, and use few process or kill tests. The Windows CI job is near its time limit.
- Keep Python 3.9 and the standard library only.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**

## Implementation Steps

### Task 1: Keep the runner folders out of moves and commits

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/worktree.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/uncommitted.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/place.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/designstart.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/steps.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/publish.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/readiness.py`
- Modify: `tests/test_autopilot_taskcommit.py`, `tests/test_autopilot.py`
- Create: `tests/test_autopilot_resume_match.py`

Each place in the driver that stages, commits or moves files:

| Place | Git action | Risk now | Change |
|---|---|---|---|
| `place.copy_into_worktree` (`run --new-worktree`, `design start`) | file copy, `git rm` | takes each path of the wanted list | filter the list |
| `place.move_to_worktree`, commit step | `git add`, `git commit` of the whole index | takes runner files that are staged in a reused worktree | commit only its own staged paths |
| `designstart.commit_files` (`design start`) | `git add`, `git commit --only` | takes each path of its list | filter the list |
| `steps.commit_paths` (epic commits: backlog of `design publish`, story table of `design merge`) | `git add`, `git commit --only` | takes each path of its list | filter the list |
| `backlog.publish_backlog` (`publish`) | `git add`, `git commit --only` | none: `docs/backlog/` only | none |
| `epicmerge` merge | `git merge --no-ff <sha>` | none: takes only committed content of the story | none |
| `publish` push | `git push` | none, but the `uncommitted` list names runner files | filter that list |
| `worktree.restore_paths` | `git checkout`, `git rm --cached` | none: gets moved paths from a filtered list | none |
| `plancheck` supersede | `git rm <plan>` | none: the plan only | none |
| `uncommitted.resume_block` hint (the user runs it) | `git add -A`, `git commit` | takes runner files | exclude both folders, from the removed paths that `changed_files` reports |

Skill references: `config-recipes.md` adds named files, and `reconfigure.md` adds the changed files. No reference tells to run `git add -A`.

- [x] add one helper in `worktree.py`: `RUNNER_DIRS` (`.ralphex/progress/`, `.ralphex/worktrees/`) and a filter that removes these paths from a list
- [x] use this helper in `session_changes`, `changed_files`, `copy_into_worktree`, `commit_files`, `commit_paths`, `implementation_place` and the `uncommitted` list of `publish`; copy the rule to no other place
- [x] make the commit step of `move_to_worktree` commit only its own staged paths, as `commit_files` does; share the list of staged paths through `worktree.py`
- [x] make `changed_files` also return the runner paths that it removed (a third value); `uncommitted_work` keeps them as `runner`; update `readiness.py` and the tests that read two values
- [x] when `runner` is not empty (Git shows runner paths), make the hint of `resume_block` exclude both folders; when Git ignores them, keep the hint as it is (`git add` fails on an exclude of an ignored folder, so the hint excludes only the folders that Git shows, and `git add` does not name an ignored one)
- [x] write tests with no `.ralphex/.gitignore` and a `session-<stem>.json` file: `run --new-worktree` and `design start` neither move nor commit it, and the same for a folder in `.ralphex/worktrees/`
- [x] write tests: a staged runner file in a reused worktree stays out of the commit; `commit_paths` skips a runner path
- [x] write a test that splits the commit hint of `resume_block` with `shlex`, runs the Git calls with no shell, and finds no runner file in the commit
- [x] run `python3 -m unittest discover -s tests` - must pass before task 2

### Task 2: Report the session resume and its warnings in doctor

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/resumematch.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/doctor.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/capabilities.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/ini.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/place.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/core.py`
- Modify: `autopilot/skills/autopilot/references/driver.md`
- Modify: `tests/test_autopilot_resume_match.py`, `tests/test_autopilot.py`

- [x] create `resumematch.py` with `SESSION_RESUME_MIN` and `session_resume(version)`; it imports only `common`, `ini` and `patterns`
- [x] add it to the Code Layout table of `driver.md`, and to the diagram at a level below `capabilities`
- [x] make `doctor` report `cli.session_resume`; with `no`, warn that a restart repeats the interrupted step, and name v1.7.0-windows.6
- [x] add the settings check in `resumematch.py`; `doctor` passes the executor (`executor_of`) and the command name (`base_command`) into it. For the Claude executor, warn when `claude_command` is `agrouter` and `claude_args` has no `--` or does not start with `exec claude`. Warn also for `--no-session-persistence`, and for a `claude_command` other than `claude` or `agrouter`
- [x] warn when `use_worktree` is true. Add `is_true` in `ini.py` with the true values of ralphex (`true`, `1`, `t`, `y`, `yes`, `on`, any case), and use it also in `place.py` and `supervisor/core.py`
- [x] warn when the repository has `.ralphex/` but no `.ralphex/.gitignore`; say in the warning that ralphex writes the file on its next run (the file ignores itself, so a new clone or worktree has none before that run)
- [x] add `notes` to the report: one note for each phase key that pins a model (`opus`, `opus:high`; not `:` or `:high`)
- [x] keep the warning texts free of config values that can hold a secret
- [x] make `review_resume` use `session_resume`: from this version, a Codex round resumes with every `codex_command`, with one exception; correct the docstring about a restarted runner
- [x] the exception: when `parse_wrapper` shows `forwards` false, return `resumes` false with the reason that the wrapper does not forward the resume arguments; `review_resume` gets `repo` for this check (a command with the base name `codex` is the CLI itself, so it is not read as a wrapper)
- [x] write tests: old, new and unknown version; `review_resume` with a wrapper with and without the forward; one test for each warning and for the note; a test repository with all breaking settings shows `session_resume` and every warning, also the wrapper warning, with `setup_gate` unchanged
- [x] run the full test suite - must pass before task 3

### Task 3: Say when a restart cannot resume the session

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/resumematch.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/sessions.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/core.py`
- Modify: `tests/test_autopilot_resume_match.py`, `tests/test_autopilot.py`

- [x] record `runner_command` in `session.json` (the base name of the command of the executor) and add it to `SESSION_KEYS`
- [x] in `resumematch.py`, compare executor and command with the session before: the source of a `resume`, else the newest session of the same kind, folder and target that is not `done`; `sessions` passes the `list_sessions` result into it
- [x] compare the targets as resolved paths (each one against its session folder), because `cmd_run` stores the plan path as the user typed it (only a target that is a file; the text of a plan description stays as it is)
- [x] when they differ, log `session not resumable: executor changed` (kind `recovery`) with the old and new values; a session with no `runner_command` compares the executor only
- [x] log the same line at the Claude to Codex fallback of the supervisor
- [x] at this fallback, update `runner_command` in `session.json` together with `argv` and `executor`, so the next `resume` does not compare the old command
- [x] log `exact resume lost: the plan got the safety rules` when a `resume` adds the safety section
- [x] write tests: a new run with `-- --codex` after a stopped Claude run logs the line and the report shows it; the supervisor fallback logs it; a changed command logs it
- [x] write tests: after the supervisor fallback, `session.json` has the Codex `runner_command` and a `resume` logs no line; an earlier session with `./docs/...` matches a run with the absolute plan path
- [x] write a test: a plain `resume` after a new commit on the base branch logs neither line. It keeps the argv (with `--base-ref`), folder, plan bytes, branch, HEAD, base ref and merge base, and calls no `git fetch`, `pull`, `rebase` or `merge`
- [x] update the test of the safety rules to check the new line
- [x] run the full test suite - must pass before task 4

### Task 4: Keep the configs of setup resume-safe

**Files:**
- Modify: `autopilot/skills/autopilot-setup/references/config-recipes.md`
- Modify: `autopilot/skills/autopilot-setup/references/repo-config.md`
- Modify: `autopilot/skills/autopilot-setup/SKILL.md`
- Modify: `tests/test_autopilot_resume_match.py`

- [x] in `config-recipes.md`, add one table with each setting that the resume needs and why: `claude_command` and `claude_args` with `exec claude ... --`, the generated `codex_command`, `use_worktree` off, `wait_on_limit` set, `.ralphex/.gitignore`; correct the old text about review rounds
- [x] in the "Committing" command of `config-recipes.md`, remove `.ralphex/.gitignore`: it ignores itself, so `git add` reports an error; correct the text there and in step 6 of `repo-config.md` that tells to commit it (`.agrouter/.gitignore` ignores itself too, so it is removed from the command and the text in the same way)
- [x] in `repo-config.md` and `SKILL.md`, make setup show `cli.session_resume`, the `warnings` and the `notes` of `doctor` before and after it writes the files
- [x] `SKILL.md` has 2000 words now, so cut at least as many words as you add. Move these Stage 4 sentences to `repo-config.md`, which already holds most of this: "It asks, one at a time: ... and publish.", "It then writes the configs, ... offers the docs folders." and "Skip it with a note when not inside a Git repository." Keep the `classifier_key` sentence, because a test reads it
- [x] write tests: the configs of the three recipes (routed Claude, routed Codex, no router) give no resume warning and set `wait_on_limit`; `set-docs` keeps `exec claude` and `--` (before ralphex writes `.ralphex/.gitignore`, its warning is the only one)
- [x] run the full test suite - must pass before task 5

### Task 5: Verify acceptance criteria

- [x] check each "Done when" item of Story 15 against a test
- [x] search the driver and the skill files again for new `git add` and `git commit` places; each one follows the table of Task 1
- [x] run `python3 -m unittest discover -s tests`
- [x] run `python3 scripts/validate_plugins.py`, `claude plugin validate .` and `claude plugin validate ./autopilot`
- [x] check that each new code branch has a test (one test added: which earlier session a start compares with)

### Task 6: Update documentation

**Files:**
- Modify: `autopilot/README.md`
- Modify: `autopilot/skills/autopilot/references/limits.md`, `reviews.md`, `recovery.md`, `driver.md`
- Modify: `docs/designs/completed/20261206-autopilot-limit-recovery.md`

- [x] in `README.md` and `limits.md`, explain the resume for both hosts: the Claude path and the Codex path
- [x] in the same two files, list what autopilot keeps the same: plan path, folder, branch, executor, command, HEAD, plan content, base ref and base commit (merge base of base ref and HEAD)
- [x] list what loses the resume: executor change, plan edit, new HEAD, another base ref or base commit, account switch to another profile (until story 7), a change of the external review tool (for example `--external-review-tool=none`: ralphex then does not reuse the finished review phases, `pkg/processor/phase/finished.go`) (the docs say "the finished external review and the phases after it": ralphex v1.7.0-windows.6 still skips the earlier review phases)
- [x] in `limits.md`, say that the `-- --codex` fallback costs the exact resume; correct the text that a restart starts the review round again
- [x] in `recovery.md`, add the rule: no fetch, rebase or merge of the base before a restart; align `reviews.md` and `recovery.md` with the two log lines
- [x] in `driver.md`, add `cli.session_resume`, the resume warnings, `notes` and `runner_command`
- [x] in "Requirements" of `README.md`, name v1.7.0-windows.6 for the session resume
- [x] in section 7 of the epic, record the answer to question 23 in its row ("**Settled in the Story 15 plan:**" with the minimum version v1.7.0-windows.6 and `unknown`)
- [x] in the Story 15 text of the epic, correct "ralphex never pins a model on a resume": ralphex still sends a configured pin on a resume (also corrected in section 2 and in the decision log of the epic)
- [x] run the full test suite - must pass

## Post-Completion
- The installed runner on this machine is v1.7.0-windows.5. `doctor` then shows `session_resume: no` until an upgrade.
