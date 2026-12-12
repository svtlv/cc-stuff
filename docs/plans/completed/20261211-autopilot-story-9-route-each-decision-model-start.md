# Autopilot Story 9 — Route each decision model start with agrouter

## Overview
Each decision model start asks agrouter for its model and effort. The driver builds a brief from the real work. The brief holds the event, the story section of the epic, the stage, what is done and the change requests of the user.

There is no flow cache. A retry with the same job bytes and the same brief reuses a successful route. When agrouter fails, the model starts with the host default. The user gets one fixed `⚠` line. The report lists model, effort and source of each start.

## Settled questions (also recorded in the epic)
- Q11, brief text: the same blocks for every event. Event kind and ids. Event text, cut to 2000 characters. Story section from the epic (the story `step_brief`, cut to 3000), or the flow task for an event with no story. Stage and step. What is done. Change requests. The total is at most 8000 characters.
- Q12, user changes: each change whose view names the story, or names the flow (flow changes have a line for each story that is not merged). A flow event takes the flow changes. A refused change is left out. Newest first, cut to 1500 characters, each change cut to its share.
- Q13, fallback line: once for each start. A retry that fails again sends a second line.
- The cache of Q25 goes for every caller, also `AP route-agent`. That command keeps its role, type and brief file, and calls agrouter each time. The output and the log line lose the field `cached`.
- Reuse for a retry: the earlier start of the same decision has source `agrouter`, the same `job_sha` and the same `brief_sha`. A failed or default route is never reused.
- Source values: `agrouter`, `default` (a failed call, the host default and a `⚠` line) and `rule` (a repository with no router: host default, no call, no line).
- Fail classes of the line: `timeout`, `error`, `no-decision`, `config` (a repository agrouter config that agrouter must not read: no call) and `secret` (a secret in the brief: no call).
- Role `decider`. Type `plan`: design-prompt, design-format, plan-prompt, plan-change. Type `run`: run-failed, ci-failed, merge-conflict. Type `review`: review-choice.

## Context
- Files involved: `autopilot/skills/autopilot/scripts/autopilot_driver/` — `decide.py`, `decidejob.py`, `decidelaunch.py`, `routing.py`, `hostenv.py`, `report.py`, `changes.py` (`cut` is public and `block` takes a `limit`), `design.py` (`step_brief`), `designstart.py` (`ACCEPTED`), `conductrec.py` (read only), `wake.py`. New: `decidebrief.py`, `decideroute.py`. Docs: `autopilot/skills/autopilot/references/driver.md`, `report.md`, `hosts.md`, and `docs/designs/completed/20261209-autopilot-ralphex-design-step.md`.
- Tests: `tests/test_autopilot_decide.py`, `test_autopilot_routing.py`, `test_autopilot_report.py`, `test_autopilot_layout.py`. New: `tests/test_autopilot_decide_brief.py`, `tests/test_autopilot_decide_route.py`.
- Patterns: a thin entry file and small modules with no import cycle. Facts of a host go in `hostenv.HOSTS`. State files only through `common`. A line for the chat only through `wake.deliver`, with fixed text and ids. A new module goes into the Code Layout of `driver.md`. A test patches a name in the module that looks it up.
- Dependencies: Story 10 (decision model) and Story 13 (change requests) are merged.

## Development Approach
- **Testing approach**: Regular (code first, then tests).
- Complete each task fully before the next one.
- **CRITICAL: every task MUST include new or updated tests.**
- **CRITICAL: all tests must pass before the next task.**
- **Rule for every task: a test uses its own new folder from `mktemp -d` (or `tempfile`). It never deletes or writes the autopilot state folder, a flow file or another worktree.** Each test module imports `tests/autopilot_fence.py`. A smoke command sets `AUTOPILOT_MIRROR_FENCE`, `AUTOPILOT_WATCHDOG=off`, `AUTOPILOT_WAKE=off` and `AUTOPILOT_LAUNCH_METHOD=popen`.
- No test calls the real agrouter or a real model. Use a fake agrouter and a fake `claude` or `codex` on `PATH`.
- After each task run only the test files of the changed modules. Run the unit run once, in the last task.
- Side findings: fix a small issue inside this scope now. Write each other real issue as one file in `docs/backlog/` and add its line to the README there.

## Safety rules for every task (autopilot)

