# Autopilot Story 11: Run the plan and the run of each story from the driver

## Overview
Story 11 of the epic `docs/designs/20261209-autopilot-ralphex-design-step.md`. After `design start`, the conductor (`AP flow conduct`) goes on in the same process with the story stages. For each ready story it makes the worktree, starts the plan session, handles the planner prompts, starts the run and watches it to its end. It needs no worker and no chat. The key `driver_steps` stays off by default, and with it off nothing changes. Publish, CI and merge are Story 12. The conductor stays alive (state `waiting`) while any story is not `done`, `failed` or `blocked`, and it ends only when every story is in one of these states.

Settled open questions (recorded in the epic in the last task):
- **Q20 (conductor process):** one detached conductor for each flow, started as in Story 4 (`flow kind`, `flow start --kind complex`, the watchdog). It is the same process after `design start`: no new process. The record `conductor.json` gets a map `stories`. The step `stories` follows the step `start`. **End rule:** `conductrec.FINAL` states are never restarted, so the record keeps the state `waiting` while any story is not terminal (a story in stage `ran` waits for the merge of Story 12, and a queued story waits for its dependency). The record becomes `done` only when every story is `done`, `failed` or `blocked` in `flow.json`. The process stays alive and polls, so the "next ready story" path of Story 12 runs in it; a killed process in the state `waiting` is still `pending` for the watchdog.
- **Q21 (rules of the user):** a rule is an entry of `decisions.jsonl` of the flow with `by user` and a text that starts with `rule:`. The rules are `rule: skip-review`, `rule: skip-plan-review` and `rule: reviewer claude|codex`. The orchestrator writes them with `AP log --flow F --kind decision --by user --text "rule: ..."` (no new CLI choice). Every job already lists the entries of the user. The conductor reads the same entries with no model.
- **The event `review-choice`:** its subject needs a prompt, and its check is `prompt_closed`. So it serves the plan review prompts (the reviewer pick and the findings question) when no rule answers them. A Codex long limit in the external code review has no prompt. With the rule `skip-review` the conductor skips the review with no model. With no rule it starts `run-failed`, whose job holds the user rules. The epic text says `review-choice` for this case; the last task corrects the epic.
- **The claim:** the conductor holds one claim of the label `driver` (`flows.claim` allows one claim for each label). It has no step: the stage is `plan` while a story plans and no story runs, else `run`. `flow status` shows it.

## Context
- Files involved:
  - `autopilot/skills/autopilot/scripts/autopilot_driver/`: `conductor.py`, `conductrec.py`, `conductprompt.py`, `conductwatch.py`, `decidejob.py`, `sessions.py`, `runcmd.py`, `steps.py`, `flows.py`, `answers.py`, `control.py`, `flowwatch.py`
  - New modules: `conductstory.py` (the story stages), `conductrules.py` (the rules of the user), `conductlease.py` (the watch leases of the conductor, moved out of `conductor.py`), and `plancmd.py` (the plan commands and `start_plan`, moved out of `sessions.py` in Task 1)
  - Readers of the claim stage that must check `conductrec` first (AGENTS.md): `recover.py`, `flowtext.py`, `handoff.py`, `flowwatch.py`, `flows.py` (`claim` sets `info['stage']`)
  - `autopilot/skills/autopilot-design/references/decision-model.md` (job text of the events)
  - `autopilot/skills/autopilot/references/driver.md` (Code Layout diagram and table, conductor section)
  - `docs/designs/20261209-autopilot-ralphex-design-step.md` (Story 11 status, Q20, Q21, the `review-choice` note)
  - Tests: `tests/test_autopilot_conductor.py`, `tests/test_autopilot_conductor_prompt.py`, `tests/test_autopilot_conductor_record.py`, `tests/test_autopilot_conductor_kill.py` (INTEGRATION), `tests/test_autopilot_layout.py`; new `tests/test_autopilot_conductor_story.py`, `tests/test_autopilot_conductor_rules.py`
