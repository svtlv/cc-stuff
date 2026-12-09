# Story 4 — Resume every autopilot process at its exact step

## Overview

A supervisor that starts again for a LOST session restores its own state: an open limit wait, a queued after-task stop, the open prompt with its question id and the restart counters. It starts the runner again with the same argv, folder, plan, flow and step. Ralphex resumes itself; autopilot never reads its files. `AP resume` also accepts a plan session. A new command `AP flow recover --flow <flow>` gives one exact action for each lost worker, lost or stopped session and unfinished journal.

Open question #8 (settled here): a restored limit wait keeps its old retry time when that time is still in the future. The supervisor waits only the rest. When the time has passed, the supervisor starts the runner at once and ralphex waits in place. A limit that ralphex handles (`handled_by: ralphex`) restores only the record; ralphex keeps its own wait.

Restore applies only to a LOST session: its status is not an end status (`running`, `restarting`, `starting` or `waiting`, not `done`, `failed` or `stopped`) and its supervisor pid is dead. This is the rule of `watch.py` and `common.session_active`. A session that ended as `stopped` or `failed` resumes with fresh counters, no `stop_after` and no limit wait. A carried `stop_after` would stop the new run at once. A spent restart counter would fail the new run at once.

## Context

- Files involved (under `autopilot/skills/autopilot/scripts/autopilot_driver/`):
  - `supervisor/core.py` (state load, `attempt`, `run`), `supervisor/limits.py`, `supervisor/prompts.py`, new `supervisor/restore.py`
  - `control.py` (`cmd_resume`, `stop_session`, `resume_extra`), `sessions.py` (`launch_session`, `start_session`)
  - `delivery.py` and `questions.py` (`open_prompt_of`, `sweep`, queue records), `journal.py` (resume operation), `flows.py` (`record_step`)
  - `common.py` (`pid_alive`, `kill_tree`), `procinfo.py` (`process_token`; `process_command` moves here), `probe.py`, `uncommitted.py` (`resume_block`), `flows.py`, `flowwatch.py`, `waiting.py`, `cli.py`
  - new `recover.py` (the `flow recover` logic)
  - references: `recovery.md`, `orchestrator.md`, `control.md`, `worker.md`, `driver.md`, `autopilot/README.md`; open-questions table, row 8, in `docs/designs/completed/20261206-autopilot-limit-recovery.md`
- Related patterns: Story 2 journals (`journal.begin`, `op_lock`, `crash_points`, `AUTOPILOT_CRASH_AT`); kill matrix in `tests/test_autopilot_kill.py`; fake runner in `tests/test_autopilot.py`; `common.atomic_write` / `write_json` for all state writes.
- Dependencies: Story 2 (merged). No ralphex or agrouter change.
- Rules from AGENTS.md: Python 3.9 compatible; standard library only; a new `autopilot_driver` module goes in the Code Layout diagram and table of `driver.md`; tests use their own temp state folder and `AUTOPILOT_LAUNCH_METHOD=popen`.

## Development Approach

- **Testing approach**: Regular (code first, then tests) for each task.
- Complete each task fully before moving to the next.
- Recovery never changes the run folder before a resume: no commit, rebase or plan edit. A change that must come first is logged as `exact resume lost: <reason>`.
- **Cross-platform tests**: every test must pass on Windows, Ubuntu and macOS CI, and on a machine with no Claude or Codex login and no such CLI.
  - Fake the runner and the CLIs. Start the fake runner with `sys.executable`.
  - Use `os.path` / `pathlib` for paths. Make no shell-quoting assumption.
  - Read and write files with an explicit `encoding="utf-8"`.
  - Use no POSIX-only signal without a Windows branch, or skip with a stated reason.
  - On Windows `os.kill(pid, 0)` is not a liveness check. Use `common.pid_alive`.
  - Use no short fixed sleeps. Poll a condition with a bounded deadline instead.
