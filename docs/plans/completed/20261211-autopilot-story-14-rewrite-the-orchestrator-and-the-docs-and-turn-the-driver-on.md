# Autopilot Story 14: rewrite the orchestrator and the docs, and turn the driver on

## Overview
Story 14 of the epic `docs/designs/completed/20261209-autopilot-ralphex-design-step.md`. The driver path (the conductor) exists since Stories 4, 11, 12, 13 and 15, but a key keeps it off. This story turns it on and rewrites the texts to match. After it, an epic flow and a SIMPLE flow have no design worker, no story worker, no final worker, no SIMPLE worker, no `WORKER NEEDED` and no worker restart. The chat only watches `flow next`, shows the queue questions and the update lines, and takes the change requests.

Settled questions (recorded in the epic table in the last task):
- Q28, what replaces `WORKER NEEDED` and the worker restart for an epic: nothing for the worker. `flow recover` reports a lost session and a dead conductor (its `why` text). The watchdog restarts the conductor. A `flow recover` action that restarts the conductor stays in the backlog item `20261210-autopilot-recover-lost-conductor.md`.
- The key: `timing.driver_steps` returns on when the key is missing, and off only for the value `off`. The value `off` stays as an internal switch for the tests of the old worker code. Only `timing.py` and `AGENTS.md` name it. No skill or reference text names `off` or documents the old worker path, so the guard test can cover each doc. A backlog item records the removal of that code.
- `agents/story-worker.md` and `worker.md` go. Any rule of `worker.md` that a chat or the driver still needs moves to the file that owns it.
- The inline mode of the chat keeps one role: the watcher.
- The README release text, the version and "What Is New" stay with Story 8. This story only removes a README row that names the deleted agent.

## Context
- Files involved:
  - `autopilot/skills/autopilot/scripts/autopilot_driver/timing.py` (the key), `recoverbrief.py` (a row names `references/worker.md`)
  - `autopilot/skills/autopilot/SKILL.md`
  - `autopilot/skills/autopilot/references/`: `orchestrator.md`, `worker.md` (remove), `hosts.md`, `control.md`, `plan-revision.md`, `driver.md`, `report.md`, `reviews.md`, `response-times.md`, `monitoring.md`, `recovery.md`, `limits.md`
  - `autopilot/skills/autopilot-design/SKILL.md`, `references/design-format.md`, `references/decision-model.md`
  - `autopilot/skills/autopilot-plan/SKILL.md`, `autopilot/skills/autopilot-run/SKILL.md` (their worker mode text)
  - `autopilot/agents/story-worker.md` (remove), `autopilot/README.md` (one row)
  - tests: `tests/test_autopilot_layout.py` (sections of these docs, `REPORTS`, the guard test), `tests/test_autopilot_story_worker.py` (remove), the tests that assumed the key off, `tests/test_autopilot_simple_scenario.py`, a new `tests/test_autopilot_epic_scenario.py`, `scripts/run_tests.py` (`INTEGRATION`)
- Related patterns: `tests/test_autopilot_simple_scenario.py` (a real conductor, a fake runner, a fake decision CLI, a fake `gh`, the user answers with `AP question answer`); `tests/test_autopilot_conductor_end_git.py` and `tests/test_autopilot_conductor_kill.py` (the design stage and the end stages with fakes); `tests/autopilot_fence.py`.
- Dependencies: none new. Stories 4, 9, 11, 12, 13 and 15 are merged.