- Related patterns:
  - Conductor steps read the record first; each start finds earlier work first (as `design_sessions` and `find_decision` do).
  - A start in the folder of a story: `decide.in_folder(worktree)` (the conductor is single-threaded, so `os.chdir` is safe).
  - `AP plan --flow F --step S` and `AP run --plan P --flow F --step S` read the folder with `common.git_root()`. The conductor calls in-process functions, not the CLI.
  - The prompts of a plan session reuse `conductprompt` (`handled_key`, `decision`, `follow`, `gave_up`, `catch_up`, `hold`).
  - Decision events already exist in `decidejob.EVENTS`: `plan-prompt`, `review-choice`, `run-failed`. The checks exist in `decidecheck.py` (`prompt_closed`, `newer_run`).
  - A restart makes no commit, no fetch, no pull. The record and the journals (`design-worktree`, `run-step`, `resume`) give idempotency.
  - Module layers: a new module goes into the Code Layout of `driver.md` at its import level. `conductor.py` imports it; `cli.py` stays the only importer of `conductor`. State is written only through `common.atomic_write`, `write_json`, `append_jsonl`, `make_dirs`.
  - `wake.deliver` carries fixed text and ids only.
- Dependencies: Story 4 (merged). Story 10 (the decision model, merged).

## Development Approach
- **Testing approach**: Regular (code first, then tests for each task).
- Complete each task fully before the next one.
- **Test isolation rule for every task:** a test uses its own new folder from `mktemp -d` (in Python, `tempfile.mkdtemp` or the existing fixtures) and never deletes or writes the autopilot state folder, a flow file or another worktree. Each test module imports `tests/autopilot_fence.py`. A test of the conductor sets `AUTOPILOT_LAUNCH_METHOD=popen` when it starts a real process. A fake runner and a fake `claude` replace the runner and the model. No test calls `wake.deliver` for real.
- **Layout rule for every task:** a task that creates a module adds its row to the Code Layout diagram and table in `autopilot/skills/autopilot/references/driver.md` at its import level in the same task, because the layout test checks them against the imports. Task 9 only adds the prose.
- **Module size rule for every task:** `test_every_package_module_is_small` in `tests/test_autopilot_layout.py` caps each module at `MAX_MODULE_LINES = 600`. `conductor.py` has 598 lines and `sessions.py` has 594 now, and `decide.py` has 594. A task that adds code to one of them first moves code out (Task 1 for `sessions.py`, Task 3 for `conductor.py`) and checks `wc -l`. New story logic goes into `conductstory.py`, not into `conductor.py`. `decide.py` stays unchanged.
- A new test file that starts real processes goes into `INTEGRATION` of `scripts/run_tests.py` with its reason.
- After each task run only the test files of the changed modules (`python3 -m unittest tests.test_<module>`). Run the unit run (`python3 scripts/run_tests.py`) once, in the last verify task. Do not run `--all` or `--integration` locally.
- Side findings: fix a small issue inside this scope now. Write any other real issue as one file in `docs/backlog/` (add its line to `docs/backlog/README.md`), and do not fix it here.
- **CRITICAL: every task MUST include new or updated tests.**
- **CRITICAL: all tests must pass before the next task.**

## Safety rules for every task (autopilot)

- Run each test or smoke test with your own folder: make it with `mktemp -d`, keep it in a variable with a new name (for example `TMP_STATE`) and use it inside one shell call.
- Never delete or write the live autopilot state folder (`~/.local/state/autopilot`), a flow file, the state mirror or the worktree of another story.
- Never run `rm` on this worktree, the state root or the mirror, or on `AUTOPILOT_STATE_DIR` or another variable that the runner set.

## Implementation Steps

### Task 1: Seams that start a story plan and a story run in this process

**Files:**
- Modify: `autopilot_driver/sessions.py`, `autopilot_driver/runcmd.py`; create one new module for the group moved out of `sessions.py`
- Modify: the tests that call `cmd_plan` and `cmd_run`: `tests/test_autopilot.py`, `tests/test_autopilot_gate.py`, `tests/test_autopilot_setupcheck.py` (the gate tests check the order of the refuse and setup checks)