- **Hard safety rules** for every test and smoke test:
  - Never change, write or delete the files the flow works from.
  - Never run `rm` on `$AUTOPILOT_STATE_DIR` or on any variable the runner set.
  - Use a fresh temp folder in a variable with a NEW name (for example `TMP_STATE`), created and used inside ONE shell call.
  - Never touch the live state folder (`~/.local/state/autopilot`), the plan files of any worktree or any other worktree.
  - A kill test signals only pids that the test started itself.
  - Never write in the main checkout. Side findings go to `docs/backlog/` of this worktree.
  - Autopilot does not depend on Orca: no `orca` command, no `ORCA_*` variable and no Orca profile is needed.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**

## Validation Commands

- `python3 -m unittest discover -s tests`
- `python3 scripts/validate_plugins.py`

## Implementation Steps

### Task 1: Restore the supervisor state of a lost session

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/restore.py`
- Modify: `supervisor/__init__.py`, `supervisor/core.py`, `supervisor/limits.py`, `supervisor/prompts.py`
- Create: `tests/test_autopilot_restore.py`

- [x] add `RestoreMixin` in `supervisor/restore.py`: `restore_state(prior)` copies `restarts`, `attempt`, `skip_external`, `stop_after`, `review_rounds`, `review_revised`, `review_reviewer`, `task_log`, `steps` and `limit` from a prior state dict; it logs one decision `restored state of <session>` and one event `restored`
- [x] prior state source: `meta['restore_from']` (the `state.json` of the old session) only when the old session is LOST (status not `done`, `failed` or `stopped`, and supervisor pid dead by `common.pid_alive`: `common.session_active` is false and the status is no end status); else the own `state.json` of a lost supervisor of the same session folder. `SupervisorCore.__init__` stops resetting `restarts` and `attempt` in these cases only
- [x] a session that ended as `stopped` or `failed` restores nothing: fresh counters, no `stop_after`, no limit wait, no restored prompt
- [x] limit wait: a restored `limit` with `handled_by: autopilot` and `next_retry_at` in the future makes the first `run` step sleep the rest with `sleep_interruptible` before the first spawn; a past time starts at once (answer to question #8). The record keeps `next_retry_at`, `retries` and `since`
- [x] queued stop: a restored `stop_after` stays set, so the next task end or step end stops as the user asked
- [x] open prompt: keep `restored_prompt` (kind, question text, options, old `qid`) in state. `attempt()` logs `prompt-restored` instead of `prompt-dropped` when the new runner asks the same prompt again
- [x] write tests: each restored key for a lost session; a future retry time sleeps only the rest (patch `sleep_interruptible` and the clock); a past time starts at once; restarts and attempt continue; a lost supervisor of the same folder restores its own state
- [x] write tests for no restore: a session stopped with a queued after-task stop starts with no `stop_after` and runs; a session failed at the restart limit starts with fresh counters and runs; neither keeps a limit wait
- [x] run project test suite - must pass before task 2

### Task 2: Journaled resume: stop the orphan runner, keep the same argv, rebind the prompt

**Files:**
- Modify: `procinfo.py`, `probe.py`, `control.py`, `sessions.py`, `journal.py` (resume operation kind), `delivery.py`, `questions.py`, `supervisor/core.py` (save `child_pid` after the spawn), `references/driver.md` (layout of `procinfo.py`)
- Modify: `tests/test_autopilot_launch.py` (every `probe.process_command` call and patch), `tests/test_autopilot_restore.py`
- Create: `tests/test_autopilot_resume.py`

- [x] move `process_command(pid)` from `probe.py` to `procinfo.py`, beside `process_token`; `probe.py` keeps a thin `process_command` that calls `procinfo.process_command`, so the direct calls in `tests/test_autopilot_launch.py` (about lines 2340-2413) keep working. Update the patch targets there to `procinfo.process_command` where the code under test now looks it up there. Check the import level of `procinfo.py` in the Code Layout of `driver.md`
- [x] save `child_pid` (and its `procinfo.process_token`) in `state.json` right after `spawn()` returns, before the `started` event, so a kill in that gap still leaves a recorded orphan to stop. The orphan stop compares the token when one is recorded, and the command line
- [x] new `control.stop_orphan_runner(sdir, meta)`: read the recorded `child_pid` of the lost session; when it is alive and its command line holds the runner path and the target of the old argv, stop its tree with `common.kill_tree`; when the pid is gone or runs another command, do nothing
- [x] after the stop, wait (bounded, polling `common.pid_alive`) until the orphan pid is gone before the launch; if it stays alive after the bound, refuse the resume with a clear message and start no runner
- [x] a live pid with an unreadable command line refuses the resume too (two runners never run one plan in one folder) and tells the user what to check
- [x] `AP resume` refuses only when `common.session_active` is true for the old session (its supervisor lives and the status is no end status). A `stopped` or `failed` session with a supervisor that lingers to wake the chat resumes as before. The message tells the user to stop the session first with `AP stop`. `cmd_resume` already refuses an active session: keep that one check, add no `pid_alive` check
- [x] `launch_session` reads `restore_from` in `extra`: it reuses `argv`, `cli_args`, `executor` and `policy` of the old `session.json` (also after a Codex fallback, and the plan prompt of a plan session) and skips the new executor choice. The runner argv is the same
- [x] `restore_from` is a first-start key: add it to `FIRST_START_KEYS` in `control.py`, so `resume_extra` never copies it from `session.json` into the next resume. Each resume sets it to the session it resumes
- [x] the journaled operation `resume` covers run sessions AND plan sessions. It has the steps `stop-orphan`, `launch` (reserved session id, `launch_reserved`), `rebind` and `record-step`, in `sessions/<old id>/ops/`, with crash points through `journal.crash_points`. A second run after a kill finishes the open step and starts one runner only. `cmd_resume` runs it for both kinds
- [x] `rebind` (both kinds): an open queue question bound to the old session moves to the new session with the same `qid`, timer and shown state. Its `prompt_id` is empty and the old prompt id is kept in a field `rebound_from_prompt` until the new runner asks a prompt. The gap rule is in Task 3
- [x] write tests: orphan alive with the right command is stopped and gone before the launch; a reused pid (other command) is not signalled; an orphan that stays alive refuses the resume and starts no runner; an unreadable command refuses; a live old supervisor refuses; the new session has the same argv after an executor fallback; a second resume of the new session does not carry the old `restore_from`; a kill between `spawn()` and the `started` event leaves `child_pid` recorded and the orphan is stopped; run-session resume over every `resume` crash point gives one runner and one rebind; a run session with an open queue question keeps its `qid` after the resume
- [x] run project test suite - must pass before task 3

### Task 3: `AP resume` for plan sessions and the open-prompt gap rule

**Files:**
- Modify: `control.py` (`cmd_resume` for kind `plan`), `delivery.py` (`open_prompt_of`, answer delivery), `questions.py` (`sweep`), `flows.py` (`record_step`: the step points to the new session), `uncommitted.py` (the refusal text of `resume_block`)
- Modify: `tests/test_autopilot_resume.py`

- [x] `cmd_resume` accepts kind `plan`: same plan arguments, flow, step and folder (`resume_block` still applies to run sessions only). It uses the journaled `resume` operation of Task 2 (same steps, same rebind) and `flows.record_step` points the flow step to the new session. It does no commit, rebase or plan edit
- [x] gap rule for `delivery.open_prompt_of` and `questions.sweep`. (a) Before the resume: a question bound to a LOST old session stays open while the old `state.json` still holds the same `waiting` id; an answer for it is kept in the queue record, not sent and not stale. (b) After `rebind`: the question is bound to the new session, `prompt_id` is empty and `rebound_from_prompt` is set. `open_prompt_of` returns it as "pending" (not stale) while the new session is not ended, and `sweep` skips it. (c) When the new session shows a prompt, `open_prompt_of` binds the new prompt id if it is the same prompt (kind, text, options), and returns a stale reason if it differs. Nothing else makes a rebound question stale. (d) Between `launch` and `rebind` the question stays bound to the old session and follows rule (a)
- [x] the rebound question never becomes stale by time. It stays open with the same `qid` until one of: the new runner asks a prompt that differs from the old one; the plan session ends; the flow stops. `sweep` must not mark it stale for any other reason while the new session lives
- [x] when the new runner asks the same prompt (same kind, question text and options), the supervisor binds the new prompt id to the same `qid`
- [x] when the user answers the question before the new prompt comes, keep the answer in the queue record and send it once, when the same prompt appears. A different prompt never gets the old answer: the question then ends as stale with the reason and the new prompt gets its own question
- [x] a change that must come first (for example a `ResumeBlocked` checkout of the run branch) is logged as `exact resume lost: <reason>`. `uncommitted.resume_block` still refuses a resume when ticked plan work has no commit: autopilot makes no commit for it. The refusal text starts with `exact resume lost: <reason>` and names the user step (commit the ticked work, then run `AP resume` again). `flow recover` and `recovery.md` use the same text (see Task 4)
- [x] write tests: plan session resume (same argv, flow, step); the open prompt keeps its `qid` after the same prompt appears; the gap between the kill and the resume: the question stays open, is not stale and keeps an answer given in the gap; a planner that stays quiet for much longer than 5 minutes (fake clock) keeps the question open; a different prompt ends the old question stale and never receives the old answer; an answer given before the prompt returns is kept and sent exactly once when the same prompt appears; the plan session ending closes the question; a stopped flow closes it; kill matrix over every `resume` crash point of a plan session gives one runner and one rebind; a resume blocked by ticked work with no commit refuses with the `exact resume lost:` text and changes no file
- [x] run project test suite - must pass before task 4

### Task 4: `AP flow recover` — the action of each lost item

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/recover.py`
- Modify: `cli.py`, `flowcmd.py` (or `flowwatch.py`), `tests/test_autopilot_flowcmd.py`
- Create: `tests/test_autopilot_recover.py`

