# Release Autopilot 2.2.0 (Story 8)

## Overview
Release autopilot 2.2.0, the last story of the epic `docs/designs/completed/20261209-autopilot-ralphex-design-step.md`. Set the new version everywhere. Add the part "What Is New in 2.2.0" and the upgrade notes to `autopilot/README.md`. Rewrite the body of that README so it no longer describes worker subagents. Check the acceptance criteria of the old backlog item for the ralphex design step, then delete the item.

Settled open question 29 (Which version does the release get?): **2.2.0**. The user decided this at 11:22. Revision 3 of the epic proposed 3.0.0, but the user keeps the version of the epic. Record this answer in the epic table (row 29) in Task 1.

Other decisions of this plan:
- The part "What Is New in 2.2.0" goes above the part "What Is New in 2.1.0". The 2.1.0 part stays as history. `tests/test_autopilot_release.py` checks only the part of the manifest version.
- The backlog item `20261211-autopilot-readme-describes-workers.md` (P2) says: do it in Story 8, "or before it". Nothing came before, so this plan does it (Task 2) and deletes that item. The epic text for Story 8 does not name this work, so this is a scope choice. Without it, the README of 2.2.0 would describe subagents that no flow starts.
- Four of the five backlog items of this epic are already gone (false failed update, router warning reason, held prompt timers, missing text file traceback). Only `20261207-autopilot-use-ralphex-design-step.md` is left.
- Criterion 2 of the old item ("with an older runner the design worker writes the epic itself") is superseded. The epic removed that fallback (non-goal, and the epic gate of Story 1 refuses an epic with an older runner). Record this in Task 3.

## Context
- Files involved:
  - `autopilot/.claude-plugin/plugin.json`, `autopilot/.codex-plugin/plugin.json` (version)
  - `autopilot/skills/{autopilot,autopilot-design,autopilot-plan,autopilot-run,autopilot-setup}/SKILL.md` (`metadata.version`)
  - `README.md` (root plugin table row), `autopilot/README.md`
  - `docs/backlog/README.md` and the two backlog items to delete
  - `docs/designs/completed/20261209-autopilot-ralphex-design-step.md` (row 29 of the open questions)
  - `tests/test_autopilot_release.py`, `tests/test_autopilot_setup_hosts.py` (`ReadmeSetup.test_only_new_work_waits`)
- Sources of truth for the README text: `autopilot/skills/autopilot/references/orchestrator.md`, `driver.md`, `preflight.md`, `recovery.md`.
- Related patterns: Story 19 of the 2.1.0 epic (`docs/designs/completed/20261206-autopilot-limit-recovery.md`) made the same kind of release. The part "What Is New in 2.1.0" is the pattern. A table row names a change, what it does and a link to a part of the README. Then a **Note:**.
- Dependencies: none. Stories 1 to 7 and 9 to 15 are merged.
- Language: write all README text and all test strings in ASD-STE100 style (short sentences, one word for one meaning), as the existing README does.

## Development Approach
- **Testing approach**: Regular (text first, then tests). The work is mostly documentation, so the tests check the text with file reads, as `tests/test_autopilot_release.py` does.
- Complete each task fully before the next one.
- **CRITICAL: every task MUST include new or updated tests**
- **CRITICAL: all tests must pass before starting the next task**
- **Test rule for every task:** a test uses its own new folder from `mktemp -d` (in Python: `tempfile.mkdtemp` or `TemporaryDirectory`). It never deletes or writes the autopilot state folder, a flow file or another worktree. A shell command that runs the driver sets `AUTOPILOT_STATE_DIR`, `AUTOPILOT_MIRROR_FENCE`, `HOME`, `AUTOPILOT_CONFIG`, `AUTOPILOT_WATCHDOG=off` and `AUTOPILOT_WAKE=off` to paths or values in such a folder. Never run `AP flow stop`, `AP flow done` or any other flow command on a real flow.
- After each task, run only `python3 -m unittest tests.test_autopilot_release` and the other test files of the changed text. Run the unit run `python3 scripts/run_tests.py` one time, in Task 4. Do not run `--all` or `--integration`.
- Side findings: fix a small issue inside this scope now. Record any other real issue as a file in `docs/backlog/` (one file per item, with a line in `docs/backlog/README.md`). Do not fix it in this plan.

## Safety rules for every task (autopilot)

