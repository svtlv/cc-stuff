# Autopilot Story 2: Start the design sessions of the runner

## Overview
Add two driver commands: `AP design create --desc "<task>" --flow <flow>` and `AP design review <epic-file> --flow <flow>`. They start `ralphex --no-color --design "<task>"` and `ralphex --no-color --design-review <epic-file>` as supervised sessions of kind `plan`. The `mode` of the session is `design` or `design-review`. The commands refuse a runner with no design step and refuse a second active session of the same target. The plan also adds the model key `design_model` everywhere the driver knows `plan_model`, and makes `flow recover` name a lost design session with its resume command.

Settled open questions of the epic (the final task records both answers in the epic table):
- Question 3 (kind or new kind): the kind stays `plan`. The new field `mode` is `design` or `design-review`, as `plan-review` already uses `mode: review`. Every reader of a plan session (supervisor, resume, recovery, watchdog) then works at once.
- Question 4 (review of an edited file): yes. `design review <file>` runs for any existing file that the user names, also a file the user edited after a no. The command reads no approval record. The driver never starts `design review` on its own.

Decisions of this plan:
- `--flow` is required for both commands (a design belongs to a flow). `design create` also takes `--max-restarts` (default 2) and `--no-context`, as `plan` does.
- `design_model` follows the runner help text: "design creation and design review; falls back to `--plan-model`, then `--task-model`". Every step of a session with mode `design` or `design-review` uses this chain. The ralphex binary prints the headers `plan iteration N` and `plan review round N` for these sessions, so the phase names stay as they are. This is an assumption: the binary holds the strings `plan iteration %d` and `plan review round %d`, but no real log confirms them for design sessions. Task 4 records a backlog item to check it against a real log in Story 3.
- A design session does not get `plan_file` in `state.json`. Story 3 saves the epic path.
- A new field `mode` is added to the entries of `AP list` and to the start result.

## Context
- Files involved:
  - `autopilot/skills/autopilot/scripts/autopilot_driver/`: `sessions.py` (`new_command`, `launch_session`, `list_sessions`, `session_result`, `cmd_plan`, `cmd_plan_review`), `cli.py` (the `design` sub-parsers), `events.py`, `ini.py`, `resumematch.py`, `capabilities.py`, `doctor.py`, `recover.py`, `supervisor/core.py`, `report.py`
  - `autopilot/skills/autopilot/references/driver.md` (command table, session record), `autopilot/README.md`, `docs/designs/completed/20261209-autopilot-ralphex-design-step.md` (open question rows 3 and 4)
  - Tests: `tests/test_autopilot.py` (fake runner, integration), `tests/test_autopilot_resume.py` (integration), `tests/test_autopilot_recover.py` (integration), `tests/test_autopilot_cli.py`, `tests/test_autopilot_resume_match.py`, `tests/test_autopilot_setup_hosts.py`; a new unit file `tests/test_autopilot_design_session.py`
- Related patterns: `cmd_plan_review` (an explicit file, `mode: review`), `plan_prompt` (context block), `runner_has_design` and the gate item `epic_runner` from Story 1, the test-only variable `AUTOPILOT_DESIGN=0|1`, the `plan_model` handling in `events.step_pins`
- Dependencies: Story 1 is merged. The installed runner is ralphex.windows v1.7.0-windows.8. No change to ralphex or agrouter.

## Development Approach
- **Testing approach**: Regular (code first, then tests in the same task)
- Complete each task fully before the next one
- **CRITICAL: every task MUST include new or updated tests**
- **CRITICAL: all tests of the changed modules must pass before the next task**
- **Test isolation rule for every task:** a test uses its own new folder from `mktemp -d` (in Python: `tempfile.mkdtemp`). It never deletes or writes the autopilot state folder, a flow file or another worktree. Each test file imports `tests/autopilot_fence.py`, uses a fake runner, and sets `AUTOPILOT_LAUNCH_METHOD=popen` when it starts a real supervisor. A shell smoke command sets `AUTOPILOT_STATE_DIR`, `AUTOPILOT_MIRROR_FENCE`, `HOME`, `AUTOPILOT_WATCHDOG=off`, `AUTOPILOT_NET_CHECK=on` and `AUTOPILOT_WAKE=off` to temporary values.
- Run only the test files of the changed modules after each task (`python3 -m unittest tests.test_<module>`). Run the unit run (`python3 scripts/run_tests.py`) once, in the last verify task. Do not run `--all` or `--integration` locally.
- Keep Python 3.9 syntax (no `match`, no `X | Y` types). Use the standard library only.
- Use `common.atomic_write`, `write_json` and `make_dirs` for any state write. This plan adds no new state file and one new module (`designsession.py`, Task 2), so the layout test and `mirror.MIRRORED` stay as they are.
- Side findings: fix a small issue inside this scope now. Record any other real issue as one file in `docs/backlog/` and do not fix it here.

