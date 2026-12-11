# Autopilot Story 12: Publish, wait for CI, merge and finish from the driver

## Overview
Story 12 of the epic `docs/designs/20261209-autopilot-ralphex-design-step.md`. Story 11 ends each story at the stage `ran`. This story adds the end stages to the conductor (`AP flow conduct`), with no worker and no chat:

```
ran ─► publish ─► ci ─► merge ─► ended ─► next ready story (the same pass loop of Story 11)
         │         │      │
         │         │      └─ conflict ─► decision `merge-conflict`
         │         └─ failed ─► decision `ci-failed` (2 fix attempts, then a critical question)
         └─ no `gh`/`glab`, or no pull request ─► merge with no CI wait

every story done ─► epic pull request body (no model) ─► design publish ─► flow `done` (FLOW done)
```
**Note:** each box is one stage of the story record in `conductor.json`. A conductor that starts again reads the record and the story state in `flow.json` first, so no publish or merge runs twice.

The key `driver_steps` stays off by default, and with it off nothing changes. The old CI handoff (`handoff.poll_checks`) stays for the 2.1.0 worker path until Story 14.

Settled open question (recorded in the epic in the last task):
- **Q22 (parallel limit and CI fix attempts):** the parallel limit stays `design.MAX_ACTIVE = 3` of 2.1.0. A story that waits for CI keeps its slot (state `running`). A fix attempt is one decision model (one `ci-failed` decision; the retry of Story 10 for a lost result does not count). Two decisions for failed CI, then one critical driver question (`Stop the flow`, `Try again`). `Try again` starts a new cycle of two. The event `merge-conflict` uses the same limit of two. The flow budget `MAX_FLOW_STARTS` (30) still ends all starts.

## Context
- Files involved (all in `autopilot/skills/autopilot/scripts/autopilot_driver/`): `conductstory.py` (599 lines, cap 600), `conductrec.py`, `conductprompt.py`, `conductfail.py` (the pattern to follow), `decide.py`, `decidejob.py`, `decidecheck.py`, `ciwait.py`, `netwait.py`, `publish.py`, `epicmerge.py`, `steps.py` (`publish_epic`), `flowdone.py`, `epicexplain.py`
- Also: `autopilot/skills/autopilot-design/references/decision-model.md`, `autopilot/skills/autopilot/references/driver.md`, `docs/designs/20261209-autopilot-ralphex-design-step.md`, `autopilot/README.md`
- New modules: `conductend.py` (the end stages, the end rule, the epic step), `conductci.py` (the CI wait), `conductfix.py` (the decision cycle of `ci-failed` and `merge-conflict`), `conductpr.py` (the epic pull request body)
- Tests: new `tests/test_autopilot_conductor_end.py`, new `tests/test_autopilot_conductor_end_git.py` (INTEGRATION); changed `tests/autopilot_fence.py`, `tests/test_autopilot_conductor_record.py`, `tests/test_autopilot_conductor_story.py`, `tests/test_autopilot_conductor_kill.py` (INTEGRATION), `tests/test_autopilot_decision_job.py`, `tests/test_autopilot_layout.py`
- Related patterns:
  - `conductfail.py`: one decision per event, `asked` waits for the queue answer and starts a follow-up, `gave-up` waits for its driver question, the flow budget gives a driver question.
  - `publish.publish_run(args)`, `epicmerge.merge_step(flow, sid)` and `steps.publish_epic(flow, body=...)` are journaled and safe to run again. The conductor calls them in this process and reads their JSON.
  - A driver question uses `conductprompt.driver_question` with fixed text and ids; `conductstory.wait_ask` clears it on `Try again` and stops the flow on other answers. The tables `ASKS` and `ask_text` of `conductstory` have no entry for the new questions, and `wait_ask` resets nothing. So `conductend` has its own tables (`ASKS`, `ask_text`), its own `ask` and its own answer handling for its questions (`WHYS`). `conductstory.visit` sends a story with such a question to `conductend` before it calls `wait_ask`.
  - The question of the epic step does not use `rec['ask']`: `conductor.step` sends each record-level `ask` to `Conductor.wait_ask`, which accepts only `Try again` and `Start the design again`. The epic step keeps its question in the record field `epic` (`conductrec.DEFAULTS`).
  - Test-only variable `AUTOPILOT_END_STAGES=off` (set by `tests/autopilot_fence.py`): `conductend.owns` is False for the end stages. So the `StoryCase` tests of Story 11 (the stage `ran` stays until a manual `set_done`) and the real conductors of `test_autopilot_conductor_kill.py` run no real publish or merge code. A test of the end stages removes it (`mock.patch.dict`). The variable is gated as `AUTOPILOT_WATCHDOG` is: `conductend.enabled()` honours it only when the state root is in a temp folder (`watchdogjob.in_temp(root)`), so a variable in the environment of a user never switches the end stages off. It is documented in "Test-Only Hooks" of `driver.md` (see Task 1).
  - Run `publish` inside the story worktree (`decide.in_folder`). Run `merge_step` outside it: its cleanup removes the story worktree.
- AGENTS.md rules that apply: no `wake.deliver` call; no text of a repository, a model or a check name in a driver question; each new path skips a `done` or quiet flow (`flows.QUIET_STATES`, `flowdone.flow_finished`); state files only through `common`; each new module gets its row in the Code Layout of `driver.md` at its import level, in the same task; modules stay at 600 lines or fewer; Python 3.9 syntax, CI runs 3.13 (`realpath` and `resolve` differ: compare resolved paths in tests).
- Story 13 runs in parallel and changes `conductor.py`, `conductstory.py`, `sessions.py`, `cli.py` and `driver.md`. So the new code is in new modules. The edits in `conductstory.py` are about ten lines, and `conductor.py`, `sessions.py` and `cli.py` stay unchanged.
- Dependencies: Story 11 (merged), Story 10 (merged).

