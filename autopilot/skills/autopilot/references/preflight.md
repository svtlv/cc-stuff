# Preflight: Setup Gate

The `autopilot`, `autopilot-design`, `autopilot-plan` and `autopilot-run`
skills run this gate before new work: before asking for a task
description, before starting a session, before reading the plan.

```
new work ─► tool list ─► AP doctor + AP setup-check
                                  │
               gate ready? ─ yes ─► offer the optional items (timed) ─► start the request
                    │ no
                    ▼
        run setup, or stop (untimed) ─► setup ─► user steps ─► "done" ─► check again
                                                      ▲──── still missing ─────┘
existing flow, resume, runner restart, conductor, recovery ─► no gate
```
**Note:** only new work waits. A required item waits for the user with no
time limit. An optional item gets a timed offer, and the work continues
without a reply. `AP` is the driver (`driver.md`).

## Only New Work

| Request | Gate |
|---|---|
| A new flow, or a new `plan`, `plan-review`, `design create`, `design review` or `run` with no existing flow | yes |
| An existing flow or session: continue, resume, reattach, watch or pause it | no |
| A runner restart, a watchdog action, a limit recovery | no |
| The conductor of a flow, a decision model, and the inline mode with a flow id | no |

Work with no gate never waits for the setup, also when a required item is
open.

## When to Check

| Moment | Check |
|---|---|
| The first new work in a conversation | make the tool list, then "Run the Check" |
| Later new work in the same repository: no source of the list changed, and there is no new file that can name a tool | "Run the Check" with the kept list. Do not read the repository again |
| Another repository, a changed or removed source, or a new file that can name a tool | as the first row |

To make the tool list, run `AP tools` for the system and the package
manager. Then follow "Find the Repository Tools" and "The Tool List" in
`../autopilot-setup/references/tool-check.md` (from the `autopilot` skill
directory). Write the list to a temporary file outside the repository.

Keep these values with the list:

- the checked commit (`git rev-parse HEAD`);
- the `git hash-object` value of each source file of the list;
- the untracked files (`git ls-files --others --exclude-standard`).

Before later new work, compare these values and read
`git diff --name-status <checked commit>`. A new file counts, tracked or
untracked, when it can be a CI, build, project, version or instruction
file. In doubt, read the repository again.

## Run the Check

From the repository root, run both commands:

```
AP doctor --json --updates -- <runner flags>
AP setup-check --repo-tools <list> -- <runner flags>
```

- `<runner flags>` are the flags after `--` in the request, such as
  `--codex` or `--config-dir <folder>`. They change which commands a run
  starts. Give the same flags to `AP flow start`. With none, leave out `--`.
- `--updates` compares the installed ralphex.windows and agrouter with their
  newest GitHub releases. The lookup runs at most once in 24 hours and is
  cached, so most starts send no request.
- In a host with a command sandbox (Codex, for example), run both with
  access to the network and to the credentials of the user (outside the
  sandbox, with the approval of the host: "Required" in `hosts.md`).

These fast checks take a few seconds:

| Check | Required |
|---|---|
| The classifier key, the place of the classifier settings, the repository configs, the notification settings | yes |
| The config changes of a new tool version (`config:<id>`) | a removed or invalid setting |
| Each needed tool and repository tool starts, on the `PATH` of a run | yes |
| The agent logins | one usable agent |
| The Git remote login (a push dry run), when a remote exists | yes |
| The Git push right (the same dry run), the `gh` or `glab` login | no |

The gate sends no paid request and runs no build. The router decision and
the build check belong to the final check of setup.

The gate is ready when `setup_gate.ready` of `doctor` and `ready` of
`setup-check` are both true. An item with `ready: null` is "not checked" and
never blocks. Show each line of `warnings` (for example a hand-written
Codex wrapper that may drop arguments) once, and ask nothing about it. With
a ready gate and no optional item, ask nothing and continue.

## A Limit of the Chat

Autopilot cannot confirm that a host continues a limited chat on its own.
`wake.text` of `doctor` says this and names the fallback of this terminal.
Say it in one line, once in a conversation, after the first check. It is no
gate item and no question: continue at once. Only a flow gets a wake-up at the
reset. For a run or a plan with no flow, do not say the fallback line.

| `wake.fallback` | At the reset, the watchdog |
|---|---|
| `tab` | types a line into the terminal tab of the chat |
| `agent` | sends a line to the Orca chat with `orca agent send` |
| `notification` | shows a desktop notification |
| `none` | cannot reach the chat: the user sends a message after the reset |

## A Required Item

The open required items are `setup_gate.required` and each item of
`setup-check` with `required: true` and `ready: false`. Show each one in
one line with its `text` and `fix`. Show a problem of both reports once.
Then ask one question. It is untimed: a dialog is allowed when the user
wrote in the last 5 minutes, else plain text ("Showing a Question" in
`hosts.md`). Nothing follows the question.

| Option | Effect |
|---|---|
| Run setup now (Recommended) | Run the setup skill ("Running Setup From Another Skill"). |
| Stop | End without starting anything. |

