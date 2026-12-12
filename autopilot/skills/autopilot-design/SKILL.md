---
name: autopilot-design
description: This skill should be used when the user runs "/autopilot-design" or "$autopilot-design", or asks to "design this", "write an epic", "plan an epic", "write a design document for autopilot", "split this into stories", "design it before planning" or "convert this svtlv design into an epic". It starts an epic flow from a task. The conductor of the driver runs the design step of the plan runner (ralphex --design), which asks the clarifying questions and shows the draft through the flow's question queue and writes the epic (a design document in docs/designs/<YYYYMMDD>-<slug>.md). The driver's design check reads it, a decision model fixes its format, and the design-review question decides whether the stories start. The chat only watches the flow. The skill also holds the epic format, the story rules and the conversion of an svtlv design into an epic. The epic stays high level - the overall design and one story per future plan, with its scope, dependencies and "Done when".
argument-hint: "[task description | --convert <design file>]"
allowed-tools: Bash, Read, Write, Edit, Glob, Grep, Skill
metadata:
  version: "2.2.0"
---

# Autopilot Design

Start an epic: a design document that gives the overall design and a
high-level plan of stories. Each story later becomes one ralphex plan, one
run and one pull request. The design step of the plan runner writes the
epic. The conductor of the driver runs it with no subagent. The chat starts
the flow and then only watches it.

```
 task ─► AP flow start --kind complex ─► conductor ─► ralphex --design
                                                        ├─ clarifying question ─► decision model ─┬─ trivial: ⏩ line
                                                        │                                        └─ critical: queue
                                                        └─ draft ─► queue: accept, revise, edited, reject
 epic file ─► design check ─► not ready: decision model (design-format) ─► ready
           ─► epic-explain.md ─► design-review question ─► yes: design start ─► stories
                                                         └─ no: the flow stops ─► report
```
**Note:** the user sees only the critical questions, the draft and the
design-review question, in the queue of the flow. The runner writes the
epic file only after the draft is accepted. The chat writes no draft and no
epic.

## Modes

| Mode | Who starts it | What it does |
|---|---|---|
| Standalone | the user runs this skill with a task | `AP flow start --kind complex --task "<task>"`. The conductor runs `ralphex --design`. The chat is the watcher of the flow |
| Convert | the user runs this skill with `--convert <file>` | The chat adds the missing story fields of an svtlv design and checks the file ("Convert an svtlv Design") |
| Decision model | the conductor (`AP flow conduct`), one headless model for an event of the design stage (`design-prompt`, `design-format`), of the story stages (`plan-prompt`, `review-choice`, `run-failed`, `plan-change`) or of the end of a story (`ci-failed`, `merge-conflict`) | `AP question add` with the line of its job, then `result.json`; never wait |

The decision-model mode follows `references/decision-model.md`, not the
steps below. The `autopilot` skill starts an epic flow itself, with the
same conductor: it does not start this skill.

This skill has no dialog tool. The chat shows every question in plain
text, as "Showing a Question" in `../autopilot/references/hosts.md` says:
the text is the last part of the last message, with a push notification.
Nothing follows a question.

| Question | Kind |
|---|---|
| A critical clarifying question of the runner (`question`), the epic draft (`design`), the design review (`design`) | Timed: through the queue, then plain text with the notification |
| An optional setup item or update (Step 0) | Timed: plain text, then the notification |
| A required setup item (Step 0), the task description (Step 1), a question with no safe default (no recommendation) | Untimed: plain text, no timer |

## Paths

Resolve paths from the directory holding this `SKILL.md`:

| Item | Path |
|---|---|
| Epic format, story rules and svtlv conversion | `references/design-format.md` |
| Decision-model mode | `references/decision-model.md` |
| Driver | `../autopilot/scripts/autopilot.py` |
| Driver reference | `../autopilot/references/driver.md` |
| Watch, relay, design review, change requests | `../autopilot/references/orchestrator.md` |
| Response times | `../autopilot/references/response-times.md` |
| Docs folders and terms | `../autopilot/references/docs-layout.md` |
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

Standalone new work only: follow `preflight.md` first. An existing flow
skips it. `--convert` skips it until the design review of its step 5.

## Step 1 — Start the Flow

