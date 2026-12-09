# Wake the chat at the reset and continue the flow (Story 9)

## Overview

This plan builds Story 9 of `docs/designs/completed/20261206-autopilot-limit-recovery.md` (flow `flow-20261206-110659-9e29`, step 9).

It has five parts:

1. Wake the chat at the limit reset, then recover the flow.
2. The driver waits for runners, questions and CI checks. No worker waits.
3. `flow next` groups routine updates.
4. An expired login pauses the run. It spends no restarts.
5. Story workers get a prompt cache of 1 hour.

```
limit with a known reset
   |
   +--> chat: AP flow wake --at <reset + 2 min> + host wake tool
   |
   +--> watchdog (fallback): typed line -> orca agent send -> notification
                 |
                 v
      AP flow wake --fire --> account check --> quota probe --> flow recover
```

**Note:** The chat and the watchdog use one wake record. The first fire takes it. A second fire writes nothing and only prints the plan again.

## Hard rules (for the plan and for every task)

1. Tests and smoke tests never write, change or delete the live state folder `/Users/svtlv/.local/state/autopilot`, `$AUTOPILOT_STATE_DIR`, plan files or other worktrees. A test uses its own fresh temp folder under a new variable name. Never run `rm` on a variable that the runner set.
2. Write only in this worktree. Never write in `/Users/svtlv/Projects/cc-stuff`.
3. No dependency on Orca or on one agent host. Each feature has a path for other terminals and for Codex, in `hosts.md`.
4. Never read, copy, change or print a credential or token. Never log in or out. Never write to the real `~/.claude`, `~/.codex`, `~/.config/agrouter`, `~/.config/ralphex` or `~/.config/autopilot`. `claude auth status` is the only command allowed on the real login. Record no name, email or organization. Tests use fake profile folders and fake CLIs.
5. No test or run installs, starts or stops a real user job (launchd, systemd, Task Scheduler) or a watchdog for the live state root. None types into a real terminal, sends a real notification, or calls the real `orca`, `gh` or `glab`. Use fakes. Never change the installed plugin under `~/.claude/plugins`.
6. No new config key, config section, setup question or user-facing environment variable. Each new value is a built-in default.
7. No change to ralphex or agrouter. Never read `.ralphex/progress`.
8. Tests pass on macOS, Linux and Windows, with no Claude or Codex login on the machine. Tests are fast: few kill tests, few real-process tests, short waits through the test hooks.
9. Python 3.9 compatible, standard library only, small modules (about 600 lines at most, no import cycles; `tests/test_autopilot_layout.py`).

Side findings: fix a small issue inside the scope of this plan now. Record each other real issue in `docs/backlog/`, one file per item, and do not fix it here.

## Context

### Files involved

All driver paths are below `autopilot/skills/autopilot/scripts/autopilot_driver/`.

| New module | Content |
|---|---|
| `flowtext.py` | The `flow next` text, moved from `flowwatch.py` |
| `recovertext.py` | The `flow recover` text and command, moved from `recover.py` |
| `waitcli.py` | Parsers for `flow wake` and `flow handoff` |
| `wakeplan.py` | The wake record, due time, re-send, auto-arm |
| `wakecmd.py` | `flow wake --at` and `flow wake --fire` |
| `grouped.py` | Which updates are routine, and the 30-minute hold |
| `handoff.py` | The handoff record and its due check |
| `ciwait.py` | Check status of a pull request or merge request |
| `loginwait.py` | Login error phrases, login status, one login question |
| `supervisor/login.py` | The pause and resume of a session |

Other new files: `autopilot/agents/story-worker.md` and `tests/test_autopilot_wake_e2e.py`.

### Related patterns

- Reuse `watchdog.py`, `watchdogjob.py`, `jobs.py`, `journal.py`, `quota.py`, `quotadisk.py`, `acctswitch.py`, `chataccount.py`, `recover.py`, `notify.py`, `qnudge.py`, `flowwatch.py`, `watch.py`, `wake.py`, `supervisor/limits.py`, `supervisor/attention.py` and `routing.py`.
- Write state only through `common.atomic_write`, `write_json`, `append_jsonl` and `make_dirs`.
- Add each new module to the Code Layout diagram and table in `references/driver.md`, in the same task.
- A task that adds a supervisor method or mixin adds it to `SUPERVISOR_METHODS` in `tests/test_autopilot_layout.py`, in the same task.
- Tests import `tests/autopilot_fence.py`. A test file that does not import `test_autopilot` also imports `tests/temp_home.py`.
- Test hooks follow the `float(os.environ.get('AUTOPILOT_..._S', default))` pattern. They are for tests only.