- Run each test or smoke test with your own folder: make it with `mktemp -d`, keep it in a variable with a new name (for example `TMP_STATE`) and use it inside one shell call.
- Never delete or write the live autopilot state folder (`~/.local/state/autopilot`), a flow file, the state mirror or the worktree of another story.
- Never run `rm` on this worktree, the state root or the mirror, or on `AUTOPILOT_STATE_DIR` or another variable that the runner set.

## Implementation Steps

### Task 1: Host flags for model and effort, and a route with no cache

**Files:**
- Modify: `autopilot_driver/hostenv.py`, `autopilot_driver/routing.py`, `autopilot_driver/decidejob.py`, `autopilot_driver/common.py` (the `TIMED_OUT` marker of `run_quiet`)
- Modify: `autopilot_driver/report.py` (`ROUTE_KEYS` only)
- Modify: `tests/test_autopilot_routing.py`, `tests/test_autopilot_decide.py` (the event table), `tests/test_autopilot_report.py` (the `subagents` rows, lines 92-107)

- [x] Add `model_args` and `effort_args` fields to `hostenv.Host` and a function `model_args(executor, model, effort)`. Claude: `--model M`, `--effort E`. Codex: `-m M`, `-c model_reasoning_effort="E"`. A `None` value adds nothing.
- [x] Add a field `route` (type `plan`, `run` or `review`) to `decidejob.Event` and set it for each of the 8 events as in the settled list.
- [x] In `routing.py` add a `fail` class (`timeout`, `error`, `no-decision`, `config`) to each host-default result of `ask_agrouter`. `common.run_quiet` gives `None` for a timeout and for an `OSError` alike, so do not read the message text: add a distinct marker. Add a constant `common.TIMED_OUT`: `run_quiet` returns it as the text for `subprocess.TimeoutExpired`, and `ask_agrouter` compares with that constant. Any other `None` code is class `error`. A refused repository config (`url`, `api_key` or `classifier_provider` in `.agrouter/config`, or an unreadable config) is not an agrouter error: it gets the class `config`, and no call. It is a failed route like the others (host default, one `⚠` line).
- [x] Add `route_decision(event_type, brief_path, host, repo)`. Role is `decider`. It returns model, effort, source (`agrouter`, `default` or `rule`), reason and fail. It checks `uses_router` first (no router: source `rule`, no call). It does not use a cache.
- [x] Remove `cached_route`, `stored_route`, `store_route`, `ROUTE_KEYS`, `LOCK_WAIT_S` and `routes.json`. `route_agent` calls `ask_agrouter` each time. Drop `cached` from `cmd_route_agent`, its log line and `report.ROUTE_KEYS` in this task, and update the `subagents` test of `tests/test_autopilot_report.py` (lines 92-107, it asserts `s['cached']`) in the same task, so no test stays red. Rewrite the Q25 text in the module docstring.
- [x] Write tests (the event table and host flag tests are in `tests/test_autopilot_decision_job.py`, where `EventTableTest` lives; `test_autopilot_decide.py` is the timeout policy; the `hosts.md` field table also got the two new fields, a layout test needs them): the flags of each host; the type of each event; `route_decision` for a decided route, an error, a timeout (not an `OSError`), no decision, a refused repository config (class `config`, no call) and no router (no call); two calls give two agrouter runs; `route-agent` output has no `cached`.
- [x] Run the tests of the changed modules - must pass before task 2.

### Task 2: The routed brief (`decidebrief.py`)

**Files:**
- Create: `autopilot_driver/decidebrief.py`, `tests/test_autopilot_decide_brief.py`

