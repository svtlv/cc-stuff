---
name: autopilot-run
description: This skill should be used when the user runs "/autopilot-run" or "$autopilot-run", or asks to "run this plan with autopilot", "execute the plan", "implement docs/plans/x.md autonomously", "start the autopilot run", "resume the autopilot run", "watch the run", "pause after this task", or sends an "autopilot: reattach to run" or "reattach to flow ... run watch-status" wake line. It first checks that the plan file suits the runner (task sections, checkboxes, tests) and offers to redesign an unsuitable one with autopilot-plan, then executes it with the autonomous plan runner, monitors every phase, restarts failed attempts automatically, diagnoses and fixes blocking problems itself, shows errors as they happen, keeps the user posted on what the run is doing right now and ends with a short report: decisions made without the user, then the goal and what was done.
argument-hint: "<plan file> [-- extra runner flags such as --tasks-only]"
allowed-tools: Bash, Read, Write, Edit, Glob, Grep, AskUserQuestion, Agent, CronCreate, CronDelete
metadata:
  version: "2.2.0"
---

# Autopilot Run

Execute an implementation plan with the autonomous plan runner (ralphex) and
stay with it until it finishes: report progress, surface every error, and
restart automatically after failures.

## Paths

Resolve paths from the directory holding this `SKILL.md`:

| Item | Path |
|---|---|
| Driver | `../autopilot/scripts/autopilot.py` |
| Driver reference | `../autopilot/references/driver.md` |
| Monitoring guide | `../autopilot/references/monitoring.md` |
| Setup gate | `../autopilot/references/preflight.md` |
| Host capabilities | `../autopilot/references/hosts.md` |
| Reviews by the other model | `../autopilot/references/reviews.md` |
| Plan check and redesign | `../autopilot/references/plan-check.md` |
| Changing a finished plan | `../autopilot/references/plan-revision.md` |
| Self-recovery | `../autopilot/references/recovery.md` |
| Mid-run control, chat wake cron, watchdog, reattach | `../autopilot/references/control.md` |
| Reports for the user, final report | `../autopilot/references/report.md` |
| Rate limits | `../autopilot/references/limits.md` |
| Response times | `../autopilot/references/response-times.md` |
| Docs folders and terms | `../autopilot/references/docs-layout.md` |

Read both references before the first driver call. Below, `AP` means
`python3 <absolute driver path>` (`py -3` on Windows if `python3` is
missing). If the `autopilot` directory is missing, stop and say that this
skill needs the whole `autopilot` plugin installed.
When the driver fails with a Python error (for example a `SyntaxError`
or a missing standard-library name), tell the user to update Python to the
latest stable version.

## Step 0 — Setup Gate

For a new run, follow `preflight.md` before anything else. Skip it with a
flow id (the inline mode of a flow), and to resume, watch or reattach.

## Step 1 — Pick the Plan

Use the first argument as the plan path. Text after `--` goes to the runner
unchanged.

Without a path, list `*.md` files in the plans directory
(`cli_config.effective.plans_dir` from `doctor`, default `docs/plans`),
skipping `completed/`, newest first. Ask which to run. With several plans
there is no default (`plan_pick` waits); with exactly one, recommend it
with the `preflight` response time. When none exist,
offer the `autopilot-plan` skill.

Check it before anything else: `AP check-plan <path>`, then act on the
verdict per `plan-check.md`:

| Verdict | Next |
|---|---|
| `ready` | Step 2. |
| `warnings` | List them; run as is or redesign (`plan_check` response time). |
| `redesign` | Say why the runner cannot use it; recommend redesigning with `autopilot-plan` (default after 15 min) or stop. Never run it as is. |
| `status: complete` | Offer review only (`-- --review`) or stop. |

A redesign follows `../autopilot-plan/SKILL.md` with `--redesign <path>`
and the same `--flow`, then checks the new plan again and comes back here
with it: show its digest (title, task table) and continue with Step 2. The
original file stays untouched.

## Step 2 — Preflight

Use the Step 0 `doctor` report. Without one, or after setup, run `AP
doctor --json` from the repository root.