### Dependencies

- Stories 1 to 6, 8, 10 to 14, 16, 17 and 20 are merged in this branch.
- Stories 7 and 15 run in parallel. They change `sessions.py`, `control.py` and `supervisor/core.py`. Put new code in new modules. Make only small edits in those files.
- `route-agent` (Story 16) still chooses the worker model.

### Settled details

- Wake margin: 2 minutes. Re-send: every 30 minutes, at most 3 times (epic section 7, rows 18 and 19).
- Wake record `flows/<flow>/wake.json`: `at`, `reset`, `reason`, `by`, `armed`, `account`, `cli`, `session`, `sends`, `taken`, `fired`, `handled`.
- `--at` is the wake time (reset plus margin), as ISO text or epoch seconds.
- A chat takes a wake-up with a `flow next` that starts after `at`, or with a fire. An old background `flow next` of a limited chat does not count.
- `claude auth status --json` (Claude Code 2.1.339) gives `loginExpiresAt` as ISO text. A logged-out profile gives exit code 1, `loggedIn: false` and `loginExpiresAt: null`. A really expired login cannot be made without a change of the login. So the driver also lets the user's answer resume the run.

## Development Approach

- **Testing approach**: Regular (code, then tests, in the same task).
- Complete each task before the next one.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: the tests of the task must pass before starting next task**: in each task, run the test files of the modules that the task changed, the layout tests (`tests/test_autopilot_layout.py`) and `python3 scripts/validate_plugins.py`. This is what "Run the project test suite" means in the tasks below.
- **Run the full suite** (`python3 -m unittest discover -s tests`) only at the end of Task 1, at the end of Task 7 and in Task 13. One full run takes 27 minutes or more. All tests must still pass before the reviews.

## Implementation Steps

### Task 1: Make room in the large modules

**Files:**
- Create: `flowtext.py`, `recovertext.py`
- Modify: `flowwatch.py`, `recover.py`, `cli.py`, `references/driver.md`, `tests/test_autopilot_recover.py`

- [x] Move `flow_text`, `question_lines`, `form_lines`, `answer_line`, `named` and `tag` to `flowtext.py`. Keep `flowwatch.flow_text` importable.
- [x] Import `tag` and `flow_text` into `flowwatch.py`. `flowtext.py` never imports `flowwatch.py`, so there is no import cycle.
- [x] Move `recover_text` and `cmd_flow_recover` to `recovertext.py`. Update `cli.py` and the tests.
- [x] Add both modules to the Code Layout diagram and table.
- [x] Update tests: the output of `flow next` and `flow recover` does not change.
- [x] Run the project test suite. It must pass before Task 2.

### Task 2: One delivery helper for the chat, with the Orca agent target

**Files:**
- Modify: `wake.py`, `flowwatch.py`, `flows.py`, `watchdog.py`, `supervisor/attention.py`, `qnudge.py`, `tests/test_autopilot_layout.py` (for a new supervisor method)
- Create: `tests/test_autopilot_wake_targets.py`

- [x] Add `wake.own_agent()`. It needs `ORCA_AGENT_SESSION_ID` and an `orca` command (`ORCA_CLI_COMMAND`, else a lookup on `PATH`).
- [x] Record this target in `flow.json` from `flow start` and `flow next`. Drop it when a new owner has none.
- [x] Store the agent id together with the resolved `orca` path, as `tab['bin']` does. The supervisor and the watchdog have no `ORCA_*` variable.
- [x] Drop the old `tab` when the owner changes and the new owner has none. Today `fresh['tab'] = tab or fresh.get('tab')` keeps a stale pane.
- [x] Add one delivery helper with this order: typed line, then `orca agent send <id> <text>`, then notification. A missing or failed command goes to the next target.
- [x] Send only fixed text and the flow id. Never send repository text.
- [x] Use the helper in the watchdog, the supervisor wake line and the question nudge.
- [x] Write tests with fakes: tmux tab, plain terminal, fake `orca`, failing `orca`, Codex without Orca.
- [x] Test a new owner with no tab: nothing goes to the old pane, and the line goes to `orca agent send`.
- [x] Run the project test suite. It must pass before Task 3.

