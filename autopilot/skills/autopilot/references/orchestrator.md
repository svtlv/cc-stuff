# The Orchestrator

The main chat is the orchestrator. It starts the flow and then only watches
it: it shows the queue questions and the update lines, takes the change
requests and writes the final report. The driver does the work of an epic
flow and of a SIMPLE flow. Its conductor (`AP flow conduct`) runs the design
session, each plan, run, publish, CI wait and merge, and the final pull
request. The chat starts no subagent for the flow.

```
 user ◄──► chat ◄── AP flow next ◄── <state>/flows/<flow>/
            │  flow start · flow kind · question answer · change add   ▲
            ▼                                                          │
      AP flow conduct ── ralphex sessions · decision models · publish · merge
            ▲
            └── the watchdog starts a dead conductor again
```
**Note:** the chat starts the flow, relays the questions and records the
changes. The conductor keeps each step in `conductor.json`, so a lost chat or
a killed conductor loses no work.

No chat restarts a worker: `flow recover` reports a lost session and a dead
conductor, and the watchdog starts the conductor again.

`AP` is `python3 <autopilot-skill-dir>/scripts/autopilot.py`
(`driver.md`). The terms: an epic is a design document, a story is one
step of the epic and one plan, and a task is one `### Task N:` section of
a plan (`docs-layout.md`).

## Start the Flow

1. Run `AP flow start --task "<task in one line>" -- <runner flags>` from
   the repository root, after the setup gate (`preflight.md`). The runner
   flags are those after `--` in the request; with none, leave out `--`.
   Without `--kind` the flow starts in triage: kind `pending`, stage
   `triage`. Keep `flow` and the `env` line
   (`AUTOPILOT_STATE_DIR=<absolute state root>`) of the result.
2. Ask the triage question through the queue, so it has a flow ID, a
   timer and a log entry:

   ```
   AP question add --flow <flow> --from orchestrator --question "One story or an epic?" \
     --option "One story: one plan, one run, one pull request" \
     --option "An epic: a design with stories, each with its own plan and pull request" \
     --recommend <N> --reason "<why>" --decision triage
   ```

   Recommend an epic when the task has two or more parts that can ship
   alone, needs an architecture decision before any plan, or is too large
   for one plan of about ten tasks. Recommend one story in all other
   cases.
3. Relay it ("Relay a Question" below). On the answer, run
   `AP flow kind --flow <flow> --kind simple|complex --reason "<answer>"`.
   The driver records the result once and starts the conductor. `plan`,
   `run` and `design start` refuse a `pending` flow. A refused `complex`
   leaves the flow `pending`: follow "An Epic Item" in `preflight.md`, then
   run `flow kind` again.

A plan file as the input skips triage: run `AP flow start --kind simple
--task "<plan title>" --plan <plan file> -- <runner flags>`. The conductor
checks the plan and continues from the explanation.

`flow start --kind simple|complex` and `flow kind` start the conductor. From
then on, the chat only watches the flow ("Watch the Flow").

The conductor reads the `decide` timeout itself. With `[timeouts] decide =
0`, a SIMPLE flow runs its plan with no implement question, and `flow next`
shows one `⏩` line. An epic always asks the design-review question.

## Keep the Base Checkout Clean

The base checkout is the folder where the flow started. No backlog item
and no README line of the flow stays there ("The Base Checkout" in
`backlog.md`). Add an item with `AP backlog add ... --flow <flow>` only.
Run it in the epic or run worktree when the flow has one. Before that, the
item waits in the flow folder as `pending`. Never write an item file by
hand in the base checkout. Name each item that is still pending in the
report.

The first `design start` of the conductor moves the files that the flow
changed there to the epic branch, and the base checkout gets them back as
committed. The flow log has one note with its `kept` and `stayed` files:
name them in the report. Do not copy, commit or delete them by hand.

## Safety

The chat runs no step of the flow. A test or smoke test that the chat runs
itself uses its own `mktemp -d` folder in a new variable, inside one shell
call. Never delete or write the live state folder, a flow file, the state
mirror or another story's worktree. Never `rm` the worktree, the state root
or the mirror.

## The Conductor

| Flow | The conductor | In `driver.md` |
|---|---|---|
| SIMPLE | Plan, explanation, implement question, run, publish. The flow ends at the publish: the user merges the request | "The SIMPLE Stages" |
| Epic | `ralphex --design` with its draft, the design check, the design-review question and `design start`. Then for each story: plan, run, publish, CI wait and merge. Then the pull request of the epic | "The Conductor", "The Story Stages", "The End Stages" |

