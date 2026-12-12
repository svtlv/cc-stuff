# Autopilot Story 13: Add change requests

## Overview
Story 13 of the epic `docs/designs/completed/20261209-autopilot-ralphex-design-step.md`. The user asks the orchestrator for a change with `AP change add`. The conductor applies it at the next safe point of its target. With `driver_steps` off nothing changes: `change add` refuses and names the manual path of "Mid-Run Requests" in `control.md`.

Targets and paths (the table of "Decisions of this design"):

| Target now | The driver does |
|---|---|
| A running run | `stop --after-task`, a `plan-change` decision revises the plan, a commit of the plan path only, `resume` from the first open task |
| A plan or design session | `revise` feedback at its next draft review; a question prompt only gets it in the job text |
| A story that did not start (queued, worktree stage, failed or blocked) | The block "Changes asked by the user" in the story text that `plan` gets |
| A merged story, a run that ended, or a stopping flow | Refused with a fixed reason class |

Settled open questions (recorded in the epic in the last task):
- **Q23 (a running run):** `control.stop_session(after_task=True, by='autopilot')`, wait for the state `stopped`, one `plan-change` decision for each change (a new or a revised task, never delete finished work), a check, one commit of the plan path only (`worktree.staged_paths`, `worktree.without_runner`), then `control.resume_session` (the same argv, folder, flow and story: "the same flags"). The same-inputs check, answered: the plan path, folder, executor and flags of the stopped session must equal the story record, and the conductor makes no fetch, pull, rebase or merge. The plan content and HEAD change on purpose. This costs no session resume, because a stop after a task leaves no interrupted step. A resume that refuses for uncommitted work refuses the change with the class `uncommitted`.
- **Q24 (a merged story):** refused with the class `story-merged`. A flow with no unmerged story refuses a flow-wide change with the same class. The user may ask for a new change.
- **Q25 (a story that did not start):** the block "Changes asked by the user" goes into the story brief that `plan` gets (one line, bounded). The epic file stays as accepted.
- **Q26 (a prompt of a plan or design session):** a draft prompt that no user question holds gets the change as `revise` feedback. A question prompt gets the change as context in the job text of its decision model, and the change stays open for the next draft review. A session at no prompt, or a draft that the user was asked about, waits. If the user accepts that draft, the change goes on to the run path.

Other decisions of this plan:
- **Ids:** a change has the id `c<N>` in its flow. The printed reference is `<flow>.c<N>` (as `<flow>.d<N>` of a decision), so `change show <ref>` needs no `--flow`.
- **Record:** `changes.jsonl` is append-only. A line holds `id`, `story` (the story, or null for the flow), `target`, `state`, `task`, `reason`, `t`; the first line also holds `text`. A change for the flow gets one result line for each unmerged story. The state of a change is folded from its lines.
- **Reason classes (fixed text):** `story-merged`, `flow-stopping`, `run-finished`, `unknown-story`, `no-decision`, `no-edit`, `plan-check`, `lost-work`, `uncommitted`, `resume-failed`. The full reason goes to the flow log (`common.log_decision`). `no-edit` means the decision ended with the plan bytes unchanged (a task already covers the change, and the model left no note): it is not `no-decision`, so the user sees the true reason.
- **Update lines:** fixed text with the id, the story and the reason class. The line of `applied` has the task number only. Nothing goes through `wake.deliver`.
- **Once only:** one batch for each story: one stop, one decision and one commit for each change, one resume. Each effect is found first (the session state, the decision, the commit, the newest session). The apply progress is kept in a new map `changes` of `conductor.json`.
- **Secret and bounds:** a change text is checked with `ini.names_secret` (and `decidejob.secret_in` where the import level allows) before any write; a secret text stores nothing. The text is bounded.

## Context
- Files involved (under `autopilot/skills/autopilot/scripts/autopilot_driver/`): `conductor.py` (542 lines at the start of this plan), `conductstory.py` (599), `cli.py` (597), `flowwatch.py` (551), `conductrec.py`, `conductprompt.py` (542), `plancmd.py`, `flowtext.py`, `mirror.py`, `decidejob.py`, `control.py`, `worktree.py`, `uncommitted.py`, `plancheck.py`. Story 12 changes `conductor.py`, `conductstory.py` and `cli.py` at the same time, so the numbers move
- New modules (each needs a row in the Code Layout table of `driver.md` at its import level AND its name in the Code Layout table of `autopilot/README.md`; `test_the_readme_names_each_module` and the layout test fail without both): `changes.py` (the record, the views, the update lines, the story block), `changecli.py` (the parsers and commands, like `decidecli.py`), `changeapply.py` (the router of the conductor and the plan-session path), `changerun.py` (the path of a running run). The task that creates a module edits both files in the same task
- Other files: `autopilot/skills/autopilot-design/references/decision-model.md` (a `plan-change` section), `autopilot/skills/autopilot/references/driver.md`, `autopilot/skills/autopilot/references/limits.md` (one note), `autopilot/README.md` (Code Layout names), the epic file
- Related patterns: `decidecli.add_parsers` and `answers.read_text_file` (the `--text-file` error), `conductrec.edit` (the record), `conductprompt.newest_decision` (find a decision first), `designmove.move` (a commit of own paths), `common.crash_point` (kill tests), `conductfail` (a decision path with retry rules)
- Rules from `AGENTS.md`: write state only through `common.atomic_write`, `write_json`, `append_jsonl`, `make_dirs`; add the record to `mirror.MIRRORED`; no secret in an output; `wake.deliver` carries fixed text and ids only; a restart path makes no commit, fetch, pull, rebase or merge of the base; a path that restarts a flow skips a `done` flow (`flows.QUIET_STATES`); the label `driver` belongs to the conductor
- Dependencies: Story 11 (merged), Story 10 (merged). Story 9 reads the stored change text later.

