# Release autopilot 2.1.0 (Story 19)

## Overview

Release autopilot 2.1.0, Story 19 of the epic `docs/designs/completed/20261206-autopilot-limit-recovery.md`. The work has four parts. First, set version 2.1.0 everywhere the plugin names its current version. Second, add a "What Is New in 2.1.0" part to `autopilot/README.md` that names only real features and commands. Third, check the install from both marketplaces in temp folders. Fourth, check the backlog and the config template, then run all acceptance commands.

No new config section, key or setup question is added. No git tag and no GitHub release is made. The epic file is not edited: the driver (design merge) sets the Story 19 state.

## Context

- Version places (all still 2.0.0): `autopilot/.claude-plugin/plugin.json`, `autopilot/.codex-plugin/plugin.json`, the `metadata.version` line of the five SKILL.md files (autopilot, autopilot-design, autopilot-plan, autopilot-run, autopilot-setup), and the autopilot row of the root `README.md` table.
- Both marketplace registries (`.claude-plugin/marketplace.json`, `.agents/plugins/marketplace.json`) hold no version, so they need no change.
- Keep these historical or fixture mentions of 2.0.0: "Autopilot 2.0.0 reached the default branch" in `docs/backlog/README.md`, "(Autopilot 2.0.0)" in `docs/backlog/20261206-autopilot-lock-stale-hook-names.md`, `docs/plans/` history, and the sample values in `tests/test_autopilot_watchdog_job.py`, `tests/test_autopilot_changes.py` and `tests/test_autopilot.py`. Check each one again before leaving it.
- `tests/test_autopilot_release.py` already exists. Its Release class checks: manifests share the version, every skill version equals the manifest version, the root README row shows the version, the READMEs name every skill for both hosts, and the keywords. Do not duplicate these. Add only new checks to this file.
- Existing guards that the new tests must not repeat: `scripts/validate_plugins.py` checks the registry paths and the manifests; `tests/test_autopilot_layout.py` (line 1272) checks that every relative link in docs/backlog resolves.
- `autopilot/README.md` has no "What Is New" part yet. It already documents the features in "How It Works", "Setup", "Install" and the driver commands. The new part is a short summary that links to these parts.
- The merged story plans are in `docs/plans/completed/`. Read them and `autopilot_driver/cli.py` to name the real new commands. Do not invent features.
- Backlog: the 14 scope items are the 17 items that existed when the epic was written, minus the 3 partner and Jev items. They should already be absent from `docs/backlog/`. Items that stories of this flow added stay: delete and fix none of them.
- Config template: `autopilot_template()` in `autopilot/skills/autopilot/scripts/autopilot_driver/templates.py` should write only `[timeouts]`.
- Test isolation: `tests/autopilot_fence.py` and `tests/temp_home.py` isolate the tests (temporary HOME, no Orca, mirror off, watchdog off). Import the fence in each test module, as the existing file does.
- Dependencies: Story 18 is merged. The claude and codex CLIs are installed on this machine.

## Development Approach

- **Testing approach**: Regular (code first, then tests)
- Complete each task fully before moving to the next
- Tests never touch `/Users/svtlv/.local/state/autopilot`, the real `~/.claude`, `~/.codex` or `~/.config`, and never read or print credentials
- Run the full suite (about 27 minutes) only in the final acceptance task, in the background (a foreground call stops at 10 minutes). In other tasks run only the test files named in the task.
- Add every new test to the existing `tests/test_autopilot_release.py`. Read the file first and add only checks that no existing test makes.
- One-time release checks (the install check, the closed backlog names, the three kept partner and Jev items) get no test. A test of them would fail when a later plan fixes an item, and a list of old closed names is not a rule of the code. Record their result in the progress notes.
- **CRITICAL: every task MUST include new/updated tests**, except a task that only does a one-time check (Task 3 adds a file-only test; Task 4 adds tests for the rules that stay true)
- **CRITICAL: all tests must pass before starting next task**

## Implementation Steps

### Task 1: Set version 2.1.0

