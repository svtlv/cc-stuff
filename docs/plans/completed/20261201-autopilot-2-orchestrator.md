# Autopilot 2.0.0: orchestrator, design flow with parallel steps, docs layout and a modular driver

## Overview

Autopilot 2 turns the main chat into an orchestrator. The orchestrator starts subagents ("workers"), keeps every session alive, relays the critical questions of every worker to the user one at a time, and writes the final report. Workers do the work and never talk to the user.

A new triage step chooses between two paths:

- SIMPLE: one worker runs the flow of today: plan with ralphex, explain, decide, run, publish.
- COMPLEX: a design worker writes the epic `docs/designs/<YYYYMMDD>-<slug>.md` in the svtlv format. It works like the ralphex plan mode: it asks clarifying questions (the critical ones go to the user), shows a draft, revises it on feedback, and writes the file only after acceptance. The design gives the overall design and a high-level plan: one story (implementation step) per future plan, with its scope, dependencies and "Done when", as in svtlv §11. After the user approves it, one worker runs each story: plan, run, publish. Stories without a dependency between them run in parallel, each in its own worktree. A story starts only after all its dependencies are merged.

Terms (used in every user-facing text: skills, questions, update lines, reports):

| Term | Artifact | Where |
|---|---|---|
| Epic | a design document | `docs/designs/<YYYYMMDD>-<slug>.md` |
| Story | one implementation step of the epic = one ralphex plan | `### Story <id> — <title>` in the epic, then `docs/plans/<YYYYMMDD>-<slug>.md` |
| Task | one `### Task N:` section of a plan | inside the plan file |

Driver command and JSON names keep `design` and `step` (`AP design ...`, `steps`), so the code stays stable; the skills, questions and reports say epic, story and task.

```
 user ◄──► orchestrator (main chat) ◄── AP flow next ◄── driver state: <state>/flows/<flow>/
                │ starts, watches, restarts                         ▲
                ▼                                                   │ question add · design step · backlog add
          worker subagents ── AP plan | run | publish | design ... ─┘
```

**Note:** the orchestrator only watches the flow and relays questions. Workers run the driver commands. The driver keeps the flow state, the question queue and the step states on disk, so a lost worker or a lost chat can continue.

```
 base ──► epic/<slug> ──┬── feature/<slug>-2-<story> ── PR into epic/<slug> ──┐ driver merges
                        ├── feature/<slug>-3-<story> ── PR into epic/<slug> ──┤ (local, no wait
                        ├── feature/<slug>-4-<story> ── PR into epic/<slug> ──┤  for a person)
                        │                                                     ▼
                        └─ after 2, 3, 4 merged ─► feature/<slug>-5-<story> ── PR ─► merge
 epic/<slug> ── one final PR ──► base
```

**Note:** this is the answer to the critical question about dependent stories. Each story has its own branch and pull request into the integration branch `epic/<slug>` (named after the epic). The driver merges a finished step at once, so dependent steps do not wait for a person. The final pull request into the base branch is the review gate.

Before the v2 features, the 5582-line `autopilot.py` becomes a package of small modules, with no change in behaviour. All 155 existing tests must pass after each refactor task.

The release is version 2.0.0: both plugin manifests, every skill `metadata.version`, the plugin README, the root README table and the marketplace entries.

## Decisions Made While Planning

| # | Decision | Why |
|---|---|---|
| 1 | Integration branch `epic/<slug>` per epic (design). Each step branch starts from it and opens its own PR into it. The driver merges a finished step locally and pushes `epic/<slug>`. One final PR goes into the base branch. | User answer. The push after each merge keeps each step PR diff small; GitHub then shows the step PR as merged. |
| 2 | Questions go through a driver-level question queue per flow (`AP question add/wait/answer`). The worker waits on its own question; the orchestrator watches the queue with `AP flow next`. | It works for parallel workers, in Claude Code, Codex and inline mode. Unattended defaults run in the driver, so a lost orchestrator does not block a worker. |
| 3 | The queue serves one question at a time. Only the oldest open question (the head) has a running response timer, and that timer starts when the orchestrator confirms it showed the question (`question shown`). | The user sees one question at a time, and no question expires before it is shown. |
| 4 | Step plans of a COMPLEX flow have no implement-or-stop question. The approved design is the consent. A step plan that changes the scope of its step asks a critical question. | The request lists "plan + run + publish" for steps. Fewer long waits. |
| 5 | At most 3 steps run at the same time (fixed constant, not a setting). | Rate limits. Response times stay the only autopilot setting. |
| 6 | The package is `scripts/autopilot_driver/` beside a thin `scripts/autopilot.py`. | A package named `autopilot` would hide the script on `import autopilot`. This follows `partner-agents` (`partner.py` + `partner_agents/`). |
| 7 | Workers watch with `next --worker`: they hold a separate worker lease, not the chat watcher lease, and do not take the owner role or the update lines. `flow next` holds the flow watcher lease and gives the update lines of all flow sessions to the orchestrator. | Workers cannot post to the user. A worker lease is no proof that the chat watches, so the Stop hook and the wake line still reach the orchestrator chat. |
| 8 | `AP backlog add` writes files only. `publish` commits the flow's backlog files before it pushes. | No commit while the runner works in the same folder. |
| 9 | The design worker works like the ralphex plan mode: clarifying questions one at a time (critical ones through the queue to the user, trivial ones answered at once and logged), then a design draft with accept / revise / edited / reject, revised until accepted, then the file. The design stays high level: architecture, components, decisions and stories; tasks belong to the story plans. | User revision 1 (2026-12-01): "it should work like plan mode and ask user about critical design questions, but in the style to provide overall design and high-level plan designs like in svtlv". |
| 10 | Terms: design = epic, plan = story, task in the plan = task. User-facing text uses them; the integration branch is `epic/<slug>`; new epics use `### Story <id>` headings, and `### Step <id>` (svtlv) still parses. | User revision 1 (2026-12-01). |

## Context