## Development Approach
- **Testing approach**: Regular (code first, then tests for each task).
- Complete each task fully before the next one.
- **Test isolation rule for every task:** a test uses its own new folder from `mktemp -d` (in Python, `tempfile.mkdtemp` or the existing fixtures) and never deletes or writes the autopilot state folder, a flow file or another worktree. Each test module imports `tests/autopilot_fence.py` first. A test that starts a real process sets `AUTOPILOT_LAUNCH_METHOD=popen` and keeps the `Popen` handle. A fake runner and a fake `claude` replace the runner and the model. No test calls `wake.deliver` for real.
- **Parallel work rule:** Story 12 runs at the same time in another worktree and changes `conductor.py`, `conductstory.py`, `sessions.py`, `cli.py` and `driver.md`. So all new code goes into the new modules. Each edit of those files is a few wiring lines (an import, one call). This plan does not touch `sessions.py`. In `driver.md` add only new rows and one new section; rewrite no existing text.
- **Module size rule:** `test_every_package_module_is_small` caps a module at 600 lines. In this worktree `conductor.py` has 542 lines, `flowwatch.py` 551, `cli.py` 597 and `conductstory.py` 599. Story 12 changes some of them at the same time. So in each task that edits a driver module, run `wc -l` for every module of its file list before the edit and write the numbers in the task note. Wire the router from `conductor.py`, not from `conductstory.py`. `cli.py` gets one import and one call only. If the cap still forces a move out of an existing module, move only the smallest self-contained helper and say why in the task note.
- **Python 3.13 rule:** CI runs Python 3.13. A test never compares a path from `resolve()` or `realpath` with a path from `tempfile` or `mktemp`. It builds both sides with the same function, or compares with `os.path.samefile`. It makes no symlink and no link loop.
- A new test file that starts real processes goes into `INTEGRATION` of `scripts/run_tests.py` with its reason.
- After each task run only the test files of the changed modules (`python3 -m unittest tests.test_<module>`). Run the unit run (`python3 scripts/run_tests.py`) once, in the last task. Do not run `--all` or `--integration` locally.
- Side findings: fix a small issue inside this scope now. Write any other real issue as one file in `docs/backlog/` and add its line to `docs/backlog/README.md` in the same task. Do not fix it here.
- **CRITICAL: every task MUST include new or updated tests.**
- **CRITICAL: all tests must pass before the next task.**

## Safety rules for every task (autopilot)
- Run each test or smoke test with your own folder: make it with `mktemp -d`, keep it in a variable with a new name and use it inside one shell call.
- Never delete or write the live autopilot state folder (`~/.local/state/autopilot`), a flow file, the state mirror or the worktree of another story.
- Never run `rm` on this worktree, the state root or the mirror. Set `AUTOPILOT_MIRROR_FENCE`, `AUTOPILOT_WATCHDOG=off`, `AUTOPILOT_NET_CHECK=on` and `AUTOPILOT_WAKE=off` in each smoke command, and unset the `ORCA_*` variables.

## Implementation Steps

### Task 1: The change record and the three commands

**Files:**
- Create: `autopilot_driver/changes.py`, `autopilot_driver/changecli.py`, `tests/test_autopilot_change_record.py`
- Modify: `autopilot_driver/cli.py` (an import and one `add_parsers` call), `autopilot_driver/mirror.py`, `autopilot/skills/autopilot/references/driver.md` (new Code Layout rows for `changes` and `changecli` at their import level, and the `change` commands row; no existing text), `autopilot/README.md` (name `changes` and `changecli` in the version 2 row of "### Code Layout")
- Run `wc -l` for `cli.py`, `mirror.py` and each other edited module before the edit; write the numbers in the task note

- [x] `changes.py`: `add(flow, story, text)` allocates the id `c<N>` under a lock, appends the first line (`state: recorded`) with `append_jsonl`, and returns the view; `lines(flow)`, `view(flow, id)` (folds the lines: `applied` when every target story is terminal and one applied, `refused` when all refused, `applying` when any applies, else `recorded`) and `pending(flow, sid=None)`; `ref_of` and `parse_ref` like the decision refs
- [x] checks before any write: the text is not empty and is bounded; a secret key name refuses it; a story id that is not in `flow.json` gives `unknown-story`; `driver_steps` off gives one JSON error line that names "Mid-Run Requests" in `control.md` as the manual path; a flow that is not COMPLEX or has no live conductor record gives one JSON error line
- [x] a merged story (`done` in `flow.json`) or a stopping, stopped or done flow gets a record whose first line is `refused` with its fixed class (`story-merged`, `flow-stopping`), exit code 0; a flow-wide change with no unmerged story gets `story-merged`
- [x] `changecli.py`: `change add --flow F [--step S] (--text T | --text-file FILE)`, `change list --flow F`, `change show REF`; one JSON line each; only `show` prints the change text; call `answers.read_text_file` first, so a missing file gives one JSON error line, exit code 1 and no write; the parsers use `description`, not `help`, as `decidecli` does
- [x] add `changes.jsonl` to the `flows` row of `mirror.MIRRORED`
- [x] write tests: add, list, show; ids grow; a story change and a flow change; a secret text writes nothing and prints no text; a missing file; `driver_steps` off; a merged story and a stopping flow give `refused`; an unknown story; the mirror copy and restore
- [x] add the two Code Layout rows to `driver.md` and the two names to `autopilot/README.md` (see Files); the layout test checks both against the imports
- [x] run `tests.test_autopilot_change_record`, the mirror test file and `tests.test_autopilot_layout` - must pass before Task 2

