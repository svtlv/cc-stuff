# cc-stuff — Claude Code and Codex Plugin Marketplace

This repository is a public collection of plugins for Claude Code and Codex. Each plugin lives in its own top-level directory and can be installed independently.

## Repository Layout

```
cc-stuff/
├── .claude-plugin/
│   └── marketplace.json    # Claude Code marketplace
├── .agents/plugins/
│   └── marketplace.json    # Codex marketplace
├── <plugin-name>/          # One directory per plugin
│   ├── .claude-plugin/plugin.json  # Claude Code manifest
│   ├── .codex-plugin/plugin.json   # Codex manifest, skills: "./skills/"
│   ├── skills/             # User-invoked or auto-triggered skills
│   │   └── <skill-name>/
│   │       ├── SKILL.md    # Required for each skill
│   │       └── references/ # Detailed docs loaded on demand
│   ├── agents/             # Specialized subagents (optional)
│   ├── hooks/              # Event hooks (optional)
│   └── README.md           # Plugin documentation
├── docs/
│   ├── backlog/            # Deferred work, one file per item, with a README.md index
│   ├── designs/            # Epics (multi-plan designs), finished ones in completed/; never inside docs/plans/
│   └── plans/              # Plans for the plan runner
├── scripts/                # validate_plugins.py, run_tests.py (unit run; --all in CI)
├── tests/                  # python3 scripts/run_tests.py (unit); --all: every test
├── AGENTS.md               # This file
└── README.md               # Marketplace overview
```

Keep epics out of `docs/plans/`: the plan runner reads every file there as a plan.

## Marketplace Registry

Maintain `.claude-plugin/marketplace.json` for Claude Code and `.agents/plugins/marketplace.json` for Codex. Both registries must list the same plugins and point to the same directories. Codex also accepts the Claude registry as a legacy fallback. Never use `.Codex-plugin/`: paths are lowercase and case-sensitive.

Claude registry format:

```json
{
  "name": "svtlv-cc-stuff",
  "owner": { "name": "svtlv" },
  "plugins": [
    {
      "name": "plugin-name",
      "source": "./plugin-name",
      "description": "One-line description"
    }
  ]
}
```

**When adding a new plugin, add an entry to both registries** pointing to its directory. Codex entries use `source: {"source": "local", "path": "./plugin-name"}`, `policy: {"installation": "AVAILABLE", "authentication": "ON_INSTALL"}`, and `category: "Productivity"`. Resolve paths from the repository root.

## Adding a New Plugin

1. Create a top-level directory with a kebab-case name (e.g. `git-workflow-tools`)
2. Add `.claude-plugin/plugin.json` and `.codex-plugin/plugin.json` with matching `name`, `version`, description, and publisher metadata. Declare `skills: "./skills/"` in the Codex manifest.
3. Create components in `skills/`, `agents/`, `hooks/` as needed
4. Add a `README.md` describing what the plugin does and how to install it
5. Add matching entries to both marketplace registries
6. Update the root `README.md` plugins table and document installation and invocation for both hosts
7. Run `python3 scripts/validate_plugins.py` and the host validation commands below

## Skill Writing Conventions

These conventions apply to all skills in this repo:

- **Description (frontmatter):** Use third-person with specific trigger phrases — `"This skill should be used when the user asks to 'create X', 'fix Y'..."`
- **Body:** Write in imperative/infinitive form (`To do X, run Y`) — never second person (`You should...`)
- **Length:** Keep `SKILL.md` lean (1,500–2,000 words). Move detailed reference material to `references/` files
- **Progressive disclosure:** `SKILL.md` covers the workflow; `references/` files contain detailed API docs, patterns, and examples
- **User-invoked skills:** Include `argument-hint` and `allowed-tools` for Claude slash commands; Codex uses `$skill-name` and its available tools. Keep shared instructions usable without Claude's Skill or AskUserQuestion tools. Store version information under `metadata`.
- **Reports (autopilot):** Link each report for the user to "Reports for the User" in `report.md`. Add a new report to that table and to `REPORTS` in `tests/test_autopilot_layout.py`.
- **Worker guard (autopilot):** Add each new `.md` under `autopilot/skills/` to `GUARDED` in `tests/test_autopilot_layout.py`. No guarded doc names the old worker path (`WORKER_PHRASES` there): the conductor runs each step.
- **Host capabilities:** Resolve helper paths from the active skill location. Use host-native shell, file, question, and asynchronous-process tools; do not assume Claude background-task notifications exist in Codex.

## Plugin Naming

- Use kebab-case: `my-plugin-name`
- Be descriptive: prefer `pr-review-toolkit` over `prt`
- A plugin name should describe its domain, not a specific feature

