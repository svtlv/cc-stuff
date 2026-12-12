# Story 4: Let the driver run the design step

## Overview
Add the conductor: a detached driver process (`AP flow conduct --flow <flow>`) that runs the design stage of a COMPLEX flow with no worker and no chat. It is behind the key `driver_steps` (off by default). The conductor runs `design create`, reads the session with the Story 3 logic, and handles each prompt: a question prompt goes to a decision model (Story 10, event `design-prompt`), a draft goes to the queue, a review pick or findings question takes the Story 3 default, and `Start the first story now?` gets `Stop here`. On the result line it runs `design check`, fixes a not-ready epic with a decision model (event `design-format`), writes the explanation file, asks the design-review question and runs `design start` on a yes. A kill and a restart continue at the same step and ask no answered question again. The key off changes nothing.

Open questions of this story, settled here:

| # | Question | Answer |
|---|---|---|
| 7 | How does the conductor find the epic when the result line is missing? | The conductor never guesses a file. A design session that ends `done` with no `epic_file`, or with a file that does not exist, gets one critical question of the driver. Its text is fixed and holds ids only. Options: `Stop the flow` (recommended) and `Start the design again`. |
| 18 | Who writes the explanation of the epic? | The driver, with a compact built-in report and no model start (`epicexplain.py`). The user can ask the chat for `explain-summarize` after. |
| 19 | How does the driver path stay off? | The top-level key `driver_steps = on` in the autopilot config (`~/.config/autopilot/config`, `AUTOPILOT_CONFIG`, or `<repo>/.autopilot/config`). Missing or any other value is off. Story 14 turns it on by default. |

## Context
- Epic: `docs/designs/completed/20261209-autopilot-ralphex-design-step.md`, "Story 4", "The design step", "Decisions of this design", open questions 7, 18, 19 and 20.
- Driver package: `autopilot/skills/autopilot/scripts/autopilot_driver/`.
- Reuse (do not rewrite): `decide.py` (`start`, `advance`, `view`, events in `decidejob.EVENTS`), `decidecheck.py`, `designsession.py` (`cmd_design_create`), `designstart.py` (`start_epic`), `design.py` (`check_design`, `parse_steps`, `waves`), `questions.py` (`add`, `answer`, `design_review`, `flow_questions`), `flows.py` (`claim`, `release`, `worker_lease`, `flow_sessions`, `QUIET_STATES`, `accept_design`), `supervisor/prompts.py` (`fallback_answer`, Story 3 defaults), `answers.py` (`post_answer`), `jobs.py` (detached start), `watchdog.py` (restart pass), `mirror.py` (`MIRRORED`), `flowwatch.py` (the `⏩` line).
- Skill text: `autopilot/skills/autopilot-design/SKILL.md` keeps only a short Modes row and a pointer. The decision-model mode goes into the new `autopilot/skills/autopilot-design/references/decision-model.md` (SKILL.md already has about 2,500 words, above the 1,500–2,000 limit of `AGENTS.md`). The worker mode and the template text stay until Story 14.
- Job text: `decidejob.py` (`build_job`, `EVENTS`) builds the text of a decision job. It names no skill today, so Task 6 adds the pointer to the new reference there.
- Docs: `autopilot/skills/autopilot/references/driver.md` (Code Layout diagram and table, command list, kill safety), `docs/designs/` epic table stays as the flow keeps it.
- Tests: `tests/autopilot_fence.py`, `tests/autopilot_ready.py`, `tests/test_autopilot_decide.py` (fake decision CLI pattern), `tests/test_autopilot_design_session.py` (fake runner pattern), `tests/test_autopilot_layout.py`, `scripts/run_tests.py` (`INTEGRATION`).
- AGENTS.md rules that apply: state files only through `common.atomic_write`, `write_json`, `append_jsonl`, `make_dirs`; new flow records in `mirror.MIRRORED`; `common.on_removed` and `common.on_missing`; a restart path skips a `done` flow (`flows.QUIET_STATES`, `flowdone.flow_finished`); a restart path makes no commit and no fetch; the owner chat gets only fixed text through `wake.deliver`; filter new file moves with `worktree.without_runner`; tests patch names in the module that looks them up.
- Dependencies: Stories 3 and 10 are merged. No new external dependency.