- [x] make room in `sessions.py` first: it has 594 lines and the cap is 600. Move a self-contained group of functions out of it (read the file; a candidate is `cmd_plan_review` with the helpers that only it uses) into a new module with no import cycle, keep the old names importable only if a caller needs them, update the call sites and the tests that patch the moved names, and add the module to the Code Layout of `driver.md` in Task 9. After Task 1, `sessions.py` has 585 lines or fewer (done: `plan_prompt`, `cmd_plan` and `cmd_plan_review` moved to the new `plancmd.py`, a twin of `runcmd.py`; `sessions.py` has 553 lines; the Code Layout row was added in this task because the layout test checks it)
- [x] extract `plancmd.start_plan(flow, sid, cli_args=(), max_restarts=2, report=False, desc=None, no_context=False)` (planned as `sessions.start_plan`) from `cmd_plan` (the `--step` branch; with `desc` it also serves `plan --desc`): it returns the session id, prints nothing, and `cmd_plan` calls it. The order stays: `refuse_launch`, the step description, then `require_setup`. `start_plan` runs the same refuse and setup checks in the same order, so the gate tests still see that order
- [x] extract `runcmd.start_run(flow, sid, plan, cli_args, max_restarts=5)` from the story branch of `cmd_run` (`story_run`, `run_story`): it returns the start result, prints nothing, raises `SystemExit` on a refusal like `designsession.start_create`; `cmd_run` calls it with the same check order
- [x] write tests: `cmd_plan --flow --step` and `cmd_run --step` give the same result as before; `start_plan` and `start_run` print nothing and return the id; a gate-order test in `tests/test_autopilot_gate.py` for `start_plan` and `start_run`: the refuse check comes before the setup check, and a refused launch starts no session
- [x] run `wc -l` on `sessions.py` and `runcmd.py`, then run `tests.test_autopilot`, `tests.test_autopilot_gate`, `tests.test_autopilot_setupcheck` and `tests.test_autopilot_layout` - must pass before Task 2

### Task 2: The rules of the user and the story map of the record

**Files:**
- Create: `autopilot_driver/conductrules.py`
- Modify: `autopilot_driver/conductrec.py`
- Create: `tests/test_autopilot_conductor_rules.py`
- Modify: `tests/test_autopilot_conductor_record.py`

- [x] `conductrules.py`: `rules(flow)` parses the entries of `decisions.jsonl` with `by user` and a text `rule: <name> [argument]`; the newest entry of a name wins; an unknown name is ignored. Functions: `skip_review(flow)`, `skip_plan_review(flow)`, `reviewer(flow)` and `review_answer(flow, waiting)` (the answer for a plan review pick or findings prompt from the rules, or None when no rule applies; it picks an option that the prompt offers, else None) (done: a skip rule also takes `on` or `off`; `review_answer` takes the `executor` of the plan session and the `external_tool` of the runner, and returns `(send, summary, reason)` like `fallback_answer`; `skip-plan-review` gives `Skip review` or `None` for the findings; `reviewer` keeps a `Skip review` default; a design review prompt gets no answer; the Code Layout row was added in this task)
- [x] `conductrec.py`: add `stories` (a map story id to its record) to `DEFAULTS` and `PROGRESS`; add `story(rec, sid)` and `update_story(flow, sid, **fields)` (read again under the record lock, `write_json`); a story record holds `stage` (`worktree`, `plan`, `run`, `ran`, `ended`), `plan_session`, `plan_file`, `run_session`, `superseded`, `ask`, `limit_rule`, `decision`, `failed` (a map of a failed run session id to its `run-failed` decision refs and the flag `answered`)
- [x] the record stays in `mirror.MIRRORED` (no new file)
- [x] write tests: the rule parser (each rule, newest wins, an entry by the agent is no rule, a text with no `rule:` is ignored); `review_answer` with and without an offered option; the record fields and the progress mark with `stories`
- [x] run the tests of the changed modules - must pass before Task 3

### Task 3: Room in `conductor.py` and one prompt handler for design sessions and plan sessions

