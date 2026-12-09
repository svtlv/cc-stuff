# Story 18: close the review test gaps and duplicates

## Overview

This plan does Story 18 of `docs/designs/completed/20261206-autopilot-limit-recovery.md` (flow `flow-20261206-110659-9e29`, step 18). It is the last story before the release.

| Part | Result |
|---|---|
| CI | The test files run in parallel. |
| Flow end | A finished flow is `done` and its watcher stops. |
| Designs | A finished epic moves to `docs/designs/completed/`. |
| Hosts | Autopilot works in any terminal and in any agent host. |
| Network | A lost network does not stop the flow. |
| Quality | Each duplicate has one implementation, and each review gap has a test. |
| Reports | All reports use one style. |

```
Task 1        Tasks 2-6      Task 7          Tasks 8-11       Tasks 12-13
parallel -->  product   -->  full suite -->  duplicates, -->  docs,
CI run        parts          and proof       test gaps,       acceptance
                                             report style
```

**Note:** The diagram shows the order of the work. Task 1 is first because the Windows CI job is near its 90-minute limit.

Not in this plan: Story 19 and a version change.

## Hard rules (for the plan and for every task)

1. Tests and smoke tests never write, change or delete the live state folder `/Users/svtlv/.local/state/autopilot`, `$AUTOPILOT_STATE_DIR`, plan files or other worktrees. A test uses its own fresh temp folder under a new variable name in one shell call. Never run `rm` on a variable that the runner set.
2. Write only in this worktree. Never write in `/Users/svtlv/Projects/cc-stuff`.
3. No dependency on Orca or on one agent host. Each feature has a path for other terminals, for Codex and for an unknown host, in `hosts.md`.
4. Never read, copy, change or print a credential or token. Never log in or out. Never write to the real `~/.claude`, `~/.codex`, `~/.config/agrouter`, `~/.config/ralphex` or `~/.config/autopilot`. Tests use fake profile folders and fake CLIs.
5. No test or run installs, starts or stops a real user job (launchd, systemd, Task Scheduler) or a watchdog for the live state root. None types into a real terminal, sends a real notification, uses the real network, or calls the real `orca`, `gh` or `glab`. Use fakes. Never change the installed plugin under `~/.claude/plugins`.
6. No new config key, config section, setup question or user-facing environment variable. Each new value is a built-in default.
7. No change to ralphex or agrouter. Never read `.ralphex/progress`.
8. Tests pass on macOS, Linux and Windows, with no Claude or Codex login on the machine.
9. Python 3.9 compatible, standard library only. New code goes in new small modules (about 600 lines at most, no import cycles; `tests/test_autopilot_layout.py`).
10. The tests of the design move use a temporary repository. No task moves the real epic `docs/designs/completed/20261206-autopilot-limit-recovery.md` or marks the live flow as done. The final publish does that later.

Side findings: fix a small issue inside the scope of this plan now. Record each other real issue in `docs/backlog/`, one file per item, and do not fix it here.

## Context

### Files involved

| Part | Code today (driver package `autopilot_driver/`) |
|---|---|
| Test run | `.github/workflows/tests.yml`, `tests/temp_home.py`, `tests/autopilot_fence.py` |
| Done state | `flows.py` (`STOP_STATES`, `launch_problem`), `flowwatch.py`, `flowcmd.py`, `hooks.py`, `steps.publish_epic`, `publish.py` |
| Designs | `steps.publish_epic`, `layout.py`, the `design` record in `flow.json` |
| Hosts | `hostenv.py`, `procinfo.detect_host`, `wake.host_session_id` |
| Network, run | `supervisor/core.py` (`classify`, `run`), `supervisor/limits.py`, `supervisor/restore.py`, `loginwait.py` |
| Network, CI and wake | `handoff.poll_checks`, `ciwait.py`, `watchdog.py`, `wakeplan.py`, `wake.deliver` |

### Related patterns

- A pause that spends no restart: the login wait and the limit wait.
- A wait that survives a kill: `restore.RESTORED_KEYS` and `ENDED_KEYS`.
- Capped wake lines: `RESEND_S`, `RESENDS` and `OLD_S` in `wakeplan.py`.
- The rules of `AGENTS.md` for state writes, commits, wake lines and test isolation.
- A new module goes in the Code Layout diagram and table of `references/driver.md`. A new supervisor mixin also goes in `SUPERVISOR_METHODS` of the layout test.
- Some modules are full: `questions.py` (599), `cli.py` (594), `flows.py` (592), `watchdog.py` (591), `sessions.py` (589), `common.py` (570), `supervisor/core.py` (555). Add only short calls there.

### Dependencies

- Stories 1 to 17 and 20 are merged in this branch. Reuse their code.
- No new library. ralphex and agrouter stay as they are.

### Settled details