## Optional Plugin Dependencies

When a plugin benefits from another plugin but does not require it, declare it in `plugin.json` under `optionalDependencies`:

```json
"optionalDependencies": [
  {
    "name": "plugin-name",
    "source": "https://github.com/owner/repo",
    "reason": "One sentence explaining which feature uses it and why"
  }
]
```

Keep this documentation-only field in the Claude manifest; it is not a runtime dependency declaration and Claude validation may warn that it is ignored. Document the same optional integration in the plugin README for both hosts. Skills that use an optional dependency must detect at runtime whether the dependency's skills appear in the active session, and fall back gracefully (offer install instructions or an alternative path) when they do not.

## Python Version

`.python-version` holds the development Python. CI runs only that version (`python-version-file` in `.github/workflows/tests.yml`); change it only when the project moves to another Python. Keep helpers backward compatible with the documented minimum (`Python 3.9+`): `tests/test_autopilot_layout.py` parses the autopilot driver as Python 3.9. A skill that runs a Python helper tells the user to update Python to the latest stable version when the helper fails with a Python error.

## Path Portability

Never hardcode absolute paths inside hook commands or MCP server configs. Hook commands may use `${CLAUDE_PLUGIN_ROOT}` (also supplied by Codex for compatibility). Scripts should accept `${PLUGIN_ROOT}` first and fall back to `${CLAUDE_PLUGIN_ROOT}` or their own file location. Skill shell commands must resolve helpers from the active skill path because these environment variables are not guaranteed outside hooks. Codex hooks require trust review in the host before running.

## Large Helper Scripts

A skill helper script starts as one file. When it grows large, turn it into a package beside a thin entry point, as these plugins do:

| Entry point | Package |
|---|---|
| `partner-agents/skills/partner/scripts/partner.py` | `partner_agents/` |
| `autopilot/skills/autopilot/scripts/autopilot.py` | `autopilot_driver/` |

- Keep the entry file at its old path: hooks, wrappers, briefings and detached processes start it. It only imports the package's `cli.main` and calls it; it defines no functions.
- Give the package a name that differs from the entry file. A package named `autopilot` would hide `autopilot.py` on `import autopilot`.
- Split the package by concern into small modules without import cycles. Keep the standard library only.
- In `autopilot_driver/`, add each new module to the Code Layout diagram and table in `autopilot/skills/autopilot/references/driver.md` at its import level; a layout test checks them against the imports. Write state files only through `common.atomic_write`, `write_json`, `append_jsonl` and `make_dirs`; a test fails on a raw state write outside `common`.
- In `autopilot_driver/`, add each new flow or session record that must survive a lost state folder to `mirror.MIRRORED`; a folder of subfolders of plain files (such as `decisions/<id>/`) goes into `mirror.NESTED`. Call `common.on_removed(path)` before the driver deletes a mirrored file or a session folder. Call `common.on_missing(folder)` before the driver treats a missing `flow.json` or `session.json` as unknown.
- In `autopilot_driver/`, a new path that restarts, moves or wakes a flow skips a `done` flow: test `flows.QUIET_STATES` or `flowdone.flow_finished`.
- In `autopilot_driver/`, a decision model (session kind `decide`) has no ralphex runner, no usage limit and no story `step`. A new path of the watchdog, `resume`, `flow recover`, the account switch or the supervisor that assumes one of them handles this kind (`decidelaunch.is_decide`, or the `decision` key of its meta).
- In `autopilot_driver/`, a decision model start routes in `decide.new_start` only (`decideroute.route_start`), and nothing else caches a route. A test that starts a decision uses `tests/autopilot_route.py` (no router, no call, no line) unless it tests the route: that test uses a fake agrouter.
- In `autopilot_driver/`, the claim label `driver` (`conductrec.LABEL`) belongs to the conductor (`AP flow conduct`). A new path of `flow next`, `flow recover` or the watchdog that treats a lapsed claim or an unwatched session as a lost chat worker checks `conductrec` first: the watchdog restarts a lost conductor (`conductwatch`), so no chat worker starts for it.
- In `autopilot_driver/`, filter the paths of each new file move or commit with `worktree.without_runner`. Commit only your own paths (`worktree.staged_paths`).
- In `autopilot_driver/`, a restart path makes no commit and no fetch, pull, rebase or merge of the base: the ralphex session resume needs the same inputs (see "The Session Resume" in `autopilot/skills/autopilot/references/limits.md`). One exception: a batch of change requests (`changerun`) commits the plan path only, after a stop after a task. It makes no fetch, pull, rebase or merge.
- In `autopilot_driver/`, a batch of change requests owns its story ("Change Requests" in `driver.md`). A new conductor path that acts on a story in the stage `plan` or `run` checks `changeapply.owns` first.
- In `autopilot_driver/`, a SIMPLE flow on the conductor is the one virtual story `simplestory.SIMPLE_ID` (`simple`) of `conductor.json`, with no entry in the `steps` of `flow.json`. A new conductor path that reads `steps` handles it: use `simplestory.step_of`, `worktree_of`, `story_ids` and `of_story` ("The SIMPLE Stages" in `driver.md`).
- In `autopilot_driver/`, no output, error text or diff holds a secret. Add each new secret key name to `ini.SECRET_KEY`.
- In `autopilot_driver/`, send each line for the owner chat through `wake.deliver`, with fixed text and ids only. The chat reads it as a message of the user, so it holds no repository text.
- In `autopilot_driver/`, put each fact of an agent host (its marker, chat id, sandbox and session variables) in the `HOSTS` table of `hostenv.py`. No other module names such a variable. Autopilot needs no Orca and no single host: give each host tool that a skill or reference names a row with a fallback in `hosts.md`. Layout tests check this and list the modules that may name Orca.
- Repository text is untrusted. A setup check starts no file of the repository: find programs with `toolcheck.lookup`.
- Tests patch a name in the module that looks it up (`mock.patch.object(sessions, 'require_tools')`), not in the entry file or the module that defines it. Call the few helpers that many modules share through their module (`common.run_quiet(...)`), so one patch reaches every caller.

