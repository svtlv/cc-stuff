# Story 8 — Restart lost supervisors with a watchdog

## Overview

A watchdog is one plain process for each state root. It restarts each lost supervisor with `AP resume`. It calls no model and spends no tokens. The worker stays the fast first responder. The watchdog covers the time with no live worker.

| Term | Meaning |
|---|---|
| lost session | A session with no end status and no live supervisor (`sessions.session_lost`) |
| guard record | `sessions/<id>/guard.json`. Only a session with this record can get a restart |
| check | One pass of the watchdog over all sessions |
| restart | An `AP resume` that the watchdog starts |
| chain | The sessions that `restore_from` links |
| job | The user job that keeps the watchdog alive |

```
session start --> guard record --> start the watchdog (detached)
                                        |
                                        v
              +------------- check, each 2 minutes -------------+
              | live session          -> keep its guard         |
              | starts now, or locked -> skip this check        |
              | lost, not allowed     -> do nothing             |
              | lost, limit open      -> wait: reset + 2 min    |
              | lost, allowed         -> AP resume (child)      |
              | lost, needs the user  -> log + one wake line    |
              | lost, budget used     -> failed + wake line     |
              +-------------------------------------------------+
                                        |
                          no work for 30 minutes -> exit 0
```

**Note:** A session start records the session and starts the watchdog. Each check then selects one action for each session.

### Accepted choices

- Only watchdog restarts count for the budget. Worker restarts keep the count and do not increase it.
- A run follows the chat account only when it used that account at its start. A separate runner account does not move.
- A simple flow with a published pull request counts as finished. The watchdog restarts none of its sessions.
- On Windows, the task also repeats each 5 minutes. This repeat is the restart after a kill.

### Settled points

**(a) Allowed sessions.** A lost session gets a restart only when all these rules are true:

1. It has a guard record. The session start writes it, or a check writes it while the session is live.
2. Its inbox holds no unread stop request.
3. No newer session resumes it.
4. Its flow is not `stopping` or `stopped`.
5. Its flow is not finished. A complex flow is finished when it has `epic.pr` and no story has work left (`queued`, `planning`, `running`, `merging`). `epic.pr` alone is not enough, because it can be a draft. A simple flow is finished when it has a `publish` record.
6. Its story is not `done`, `failed`, `blocked` or `merging`. `design merge` handles a `merging` story.
7. It is newer than the last re-queue of its story. It is the newest session of its story and kind. A session with no story must be the newest session of its flow, kind and target.
8. Its folder exists, and each branch that a check saw still exists.
9. The run folder is on the branch of the guard record or on the plan branch.

The run folder is `.ralphex/worktrees/<plan branch>` in the session folder when it exists (a `--worktree` run). Else it is the session folder. So a branch change in the source checkout does not block a `--worktree` run.

An open resume journal of a session is an exception to rules 3 and 7. The reserved session, and each session that resumes it, does not count as newer. The check then finishes the journal (`rebind`, `record-step`). It also does this when the old session is `stopped` with `resumed as <id>`. A session that the user stopped does not get this exception.

A session that starts now is not lost: the check skips a session that is younger than 2 minutes. The check also skips a session whose `stop`, `resume` or account switch holds its lock. Sessions that are `done`, `failed` or `stopped` are not lost. Old dead sessions never get a guard record. A failure of rule 8 or 9 needs the user: log it once and send one wake line.

| Operation | Lock in the session folder |
|---|---|
| `resume` | `ops/resume.lock` (exists today) |
| `stop` | `move.lock` (Story 6 adds it; this story uses the same name) |
| account switch | `move.lock` (Story 6) |
| watchdog restart | `move.lock` |

Only a live owner holds a lock. A lock of a dead process does not stop a check or a `stop`. The watchdog holds `move.lock` from its decision to the end of the child. It reads the status again under the lock. So a `stop` cannot get lost between the decision and the resume.

**(b) End.** Work is one of these sessions:

- a live guarded session
- a guarded session that the check skips because it starts now or is locked
- an allowed lost session that waits for a reset or a retry
- a session with an open resume journal that the check must finish

A flow with no such session is not work. A session that needs the user is not work. After 30 minutes without work, the watchdog exits with code 0.