## Development Approach
- **Testing approach**: Regular (code first, then tests for each task).
- Complete each task fully before the next one.
- **Test isolation rule for every task:** a test uses its own new folder from `mktemp -d` (in Python, `tempfile.mkdtemp` or the existing fixtures) and never deletes or writes the autopilot state folder, a flow file or another worktree. Each test module imports `tests/autopilot_fence.py` first. A fake `gh` and a fake `claude` on a temporary `PATH` replace the host tool and the model. No test calls `wake.deliver` for real. A test that starts a real process sets `AUTOPILOT_LAUNCH_METHOD=popen`.
- **Test run rule:** after each task run only the test files of the changed modules (`python3 -m unittest tests.test_<module>`). Run the unit run (`python3 scripts/run_tests.py`) once, in Task 8. Never run `--all`, `--integration` or `tests/test_autopilot_conductor_kill.py` locally. CI runs them. Check the syntax of a file that you cannot run with `python3 -m py_compile`.
- **Size rule:** after each task that edits `conductstory.py`, check `wc -l` (600 or fewer).
- Side findings: fix a small issue inside this scope now. Write any other real issue as one file in `docs/backlog/` and add its line to `docs/backlog/README.md`. Do not fix it here.
- **CRITICAL: every task MUST include new or updated tests.**
- **CRITICAL: all tests of the changed modules must pass before the next task.**

## Safety rules for every task (autopilot)
- Run each test or smoke test with your own folder: make it with `mktemp -d`, keep it in a new variable (for example `TMP_STATE`) and use it inside one shell call.
- Never delete or write the live autopilot state folder (`~/.local/state/autopilot`), a flow file, the state mirror or the worktree of another story.
- Never run `rm` on this worktree, the state root or the mirror, or on `AUTOPILOT_STATE_DIR` or another variable that the runner set.

## Implementation Steps

### Task 1: The end rule and the room in `conductstory.py`

**Files:**
- Create: `autopilot_driver/conductend.py`
- Modify: `autopilot_driver/conductrec.py`, `autopilot_driver/conductstory.py`, `autopilot/skills/autopilot/references/driver.md` (the Code Layout row of `conductend`, the `conductstory.py` row, one row of "Test-Only Hooks"), `autopilot/README.md` (the module in its Code Layout table)
- Modify: `AGENTS.md` (one added line only), `tests/autopilot_fence.py`, `tests/test_autopilot_conductor_record.py`, `tests/test_autopilot_conductor_story.py`, `tests/test_autopilot_layout.py`

- [x] `conductrec.py`: add the story stages `ci` and `merge` to `STORY_STAGES` (order: `worktree`, `plan`, `run`, `ran`, `ci`, `merge`, `ended`); add the story fields `ci` (None) and `fix` (map event → cycle entry) to `STORY_DEFAULTS`; add the record field `epic` (None; then {pr, ask}: the epic pull request and the question of the epic step) to `DEFAULTS` and to `PROGRESS`; describe the three fields in the module docstring
- [x] `conductend.py`: add `ended(step)` (state `done`, `failed`, or `blocked` with no `conflicts`), `conflicted(step)` (state `blocked` with `conflicts`: a story that waits for its `merge-conflict` decision), `all_ended(info)` (moved from `conductstory.py`, uses `ended`), `enabled(root)` (False only when `AUTOPILOT_END_STAGES=off` is set and `watchdogjob.in_temp(root)` is true for the state root; a user environment never switches it off), `owns(story)` (True when `enabled()` and the story stage is `ran`, `ci` or `merge` with no question of another module, or when its question has one of the `WHYS` of `conductend`), `visit(...)` (for now it returns None), `epic(conductor, info)` (for now it returns True), and, moved from `conductstory.py` now (decided up front, no fallback), `end_stage` and `finish` with their conflicted-story rule (they need only `conductrec`, `conductprompt` and `note`; check there is no import cycle; `conductstory` keeps no copy and calls them through `conductend`)
- [x] `tests/autopilot_fence.py`: set `AUTOPILOT_END_STAGES=off` (as it sets `AUTOPILOT_DESIGN=1`), so the `StoryCase` tests and the conductors of the kill file keep the Story 11 behaviour; add one line about it to "Autopilot Test Isolation" of `AGENTS.md` (one added line and no other change in the file: Story 13 may edit the same list, so keep the hunk small)
- [x] `conductstory.py`: import `conductend` (keep the import tuple at the same line count); add `ci` and `merge` to `AFTER_WORKTREE` (a story queued again at these stages must count as `requeued`); in `visit`, put `if conductend.owns(story): return conductend.visit(conductor, sid, step, story, rec, info)` before the `story['ask']` check, and delete the `ran` comment line at its end; delete `end_stage`, `finish` and the old `all_ended` (they moved to `conductend`) and call `conductend.end_stage`, `conductend.finish` and `conductend.all_ended` from `visit` and `conduct`; in `conduct`, call `conductend.epic` before `finish` (`held = ...; return conductend.finish(conductor, now) if held is True else held`); update the `Layer:` imports, the `ran` row and the end rule in the docstring in as few lines as possible. Check `wc -l` is well under 600: the move gives room, and Story 13 edits the same file
- [x] `driver.md`: update the `conductstory.py` table row in this task (its "it imports ..." list names `conductend`; the stage `ran` hands over to `conductend`; `end_stage` and `finish` live there). Task 9 only re-checks it
- [x] add the `conductend.py` row to the Code Layout diagram and table of `driver.md` at its import level now, and add `conductend` to the `layout ... conduct` row of the Code Layout table of `autopilot/README.md` (`test_the_readme_names_each_module` of `tests/test_autopilot_layout.py` fails for a module with no README entry, so each task that adds a module edits the README table in the same task). Task 4 makes `conductend` import `conductci` and `conductfix`, and Task 5 makes it import `conductpr`: each of these tasks moves the `conductend` row below the new modules in the same task (the layout test checks the rows against the imports)
- [x] "Test-Only Hooks" of `driver.md`: add the row `AUTOPILOT_END_STAGES=off` (the conductor runs no end stage for a state root in a temp folder; `tests/autopilot_fence.py` sets it) and change "Nine environment variables" to the new count; in `tests/test_autopilot_layout.py` add `AUTOPILOT_END_STAGES` to the `TEST_ONLY_HOOKS` regex and to the tuple of `test_driver_md_documents_each_hook_as_test_only`, so no skill, help text or config template can name it
- [x] tests: the new story fields and the record field `epic` have defaults; `enabled` is True with the variable `off` and a state root that is not in a temp folder, and False only in a temp folder; `owns` is False with the variable `off` (temp root) and for a question of another module; `conductrec.pending` and `conductrec.owns` give None and False for a record `done` with a `failed` story that is queued again (the side finding of Task 9); a story `blocked` with `conflicts` keeps its stage and does not end the flow; a story `blocked` with no conflicts ends as before; a story queued again at `ci` or `merge` is `requeued`; the Story 11 tests still pass with the variable `off`
- [x] run `python3 -m unittest tests.test_autopilot_conductor_record tests.test_autopilot_conductor_story tests.test_autopilot_layout` - must pass before Task 2 (the README test is in it)
- [x] ➕ `conductend.renewed(story)`: `conductstory.begin` resets `ci` and starts a new cycle of each `fix` entry (the `refs` stay and `base` is their count) when a story is queued again, so a new cycle never takes an old decision as its own

