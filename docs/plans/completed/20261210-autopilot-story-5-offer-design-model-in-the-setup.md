# Offer design_model in the autopilot setup (Story 5)

## Overview
Story 2 already made the driver code know `design_model`: `PHASE_MODEL_KEYS` in `ini.py`, `spec_problems`, `config-summary`, the model lines of design sessions and `AP config-set`. What is missing is the setup text, the user-config template, one small doctor field and the tests. This plan closes that gap:

- Offer `design_model` (value `:`, routed by agrouter) in the recipes, the config table and the reconfigure list of `autopilot-setup`.
- Handle `design_model` in the user ralphex config as `plan_model`: a commented template line, the layering text and `AP config-set`.
- Make `doctor` show the value and the source of `design_model`. `config-summary` already shows both.
- Pin the check that names a wrong-executor value.

Decision for open question 8 (settled here): Yes, `design_model` is an optional change of `AP config-changes` for a user config that lacks it. The `new` change kind of `configchanges.template_rows` already does this for any new template key. A user file that sets the key gets no change. A test proves both cases. No code change is needed.

## Context
- Files involved:
  - `autopilot/skills/autopilot/scripts/autopilot_driver/doctor.py` (`cmd_doctor`, `cmd_config_summary`)
  - `autopilot/skills/autopilot/references/driver.md` (the `design create` row)
  - `autopilot/skills/autopilot-setup/references/config-recipes.md`
  - `autopilot/skills/autopilot-setup/references/repo-config.md`
  - `autopilot/skills/autopilot-setup/references/reconfigure.md`
  - `autopilot/skills/autopilot-setup/references/config-updates.md`
  - `tests/fixtures/ralphex-template.config` (the runner template, which lacks `design_model`)
  - `tests/test_autopilot.py`, `tests/test_autopilot_setup.py`, `tests/test_autopilot_resume_match.py`, `tests/test_autopilot_notify.py`, `tests/test_autopilot_changes.py`
- Related patterns:
  - `plan_model` in the same files.
  - `doctor` shows the value in `cli_config.effective`. `config-summary` shows `{value, source, mode}` for each phase key through its `prop()` helper.
  - `tests/test_autopilot_resume_match.py` parses the recipe tables, so a new recipe row is written and checked by the existing recipe tests.
  - The `DIRECT_KEYS` test of "No Router" stays unchanged: `design_model` falls back to `plan_model`, so the direct recipe needs no new key.
- Dependencies: Story 2 (merged). No ralphex or agrouter change. The plugin version bump belongs to Story 8.

## Development Approach
- **Testing approach**: Regular (code first, then tests)
- Complete each task fully before moving to the next
- **Test isolation rule for every task:** a test uses its own new folder from `mktemp -d` (in Python, `tempfile.TemporaryDirectory`). It never deletes or writes the autopilot state folder, a flow file or another worktree. A shell command that runs the driver sets `AUTOPILOT_MIRROR_FENCE`, `AUTOPILOT_WATCHDOG=off`, `AUTOPILOT_NET_CHECK=on`, `AUTOPILOT_WAKE=off`, `HOME`, `RALPHEX_CONFIG_DIR`, `AGROUTER_CONFIG_DIR`, `AUTOPILOT_CONFIG` and `AUTOPILOT_STATE_DIR` to paths in that folder.
- Fix a small issue inside this scope now. Record any other real issue as one file in `docs/backlog/` plus a line in its `README.md`.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**
- After each task run only the test files of the changed modules. Run the unit run (`python3 scripts/run_tests.py`) once, in the verify task.

## Safety rules for every task (autopilot)

- Run each test or smoke test with your own folder: make it with `mktemp -d`, keep it in a variable with a new name (for example `TMP_STATE`) and use it inside one shell call.
- Never delete or write the live autopilot state folder (`~/.local/state/autopilot`), a flow file, the state mirror or the worktree of another story.
- Never run `rm` on this worktree, the state root or the mirror, or on `AUTOPILOT_STATE_DIR` or another variable that the runner set.

