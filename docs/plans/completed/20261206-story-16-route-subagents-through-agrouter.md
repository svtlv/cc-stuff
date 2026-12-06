# Story 16: Route subagents through agrouter

## Overview

Add `AP route-agent`. Before each worker starts, the orchestrator asks agrouter for a model and an effort. The command maps them to the host's subagent options. An unknown value or an agrouter failure gives the host default. A watch-only worker gets the cheapest model and long blocking waits, with no agrouter call. Each decision is logged in the flow. The final report lists the model and effort of each subagent. The old backlog item for this work is deleted.

## Settled questions

- Q24, how to map an agrouter model id to a Claude Code `Agent` model. Answer: map by family. The agrouter decision gives a full id, for example `claude-haiku-5-5`. The Agent tool `model` enum is `sonnet`, `opus`, `haiku` and `fable`. The command lowercases the decision model and picks the one family word that it contains. It also accepts a catalog entry (`AP catalog`) whose `name` or `aliases` equal the decision model, and then uses that entry's family word. A bare alias such as `haiku` also matches. A value with no family word, or with two, gives the host default. For Codex, the model id passes as it is, and only when the host is Codex.
- Q25, how long the `route-agent` cache keeps a decision. Answer: for the flow, keyed by host, worker role and brief type. It is stored in `flows/<flow>/routes.json`. Failures are cached too, so one failing agrouter is not called again for each worker. Built-in default, no config key.

## Choices made in this plan

- The command takes `--flow`, `--role` and `--type` as well as `--brief-file` and `--host`. The cache key and the flow log need them. The brief is not parsed.
- `--type` has four allowed values: `watch`, `plan`, `run` and `review`. The CLI rejects any other value (argparse `choices`). `--role` is a role name that matches `[a-z][a-z0-9-]*`, for example `planner` or `watcher`. It is never a story id such as `story 3`. The CLI rejects a value with a space or capital. So the key is the same for all stories, and one decision serves all workers of that role and type in the flow. This is the intended cache from Q25. The first brief decides, and later briefs of the same role and type reuse it. Tell the orchestrator this in `orchestrator.md`.
- A watch-only worker (type `watch`) skips agrouter. It gets `haiku` with effort `low` on Claude Code, and `gpt-6-luna` with effort `low` on Codex. Its decision is logged with `by: rule`, not `by: agrouter`. The router catalog (`router_catalog`) has no prices: it gives only name, aliases, efforts and about. So `haiku` and `gpt-6-luna` are hardcoded as the cheapest. Before the rule uses one, it checks that the model is enabled in the catalog, because a repository config can disable it. If it is not enabled or the catalog is not readable, the host default applies.
- The agrouter call has a fixed 20 second timeout, a built-in value. The flow never waits for the router, so the wait at a worker start stays short even when agrouter hangs. A failure is cached, so the wait happens at most once for each role and type.
- Effort passes only when the router catalog lists it for that model. Otherwise the host default applies.
- Route entries are shown in the report's subagent section. They are not in the "decided without you" list.
- No small issue inside this scope was found while reading the code. No backlog item was added for this story.

## Overview of the flow

```
orchestrator --brief file--> AP route-agent
                                  |
                   watch type? --+-- yes --> cheapest model (rule)
                                  | no
                   cache hit? ---+-- yes --> cached decision
                                  | no
                                  v
                   agrouter --cli HOST --prompt-file --doc (decision only, 20 s)
                                  |
                   fail or unknown value --> host default
                                  | ok
                                  v
                   map to host options --> Agent call (model, effort)
```

Note: the router decides, with no Claude tokens. A failed or unknown answer gives the host default. The flow does not stop.

## Context

