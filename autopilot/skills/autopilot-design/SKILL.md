---
name: autopilot-design
description: This skill should be used when the user runs "/autopilot-design" or "$autopilot-design", or asks to "design this", "write an epic", "plan an epic", "write a design document for autopilot", "split this into stories", "design it before planning" or "convert this svtlv design into an epic". It writes an epic (a design document in docs/designs/<YYYYMMDD>-<slug>.md) from a task the way the plan runner's plan mode writes a plan - it reads the context files and the code, asks clarifying questions one at a time (the critical ones reach the user through the flow's question queue with a recommended answer and a response time, the trivial ones are answered at once and logged), shows a design draft and revises it until it is accepted, then writes the file, checks it with the driver's design check and prepares the design review. The epic stays high level - the overall design and one story per future plan, with its scope, dependencies and "Done when".
argument-hint: "[task description | --convert <design file>]"
allowed-tools: Bash, Read, Write, Edit, Glob, Grep, Skill
metadata:
  version: "2.1.0"
---

# Autopilot Design

Write an epic: a design document that gives the overall design and a
high-level plan of stories. Each story later becomes one ralphex plan, one
run and one pull request. Work like the plan mode of the runner:
clarifying questions first, then a draft, revised until it is accepted.
Write the epic file only after the draft is accepted.

```
 task ─► context + code ─► clarifying questions ─► draft ─► accept?
                            critical: queue          ▲         ├─ revise / edited ─┐
                            trivial: answer + log    └─────────┼───────────────────┘
                                                               ├─ reject ─► end the flow, report
                                                               └─ accept ─► docs/designs/<file>.md
                                                                              ─► design check ─► explain ─► design review
```
**Note:** the user sees only the critical questions and the drafts. The
epic file appears in `docs/designs/` only after the user (or the response
time) accepts a draft. The explanation of the epic comes before the
design-review question. That question then decides whether the stories
start.

## Modes

| Mode | Who starts it | Critical questions |
|---|---|---|
| Worker | the `autopilot` orchestrator, in a subagent, with a brief ("Design Worker" in `../autopilot/references/worker.md`) | `AP question add`, then `AP question wait` in a loop; never ask the user |
| Inline | the orchestrator chat itself, when the host has no subagents | `AP question add`, then the same chat relays it ("Inline Mode" in `../autopilot/references/orchestrator.md`); never block in `question wait` |
| Standalone | the user runs this skill directly | as inline, in a flow that Step 1 starts |
| Decision model | the conductor (`AP flow conduct`, `driver_steps = on`), one headless model for an event of the design stage (`design-prompt`, `design-format`), of the story stages (`plan-prompt`, `review-choice`, `run-failed`, `plan-change`) or of the end of a story (`ci-failed`, `merge-conflict`) | `AP question add` with the line of its job, then `result.json`; never wait |

The decision-model mode follows `references/decision-model.md`, not the steps below.

Every mode uses the flow's queue, so each critical question has a
recommendation, a response time and a log entry.

A design worker starts no plan and no run, so it hands off no session. It
waits for its questions with `AP question wait <qid> --worker <label>`,
because it needs its context for the answer. It hands off only the
design-review question (Step 6; "Hand Off a Wait" in
`../autopilot/references/worker.md`).

This skill has no dialog tool. Inline and
standalone modes show every question in plain text, as "Showing a
Question" in `../autopilot/references/hosts.md` says: the text is the last
part of the last message, with a push notification. Nothing follows a
question.

| Question | Kind |
|---|---|
| A critical clarifying question (`question`), the epic draft (`design`), the design review (`design`) | Timed: through the queue, then plain text with the notification |
| An optional setup item or update (standalone, Step 0) | Timed: plain text, then the notification |
| A required setup item (Step 0), the task description (standalone, Step 1), a question with no safe default (`--kind question`, no recommendation) | Untimed: plain text, no timer |

## Paths

Resolve paths from the directory holding this `SKILL.md`:

| Item | Path |
|---|---|
| Epic template and svtlv conversion | `references/design-format.md` |
| Driver | `../autopilot/scripts/autopilot.py` |
| Driver reference | `../autopilot/references/driver.md` |
| Worker brief | `../autopilot/references/worker.md` |
| Relay, inline mode, design review | `../autopilot/references/orchestrator.md` |
| Response times | `../autopilot/references/response-times.md` |
| Docs folders and terms | `../autopilot/references/docs-layout.md` |
| Backlog items | `../autopilot/references/backlog.md` |
| Setup gate | `../autopilot/references/preflight.md` |
| Host capabilities | `../autopilot/references/hosts.md` |
| Reports for the user, final report | `../autopilot/references/report.md` |

Below, `AP` means `python3 <absolute driver path>` (`py -3` on Windows
if `python3` is missing), with the `env` line of the flow
(`AUTOPILOT_STATE_DIR=<absolute state root>`) in front. If the
`autopilot` directory is missing, stop and say that this skill needs the
whole `autopilot` plugin installed.
When the driver fails with a Python error (for example a `SyntaxError`
or a missing standard-library name), tell the user to update Python to the
latest stable version.