Do not offer to continue: a required item has no skip, and no default is
taken. Setup shows the steps of the user, waits for "done" and checks again
until each required item is ready. When the user did the steps without
setup and says "done", run the check again and show only what is still
missing. The user can change the setup instead ("No router", or a
correction of the tool list). Then run the check again.

## An Update

`updates` is not empty: an installed tool has a newer release. Show one
line per tool: `tool`, `installed` → `latest`. When `other_copies` is not
empty, add that an older copy sits later on `PATH` (it does not run, but an
upgrade through it changes nothing). With a ready gate, ask one question
in plain text (timed: "Showing a Question" in `hosts.md`). Nothing follows
the question.

| Option | Effect |
|---|---|
| Upgrade now (Recommended) | Run the setup skill with the `tools` argument. It upgrades through `via` (how the tool was installed), then continue the original request. |
| Continue with the current versions | Ask again at the next start after the check interval. |
| Skip these versions | Run `AP doctor --json --skip-updates`. These releases are not offered again; a newer release is. |

Recommend **Continue** instead when `active_sessions` is not empty: a
restart of a running session would pick up the new binary in the middle of
its run (and Windows locks a running `.exe`). Without a reply within the
`preflight` response time, continue with the current versions and log it:
installers need a yes and never run unattended. When an update also clears
an optional item (the runner has no plan review), ask only this question.
Report nothing when `updates_check` is `offline` or `off`.

## Optional Items

The optional items are `setup_gate.optional` and each item of `setup-check`
with `required: false` and `ready: false`. Ask about them only with a ready
gate. Offer each one once in a conversation: after a skip or no reply, do
not offer it again. The offer is timed (the `preflight` response time,
10 min, `response-times.md`): plain text with a push notification, as the
last part of the message. Nothing follows the question.

- Name each item in one line, then ask: run setup now (Recommended), or
  continue. Without a reply within the response time, continue and log it:
  setup needs the user and never runs unattended.
- Skip each row with `needed_for: "epic"` (the row `epic_runner`). The epic
  item is shown only when `flow kind` refuses: see "An Epic Item".
- An `update:<tool>` item is the question of "An Update".
- A `config:<id>` item: a new version added or changed a setting. Do not
  ask to run setup. Follow
  `../autopilot-setup/references/config-updates.md` (from the `autopilot`
  skill directory): one question for each topic. Without a reply, record
  `keep`, change no file and put it into the final report.
- `doc_drift` (`cli_config.doc_drift`): the `--doc` list in `claude_args`
  names files that no longer exist (`missing`) or misses docs the Codex
  wrapper picks up from its folders (`unlisted`), so Claude and Codex calls
  route on different docs. Name the files in one line and offer to fix
  `claude_args` now (`config-set`, keeping everything after ` -- `
  unchanged), or continue.
- A read-only remote (`git_push` is false): runs keep their commits local.
  An epic is different. Before it starts, say that `design start` must push
  `epic/<slug>`, so the epic stops there without push access.

## An Epic Item

An epic needs a runner with the design step (ralphex.windows
v1.7.0-windows.7 or newer). The item `epic_runner` says that the runner is
older. It is no item of the general gate: it is in neither
`setup_gate.required` nor `setup_gate.optional`. So a SIMPLE flow, `plan`
and the timed offer of "Optional Items" ignore it.

```
flow kind ... complex ─► runner has the design step ─ yes ─► kind recorded
flow start --kind complex            └─ no ─► error: epic_runner + fix
                                                  └─► setup ─► same command again
```
**Note:** only the epic path checks the runner for the design step. The
refusal leaves the flow `pending`, and `flow start` makes no flow.

When `AP flow kind --flow <flow> --kind complex` or
`AP flow start --kind complex` refuses with `epic_runner`, show the item in
one line with its `text` and `fix`. Then ask the untimed question of "A
Required Item": run setup now (Recommended), or stop. After the upgrade,
run `flow kind` again (or `flow start --kind complex`, which made no flow). A runner with an
unknown version never blocks.

`setup-check` (the row `epic_runner`, `needed_for: "epic"`) and
`doctor --json` (`setup_gate.epic`) show the same item earlier. They are
advice and never open the gate: the refusal of `flow kind` is the final
check.

## Running Setup From Another Skill

Read `../autopilot-setup/SKILL.md` (relative to the `autopilot` skill
directory) in full and follow it, or load it by name where the host can
(see "Naming the Commands" in `hosts.md`). Keep the original request with
its arguments, also the runner flags. Give setup the tool list, so it does
not read the repository again. Pass the argument when only one part is
open:

| Open | Setup argument |
|---|---|
| Items of more than one part, a login, a notification setting or a config change | none (setup checks and follows its case) |
| Only tools, also repository tools, or a newer release (`updates`) | `tools` |
| Only the classifier key | `key` |
| Only a repository config (any of the three files) | `reconfigure` when `.ralphex/config` exists (it offers the missing files first), else `repo` |

Setup ends with its final check. After "Setup is complete", continue with
the original request and its original arguments. The user does not type it
again. Say so in one line ("Setup done. Back to planning: add caching.").
When the user stops setup first, show what is still missing and start
nothing.

A report of a setup has the style of "Reports for the User" in `report.md`.
The lines and the questions of the gate are not reports.