- Files involved:
  - `autopilot/skills/autopilot/scripts/autopilot.py` (5582 lines, to split)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/` (new package)
  - `autopilot/skills/*/SKILL.md`, `autopilot/skills/autopilot/references/*.md`
  - `autopilot/skills/autopilot-design/` (new skill)
  - `autopilot/hooks/hook.sh` (calls `scripts/autopilot.py hook`, must keep working)
  - `autopilot/.claude-plugin/plugin.json`, `autopilot/.codex-plugin/plugin.json`, `autopilot/README.md`
  - `.claude-plugin/marketplace.json`, `.agents/plugins/marketplace.json`, `README.md`, `AGENTS.md`
  - `tests/test_autopilot.py` (imports `autopilot`, patches about 75 names), `tests/test_host_compatibility.py` (expects `validate(ROOT) == (4, 11)`)
  - Reference project (read-only): `/Users/svtlv/Projects/svtlv/docs/designs/20261104-multi-user-digest.md` (head status table, sections, §11 step format with graph and Note), `/Users/svtlv/Projects/svtlv/docs/backlog/` (item files and `README.md` navigation), `/Users/svtlv/Projects/svtlv/AGENTS.md`
- Related patterns:
  - thin entry + package: `partner-agents/skills/partner/scripts/partner.py` and `partner_agents/`
  - flow ids (`--flow`), `ask-timer`, `log_decision`, `recommend`/`extend` deadlines, the watcher lease (`watcher.json`, `seen.json`), `to-post.json` for the Stop hook
  - `prepare_worktree`, `sibling_path`, `run_names` (`{type}/{slug}`), `check_plan` (verdict, problems, warnings)
- Dependencies: none new. Standard library only, Python 3.9+, macOS, Linux and Windows.

## Development Approach

- **Testing approach**: Regular (code first, then tests). The refactor tasks keep the existing tests as the safety net and only change their import and patch targets.
- Complete each task fully before moving to the next.
- Tasks 1–3 move code only. Do not change behaviour, output, command names, flags or file paths.
- Patch rule: a test patches a name in the module that looks it up. Call the few shared helpers that tests stub across modules (`WINDOWS`, `run_quiet`, `git_root`, `writable`, `pid_alive`, `win_pid_alive`, `kill_tree`) through their module, for example `common.run_quiet(...)`, so one patch covers every caller.
- `SCRIPT` must stay the path of `scripts/autopilot.py`: the supervisor, the shims and the hook text start it.
- Skills follow `AGENTS.md`: third-person descriptions with trigger phrases, imperative bodies, lean `SKILL.md` with `references/`, Claude and Codex hosts, ASD-STE100 output language.
- Test commands: `python3 -m unittest discover -s tests` and `python3 scripts/validate_plugins.py`.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**

### Module Map

| Module (in `autopilot_driver/`) | Concern (code from `autopilot.py`) |
|---|---|
| `common.py` | constants (with the stall, heartbeat and wake times and `WRAPPER_MARKER`), `SCRIPT`, emit/die/now, JSON files, `log_decision`, `run_quiet`, `command_kwargs`, `find_cli`, `git_root`, `writable`, `state_root`, `detect_host`, session dirs, process helpers, `kill_tree`, `detach_kwargs`, `clean_line` |
| `patterns.py` | runner-output regexes, `PHASES`, review questions, version minimums |
| `timing.py` | durations (`go_duration`, `parse_duration`, `fmt_duration`), `POLICY`, `autopilot_config`, `load_policy`, `clock`, `policy`/`timer`/`ask-timer` commands |
| `limits.py` | reset parsing, `limit_view` (the limit wording regexes stay in `patterns.py`) |
| `ini.py` | `ini_set`, `ini_active`, `redact`, config paths (`cli_config_paths`, `router_config_paths`, `router_log_path`), `merged`, `config-set`/`config-show`/`config-unset` |
| `templates.py` | config templates, `comment_out_values`, `config_state`, `config-init`, `install-wrapper` |
| `docsconfig.py` | wrapper parsing, `claude_docs`, `doc_drift`, `set-docs` |
| `updates.py` | release lookup, `tool_info`, `runner_version`, install source, update cache, pending and skipped updates |
| `capabilities.py` | Claude/Codex status, executor fallback, plan review support, review capability, `spec_mode`, spec problems, router catalog, `catalog` |
| `doctor.py` | `tracked_state`, repo configs, `doctor`, `config-summary`; the config paths, `merged` and `tool_info` live lower (`ini.py`, `updates.py`), so `capabilities.py` and `doctor.py` do not import each other |
| `plancheck.py` | `check-plan`, `plan-rev` |
| `sessions.py` | `list`, shims, `require_tools`, `start_session`, `plan`/`plan-review`/`run` |
| `wake.py` | `host_session_id`, terminals, `own_tab`, `wake_argv`, `notify`, `wake_mode` |
| `events.py` | model setup and labels, step phrases, `steps_summary`, `event_line` |
| `watch.py` | `report()`, `events_since`, `watch_status`, `watch`, `wait`/`next`/`watch-status`, `next_text`, `one_line`, `note_to_post` (writes `to-post.json`) |
| `answers.py` | `open_prompt`, `build_answer`, `answer`/`recommend`/`extend`/`skip-review`/`log` |
| `hooks.py` | unposted to-post lines, transcript check, `runs_needing_attention`, `hook`, `mark-reported` |
| `worktree.py` | porcelain and dirty snapshots, flow baseline, `session_changes`, `restore_paths`, `worktree_of` |
| `place.py` | `default_branch`, `plan_branch`, `run_work`, `implementation_place`, `sibling_path`, `run_names`, `pr_title`, `prepare_worktree` (it needs the names here and the snapshots in `worktree.py`, so it lives above both), `place` |
| `publish.py` | `remote_host`, `publish` |
| `report.py` | `session_steps`, `router_selections`, `report` |
| `control.py` | `stop`, `resume`, `_shim` |
| `cli.py` | argparse `build_parser` and `main` (the help text is the `autopilot.py` docstring, passed as `description`) |
| `supervisor/` | `core.py` (state, launch, spawn, attempt, classify, run loop, kill, `ResumeBlocked`), `scan.py` (reader, lines, review lines, model and router selections), `limits.py` (limit episodes, `wait_out_limit`), `prompts.py` (prompts, inbox, deliver, deadlines, `describe_prompt`, `fallback_answer`), `progress.py` (plan progress, steps, heartbeat, commits, done), `attention.py` (needs chat, wake, linger, superseded); `__init__.py` composes `Supervisor` from these mixins, holds `cmd_supervise` and re-exports `ResumeBlocked`, `describe_prompt`, `fallback_answer` (they live in the mixin modules that use them, so no mixin imports the package `__init__`; `log_decision` is in `common.py`: sessions, answers and publish call it too) |
| v2: `layout.py`, `backlog.py`, `design.py`, `flows.py`, `steps.py`, `questions.py` | docs layout, backlog items, design parsing, flow state and watch, step branches and merges, question queue |

## Implementation Steps

### Task 1: Package skeleton and the setup-side modules

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/__init__.py`, `common.py`, `patterns.py`, `timing.py`, `limits.py`, `ini.py`, `templates.py`, `docsconfig.py`, `updates.py`, `capabilities.py`, `doctor.py`, `plancheck.py`, `sessions.py` (session discovery only)
- Modify: `autopilot/skills/autopilot/scripts/autopilot.py`, `tests/test_autopilot.py`

- [x] create the package and move the code of the setup-side modules from the Module Map without changes to logic, output or messages
- [x] move session discovery first: `list_sessions` and the helpers it calls go into `sessions.py` in this task, because `cmd_doctor` calls `list_sessions`; `doctor.py` imports it from `sessions.py`, and Task 2 adds the rest of `sessions.py`
- [x] keep `SCRIPT` pointing at `scripts/autopilot.py`; keep the module docstrings short and add a one-line docstring per module
- [x] in `autopilot.py`, import the moved names from the package so the remaining code works unchanged
- [x] change `tests/test_autopilot.py` to import the moved modules and patch names where they are looked up (patch rule above)
- [x] check that `python3 autopilot/skills/autopilot/scripts/autopilot.py doctor --json` still runs after this task (session discovery comes from `sessions.py`)
- [x] run `python3 -m unittest discover -s tests`: all 155 tests pass - must pass before task 2 (157 with the 2 new layout tests)

### Task 2: Run-side modules and the thin entry point

**Files:**
- Create: `wake.py`, `events.py`, `watch.py`, `answers.py`, `hooks.py`, `worktree.py`, `place.py`, `publish.py`, `report.py`, `control.py`, `cli.py`, `supervisor/__init__.py` (the `Supervisor` class moved as one block for now)
- Modify: `autopilot_driver/sessions.py` (add the rest of its Module Map concern), `autopilot/skills/autopilot/scripts/autopilot.py`, `tests/test_autopilot.py`

- [x] move the remaining code into the run-side modules; `autopilot.py` keeps only the docstring, the `sys.path` setup and `sys.exit(main())`
- [x] keep the CLI help text: `main()` uses the module `__doc__` as the parser description, so `cli.py` takes the same text (for example, the `autopilot.py` docstring passed to `main` or moved word for word) and `prog='autopilot.py'` stays
- [x] make sure `python3 autopilot.py <command>`, `_supervise`, `_shim` and `hook` still work from any cwd, and on Windows through `py -3` (checked on macOS; the entry has no OS-specific code, Windows is covered by CI only)
- [x] change the tests (and the fake runner, which only imports the driver) to the new modules; replace `autopilot.SCRIPT` and `autopilot.py` references
- [x] add a test that the parser still has every v1 command and flag (hard-coded list taken from the current `main`), and a test that the `--help` output equals the v1 output (text captured from the current `main` before the move)
- [x] run the full test suite: all tests pass - must pass before task 3 (161: 157 + 4 in `tests/test_autopilot_cli.py`)

### Task 3: Split the supervisor and guard the layout

**Files:**
- Create: `autopilot_driver/supervisor/core.py`, `scan.py`, `limits.py`, `prompts.py`, `progress.py`, `attention.py`
- Modify: `autopilot_driver/supervisor/__init__.py`, `tests/test_autopilot.py`, `autopilot/skills/autopilot/references/driver.md`
- Create: `tests/test_autopilot_layout.py`

- [x] split `Supervisor` into the mixin modules of the Module Map; `supervisor/__init__.py` composes the class with the same name, attributes and method names (all 56 methods byte-identical to v1)
- [x] update `SupervisorUnits` and the other supervisor tests to patch the right modules (existing patches target `common`, stdlib modules and instances, so they stay; new test patches `supervisor.attention`)
- [x] add `tests/test_autopilot_layout.py`: every package module has 600 lines or fewer, `autopilot.py` has 40 lines or fewer, every module parses with `ast.parse(..., feature_version=(3, 9))`, and every import is the standard library or the package (skip that check when `sys.stdlib_module_names` is missing)
- [x] add a "Code Layout" table (module → concern) to `references/driver.md`
- [x] run the full test suite - must pass before task 4 (170 pass, 1 skipped on Python 3.9: the stdlib import check needs 3.10+)

### Task 4: Docs layout and planner context

**Files:**
- Create: `autopilot_driver/layout.py`, `tests/test_autopilot_v2.py`
- Modify: `autopilot_driver/cli.py`, `doctor.py`, `sessions.py`

- [x] `layout.py`: detect `docs/designs`, the plans folder (the effective `plans_dir`, default `docs/plans`), `<plans>/completed`, `docs/backlog` (+ `README.md`), optional `docs/architecture`, `CLAUDE.md`, `AGENTS.md`; return `context_files` (`CLAUDE.md`, `AGENTS.md`, `docs/architecture/*.md` that exist)
- [x] `AP layout [--create]`: print the layout JSON; `--create` makes the missing folders (`.gitkeep` in empty ones) and a `docs/backlog/README.md` navigation skeleton; it never creates `docs/architecture` and never puts designs under the plans folder
- [x] `doctor --json` adds `docs_layout`
- [x] `plan` appends a context block to the description: read the context files before planning, and the side-finding rule (small fix in scope now, else a backlog item in `docs/backlog/`); `--no-context` turns it off
- [x] tests: detection with and without each folder, `--create` on an empty repo, a custom `plans_dir`, the context block in the runner argv, `--no-context`
- [x] run the full test suite - must pass before task 5 (182 pass, 1 skipped: 170 + 12 in `tests/test_autopilot_v2.py`)

### Task 5: Backlog items

**Files:**
- Create: `autopilot_driver/backlog.py`, `tests/test_autopilot_backlog.py`
- Modify: `autopilot_driver/cli.py`, `common.py`, `publish.py`

- [x] add `common.file_lock(path)`: a cross-platform lock file (`O_EXCL`, retry, stale-lock timeout); the lock file holds the owner pid and start time; after the timeout, the lock is reclaimed only when the owner process has exited (`common.pid_alive`), so a slow push never lets a second merge start; the flow files of Task 7 use the same helper
- [x] `AP backlog add --title T --slug S --worth yes|no|later --priority P1|P2|P3 --finding-key K [--where path:line] --evidence-file F --criterion TEXT... [--related TEXT] [--flow ID]` writes `docs/backlog/<YYYYMMDD>-<slug>.md`: frontmatter (`worth`, `added` YYYY-MM-DD, optional `where`, `finding_key`, `priority`), H1 title, `## Evidence`, `## Acceptance criteria` (checkboxes), `## Related work`
- [x] refuse a second item with the same `finding_key` (return the existing file); refuse a bad worth or priority value
- [x] deduplicate by flow: with `--flow`, check and write the flow record (`backlog.json` in the flow folder, shared by all worktrees) under `common.file_lock`; a `finding_key` that the flow already has returns the existing item and writes no file, also when the first item is in another worktree of the flow
- [x] keep every reserved item recoverable: the flow record stores the full item text, the step and the item state (`written`, `merged`); when the step of the first item failed or never merged, a `backlog add` with the same key writes the stored item into the current worktree and moves the record to the current step; `design publish` (Task 8) writes the stored items of steps that never merged into the integration worktree, so no reserved key points to a lost file
- [x] update `docs/backlog/README.md`: add a link line under the heading for its `worth` value, create the heading when it is missing, keep all other text, skip a link line that already exists; in a step worktree of a COMPLEX flow, `backlog add` writes only the item file, and `design merge` (Task 8) updates the navigation in the integration worktree, so parallel steps never change the same README lines
- [x] `AP backlog list [--flow ID]` lists items
- [x] `publish` commits the flow's uncommitted backlog files in one `docs(backlog): add N item(s)` commit before the push, and returns them
- [x] tests: file format, README update with and without headings, no duplicate link line, duplicate key, the same key from two worktrees of one flow gives one file, bad values, flow record, an item of a failed step written again from the flow record, the lock under two threads, a stale lock of a live owner that is not reclaimed, a stale lock of an exited owner that is reclaimed, and the publish commit with the real Git and bare-remote fixture of the `Publish` tests (check that the backlog commit reaches the remote)
- [x] run the full test suite - must pass before task 6 (209 pass, 1 skipped: 182 + 27 in `tests/test_autopilot_backlog.py`)

### Task 6: Design documents: steps, check, dependency waves

**Files:**
- Create: `autopilot_driver/design.py`, `tests/test_autopilot_design.py`
- Modify: `autopilot_driver/cli.py`

- [x] parse the story list: `### Story <id> — <title>` or `### Step <id> — <title>` (svtlv; both keywords, id `\d+[a-z]?`, em dash or hyphen), then `**Depends on:** none | <id>, <id>` and `**Done when:** <text>`; the scope is the rest of the step section
- [x] `AP design check FILE`: `verdict` (`ready` or `redesign`), `problems` (no steps, duplicate id, unknown dependency, a cycle, missing Depends on or Done when, missing required section: status table, Goal, Non-goals, Today, Target architecture, Implementation steps with a graph code block and a Note, Open questions, Decision log), `steps`, `waves`
- [x] `waves(steps)`: topological layers; `ready(steps, states)`: queued steps whose dependencies are all `done`, at most 3 active steps at a time
- [x] render the story table (Story, Title, Depends on, State, Plan, Branch, PR) between `<!-- autopilot:steps -->` and `<!-- /autopilot:steps -->` under the head table; insert the markers when missing; never parse the table back
- [x] the svtlv example design has no `**Depends on:**` lines, and its Step 8 has no `**Done when:**` line; `design check` reports each missing field per step with a fix hint, and `design-format.md` (Task 13) documents the conversion: take `Depends on` from the §11 graph and add one `Done when` per step
- [x] add `tests/fixtures/svtlv-design-example.md` (a full copy of the svtlv example design with every required section, not only the steps part) and its converted copy (`svtlv-design-example-converted.md`; the operator's name and Telegram id are replaced, because this repository is public); test that the copy gives `redesign` with exactly the missing `Depends on` and Step 8 `Done when` problems, and the converted copy gives `ready` with the waves of the §11 graph
- [x] tests with an svtlv-like fixture that is a complete design (every required section; steps 1 → 2, 3, 4 → 5 → 6a → 6b, 7 after 3 and 6a): waves, ready sets, cycle and unknown-dependency errors, ids with letters, `### Story` and `### Step` headings in one parser, table render and re-render, and one missing-section problem per required section removed from the complete fixture
- [x] run the full test suite - must pass before task 7 (245 pass, 1 skipped: 209 + 36 in `tests/test_autopilot_design.py`)

### Task 7: Flow state and step states

**Files:**
- Create: `autopilot_driver/flows.py`
- Modify: `autopilot_driver/cli.py`, `common.py`, `design.py`, `sessions.py`, `worktree.py`, `supervisor/attention.py`, `tests/test_autopilot_design.py`

- [x] use one shared state root for all worktrees: when the home state folder is not writable, the `state_root()` fallback uses the common Git folder (`git rev-parse --git-common-dir`, made absolute) instead of `--absolute-git-dir`, which is a different folder in each linked worktree; so workers and the orchestrator see the same flow
- [x] make the state root absolute for every process of a flow: `state_root()` resolves a relative `AUTOPILOT_STATE_DIR` once, `flow start` prints the absolute state root, and the orchestrator passes `AUTOPILOT_STATE_DIR=<absolute path>` to every worker brief and runner launch, so a relative value never resolves separately in each worktree
- [x] flow folder `<state>/flows/<flow>/` with `flow.json` (kind `simple`/`complex`, task, owner chat, tab, repo, base branch, created, design, steps, stage, workers); every write goes through `common.file_lock` (Task 5), because parallel workers write
- [x] `AP flow start --kind simple|complex --task TEXT` and `AP flow status --flow ID`; `flow start` captures the dirty-file baseline (`dirty_snapshot`) in `flow.json`, and `flow_baseline(flow)` reads it from there first (then from the sessions as in v1), so a SIMPLE run started with `--flow` moves the same files to its worktree as in v1
- [x] worker claims: `AP flow claim --flow ID --worker LABEL --stage triage|design|design-review|plan|explain|decide|run|publish|merge|report [--step N]` records the worker, stage, step, claim time and restart count in `flow.json` before any runner starts; a new claim for the same stage and step after a lost worker increments the restart count; `AP flow release --flow ID --worker LABEL` ends a claim; `flow status` shows the flow stage, the claims and the restart counts, so a new chat can resume the design, the explanation or the publish step
- [x] `AP design step N --flow ID --state queued|planning|running|failed|blocked [--reason T] [--plan P] [--session SID] [--pr URL]`: check the transition, refuse `done` (only `design merge` sets it, Task 8), mark the dependents of a failed step `blocked`, allow `failed`/`blocked` → `queued` for a retry, and return `ready`
- [x] sessions started with `--flow` take the owner chat and tab from `flow.json` when it exists; `superseded_in_flow` compares only sessions of the same step
- [x] `plan --flow ID --step N` without `--desc` builds the description from the design step (design path, title, scope, Depends on, Done when, and the rows of the Open questions table assigned to the step, which `design.py` reads by the step column or a `Step <id>` mention) plus the context block
- [x] tests: flow writes under two threads, the step description with its assigned open questions, the same state root from a relative `AUTOPILOT_STATE_DIR` in the main folder and in a linked worktree, transitions, `--state done` refused, blocked dependents and retry, owner inheritance, the step description, superseded per step, the same state root from the main folder and a linked worktree when the home state folder is not writable, the baseline from `flow start` used by a SIMPLE worktree move, claims and restart counts read back by a new `flow status` (21 tests in the new `tests/test_autopilot_flows.py`, because `flows.py` is a new module; the 6 open-question and step-description tests are in `tests/test_autopilot_design.py`)
- [x] run the full test suite - must pass before task 8 (272 pass, 1 skipped: 245 + 6 + 21)

### Task 8: Integration branch, step worktrees, merges and the final pull request

**Files:**
- Create: `autopilot_driver/steps.py`
- Modify: `autopilot_driver/cli.py`, `publish.py`, `worktree.py`, `control.py`, `backlog.py`, `tests/test_autopilot_design.py`

- [x] `AP design start FILE --flow ID`: run `design check`; check publishing access first (a remote, and `gh` or `glab` installed and signed in for its host) and refuse to start without it, because every step merge needs a PR; create `epic/<slug>` from the base branch and its worktree `<parent>/workspaces/<repo>/<Design-title>`, copy the design file and the required configuration (`.ralphex/config`, `.agrouter/config`, `.autopilot/config` when they are not tracked) there and commit only the design file; do not reuse the flow-file move of `prepare_worktree`, which moves every path changed since the baseline; push the branch, mark all steps `queued`, return `ready`
- [x] `AP design worktree N --flow ID`: under the flow lock, refuse when a dependency is not `done` or when 3 steps are active (`planning`, `running`, `merging`), and set the step to `planning` before the lock is released, so the step and its slot are reserved together; then create branch `{type}/<slug>-<id>-<step-slug>` from the current `epic/<slug>` in `<parent>/workspaces/<repo>/<Design-title>-<id>`; a failed create sets the step back to `queued`
- [x] `run --step N` and `publish --step N` record the session and the PR; `publish --step` uses `epic/<slug>` as the base and records the pushed step branch commit (`published_sha`) in the step state
- [x] require the recorded base for design PRs: `publish --step` and `design publish` use the base recorded in `flow.json` (`epic/<slug>` or the flow base branch) and never fall back to the default branch; when that base is missing on the remote, they fail with a clear error; before they reuse an open PR for the head branch, they read its base (`gh pr view --json baseRefName`, `glab mr view` target branch) and fail when it differs from the recorded base
- [x] `resume` keeps the step link: `cmd_resume()` passes the extra session metadata (`step`, `design` and the other non-v1 keys) to `start_session`, so the replacement session stays linked to its step
- [x] `AP design merge N --flow ID`: one merge at a time (flow lock); first verify the completed run: the step's last run session ended `done`, its PR and `published_sha` are recorded, and `published_sha` is not an ancestor of `epic/<slug>`; then `git merge --no-ff <published_sha>` in the integration worktree (never the current local step head, which can change after the publish), update the backlog README navigation for the step's items (Task 5), render the step table with the step `done`, commit, push `epic/<slug>`, and only then set `done` on disk and return `ready`; on a conflict run `git merge --abort`, set `blocked` with the conflicting files
- [x] a retry of `design merge` after an interruption reconciles Git, the remote and disk: before the merge, store `merging` with `published_sha` in `flow.json`; on a retry, skip the merge when `published_sha` is already an ancestor of `epic/<slug>`, render and commit the table and README only when they differ, push when the local `epic/<slug>` is ahead of the remote, then set `done`; a retry never makes a second merge commit
- [x] `AP design publish --flow ID --body-file F`: the final PR from `epic/<slug>` into the base branch, a draft when a step is not `done`; before the PR, write the stored backlog items of steps that never merged (Task 5) into the integration worktree and commit them
- [x] tests with temporary git repos and a bare remote: start, start refused without a remote or without a signed-in `gh`, start that moves no other dirty file, two parallel step worktrees, four `design worktree` calls from threads that reserve only 3 steps, merge order, a dependent step from the merged head, a conflict that blocks, the table commit, README navigation after two parallel merges without a conflict, a merge refused for a step without a finished run, a merge of `published_sha` when the local step head moved after the publish, a retry after an interruption after the merge, after the commit and after the push (one merge commit, `done` at the end), a missing remote base that fails, a reused PR with a wrong base that fails, a resumed step session that keeps its `step`, the final PR call (`gh` mocked) (20 tests in the new `tests/test_autopilot_steps.py`, because `steps.py` is a new module; `worktree.py` needed no change: `worktree_of` is reused)
- [x] run the full test suite - must pass before task 9 (292 pass, 1 skipped: 272 + 20)

### Task 9: Question queue

**Files:**
- Create: `autopilot_driver/questions.py`, `tests/test_autopilot_questions.py`
- Modify: `autopilot_driver/cli.py`, `flows.py`, `answers.py`, `timing.py`, `supervisor/prompts.py`

- [x] `AP question add --flow ID --from LABEL --question T [--option O...] [--recommend N|--recommend-text T] --reason T --decision KEY [--details-file F] [--session SID --prompt PID]` writes `questions/<qid>.json`; with `--session` it records the exact prompt ID and copies the prompt kind and options from that prompt; a free-text question (`question` kind, or no options) can have no recommendation: it then waits for an answer and never expires, as the v1 `text` policy does; `choice`, `yesno` and `draft` questions need a recommendation (also added: `--kind question|choice|yesno|draft` for a question without `--session`, because the design draft of Task 13 and the triage question have no session prompt; the question ID is `<flow>.q<N>`, so the QID commands need no `--flow`)
- [x] the queue controls worker prompt deadlines from creation: a session started for a flow worker has `queue_prompts` in `session.json`, and the supervisor gives each new prompt of that session no deadline and no reminder of its own (`deadline: None`, `queue: true`) when it creates the prompt, so its own timer never runs before `question add`; `handle_prompt()` leaves out the `queue` field when it compares the stored prompt with the fresh parse on each poll, so the prompt ID stays stable (every session of a flow with `flow.json` gets `queue_prompts`: `flows.queue_prompts()`)
- [x] bind each answer to its prompt: delivery checks that the open session prompt has the recorded prompt ID; a different or dropped prompt makes the question `stale` and nothing is sent; every queue call also marks an open session question stale when its prompt is gone, so it never blocks the head
- [x] queue choices keep the inputs that `build_answer` needs: a `yesno` prompt has the options `yes`/`no` (mapped to `--yes`/`--no`); a `draft` prompt has the options `accept`/`revise`/`edited`/`reject` (mapped to `--action`), and `revise` needs `--text` with the revision text (refused without it, also for a recommendation); `choice` and `question` prompts map to `--choice`/`--text` as in v1; a recommendation that `build_answer` cannot use is refused at `question add`
- [x] FIFO queue: only the head can have a deadline; the head timer starts at delivery, when the orchestrator runs `AP question shown QID` after it shows the question (policy timeout and reminder of its `--decision` key); a head that is not shown never expires; expiry is checked by every queue call, takes the recommendation (`by auto`, minutes waited) and logs it; the reminder time of the head is stored for `flow next` (Task 10)
- [x] the v1 controls: `AP question extend QID --by D` gives more time ("wait"), and `AP question extend QID --never` switches the auto-answer off ("no auto-answer"), as `extend` does for a session prompt
- [x] `AP question wait QID [--timeout S]` (worker), `AP question answer QID (--choice N | --action accept|revise|edited|reject | --text T) [--text T] --by user|agent [--reason T]` (`--action revise` takes the revision text in `--text`), `AP question list --flow ID`; an answer for a `--session` question is also delivered to that session prompt through `build_answer`
- [x] add policy keys `triage` (15 min) and `design` (60 min, reminder 15 min)
- [x] tests: FIFO order and one running timer, no expiry before `question shown`, expiry with recommendation, `extend --by` and `--never`, no supervisor deadline for a `queue_prompts` session prompt, the same prompt ID over many polls of a `queue_prompts` session, delivery to a session prompt with the right prompt ID, stale question for another prompt ID, each prompt kind (`yesno`, `draft` with `--action revise --text` feedback delivered to the prompt, `choice`, `question`), a free-text question without a recommendation that waits and never expires, a refused bad recommendation, new policy keys and overrides
- [x] run the full test suite - must pass before task 10 (312 pass, 1 skipped: 292 + 20 in `tests/test_autopilot_questions.py`)

### Task 10: Flow watcher, worker leases and wake paths

**Files:**
- Create: `autopilot_driver/flowwatch.py`, `tests/test_autopilot_flowwatch.py`
- Modify: `autopilot_driver/cli.py`, `flows.py`, `watch.py`, `questions.py`, `steps.py`, `publish.py`, `backlog.py`, `hooks.py`, `wake.py`, `supervisor/attention.py`, `tests/test_autopilot_questions.py`

- [x] `AP flow next --flow ID [--timeout S]` holds the flow watcher lease (`flows/<flow>/watcher.json`) and blocks until a new head question, a `reminder` for the head at its reminder time, new update lines of any flow session (own cursor, tagged with the step, recorded in `to-post.json`), a step state change, a lost or unwatched session, a worker without a lease for the watch gap, or the timeout; prints short text like `next` (in the new module `flowwatch.py`, because `flows.py` would pass the 600-line limit; the update lines of each session continue after its `seen.json`, the tag is `[story 3 · run]` or `[plan]`, the flow cursor is `flows/<flow>/seen.json`; it also reports questions that the queue answered by `auto` or made `stale`)
- [x] replay the open question to a new chat: when a new watcher lease starts (a replacement chat), `flow next` returns the current head again with `replay: true` and its existing deadline, also when an earlier chat showed it; `question shown` for a head that is already shown keeps its deadline
- [x] `next --worker` and `wait --worker`: hold a worker lease (`worker.json`), not the watcher lease, keep the owner and tab and write no `to-post.json`; `log --flow ID` writes flow-level decisions (`--worker LABEL` takes the worker label; the worker has its own cursor `worker-seen.json`, so the chat's `seen.json` stays for `flow next`)
- [x] every worker-side command renews the worker lease: `question wait`, `design check`, `design step`, `design worktree`, `design merge`, `design publish`, `publish` and `backlog add` take `--worker LABEL`; `question wait` and `publish` also renew the lease while they wait, so an active worker never loses its claim (the lease file is `flows/<flow>/leases/<label>.json`; every `--worker` command renews it from a thread every 30 s while it runs, `design start`, `flow claim` and `question add --from` renew it too; `design check` takes `--flow` for the lease)
- [x] both wake paths follow the flow: for a session of a flow with `flow.json`, `check_wake()` (`needs_chat`) counts only the flow watcher lease as a watching chat (a worker lease does not count), and the wake line names `AP flow next --flow ID`; the Stop hook (`hook`) directs the chat to `AP flow next --flow ID` instead of the session-level `next` (the wake line is `autopilot: reattach to flow <flow> (...)`, one line per flow (`woke.json`), typed into the flow's tab; Task 12 must teach the skills this line)
- [x] flow discovery: `AP flow list [--repo PATH] [--active]` finds the flows of a repository (also from a linked worktree of it); the hooks also look up the active flows of the checkout, so a new chat recovers a flow in triage or design before any runner session exists, and is directed to `AP flow next --flow ID`
- [x] tests: `flow next` returns (head, reminder, update lines, step change, lost worker), the replay of a shown head to a new chat with the same deadline, `--worker` lease behaviour, a worker in `question wait`, `design merge` or `publish` for longer than the watch gap that is not reported as lost, `check_wake` wakes the chat when only a worker lease exists, the Stop hook text names `flow next`, a new chat that finds a flow in triage without runner sessions through `flow list` and the hook (19 tests in the new `tests/test_autopilot_flowwatch.py`, because `flowwatch.py` is a new module; `wake.py` needed no change: the flow wake line is in `supervisor/attention.py`)
- [x] run the full test suite - must pass before task 11 (331 pass, 1 skipped: 312 + 19)

### Task 11: Report for flows, designs, steps and backlog

**Files:**
- Create: `autopilot_driver/routerlog.py`, `tests/test_autopilot_report.py`
- Modify: `autopilot_driver/report.py`, `supervisor/scan.py`, `supervisor/core.py`, `tests/test_autopilot_layout.py`

- [x] `report --flow` merges the flow decisions (`decisions.jsonl`) into `decisions`, `timeouts` and `without_user`
- [x] support flows that end before a runner starts (for example, stopped at triage or at the design): with a `flow.json` and no runner session, `report --flow` builds the report from the flow state, decisions and questions with an empty `sessions` list instead of `no sessions for flow`
- [x] the Git summary of a COMPLEX flow comes from the integration branch `epic/<slug>` against the base branch, not from the last run branch; a SIMPLE flow keeps the v1 summary
- [x] model choices of parallel workers: when the agrouter log is shared (an absolute log path in the global config) and other sessions overlap in time, `router_selections()` and the supervisor's `selection_from_log()` (live update lines) keep only the lines whose pid belongs to the session; the supervisor records the agrouter pids of its runner process tree in `router-pids.json`; a line that no session can claim is not given to any session (in the new module `routerlog.py`; the supervisor samples its runner process tree every progress tick and before it reads the log; a session alone on the log keeps the v1 time-window rule)
- [x] add `design` (path, integration branch, worktree, final PR), `steps` (id, title, state, plan, branch, PR, sessions), `backlog` (items added in the flow) and `questions` (relayed questions with who answered); `report.md` (Task 12) presents them as the epic line and the story table, and each story's task table
- [x] keep the v1 report fields unchanged for flows without a design
- [x] tests: a SIMPLE flow report equals v1 plus empty new fields; a COMPLEX flow report has the steps and backlog and the Git summary of `epic/<slug>`; a flow without runner sessions gives a report; two overlapping sessions with one shared agrouter log each report only their own selections and show only their own model in live update lines (10 tests in the new `tests/test_autopilot_report.py`, because `routerlog.py` is a new module)
- [x] run the full test suite - must pass before task 12 (341 pass, 1 skipped: 331 + 10)

### Task 12: Orchestrator skill and references

**Files:**
- Modify: `autopilot/skills/autopilot/SKILL.md`, `autopilot/skills/autopilot-plan/SKILL.md`, `autopilot/skills/autopilot-run/SKILL.md`, `autopilot/skills/autopilot-setup/SKILL.md`
- Modify: `autopilot/skills/autopilot/references/driver.md`, `response-times.md`, `report.md`, `hosts.md`, `control.md`, `recovery.md`, `monitoring.md`
- Create: `autopilot/skills/autopilot/references/orchestrator.md`, `worker.md`, `backlog.md`, `docs-layout.md`
- Modify: `autopilot_driver/flows.py`, `cli.py`, `steps.py`, `sessions.py`, `tests/test_autopilot_layout.py`, `tests/test_autopilot_questions.py`
- Create (added while implementing): `autopilot_driver/flowcmd.py`, `tests/test_autopilot_flowcmd.py`

- [x] rewrite `autopilot/SKILL.md` as the orchestrator: Step 0 setup gate (unchanged), Step 1 route the input, Step 2 triage (critical, `triage` key, recommendation), SIMPLE path, COMPLEX path, final report; keep it lean and link the references
- [x] flow state for triage and design review: `flow start --task TEXT` without `--kind` creates the flow with kind `pending` and stage `triage`, so the triage question has a flow ID for the queue; `AP flow kind --flow ID --kind simple|complex` records the triage result once; `design start`, `plan --flow` and `run --flow` refuse a `pending` flow; when the user approves the design through the design-review question, the flow records the accepted design revision (the Git blob hash of the file), and `design start` refuses when no revision is accepted or the file hash differs from it; test the pending triage flow and a design changed after its approval (the flow commands moved to the new module `flowcmd.py`, because `flows.py` would pass the 600-line limit; `question add --approve-design FILE` asks the design-review question)
- [x] `orchestrator.md`: `flow start`, starting and restarting workers (resume brief, at most 3 restarts per step, then a `recovery` question), `flow next` in the background, relaying the head question with its details file, one question at a time, posting the update lines, parallel steps, merge conflicts, inline fallback without subagents (same commands, one step at a time)
- [x] inline mode never blocks in `question wait`: the same chat runs a polling loop with both roles: after `question add` it runs `flow next --timeout S` (short chunks), relays the head question, runs `question shown` and `question answer`, then continues the worker step; document the loop in `orchestrator.md` and test it without subagents (one scripted command sequence on the fake runner: question add, flow next returns the head, shown, answer, delivery to the session prompt, the run continues)
- [x] flow-level stop: `AP flow stop --flow ID [--after-task]` sets the flow `stopping`; the stop check sits in `start_session()`, the one place that registers every runner launch, so `plan`, `plan-review`, `run`, `resume` and `design worktree` all refuse new launches for a flow in `stopping` or `stopped`; without `--after-task`, it cancels the open questions (a worker in `question wait` gets `cancelled`), stops every active runner session of the flow with the v1 `stop` at once, and marks the claims `stopped`; with `--after-task`, it keeps the open questions and the worker claims active, so the worker can still answer what its runner needs to reach the task boundary, and passes `--after-task` to the v1 `stop`; each claim and its questions end only when its runner session stops; the orchestrator then stops its finished worker subagents with the host tool; document it in `control.md` and test the refused launches of each command, the cancelled questions and the stopped sessions, and an `--after-task` stop where a queued question is answered and the runner stops at its task boundary (`flowcmd.stop_flow` and `settle_stop`; `flow next` and `flow status` settle a stopping flow; `resume` is refused before it changes anything)
- [x] `worker.md`: the brief for every worker: never ask the user, answer trivial prompts at once, send critical ones with `question add`, watch with `next --worker`, side findings, return a short JSON summary; SIMPLE worker steps and step worker steps
- [x] `backlog.md` (the svtlv item rules: file name, frontmatter, sections, `git rm` in the fixing commit, README navigation) and `docs-layout.md` (the folders, why designs are not in `docs/plans`, context files, and the terms table: epic = design, story = plan, task = plan task)
- [x] use the terms in every user-facing text of the skills and references: triage asks "one story or an epic?", update lines and questions name the epic and the story (`Story 3: UserService`), the report has an "Epic" line and a "Stories" table; test that `next`/`flow next` update lines of a step session name `Story <id>`
- [x] update `driver.md` (new commands), `response-times.md` (`triage`, `design`, the queue head timer), `report.md` (design line, step table, "Backlog items added" section), `hosts.md` (subagents row), `control.md` and `recovery.md` (flows, workers, conflicts); `autopilot-setup` offers `AP layout --create`; `autopilot-plan` and `autopilot-run` describe worker mode
- [x] extend `tests/test_autopilot_layout.py`: every command named in `driver.md` exists in the parser, and every reference path that a `SKILL.md` names exists (also every `--flag` of the driver.md command table, and every `AP <command>` that a skill or reference names)
- [x] run `python3 scripts/validate_plugins.py` and the full test suite - must pass before task 13 (355 pass, 1 skipped)

### Task 13: autopilot-design skill

**Files:**
- Create: `autopilot/skills/autopilot-design/SKILL.md`, `autopilot/skills/autopilot-design/references/design-format.md`
- Modify: `tests/test_host_compatibility.py`, `tests/test_autopilot_design.py`
- Modify (added while implementing): `autopilot/skills/autopilot/SKILL.md` (a reference row for the new skill), `references/worker.md` and `references/orchestrator.md` (where the design worker finds the skill; a rejected epic ends the flow), `tests/test_autopilot_layout.py` (the `AP` command check also reads `design-format.md`)

- [x] `SKILL.md` (third-person trigger description with "design this", "write an epic", "plan an epic"; `argument-hint`, `allowed-tools`, `metadata.version`): write an epic in `docs/designs/<YYYYMMDD>-<slug>.md` from a task, working like the ralphex plan mode:
  1. read the context files and the code the task touches;
  2. ask clarifying questions one at a time, each with numbered options and one recommendation; critical ones (architecture, data model, public API or storage format, new dependency or service, security, scope, the split into stories and their order) go through the queue (`question add --decision question`) as a worker, or to the user directly in inline mode; trivial ones are answered at once and logged (`log --flow`);
  3. write a design draft in the flow folder and send it as a `draft` question (accept / revise with feedback / edited / reject, `design` response time); on revise or edited, rewrite the draft and ask again; on reject, end the flow with a report;
  4. on accept, write the file, run `AP design check` until `ready`, and write the explanation file for the design review;
  the design stays high level: overall design (goal, non-goals, today, target architecture, components, security, decisions) and a high-level plan of stories with scope bullets, `Depends on`, `Done when` and assigned open questions; no task-level detail, which the story plans add
- [x] `design-format.md`: the svtlv-based template: head status table, Goal, Non-goals, Today, Target architecture, Components, Security, Implementation stories (graph code block, Note, `### Story <id> — <title>` format, the markers), Open questions settled per step, Decision log; a "Convert an svtlv design" part: add `**Depends on:**` per step from the §11 graph and a `**Done when:**` to every step that has none (for example, Step 8 of the example)
- [x] change the expected count in `test_manifest_and_registry_consistency` to `(4, 12)`
- [x] test that the template in `design-format.md` passes `design check` with verdict `ready` (also: the conversion table and the Step 8 `Done when` of `design-format.md` match the converted svtlv fixture)
- [x] test the design question flow with the queue and no subagent: a critical design question queued and answered, a trivial one logged, a draft question answered `revise` with feedback, then `accept`; the epic file exists only after `accept` (`DesignQuestions` in `tests/test_autopilot_design.py`, through the CLI; the report lists the three answers by the user and the trivial decision)
- [x] run `python3 scripts/validate_plugins.py` and the full test suite - must pass before task 14 (4 plugins, 12 skills; 358 pass, 1 skipped: 355 + 3)

### Task 14: Long-context routing by default in setup

User request (2026-12-01, during the run): from Task 11 on, every routing request of this run failed with `request_too_long` at the model stage (TypeSafe without long context allows 30000 tokens; code and logs pack more than `bytes_per_token = 3` assumes), so agrouter fell back to the Claude defaults. Long context is the right default for every repository that passes routing docs; the short context stays the global default for manual use of `agrouter` on the console.

**Files:**
- Modify: `autopilot/skills/autopilot-setup/SKILL.md`, `autopilot/skills/autopilot-setup/references/config-recipes.md`, `autopilot/skills/autopilot-setup/references/reconfigure.md`, `autopilot/skills/autopilot/references/limits.md`, `autopilot/skills/autopilot/references/recovery.md`, `autopilot_driver/doctor.py` (or the module that builds `config-summary` issues), `tests/test_autopilot.py` or a new `tests/test_autopilot_router_context.py`

- [x] `config-recipes.md`: replace "Large Doc Sets" (offered only above about 60 KB) with "Long Context": setup writes `[classifier.typesafe] long_context = true`, `request_tokens = 128000`, `bytes_per_token = 2.5` and `[agrouter] timeout = 120s` into the repository `.agrouter/config` for every repository that passes routing docs (`CLAUDE.md`/`AGENTS.md` or `README.md`) with the TypeSafe classifier; explain why (task prompts, plans and progress logs grow during a run; `request_too_long` makes agrouter fall back to the CLI defaults); keep the global config on the short context for manual console use; OpenAI: no long-context flag, keep its `request_tokens`
- [x] `autopilot-setup/SKILL.md` Stage 4 step 4 and `reconfigure.md`: write the long-context keys by default (not only above 60 KB); reconfigure lists missing keys as an issue and offers to add them
- [x] `doctor --json` and `config-summary`: when the repository routes through agrouter (`uses_router`) with routing docs and the TypeSafe classifier, and the effective repository router config has no `long_context = true`, add a `setup_incomplete` item and a summary issue ("router: short context; long task prompts fail with request_too_long"); no item for OpenAI or without a router
- [x] `limits.md` and `recovery.md`: a `router-fallback` with code `request_too_long` is not a failure; the run continues on the CLI defaults; recommend the long-context keys (setup `reconfigure`) and apply them between tasks
- [x] tests: the doctor and config-summary item with short context, none with long context, none for OpenAI, none without router; the recipe table and the setup skill name the same four keys and values
- [x] run `python3 scripts/validate_plugins.py` and the full test suite - must pass before task 15 (4 plugins, 12 skills; 372 pass, 1 skipped: 358 + 14 in `tests/test_autopilot_router_context.py`)

### Task 15: Release 2.0.0

**Files:**
- Modify: `autopilot/.claude-plugin/plugin.json`, `autopilot/.codex-plugin/plugin.json`, `autopilot/skills/*/SKILL.md`, `autopilot/README.md`, `README.md`, `.claude-plugin/marketplace.json`, `.agents/plugins/marketplace.json`

- [x] set version `2.0.0` in both manifests and in every autopilot skill `metadata.version`; update the manifest descriptions and keywords (orchestrator, design, epic, backlog)
- [x] update the Claude marketplace description and keep the Codex entry in step (the Codex entry has no description field; its name, path, policy and category stay the same)
- [x] `autopilot/README.md`: the orchestrator, triage, both paths, the docs layout, backlog items, the new skill, the new commands, the Code Layout; root `README.md`: table row 2.0.0, plugin overview and the invocation lines for both hosts (`/autopilot:autopilot-design`, `$autopilot-design`); also the setup list (docs folders step) and the reconfigure wording (long-context routing)
- [x] add a test that every autopilot `SKILL.md` `metadata.version` equals the manifest version (`tests/test_autopilot_release.py`: also the shared manifest version, the root README table version, every skill named for both hosts in both READMEs, and the v2 keywords)
- [x] run `python3 scripts/validate_plugins.py` and the full test suite - must pass before task 16 (4 plugins, 12 skills; 377 pass, 1 skipped: 372 + 5)

### Task 16: Verify acceptance criteria

**Files:**
- Create: `tests/test_autopilot_e2e.py`
- Modify (added while implementing): `tests/test_autopilot.py` (the fake runner's `commit` mode)

- [x] add end-to-end tests with the fake runner, temporary git repos and a bare remote (`gh` mocked): a SIMPLE flow (flow start, claim, plan, a worker question delivered through `flow next`, `question shown` and `question answer`, run, publish, report) and a COMPLEX flow (design start, two parallel steps, both merged, a dependent step from the merged head, the final PR, report); recovery after worker loss (a claim without a lease, a new claim with a higher restart count, the step session resumed with its `step`) (`SimpleFlow` and `ComplexFlow` in the new `tests/test_autopilot_e2e.py`; the fake runner of `tests/test_autopilot.py` got a `commit` mode that does its plan and commits the work, as the runner does, so publish and `design merge` have a commit; the lost worker is found with `AUTOPILOT_WATCH_GAP_S=1`)
- [x] add an end-to-end test of the decisions before any runner starts: a `pending` flow, the triage question answered `complex`, the design worker's clarifying question and design draft (one `revise`, then `accept`), the design-review question approved (accepted revision recorded), `design start`; then a chat loss while a step question is open after `question shown`: a new chat finds the flow with `flow list`, `flow next` replays the head with its existing deadline, and the answer reaches the step session prompt (`DecisionsBeforeAnyRunner`: also the trivial decision logged with `log --flow`, and the report lists the six relayed questions answered by the user)
- [x] run the full test suite: `python3 -m unittest discover -s tests` (381 pass, 1 skipped: 377 + 4)
- [x] run the full test suite on Python 3.9 to check runtime compatibility, which `ast.parse()` cannot check: `python3.9 -m unittest discover -s tests`, or `uv run --python 3.9 python -m unittest discover -s tests` when `python3.9` is not installed (`python3` on this machine is 3.9.6: the run above; also Python 3.14.9 from uv, where the stdlib import check runs too: 381 pass, none skipped)
- [x] run `python3 scripts/validate_plugins.py` (4 plugins, 12 skills)
- [x] run `python3 -m compileall -q autopilot/skills/autopilot/scripts` (the repository has no linter)
- [x] check that every new module (`layout`, `backlog`, `design`, `flows`, `steps`, `questions`) has direct unit tests (no coverage tool: standard library only) (`test_autopilot_v2.py`, `test_autopilot_backlog.py`, `test_autopilot_design.py`, `test_autopilot_flows.py`, `test_autopilot_steps.py`, `test_autopilot_questions.py`)
- [x] check that `autopilot.py` still runs `doctor --json`, `list`, `policy` and `check-plan` from the repository root (each exits 0 with JSON; `doctor --json` has `docs_layout`; `check-plan` of this plan: `ready`)

### Task 17: Update documentation

- [x] update `README.md` and `autopilot/README.md` if a later task changed user-facing behaviour (no change: task 16 added tests only; task 15 already wrote the 2.0.0 READMEs, and their Code Layout matches the modules on disk)
- [x] update `AGENTS.md`: a helper script that grows large becomes a package beside a thin entry point (`partner_agents`, `autopilot_driver`); tests patch names where they are looked up (new section "Large Helper Scripts"; `tests/test_helper_script_layout.py` checks its table and examples against the files: 384 pass, 1 skipped: 381 + 3)

## Post-Completion

Manual checks that need real tools or other machines:

- run a SIMPLE flow and a COMPLEX flow end to end with real ralphex and agrouter on a sample repository, including two parallel steps and one dependent step
- run the flows in Codex (with and without subagents) to check the inline fallback
- `claude plugin validate .`, `claude plugin validate ./autopilot` and `codex plugin list --available --json`
- push the branch, then open a pull request or run the workflow manually (`gh workflow run tests.yml --ref <branch>`), because a push to a feature branch starts no CI jobs; then check the Windows, macOS and Linux CI jobs (`.github/workflows/tests.yml`)
