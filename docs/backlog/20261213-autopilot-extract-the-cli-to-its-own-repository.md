---
worth: yes
added: 2026-12-13
where: autopilot/skills/autopilot/scripts/autopilot_driver/cli.py
finding_key: autopilot-extract-the-cli-to-its-own-repository
priority: P1
---
# Move the Autopilot CLI and plugin to the Autopilot repository

## Goal

The owner set this as the next Autopilot task on 2026-12-13.

Move the Python driver, skills, hooks, docs, and tests to the existing `svtlv/autopilot` repository. Publish the CLI and the plugin as two installable parts of the same release. The CLI runs on its own. The plugin calls the installed CLI and lets the user control the same flow from chat.

## Install and use Autopilot

Keep the `autopilot` entry in both `cc-stuff` marketplaces. Point each entry to the released plugin in `svtlv/autopilot`. The new repository can also offer a one-plugin marketplace for direct installs. [Claude Code marketplace sources](https://code.claude.com/docs/en/plugins/create-marketplace#choose-a-plugin-source) · [Codex marketplace sources](https://developers.openai.com/plugins/build/plugins#marketplace-metadata)

| Where the user works | Install | Start a flow |
| --- | --- | --- |
| Terminal | Autopilot CLI | `autopilot flow start --watch --task "Add CSV export"` |
| Claude Code | CLI and plugin | `/autopilot:autopilot Add CSV export` |
| Codex | CLI and plugin | `$autopilot Add CSV export` |

Put the CLI and plugin install instructions in the new repository README. Explain both the terminal and chat paths there. The skills and hook declarations call the installed command. The CLI owns the hook logic, decision prompts, wrappers, and config templates.

## Dependencies and setup

Keep Ralphex as a separate install. It creates designs and plans, reviews them, runs tasks, and resumes runner sessions. Autopilot manages the flow, questions, recovery, and publishing. Check that the selected Ralphex release supports the commands and behavior the requested flow needs. Report the install or upgrade command when that check fails. Keep the existing `AUTOPILOT_CLI` override.

Use fixed models for new setups. Keep Agrouter available for repositories that opt in, including repositories that already use it. A fixed-model setup needs neither Agrouter nor a classifier key.

Put terminal setup in `autopilot setup`. It checks dependencies and guides the user through both config files. The setup skill uses the same checks and config commands. It guides CLI installation or upgrade when necessary. The plugin checks that the installed CLI version is compatible.

Keep the config order. The user file `~/.config/autopilot/config` overrides built-in defaults. The repository file `.autopilot/config` overrides the user file. Keep the existing timeout keys. Add the proposed `[decision]` section for models that Autopilot calls directly.

```ini
# .autopilot/config
[timeouts]
triage = 15m
design = 1h
decide = 1h
decide.remind = 15m

[decision]
claude = sonnet:medium
```

Keep Ralphex phase models in `.ralphex/config`. Setup can write both files in one session. Example model settings for Claude follow.

```ini
# .ralphex/config
claude_command = claude
design_model = opus:high
plan_model = opus:high
task_model = opus:medium
review_model = sonnet:medium
```

## Terminal flow

Add `--watch` to `autopilot flow start` and add `autopilot flow watch --flow <id>` to reattach. The watcher uses the same question queue and conductor as the skill.

1. Run setup from the repository. Start a flow with a task or an existing plan.
2. For a task, choose one story or an epic. For an existing plan, skip that question.
3. Review the plan or approve the epic design when the flow asks. Show the deadline and the answer the flow will take when a timed question expires.
4. Show progress and the final report. Include the pull request when the flow opens one.

`Ctrl+C` closes the terminal watcher. The flow continues in the background. Reattach from the terminal or from chat. Use `flow status` to check progress, `flow stop --after-task` to stop after the current task, and `report` to read the result later. Existing commands such as `flow next --json` and `question answer` remain available for scripts.

## Evidence

`autopilot_driver/` has about 43,000 lines of Python. It contains the conductor, supervisor, and watchdog. It uses the standard library and has one entry point (`autopilot.py`, `cli.main`). `tests/` has about 98 Autopilot test files.

The detached processes start the driver through the path of `autopilot.py` in the plugin folder (`common.SCRIPT`). The watchdog job records that path too (`watchdogjob.own_job`).

Update these links so the installed CLI can run with its own files.

| Link | Where |
|---|---|
| The hook starts `skills/autopilot/scripts/autopilot.py` | `autopilot/hooks/hook.sh` |
| The driver reads its version from `plugin.json` | `watchdogjob.plugin_version`, `configchanges.MANIFEST` |
| `configchanges` holds the path of `SKILL.md` | `configchanges.SKILL` |
| A decision model reads `autopilot-design/references/decision-model.md` | `decidejob.SKILL_TEXT`, `decidejob.plugin_roots` |
| The wrapper install copies files from `autopilot-setup/assets/` | `templates.py:290` |
| Messages name skills and `references/*.md` | for example `setupcli.ROUTER_FIX`, `flowtext.py`, `recover.py` |
| Tests check the skill documents together with the driver | `tests/test_autopilot_layout.py` and others |

## Open questions for the design

- Choose the CLI install and update method for Linux, macOS, and Windows. Compare `pipx` with downloadable release files.
- Decide whether to offer direct marketplace registration in the first release.
- Decide how to preserve Git history and where to move each open Autopilot backlog item.

## Acceptance criteria

- [ ] Publish the Python CLI and plugin from `svtlv/autopilot`. Run driver tests in CI on Linux, macOS, and Windows.
- [ ] Run the installed CLI with its own version, decision prompts, wrappers, and templates. Test it on a system without the plugin.
- [ ] Complete setup and a flow from a terminal. Test the fixed-model setup without Agrouter and keep existing routed setups working.
- [ ] Install the released plugin through both `cc-stuff` marketplaces. Invoke its skills in Claude Code and Codex. Verify that the skills and hooks use the installed CLI.
- [ ] Keep the state folder and state mirror locations and formats. Test that the new CLI can resume a flow that the old plugin started. Give recovery steps in the release notes if a legacy flow needs them.
- [ ] Move the old watchdog job to the installed command. Verify that one watchdog serves the state folder during the upgrade.
- [ ] Update the root `README.md`, `AGENTS.md`, test runner, and CI in `cc-stuff` for the move. Move or update each open backlog item that refers to Autopilot files.

## Related work

- [Remove the worker-path code of the driver](20261211-autopilot-remove-the-worker-path-code.md): when it is done first, less code moves.
- [Let the conductor continue a flow that autopilot 2.1.0 started](20261212-autopilot-adopt-a-flow-from-2-1-0.md): the same kind of problem, a flow from before an upgrade.