1. With no task text, ask the user to describe what to build, in one open
   question in plain text (untimed), before the flow starts.
2. Run `AP flow start --kind complex --task "<task in one line>"` from the
   repository root. Keep `flow`, `flow_dir` and `env`. If it refuses with
   `epic_runner`, follow "An Epic Item" in `preflight.md`, then run it
   again: the refusal makes no flow.
3. The command starts the conductor (its output has `conductor`). The
   conductor starts the design session of the runner. Start no subagent and
   no session for the flow.

## Step 2 — Watch the Design Stage

From now on, follow `../autopilot/references/orchestrator.md` from "Watch
the Flow" to "End the Flow", as the `autopilot` skill does. The design
stage shows these parts:

| Part | What the chat does |
|---|---|
| A critical clarifying question of the runner | Relay it ("Relay a Question" in `orchestrator.md`) |
| A trivial clarifying question | Nothing: a decision model answers it, and `flow next` shows one `⏩` line |
| The epic draft (`Accept the epic draft?`) | Relay it. The answers are `accept`, `revise: <feedback>`, `edited` (the user changed the edit copy of the draft) and `reject` |
| A format problem of the written epic | Nothing: a decision model fixes it (`design-format`), or the queue gets a critical question |
| The design-review question (`Start the stories of this epic?`) | Show its details file, then relay it ("The Design-Review Question" in `orchestrator.md`) |

The conductor writes `<flow_dir>/epic-explain.md` with no model before the
design-review question: the compact built-in report in the layout of
"Finding explain-summarize" in `hosts.md`. That file is the
`--details-file` of the question: the design-review details file. Show it
in short form, with the file path, before the question. The user can ask
for `explain-summarize` on the epic after that ("Reports for the User" in
`report.md`).

On a yes, the conductor runs `design start`: the integration branch
`epic/<slug>` and the stories. After that, a change of a story is a change
request (`AP change add`, "Change Requests" in `orchestrator.md`), not an
edit of the epic file.

## Step 3 — End the Flow

The flow ends `done` with the epic pull request, or `stopped` after a no,
a `reject` or a stop of the user. Write the final report as "End the Flow"
in `orchestrator.md` says ("Reports for the User" in `report.md`). After a
no, name the epic file: it stays in `docs/designs/`, and no story starts.

## Convert an svtlv Design

`--convert <file>`: the input is an existing design, for example an svtlv
design without `**Depends on:**` lines.

1. Run `AP design check <file>` and keep its problems.
2. Follow "Convert an svtlv Design" in `design-format.md`. This is a
   format fix: the graph holds the dependencies already. Change no scope,
   no story and no dependency.
3. Run `AP design check <file>` again until the verdict is `ready`.
   Compare its `waves` with the graph.
4. Report the file, its stories and its waves. Do not commit the file.
5. The design review is new work: follow `preflight.md` first. Then run
   `AP design review <file>` with no `--flow`. If the driver refuses with
   an open setup item, follow `preflight.md` for it and run the command
   again. It starts a standalone review session and prints its id.
   Watch that id with `AP next <session>` and relay its questions as
   "The Loop" in `monitoring.md` says. Show the review result to the
   user. Do not use a flow of the user: a done flow would open again.

A converted epic starts no flow yet. The conductor of a flow starts its
own design session from the task, so it never starts the epic from this
file (backlog item `20261211-autopilot-converted-epic-has-no-flow`).

## Rules

- The chat writes no draft and no epic: the design step of the runner
  writes them. A decision model fixes only the format.
- Never put the epic in the plans folder (`docs-layout.md`).
- The story format is in "Story Rules" of `design-format.md`. The driver
  writes the story table ("The Story Table").
- A change of a story after `design start` goes through a change request.

## Output Language

Write all text for the user in ASD-STE100 Simplified Technical English:
questions, reports and the explanation of the epic. Do not apply it to
code, identifiers, file paths, commands, quotes, error messages or the
driver's update lines.

- Use one word for one meaning. Use the terms epic, story and task
  (`docs-layout.md`).
- Write sentences of 20 words or fewer for instructions and 25 words or
  fewer for descriptions.
- Use the active voice, simple tenses and the imperative for
  instructions. Keep paragraphs to six sentences or fewer.
- When the user writes in a different language, use that language with
  the same short, simple rules.