- Run each test or smoke test with your own folder: make it with `mktemp -d`, keep it in a variable with a new name (for example `TMP_STATE`) and use it inside one shell call.
- Never delete or write the live autopilot state folder (`~/.local/state/autopilot`), a flow file, the state mirror or the worktree of another story.
- Never run `rm` on this worktree, the state root or the mirror, or on `AUTOPILOT_STATE_DIR` or another variable that the runner set.

## Implementation Steps

### Task 1: Set version 2.2.0 and write "What Is New in 2.2.0"

**Files:**
- Modify: `autopilot/.claude-plugin/plugin.json`, `autopilot/.codex-plugin/plugin.json`
- Modify: the five `autopilot/skills/*/SKILL.md` files
- Modify: `README.md` (row of autopilot in the plugin table, and the text of the section "autopilot" at line 58)
- Modify: `autopilot/README.md`
- Modify: `docs/designs/completed/20261209-autopilot-ralphex-design-step.md` (row 29 only)
- Modify: `tests/test_autopilot_release.py`

- [x] set `"version": "2.2.0"` in both manifests, and `version: "2.2.0"` under `metadata:` in the five `SKILL.md` files
- [x] run `python3 scripts/validate_plugins.py` and `claude plugin validate ./autopilot` (with `CLAUDE_CONFIG_DIR` set to a new `mktemp -d` folder) right after the version bump, so a manifest error shows early. Task 4 repeats them for the final check
- [x] in the root `README.md` table, set the autopilot version cell to `2.2.0`. Change the start of its description from "Orchestrate worker subagents from a task to a pull request" to words that name the background driver (the manifest descriptions already say "a background driver runs each step with no subagent"). Remove the other worker words of that row too. The text of the section "autopilot" (line 58) already names the conductor: check it against `autopilot/README.md` and fix any worker word. Keep the manifest keyword `orchestrator` in both manifests, because `test_keywords_name_the_v2_features` requires it
- [x] in `autopilot/README.md`, add `## What Is New in 2.2.0` above `## What Is New in 2.1.0`. Use a table of change, what it does, and a link to a part of the README. It names: the driver runs the steps of an epic and of a SIMPLE flow (`AP flow conduct`, key `driver_steps` on by default); the decision model (`AP decide start`, `AP decide wait`, `AP decide show`); the change requests (`AP change add`, `AP change list`, `AP change show`); the ralphex design step (`ralphex --design` and `--design-review`, with `AP design create` and `AP design review`); the epic gate for an old runner (`epic_runner`: an epic needs `ralphex.windows` v1.7.0-windows.7 or newer, as in `gate.py` and `preflight.md`; `AP setup-check`); the setting `design_model` of `.ralphex/config`; the routing of each decision model start with its failure line (`⚠` line, fixed reasons); the removal of the story worker agent (write the phrase as "story worker agent" or as `autopilot:story-worker`, and name `WORKER NEEDED`); and the four fixes (the false `⚠ failed` update of a wrapped line, the lost reason of an agrouter warning, the timer of a held prompt in `AP extend` and `AP next`, and the traceback of a missing `--text-file`). End with a **Note:**
- [x] in the same part, add `### Upgrade Notes` (a heading of level 3, so the test cuts the part at the next `## `). Notes: (1) the chat contract changed: the chat starts a flow, watches `AP flow next`, shows the queue questions and takes the change requests, and starts no worker subagent; (2) end each active flow before the upgrade: a flow that 2.1.0 started has no `conductor.json`, so no conductor and no chat worker continues it (backlog item `20261212-autopilot-adopt-a-flow-from-2-1-0.md`); (3) an epic needs `ralphex.windows` v1.7.0-windows.7 or newer, and setup offers `design_model`
- [x] in the same part, name the invocation for both hosts: Claude Code (`/autopilot:autopilot`, `/autopilot:autopilot-design`, `/autopilot:autopilot-setup`) and Codex (`$autopilot`, `$autopilot-design`, `$autopilot-setup`). Do not copy the install and update commands: the section `## Install` (lines 777-815) already holds them for both hosts. Link to `#install` and `#skills`, and keep only what is new in the 2.2.0 part (the invocation names and the upgrade notes). Every `AP ...` span in backticks must be a real driver command (a test checks it)
- [x] fix the 2.1.0 part, which stays as history except for its links: its row "Safety deadline" links `#the-orchestrator-and-its-workers`, and Task 2 renames that heading. Change this link to the new anchor in this task (or in Task 2 together with the rename). Add a test that checks every `#anchor` link of the whole README (the 2.1.0 part too) against the headings of the file, because the `WhatIsNew` link test checks only the 2.2.0 part (done in Task 1: the heading is now "The Conductor and Its Chat", anchor `#the-conductor-and-its-chat`; Task 2 rewrites its body)
- [x] in row 29 of the open questions of the epic, add "**Settled (plan `20261212-autopilot-story-8-release-autopilot-2-2-0.md`):** 2.2.0, as decided by the user"
- [x] update `tests/test_autopilot_release.py`: fix the docstring of `whats_new` (it names 2.1.0); add a `WhatIsNew` test that the part names each topic above by a fixed word (`design_model`, `epic_runner`, `AP change add`, `AP decide start`, `AP flow conduct`, `story worker`), has the heading `### Upgrade Notes` and the backlog file name `20261212-autopilot-adopt-a-flow-from-2-1-0.md`, and names the invocation names of both hosts and the link to `#install`. Add a test that this backlog file exists. The 2.2.0 part writes the removed agent only as "story worker agent" or as `autopilot:story-worker`
- [x] run `python3 -m unittest tests.test_autopilot_release` — must pass before Task 2