### Task 2: The CI wait (`conductci.py`)

**Files:**
- Create: `autopilot_driver/conductci.py`, `tests/test_autopilot_conductor_ci.py`
- Modify: `autopilot/skills/autopilot/references/driver.md` (Code Layout row), `autopilot/README.md` (the module in its Code Layout table)

- [x] add the `conductci.py` row to the Code Layout diagram and table of `driver.md` at its import level, and `conductci` to the README table, in this task
- [x] `no_wait(url, folder)`: the reason that the story goes on with no CI wait, or None. No pull request URL, no `gh` or `glab`, or an unsupported host gives a reason (`ciwait.problem`). The reason goes to the flow log as a note. It is no question
- [x] `begin(flow, sid, url)`: write the record `ci` of the story ({url, t, checks}) through `conductrec.update_story`, once; a record of the same URL is kept
- [x] `poll(flow, sid, story, folder)`: when `ciwait.poll_due` says so, call `ciwait.look_up`, ask `netwait.online` after a failed lookup, call `ciwait.advance`, save the new `checks` in the story record, and return the result (`passed`, `none`, `merged`, `failed`, `manual`, `closed`, `unknown`) or None while the checks run
- [x] `reset(flow, sid)`: a new record for a new head (after a fix or `Try again`)
- [x] tests with a fake `gh` on a temporary `PATH` (its output comes from a file that the test changes): passed, failed, pending then passed, `none` after `NO_CHECKS_S`, a failed lookup that counts as an error only with a network, `unknown` after `MAX_ERRORS`, no `gh` gives no CI wait, a poll before `POLL_S` makes no lookup; patch `ciwait.POLL_S` and `NO_CHECKS_S`, never `time.sleep`
- [x] run `python3 -m unittest tests.test_autopilot_conductor_ci tests.test_autopilot_layout` - must pass before Task 3

### Task 3: The events `ci-failed` and `merge-conflict` and their decision cycle (`conductfix.py`)

**Files:**
- Create: `autopilot_driver/conductfix.py`, `tests/test_autopilot_conductor_fix.py`
- Modify: `autopilot_driver/decidejob.py`, `autopilot/skills/autopilot-design/references/decision-model.md`
- Modify: `tests/test_autopilot_decision_job.py`, `tests/test_autopilot_decision.py`, `autopilot/skills/autopilot/references/driver.md` (the `conductfix.py` row of the Code Layout), `autopilot/README.md` (the module in its Code Layout table)

- [x] add the `conductfix.py` row to the Code Layout diagram and table of `driver.md` at its import level (`conductend` imports it in Task 4), and `conductfix` to the README table, in this task
- [x] `decidejob.EVENTS`: set `skill=True` for `ci-failed` and `merge-conflict`; add `publish` to the commands of `merge-conflict` (the recovery needs it: "Flows, Workers and Conflicts" in `recovery.md`); keep the outcomes and the subjects
- [x] `decision-model.md`: add the sections `ci-failed` (read the failed checks with `gh` or `glab`, fix the cause in the story worktree, run the tests, commit, `AP publish <run-session> --step <id>`, stop; or ask one critical question with a recommendation; never change the scope of the story) and `merge-conflict` (merge `epic/<slug>` into the story branch, resolve the files, run the tests, commit, publish again, run `design merge`; never take one side of a conflict without a check; ask when unsure). Scope the rule "a story job changes no code on its own" to the events that it names, so it does not forbid these two fixes. Update the outcomes table. The text is checked by `tests/test_autopilot_decision_job.py` (`REFERENCE` and `SkillTextTest`: `STORY_EVENTS` and `SKILL_EVENTS` there list the events with the flag, and the job text names the file). Add `ci-failed` and `merge-conflict` to `STORY_EVENTS`, and add a test there that the reference holds a section for each event with `skill=True`, names `publish` for `merge-conflict`, and has an outcomes row for each outcome of `EVENTS` (`tests/test_autopilot_decision.py` line 1264 already compares the allowed `(event, outcome)` pairs with `EVENTS`; extend it for the two events)
- [x] `conductfix.py`: the story field `fix[event]` holds {refs, answered, answer, base, exhausted}. `handle(conductor, sid, story, event, subject, text, ask)` finds or starts the next decision, advances it with `decide.advance`, and returns `fixed`, `wait` or the result of the stop path. `ask` is a function of `conductend` that asks its driver question (`conductfix` imports no `conductend`). The subject of `ci-failed` is always the same (story, pull request) and the subject of `merge-conflict` is the story, so the lookup `conductprompt.newest_decision(flow, event, subject, after)` uses `after` = the last id of `refs` (the decision of the attempt before; None for the first one of the flow). Without `after` a kill or a `Try again` finds an older decision of the same subject. A start looks up first, so a kill starts none twice. `renew(flow, sid, event)` is the `Try again` of the limit question: it moves `base` to the new attempt count and clears `exhausted`, and it can run twice with the same effect `asked` waits for the queue answer, a stop answer runs `conductor.stop`, another answer starts one follow-up decision with the answer in its text. `gave-up` waits for its driver question; `Try the decision again` starts the next attempt, any other answer runs the stop path. `ATTEMPTS = 2` decisions per cycle. At the limit, or with the flow budget spent, call `ask` for one driver question (`Stop the flow`, `Try again`) and set `exhausted`; `conductend` runs `renew` for the answer `Try again` before it clears the question, and a new cycle starts
- [x] `event_text(event, ...)`: fixed ids, the attempt number, the counts of failed checks, the conflict files (bounded) and the answer of the user; no `wake.deliver`
- [x] tests (fake `claude`, as `tests/test_autopilot_conductor_fail.py`): `fixed`, `asked` then answer then follow-up, `asked` then stop answer, `gave-up` then retry, `gave-up` then stop, two attempts then the driver question, `renew` and a new cycle (the first start of the new cycle ignores the decisions of the old one: `after` is the last ref), a kill and a restart find the decision of the same cycle, budget spent, a kill between the start and the record write starts one decision, a quiet flow starts none; the job of each event names its skill text and `publish`
- [x] run `python3 -m unittest tests.test_autopilot_conductor_fix tests.test_autopilot_decision_job tests.test_autopilot_decision tests.test_autopilot_design_session tests.test_autopilot_layout` - must pass before Task 4

