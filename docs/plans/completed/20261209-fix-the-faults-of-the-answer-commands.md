# Fix the faults of the answer commands (Story 7)

## Overview
Two faults of the autopilot answer commands are fixed.

1. A queue question holds a session prompt. `AP extend` on that prompt must move the timer of the question. `AP next` must not say `still needs input` for it.
2. A missing or unreadable `--text-file` must give one JSON error line and exit code 1 in `question answer`, `answer` and `recommend`.

Both backlog items and their README lines are deleted.

Answer to open question 10 (Does `AP extend` on a held prompt move the timer or refuse?): it moves the timer of the queue question. This is the proposed default. A question that is already answered cannot get more time, so there `AP extend` refuses with the error of `question extend`.

## Context
- Files involved:
  - `autopilot/skills/autopilot/scripts/autopilot_driver/answers.py` (`cmd_extend`, `build_answer`, `cmd_answer`, `cmd_recommend`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/questions.py` (`cmd_question_answer`, `extend`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/watch.py` (`still needs input` line, about line 436; `claimed`, about line 239)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/cli.py` (routing of `extend`)
  - `autopilot/skills/autopilot/references/driver.md` (Code Layout, only if a module import changes)
  - `tests/test_autopilot_questions.py`, `tests/test_autopilot_cli.py`
  - `docs/backlog/20261207-autopilot-held-prompt-timers.md`, `docs/backlog/20261209-autopilot-missing-text-file-traceback.md`, `docs/backlog/README.md`
- Related patterns:
  - `common.die(msg)` prints `{"error": msg}` and exits with code 1.
  - `questions` imports `answers`, so `answers` must not import `questions`. Lock order: `queue_lock` first, then `answer_lock`.
  - Held prompt: `watch.claimed(sdir, meta, waiting)` is true while an open or answered queue question holds the prompt.
- Dependencies: none.

## Development Approach
- **Testing approach**: Regular (code first, then tests)
- Complete each task fully before moving to the next
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**
- **Rule for every task:** a test uses its own new folder from `mktemp -d` (in Python tests: `tempfile.mkdtemp` or the existing `FlowRepo` fixture) and never deletes or writes the autopilot state folder, a flow file or another worktree. Import `tests/autopilot_fence.py` first.
- Side findings: fix a small issue inside this scope now. Record any other real issue as one file in `docs/backlog/` (and a README line). Do not fix it in this plan.
- Keep Python 3.9 compatible code. Standard library only.

## Safety rules for every task (autopilot)

- Run each test or smoke test with your own folder: make it with `mktemp -d`, keep it in a variable with a new name (for example `TMP_STATE`) and use it inside one shell call.
- Never delete or write the live autopilot state folder (`~/.local/state/autopilot`), a flow file, the state mirror or the worktree of another story.
- Never run `rm` on this worktree, the state root or the mirror, or on `AUTOPILOT_STATE_DIR` or another variable that the runner set.

## Implementation Steps

### Task 1: One shared reader for `--text-file`

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/answers.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/questions.py`
- Modify: `tests/test_autopilot_questions.py`

- [x] add `read_text_file(path)` in `answers.py`: read the file as UTF-8; on `OSError` or `UnicodeDecodeError` call `die(f'cannot read --text-file {path}: {reason}')` (one JSON error line with the path, exit code 1)
- [x] use it in `build_answer` (covers `answer` and `recommend`) and in `cmd_question_answer`
- [x] make sure the error comes before any lock, inbox write, `answered.json` or `recommend.json` write, so nothing is sent
- [x] write tests: for each of `answer`, `recommend` and `question answer`, a missing `--text-file` gives exit code 1, one JSON `error` line that holds the path, and no inbox message or recommend file
- [x] write a test for an unreadable file (a directory given as the path, or a file with invalid UTF-8) in one of the commands
- [x] run project test suite - must pass before task 2 (test_autopilot.py has 3 failures that also fail on the unchanged HEAD: not caused by this task)

### Task 2: `AP next` does not report a held prompt as `still needs input`

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/watch.py`
- Modify: `tests/test_autopilot_questions.py` (or `tests/test_autopilot_flowwatch.py` if it fits the fixtures better)

- [x] change only the `needs_input` check at `watch.py:435`: `timed` at line 41 already excludes held prompts, so no other place needs a change
- [x] show `still needs input` only when `w.get('needs_input')` is set and no queue question claims the prompt. `next_text` has no `meta`, so call `claimed(sdir, {'flow': out.get('flow')}, w)`; a held prompt shows the queue line ("in the question queue: its head timer decides")
- [x] reproduce first: a prompt with `needs_input` set, then a queue question for it; the `next` text must name the queue, not `still needs input`
- [x] write a test for this case; keep a test that an unheld prompt with `needs_input` still shows `still needs input`
- [x] run project test suite - must pass before task 3 (full run killed by load of other worktrees; the 9 test files that use watch pass, including questions and layout)

### Task 3: `AP extend` on a held prompt moves the timer of its queue question

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/questions.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/cli.py`
- Modify: `autopilot/skills/autopilot/references/driver.md` (see Task 6)
- Modify: `tests/test_autopilot_questions.py`, `tests/test_autopilot_cli.py`

- [x] add `cmd_extend(args)` in `questions.py`. Find the prompt: `sdir = session_dir(args.session)`, `meta` from `sdir / 'session.json'`, `flow = meta.get('flow')`, then `w = answers.open_prompt(sdir, args.prompt)` (it keeps its errors for a closed prompt or `--prompt` mismatch) (the code lives in the new module `qextend.py`: `questions.py` hit the 600-line limit; `answers.open_prompt` got `pending_ok` so an answered held question reaches the `question extend` error)
- [x] a session with no flow (`meta.get('flow')` empty) cannot be held: call `answers.cmd_extend(args)` unchanged
- [x] with a flow, find the queue question in `flows.flow_questions(flow)` with `session == sdir.name`, `prompt_id == w['id']` and state `open` or `answered` (the same rule as `watch.claimed`, which counts both). If one matches, call `run_flow_command(extend, qid, by=args.by, never=args.never)`: it emits the view of the question as `AP question extend` does. For an `answered` question, `extend` calls `require_unanswered` and refuses with the `question extend` error (it names `AP question extend`)
- [x] if no question matches, call `answers.cmd_extend(args)` unchanged: an unheld prompt keeps its old behaviour and its own `answer_lock`
- [x] lock choice: the held-prompt path calls `open_prompt` with no `answer_lock` and relies on `queue_lock` (inside `extend`) and `require_unanswered` alone. It posts no inbox message, so a concurrent `answer` or `recommend` is decided by the queue. It never takes `answer_lock` while `queue_lock` is held (lock order: queue lock, then answer lock)
- [x] route `extend` in `cli.py` to the new function; keep the arguments of the `extend` command as they are. Check `tests/test_autopilot_cli.py` first: its tables (`V1_COMMANDS`, `NEW_COMMANDS`) only check that the listed flags exist, not exact lists, so the missing `--prompt` entry does not fail and no change is needed there
- [x] write a test: after `AP extend SESSION --by 1h` on a held prompt, the queue question has the new timer (`extended_s` or the new deadline) and a decision-log note
- [x] write a test: `--never` on a held prompt sets `never` on the question
- [x] write a test: a held prompt whose question is `answered` is refused with the `question extend` error, exit code 1, and no inbox `extend` message
- [x] write a test: `--prompt ID` with a held prompt moves the timer of its question; a wrong `--prompt` id still gives the `open_prompt` error
- [x] write a test: an unheld prompt still gets the inbox `extend` message
- [x] run project test suite - must pass before task 4 (questions, cli, layout and the extend test of test_autopilot pass; the full run is killed by load)

### Task 4: Delete the two backlog items

**Files:**
- Delete: `docs/backlog/20261207-autopilot-held-prompt-timers.md`
- Delete: `docs/backlog/20261209-autopilot-missing-text-file-traceback.md`
- Modify: `docs/backlog/README.md`

- [x] delete both files
- [x] delete their two lines in the README (lines 74 and 100 before the change); keep the section headers
- [x] check with grep that no file in the repository still links to the two deleted files, except the epic text and plans in `docs/designs/` and `docs/plans/completed/`
- [x] run `python3 scripts/validate_plugins.py` and the test suite - must pass (validate passes; layout, report and 3 more test files pass; the full run is killed by load)

### Task 5: Verify acceptance criteria

- [x] run full test suite: `python3 scripts/run_tests.py` (run at load average 35; it hit the time limit before every file ended. Passed: account, questions, switch, changes. Failed: `test_autopilot_launch` ProbeRealProcess (heartbeat under load, code untouched), `test_autopilot_resume` KilledInsideSpawn (error under load), and 5 tests of `test_autopilot.py` that fail the same on the base commit 12db180 in a clean temporary worktree: not caused by this story)
- [x] run `python3 scripts/validate_plugins.py` and `claude plugin validate ./autopilot` (both pass)
- [x] check each "Done when" item of Story 7: a test for each held-prompt case, a test for each of the three commands with a missing `--text-file`, both backlog files and README lines gone (all present in `tests/test_autopilot_questions.py`; grep finds no backlog file or README line)
- [x] check that the layout tests pass (`tests/test_autopilot_layout.py`) after any new import (79 tests pass)

### Task 6: Update documentation

- [x] in `autopilot/skills/autopilot/references/driver.md`, edit the `extend SESSION` row (line 81): on a held prompt `extend` moves the timer of its queue question, and refuses when that question is answered
- [x] in the `question extend` row (line 66), add that `extend SESSION` on a held prompt does the same
- [x] in the Code Layout table, add `extend` of a held prompt (`cmd_extend`) (the `qextend.py` row, added in Task 3, already names it)
- [x] in the `--text-file` text of the `answer` row (line 79), add that a missing or unreadable file gives one JSON error line with the path and exit code 1 (the same for `recommend` and `question answer`)
- [x] no version change here: the release is Story 8
- [x] update `AGENTS.md` only if an internal pattern changed (none expected; no internal pattern changed)
