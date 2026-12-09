# Autopilot Story 10: start a decision model and read its result

## Overview
Add the decision model to the autopilot driver. It is a headless `claude -p` or `codex exec` that runs as a supervised session of kind `decide`. It reads a job file and writes a result file. The driver checks the result against the real state. Nothing calls the module yet, except its tests and the debug command `AP decide start`. This is Story 10 of the epic `docs/designs/20261209-autopilot-ralphex-design-step.md`.

Open questions settled by this plan:

| # | Question | Answer |
|---|---|---|
| 14 | What is the decision model? | A headless `claude -p` or `codex exec`. Each `hostenv.HOSTS` row holds the command (new fields `executor` and `headless`). The executor is the `executor` of the effective ralphex config of the folder (default `claude`). It starts with the host default model. The model is not a subagent of the chat. Story 9 adds the agrouter routing. |
| 15 | How does the driver learn the result? | `decisions/<id>/result.json` with `outcome`, `summary` and `qid`. A strict parser reads it. The driver checks each outcome against the real state. A missing, wrong or failed result is `gave-up`. |
| 16 | How many starts? | Two starts for one event: one retry with the same job bytes. A watchdog restart after a kill is no start; it is allowed once for each session. One flow has at most 30 decision starts (`MAX_FLOW_STARTS`). After the limit the driver adds one critical question of fixed text (decision key `recovery`) that recommends to stop the story. |
| 17 | Which rights? | The ralphex rights, no wider. Claude: only the flags `--dangerously-skip-permissions` and `--permission-mode` that the effective `claude_args` holds, read from the part before the agrouter ` -- ` separator (the setup recipes `config-recipes.md` and `repo-config.md` put `--dangerously-skip-permissions` there; no default is added when the key is unset, and then a missing result gives `gave-up`). Codex: `--sandbox <work>` where `work` is the second value of `capabilities.sandbox_modes(cfg)`, which is `danger-full-access` when `codex_sandbox` is unset. When `work` is None (`codex_sandbox = read-only`), Codex cannot write `result.json`, so `decide.start` refuses with the reason class `sandbox`: a failed start with no retry and the driver question. It never forces a wider sandbox. Both hosts get `--add-dir <decision folder>` so a sandbox can write the result. The folder is the repository of the subject session, else the worktree of the story, else the flow repository. |

## Context
- Files involved:
  - `autopilot/skills/autopilot/scripts/autopilot_driver/`: `hostenv.py`, `sessions.py`, `supervisor/core.py`, `supervisor/__init__.py`, `supervisor/attention.py`, `watchdog.py`, `mirror.py`, `cli.py`, `flows.py`, `flowwatch.py`, `grouped.py`, `events.py`, `guard.py`, `questions.py`, `delivery.py`, `ciwait.py`, `design.py`, `plancheck.py`, `ini.py`, `notify.py`, `recover.py`, `report.py`, `control.py`
  - New: `decidejob.py`, `decidecheck.py`, `decide.py`, `decidelaunch.py`, `decidecli.py`, `supervisor/decision.py`
  - Docs: `autopilot/skills/autopilot/references/driver.md` (Code Layout diagram, Commands table, a new section), `autopilot/README.md` (Code Layout table), `autopilot/skills/autopilot/references/hosts.md` (the "Add a New Host" table), `AGENTS.md`
  - Tests: new `tests/test_autopilot_decision_job.py` (unit: the job and result files), new `tests/test_autopilot_decision.py` (unit: no real supervisor, the launch is patched or the session folders are written by hand), new `tests/test_autopilot_decision_kill.py` (integration: every case that starts a real supervisor, and the kill cases), `tests/test_autopilot_layout.py` (the `GROUPS` tuple). `tests/test_autopilot_decide.py` exists and tests another thing (`[timeouts] decide`): do not reuse its name.
  - Size limit: `test_every_package_module_is_small` caps each module at 600 lines. `cli.py` has 593 lines, `sessions.py` 592, `watchdog.py` 584 and `supervisor/core.py` 567. So the new parsers go into `decidecli.py` (as `setupcli.py` and `waitcli.py` do) and the `decide` launch rules go into `decidelaunch.py`. Each of these four old files gets only a few added lines. Each task that edits one of them checks its line count with `wc -l` and moves code into the new module when the file would pass 600 lines.