- A new run in a `done` or finished flow makes the flow `active` and unfinished again. Thus a fix after the publish has a watcher, a restart and a wake-up.
- `flow done` refuses while a session of the flow is live.
- The network check opens one TCP connection and sends no data. For a run, it uses the system proxy, else the base URL of the tool, else the API host of the tool.
- For a CI wait, the check uses the proxy for the host of the pull request URL, else that host.
- The flow records no CLI. For the idle wake, the check uses the run rule with the tool of the newest session of the flow.
- With no session, the idle wake check passes when the run rule passes for Claude or for Codex.
- A wrong network check cannot hold a run: the run wait also tries the runner each 30 minutes.
- A machine sleep starts the 10 minutes of the watchdog wake again.
- A test-only variable `AUTOPILOT_NET_CHECK` gives a fixed result and opens no connection: `on` means that the check passes, `off` means that it fails. With no value, the real check runs. `autopilot_fence` sets `on`.

## Development Approach

- **Testing approach**: Regular (code, then tests, in the same task).
- Complete each task before the next one.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**
- **Rule for test runs:** the full suite needs about 27 minutes on this Mac. Run it only at two check points: Task 7 (about halfway) and Task 13 (the end). In each other task, run only the test files of the changed code, `tests/test_autopilot_layout.py` and `python3 scripts/validate_plugins.py`.
- Start a full run in the background and write its log to a file.
- A test in the background can fail on an ignored SIGINT (`docs/backlog/20261206-autopilot-stop-with-ignored-sigint.md`). Run such a test in the foreground before you search for a cause.
- The Windows job is slow. Add few real-process tests and very few kill tests. Use a fake clock, in-process tests and short waits.
- Start each test run with its own temp folder, in one shell call:

```bash
RUN_TMP=$(mktemp -d) && env -u AUTOPILOT_SESSION -u ORCA_AGENT_SESSION_ID -u ORCA_CLI_COMMAND \
  -u ORCA_TERMINAL_HANDLE HOME="$RUN_TMP" AUTOPILOT_STATE_DIR="$RUN_TMP/state" \
  AUTOPILOT_WATCHDOG=off python3 -m unittest tests.test_autopilot_flows tests.test_autopilot_layout
```

## Implementation Steps

### Task 1: Run the test files in parallel in CI

**Files:**
- Create: `scripts/run_tests.py`
- Create: `tests/test_run_tests.py`
- Modify: `.github/workflows/tests.yml`
- Modify: `tests/autopilot_fence.py`
- Modify: `tests/test_autopilot.py`, `tests/test_autopilot_flowcmd.py`, `tests/test_autopilot_launch.py`
- Modify: `tests/test_autopilot_resume.py`, `tests/test_autopilot_resume_kill.py`, `tests/test_autopilot_guard.py`
- Modify: `docs/backlog/README.md`

- [x] Write `scripts/run_tests.py` (standard library). It runs each `tests/test_*.py` in its own process with its own short temp folder (`TMPDIR`, `TEMP`, `TMP`). A child loads the file with unittest discovery and writes a summary: test count, skips with reasons, result. The parent prints one line per file, the full log of each failed file, the totals and the skip list. A child with no summary is a failure. Add `--jobs` (default: CPU count, 4 at most), `--by-class` and `--tests DIR`. A list `ALONE` runs after the parallel files, one at a time; start it with `test_autopilot_flowwatch.LongCommands`. The parallel run of a file leaves out its `ALONE` classes, so each test runs one time.
- [x] Give each test file the temporary home also when it runs alone: `autopilot_fence` imports `temp_home`. A file with no fence that can start a host CLI imports `temp_home`. In `ProbeStart`, fill the cache of `own_token` in `setUp`, before the test patches `Popen`.
- [x] Give each real-process case of the resume, resume kill and guard tests its own plan path, from the name of its temp folder. Add a test that passes while a second process holds `--no-color docs/plans/20261206-catalog.md` in its arguments.
- [x] Remove the time window of the stop-after-task tests: the fake runner mode `milestones` waits at a second gate after the commit of task 1. Both tests keep that gate closed. One test uses a progress poll that is longer than the old 1.5 s window.
- [x] Replace the unittest step of `tests.yml` with `python scripts/run_tests.py`. Do not change the timeout, the matrix or the environment. Change no driver code, and do not skip or weaken a test.
- [x] Write `tests/test_run_tests.py` with a small fake test folder: counts and skips, the log of a failed file, a child with no summary, the `ALONE` order, one run of each `ALONE` test and `--by-class`.
- [x] Run the changed test files. Run the two stop tests 3 times while processes that this task starts load all CPU cores. Delete these backlog files and their README lines only when each acceptance criterion passes: `20261207-autopilot-parallel-test-runs.md`, `20261207-autopilot-resume-tests-match-other-checkouts.md`, `20261208-autopilot-stop-after-task-test-race.md`.

### Task 2: End a finished flow and its watcher

