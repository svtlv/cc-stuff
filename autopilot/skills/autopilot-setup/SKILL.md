---
name: autopilot-setup
description: This skill should be used when the user runs "/autopilot-setup" or "$autopilot-setup", or asks to "set up autopilot", "install the plan runner", "install or upgrade ralphex.windows", "install agrouter", "configure model routing for this repo", "set the classifier API key", "choose models and effort for autopilot", "configure autopilot for this repository", "reconfigure autopilot", "change the models for this repo", "switch this repo to the Codex executor", "update the routing docs", "set up autopilot notifications", "check the autopilot setup" or "ask me about the new settings". It guides the user through installing or upgrading the plan runner and model router, putting the classifier key into the global user config, and writing a repository-specific config with the chosen models, efforts or routing.
argument-hint: "[tools | key | repo | reconfigure] (default: check the setup, then ask)"
allowed-tools: Bash, Read, Write, Edit, Glob, Grep, AskUserQuestion
metadata:
  version: "2.2.1"
---

# Autopilot Setup

Check the setup first. Then guide the user to a complete one: the tools
(ralphex.windows and agrouter), the classifier with its key, and the configs
of this repository.

The repository gets full configs for its tools: `.ralphex/config`,
`.autopilot/config` and, with the router, `.agrouter/config`. They are
committed, so a clone runs the same way for a user with no global config.
Only the classifier key stays outside the repository.

Start setup with `/autopilot:autopilot-setup` (Claude Code),
`$autopilot-setup` (Codex) or "use the autopilot-setup skill" (other
hosts). Stage 7 gives the commands that run each skill.

```
1 check ─┬─ new ──────► 2 classifier ─► 3 tools ─► 4 config ─► 5 key ─► 6 notifications ─┐
         ├─ ready ────► start (default), or update something ────────────────────────────┤
         └─ problems ─► fix them (Recommended), or update something ─────────────────────┤
                         original request ◄─ 7 final check ◄─ anything else? ◄───────────┘
```
**Note:** setup always checks first and follows one of three paths. Nothing
that works changes without a pick of the user. Each path ends with the final
check and the original request.

## Paths

Resolve from the directory holding this `SKILL.md`:

| Item | Path |
|---|---|
| Driver | `../autopilot/scripts/autopilot.py` (`AP` below = `python3 <path>`, `py -3` on Windows) |
| Tool list and tool table (Stages 1 and 3) | `references/tool-check.md` |
| Classifier and key (Stages 2, 4 and 5) | `references/classifier-key.md` |
| Install commands (Stage 3) | `references/install.md` |
| Config table and recipes (Stage 4) | `references/config-recipes.md` |
| Repository config questions and writes (Stage 4) | `references/repo-config.md` |
| Response times (Stage 4b) | `references/response-times-setup.md` |
| Notifications (Stage 6) | `references/notifications.md` |
| Final check (Stage 7) | `references/final-check.md` |
| Questions after a new version | `references/config-updates.md` |
| Reconfiguring | `references/reconfigure.md` |
| Codex wrapper templates (installed by `AP install-wrapper`) | `assets/codex-agrouter.sh`, `assets/codex-agrouter.cmd`, `assets/codex-agrouter.py` |
| Windows scripts and PowerShell commands | `../autopilot/references/windows.md` |

Read the references of a stage before that stage. When the driver fails with
a Python error (for example a `SyntaxError` or a missing standard-library
name), tell the user to update Python to the latest stable version. When
Python cannot start the driver, follow "When the Driver Cannot Start" in
`references/tool-check.md`.

## Interaction Rules

- Ask one decision at a time. Every setup question is untimed, except the
  offer of an optional config change. So the tool install, the classifier,
  the key, the repository config and each reconfigure pick have no time
  limit: nothing expires, and no default is taken. A dialog is allowed only
  when the user wrote in the last 5 minutes, and the turn must start from
  their message (AskUserQuestion in Claude Code, recommended option first,
  marked "(Recommended)"). Else ask in plain text with numbered options
  ("Showing a Question" in `../autopilot/references/hosts.md`). Nothing
  follows a question: end the turn after it.
- The offer of an optional config change uses the `preflight` response
  time, plain text and no dialog (`references/config-updates.md`).
- Keep the original request with its arguments. The user does not type it
  again.
- Show every install command and get a yes before running it.
- Never print a secret. Use `AP config-show` (redacts) to display configs;
  never `cat` them.
- Explain each stage in one or two sentences before acting.

## Stage 1 — Check