### Task 3: The wake record and `flow wake --at`

**Files:**
- Create: `wakeplan.py`, `wakecmd.py`, `waitcli.py`, `tests/test_autopilot_wake.py`
- Modify: `cli.py`, `mirror.py`, `references/driver.md`

- [x] Add the wake record in `wakeplan.py`: read, write, due check, taken, margin of 2 minutes.
- [x] Add `AP flow wake --flow <flow> --at <time> [--reason <text>]` as a journaled operation. The same time again changes nothing.
- [x] Store in `cli` and `session` the tool and the session of the limit episode that arms the wake-up.
- [x] Write a decision of kind `wake` (time, reason) once for each armed wake-up.
- [x] Add `wake.json` to `mirror.MIRRORED`. Ensure the watchdog through the existing fenced path.
- [x] Write tests: arm, arm twice, a kill between the journal steps, bad time text, a stopped flow.
- [x] Run the project test suite. It must pass before Task 4.

### Task 4: The watchdog wakes the chat

**Files:**
- Modify: `watchdog.py`, `wakeplan.py`, `supervisor/attention.py`, `references/driver.md`, `tests/test_autopilot_wake.py`, `tests/test_autopilot_layout.py` (for a new supervisor method)

- [x] Put the wake pass and its read-only work check in `wakeplan.py`. `watchdog.py` has 598 of 600 lines, so add only short calls there.
- [x] Replace the empty `watchdog.wake_point` with a call of the wake pass.
- [x] Count a pending wake-up as work in the check loop and in `new_work()`, so the watchdog does not exit.
- [x] Keep `wakeplan` below `watchdog` in the Code Layout. `wakeplan.py` never imports `watchdog.py`.
- [x] Arm a record from the open limit episodes of a flow, when the chat armed none. Use `resets_at`, else the disk record. Make no model call.
- [x] At the due time, deliver the line. Send it again every 30 minutes, at most 3 times, until a chat takes it.
- [x] Cancel the record when the flow stops or finishes, or when the chat account changes.
- [x] Add each reset to `handled` after a fire, a take, the re-send cap or a cancel. On a fire, add also each passed reset of the open limit episodes.
- [x] Never arm a handled reset again by itself. A failed session keeps its `limit` record after a long limit.
- [x] Before `at`, the supervisor types a wake line only for a real event: a waiting question, `done`, `failed`, `stopped` or `stalled`.
- [x] Before `at`, type no other line, also not for `limit`, although `WAKE_EVENTS` holds it.
- [x] From `at` until a chat takes the record, only the watchdog sends the wake line. A waiting question is an exception.
- [x] Write tests with a fake clock: right time, only once, the cap, and the four target cases of "Done when".
- [x] Test that a handled reset is not armed again, and that a `limit` event before `at` types no line.
- [x] Run the project test suite. It must pass before Task 5.

### Task 5: The wake path in `flow next` and `flow wake --fire`

**Files:**
- Modify: `flowwatch.py`, `flowtext.py`, `wakecmd.py`, `waitcli.py`, `tests/test_autopilot_wake.py`

- [x] On a limit with a known reset, `flow next` prints the exact `AP flow wake ... --at <time>` command.
- [x] On a reset more than 6 hours away, `flow next` prints `LONG LIMIT` and tells the chat to ask the user.
- [x] `flow next` returns at the due time with a `WAKE` line. Such a start after `at` marks the record taken.
- [x] Add `AP flow wake --flow <flow> --fire`: account check, then quota probe. When still limited, arm the new reset. Else print the `flow recover` plan.
- [x] Call `quota.probe(cli, session)` with the values of the wake record. With no arguments it reads other tools and other flows.
- [x] Record each fire once, with the wait in minutes.
- [x] A second fire writes nothing and prints the read-only `flow recover` plan again. So a kill before the output loses no plan.
- [x] Write tests: free quota, limited quota, account switch, double fire, `NO NEWS` before the due time.
- [x] Test the printed `flow wake` command, and `LONG LIMIT` for a reset more than 6 hours away.
- [x] Test that the probe gets the tool and the session of the limit episode.
- [x] Run the project test suite. It must pass before Task 6.