**Files:**
- Create: `autopilot_driver/conductlease.py`
- Modify: `autopilot_driver/conductprompt.py`, `autopilot_driver/conductor.py`
- Modify: `tests/test_autopilot_conductor_prompt.py`, `tests/test_autopilot_conductor.py`

- [x] make room in `conductor.py` first: it has 598 lines and the cap is 600. Move `watch` and `end_watch` (the `worker.json` lease code) into `conductlease.py` as a class that holds a set of watched session ids (`watch(sid)`, `unwatch(sid)`, `end_all()`; a lease changes only if `pid` is the own pid). `Conductor` holds one instance and keeps thin calls. Update the tests that patch the moved names. After this step `conductor.py` has 560 lines or fewer, so Task 5 has room; Task 5 adds only a few lines to it (the story logic is in `conductstory.py`) (done: `conductlease.Leases` also holds the claim and the claim lease (`claim`, `release`, `hold`, `close`); `watch(sid, alone=True)` keeps the one-session watch of the design path; `unwatch` makes no folder for a gone session; `conductor.py` has 558 lines; the Code Layout row was added in this task)
- [x] add a small `Kind` value (`DESIGN`, `PLAN`) with the event name, the draft question text, the policy key of the draft question (`design` or `draft`) and the review rule; give `handle`, `follow`, `gave_up`, `start`, `find_decision`, `catch_up` an optional `kind` argument that defaults to `DESIGN`, so the design path is unchanged
- [x] plan kind: a login prompt and `Continue with plan implementation?` are as for design (the supervisor answers); a draft prompt adds the queue question `Accept the plan draft?` (key `draft`, `recommend=1`) and remembers the qid; a review pick or findings prompt: `conductrules.review_answer` first (post the answer with `answers.post_answer`, log it as a decision `by autopilot` with the rule as reason), else a decision of the event `review-choice`; every other prompt starts a decision of the event `plan-prompt`
- [x] a trivial answer gives the `⏩` line through `log_trivial`; `asked` waits for the queue question; `gave-up` follows the driver question and retry rules (`Stop the story` gives the action `stop`)
- [x] the prompt of a story session holds its safety deadline while a decision runs (`hold`) and `unhold` works for plan sessions too (done: `catch_up` also skips a prompt that still waits in its own session and the decisions of the other kind, since the story stages run more than one plan session at a time; `draft_rejected` of the conductor reads only the design draft)
- [x] write tests (fake `claude`, Story 10 fixtures): `plan-prompt` answered gives the `⏩` line and a log entry with `trivial: true`; asked gives the queue question with the recommendation; `gave-up` gives the driver question and `Try the decision again` starts one new decision; a plan review pick follows each rule with no model; with no rule it starts `review-choice`; a design prompt gives the same result as before; the moved lease code keeps its tests (a lease of another pid is not cleared)
- [x] run `wc -l` on `conductor.py` and `conductprompt.py`, then the tests of the changed modules and `tests.test_autopilot_layout` - must pass before Task 4

### Task 4: The story stages (`conductstory.py`)

**Files:**
- Create: `autopilot_driver/conductstory.py`
- Create: `tests/test_autopilot_conductor_story.py`