## Development Approach
- **Testing approach**: Regular (code first, then tests). Doc tasks change the layout tests in the same task.
- Complete each task fully before moving to the next.
- **Rule for every task**: a test uses its own new folder from `mktemp -d` (in Python: `tempfile`, with `tests/autopilot_fence.py` imported). It never deletes or writes the autopilot state folder, a flow file or another worktree. A test or smoke command also sets `AUTOPILOT_MIRROR_FENCE`, `AUTOPILOT_WATCHDOG=off`, `AUTOPILOT_WAKE=off` and `AUTOPILOT_LAUNCH_METHOD=popen` as `AGENTS.md` says.
- **Test runs (rule of the owner)**: after each task run ONLY the test files of the changed modules (`python3 -m unittest tests.test_<module>`). The new scenario files may be run alone, because they are the changed modules. The unit run (`python3 scripts/run_tests.py`) happens ONCE, in the last verify task. Never run `--all`, `--integration` or the kill tests locally. CI runs the full suite on the pull request.
- Docs follow `AGENTS.md`: imperative form, no second person, ASD-STE100 style for the texts that the user reads. Keep `SKILL.md` lean and move detail to `references/`.
- **CRITICAL: every task MUST include new/updated tests** (for a doc task: layout tests that check the new text and the removed text).
- **CRITICAL: all tests must pass before starting next task**.
- A side finding inside the scope: fix it now. Any other real issue: one file in `docs/backlog/` (use the `workflow:backlog` format and add its README line). Do not fix it here.

## Safety rules for every task (autopilot)

- Run each test or smoke test with your own folder: make it with `mktemp -d`, keep it in a variable with a new name (for example `TMP_STATE`) and use it inside one shell call.
- Never delete or write the live autopilot state folder (`~/.local/state/autopilot`), a flow file, the state mirror or the worktree of another story.
- Never run `rm` on this worktree, the state root or the mirror, or on `AUTOPILOT_STATE_DIR` or another variable that the runner set.

## Implementation Steps