### Task 4: The end stages: publish, CI, fix, merge, cleanup and the next story

**Files:**
- Modify: `autopilot_driver/conductend.py`, `conductci.py`, `conductfix.py`, `conductstory.py` (one line), `publish.py`, `epicmerge.py`, `tests/test_autopilot_steps.py`, `tests/test_autopilot_conductor_story.py` (one line), `autopilot/skills/autopilot/references/driver.md` (stage rows, and the `conductend.py` row moved below `conductci.py` and `conductfix.py`), `autopilot/README.md` (the order of the names in its row, if it changes)
- Create: `tests/test_autopilot_conductor_end.py`

⚠️ Found in Task 3, for the code of this task:
- `conductfix.handle` takes `text` as a function: `functools.partial(conductfix.event_text, event, flow, sid, facts)`. `ask` is a function of the event name (`ask(event)`), so the `why` of its question is the event.
- The model of `merge-conflict` runs `design merge` itself. So the story is `done` in `flow.json` while its decision still runs. The live `decide` session keeps the story worktree (`cleanup.folder_blockers`) and stops the end of the flow (`flowdone.close`). Let `handle` give `FIXED` first, then end the story and try its cleanup again.
- A settled `fixed` decision gives `FIXED` again in each later call. Write the stage `merge` and the new CI record in one `update_story` call. Else a kill between them lets a second failure of the checks go on to the merge.
- `Try again` of the `ci-failed` limit question needs `conductci.reset` too. Else a fix that the user pushed by hand is not seen, and with a spent flow budget the same question comes back.
- `epicmerge.check_run` refuses a story with no `pr`. So `merge_step` fails for a story that was published with no `gh` or `glab`. The path "merge with no CI wait" needs a change there (the final `published_status` with no request), with its test.

- [x] `conductend` imports `conductci` and `conductfix`: move its `conductend.py` row in the Code Layout of `driver.md` below theirs
- [x] the questions of `conductend`: `WHYS`, `ASKS` (why: options, reason) and `ask_text(why, flow, sid)` for `publish`, `merge`, `ci-other`, `ci-failed` and `merge-conflict` (the last two are the limit questions of `conductfix`); `ask(conductor, sid, why)` as `conductstory.ask` (fixed text, ids only, `about=' of story <id>'`, the story field `ask`). `wait_ask(conductor, sid, story)` for them: an unanswered question waits; a stop answer or no answer runs `conductor.stop`; `Try again` first runs the reset of its why (`ci-other`: `conductci.reset`; `ci-failed` and `merge-conflict`: `conductfix.renew`; `publish` and `merge`: none) and only then clears the question (`conductrec.update_story(ask=None)`) and writes the note. A kill between the reset and the clear repeats the same reset on the next pass with the same effect. Without this reset the next pass finds the same `manual`, `closed` or `unknown` result and asks again
- [x] seams `publish_story(flow, sid, session, wt)` (the Namespace of `publish`, `publish.publish_run` under `decide.in_folder(wt)`, stdout read as JSON) and `merge_story(flow, sid)` (`epicmerge.merge_step`, run outside the story worktree); both turn `SystemExit`, `FlowError` and `LockTimeout` into a problem text that goes to the flow log and one driver question (`publish` or `merge`; options `Stop the flow`, `Try again`)
- [x] stage `ran`: do not test `published_sha`: `publish.push_run` records it in `record-push`, before the `pull-request` step, so a kill between them would skip the pull request and the merge would fail with no `pr`. Skip the publish only when the story in `flow.json` has the final fields of the newest run session: `published_session` equal to it, and either `pr`, or (no pull request: no `gh` or `glab`) `published_sha` together with `published_session` and the reason `skipped` in `published_status` (the final field that `publish_run` writes when it finds no pull request tool; check its exact name in `publish.py` and use it), with a publish journal that is complete. A new push that has no request drops `pr` (`drop=('pr',)`), so the skip test never reads an old `pr`. With no `gh`, a story therefore publishes once and not on every pass. Else call `publish_story` again: `publish_run` is journaled and safe to run again. Then go to `ci` when a pull request exists and `conductci.no_wait` is None, else to `merge` with a note
- [x] stage `ci`: `conductci.poll`. `passed`, `none` and `merged` go to `merge`. `failed` goes to `conductfix.handle` (event `ci-failed`, subject story and pr); `fixed` calls `conductci.reset` and then goes to `merge` (the decision may have pushed a new commit: the poll record of the old head is not valid, and the merge check `epicmerge.check_run` needs `published_sha` and `published_session` of the newest push; a fix with `AP publish <run-session>` keeps the same run session, so `published_session == last_run` holds). `manual`, `closed` and `unknown` give one driver question `ci-other` (fixed text: the id, the result class; options `Stop the flow`, `Try again`); `Try again` runs `conductci.reset` in `conductend.wait_ask` (see above), so the next poll starts a new record
- [x] stage `merge`: call `merge_story`. The cleanup of the story is part of `merge_step` (it removes the story worktree and is journaled: `cleanup.clean_story`), so the conductor makes no second cleanup call. A merge that gave `done` with an incomplete cleanup is retried through `merge_story` on the next pass (`merge_step` of a `done` story tries the cleanup again). A merge gives the story `done`: note the `cleanup.kept` reason when there is one and the stories that are ready now; the next pass starts them through the Story 11 path (`flows.ready_steps`). A conflict (`merged: false`, `conflicts`) goes to `conductfix.handle` with the event `merge-conflict`; the story waits `blocked` while its decision runs; `fixed` ends the story (state `done`). A story that a merge ended gets the stage `ended` by the Story 11 `end_stage`
- [x] every path checks `decide.flow_quiet` and `flowdone.flow_finished` first; no path calls `wake.deliver`; a driver question holds fixed text with ids and a result class only
- [x] the tests of the end stages remove `AUTOPILOT_END_STAGES` (`mock.patch.dict`) in their own fixture class of `tests/test_autopilot_conductor_end.py`, which extends `StoryCase`. The Story 11 tests in `tests/test_autopilot_conductor_story.py` (stage `ran` and `set_done`, for example lines 227, 790, 1153 and 1564) keep the variable `off` from `autopilot_fence` and need no change; check that they still pass
- [x] tests over the `StoryCase` fixture (fake `publish_story` and `merge_story`, fake `gh`, fake `claude`): one story passes publish, CI and merge with no worker, and the dependent story starts on the next pass; no `gh` merges with no CI wait; failed CI gets a fix and a second publish (the decision checks the new checks, the story merges); failed CI gets a queue question; two failed fixes give the critical question; `manual`, `closed` and `unknown` give `ci-other`, and `Try again` resets the CI record (the next pass makes a new lookup, no second question); after a `fixed` decision whose `published_sha` changed, `conductci.reset` starts a new record, and the merge goes on only with the new `published_sha`; a no-`gh` story publishes once and the next pass skips the publish; a kill after the push and before the `pull-request` step publishes again (no `pr` yet); a failed publish and a failed merge give their questions; a conflict starts `merge-conflict`, and its `fixed`, `asked` and `gave-up` cases; a quiet or done flow starts nothing; `wake.deliver` is never called
- [x] run `python3 -m unittest tests.test_autopilot_conductor_end tests.test_autopilot_conductor_story tests.test_autopilot_conductor_ci tests.test_autopilot_conductor_fix tests.test_autopilot_layout` - must pass before Task 5