## Step 0 — Setup Gate

Standalone new work only: follow `preflight.md` first. A worker, the inline
chat and an existing flow skip it.

## Step 1 — Flow and Claim

1. Standalone: run `AP flow start --kind complex --task "<task in one
   line>"` from the repository root. Keep `flow`, `flow_dir` and `env`.
   If it refuses with `epic_runner`, follow "An Epic Item" in `preflight.md`,
   then run it again: the refusal makes no flow.
   A worker takes them from its brief. Standalone with no task text: ask
   the user to describe what to build, in one open question in plain text
   (untimed), before the flow starts.
2. Claim the stage: `AP flow claim --flow <flow> --worker <label> --stage
   design`. Use the label of the brief, else `design-1`.
3. The flow folder (`<state root>/flows/<flow>/`) holds the drafts and
   the explanation file. Never put them in the repository.

`--convert <file>`: the input is an existing design, for example an svtlv
design without `**Depends on:**` lines. Run `AP design check <file>` for
its problems and follow "Convert an svtlv Design" in `design-format.md`.
The converted text is the first draft (Step 4). The original file stays
untouched until a draft is accepted.

## Step 2 — Read the Context

Read before the first question, so each recommendation rests on facts:

1. `AP layout`: the `context_files` (`CLAUDE.md`, `AGENTS.md`,
   `docs/architecture/*.md`) and the folders. Read every context file.
2. The epics in `docs/designs/` and `docs/designs/completed/`: their style,
   and work that overlaps.
3. The open items in `docs/backlog/` that the task touches.
4. The code the task touches: entry points, data model, public APIs,
   configuration, tests. Read enough to write "Today" from facts.

A real problem outside the task is a backlog item, not part of the epic:
`AP backlog add ... --flow <flow> --worker <label>` (`backlog.md`).

## Step 3 — Clarifying Questions

Ask one question at a time. Give 2–4 numbered options, one
recommendation and its reason. Ask only what changes the design. Put the
details that a story plan can settle in the Open questions table, with
the story that settles them.

| Critical: ask through the queue | Trivial: answer at once |
|---|---|
| The architecture, a component boundary, which service owns what | A name of a component, a file or a story |
| The data model, a public API or a storage format | A location that the codebase already shows |
| A new dependency, library or service | A choice that the code, the task or an earlier answer settles |
| Security, credentials, data loss, shared or remote state | The order of stories that do not depend on each other |
| The scope: what is in, what is out, what the user sees | The wording of a "Done when" that the scope settles |
| The split into stories and their order | |

When in doubt, the question is critical.

A critical question:

```
AP question add --flow <flow> --from <label> --question "<question>" \
  --option "<option 1>" --option "<option 2>" --recommend <N> \
  --reason "<why>" --decision question
```

- Worker: run `AP question wait <qid> --worker <label>` in a loop until
  it returns `answered` or `cancelled`. Use `answer.summary` (or
  `answer.text` for free text).
- Inline and standalone: relay it ("Relay a Question" in
  `orchestrator.md`): `AP flow next --flow <flow> --timeout 60` returns
  `QUESTION <qid>`. Run `AP question shown <qid> --nudge`, send the push
  notification and write the `text` as the last part of the last message
  ("Showing a Question" in `hosts.md`). Nothing follows it, and the turn
  ends. On the reply, run `AP question answer <qid> --reply "<reply>"`.
  Without a reply, `flow next` runs in the background; at the deadline it
  returns the recommendation (`by auto`).
- A question without a safe default (a name only the user knows) uses
  `--kind question` and no recommendation: it waits without a timer.

A trivial question: decide it and log it:

```
AP log --flow <flow> --kind decision --by agent --text "<question> → <answer>" \
  --reason "trivial: <why>"
```

Inline and standalone also post one line: `⏩ <question, short> →
<answer> (<why>)`. A worker posts nothing.

A `cancelled` answer means the flow stops: release the claim and end
(worker: return the summary with `"state": "stopped"`).

## Step 4 — The Draft

1. Write the whole epic in the template of `design-format.md` to
   `<flow_dir>/epic-draft-<round>.md` (round 1, 2, ...). Keep it high
   level (see Rules). Record every answer in the Decision log, with who
   decided (user, agent or auto).
2. Run `AP design check <draft> --flow <flow> --worker <label>`. Fix every
   problem before the user sees the draft.
3. Ask:

   ```
   AP question add --flow <flow> --from <label> --kind draft \
     --question "Accept the epic draft?" --recommend 1 --reason "<why>" \
     --decision design --details-file <flow_dir>/epic-draft-<round>.md
   ```

   Recommend `accept` when the draft settles every critical question and
   passes the check. When a gap stays that only the user can close,
   recommend `revise` with the gap (`--recommend 2 --recommend-text
   "<gap>"`). Relay or wait as in Step 3.

   A large draft round (more than 300 lines) gets an explanation first.
   Run `explain-summarize` on the draft ("Reports for the User" in
   `report.md`, with the same fallback as Step 5). Write the result to
   `<flow_dir>/epic-draft-<round>-explain.md`, name the draft path in it,
   and pass it as `--details-file` in place of the draft file.