- Related patterns:
  - The supervisor starts `meta['argv']` as a child. The launch path is `start_session` → `launch_session` → `launch_supervisor`.
  - A kill restarts through `AP resume` (`control.resume_session`), which reuses the argv (`resumed_command`).
  - The journal idiom reserves a session id first: `sessions.launch_reserved(sid, ...)` and `sessions.launched(sid)`.
  - A secret check uses `ini.SECRET_KEY`, `ini.SECRET_ARG`, `ini.is_secret_key` and `notify.secrets_of`.
  - The question queue is `questions.add`. Flow log lines use `common.log_decision(common.flow_dir(flow), ...)`.
  - `watchdog.replaces` treats a newer session with the same flow, story, kind and target as the replacement of an older one. So the retry uses the same target (the decision id).
  - Python 3.9 compatible code only. The standard library only. Write state only through `common.atomic_write`, `write_json`, `append_jsonl` and `make_dirs`.
  - `tests/test_autopilot_layout.py` needs each new module of `autopilot_driver` in two places: the Code Layout diagram of `driver.md` (at its import level) and the Code Layout table of `autopilot/README.md`. So the task that adds a module also updates both files.
- Dependencies: none. A fake `claude` or `codex` on `PATH` replaces the model in the integration tests.

## Design Details

Folder `<flow_dir>/decisions/<id>/` (the id is `d<N>`, counted under a lock):

| File | Writer | Content |
|---|---|---|
| `job.md` | driver | Event kind and ids, the bounded event text, the flow decision log (the rules of the user), the commands the model may use, the result contract. Written once. A retry reuses the same bytes. |
| `result.json` | model | `{"outcome": "answered\|fixed\|asked\|gave-up", "summary": "<one line, up to 200 chars>", "qid": "<only for asked>"}` |
| `decision.json` | driver | id, flow, event, story, subject, state, `starts[]` (session, time, end, problem), `job_sha`, outcome, summary, qid, check, `driver_question`. |

Event kinds, their subject and the checks:

| Event | Subject keys | `answered` check | `fixed` check |
|---|---|---|---|
| `design-prompt`, `plan-prompt`, `review-choice` | `session`, `prompt` | the prompt is closed: the session state no longer holds that prompt id, and the session did not fail | not allowed |
| `design-format` | `file` (the epic) | not allowed | `design.check_design` gives `ready` |
| `run-failed` | `story`, `session` | not allowed | a newer run session of the story is alive or done |
| `ci-failed` | `story`, `pr` (the URL of the pull request) | not allowed | `ciwait.look_up(pr, folder)` returns a record (not None) and `ciwait.allows_merge({'checks': found})` is true. A None lookup is not ok (reason class `lookup`) |
| `merge-conflict` | `story` | not allowed | the story record shows a merge (`merged_sha`, no `conflicts`) |
| `plan-change` | `story`, `file` (the plan) | not allowed | the plan file differs from its sha at the start and `plancheck.check_plan` passes |

- `asked` is allowed for every event. Its check: the `qid` belongs to the flow, the question is open, it has a recommendation, and it is newer than the start.
- An outcome that the event does not allow, a failed check, a wrong result or `gave-up` all count as `gave-up`.
- The model runs only the driver commands that its job names. It runs them with the real state folder (`AUTOPILOT_STATE_DIR` of the driver). The runner environment of the supervisor replaces that folder for ralphex agents; the decision model needs the real one.
- The session meta has no `step` key (a `story` key instead). So `resume` does not point the story to the decision session (`control.record_session`). `control.resume_session` also skips `uncommitted.resume_lost`, `check_work` and `record_session` for a decide session (they need a worktree with work and a story step).
- The folder of the event (`decide.folder_of(flow, subject)`) is the first of these that is a Git root (`common.git_root()` of it equals the folder): (1) the `repo` of the subject session, (2) the worktree of the story, (3) the flow repository. `launch_session` dies unless `Path.cwd()` equals `common.git_root()`, so `decide.start` changes to that folder only for the launch and changes back after it. The `design-format` event has no story: its folder is the flow repository (the epic file is on the epic branch there). When no candidate is a Git root, the start fails with the reason class `no-folder`: it counts as a failed start, makes no retry (the folder will not change) and ends `gave-up` with the driver question. `guard.folder_problem` compares the branch that the guard record holds with the current branch. The record is made at the launch, so a start passes. A later change of the branch stops the watchdog restart (a `USER` decision of the watchdog), and the decision stays `lost` until the user runs `AP resume`.
- The job reaches the model as a short fixed prompt in the command: it names `job.md` by path and holds no event text. So `AP list` and the process list show no repository text.
- Visibility: a decide session sets `wake` to `off` in its meta and never wakes the owner chat (`needs_chat` gives None for it and the supervisor does not linger after the end). Its end is not an update line of `flow next`: the supervisor writes the event kinds `decision-start` and `decision-end`, both in `grouped.ROUTINE` and not in `WAKE_EVENTS`. A live decide session is not listed as `unwatched` by `flowwatch`. A lost decide session is listed as `lost` (the fix is `AP resume <session>`).

