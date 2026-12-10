# Repository Config (Setup Stage 4)

The questions and the write steps for the repository configs.

```
ask 8 questions, one at a time ─► write ─► check ─► commit? ─► docs folders
```
**Note:** `SKILL.md` holds the summary of Stage 4. "Interaction Rules" there
apply to every question below. `AP` is the driver ("Paths" in `SKILL.md`).

The questions cover the executor, model selection, pinned or fixed models,
inherited globals, routing docs, reviews by the other model, limit waits and
publish.

Skip with a note when not inside a git repository. The target is the
"Reference Layout" in `config-recipes.md`. When `.ralphex/config` already
exists, prefer reconfigure mode; in a full `repo` pass, offer each current
value (from `AP config-summary`) as the "keep" option. Ask the questions in
order. After "No router" in Stage 2, follow "No Router" below: it skips some
of them.

## Questions

1. **Executor** — picks the recipe ("Reference Layout" in
   `config-recipes.md`):
   - **Claude setup**: Claude Code plans and executes through agrouter,
     Codex does the external review (Recommended when both are usable);
   - **Codex setup**: Codex plans and executes every phase through the
     wrapper and agrouter, no external review (Recommended when only Codex
     is usable, or the user prefers Codex). Skip Claude plan review when
     Claude is unavailable; regular Codex code reviews still run.
   Offer only usable CLIs: `reviews.claude` for the Claude setup,
   `reviews.codex_executor` (Codex for the work) for the Codex setup.
   `reviews.codex` is only for reviews. When neither setup is usable, offer
   login or installation before continuing.
   An existing `executor` line is the current
   choice. The runner plans and executes through these two protocols whatever agent
   runs this skill ("The Work Itself" in `../../autopilot/references/hosts.md`).
   For the Codex setup, run the Codex checks from the recipe now (version,
   `codex login status`, the `~/.codex/AGENTS.md` link offer).
2. **Model selection** ("Variant: Pinned or Fixed Models"):
   - Full routing — the classifier picks model and effort per call
     (Recommended);
   - Pin the model, route the effort;
   - Fixed models and efforts for each phase;
   - No router — run the CLI directly with fixed models. Continue with "No
     Router" below.
3. For pinned or fixed modes, run `AP catalog` and offer only the
   executor's models (`claude` or `codex` entries) for each phase (plan,
   design, task, review) and, for fixed mode, the effort from that model's catalog
   `efforts` (Codex models may list `max`/`ultra`; a phase spec may use
   `ultra`, but `max` only works as `codex_reasoning_effort`).
   Offer sensible pairs first: for Claude `opus:high` / `opus:medium` /
   `sonnet:medium`; for Codex the strongest catalog model at `high` for
   planning and the everyday one at `medium` for tasks and reviews.
4. **Inherited globals**: when `doctor` shows a model key pinned by the
   global runner config (often `plan_model` or `design_model`), ask whether this
   repository inherits it or follows the chosen mode. A design session uses
   `design_model`, then `plan_model`.
5. **Project docs for routing** ("Choosing Docs"): list the agent
   instructions, `README.md` and architecture/design folders that exist;
   ask which to pass (multi-select). Folders stay folders: the wrapper
   globs them.
6. **Reviews by the other model** — read `reviews` from `AP doctor --json`
   first and say what is possible for both CLIs (installed, logged in,
   disabled, or unavailable with the reason) per
   `../../autopilot/references/reviews.md`:
   - **External code review** (Claude setup only; the Codex setup skips
     it): Codex through the router (Recommended when `codex.usable`) or
     none. When Codex is configured but not usable, explain that runs skip
     it automatically, and offer to fix it (install, `codex login`) or set
     `none`.
   - **Plan review**: nothing to configure. Ralphex (v1.7.0-windows.4 or
     newer) reviews the plan read-only and asks which reviewer to use.
     Autopilot relays the question and recommends External reviewer (Same
     agent when ralphex does not offer it); the user picks another in the
     chat. Say this in one line. When `cli.plan_review` is false, upgrade
     ralphex.windows first.
7. **Wait on limits**: wait 15 minutes and retry (Recommended) or stop.
8. **Publish**: nothing to configure. A run always pushes its branch and
   opens a pull request into the branch it started from; the user changes
   that in the chat during a flow. Say what the pull request needs: `gh`
   (GitHub) or `glab` (GitLab) installed and logged in (`gh auth status`);
   without it, runs push only.

## The Session Resume

Show what `AP doctor --json` says about the session resume two times:
before the first write and after the last one (write step 7).

| Field | Show |
|---|---|
| `cli.session_resume` | `yes`, `no` (offer the ralphex.windows upgrade) or `unknown` |
| `warnings` | each line: it names what breaks the resume, or a secret file that others can read |
| `notes` | each line: to know, with nothing to change |

Neither list blocks setup. "Settings for the Session Resume" in
`config-recipes.md` gives the reasons.

## Write the Files

Then write the files, explaining each change with `--comment`. Write all
three configs every time, also when a global config already has the values:
teammates and CI may have no global config. With "No router", the next
section replaces steps 1 to 4.

1. `AP config-init --tool ralphex`, `AP config-init --tool agrouter` and
   `AP config-init --tool autopilot`: each writes the tool's full commented
   template (`.ralphex/config`, `.agrouter/config`, `.autopilot/config`)
   with every value commented out. Never use the runner's `--init`, which
   also copies `agents/` and `prompts/`. A full file is kept. A partial
   file (written by hand, `doctor.repo_configs` shows `partial`) is
   upgraded with `--merge`: the template plus every current value and the
   comments above it. The old file is backed up in the state directory.