**(c) Restart.** The check starts the child `AP resume <session> --by watchdog`. Its environment is `account.env_for(record, hostenv.clean_env())` plus `AUTOPILOT_STATE_DIR`. The record is the flow chat account when the session followed it, else the session account.

| Child result | Watchdog action |
|---|---|
| JSON with `session` and no `step_error` | Done |
| Exit code 75 (busy lock or `OrphanRunning`) | Try again at the next check |
| JSON with `error` (refusal) | Log once, send one wake line, do not try again |
| Crash, timeout or no JSON | Try again, 3 times at most, then treat it as a refusal |
| A name in `launch.kept_account_vars` of `session.json` is not in the child environment | Do not start the child; treat it as a refusal |

`--by watchdog` changes the lock handling of `resume`:

- It takes `ops/resume.lock` with `wait=0`. Today `cmd_resume` waits 900 seconds.
- Each `LockTimeout` (resume, flow, Git or queue lock) and each `OrphanRunning` gives exit code 75, not a JSON `error`.
- `start_session` passes its `LockTimeout` up for this resume. Today it calls `die` (exit code 1).
- A `step_error` at `record-step` also gives exit code 75. The journal stays open.

The child timeout is 20 minutes, which is longer than one lock wait of 15 minutes. A timeout kills only the child, not its process tree.

**(d) Budget.** The guard record carries the restart count and a progress mark along the chain.

| Mark field | Source | Session kind |
|---|---|---|
| done tasks | `tasks.done` in `state.json` | run |
| head commit | `git rev-parse HEAD` in the run folder | run |
| finished phases | each `phase` in the `steps` log of `state.json` that a step of another phase follows | run, plan |
| plan file | `plan_file` in `state.json` | plan |
| review counts | `review_rounds` and `review_revised` in `state.json` | plan |
| answered questions | the `question` texts of the `answer` records in `decisions.jsonl` | plan |

- Progress for a run is a newly done task, a new commit or a newly finished phase.
- Progress for a plan session is a newly finished phase, the first plan file, a larger review count or a new answered question.
- The mark keeps the largest counts and all earlier items. So a repeated phase or question is not progress.
- A log line is not progress.
- The check writes the new count before it starts the child. A second try of the same session does not count again.
- A new session copies the count and the mark from its source.
- After 3 restarts without progress, the newest session gets `failed` and a clear `last_error`. The chat gets one wake line.

**(e) Limit.** When `limit.resets_at` plus 2 minutes is in the future, the check starts nothing. With no known reset, it restarts at once and the Story 4 restore rule applies. A check reads files and runs Git only. It never runs `claude`, `codex` or a quota probe.

**(f) Kill safety.** `watchdog/state.json` uses the durable writes. The lock `watchdog/run.lock` (`wait=0`, `stale=0`) allows one watchdog; a second start exits at once. The resume journal gives one new session for each lost session. Each pid check uses the process start token.

**(g) Job.** One job for each state root, with the label `autopilot-watchdog-<short hash of the state root>`.

| System | Job | Restart after a failure | Start at login |
|---|---|---|---|
| macOS | LaunchAgent in `~/Library/LaunchAgents` | `KeepAlive` with `SuccessfulExit: false` | `RunAtLoad` |
| Linux | `systemd --user` unit, enabled | `Restart=on-failure` | `WantedBy=default.target` |
| Windows | `schtasks /Create /XML`, no admin right | Repeat each 5 minutes | Logon trigger of this user |
| Other or refused | Detached process | None | None |

A normal end (code 0) gets no restart. On Windows, the watchdog deletes its task only at the idle end. A second start that finds `run.lock` held exits with code 0 and keeps the task. If Windows refuses the logon trigger, create the task without it. `AbandonProcessGroup` (macOS) and `KillMode=process` (Linux) keep the supervisors alive when the watchdog stops.

On Windows, `ensure` and the detached fallback use the breakaway launch of `jobs.py`. A plain detached start stays in the job object of the host and can end with the chat.

The Task Scheduler defaults stop a long task, so the task XML sets these values:

| Setting | Value | Default behavior that it removes |
|---|---|---|
| `DisallowStartIfOnBatteries` | `false` | No start on battery power |
| `StopIfGoingOnBatteries` | `false` | A stop on a change to battery power |
| `ExecutionTimeLimit` | `PT0S` | An end after 72 hours |

The Windows task shows no console window:

- The task runs `pythonw.exe` beside the Python. If `pythonw.exe` is missing, use the detached fallback.
- `pythonw.exe` has no output streams, so `watchdog run` writes to `watchdog/watchdog.log`.
- Each child of the watchdog uses `common.NO_WINDOW`, as Story 17 does for its launches.
- The resume child runs `python.exe` beside `pythonw.exe`.

**(h) Login environment.** `watchdog/env.json` holds only these values: `PATH`, `HOME`, `SHELL`, `LANG`, `AUTOPILOT_STATE_DIR`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME`. The job holds only the Python path, the driver path and the state root. No file holds a secret.

**(i) Plugin update.** `watchdog/job.json` records the driver path, the Python path and the plugin manifest version. A session start repairs the job when a path is gone or the recorded version is older. A newer version stops the older watchdog and starts the new one. An equal version keeps the job.

**(j) Session start.** The start only writes the guard record and checks two files. When the watchdog needs work, it spawns a detached `AP watchdog ensure` with the launch of (g). No error leaves this code. The driver logs each different error once, and `doctor` shows the last one.

**(k) Commands.** `AP watchdog status` reads only. `AP watchdog stop` removes the job and stops the watchdog. The supervisors continue. The next session start can start the watchdog again, and the command says so.

**(l) Reports.** `next` gives the last write time, the open limit and the exact resume command. `watch-status` and the hooks give the same facts and tell a new chat to resume. After a restart, they name the new session. The flow hook text also names each lost session of the flow, with `AP resume <session>` or `AP flow recover --flow <flow>`.

**(m) Event.** The new supervisor emits `supervisor-restarted` with the old and the new session. It also writes one line in the decision log of the flow.

**Open questions 15, 16 and 17:** check each 2 minutes; exit after 30 minutes without work; 3 restarts without progress. These are built-in constants.

## Context

- Files involved. Paths with no folder are under `autopilot/skills/autopilot/scripts/autopilot_driver/`.
- New: `guard.py`, `watchdog.py`, `watchdogjob.py`.
- Small edits: `sessions.py`, `control.py`, `cli.py`, `doctor.py`, `hooks.py`, `watch.py`, `events.py`, `mirror.py`, `jobs.py`, `supervisor/restore.py`.
- References in `autopilot/skills/autopilot/references/`: `control.md`, `hosts.md`, `recovery.md`, `limits.md`, `worker.md`, `driver.md`, `monitoring.md`.
- Skills: `autopilot/skills/autopilot/SKILL.md` and `autopilot/skills/autopilot-run/SKILL.md`.
- Also `autopilot/README.md`, `tests/autopilot_fence.py`, `tests/test_autopilot_layout.py` and the epic `docs/designs/completed/20261206-autopilot-limit-recovery.md`.
- Related patterns: `jobs.py` (user jobs), `common.file_lock`, `common.write_json`, `common.crash_point`, `common.NO_WINDOW`, `journal.py`, `control.resume_session`, `account.env_for`, `hostenv.clean_env`, `wake.wake_argv` and `wake.notify`.
- Test patterns: `tests/test_autopilot_resume.py` (in-process) and `tests/test_autopilot_resume_kill.py` (real processes).
- Dependencies: Stories 1 and 4 are merged. Stories 6 and 20 change shared files now, so keep each shared edit small.
- Story 6 makes `stop_session` take `<session>/move.lock`. `file_lock` is not reentrant, so `stop_session` must take this lock exactly one time after the merge.
- Scope limits: do not build the account detection (Story 6) or the chat wake-up at the reset (Story 9).

## Development Approach

- **Testing approach**: Regular (code first, then tests) for each task.
- Complete each task fully before you start the next one.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**
- Follow `AGENTS.md`: Code Layout entries, durable writes, mirror records, test isolation.
- Add no autopilot config. The interval, margin, start grace, child timeout, idle end and budget are constants.
- Fix a small issue inside this scope. Record each other real issue as one file in `docs/backlog/`.

### Hard rules of the user (obey them in every task)

1. "Tests and smoke tests never change, write or delete the files the flow works from, above all /Users/svtlv/.local/state/autopilot and $AUTOPILOT_STATE_DIR: never run rm on a variable the runner set; a test uses its own fresh mktemp -d path in a variable with a new name such as TMP_STATE inside one shell call; never touch plan files or other worktrees from a test; never delete the folder you work from; a kill test signals only pids that it started itself."
2. "No test and no smoke test may install, start or stop a REAL user job (launchd, systemd, Windows task, registry) or a watchdog for the live state root, and none may resume a live session: tests use a fake launcher, a temp state root and a temp HOME. The FIRST task must add the fence: an internal test-only switch that tests/autopilot_fence.py sets for every test module and its child processes, so that no existing or new test that starts a session can start a watchdog or write ~/Library/LaunchAgents, and a guard in the code that fails closed (a state root inside the temp folder never gets a persistent job). Do this before any code that can start a watchdog exists. Task agents must not run the new watchdog commands by hand except inside such a fenced test."
3. "The watchdog never calls a model and spends no tokens."
4. "Add no autopilot config except values in [timeouts]; the interval, margin, idle end and budget are built-in constants."
5. "Write nothing in the master checkout /Users/svtlv/Projects/cc-stuff: every file, also backlog items, goes to this story worktree."
6. "Autopilot must not depend on Orca: no orca command, ORCA_* variable or Orca profile is needed."
7. "CI runs Ubuntu, Windows and macOS: new tests pass on all three, need no Claude or Codex login or CLI, fake the runner with sys.executable, use pathlib or os.path and explicit utf-8, no POSIX-only signal without a Windows branch, no real wait longer than a second or two (inject the clock), and stay fast: the Windows job already takes 65 of its 90 minutes, so prefer in-process tests with one check call and at most two kill tests with real processes. Python 3.9 compatible, standard library only."

## Validation Commands

- `python3 -m unittest discover -s tests`
- `python3 scripts/validate_plugins.py`

## Implementation Steps

### Task 1: Fence the watchdog before it exists

**Files:**
- Create: `watchdogjob.py`, `tests/test_autopilot_watchdog_fence.py`
- Modify: `tests/autopilot_fence.py`, `tests/test_autopilot_layout.py`, `references/driver.md`

- [x] In `tests/autopilot_fence.py`, set the test-only variable `AUTOPILOT_WATCHDOG=off`, so each child process inherits it
- [x] Add `watchdogjob.auto_start_allowed(root)`: false with the switch off, for a root in a temp folder, and on each error
- [x] Add the only functions that run `launchctl`, `systemctl` or `schtasks`, write a plist, unit or task XML, or remove a job
- [x] Gate each of these install and remove functions with `auto_start_allowed`, so a direct `ensure` call also fails closed
- [x] Add `watchdogjob.py` to the Code Layout diagram and table in `driver.md`
- [x] Add `AUTOPILOT_WATCHDOG` to `TEST_ONLY_HOOKS` and to its `driver.md` check in `tests/test_autopilot_layout.py`
- [x] Add the variable to "Test-Only Hooks" in `driver.md`, and change "Three" to "Four"
- [x] Add `watchdog` to `GROUPS` in `tests/test_autopilot_layout.py`, so the test checks its subcommands and flags
- [x] Write tests: the switch, temp roots (also `/private/...` and `%TEMP%`), a refused manager call, no job file write or remove
- [x] Write a test: each `tests/test_autopilot*.py` imports the fence
- [x] run project test suite - must pass before task 2

### Task 2: Record guarded sessions and decide which sessions are allowed

**Files:**
- Create: `guard.py`, `watchdog.py`, `tests/test_autopilot_guard.py`
- Modify: `sessions.py`, `control.py`, `mirror.py`, `references/driver.md`

- [x] Add `guard.py`: read and write `guard.json`, record `follows_chat`, and find the newest session of a chain
- [x] Call the guard from `sessions.launch_session`; a resumed session copies the count and mark of its source
- [x] In `launch_session`, a resume with no chat environment keeps the owner and tab of its source
- [x] Add `guard.json` to `mirror.MIRRORED`
- [x] Add rules (a) to `watchdog.py`; the result is `restart`, `skip` or `needs the user` with a reason
- [x] Add the two skips of (a): a session younger than 2 minutes, and a live owner of `ops/resume.lock` or `move.lock`
- [x] In `control.stop_session`, take `<session>/move.lock` (`stale=0`); if Story 6 is merged, keep its one lock
- [x] Check the branches of rules 8 and 9 in the run folder, also for a `--worktree` run
- [x] Add the open-journal exception to rules 3 and 7
- [x] Add both new modules to `driver.md`
- [x] Write tests: one for each rule of (a), a session that starts now, a session in a stop, an unguarded old session, the copy, the owner and tab
- [x] Write tests: a draft `epic.pr` with work left, a `merging` story, a `--worktree` run after a branch change in the source checkout
- [x] Write tests: a killed resume after `launch` (story and no story), and rule 7 for sessions with no story
- [x] run project test suite - must pass before task 3

### Task 3: Restart lost sessions in one check

**Files:**
- Modify: `watchdog.py`, `control.py`, `sessions.py`, `cli.py`, `supervisor/restore.py`, `events.py`
- Create: `tests/test_autopilot_watchdog.py`

- [x] Add the check: guard live sessions, apply the limit wait (e), and start the resume child (c) with an injected clock
- [x] Hold `move.lock` (`wait=0`, `stale=0`) around the restart, and read the status again under it
- [x] Add the budget (d) with the mark sources of its table, the `failed` end and the one wake line with fixed text and the flow id only
- [x] Send the wake line to the tab of the flow or session, else notify; obey `AUTOPILOT_WAKE=off`
- [x] Add `resume --by watchdog` (session record `restart_by`) with the lock handling and exit code 75 of (c)
- [x] Add `restart_by` to `control.FIRST_START_KEYS`, so `resume_extra` does not copy it to a later resume
- [x] Set the child timeout of (c)
- [x] Emit `supervisor-restarted` and the flow decision (m); add its update line in `events.py`
- [x] Add two empty functions with comments: `account_point` (Story 6) and `wake_point` (Story 9)
- [x] Write tests: same flow and step, reset wait, budget, one refusal log and wake, no `claude` or `codex` process
- [x] Write tests: one new session for worker plus watchdog, and a `stop` before or during a restart leaves no live session that the user did not get stopped
- [x] Write tests for each row of the child result table: success, code 75, refusal, three crashes or timeouts, a missing kept account variable
- [x] Write tests: a busy resume, flow or Git lock, `OrphanRunning` and `step_error` give code 75 with no long wait
- [x] Write a test: a worker or user resume after a watchdog restart has no `restart_by` and no `supervisor-restarted` event
- [x] Write tests: progress for a run and for a plan session, and a repeated phase or question is not progress
- [x] run project test suite - must pass before task 4

### Task 4: Run the check loop safely

**Files:**
- Modify: `watchdog.py`, `cli.py`
- Create: `tests/test_autopilot_watchdog_kill.py`

- [x] Add `AP watchdog run` (hidden, with `--once`) with the single-instance lock (f)
- [x] Add the loop: one check each 2 minutes, durable `watchdog/state.json`, `watchdog/watchdog.log`, injected clock and sleep
- [x] Add the idle end (b): release the lock, read the work again, then exit with code 0
- [x] Add `AP watchdog status` (read only)
- [x] Add the crash points `watchdog.restart.decided` and `watchdog.restart.done`
- [x] Write in-process tests: second start, idle end, work that arrives at the end, status, no output streams
- [x] Write two kill tests with real processes: one new session, and the restart count stays correct
- [x] run project test suite - must pass before task 5

### Task 5: Install and control the user job

**Files:**
- Modify: `watchdogjob.py`, `watchdog.py`, `jobs.py`, `sessions.py`, `cli.py`, `doctor.py`
- Create: `tests/test_autopilot_watchdog_job.py`

- [x] Build, install, start and remove the job for each system of table (g), with the detached fallback
- [x] On Windows, use `pythonw.exe` for the task and `python.exe` with `common.NO_WINDOW` for the resume child
- [x] Write `env.json` and `job.json` (h, i); `watchdog run` loads `env.json`
- [x] Add the repair and upgrade rule (i), and delete the Windows task only at the idle end
- [x] Set the three battery and time limit values of (g) in the task XML
- [x] Reuse the breakaway launch of `jobs.py` for `ensure` and for the detached fallback
- [x] Add the session start path (j); `ensure` checks that a watchdog holds the lock and tries once more
- [x] Add `AP watchdog stop` (k) and the `watchdog` field of `doctor`
- [x] Write tests with a fake manager, a temp HOME and a temp root: each system, no secret, repair, upgrade, fallback
- [x] In these tests, patch the gate of Task 1 only with the fake manager, a temp HOME and temp `XDG_CONFIG_HOME`
- [x] Write tests: the Windows task XML names `pythonw.exe`; a missing `pythonw.exe` gives the fallback
- [x] Write tests: the three XML values of (g), and a second start keeps the Windows task
- [x] Write a test with a fake `Popen`: on Windows, `ensure` and the fallback use the breakaway flags
- [x] Write tests: a start error never fails a session start, and it appears in `doctor` once
- [x] run project test suite - must pass before task 6

### Task 6: Report a lost supervisor and tell the chat to resume

**Files:**
- Modify: `watch.py`, `hooks.py`, `guard.py`, `references/worker.md`
- Create: `tests/test_autopilot_lost_report.py`

- [x] `next`: give the facts of (l) for a lost session; after a restart, give the new session and `AP next <new>`
- [x] `watch-status`: also list each guarded lost session; show `resumed_from` and its last write time on the new session
- [x] Hooks: tell a new chat to resume a lost session, then to watch it
- [x] Flow hook text (`flows_needing_attention`, `describe_flow`): name each guarded lost session, its last write time and the resume or `flow recover` command
- [x] List a flow with a guarded lost session also when it has no other activity and no unseen update
- [x] Write a test: a flow with `flow.json` and a lost session gives these facts in the hook text
- [x] `worker.md`: run the resume command at once, then watch the session that it returns
- [x] Write tests: `next`, `watch-status` and hook texts, with and without a limit, before and after a restart
- [x] run project test suite - must pass before task 7

### Task 7: Verify acceptance criteria

- [x] run full test suite: `python3 -m unittest discover -s tests` (it includes the layout checks)
- [x] run `python3 scripts/validate_plugins.py`, and `claude plugin validate ./autopilot` when the CLI exists
- [x] measure line coverage of the three new modules with the `trace` module in a fresh temp folder: 80% or more
- [x] check the Done-when criteria of Story 8 against the tests: no model call, same flow and step, after the reset, last write time
- [x] check that no test leaves a watchdog process or a job file (read only checks)

### Task 8: Update documentation

- [x] Keep the Claude cron, because it wakes an idle chat and the new watchdog does not (Story 9); rename it to "chat wake cron"
- [x] Use the new name in `control.md` (diagram, table, section, cron prompt, "Reattach") and `hosts.md`
- [x] Use the new name in `autopilot/SKILL.md`, `autopilot-run/SKILL.md` and the `mark-reported` row of `driver.md`
- [x] `control.md` and `hosts.md`: describe the new watchdog beside the chat wake cron
- [x] `recovery.md`, `limits.md` (remove "No automatic restart exists yet.") and `monitoring.md` (event and `lost` rows)
- [x] `driver.md`: command rows (also `watchdog run --once`, `ensure`, `status`, `stop`), state files, `move.lock`, event, crash points, mirror table
- [x] `autopilot/README.md`: the watchdog, its job on each system, `status` and `stop`
- [x] Epic question table, rows 15 to 17: add `**Settled in the Story 8 plan:**` with the answers; do not edit the story table
- [x] Add `docs/backlog/20261207-autopilot-worker-restart-has-no-budget.md` and its README line; keep `20261202-autopilot-supervisor-dies-with-chat.md`
- [x] run project test suite - must pass

## Post-Completion

Do these checks by hand on a real machine, after the plugin update:

- Start a run, kill its supervisor, and see one restart.
- Kill the watchdog, and see that the job starts it again.
- Reboot during a run, log in, and see that the run continues.
- On Windows, see that the task opens no console window.
- Let all runs end, and see that the watchdog exits and does not start again.