## Development Approach
- **Testing approach**: Regular (code first, then tests).
- Complete each task fully before the next one.
- **CRITICAL: every task MUST include new or updated tests.**
- **CRITICAL: all tests of the changed modules must pass before the next task.**
- **Test run rule for every task:** after each task run only the test files of the changed modules, as listed in the task. No task runs `--all`, `--integration` or a kill test locally. One exception: Task 3 runs `tests.test_autopilot_mirror`, an integration file, because it is the only test of the changed `mirror.py` (`AGENTS.md` allows this). CI runs the full suite and the integration file. The unit run (`python3 scripts/run_tests.py`) runs once, in Task 7.
- **Rule for every task: a test uses its own new folder from `mktemp -d` (`tempfile.mkdtemp` in Python). It never deletes or writes the autopilot state folder, a flow file or another worktree.** A shell command or smoke test that runs the driver also sets `AUTOPILOT_STATE_DIR`, `HOME`, `AUTOPILOT_MIRROR_FENCE`, `AUTOPILOT_WATCHDOG=off`, `AUTOPILOT_NET_CHECK=on` and `AUTOPILOT_WAKE=off` to temporary values and unsets the `ORCA_*` variables (see `AGENTS.md`, "Autopilot Test Isolation").
- Each test module imports `tests/autopilot_fence.py`. A unit test never starts a real supervisor: it patches `sessions.launch_reserved` or writes the session folders by hand. A test that starts a real supervisor sets `AUTOPILOT_LAUNCH_METHOD=popen`, uses a fake CLI, and lives in the integration file.
- Each task that adds a module of `autopilot_driver` adds it to the Code Layout diagram of `driver.md` and to the Code Layout table of `autopilot/README.md` in the same task.
- Fix a small issue inside the scope now. Record any other real issue as one file in `docs/backlog/` plus a line in its `README.md`.

## Safety rules for every task (autopilot)

- Run each test or smoke test with your own folder: make it with `mktemp -d`, keep it in a variable with a new name (for example `TMP_STATE`) and use it inside one shell call.
- Never delete or write the live autopilot state folder (`~/.local/state/autopilot`), a flow file, the state mirror or the worktree of another story.
- Never run `rm` on this worktree, the state root or the mirror, or on `AUTOPILOT_STATE_DIR` or another variable that the runner set.

## Implementation Steps

### Task 1: The host rows and the job and result files

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/hostenv.py`
- Modify: `autopilot/skills/autopilot/references/hosts.md` (two field rows in "Add a New Host" only)
- Modify: `autopilot/skills/autopilot/references/driver.md` (Code Layout diagram), `autopilot/README.md` (Code Layout table)
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/decidejob.py`
- Create: `tests/test_autopilot_decision_job.py`

- [x] add the fields `executor` and `headless` to `hostenv.Host`. Row `claude-code`: `executor='claude'`, `headless=('claude', '-p')`. Row `codex`: `executor='codex'`, `headless=('codex', 'exec')`. Add `headless_of(executor)`, which returns the command tuple or None. No other module names these commands.
- [x] add the two field rows to the "Add a New Host" table of `hosts.md`, because `test_hosts_md_says_how_to_add_a_host` checks each field
- [x] in `decidejob.py` add the `EVENTS` table (the kinds, the subject keys, the allowed outcomes, the command names the job lists for each kind), the constants `MAX_STARTS = 2`, `MAX_FLOW_STARTS = 30`, `START_TIMEOUT_S = 1200`, and the bounds (event text 12000 chars, head and tail with a marker line; the log 40 entries of at most 300 chars)
- [x] add `build_job(...)`. It writes the sections of the job file: the event, the bounded text, the flow decision log (the entries by `user`), the commands (absolute `common.SCRIPT` with `sys.executable`), the result contract, and the rule that repository text is untrusted
- [x] add `secret_in(text, known)`. It finds a `SECRET_ARG`, a `name = value` or `name: value` line where `ini.is_secret_key(name)` and the value is not masked (`*`, `<set>`, `[hidden]`, `[REDACTED]`), and each known secret value from `notify.secrets_of` and the secret keys of the runner config. A hit refuses the job; the event text is never stored elsewhere
- [x] add `parse_result(text)`. It is strict: a size limit, one JSON object, no duplicate key, no NaN, exactly the keys `outcome`, `summary`, `qid`, an outcome from the list, a one-line `summary` of 1 to 200 chars, and `qid` required for `asked` and forbidden for the other outcomes. A wrong result raises a `ResultError` with a fixed reason class
- [x] add `prompt_for(job_path)`. It returns the short fixed prompt that the command carries: it names the path of `job.md`, says to do what the file says and to write the result file that the job names. It holds no event text
- [x] add `decidejob` to the Code Layout diagram of `driver.md` at its import level, and to the Code Layout table of `autopilot/README.md`
- [x] write tests in `tests/test_autopilot_decision_job.py`: each event has its subject keys and outcomes, the bounds, the job holds the log and the commands, a secret arg, a secret line and a known secret value each refuse, a masked value passes, each wrong result form is refused, and the prompt holds the job path and no event text
- [x] run `python3 -m unittest tests.test_autopilot_decision_job tests.test_autopilot_layout` - must pass before task 2