- [x] `conductstory.py` imports `common`, `conductprompt`, `conductrec`, `conductrules`, `decide`, `flows`, `plancmd`, `runcmd`, `sessions`, `steps`, `plancheck`; one function `advance(conductor, rec, info)` makes one pass over all stories (done: it imports `common`, `conductprompt`, `conductrec`, `decide`, `flowdone`, `flows`, `guard`, `plancheck`, `plancmd`, `questions`, `runcmd`, `steps` and `watch`; `conductrules` and `sessions` are not needed in this task, and Task 5 adds the imports of the limit rule; the Code Layout row and the README row were added in this task)
- [x] start path: `flows.ready_steps(info)` (the epic limit `MAX_ACTIVE` applies) gives the stories to start; this one path is the "next ready story" path that Story 12 calls after a merge. A quiet or `done` flow starts nothing (`decide.flow_quiet`, `flowdone.flow_finished`)
- [x] stage `worktree`: `steps.open_step(flow, sid)` (journaled, reuses an open worktree); skip it when the story has a worktree and is `planning`; a refusal gives one driver question (`Stop the flow`, `Try again`) with fixed text and ids only
- [x] stage `plan`: find the plan session of the story first (kind `plan`, no mode, `meta.step == sid`, not `restore_from`, not in `superseded`), else `plancmd.start_plan` inside `decide.in_folder(worktree)`; record it; handle its prompts with `conductprompt` and the plan kind; `done` gives the plan file (`state.plan_file`); it must pass `plancheck.check_plan` (`ready` or `warnings`), else one driver question (`Stop the flow`, `Plan again`, which supersedes the session)
- [x] a plan that changes the scope of the story is critical: the `plan-prompt` job text says so (Task 6); the conductor takes no decision on scope itself (done: the conductor hands each plan prompt to `conductprompt`; the job text comes in Task 6)
- [x] stage `run`: `runcmd.start_run` inside the worktree (the `run-step` journal makes it idempotent); record the run session; wait for it; `done` gives stage `ran` (the story stays `running` for Story 12); stage `ended` is for a story that is `done`, `failed` or `blocked` in `flow.json`. A story in stage `ran` is not terminal: it keeps the conductor alive until Story 12 merges it
- [x] follow the newest session: a resume (`AP resume`, by the user, the supervisor or a decision model) makes a new session with `restore_from`. The conductor reads `guard.newest(plan_session)` and `guard.newest(run_session)` on each pass, as the design path does with `design_session`, and stores the new id in the story record, so it never keeps reading the old `failed` session
- [x] the conductor reads sessions through the supervisor state (`state.json`) and waits with `time.sleep(POLL_S)`, with no model and no `wake.deliver` (done: `advance` reads `state.json` only; the `time.sleep(POLL_S)` loop is the existing `Conductor.run`, which calls `advance` after the Task 5 wiring)
- [x] each step reads the record and the flow record first, so a kill and a restart start no second plan session or run session
- [x] write tests (fake `Supervisor` sessions as in `test_autopilot_conductor_prompt`, a `designstart` fake that queues stories A, B (depends on A) and C): the first pass starts A and C only; each stage records its step; a pass after a simulated kill starts no second plan or run; B starts after A is set `done` with `flows.set_step`; a refused `open_step` gives one driver question; a failed plan check gives its question; a plan session and a run session that a resume replaced (`restore_from`) are followed through `guard.newest`, and the record holds the new id (no second plan or run starts)
- [x] run `wc -l` on the new module and the tests of the changed modules - must pass before Task 5

### Task 5: Failed runs, the Codex limit rule, the end rule and the conductor wiring

**Files:**
- Create: `autopilot_driver/conductfail.py` (failed runs and the limit rule; imported by `conductstory.py`)
- Modify: `autopilot_driver/conductstory.py`, `autopilot_driver/conductor.py`, `autopilot_driver/conductwatch.py` (only if a record field changes the `pending` test), `autopilot_driver/flowwatch.py` (`conducted`)
- Modify: `autopilot_driver/recover.py`, `autopilot_driver/flowtext.py`, `autopilot_driver/handoff.py` (the claim stage readers)
- Modify: `tests/test_autopilot_conductor.py`, `tests/test_autopilot_conductor_story.py`, `tests/test_autopilot_recover.py`, `tests/test_autopilot_handoff.py`; create `tests/test_autopilot_conductor_fail.py`