### Task 2: Rewrite the body of the autopilot README for the driver

**Files:**
- Modify: `autopilot/README.md`
- Modify: `tests/test_autopilot_setup_hosts.py`, `tests/test_autopilot_release.py`
- Delete: `docs/backlog/20261211-autopilot-readme-describes-workers.md`
- Modify: `docs/backlog/README.md` (remove its line and the line below it)

Follow the four acceptance criteria of the backlog item. Use `orchestrator.md`, `driver.md` and `preflight.md` as the source of truth. Do not invent behavior.

- [x] intro and diagram (top of the file): show the conductor. The chat starts the flow, watches `AP flow next`, shows the queue questions and the update lines, and takes the change requests. Rewrite the **Note:**
- [x] rewrite "The Orchestrator and Its Workers" (rename the heading and fix the anchors that link to it): the conductor, the decision model (`claude -p` or `codex exec`, routed at each start), the restart by the watchdog, `flow recover`, the SIMPLE and COMPLEX path rows, the parallel stories and the merge. Remove the rows of "A worker would wait", "A worker is lost" and "No subagents in the host" or rewrite them for the conductor
- [x] in "How It Works": remove `next --worker` and "the workers are subagents"; rewrite the row "Which model runs each subagent" (`AP route-agent` before each worker start) to the routing of each decision model start; keep the row "Which model runs a decision model"
- [x] clean every other worker line. Find them with `grep -n -i worker autopilot/README.md` (about 35 hits). At least these lines need a rewrite for the conductor: 50 ("The plan and run skills also work as workers of the orchestrator"), 230-234 (`next --worker`, the hand-off, lost workers), 277 ("the workers are subagents"), 283 and 290 (`flow recover` finds each lost worker), 413 (the brief to each lost worker), 421 and 436 (a network error of a worker), 505 ("A worker waits for your answer") and 603 (`waiting`: "the workers that wait for you"). Line 720 (`story worker` in the gate diagram) is Task 2's gate step. Leave only worker words in the 2.1.0 and 2.2.0 parts, and the word `--worker` where a command that still exists takes it (see the next step)
- [x] settle the rows of "Driver Commands" with `driver.md` as the source: `flow claim`, `flow release` and `flow handoff` still exist, because the backlog item `20261211-autopilot-remove-the-worker-path-code.md` is open and removes them later. Keep each row, mark it as a legacy command that no flow needs (the conductor holds its own claim `driver` and releases it itself, and it waits for its sessions, questions and CI checks itself), and name the backlog item. Do not describe them as steps of a flow. In the row of `flow recover`, drop the action `new-worker` (it is not in the action list of `recovery.md`: `finish-op`, `watch`, `resume`, `continue` and `blocked`; check with `grep -n new-worker autopilot/skills/autopilot/references/*.md autopilot/skills/autopilot/scripts/autopilot_driver/*.py` and drop it only when no code gives it). Add rows for `change add|list|show`, `decide start|wait|show` (name them as debug commands, as `driver.md` does) and `flow conduct` (done: `new-worker` stays in the `flow recover` row as "only for a flow with no conductor record", because `recover.py` still gives it and `RECOVER_ACTIONS` in `tests/test_autopilot_layout.py` requires it; the release test allows that one span)
- [x] fix the row of the Requirements table (line 772): it says `v1.7.0-windows.6+ recommended`, which conflicts with the epic gate. Write that an epic needs v1.7.0-windows.7 or newer, as in `gate.py` and `preflight.md`
- [x] in "The Gate for New Work", change the diagram line to say `conductor` in place of `story worker` (as `preflight.md` does). Update `ReadmeSetup.test_only_new_work_waits` in `tests/test_autopilot_setup_hosts.py` to check the new line
- [x] add a test in `tests/test_autopilot_release.py`: cut the README into the 2.2.0 part, the 2.1.0 part and the rest (each part from its `## ` heading to the next `## `). In the rest, the regex `\bworker\b` (case-insensitive) must match only on the lines of a short list of exact allowed lines or spans (the legacy rows of `flow claim`, `flow release`, `flow handoff`, and the `--worker LABEL` lease option if the README names it). Fail on any other hit, so "lost worker", "new-worker", "`next --worker`", "`flow handoff`" as a flow path and "A worker waits" cannot return. The rest also holds no `WORKER NEEDED`, no `AP route-agent` row for a worker start and none of the phrases "design worker", "story worker", "final worker", "SIMPLE worker". The 2.2.0 part may name the removed agent only as "story worker agent" or `autopilot:story-worker` (exact rule: every `worker` hit in that part sits in one of these two spans or in `WORKER NEEDED`). The 2.1.0 part is exempt, because it is history
- [x] `git rm` the backlog item and remove its line and its second line from `docs/backlog/README.md`. This item is in the unnumbered "Value decision open" list, so the removal needs no renumber
- [x] run `python3 -m unittest tests.test_autopilot_release tests.test_autopilot_setup_hosts` and every other test file that reads `autopilot/README.md` (find them with `grep -ln "README" tests/test_autopilot_*.py`) — must pass before Task 3 (done: also `test_autopilot_layout`, `test_autopilot_decide` and `test_autopilot_backlog` pass; the row test of `test_autopilot_layout` now reads `| A session is lost |`)