- [x] Add `compose(rec, info, event_text)` that returns the brief text and its sha. Blocks: event kind and ids; event text (2000); story section; stage and step; done; change requests. The limits are constants and the total is 8000. Reuse the existing readers and cuts, and write no second reader of the epic file and no second cut. Done: the limits are `EVENT_CHARS`, `STORY_CHARS`, `CHANGES_CHARS`, `DONE_CHARS`, `ID_CHARS` and `TOTAL_CHARS`. `changes.block` got a `limit` argument and `_cut` is now the public `changes.cut`. A secret raises `BriefError` with `fail` `secret`.
- [x] Story section: reuse `flows.step_description` (it reads the epic file from `info['design']['file']` or the repository path and calls `design.step_brief`). Add only the fallback: when it raises `FlowError` because the file is gone, read the saved copy `designstart.ACCEPTED` in the flow folder and call `design.step_brief` on it. Cut the text with `common.one_line` and a fixed limit of 3000. With no story id (design events, SIMPLE flow) use the flow task. With no file at all, write a fixed "story text not available" line.
- [x] Stage and step: from `conductrec` (the story record or the flow stage and step).
- [x] Done: state of each story of the flow, and for the event story the count of done and open plan tasks of its plan file.
- [x] Changes: reuse `changes.block` for the line and its fair share cut for each change. Add only the selection (story or flow views, refused changes left out), the newest-first order and the limit of 1500 characters for the block, passed to `changes.block` as its limit or applied as one final `_cut`. Do not write a second block builder.
- [x] The text is deterministic: no time and no random value. A secret in the text (`decidejob.secret_in` with `known_secrets`) gives the fail class `secret`.
- [x] Write tests: each block for a story event and for a design event; the epic file found by `flows.step_description`, only the saved copy, and no file; a change of the story, a flow change, a refused change and the cut; a secret; the same state gives the same sha.
- [x] Run the tests of the new module - must pass before task 3. (`decidebrief` has rows in the Code Layout of `driver.md` and the README already, so the layout tests stay green; Task 5 adds `decideroute`.)

### Task 3: Route each start in `decide.py` (`decideroute.py`)

**Files:**
- Create: `autopilot_driver/decideroute.py`, `tests/test_autopilot_decide_route.py`
- Create: `tests/autopilot_route.py` (a shared fixture for the tests that start a decision with no real router)
- Modify: `autopilot_driver/decide.py` (also its module docstring: it says that nothing goes through `wake.deliver`), `autopilot_driver/decidelaunch.py` (docstring: it says that `wake` is `off`), `tests/test_autopilot_decide.py`
- Modify: the existing tests that call `decide.start`: `tests/test_autopilot_decision.py`, `tests/test_autopilot_conductor_fail.py`, `tests/test_autopilot_conductor_prompt.py`, `tests/test_autopilot_conductor_story.py` (and any other file that a grep for `decide.start` finds)