- [x] a run session that ends `failed` (the supervisor gave up) and is not a long limit: `conductfail` starts a decision of the event `run-failed` (subject: story, failed session); `fixed` is checked by `decidecheck.newer_run` (the model resumes with `AP resume`, the existing recovery path; the conductor then follows `guard.newest(run_session)`); `asked` waits for the queue question; `gave-up` gives the driver question with the same retry and stop rules; the conductor starts no second `run-failed` decision for the same failed session unless a rule below says so. The story record `failed` map keeps the refs for each failed session (done: a newer run of the story, also one that is not a resume, is followed first (`conductfail.newer_run`); `catch_up` settles the decision of a replaced failed run and cancels its open question)
- [x] the answer of a `run-failed` question (`asked`): the decision model has ended, so no one applies the answer. When the queue question is answered, `conductfail` starts one new `run-failed` decision for the same failed session. Its job text holds the question and the chosen answer, as `format_text(rel, check, answered)` does for `design-format`; the model applies it (`AP resume`, or a fix, as the answer says). The story record marks `answered` for this failed session, so a restart starts no second follow-up. If the answer is a stop choice (`Stop the story` or `Stop the flow`), the conductor takes the stop path (`Conductor.stop`, as `DECISION_STOPPED` does) and starts no new decision (done: the entry also keeps `answer`, so a retry of the follow-up keeps its text)
- [x] the budget: each start of a decision counts in `MAX_FLOW_STARTS` (30 for the flow) and each event subject in `MAX_STARTS` (2). A refused start (budget spent, or the retry used) gives the one driver question (`Stop the flow`, `Try again`) with fixed text and ids only, never a loop. A resumed run that fails again is a new failed session, so it starts a new `run-failed` decision for that session under the same flow budget (done: the cap of one failed session is one retry after `gave-up` and one follow-up of an answer; then the driver question of the story; its `Try again` sets `grant`, which allows one more start; a spent flow budget is checked before `decide.start`, so it gives the same driver question and no decision)
- [x] a run that failed on a long limit in the external review (`limit.handled_by == 'agent'`, phase external review): with `rule: skip-review` in the log, the conductor starts the run again of the same plan with `--external-review-tool=none` (`runcmd.start_run` with the extra argument; the path in `reviews.md`), logs the rule as the reason (`by autopilot`) and remembers the session in `limit_rule`; with no rule it starts `run-failed`. Confirm in `supervisor/restore.py` that an ended session carries no `skip_external`, which is why the run starts again with the argument. No inbox message path is added (done: confirmed: `prior_state` of `supervisor/restore.py` gives nothing for an ended session; the run of the rule that fails again gets `run-failed`, not a second restart)
- [x] a long limit of another kind (a `failed` run of the category `limit` with the reset more than 6 h away, `handled_by == 'agent'`): `limits.md` has the chat resume the session at the reset, and in this mode no chat wakes it, so the conductor would wait for ever. The conductor starts `run-failed` for it (no rule applies). Its job text (Task 6) says: ask the user with the recommendation `resume after the reset`, and never wait in the model. Record the gap in one backlog item `docs/backlog/`: the conductor resumes a limit-failed run at the reset time with no model and no chat (written in Task 9)
- [x] the claim stage readers: `flows.claim` sets `info['stage']` to `plan` or `run` for the claim `driver` with no step. Read `recover.py` (`next_simple_step`, `claimed in ('explain','decide','run')`, `self.info.get('stage')`), `flowtext.py` and `handoff.needed` (`held_claims`). Each reader that treats a lapsed claim or an unwatched session as a lost chat worker checks `conductrec` first (AGENTS.md): for the label `conductrec.LABEL` it gives no worker brief and no handoff. A dead conductor is restarted by the watchdog (`conductwatch`), not by a chat worker. `flowwatch.conducted` covers the quiet line (done: `conductrec.owns` (key on, record not `done` or `stopped`, also `refused`); `recover` gives no item and no release note for a part of an owned flow, only its why (a `refused` record names the log and `AP flow conduct`); `handoff.needed` skips the label and `flow handoff --worker driver` is refused; `flowtext` is unchanged: the one `QUIET WORKER driver` line stays; `conductwatch` is unchanged)
- [x] `Conductor.step()` order: the existing `quiet`, `FINAL` and top-level `ask` checks stay first. Put the `stories` branch directly after the `ask` check and before the `review_qid` and `check.verdict == 'ready'` checks. After `design start` the record still holds `review_qid` and `check.verdict == 'ready'`, so the old `review(rec)` branch would run again and claim `design-review` again. The `stories` branch calls `conductstory.advance`
- [x] `conductor.start_epic`: after `design start` it releases the design claim, sets the step `stories` (stage `stories`, state `running`) and goes on; it no longer writes `done` there
- [x] the end rule: `conductstory.advance` returns `done` only when every story is `done`, `failed` or `blocked` in `flow.json`. While any story is not terminal (a story in stage `ran` waits for a merge, a queued story waits for its dependency), the record has the state `waiting` (state `running` when a step moved), the step stays `stories`, and the process polls. The note `the stories ran` is written once at `done`. The record is never `done` while a story is `ran` or queued (done: `conductstory.conduct` runs `advance` and then the end rule, the claim and the watch leases)
- [x] claim and watch: one claim of the label `driver` (stage `plan` or `run`, no step); `watch` holds the `worker.json` lease of every watched story session through `conductlease` (a set; `end_all` releases all), so `flow next` shows no lost worker (`flowwatch.conducted`)
- [x] the stop path, a quiet flow and `idle_reason` work as before; a `done` flow starts nothing; with `driver_steps = off` the conductor is idle and the old worker path is unchanged (done: a quiet flow also unholds the held prompt of each plan session)
- [x] write tests: run-failed answered/asked/gave-up cases with a fake CLI, including the answered case (the follow-up decision holds the answer, a restart starts no second one, a stop choice takes the stop path, a spent budget gives the driver question); a failed run that a resume replaced is followed by `guard.newest`; the limit rule with and without `rule: skip-review`; a long limit of another kind starts `run-failed`; the end rule (A in stage `ran`, B queued behind A: the record is `waiting`, not `done`; after A is set `done` and B runs to its end, the record is `done`); `step()` after `design start` does not run `review` again; a live or dead conductor in stage `plan` or `run` gives no worker brief in `flow next`, `flow recover` and `handoff.needed`; `flow status` shows the `driver` claim with the stage `run`; the key off starts no conductor and changes no output; update the Story 4 tests that expected `done` after `design start` (done: `tests/test_autopilot_conductor_fail.py` (19 tests), the classes `Conducted` and `Readers` of `tests/test_autopilot_conductor_story.py`, one test each in `test_autopilot_recover.py` and `test_autopilot_handoff.py`)
- [x] run `wc -l` on `conductor.py` and `conductstory.py` (each 600 lines or fewer), then the tests of the changed modules and `tests.test_autopilot_layout` - must pass before Task 6 (done: `conductor.py` 568, `conductstory.py` 499, `conductfail.py` 235 lines; 527 tests of the changed modules and the 4 kill tests pass)