➕ Done in this task, different from the text above:
- `published_status` is the status of the run, so it does not show "no request tool". `publish` now records the story field `pr_skipped` = `no-tool` (`publish.NO_TOOL`) in place of `pr`. `epicmerge.no_request` accepts such a story only with `driver_steps = on`. A flow with the option off has the old refusal.
- `fixed` writes the stage `merge` and the new CI record (`conductci.new`) in one `update_story` call. It does not call `conductci.reset`.
- `close` ends a merged story: it waits for the end of its decision model (`conductfix.settled`), cancels its open question, tries the cleanup once more and writes the stage `ended`.
- `follow_run`: a newer run of the story sends it back to the stage `run`. `unpublished`: a branch with a commit that no publish recorded goes back to `ran`, so it is published and checked before the merge.
- For Task 5: `all_ended(info, rec)` is True only when no `done` story waits for `close`. In a finished flow (for example, an epic pull request that the user opened) it does not wait for `close`, because no pass visits the stories.

### Task 5: The epic pull request and the end of the flow

**Files:**
- Create: `autopilot_driver/conductpr.py`, `tests/test_autopilot_conductor_pr.py`
- Modify: `autopilot_driver/conductend.py`, `autopilot_driver/flowdone.py`, `autopilot_driver/recover.py` (the shared test of the final publish), `tests/test_autopilot_flowdone.py`, `autopilot/skills/autopilot/references/driver.md` (the `conductpr.py` row, and the `conductend.py` row moved below it), `autopilot/README.md` (the module in its Code Layout table), `tests/test_autopilot_conductor_end.py`

- [x] add the `conductpr.py` row to the Code Layout of `driver.md` at its import level, and move the `conductend.py` row below it (`conductend` imports `conductpr` now); add `conductpr` to the README table in this task
- [x] `conductpr.body(flow, info)`: no model. The text holds the epic title, the goal (`epicexplain.goal_text`), the table of the stories (id, title, state, pull request URL, merged commit) and the line `(autopilot design publish)`. It is bounded (about 8000 characters, cut at a line). The epic file is read from the epic worktree, and a missing file gives the table only
- [x] `conductend.epic(conductor, info)`: when every story is `done`, call `steps.publish_epic(flow, body=...)` once (the record field `epic` of `conductor.json` and `info['epic']['pr']` show an earlier publish, so a restart calls it no second time). Read the result: `flow_done` True means `flowdone.close_epic` closed the flow, and `epic` returns True so `finish` writes the record `done`. `flow_done` False with a `pr` (`flowdone.close` refused: a session is still live) gives the question `epic-publish` (`Stop the flow`, `Try again`), and the record stays `running`; `Try again` calls `publish_epic` again (it is safe to run again). When a story is `failed` or `blocked`, make no pull request: return True with a note (as today). A `FlowError` gives the same question. A publish that opened no pull request (no `gh`) gives one question (`Try again`, `Finish with no pull request`). This question is in the record field `epic` ({qid, why}) and not in `rec['ask']`, because `conductor.step` sends each `rec['ask']` to `Conductor.wait_ask`, which stops the flow on every answer but `Try again` and `Start the design again`. `conductend.epic` reads the answer itself (as `wait_ask` of `conductend` does): `Try again` clears the field, `Finish with no pull request` runs `flowdone.done_by_hand`, each other answer runs `conductor.stop`. The texts of these questions are in `conductend.ASKS` and `ask_text`
- [x] tests: the body holds the goal, the story rows and the links, stays bounded and holds no model call; the last merge opens the epic pull request (fake `steps.publish_epic`; a real one over a test repository is Task 7), the flow is `done`, `flow next` prints `FLOW done`, and the conductor record is `done`; a failed story gives no epic pull request; a restart after the publish calls it no second time; `flow_done` False gives the question and the record stays `running`; the no-`gh` and the `FlowError` questions, and each of their three answers (`Finish with no pull request` runs `done_by_hand` and stops no flow; the conductor record `epic` field is cleared on `Try again`)
- [x] run `python3 -m unittest tests.test_autopilot_conductor_pr tests.test_autopilot_conductor_end tests.test_autopilot_conductor_story tests.test_autopilot_flowdone tests.test_autopilot_layout` - must pass before Task 6

