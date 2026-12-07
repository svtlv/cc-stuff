---
name: autopilot-setup
description: This skill should be used when the user runs "/autopilot-setup" or "$autopilot-setup", or asks to "set up autopilot", "install the plan runner", "install or upgrade ralphex.windows", "install agrouter", "configure model routing for this repo", "set the classifier API key", "choose models and effort for autopilot", "configure autopilot for this repository", "reconfigure autopilot", "change the models for this repo", "switch this repo to the Codex executor" or "update the routing docs". It guides the user through installing or upgrading the plan runner and model router, storing the classifier key in the global user config, and writing a repository-specific config with the chosen models, efforts or routing.
argument-hint: "[tools | key | repo | reconfigure] (default: all, or reconfigure when the repository is already set up)"
allowed-tools: Bash, Read, Write, Edit, Glob, Grep, AskUserQuestion
metadata:
  version: "2.0.0"
---

# Autopilot Setup

Guide the user through a complete setup of the autonomous plan runner
(ralphex.windows) and the model router (agrouter): install or upgrade both,
store the classifier key globally, and configure the current repository.

The repository gets full configs for all three tools: `.ralphex/config`,
`.agrouter/config` and `.autopilot/config`. They are committed, so a clone
runs the same way for a user with no global config. Only the classifier key
stays outside the repository.

```
 1 check ─► 2 install/upgrade ─► 3 classifier + key ─► 4 repo config ─► (4b response times) ─► 5 verify
            (runner, router)      (global, user-only)   (models/routing)
```
**Note:** each stage is skipped when `doctor` shows it is already done and
the user does not want to change it. An argument (`tools`, `key`, `repo`)
runs only that stage plus the final check.

## Paths

Resolve from the directory holding this `SKILL.md`:

| Item | Path |
|---|---|
| Driver | `../autopilot/scripts/autopilot.py` (`AP` below = `python3 <path>`, `py -3` on Windows) |
| Install commands | `references/install.md` |
| Config recipes | `references/config-recipes.md` |
| Repository config questions and writes (Stage 4) | `references/repo-config.md` |
| Response times (Stage 4b) | `references/response-times-setup.md` |
| Reconfiguring | `references/reconfigure.md` |
| Codex wrapper templates (installed by `AP install-wrapper`) | `assets/codex-agrouter.sh`, `assets/codex-agrouter.cmd`, `assets/codex-agrouter.py` |
| Windows scripts and PowerShell commands | `../autopilot/references/windows.md` |

Read `install.md` before Stage 2 and `config-recipes.md` before Stages 3–4.
Read `repo-config.md` in Stage 4 and `response-times-setup.md` in Stage 4b.
When the driver fails with a Python error (for example a `SyntaxError` or a
missing standard-library name), tell the user to update Python to the latest
stable version.

## Interaction Rules

- Ask one decision at a time. Every setup question is untimed: the tool
  install, the classifier, the key, the repository config and each
  reconfigure pick. Nothing expires, and no default is taken. A dialog is
  allowed only when the user wrote in the last 5 minutes, and the turn
  must start from their message (AskUserQuestion in Claude Code,
  recommended option first, marked "(Recommended)"). Else ask in plain text
  with numbered options ("Showing a Question" in
  `../autopilot/references/hosts.md`). Nothing follows a question: end
  the turn after it.
- Show every install command and get a yes before running it.
- Never print a secret. Use `AP config-show` (redacts) to display configs;
  never `cat` them.
- Explain each stage in one or two sentences before acting.

## Stage 1 — Check

Run `AP doctor --json --latest` from the repository root. Show a status table:

| Item | Installed | Latest | Action |
|---|---|---|---|
| Plan runner | `cli.version`, `cli.plan_review` | `latest.cli` | install / upgrade / ok (upgrade when `cli.plan_review` is false: v1.7.0-windows.4 adds the plan review) |
| Review session resume | `cli.review_resume` | — | yes / no + `reason` (information only; v1.7.0-windows.5 adds it) |
| Model router | `router.version`, `router.field_sources` | `latest.router` | install / upgrade / ok (offer the upgrade when `router.field_sources` is false: v1.0.0 names who set each field) |
| claude / codex CLIs | `reviews.claude`, `reviews.codex` | — | usable / missing / logged out / disabled |
| Classifier key | `router_config.key_set` (+ provider) | — | set / missing |
| Repo configs | `cli_config.local_exists`, `router_config.local_exists`, `autopilot_config.local_exists`, `uses_router` | — | configured / missing (per file) |
| Routing docs in sync | `cli_config.doc_drift` | — | ok / resync `claude_args` |

When `latest` is null (offline), say so and continue with installed versions.

**Already configured?** When the repository has a `.ralphex/config`
(`cli_config.local_exists`) and the argument is empty or `reconfigure`,
switch to **reconfigure mode** (next section) instead of running Stages 2–4
in full. Tools and key problems from the table above are offered as
properties there. A missing or partial repository config is one of the
summary's issues: offer to write or upgrade it first.

