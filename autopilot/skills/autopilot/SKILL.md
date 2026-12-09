---
name: autopilot
description: This skill should be used when the user runs "/autopilot" or "$autopilot", or asks to "autopilot this", "plan and implement this autonomously", "do the full autopilot run", "take this from idea to code", "plan it, explain it, then build it", "run the whole plan-and-execute flow" or "build this while I'm away", or when a message starts with "autopilot: wake flow". The chat becomes the orchestrator of worker subagents on the autonomous plan runner and model router: a triage question (one story or an epic), then either one worker that plans, explains, asks to implement, runs and publishes, or an epic whose stories run in parallel worktrees, each planned, run, published and merged into the integration branch epic/<slug>, with one final pull request. It relays the critical questions of every worker one at a time, restarts lost workers, takes the recommended answers when the user is away, and always ends with a short report: first every decision made without the user, then the goal and what was done.
argument-hint: "[task description | path to an existing plan file] [-- extra runner flags]"
allowed-tools: Bash, Read, Write, Edit, Glob, Grep, AskUserQuestion, Skill, Agent, CronCreate, CronDelete
metadata:
  version: "2.1.0"
---

# Autopilot

Take a task from description to implemented code with the autonomous plan
runner (ralphex) and model router (agrouter). This chat is the
orchestrator: it starts worker subagents, relays their critical questions
to the user one at a time, and writes the final report. Workers do the
work and never talk to the user.

```
 task ─► triage: one story or an epic?
           ├─ SIMPLE ─► one worker: plan ─► explain ─► decide ─► run ─► publish ─┐
           └─ COMPLEX ─► design worker: epic ─► design review ─► design start    │
                           └─► story workers (parallel): plan ─► run ─► publish ─► merge
                                 └─► final worker: one pull request into the base ─┤
                                                                         report ◄─┘
```
**Note:** the terms are epic (a design document), story (one step of the
epic, one plan) and task (one section of a plan). A SIMPLE flow is one
story without an epic. A plan file as the input goes straight to a
SIMPLE worker.

## References

Resolve paths from the directory holding this `SKILL.md`. Read each file
in full when its step begins:

| Step | Instructions |
|---|---|
| The orchestrator: flow start, workers, questions, parallel stories, inline mode | `references/orchestrator.md` |
| The brief of every worker | `references/worker.md` |
| Planning and running (worker mode) | `../autopilot-plan/SKILL.md`, `../autopilot-run/SKILL.md` |
| Writing the epic (design worker) | `../autopilot-design/SKILL.md` and its epic template |
| Setup | `../autopilot-setup/SKILL.md` |
| Driver and monitoring | `references/driver.md`, `references/monitoring.md` |
| Host capabilities | `references/hosts.md` |
| Docs folders and terms | `references/docs-layout.md` |
| Backlog items | `references/backlog.md` |
| Reviews by the other model | `references/reviews.md` |
| Plan check and redesign | `references/plan-check.md` |
| Changing a finished plan | `references/plan-revision.md` |
| Setup gate | `references/preflight.md` |
| Self-recovery | `references/recovery.md` |
| Stop, resume, wake and reattach | `references/control.md` |
| Reports for the user, final report | `references/report.md` |
| Rate limits | `references/limits.md` |
| Response times | `references/response-times.md` |

## Working Unattended

The flow keeps going when the user steps away:

- trivial questions get the recommended answer at once, with one `⏩`
  line; only critical questions reach the user ("Critical or Trivial" in
  `references/response-times.md`);
- every critical question goes through the flow's question queue with a
  recommendation. The queue shows one question at a time. Its timer starts
  when the question is shown: 15 min for triage, 60 min for the epic and
  for the decision to implement;
- the driver keeps the flow state on disk, so a lost worker restarts and
  a new chat continues with `AP flow next` (`references/control.md`);
- failures are recovered per `references/recovery.md`, and rate limits
  are waited out per `references/limits.md`. Never leave a limited flow
  without an armed wake-up;
- every decision lands in the decision log, every story ends in a pull
  request, and the flow always ends with the full report (Step 6).

Only installing software, entering credentials and logging in wait for
the user without a time limit.

## Showing Questions

Show every question as "Showing a Question" in `references/hosts.md`
says: plain text, a push notification, and the text as the last part of
the last message. Nothing follows a question. The turn ends at once.
Never use a blocking dialog for a timed question.

| Question | Kind |
|---|---|
| Triage (`triage`), the epic draft and the design review (`design`), the decision to implement (`decide`), every critical worker question | Timed: plain text, then the notification |
| An optional item, an update or doc drift in the setup gate (`preflight`) | Timed: plain text, then the notification |
| The task description (Step 1), a required setup item (Step 0), the offer to continue an active flow, a plan to pick (`plan_pick`), free text without a default | Untimed: a dialog only when the user wrote in the last 5 minutes, else plain text |

**Note:** a timed question has a response time. The recommended answer is
taken when the time ends, so the user may be away. An untimed question
waits for the user.

## Step 0 — Setup Gate

First run `AP flow list --active`. When a flow of this repository is still
active, offer to continue it with `AP flow next --flow <flow>`. A continued
flow has no gate. For new work, follow `references/preflight.md` before
anything else, even before asking for a task. A required item waits for
setup with no time limit. After "Setup is complete", continue with the
original request and arguments. Workers and inline mode skip the gate.