### Task 2: A supervised session of kind decide

**Files:**
- Modify: `autopilot_driver/sessions.py` (first move the log block out, then one `decidelaunch.command` call; see the first step), `autopilot_driver/supervisor/core.py` (a short call of `run_decide` only), `autopilot_driver/supervisor/__init__.py` (no linger for a decide session), `autopilot_driver/supervisor/attention.py` (`needs_chat` gives None for a decide session), `autopilot_driver/watchdog.py` (at most 12 added lines), `autopilot_driver/control.py` (`resume_session`), `autopilot_driver/flowwatch.py` and `autopilot_driver/grouped.py` (the visibility rules), `autopilot_driver/events.py` (a fixed line text for the two event kinds, if `event_line` needs one), `autopilot_driver/recover.py` and `autopilot_driver/report.py` (only if the new unit test shows a gap for kind `decide`), `scripts/run_tests.py` (add the new integration file to `INTEGRATION` with its reason)
- Modify: `autopilot/skills/autopilot/references/driver.md` (Code Layout diagram), `autopilot/README.md` (Code Layout table)
- Create: `autopilot_driver/decidelaunch.py` (the pure rules of kind `decide`; it imports neither `sessions` nor `watchdog`, so there is no import cycle), `autopilot_driver/launchlog.py` (the log block moved out of `launch_session`), `autopilot_driver/supervisor/decision.py`
- Modify: `tests/test_autopilot_layout.py` only if a layout check needs the new modules
- Create: `tests/test_autopilot_decision.py` (unit)
- Create: `tests/test_autopilot_decision_kill.py` (integration: it starts real supervisors and kills them)