### Task 6: Job text of the events and the kill test

**Files:**
- Modify: `autopilot/skills/autopilot-design/references/decision-model.md`, `autopilot_driver/decidejob.py`
- Modify: `tests/test_autopilot_decide.py`, `tests/test_autopilot_conductor_kill.py` (INTEGRATION)

- [x] add the sections `plan-prompt`, `review-choice` and `run-failed` to `decision-model.md`: a trivial question gets the `⏩` answer, a critical one goes to the queue with a recommendation, and a plan that changes the scope of the story (its text, its `Done when` or its dependencies) is always critical; `review-choice` follows the rules of the user and the plan review defaults; `run-failed` reads the session log, fixes with `AP resume` or asks, and never changes the plan or the code on its own; it also covers the follow-up job that holds the answer of the user (apply the answer) and a long limit of another kind (ask the user with the recommendation `resume after the reset`, never wait in the model) (done: also a second diagram for the story stages, one job rule (a story job changes no plan, code or scope on its own) and the outcomes table for all five events; the `job.md` and "Skill text" rows of `driver.md` name the three events)
- [x] set `skill=True` for `plan-prompt`, `review-choice` and `run-failed` in `decidejob.EVENTS`; keep the command lists as they are
- [x] kill test: a real conductor process (`AUTOPILOT_LAUNCH_METHOD=popen`, fake runner, fake `claude`, own temporary state folder and mirror fence) is killed in the plan stage and in the run stage; the watchdog pass restarts it at the same step with one plan session and one run session; keep the `Popen` handle and wait for it. A second case with a real conductor process: A is in stage `ran` and B is queued behind A, the record stays `waiting` and the process stays alive; after A is set `done` with `flows.set_step`, the same process starts B (plan, then run) and the record becomes `done` only after B ends (done: the classes `StoryKill` and `StoryEndRule`; the conductor runs `STORY_ENTRY`, the real `flow conduct` with fake starts of the worktree, the plan session and the run, and the watchdog pass starts the same entry; a stress run under load found a race of the end rule: a merge after the read of the pass gave `done` with a stage `ran`, so `conductstory.finish` now ends the stage of each ended story first, with a unit test in `Conducted`)
- [x] write tests: the skill text is named in the job of each of the three events; a missing file settles `no-skill` as before (done: in `tests/test_autopilot_decision_job.py` (`SkillTextTest`), `tests/test_autopilot_decision.py` (a story job starts with the skill text; a missing file gives `no-skill` and no model) and `tests/test_autopilot_design_session.py` (`DecisionModelText`: the three sections); `tests/test_autopilot_decide.py` has no job tests)
- [x] run the tests of the changed modules, and the kill test file (the only test of the restart) - must pass before Task 7 (done: 491 tests of the changed modules and the 6 kill tests pass; the kill file passed 14 runs in parallel under load)