Note from Task 1:
- Lines before the edit: `cli.py` 597, `mirror.py` 328. After it: `cli.py` 598, `mirror.py` 329, `changes.py` 211, `changecli.py` 52.
- `tests/test_autopilot_changes.py` exists already: it has the tests of the config changes of Story 20. So the tests of this story are in `tests/test_autopilot_change_record.py`. Task 2 has the new name too. Do not write to the old file.
- `target` of a line is `story` or `flow` (what the user asked for); `story` is the story of the line. `changes.mark(flow, cid, state, story, task, reason)` appends each later line. `changes.views`, `view` and `pending(flow, sid)` fold the lines; `changes.brief` drops the text.
- A flow change is `applying` also while one story applied it and another story did not get it yet. A final line for the flow itself (the design session took the change) ends the change for each story.
- "No live conductor" is `conductrec.pending`: no record, a record that is `done` or `stopped`, and a conductor that the watchdog gave up. A lost conductor that the watchdog restarts counts as live.
- The check with `ini.names_secret` also refuses ordinary words such as `password` and `secret` in a change text. The error tells the user to write the text without them.

### Task 2: The update lines of `flow next`

**Files:**
- Modify: `autopilot_driver/changes.py`, `autopilot_driver/flowwatch.py`, `autopilot_driver/flowtext.py`
- Modify: `tests/test_autopilot_change_record.py` and `tests/test_autopilot_flowwatch.py` (the test file of `flow next`)
- Run `wc -l` for `flowwatch.py` (551 lines at the start) and `flowtext.py` before the edit; write the numbers in the task note

- [x] `changes.update_lines(entries)` gives one line for each new `recorded`, `applied` or `refused` line of `changes.jsonl`: fixed text, the reference, the story (or `flow`), the task number for `applied` and the fixed reason class for `refused`. No change text and no model text is in a line
- [x] `FlowWatch.check` reads the new lines after the cursor key `changes` (a count) into `found['changes']`; `report` adds them to `updates`; `commit` moves the cursor; add the key to `DONE_NEWS`
- [x] the full reason of a refusal is one flow log entry (`common.log_decision`, kind `change`), not a line
- [x] write tests: the three lines show once with fixed text; a second `flow next` shows none; a marker word of a change text never appears in the output; `wake.deliver` is never called (a raising mock)
- [x] run the tests of the changed modules - must pass before Task 3

Note from Task 2:
- Lines before the edit: `flowwatch.py` 551, `flowtext.py` 170, `changes.py` 211. After it: `flowwatch.py` 558, `flowtext.py` 170 (no edit: `flow_text` prints each entry of `updates` as it is), `changes.py` 264.
- `changes.update_lines(flow, entries)` takes the flow too: a line of the record has no flow, and the reference needs it. An `applying` line gives no update line. The story has no title, because a title is repository text.
- **Later tasks refuse with `changes.refuse(flow, cid, reason, why, story=None)`, not with `mark`.** It writes the full reason `why` to the flow log first (once for each change and story), then the `refused` line. Do not put the change text or a secret in `why`.
- `changes.refuse` does not look for a `refused` line that exists already. The router (Task 3) reads the state first.
- The final report shows a refusal under the choices without the user, because the log entry is `by autopilot`.
- The state mirror table of `driver.md` does not name `changes.jsonl` yet. Task 9 names it in the new section.

### Task 3: The conductor record map and the router

**Files:**
- Create: `autopilot_driver/changeapply.py`, `tests/test_autopilot_change_apply.py`
- Modify: `autopilot_driver/conductrec.py`, `autopilot_driver/conductor.py` (one call), `autopilot_driver/conductstory.py` (at most two wiring lines), `autopilot/skills/autopilot/references/driver.md` (a new Code Layout row for `changeapply` at its import level), `autopilot/README.md` (name `changeapply` in the version 2 row of "### Code Layout")
- Run `wc -l` for `conductor.py`, `conductstory.py` and `conductrec.py` before the edit; write the numbers in the task note

- [x] `conductrec.py`: add the map `changes` to `DEFAULTS` and `PROGRESS`, with a helper to update it under the record lock. For each story it keeps: the batch (the change ids), the stopped session, the change ids done, the phase and `refs` (the decision ref of each change, by change id). Every `plan-change` decision of a story has the same subject (`story`, `file`), so `conductprompt.newest_decision` alone would find the decision of change 1 again for change 2. So the map keeps one ref for each change, and the lookup for change N passes the ref of the change before it as `after`
- [x] `changeapply.route(conductor, rec, info)`: one pass called from the `stories` branch of `Conductor.step`, before `conductstory.conduct`, so the story-text path comes before the start of a plan. It reads `changes.pending` and expands a flow-wide change to each story that is not merged (once, kept in the record). The pure function `changeapply.target_of(flow_state, step_state, stage, session)` gives the route of one story. These facts decide, in this order:
  1. the flow state in `flows.QUIET_STATES`: `done` applies nothing; a flow in the state `stopping` gives `refused flow-stopping` once; a flow in the state `stopped` applies nothing
  2. the step state in `flow.json` (`flows.STEP_STATES`): `done` gives `refused story-merged`; `merging` gives `refused run-finished` (`merging` is a step state, not a conductor stage)
  3. the conductor stage (`conductrec.STORY_STAGES`): `ran` or `ended` gives `refused run-finished`; `worktree` or no stage with the step state `queued` gives the story-text path (Task 4)
  4. the stage `plan` and the newest plan session of the story: a plan session that is live at a draft or a question prompt gives the plan-session path (Task 5); a plan session that is `done` with no run started (the plan is final) gives the plan-ready path (Task 6, part 1: the same decision, check and commit, but no stop and no resume, because the conductor starts the run after the batch)
  5. the stage `run` and the newest run session of the story: a session that is running gives the run path (Task 6 and Task 7); a session at a prompt of the runner waits (the change stays `recorded` and the next pass looks again, because a prompt is no safe point); a session `stopped` by the user (a `run-stopped` driver question is open) waits for the user to resume, then goes to the run path; a failed run that `conductfail` owns waits, and the change reaches the run path of the new run after the retry. A story with the step state `failed` or `blocked` waits until the conductor queues it again, then goes to the story-text path
  A wait keeps the change `recorded`: no line is written and no update line shows twice