## Reconfigure Mode

Follow `references/reconfigure.md`: run `AP config-summary`, show the
current setup as one numbered table (value and where it comes from: this
repository, the user's global config, or built in), offer the summary's
issues first, ask which properties to change, change only those, show the
diff, verify with `doctor`, and offer to commit. Every property not picked
stays exactly as it is.

Stages 2, 3 and 4b serve as the property steps for tools, classifier and
key, and response times. A full reconfiguration from scratch is still
available as `repo` (Stage 4 asks to keep or replace each existing value).

## Stage 2 — Install or Upgrade

Follow `install.md` for the platform (`doctor.os`). Use only the native
way of the operating system: the Homebrew cask on macOS, the `.deb` or
`.rpm` release package on Linux, and the PowerShell installer on Windows.
The installer script (`~/.local/bin`) is the fallback without a package
manager. Never use `go install`; neither tool needs Go.

Upgrade a tool the way it was installed (`cli.via`, `router.via`: `brew`,
`package` or `script`), so the copy first on `PATH` changes. When `via` is
`go`, install the native way and offer to remove the old Go copy ("Replacing
a Go Copy" in `install.md`). When `doctor --updates` lists `other_copies`,
name them and offer to remove the older copy, so a `PATH` change later
cannot bring it back.

After installing, rerun `doctor` and confirm the versions. When the command
is still not found, fix `PATH` as `install.md` describes.

When `claude` or `codex` is unusable, explain `reviews.<cli>.reason` and
offer installation or login (`claude auth login`, `codex login`), or
continue with the usable CLI and skip the unavailable model's reviews.
Offer to disable a missing or unwanted CLI for routing in Stage 4.

## Stage 3 — Classifier and Key (global)

1. Ask which classifier to use: **TypeSafe (Recommended, default)** or
   **OpenAI**. When a key is already set for that provider, ask whether to
   keep it or replace it, and skip ahead on keep.
2. Ask for the API key. Offer three ways:
   - paste it here: store it right away with `--value-stdin --private`;
   - set `AGROUTER_CLASSIFIER_API_KEY` in the shell profile or secret
     manager (show the line; nothing is stored);
   - store it later (skip; routing will not work until then).
3. Write the global config per `config-recipes.md` ("Classifier and Key").
   For OpenAI also set `[agrouter] classifier_provider = openai`. Stage 4
   writes the provider into `.agrouter/config` too. Never write the key
   into `.agrouter/config` or any file inside a repository (`config-set`
   refuses it).
4. Do not echo the key back. Confirm with `AP doctor --json` that
   `router_config.key_set` is true.

## Stage 4 — Repository Config

Skip with a note when not inside a git repository. Follow
`references/repo-config.md`. It asks, one at a time: executor, model
selection, pinned or fixed models, inherited globals, routing docs, reviews
by the other model, limit waits and publish. It then writes all three
configs, sets the keys of the recipe, checks them with `AP doctor --json`,
recommends a commit and offers the docs folders (`AP layout --create`).

## Stage 4b — Response Times (optional)

Follow `references/response-times-setup.md`. It asks how autopilot starts an
implementation: ask before each one (default), or implement without asking
(`decide = 0`). It then offers to change the other response times, in the
config of this repository or of the user.

## Stage 5 — Verify

1. `AP doctor --json`: runner and router found, key set, `uses_router`
   matches the chosen mode.
2. With the user's consent (one paid classifier request), run the routing
   check from `install.md` and show the chosen CLI, model and effort.
3. Summarize what was configured in one table (item, value, file) and point
   to the next step in the host's form (see "Naming the Commands" in
   `../autopilot/references/hosts.md`): the full run to plan and build, or
   plan only.
4. Add one short note about accounts. Advise a separate Claude account for
   the chat and for the runner, or Codex for the runner in long runs, so a
   limit of one does not stop the other ("Which Account Is Limited" in
   `../autopilot/references/limits.md`). The user can follow the advice or
   ignore it. Setup writes no config key for it.

## Parallel Work

When the host supports subagents, the release lookups and the install of
both tools are independent: one subagent per tool may check versions and
prepare commands while the user answers the classifier questions. Run the
installs themselves only after the user approves them. Without subagents, do
the stages in order.

## Output Language

Write all text for the user in ASD-STE100 Simplified Technical English:
chat messages, questions, summaries, reports and the Note under each
diagram. Do not apply it to code, identifiers, file paths, commands, quotes
or error messages. Keep them exactly as they are.

- Use one word for one meaning. Use simple, common words and keep the
  same technical name for the same thing.
- Write sentences of 20 words or fewer for instructions and 25 words or
  fewer for descriptions. Write one instruction in each sentence.
- Use the active voice and simple tenses: present, simple past and simple
  future. Use the imperative for instructions.
- Keep paragraphs to six sentences or fewer. Use lists and tables for
  complex information.
- Use "the" and "a". Do not remove words to make text shorter. Do not use
  more than three nouns together.
- When the user writes in a different language, use that language with
  the same short, simple rules.
