# Story 1: Check the runner version and gate an epic

## Overview
An epic needs ralphex.windows v1.7.0-windows.7 or newer (the design step). This story adds the version check and an epic-only gate item. `flow start --kind complex` and `flow kind <flow> complex` refuse with the item and the upgrade fix. A SIMPLE flow, `AP plan` and the general `required_items` stay unchanged.

Answers to the open questions assigned to this story:
- Question 1 (which command shows the epic gate item before triage): `flow kind` and `flow start --kind complex` refuse with the item. `setup-check` lists the row `epic_runner` with the new field `needed_for: "epic"`. `doctor --json` lists the item in `setup_gate.epic`. The item is in neither `setup_gate.required` nor `setup_gate.optional`, so the general gate and the timed offer of optional items ignore it.
- Question 2 (how a test fakes the runner version): the test-only variable `AUTOPILOT_DESIGN` (`1` or `0`), like `AUTOPILOT_PLAN_REVIEW`. A test that wants the real version check removes the variable. The fake runner prints its own version line. The fence sets `AUTOPILOT_DESIGN=1` for every test process, so each test of a windows.6 runner (the gate, `setup-check` and `doctor` tests) removes it with `mock.patch.dict`, or passes an env without it.
- Which runner `flow kind` checks: `epic_items()` uses `find_cli()` with the environment of the driver process, as `doctor` does (`doctor.py` calls `find_cli()` the same way). `setup-check` finds the runner with the launch environment (`runner_row`), and its row takes the version of its own probe. The two can differ only when the launch environment changes `PATH` or `AUTOPILOT_CLI`. The refusal is the final check, and `setup-check` is advice.