1. Run `AP tools`. It names the system and the package manager.
2. Find the tools that this repository needs to build and test ("Find the
   Repository Tools" in `references/tool-check.md`). Write them as "The Tool
   List" there says, into a temporary file outside the repository. Outside a
   Git repository, skip this step and leave out `--repo-tools`.
3. From the repository root, run
   `AP doctor --json --latest --setup --repo-tools <list> -- <runner flags>`.
   The runner flags are those after `--` in the original request. With none,
   leave out `--`.
4. Say the case (`setup_case`) in one line, then ask its question:

| Case | Line | Question |
|---|---|---|
| `new` | "Autopilot is not set up yet." | The classifier question. Do Stages 2 to 7 in order |
| `ready` | "Autopilot is ready." | Start (default), or update something |
| `problems` | "The setup has problems:" and each `required` and `optional` item of `setup_gate` with its fix | Fix them (Recommended), or update something |

- Nothing that works changes without a pick. On the `new` path, skip a
  stage that `doctor` shows as done, and show a current value as "keep".
- "Start" goes to Stage 7. "Update something" is Reconfigure Mode; with no
  `.ralphex/config`, offer the stages.
- "Fix them" does the stage of each problem. A required item has no skip;
  an optional one has. "Fix them" and "update something" end with Stage 7.
- For `router_place:<key>` items, follow "The Place of Each Setting" in
  `references/classifier-key.md`.
- For `config:<id>` items, follow `references/config-updates.md`: with
  "Fix them", and before the question of the `ready` case.
- An argument is a pick. After the check, do only its part, then Stage 7:
  `tools` is Stage 3, `key` is Stages 2 and 5, `repo` is Stages 4 and 4b,
  `reconfigure` is Reconfigure Mode.

Show the state in one table (item, installed, latest, action): each tool of
`tool_check`, `router_config` (provider, `key_set`), `repo_configs`,
`cli_config.doc_drift`, and `cli.review_resume` and `cli.session_resume` as
information only. Below it, show each `warnings` and `notes` line. Offer an
upgrade when `cli.plan_review`, `cli.design` (an epic needs it) or
`router.field_sources` is false. When
`latest` is null (offline), say so and continue with the installed versions.

## Reconfigure Mode

Follow `references/reconfigure.md`: run `AP config-summary`, show the
current setup as one numbered table, offer the summary's issues first, ask
which properties to change, change only those, show the diff, verify with
`doctor`, and offer to commit. Every property not picked stays exactly as
it is. A full pass from scratch is still available as `repo` (Stage 4 asks
to keep or replace each existing value).

## Stage 2 — Classifier

Follow "Ask for the Classifier" in `references/classifier-key.md`: TypeSafe
(Recommended), OpenAI, or "No router". An existing user can keep the
provider, change its key or change the provider.

Only ask, and keep the answer. Stage 4 writes it, after Stage 3 installed
agrouter. "No router" needs neither agrouter nor the key: Stage 3 does not
install agrouter, Stage 4 writes the direct recipe, and Stage 5 is skipped.

## Stage 3 — Tools

Follow `references/tool-check.md`: show the tool table of the three groups,
ask before each install and check again with `AP tools`. When setup cannot
install a tool, show the commands and wait for "done" with no time limit.

For ralphex.windows and agrouter, follow `install.md` for the platform
(`doctor.os`): it names the native way and how to upgrade a copy (`via`,
`other_copies`). Offer each upgrade. Never use `go install` for these two.
After an upgrade, ask about the changed settings
(`references/config-updates.md`).
After "No router", agrouter is not needed. When a command is still not
found after the install, fix `PATH` as `install.md` describes.

When `claude` or `codex` is unusable, explain `reviews.<cli>.reason` and
offer installation or login, or continue with the usable CLI and skip the
unavailable model's reviews. For Codex work, read `reviews.codex_executor`
instead. Offer to disable a missing or unwanted CLI for routing in Stage 4.

## Stage 4 — Config

1. With TypeSafe or OpenAI, run `AP classifier --provider <answer>` now
   ("Write the Provider" in `references/classifier-key.md`).
2. Follow `references/repo-config.md`. Before and after it writes the files,
   show `cli.session_resume`, `warnings` and `notes` of `AP doctor --json`.
3. After "No router", `repo-config.md` writes the direct recipe ("No
   Router"). Run the `doctor` command of Stage 1 again: it must list no
   `agrouter` and no `classifier_key` item.
4. Show "The Config Table" of `references/config-recipes.md`.

## Stage 4b — Response Times (optional)

Follow `references/response-times-setup.md`. It asks how autopilot starts an
implementation: ask before each one (default), or implement without asking
(`decide = 0`). It then offers to change the other response times, in the
config of this repository or of the user.

## Stage 5 — Key

Follow "Ask for the Key" in `references/classifier-key.md`: first write the
provider when no Stage 4 did it, then give the file,
the line and the editor command, wait for "done" with no time limit, and
check `key_set`. While it is false, ask again. Setup never continues without
the key; a user who wants no key chooses "No router". Then offer `chmod 600`
for each file of `readable_secret_files`.

## Stage 6 — Notifications (optional)

Follow `references/notifications.md`. Ask whether ralphex sends notifications:
none (default), Telegram, Slack, email, a webhook or a custom script. An
existing user sees the channels that are on and can keep, change or turn them
off. The values go only into the global ralphex config. A test message goes
out only after a yes.

## Stage 7 — Final Check

The last step of each path. Follow `references/final-check.md`.

1. Ask whether to set up anything else, also another ralphex setting, with the
   list of Reconfigure Mode. The default is nothing. A pick goes to
   Reconfigure Mode, then ask again.
2. Run `AP setup-check --repo-tools <list> -- <runner flags>`. In a host
   with a sandbox, give it the network and the credentials of the user. In the
   `ready` case, a required problem turns the case into `problems`.
3. Ask before `--routing`: it is one paid router decision. agrouter can send
   the request again when the service is busy, and the yes covers these
   retries.
4. Do the build check. Show one table: ready, the problem or "not checked" for
   each item. Fix each required problem, then check again. An optional problem
   does not block.
5. Only when each required item is ready, say "Setup is complete". Report the
   setup ("Reports for the User" in `../autopilot/references/report.md`) and
   add the account note. Then continue with the original request and its
   arguments.

## Parallel Work

When the host supports subagents, the release lookups and the install of
both tools are independent: one subagent per tool may check versions and
prepare commands while the user answers the classifier question. Run the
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
