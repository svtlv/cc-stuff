# cc-stuff — Claude Code and Codex Plugin Marketplace

This repository is a public collection of plugins for Claude Code and Codex. Each plugin lives in its own top-level directory and can be installed independently. One plugin, `autopilot`, lives in its own repository, [svtlv/autopilot](https://github.com/svtlv/autopilot); this repository only lists it.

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

Maintain `.claude-plugin/marketplace.json` for Claude Code and `.agents/plugins/marketplace.json` for Codex. Both registries must list the same plugins and point to the same sources. Codex also accepts the Claude registry as a legacy fallback. Never use `.Codex-plugin/`: paths are lowercase and case-sensitive.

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

### A plugin in another repository

`autopilot` lives in [svtlv/autopilot](https://github.com/svtlv/autopilot). Its entry has the same `source` in both registries:

```json
"source": { "source": "git-subdir", "url": "https://github.com/svtlv/autopilot.git", "path": "plugin" }
```

- Give the entry no `ref`, `sha` or `version`. It then follows the default branch of that repository, so a release of the plugin needs a version bump there only.
- Change the code, tests, docs and backlog of autopilot in that repository, never here.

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

`.python-version` holds the development Python. CI runs only that version (`python-version-file` in `.github/workflows/tests.yml`); change it only when the project moves to another Python. Keep helpers backward compatible with the documented minimum (`Python 3.9+`). A skill that runs a Python helper tells the user to update Python to the latest stable version when the helper fails with a Python error.

## Path Portability

Never hardcode absolute paths inside hook commands or MCP server configs. Hook commands may use `${CLAUDE_PLUGIN_ROOT}` (also supplied by Codex for compatibility). Scripts should accept `${PLUGIN_ROOT}` first and fall back to `${CLAUDE_PLUGIN_ROOT}` or their own file location. Skill shell commands must resolve helpers from the active skill path because these environment variables are not guaranteed outside hooks. Codex hooks require trust review in the host before running.

## Large Helper Scripts

A skill helper script starts as one file. When it grows large, turn it into a package beside a thin entry point, as this plugin does:

| Entry point | Package |
|---|---|
| `partner-agents/skills/partner/scripts/partner.py` | `partner_agents/` |

- Keep the entry file at its old path: hooks, wrappers, briefings and detached processes start it. It only imports the package's `cli.main` and calls it; it defines no functions.
- Give the package a name that differs from the entry file. A package named `partner` would hide `partner.py` on `import partner`.
- Split the package by concern into small modules without import cycles. Keep the standard library only.
- Tests patch a name in the module that looks it up (`patch.object(session, 'ensure_waker')`), not in the entry file or the module that defines it.

## Running the Tests

```bash
python3 scripts/run_tests.py                # the unit run: every file not in INTEGRATION
python3 scripts/run_tests.py --integration  # only the INTEGRATION files
python3 scripts/run_tests.py --all          # every file: the CI command
python3 scripts/run_tests.py --by-class     # each test class in its own process (any set)
python3 -m unittest discover -s tests       # every test, one after the other
```

- `scripts/run_tests.py` runs each `tests/test_*.py` in its own process with its own temporary folder. By default, at most 4 run at a time (`--jobs N`). It prints the full log of each file that fails. The totals line names the set that ran: `unit`, `integration` or `all`.
- `INTEGRATION` in `scripts/run_tests.py` lists the slow test files, each with its reason: the tests start real processes and wait for them, kill or restart them, run end to end, or make many real Git repositories. No file is in it now. A new test file that starts real processes goes into `INTEGRATION` with its reason. Do not split a file between the sets.
- `.github/workflows/tests.yml` runs `--all` on Ubuntu, macOS and Windows, on each push to master and each pull request. Each system has one job. If Windows takes more than 15 minutes, remove slow tests first. `--shard K/N` runs every Nth test of each file, so several machines can share the tests.
- After each task and before its commit, run only the test files of the changed modules (`python3 -m unittest tests.test_<module>`). Also run an integration file when it tests the changed code and it is the only one that does. Run the unit run (`python3 scripts/run_tests.py`) once, in the last verify step of a plan or before a pull request. Do not run `--all` or `--integration` locally unless the user asks. The full suite runs in CI on the pull request, and a story merges only when CI passes.
- Keep the suite small. Add a test for a new behavior or a fixed bug, not for each wording or each value of the same branch.
- `SPLIT` in `scripts/run_tests.py` names a file whose tests take much longer than those of the other files, and the number of processes that share them.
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