- [x] Task 3 builds the router with stubs, so the build and the tests stay green: `changeapply` defines `to_story_text`, `to_plan_session`, `to_plan_ready` and `to_run`, and each stub leaves the change pending and returns `False`. Task 4, 5, 6 and 7 replace one stub each. The tests of Task 3 check the routing decision (`target_of`) and the terminal lines of rules 1 to 3 only. They do not test the stubbed paths
- [x] each terminal line is appended once: the progress map and the log are both read first, so a kill between them writes no second line
- [x] a story that an apply owns (a batch in progress) must not get the `run-stopped` driver question of `conductstory.run`. Wire this with one `changeapply.owns(...)` test in `conductstory.visit` (a line or two). If the 600-line cap fails, move the smallest helper out of `conductstory.py` and note why
- [x] add the Code Layout row to `driver.md` and the name to `autopilot/README.md` (see Files)
- [x] write tests: `target_of` for each case above (flow `done`, stopping and stopped; step state `done`, `merging`, `queued`, `failed` and `blocked`; stage `worktree`, `plan`, `run`, `ran` and `ended`; a plan session that is `done` with the run not started; a run that the user stopped; a failed run under `conductfail`; a run at a prompt); the terminal lines of rules 1 to 3; a flow-wide change that skips a merged story and reaches the others; a quiet flow applies nothing; a pass after a simulated kill adds no second line; the owned story gets no `run-stopped` question
- [x] run the tests of the changed modules and `tests.test_autopilot_layout` - must pass before Task 4

Note from Task 3:
- Lines before the edit: `conductor.py` 542, `conductstory.py` 599, `conductrec.py` 217. After it: `conductor.py` 544, `conductstory.py` 598, `conductrec.py` 250, `changeapply.py` 214. No helper moved.
- The map is `conductrec.change(rec, sid)` and `conductrec.update_change(flow, sid, **fields)`: `wanted` (the change ids that the story has to get: this is the expansion), `batch`, `phase` (`CHANGE_PHASES`: `stopping`, `revising`, `committed`, `resuming`; null: no batch), `session`, `done` and `refs`.
- `conductor.py` has two calls, not one. `Conductor.step` leaves early for a quiet flow, so the call in the `stories` branch never sees a `stopping` flow. The second call is in that quiet branch.
- A flow that is `stopped` already at the next pass (no live session at `flow stop`), and the stop path of the conductor itself, write no line. Rule 1 says that a `stopped` flow applies nothing. The change stays `recorded` there.
- A `failed` or `blocked` story is tested before the stage, because its stage is `ended` too. Rule 3 alone would refuse it as `run-finished`.
- A story that is `queued` gets the story-text path at each stage: the old stage of a story that is queued again does not count. A story at the stage `plan` with no plan session gets it too.
- An open driver question of the story at the stage `plan` or `run` is a wait.
- `to_plan_ready` can come one pass before the plan check (stage `plan`, session `done`, no `plan_file` in the story record). **Task 6:** return `False` there. The next pass has the stage `run` and the path.
- `route` sends a story with a batch (`phase` is set) to `to_run` when `session` is set, else to `to_plan_ready`. `target_of` does not count for it. **Tasks 6 and 7:** set `session` before the stop, and set `phase` to null at the end of the batch. Keep `refs`.
- A batch ends with no result when its story leaves `planning` or `running`, or the flow is quiet (`holds`). Else a story that is queued again would be owned for ever.
- Each path gets `(conductor, info, sid, left)`; `left` has the views of the open changes of the story, oldest first.
- The `conductor.json` row of `driver.md` does not name `changes` yet. Task 9 names it in the new section.

### Task 4: A story that did not start gets the change in its story text

**Files:**
- Modify: `autopilot_driver/changes.py`, `autopilot_driver/changeapply.py`, `autopilot_driver/plancmd.py`
- Modify: `tests/test_autopilot_change_apply.py`, `tests/test_autopilot_flows.py` (its `start_plan` helper and the tests of `plan --step` check the description that the runner gets) and `tests/test_autopilot_steps.py` (`test_start_plan_prints_nothing_and_starts_the_plan_of_the_story`)
- Run `wc -l` for `plancmd.py` and `changeapply.py` before the edit; write the numbers in the task note
- This task replaces the stub `to_story_text` of Task 3

- [x] `changes.story_block(flow, sid)`: one line "Changes asked by the user: (c1) ... (c2) ..." for each change of the story or of the flow that this path applies or applied, each text on one line, the whole block cut at a fixed limit. It reads the record when the plan starts, so a restart gives the same brief
- [x] `plancmd.start_plan` adds the block to the story brief that `plan` gets (a few lines; the epic file is not changed). With no change the brief is byte for byte as before
- [x] the router marks the change `applied` for a story that did not start (queued, worktree stage, failed or blocked and queued again), with no task
- [x] write tests: the description that `plan` gets holds the block after a change for a queued story and after a flow-wide change; no change gives the old text; a long or multi-line text stays one bounded line; the epic file is unchanged
- [x] run the tests of the changed modules - must pass before Task 5

