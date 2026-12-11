# Reports

"Reports for the User" has the style of each report. The other parts are for
the final report and the pull request description.

## Reports for the User

This part is the single source of the rule. Other files link to it.

Each report that explains something to the user has one style, in Claude Code,
Codex and every other host:

- the layout of code-explainer's `explain-summarize` ("Finding
  explain-summarize" in `hosts.md`, also for a host without that skill);
- ASD-STE100 Simplified Technical English ("Output Language" in `../SKILL.md`).

```
title, one or two sentences ─► Summary ─────────────► Explanation
                               short bullets,         diagrams, each with a Note,
                               each with a link       tables and links
```
**Note:** the reader gets the main points first. The Explanation then gives
the details of the same points.

| Report | Style | Made in |
|---|---|---|
| Explanation of an epic (design) or a plan | `explain-summarize` | `orchestrator.md`, `worker.md`, `driver.md`, `../../autopilot-design/SKILL.md` |
| Final report | `explain-summarize`, inside the parts of "Layout" below. "Decided without you" stays first | `orchestrator.md`, `../SKILL.md`, `../../autopilot-design/SKILL.md`, `../../autopilot-plan/SKILL.md`, `../../autopilot-run/SKILL.md` |
| Report of a setup | `explain-summarize` | `preflight.md`, `../../autopilot-setup/SKILL.md`, `../../autopilot-setup/references/final-check.md` |
| Report of a failure or a recovery | `explain-summarize` | `recovery.md` |
| Report of a limit | `explain-summarize` | `limits.md` |
| Report of a plan check | `explain-summarize` | `plan-check.md` |
| Report of a review | `explain-summarize` | `reviews.md` |
| "What did it build?" | `explain-summarize` | `control.md` |
| Status of all stories | Its own short layout | `monitoring.md` |
| Update lines, questions, short answers and the pull request description | Their own formats: they are not reports | Each file that has one |

- The rule changes only the style. The content of a report stays as its file
  says.
- The length follows the size of the subject. A small report has a few bullets
  and one short explanation.
- The rule adds no new report. With `decide = 0`, there is still no plan
  explanation.