### Task 3: Check the old backlog item against the merged stories, then delete it

**Files:**
- Delete: `docs/backlog/20261207-autopilot-use-ralphex-design-step.md`
- Modify: `docs/backlog/README.md` (remove entry 4 and renumber entries 5 to 7 as 4 to 6)
- Modify: `tests/test_autopilot_release.py`

- [x] for each of the 10 acceptance criteria of the item, find the proof in the merged code, the docs and the tests (for example `sessions.py` and `designsession.py` for the start, `supervisor/prompts.py` and `patterns.py` for the draft, the review prompt and `Start the first story now?`, the result line reader, `capabilities.py` for the version check, `autopilot-design/SKILL.md`, `worker.md`, `driver.md`, `reviews.md`, `response-times.md` and `autopilot-setup` for `design_model`). Use `grep` and `python3 -m unittest tests.test_<module>` for the tests that cover each one. Write the result as a table of criterion, proof and test, and keep it where a later reader can find it: the progress notes of this plan and the text of the pull request (the final report is not a file the plan runner keeps) (done: the table of criterion, proof and test is in the progress notes of this plan; all 10 criteria checked, the tests pass)
- [x] if a criterion is not met, do not guess. Fix it only when it is a small issue of text inside this scope. Otherwise record one new backlog item for it (one file, one line in the README) and keep going. Criterion 2 (the fallback for an older runner) is superseded by the epic gate: record that, and do not build it (done: no criterion is open; criterion 2 is superseded by the epic gate `epic_runner` in `gate.py`, so nothing was built and no backlog item was needed)
- [x] `git rm` the item and remove its README line (entry 4); renumber the list so it stays 1 to 6. The renumber covers only the numbered list. Task 2 already removed a line of the unnumbered "Value decision open" list: do not touch that list here (done: entry 4 removed, entries 5 to 7 are now 4 to 6; the unnumbered list is untouched)
- [x] check the names of the four small items against `git log --diff-filter=D --name-only --format= -- docs/backlog` (the guess of their names is not enough). The real names are `20261206-autopilot-false-failed-update.md`, `20261206-autopilot-router-warning-reason.md`, `20261207-autopilot-held-prompt-timers.md` and `20261209-autopilot-missing-text-file-traceback.md` (done: the four names match the deleted files in `git log`)
- [x] add a test in `tests/test_autopilot_release.py` that `docs/backlog/` holds no file of the five items of this epic and that the README has no line for them. Use the full file names: `20261207-autopilot-use-ralphex-design-step.md` and the four names above. Do not match by a name part, so the open item `20261209-autopilot-agent-error-line-false-update.md` can never match (done: `EPIC_BACKLOG_ITEMS`, with tests for the folder, the README, the similar open item and the numbering)
- [x] run `python3 -m unittest tests.test_autopilot_release` and `python3 -m unittest tests.test_autopilot_backlog` — must pass before Task 4 (done: 71 tests pass)