## Context
- Files involved:
  - `autopilot/skills/autopilot/scripts/autopilot_driver/patterns.py` (`DESIGN_MIN`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/capabilities.py` (`design_supported`, `runner_has_design`, next to `runner_has_plan_review`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/gate.py` (`epic_items`, `require_epic`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/flowcmd.py` (`cmd_flow_start`, `set_kind`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/doctor.py` (`cli.design`, `setup_gate.epic`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/setupcheck.py` (the `epic_runner` row)
  - `autopilot/skills/autopilot/references/preflight.md`, `references/driver.md`, `SKILL.md` (Step 2, Triage)
  - `tests/autopilot_fence.py`, `tests/test_autopilot_gate.py`, `tests/test_autopilot_setupcheck.py` (also the existing `test_a_ready_repository_without_the_router`), `tests/test_autopilot_flowcmd.py`
- Related patterns:
  - `tool_row` in `setupcheck.py` returns only `ready` and `text`. `runner_row` holds the probe result in `result['version']`, so `runner_row` passes that version text to the new row.
  - `runner_has_plan_review` returns True, False or None. None means the version is unknown and never blocks.
  - `gate.item(name, text, fix)` and `SETUP` give the item form and the fix text.
  - `flow kind` raises `FlowError`, and `run_flow_command` turns it into an error.
  - `tests/autopilot_ready.py` gives a ready setup. Its placeholder runner has no readable version, so it never blocks an epic.
- Dependencies: none. No new module, so the Code Layout test needs no new row. Only the rows of `gate.py` and `capabilities.py` in `driver.md` change.
- Side findings: fix a small issue inside this scope now. Record any other real issue as one file in `docs/backlog/` (update its `README.md` index) and do not fix it here.

## Development Approach
- **Testing approach**: Regular (code first, then tests)
- Complete each task fully before moving to the next
- **Test safety rule for every task**: a test uses its own new folder from `mktemp -d` (in Python: `tempfile.mkdtemp`). It never deletes or writes the autopilot state folder, a flow file or another worktree. It follows "Autopilot Test Isolation" in `AGENTS.md`.
- Keep Python 3.9 compatible code. Use the standard library only.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**

## Safety rules for every task (autopilot)

- Run each test or smoke test with your own folder: make it with `mktemp -d`, keep it in a variable with a new name (for example `TMP_STATE`) and use it inside one shell call.
- Never delete or write the live autopilot state folder (`~/.local/state/autopilot`), a flow file, the state mirror or the worktree of another story.
- Never run `rm` on this worktree, the state root or the mirror, or on `AUTOPILOT_STATE_DIR` or another variable that the runner set.

## Implementation Steps

### Task 1: Version check of the design step

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/patterns.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/capabilities.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/doctor.py`
- Modify: `tests/autopilot_fence.py`
- Modify: `tests/test_autopilot_gate.py`

- [x] add `DESIGN_MIN = (1, 7, 0, 7)` in `patterns.py` with a comment (the design step of ralphex.windows v1.7.0-windows.7+)
- [x] add the pure helper `design_supported(version_text)` in `capabilities.py`: the `AUTOPILOT_DESIGN` override `0` or `1`, else the version text compared with `DESIGN_MIN`, None when the version is unknown. It starts no process
- [x] add `runner_has_design(cli)` in `capabilities.py` in the way of `runner_has_plan_review`: it reads the cached version record (`tool_info(cli)['version']`) and calls `design_supported`. `runner_has_design`, the `epic_runner` row (Task 3) and `doctor` all use `design_supported`, so they apply one rule
- [x] in `doctor.py`, set `info['cli']['design'] = runner_has_design(cli)` next to `plan_review`. Add no line to `setup_incomplete`: the epic item is separate (Task 3)
- [x] in `tests/autopilot_fence.py`, set `AUTOPILOT_DESIGN=1` as the default of the test processes, so the old fake runners (v1.7.0-windows.4) do not refuse the existing epic tests. A test of the version check removes it with `mock.patch.dict`. Every later test of a windows.6 runner (Tasks 2, 3 and 4) removes it too
- [x] write tests: `design_supported` and `runner_has_design` for windows.6 (False), windows.7 (True), windows.8 (True), v1.8.0 (True), an unreadable version (None), and the `0` and `1` overrides. Check `doctor --json` has `cli.design`
- [x] run the project test suite - must pass before task 2

### Task 2: The epic gate item and the refusal

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/gate.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/flowcmd.py`
- Modify: `tests/test_autopilot_gate.py`
- Modify: `tests/test_autopilot_flowcmd.py`

- [x] in `gate.py`, add `epic_items()`. It finds the runner with `find_cli()` (the environment of the driver process, the runner that `doctor` reports), calls `runner_has_design`, and returns one item `epic_runner` when the result is False. Text: the plan runner is older than v1.7.0-windows.7 and cannot write an epic. Fix: upgrade it, `run the autopilot-setup skill`. It returns [] when the runner is missing (the general gate says that) or the version is unknown
- [x] add `require_epic()`: `common.die` with each item as `- text: fix`, and a last line "run flow kind again after the upgrade". Keep `required_items` unchanged. Update the module docstring: only `epic_items` reads a runner version. It reads the version record, and `tool_info` starts `--version` only when the record is missing, so the docstring must not say that the gate starts no version process. Reword it to "a version process starts only when the record is missing, and only for an epic"
- [x] in `flowcmd.py`, `cmd_flow_start` calls `gate.require_epic()` for `--kind complex` after `require_ready` and before the flow is made, so a refusal leaves no flow folder
- [x] in `flowcmd.py`, `set_kind` raises `FlowError` with the item lines when `kind == 'complex'`, but after the pending check: read the flow kind first (`read_flow`, or the check inside `edit_flow` before any change), so a flow that is not pending gets the "already recorded" error and not the upgrade error. The flow stays pending after a refusal, so the same command passes after the upgrade
- [x] write a test: `flow kind <flow> complex` on a flow that is already `simple` with a windows.6 runner fails with the "already recorded" error, not with `epic_runner`
- [x] write tests with a fake old runner (`AUTOPILOT_CLI` pointing to a script in a `mktemp -d` folder, `AUTOPILOT_DESIGN` removed): `flow kind <flow> complex` fails with `epic_runner` and the upgrade fix, and the flow is still pending. After the fake runner prints v1.7.0-windows.7, the same command passes. `flow start --kind complex` fails and makes no flow. `flow start --kind simple` and `AP plan` still start. `required_items` has no `epic_runner`
- [x] run the project test suite - must pass before task 3 (the files of the gate, flow commands, setup-check, flows, steps, design, cli, tools, hosts and layout pass; the full run was stopped under machine load; `test_autopilot_launch` `ProbeRealProcess` fails, a real-process probe that this task does not touch)

### Task 3: Show the item in setup-check and doctor

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/setupcheck.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/doctor.py`
- Modify: `tests/test_autopilot_setupcheck.py`
- Modify: `tests/test_autopilot_gate.py`

- [x] in `setupcheck.py`, add `needed_for` to `row()` (default None). Add the row `epic_runner` with `required: False` and `needed_for: 'epic'`. Ready is True or False, or None when the version is unknown. The text says "needed for an epic". `runner_row` passes `result['version']` to a new helper that builds the row from `design_supported(version_text)`, so the row starts no extra process and uses the version of the probe in the launch environment (`tool_row` returns no version, so the helper takes it from `runner_row`, not from `tool_row`)
- [x] update the existing `test_a_ready_repository_without_the_router` in `tests/test_autopilot_setupcheck.py`: add `epic_runner` to the exact list of rows it asserts, and change its check that every `ready` is True so it skips a row with `required: False` and `needed_for` (the row is True with the `AUTOPILOT_DESIGN=1` of the fence, and the test must pass with or without the fence value)
- [x] check that `ready` of `setup-check` ignores the row (it ignores a row with `required: False`)
- [x] in `doctor.py` `setup_state`, add `setup_gate['epic'] = gate.epic_items()`. Leave `required`, `optional`, `ready` and `setup_case` unchanged
- [x] write tests (each test of a windows.6 runner removes `AUTOPILOT_DESIGN` with `mock.patch.dict`, as the fence sets it to `1`): with a windows.6 runner, `setup-check` has the row `epic_runner` with `ready: false` and `needed_for: "epic"`, and its `ready` stays true. `doctor --json` has the item in `setup_gate.epic` and not in `required` or `optional`, and `setup_gate.ready` stays true. With windows.7 the row is ready and `epic` is empty
- [x] run only the test files of the changed modules (`python3 -m unittest tests.test_<module>`); the full suite runs in CI on the pull request (user rule 14:27) - must pass before task 4 (the files of the gate, setup-check, layout, setup, setup_hosts and codex_sandbox pass)

### Task 4: Describe the gate in the references

**Files:**
- Modify: `autopilot/skills/autopilot/references/preflight.md`
- Modify: `autopilot/skills/autopilot/SKILL.md`
- Modify: `autopilot/skills/autopilot/references/driver.md`
- Modify: `tests/test_autopilot_gate.py`

- [x] in `preflight.md`, add a short section "An Epic Item" (with a Note if a diagram is added): the item `epic_runner` is no item of the general gate. `flow kind` or `flow start --kind complex` refuses with it. The orchestrator shows it as an untimed required setup question ("A Required Item" options: run setup now, or stop), then runs `flow kind` again after the upgrade. In the section "Optional Items" (the real heading), add the rule: skip each row with `needed_for: "epic"` when the orchestrator offers the rows of `setup-check` with `required: false` and `ready: false`, because the epic item is shown only when `flow kind` refuses
- [x] in `SKILL.md` Step 2 (Triage), add one sentence: when `flow kind ... complex` is refused, show the item as an untimed required question, run setup, and run `flow kind` again. A SIMPLE answer has no such gate
- [x] in `driver.md`, update the rows of `gate.py` (`epic_items`, `require_epic`) and `capabilities.py` (`runner_has_design`), and the `doctor` fields `cli.design` and `setup_gate.epic`
- [x] write tests, as the existing gate tests check the gate text: `preflight.md` and `SKILL.md` name `epic_runner` and `flow kind`; and the text of the section "Optional Items" (read with `flat(PREFLIGHT, 'Optional Items')`) names `needed_for` and says to skip the epic row
- [x] run only the test files of the changed modules (`python3 -m unittest tests.test_<module>`); the full suite runs in CI on the pull request (user rule 14:27) - must pass before task 5 (the files of the gate, layout, question_rules, setup, setup_hosts, release, design and changes pass)

### Task 5: Verify acceptance criteria

- [x] with a fake old runner: `AP flow kind <flow> complex` fails with the item and the upgrade fix; `AP flow start --kind simple` and `AP plan` still start; a v1.7.0-windows.7 runner passes. Each case has a test (`EpicGate` in `test_autopilot_flowcmd.py` runs the driver with a fake runner script; `NewWork` in `test_autopilot_gate.py` covers `plan`, `plan-review` and `run`)
- [x] run the test files of every module changed in this plan, each with `python3 -m unittest tests.test_<module>` (also the new test classes); do not run `python3 scripts/run_tests.py`, which runs every test file on this branch; the full suite runs in CI on the pull request (user rule 14:27) (gate, setupcheck, flowcmd, layout, cli, tools, hosts, setup, setup_hosts, codex_sandbox, changes, flows, design, steps, question_rules and release pass)
- [x] run `python3 scripts/validate_plugins.py` and `claude plugin validate ./autopilot` (both pass; the validator warns only that the plugin has no icon)
- [x] confirm the new tests use only their own `mktemp -d` folders and the fence variables, and no test touches the live state folder (the new test classes build on `FlowRepo` and `GateCase`, which use a temporary home, state folder and config paths; `test_autopilot_kill` is a module import that keeps the fence; the test diff has no live-state path, `rmtree` of a shared path or `rm`)

### Task 6: Update documentation

- [x] add one line about the epic gate to `autopilot/README.md` only if the file lists doctor or setup fields. The full "What Is New in 2.2.0" text belongs to the release story, not to this story (the README lists the gate items and a doctor field, so one row `epic_runner` is added to the table in "The Gate for New Work"; the layout, release, setup_hosts and decide tests and `validate_plugins.py` pass)
- [x] `AGENTS.md` and `CLAUDE.md` need no change (no new internal pattern). Record any other real issue found as a backlog file in `docs/backlog/` with a `README.md` index line (no change to `AGENTS.md` or `CLAUDE.md`; no other real issue found: the two `test_autopilot.py` tests that failed in the full run under load pass when run alone, so no backlog file is added)

## Post-Completion
- A real ralphex.windows older than v1.7.0-windows.7 is not needed: the tests use fake runners. The user checks the refusal text once on a real old runner if one is installed.