➕ Done in this task, different from the text above:
- `flowdone.epic_published(info)` finds the earlier publish: `epic.pr` exists and `published_at` is not before the last `merged_at`. `epic.pr` alone is not enough: it can be a draft that the user opened before the last merge. `recover.next_epic_step` uses the same test now.
- With the epic published and a live session, `Try again` does not call `publish_epic` again. Only the end of the flow is left (`conductend.closed`). A second publish could open a second request after the user merged the first one.
- Each pass that waits with a published epic looks at the live sessions again. After the last one ended, the flow is `done` and the question is cancelled.
- `Finish with no pull request` is the first option of `epic-no-pr`, so it is the recommendation. A timer takes the recommendation after 15 minutes. `Try again` there would ask again without end on a host with no `gh`.
- `Finish with no pull request` waits for a live session or another open question (`done_by_hand` refuses them), with one note. The answer stays, and each pass tries it again.
- `ask_epic` sets `reopened` in `flow.json` when the active flow counts as finished (it has `epic.pr`). Else no watchdog starts a lost conductor that waits for the answer, and nothing wakes the chat.
- The questions are in their own table (`EPIC_ASKS`, `epic_text`), because `WHYS` (from `ASKS`) names the questions of a story only.
- `conductpr` is on the line of `conductci` in the Code Layout diagram. That line is below `conductend` already, so the `conductend` line did not move.
- `conductend.py` has 591 lines, and the limit is 600. A later task that needs more code there moves the epic step to its own module first.

### Task 6: A kill in each stage

**Files:**
- Modify: `tests/test_autopilot_conductor_end.py`, `tests/test_autopilot_conductor_kill.py` (INTEGRATION)

- [x] unit kills (a new `Conductor` object after each kill): a fake `publish_story`, `merge_story` and `publish_epic` do their effect, then raise a `BaseException` before the record write. After the restart each of them has one effect: one publish, one merge commit, one epic pull request. Also a kill in the CI wait (the poll record keeps `t`), in a `ci-failed` decision (one decision), in a `merge-conflict` decision and between the `done` merge and the stage `ended`
- [x] real kill (INTEGRATION, `AUTOPILOT_LAUNCH_METHOD=popen`, own temporary state folder and mirror fence, keep the `Popen` handle and wait for it): a real conductor is killed in the stage `ci`; the watchdog pass starts it again at the same stage, with the poll record (`t`) kept. The fake `gh` appends one line to a call-log file in the test folder for each lookup; the test counts the lines of that file (no timing): the lookups after the restart continue the same series and the story record keeps one `ci` record. A `mock.patch` of `ciwait.POLL_S` does not reach a real conductor process, so the test sets `AUTOPILOT_CI_POLL_S` (and `AUTOPILOT_CI_NONE_S`) in the environment of the child (`mock.patch.dict(os.environ)` before the start). The test removes `AUTOPILOT_END_STAGES` for its own conductor only (`mock.patch.dict` before the start); the state root is in a temp folder, so `conductend.enabled` still honours a set variable, and the test removes it. The story in `flow.json` already has `pr` (a `https://github.com/...` URL, which is what `ciwait` reads for the host), so the real conductor runs no publish. The stages `publish` and `merge` have no real-process kill here: their kills are the unit kills above and the real-Git rerun of Task 7. The other tests of the kill file keep the variable `off` from the fence (the stage `ran` and `self.merged(...)` of `StoryEndRule` stay as they are). Write it, but do not run it locally: check it with `python3 -m py_compile tests/test_autopilot_conductor_kill.py` and a `unittest.TestLoader().loadTestsFromName` import check
- [x] run `python3 -m unittest tests.test_autopilot_conductor_end` - must pass before Task 7

➕ Done in this task, different from the text above:
- No code of the driver changed: the tests found no fault. A check in a temporary copy broke 7 guards of the driver, one at a time, and the new tests caught each one.
- `test_a_kill_before_each_record_write_does_nothing_twice` takes one story through a failed check, a conflict and the epic publish. Each new state of the record gets a kill before its first write.
- The real kill holds the lock of the record during the kill. Else a dead process can keep that lock for 60 seconds (`LOCK_STALE_S`), and the wait of the test ends first.
- `STORY_ENTRY` has a fake `merge_step`, so the real conductor goes on from the checks to the start of story B. Only the class `EndKill` switches the end stages on.
- The real kill test did not run locally (see the test run rule). CI runs it first. Its steps passed in a scratch harness that makes the passes in one process, with no real conductor.

### Task 7: The scenario of the story with real Git and a fake `gh`

**Files:**
- Create: `tests/test_autopilot_conductor_end_git.py` (add it to `INTEGRATION` in `scripts/run_tests.py` with its reason: real Git repositories and a bare remote)