### Task 7: The end-to-end scenario of the story

**Files:**
- Modify: `tests/test_autopilot_conductor_story.py`

- [ ] the scenario of "Done when": an epic with three stories (B depends on A), a fake runner, a fake decision CLI and `driver_steps = on`: the conductor goes from the ready stories (A and C) to the end of each run with no worker and no chat; after A is set `done` (the merge of Story 12), B starts through the same path and runs
- [ ] the three `plan-prompt` cases in one flow: `answered` gives the `⏩` line and the log entry, `asked` gives the queue question with a recommendation, `gave-up` gives the driver question
- [ ] a kill of the conductor object after each step restarts it at the same step with no second plan or run
- [ ] a `run-failed` case in the same flow: a failed run, a fixed resume that the conductor follows through `guard.newest`, and an answered question that starts the follow-up decision
- [ ] `wake.deliver` is never called (a refuse-fake in the fixture); the layout tests pass
- [ ] run `python3 -m unittest tests.test_autopilot_conductor_story tests.test_autopilot_layout` - must pass before Task 8

### Task 8: Verify acceptance criteria

- [ ] run `python3 scripts/run_tests.py` (the unit run), and `python3 scripts/validate_plugins.py`
- [ ] check each point of "Done when" of Story 11 against a test by name; fix any gap
- [ ] check that no test touches the real state folder, `~/.claude.json` or the real mirror
- [ ] verify test coverage of the new modules is 80% or more (use `coverage` if installed; else review by hand)

### Task 9: Documentation

**Files:**
- Modify: `autopilot/skills/autopilot/references/driver.md`, `docs/designs/20261209-autopilot-ralphex-design-step.md`
- Create: one file in `docs/backlog/`; modify `docs/backlog/README.md`
- Modify: `autopilot/README.md` only if user-facing text names the conductor stages

- [ ] check that the Code Layout rows of the new modules exist (each task added its own row)
- [ ] backlog: write one file in `docs/backlog/` (the format of the existing files) and add its line to `docs/backlog/README.md`: a run that failed on a long limit of another kind has no resume at the reset when no chat runs; the conductor could resume it at the reset time with no model (Story 11 asks the user through `run-failed` instead)
- [ ] `driver.md`: describe the story stages, the record map `stories`, the claim, the end rule (state `waiting` until every story is terminal), the claim stage readers that check `conductrec`, the rules `rule: ...`, the limit rule and the `run-failed` follow-up (a layout test checks the imports)
- [ ] epic: mark Story 11 done in the story table, record the answers of Q20 and Q21 in "Open questions, settled per story", correct the `review-choice` sentence of Story 11 (it serves plan review prompts; a limit with no rule starts `run-failed`) and add one line to the decision log
- [ ] the prose of `orchestrator.md`, `worker.md`, `hosts.md`, `report.md` and `SKILL.md` stays as it is (Story 14 changes it)
- [ ] run `python3 -m unittest tests.test_autopilot_layout` - must pass