## Development Approach
- **Testing approach**: Regular (code first, then tests in the same task).
- Complete each task fully before the next one.
- **Test rule for every task**: a test uses its own new folder from `mktemp -d` (in Python, `tempfile.mkdtemp`). It never deletes or writes the autopilot state folder, a flow file or another worktree. It imports `tests/autopilot_fence.py`, sets its own `AUTOPILOT_STATE_DIR`, `HOME`, `AUTOPILOT_CONFIG` and `AUTOPILOT_LAUNCH_METHOD=popen`, uses a fake runner and a fake `claude` on `PATH` as the decision CLI, and never runs `setup-check --routing` or `notifications --test`.
- After each task run only the test files of the changed modules (`python3 -m unittest tests.test_<module>`). Do not run kill or integration files locally; CI runs them. Run the unit run (`python3 scripts/run_tests.py`) once, in the last verify task. Do not run `--all` or `--integration` locally.
- A new test file that starts real processes goes into `INTEGRATION` in `scripts/run_tests.py` with its reason. `tests/test_autopilot_conductor.py` runs a fake runner, a fake decision CLI and a second real conductor, so it goes into `INTEGRATION` too (Task 4). Its local run is then a CI-only run: run only its unit-level classes with `python3 -m unittest tests.test_autopilot_conductor.<Class>` when a class does not start a process.
- **New module rule**: the task that creates a module of `autopilot_driver/` also adds its rows to the Code Layout diagram and table of `driver.md` and to the Code Layout table of `autopilot/README.md`. The layout test and `test_the_readme_names_each_module` fail until both name the module. Do not wait for Task 6.
- Keep helpers Python 3.9 compatible and standard library only.
- Side findings: fix a small issue inside the scope now. Record any other real issue with `AP backlog add` as a file in `docs/backlog/` (one file per item) and do not fix it here.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**

## Safety rules for every task (autopilot)

- Run each test or smoke test with your own folder: make it with `mktemp -d`, keep it in a variable with a new name (for example `TMP_STATE`) and use it inside one shell call.
- Never delete or write the live autopilot state folder (`~/.local/state/autopilot`), a flow file, the state mirror or the worktree of another story.
- Never run `rm` on this worktree, the state root or the mirror, or on `AUTOPILOT_STATE_DIR` or another variable that the runner set.

## Implementation Steps

### Task 1: The key `driver_steps` and the conductor record

**Files:**
- Modify: `autopilot_driver/timing.py`, `autopilot_driver/mirror.py`, `autopilot_driver/configvalid.py` (only if it flags the new key)
- Modify: `autopilot/skills/autopilot/references/driver.md`, `autopilot/README.md` (the rows of `conductrec`)
- Create: `autopilot_driver/conductrec.py`
- Create: `tests/test_autopilot_conductor_record.py`

- [x] add `driver_steps()` to `timing.py`: true only when the merged top-level key `driver_steps` of the autopilot config (global, then repository) is `on`; settle open question 19 in its docstring
- [x] check that `config-changes`, `config-check` and `doctor` do not flag the new key as unknown; if they do, accept it (no template line: it is an internal switch until Story 14)
- [x] create `conductrec.py` (imports only `common`, `flows`): the record `<flow_dir>/conductor.json` (`pid`, `token`, `state` `running|waiting|done|stopped`, `stage`, `step`, `design_session`, `handled` map of prompt key to decision ref or qid, `check`, `explain`, `review_qid`, `updated`), `read`, `update` (under a file lock, written with `write_json`), `alive` (pid plus start token), `restart_due(flow, finished)` (an active complex flow, a record that is not `done` or `stopped`, a dead pid, the flow not in `QUIET_STATES`, and `finished` false). The caller passes `finished` from `flowdone.flow_finished(flow)`, so `conductrec` does not import `flowdone` and keeps the import level of `common` and `flows`. The record also keeps `superseded`, a list of design session ids that the conductor replaced (Task 4, "Start the design again")
- [x] add `conductor.json` to the files of `mirror.MIRRORED['flows']`; call `common.on_missing(folder)` before treating a missing `flow.json` as unknown
- [x] add the `conductrec` rows (imports `common`, `flows`) to the Code Layout diagram and table of `driver.md` and to the Code Layout table of `autopilot/README.md`
- [x] write tests: key on, off, missing, a repository value over a global one; record round trip; `alive` for a dead pid; `restart_due` for each state, with `finished` true and false, a `done` flow and a stopped flow; the mirror lists the file
- [x] run `python3 -m unittest tests.test_autopilot_conductor_record tests.test_autopilot_mirror tests.test_autopilot_layout tests.test_helper_script_layout` - must pass before task 2