### Task 6: Grouped updates and long waits

**Files:**
- Create: `grouped.py`, `tests/test_autopilot_grouped.py`
- Modify: `flowwatch.py`, `watch.py`, `cli.py`, `supervisor/scan.py`, `supervisor/restore.py`, `supervisor/attention.py`, `references/driver.md`, `references/worker.md`, `references/hosts.md`, `tests/test_autopilot_layout.py` (for a new supervisor method)

- [x] Define the routine kinds: task, phase, commit, plan review rounds, review skip, router and heartbeat events. Each other kind that is not quiet is important and returns at once: a question, an `error`, a restart, a failure, a stop, a limit, a login problem, a stall, an automatic answer, a lost process, a story state change and a finished run.
- [x] Use these routine event kinds: `task-start`, `task-done`, `task-waiting`, `all-tasks-done`, `phase-start`, `commit`, `plan-review`, `review-skip-queued`, `review-skipped`, `router-warning`, `router-fallback`, `heartbeat`. A `plan-review` event with `warning` set is important.
- [x] Hold routine updates for 30 minutes or until an important finding. Do not move a session cursor before the lines are printed.
- [x] Print the router warning once for each run (`router_warned`, restored after a restart).
- [x] In `attention.needs_chat`, ignore `task-done`, `phase-start`, `all-tasks-done` and `router-fallback` for a flow session, although `WAKE_EVENTS` holds them.
- [x] Set the `question wait` default to 540 seconds, below the 10-minute command limit of Claude Code. `next --worker` returns no routine events.
- [x] In `worker.md` and `hosts.md`, give the timeout for each host. Claude Code: the default, with a Bash timeout of 600000 ms.
- [x] Codex: `--timeout 6900`, and poll the same process. Other hosts: a `--timeout` below the command limit, 240 when the limit is unknown.
- [x] Leave `next` of a standalone chat run unchanged.
- [x] Write tests: order, 30-minute flush, each important case returns at once, a kill keeps held lines, `--timeout 0` does not flush, one router warning.
- [x] Test that an unwatched flow session wakes no chat for the four routine kinds, and test the `question wait` default.
- [x] Run the project test suite. It must pass before Task 7.

### Task 7: The driver waits for runners and questions

**Files:**
- Create: `handoff.py`, `tests/test_autopilot_handoff.py`
- Modify: `waitcli.py`, `flows.py`, `flowwatch.py`, `flowtext.py`, `recover.py`, `references/driver.md`

- [x] Add `AP flow handoff --flow <flow> --worker <label> (--session <id> | --question <id>) --next "<text>"`. Store it on the worker claim with stage, step, branch and folder.
- [x] A claim with a handoff keeps its lease. It never shows as `QUIET WORKER` or `NO WORKER`.
- [x] A session handoff is due on done, failed, stopped, lost, stalled or an open prompt without a question. It follows the resume chain. A question handoff is due when the question closes. A worker that relayed a runner prompt hands off the session, not the question, because the queue sends that answer to the runner.
- [x] Refuse `--question` for a question that holds a `session`. The error names `--session`.
- [x] Before a lost session makes the handoff due, follow the resume chain and check `acctswitch.explains_loss`. An account switch stops a session with no end status.
- [x] `flow next` prints `WORKER NEEDED <label>` once. `flow recover` gives a brief with the handoff record and the same label. It counts no restart.
- [x] Reset the `WORKER NEEDED` mark for a new chat, as `flow_next` does for `lost` and `lapsed`.
- [x] While a handoff is not due, `flow recover` gives no `watch` or `question wait` item for it. A `blocked` item of an account switch stays.
- [x] Write tests: no worker between start and end of a long run, each due state, a relayed runner prompt, a new claim clears the handoff.
- [x] Test `flow recover` with a live session and with an open question: no item. Test a new chat and an account switch.
- [x] Run the project test suite. It must pass before Task 8.

### Task 8: The driver waits for CI