## Step 1 — Route the Input

| Argument | Path |
|---|---|
| A path to an existing plan file | `AP flow start --kind simple --task "<plan title>" --plan <plan file>`, then a SIMPLE worker with the plan: it checks the file (`references/plan-check.md`) and continues from the explanation (with `decide = 0`: from the run). |
| Text | The task for Step 2. |
| Nothing | Ask the user to describe what to build or change, in one open question. |

Text after `--` goes to the workers: planning flags (such as
`--plan-model=...`) to planning, execution flags (such as `--tasks-only`)
to the run. A `--worktree` flag means "new worktree" for a SIMPLE run.
`flow start` gets all of them, after `--`.

## Step 2 — Triage

Run `AP flow start --task "<task in one line>"`: the flow starts in
triage. Ask the critical question "One story or an epic?" through the
queue with `--decision triage` and a recommendation ("Start the Flow" in
`references/orchestrator.md`) and show it as "Showing Questions" says.
On the answer, run `AP flow kind --flow <flow> --kind simple|complex`. When
`complex` is refused with `epic_runner`, show the item as an untimed
required question ("An Epic Item" in `references/preflight.md`), run setup
and run `flow kind` again. A SIMPLE answer has no such gate. Then watch the flow with `AP flow next
--flow <flow>` in the background for the rest of the flow.

## Step 3 — SIMPLE Path

Start one SIMPLE worker ("SIMPLE Worker" in `references/worker.md`). It
plans with ralphex, explains the plan, asks the implement-or-stop
question (`decide`, 60 min) with the explanation as its details file,
runs the plan and publishes the run. The chosen implement option is the
consent to run and to open the pull request.

A worker ends at each wait, and the driver waits for it. On `WORKER NEEDED`,
run `AP flow recover` and start the next worker ("The Handoff" in
`references/orchestrator.md`).

The exception is `[timeouts] decide = 0`. Then the worker skips the
explanation and the question, and runs the plan right after the plan
review ("No Implement Question" in `references/worker.md`). The setting
is the consent to run and to open the pull request.

## Step 4 — COMPLEX Path

1. Start the design worker ("Design Worker" in `references/worker.md`).
   It asks its clarifying questions, shows the epic draft (`design`, 60
   min), writes `docs/designs/<YYYYMMDD>-<slug>.md` after acceptance and
   asks the design-review question.
2. A yes records the approved revision. The next design worker runs `design
   start`: the integration branch `epic/<slug>` and its worktree.
3. Start one story worker for each ready story, at most 3 at a time
   ("Parallel Stories" in `references/orchestrator.md`). A story starts
   only after all its dependencies are merged. The approved epic is the
   consent: a story plan has no implement-or-stop question.
4. When every story is done, start the final worker: one pull request
   from `epic/<slug>` into the base branch.

## Step 5 — Watch and Relay

On each return of `AP flow next`: post the tagged update lines as they
are, relay the head question as "Showing Questions" says, restart lost
workers with `AP flow recover` and start the next ready stories
(`references/orchestrator.md`). The user can ask about the
flow or have it changed at any time: "stop" gives `AP flow stop`, a
request about one story goes to its session (`references/control.md`).
Answer a status request in the layout of "The Status of All Stories" in
`references/monitoring.md`.

On `LIMIT`, `LONG LIMIT`, `WAKE` or a message that starts with `autopilot:
wake flow`, follow "The Wake Path" in `references/orchestrator.md`. On the
login question of `autopilot`, follow "Expired Login" there.

Without subagents, use inline mode: this chat takes both roles, one story
at a time, and never blocks in `question wait` ("Inline Mode" in
`references/orchestrator.md`).

## Step 6 — Report

Always report, whatever happened: done, failed after recovery, stopped,
or ended at triage or at the epic. Follow "Reports for the User" in
`references/report.md` and the parts below it, with `AP report --flow <flow>`.
The report has two main parts: first every
decision made without the user (`without_user`), then the goal and what
was done. A COMPLEX flow adds the "Epic" line and the "Stories" table.
Every flow adds the "Subagents" and "Backlog items added" sections.

After the report, also of a SIMPLE flow, run `AP mark-reported --flow <flow>`
and delete the chat wake cron job, when one exists. Stop the flow watcher and
do not start a new one ("End the Flow" in `references/orchestrator.md`).

## Rules

- Each sibling skill's rules apply in its worker.
- Only the orchestrator talks to the user. Show one question at a time,
  as the last part of the message ("Showing a Question" in
  `references/hosts.md`). Put nothing after it.
- Ask before starting implementation: the `decide` question of a SIMPLE
  flow, or the design-review question of an epic. Without a reply in
  time, the recommendation is taken. The one exception is `decide = 0`:
  a SIMPLE flow then starts its run with no question. The design-review
  question of an epic stays.
- Keep updates short: the driver's lines as they are, tables for
  summaries.

## Output Language

Write all text for the user in ASD-STE100 Simplified Technical English:
chat messages, questions, summaries, reports and the Note under each
diagram. Do not apply it to code, identifiers, file paths, commands, quotes,
error messages or the driver's update lines (`▶`, `✓`, `⚠`, `⏱` lines,
their `Plan:`/`Done:` lines and their `[Story ...]` tags). Keep them
exactly as they are.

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