- [x] `recover.plan(flow)` reads `flow.json`, the claims and leases (`flows.lapsed_workers`), the sessions (`flows.flow_sessions`), the queue and `journal.open_ops` of the flow and of each session
- [x] a stopped or finished flow gives no action: an empty list and a short line that says why
- [x] each item has exactly one action. One lost worker with a lost session gives one item, not two. An unfinished journal and the session it belongs to give one item
- [x] actions: `watch` (live session: `next <session> --worker <label>`), `resume` (`AP resume <session>`), `finish-op` (the stopped command again, built from the journal kind, key and params), `continue` (the worker lives and runs the given command), `new-worker` (a new label and a resume brief), or `blocked` (`uncommitted.resume_block` refuses a resume: the item carries the `exact resume lost: <reason>` text and the user step; autopilot makes no commit)
- [x] order of choice for one item: open journal of its stage, then a live session, then a lost or stopped session, then the next stage. The stage after a merged story, a published pull request or an accepted draft/design is the next stage in `flows.STAGES`, never the same one. Nothing is listed for a merged story with nothing left
- [x] brief (dict plus one text): stage, story, session, last draft round of a design (count and state of the draft questions), open question ids, and what is done (plan path, pull request, accepted design, merged steps)
- [x] add `flow recover --flow <flow>` in `cli.py` with `--json`; the output is short text by default; it reads state only and changes nothing
- [x] write tests for each case: lost design worker with draft rounds; lost planning session (one item with a lost session and a lost worker); lost run; half-done publish journal; a lost run with ticked work and no commit (action `blocked`); merged story (next stage); published pull request (next stage); accepted draft (next stage); live session with a quiet worker; stopped flow and finished flow (no action); no item has two actions
- [x] run project test suite - must pass before task 5