**Files:**
- Create: `ciwait.py`
- Modify: `handoff.py`, `waitcli.py`, `flowwatch.py`, `recover.py`, `references/driver.md`, `tests/test_autopilot_handoff.py`

- [x] Add `--ci <pull request URL>` to `flow handoff`.
- [x] Read checks with `gh pr view <url> --json state,statusCheckRollup`, or with `glab mr view` and its pipeline status. Reuse the `remotes` helpers.
- [x] Poll about once a minute inside `flow next`, with no model call. Store the result.
- [x] Due on passed, failed, closed or merged, on no checks after 5 minutes, and after 10 lookup errors.
- [x] While a CI handoff is not due, `flow recover` gives no `merge` item for its open pull request.
- [x] Write tests with fake `gh` and `glab`: each result, a long CI wait with no worker, no `merge` item before the checks end.
- [x] Run the project test suite. It must pass before Task 9.

### Task 9: Expired login

**Files:**
- Create: `loginwait.py`, `supervisor/login.py`, `tests/test_autopilot_login.py`
- Modify: `supervisor/core.py`, `supervisor/__init__.py`, `supervisor/prompts.py`, `supervisor/restore.py`, `common.py`, `events.py`, `references/driver.md`, `tests/test_autopilot_layout.py`

- [x] Detect the specific login phrases of Claude and Codex in the joined last lines, so wrapped text matches. Keep the existing "Not logged in" executor fallback.
- [x] Return the category `login` before `fatal`. Spend no restart.
- [x] In `core.run`, keep the `CODEX_DOWN_RE` branch first. In an external review of a non-Codex executor, a Codex login error skips the review.
- [x] Each other login error pauses the session.
- [x] Add the `login` mixin and each new method to `SUPERVISOR_METHODS`.
- [x] Pause the session. Emit `login`, send a script notification with the login command, and add one untimed question for each tool and account. A session whose flow has no `flow.json` (a standalone plan or run) shows it as its own untimed prompt. The question, the events and the notification hold no account name or email.
- [x] Check with `claude auth status --json` or `codex login status`. Keep only the login flag and expiry.
- [x] Store the first login status at the start of the pause. Keep it through a restart of the supervisor.
- [x] Resume the exact step on the user's answer, or when the status changes from the first one to a good one or a new expiry. Cancel the question and emit `login-restored`.
- [x] A status that is already good at the start causes no resume. Without this rule the session can loop with no restart limit. An account switch (`acctswitch.py`) during the pause and the end of the pause never both restart the session.
- [x] Handle the switch message in `supervisor/login.py`. After this message, start no runner. Add no code to `acctswitch.py`.
- [x] Cancel the login question when no session waits for it.
- [x] Write tests with fake CLIs: the wrapped 2026-12-08 message, one question for two sessions, a standalone session, no restart used, a restart of the supervisor during the pause, an account switch during the pause.
- [x] Test a good status at the start of the pause, and a Codex login error during an external review.
- [x] Test that no output holds the name or email of the fake account.
- [x] Run the project test suite. It must pass before Task 10.

### Task 10: Prompt cache of the story workers

**Files:**
- Create: `autopilot/agents/story-worker.md`, `tests/test_autopilot_story_worker.py`
- Modify: `handoff.py`, `recover.py`, `references/orchestrator.md`, `references/hosts.md`

- [x] Create the agent with `name`, `description` and the nested block `experimental:` / `cacheTtl: 1h`. Set no model and no tools.
- [x] A story worker is only a worker with the role `story <id>`. The `simple`, `design` and `final` workers are general workers.
- [x] In `orchestrator.md`, start each story worker as `autopilot:story-worker` with the model and effort of `route-agent`.
- [x] In `hosts.md`, start a general worker in Codex and in other hosts.
- [x] Name the agent type in the recover brief of a story worker. Other workers, also the `simple` worker, do not change.
- [x] Write tests for the frontmatter, the brief of a `story` and of a `simple` worker, and the documents. Run `python3 scripts/validate_plugins.py`.
- [x] Run the project test suite. It must pass before Task 11.

### Task 11: Preflight, doctor and report

**Files:**
- Modify: `doctor.py`, `report.py`, `references/preflight.md`, `references/report.md`, the doctor and report tests