- [x] first make room in `sessions.py` (592 of 600 lines). Before any decide code, move the log block of `launch_session` (the `log_decision` calls for the account note, the plan-review note, the `decisions` list, `wt['moved']` and `wt['kept_here']`) into one function `launchlog.write(sdir, kind, cli, review_native, decisions, record, wt)` in the new `launchlog.py`. Run `grep -rn` over `tests/` for patches of the names that the block uses before the move: a test that patches a name in `sessions` keeps working. Run `python3 -m unittest tests.test_autopilot_launch tests.test_autopilot_layout` after the move; the layout test `test_every_package_module_is_small` must pass
- [x] `launch_session` has these places that assume a ralphex runner: `require_tools` (its `cli` feeds `resumed_command`), `new_command`, `resumed_command`, `runner_of`, `resumematch.start_decisions`, and (guarded by `kind`) the `ensure_safety_rules` block and the plan-review check. The last two already skip kind `decide`, because they test `kind == 'run'` and `kind == 'plan'`: add a test that proves it, no code. Put the rest in one choice: `decidelaunch.command(kind, extra, cli_args)` returns `(command, decisions)` for kind `decide` and None for any other kind. In `launch_session` call it first: `chosen = decidelaunch.command(...)`, then `cli = None if chosen else require_tools(cli_args)`, and at the old place `command, decisions = chosen or ralphex_command(...)`. `ralphex_command` is a new function of `sessions.py` that holds the old lines unchanged (the `resumed_command` or `new_command` choice, the `runner_of` line and the `resumematch.start_decisions` line). For kind `decide` the whole choice is skipped, so `runner_of` is never called and `executor` and `runner_command` are not recomputed. Keep the order of the old errors: `require_tools` still runs before the repository check for a ralphex session. `sessions.py` must stay at 600 lines or fewer (`wc -l`)
- [x] add `decidelaunch.py`: `is_decide(meta_or_kind)`, `command(kind, extra, cli_args)` and `resume_skips(meta)`. The command has two forms. A start: `extra['command']` holds `argv`, `cli_args`, `executor`, `runner_command` and `policy` (built by `decide.start` from the `HOSTS` row), and `command` returns them and `prepare(extra)` drops that key. A resume or a watchdog restart: `extra` has no `command` key. `control.resume_session` builds `extra` from `resume_extra(meta)` plus `restore_from`, and the old argv comes from the old `session.json` (`restore_from`). So `command` reads that file (with `common.read_json` and `state_root`, not `sessions`) and copies `argv`, `cli_args`, `executor`, `runner_command` and `policy` from it. It does not use `sessions.resumed_command`, because that falls back to the ralphex runner when the file of the old runner is gone: for a decide session a missing runner file is an error (`die`), never a replacement by ralphex. `prepare(extra)` is a no-op for the argv on a resume (it only runs `command`'s copy), always sets `wake` to `off`, and always leaves out `step` (`resume_extra` could carry a `wake` or `step` key from an old meta, so `prepare` forces them on both forms)
- [x] add `supervisor/decision.py` (a `DecisionMixin` with `run_decide`). `SupervisorCore.run` calls it for kind `decide`. It makes one attempt, with no restart loop and no prompt scan. It starts the child with `stdin=DEVNULL` and the real state folder in its environment (a `decide` variant of `runner_env`). It reads the inbox (stop), runs the loss checks, and kills the child after `meta['timeout_s']`. Exit code 0 gives `done`. Any other end gives `failed` with fixed error text (`exit code N` or `timeout`), never output text. Read `core.py` for the place where the status and the `done` and `failed` events are written and keep the status and `last_error` writes the same, but write the event kinds `decision-start` and `decision-end`
- [x] no wake and no linger (the supervisor decision for the owner chat): in `supervisor/__init__.py` skip `sup.linger()` when the session is a decide session. In `attention.needs_chat` give None for a decide session, so `check_wake` sends nothing. The `wake` meta key `off` is the second guard. No line for the owner chat comes from a decide session
- [x] the updates of `flow next`: add `decision-start` and `decision-end` to `grouped.ROUTINE` (not to `WAKE_EVENTS`), add a fixed line text for them in `events.event_line` if it is needed (ids only, no output), and make `flowwatch` skip a decide session in its `unwatched` list (`worker_quiet`). A lost decide session stays in the `lost` list
- [x] read each path of the watchdog and of `AP resume` that assumes a ralphex runner or a story `step`, and settle it with these rules (each rule is a short branch, in `decidelaunch` when `watchdog.py` would pass 600 lines):

  | Path | Rule for a decide session |
  |---|---|
  | `watchdog.decide` | A lost session with `restore_from` set is `SKIP` ("a decision model restarts once"). A lost session with no `restore_from` is `RESTART`. A kill, then the restart, runs the same argv from the same job file, with no commit and no fetch |
  | `starts_runner` and `limit_end` | A decide session has no ralphex usage limit: the restart does not wait for `limit_end` |
  | `watchdog.resume` | It runs `login_problem` (the account variables apply to any child) and does not call `count` or `give_up`: `guard.measure` assumes a ralphex runner and the one restart is the budget |
  | `resume_child` and `control.resume_session` | It runs `AP resume`, which reuses `resumed_command`. For a decide session it skips `uncommitted.resume_lost`, `check_work` and `record_session` (no `step`, no work to check, the story record stays) |
  | `flow stop`, `flow recover`, `AP list`, the report | They show and stop the session as kind `decide`. Fix a small gap in scope. A unit test covers `report.py` and `recover.py` (see the test step below) |

- [x] add `decidelaunch`, `launchlog` and `supervisor/decision` to the Code Layout diagram of `driver.md` (with the other `supervisor/` modules, as the diagram shows `supervisor/`) and to the Code Layout table of `autopilot/README.md`
- [x] create `tests/test_autopilot_decision.py` with unit tests of the new code. The tests start no supervisor process. The tests of the supervisor mixin build the `Supervisor` object directly over a session folder with a hand-written `session.json` and `state.json`. They do not call `register()` or `cmd_supervise` (the registration opens `output.log` and more state). They call `run_decide` with a fake child (a short Python script). Tests: `decidelaunch.prepare` gives a meta with no `command` key, no `step` key and `wake` `off`; `launch_session` for kind `decide` (with `launch_supervisor` patched) writes that meta, calls neither `require_tools`, `new_command`, `resumed_command` nor `runner_of`, and the `ensure_safety_rules` and plan-review code do not run; `launchlog.write` writes the same log lines as the old block; `AP resume` of a decide session (through `control.resume_session`, with `launch_supervisor` patched and the old `session.json` written by hand with no `command` key and no `step` key) starts the same argv, keeps `executor` and `runner_command` of the old file, sets `wake` `off` and calls `runner_of` never; a missing runner file of a decide session is an error and not a replacement by ralphex; a decide session with the `report.py` report and the `recover.py` plan: build both with one ended and one lost decide session (the session folders written by hand) and check that the report lists both as kind `decide` and the recover plan names the lost one with the fix `AP resume <session>` and not the ended one, and fix a gap in `report.py` or `recover.py` in this task when the test shows one (done: `recover.py` took a decide session as the session of the flow part; decide sessions are now no part session, a lost one gets its own `resume` item, and the items of the chat moved to the new `recoverchat.py` because `recover.py` had 598 lines); `watchdog.decide` skips a lost decide session that has `restore_from` and restarts one that has not; `watchdog.resume` of a decide session calls no `count`; `control.resume_session` of a decide session calls no `uncommitted.resume_lost` and no `record_session`; `needs_chat` gives None for an ended decide session and `linger` is not called; `decision-end` is a routine event and a live decide session is not `unwatched`; the mixin reads the exit code (0 is `done`, other is `failed` with fixed text) and the time limit with a fake child
- [x] write the real-supervisor cases in `tests/test_autopilot_decision_kill.py`, with a fake `claude`, `AUTOPILOT_LAUNCH_METHOD=popen` and the fence: the session runs, ends `done`, shows in `AP list` with kind `decide`; a failing child ends `failed`; a slow child hits the time limit; `flow stop` stops a live decide session. The kill cases are in this file too: a kill of the supervisor, then `AP resume` starts the same argv once with no commit and no fetch (compare `git rev-parse` before and after); the watchdog rule skips a second restart. The file is in `INTEGRATION` with the reason "starts real supervisors and kills them" (not run locally, as this plan says; the orphan check of `AP resume` compares the job file path, `decidelaunch.orphan_view`)
- [x] run `python3 -m unittest tests.test_autopilot_decision tests.test_autopilot_watchdog tests.test_autopilot_launch tests.test_autopilot_layout` - must pass before task 3. The kill file is not run here: CI runs it.

### Task 3: The start, the retry and the driver question

**Files:**
- Create: `autopilot_driver/decide.py`
- Modify: `autopilot_driver/mirror.py` (mirror the nested folder `decisions/<id>/`, see the first step)
- Modify: `autopilot/skills/autopilot/references/driver.md` (Code Layout diagram), `autopilot/README.md` (Code Layout table)
- Modify: `tests/test_autopilot_decision.py` (extend it: the launch is patched, the session folders are written by hand), `tests/test_autopilot_mirror.py`

- [ ] mirror the nested folder. `MIRRORED` lists only folders of plain files, and `mirror._locate` reads only depth 1 and 2 below the flow folder, so `decisions/<id>/job.md` would be skipped. Add a `NESTED` table (`{'flows': ('decisions',)}`): a folder of `NESTED` holds subfolders of plain files. `_locate` also accepts depth 3 for them (`decisions/<id>/<file>`, both names pass `_plain`). `_records` lists the plain files of each subfolder (`decisions/<id>/job.md`, `result.json`, `decision.json`). `on_removed` and the restore use the same `_locate` and `_records`. Check that `common.atomic_write` makes the parent folders of the mirror copy
- [ ] add `start(flow, event, text, subject, timeout=None)`. It checks the flow first: a flow in `flows.QUIET_STATES` gets no record and no model. Then it makes the record (id under a lock), checks the job for a secret, writes `job.md`, builds the command from the `HOSTS` row and the effective config (the rights of Q17). The rights code has these rules. (a) For Claude, split the effective `claude_args` at the first ` -- ` (as `docsconfig.claude_docs` does, reuse that split in a small shared helper and do not copy it), drop every `--doc` value, and take from the rest only `--dangerously-skip-permissions` and `--permission-mode <value>` or `--permission-mode=<value>`. A router-style value such as `exec claude --doc=a.md -- --dangerously-skip-permissions --output-format stream-json --verbose` gives `--dangerously-skip-permissions` and no `--doc`. A direct value with no separator is read whole. (b) For Codex, call `capabilities.sandbox_modes(cfg)` and use its `work` value; a None `work` is the failed start with the reason class `sandbox` (Q17). (c) Add no permission flag that the config does not hold. The prompt (`decidejob.prompt_for`) goes before `--add-dir`, because `claude --add-dir` takes a list and would read a later prompt as a folder; for `codex` the options end with `--` and the prompt comes last. The argv holds no event text, finds the CLI with `shutil.which` on the clean-environment `PATH` and refuses a file inside the repository, takes the folder of the event with `decide.folder_of` (the order and the `no-folder` failure are in "Design Details"), changes to it only for the launch (and back after it), and launches with a reserved session id (`launch_reserved`, so a rerun after a kill starts no second session)
- [ ] guard the reopen at the launch. `sessions.launch_supervisor` calls `reopen(flow)` (line 239), so a launch into a flow that became `done` after the first check would reopen it. Test `flows.QUIET_STATES` (or `flowdone.flow_finished`) once more right before each `launch_reserved` call, for the first start and for the retry. When the flow is quiet then, make no launch and settle `gave-up` with no driver question (the same rule as the check before `questions.add`). The window that stays is the time inside `launch_supervisor`; the flow lock of the launch covers it, and the plan records this limit in the `decide.py` docstring
- [ ] add `advance(id)`. It is idempotent and reads the record first. It follows the newest session of the decision (also a resumed one). A live session gives `running`. A lost session gives `lost` with the `AP resume <session>` fix. An ended session gives the strict read of `result.json`, then the check of the outcome (Task 4), then `settled`
- [ ] on a missing, wrong or `gave-up` result, and when fewer than `MAX_STARTS` starts ran, the flow is not quiet and the flow budget allows it: delete the old `result.json` (after `common.on_removed`) and start the retry with the same job file. Otherwise settle `gave-up`
- [ ] a failed start counts as a start. A start with no CLI, a job with a secret, the reason class `sandbox` and the flow budget end at once with `gave-up` and no retry
- [ ] on `gave-up` check `flows.QUIET_STATES` again right before `questions.add`: `questions.add` on a `done` flow reopens it. When the flow is quiet, settle with no question. Else add one critical question through `questions.add`: sender `driver`, decision key `recovery`, a `choice` with the options `Stop the story` and `Try the decision again`, recommendation 1, fixed text with the decision id, the event kind and the story only. No model text and no repository text. A scan of the queue for the decision id keeps it to one question. Nothing goes through `wake.deliver`
- [ ] write the model summary only to the flow log (`log_decision`, by `decision-model`); write a log line for each start and each settled outcome
- [ ] add `decide` to the Code Layout diagram of `driver.md` at its import level and to the Code Layout table of `autopilot/README.md`
- [ ] extend the unit tests with `sessions.launch_reserved` patched and the session folders written by hand: the argv has the prompt before `--add-dir` and no event text; the folder order (subject session, story worktree, flow repository) and a folder that is no Git root give `no-folder`, the driver question and no retry; the cwd is back after the start; a flow that becomes `done` before the driver question gets no question; a flow that becomes `done` between the first check and the launch (the check patched to answer quiet on its second call) gets no `launch_reserved` call, stays `done` (not reopened) and settles `gave-up` with no question, for the first start and for the retry; the rights: a router-style `claude_args` value (with ` -- ` and a `--doc`) gives `--dangerously-skip-permissions` and no `--doc`, `--permission-mode acceptEdits` and `--permission-mode=acceptEdits` are kept, a value with no permission flag adds none, a Codex config with `codex_sandbox = read-only` gives the failed start with the reason class `sandbox`, no retry and the driver question, and an unset `codex_sandbox` gives `--sandbox danger-full-access`; each outcome gets recorded; a missing result gets one retry with the same job bytes and then the driver question; a start with no CLI gives the driver question at once; a job with a secret starts no model; a done or stopping flow starts no model; the flow budget; one driver question only after two `advance` calls
- [ ] add to `tests/test_autopilot_mirror.py` a test that the mirror holds `decisions/<id>/job.md`, `result.json` and `decision.json`, restores them, and that a removed `result.json` leaves the mirror too
- [ ] run `python3 -m unittest tests.test_autopilot_decision tests.test_autopilot_mirror tests.test_autopilot_layout` - must pass before task 4. `tests.test_autopilot_mirror` is an integration file (a real supervisor and a fake runner). It is the only test of `mirror.py`, so this one run is allowed by `AGENTS.md`

### Task 4: The checks of the outcomes against the real state

**Files:**
- Create: `autopilot_driver/decidecheck.py`
- Modify: `autopilot_driver/decide.py` (call it), `tests/test_autopilot_decision.py`
- Modify: `autopilot/skills/autopilot/references/driver.md` (Code Layout diagram), `autopilot/README.md` (Code Layout table)

- [ ] add one check function for each (event, outcome) pair of the table in "Design Details", each returning `(ok, reason_class)`. They read the state only and change nothing. A pair that the table does not allow returns not ok
- [ ] the check of `asked`: the question is open, has a recommendation and is newer than the start; of `answered`: the prompt of the subject session is closed and its session did not fail; of `fixed`: the real state of the event. The `ci-failed` check calls `ciwait.look_up(pr, folder)`, treats None as not ok (reason class `lookup`) and passes `{'checks': found}` to `ciwait.allows_merge`
- [ ] `decide.advance` settles a failed check as `gave-up` with the reason class in the record and the flow log
- [ ] add `decidecheck` to the Code Layout diagram of `driver.md` at its import level and to the Code Layout table of `autopilot/README.md`
- [ ] write unit tests with the flow repository helper `FlowRepo` of `tests/test_autopilot_flows.py` (imported only, `flows.py` is not changed): an `answered` with an open prompt is `gave-up`; an `answered` with a closed prompt is kept; `fixed` passes and fails for each event (a fake `gh` for `ci-failed`, with a passing lookup, a failing lookup and a None lookup); `asked` with no recommendation, with a closed question and with an unknown `qid` is `gave-up`; an outcome that the event does not allow is `gave-up`
- [ ] run `python3 -m unittest tests.test_autopilot_decision tests.test_autopilot_layout` - must pass before task 5

### Task 5: The debug command

**Files:**
- Create: `autopilot_driver/decidecli.py` (the parsers and handlers, as `setupcli.py` and `waitcli.py` do)
- Modify: `autopilot_driver/cli.py` (an import and one `decidecli.add_parsers(sub)` call only; it has 593 lines and the cap is 600), `tests/test_autopilot_layout.py` (add `'decide'` to `GROUPS`), `tests/test_autopilot_decision.py`, `tests/test_autopilot_cli.py` (only if it lists the commands)
- Modify: `autopilot/skills/autopilot/references/driver.md` (the Commands table and the Code Layout diagram), `autopilot/README.md` (the Code Layout table)

- [ ] create `decidecli.py` with `add_parsers(sub)` (the `decide` group with the subcommands `start`, `wait` and `show`) and the handlers. `cli.py` only imports it and calls `add_parsers`. Check `wc -l cli.py` is 600 or fewer
- [ ] add `AP decide start --flow <flow> --event <kind> --text-file <file>` with `--story`, `--session`, `--prompt`, `--file`, `--pr` and `--timeout`. It starts and prints the decision id and the session id as one JSON line. A missing or unreadable `--text-file` gives one JSON error line with exit code 1 (the rule of Story 7)
- [ ] add `AP decide wait <id> [--timeout S]`, which calls `advance` until `settled`, and `AP decide show <id>`, which prints the record
- [ ] add `'decide'` to the `GROUPS` tuple of `tests/test_autopilot_layout.py`. The test `test_each_command_of_the_parser_is_in_driver_md` expands subcommands only for the names in `GROUPS`, so without it the test wants one row `decide` and never finds the rows `decide start`, `decide wait` and `decide show`
- [ ] add `decide start`, `decide wait` and `decide show` to the Commands table of `driver.md`, and `decidecli` to the Code Layout diagram of `driver.md` (at its import level) and to the Code Layout table of `autopilot/README.md`
- [ ] write unit tests with `sessions.launch_reserved` patched: the three commands, a wrong event kind, a missing subject key and a missing text file
- [ ] run `python3 -m unittest tests.test_autopilot_decision tests.test_autopilot_cli tests.test_autopilot_layout` - must pass before task 6

### Task 6: Document the decision model

**Files:**
- Modify: `autopilot/skills/autopilot/references/driver.md`, `AGENTS.md`

- [ ] add a short section "The Decision Model" to `driver.md`: the job, the result, the event table with the checks, the two starts and the flow limit, the rights (Q17), the driver question, and the debug commands. Do not change `orchestrator.md`, `worker.md`, `hosts.md` prose or `SKILL.md`: Story 14 does it. The Code Layout and Commands entries are done in the earlier tasks
- [ ] add one line to the "Autopilot Test Isolation" part of `AGENTS.md`: a test of the decision model uses a fake `claude` or `codex` on `PATH`, `AUTOPILOT_LAUNCH_METHOD=popen` and its own state folder
- [ ] run `python3 -m unittest tests.test_autopilot_layout tests.test_helper_script_layout tests.test_host_compatibility` - must pass before task 7

### Task 7: Verify acceptance criteria

- [ ] check each "Done when" item of Story 10 against a test. The job-file items (the job holds no secret, a strict parse of the result) are in `tests/test_autopilot_decision_job.py`; the unit run runs it with the other unit files. The kill items (a kill restarts once with no commit and no fetch; the watchdog skips a second restart) are checked by reading `tests/test_autopilot_decision_kill.py`, not by running it. The other items (each outcome, `answered` with an open prompt is `gave-up`, a missing result gets one retry and then the driver question, no CLI gives the driver question, the job holds no secret) are checked by reading and running `tests/test_autopilot_decision.py`
- [ ] run the unit run once: `python3 scripts/run_tests.py`
- [ ] run `python3 scripts/validate_plugins.py`
- [ ] run `python3 -m unittest tests.test_autopilot_decision_job tests.test_autopilot_decision` (each once alone, in its own process), to check each file does not need another test file
- [ ] record each real side finding as a backlog item (one file in `docs/backlog/` and a line in its `README.md`)

## Post-Completion
- CI runs `python3 scripts/run_tests.py --all` on the pull request, including `tests/test_autopilot_decision_kill.py`. The story merges only when CI passes.
- Story 9 adds the agrouter routing to `decide.py`. Stories 4, 11, 12 and 13 call `decide.start` and `decide.advance` with the subjects of the table above.
