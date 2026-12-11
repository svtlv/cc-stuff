# The Orchestrator

The main chat is the orchestrator. It starts the workers, keeps them
alive, relays their critical questions to the user one at a time and
writes the final report. It runs no plan, run or merge itself. Workers do
the work and never talk to the user (`worker.md`).

```
 user ◄──► orchestrator ◄── AP flow next ◄── <state>/flows/<flow>/
              │  starts, watches, restarts         ▲
              ▼                                    │ question add · design step · backlog add
        worker subagents ── AP plan | run | publish | design ... ─┘
```
**Note:** the orchestrator only watches the flow and relays questions. The
driver keeps the flow state, the question queue and the story states on
disk. A lost worker or a lost chat can continue from there.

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
   The driver records the result once. `plan`, `run` and `design start`
   refuse a `pending` flow. A refused `complex` leaves the flow `pending`:
   follow "An Epic Item" in `preflight.md`, then run `flow kind` again.

A plan file as the input skips triage: run `AP flow start --kind simple
--task "<plan title>" --plan <plan file> -- <runner flags>` and start a
SIMPLE worker with the plan.

At the start of each flow, also with a plan file, run `AP policy` from
the repository root. It sets the `Implement` field of every worker brief:
`decide = 0` when the `timeout` of `decide` is 0, else `ask`. A worker
reads `AP policy` again before it implements, and that value wins.

## Keep the Base Checkout Clean

The base checkout is the folder where the flow started. No backlog item
and no README line of the flow stays there ("The Base Checkout" in
`backlog.md`). Add an item with `AP backlog add ... --flow <flow>` only.
Run it in the epic or run worktree when the flow has one. Before that, the
item waits in the flow folder as `pending`. Never write an item file by
hand in the base checkout. Name each item that is still pending in the
report.

The first `design start` moves the files that the flow changed there to
the epic branch, and the base checkout gets them back as committed. Tell
the user the `kept` and `stayed` files of its output. Do not copy, commit
or delete them by hand.

## Start a Worker

Start each worker as a subagent with the host tool (Claude Code: the
Agent tool, in the background; Codex: a subagent). Give it a brief with:

| Field | Value |
|---|---|
| Role | `simple`, `design`, `final` or `story <id>` |
| Label | a unique worker label: `simple-1`, `design-1`, `story-3` |
| Flow | the flow ID and the `env` line |
| Folder | the repository root (a story worker moves to its worktree) |
| Input | the task, the plan path, or the epic file and the story ID |
| Implement | `ask` or `decide = 0`, from `AP policy` ("No Implement Question" in `worker.md`) |
| Rules | read `references/worker.md` and follow the part for its role |
| Safety | a test or smoke test uses its own `mktemp -d` folder in a new variable, inside one shell call; never delete or write the live state folder, a flow file, the state mirror or another story's worktree; never `rm` the worktree, the state root or the mirror |
| Resume | for a restart: the brief of `AP flow recover`, in place of this table ("Restart a Worker") |

The worker claims its stage first (`AP flow claim --flow <flow> --worker
<label> --stage <stage> [--step <id>]`). The claim records the worker
before any runner starts, so a new chat can see it.

### The Story Worker Agent

A story worker is only a worker with the role `story <id>`. In Claude Code,
start it as the agent `autopilot:story-worker` (the `subagent_type` of the
Agent tool), with the `model` and `effort` of `route-agent` (below). The
agent has all tools and no model of its own. It keeps the prompt cache of
the worker for 1 hour in place of 5 minutes, so a wait costs less.

The `simple`, `design` and `final` workers are general workers. Start a
general worker for a story too when the host does not list this agent
("Subagents" in `hosts.md`). The brief of `AP flow recover` names the agent
in its `agent type` line.

### Route the Worker

Before each worker starts, pick its model and effort with agrouter. The
router decides, so this costs no Claude tokens.

A repository with "No router" has no router to ask: its `.ralphex/config`
does not use agrouter, and the `agrouter` row of `tool_check.tools` in `AP
doctor --json` has `needed: false`. Then skip the brief and `route-agent`:
start the worker with the host default. Only a worker of type `watch` still
uses `route-agent`: its rule starts no agrouter and gives the cheapest
model.