- [x] own temporary folders: a bare remote, a repository with an epic of two stories (B needs A), the real `publish.publish_run`, `epicmerge.merge_step` and `steps.publish_epic`, a fake `gh` (`pr list`, `pr create`, `pr view`), a fake `claude` as the decision CLI, a fake runner for the runs; `driver_steps = on`; the test removes `AUTOPILOT_END_STAGES` (`mock.patch.dict`);
- [x] the host of the remote: a bare local remote has no host name, and `remotes.remote_host` reads only the host name. So `publish.pr_tool` finds no `gh`, `publish_run` opens no pull request, and `epicmerge.check_run` refuses the merge. `url.<bare path>.insteadOf <github URL>` does not help: `git remote get-url` (`remotes.remote_url`) expands `insteadOf` and returns the local path (checked). So the test patches the name `remote_host` in the modules that look it up: `publish`, `steps` and `ciwait` (`mock.patch.object(publish, 'remote_host', ...)`; it returns `github`), keeps the bare path as the push URL, and the fake `gh` prints `https://github.com/test/epic/pull/<n>` URLs. Check with the real call that `repo_url` and `view_argv` need nothing more; when they do, patch them in the same way. The repository with no `gh` keeps the same patch and has no `gh` on the `PATH`, so `pr_tool` gives no tool and `publish_run` opens no pull request
- [x] the same environment:  `AUTOPILOT_MIRROR_FENCE`, `AUTOPILOT_WATCHDOG=off`, `AUTOPILOT_NET_CHECK=on`, `AUTOPILOT_WAKE=off` and the temporary `HOME`
- [x] the scenario of "Done when": story A passes publish, CI and merge with no worker; B starts after it; a failed CI of B gets one fix (the fake `claude` commits and publishes again) and then the second CI passes; a conflict of a story starts its event; a repository with no `gh` on the `PATH` merges with no CI wait; the last merge opens the epic pull request, the flow is `done` and `flow next` ends with `FLOW done`
- [x] add the file to `INTEGRATION` of `scripts/run_tests.py` now, with its reason as a comment (real Git repositories, a bare remote and real processes), and check that `python3 scripts/run_tests.py --help` or a read of the tuple shows it, so the unit run does not pick it up
- [x] run this one file alone: `python3 -m unittest tests.test_autopilot_conductor_end_git` (it is the only test of the real publish, merge and epic calls from the conductor; AGENTS.md allows this). Do not run `--integration` or the kill file

➕ Done in this task, different from the text above:
- No patch of `remote_host`: the fixture `EpicRepo` has a bare remote behind `git@github.com:o/r.git` with a fake `ssh`, so the real `remotes.remote_host` finds GitHub. The URLs of the requests are `https://github.com/o/r/pull/<n>`.
- The plan session, the run and the decision model run under real supervisors too. Only the programs `ralphex`, `claude`, `gh` and `ssh` are fakes. The test makes the conductor passes in its own process.
- The check of the fake `gh` reads the pushed commit in the bare remote: each Python file of `src/` must compile. So the second CI passes only after a real commit and a real second publish.
- The conflict has its own test with two parallel stories that write the same file. Two stories with B after A give no conflict.
- `KilledWithRealGit` is the real-Git rerun that Task 6 names: seven kills, each one after an effect that no journal or record knows yet. The result has one request and one merge commit for each story, and one epic request.
- ⚠️ `design start` refuses a repository with no `gh` or `glab` (`steps.publish_access`). So the test removes the fake `gh` after `design start`. Backlog item: `docs/backlog/20261210-autopilot-design-start-needs-gh.md`.
- No code of the driver changed: the tests found no fault in the end stages. A check in a temporary copy broke 6 rules of the driver, one at a time, and the tests caught 5. The sixth (the lookup of an earlier merge commit) changes nothing here: `git merge` makes no second commit.

### Task 8: Verify acceptance criteria

- [x] run `python3 scripts/run_tests.py` (the unit run) and `python3 scripts/validate_plugins.py`
- [x] check each point of "Done when" of Story 12 against a test by name, and fix a gap: story passes publish, CI and merge with no worker; failed CI gets a fix and a second publish, or a queue question; a conflict starts its event; no `gh` merges with no CI wait; the last merge opens the epic pull request and the flow is `done`; a kill in each stage restarts with no second publish or merge
- [x] check that `scripts/run_tests.py` lists `tests/test_autopilot_conductor_end_git.py` in `INTEGRATION` with a reason (`grep -n conductor_end_git scripts/run_tests.py`), and that the unit run does not run it
- [x] check that the change of `AGENTS.md` is one added line (`git diff --stat AGENTS.md`): it is a shared-edit file with Story 13
- [x] check that only the tests of the end stages remove `AUTOPILOT_END_STAGES`, and that the `StoryCase` tests and the kill file still use the value `off` from `autopilot_fence`
- [x] check that `wc -l` of `conductstory.py` is 600 or fewer, that `conductor.py`, `sessions.py` and `cli.py` are unchanged, and that no test touches the real state folder, `~/.claude.json` or the real mirror (each new test file imports `autopilot_fence` before the driver)
- [x] check the coverage of the new modules (`conductend`, `conductci`, `conductfix`, `conductpr`) with the standard `trace` module (80% or more) and add a test for a gap

➕ Results of this task:
- The unit run passes: 3003 tests in 63 files, 1 skipped (Windows only), 0 failed. `validate_plugins.py` passes. No code of the driver changed.
- The tests of each "Done when" point (`end` = `test_autopilot_conductor_end`, `git` = `test_autopilot_conductor_end_git`, `kill` = `test_autopilot_conductor_kill`):

| Point | Tests |
|---|---|
| publish, CI and merge with no worker | `end` `Passes.test_publish_ci_and_merge_then_the_dependent_story_starts`; `git` `Scenario.test_two_stories_with_a_ci_fix_reach_the_epic_pull_request` |
| failed CI: a fix and a second publish | `end` `Checks.test_failed_checks_get_a_fix_a_second_publish_and_the_merge`; `git` the same scenario |
| failed CI: a queue question | `end` `Checks.test_failed_checks_can_ask_the_user`, `Checks.test_two_failed_fixes_give_the_critical_question_and_try_again_a_new_cycle` |
| a conflict starts its event | `end` `Merges.test_a_conflict_starts_one_decision_with_its_facts`; `git` `Scenario.test_a_conflict_of_two_stories_gets_its_decision_and_merges` |
| no `gh`: a merge with no CI wait | `end` `Passes.test_no_gh_merges_with_no_ci_wait`; `git` `Scenario.test_no_gh_merges_with_no_ci_wait` |
| the last merge opens the epic pull request, the flow is `done` | `end` `Epic.test_the_last_merge_opens_the_request_and_ends_the_flow`; `git` the first scenario |
| a kill in each stage | `end` `Kills` (13 tests); `git` `KilledWithRealGit`; `kill` `EndKill` (CI runs it, not run here) |