Note from Task 4:
- Lines before the edit: `plancmd.py` 67, `changeapply.py` 214, `changes.py` 264. After it: `plancmd.py` 70, `changeapply.py` 228, `changes.py` 298.
- `changes.story_block(flow, sid)` holds each change whose newest line for the story is `applied`, also one that another path applied. A story that is queued again (or `Plan again`) starts with a new plan, which knows nothing of the old one. A change that is `recorded` or `applying` is not in the block, because its own path applies it later. So Tasks 5 to 7 need nothing for a new plan: their `applied` line is enough.
- The block is only in the text of the runner (`prompt`), not in the `target` of the session. The target is an output (a list, a hook line), and the launcher and the watchdog compare it to find a second session of the same story.
- `BLOCK_CHARS` is 4500, so one change of the largest size (4000) stays whole. A longer block gives each change the same share, with ` ... (cut)` at each cut.
- `to_story_text` leaves the change open when the conductor is going to adopt a plan session that started before it (stage `worktree` or no record, and a plan session that `superseded` does not name). That session got the old text. **Task 5** applies the change at its next draft.
- A hand-written `--desc` of `plan --step` gets the block too, because the change is already `applied`.
- Small fix of Task 1: `check_text` refuses a NUL character. No command line can hold it, so the start of the runner would fail.
- The router tests use `taken()` (each path is a mock) where a change has to stay open.

### Task 5: A plan or design session gets the change as `revise` feedback

**Files:**
- Modify: `autopilot_driver/changeapply.py`, `autopilot_driver/conductprompt.py` (a few wiring lines), `autopilot_driver/conductor.py` (the design path, a few lines)
- Modify: `tests/test_autopilot_conductor_prompt.py`, `tests/test_autopilot_change_apply.py`
- Run `wc -l` for `conductprompt.py` (542 lines at the start), `conductor.py` and `changeapply.py` before the edit; write the numbers in the task note
- This task replaces the stub `to_plan_session` of Task 3

- [x] a draft prompt of a plan session (kind `PLAN`) or of the design session (kind `DESIGN`) that holds no user question and has a pending change for its story (or a flow-wide change) gets the answer `revise` with the feedback "Changes asked by the user" plus the change text, in place of `ask_draft`. Build the answer like the user answer does: `answers.answer_to('draft', options, words, action='revise', text=feedback)`, then `answers.to_runner(waiting, answer)`, which gives `<choice>\n<text>` (the draft prompt then asks "Enter revision feedback"). Post it with `answers.post_answer(sdir, waiting, send, summary, 'autopilot')`, with `send` from `to_runner` (`post_answer` takes the built `send` string, not the choice). The prompt key is remembered, so a restart posts it once. The change becomes `applied` (no task). The next draft goes to the user as before
- [x] a draft that the user was asked about is not changed: the change waits, and goes to the run path if the user accepts
- [x] a question prompt that starts a decision (`plan-prompt`, `design-prompt`, `review-choice`) gets the pending changes of its story in the event text as a bounded block; the change stays pending
- [x] a flow-wide change before the first design draft reaches the design session; one that comes after the design draft reaches every story at the step `stories` through the story text path
- [x] write tests: a draft gets `revise` with the text once; a draft with an open user question gets none; a question prompt job holds the block and the change stays open; a design session case; a kill after the post and before the record posts no second answer
- [x] run the tests of the changed modules - must pass before Task 6

Note from Task 5:
- Lines before the edit: `conductprompt.py` 542, `conductor.py` 544, `changeapply.py` 228, `changes.py` 298. After it: `conductprompt.py` 575, `conductor.py` 548, `changeapply.py` 313, `changes.py` 321.
- `changeapply.revise_draft` posts the answer. `to_plan_session` calls it for a plan session, and `to_design_session` (called in `Conductor.design`) for the design session. `conductprompt.handle` asks the user nothing while a draft has an open change (`did: change`), so a draft that opens in the middle of a pass waits for the next pass.
- **The change becomes `applied` when the log of the session has the receipt of the answer, not at the post** (`changeapply.settle`, at the start of each route of a story). A kill after the post gives no second answer. An answer that no runner got (a lost session, a race with another answer) loses no change: the next draft gets it. `left` of each path has no change that the plan session got already, so Tasks 6 and 7 need nothing for this.
- The summary and the reason of the answer hold the ids only, because they are outputs. Only the text for the runner holds the change text.
- The changes of one answer are never cut (`changes.fitting`). A change that does not fit goes to the next draft.
- A change for the flow that the design session got has one `applied` line for the flow. No story gets it again, because the epic has it. `Start the design again` opens it again (`reopen_design`), because the new design session knows nothing of it.
- `changes.block(views)` is the one bounded line for each text (feedback, job, story text). **Task 6** can use it, or a fenced block, for the job text of `plan-change`.

### Task 6: A running run, part 1: stop, revise, check, commit

**Files:**
- Create: `autopilot_driver/changerun.py`, `tests/test_autopilot_change_run.py`
- Modify: `autopilot_driver/changeapply.py`, `autopilot_driver/decidejob.py` (`plan-change` gets `skill=True`), `autopilot/skills/autopilot-design/references/decision-model.md`, `autopilot/skills/autopilot/references/driver.md` (a new Code Layout row for `changerun` at its import level), `autopilot/README.md` (name `changerun` in the version 2 row of "### Code Layout")
- Run `wc -l` for `changeapply.py`, `decidejob.py` and `conductrec.py` before the edit; write the numbers in the task note
- This task replaces the stubs `to_run` (the stop, revise, check and commit part) and `to_plan_ready` of Task 3