- [x] Keep the existing tests offline. A repository with no `.ralphex/config` counts as "router needed" (`gate.router_needed` is true), so after this task each such test would call the real `agrouter` on `PATH`, send a real `wake.deliver` line and add flow log lines that the test counts. Add `tests/autopilot_route.py` with one helper (a context manager and a `setUp` form) that patches `routing.uses_router` (in the module that looks it up) to return false, so the route has source `rule`, no call and no line. Each existing test that calls `decide.start` uses it, except the new tests of this task, which use a fake agrouter. In `tests/autopilot_fence.py` also set the test-only `AUTOPILOT_WAKE=off`, so no test sends a real line (a test of the line mocks `deliver` and sets the mode itself). Run the four test files above before and after, and check that their counts of log lines stay the same. Done: the fixture is called in `DecisionCase.setUp`, the base of the decision, conductor and change-run tests; the fence sets `AUTOPILOT_WAKE=off` (and AGENTS.md says so). `FlowRepo` repositories commit a comment-only `.ralphex/config`, so they were already "no router"; the fixture makes it explicit. The 19 test files that touch the decision model, the wake mode or the report pass.
- [x] `first_start` saves the bounded event text as `decisions/<id>/event.txt` (after the secret check). `new_start` is the one place that routes: it calls `decideroute.route_start(rec, info)` before it reserves the session id.
- [x] `route_start`: no router gives source `rule`. Otherwise compose the brief, write `decisions/<id>/brief.md` with `common.atomic_write`, reuse the route of the newest earlier start (rule above) or call `routing.route_decision`. Return the route with `brief_sha`, `job_sha` and `reused`.
- [x] `command_for` takes the route and adds the host flags of Task 1. The early `command_for` call in `first_start` stays for the `no-cli` and `sandbox` classes. Order in `new_start`: (1) route (compose the brief, reuse or call agrouter); (2) reserve the session id; (3) append the start record with the route, the `brief_sha`, the `warned` mark and the command built with the route; (4) `save(rec)`; (5) send the `⚠` line and write the log entry; (6) `launch`. The route is in the saved start record before any launch, so a rerun reads it from the record.
- [x] On a failed route: one `⚠` line through `wake.deliver(info, line, line)`. The record is the flow info (`flows.load_flow(flow)`), as in `conductwatch.give_up`; send only when `wake_mode()` is not `off` and `common.FLOW_ID_RE` matches the flow id. Fixed text with the flow id, the event kind and the fail class. The `warned` mark is saved in step (3) before the send in step (5), so a kill never sends two lines (a kill between the save and the send loses the line: accepted, the flow log entry still holds the reason). Add one `note` entry to the flow log with the full reason. The model starts with the host default. The exit code stays 0.
- [x] A kill after the agrouter call but before step (4) leaves `starts` empty, so `step()` settles the decision `gave-up` with `interrupted` (the same as a kill before the first launch today), with no session. This is the stated outcome: no model starts, and the next event asks agrouter again. A kill after step (4) is safe: a rerun launches the reserved session with the stored route and command and calls agrouter no second time.
- [x] Add `start_rows(flow)` that reads the starts of each decision record and returns one row for each start (time, decision, event, story, session, host, model, effort, source, reason, reused).
- [x] Write tests (fake agrouter, fake `claude`, `AUTOPILOT_LAUNCH_METHOD=popen`): two starts give two calls; a retry with the same job and brief reuses the route and makes no call; a changed brief gives a new call; a failed first route is not reused; the brief file holds the event, the story section and a change request; error, timeout and no decision each start the host default with one `⚠` line (mock `deliver`) and one log entry; the line holds no repository or agrouter text; a repository with no router makes no call and no line; a kill before the start record is saved (state `gave-up`, `interrupted`, no session, no line); a kill after the save and before the launch (the rerun launches the same session id with the stored route and calls agrouter no second time); the existing `decide.start` tests stay offline with `tests/autopilot_route.py`; the job file bytes are the same as before this story.
- [x] Run `tests.test_autopilot_decide`, `tests.test_autopilot_decision`, `tests.test_autopilot_decide_route` and the three conductor test files named above (and an integration file only if it is the only test of the change) - must pass before task 4. Done: all pass, with 14 more files that read the wake mode. `decide.py` is at the 600-line limit: `read_plain` moved to `decidejob`. `decideroute` has rows in the Code Layout, its table and the README already (the layout tests need them); Task 5 completes the text.

### Task 4: The report rows

**Files:**
- Modify: `autopilot_driver/report.py`, `autopilot/skills/autopilot/references/report.md`, `tests/test_autopilot_report.py`

- [x] Add the key `decision_starts` to the report: the rows of `decideroute.start_rows` for the flow, in time order. Show model and effort as `host default` when they are `null`. Done: `report.decision_starts(flow)` (a bad or missing flow id gives an empty list).
- [x] Update `report.md`: the new key, the three source values, and the text of `subagents` (no `cached`). Keep the user report links as they are. Done: the Gather list and the Subagents section (the decision model rows join the same table as plain text, so the Layout fence and its test stay as they are). `driver.md` has the `report` row and the `report.py` layout row too.
- [x] Write tests: a flow with one routed start, one default start and one `rule` start lists three rows with model, effort and source; a flow with no decision gives an empty list; a lost state folder comes back from the mirror. Done: `DecisionStarts` and `LostStateDecisionStarts` in `tests/test_autopilot_report.py` (6 tests, also the retry reuse, a null effort, a v1 flow, a session with no flow and a damaged record).
- [x] Run the tests of the report - must pass before task 5. Done: `tests.test_autopilot_report` (30), `tests.test_autopilot_layout` and `tests.test_helper_script_layout` (87) pass.

### Task 5: Docs and the epic

**Files:**
- Modify: `references/driver.md`, `references/hosts.md`, `references/orchestrator.md` (line 152: the cache key and "the first brief decides ... a failed decision is cached too"), `autopilot/README.md` (the row "Which model runs each subagent", line 253), `AGENTS.md`, `docs/designs/completed/20261209-autopilot-ralphex-design-step.md`, `tests/test_autopilot_layout.py` (line 499 asserts `'first brief decides'`; also a list that needs the new modules)