2. Set the keys of the matching recipe in `config-recipes.md` with
   `AP config-set .ralphex/config <key> --value <v> --comment "<why>"`.
   List folder docs file by file in `claude_args`. Use `:` for routed specs,
   empty values for routed Codex keys. Always write all four phase keys
   (`plan_model`, `design_model`, `task_model`, `review_model`) locally, in
   both setups, so a global `opus:high` cannot leak under the Codex executor.
3. When Codex runs through the router (the Codex setup, or the Claude
   setup's external review):
   `AP install-wrapper --docs <files> --doc-dirs <folders>` (adds the
   Windows pair on Windows), then set `codex_command` to the returned path.
   When `doctor` reports an old generated wrapper (a line in
   `setup_incomplete` with `AP upgrade-wrapper`), run `AP upgrade-wrapper`.
   Setup, reconfigure and `set-docs` write an older generated wrapper
   again with its doc lists kept. They never overwrite a hand-written
   wrapper.
4. Set the router keys from "Recipe: Repository Router Config" in
   `config-recipes.md`: the classifier provider, the Codex quota prefix,
   `[cli.<name>] enabled = false` for a missing or unwanted CLI and, for
   every repository with routing docs and the TypeSafe classifier, the
   "Long Context" keys: `[classifier.typesafe] long_context = true`,
   `request_tokens = 128000`, `bytes_per_token = 2.5` and
   `[agrouter] timeout = 120s`. Without them, long task prompts fail
   with `request_too_long` and the run falls back to the CLI defaults.
   Write them by default, whatever the size of the docs. The OpenAI
   classifier gets none of them. Never a key.
5. `.autopilot/config` keeps its template defaults. Response times
   (Stage 4b) go there when the user changes them for this repository.
   They are the only autopilot setting.
6. Do not edit the root `.gitignore`. The runner writes
   `.ralphex/.gitignore` (`progress/`, `worktrees/`) and the router writes
   `.agrouter/.gitignore` (`logs/`). Each file ignores itself: do not commit
   it.
7. Show the result with `AP config-show` for each written file, then run
   `AP doctor --json`: `cli_config.executor` must match the choice,
   `cli_config.spec_problems` must be empty, `repo_configs` must show
   `full` for every file, `setup_incomplete` must not list a repository
   config, and `reviews.execution.usable` must be true
   (it checks login, `codex_command` and the sandbox); fix any listed key.
   Show "The Session Resume" again, from this report.

Finally recommend committing the files ("Committing"), and explain why: an
uncommitted config blocks runs on the default branch, and teammates need it.
Keeping them local is the alternative.

8. Run `AP layout`. When `missing` lists folders, offer `AP layout
   --create` (Recommended): it makes `docs/designs/`, the plans folder,
   `docs/backlog/` and the backlog README skeleton
   (`../../autopilot/references/docs-layout.md`). It changes no other file.
   Show each `problems` entry with its fix: a `plans_dir` that holds
   `docs/designs/` must move beside it.

## No Router

Claude Code or Codex runs directly with fixed models, so neither agrouter nor
the key is needed. The user comes here from the classifier question (Stage 2)
or from question 2.

| Part | With "No router" |
|---|---|
| Questions 2, 4 and 5 | skip: the answer is known, and no router reads docs |
| `AP config-init --tool agrouter` | skip: it needs agrouter, and no run reads `.agrouter/config` |
| The router wrapper (`AP install-wrapper`) | skip |
| The router keys (write step 4) | skip |

An `.agrouter/config` and a wrapper that exist already stay as they are.

Ask for the models of question 3 as `model:effort`, one for each phase. Offer
the models of the executor from `AP catalog`. When it has none (no router
config), offer the model names of the executor:

| Executor | Names |
|---|---|
| Claude | `opus`, `sonnet` or `haiku` |
| Codex | the names that `/model` in the Codex CLI shows |

Then write the direct recipe into the repository config. It replaces a global
value that uses the router. A partial file gets `--merge`, as in write step 1.
The models below are an example for Claude:

```
AP config-init --tool ralphex
AP config-init --tool autopilot
AP config-set .ralphex/config claude_command --value claude
AP config-set .ralphex/config claude_args --value="--dangerously-skip-permissions --output-format stream-json --verbose"
AP config-set .ralphex/config codex_command --value codex
AP config-set .ralphex/config plan_model --value opus:high
AP config-set .ralphex/config task_model --value opus:medium
AP config-set .ralphex/config review_model --value sonnet:medium
```

`design_model` needs no fixed model here: without the router it falls back to
`plan_model`. That holds only while no `design_model` is set. A routing
spec (`:`) from the routed recipe or from the global config stops the
fallback. So run `AP config-unset .ralphex/config design_model`, then run
`doctor`. When `phase_sources` still shows a global `design_model`, ask
whether this repository inherits it or writes the `plan_model` value locally.

Set also the rows of the executor's recipe that do not name the router:
`wait_on_limit` and `codex_sandbox`; for Claude `external_review_tool`; for
Codex `executor`, `pass_claude_md` and `codex_timeout_ms`.

Continue with write steps 5 to 8. Then run the `doctor` command of Stage 1
again: `cli_config.uses_router` must be false, and `setup_gate.required` must
list no `agrouter` and no `classifier_key` item.