### Task 1: Turn `driver_steps` on by default

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/timing.py`
- Modify: `tests/test_autopilot_conductor_record.py` (the class of `timing.driver_steps`, lines 63-113: a missing key and a junk value now give on; the tests of the explicit `off` stay), `tests/test_autopilot_conductor.py` (line 861 and the tests near line 910), `tests/test_autopilot_conductor_kill.py` (`test_the_key_off_conductor_exits_with_no_work`, line 836: it writes no key and expects `idle` with `driver_steps is off`; write `driver_steps = off` into its own config), the other test files found by the search below, `AGENTS.md` (one line in "Autopilot Test Isolation")
- Create: `docs/backlog/<date>-autopilot-remove-the-worker-path-code.md` and its README line

Rule for this task: a test uses its own new folder from `mktemp -d` and never deletes or writes the autopilot state folder, a flow file or another worktree.

- [x] change `driver_steps()`: a missing key or any value but `off` is on; `off` is off; the repository file still wins over the global file; rewrite the docstring (no "internal" text)
- [x] find the tests that need the old path with `grep -ln "flow start\|flow kind\|driver_steps\|conduct\|claim\|handoff\|WORKER NEEDED" tests/test_*.py`. The list includes the integration and kill files (for example `test_autopilot_conductor_kill`, `test_autopilot_conductor_simple_kill`, `test_autopilot_conductor_simple_proc`, `test_autopilot_conductor_end_git`, `test_autopilot_conductor_story`, `test_autopilot_watchdog`, `test_autopilot_mirror`). Known from a trial: `test_autopilot_questions` (`QueueWithRunner.test_plan_prompts_go_through_the_queue_to_the_runner`) and `test_autopilot_setupcheck` (a MagicMock in `flow start` output). The trial was an unfinished run, so the grep is the list, not the trial
- [x] for each such file: if the test covers the old worker path (claim, handoff, `WORKER NEEDED`, worker brief), write `driver_steps = off` into its own `AUTOPILOT_CONFIG`; if it meets a conductor now, fix its fake (for example a mock that must return JSON). Run each unit file alone and fix until it passes
- [x] an integration or kill file that the grep finds and that tests the changed default is run alone once (`python3 -m unittest tests.test_<module>`): `AGENTS.md` allows this when only that file tests the changed code. This is the only way to find a failure before the first CI run. Use the temporary folders of the test; run no other integration file
- [x] add one line to `AGENTS.md`: a test of the old worker path sets `driver_steps = off` in its own config
- [x] write the backlog item: remove the worker-path code of the driver (claims, handoff, worker briefs, `route-agent` for workers, the `off` value) and its tests
- [x] write the tests for the key in `tests/test_autopilot_conductor_record.py` (there is no test file of `timing`): missing, `on`, `off`, `ON`, a junk value, the repository file winning over the global one
- [x] run only the changed test files and the integration files named above - must pass before task 2

### Task 2: Scenarios from a task to the end, with no chat

**Files:**
- Create: `tests/test_autopilot_epic_scenario.py` (reuse the fixture of `tests/test_autopilot_conductor_end_git.py`: its repository, bare remote and fake `gh`)
- Modify: `scripts/run_tests.py` (add the file to `INTEGRATION` with its reason)
- Modify: `tests/test_autopilot_simple_scenario.py`
- Modify (only a small fault that a test finds): the driver module that has it; any other fault goes to `docs/backlog/`

Rule for this task: a test uses its own new folder from `mktemp -d` and never deletes or writes the autopilot state folder, a flow file or another worktree.

- [x] build the epic scenario on the pattern of `test_autopilot_simple_scenario.py`: a real repository, a bare remote, a fake `ralphex` (`--design` asks one question, shows a draft, writes the epic and prints the result line; `--plan` and the run as in the SIMPLE scenario), a fake decision CLI, a fake `gh`. No config line for the key. `tests/autopilot_fence.py` turns the end stages off: the scenario removes `AUTOPILOT_END_STAGES` with `mock.patch.dict` (so the publish, CI wait and merge stages and the final pull request run) and keeps `AUTOPILOT_DESIGN=1`. It has its own bare remote and its own fake `gh`, as `AGENTS.md` says
- [x] test 1: `AP flow start --kind complex --task ...` starts the conductor; the test only answers the queue questions with `AP question answer` (the draft, the design review). The epic has three stories, one depends on another. The flow ends `done` with the epic pull request and no subagent. Assert: `workers` of `flow.json` holds only `driver`, `flow recover` gives no item, no `WORKER NEEDED` line appears in `flow next`
- [x] test 2 (chat that never calls `flow next`): the test never runs `flow next` and never answers. Each question with a recommendation has a short time (`AUTOPILOT_TIMEOUTS` in the test environment). The flow takes each recommendation at its time and ends `done`. A question with no recommendation waits until the test answers it
- [x] the same two tests for a SIMPLE flow in `test_autopilot_simple_scenario.py`; remove its `driver_steps = on` write so the default runs the flow, and keep its `KeyOff` class on an explicit `off`
- [x] no test of a killed conductor here: `test_autopilot_conductor_kill.py` and `test_autopilot_conductor_simple_kill.py` already cover the restart with a real `conductwatch.watch_pass`
- [x] run only the two scenario files alone - must pass before task 3

### Task 3: Rewrite `orchestrator.md` and the `autopilot` `SKILL.md`, with the guard test

**Files:**
- Modify: `autopilot/skills/autopilot/references/orchestrator.md`, `autopilot/skills/autopilot/SKILL.md`, `monitoring.md`, `recovery.md`, `limits.md` (only the lines that send a chat to start a worker; task 4 cleans their links to `worker.md` and `story-worker`)
- Modify: `tests/test_autopilot_layout.py`

Rule for this task: a test uses its own new folder from `mktemp -d` and never deletes or writes the autopilot state folder, a flow file or another worktree.

- [x] `orchestrator.md`: the chat starts the flow (`flow start`, triage, `flow kind`) and then only watches `flow next`, shows the queue questions and the update lines, writes the final report, and takes the change requests
- [x] remove "Start a Worker", "The Story Worker Agent", "Route the Worker", "Restart a Worker" (for an epic), "The Handoff", "Parallel Stories" and the worker parts of "The Design-Review Question" and "Inline Mode". Remove the `WORKER NEEDED` line and the worker summary text of "Watch the Flow"
- [x] keep and adapt: the Watch table (`flow recover` reports a lost session and a dead conductor, the watchdog restarts the conductor), "Relay a Question", "The Wake Path", "Expired Login", "After an Account Change", "End the Flow", "Stop the Flow", "Reattach"
- [x] add "The Decision Model" (a headless `claude -p` or `codex exec` that the driver routes with agrouter at each start; the chat does not start it; the `⚠` routing line) and "Change Requests" (the user asks, the chat runs `AP change add`, shows the update lines `recorded`, `applied`, `refused`); add the settled answer of Q28 as one sentence
- [x] `SKILL.md`: rewrite the intro, the diagram and the flow steps for the driver; remove the worker steps; point to `orchestrator.md`; update the frontmatter description; keep it lean
- [x] layout tests: update the tests that name removed sections (`## Restart a Worker`, `## The Handoff`, `Route the Worker`, the worker text of `## Inline Mode`); add tests that the new sections exist and name `flow next`, `AP change add` and the decision model
- [x] add the guard test: it reads a list `GUARDED` of doc files and fails on a text that tells a worker to run a story step, write the epic or relay a plan prompt for an epic flow (the phrases `WORKER NEEDED` outside a line that says it no longer exists, `Story Worker`, `Design Worker`, `Final Worker`, `SIMPLE Worker`, `The Handoff`, `Restart a Worker`, `Route the Worker`, `story-worker`). `GUARDED` starts with `orchestrator.md` only. `monitoring.md`, `recovery.md`, `limits.md` and `SKILL.md` still link `worker.md` and `story-worker` after this task, so task 4 adds them to `GUARDED` after it removes those links; tasks 5 to 7 add each file they clean. The test passes after each task. Until task 4 the guard covers only the phrases of the files in `GUARDED`
- [x] run `python3 -m unittest tests.test_autopilot_layout` - must pass before task 4