4. Act on the answer:

| Answer | Action |
|---|---|
| `accept` | Step 5 with this draft. |
| `revise: <feedback>` | Change the draft per the feedback in the next round file. A feedback that opens a new critical choice asks it first (Step 3). Run the check, then ask again. |
| `edited` | The user changed the draft file. Read it, keep every edit, fix only the check problems, and say which in the reason. Ask again. |
| `reject` | Log it. Worker: release the claim and return `"state": "rejected"`; the orchestrator stops the flow and reports. Inline and standalone: `AP flow stop --flow <flow> --reason "epic rejected"`, then the report. |

Ask again after every change. Repeat as often as the user wants.

## Step 5 — Write and Check the Epic

1. Write the accepted draft, unchanged, to
   `docs/designs/<YYYYMMDD>-<slug>.md`: today's date and a short
   kebab-case slug of the title. The slug names the integration branch
   `epic/<slug>`, so use a slug that no earlier epic has: `design start`
   refuses an existing `epic/<slug>` branch of another flow. Make `docs/designs/` when it is missing. Never put the
   epic in the plans folder (`docs-layout.md`).
2. Run `AP design check <file> --flow <flow> --worker <label>` until the
   verdict is `ready`. A fix that changes the design (scope, stories,
   dependencies) needs a new draft round (Step 4).
3. Do not commit the file: `design start` commits it on `epic/<slug>`,
   with the other files that the flow changed.
4. Explain the epic. The explanation comes before the design-review
   question. Run `explain-summarize` on the accepted epic file ("Reports
   for the User" in `report.md`). Write the result to
   `<flow_dir>/epic-explain.md`: the design-review details file. When
   `explain-summarize` is not available, write the compact built-in
   report to that file, in the layout of "Finding explain-summarize" in
   `hosts.md`. Start it with the goal in two sentences. Its Explanation has
   the story table (story, title, depends on, done when), the waves of
   `design check` (which stories run in parallel), the graph with its
   **Note:**, the open questions per story and the decisions made without
   the user. Never leave the file empty: the driver warns when it is
   missing, not found or empty.

## Step 6 — Design Review and Hand-Over

1. Claim the stage `design-review` (`AP flow claim ... --stage
   design-review`).
2. Ask the design-review question ("The Design-Review Question" in
   `orchestrator.md`). Pass the explanation of Step 5 as its details
   file:

   ```
   AP question add --flow <flow> --from <label> --approve-design docs/designs/<file>.md \
     --question "Start the stories of this epic?" --recommend 1 \
     --reason "<why>" --decision design --details-file <flow_dir>/epic-explain.md
   ```

   A worker then hands off that question and ends with `"state":
   "handed-off"`: `AP flow handoff --flow <flow> --worker <label>
   --question <qid> --next "on a yes, run design start"`. The next worker
   does step 3 or 4.
3. On `yes`, run `AP design start <file> --flow <flow> --worker <label>`.
   It records the integration branch, its worktree and the `ready`
   stories. It moves the changes of the flow to that branch: report the
   `kept` and `stayed` files of its output.
4. On `no`, the epic stays in `docs/designs/` and no story starts.

Then hand over:

- Worker: run `AP flow release --flow <flow> --worker <label>` and
  return the JSON summary of `worker.md` with `"design"` (the epic path)
  and `"ready"` (the story IDs), or `"state": "stopped"` after a `no`.
- Inline: continue the orchestrator flow ("COMPLEX Path" in
  `../autopilot/SKILL.md`).
- Standalone: after a `yes`, continue the flow with the `autopilot` skill
  (it finds the flow with `AP flow list --active`). After a `no`, report
  with `AP report --flow <flow>` ("Reports for the User" in `report.md`),
  then run `AP mark-reported --flow <flow>`.
  Name the epic and how to start its stories later.

## Rules

- Never write the epic file before a draft is accepted.
- Stay high level: architecture, components, decisions and stories. No
  tasks, no file-by-file changes, no code: the story plans add them.
- One story is one plan of about ten tasks or fewer and one pull request.
  It ships alone and keeps the system working.
- A story depends only on what it needs (the code, data or API of an
  earlier story). Stories without a dependency run in parallel, at most
  3 at a time.
- Each "Done when" is a result that someone can check.
- A worker never talks to the user. The orchestrator owns the chat.

## Output Language

Write all text for the user in ASD-STE100 Simplified Technical English:
questions, drafts, the epic and the explanation file. Do not apply it to code,
identifiers, file paths, commands, quotes, error messages or the driver's
update lines.

- Use one word for one meaning. Use the terms epic, story and task
  (`docs-layout.md`).
- Write sentences of 20 words or fewer for instructions and 25 words or
  fewer for descriptions.
- Use the active voice, simple tenses and the imperative for
  instructions. Keep paragraphs to six sentences or fewer.
- When the user writes in a different language, use that language with
  the same short, simple rules.
