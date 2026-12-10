# Reconfiguring a Configured Repository

When `.ralphex/config` exists, setup changes only what the user picks and
leaves every other property as it is.

```
AP config-summary ─► show properties ─► user picks numbers ─► change each ─► diff ─► verify ─► commit?
```
**Note:** each property maps to a fixed set of keys or commands (table
below), so a change never rewrites unrelated settings. Issues found by the
summary are offered first.

## 1. Show the Current Setup

First run `AP config-changes`. When it lists a change of a new version,
follow `config-updates.md` before the table.

Run `AP config-summary` and present one numbered table. Show where each
value comes from: `local` (this repository), `global` (the user's runner
config, applies to every repository), `default` (built in).

| # | Property | Now | From |
|---|---|---|---|
| 1 | Executor | Claude setup (external Codex review) | default |
| 2 | Phase models | plan `opus:high` fixed · design `:` routed · task `:` routed · review `:` routed | global · local · local · local |
| 3 | Codex model / effort | routed / routed | local |
| 4 | Routing docs | 12 in `claude_args`; wrapper: AGENTS.md, README.md + docs/architecture/ (hand-written) | local |
| 5 | Router | Claude ✓ · Codex ✓ | local |
| 6 | External code review | codex, read-only sandbox · Codex usable ✓ | local |
| 7 | Limits and timeouts | wait 15m · idle off · session off | local |
| 8 | Long-context routing | long context, 128000 tokens, 2.5 bytes/token, 120s | `.agrouter/config` |
| 9 | CLIs the router may pick | all enabled | |
| 10 | Classifier and key | typesafe, key set | global |
| 11 | Response times | defaults · asks before each implementation | global |
| 12 | Tool versions | installed vs latest (`doctor --latest`) | |
| 13 | Plan review | recommends external (codex, usable) · changed in the chat | |
| 14 | Publish | pull request · `gh` logged in · changed in the chat | |
| 15 | Notifications | telegram on (names only, never a value) | global |