- `AUTOPILOT_END_STAGES` is removed only in `EndCase`, `EndGitCase`, `EndKill` and in the tests of the switch itself (`EndRule.end_stages_on` in `test_autopilot_conductor_story`). `StoryCase` and the other classes of the kill file keep `off`.
- `conductstory.py` has 564 lines. `conductor.py`, `sessions.py` and `cli.py` have no change. `AGENTS.md` has one added line. The list of the real flows and sessions was the same before and after the runs.
- Coverage (`trace`): `conductend` 99%, `conductfix` 98%, `conductci` 97%, `conductpr` 97%. Three uncovered guards got a test: a flow that stops during a refused publish, a flow that stops before a decision start, and a session that starts after the look at the live sessions.

### Task 9: Documentation

**Files:**
- Modify: `autopilot/skills/autopilot/references/driver.md`, `docs/designs/20261209-autopilot-ralphex-design-step.md`, `autopilot/README.md`
- Create (only when a real issue is found): files in `docs/backlog/` and their lines in `docs/backlog/README.md`

- [x] `driver.md`: check the four Code Layout rows and the `conductstory.py` row (done in Tasks 1 to 5; only fix a gap here); add the section "The End Stages" (a diagram with a **Note:**, the stage table, the CI results table, the fix cycle and its limit of two, the driver questions, the epic step); update the `flow conduct` row
- [x] epic: do not edit the story table: `design merge` renders the row of Story 12 as `done` in its own table commit (`epicmerge.epic_texts`), and a hand edit would duplicate it. Story 13 runs in parallel and edits the Q23 to Q26 rows next to the Q22 row and the decision log too, so each of the two edits is one small hunk: record the answer of Q22 in its own row (line 383, "Open questions, settled per story") with no change of the rows around it, and add one line at the end of the decision log (a fix attempt is one decision; the story keeps its slot while CI runs)
- [x] `autopilot/README.md`: check that its Code Layout table names the four new modules (each task added its own; `tests.test_autopilot_layout` checks it)
- [x] side findings: `conductrec.pending` returns None for a record in `FINAL` (`done`, `stopped`), so a `done` record restarts no conductor. Decide the case "the user queues a failed story again after the flow ended `done`" by a test in `tests/test_autopilot_conductor_record.py` (Task 1 adds it: `pending` with a `done` record is None, and `flows.QUIET_STATES` or `flowdone.flow_finished` skips the flow). A conductor record can be `done` with a `failed` story (the end rule ends the flow with a note), so the test uses that case: the flow is `done`, the user queues the failed story again, and `pending` and `owns` give None and False. Write a backlog item only when `python3 -m unittest tests.test_autopilot_conductor_record` shows a real fault there; then its title is "A conductor restarts for a queued story of a done flow" and its line goes to `docs/backlog/README.md`. The prose of `orchestrator.md`, `worker.md`, `hosts.md`, `report.md` and `SKILL.md` stays as it is (Story 14 changes it)
- [x] run `python3 -m unittest tests.test_autopilot_layout` and `python3 scripts/validate_plugins.py`

➕ Done in this task, different from the text above:
- The stage rows of `ran`, `ci` and `merge` and the epic step moved from "The Story Stages" to "The End Stages", so `driver.md` has each fact once. "The Story Stages" keeps one row that names the new section.
- The four Code Layout rows, the `conductstory.py` row and the README table had no gap.
- The side finding is no fault. The test now has two cases: an `active` flow and a flow that is `done` by hand. In both, `pending` is None and `owns` is False. In the `active` flow, `flow recover` gives the queued story to a chat worker (`new-worker`, stage `plan`), so the story is not lost. No backlog item.
- For Story 14: it removes the chat workers. Then nothing takes such a story, so that story must start the conductor again for it or tell the user what to do.

### Changes of the code review

➕ Different from the text of the tasks above:
- A `fixed` that the real state refutes (`checks`, `no-merge`) starts the next attempt with no question. Before, the first red fix asked `Stop the story, or try again?`, and its timer stopped the whole flow. Now the two attempts of Q22 run with no user present. A `gave-up` of the model still asks.
- `Try the decision again` reads the real state first. Checks that pass now start no model.
- A newer run, a requeue and `failed` stop the decision model of the old work and cancel its questions (`conductend.release`).
- A merge conflict is work left for `flowdone.flow_finished` while the conductor did not end. Before, an early draft pull request of the epic stopped the fix cycle with no message.
- A decision in the state `checking` looks up the checks once in `ciwait.POLL_S`, not in each pass.
- A story whose publish did not end goes back to `ran` before the merge. A requeue removes the old `conflicts`.
- Before the merge, the conductor compares the story branch on the remote with the published commit. Before, a fix that the user pushed from another clone made the checks pass, and the merge took the older commit with the failed checks. Now the story goes back to `ran`, and the conductor fast-forwards to the fix, publishes it and waits for its checks (new module `conductpush.py`: `pushed_elsewhere`, `fast_forward`).
- The stage `merge` makes the same check before each new merge (`conductpush.newer`). Before, a commit that the user pushed while a `merge` or `merge-conflict` question waited was left out of the epic.
- The user can merge the request of a story on the host. With `driver_steps = on`, `design merge` first takes the new commits of `epic/<slug>` from the remote, as a fast-forward only (`epicmerge.take_remote`). Before, the push of this story and of each later story was refused.
- A publish or a merge that fails with no network asks no question, and a later pass tries again (`conductpush.offline`). Before, a short outage asked `Stop the flow, or try again?`, and its timer stopped the whole flow.
- `conductor.py` has a new help text and docstring only. No line of Story 13 is near them.

## Post-Completion
- Push the branch and open the pull request into the epic branch. Merge only when every CI job passes, also macOS (Python 3.13).