**Files:**
- Create: `autopilot_driver/flowdone.py`
- Modify: `autopilot_driver/flows.py`, `flowwatch.py`, `flowtext.py`, `flowcmd.py`, `cli.py`, `sessions.py`, `hooks.py`
- Modify: `autopilot_driver/steps.py`, `publish.py`, `watchdog.py`, `wakeplan.py`, `handoff.py`, `delivery.py`
- Modify: `autopilot_driver/supervisor/attention.py`
- Modify: `autopilot/skills/autopilot/references/orchestrator.md`, `driver.md`
- Modify: `autopilot/skills/autopilot/SKILL.md`, `autopilot/skills/autopilot-run/SKILL.md`
- Modify: `tests/test_autopilot_flowwatch.py`, `test_autopilot_flowcmd.py`, `test_autopilot_steps.py`, `test_autopilot_report.py`
- Modify: `tests/test_autopilot_watchdog.py`, `test_autopilot_wake.py`
- Modify: `docs/backlog/README.md`

- [x] Write `flowdone.py`: set `done`, open the flow again, `flow done` and `mark-reported --flow`, with their argument parsers. `cli.py` gets only an import and one call, and the old `mark-reported` parser moves out. `flows.py` and `sessions.py` get only short calls.
- [x] Add the flow state `done`. `design publish` sets it when every story is `done` and the epic pull request exists. A new run in a `done` flow, or in a flow that `flow_finished` calls finished, sets `active` again and writes `reopened` (the time) in `flow.json`.
- [x] Move `flow_finished` to `flowdone.py`; `watchdog.py` imports the name. It is true for a `done` flow. It is false for another flow with `reopened`, also with an old `publish` record or `epic.pr`. Other flows keep the rules of today.
- [x] A simple flow gets `done` when its publish ends and the status of its run is `done`. This applies to a pull request, "push only" (`--mode push`) and "keep local" (`--mode off`). A publish with no remote or no new commit also counts. Do not use `record_simple` for this: it runs only with a pull request URL.
- [x] A `failed` or `stopped` run does not set `done`, also with a draft pull request. A failed `git push` and a publish that stops with an error do not set it.
- [x] Add `flow done --flow ID`. It refuses while a session of the flow is live.
- [x] `flow next` prints one `FLOW done` line and exits at once, also when the flow becomes `done` while it waits. It asks for no new watcher.
- [x] The Stop and UserPromptSubmit hooks ask for no watcher and report no missing watcher for a `done` flow. Add `mark-reported --flow ID` for all sessions of a flow. It also writes `reported` (the time) in `flow.json`, also for a flow with no session.
- [x] Check each other user of `STOP_STATES` (watchdog, wake-up, handoff, delivery). A `done` flow gets no restart, no wake-up and no wake line.
- [x] A lingering supervisor sends its own lines until `reported.json` exists. Make `needs_chat` in `supervisor/attention.py` return nothing for a `done` flow, so `check_wake` sends no line and `linger` ends.
- [x] `orchestrator.md` ("Parallel Stories", the publish step) and the simple flow say: after the publish and the final report, stop the flow watcher. Do not start a new one. Add the commands to `driver.md`.
- [x] In `autopilot/SKILL.md` (Step 6, also the simple path) and `autopilot-run/SKILL.md` (Step 5), use `AP mark-reported --flow <flow>` in place of one call for each session. Add the same "stop the watcher" rule there.
- [x] Test: a waiting watcher exits with `FLOW done` when the last story publishes; the hooks stay quiet; `mark-reported --flow` marks all sessions; `flow done`; a new run opens the flow again; "push only" and "keep local" set `done`; a failed run and a failed push do not; a lingering supervisor of a `done` flow sends no line. Test a reopened simple flow and a reopened complex flow: `flow_finished` is false, the watchdog restarts a lost session of the new run, and its limit wake-up sends a line. Delete `20261206-autopilot-finished-flow-stays-active.md` and its README line. Run the test files of this task.

### Task 3: Move a finished design to the completed folder

**Files:**
- Create: `autopilot_driver/designmove.py`
- Create: `tests/test_autopilot_designmove.py`
- Modify: `autopilot_driver/steps.py`, `layout.py`
- Modify: `autopilot/skills/autopilot/references/driver.md`, `orchestrator.md`, `docs-layout.md`

- [x] Write `designmove.py`: `git mv` of the epic to `docs/designs/completed/`, and the link changes in the designs `README.md`, the plans, the backlog and the moved file. Filter the paths with `worktree.without_runner`. Commit only these paths.
- [x] `design publish` moves the epic in the epic branch before the push, only when every story is `done`. A draft publish moves nothing.
- [x] Record the new path in the `design` record of `flow.json`. A second publish, also after a kill, finds the design in one of the two folders and makes no second commit.
- [x] Make sure that each reader of the design path works with the new path, also the rebuild of a lost flow record. `AP layout` lists `designs_completed`.
- [x] Test in a temporary repository: the move and the links, the draft publish, a second publish, a stop between the move and the record, the rebuild and `AP layout`.
- [x] Run the test files of this task.