### Task 2: The built-in explanation and the epic helpers

**Files:**
- Create: `autopilot_driver/epicexplain.py`
- Modify: `autopilot/skills/autopilot/references/driver.md`, `autopilot/README.md` (the rows of `epicexplain`)
- Create: `tests/test_autopilot_epic_explain.py`

- [x] create `epicexplain.py` (imports `design`, `common`, `flows`): `write_explain(flow, epic_path)` writes `<flow_dir>/epic-explain.md` with `common.atomic_write` in the compact built-in layout of "Finding explain-summarize" in `hosts.md`: the goal in two sentences (from the epic `Goal` section), the story table (story, title, depends on, done when), the waves of `design check`, an ASCII graph with its **Note:**, the open questions per story and the decisions made without the user. The file is never empty. Settle open question 18 in the docstring (no model)
- [x] write the text in ASD-STE100 style, sentences of 25 words or fewer
- [x] add `design_question(flow, epic_rel, details)` that gives the arguments of the design-review question (`--approve-design`, `--details-file`, `--decision design`, recommend yes)
- [x] add the `epicexplain` rows (imports `design`, `common`, `flows`) to the Code Layout diagram and table of `driver.md` and to the Code Layout table of `autopilot/README.md`
- [x] write tests with a fixture epic of three stories (one dependency): the file exists, holds every story row, the waves, the graph and its **Note:**; an epic with a missing section still gives a non-empty file; a write kill leaves no partial file
- [x] run `python3 -m unittest tests.test_autopilot_epic_explain tests.test_autopilot_layout tests.test_helper_script_layout` - must pass before task 3

### Task 3: Prompt handling of the design session

**Files:**
- Create: `autopilot_driver/conductprompt.py`
- Modify: `autopilot_driver/flowwatch.py`, `autopilot_driver/flowtext.py` (the `⏩` line of a trivial answer)
- Modify: `autopilot/skills/autopilot/references/driver.md`, `autopilot/README.md` (the rows of `conductprompt`)
- Create: `tests/test_autopilot_conductor_prompt.py`

- [x] create `conductprompt.py` (imports `decide`, `questions`, `answers`, `conductrec`, `flows`): `handle(flow, sid, waiting, rec)` takes the open prompt of the session state and returns what it did. A prompt in `handled` is never asked again
- [x] the `handled` key: `answers.prompt_key` returns a dict, so it cannot be a JSON map key, and two prompts with the same kind, text and options would share one key. Key `handled` by `<prompt id>:<sha1 of the JSON of prompt_key>` (the prompt id is the seq of the prompt event, so it is unique in the session). Add a helper `handled_key(waiting)` and test a repeated identical prompt that has a new id
- [x] question prompt: `decide.start(flow, 'design-prompt', text, {session, prompt})`, keep the ref in `handled`, then `decide.advance(ref)` on each pass. A restart advances the same ref and never starts a second decision
- [x] hold the prompt while a decision runs: a prompt with no queue question is answered by the supervisor with the fallback after the safety deadline (`SAFETY_FACTOR` × the `runtime` time, 1800 s for `question`), and a `design-prompt` decision can run 1200 s per start with one retry. So, when the conductor starts or restarts a decision for a prompt, it extends the deadline of that prompt with the same inbox message as `AP extend --never` (extract the posting part of `answers.cmd_extend` into a function that `conductprompt` calls; the command keeps its output). The decision itself closes the prompt (answer) or adds the queue question, whose head timer then decides. Test: a prompt whose decision runs longer than the safety time keeps no deadline and gets no fallback answer
- [x] `gave-up` outcome: `decide` adds a driver question with the options `decide.OPTIONS` (`Stop the story`, `Try the decision again`). The conductor waits for its answer through the question record of the ref and then acts: `Stop the story` runs the conductor stop path of Task 4 (record `stopped`, `flow stop --reason "design decision stopped"`); `Try the decision again` starts one new decision with `decide.start` for the same prompt and replaces the ref in `handled`, and the old ref stays as history. A restart in the wait or after the answer reads `handled`, so it never starts a third decision: the new ref is written to the record before the old one is released. Test each answer and a kill between them
- [x] `answered` outcome (the prompt is closed, checked by `decidecheck`): the conductor writes the decision log entry (`kind decision`, `by agent`, text `<question> → <answer summary>`, reason `trivial: <why>`, key `trivial: true`) through `common.log_decision`. `asked` outcome: the model already added the critical question with a recommendation (checked by `decidecheck.question_open`); the conductor adds nothing. `gave-up`: see the `gave-up` step above
- [x] show the `⏩ <text> (<reason>)` line in `flow next` for each such entry (extend `flowwatch.not_asked` and the `flowtext` line, keep the cursor count; the existing `decide = 0` lines stay as they are)
- [x] design draft: `questions.add(..., kind='draft', decision='design', session=sid, prompt=id, recommend=1)` with no model; the question takes the `design` time (60 min) and the problems file as details (Story 3). A draft that has a question already is not added again
- [x] review pick and findings question: answer at once with the Story 3 default (`supervisor.prompts.fallback_answer`, posted with `answers.post_answer`, logged). `Start the first story now?` is answered `Stop here` by the supervisor (Story 3): the conductor only waits for the end of the session
- [x] no model, no question and no answer for a flow in `QUIET_STATES`
- [x] add the `conductprompt` rows to the Code Layout diagram and table of `driver.md` and to the Code Layout table of `autopilot/README.md`
- [x] write tests with a fake runner and a fake `claude` decision CLI: a trivial prompt gives the answer, the `⏩` line and the log entry; a critical prompt gives a queue question with a recommendation; a gave-up model gives the driver question and each of its two answers; the draft question uses the `design` time and has the problems file; the review pick and findings answers are the defaults; a second `handle` call for the same prompt starts no second decision
- [x] run `python3 -m unittest tests.test_autopilot_conductor_prompt tests.test_autopilot_flowwatch tests.test_autopilot_decision tests.test_autopilot_layout tests.test_helper_script_layout` - must pass before task 4

