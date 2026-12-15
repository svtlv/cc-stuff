# Running Under Any Agent Host

The skills work in any agent that can load a `SKILL.md`, read files and run
shell commands: Claude Code, Codex, Gemini CLI, OpenCode, Cursor, Copilot
and others. Decide by **capability**, not by host name. `doctor` reports a
`host` hint (`claude-code`, `codex`, `gemini-cli`, `opencode` or
`unknown`); trust the tools actually available over the hint.

**Any terminal works, and Orca is optional.** The terminal changes only one
thing: how a wake line reaches an idle chat ("Waking a Limited Chat"). For a
host that autopilot does not know yet, see "Add a New Host".

## Required

For native Windows shells, read `windows.md`: use `py -3` or `python`,
PowerShell syntax and the `.cmd` + `.py` routing wrapper. Git Bash and WSL
are optional. The driver uses the same Python implementation on all platforms.

| Capability | Why | When missing |
|---|---|---|
| Shell commands (Claude Code: `Bash`) | Every step calls the driver (`python3`, `git`, the runner) | The skills cannot work; say so and stop. |
| Long-lived processes with network | The driver's supervisor outlives the command that starts it; models need the network; the setup checks log in to the agents and the Git remote | Run autopilot commands with full access (outside the sandbox, or with the host's escalation/approval), also `doctor`, `setup-check` and the build commands of setup. `doctor` adds a `setup_incomplete` item when the shell has no network. |
| Reading and writing files (Claude Code: `Read`, `Write`, `Edit`, `Glob`, `Grep`) | Sibling skills and references are loaded by path; plans, epics and configs are written | Shell commands do it |

State goes to `~/.local/state/autopilot` (`%LOCALAPPDATA%\autopilot`), or
to `<repo>/.git/autopilot` when a sandbox blocks the home directory (the
common `.git` of the main checkout, so every linked worktree uses the same
folder). The
driver strips the host's own session variables (`CLAUDECODE`,
`CODEX_THREAD_ID`, `CODEX_SANDBOX`, ...) from the runner's environment, so
a nested `claude` or `codex` never believes it runs inside the host.

## Optional, With Fallbacks

| Capability | Use | Fallback |
|---|---|---|
| Background command with completion notice (Claude Code: `run_in_background`) | Run `next` (Bash timeout 7200000 ms) or `ask-timer wait` in the background, end the turn, continue on the notice; the user can talk meanwhile | Async process polling (next row), else the row "Neither" |
| Async process polling (Codex: `exec_command` yielding a session, polled with `write_stdin`) | Start `next`, poll the same process until it exits; keep the turn active | The row "Neither" |
| Neither | Run `next --timeout 60` and `ask-timer wait --max 60` in the foreground in a loop, posting updates between calls | Runner prompts still auto-answer on the driver's timer |
| Question tool (AskUserQuestion and similar) | Only for an untimed question, and only when the user wrote in the last 5 minutes ("Showing a Question") | Numbered options in plain text |
| Push notification tool (Claude Code: `PushNotification`) | One push for each shown question and each re-post | `AP question shown <qid> --notify` or `AP notify`: a desktop notification on macOS and Linux |
| Terminal that can be typed into (tmux, WezTerm, kitty, iTerm2 or an Orca tab) | The supervisor wakes the owner chat after its usage limit by typing one line: any provider (`control.md`) | Orca chat message, else desktop notification |
| Orca chat session (`ORCA_AGENT_SESSION_ID` and the `orca` command), only in a flow | The same line goes to the chat with `orca agent send` | Desktop notification. Every other terminal and Codex need no Orca |
| Scheduled prompts (Claude Code: `CronCreate`, and `CronDelete` to end one) | The wake-up of a limited flow ("Waking a Limited Chat"). Also the optional chat wake cron when the tab cannot be typed into: it wakes an idle chat (`control.md`) | Typed wake line, notification |
| User job manager of the system (launchd, `systemd --user`, Task Scheduler) | Keeps the watchdog alive, which restarts a lost supervisor with no chat and no tool of the host, the same in every host (`control.md`). It starts the watchdog again after a kill and at the login | A detached watchdog process: no restart after a kill and no start at the login |
| Plugin hooks (`UserPromptSubmit`, `Stop`: Claude Code, Codex after trust) | Tell a chat about unwatched runs; keep the owner chat watching | `AP watch-status` at the start of any autopilot skill |
| Chat id in the environment (Claude Code: `CLAUDE_CODE_SESSION_ID`; Codex: `CODEX_THREAD_ID`) | Tells the owner chat from another chat; the hooks and `flow next` then see a change of its account | A flow or session with no owner counts every `flow next` and `next` call as its chat. With no hooks, the account check is the start of the next `flow next` or `next` ("Check the Account First" in `limits.md`). To continue the work of a chat with an id in a host without one, log in to the new account, then run `AP stop <session>` and `AP resume <session>` |
| Loading an Autopilot skill by name (Claude Code: the Skill tool, Codex: `$name`) | Setup and other steps that call an Autopilot skill | Follow the linked instructions for that skill |
| Selecting an external skill from a plain-language request | Reports and other external tasks | Follow the applicable Autopilot reference |
| Subagents (Claude Code: the Agent tool in the background; Codex: subagents) | Only a read-only helper of the chat: the diagnosis of a failure (`recovery.md`), a large report walkthrough, the release lookups of setup. A flow uses no subagent: its conductor runs each step | The chat does the same work itself |