- [x] the batch starts when a story has a running run and a pending change: `control.stop_session(sdir, after_task=True, by='autopilot', reason=...)`; the progress record keeps the stopped session; the conductor waits for the state `stopped` with no model. A run that ends `done` first gives `refused run-finished`; a run that fails goes to `conductfail` as before. The plan-ready path (a plan session that is `done`, no run started) skips the stop: it goes to the revise step at once
- [x] for each change of the batch, in id order: snapshot the plan file bytes and its finished tasks, taken with `uncommitted.finished_tasks(text, older=False)` and with `older=True` (the runner version is not known, as `uncommitted.newly_finished` and `open_boxes` do; one set of rules alone gives a false `lost-work` for an old-runner plan); then `decide.start(flow, 'plan-change', text, {story, file})` inside `decide.in_folder(worktree)`. Find the decision first with `conductprompt.newest_decision`, using the ref kept for this change in `refs` of the progress map, and pass the ref of the change before it as `after`; keep the new ref in `refs` as soon as it exists. The text holds the change as a bounded fenced block. `asked` waits for the queue question; `gave-up` refuses with `no-decision`, except the case of the next point
- [x] a change that needs no plan edit (a task already covers it): `decidecheck.plan_changed` accepts `fixed` only when the plan bytes differ, so the job text and `decision-model.md` tell the model to add one note line under the covering task (no box change), and then the bytes differ. When the decision still ends with the reason `unchanged` in its record, the line is `refused no-edit`, not `no-decision`. The task number of that line is the covering task, read from the diff when there is one
- [x] the conductor checks the result itself: `plancheck.check_plan` passes, the file differs, and every finished task of the snapshot (both rule sets) is still there and still finished; else `refused lost-work` or `plan-check` and the plan is restored from the snapshot. The task number of the line is the first task that is new or changed by the diff of the plan, never text of the model
- [x] one commit for each change: `git add` the plan path, `staged_paths` must equal the plan path after `without_runner`, then `git commit --only -- <plan>` with a fixed message that names the change id; a commit that exists already (found by its message) is not made again; no fetch, pull, rebase or merge
- [x] add the section `plan-change` to `decision-model.md` (a new or a revised task, never delete finished work, never uncheck a checked box, mark a skipped task done with a note, add one note line under the covering task when a task already covers the change, keep the `### Task N:` format and a test step in each task, edit only the plan file); set `skill=True` in `decidejob.EVENTS`; update the job tests
- [x] add the Code Layout row to `driver.md` and the name to `autopilot/README.md` (see Files)
- [x] write tests (fake runner state, fake `claude`, a temporary git worktree): the stop message is sent; `gave-up`, `asked`, a lost finished task and a plan that fails the check each refuse or wait as said; a plan with a task that is finished under the older box rules only is not a false `lost-work`; two changes of one story get two decisions (change 2 never reuses the decision of change 1); a change that needs no edit ends as `refused no-edit`, and with the note line it is `applied`; the plan-ready path makes no stop and no resume; the commit holds only the plan path (a stray changed file stays out); a kill after the decision and before the commit commits once
- [x] run the tests of the changed modules - must pass before Task 7

Note from Task 6:
- Lines before the edit: `changeapply.py` 313, `decidejob.py` 359, `conductrec.py` 250, `mirror.py` 329, `changes.py` 321. After it: `changeapply.py` 305, `changerun.py` 566 (new), `decidejob.py` 360, `conductrec.py` 252, `mirror.py` 331, `changes.py` 322. **`changerun.py` is near the cap of 600 lines: Task 7 can need a small new module for the resume** (then with its own Code Layout line, table row and README name).
- The copy of the old plan is `flows/<flow>/changes/<change id>/<story id>.md`. It survives a lost state folder (`changes` in `mirror.NESTED`). `conductor.json` has one more field for each story: `answered` (change id: question and answer), so a follow-up decision that a kill stopped starts again with the answer.
- A decision that gave up because the plan failed its check is `plan-check`, not `no-decision`. A checked box of an open task that is gone is `lost-work` too. `refuse` always puts the copy back.
- Ticked work with no commit refuses the change (`uncommitted`) before any model starts: the commit of the plan would hide that work from the check of `resume`. A commit that Git refuses is `uncommitted` too.
- A stop that the user queued starts no batch. A run that the user stops at once, or that fails, ends the batch. The change stays open for the run that is resumed. A prompt of the runner during `stopping` gets its queue question from `changerun` (`conductprompt.ask_run`), because the batch owns the story.
- Somebody resumes the run in the middle of the revision, or starts it by hand: `start_over` ends the batch and puts no copy back, because it would remove the ticks of the run. Each committed change becomes `applied` with its task. A new batch takes the other ones.
- **Task 7:** a batch of a run stays at the phase `committed` until that task. There, also when each change was refused: resume the run once, write `applied` with the task of `view['stories'][sid]['task']` for each id in `done`, then call `changerun.release`. The `applying` line has the task already, from the commit. A change that comes in the phase `committed` waits for the next batch. A newer session in that phase means that the run resumed.
- **Task 9:** the crash points are `change.revised` and `change.committed`. The new section documents them, the folder `changes/` (also in the mirror) and `plan-change` as an event with a skill text. The older event lists and the mirror rows of `driver.md` do not name them, and this task changed no existing text there except the `changeapply.py` row of this story.

### Task 7: A running run, part 2: resume, inputs and failures

**Files:**
- Modify: `autopilot_driver/changerun.py`, `autopilot_driver/changeapply.py`
- Modify: `tests/test_autopilot_change_run.py`, `scripts/run_tests.py` (see the last test point)
- Run `wc -l` for `changerun.py` and `changeapply.py` before the edit; write the numbers in the task note
- This task replaces the resume part of the stub `to_run` of Task 3

