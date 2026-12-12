# Story 3: Read the prompts and the result of the design session

## Overview
Story 3 of the epic `docs/designs/completed/20261209-autopilot-ralphex-design-step.md`. The driver already starts `ralphex --design` and `--design-review` as plan-kind sessions with a `mode` (Story 2). This story teaches the supervisor to read their output:

- Save the design draft (`━━━ Design Draft ━━━`) to a draft file with the actions accept, revise, edited and reject.
- Give the design draft the `design` response time (60 min, reminder 15 min before).
- Treat `Review the design before planning?` and its findings question as review prompts with default answers.
- Show the outcome lines of a design review in the chat.
- Always answer `Stop here` to `Start the first story now?`.
- Save the epic path from the result line in the session state and show it in `AP next`.

Nothing starts these sessions on its own yet (Story 4 does). The story only changes how the supervisor reads them.

## Settled open questions (record in the epic table, rows 5 and 6)
- Question 5 (which design review lines reach the chat). Answer: read from the ralphex source of tag v1.7.0-windows.8 (`pkg/processor/phase/plan_review_phase.go`, `plan_creation.go`, `cmd/ralphex.windows/main.go`). The round header `plan review round N`, the line `plan review findings:` and the question `Which findings should be applied?` stay the same as for a plan review. These lines are new and join `REVIEW_LINE_RE`: `design review skipped`, `design review found no issues`, `no findings selected, epic left unchanged`, `applying selected findings to the epic`, `design revised`, `max design review rounds (N) reached`, and the warning lines that name `design review`, `design revision`, `epic file` or `epic format`. They use the event kind `plan-review` with a `noun` field, so the chat shows `Design review: ...`. The lines `design creation completed in <time>, created <path>` and `design review completed in <time>` get their own events (`design-written`, `design-review-done`). These two are important, not routine.
  Order of a `--design` session (ralphex `runDesign`): the plan creation runs, then `design epic written: <path>` (printed by `writeEpic`), then the design review inside the same session (`Review the design before planning?`, the review lines), then `main.go` prints the result line `created <path>`, then `Start the first story now?`. So `epic_file` is still empty when the review question appears. The supervisor reads the path from `design epic written: <path>` first, and the result line `created <path>` confirms it later. The line `design review completed in <time>` comes only from `--design-review` (`main.go reviewDesign`), never from `--design`. The path may be absolute or relative: the supervisor makes it relative to the repository (`Path.relative_to(repo).as_posix()`) when it is inside the repository, and keeps it as it is when not.
- Question 6 (format problems of a draft). Answer: yes. Ralphex prints `design draft still has check problems:` and one `- <problem>` line for each problem before the draft. The supervisor saves them to `draft-problems.md` in the session folder and puts `problems_file` into the draft prompt. `question add --session --prompt` uses that file as the details file when `--details-file` is missing. The relay line of `AP next` shows it. Problems that ralphex sends back to its own session (`sending them back to the session`) never reach the user and are skipped.

## Context
- Files involved: `autopilot/skills/autopilot/scripts/autopilot_driver/patterns.py`, `supervisor/scan.py`, `supervisor/prompts.py`, `supervisor/restore.py`, `events.py`, `grouped.py` (check only), `watch.py`, `questions.py`, `capabilities.py`, `sessions.py`; tests `tests/test_autopilot.py` (the `FAKE` runner), `tests/test_autopilot_design_session.py`, `tests/test_autopilot_layout.py`; docs `autopilot/skills/autopilot/references/driver.md`, `response-times.md`, the epic file, `docs/backlog/20261209-autopilot-design-session-headers.md`.
- Related patterns: the plan draft path in `extract_draft` and `handle_prompt`; the plan review path (`review_prompt`, `scan_review`, `plan_review_pick`); the auto answer to `Continue with plan implementation?`; `mode` of a session (`events.DESIGN_MODES`).
- Limits: `MAX_MODULE_LINES = 600` for each module (`core.py` has 579 lines: only two small changes there, the `epic_file` in the `done` event (Task 3) and the start value and reset of the scan counter (Task 1); check that it stays under 600). Prose of `orchestrator.md`, `worker.md`, `hosts.md`, `report.md` and `SKILL.md` changes only in Story 14, so this story does not touch it.
- Ralphex facts used (v1.7.0-windows.8): draft title `Design Draft`, question `Review the design draft`, the menu of a plan draft; `Start the first story now?` has the options `Start now` and `Stop here`; the epic path in the result line is relative (`docs/designs/<file>.md`).