### Task 4: Work in any terminal and in any agent host

**Files:**
- Create: `tests/test_autopilot_hosts.py`
- Modify: `autopilot_driver/hostenv.py`, `procinfo.py`, `wake.py`, `probe.py`
- Modify: `tests/autopilot_fence.py`, `tests/test_autopilot_layout.py`
- Modify: `autopilot/README.md`, `references/hosts.md`, `control.md`, `recovery.md`, `driver.md`

- [x] Put the host facts in one table in `hostenv.py`: name, marker variables, session id variable, sandbox variables and the variables that the clean environment removes. `detect_host`, `host_session_id` and `clean_env` read it at call time. The behavior for today's hosts does not change.
- [x] `procinfo` is below `hostenv` in the Code Layout of `driver.md`, so move `hostenv` below `procinfo` in that diagram. `hostenv` imports no module of the package. Update the `procinfo` and `hostenv` rows of the table.
- [x] `autopilot_fence` removes each `ORCA_*` variable and the `orca` command from `PATH`. When the folder also holds other programs, keep them available. Only the tests of the Orca targets add a fake `orca`.
- [x] Add a layout test with the list of modules that may name Orca: `wake`, `account`, `hostenv`, `probe`, `jobs`, `chataccount`, `cli`, `watchdog`, `watchdogjob`, `wakeplan`, `wakecmd`, `supervisor/attention` and `doctor`. It fails on a new module.
- [x] Add a layout test: each host tool that a skill or reference names has a row with a fallback in `hosts.md`. Add the missing rows (for example `CronDelete`).
- [x] Test the hooks, watch, question, limit wake-up and recover flows with a Claude Code chat, a Codex chat and an unknown host with no hooks. A test adds an invented host to the table and changes no other code.
- [x] Docs: add "Add a new host" to `hosts.md`. The README, `hosts.md`, `control.md` and `recovery.md` say that any terminal works and that Orca is optional. `recovery.md` and `probe host-lifetime` name "end the chat" first, with the Orca profile switch as an example.
- [x] Run the test files of this task.

### Task 5: Wait for a lost network in the run

**Files:**
- Create: `autopilot_driver/netwait.py`, `autopilot_driver/supervisor/network.py`
- Create: `tests/test_autopilot_netwait.py`
- Modify: `autopilot_driver/supervisor/__init__.py` (mixin composition), `supervisor/core.py`, `supervisor/restore.py`
- Modify: `autopilot_driver/events.py`
- Modify: `tests/autopilot_fence.py`, `tests/test_autopilot_layout.py`, `references/driver.md`, `AGENTS.md`
- Modify: `autopilot/skills/autopilot-run/SKILL.md`, `references/recovery.md`

- [x] In `netwait.py`, find a network error of a CLI in the last 15 lines of a failed attempt. Claude: `Can't reach the API server`, `Unable to connect to API. Check your internet connection`, `Connection refused` with `a firewall or proxy may be blocking it`. Codex: `stream disconnected before completion: error sending request`. A phrase counts only in the shape of a CLI error line, never in the text of a model. Certificate and proxy login errors are not network errors.
- [x] Add the network check to `netwait.py` (see "Settled details"). `autopilot_fence` sets `AUTOPILOT_NET_CHECK=on`, so no test opens a connection. A test of a lost network patches the check or sets `off`. Write this rule in `AGENTS.md`, also for a shell or smoke command.
- [x] Add `AUTOPILOT_NET_CHECK` to `TEST_ONLY_HOOKS` and to its `driver.md` test in `test_autopilot_layout.py`. Add its row to "Test-Only Hooks" in `driver.md` and correct the number of variables there.
- [x] `classify` returns the category `network` after the login check. The error text is fixed text.
- [x] `supervisor/network.py` waits with pauses from 30 s to 5 min and starts the runner again when the check passes. It spends no restart and does not count for "same error three times". Add the mixin to the `Supervisor` class and its docstring in `supervisor/__init__.py`. It writes the event `network` at the start and `network-restored` at the end. A stop ends the wait.
- [x] Give both events a user text in `events.py`. Add their rows to the event table of `autopilot-run/SKILL.md`: post the line; the driver waits, so do nothing.
- [x] Add the rule for `failed` with the category `network` to that table and to `recovery.md`: when the network is on, run `AP resume <session>`. Change no plan and no code.
- [x] Keep the start time of the wait in the state and add it to `RESTORED_KEYS` and `ENDED_KEYS`. A resumed run continues the wait. Progress ends the wait record. After 24 hours the run is `failed` with the category `network`.
- [x] Test with a fake clock and a fake check: three or more network errors, then the same step goes on with no restart spent; the 24-hour cap; a restored wait with no real kill; a stop; model text, a certificate error and an unknown error keep the rules of today; the update lines of `network` and `network-restored`.
- [x] Run the test files of this task.