List `issues` above the table with the recommended fix (for example doc
drift → property 4). For a missing repository config ("this repository
has no router config" or "no autopilot config"), recommend writing it
(`doctor` asks for a router config only when the repository uses the router):
`AP config-init --tool agrouter|autopilot`, then the keys of write steps 4–5
in `repo-config.md`. For a partial one ("is partial"), recommend
`AP config-init --tool <tool> --merge`: it keeps every current value and
its comments, and backs up the old file. A missing
`[agrouter] classifier_provider` or a wrong Codex quota
prefix is fixed with `config-set`. For "router: short context", the
issue names the missing long-context keys (`router_local.long_context_missing`):
offer to add them (property 8, Recommended). Without them, long task prompts
fail with `request_too_long` and runs fall back to the CLI defaults.
Obsolete `[review]` or `[publish]` keys
are removed with `config-unset` (autopilot no longer reads them). Copy the values the user has in the
global configs, so the repository keeps working the same way without
them. Mention the file states from `files`
(committed / modified / untracked).

## 2. Ask What to Change

Ask for the numbers in plain text ("Which to change? e.g. 2, 4 — or fix
the issues"). Question tools often allow only four options, too few here.
Then go through each picked property, one question at a time, showing the
current value as the first option ("keep").

## 3. Change Each Property

| # | Change | How |
|---|---|---|
| 1 | Executor | Apply the other recipe from `config-recipes.md`: `executor`, `codex_sandbox` (`danger-full-access` for the Codex executor, `read-only` for review), `pass_claude_md`, all four phase keys (`plan_model`, `design_model`, `task_model`, `review_model`: `:` or the new executor's models, since the old ones no longer fit), for the Codex executor `codex_model` and `codex_reasoning_effort` (empty when routed, as the recipe writes them), the wrapper when it is missing (`AP install-wrapper`), and the Codex checks. Keep the Claude keys either way. |
| 2 | Phase models | Per phase (`plan_model`, `design_model`, `task_model`, `review_model`): routed `:`, pinned model `opus:`, fixed `opus:high` (models from `AP catalog` for the executor's CLI), or **inherit global** (`AP config-unset .ralphex/config <key>`). Warn when inheriting would bring in the other executor's model (`spec_problems`). Under the Codex executor, `:` keeps `codex_model` and `codex_reasoning_effort`: the runner starts from them and only overrides the half a spec names. So when the user picks routed and either key has a value (any source, see property 3), say it still pins every routed phase and offer to write both empty locally (`--value ""`), as the recipe does. |
| 3 | Codex model / effort | Empty (routed) or a catalog value: `AP config-set .ralphex/config codex_model --value ...`. Empty must be written locally (`--value ""`) to override a global value; unsetting falls back to it. A value here applies to every phase whose spec leaves that half empty. |
| 4 | Routing docs | Ask the full new list (files and folders), then `AP set-docs --docs <files> --doc-dirs <folders>`: rewrites the `--doc` part of `claude_args` (everything after ` -- ` stays) and regenerates an autopilot wrapper. A hand-written wrapper is left alone; offer `--replace-wrapper` after showing its current content, or edit its docs list by hand with the user's consent. |
| 5 | Router on/off | Off ("No router"): the direct recipe. `claude_command = claude`, `claude_args = --dangerously-skip-permissions --output-format stream-json --verbose`, `codex_command = codex`, and fixed models in `plan_model`, `task_model` and `review_model` (routing specs mean nothing without the router; `design_model` falls back to `plan_model` without the router, so it needs no fixed model; unset a local `design_model` that holds `:`, and check a global one); commands and models in "No Router" of `repo-config.md`. Neither agrouter nor the key is needed then. The router's CLI switches (property 9) no longer apply: the CLIs run directly. On: agrouter, the classifier and the key first (Setup Stages 2, 3 and 5), then the recipe's `claude_command`/`claude_args`, the wrapper and `.agrouter/config`. |
| 6 | External code review | `external_review_tool` = `codex`, `none` or `custom` (+ `custom_review_script`); `codex_sandbox = read-only` for review. Not available with the Codex executor. Show `reviews.code_review` first; when Codex is configured but not usable, offer to fix it or set `none`. |
| 7 | Limits and timeouts | `wait_on_limit` (`15m`, or unset to inherit), `idle_timeout`, `session_timeout`; warn that `idle_timeout` must exceed the router timeout plus time to first output. |
| 8 | Long-context routing | Set the four "Long Context" keys of `config-recipes.md` in `.agrouter/config` (`AP config-set .agrouter/config long_context --section classifier.typesafe --value true`, and the same for `request_tokens`, `bytes_per_token` and `[agrouter] timeout`). They are the default for a repository with routing docs and the TypeSafe classifier; unset them (`config-unset`) only when the user asks. The OpenAI classifier has no long-context flag. Never an API key there. |
| 9 | CLIs for routing | Disable: `[cli.<name>] enabled = false` in `.agrouter/config`. Re-enable: unset the local key when only this repository disabled it; when the global router config disables it (`router_local.disabled_clis` lists it, the local file does not), write `enabled = true` locally, since unsetting falls back to the global `false`. Keep the executor's CLI enabled when it is routed. These switches affect routed calls only; a CLI run directly (No router) ignores them. |
| 10 | Classifier and key | `classifier-key.md`: keep the provider, change its key or change the provider. It asks before a change of `.agrouter/config`, and Setup Stage 5 waits for the key. |
| 11 | Response times | Setup Stage 4b, `response-times-setup.md` (this repository's `.autopilot/config`, or the user's global file). It starts with "Ask before each implementation" (default) or "Implement without asking" (`decide = 0`). Read the current choice from `AP policy`: a `decide` timeout of 0 implements without asking. |
| 12 | Tool versions | Setup Stage 3. After an upgrade, `config-updates.md`. |
| 13 | Plan review | Not a setting. Explain that ralphex asks for the reviewer in every flow and the user answers in the chat; the recommendation (`plan_review.recommended`) is External reviewer, else Same agent. To change what is usable, fix the CLIs: login, routing, `external_review_tool` (property 6), or upgrade for `cli.plan_review`. |
| 14 | Publish | Not a setting. Runs always open a pull request; the user asks for push only, local only or a draft in the chat. Check `gh auth status` (or `glab auth status`). |
| 15 | Notifications | Setup Stage 6, `notifications.md`: keep, add, change or turn off a channel. The values go only into the global ralphex config, never into the repository. A test message goes out only after a yes. |

Write with `--comment` explaining each new value, as the first setup did.
Do not touch keys of properties the user did not pick, even when they look
odd; mention them instead.

## 4. Review, Verify, Commit

1. Show what changed: `git diff -- .ralphex .agrouter .autopilot` for tracked files,
   `AP config-show` for untracked ones.
2. `AP doctor --json`: `spec_problems` empty, `doc_drift` null, executor as
   chosen. Show `cli.session_resume` and each `warnings` and `notes` line
   ("The Session Resume" in `repo-config.md`), also before the first write.
   When `doctor` reports an old generated Codex wrapper, run
   `AP upgrade-wrapper`. It keeps the doc lists and leaves a hand-written
   wrapper untouched. Reconfigure and `set-docs` also write an older
   generated wrapper again with its doc lists kept, and never overwrite a
   hand-written one.
3. Offer to commit (`git add` the changed files; message such as
   "Reconfigure autonomous runs: routed plan model, docs synced"). Offer to
   undo with `git checkout -- <files>` when the user does not like the
   result.

Never change config while an autopilot session runs in this repository
(`doctor.active_sessions`): the runner reads it at start, and a half-changed
config can break the next restart. Offer to wait for the session or stop it
first.