### Task 5: Fake-runner kill tests of the supervisor

**Files:**
- Create: `tests/test_autopilot_resume_kill.py` (uses the fake runner from `tests/test_autopilot.py`)
- Modify: `supervisor/core.py`, `supervisor/limits.py`, `supervisor/scan.py` (the start lines of the new runner do not end a restored limit), `tests/test_autopilot_restore.py`
- Modify: `tests/test_autopilot.py` (extend the fake runner only if needed: a recorded argv and a counter)

- [x] kill the supervisor (not the runner) during a task, a review round, a limit wait and a planning prompt; the fake runner records its argv in a file; the test signals only pids it started
- [x] `AP resume` then starts the same runner argv once (compare the argv files), keeps the limit `next_retry_at` and the question `qid`, and repeats no autopilot step (no second `limit` decision line, no second `stop-queued` event, no second queue question)
- [x] an orphan runner of the killed supervisor is stopped first (the test polls until its pid is gone, then checks the new runner started after that)
- [x] the queued after-task stop survives the kill and stops the new runner at the next safe point
- [x] use a Windows branch or a skip with a reason for any POSIX-only kill signal; use `common.pid_alive` and `common.kill_tree`; use polling with a bounded deadline, no fixed sleeps
- [x] run project test suite - must pass before task 6