### Task 4: The conductor, from the task to the design-review question

**Files:**
- Create: `autopilot_driver/conductlaunch.py`, `autopilot_driver/conductor.py`
- Modify: `autopilot_driver/designsession.py` (extract `start_create(flow, desc, cli_args, ...)` from `cmd_design_create`), `autopilot_driver/cli.py`, `autopilot_driver/flowcmd.py`
- Modify: `autopilot/skills/autopilot/references/driver.md`, `autopilot/README.md` (the rows of `conductlaunch` and `conductor`)
- Modify: `scripts/run_tests.py` (`INTEGRATION`)
- Create: `tests/test_autopilot_conductor.py`

- [x] add `AP flow conduct --flow <flow>` (a parser in `conductor.add_parsers`, called by `cli.build_parser`). The process takes the lock `conductor.lock`, writes the record and holds the lease of the label `driver` (`flows.worker_lease`). A second conductor of the same flow exits at once with one JSON line. A flow in `QUIET_STATES`, a simple flow or a flow with the key off exits with no work
- [x] avoid an import cycle: the conductor calls `flowcmd.stop_flow`, so `flowcmd` must not import `conductor`, and the layout cycle test counts function-level imports too. Create the small module `conductlaunch.py` (imports `jobs` and `common` only) with `start(flow, by)`: the detached start of `AP flow conduct --flow <flow> --by <by>` with the `jobs.launch_job` rules (`AUTOPILOT_LAUNCH_METHOD=popen` in tests). `flowcmd` and `watchdog` import `conductlaunch`; `conductor` imports `flowcmd`. Add the rows of `conductlaunch` and `conductor` at their import levels to the Code Layout diagram and table of `driver.md` and to the README table
- [x] start it from `flowcmd.set_kind` when the kind becomes `complex` and `timing.driver_steps()` is on, and from `flow start --kind complex`, through `conductlaunch.start`. The key off: no start, no change
- [x] design stage, each step reads the record first (idempotent): claim `driver` with stage `design` (`flows.claim`); find a design session of the flow before it starts one (`flows.flow_sessions`, mode `design`), else `designsession.start_create` from the repository folder, skipping the ids in `superseded` of the record. `cmd_design_create` calls `start_session` with `report=True`, which prints JSON, and `refuse_launch` and `require_setup` call `die()` (SystemExit). So `start_create` takes the parameters `report=False`, `max_restarts` and `no_context` (the conductor passes the values `cmd_design_create` takes from its arguments), returns the session id and never prints. The conductor catches `SystemExit` around it, writes the message to the log and adds one driver question (fixed text, ids only) with the options `Stop the flow` and `Try again` instead of a crash loop; `cmd_design_create` keeps its output through a thin wrapper. Write `worker.json` of the session as a live watch lease so `flow next` shows no `NO WORKER` line; loop: read the session state, call `conductprompt.handle` for an open prompt, wait with a short sleep (use `time.sleep` through the module, tests use `own_sleep`)
- [x] session `done` with the result line: take `epic_file` from the session state, run `design.check_design`. A not-ready verdict starts a decision model (event `design-format`, subject `file`), advanced until settled; `fixed` is checked by `decidecheck.design_ready`; `gave-up` is handled as in Task 3 (the conductor waits for the answer to the driver question: `Stop the story` runs the stop path below, `Try the decision again` starts one new `design-format` decision and replaces its ref in the record)
- [x] no result line, or the file is gone (question 7): add the one critical driver question described above (fixed text, ids only, sender `driver`, decision key `recovery`, options `Stop the flow` and `Start the design again`, recommend 1). `Stop the flow` runs the stop path below; `Start the design again` adds the old design session id to `superseded` in `conductor.json`, clears `design_session`, `handled`, `check` and `explain`, and then starts `design create` once. The old session stays in `flow_sessions` with mode `design`, so the find rule skips every id in `superseded`; a restart after this step finds no session, reads the cleared record and starts one new session only when `design_session` is empty and no other design session of the flow is outside `superseded`. Never search `docs/designs/`
- [x] the stop path (a rejected epic, a rejected draft, `Stop the flow`, `Stop the story`): `flowcmd.stop_flow` runs `settle_stop`, which waits for the active `driver` claim, so the conductor must not hold it. Order: write the record `stopped`, release the `driver` claim and the lease (`flows.release`), and only then call `flowcmd.stop_flow` with the reason. A kill between the record write and `flow stop` leaves a `stopped` record, so the watchdog does not restart the conductor; `flow recover` or a second `flow stop` finishes the stop. Test the order with a fake `stop_flow` that fails when the claim is still active
- [x] ready epic: `epicexplain.write_explain`, claim stage `design-review`, add the design-review question once (`questions.add` with `approve_design` and the details file), keep `review_qid` in the record, wait on it
- [x] answer yes: run `designstart.start_epic` (journaled, so a kill inside it follows its own recovery), release the claim, record `done`; the stories are `ready`. Answer no, a rejected draft (the draft question answered `reject`, session `stopped` or `failed` for it), or a cancelled question: the stop path above with the reason `epic rejected`
- [x] add `tests/test_autopilot_conductor.py` to `INTEGRATION` in `scripts/run_tests.py` with its reason (a fake runner, a fake decision CLI and a second real conductor process). Put the tests that start no process (record steps with fakes, the stop order, the `SystemExit` catch) in their own classes so they also run alone
- [x] write tests with a fake runner and a fake decision CLI: the full path from a task to the ready stories with no worker and no chat; the design-review question has `epic-explain.md` as details; a yes runs `design start` once; a no stops the flow; the result line missing gives the driver question and no guessed file; `Start the design again` skips the superseded session; a `SystemExit` of `start_create` gives the driver question, not a crash; a not-ready epic runs `design-format` and then continues; the key off starts no conductor and `flow status` is as before; a second conductor exits; a done or stopped flow starts nothing; `flowcmd` and `watchdog` import `conductlaunch` and no cycle exists
- [x] run `python3 -m unittest tests.test_autopilot_design_session tests.test_autopilot_cli tests.test_autopilot_layout tests.test_helper_script_layout` and the non-process classes of `tests.test_autopilot_conductor` - must pass before task 5. `tests.test_autopilot_flowcmd` and the process classes of the conductor file are in `INTEGRATION`: CI runs them, do not run them locally