- [x] same-inputs check before the resume: the plan path, folder, executor, command and flags of the stopped session equal the story record, else `refused resume-failed`; the story then gets the existing `run-stopped` driver question (the user resumes)
- [x] the resume: `control.resume_session(sdir, meta)` once for the batch (found first: a newer session of the chain, `guard.newest`, means it resumed). `control.resume_session` calls `os.chdir(meta['repo'])`, which would change the folder of the whole conductor process. So call it as `with decide.in_folder(os.getcwd()):` (the folder is restored after the call); a test checks that `os.getcwd()` is the same after the resume. The conductor follows the new run through `conductstory.follow`; the batch ends and each change becomes `applied` with its task. A resume that refuses for uncommitted work gives `refused uncommitted`, a failed one gives `resume-failed`; the stopped run keeps its `run-stopped` question
- [x] a restart of the conductor in each phase (stopping, revising, committed, resuming) continues at the same phase and never applies a change twice: one decision, one commit, one resume and one applied line for each change (use `common.crash_point` markers or fake kills between the steps)
- [x] the key off or a `done` flow starts none of this
- [x] write tests: the full path with a fake runner and a fake decision CLI (the run stops after the task, a task is added, the plan is committed, the run resumes at the first open task, no finished task is deleted); an input mismatch; a resume refusal; each kill phase; the folder of the conductor is the same after the resume
- [x] if any test of `tests/test_autopilot_change_run.py` starts a real process (a fake runner or a fake `claude` as a child process), add the file to `INTEGRATION` in `scripts/run_tests.py` with its reason (it starts real processes and waits for them), as `AGENTS.md` requires, and keep that test class out of the unit run. If every test uses in-process fakes only, say so in the task note and leave `INTEGRATION` as it is. The decision is made once, here, and Task 8 relies on it
- [x] run the tests of the changed modules - must pass before Task 8

Note from Task 7:
- Lines before the edit: `changerun.py` 566, `changeapply.py` 305. The resume did not fit below the cap, so it has its own module `changeresume.py`, with its Code Layout line, table row and README name. After the edit: `changerun.py` 568, `changeapply.py` 305, `changeresume.py` 170. `release` moved to `changeresume`; `changerun.release` still works.
- `changeresume.resume_run` handles the phases `committed` and `resuming`. A newer run of the story (`replaced_by`: a resume, or a new run by `AP run --step`) means that the run goes on already, also by hand. An open journal `ops/resume.json` of the stopped session is no such proof (a kill can come before the supervisor registers), so `resume_session` finishes it with the same session.
- **The same-inputs check:** the plan path and the folder are compared with the story record. The flags (the whole command after the runner path) are compared with the run that the story record names: the record holds no flags, and a run can have flags that the flow has not (the limit rule, the Codex fallback, a run by hand). The executor and its command are compared with the configs of now, because `AP resume` takes them from there.
- A refused change (`resume-failed`, `uncommitted`) keeps its commit in the plan. The run that the user resumes does the task. The full reason in the flow log says this. No revert commit is made.
- A busy lock (`LockTimeout`, `OrphanRunning`) and a flow that stops refuse nothing: the next pass looks again. A batch with only refused changes resumes its run too.
- `abandon` returns the changes that are still open. When the run resumed already (a kill before the lines, then a merge by hand or a flow stop), the changes of its plan become `applied`, not `refused`.
- **`INTEGRATION`, decided here:** every test of `tests/test_autopilot_change_run.py` uses in-process fakes (the launch of the runner and of the decision model is a fake function, and only `git` runs as a process). So `scripts/run_tests.py` is not changed, and the file stays in the unit run. **Task 8:** keep its scenario in this file in-process too, and put each real process into `tests/test_autopilot_conductor_kill.py`.
- **Task 9:** one more crash point: `change.resumed` (the run resumed, and no line says so yet). Check the Code Layout rows for `changeresume` too.

### Task 8: The end-to-end scenario and the kill test

**Files:**
- Modify: `tests/test_autopilot_change_run.py`, `tests/test_autopilot_conductor_kill.py` (INTEGRATION)

- [x] a scenario in one flow with `driver_steps = on`, a fake runner and a fake decision CLI: a running run, a plan session at its draft, a queued story, a merged story and a flow-wide change; each case ends as "Done when" says; the three update lines show with fixed text; `wake.deliver` is never called
- [x] a kill test with a real conductor process (`AUTOPILOT_LAUNCH_METHOD=popen`, own state folder and mirror fence, keep the `Popen` handle and wait for it): kill in the middle of an apply, let the watchdog pass restart it, and check that the change is applied once (one decision, one commit, one resumed run, one applied line)
- [x] run `tests.test_autopilot_change_run` and the kill file - must pass before Task 9

Note from Task 8:
- No driver module changed. The scenario and the kill test found no fault, so there is no new backlog item.
- `Scenario` in `tests/test_autopilot_change_run.py` is in-process (the decision of Task 7), so `INTEGRATION` stays as it is. One flow has four stories and five changes: `c1` (the running run), `c2` (the plan session at its draft), `c3` (the queued story), `c4` (the merged story) and `c5` (the flow). The changes come from the real `AP change add`, and the update lines from the real `flow next`. A new conductor object makes each pass. `c1` and `c5` share one batch, so the run stops and resumes once.
- `ChangeKill` in `tests/test_autopilot_conductor_kill.py` (in `INTEGRATION` already) kills one real conductor after the other at five points of one apply: two SIGKILLs (the run goes to its stop; the decision model works) and the crash points `change.revised`, `change.committed` and `change.resumed`. The decision model there is a real session: a supervisor with a fake `claude`. The resumed run is a session folder that the entry of the test writes.
- The watchdog starts a conductor at most 3 times in a row with no progress in `conductor.json` (`MAX_RESTARTS`). The restarts 2, 3 and 4 of the test find the same record, so the test uses this limit in full. One more kill in the phase `revising` would end the restarts.
- `wait_for` of that file reads the end of the conductor before the test value: a conductor that ends at a crash point can make the value and end between the two.
- Each of these two tests fails when the matching guards are broken (checked by hand with 12 changes of the driver in a copy). `newest_decision`, `made_before` and `guard.newest` each have a second guard behind them, so the kill test fails only when both are broken. The class tests of Tasks 6 and 7 test each guard alone.