### Task 4: Remove `worker.md`, the story worker agent and the worker mode of the sibling skills

**Files:**
- Delete: `autopilot/skills/autopilot/references/worker.md`, `autopilot/agents/story-worker.md`, `tests/test_autopilot_story_worker.py`
- Modify: `autopilot/skills/autopilot-plan/SKILL.md`, `autopilot/skills/autopilot-run/SKILL.md`, `autopilot/skills/autopilot/scripts/autopilot_driver/recoverbrief.py`, `autopilot/README.md` (the row about the story worker prompt cache), `tests/test_autopilot_layout.py`, and the tests that name the deleted files or read their text: `tests/test_autopilot_question_rules.py` (`LINKING` at line 21 and the checks at lines 213, 221 and 353), `tests/test_autopilot_lost_report.py:203`, `tests/test_autopilot_grouped.py:559`, `tests/test_autopilot_launch.py:365`, `tests/test_autopilot_decide.py:25` (`WORKER`), `tests/test_autopilot_flowcmd.py:624` and `tests/test_autopilot_recover.py:1364` (they assert the `worker.md` row of the brief). Find the rest with `grep -ln "worker.md\|story-worker" tests/*.py`

Rule for this task: a test uses its own new folder from `mktemp -d` and never deletes or writes the autopilot state folder, a flow file or another worktree.