### Task 5: Restart of the conductor and the `flow status` records

**Files:**
- Modify: `autopilot_driver/watchdog.py` (imports `conductlaunch`, `conductrec`), `autopilot_driver/conductor.py`, `autopilot_driver/flows.py` and `autopilot_driver/waiting.py` (only if `flow status` needs the label)
- Create: `tests/test_autopilot_conductor_kill.py`
- Modify: `scripts/run_tests.py` (`INTEGRATION`)

- [x] add a conductor pass to the watchdog `check` (in the new module `conductwatch.py`, because `watchdog.py` is at the 600-line limit of the layout test; `watchdog` imports it): for each flow with `conductrec.restart_due(flow, flowdone.flow_finished(flow))` call `conductlaunch.start(flow, 'watchdog')` and log the action once (the same rules as a session restart: no commit, no fetch, no pull, no base change). Do not use `watchdog.child()`: it runs `common.run_quiet` with `CHILD_TIMEOUT_S`, which suits `AP resume` (it returns after a detached start), but `AP flow conduct` runs for hours, so a plain child would be cut at the timeout and would block the check pass. `conductlaunch.start` uses the same detached `jobs.launch_job` rules as the first start of Task 4 and returns at once. Add the pass to `has_work` so the watchdog stays alive for such a flow
- [x] make `flow status` and `flow next` show the claim of the label `driver` and its stage like any claim (no `QUIET WORKER` line while the lease is live; a dead conductor shows one `flow recover` line through the existing lapsed-worker path)
- [x] a restarted conductor continues at the recorded step: the same design session (also after the session itself was resumed), the same `handled` prompts, the same decision refs, the same `review_qid`, and `design start` only when its journal has not finished
- [x] write unit tests for the watchdog pass with a fake `conductlaunch.start` (restart, a done flow, a stopping flow, a live conductor, a launch that returns at once and is not a timed child) and for the `flow status` claim
- [x] write the kill test in `tests/test_autopilot_conductor_kill.py` (real conductor with `AUTOPILOT_LAUNCH_METHOD=popen`, fake runner, fake decision CLI): kill the conductor in the middle of the session (after a handled prompt, and after the review question); restart it; the same step continues; no answered question is asked again; no second decision, session, review question or `design start` exists. Add the file to `INTEGRATION` with its reason. CI runs it; do not run it locally (not run locally: its first run is in CI)
- [x] run `python3 -m unittest tests.test_autopilot_watchdog` and the non-process classes of `tests.test_autopilot_conductor` - must pass before task 6