## Safety rules for every task (autopilot)

- Run each test or smoke test with your own folder: make it with `mktemp -d`, keep it in a variable with a new name (for example `TMP_STATE`) and use it inside one shell call.
- Never delete or write the live autopilot state folder (`~/.local/state/autopilot`), a flow file, the state mirror or the worktree of another story.
- Never run `rm` on this worktree, the state root or the mirror, or on `AUTOPILOT_STATE_DIR` or another variable that the runner set.

## Implementation Steps

### Task 1: Add design_model to the model keys

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/ini.py`, `events.py`, `resumematch.py`, `capabilities.py`, `doctor.py`, `supervisor/core.py`, `report.py`
- Create: `tests/test_autopilot_design_session.py`
- Modify: `tests/test_autopilot_resume_match.py`

- [x] add one constant `PHASE_MODEL_KEYS = ('plan_model', 'design_model', 'task_model', 'review_model')` in `ini.py`; `resumematch.PHASE_KEYS` uses it (the name stays for the tests), and `capabilities.py` and `doctor.py` use it in place of their three-key tuples
- [x] `events.py`: add `'design_model': '--design-model'` to `SPEC_FLAGS`; `model_setup(repo, cli_args, executor, mode=None)` stores `mode` in the setup dict
- [x] `events.step_pins`: when the setup mode is `design` or `design-review`, every step reads the chain `design_model`, `plan_model`, `task_model`; the external codex branch stays first and unchanged
- [x] `supervisor/core.py` and `report.py` pass `meta.get('mode')` to `model_setup`
- [x] `capabilities.spec_problems`: check `design_model` for a model of the wrong executor and for a bad Codex effort, as for the other keys
- [x] `doctor.py`: show `design_model` with its source in the `phases` summary and in `cli_config.effective`
- [x] write tests (unit): `--design-model=x` on the run beats the repo config, which beats the global config; a session with mode `design` reports `set by design_model = ...` and falls back to `plan_model` and then `task_model`; a plain `plan` session ignores `design_model`; `spec_problems` flags `design_model = gpt-5` under the claude executor; `model_notes` names a pinned `design_model`; `doctor --json` and `config-summary` list `design_model` with its source
- [x] run `python3 -m unittest tests.test_autopilot_design_session tests.test_autopilot_resume_match tests.test_autopilot_cli` - must pass before task 2

### Task 2: Start the design sessions (`sessions.py` and `cli.py`)

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/sessions.py`, `cli.py`, `resumematch.py`
- Modify: `tests/test_autopilot_design_session.py`, `tests/test_autopilot_cli.py`, `tests/test_autopilot_setup_hosts.py` (only if the `new_command` call needs the new argument)