### Task 6: Wait for the network in the CI wait and wake an idle flow

**Files:**
- Create: `autopilot_driver/idlewake.py`
- Create: `tests/test_autopilot_idlewake.py`
- Modify: `autopilot_driver/handoff.py`, `ciwait.py`, `watchdog.py`, `flowcmd.py`, `flowwatch.py`
- Modify: `autopilot_driver/supervisor/attention.py`
- Modify: `references/orchestrator.md`, `recovery.md`, `limits.md`, `driver.md`, `hosts.md`
- Modify: `tests/test_autopilot_handoff.py`, `test_autopilot_wake.py`, `test_autopilot_watchdog.py`
- Modify: `docs/backlog/README.md`

- [x] A CI lookup that fails while the network check fails does not count toward the 10 errors. This check uses the host of the pull request URL, or its proxy, not the API host of Claude or Codex.
- [x] Put the flow-work check in `idlewake.py`. A flow has work left when it is `active`, `flow_finished` is false and no final report covers it. The report covers the flow while its `reported` time is newer than each claim and each session start. Thus a flow after "not now" or after a reported failed run has no work left.
- [x] The last activity of a flow is the newest of these times: `created` of the flow, each claim and release, each session start, the last supervisor write of each session (`guard.last_write`) and the watcher lease. Do not use `flow_activity`: it misses a chat that ended between two stages.
- [x] In `idlewake.py`, find a flow with work left, no watching chat, no live session, no waiting limit wake-up and no open question. A limit wake-up waits only while `wakeplan.sends_left` is true. Do not use `wakeplan.pending`: it stays true after the 4th line. Count 10 minutes of awake time from the normal gaps between checks. A long gap starts the count again.
- [x] Then check the network and send one line through `wake.deliver`, with fixed text and the flow id: `flow recover --flow <flow>`, then `flow next`. Send at most 3 more, 30 minutes apart. A new watch starts the count again.
- [x] Send no line to a stopped, `done` or finished flow, to a flow with no work left or no activity for 24 hours, or when the wake mode is `off`. The watchdog stays alive until the last wake line of such a flow.
- [x] `watchdog.py` has 591 of 600 lines. `idlewake` supplies its own `watch_pass` and `has_work`, as `wakeplan` does. `watchdog.py` only calls them.
- [x] Today only a session start and a limit wake-up start the watchdog, and it ends after 30 minutes with no work. Also start it in `flow start` and `flow next`, with `watchdogjob.session_start(common.flow_dir(flow))`.
- [x] `idlewake.has_work` counts each flow with work left and activity in the last 24 hours, also while a chat watches it and no runner exists (for example in the design stage).
- [x] A lingering supervisor also sends flow lines each 20 minutes after a run ends. Share `flows/<flow>/woke.json` with `idlewake`, so the chat gets one series. `idlewake` waits 5 minutes after a supervisor line, then writes `by: idle` in the mark. While the mark says `idle` and no later watch started, the supervisor sends no flow line for an ended run. A waiting question still gets its line.
- [x] Change `left_to_wake_up` in `supervisor/attention.py`. When `sends_left` is false and a run ended `done` or `failed` after the last wake line, the supervisor sends one line. It sends that line also when the mark says `idle`.
- [x] Add rows to `hosts.md` for the network wait, the idle wake and the watcher stop of a `done` flow. Each row names the path for other terminals, for Codex and for an unknown host.
- [x] Docs: `orchestrator.md` continues a worker that ended on a network or API error ("Continue a lost worker") and checks branch, pull request and CI first. Add "Sleep and Network Loss" to `recovery.md` with one table (what happens, who continues, what the user does). Link it from `limits.md`.
- [x] Test with a fake clock, check and wake target: at most 4 lines; no line while a chat watches, a question waits, right after a machine sleep, with no network, or for a stopped or finished flow; a CI wait goes on after 10 failed lookups; the idle wake fires after the 4th limit line; `flow start` and `flow next` start the watchdog (patch `session_start`); the watchdog stays alive for a design-stage flow with no session; a supervisor and `idlewake` make one series of lines.
- [x] Test the two rules: no line after "not now" or after a reported failed run of a simple flow; a line for a chat that ended between two stages (a done plan session, no claim that is active); a new claim after the report gives work again; no line after 24 hours with no activity; the check host with and without a session.
- [x] Add a test with a fake clock for a run that ends or fails after the last limit wake line: it sends one line, and no extra line before the last wake line. Delete `20261208-autopilot-wake-cap-silences-later-end.md` and its README line only when the test shows both of its criteria. Keep `20261208-autopilot-chat-only-limit-no-wake-up.md`: this wake does not use the reset time of the chat. Run the test files of this task.

### Task 7: Halfway check point: full suite and parallel proof

**Files:**
- Modify: `scripts/run_tests.py` (only the `ALONE` list), `.github/workflows/tests.yml` (only if the proof fails)
- Modify: test files with a failure, `docs/backlog/`