- [x] list each section of `worker.md` and say who still needs it. Move the rule that stays to its owner: "Where the Run Works" and "Publish" (the standalone `autopilot-run`) into `autopilot-run/SKILL.md` or `driver.md` ("The SIMPLE Stages"); the `AP next` kill lines into `monitoring.md`; the rest goes
- [x] move each queue rule and long-wait rule of `worker.md` that a test checks ("Long Waits", the question rules, the lost-report text) to its owner doc (`orchestrator.md`, `monitoring.md`, `hosts.md` or `driver.md`), or rewrite the test so it checks the owner doc. Change the tests listed in Files: remove `worker.md` from `LINKING`, from the file loops and from `WORKER`, and point each check at the owner doc. A rule is never dropped only because its file goes
- [x] remove the "Worker Mode" parts of `autopilot-plan` and `autopilot-run`; keep the standalone and the inline (watcher) modes
- [x] remove the row `follow references/worker.md` and the `agent type` line of the old brief in `recoverbrief.py`, so no text names a deleted file (the `off` path keeps working). Update `test_autopilot_flowcmd.py` and `test_autopilot_recover.py` for the new brief text
- [x] remove the story worker row in `autopilot/README.md`; leave the rest of the README to Story 8
- [x] `grep -rn "worker.md\|story-worker" autopilot tests` finds nothing but the backlog and the epic (only the guard list and the absence checks of `tests/test_autopilot_layout.py` name them, on purpose)
- [x] update the layout tests and `REPORTS` (the report places that name `worker.md`); add a test that the three files are gone and that every `references/` link of every `SKILL.md` exists; add the cleaned files to `GUARDED`: `monitoring.md`, `recovery.md`, `limits.md` and `SKILL.md` of `autopilot` (their `worker.md` and `story-worker` links go in this task), `autopilot-plan/SKILL.md` and `autopilot-run/SKILL.md`
- [x] run each changed test file alone (the list of Files above, including `test_autopilot_question_rules`, `test_autopilot_lost_report`, `test_autopilot_grouped`, `test_autopilot_launch`, `test_autopilot_decide`, `test_autopilot_flowcmd` and `test_autopilot_recover`) and `python3 scripts/validate_plugins.py` - must pass before task 5

### Task 5: `hosts.md`, `control.md`, `plan-revision.md`, `response-times.md`, `reviews.md`, `report.md`

**Files:**
- Modify: those six files under `autopilot/skills/autopilot/references/`, `tests/test_autopilot_layout.py`

Rule for this task: a test uses its own new folder from `mktemp -d` and never deletes or writes the autopilot state folder, a flow file or another worktree.

- [x] `hosts.md`: remove the subagent row, the `SendMessage` row, the story worker agent row and the handoff row; add the decision model rows for Claude Code (`claude -p`), Codex (`codex exec`) and a host with no subagents (the same CLI of the executor), each with the fallback cell that the layout test needs; name the `hostenv.HOSTS` table. Fix "Long Waits of a Worker" and "Waits, Handoffs and Logins" (the subagent row stays only for a read-only helper of the chat, because `recovery.md`, `monitoring.md` and setup still offer one; side fix: `qshow.LABELS` names no worker for a question of the conductor or a decision model)
- [x] `control.md` "Mid-Run Requests": a change request (`AP change add`) is the first answer for "Fix X", "Change task N", "skip task N", "add a task"; the manual stop, edit and resume path stays only as the fallback. Remove the "Flows With Workers" text for epic and SIMPLE flows
- [x] `plan-revision.md`: the decision model revises the plan for a change request at the safe point; the manual rules stay as the rules of the model
- [x] `response-times.md`: remove the SIMPLE worker and story worker rows; the queue timers belong to the conductor and the chat only shows them. `reviews.md` and `report.md`: remove the worker text; the report lists the decision model starts (model, effort, source) and keeps the list of user decisions
- [x] layout tests: update them; add tests for the new `hosts.md` rows (Claude Code, Codex, no subagents) and for the sentence in `control.md`; add the cleaned files to `GUARDED`
- [x] run `python3 -m unittest tests.test_autopilot_layout` - must pass before task 6

### Task 6: `driver.md`

**Files:**
- Modify: `autopilot/skills/autopilot/references/driver.md`, `tests/test_autopilot_layout.py` (and any layout test that reads `driver.md`)

Rule for this task: a test uses its own new folder from `mktemp -d` and never deletes or writes the autopilot state folder, a flow file or another worktree.