| Finding | Action |
|---|---|
| `reviews.execution.usable` false | If `fallback` is Codex and `fallback_blocker` is empty, the driver switches this session to Codex and logs why. Otherwise fix the listed blocker through setup or log in. Use the actual executor in the start result and subsequent status. |
| `cli_config.spec_problems` not empty | The phase specs would send the wrong executor's models. Recommend starting with `-- --plan-model=: --task-model=: --review-model=:` (this run only) and fixing `.ralphex/config` later; `preflight` response time. |
| `active_sessions` has a live `run` for this plan | Attach to it: skip Step 3 and go to Step 4 with that session. |
| `reviews.code_review`: tool `codex`, not usable | The driver skips the external review for this run on its own; say why in one line (from `reason`) and how to fix it. |
| Where the run works | Run `AP place --plan <path>` and use the recommended option's `run_args` ("Where the Run Works" below): a new worktree in `<parent>/workspaces/<repo>/<Summary>` when the plan is on the default branch in the main checkout, here when this is already a worktree or a feature branch. Uncommitted files other than the plan block "here" on the default branch; the worktree leaves them untouched. Never stash or discard them. When the user passed `--worktree` and `place` shows it is not usable, say why and offer the recommended place. `recommended: null`: show `why` and stop until the user fixes it. |

State what will run in one short table: plan, where (`place`: new
worktree, this worktree or this checkout), branch (current or the one the
runner will create), setup (Claude or Codex, from `cli_config.executor`; a
`--codex` flag switches to Codex), models from `cli_config.effective`,
phases (Codex: no external review), extra flags, and publish (push and
pull request into the start branch, unless the user asked otherwise in
the chat). Starting is an outward action (it commits on a branch, may run for
hours and spends model usage), so ask unless the user already asked to
start right away, the `autopilot` skill obtained consent, or `decide` is
0 (below).

**No start question (`decide = 0`).** Run `AP policy`. A `timeout` of 0
for `decide` means that `[timeouts] decide = 0` (`0s`, `now`) is set.
Then skip the start question and start no `ask-timer`. Start the run
(Step 3) in the recommended place. Log the decision on the run session:

```
AP log <session> --kind decision --by auto --question "Implement <plan>?" \
  --text "Implement <plan> → implement in <place>" --reason "decide = 0"
```

Then post one line: `⏩ Implement <plan> → implement in <place> (decide = 0)`.