1. Write the brief to `<flow_dir>/briefs/<label>.md` (`flow_dir` is in the
   result of `flow start`).
2. Run:

   ```
   AP route-agent --flow <flow> --role <role> --type watch|plan|run|review \
     --brief-file <flow_dir>/briefs/<label>.md --host claude|codex
   ```

3. Read the one JSON line: `model`, `effort`, `source` and `reason`. Start
   the worker with them. Claude Code: pass `model` and `effort` to the Agent
   tool. Codex: pass them as the options of its subagent. Omit a value that
   is `null`: the host default applies. The command exits 0 on every
   fallback, so the flow never stops here.

Rules for the flags:

- `--role` is a role name that matches `[a-z][a-z0-9-]*`, for example
  `planner`, `runner` or `watcher`. It is never a story id such as
  `story 3`, and the command refuses a space or a capital.
- `--role` is not the `Role` field of the brief. Do not pass `simple`,
  `design` or `story-3`. Use the table below.
- `--type` is one of `watch`, `plan`, `run` or `review`: the main work of
  the worker.

| Worker | `--role` | `--type` |
|---|---|---|
| SIMPLE worker, design worker | `planner` | `plan` |
| Story worker | `runner` | `run` |
| A worker that only reviews | `reviewer` | `review` |
| A worker that only waits | `watcher` | `watch` |

- There is no cache. Each `AP route-agent` call asks agrouter again, so call it
  for each worker with the brief of that worker. A failed call gives the host
  default and exit code 0. The driver routes its own decision model starts
  itself ("Routing of a Decision Model" in `driver.md`).
- A worker of type `watch` only blocks in `AP next --worker`. It gets the
  cheapest model with no agrouter call (`source: rule`). The "short chunks"
  text (`--timeout 60`) in "Inline Mode" does not apply to it (`worker.md`).
  A plan or a run needs no such worker: its worker hands off the wait.

The report lists the model and effort of each subagent (`report.md`).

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
| `Story 3: UserService: planning → running` | Post it as one line. A new `ready` story can start: see "Parallel Stories". |
| `⏱ <qid> no reply ...` | Post it. The queue took the recommendation. |
| `⏩ ... (decide = 0)` | Post it as one line. The run starts without the implement question. |
| `waiting for you: <qid> (worker <label>)` in the flow line, or ` · waiting for you: <qid>` in an update tag | A worker or a session waits for the answer of the user. Say so when the user asks what the flow does. |
| `ACCOUNT CHANGED: <old> → <new> ...` | Post the block. Do not wait for the reset of the old account. See "After an Account Change". |
| `LOST`, `NO WORKER`, `QUIET WORKER` | Run `AP flow recover --flow <flow>`, which the line names ("Restart a Worker"). |
| `WORKER NEEDED <label> (<stage>): <why>` | A worker handed off a wait, and the wait is over. Run `AP flow recover --flow <flow>` and start the worker of its item ("The Handoff"). |
| `LIMIT (...)`, `LONG LIMIT (...)` | Arm the wake-up before the turn ends ("The Wake Path"). For `LONG LIMIT`, ask the user first. |
| `WAKE: the usage limit reset ...` | Run `AP flow wake --flow <flow> --fire` and do its plan ("The Wake Path"). |
| `⏸ The <tool> login does not work any more ...` | Post it. Relay the untimed question of `autopilot` ("Expired Login"). |
| `FLOW stopping → stopped` | The flow stopped: stop the finished worker subagents, then report. |
| `FLOW done ...` | The work is published. Write the final report. Do not run `flow next` again ("End the Flow"). |
| `NO NEWS` | Post nothing. Run `flow next` again. |

A worker subagent that returns gives a short JSON summary (`worker.md`).
Read it, release nothing (the worker released its claim), and start the
next worker of the flow. A summary with `"state": "handed-off"` is
different: the driver now waits for that part. Start no worker for it
("The Handoff").