## Development Approach
- **Testing approach**: Regular (code first, then tests). Extend the `FAKE` runner of `tests/test_autopilot.py`; its `--design` and `--design-review` branches say that Story 3 owns the real contract.
- Complete each task fully before the next one.
- **CRITICAL: every task MUST include new or updated tests**
- **CRITICAL: all tests must pass before starting the next task**
- **Test isolation rule for every task:** a test uses its own new folder from `mktemp -d` (in Python: `tempfile.TemporaryDirectory`) and never deletes or writes the autopilot state folder, a flow file or another worktree. Import `tests/autopilot_fence.py`. A smoke command sets `AUTOPILOT_MIRROR_FENCE`, `AUTOPILOT_WATCHDOG=off`, `AUTOPILOT_NET_CHECK=on`, `AUTOPILOT_WAKE=off`, `AUTOPILOT_LAUNCH_METHOD=popen` and a temporary `HOME` and state folder.
- **Test runs:** after each task run only the test files of the changed modules (`python3 -m unittest tests.test_<module>`). Run the unit run (`python3 scripts/run_tests.py`) once, in Task 5 only. Do not run `--integration`, `--all` or kill tests locally; CI runs them on the pull request.
- Side findings: fix a small issue in the scope of this plan now. Record any other real issue as one file in `docs/backlog/` (with its README line) and do not fix it here.

## Safety rules for every task (autopilot)

- Run each test or smoke test with your own folder: make it with `mktemp -d`, keep it in a variable with a new name (for example `TMP_STATE`) and use it inside one shell call.
- Never delete or write the live autopilot state folder (`~/.local/state/autopilot`), a flow file, the state mirror or the worktree of another story.
- Never run `rm` on this worktree, the state root or the mirror, or on `AUTOPILOT_STATE_DIR` or another variable that the runner set.

## Implementation Steps

### Task 1: Read the design output lines (patterns and scan)

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/patterns.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/scan.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/restore.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/core.py` (the `scanned_lines` start value and reset only)
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/sessions.py`
- Modify: `tests/test_autopilot_layout.py`

