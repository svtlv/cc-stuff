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

1. Run `AP flow start --task "<task in one line>"` from the repository
   root. Without `--kind` the flow starts in triage: kind `pending`, stage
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
   refuse a `pending` flow.

A plan file as the input skips triage: run `AP flow start --kind simple
--task "<plan title>"` and start a SIMPLE worker with the plan.

## Start a Worker

Start each worker as a subagent with the host tool (Claude Code: the
Agent tool, in the background; Codex: a subagent). Give it a brief with:

| Field | Value |
|---|---|
| Role | `simple`, `design` or `story <id>` |
| Label | a unique worker label: `simple-1`, `design-1`, `story-3` |
| Flow | the flow ID and the `env` line |
| Folder | the repository root (a story worker moves to its worktree) |
| Input | the task, the plan path, or the epic file and the story ID |
| Rules | read `references/worker.md` and follow the part for its role |
| Resume | for a restart: what the last worker finished (`flow status`, the session) |

The worker claims its stage first (`AP flow claim --flow <flow> --worker
<label> --stage <stage> [--step <id>]`). The claim records the worker
before any runner starts, so a new chat can see it.

## Watch the Flow

Run `AP flow next --flow <flow>` in the background (Bash timeout
7200000 ms) and end the turn. Run it again after each return. It holds
the flow watcher lease and returns when the flow needs the chat:

| Line | Action |
|---|---|
| `[Story 3: UserService · run] ...` or `[plan] ...` | Post the update line as it is. Post nothing else for it. |
| `QUESTION <qid> ...` | Relay it (below). |
| `Story 3: UserService: planning → running` | Post it as one line. A new `ready` story can start: see "Parallel Stories". |
| `⏱ <qid> no reply ...` | Post it. The queue took the recommendation. |
| `LOST`, `NO WORKER`, `QUIET WORKER` | Restart the worker ("Restart a Worker"). |
| `FLOW stopping → stopped` | The flow stopped: stop the finished worker subagents, then report. |
| `NO NEWS` | Post nothing. Run `flow next` again. |

A worker subagent that returns gives a short JSON summary (`worker.md`).
Read it, release nothing (the worker released its claim), and start the
next worker of the flow.

A design worker that returns `"state": "rejected"` (the user rejected
the epic draft) or `"stopped"` (no to the design-review question) ends
the flow: run `AP flow stop --flow <flow>`, then report.

## Relay a Question

The queue serves one question at a time. Only the head (the oldest open
question) has a running timer, and it starts at `question shown`.

1. Show the question to the user in plain text: the story it is about,
   the options, the recommendation and the time ("Asking" in
   `response-times.md`). When the question has a `details:` file, read it
   and show its content in short form (an explanation, a draft or a
   diff summary).
2. Run `AP question shown <qid>`. The timer starts now.
3. On the reply, run the `answer:` command from the `flow next` text with
   `--by user`. For a trivial reply ("you choose"), use `--by agent`.
4. "wait" or "more time" gives `AP question extend <qid> --by 30m`;
   "don't decide for me" gives `--never`.

A `REPLAY` question was shown to an earlier chat: show it again and run
`question shown` again; the deadline stays. A `REMINDER` asks for one
reminder line. Do not show a second question before the head is
answered.

## Restart a Worker

A worker is lost when its subagent ends without a summary, or `flow
next` reports `LOST`, `NO WORKER` or `QUIET WORKER`. Then:

1. Read `AP flow status --flow <flow>`: the claims, `restarts` and the
   story states and sessions.
2. Start a new worker with a new label (`story-3-r1`) and a resume brief:
   the stage, the story, the session to watch, and what is done. The new
   claim marks the old one `lost` and counts one restart.
3. A live session continues: the new worker watches it with `next
   <session> --worker <label>`. A stopped or failed run continues with
   `resume <session>` (the story stays on the session).
   When the lost worker left an open journal of its stage (a `.json`
   file in an `ops/` folder, "After a Kill" in `recovery.md`), the new
   worker first runs the stopped command again with the same arguments.

After 3 restarts of one stage and story, start no new worker. Ask a
`recovery` question instead: retry, skip the story (`design step <id>
--state failed`), or stop the flow.

## Parallel Stories

Each story starts only after all its dependencies are merged. The driver
allows at most 3 active stories (planning, running or merging).

1. After the design-review approval, the design worker runs `design
   start`. `flow status` then lists the `ready` stories.
2. Start one story worker for each ready story, up to 3 at a time.
3. When a story becomes `done`, read `ready` again and start the next
   ones.
4. When every story is `done`, start one worker for the final pull
   request (`design publish`), then report.

A merge conflict blocks the story (`blocked`, `conflicts`) and every story
that needs it. Its worker merges `epic/<slug>` into the story branch,
resolves the conflict, publishes again and runs `design merge` again. When
the worker cannot resolve it, it asks a `recovery` question.

## The Design-Review Question

The design worker writes the epic after the user accepts its draft. Then
it asks the design-review question:

```
AP question add --flow <flow> --from design-1 --approve-design docs/designs/<file>.md \
  --question "Start the stories of this epic?" --recommend 1 \
  --reason "<why>" --decision design --details-file <summary.md>
```

A yes records the Git blob hash of the file as the accepted revision.
`design start` takes only that revision. A file changed after the yes
needs a new design-review question.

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
        show it ─► AP question shown <qid> ─► reply ─► AP question answer <qid> ... --by user
                                   │
                                   ▼
                   continue the worker step (next <session> --worker <label>)
```
**Note:** the chat sends its own question to the queue, takes it back
with `flow next`, shows it, answers it and then continues the worker
step. A session question reaches the runner prompt at `question answer`.

Run `flow next` in short chunks (`--timeout 60`) while a session works.
Post the update lines between the chunks.

## Stop the Flow

On "stop", run `AP flow stop --flow <flow>`. On "stop after the current
task", add `--after-task`. Then stop the finished worker subagents with
the host tool. See "Stop a Whole Flow" in `control.md`.

## Reattach

A new chat finds the flows of the repository with `AP flow list --active`
and continues with `AP flow next --flow <flow>`. The head question comes
back with `REPLAY` and its deadline. The wake line `autopilot: reattach to
flow <flow> (...)` and the hook text name the same command.