- [x] `driver.md`: add `decidebrief.py` and `decideroute.py` to the Code Layout diagram and table at their import level. Rewrite the `route-agent` row (no cache, no `cached`). Add a "Routing of a decision model" part: the brief, the reuse rule, the fail classes, the `⚠` line and the report rows. Done: the new part "Routing of a Decision Model" (brief, reuse rule, fail classes, `⚠` line, report rows); the two new files in the decision folder table; the `route-agent` row and the `routing.py` row have no cache. The two Code Layout rows were there already.
- [x] `hosts.md`: add the model and effort flags of each host to the decision model row. Done: a table of the command, model flags and effort flags of Claude Code and Codex, after the field table (`hosts.md` has no row for each host yet; Story 14 adds them).
- [x] `orchestrator.md`: rewrite the cache text (the key of host, role and type; "the first brief decides"; "a failed decision is cached too"). Each `AP route-agent` call asks agrouter again: the orchestrator may call it for each worker with its own brief. Update the assertion at `tests/test_autopilot_layout.py` line 499 to the new text, in this same task, so the layout test does not fail. Done: the cache bullet is "There is no cache"; the layout test now asserts that text and that `first brief decides` is gone.
- [x] `autopilot/README.md`: check the whole file for text about the route cache or `cached` and update it. Rewrite the row "Which model runs each subagent" if it names the cache. Add a row for the routed decision model (each start asks agrouter; the host default and one `⚠` line on a failure). Done: no text about the route cache was in the README; the row "Which model runs each subagent" stays; a new row "Which model runs a decision model".
- [x] `AGENTS.md`: add one rule in the `autopilot_driver/` list: a decision model start routes in `decide.new_start` only (`decideroute.route_start`), and a test that starts a decision uses `tests/autopilot_route.py` unless it tests the route. Done.
- [x] Epic: write the settled text of open questions 11, 12 and 13 with the plan name. Add one decision log row: the retry reuse (same job bytes and brief, success only), the source `rule` for no router, and that the cache is also gone for `route-agent`. The row of the cache reason already exists. Done: Q11, Q12 and Q13 have the settled text with the plan name; one decision log row.
- [x] Run the layout tests (`tests.test_autopilot_layout`, `tests.test_helper_script_layout`) - must pass before task 6. Run `python3 scripts/validate_plugins.py` too. Done: `tests.test_autopilot_layout` and `tests.test_helper_script_layout` (87), `tests.test_autopilot_routing`, `tests.test_autopilot_release` and `tests.test_autopilot_gate` (219) pass; `validate_plugins.py` passes.

### Task 6: Verify acceptance criteria

- [x] Run `python3 scripts/run_tests.py` (the unit run) once. It must pass. Done: 3206 tests in 64 files, 1 skipped (a Windows-only test), 0 failed runs.
- [x] Run `python3 scripts/validate_plugins.py`. Done: it validated 4 plugins and 12 shared skills for both hosts.
- [x] Check each "Done when" line of Story 9 against a test of Tasks 1 to 4. Done: one call for each start and no reuse across starts (`test_two_decisions_ask_agrouter_two_times`); a retry reuses the route and a changed brief gives a new call (`test_a_retry_with_the_same_job_and_brief_reuses_the_route`, `test_a_changed_brief_gets_a_new_call`); the brief holds the event, the story section and a change request (`test_the_brief_file_holds_the_event_the_story_section_and_a_change_request`, `tests/test_autopilot_decide_brief.py`); an error, a timeout and no decision each start the host default with one `⚠` line and a log entry (`test_an_error_...`, `test_a_timeout_...`, `test_no_decision_...`); no router means no call and no line (`test_a_repository_with_no_router_makes_no_call_and_no_line`); the report lists model, effort and source (`DecisionStarts`, `LostStateDecisionStarts` in `tests/test_autopilot_report.py`); the layout tests pass in the unit run.
- [x] Check that no test touches the real state folder, `~/.claude.json` or a real agrouter. Done: each new test module imports `tests/autopilot_fence.py` (temporary home, mirror fence, watchdog off, wake off, no `ORCA_*`); the route tests patch `common.run_quiet` for the agrouter call, mock `wake.deliver` and use temporary `AGROUTER_CONFIG_DIR` and `RALPHEX_CONFIG_DIR`; the decision tests start with `tests/autopilot_route.py` (no router, no call).
- [x] Do not run `--all` or `--integration`: CI runs them on the pull request. Done: neither was run.