### Task 4: Verify acceptance criteria

- [x] run `python3 scripts/validate_plugins.py` again (Task 1 ran it after the version bump; this is the final check after the README rewrite) (done: "Validated 4 plugins and 12 shared skills for both hosts.")
- [x] run `claude plugin validate ./autopilot` and `claude plugin validate .` again (use `CLAUDE_CONFIG_DIR` set to a new `mktemp -d` folder so the real config is not read). For the Codex check, set `CODEX_HOME` to a new `mktemp -d` folder, first run `codex plugin marketplace add <path of this repository>` in that home, and then run `codex plugin list --available --json` and check that autopilot shows version 2.2.0. An empty home has no marketplace, so the list alone shows nothing. If the `marketplace add` command is not available, drop this check and rely on `scripts/validate_plugins.py` (done: both Claude validations pass; the only warning is `ICON_MISSING`, which does not change the result. Codex lists `autopilot@svtlv-cc-stuff` with version 2.2.0)
- [x] run `python3 scripts/run_tests.py` (the unit run); it must pass with no failure (done: 3786 tests in 73 files, 1 skipped (Windows only), 0 failed runs)
- [x] grep that no `2.1.0` is left as a version of the plugin (the manifests, the five `SKILL.md` files, the root README row); only the part "What Is New in 2.1.0", the upgrade notes, and tests of other things may name it (done: both manifests and all five `SKILL.md` files say 2.2.0; the root README row says 2.2.0; `2.1.0` stays only in the 2.1.0 part, the 2.2.0 upgrade notes and two driver texts that name the old release as the one that started a flow)
- [x] check that `docs/backlog/` holds no file of the five items, that `docs/backlog/README.md` links only files that exist, and that `autopilot/README.md` names the new commands and the upgrade notes for both hosts (done: none of the five items is left, and the README has no line for them. One link was broken: the plan of Autopilot 2.0.0 moved to `docs/plans/completed/`. The link now points there. The README names `AP flow conduct`, `AP decide start|wait|show`, `AP change add|list|show`, `AP design create|review`, `design_model`, `epic_runner` and `### Upgrade Notes`, with the names for both hosts)
- [x] run `git status` and check that no file outside the plan scope changed (no state folder, no flow file, no other worktree) (done: the tree was clean before this task; this task changes only the plan file and `docs/backlog/README.md`)

### Task 5: Update documentation

- [x] check `AGENTS.md` and `CLAUDE.md`: no internal pattern changed, so make no edit (the Reports rule, the Worker guard rule and the layout rules are not touched by this story) (done: no edit; no internal pattern changed)
- [x] check that the root `README.md` text for autopilot (the section "autopilot" and the "Requires" line) matches the README of the plugin; fix a small mismatch now. The table row and line 58 are Task 1 work: here only confirm that no worker word is left and that the runner version text matches v1.7.0-windows.7 for an epic (done: the root section has no worker word; the "Requires" line had no runner version for an epic, so it now says "an epic needs v1.7.0-windows.7 or newer"; two tests in `tests/test_autopilot_release.py` check both)
- [x] do not move this plan to `docs/plans/completed/` by hand; the plan runner does it (done: the plan stays in `docs/plans/`)

## Post-Completion
- The epic table row of Story 8 and the move of the finished epic to `docs/designs/completed/` belong to the conductor of the flow (`design merge`, `design publish`). Do not edit them in this plan.
- After the merge, install autopilot 2.2.0 in a new temporary `CLAUDE_CONFIG_DIR` and `CODEX_HOME`. First add the marketplace of the repository to each home (`claude plugin marketplace add <path>` and `codex plugin marketplace add <path>`), because an empty home has none. Then check that each host lists all five skills (manual check, as in Story 19 of the 2.1.0 epic).