### Task 6: The decision-model mode of `autopilot-design` and the layout docs

**Files:**
- Create: `autopilot/skills/autopilot-design/references/decision-model.md`
- Modify: `autopilot/skills/autopilot-design/SKILL.md` (a Modes row and a pointer only), `autopilot/skills/autopilot-design/references/design-format.md` (only if a cross reference is needed)
- Modify: `autopilot_driver/decidejob.py` (the pointer to the reference in `build_job`)
- Modify: `autopilot/skills/autopilot/references/driver.md` (command and kill-safety text; the module rows are done in Tasks 1 to 4)
- Modify: `tests/test_autopilot_decide.py` (job text tests), `tests/test_autopilot_design_session.py` (reference text tests), `tests/test_autopilot_layout.py` (only if a fixed list needs it)

- [x] write the decision-model mode in the new `references/decision-model.md`, not in `SKILL.md` (it has about 2,500 words, above the limit of `AGENTS.md`). `SKILL.md` gets one short row "Decision model" in the Modes table and one pointer line to the reference. The reference holds the job text for the events `design-prompt` and `design-format`. For `design-prompt`: the critical and trivial rules of "Clarifying Questions" (the table stays the single source), answer a trivial prompt with `AP answer --by agent` and a one-line summary, add a critical one with `AP question add --session --prompt` with a recommendation, write `result.json`. For `design-format`: the epic format checks (`AP design check`), fix the epic in its folder, never change the design (scope, stories, dependencies) and add a critical question when a fix would. Add the conversion of an svtlv design (`AP design review <file>` after the conversion). The worker mode, the inline mode and the template text stay as they are. Keep the reference in STE style, imperative form, no second person
- [x] make the job read the reference: today `decidejob.build_job` names no skill and carries no critical or trivial rules or format checks, and neither `decide.py` nor `decidejob.py` loads `autopilot-design`, so a model would never see the new text. For the events `design-prompt` and `design-format` (a flag on the `EVENTS` entry), `build_job` adds a section "The Skill Text" with the absolute path of `references/decision-model.md`, resolved from the module location (`${PLUGIN_ROOT}` first, then the file location, as in the path rules of `AGENTS.md`), and the instruction to read it first. The command list of the job stays the single list of allowed commands. A missing file gives a job error before the start, not a silent job without the rules. Other events are unchanged
- [x] raise `metadata.version` only if the repository rule for a skill change asks for it (Story 8 owns the release version; leave it) (not raised: no repository rule asks for it)
- [x] add `flow conduct`, the key `driver_steps`, the conductor record, `conductlaunch` and the watchdog pass to the command and kill-safety text of `driver.md`
- [x] write or update tests: the reference names the two events, the critical and trivial rules and the svtlv conversion; `SKILL.md` has the Modes row and the pointer, and its worker mode text is still there; the job text of `design-prompt` and `design-format` holds the path of the reference and the other events do not; a missing reference file fails the job build (the job text tests are in `tests/test_autopilot_decision_job.py`, the module test file of `decidejob`, and the `no-skill` start in `tests/test_autopilot_decision.py`)
- [x] run `python3 -m unittest tests.test_autopilot_decide tests.test_autopilot_layout tests.test_autopilot_design_session tests.test_helper_script_layout` and `python3 scripts/validate_plugins.py` - must pass before task 7