### Task 9: Verify acceptance criteria and documentation

**Files:**
- Modify: `autopilot/skills/autopilot/references/driver.md` (one new section; the Code Layout rows exist from Tasks 1, 3 and 6), `autopilot/skills/autopilot/references/limits.md` ("The Session Resume": one new note, no rewrite), `docs/designs/completed/20261209-autopilot-ralphex-design-step.md`
- Create: a backlog file only for a real side finding, with its line in `docs/backlog/README.md`

- [x] `limits.md`: "The Session Resume" says that autopilot makes no commit and no plan edit before a restart, and that the plan content stays the same. The change path does both on purpose. Add one new sentence below the table of inputs (or one new row), with no rewrite of the existing text: a change request makes one commit of the plan path and edits the plan before the resume of a stopped run; a stop after a task leaves no interrupted step, so no session resume is lost; no fetch, pull, rebase or merge of the base happens. Add a test line in the layout or docs test if one checks this file, else none
- [x] check that `driver.md` has the Code Layout rows of `changes`, `changecli`, `changeapply` and `changerun` and that `autopilot/README.md` names all four (the layout tests check both), then check the `change` commands row, and add one new section "Change Requests" with a diagram and its **Note:** (the record, the paths, the batch of a running run, the reason classes, the update lines) and the `plan-change` row. Rewrite no existing text. Do not change `orchestrator.md`, `worker.md`, `hosts.md`, `report.md`, `control.md`, `plan-revision.md` or `SKILL.md` (Story 14)
- [x] epic: record the answers of Q23 to Q26 in "Open questions, settled per story" and add one line to the decision log; check the epic with `design check`
- [x] run `python3 scripts/run_tests.py` (the unit run, once) and `python3 scripts/validate_plugins.py`
- [x] check each point of "Done when" of Story 13 against a test by name; fix any gap
- [x] check that no test touches the real state folder, `~/.claude.json` or the real mirror (each changed test file imports `autopilot_fence` first) and that no new test compares a `resolve()` path with a `tempfile` path
- [x] check that the new modules have 80% coverage or more (use `coverage` if installed, else the standard `trace` module or a review by hand)

Note from Task 9:
- `driver.md`: the section "Change Requests" is after "The Decision Model", not after "The Story Stages", because Story 12 adds its section "The End Stages" there. The `plan-change` row was in the event table already. The new section names what the older tables do not: `changes.jsonl` and `changes/` in the state mirror, the map `changes` of `conductor.json`, the three crash points and the skill text of `plan-change`.
- `ChangeRequestDocs` in `tests/test_autopilot_layout.py` compares the new section with the code (reason classes, phases, fields, update lines, crash points) and checks the new text in `limits.md`.
- One driver edit: a long line in the docstring of `flowwatch.py` is wrapped (559 lines now).
- The unit run passed: 3074 tests in 62 files, 1 skipped (Windows only). `validate_plugins.py` passed. `design check` gives `ready` for the epic.
- Line coverage with a tracer on the standard `sys.settrace`: `changes`, `changecli`, `changeapply` and `changeresume` 100%, `changerun` 98%.
- "Done when" of Story 13 and its tests:

| Point | Test |
|---|---|
| A running run: stop, new task, commit, resume at the first open task | `change_run`: `Resume.test_the_whole_path_from_the_change_to_the_resumed_run`, `Revision.test_a_new_task_is_checked_and_committed_with_only_the_plan`; a lost finished task: `Revision.test_a_finished_task_that_is_gone_or_open_again_is_lost_work` |
| A plan session gets `revise` feedback | `change_apply`: `PlanSession.test_the_draft_gets_the_changes_once_and_the_next_one_goes_to_the_user` |
| A queued story: the text that `plan` gets | `change_apply`: `StoryText.test_a_change_of_a_queued_story` |
| A merged story is refused with its reason | `change_record`: `RefusedRecord.test_a_merged_story`; `change_apply`: `Refusals.test_a_story_that_merged_after_the_add` |
| A change of the flow reaches each unmerged story | `change_apply`: `FlowChange.test_it_skips_a_merged_story_and_reaches_the_others`; `change_run`: `Scenario.test_each_target_gets_its_change_with_no_worker_and_no_chat` |
| A kill in an apply applies the change once | `conductor_kill`: `ChangeKill.test_a_change_is_applied_once_with_a_kill_at_each_step`; `change_run`: `Kills`, `ResumeKills` |
| The three update lines | `flowwatch`: `test_each_of_the_three_lines_shows_once`; `change_record`: `UpdateLines` |
| A secret text and a missing file are refused | `change_record`: `RefusedText.test_a_text_with_a_secret_or_the_name_of_a_secret_key`, `Add.test_a_file_that_cannot_be_read_writes_nothing` |

- Isolation: each changed test file imports `autopilot_fence` before the driver. The new tests compare paths with `os.path.samefile` only, and make no symlink.
- No new backlog item. Task 9 did not run the kill file again (Task 8 ran it); CI runs it on the pull request.
- Merge with Story 12: its text in `driver.md` says that each event but `plan-change` has the skill text. After the merge, each event has it.

Note from the code review:
- The checks of the revised plan are in the new module `changecheck.py`, because `changerun.py` was at 592 lines. The names `problem_of` and `changed_task` in the notes above are there now.
- A batch that ends early puts the old plan back only after its decision model stopped. A quiet flow waits up to 90 s for that (`conductor.END_WAIT_S`).
- Each skipped task needs its own new `Skipped:` note. A full reason that can hold a secret is not kept in the flow log.

## Post-Completion
- Story 9 reads the stored change text (`changes.pending`) for the routed brief of later starts.
- Story 14 turns `driver_steps` on and rewrites `control.md` and `plan-revision.md`.