- [x] `sessions.new_command`: replace the flag `review_only` with `mode` (`None`, `review`, `design`, `design-review`; the old test call that passes `False` still means no mode). For kind `plan`, build `--plan-review <target>`, `--plan <prompt or target>`, `--design <prompt or target>` or `--design-review <target>`. The `--no-color` and the `--wait` rules stay as they are for every kind
- [x] (moved to the new module `designsession.py`, because `sessions.py` and `cli.py` hit the 600-line limit; the module is in the driver.md layout and README module table, and `add_parsers` holds the two sub-parsers) add `cmd_design_create` (`--desc` required, `--flow` required, `--max-restarts` default 2, `--no-context`) and `cmd_design_review` (`file`, `--flow` required, `--max-restarts`). Use `refuse_launch`, `require_setup` and `plan_prompt` as `cmd_plan` does. `design review` stops with an error when the file does not exist, and reads no approval record (settled question 4). Start both with `start_session('plan', ..., extra={'mode': ...})`. Register the sub-parsers `design create` and `design review` in `cli.py` next to `design check`
- [x] `launch_session`: right after `require_tools`, refuse a design mode when `runner_has_design(cli) is False`. The message names `--design`, the version v1.7.0-windows.7 and `autopilot-setup`, as the plan-review message does. This also covers a resume. Make no session folder before this check
- [x] `launch_session`: the check "session already active for this target" compares the mode too, so a `plan` with the same text, or a `plan-review` of the same file, never blocks a design start, and a second active `design create` with the same task, or `design review` of the same file, is refused. `resumematch.session_before` and `start_decisions` take the mode in the same way. For `design review`, compare the target with `resumematch.target_key`, which resolves files, so `docs/x.md` and `./docs/x.md` count as one target
- [x] `launch_session`: for the design modes `review_native` is `None` (no plan-review note, no `plan_review` refusal)
- [x] `list_sessions` entries and `session_result` carry `mode` (a key is added only when the session has a mode)
- [x] write tests (unit, fake runner path, no real supervisor): `new_command` gives the exact argv for all four modes with and without `--wait`; `--no-color` is the first flag; the context block reaches `--design` but not `--design-review`; a missing file is an error; `AUTOPILOT_DESIGN=0` refuses both commands and makes no folder in the state folder; a second active session of the same target is refused for each design mode (also `docs/x.md` against `./docs/x.md` for `design review`), while a `plan` and a `plan-review` with the same text or file are not refused; an unknown `--flow`, a `pending` flow and a `stopping` flow are refused as for `plan`; the parser accepts the new commands and flags
- [x] run `python3 -m unittest tests.test_autopilot_design_session tests.test_autopilot_cli tests.test_autopilot_resume_match tests.test_autopilot_setup_hosts` - must pass before task 3