- Files involved:
  - `autopilot/skills/autopilot/scripts/autopilot_driver/cli.py`
  - `autopilot/skills/autopilot/scripts/autopilot_driver/common.py` (`log_decision`, `run_quiet`, `file_lock`, `flow_dir`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/capabilities.py` (`router_catalog`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/docsconfig.py` (`claude_docs`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/ini.py` (`cli_config_paths`, `merged`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/report.py`
  - `autopilot/skills/autopilot/references/orchestrator.md`
  - `autopilot/skills/autopilot/references/driver.md`
  - `autopilot/skills/autopilot/references/report.md`
  - `docs/backlog/20261201-autopilot-agrouter-subagent-model-routing.md`
  - `docs/backlog/README.md`
- Related patterns: a Python helper that calls agrouter through `common.run_quiet`; flow decisions written by `common.log_decision`; tests that patch the name in the module that uses it; a state folder for each test.
- Dependencies: agrouter 1.0.x in decision mode (`agrouter --prompt-file ... --doc ...` prints JSON and starts nothing). Python 3.9 and the standard library only.

## Development Approach

- **Testing approach**: Regular (code first, then tests)
- Complete each task fully before the next one.
- **CRITICAL: every task that changes code includes new or updated tests**
- Tests use a temporary `AUTOPILOT_STATE_DIR` and never call the real agrouter. Patch the agrouter run function.
- Tests and smoke tests never change, write or delete the live flow state. That is `/Users/svtlv/.local/state/autopilot` or the folder in `AUTOPILOT_STATE_DIR`. They also never touch worktree plan files or other worktrees.
- Each smoke test uses its own fresh `mktemp -d` path, stored in a new variable `TMP_STATE`, inside one shell call. It sets `AUTOPILOT_STATE_DIR` and `AGROUTER_CONFIG_DIR` to that path only for that command.
- Never run `rm` on `AUTOPILOT_STATE_DIR` or on any variable the runner set. Remove only `TMP_STATE`, the folder that the smoke test made.
- **CRITICAL: all tests must pass before starting next task**

## Implementation Steps

### Task 1: Routing module and the route-agent command

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/routing.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/cli.py`
- Create: `tests/test_autopilot_routing.py`

- [x] add `routing.py`: build the agrouter argv (`--cli claude|codex` for the host, `--prompt-file <brief>`, one `--doc` per routing doc from the runner config `claude_args`), run it in the repository root with `common.run_quiet` and a 20 second timeout
- [x] parse the JSON decision: read `cli`, `model` and `effort` at the top level; if `effective.model.value` or `effective.effort.value` exist, they take precedence. Any missing field, non-JSON output, timeout or non-zero exit is a fallback with a short reason. A `cli` that differs from the host is also a fallback
- [x] map the Claude decision by family as in Q24 (full ids such as `claude-haiku-5-5` give `haiku`); no match gives the host default; effort passes when the catalog lists it for the model
- [x] map the Codex decision: model id passes as it is when the decision `cli` is `codex`; effort passes when the catalog lists it
- [x] add the watch rule: no agrouter call, `haiku` (Claude) or `gpt-6-luna` (Codex), effort `low`, `by: rule`, only when the catalog enables the model; otherwise the host default
- [x] add the cache in `flows/<flow>/routes.json` under `file_lock`, key `host|role|type`, storing successes and failures
- [x] write one `decisions.jsonl` line per call with `common.log_decision` in the flow folder (`common.flow_dir(flow)`), not a session folder: `kind: route`, `by: agrouter` or `rule`, with role, type, host, model, effort, source, cached and reason. Check this path in the code
- [x] add `route-agent --flow ID --role R --type T --brief-file F --host claude|codex` in `cli.py`; validate `--type` and `--role` as set in the choices; print one JSON line with `model`, `effort`, `source` and `reason`; exit 0 on every fallback
- [x] write tests: the agrouter argv with `--cli` and docs; the cache (a second worker of the same role and type makes no new call); the watch rule for both hosts and when the catalog disables the model; Claude mapping with real full ids (`claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5`, `claude-fable-5-2`), a bare alias and a catalog alias; Codex mapping; a decision `cli` that differs from the host; top-level and `effective` fields; unknown model, unknown effort, timeout, no key, bad JSON; a failure cached once; `--type` and `--role` validation; the decision line in the flow log
- [x] run the test suite - must pass before task 2

### Task 2: Report shows the routed model of each subagent

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/report.py`
- Modify: `autopilot/skills/autopilot/references/report.md`
- Modify: `tests/test_autopilot_report.py`

- [x] add a `subagents` list to `AP report`: one entry for each `kind: route` decision, with role, type, host, model, effort, source and reason
- [x] leave `kind: route` entries out of `without_user`
- [x] add a "Subagents" section to the report template, one row for each subagent
- [x] write a test: a test flow with two workers of the same role and type (one cached) and one watch worker shows the model and effort of each
- [x] write a test for a flow that has `flow.json`: `read_decisions` reads the flow-level `decisions.jsonl`, and the route entries (with `session: None`) appear in `subagents`
- [x] run the test suite - must pass before task 3

### Task 3: The orchestrator routes each worker start

**Files:**
- Modify: `autopilot/skills/autopilot/references/orchestrator.md`
- Modify: `autopilot/skills/autopilot/references/driver.md`
- Modify: `autopilot/skills/autopilot/references/worker.md`

- [x] in "Start a Worker", add the step: write the brief to `<flow_dir>/briefs/<label>.md`, run `AP route-agent`, then start the worker with the returned model and effort (Claude Code: the Agent tool `model` and `effort`; Codex: its subagent options); omit a null value
- [x] in `orchestrator.md`, say that the role is a role name and not a story id, that the first brief decides for the role and type, and that the "short chunks" text (`--timeout 60`) does not apply to a watch worker
- [x] in `worker.md`, say that a worker of type `watch` blocks in `AP next --worker` with the default long timeout and does not poll in short chunks; the worker follows this file
- [x] add the `route-agent` command and its flags to `driver.md`
- [x] write a test that checks both files name `route-agent`, its flags, the allowed `--type` values and the watch rule (`worker.md` too) (same style as the layout tests)
- [x] run the test suite - must pass before task 4

### Task 4: Delete the agrouter backlog item

**Files:**
- Delete: `docs/backlog/20261201-autopilot-agrouter-subagent-model-routing.md`
- Modify: `docs/backlog/README.md`

- [x] delete the item file
- [x] remove its line 18 from `docs/backlog/README.md` and renumber the list after it
- [x] remove the link at line 29 of `docs/backlog/20261201-autopilot-jev-flow-decisions.md` and the link at line 25 of `docs/backlog/20261201-autopilot-partner-flow-expert.md`; keep the idea in plain words where it still helps
- [x] run `grep -rn "agrouter-subagent-model-routing" docs autopilot README.md`; only this plan and the epic design may still name the file
- [x] run the test suite - must pass before task 5

### Task 5: Verify acceptance criteria

- [x] run `python3 -m unittest discover -s tests` - all must pass
- [x] run `python3 scripts/validate_plugins.py`
- [x] run `claude plugin validate ./autopilot`
- [x] smoke test, in ONE shell call: run `TMP_STATE=$(mktemp -d)`, then run `AUTOPILOT_STATE_DIR="$TMP_STATE" AGROUTER_CONFIG_DIR="$TMP_STATE/agrouter" AP route-agent ...` with no key. The agrouter call fails (it exits non-zero with no key), and the command prints the host default with a reason. Use only `TMP_STATE` for both variables. Do not touch the live state folder or any worktree. Then remove only `TMP_STATE`.
- [x] check that the new module uses only the standard library and that `ast` parses it as Python 3.9
- [x] check that no test or smoke test wrote to `/Users/svtlv/.local/state/autopilot`

### Task 6: Update documentation

- [x] update `autopilot/README.md` if it lists the driver commands
- [x] update `AGENTS.md` only if an internal pattern changed (it did not)

## Post-Completion

- Run one real decision with the user's classifier key in a test repository. It spends classifier tokens, so ask before doing it.
- Check that the Claude Code Agent tool still lists the four aliases `sonnet`, `opus`, `haiku` and `fable` before the next release.