A design worker that returns `"state": "rejected"` (the user rejected
the epic draft) or `"stopped"` (no to the design-review question) ends
the flow: run `AP flow stop --flow <flow>`, then report. A worker that
returns `"state": "blocked"` needs a step of the user: start no worker for
its part, and put the step in the report.

## Relay a Question

The queue serves one question at a time. Only the head (the oldest open
question) has a running timer, and it starts at `question shown`. When no
chat watches the flow, the conductor starts it, so the flow goes on. Every
queue question is timed, so follow "Showing a Question" in `hosts.md`: plain
text, a push notification, the text as the last part, and the turn ends.

1. Read the details first. When the question has a `details:` file, read it
   and show its content in short form (an explanation, a draft or a diff
   summary) before the question. Keep the file path in that short form.
2. Run `AP question shown <qid> --nudge`, with `--notify` when the host has
   no push tool. The timer starts now, and the driver prints the final
   `text`: the question, the numbered options, the recommendation with its
   reason, the clock time of the default, how to answer, and the worker that
   waits ("Asking" in `response-times.md`).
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

## Restart a Worker

A worker is lost when its subagent ends without a summary, or `flow
next` reports `LOST`, `NO WORKER` or `QUIET WORKER`. A subagent that ends with a
network or API error (for example `Can't reach the API server`) is lost too.

```
lost worker, session or command ─► AP flow recover --flow <flow> ─► one item for each lost part
                                                                      │
     ┌──────────────────────┬──────────────────────┬──────────────────┤
     ▼                      ▼                      ▼                  ▼
 start worker <label>   worker <label> lives   run here           BLOCKED
 with this brief        send it this brief     the chat runs it   ask the user
```
**Note:** the driver finds the action and writes the brief from the flow
state. The orchestrator only starts or informs the worker.

1. A quiet worker can still work: a long edit renews no lease. Look at its
   subagent first. When the subagent still works, change nothing. Never let
   two workers do one stage.
2. Run `AP flow recover --flow <flow>`. It only reads the state, so it is
   always safe. On `nothing to recover`, run `flow next` again: it reports a
   lost worker after 3 minutes without its lease.
3. Do each item as it says. Give the brief to the worker word for word.
   Write no brief by hand and add no step: the brief has the stage, the
   story, the session, the open questions and what is done.

| The item says | Do |
|---|---|
| `start worker <label> with this brief` | Save the brief as `<flow_dir>/briefs/<label>.md`, pick the model ("Route the Worker") and start the worker with it, as the agent of its `agent type` line when it has one ("The Story Worker Agent"). Its claim marks the old one `lost` and counts one restart. |
| `worker <label> lives: send it this brief` | Send the brief to that subagent (Claude Code: `SendMessage`, also to one that ended). When the host cannot, start a subagent with the same brief, the same label and the agent of its `agent type` line. |
| `worker <label> was silent since the account change` | Do the same: the subagent can be alive, or gone with the old account. |
| `run here` | Run the command in this chat. |
| `BLOCKED` | Start no worker. The reason is `exact resume lost: <reason>`, a journal that cannot be read, a stopped session or a long limit. Do the step below it. It needs the user ("Exact Resume Lost" in `recovery.md`). |
| `<N> restarts: start no new worker` | After 3 restarts of one stage and story, ask a `recovery` question: retry, skip the story (`design step <id> --state failed`), or stop the flow. |
| `worker <label> has no work left` | Run the `flow release` command of the line. |

**After a network or API error.** Continue the worker: do not start its part
from the beginning, and do not report it as failed. The error can come after the
last step was done. So check its state first:

1. Run `AP flow recover --flow <flow>` when the network is on. It reads the
   branch, the pull request and the CI wait, and the brief says what is done.
2. Look at the branch (`git status`, `git log`) and at the open pull request
   when the brief does not name them.
3. Continue the worker ("Continue a lost worker" in "The Wake Path"). Its brief
   starts at the first step that is not done.