## Implementation Steps

### Task 1: Show the source of design_model in doctor

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/doctor.py`
- Modify: `autopilot/skills/autopilot/references/driver.md`
- Modify: `tests/test_autopilot.py`

- [x] move the `local` / `global` / `default` source rule of `prop()` in `cmd_config_summary` into one small helper in `doctor.py`, used by `config-summary` and `doctor`. The helper takes the global path list and the local path list as arguments. It reads no path itself, because the two commands get their paths in different ways: `cmd_doctor` uses `gate.config_paths(repo, cli_args)`, which honors `--config-dir`, and `cmd_config_summary` uses `cli_config_paths`.
- [x] add `cli_config.phase_sources` to the `doctor` output: `{key: source}` for each key of `PHASE_MODEL_KEYS` that is set, built with the helper from the paths that `cmd_doctor` already has (`cpaths[:1]` global, `cpaths[1:]` local). Without a repository `cpaths[1:]` is empty: no key then has the source `local`.
- [x] change the `design create` row of `driver.md` (the sentence "The `doctor` summary shows its source") to name `cli_config.phase_sources` and `config-summary`
- [x] test (own temp folder, a global `plan_model` and a local `design_model = :`): `doctor` shows `effective.design_model == ':'` and `phase_sources.design_model == 'local'`; `plan_model` shows `global`; an unset key is absent
- [x] test: `config-set .ralphex/config design_model --value :` writes `design_model = :`, `config-summary` shows `local` and `routed`, and `config-unset` returns it to `default` (extend the class that holds `test_unset_returns_to_inherited_value`)
- [x] test (no repository): `doctor` run outside a repository with a global `design_model` shows `phase_sources.design_model == 'global'` and no `local` source
- [x] test (`-- --config-dir <temp>`): `doctor` with a `--config-dir` that holds a `design_model` shows that value and the matching source, as `cmd_doctor` reads its paths through `gate.config_paths`
- [x] test the check. Story 2 already covers `spec_problems` for `design_model` (wrong executor and bad effort in `test_autopilot_design_session.py`) and `config-summary` source and mode plus `doctor` `effective.design_model`. Do not repeat these. The new assertions are only: (a) with `executor = codex` and a global `design_model = opus:high`, the `doctor` output lists the key in `cli_config.spec_problems` and `config-summary` lists it in `issues`; (b) with the Claude executor a `gpt-*` value is named in the same way in both commands; (c) the new `phase_sources` field of the tests above.
- [x] run `python3 -m unittest tests.test_autopilot tests.test_autopilot_design_session` - must pass before task 2

### Task 2: Offer design_model in the setup references

**Files:**
- Modify: `autopilot/skills/autopilot-setup/references/config-recipes.md`
- Modify: `autopilot/skills/autopilot-setup/references/repo-config.md`
- Modify: `autopilot/skills/autopilot-setup/references/reconfigure.md`
- Modify: `autopilot/skills/autopilot-setup/references/config-updates.md`
- Modify: `tests/test_autopilot_resume_match.py`, `tests/test_autopilot_setup.py`

- [x] `config-recipes.md`:
  - add `design_model` (design creation and design review, falls back to `plan_model`) to the sentence of "Reference Layout" that lists the phase keys
  - add a `design_model` row (`:` or inherit global, ask, see Layering) to the Claude recipe table
  - add `design_model` to the `plan_model`, `task_model`, `review_model` row of the Codex recipe, and to the "Always write all three locally" trap text (now four keys), with the same `spec_problems` warning
  - file table row of `~/.config/ralphex/config`: write "often `plan_model` and `design_model`"
  - Layering paragraph: add that a global `design_model` (for example `opus:high`) is also shown, and ask whether this repository inherits it or overrides it with `:`
- [x] `repo-config.md`: name `design_model` with `plan_model` in the "Inherited globals" step and in the model question (a design session uses it, then `plan_model`). Change line 117 ("Always write all three phase keys locally, in both setups") to four keys, so setup writes a local `design_model` and a global `opus:high` cannot leak under the Codex executor. Keep the "No Router" commands unchanged and say that `design_model` falls back to `plan_model` there.
- [x] `reconfigure.md`: add `design_model` to row 1 (executor change) and fix its count "all three phase keys" to four. Add `design_model` to row 2 (phase models: routed, pinned, fixed or inherit global). Keep the key list of row 5 (router off) and add one line that `design_model` falls back to `plan_model` without the router.
- [x] `config-updates.md`: add `design_model` to the "Fixed or routed models" topic row
- [x] test (recipe parse, the `recipe()` helper): both recipes give `design_model == ':'`. `RecipeConfigs` writes it with `config-set` and `doctor` shows no problem for either executor.
- [x] test (`test_autopilot_resume_match.py:568-569`): the assertion `[k for k in PHASE_KEYS if k != 'design_model']` stays true, because a `design_model = :` recipe row pins nothing. Update its comment ("it pins no design_model") to say that the recipe row `:` adds no pin. Assert that `:` adds no note.
- [x] test (text checks in `test_autopilot_setup.py`): `design_model` is named in the Claude recipe table, the Codex recipe table, the file table row and the Layering paragraph of `config-recipes.md`, row 1 (count of four keys) and row 2 of `reconfigure.md`, the topic row of `config-updates.md`, the "Inherited globals" step and the line-117 text of `repo-config.md` (four keys). `DIRECT_KEYS` stays as it is.
- [x] run `python3 -m unittest tests.test_autopilot_resume_match tests.test_autopilot_setup` - must pass before task 3

### Task 3: Handle design_model in the user ralphex config

**Files:**
- Modify: `tests/fixtures/ralphex-template.config`
- Modify: `tests/test_autopilot_notify.py`, `tests/test_autopilot_changes.py`

All edits of `config-recipes.md` (and their text tests) belong to Task 2.

- [x] add the commented `design_model` block (4 comment lines and `# design_model =`) after `plan_model` in `tests/fixtures/ralphex-template.config`, copied from the real v1.7.0-windows.8 template
- [x] test (notify, own temp global folder): the full template written for a new user config keeps `# design_model =` commented. `AP config-set <user config> design_model --value :` makes that line active and keeps every other line. A second `config-set` of another value changes the same line.
- [x] test (`config-changes`, open question 8): `test_autopilot_changes.py` uses the fixtures `ralphex-template-old` and `ralphex-template-new`, not `ralphex-template.config`. The test appends a commented `design_model` block to the string of the `-new` fixture. It does not rely on the `ralphex-template.config` edit. The result is one `new` change `('ralphex', '', 'design_model', 'new')`, which is optional and timed (not in the required kinds). A user file that sets `design_model` gets no change.
- [x] run `python3 -m unittest tests.test_autopilot_notify tests.test_autopilot_changes` - must pass before task 4

### Task 4: Verify acceptance criteria

- [x] check each "Done when" item: the three setup references list `design_model`; `AP config-set .ralphex/config design_model --value :` works (run in a `mktemp -d` repo with the env variables of the rule above); `doctor` shows the value and the source; tests cover the recipes and the check
- [x] run the unit run: `python3 scripts/run_tests.py`
- [x] run `python3 scripts/validate_plugins.py`
- [x] confirm that no test touched the autopilot state folder, a flow file or another worktree (`git status` of the worktree shows only the files of this plan)

### Task 5: Update documentation

- [x] `autopilot/README.md`: no change (it already says `design_model` pins the design sessions; the "What Is New in 2.2.0" text belongs to Story 8)
- [x] `AGENTS.md` and `CLAUDE.md`: no change (no internal pattern changed)
- [x] if the work shows a real issue outside this scope, add one file to `docs/backlog/` and a line to its `README.md` (none found, so no backlog item)