- [x] Add a `wake` key to `doctor`. State that autopilot cannot confirm a host auto continue, and name the fallback target of this terminal.
- [x] In `preflight.md`, say this once and name the fallback.
- [x] Add a `waits` list to the report: reason, armed time, fire time, minutes waited. Do not count `wake` decisions as decisions without the user.
- [x] Write tests for both outputs, with and without a wait.
- [x] Run the project test suite. It must pass before Task 12.

### Task 12: End-to-end test

**Files:**
- Create: `tests/test_autopilot_wake_e2e.py`

- [x] Build on `EndToEnd` of `tests/test_autopilot_e2e.py` with the fake runner, fake `gh` and fake hosts.
- [x] Run one story with no loss and one with a limit, a chat end, a supervisor kill, a watchdog kill and an account switch.
- [x] Check the same end state: one push, one pull request, one merge. Each runner argv restarts only after its loss.
- [x] Add a quiet run of N hours with a fake clock: at most a few chat or worker returns, and no model call by watchdog or probe.
- [x] Run the project test suite. It must pass before Task 13.

### Task 13: Verify acceptance criteria

- [x] Check each bullet and each "Done when" item of Story 9 against a test or a document. (The chat and worker rules of the references, and the two backlog deletions, are Task 14 items.)
- [x] Check the token budget table of epic section 3 against the new waits.
- [x] Run `python3 -m unittest discover -s tests`.
- [x] Run `python3 scripts/validate_plugins.py`, `claude plugin validate .` and `claude plugin validate ./autopilot`.
- [x] Confirm at least 80% test coverage of the new modules. If no coverage tool is present, check that each public function has a test. (No coverage tool: a standard-library line tracer gave 97% in total, at least 88% for each module.)

### Task 14: Update documentation and backlog

**Files:**
- Modify: `autopilot/README.md`, `references/limits.md`, `orchestrator.md`, `worker.md`, `hosts.md`, `control.md`, `recovery.md`, `driver.md`
- Modify: `autopilot/skills/autopilot-plan/SKILL.md`, `autopilot/skills/autopilot-run/SKILL.md`, `autopilot/skills/autopilot-design/SKILL.md`
- Modify: `docs/designs/completed/20261206-autopilot-limit-recovery.md`, `docs/backlog/README.md`, `docs/backlog/20261207-autopilot-worker-restart-has-no-budget.md`
- Delete: `docs/backlog/20261204-autopilot-flow-no-auto-continue-after-limit.md`, `docs/backlog/20261202-autopilot-supervisor-dies-with-chat.md`
- Create: two backlog items in `docs/backlog/`

- [x] In `limits.md` and `orchestrator.md`: never leave a limited flow without an armed wake-up. Record it, then arm the host tool. A reset more than 6 hours away still asks the user.
- [x] Document the wake path (`SendMessage` in Claude Code, a new worker with the brief in Codex), the handoff, grouped updates, the login pause and long waits.
- [x] In `worker.md`, a worker ends after it starts a plan, run or CI wait. After a relayed runner prompt, it hands off the session.
- [x] Put the same handoff rule in the three `SKILL.md` files. Replace each worker wait with `question wait` or `next --worker`.
- [x] In `hosts.md`, give each feature a path for Codex and for other terminals.
- [x] Delete the two backlog files and their README lines. Fix each link to them. Mark rows 18 and 19 of epic section 7 as settled.
- [x] Add a P3 backlog item: the watchdog does not compare the selected Orca profile (Story 6 "Detection", only with Orca). Do not build it.
- [x] Add a P3 backlog item: a chat-only limit with no runner limit episode gets no wake-up.
- [x] Run the project test suite and the validator.

## Post-Completion

These checks are manual:

- Wake a real chat after a real limit, in Orca, in tmux and in a plain terminal.
- Check a Codex chat with the watchdog fallback.
- Check the login pause at the next real expired login.
- Check that a real story worker gets the 1-hour cache.
- Check the CI wait with a real pull request (`gh`) and a real merge request (`glab`). The tests use fake tools.
- Run `AP probe host-lifetime` in a real Orca chat (`references/recovery.md`). It was the one open check of the removed supervisor backlog item.