- [x] CI run 48176828324 of Task 1 (commit `c805caf`, parallel) found a race in the driver; fix it first. `PromptMixin.send` in `supervisor/prompts.py` writes to the runner and sets `self.consumed = len(self.buf)` after that. Under load the runner prints its next prompt between the write and that line. The prompt then counts as consumed: the session stays `running` and never asks. Failed because of it: on Windows `test_next_wakes_once_per_prompt_with_short_text`, `test_plan_question_revise_edit_accept` and `test_unanswered_prompts_take_recommendation_then_fallback` (`test_autopilot.py`), on Ubuntu `KilledAtAPrompt.test_at_the_reviewer_question_of_a_plan_review` (`test_autopilot_resume_kill.py`). Take the mark before the write, under the lock; a failed write keeps the old value. Check also that the next prompt of a two-line answer (`revise` with its text) is not asked by mistake. Add a fast in-process test: an input whose flush adds the next prompt to `buf`; that prompt is detected.
- [x] The same CI run on Ubuntu: `SwitchStop.waiting_in` in `test_autopilot_restore.py` patches `sleep` of the real `time` module. A `subprocess` wait with a timeout then also calls the fake sleep (1244 times under load), so the fake clock ends the wait. Patch only the `time` name that the supervisor module uses, not the module `time` itself. Look for the same pattern in the other tests of the suite, and fix each one that can count a sleep of `subprocess`.
- [x] Run `python3 -m unittest discover -s tests -v` once. Record the number of tests and the skips. Result (macOS, Python 3.9): 3714 tests, 2 skipped, 0 failed, 1866 s. Skipped: `FileLockRelease.test_an_open_reader_delays_the_removal` (only Windows) and `DriverLayout.test_every_import_is_the_standard_library_or_the_package` (needs Python 3.10).
- [x] Run `python3 scripts/run_tests.py` once. The number of tests and the skips must be the same. Result: the same 3714 tests and the same 2 skips, 0 failed, 657 s.
- [x] Run `python3 scripts/run_tests.py --by-class` once, and `python3 -m unittest tests.test_autopilot_launch.ProbeStart`. When all pass, delete `20261207-autopilot-tests-run-alone.md` and its README line. Result: 3714 tests, 2 skipped, 0 failed, 547 s; `ProbeStart`: 11 tests pass.
- [x] Fix each failure. A test that fails only under load goes in `ALONE`, with its evidence in a comment. Fix a test that shares a resource with another file. Result: no failure; `ALONE` did not change.
- [x] If the proof is not possible, put the sequential step back in `tests.yml` and record the reason in `docs/backlog/`. Result: not necessary, the proof passed.

### Task 8: Give each duplicate one implementation

**Files:**
- Modify: `autopilot_driver/answers.py`, `questions.py`, `design.py`, `flows.py`, `designstart.py`, `layout.py`
- Modify: `autopilot_driver/common.py`, `backlog.py`, `watch.py`, `hooks.py`, `flowwatch.py`, `flowtext.py`, `sessions.py`
- Modify: the modules that import `watch.one_line`
- Modify: `tests/test_autopilot_questions.py`, `test_autopilot_flowwatch.py`
- Modify: `tests/test_autopilot_flowcmd.py`, `test_autopilot_resume_match.py`, `test_autopilot_flows.py`, `test_autopilot_kill.py`

- [x] `questions.resolve` and `answers.build_answer` use one answer rule. The results and the error messages do not change. The check of an edited draft file stays in `answers.py`.
- [x] Replace `design.design_rel` with `layout.rel`.
- [x] Add `common.one_line` and remove `backlog.one_line`, `design.flat`, `watch.one_line` and `hooks.squash`.
- [x] Remove `flowtext.named()`: the report of `flowwatch` holds the shape that `tag()` reads. Remove `flows.queue_prompts`.
- [x] Change the tests that use the removed names. `test_autopilot_flowcmd.py` and `test_autopilot_resume_match.py` patch `sessions.queue_prompts`: patch a name that the launch calls at the same point. `test_autopilot_flows.py` and `test_autopilot_kill.py` call `flows.design_rel`: use `layout.rel`. Do not weaken these tests.
- [x] Test: a table of answers through both commands, `one_line` with empty and multi-line text, and the new report shape.
- [x] Run the test files of this task, also the four files with the removed names.

### Task 9: Test the gaps of merge, publish and questions

**Files:**
- Modify: `tests/test_autopilot_steps.py`, `test_autopilot_questions.py`, `test_autopilot_v2.py`

- [x] Test the interrupted merge recovery: a leftover merge, a published commit that is not in the repository, a second merge of a story, a rejected push of the design merge, and a remote that `design publish` cannot read.
- [x] Test the GitLab arguments of `publish.create_pr` with a fake `glab`.
- [x] Test `questions.settle` with `accept_error` and with a stale session branch.
- [x] Test each answer validation error.
- [x] For each new test, break the code for a short time and make sure that the test fails. Restore the code; `git diff` shows no driver change.
- [x] Run the test files of this task.