- [x] `patterns.py`: add `DESIGN_REVIEW_PICK_Q = 'Review the design before planning?'`, `START_STORY_Q = 'Start the first story now?'`, `STOP_HERE = 'Stop here'`; add the design alternatives (the lines of question 5 above, with the warning alternatives `design review`, `design revision`, `epic file` and `epic format`) as separate regexes `DESIGN_REVIEW_LINE_RE` and `DESIGN_FINDINGS_END_RE`, not as alternatives of the shared `REVIEW_LINE_RE` and `FINDINGS_END_RE`, so that `scan_review` can choose them by `mode`; add `DESIGN_EPIC_WRITTEN_RE` for `design epic written: <path>`; add `DESIGN_RESULT_RE` for `design creation completed in <t>, created <path>.md` and `DESIGN_REVIEW_DONE_RE` for `design review completed in <t>`; add the headers of the draft problems (`design draft still has check problems:`, `design draft has check problems, sending them back`, `design draft ready for review`)
- [x] `scan.py` (`scan_review`): gate on `mode`. A design `mode` uses the shared plan lines (`plan review round N`, `plan review findings:`) and `DESIGN_REVIEW_LINE_RE`; a plan `mode` uses the shared lines and the plan-only alternatives, and never `DESIGN_REVIEW_LINE_RE`. Check each existing alternative of `REVIEW_LINE_RE`: one that names a plan stays plan-only. The tests below prove that a plan session that prints `design revised` gets no `Plan review: Design revised` line and no `review_revised` count. For a session with a design `mode`, count `design revised` as a revision (`review_revised`), set the `noun` field `design` on the `plan-review` event and write the log note `Design review: ...`; plan sessions keep their text
- [x] `scan.py`: new method `scan_design(line)` (called from `scan_line` before the plan checks, only for a design `mode`): read `design epic written: <path>` and the result line into `state['epic_file']` (the path from `created`, not `plan_file`, because `plan_progress` reads `plan_file` as a plan). The first one sets the path before the review question appears; the result line sets it again and wins when the two differ. Make an absolute path relative to the repository (`self.meta['repo']`, `Path.relative_to(repo).as_posix()`) when it is inside the repository; keep it as it is when not. Post the event `design-written` with the path (from the result line only); read the review end line into the event `design-review-done`; collect the draft problems (start at the header, add each `- ` line, save them on `design draft ready for review` to `state['draft_problems']` and `draft-problems.md` through `write_text_atomic`; clear them when a draft comes with no header; ignore the sent-back problems). Write `state['draft_problems']` and `state['epic_file']` under `state_lock`
- [x] `scan.py`: the old regex `created (\S+\.md)` must not set `plan_file` for a design `mode`
- [x] Race of the draft problems: the output reader appends to `self.buf` before it scans the lines (`scan.py` `reader`), so `detect_prompt` on the main loop can see the draft menu in `buf` before the reader scans the header lines. The reader counts the lines it has scanned (a new counter `scanned_lines`, set in `read_line` under `state_lock`). `detect_prompt` builds the design draft prompt (and its `problems_file`) only when this counter covers every complete line of `buf` (the menu included); else it returns no prompt for this poll and the next poll tries again. It reads `state['draft_problems']` and the file name under `state_lock`. So `problems_file` never changes after the prompt exists, and no second `waiting` event starts (`current != prompt`). Reset the counter where `buf` is reset (`core.py:333`)
- [x] `restore.py`: add `epic_file` to `RESTORED_KEYS`
- [x] `sessions.py`: `sessions.py` writes `plan_file: target` only when `review_only` (mode `review`, line 524); keep that. A `design-review` session starts with `epic_file: target` in `state.json`, and `plan_file` stays unset in every design session (`design` and `design-review`), because `plan_progress` (`progress.py:21`) and `guard.py:109` read `plan_file` as a plan, and the fake runner's `docs/designs` epic must not feed them. A test checks that `state.json` of both design sessions holds no `plan_file`
- [x] `tests/test_autopilot_layout.py`: add the new methods to `SUPERVISOR_METHODS`; keep each module under 600 lines
- [x] write tests in `tests/test_autopilot.py` (`SupervisorUnits`): each new outcome line gives its event; the epic path goes to `epic_file` and never to `plan_file`; `design epic written: <path>` sets `epic_file` before the result line, an absolute path inside the repository becomes relative, and the result line wins on a difference; a plan session ignores these lines, including a plan session that prints `design revised` and the new `epic file`, `epic format` and `design revision` warnings; the draft prompt waits while the header is in `buf` but not yet scanned (fill `buf` first, scan the lines later) and then holds `problems_file` at once; the draft problems are saved, replaced by a later clean draft, and the sent-back ones are skipped; the state key is restored after a new supervisor starts
- [x] run `python3 -m unittest tests.test_autopilot tests.test_autopilot_layout tests.test_autopilot_restore` - must pass before task 2