When the user says how to publish a single plan ("push only", "keep it
local", "open it as a draft"), record it at once with `AP flow publish-choice
--flow <flow>` ("Publish" in `worker.md`). `publish` reads this record, so a
restarted worker keeps the choice.

## The Handoff

A wait needs no model. So a worker ends after it starts a plan, a run or a CI
wait ("Hand Off a Wait" in `worker.md`). The driver waits for it, and it holds
the lease of the worker: no `QUIET WORKER` shows.

```
worker: AP flow handoff, ends ─► AP flow next waits (no model call)
                                      │ the wait is over
       AP flow recover ◄── WORKER NEEDED <label> (<stage>): <why>
              │
              └─► start a new worker, same label, with the brief (`handoff` and `next` lines)
```
**Note:** between the two workers no model runs. The driver keeps the record
on the claim, so a kill or a new chat loses no wait.

On `WORKER NEEDED`, run `AP flow recover --flow <flow>` and start the worker
of its item ("Restart a Worker"). This is not a restart: it counts none. Pick
the model with `route-agent` as for each worker. A stopped session and a long
limit give `BLOCKED`: start no worker until the user wants the work to go on. When the item says that the
part has no work left, run its `flow release` command.

## The Wake Path

**Never leave a limited flow without an armed wake-up** ("Wake the Chat at the
Reset" in `limits.md`).

```
LIMIT line ─► AP flow wake --at <time> ─► host wake tool ─► AP flow wake --fire ─► flow recover plan
                                                                                        │
                                             workers continue, lost sessions resume ◄───┘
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
5. Else do each item of the plan. Continue each lost worker (below). Run each
   `resume` item. Then run `flow next` again.

| Host | Continue a lost worker |
|---|---|
| Claude Code | Send the brief to its subagent with `SendMessage`, also when the item names a new label `in place of` it: it keeps its context. When the subagent is gone, start a new worker with the brief. |
| Codex, and a host that cannot send a message to a subagent | Start a new worker with the brief. |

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
        head question again (REPLAY) ◄── AP flow recover (workers) ◄──────┘
```
**Note:** the driver moves the runner sessions. The chat continues the
workers and shows the open question again.

1. Post the block. Do not wait for the reset of the old account.
2. Run `AP flow recover --flow <flow>` and do each item ("Restart a Worker").
   A worker can be gone with the old account.
3. Read the line of each session in the block:

| Session line | Do |
|---|---|
| `MOVED` | Nothing. The session continues under a new id, and its worker gets that id from `AP next`. |
| `BLOCKED` | Ticked work has no commit, so the session still runs on the old account. `flow recover` gives the step: ask the user ("Exact Resume Lost" in `recovery.md`). After the commit, the session moves by itself. |
| `HELD` | The same reason, but the session is stopped. Ask the user in the same way. After the commit, `flow recover` gives `AP resume`. |
| `FAILED` | The session did not start again. `flow recover` gives `AP resume` with the reason: fix the reason first. |
| `LONG-LIMIT` | The session failed on a long limit before the change, so it does not move by itself. When `AP quota-probe` does not say `limited`, its worker runs `AP resume <session>`. |
| `ENDED` | Nothing. The session has no work left to move. |

4. The first block of a change gives the open head question again with
   `REPLAY`. Its id, its answer and its deadline stay. Show it again.

Never stop or resume a session by hand while the driver moves it.

## Parallel Stories

Each story starts only after all its dependencies are merged. The driver
allows at most 3 active stories (planning, running or merging).

1. After the design-review approval, the design worker runs `design
   start`. `flow status` then lists the `ready` stories.
2. Start one story worker for each ready story, up to 3 at a time.
3. When a story becomes `done`, read `ready` again and start the next
   ones.
4. When every story is `done`, start one worker for the final pull
   request (`design publish`). It also moves the epic to
   `docs/designs/completed/`. Then report and stop the flow watcher ("End the
   Flow").

`design merge` removes the story worktree and branches. It keeps a worktree
that can hold work and logs a `recovery` decision with the reason.

A SIMPLE flow with a run worktree keeps it for review. When the user says
that the pull request is merged, run `AP flow cleanup --flow <flow>` from the
base checkout. Do not run it before: an open request changes nothing.

A merge conflict blocks the story (`blocked`, `conflicts`) and every story
that needs it. Its worker merges `epic/<slug>` into the story branch,
resolves the conflict, publishes again and runs `design merge` again from
the epic worktree. When the worker cannot resolve it, it asks a `recovery`
question.

## The Design-Review Question

The design worker writes the epic after the user accepts its draft. Then
it asks the design-review question:

```
AP question add --flow <flow> --from design-1 --approve-design docs/designs/<file>.md \
  --question "Start the stories of this epic?" --recommend 1 \
  --reason "<why>" --decision design --details-file <flow_dir>/epic-explain.md
```

The explanation comes before the question. The design worker runs
`explain-summarize` on the accepted epic ("Reports for the User" in
`report.md`; the fallback is the compact built-in report) and writes the
result to `<flow_dir>/epic-explain.md`. That file is the `--details-file`
of the question: the design-review details file. The driver warns when the
file is missing, not found or empty. The orchestrator reads the file and
shows it in short form, with the file path, before the question.

A yes records the Git blob hash of the file as the accepted revision.
`design start` takes only that revision. A file changed after the yes
needs a new design-review question. The first `design start` moves the
file away from the base checkout. A second one then uses the saved copy
of the accepted revision.

To revise the epic after the first `design start`, edit the file in the
epic worktree. Give that path to `--approve-design`, then to
`design start`. The base checkout stays clean. From the edit until
`design start`, `design merge` refuses, so it does not overwrite the
revision. Merge the waiting stories after `design start`.

## Inline Mode

Without subagents, the same chat takes both roles, one story at a time,
with the same commands. Never block in `question wait`: nobody else
relays the question. Use this loop:

```
worker step ─► needs the user? ─ no ─► next worker step
                    │ yes
                    ▼
        AP question add ... ─► AP flow next --flow <flow> --timeout 60
                                   │ QUESTION <qid>
                                   ▼
        AP question shown <qid> --nudge ─► notify ─► text, last ─► end turn ─► reply ─► AP question answer <qid> --reply
                                   │
                                   ▼
                   continue the worker step (next <session> --worker <label>)
```
**Note:** the chat sends its own question to the queue, takes it back
with `flow next`, shows it, ends the turn, answers it and then continues
the worker step. A session question reaches the runner prompt at
`question answer`.

The chat shows a question in the same order as in "Relay a Question": the
text is the last part and the turn ends. The `--timeout 60` calls of
`flow next` go on in the next turn, which the reply (or the nudge wake
line) starts.

Run `flow next` in short chunks (`--timeout 60`) while a session works.
Post the update lines between the chunks. In long work with no session (an
epic draft, a merge conflict), run `AP flow next --flow <flow> --timeout 0`
at least each 5 minutes: after 10 minutes with no watch, the watchdog sends
the idle wake line.
This is for the inline chat only. A worker of type `watch` never uses short
chunks ("Route the Worker"). The inline chat runs no `flow handoff`: it is
also the chat that watches.

## End the Flow

The publish makes the flow `done`: `design publish` of an epic with every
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
task", add `--after-task`. Then stop the finished worker subagents with
the host tool. See "Stop a Whole Flow" in `control.md`.

## Reattach

A new chat finds the flows of the repository with `AP flow list --active`
and continues with `AP flow next --flow <flow>`. A flow that exists never
waits for the setup gate, also with a restart of a worker. The head
question comes back with `REPLAY` and its deadline. The wake line
`autopilot: reattach to flow <flow> (...)` and the hook text name the same
command. The line `(no chat watches it)` comes from the watchdog, for example
after a lost network: run `AP flow recover --flow <flow>` first ("Sleep and
Network Loss" in `recovery.md`).

When a flow that must exist is not in the list, its state can be lost.
Follow "A Lost State Folder" in `recovery.md`: a flow command with its ID
restores it from the state mirror. When the mirror is lost too, use
`AP flow rebuild`.

After a limit, "Continue where you left off" or a wake-up, check the account
first, then the quota ("Check the Account First" in `limits.md`). Only then
wait or continue. `flow next` does the account check. After `ACCOUNT CHANGED`,
do not wait for the old reset.

The workers of an old chat can be gone with it. When this chat has no
worker of the flow, run `AP flow recover --flow <flow>` too ("Restart a
Worker").