### Task 10: Test the gaps of guards, plan check, wake and imports

**Files:**
- Modify: `tests/test_autopilot.py`, `test_autopilot_steps.py`, `test_autopilot_wake_targets.py`, `test_autopilot_layout.py`
- Modify: `docs/backlog/README.md`

- [x] Test each guard of `run --step`: no flow, no flow record, no story, no worktree, wrong folder, wrong state, and `--step` with `--new-worktree`.
- [x] Test the other `check_plan` warnings: task-like headings beside tasks, a task with no test step, more than 20 tasks and double task numbers.
- [x] Test the kitty and iTerm wake branches, with the AppleScript quotes.
- [x] Check the standard-library-only rule on each Python version with a fixed list of module names. Add a no-cycle check for each file, also inside `supervisor/`.
- [x] For each new test, break the code for a short time and make sure that the test fails. Restore the code.
- [x] Delete `20261202-autopilot-review-test-gaps.md` and its README lines. Run the test files of this task.

### Task 11: Use one style for every report

**Files:**
- Modify: `autopilot/skills/autopilot/references/report.md`, `hosts.md`, `orchestrator.md`, `worker.md`, `recovery.md`, `limits.md`, `plan-check.md`, `reviews.md`, `control.md`, `preflight.md`
- Modify: the `SKILL.md` files of the autopilot skills that make a report
- Modify: `autopilot/README.md`, `autopilot/.claude-plugin/plugin.json`, `tests/test_autopilot_layout.py`

- [x] Add "Reports for the User" to `report.md`, with the rule and the table of Story 18.
- [x] The final report uses the `explain-summarize` style: a short linked Summary, then the explanation with diagrams and Notes. Each part, table and field stays in the same order. "Decided without you" stays first.
- [x] Each skill and reference that makes a report links to that part. Do not change the status layout in `monitoring.md`. Add no new report.
- [x] The built-in fallback in "Finding explain-summarize" (`hosts.md`) has the same layout. The length follows the size of the subject.
- [x] Update the `code-explainer` lines in the README and the reason in `optionalDependencies`. Do not change the version.
- [x] Add layout tests: each autopilot skill has the ASD-STE100 rule; each report of the table links to the rule; the status layout is unchanged; the final report keeps each part and field. Run the test files of this task.

### Task 12: Update documentation and backlog

**Files:**
- Modify: `AGENTS.md`, `autopilot/README.md`, `autopilot/skills/autopilot/references/driver.md`
- Modify: `docs/backlog/README.md`

- [x] `AGENTS.md`: add `scripts/run_tests.py`, the CI command and the rule for the host table.
- [x] README: describe the `done` state, the completed designs, the network wait and the idle wake.
- [x] `driver.md`: check that each new command, record and module is in the document.
- [x] Check that the backlog index matches the files. Record each new side finding. Result: 44 files and 44 links; no new finding.
- [x] Run the layout tests and `python3 scripts/validate_plugins.py`.

### Task 13: Verify acceptance criteria

**Files:**
- Modify: only files with a failure

- [x] For each bullet and each "Done when" item of Story 18, name the test or the document part that shows it. Result: see the table below. The tests also caught each of 23 sample breaks in a copy of the driver.
- [x] Run `python3 -m unittest discover -s tests -v` once, with no `ORCA_*` variable and no `orca` command. All tests pass. Result (macOS, Python 3.9): 3785 tests, 1 skipped (`FileLockRelease.test_an_open_reader_delays_the_removal`, only Windows), 0 failed, 1893 s.
- [x] Run `python3 scripts/validate_plugins.py`. Do not run the full suite a second time: Task 7 and the CI runs are the parallel proof. Result: 4 plugins and 12 skills are valid.
- [x] Check that the plugin version did not change and that the real epic did not move. Result: the version is 2.0.0 in both manifests, and `docs/designs/` did not change.

Evidence for each item of Story 18. A name with no `.md`, `.py` or `.yml` is a test class or a test. The test file is `tests/test_autopilot_<part>.py`, or `tests/test_autopilot.py` for the part `driver`.