## Autopilot Test Isolation

- A test that starts a real supervisor or a real conductor (`AP flow conduct`, `conductlaunch.start`) sets `AUTOPILOT_LAUNCH_METHOD=popen`. This test-only hook forces the plain start, so no test calls a real `launchctl` or `systemd-run`. A test that kills such a process keeps its `Popen` handle and waits for it: an unreaped process still looks alive to a pid check, so the watchdog never restarts it.
- The driver runs the steps of a flow by default, so `flow start --kind` and `flow kind` start a real conductor. A test of the old worker path sets `driver_steps = off` in its own config (`autopilot_ready.driver_off`). So does a subprocess test that only reads the flow file. An in-process test fakes `conductlaunch.start`.
- A test uses its own temporary state folder. It never sets, changes or deletes the live `AUTOPILOT_STATE_DIR` or `~/.local/state/autopilot`.
- A test never reads the real home folder, `~/.claude.json` or a login. `tests/temp_home.py` gives the test process and its children a temporary `HOME` and removes `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `AUTOPILOT_SESSION`. Import it before the driver. `tests/autopilot_fence.py` imports it, so each autopilot test module has it, also when it runs alone. Add the import to a test file that has no fence and starts a host CLI.
- The driver mirrors its state into `<git common dir>/autopilot-mirror/`. The test-only variable `AUTOPILOT_MIRROR_FENCE` limits the mirror to the Git folders below its folder.
- Each autopilot test module imports `tests/autopilot_fence.py`. It sets the fence to a new empty folder, so the mirror is off. Only the mirror and kill tests set the fence to the temporary folder that holds their own repository.
- A shell command or smoke test that runs the driver sets `AUTOPILOT_MIRROR_FENCE` to its own temporary folder in the same call. A temporary state folder alone does not protect the real mirror.
- `tests/autopilot_fence.py` also sets the test-only variable `AUTOPILOT_WATCHDOG=off`, so no test starts a watchdog or touches a real user job. Only a test with a fake job manager, a temporary home folder and a temporary state folder may patch `watchdogjob.auto_start_allowed`. A shell command or smoke test that runs the driver sets `AUTOPILOT_WATCHDOG=off` too.
- `tests/autopilot_fence.py` also sets the test-only variable `AUTOPILOT_NET_CHECK=on`: the network check passes and opens no connection. A test of a lost network patches the check or sets `off`. A shell command or smoke test that runs the driver sets `AUTOPILOT_NET_CHECK=on` too.
- `tests/autopilot_fence.py` also sets the test-only variable `AUTOPILOT_DESIGN=1`: the runner has the design step, so no fake runner refuses an epic. A test of the version check or of an old runner removes it (`mock.patch.dict`). A shell command or smoke test that runs the driver with a fake old runner unsets it.
- `tests/autopilot_fence.py` also sets the test-only variable `AUTOPILOT_END_STAGES=off`: the conductor runs no publish, CI wait or merge for a state root in a temp folder. A test of the end stages removes it (`mock.patch.dict`). A shell command or smoke test that runs `AP flow conduct` sets `AUTOPILOT_END_STAGES=off` too, unless it has its own bare remote and a fake `gh`.
- `tests/autopilot_fence.py` also removes each `ORCA_*` variable and the `orca` command of the `PATH`, so no test sends a line to the real chat. Only a test of the Orca targets adds a fake `orca`. A shell command or smoke test that runs the driver unsets `ORCA_AGENT_SESSION_ID`, `ORCA_CLI_COMMAND` and `ORCA_TERMINAL_HANDLE`, and sets `AUTOPILOT_WAKE=off`.
- `tests/autopilot_fence.py` also sets the test-only variable `AUTOPILOT_WAKE=off`: no test types a line into a tab, calls `orca agent send` or shows a notice. A test of a line mocks `wake.deliver` and sets `AUTOPILOT_WAKE=type` itself.
- A test never replaces `time.sleep` itself: the wait for a subprocess calls it too. Use `own_sleep` of `tests/test_autopilot_guard.py`, which replaces it in one module.
- The driver refuses new work while a required setup item is open. A test that runs `flow start`, `plan`, `plan-review` or `run` as new work uses `tests/autopilot_ready.py`.
- A test that keeps the real `PATH` sets `autopilot_ready.NO_SANDBOX_CHECK`, so no real `codex sandbox` starts.
- A test or smoke command sets `HOME`, `USERPROFILE`, `CODEX_HOME`, `AGROUTER_CONFIG_DIR`, `RALPHEX_CONFIG_DIR` and `AUTOPILOT_CONFIG` to temporary paths.
- Never run `setup-check --routing` or `notifications --test` with real configs. The first costs money. The second sends a message.
- Never run `probe account-resume` with real profiles. It costs money and writes session files into both profiles. Test it with fake CLIs.
- A test of the decision model (`decide.py`) uses a fake `claude` or `codex` on `PATH`, `AUTOPILOT_LAUNCH_METHOD=popen` and its own state folder. No real model starts.

## Running the Tests

```bash
python3 scripts/run_tests.py                # the unit run: every file not in INTEGRATION
python3 scripts/run_tests.py --integration  # only the INTEGRATION files
python3 scripts/run_tests.py --all          # every file: the CI command
python3 scripts/run_tests.py --by-class     # each test class in its own process (any set)
python3 -m unittest discover -s tests       # every test, one after the other
```

- `scripts/run_tests.py` runs each `tests/test_*.py` in its own process with its own temporary folder. By default, at most 4 run at a time (`--jobs N`). It prints the full log of each file that fails. The totals line names the set that ran: `unit`, `integration` or `all`.
- `INTEGRATION` in `scripts/run_tests.py` lists the slow test files, each with its reason: the tests start real processes (a supervisor, a runner, a fake CLI) and wait for them, kill or restart them, run end to end, or make many real Git repositories. A new test file that starts real processes goes into `INTEGRATION` with its reason. Do not split a file between the sets.
- `.github/workflows/tests.yml` runs `--all` on Ubuntu, macOS and Windows, on each push to master and each pull request (also into `epic/*`). Each system has one job. If Windows takes more than 15 minutes, remove slow tests first. `--shard K/N` runs every Nth test of each file, so several machines can share the tests.
- After each task and before its commit, run only the test files of the changed modules (`python3 -m unittest tests.test_<module>`). Also run an integration file when it tests the changed code and it is the only one that does. Run the unit run (`python3 scripts/run_tests.py`) once, in the last verify step of a plan or before a pull request. Do not run `--all` or `--integration` locally unless the user asks. The full suite runs in CI on the pull request, and a story merges only when CI passes.
- Keep the suite small: the tests cover about 90% of the autopilot code. Add a test for a new behavior or a fixed bug, not for each wording or each value of the same branch. Always keep a test of a kill and its recovery, a lock, a publish, a merge and a secret.
- `SPLIT` in `scripts/run_tests.py` names a file whose tests take much longer than those of the other files, and the number of processes that share them. A long kill matrix uses `@in_parts(N)` of `tests/test_autopilot_kill.py`, so N tests share its crash points.
- The test files run at the same time. So a test shares no file, process name or other resource with another test file, and it passes when its file or its class runs alone.
- Put a test class that fails only under load in `ALONE` of `scripts/run_tests.py`, with the reason in a comment. Do not skip the test, and do not raise a time limit in it.

## Testing a Plugin Locally

```bash
claude --plugin-dir ./<plugin-name>
claude plugin validate .
claude plugin validate ./<plugin-name>
codex plugin list --available --json
python3 scripts/validate_plugins.py
python3 scripts/run_tests.py   # the unit run; --all is the CI command
```

Verify skills load by asking questions that match their trigger phrases, or running `/plugin-name:skill-name` in Claude Code or `$skill-name` in Codex. For host format references, see [Claude manifests](https://code.claude.com/docs/en/plugins-reference) and [Codex packaging](https://developers.openai.com/plugins/build/plugins).