With any other `decide` value, the default too, ask the start question.
Offer three answers: start, **change the plan first** (revision rounds per
`plan-revision.md`, then this question again with a fresh timer), or stop.
Ask in plain text with the start time ("starting at 16:10 unless you say
stop"). The start question is timed ("Showing a Question" in
`../autopilot/references/hosts.md`). Run `ask-timer start` with
`--decision run_start` (30 min, reminder 10 min before) and `--text`
(the form to show) per `response-times.md`. Where a completion notice
wakes the chat (Claude Code), start `ask-timer wait` in the background.
Elsewhere (Codex) add `--nudge` to `ask-timer start` instead (the
timer process wakes the chat; "Waking the chat after a question" in
`../autopilot/references/hosts.md`). Send a push notification (`AP notify`). Write the
question as the last part of the last message. Nothing follows it, and
the turn ends. Start the run when the timer expires. Log the
start decision on the run session once it exists (`--by auto --question
... --waited <N>` when it started on the timeout, per "Logging Critical
Decisions" in `monitoring.md`).

### Where the Run Works

The runner can make a worktree only from the default branch. A run on a
feature branch works on that branch in place. `AP place` applies these rules:

| This checkout | Recommended | Other option |
|---|---|---|
| Main checkout, default branch | New worktree in `workspaces/<repo>/` (`--new-worktree`) | Here, on a new branch (only with a clean tree) |
| Linked worktree, feature branch | Here, in this worktree | None: the runner cannot make a worktree from a feature branch |
| Main checkout, feature branch | Here, on this branch | None, for the same reason |
| Linked worktree, default branch | Here, on a new branch in this worktree | New worktree |
| Detached HEAD, rebase or merge in progress | None (`recommended: null`) | None: show `why` and stop until the user fixes it |

A new worktree is the folder `<parent>/workspaces/<repo>/<Summary>`.
`<parent>` holds the main checkout, and `<Summary>` is the plan title (else
the branch with a capital first letter). An existing worktree of the branch
is used again. `AP run --new-worktree` makes it with `git worktree add`. It
moves the plan and the files that the flow changed into it, and commits them
there. This checkout gets those files back as in HEAD and never changes its
branch. The runner's own `--worktree` is not used. The worktree stays after
the run for review: `AP flow cleanup` removes it after the merge of its pull
request (with no flow: `git worktree remove <path>`).

`names` of `place` holds the proposed branch and folder (`{type}/{slug}`): do
not ask for a ticket or an issue key. When the user names a branch, run `AP
place` again with `--branch <name>`. `use_worktree = true` in a runner config
is a blocker of `place`: recommend removing it through setup.

## Step 3 — Start

```
AP run --plan <plan path> [--new-worktree] [--flow <id>] [--max-restarts N] [-- <extra flags>]
```

Pass `--flow` when the `autopilot` skill provides one; otherwise keep the
`flow` this first run returns and reuse it for every recovery restart. Tell
the user it has started, with the session id, and that a line follows for
every task start and finish, review, commit and problem.

## Step 4 — Monitor Until It Ends

Follow `monitoring.md`: loop on `AP next <session>`, in the way the host
supports (`hosts.md`; Claude Code: background, Bash timeout 7200000 ms).
Post its update lines as is, in a `text` code block, as the last message of
the turn with no tool call after it ("Update Formats" and "The Last Message
Stays" in `monitoring.md`). Never rewrite them into sentences: they carry the model,
the effort and the `Plan:` line. The table says what to add or do on top.

| Report | Response |
|---|---|
| `NO NEWS` | Post nothing; run `next` again. |
| `task-start`, `task-waiting`, `task-done`, `all-tasks-done`, `phase-start`, `commit`, `error`, `restart` | The line only. |
| `stalled` | The line, plus one sentence from the log's last lines on what it is stuck on. |
| `PROMPT` | The runner needs input. Register a recommendation and triage it ("Critical or Trivial" in `response-times.md`): answer a trivial one at once with `--by agent`; show a critical one in plain text as the last part of the message, verbatim with its auto-answer time (`runtime`, 10 min: the run is blocked meanwhile), with a push notification and nothing after it ("Showing a Question" in `hosts.md`); answer with the user's reply ("Unattended Defaults"). |
| `reminder` | The prompt got no reply at its reminder time. Show the whole form again as the last part, run `AP notify` and end the turn. |
| `auto-answered` | The line (what was chosen without a reply, and why). |
| `limit` / `limit-cleared` | The line, with the reset as a clock time. See `limits.md`. |
| `login` / `login-restored` | The line. The user logs in, not the agent. Show the login question or `PROMPT` as it is, with no recommendation. Answer it only after the user says so. |
| `network` / `network-restored` | The line. The driver waits for the network: do nothing. |
| `failed`, category `limit` | Reset is hours away: pick and recommend an option per "Long Limits" in `limits.md`; `ask-timer` with `--decision limit` (30 min), shown in plain text with a push notification. |
| `failed`, category `network` | No network for 24 hours. When the network is on, run `AP resume <session>`. Change no plan and no code. |
| `lost` | The supervisor died. Do what the last lines of `AP next` say: `RESUMED as <id>`: watch that session. `resume:`: run that command. `no resume yet`: ask the user first. `no resume needed`: resume nothing ("After a Kill" in `recovery.md`). |
| `ACCOUNT CHANGED` | The lines. Then run the command of the `next:` line and watch the new id. Do not run `AP resume` for a session that the driver moves ("After an Account Change" in `control.md`). |
| `failed` | Show the error in one or two lines, then recover on your own per `recovery.md`: known fix or diagnosis (a read-only subagent may help), log every step, start again with the same `--flow`. Stop only when recovery needs the user or 3 rounds are used. |
| `review-skipped` / `review-skip-queued` | The external code review was ended (or will be when it starts). One line; note it for the report. |
| User: "skip the external review" | `AP skip-review <session>` ("External Code Review" in `reviews.md`); before the start, `-- --external-review-tool=none` instead. |
| `stopped` | Confirm, with tasks done so far, then Step 5. When it names uncommitted ticked work, say so: `AP resume` refuses until the changes are committed or the listed files are discarded. |
| `done` | Step 5. |

### Staying in Charge

This chat owns the run: the user can ask about it and have it act at any
time ("Mid-Run Requests" in `control.md`). Questions are answered from the
report, the log and the run branch's commits while the run continues.
Changes to code, the plan or models go through a safe point: `AP stop
<session> --after-task`, change, `AP resume <session>`. Keep exactly one
`next` in flight ("One Watcher"). If the chat goes quiet (its own usage
limit), the supervisor wakes it by typing a line into its terminal tab, for
any provider ("Waking the Chat"); on Claude Code in a terminal that cannot
be typed into, arm the chat wake cron when the run starts. On a wake line, in
a new chat, or after any interruption, reattach with `AP next <session>
--catch-up` ("Reattach").

## Step 5 — Final Report

Always, whatever the outcome. Publish first ("Publish" below: push the
branch, open a pull request against the branch the run started from), then
follow "Reports for the User" in `report.md` and the parts below it, with
`AP report --flow <id>`: first every decision
made without the user (`without_user`), then the goal and what was done
(`explain-summarize` on the branch changes, plan tasks and their
status), then only the open items that need the user. Note where the plan went when the runner moved it to `completed/`.
Then run `AP mark-reported --flow <flow>` (the supervisor stops waking) and
delete the chat wake cron job if one was made. Stop the watcher of the run and
do not start a new one.

### Publish

When the run has commits, publish it, whatever the outcome:

1. Write the pull request description to a file in the session folder
   ("Pull Request Description" in `report.md`).
2. Run `AP publish <session> --body-file <file>`. It pushes the run branch
   (never forced) and opens a pull request into the branch that the run
   started from, or uses the open request of the branch again. A `done` run,
   and a stopped run that finished all its work, open a ready request. Each
   other run opens a draft with its `draft_reasons`. The title is the plan
   title. Pass `--title` only for a title that the user names.
3. Put the result in the report: the link, or `skipped` with its reason. For
   a draft, add the `draft_reasons`. A failed push or pull request never
   stops the report. An `error` of `publish` keeps its journal: run the same
   command again. It does not push or open a request twice.

A run always opens a pull request, and no config changes this. The user can
choose otherwise in the chat: "push only" gives `--mode push`, "don't push"
gives `--mode off`, and "open it as a draft" adds `--draft`. With a flow,
record the choice with `AP flow publish-choice --flow <flow>` and the same
options: `publish` reads it, also after a kill.

## Showing Questions

Show every question as "Showing a Question" in
`../autopilot/references/hosts.md` says. A timed question is plain text,
with a push notification, as the last part of the last message. Nothing
follows a question. Never use a blocking dialog for a timed question.

| Question | Kind |
|---|---|
| The start question (`run_start`, Step 2), a critical `PROMPT` of the run (`runtime`), a long limit (`limit`), a recovery step (`recovery`) | Timed: plain text, then the notification |
| An old plan to redesign or run (`plan_check`), a dirty tree, a model-spec fix, an optional setup item, an update or doc drift (`preflight`) | Timed: plain text, then the notification |
| A required setup item (Step 0), which plan to run (`plan_pick`, Step 1), free text without a default | Untimed: a dialog only when the user wrote in the last 5 minutes, else plain text |

## Rules

- Keep the run supervised by the driver. Never start the runner directly in
  the foreground: it blocks the agent and loses restarts.
- Never edit repository files while the run is active. Code changes the
  user asks for, and recovery fixes, happen only after a safe stop
  (`--after-task`) or between sessions, on the run's branch, within the
  guardrails of `recovery.md`.
- Do not hide failures. Every `error`, `restart` and `failed` event reaches
  the user, quoted.

## Output Language

Write all text for the user in ASD-STE100 Simplified Technical English:
chat messages, questions, summaries, reports and the Note under each
diagram. Do not apply it to code, identifiers, file paths, commands, quotes,
error messages or the driver's update lines (`▶`, `✓`, `⚠`, `⏱` lines and
their `Plan:`/`Done:` lines). Keep them exactly as they are.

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