| Item of Story 18 | Part | Shown by |
|---|---|---|
| Gap: interrupted merge recovery | `steps` | `MergeRecovery` |
| Gap: GitLab path | `steps` | `GitLabCreate` |
| Gap: `questions.settle` (`accept_error`, stale branch) | `questions` | `SettledAnswers` |
| Gap: answer validation errors | `questions` | `OneAnswerRule`, `ClosedPrompts` |
| Gap: `run --step` guards | `steps` | `RunStepGuards` |
| Gap: `check_plan` warnings | `driver` | `test_headings_like_tasks_beside_the_tasks_are_a_warning`, `test_a_task_with_no_test_step_is_a_warning`, `test_more_than_20_tasks_are_a_warning`, `test_double_task_numbers_are_a_warning` |
| Gap: kitty and iTerm wake | `wake_targets` | `KittyAndITerm` |
| Gap: standard library only, no import cycle | `layout` | `test_every_import_is_the_standard_library_or_the_package`, `test_no_file_imports_itself_through_other_files` |
| Duplicate: answer rule | `questions` | `OneAnswerRule` (both commands call `answers.answer_to`) |
| Duplicate: one-line helpers | `questions` | `OneLine` |
| Duplicates: `design_rel`, `named()`, `queue_prompts` | `flowwatch` | `test_the_report_has_the_story_titles_in_the_shape_that_a_tag_reads`; a search finds no removed name |
| `done` state: `design publish`, simple flow, `flow done` | `flowdone` | `DesignPublish`, `SimplePublish`, `FlowDone` |
| `flow next` ends with `FLOW done`, also while it waits | `flowdone` | `test_a_done_flow_ends_each_call_at_once`, `test_a_watcher_that_waits_ends_when_the_last_story_publishes` |
| Quiet hooks for a `done` flow | `flowdone` | `test_they_ask_for_no_watcher_of_a_done_flow` |
| `mark-reported --flow` | `flowdone` | `test_mark_reported_marks_each_session_of_the_flow` |
| Stop the watcher after the report | - | "End the Flow" in `orchestrator.md`, Step 6 of `autopilot/SKILL.md`, Step 5 of `autopilot-run/SKILL.md` |
| Move of a finished design, with its links | `designmove` | `test_the_publish_moves_the_design_and_corrects_the_links`, `test_a_second_publish_makes_no_second_commit`, `test_the_readers_of_the_design_find_it` (also `AP layout`) |
| Any terminal: tests with no Orca | `hosts`, `layout` | `NoOrca`, `test_only_the_listed_modules_name_orca` |
| Any terminal: documents, `probe host-lifetime` | `layout` | `test_the_documents_say_that_any_terminal_works`, `test_the_lifetime_check_ends_a_chat_of_any_host` |
| Any host: a fallback for each host tool | `layout` | `test_each_host_tool_has_a_row_with_a_fallback` |
| Any host: one table | `hosts`, `layout` | `test_a_new_row_is_a_new_host`, `InventedHost`, `test_the_host_table_is_the_only_place_of_the_host_variables` |
| Any host: main flows | `hosts` | `ClaudeCodeChat`, `CodexChat`, `UnknownHost` |
| Any host: "Add a New Host" | `layout` | `test_hosts_md_says_how_to_add_a_host` |
| Parallel CI run | - | `RunTests` in `tests/test_run_tests.py`, `tests.yml`, the results of Task 7. The CI proof is in "Post-Completion" |
| Lost network: the run waits | `netwait` | `test_network_errors_spend_no_restart_and_the_same_step_goes_on`, `test_after_24_hours_the_run_failed`, `Restored`, `test_the_text_of_a_model_is_no_network_error`, `test_every_other_error_keeps_its_rules` |
| Lost network: the CI wait | `handoff` | `test_a_lookup_with_no_network_is_no_error` |
| Lost network: the idle wake, at most 4 lines | `idlewake` | `test_four_lines_30_minutes_apart_and_no_more`, `test_a_new_watch_starts_the_count_again`, `TheWatchdogStays` |
| Lost network: no line (chat, question, sleep, stopped or finished flow) | `idlewake` | `NoLine`, `test_none_after_24_hours_with_no_activity` |
| Lost network: documents | `idlewake` | `test_the_section_on_sleep_and_network_loss`; "After a network or API error" in `orchestrator.md`, the link in `limits.md` |
| One report style | `layout` | `ReportStyle` (the Simplified English rule, the links, the status layout, the final report, the fallback, the README and `plugin.json`) |
| Deleted backlog items | - | Both files and their lines are gone. The index has 44 files and 44 links |

## Post-Completion

These items need no code change by the plan runner.

**CI proof (the story worker, after the publish):**
- Three CI runs in a row of the same code pass on Ubuntu, macOS and Windows.
- Get one sequential CI run of the same code. Push a temporary branch and start its `tests.yml` with `workflow_dispatch`.
- On that branch, split the run into several jobs by file pattern (`python -m unittest discover -s tests -v -p <pattern>`). Together, the patterns match each `tests/test_*.py` file exactly one time. Keep the timeout.
- On each system, add the test counts and the skips of these jobs. The parallel runs have the same number of tests and the same skips.
- Never merge the temporary branch, and delete it after the proof.
- Without this proof, put the sequential run back in `tests.yml` and record the reason in the backlog.

**Manual checks (the user, when possible):**
- A real laptop sleep with no network: the run goes on, and the watchdog wakes the chat.
- The real network error lines of Claude and Codex match the phrases.
- A Codex chat and a terminal without Orca.

**Later:**
- The final publish moves the real epic and marks the live flow as `done`.
- Story 19 does the version and the install check.