### Task 7: Verify acceptance criteria

- [x] with `driver_steps = on` and a fake runner, one flow goes from a task to the ready stories with no worker and no chat: a trivial prompt is answered with the `⏩` line, a critical prompt is a queue question with a recommendation, the draft question uses the `design` time, the design-review question has `epic-explain.md`, and a yes runs `design start` (`FullPath.test_a_task_reaches_the_ready_stories` and the other non-process classes of `tests.test_autopilot_conductor`: 38 tests pass)
- [x] the kill test and `tests/test_autopilot_conductor.py` exist in `INTEGRATION` and cover a kill in the middle of the session (CI runs them) (both are in `INTEGRATION` with their reasons; `KillAndRestart` kills after a handled prompt and after the review question; not run locally: CI runs them)
- [x] with the key off nothing changes (the 2.1.0 worker path is the same) (`flowcmd` starts the conductor only when `timing.driver_steps()` is on, the watchdog pass reads only flows with a `conductor.json`; `Gate.test_the_key_off_starts_no_conductor_and_the_status_is_as_before` passes)
- [x] run the unit run: `python3 scripts/run_tests.py` (2634 tests in 55 files, 0 failed runs, 1 Windows-only skip)
- [x] run `python3 scripts/validate_plugins.py` and `claude plugin validate ./autopilot` (both pass; the only warning is the old missing icon)
- [x] check that no test touched the real state folder, a real flow or another worktree (the fences are on in each new test file) (each new test file imports `autopilot_fence` and uses its own temporary state; the unit run with sentinel `AUTOPILOT_STATE_DIR` and `AUTOPILOT_MIRROR_FENCE` folders left both empty and the worktree clean)

### Task 8: Update documentation

- [x] record the answers to open questions 7, 18 and 19 in the epic table of open questions (`docs/designs/completed/20261209-autopilot-ralphex-design-step.md`, the "Settled" form of the earlier stories). Leave the story state table to the flow (rows 7, 18 and 19 have their **Settled** text; the story state table is unchanged)
- [x] check that `autopilot/README.md` names the five new modules (`conductrec`, `epicexplain`, `conductprompt`, `conductlaunch`, `conductor`) in its Code Layout table (each task added its rows; `test_the_readme_names_each_module` checks it). Add a "What Is New" entry only if the key or the command is user-facing now; the key is internal until Story 14, so no entry (the table names all five and `conductwatch`; `tests.test_autopilot_layout` passes; no "What Is New" entry)
- [x] update `AGENTS.md` only if a new internal rule came out of this story (for example the test fence for the conductor); otherwise leave it (the `AUTOPILOT_LAUNCH_METHOD=popen` rule now names a real conductor, and a test that kills one waits for its `Popen` handle)
- [x] add a backlog item with `AP backlog add` for each real side finding that is out of scope (one file per item in `docs/backlog/`) (`20261210-autopilot-decision-check-inbox-answer.md` and `20261210-autopilot-recover-lost-conductor.md`)

## Post-Completion
- The key `driver_steps` stays off by default. Story 11 adds the story stages to the conductor, and Story 14 turns the key on and makes the watchdog restart (Task 5) the only restart path.
- Manual check later with a real ralphex v1.7.0-windows.8: run one real `--design` flow with `driver_steps = on` in a scratch repository.