### Task 6: Use `flow recover` in the skills and references

**Files:**
- Modify: `references/orchestrator.md` ("Restart a Worker"), `references/recovery.md`, `references/control.md`, `references/worker.md`, `references/driver.md`, `flowwatch.py` (LOST, NO WORKER and QUIET WORKER lines name `flow recover`)
- Modify (the same rule in short form): `references/monitoring.md`, `SKILL.md` of `autopilot`, `autopilot-plan` and `autopilot-run`
- Modify: `tests/test_autopilot_layout.py`, `tests/test_autopilot_flowwatch.py`

- [x] "Restart a Worker": the orchestrator runs `AP flow recover --flow <flow>` and follows the action and brief; it writes no brief by hand
- [x] `recovery.md`: remove the `wip: autopilot recovery` commit from the "worktree already exists" row; say that recovery changes no file of the run folder before a resume and logs `exact resume lost: <reason>` otherwise; the "After a Kill" and the "lost" rows use `flow recover` and `AP resume` (also for plan sessions); explain the restored state (limit wait, queued stop, prompt, counters) and that it applies to a lost session only; explain the `blocked` action and the `exact resume lost:` text
- [x] `driver.md`: add `recover.py` and `supervisor/restore.py` to the Code Layout diagram and table at their import level, plus a "Resume and recovery" note; `control.md` and `worker.md`: `resume` accepts plan sessions; workers run `flow recover` after a kill
- [x] write tests: the layout test passes with the new modules; the `flow next` lines name `flow recover`; no reference keeps the `wip: autopilot recovery` text
- [x] run project test suite - must pass before task 7

### Task 7: Verify acceptance criteria

- [x] run full test suite: `python3 -m unittest discover -s tests`
- [x] run `python3 scripts/validate_plugins.py` and `claude plugin validate ./autopilot`
- [x] check the Python 3.9 parse test (`tests/test_autopilot_layout.py`) passes
- [x] check that no new test uses a POSIX-only call without a Windows branch or skip, a fixed short sleep, or a path outside its own temp folder
- [x] check the Done-when criteria: the kill tests restart the same argv with the restored state and no repeated step; `flow recover` returns the correct action and brief in every test flow

### Task 8: Update documentation

- [x] `autopilot/README.md`: `AP flow recover`, `AP resume` for plan sessions, the restored state of a lost session
- [x] epic `docs/designs/completed/20261206-autopilot-limit-recovery.md`: in the open-questions table (about line 470), row 8 gets `**Settled in the Story 4 plan:** as proposed ...` (the same wording as rows 6 and 7). Do not edit the story table, where row 8 is Story 8
- [x] record any real side finding as one file in `docs/backlog/` of this worktree plus a line in `docs/backlog/README.md`; fix only small issues in scope (done in Tasks 2 and 4: `20261206-autopilot-stop-checks-process-identity.md` and `20261206-autopilot-reused-supervisor-pid.md`; no new finding)
- [x] update `AGENTS.md` only if an internal pattern changed (none changed)