### Task 3: Name a lost design session in `flow recover`

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/recover.py`, `recoverbrief.py` (only if the brief needs the label)
- Modify: `tests/test_autopilot_recover.py`

- [x] add a small helper that gives the label of a session from its mode: `design session`, `design review session`, or `session`. `Part.resume` and the item text use it, so the text says "design session <id> is lost (its supervisor is gone ...)" and the command stays `AP resume <id>`
- [x] keep the rule that a resume uses the same argv: do not build a new `--design` command in `recover`; the resume of the old session carries `--design` with it
- [x] check that a design session (`flow` set, no `step`) belongs to the part of the flow itself (sid None), for a live, a lost, a stopped and a failed session; fix the filter only if a case fails
- [x] write tests (use a temporary state folder, a fake runner and the existing lost-session helpers): a lost `design create` session and a lost `design review` session each give one `resume` item with the label and with `AP resume <id>`; the brief text names the session; a `done` flow gives no item (`flows.QUIET_STATES`)
- [x] run `python3 -m unittest tests.test_autopilot_recover` (integration file, it tests the changed code) - must pass before task 4

### Task 4: Fake-runner tests of the start, the list and the resume

**Files:**
- Modify: `tests/test_autopilot.py` (the fake runner gets the branches `--design` and `--design-review`), `tests/test_autopilot_resume.py`
- Modify: `tests/test_autopilot_design_session.py` (only for a case that needs no real supervisor)

- [x] put all new tests of `tests/test_autopilot.py` in one new class `DesignSessionTests`
- [x] extend the fake runner of `tests/test_autopilot.py`: on `--design <task>` it prints `ARGS: ...`, a `plan iteration 1` header and the result line, then ends; on `--design-review <file>` it prints `ARGS: ...`, a `plan review round 1` header and `design review completed`, then ends. It prints no new contract text: Story 3 owns that
- [x] test `design create --desc "add caching" --flow <flow>`: the runner log shows `--no-color --design "add caching ..."`, with the context block and the `--wait` flag; `AP list` shows the session with `kind` `plan` and `mode` `design`
- [x] test `design review docs/designs/x.md --flow <flow>`: the runner log shows `--no-color --design-review docs/designs/x.md`; `AP list` shows `mode` `design-review`. Edit the file after a first review and start it again: the second start works (settled question 4)
- [x] test the refusals with a real supervisor: `AUTOPILOT_DESIGN=0` gives the upgrade error and no session; a second start of the same target while the first is alive is refused
- [x] test the model line: with `design_model = opus:high` pinned in the temporary repo config, the `phase-start` event of a design session has `how` = `set by design_model = opus:high in .ralphex/config`. The fake runner prints the headers the test author chose, so this test does not prove the headers of the real ralphex
- [x] add one file in `docs/backlog/` (and a line in its `README.md` index): check against a real ralphex log in Story 3 that design sessions print the headers `plan iteration N` and `plan review round N`
- [x] test in `tests/test_autopilot_resume.py`: kill the supervisor of a live design session, then `AP resume <session>` starts the same argv (same `--design` text and flags, same mode); the same for `design-review`
- [x] run `python3 -m unittest tests.test_autopilot.DesignSessionTests`, `tests.test_autopilot_resume` and `tests.test_autopilot_design_session` - must pass before task 5

### Task 5: Update the documentation and record the answers

**Files:**
- Modify: `autopilot/skills/autopilot/references/driver.md`, `autopilot/README.md`, `docs/designs/completed/20261209-autopilot-ralphex-design-step.md`

- [x] `driver.md`: add the rows `design create` and `design review` to the command table, with the flags, the refusals (no design step, second active session of the same target), the session `mode` values and the rule that a resume uses the same argv; add `mode` to the `list` and start-result fields; note `design_model` in the model-key text. Also add `design create` and `design review` to each list of commands that the gate and `refuse_launch` cover: the line about a `pending` flow (near line 46), the gate table (near line 217) and the `_supervise` line (near line 71). Do not change `orchestrator.md`, `worker.md`, `hosts.md`, `report.md` or `SKILL.md`: the epic changes their prose only in Story 14
- [x] `autopilot/README.md`: extend the existing row for `design check`, `design start` and the other design commands (near line 567) with `design create` and `design review`, and extend the `plan_model` text (near line 224) with `design_model`. Add no new line elsewhere
- [x] epic file: write the settled answers into rows 3 and 4 of the open questions table, in the form that Story 6 used (`**Settled (plan 20261209-autopilot-story-2-start-the-design-sessions-of-the-runner.md):** ...`)
- [x] `AGENTS.md` needs no change: no new module, no new state file, no new test rule. Check that `python3 scripts/validate_plugins.py` still passes
- [x] write tests: extend `tests/test_autopilot_design_session.py` with a text check, in the style of `tests/test_autopilot_gate.py` (near line 1321), that `driver.md` names `design create`, `design review` and the `mode` field in the command table and in the gate, `pending` and `_supervise` lists. `tests/test_autopilot_layout.py` already checks that every parser command has a row in `driver.md`; it must pass
- [x] run `python3 scripts/validate_plugins.py`, `python3 -m unittest tests.test_autopilot_layout tests.test_autopilot_gate tests.test_autopilot_design_session` - must pass before task 6

### Task 6: Verify acceptance criteria

- [x] check each "Done when" item of Story 2 against a test: a fake runner receives `--design "<task>"` and `--design-review <file>` with `--no-color`; `AP list` shows the mode; `AP resume` of a lost design session starts the same command; `design_model` shows in the effective settings and in the model line; the refusals work
- [x] run the unit run once: `python3 scripts/run_tests.py`
- [x] run the plugin checks: `python3 scripts/validate_plugins.py` and `claude plugin validate ./autopilot`
- [x] run the changed integration files that test the changed code: `python3 -m unittest tests.test_autopilot_recover tests.test_autopilot_resume`
- [x] move this plan to `docs/plans/completed/` as the runner does

## Post-Completion
- The full suite (`--all`) runs in CI on the pull request. Story 3 reads the prompts and the result of these sessions and builds on the `mode` field.
