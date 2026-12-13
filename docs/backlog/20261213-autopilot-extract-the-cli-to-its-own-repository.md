---
worth: yes
added: 2026-12-13
where: autopilot/skills/autopilot/scripts/autopilot_driver/cli.py
finding_key: autopilot-extract-the-cli-to-its-own-repository
priority: P1
---
# Extract the autopilot driver as a CLI tool in its own repository

## Goal

Owner decision of 2026-12-13: this is the next autopilot task, with the highest priority.

Move the driver to a separate repository as a command-line tool. Keep the autopilot skills in this repository. The skills then call the installed tool, as they already do with `ralphex` and `agrouter`.

## Evidence

The driver is an application, not a skill helper: `autopilot_driver/` has about 43,000 lines of Python with the conductor, the supervisor and the watchdog. It uses the standard library only and has one entry point (`autopilot.py`, `cli.main`). `tests/` has about 98 autopilot test files.

The detached processes start the driver through the path of `autopilot.py` in the plugin folder (`common.SCRIPT`). The watchdog job records that path too (`watchdogjob.own_job`).

These links between the driver and the plugin folder must be cut or replaced:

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

- The name of the repository and of the command.
- The install and the update: for example `pipx`, or release files as for the other two tools. The setup skill must install the tool on macOS, Linux and Windows.
- The language: keep Python, or write the tool again. A move with no rewrite is the smaller step.
- The owner of each document: `driver.md` describes the tool, but the skills also link to it.
- The move of the Git history and of the open backlog items about the driver.

## Acceptance criteria

- [ ] The tool has its own repository, releases, and CI on Linux, macOS and Windows, with the driver tests.
- [ ] This repository has no copy of the driver. The skills and the hook call the installed command.
- [ ] The tool runs with no plugin folder: it has its own version, decision rules and wrapper files.
- [ ] The setup skill installs and updates the tool. The skills check for a compatible version and name the fix when the tool is missing or too old.
- [ ] The skills work in Claude Code and in Codex.
- [ ] The state folder and the state mirror keep their location and format. A flow that the plugin started before the move continues with the tool, or the release notes say what to do.
- [ ] The watchdog job of an older plugin version moves to the new command, so two watchdogs never serve one state folder.
- [ ] The root `README.md`, `AGENTS.md`, the test runner and the CI of this repository match the new layout.
- [ ] Each open backlog item about the driver moves to the new repository or gets a new `where`.

## Related work

- [Remove the worker-path code of the driver](20261211-autopilot-remove-the-worker-path-code.md): when it is done first, less code moves.
- [Let the conductor continue a flow that autopilot 2.1.0 started](20261212-autopilot-adopt-a-flow-from-2-1-0.md): the same kind of problem, a flow from before an upgrade.