**Files:**
- Modify: `autopilot/.claude-plugin/plugin.json`
- Modify: `autopilot/.codex-plugin/plugin.json`
- Modify: `autopilot/skills/autopilot/SKILL.md`
- Modify: `autopilot/skills/autopilot-design/SKILL.md`
- Modify: `autopilot/skills/autopilot-plan/SKILL.md`
- Modify: `autopilot/skills/autopilot-run/SKILL.md`
- Modify: `autopilot/skills/autopilot-setup/SKILL.md`
- Modify: `README.md`
- Modify: `tests/test_autopilot_release.py`

- [x] change "version" to 2.1.0 in both plugin.json files
- [x] change `metadata.version` to "2.1.0" in the five SKILL.md files
- [x] change the autopilot row of the plugin table in `README.md` to 2.1.0
- [x] search the repository for other current-version mentions of 2.0.0 (`grep -rn "2\.0\.0"`, outside .git and .ralphex); change a real current-version mention and keep the historical ones listed in Context Result: only the root README row was a real mention; the rest are historical or fixtures.
- [x] the existing Release tests already prove that manifests, skills and the root README row share one version. Add no pinned "2.1.0" test: it would fail at the next release. The version change itself is the proof; the other checks in this task are enough.
- [x] because the task adds no test, the existing tests are the check: they must pass with the new version (this task is the exception to the rule that each task adds a test) Result: the existing tests pass with 2.1.0.
- [x] run `python3 -m unittest tests.test_autopilot_release tests.test_autopilot_layout` and `python3 scripts/validate_plugins.py` - must pass before task 2

### Task 2: Add "What Is New in 2.1.0" to autopilot/README.md

**Files:**
- Modify: `autopilot/README.md`
- Modify: `tests/test_autopilot_release.py`

- [x] read `docs/plans/completed/` (the plans of the merged stories) and the README parts named in Context, so each item below matches the real code
- [x] read `autopilot_driver/cli.py` and the modules that add parsers to it (`setupcli`, `waitcli`, `flowdone`), and list the real command names, including the nested ones; add no command that the driver does not have
- [x] add a "## What Is New in 2.1.0" part after the "Skills" part, in ASD-STE100 style, with short sentences, a table and one short Note
- [x] cover: the limit recovery path for Claude Code and Codex (wake-up at the reset, exact resume of every autopilot process, state mirror and `flow rebuild`); the watchdog; the account check and switch; the ralphex session resume support; the visible plain-text questions with notifications; the clear setup of Story 20; the lost network wait and the safety deadline for queued prompts; the new commands (named only after the check against cli.py)
- [x] link each item to the README part that explains it; add no config key (the config stays `[timeouts]` only)
- [x] the "Install" part of the README (about lines 751-766) has no update commands and no start commands. Add the update commands for both hosts. First run `claude plugin marketplace update --help`, `claude plugin update --help` and `codex plugin marketplace upgrade --help`, and write only commands that these help texts confirm (expected: `claude plugin marketplace update`, `claude plugin update`, `codex plugin marketplace upgrade`). The start commands exist only in the "Skills" table: link to that table from "Install" instead of copying them. Keep the manual install for other hosts.
- [x] add tests to `tests/test_autopilot_release.py`: the README has the "What Is New in 2.1.0" heading; the part names 2.1.0; every command named in that part exists in the driver (the test calls `cli.build_parser()` and walks the nested subparsers; `build_parser` takes parsers from `setupcli.add_parsers`, `waitcli.add_parsers` and `flowdone.add_parsers` too, and many commands are nested, such as `flow rebuild`, `flow wake` and `watchdog status`; or the test reads `--help` of each level in the isolated environment of the fence); every relative link in that part resolves
- [x] run `python3 -m unittest tests.test_autopilot_release tests.test_autopilot_layout` - must pass before task 3

### Task 3: Check the install from both marketplaces in temp folders

**Files:**
- Modify: `tests/test_autopilot_release.py`
- Record the evidence in the progress notes of this plan (no repository file)