- A question after a report is still the last part of the message ("Showing a
  Question" in `hosts.md`).

## The Final Report

Write the final report whenever a flow ends: done, failed after recovery,
stopped by the user, or rejected at the plan stage. The report has two
main parts, in this order:

1. **Decided without you:** every decision that the user did not make.
2. **Goal and what was done:** the goal of the work and the result.

Keep all other content short. "Reports for the User" above has the style.

## Gather

```
AP report --flow <flow>
```

returns every session of the flow (plan, runs, recovery runs) with status,
duration, attempts, restarts, errors, `task_log`, `router_fallbacks`,
`models_used` and `router_log` (every selection agrouter wrote to its log
during the session: time, `section`, `phase`, `task`, `model`, `how`,
`fallback`); the full decision log in time order; `without_user`, every
decision that the user did not make (by `auto`, `agent`, `autopilot`,
`agrouter` or `ralphex`; user answers, notes, account changes, wake-ups and
`subagents` entries are not in it);
`timeouts`, the subset taken on a timeout; `switches`, one entry for each
change of the chat account (`t`, `old`, `new`, `stage`, `story` and, in
`sessions`, the last `outcome` of each session that it touched);
`waits`, one entry for each wake-up that a usage limit armed (`reason`,
`armed`, `fired`, `waited_min`; `fired` and `waited_min` are null for one
that did not fire);
`subagents`, one entry for each worker start that `AP route-agent` decided
(`role`, `type`, `host`, `model`, `effort`, `source`, `reason`; agrouter is
asked each time, so there is no cache);
`decision_starts`, one entry for each start of a decision model, oldest first
(`time`, `decision`, `event`, `story`, `session`, `host`, `model`, `effort`,
`source`, `reason`, `reused`; a `model` or `effort` that agrouter did not
choose is the text `host default`, not null);
and, on the run's branch, the commits and a diffstat against the default
branch. Also read the final plan file (it may have moved to `<plans_dir>/completed/`).

A flow with workers adds four fields; they are empty or null for a SIMPLE
flow:

| Field | Holds |
|---|---|
| `design` | the epic: `path`, `title`, `branch` (`epic/<slug>`), `worktree`, `base`, `pr` (the final pull request) |
| `steps` | one row per story: `id`, `title`, `state`, `depends_on`, `plan`, `branch`, `pr`, `worktree_removed`, `reason`, `sessions` |
| `backlog` | the backlog items of the flow: `finding_key`, `file`, `title`, `worth`, `priority`, `step`, `state` |
| `backlog_pending` | null, or the items that never reached a branch: `folder` (`<flow folder>/backlog/`) and `items` (`finding_key`, `title`, `path`) |
| `questions` | every relayed question: `qid`, `from`, the question, `answer`, `by` (`user`, `agent` or `auto`), `reason`, `waited_min` |

For a COMPLEX flow the Git summary is `epic/<slug>` against the base
branch. A removed run worktree gives `git.worktree_removed: true`; the
commits are empty when its branch is gone too. A flow that stopped before any runner started (at triage or at
the epic) has an empty `sessions` list; the report then comes from the
flow state, the decisions and the questions.

For "what was done", use `explain-summarize` on the branch changes (`branch`
or `changes` target). Put its Summary and its Explanation into part 2 of the
layout, without its title. A flow with no code changes uses its plan or its
epic as the target, in short form.

## Pull Request Description

`AP publish` takes it as `--body-file`. Write it before publishing, in the
same Simplified Technical English, short. For "What changed", use
code-explainer's `summarize` on the branch when it is available. Otherwise
read the diff of the main files and summarize them directly.

```
## Goal
<the task in one or two sentences> · Plan: `<plan path>`

## What changed
<the summarize bullets for the branch>

## Tasks
| Task | Status | Commit |

## Decided without the user
<one line per without_user entry, or "None">

Made by an autopilot run (<session>), <executor> through <router or direct>.
```

Leave out the logs and the model table. A run that did not finish says
which task stopped and why, at the top.

## Layout

```
# Autopilot report: <task in a few words>

**Result:** done | partly done | failed | stopped · <branch> · <N> commits · <duration>
**Epic:** <title> · `<design path>` · `epic/<slug>`, only for a COMPLEX flow
**Pull request:** <link> into <base> (a draft with its reasons, or ready) | pushed only: <reason> | not published: <reason>
**Worktree:** <path> (kept for review; after the merge: `AP flow cleanup --flow <flow>` for a flow with a pull request, else `git worktree remove <path>`), only for a run in a new worktree
**Account change:** <time> · <old> → <new> · <stage>, <stories> · <N> sessions moved; one line for each entry of `switches`, none when the list is empty
**Limit wait:** <waited_min> min · <armed> → <fired> · <reason>; one line for each entry of `waits` ("did not fire" in place of the minutes and the fire time when `fired` is null), none when the list is empty
**Decided without you:** <N> decisions. Review them below.

## 1. Decided without you
| When | Decision | Made by | Why | How to change it |
Every entry of `without_user`, none skipped, oldest first. "Made by":
"autopilot, not asked" for `auto` with the reason `decide = 0`,
"autopilot, no reply in <N> min" for another `auto` (from `waited_min`), "agent,
trivial" for a prompt answered at once (its reason starts with `trivial:`),
"agent" for the agent's other choices and fixes, "autopilot" for supervisor
choices, "model router" for `agrouter` fallbacks, "plan runner" for
`ralphex` limit waits. "Why" is the reason from the entry. When
`recommended` is false, say so ("no recommendation was ready: took the
first option") and mark the row "⚠ review". "How to change it" is one
short action: revise the plan, run the task again, revert a commit.
When the list is empty, write "None. You made all decisions."
An account change can add two lines of "autopilot": `carried the session
files ...` and `exact resume lost: session not on the new account (...)`.
For both, "How to change it" is "nothing to do". Neither is an open item.

## 2. Goal and what was done
**Goal:** one or two sentences: the task as the user gave it, and the
plan file path.

**What was done:** the branch changes in the style of `explain-summarize`:

### Summary
Short bullets, each with a link to the code.

### Explanation
A diagram of the changes, with a **Note:** under it. Then the important parts,
with links and tables. A small change needs one short part.

Then the plan tasks as a table:
| Task | Status ✓/✗/– | What was done | Model and effort | Chosen by | Minutes | Commit |
Then the review steps as a second table (phases other than "implementing
tasks"):
| Step | Model and effort | Chosen by |

Take every model, effort and "Chosen by" only from `router_log.selections`:
agrouter's own log is the one complete record (the chat lines and `steps`
can miss a step). Match a task by `task`, a review step by `section`. A
step with more than one selection (a retry after a rate limit, a later
iteration) lists each distinct model in time order, for example
"claude-opus-5-5 (high), then claude-sonnet-5-5 (high) after the limit".
"Chosen by" is `how`: agrouter, the config key and file, a run flag, or the
CLI default; a selection with `fallback` says "router fallback" and why.
A step with no selection says "no agrouter selection logged"; never guess
a model. Only when `router_log.found` is false (no agrouter, or no
`log_dir`) take the models from `task_log` and `steps`, and say once
"models from the runner output: agrouter log not found".

Take Status, Minutes and Commit from each run session's `task_log`. "What
was done" is `did` and `changes` (shorten to one line), or `about` with
"not finished" for a task that did not end.

For a COMPLEX flow, first give the stories as a table from `steps`:
| Story | State | Plan | Pull request | Depends on |
Name each story with its ID and title (`Story 3: UserService`). Then give
the task table of each story under a line `**Story 3: UserService**`.

## Subagents
One row for each entry of `subagents`, oldest first:
| Role | Type | Model | Effort | Chosen by |
"Chosen by" is "agrouter" for `source` `agrouter`, "rule (watch worker)"
for `rule`, and "host default" when `source` is `host-default`. A null
`model` or `effort` is "host default". Add the `reason` when it is set.

Add one row for each entry of `decision_starts` to the same table, after
the rows of `subagents`. Role is "decision model" and Type is the `event`.
Model and Effort are the values of the entry (`host default` is already
text there). "Chosen by" depends on `source`: "agrouter" for `agrouter`
(a `reused` start says "agrouter, same route as the first start"); "host
default, because agrouter failed" and the `reason` for `default`; "rule (no
router in this repository)" for `rule`. A `default` start also sent one `⚠`
line to the chat, so it is no surprise to the user. When both lists are
empty, write "None. No worker or decision model was routed."

## Backlog items added
One line per item of `backlog`: `- [<title>](<file>) (<worth>, <priority>)`,
with the story when it has one. When the list is empty, write "None."
When `backlog_pending` is set, add one line for each of its `items`:
`- <title>: still pending, not in any branch`. Then give its `folder`
once. A pending item is in "Open items" too.

## 3. Open items
Only items that need the user: failed or skipped tasks, problems that
are not solved, a missing key, tests that do not pass, sessions that are
still alive, sessions that an account change left `blocked`, `held`,
`failed` or `long-limit` (an entry of `switches`). Then one to three next steps (for example: review the
branch and open a PR). When nothing is open, write "None." and give the
one next step.
```

Do not add other sections. A part of the Explanation that needs a heading gets
`####`. Problems that autopilot solved are already
rows in "Decided without you". Routine restarts need only a count in the
**Result** line when there are any. Give the executor and models used
only in the task and step tables and in the "Subagents" section.

## Delivery

- Show the report in the chat.
- Save it as `report.md` in the run session directory (or the plan session
  when no run happened) and give the path. Offer once to copy it into the
  repository (for example next to the plan in `completed/`); do not commit
  it unasked.