### Task 2: Design prompts: the draft, the review defaults, the start question

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/prompts.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/capabilities.py`

- [x] `extract_draft`: look for `━━━ Design Draft ━━━` as well as `━━━ Plan Draft ━━━` (the later of the two titles wins); same draft file, same edited copy, same four actions
- [x] `detect_prompt`: add `problems_file` (the path of `draft-problems.md`, or `None`) to the draft prompt. Read it under `state_lock` and build the design draft prompt only after the reader has scanned every line up to the menu (see the race item in Task 1)
- [x] `handle_prompt`: a draft of a design `mode` gets the policy key `design` (60 min, reminder 15 min before) in a standalone session; in a flow session the key is the `--decision` of the relay and the safety deadline is unchanged. Other design question prompts keep their kind keys
- [x] `review_prompt`: also match `Review the design before planning?` for a design `mode` (and the plan question only for a plan `mode`); default answer: the external reviewer, else the same agent, skip after a revision; findings default: the critical and major findings. Put `noun` and the epic file in the review context; `review_plan_file` returns the epic for a design `mode`. Order of its sources for a design `mode`: `state.epic_file` (set by `design epic written: <path>` before the review question of a `--design` session, or by `sessions.py` for `design-review`), else the newest `*.md` of the designs folder (`docs/designs`, same mtime rule as for plans) and never the plans folder. A `--design` session has no target, so the fallback to `plans_dir` must not run for a design `mode`. The path is relative to the repository (see Task 1)
- [x] `capabilities.plan_review_pick`: add a `what='plans'` keyword (`designs` for a design review) so that the reason text says `reviews designs here`
- [x] `handle_prompt`: answer `Start the first story now?` with `Stop here` for a design `mode`, for a `question` prompt (send `Stop here`) and for a `choice` prompt (send the number of `Stop here`); write a decision log line (`answer`, `by: autopilot`, reason: the driver starts the stories itself) and the event `auto-answer`; keep the answer of `Continue with plan implementation?` as it is
- [x] write tests: a design draft gives the draft file, the edited copy and the four actions; the policy key is `design` with 3600 s and a 900 s reminder, and a `[timeouts] design` override applies; a plan draft still uses `draft`; each review default (external reviewer offered or not, after a revision, critical and major findings, only minor findings); `review_plan_file` of a `--design` session with `epic_file` set from `design epic written: <path>` returns the epic and not the newest file of `plans_dir` (put a newer file in `plans_dir` of the test repository to prove it), and falls back to the designs folder when `epic_file` is empty; `Stop here` is sent for both prompt shapes and logged; a plan session never gets `Stop here`
- [x] run `python3 -m unittest tests.test_autopilot tests.test_autopilot_design_session tests.test_autopilot_review tests.test_autopilot_restore` - must pass before task 3

### Task 3: Show the epic path, the design lines and the format problems to the chat

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/events.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/core.py` (the `done` event only)
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/watch.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/questions.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/grouped.py` (only if a new event kind must be routine; the plan keeps them important)

- [x] `events.event_line`: the `plan-review` event carries only `noun` and `text`, so the source of the label is the event itself: `scan_review` (Task 1) already sets `noun: design` on the event for a design `mode`, and `event_line` reads `noun` (not the session `mode`, which it does not see). `plan-review` shows `Design review: ...` when the event has `noun: design`; add `design-written` (`✓ Design written: <path>.`) and `design-review-done` (`✓ Design review completed in <time>.`); a warning line of a design review is important as a plan review warning is
- [x] `core.py:465`: the `done` event carries only `plan_file`; add `epic_file=self.state.get('epic_file')` to it (`core.py` has 579 lines, so the change must not add more than 20 lines; check the count). `watch.py:49` reads `plan_file` from the state for the `next` data: add `'epic_file': st.get('epic_file')` next to it, so the `DONE` line of a finished session and the `next` data both show the path
- [x] `watch.py`: the `DONE` line shows `· epic file: <path>`; the review labels say `design review` and `epic:` for a design `mode`; a draft prompt with `problems_file` shows `format problems: <file>`, and the `relay:` line adds `--details-file <file>`
- [x] `questions.add`: with `--session` and `--prompt` and no `--details-file`, use the `problems_file` of the bound prompt as the details file
- [x] write tests: `AP next` text for a design draft (problems line, relay line, `design` decision key), for a design review prompt, for the `DONE` line with the epic path; the two new update lines and the design review warning; `question add` with a bound draft prompt takes the problems file, and an explicit `--details-file` wins
- [x] run `python3 -m unittest tests.test_autopilot tests.test_autopilot_flowwatch tests.test_autopilot_review tests.test_autopilot_design_session` - must pass before task 4

### Task 4: The fake runner of the contract and the end-to-end test

**Files:**
- Modify: `tests/test_autopilot.py` (the `FAKE` runner and a new test class)
- Modify: `tests/test_autopilot_design_session.py` (parser and mode checks that this story changes)

- [x] extend the `--design` branch of `FAKE` in the real order of ralphex `runDesign`: the header, the question, the `━━━ Design Draft ━━━` draft with the menu of a plan draft, the `check problems:` lines, the revise round, `design epic written: <path>`, then the review sequence (`Review the design before planning?` through `ask()`, the round header, `plan review findings:`, `Which findings should be applied?`, the design outcome lines), then the result line `design creation completed in <t>, created docs/designs/<file>.md`, then `Start the first story now?` through `ask()`, then read the answer. The branch prints no `design review completed in <t>`: only `--design-review` prints it. The branch writes the epic file into `docs/designs/` of the test repository, and a newer file in `docs/plans/` exists so a wrong folder would show
- [x] test the `--design` order: at the moment of the review question `state.json` already holds `epic_file` (from `design epic written: <path>`, once with a relative path and once with an absolute path inside the repository) and holds no `plan_file`; the review prompt names the epic of `docs/designs/`; after the result line `epic_file` is the same path; the output holds no `design-review-done` event
- [x] extend the `--design-review` branch: `Review the design before planning?`, the round header, the findings, `Which findings should be applied?`, the design outcome lines (`design review skipped`, `no findings selected, epic left unchanged`, `applying selected findings to the epic...`, `design revised`, `design review found no issues`), `design review completed in <t>`, then the start question
- [x] confirm in the ralphex source (`pkg/status/section.go`) that the design session prints `plan iteration N`; use the same header in `FAKE`; add the finding to `docs/backlog/20261209-autopilot-design-session-headers.md` (the item stays open: it needs a real log)
- [x] new test class: run a supervisor with the fake runner (`AUTOPILOT_LAUNCH_METHOD=popen`, own state folder) for `--design` and for `--design-review`; check the draft file and its four actions (accept, revise, edited, reject), the `design` time, the review prompts and defaults, the outcome lines in `AP next`, the answer `Stop here` in the runner output and the decision log, `epic_file` in `state.json` and in `AP next`, and the format problems in the details file of the question
- [x] write tests for the parser or table checks that this story changes
- [x] run `python3 -m unittest tests.test_autopilot tests.test_autopilot_design_session` - must pass before task 5

### Task 5: Verify acceptance criteria

- [x] check each point of "Done when" of Story 3 against the tests: the draft file and its four actions, the review prompts with their defaults, the outcome lines, `Stop here`, the epic path in the state, and the `design` time
- [x] run the unit run once: `python3 scripts/run_tests.py`
- [x] run `python3 scripts/validate_plugins.py`

### Task 6: Update documentation and records

**Files:**
- Modify: `autopilot/skills/autopilot/references/driver.md`
- Modify: `autopilot/skills/autopilot/references/response-times.md`
- Modify: `docs/designs/completed/20261209-autopilot-ralphex-design-step.md` (rows 5 and 6; the Story 3 state is set by the flow, not here)
- Modify: `docs/backlog/20261209-autopilot-design-session-headers.md`

- [x] `driver.md` has a Code Layout diagram and table checked by `tests/test_autopilot_layout.py` against the imports. Story 3 adds methods to `scan.py` (`scan_design`) and prompt fields, and no new module. Check that each module and method row of `driver.md` still matches the imports and `SUPERVISOR_METHODS`; add a row for any new method that the layout test requires, and update the row of `scan.py`
- [x] `driver.md`: describe the design draft (title, the `design` key, `draft-problems.md`, `problems_file`), the design review prompts and lines, the `Stop here` answer, and the state key `epic_file` (also in the state and `next` field lists)
- [x] `response-times.md`: the `design` row names the draft of a design session, and `review_pick` and `review_apply` name the design review. Keep the `design` key row (60 min, reminder 15 min) and the `AP next` field lists of `driver.md` (`epic_file`, `problems_file`) in sync with the tests: each key and field named in the docs appears in a test, and the tests of Tasks 2 and 3 name the same values
- [x] the epic table: write the settled answers of questions 5 and 6 with the name of this plan, as Stories 2 and 6 did
- [x] do not change `orchestrator.md`, `worker.md`, `hosts.md`, `report.md` or `SKILL.md` (Story 14)
- [x] run `python3 -m unittest tests.test_autopilot_layout tests.test_autopilot_design_session` (the layout test reads `driver.md`)
- [x] move this plan to `docs/plans/completed/` when all tasks are done (the runner moves it after its review phases, as for Story 2: a move now would break the plan path of the review)