- [x] the temp folder is the only place that a host CLI may write. In each shell call, create it with `mktemp -d` and run `export CLAUDE_CONFIG_DIR=<temp>` (or `export CODEX_HOME=<temp>`) in the SAME call, before every host command. Never rely on a variable from an earlier call. Result: each call made its own `mktemp -d` and exported the variable in the same call.
- [x] Claude Code, one shell call: export `CLAUDE_CONFIG_DIR`, then `claude plugin marketplace add <this repository folder>` (the local marketplace shows the 2.1.0 files, not the published master), `claude plugin install autopilot@svtlv-cc-stuff`, `claude plugin list` Result: marketplace add, install and list worked without a login; `claude plugin list` shows autopilot@svtlv-cc-stuff Version 2.1.0, read from this repository.
- [x] Codex, one shell call: export `CODEX_HOME`, then `codex plugin marketplace add <this repository folder>`, `codex plugin add autopilot@svtlv-cc-stuff`, `codex plugin list` Result: marketplace add, plugin add and list worked without a login; `codex plugin list` shows autopilot@svtlv-cc-stuff installed, enabled, 2.1.0.
- [x] never run a host command against the real `~/.claude` or `~/.codex`; never log in; never read or print a credential file Result: kept; no login, no credential file read.
- [x] confirm that each host lists autopilot in version 2.1.0 and that the installed folder holds all five skills (autopilot, autopilot-design, autopilot-plan, autopilot-run, autopilot-setup) Result: both hosts list 2.1.0; each installed cache folder (.../autopilot/2.1.0/skills/) holds autopilot, autopilot-design, autopilot-plan, autopilot-run and autopilot-setup.
- [x] when a host CLI cannot install without a login in the temp folder, do not log in; record the exact command, its error text and what else was checked (for example `claude plugin validate ./autopilot` and `codex plugin list --available --json` against the temp folder) in the progress notes (not needed - both installs worked without a login)
- [x] remove only the temp folders that this task made, with a check that each path starts with the `mktemp` base folder and is not a home folder Result: both temp folders removed after a check that each path starts with the mktemp base folder.
- [x] add a test to `tests/test_autopilot_release.py` that reads files only: the plugin source folder of each registry entry for autopilot exists and holds one `skills/<name>/SKILL.md` for each of the five skills, and the Codex manifest declares `skills: "./skills/"`. Do not repeat the path checks of `scripts/validate_plugins.py`. Result: added class InstallSource (3 tests).
- [x] run `python3 -m unittest tests.test_autopilot_release` - must pass before task 4 Result: 12 tests pass.

### Task 4: Check the backlog and the config template

**Files:**
- Modify: `tests/test_autopilot_release.py`
- Modify (only when a check fails): `docs/backlog/README.md`, `autopilot/skills/autopilot-setup/references/config-recipes.md`, `autopilot/skills/autopilot/scripts/autopilot_driver/templates.py`