- [x] replace the "internal until Story 14" text: the key is on by default. Do not name the `off` value or the old worker path in `driver.md` (the guard test fails on `driver_steps = off` in a guarded doc; only `timing.py` and `AGENTS.md` name it)
- [x] decide the start of an epic with no `gh` or `glab` (backlog item `20261210-autopilot-design-start-needs-gh.md`). Decision for this story: `designstart.start_epic` keeps its refusal with no `gh` or `glab`, because the key is now on and the epic needs the request tool at the start. Change no code. `driver.md` says so: the path with no CI wait and with no pull request runs only when the tool goes away after the start of the epic; an epic does not start with no tool. Add a layout test for this sentence
- [x] remove the worker text of an epic and of a SIMPLE flow: the story worker brief, `agent type`, `WORKER NEEDED`, the handoff for these flows. Say that `flow recover` reports a lost session and a dead conductor and that the watchdog restarts the conductor (Q28)
- [x] name the decision model for Claude Code (`claude -p`), Codex (`codex exec`) and a host with no subagents, and the change request flow (`AP change add`, the safe points, the update lines)
- [x] keep the Code Layout diagram and table in step: no module is added or removed
- [x] layout tests: `driver.md`, `hosts.md` and `orchestrator.md` each name the change request flow and the decision model for Claude Code and Codex; add `driver.md` to `GUARDED`
- [x] run `python3 -m unittest tests.test_autopilot_layout` - must pass before task 7

### Task 7: The `autopilot-design` skill

**Files:**
- Modify: `autopilot/skills/autopilot-design/SKILL.md`, `references/design-format.md`, `references/decision-model.md`, `tests/test_autopilot_layout.py` (and the design skill tests)

Rule for this task: a test uses its own new folder from `mktemp -d` and never deletes or writes the autopilot state folder, a flow file or another worktree.

- [x] remove the worker mode and the steps that only served the self-writing path (the skill's own clarifying questions, the draft, `Write and Check the Epic`, the worker hand-off, the template text and "Writing Each Part")
- [x] keep: the story format ("Story Rules", "The Story Table"), the `design check` rules, "Convert an svtlv Design" (it goes to `AP design review`), and the decision model text for `design-prompt` and `design-format`
- [x] standalone mode: `AP flow start --kind complex --task ...` (the conductor runs `ralphex --design`); the chat is the watcher. Update the description, the `Modes` table and the paths table
- [x] update the tests that read the design skill; add tests that the worker mode and the template headings are gone and that the story format and the conversion text stay; add the skill files to `GUARDED`
- [x] run only the changed test files and `python3 scripts/validate_plugins.py` - must pass before task 8

### Task 8: Verify acceptance criteria and update documentation

- [x] record the Q28 answer as "Settled (plan `20261211-autopilot-story-14-rewrite-the-orchestrator-and-the-docs-and-turn-the-driver-on.md`)" in row 28 of the epic table, and the key decision in its decision log
- [x] add the backlog items found while working, with README lines; keep `20261210-autopilot-recover-lost-conductor.md` as it is
- [x] update `docs/backlog/20261210-autopilot-design-start-needs-gh.md`: record that the key is on by default, that `design start` keeps the refusal (the decision of task 6) and that `driver.md` says so; its text "the refusal is correct with `driver_steps` off" changes to match; the item stays open for the user decision on an epic with no request tool
- [x] check `AGENTS.md` and the root `README.md`: no change except the line of task 1; the version and "What Is New" belong to Story 8
- [x] run `python3 scripts/validate_plugins.py` and `claude plugin validate ./autopilot`
- [x] run the unit run once: `python3 scripts/run_tests.py`. Do not run `--all`, `--integration` or the kill tests: CI runs them
- [x] check each "Done when" line of Story 14 against the tests of tasks 2 to 7; fix any gap
- [x] check that the runs left no file in the live state folder (`git status` and the temporary folders only)