The conductor and a decision model never talk to the user and never use a
question tool: they send each critical question to the flow's queue, and the
question names who waits (`--from`). Only the orchestrator chat asks the user
("Relay a Question" in `orchestrator.md`).

A turn that ends while a session runs is fine only when something will wake
the agent again (a completion notice). Without one, keep the turn active
with foreground `next` calls until the session ends; the run itself
continues either way, and `list`/`next` reattach later.

## The Decision Model

A decision model handles one event of a flow with no chat ("The Decision
Model" in `orchestrator.md`). It is a headless process that the driver starts,
not a subagent. The `headless` field of the row of the executor in the
`hostenv.HOSTS` table gives its command, so it needs no tool of the host:

| Host | The decision model | Fallback |
|---|---|---|
| Claude Code | `claude -p`, for `executor = claude`. The driver starts it, never the chat | A failed route starts the host default model and sends one `⚠` line. With no `claude` on the clean `PATH`, the decision ends with `no-cli` and the driver asks the user |
| Codex | `codex exec`, for `executor = codex`. The driver starts it, never the chat | The same, for `codex` |
| A host with no subagents | The same CLI of the executor: `claude -p` or `codex exec` | Nothing more: the decision model needs no subagent and no tool of the host |

The executor of the effective config selects the CLI, not the host of the
chat. So a Claude Code chat with `executor = codex` gets `codex exec`. The
flags of the model and the effort are in "Add a New Host" below.

## Change Requests

A change request needs no tool of the host. On each host (Claude Code,
Codex or another host), the chat records the request of the user with its
shell tool: `AP change add --flow <flow> --text "<the request>"`. The
conductor applies it at the next safe point with a decision model
(`plan-change`): `claude -p` or `codex exec`, as above. `flow next` shows
the update lines `recorded`, `applied` and `refused` ("Change Requests" in
`orchestrator.md`).

## Long Waits of the Chat

The chat waits with `flow next` (and with `next` for a run with no flow).
Each return costs a model call, so each wait is as long as the host permits:

| Host | Command limit | The wait |
|---|---|---|
| Claude Code | 2 hours for a background command | `flow next` in the background with its default (`--timeout 6900`, below that limit); Bash timeout 7200000 ms |
| Codex | None for a process that the agent polls | The default `--timeout 6900`; poll the same process until it exits |
| Another host | The limit of its command tool | `--timeout` below that limit; 60 when the limit is unknown (the row "Neither" above) |

The conductor and a decision model do not wait in a chat: they are processes
of the driver.

## Waking a Limited Chat

A limited flow always gets a recorded wake-up (`AP flow wake --at`, "Wake the
Chat at the Reset" in `limits.md`). Then arm the wake tool of the host. Choose
by capability:

| The host has | Do at arm time |
|---|---|
| Its own continue after a limit | Use it, and arm a scheduled prompt too when there is one: autopilot cannot confirm the host setting |
| A scheduled prompt (Claude Code: `CronCreate` with `recurring: false`, or an equal tool) | Arm it once for the wake time, with the wake prompt of `limits.md` |
| No scheduled prompt (Codex, and most other hosts) | Nothing more: the watchdog wakes the chat |

The watchdog is the fallback in every host. It needs no tool of the host:

| The chat runs in | At the wake time the watchdog |
|---|---|
| tmux, WezTerm, kitty, iTerm2 or an Orca tab | types the wake line into the tab |
| An Orca chat | sends the line with `orca agent send` |
| Another terminal on macOS or Linux, or a failed command above | shows a desktop notification |
| Another terminal on Windows | cannot reach the chat: the user sends a message after the reset |

## Waits and Logins

Each feature of a long run works without a tool of one host:

| Feature | Claude Code | Codex | Another host or terminal |
|---|---|---|---|
| Start of a dead conductor ("Recover the Flow" in `orchestrator.md`) | The watchdog starts it again. The chat starts no subagent | The same | The same. It needs no chat and no host tool |
| A decision of the flow ("The Decision Model" above) | The driver starts `claude -p` or `codex exec` | The same | The same CLI of the executor |
| Grouped updates of `flow next` | `flow next` in the background | Poll the same process | `flow next` in short chunks. The driver groups in each case |
| Pause on an expired login ("Expired Login" in `orchestrator.md`) | Relay the question; the user runs `claude auth login` | The same; the user runs `codex login` | The same. The script sends a desktop notification on macOS and Linux |
| Long waits | "Long Waits of the Chat" | The same table | The same table |
| Wait of a run for the network ("Sleep and Network Loss" in `recovery.md`) | The supervisor waits for the API of the CLI that runs the work | The same, also for the API of Codex | The same. It needs no chat, no host tool and no Orca |
| Wake-up of a flow that no chat watches ("The Idle Wake-up" in `driver.md`) | The watchdog sends the line to the tab or the Orca chat, else a notification | The same | The same table as "Waking a Limited Chat". In a terminal that cannot be typed into: a notification on macOS and Linux, and on Windows the next message of the user |
| End of the watcher of a `done` flow ("End the Flow" in `orchestrator.md`) | `flow next` in the background ends by itself with `FLOW done`. Start no new one | The polled `flow next` process ends by itself. Start no new one | The next short `flow next` call prints `FLOW done`. Stop the loop |

## Showing a Question

This part is the single source of the rule. Other files link to it.

A timed question has a response time (`response-times.md`): the recommended
answer is taken at the deadline. The user may be away, so the chat must
show it in a way that never blocks the chat. Do these steps in this order:

```
AP question shown <qid> --nudge ─► push notification ─► (Claude Code) background flow next ─► the text ─► end the turn
        │ timer starts, the driver prints the final text       tool calls come first            last part of the message
```
**Note:** the driver starts the timer and gives the exact text. The text is
the last part of the last message. The turn ends right after it.

1. Run `AP question shown <qid> --nudge`. Add `--notify` when the host has
   no push tool. The timer starts and the driver prints the final `text`.
2. Send a push notification for each shown question and each re-post:
   `PushNotification` or the host's equal. Without such a tool, `--notify`
   in step 1 did it. A timed question that is not in the queue (an agent
   timer) uses `AP notify --text T`.
3. Claude Code: start `AP flow next --flow <flow>` in the background
   ("Waking the chat after a question" below).
4. Write the `text` as the last part of the last message, after every tool
   call. Nothing follows it: no tool call, no other sentence, no second
   question. End the turn at once.

Rules:

- Never use a blocking dialog for a timed question. A dialog stops the
  monitor and the timer, and the user may not see it.
- A dialog is for an untimed question only: a missing tool, an install, a
  key, a login, `plan_pick` or a free-text answer. Use it only when the user
  wrote in the last 5 minutes. The current turn must start from their
  message, not from a background notice or a wake line. Else ask in plain
  text.
- While a head question is open, every reply of the chat ends with the
  "Open question" block (`question list` gives it as `open_block`). This
  includes the answer to an unrelated message of the user.
- Show every head that `flow next` gives, also a `REPLAY`. A head that was
  never shown comes back with `NOT SHOWN`. A head with no reply comes back
  once with `REPOST`.
- Never answer a shown or critical question `--by agent` without showing it.
  One exception: a pure duplicate that the latest message of the user
  already answers. Then give the reason with `--reason`, so the log keeps it.
  The driver warns when an agent answers a critical question that was never
  shown.
- Read the reply with `AP question answer <qid> --reply "<reply>"`. A
  reply that is not an option, a number or a known word comes back with
  `understood: false` and the form again. Ask once more.

### Waking the chat after a question

The chat ends its turn after it shows a question. Something must wake it
at the reminder time and at the deadline.

| Host | What wakes the chat |
|---|---|
| Claude Code | The completion notice of `AP flow next` that runs in the background. Start it before the text, because a tool call cannot follow the text. |
| Codex, and every host with no completion notice | `AP question shown --nudge`. A detached timer process (no model call) types one wake line into the owner tab at the reminder time and at the deadline. At the deadline it first takes the recommended answer, so the flow goes on when the chat is idle. |
| No tab that can be typed into, in an Orca chat | The same line through `orca agent send`. |
| Neither | A desktop notification. The reply of the user wakes the chat. |

A Codex poll (`write_stdin`) needs an active turn, but the turn must end
after the text. So do not wait for a poll in that turn. For an agent timer
(`ask-timer`) on such a host, add `--nudge` to `ask-timer start`. It starts
the same kind of timer process, which types
`autopilot: timer <id> reminder` (or `expired`) into the tab. The woken chat
runs `AP ask-timer wait --id <id>`. Do not start `ask-timer wait` in the
background there. The woken chat runs
`AP flow next --flow <flow>`. It gets `REPOST`, or the closed line and the
next head.

### Reminders of runner prompts

A runner prompt of a standalone run and an agent timer have no queue
question. Their reminders work the same way. On a `reminder` result of
`AP ask-timer wait`, or a `reminder` event of `AP next`, show the whole
stored form again as the last part, send `AP notify`, and end the turn.
`AP ask-timer start --text` stores the form.

## Naming the Commands

Write next-step commands in the form the current host uses:

| Host | Full run | Epic design | Plan only | Run only | Setup |
|---|---|---|---|---|---|
| Claude Code (plugin) | `/autopilot:autopilot` | `/autopilot:autopilot-design` | `/autopilot:autopilot-plan` | `/autopilot:autopilot-run` | `/autopilot:autopilot-setup` |
| Codex | `$autopilot` | `$autopilot-design` | `$autopilot-plan` | `$autopilot-run` | `$autopilot-setup` |
| Other hosts | the host's skill invocation, or a request such as "use the autopilot-run skill on docs/plans/x.md" |

## Choosing a Skill by Its Task

Call skills in the Autopilot plugin by name or follow their direct links.

For an external skill, describe the task to the host in plain language.
Use the skill the host selects. For example, ask to explain and summarize
a Markdown file. Include the file path and any arguments the task needs.

If the host has no matching skill, use the applicable Autopilot reference.
For an explanation and summary, write the compact report below. The
conductor uses this format for plan and epic explanations it writes without
a model ("Reports for the User" in `report.md`).

   ````markdown
   # <plain title>

   <One or two sentences: what it is and why it matters.>

   ## Summary

   - **[<main point>](<file>:<line>)**, <short explanation>.

   ## Explanation

   ### <important part>

   ```
   <diagram>
   ```

   **Note:** <what the diagram shows>

   <table, with links>
   ````

   Put a **Note:** under each diagram. A point with no file has no link.
   The length follows the size of the subject: a small report has a few
   bullets and one short explanation.

## The Work Itself

The runner plans and executes through Claude Code (`claude_command`, any
Claude-compatible stream-json command) or Codex (`executor = codex`,
`codex_command`), both routed by agrouter in the recipes. The router can choose among every CLI its config
describes, but the executor seen by the runner must speak one of those two
protocols. The host running these skills does not need to match the
executor: a Codex host can drive Claude-executed runs and the other way
round.

## Where a CLI Keeps Its Conversations

A resume under another account copies the conversation files of each CLI that
the session uses ("The Session Files After an Account Change" in
`recovery.md`). The agent host that runs the skills does not matter here.

| CLI | Place of the files |
|---|---|
| Claude | `<CLAUDE_CONFIG_DIR or ~/.claude>/projects/<run folder name>/` |
| Codex | `<CODEX_HOME or ~/.codex>/sessions/<year>/<month>/<day>/rollout-*.jsonl` |

**Note:** `<run folder name>` is the run folder path with each character
outside `A-Za-z0-9` as `-`.

When the executor CLI keeps its conversations in another store, the log gets
the line `exact resume lost: session not on the new account (<reason>)`. The
resume goes on, and the runner starts a new conversation.

## Add a New Host

A host that loads a `SKILL.md` and runs shell commands works with no change.
`doctor` calls it `unknown`. These parts need nothing from the host:

| Works with no change | How |
|---|---|
| Plan, run, publish, epics | The driver does the work |
| Watch | Short foreground calls (the row "Neither" in "Optional, With Fallbacks") |
| Questions | Plain text, and the timer of the driver |
| Wake-up after a limit or of a flow that no chat watches, restart of a lost run | The watchdog |
| Recovery after a kill | `AP watch-status`, then `AP flow recover --flow <flow>` |

To give a host more than that, add these parts. Change no other code:

| Add | Where | It gives |
|---|---|---|
| One row | `HOSTS` in `scripts/autopilot_driver/hostenv.py` | The name in `doctor`, the owner chat, the sandbox facts and a clean environment for the runner |
| The tools of the host | The tables of this file, each with its fallback | The chat uses these tools |
| The form of its commands | "Naming the Commands" | Next steps that the user can type |
| The hooks, when the host has them | Its plugin files: call `autopilot.py hook prompt`, `hook stop` and `hook session-start` with JSON on stdin (`session_id`, `cwd`) | The chat hears about unwatched work |

One row has these fields. Only the first two are necessary:

| Field of the row | Holds |
|---|---|
| `name` | The name of the host in `doctor` |
| `markers` | Variables that are set only in this host |
| `session_id` | The variable with the id of the chat. The hooks must send the same id |
| `sandbox` | Variables that are set only in a sandbox of the host |
| `no_network` | Variables that are set only in a sandbox with no network |
| `removed` | More session variables that the runner must not see. `NAME*` is each name that starts with `NAME` |
| `executor` | The ralphex `executor` value (`claude`, `codex`) whose CLI this host is |
| `headless` | The command of a decision model with no chat, such as `('claude', '-p')`. The driver adds the prompt and the rights |
| `model_args` | The flags that pick the model of a decision model, with `{}` for the model, such as `('--model', '{}')`. The driver adds them when agrouter decides a model |
| `effort_args` | The flags that pick its effort, with `{}` for the effort, such as `('--effort', '{}')` |

The decision model of each built-in host (`headless`, and the flags of `model_args` and `effort_args`):

| Host | Command | Model flags | Effort flags |
|---|---|---|---|
| Claude Code | `claude -p` | `--model M` | `--effort E` |
| Codex | `codex exec` | `-m M` | `-c model_reasoning_effort="E"` |

**Note:** the driver adds a flag only for a model or effort that agrouter chose and that is a plain word. A `null`
value, or a host with no such field, adds nothing, so the host default runs ("Routing of a Decision Model" in
`driver.md`).

```python
Host('my-host', markers=('MY_HOST',), session_id='MY_HOST_CHAT', removed=('MY_HOST_*',))
```

## Installing Outside the Plugin Hosts

Copy or symlink the five directories `autopilot`, `autopilot-design`,
`autopilot-plan`, `autopilot-run` and `autopilot-setup` (from `autopilot/skills/`) into a
directory the host loads skills from. Keep them side by side so the shared
references resolve. The host can use any installed skill that explains and
summarizes a file.