- [x] one-time check: each of the 14 scope items is absent from docs/backlog/ (all `.md`): 20261201-autopilot-agrouter-subagent-model-routing, 20261202-autopilot-design-source-file-cleanup, 20261202-autopilot-flow-prompt-safety-deadline, 20261202-autopilot-review-test-gaps, 20261202-autopilot-stale-story-branch-reuse, 20261202-autopilot-stop-after-task-before-commit, 20261202-autopilot-supervisor-dies-with-chat, 20261202-autopilot-task-line-after-all-done, 20261203-autopilot-account-switch-stalls-flow, 20261203-autopilot-codex-wrapper-resume, 20261203-autopilot-ready-pr-after-stopped-run, 20261203-autopilot-windows-powershell-module-path, 20261203-autopilot-windows-runner-console-window, 20261204-autopilot-flow-no-auto-continue-after-limit Result: all 14 items are absent from docs/backlog/.
- [x] one-time check: the three partner and Jev items (20261201-autopilot-jev-flow-decisions, 20261201-autopilot-partner-flow-expert, 20261201-partner-background-mode) are still present Result: all 3 items are still present.
- [x] record the result of both one-time checks in the progress notes; add NO test for them Result: both results are in this plan; no test added for them.
- [x] keep every item that a story of this flow added; delete and fix none of them Result: kept; no item deleted or fixed (46 items exist: 3 partner and Jev items plus items that stories of this flow added).
- [x] check that every item file other than README.md has a link in `docs/backlog/README.md`; the link-resolves direction is already tested in `tests/test_autopilot_layout.py`, so do not test it again; fix only a real mismatch, with the smallest change Result: all 46 item files have a link in docs/backlog/README.md; no change needed.
- [x] check by reading that `autopilot_template()` writes only the `[timeouts]` section and that `config-recipes.md` names `[timeouts]` as the only autopilot section; fix a real mismatch with the smallest change; add NO test of the config-recipes.md text Result: autopilot_template() writes only [timeouts]; config-recipes.md names [timeouts] only as the autopilot setting (lines 30 and 44); no change needed.
- [x] add tests to `tests/test_autopilot_release.py`: each backlog item file has a line in the README; `templates.autopilot_template()` has exactly one section header, `[timeouts]` (use `templates.parse_template` as `tests/test_autopilot_changes.py` does) Result: added class BacklogAndConfig (2 tests) to tests/test_autopilot_release.py.
- [x] record any other real issue found as a new file in docs/backlog/ (with a line in its README) and do not fix it here Result: no other real issue found.
- [x] run `python3 -m unittest tests.test_autopilot_release tests.test_autopilot_layout` - must pass before task 5. The `BacklogLinks` class of `tests.test_autopilot_layout` is the real guard of `docs/backlog/`; `tests.test_autopilot_backlog` tests only the driver module `backlog` and is not needed here. Result: 93 tests pass (test_autopilot_release and test_autopilot_layout); validate_plugins.py passes.

### Task 5: Verify acceptance criteria

- [x] run `python3 scripts/validate_plugins.py` Result: passed (4 plugins, 12 shared skills).
- [x] run `claude plugin validate ./autopilot` and `claude plugin validate .` Result: both passed (only an icon warning for the plugin directory, no failure).
- [x] a foreground shell call stops at 10 minutes (600000 ms), and the suite needs about 27 minutes. So never run the full suite in the foreground. Run each full run with `run_in_background` and a timeout of 5400000 ms, then wait for the end notification (or poll the log file with a Monitor until-loop). Write the output to a log file in the scratchpad folder. Result: followed; both full runs used run_in_background with a 5400000 ms cap and a log file in the scratchpad.
- [x] first run `python3 scripts/run_tests.py` in the background: this is the CI command, it runs the test files in parallel and prints the full log of each failed file. It must pass with version 2.1.0. Result: passed, 3806 tests in 68 files, 1 skipped (Windows-only), 0 failed runs, 671 s.
- [x] then run `python3 -m unittest discover -s tests` in the background with the same cap, because the epic Done-when names it. Do not override HOME, CODEX_HOME or any other config variable: `tests/autopilot_fence.py` and `tests/temp_home.py` isolate the tests. Result: passed, 3806 tests in 1870 s, OK (skipped=1); no config variable overridden.
- [x] when a test fails only under load or in the background (for example an ignored SIGINT), run its test file alone first (under 10 minutes, so a foreground call is fine), then search for the cause Result: not needed - no test failed.
- [x] confirm that `git status` shows no stray file, no tag was made and no release was made Result: git status clean; no tag exists on HEAD and no release was made.
- [x] confirm that the real `~/.claude`, `~/.codex` and `/Users/svtlv/.local/state/autopilot` were not changed by this plan (the temp folders of Task 3 are removed) Result: no test or step of this plan wrote there (the tests use the fence and a temporary HOME). The mtimes of ~/.claude.json and ~/.codex logs/models cache changed during the run; the running host sessions write there, not this plan. The state folder holds flows, sessions and updates.json.

### Task 6: Update documentation

- [x] do not edit the epic `docs/designs/completed/20261206-autopilot-limit-recovery.md`: the driver (design merge) sets the Story 19 state and owns the steps table; `design publish` moves the epic to `docs/designs/completed/` Result: the epic is untouched; no commit of this plan changes it.
- [x] update AGENTS.md only if a new internal rule came out of this work (expected: none) Result: no new internal rule came out of this work; AGENTS.md is unchanged.