Each story starts only after all its dependencies are merged. The driver
allows at most 3 active stories (planning, running or merging). Failed
checks and a merge conflict start a decision model ("The Decision Model").
A conflict that the model cannot fix comes to the user as a question.

`design merge` removes the story worktree and branches. It keeps a worktree
that can hold work and logs a `recovery` decision with the reason.

A SIMPLE flow with a run worktree keeps it for review. When the user says
that the pull request is merged, run `AP flow cleanup --flow <flow>` from the
base checkout. Do not run it before: an open request changes nothing.

When the user says how to publish a SIMPLE flow ("push only", "keep it
local", "open it as a draft"), record it at once with
`AP flow publish-choice --flow <flow>` and the matching `--mode` or
`--draft`. The publish of the conductor reads this record.

## Watch the Flow

Run `AP flow next --flow <flow>` in the background (Bash timeout
7200000 ms) and end the turn. Run it again after each return. It holds
the flow watcher lease and returns when the flow needs the chat. Routine
updates (task, review and plan rounds, commits) come together: with the next
important event, or after 30 minutes ("Grouped Updates" in `driver.md`).

| Line | Action |
|---|---|
| `[Story 3: UserService · run] ...` or `[plan] ...` | Post the update line as it is. Post nothing else for it. |
| `QUESTION <qid> ...` | Relay it (below). The marks `REPLAY`, `REPOST` and `NOT SHOWN` also need the full text again. |
| `Story 3: UserService: planning → running` | Post it as one line. |
| `• Change ...`, `✓ Change ...`, `✗ Change ...` | Post it as one line ("Change Requests"). |
| `⏱ <qid> no reply ...` | Post it. The queue took the recommendation. |
| `⏩ ... (decide = 0)` | Post it as one line. The run starts without the implement question. |
| `waiting for you: <qid> (worker <label>)` in the flow line, or ` · waiting for you: <qid>` in an update tag | A session or the conductor waits for the answer of the user. Say so when the user asks what the flow does. |
| `ACCOUNT CHANGED: <old> → <new> ...` | Post the block. Do not wait for the reset of the old account. See "After an Account Change". |
| `LOST`, `NO WORKER`, `QUIET WORKER` | Run `AP flow recover --flow <flow>`, which the line names ("Recover the Flow"). `QUIET WORKER driver` is a dead conductor: the watchdog starts it again. |
| `LIMIT (...)`, `LONG LIMIT (...)` | Arm the wake-up before the turn ends ("The Wake Path"). For `LONG LIMIT`, ask the user first. |
| `WAKE: the usage limit reset ...` | Run `AP flow wake --flow <flow> --fire` and do its plan ("The Wake Path"). |
| `⏸ The <tool> login does not work any more ...` | Post it. Relay the untimed question of `autopilot` ("Expired Login"). |
| `FLOW stopping → stopped` | The flow stopped. Write the final report ("End the Flow"). |
| `FLOW done ...` | The work is published. Write the final report. Do not run `flow next` again ("End the Flow"). |
| `NO NEWS` | Post nothing. Run `flow next` again. |

## Relay a Question

The queue serves one question at a time. Only the head (the oldest open
question) has a running timer, and it starts at `question shown`. When no
chat watches the flow, the conductor starts it, so the flow goes on. Every
queue question is timed, so follow "Showing a Question" in `hosts.md`: plain
text, a push notification, the text as the last part, and the turn ends.

1. When the question has a `Draft:` file, read the full Markdown and the
   format problems in `Details:`, if present. A question from a decision
   model already needs the user's input. For a review from the driver that
   the user has yet to see, apply "Critical or Trivial" in `response-times.md`.

   If the review is trivial, use `AP question answer <qid> --by agent
   --reason "trivial: <why>"` and the applicable `--action`. For `revise`,
   include the feedback with `--text`. Post one `⏩` line with the answer,
   reason and link. Continue watching.

   For a critical review, explain and summarize the document. Include its
   link before the question. Follow "Reports for the User" in `report.md`.
   If the question has a `Details:` file, show its main points. If those
   details explain a plan or an epic, keep the link to that document.
2. Run `AP question shown <qid> --nudge`, with `--notify` when the host has
   no push tool. The timer starts now, and the driver prints the final
   `text`: the question, the numbered options, the recommendation with its
   reason, the clock time of the default, how to answer, and who waits
   ("Asking" in `response-times.md`).
3. Send the push notification (`PushNotification` or the host's equal).
4. Claude Code: start `AP flow next --flow <flow>` in the background.
5. Write the `text` as the last part of the last message. Nothing follows
   it. End the turn.
6. On the reply, run `AP question answer <qid> --reply "<reply>"`. The
   driver reads a number, an option text or a known word. `--by` is `user`.
   For a trivial reply ("you choose"), use `--by agent` with `--reason`.
   A reply that the driver cannot read returns `understood: false` and the
   form again: show it and ask once more.
   A result with `kept_answer` is not a failure: the session is lost, and
   the driver keeps the answer. Tell the user, do not ask again, and run
   `AP flow recover --flow <flow>`.
7. "wait" or "more time" gives `AP question extend <qid> --by 30m` (the
   `--reply` form does it too); "don't decide for me" gives `--never`.

`REPLAY` (the question was shown to an earlier chat), `REPOST` (no reply
yet at the reminder time) and `NOT SHOWN` (an earlier `flow next` gave it,
but the chat never ran `question shown`) each give the full text again.
Show the text again, run `question shown` again (the deadline stays), send
the push notification, and end the turn. Do not show a second question
before the head is answered.

While a head question is open, end every reply with the "Open question"
block. `AP question list --flow <flow>` gives it as `open_block`: the
question, the numbered options, the recommendation and the clock time of the
default. This includes the answer to an unrelated message of the user.

## The Design-Review Question

The design session (`ralphex --design`) first prepares its draft for review.
If the review needs user input, show the summary and link to the Markdown
file in `docs/designs/`. The driver updates the same file after `revise`.
After acceptance, the conductor checks the epic file and asks the
design-review question "Start the stories of this epic?".

The explanation comes before the question. The conductor writes
`<flow_dir>/epic-explain.md` with no model: the compact built-in report
("Reports for the User" in `report.md`). That file is the `--details-file`
of the question: the design-review details file. Read the file and show it
in short form, with a clickable link to the full epic, before the question.

A yes records the Git blob hash of the file as the accepted revision.
`design start` takes only that revision. A file changed after the yes
needs a new design-review question, and the conductor asks it. A no stops
the flow: write the final report.

After the start, a change of a story goes through a change request
("Change Requests"), not through an edit of the epic file.

## The Decision Model

A decision model handles one event of the flow with no chat. It is a
headless `claude -p` (Claude Code) or `codex exec` (Codex), not a subagent.
The `executor` of the effective config selects it. A host with no subagents
uses the same CLI of the executor. The driver starts it, never the chat. Its
events are `design-prompt`, `design-format`, `plan-prompt`, `review-choice`,
`run-failed`, `plan-change`, `ci-failed` and `merge-conflict` ("The Decision
Model" in `driver.md`).

The driver routes each start with agrouter: the model and the effort for
this event, with no cache between starts ("Routing of a Decision Model" in
`driver.md`). A repository with "No router" makes no agrouter call: the
model runs with the host default (source `rule`).

A route that fails sends one `⚠` line to the chat:

```
⚠ autopilot: flow <flow>: the decision model of <flow>.d<N> (<event>) starts with the host default model, because its route failed (<class>).
```

Post it as one line. The model still runs, so do nothing else. A model that
needs the user asks a queue question: relay it as each question. A lost
decision model gets a `run here` item with `AP resume <session>` ("Recover
the Flow"). The final report lists each start with its model, effort and
source (`report.md`).

## Change Requests

The user can ask for a change while the flow runs: "fix X", "change task
3", "skip task 4", "add a task". Record it at once:

```
AP change add --flow <flow> [--step <id>] --text "<the request of the user>"
```

```
user ─► chat: AP change add ─► recorded ─► conductor at the next safe point
                                                 │
                     ✓ applied · Task <n> ◄──────┴──────► ✗ refused: <reason class>
```
**Note:** the chat only records the change. The conductor applies it at the
next safe point of the story, with a decision model (`plan-change`).

- Use `--step <id>` for one story. With no `--step`, the change is for each
  story that is not merged. A SIMPLE flow has one story: leave out `--step`.
- The text holds no secret and no name of a secret key, and has at most 4000
  characters. Use `--text-file <file>` for a long text.
- `flow next` shows each state once. Post each line as it is:

| Line | Meaning |
|---|---|
| `• Change <flow>.c<N> · Story <id> · recorded: the driver applies it at the next safe point` | The change waits for a safe point |
| `✓ Change <flow>.c<N> · Story <id> · applied · Task <n>` | The plan has the change |
| `✗ Change <flow>.c<N> · Story <id> · refused: <reason class>` | The change did not go in. `AP change show <flow>.c<N>` gives the text |

A line for the whole flow, and each line of a SIMPLE flow, has `flow` in
place of `Story <id>`. The reason classes and the safe points are in "Change
Requests" in `driver.md`. A request that is not a change of the plan (a
status, a stop, another model) follows "Mid-Run Requests" in `control.md`.

## Recover the Flow

`AP flow recover --flow <flow>` reads the state and changes nothing, so it
is always safe. A part of the flow that its conductor runs gets no item.

```
LOST · NO WORKER · QUIET WORKER · a new chat ─► AP flow recover --flow <flow>
                                                       │
         ┌────────────────────────┬────────────────────┼──────────────────┐
         ▼                        ▼                    ▼                  ▼
  nothing to recover:      nothing to recover:     run here           BLOCKED
  its conductor runs it    its conductor stopped   the chat runs it   ask the user
```
**Note:** the driver finds the action from the flow state. The chat only
runs the command of an item or asks the user.

| The output says | Do |
|---|---|
| `nothing to recover: its conductor runs it` | Nothing. The conductor works, or the watchdog starts it again. Run `flow next` again. |
| `nothing to recover: its conductor stopped (<reason>)` | The watchdog gave up after 3 starts with no progress. Read `conductor.log` (the line names it), fix the cause, then run `AP flow conduct --flow <flow>` in the background. |
| `run here` | Run the command in this chat: a stopped queue answer, a stopped wake-up, the move of an account change, or `AP resume <session>` of a lost decision model. |
| `BLOCKED` | The reason is `exact resume lost: <reason>`, a journal that cannot be read, a stopped session or a long limit. Do the step below it. It needs the user ("Exact Resume Lost" in `recovery.md`). |
| An item with a worker brief | The flow has no conductor record: autopilot 2.1.0 started it, or `flow rebuild` made it. No conductor runs it, and no chat worker starts. Tell the user. Run and publish each story that is not done by hand, as for a rebuilt flow ("A Lost State Folder and Mirror" in `recovery.md`). |

On `nothing to recover` with another reason, run `flow next` again: it
reports a lost session after 3 minutes. Write no command by hand and add no
step: each item has the command.

## The Wake Path

**Never leave a limited flow without an armed wake-up** ("Wake the Chat at the
Reset" in `limits.md`).

```
LIMIT line ─► AP flow wake --at <time> ─► host wake tool ─► AP flow wake --fire ─► flow recover plan
                                                                                        │
                                     lost sessions resume, the conductor goes on ◄──────┘
```
**Note:** the fire checks the account and the quota first. Only then the chat
continues the work.

1. On `LIMIT`, run the command of the line, then arm the wake tool of the host
   for that time. Do both before the turn ends.
2. On `LONG LIMIT` (a reset more than 6 hours away), ask the user first
   ("Long Limits" in `limits.md`). When the choice is to wait, do step 1.
3. At the time, on `WAKE`, or on the wake line `autopilot: wake flow <flow>
   ...`, run `AP flow wake --flow <flow> --fire`. A second fire writes nothing
   and prints the plan again.
4. When it says `still limited`, arm the wake tool for the new time.
5. Else do each item of the plan ("Recover the Flow"). A design or plan
   session that failed on a long limit waits for its resume: run `AP resume
   <session>` for it ("Long Limits" in `limits.md`). Then run `flow next`
   again.

## Expired Login

A Claude or Codex login can stop working during a run. The driver pauses the
session, spends no restart and asks one question for each tool and account.
It also sends a notification, because the chat can have the same problem.

1. Relay the question of `autopilot` as each question ("Relay a Question").
   It has no recommendation and no timer.
2. The user runs the login command of the question and replies `done`. Run
   `AP question answer <qid> --reply "<reply>"`. Never log in for the user.
3. The run continues at its step. The driver also continues by itself when the
   login status gets good, and then it cancels the question ("The Expired
   Login" in `driver.md`).

## After an Account Change

The user can change the account of the chat at any stage, with or without a
limit: another `CLAUDE_CONFIG_DIR` or `CODEX_HOME`, or a new `/login`. The
driver finds the change. `flow next` stops each session on the old account and
resumes it on the new one with the same runner command. Then it prints the
block.

```
account changed ─► AP flow next: stop ─► resume on the new account ─► ACCOUNT CHANGED block
                                                                          │
        head question again (REPLAY) ◄── AP flow recover (items) ◄────────┘
```
**Note:** the driver moves the runner sessions. The chat runs the items of
`flow recover` and shows the open question again.

1. Post the block. Do not wait for the reset of the old account.
2. Run `AP flow recover --flow <flow>` and do each item ("Recover the Flow").
3. Read the line of each session in the block:

| Session line | Do |
|---|---|
| `MOVED` | Nothing. The session continues under a new id, and the conductor follows it. |
| `BLOCKED` | Ticked work has no commit, so the session still runs on the old account. `flow recover` gives the step: ask the user ("Exact Resume Lost" in `recovery.md`). After the commit, the session moves by itself. |
| `HELD` | The same reason, but the session is stopped. Ask the user in the same way. After the commit, `flow recover` gives `AP resume`. |
| `FAILED` | The session did not start again. `flow recover` gives `AP resume` with the reason: fix the reason first. |
| `LONG-LIMIT` | The session failed on a long limit before the change, so it does not move by itself. When `AP quota-probe` does not say `limited`, run `AP resume <session>` in this chat. |
| `ENDED` | Nothing. The session has no work left to move. |

4. The first block of a change gives the open head question again with
   `REPLAY`. Its id, its answer and its deadline stay. Show it again.

Never stop or resume a session by hand while the driver moves it.

## Inline Mode

A host with no background command (the row "Neither" in `hosts.md`) watches
in the foreground. The chat has one role: the watcher. The conductor does the
work, as in each host.

```
AP flow next --flow <flow> --timeout 60 ─► update lines ─► post them ─► again
                    │ QUESTION <qid>
                    ▼
AP question shown <qid> --nudge ─► notify ─► text, last ─► end turn ─► reply ─► AP question answer <qid> --reply
```
**Note:** the chat runs `flow next` in short chunks and posts the lines
between them. A question ends the turn, and the reply starts the next one.

Run `AP flow next --flow <flow> --timeout 60` in short chunks. Post the
update lines between the chunks. The chat shows a question in the same order
as in "Relay a Question": the text is the last part and the turn ends. The
`--timeout 60` calls go on in the next turn, which the reply (or the nudge
wake line) starts. Never block in `question wait`: nobody else relays the
question.

## End the Flow

The publish makes the flow `done`: the pull request of an epic with every
story `done`, or the publish of a SIMPLE run that is `done`. `flow next` then
ends with `FLOW done`.

1. Write the final report ("Reports for the User" in `report.md`, then the
   parts below it).
2. Run `AP mark-reported --flow <flow>`.
3. Stop the flow watcher when one still runs in the background. Do not start a
   new one.

When a flow ends with no publish, or with a failed run, run steps 1 to 3 too.
Run `AP flow done --flow <flow>` only when the user says that the flow is
finished. A new run in a `done` flow opens it again: then watch it again.

## Stop the Flow

On "stop", run `AP flow stop --flow <flow>`. On "stop after the current
task", add `--after-task`. The conductor stops its sessions and ends. See
"Stop a Whole Flow" in `control.md`.

## Reattach

A new chat finds the flows of the repository with `AP flow list --active`
and continues with `AP flow next --flow <flow>`. A flow that exists never
waits for the setup gate, also after a restart of its conductor. The head
question comes back with `REPLAY` and its deadline. The wake line
`autopilot: reattach to flow <flow> (...)` and the hook text name the same
command. The line `(no chat watches it)` comes from the watchdog, for example
after a lost network: run `AP flow recover --flow <flow>` first ("Sleep and
Network Loss" in `recovery.md`). The line `(its conductor stopped)` comes
after 3 restarts of the conductor with no progress ("Recover the Flow").

When a flow that must exist is not in the list, its state can be lost.
Follow "A Lost State Folder" in `recovery.md`: a flow command with its ID
restores it from the state mirror. When the mirror is lost too, use
`AP flow rebuild`.

After a limit, "Continue where you left off" or a wake-up, check the account
first, then the quota ("Check the Account First" in `limits.md`). Only then
wait or continue. `flow next` does the account check. After `ACCOUNT CHANGED`,
do not wait for the old reset.
