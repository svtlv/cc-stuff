# autopilot

Take a task from description to a pull request, with you in the loop.
autopilot drives the [ralphex](https://github.com/svtlv/ralphex) plan runner
(the `ralphex.windows` build) and the
[agrouter](https://github.com/svtlv/agrouter) model router from Claude Code
or Codex. In version 2 a background driver, the conductor, does the work
of a flow. The chat starts the flow and watches it. It shows you the
critical questions one at a time, takes your change requests and writes the
final report. It starts no subagent.

```
 task ─► chat: triage ─► AP flow kind ─► conductor (AP flow conduct, a background process)
                                           ├─ SIMPLE ─► plan ─► explain ─► implement? ─► run ─► publish ─┐
                                           └─ COMPLEX ─► design ─► design review ─► design start         │
                                                 └─► stories (parallel): plan ─► run ─► publish ─► merge │
                                                       └─► one pull request into the base ───────────────┤
 you ◄──► chat ◄── AP flow next ◄── update lines · queue questions ◄──────────────────────────────────────┘
 you ──► chat ──► AP change add ──► the conductor applies the change at the next safe point
```
**Note:** the chat starts the flow with `AP flow start` and `AP flow kind`.
Then it watches `AP flow next`, shows the update lines and the queue
questions, and takes the change requests. The conductor does each step and
keeps it on disk, so a lost chat or a killed conductor loses no work. Triage
picks the path. A SIMPLE flow is one plan, run and publish. The publish opens a pull request when you choose it and a host tool is present. A COMPLEX
flow first writes an epic (a design document), then runs one plan per
story, in parallel where the stories do not depend on each other.

The terms are the same in every skill, question, update line and report:

| Term | Artifact | Where |
|---|---|---|
| Epic | a design document | `docs/designs/<YYYYMMDD>-<slug>.md` |
| Story | one implementation step of the epic = one ralphex plan | `### Story <id> — <title>` in the epic, then `docs/plans/<YYYYMMDD>-<slug>.md` |
| Task | one `### Task N:` section of a plan | inside the plan file |

## Skills

| Skill | Claude Code | Codex | What it does |
|---|---|---|---|
| Full run | `/autopilot:autopilot [task \| plan.md]` | `$autopilot` | Starts the flow and watches it: triage, then the conductor runs the SIMPLE or the COMPLEX path, then the chat writes the report. A plan file skips triage and goes to a SIMPLE flow, whose conductor checks it first. Asks for a description when none is given. |
| Epic | `/autopilot:autopilot-design [task \| --convert file]` | `$autopilot-design` | Writes an epic the way the runner's plan mode writes a plan: clarifying questions one at a time, a draft (accept, revise, edit, reject), then `docs/designs/<YYYYMMDD>-<slug>.md` with one story per future plan, checked with `design check`. `--convert` turns an svtlv design into an epic. |
| Plan only | `/autopilot:autopilot-plan [task \| --redesign file]` | `$autopilot-plan` | Starts the runner's interactive planning and relays every question and draft (accept, revise, edit, reject). Ends with `docs/plans/<name>.md`. `--redesign` turns a design doc or an unsuitable plan into a runnable plan, leaving the original untouched. |
| Run only | `/autopilot:autopilot-run <plan.md> [-- flags]` | `$autopilot-run` | Checks the plan against the runner's format (tasks, checkboxes, tests); an unsuitable one is redesigned with autopilot-plan first. Executes it, reports phase, task and current activity every few minutes, quotes every error and restarts failed attempts automatically. |
| Setup | `/autopilot:autopilot-setup [tools\|key\|repo\|reconfigure]` | `$autopilot-setup` | Checks first. Then it guides you through the tools, the classifier and its key, this repository's configs, ralphex notifications and a final check by use. After a new tool version, it asks about each changed setting one time. See [Setup](#setup). |

In another agent host, name the skill in your request, for example
"use the autopilot-run skill on docs/plans/cache.md".

Flags after `--` go to the runner unchanged, for example
`/autopilot:autopilot-run docs/plans/cache.md -- --tasks-only` (Codex:
`$autopilot-run docs/plans/cache.md -- --tasks-only`). `-- --worktree`
means a new worktree, which autopilot makes in `<parent>/workspaces/<repo>/<Summary>`.
A plan or run session that belongs to a flow sends its critical questions
to the flow's question queue and posts nothing to you. The conductor starts
these sessions: you do not start them.

## What Is New in 2.2.1

| Change | What it does | Details |
|---|---|---|
| Setup finds a misplaced classifier setting | A classifier `url`, an `api_key` or an unknown `classifier_provider` in the repository `.agrouter/config` is now a required item (`router_place:<key>`) of `AP setup-check`, `AP doctor` and the gate for new work. The item names the correct file and the fix. Before, setup showed "ready", and each decision model started with the host default and a `⚠` line (`config`). | [The Gate for New Work](#the-gate-for-new-work) |

**Note:** the repository names only the provider. The address and the key
come from your own `~/.config/agrouter/config`. A repository with a `url`
in its file must comment that line out before its next new flow. An active
flow continues.

## What Is New in 2.2.0

Version 2.2.0 moves the work of a flow from subagents to the driver. The
chat starts a flow, watches it and talks to you. A background process of
the driver does each step. `AP` is the driver; see
[Driver Commands](#driver-commands).

| Change | What it does | Details |
|---|---|---|
| Driver runs the steps | The conductor (`AP flow conduct`) runs each step of an epic: the design, each plan, each run, the publish, the CI wait, the merge and the final pull request. It runs a SIMPLE flow up to the publish, and the flow ends there. If the publish makes a pull request, you merge it. The key `driver_steps` is on by default. | [The Conductor and Its Chat](#the-conductor-and-its-chat), [Driver Commands](#driver-commands) |
| Decision model | At an event that needs a decision, the driver starts a short model session (`claude -p` or `codex exec`). `AP decide start`, `AP decide wait` and `AP decide show` are debug commands. | [Driver Commands](#driver-commands) |
| Change requests | You can add a change request to a flow while its epic is designed or its stories plan or run. A SIMPLE flow takes changes while it plans and runs. `AP change add` records it. `AP change list` and `AP change show` show it. The conductor applies it to the draft, the plan or the run that it targets. The driver refuses a change when the run of the story is finished (`run-finished`, also during the publish, the CI wait and the merge) or when the story is merged (`story-merged`). A change for a failed or blocked story waits until you queue that story again (`AP design step <id> --flow <flow> --state queued`). If the conductor ends first, the change stays open. | [Driver Commands](#driver-commands) |
| Ralphex design step | The plan runner writes the epic (`ralphex --design`) and reviews it (`--design-review`). `AP design create` and `AP design review` start these sessions. | [Skills](#skills), [Driver Commands](#driver-commands) |
| Epic gate | An epic needs `ralphex.windows` v1.7.0-windows.7 or newer. With an older runner, `AP setup-check` shows the item `epic_runner` and the flow refuses an epic. SIMPLE flows are not affected. | [The Gate for New Work](#the-gate-for-new-work), [Requirements](#requirements) |
| Design model | The new key `design_model` of `.ralphex/config` pins the model of the design sessions. Setup offers it. | [Setup](#setup) |
| Routing of a decision model | When the repository has a router, agrouter routes each start of a decision model. A retry of the same job, brief and executor reuses an earlier route that agrouter gave. If the executor changed (for example from Claude to Codex), agrouter routes the retry again. A failed route is not reused: the retry asks agrouter again. Without a router, the model starts with the host default. When the route fails, the model starts with the host default. The chat gets one `⚠` line with a fixed reason. | [How It Works](#how-it-works) |
| No story worker agent | The agent `autopilot:story-worker` is removed. No flow starts a subagent, and the line `WORKER NEEDED` is gone. A lost session or a dead conductor is a case for `flow recover` and the watchdog. | [The Conductor and Its Chat](#the-conductor-and-its-chat), [The Watchdog](#the-watchdog) |
| Four fixes | A wrapped line of agent text no longer gives a false `⚠ failed` update. The reason of an agrouter warning stays in the update line. `AP extend` on a held prompt moves the timer of its queue question, and `AP next` does not call a held prompt `still needs input`. A missing `--text-file` gives an error line, not a traceback. | [How Questions Are Shown](#how-questions-are-shown) |

**Note:** each row names one change and the part of this file that
explains it. The 2.1.0 changes stay valid; they are in the next part.

Invocation names for both hosts:

| Host | Skills |
|---|---|
| Claude Code | `/autopilot:autopilot`, `/autopilot:autopilot-design`, `/autopilot:autopilot-setup` |
| Codex | `$autopilot`, `$autopilot-design`, `$autopilot-setup` |

The commands to install and to update are in [Install](#install). The
other skills are in [Skills](#skills).

### Upgrade Notes

1. The chat contract changed. The chat starts a flow, watches
   `AP flow next`, shows the queue questions and takes the change
   requests. It starts no subagent.
2. End each active flow before the upgrade. A flow that 2.1.0 started has
   no `conductor.json`, so no conductor continues it and no chat restarts it.
   The backlog item `20261212-autopilot-adopt-a-flow-from-2-1-0.md` asks
   for a path that adopts such a flow.
3. An epic needs `ralphex.windows` v1.7.0-windows.7 or newer. Run
   `/autopilot:autopilot-setup` (Codex: `$autopilot-setup`) to upgrade the
   runner. Setup also offers the new key `design_model`.

## What Is New in 2.1.0

Version 2.1.0 makes a long run safe against a usage limit, a kill, a
sleep and a change of account. It adds no config key. The config stays
`[timeouts]` only. `AP` is the driver; see [Driver Commands](#driver-commands).

| Change | What it does | Details |
|---|---|---|
| Limit recovery | At a usage limit of Claude Code or Codex, the chat sleeps until the reset. Then `AP flow wake` wakes it. Every autopilot process resumes at its exact step. | [After a Kill](#after-a-kill), [The Session Resume](#the-session-resume) |
| State mirror | The driver keeps a copy of its state in the Git folder. `AP flow rebuild` brings a lost flow back from it. | [Lost State](#lost-state) |
| Recovery plan | `AP flow recover` names the one action that continues a flow after a kill. It changes nothing. `AP resume` starts a lost session again. | [After a Kill](#after-a-kill) |
| Watchdog | A user job restarts a lost supervisor. `AP watchdog status` shows it and `AP watchdog stop` ends it. | [The Watchdog](#the-watchdog) |
| Account check and switch | `AP account` shows the account of the environment. `AP quota-probe` asks if it is free. A flow follows a change of account at any stage. | [After an Account Change](#after-an-account-change) |
| Ralphex session resume | A restarted runner continues its own session, also through the generated Codex wrapper. | [The Session Resume](#the-session-resume) |
| Visible questions | Each timed question is plain text, with a push notice. `AP question shown` prints it. No dialog blocks the chat. | [How Questions Are Shown](#how-questions-are-shown) |
| Clear setup | `AP setup-check` checks the setup by use. `AP notifications` sets up the ralphex notices. `AP config-changes` asks about each changed setting one time. | [Setup](#setup), [The Gate for New Work](#the-gate-for-new-work) |
| Network wait | After a sleep, a run, a CI wait and the chat wait for the network and go on by themselves. | [Sleep and Network Loss](#sleep-and-network-loss) |
| Safety deadline | A runner prompt that no worker puts into the queue gets a deadline of 3 times the `runtime` time. | [The Conductor and Its Chat](#the-conductor-and-its-chat) |

**Note:** each row names one change and the part of this file that
explains it. All commands are in [Driver Commands](#driver-commands).
To update from version 2.0.0, see [Install](#install).

## The Conductor and Its Chat

```
 you ◄──► chat ◄── AP flow next ◄── driver state: <state>/flows/<flow>/
            │ starts the flow · shows questions · AP change add         ▲
            ▼                                                           │ question add · conductor.json · flow.json
      conductor (AP flow conduct) ── ralphex sessions · decision models · publish · merge
            ▲
            └── the watchdog starts a dead conductor again
```
**Note:** the chat only watches the flow and relays questions. The conductor
runs each step and keeps it in `conductor.json`. The driver keeps the flow
state, the question queue and the story states on disk, so a killed conductor
or a lost chat loses no work.

| Situation | Behavior |
|---|---|
| A new task | The flow starts in triage. The first question is "One story or an epic?" with a recommendation: an epic when the task has two or more parts that can ship alone, needs an architecture decision first, or is too large for one plan of about ten tasks. 15 minutes without a reply takes the recommendation. |
| Several parts ask at once | Every critical question goes into the flow's question queue. You see one question at a time, oldest first. Only the question on screen has a timer, and it starts when the chat shows it, so no queued question expires unseen. A runner prompt that no queue question holds gets a safety deadline of 3 times the `runtime` time (30 minutes by default). Then the driver takes the recommendation or a safe fallback, and the report lists it. Free text without a recommendation stays open. `runtime = never` turns this off. |
| SIMPLE path | The conductor plans with ralphex, explains the plan, asks whether to implement (60 min), runs the plan and publishes it: a pull request, a push only or nothing, as you choose. With `decide = 0` it skips the explanation and the question. |
| COMPLEX path | The design session asks its clarifying questions, shows the epic draft (60 min), writes the file after you accept it, and the conductor asks the design-review question. Your yes records that exact revision of the file; a later change needs a new yes. Then the stories run without an implement question: the approved epic is the consent. |
| Stories in parallel | A story starts only after all the stories it depends on are merged. At most 3 stories are active at a time. Each story has its own worktree, branch and pull request into the integration branch `epic/<slug>`. |
| A story is finished | The driver merges it into `epic/<slug>` at once and pushes, so dependent stories do not wait for a person. Then it removes the story worktree and branches. The final pull request from `epic/<slug>` into the base branch is the review gate. |
| A decision is needed | The events are a failed run, a question of the plan runner, failed checks, a merge conflict and a change request. For each one, the driver starts a decision model (two exceptions: a change request for a story that has not started goes into the planning input, and a change request for an open design or plan draft that the user was not asked about goes to that session as the answer `revise`; neither starts a decision model): a short `claude -p` or `codex exec` session. agrouter routes each start when the repository has a router (a retry may reuse an earlier route). It is not a subagent. A question that it cannot settle comes to you through the queue. |
| A merge conflict | The story and every story that needs it become `blocked`. A decision model (`merge-conflict`) merges `epic/<slug>` into the story branch and resolves the conflict. The conductor publishes and merges again. When the model cannot, you get a question with the options `Stop the flow` and `Try again`. |
| The conductor waits | The conductor waits for its sessions, its questions and the CI checks of a pull request with no model call. A story is merged after its pull request checks pass. It is also merged with no CI wait (the flow log says why) when it has no pull request, when the driver cannot read the URL of the pull request, when its host is not GitHub or GitLab, or when `gh` or `glab` is missing. A valid pull request whose host shows no check after 5 minutes is merged too. |
| The conductor is lost | The watchdog starts it again, and it continues at the step of `conductor.json`. A live runner session continues, a lost one resumes, and a finished stage is not repeated. A run that you stopped with `AP stop` stays stopped: the conductor asks you, and you run `AP resume`. After 3 starts with no progress, the watchdog gives up and the chat tells you. Then read `conductor.log`, fix the cause and run `AP flow conduct --flow <flow>`. |
| A session is lost | `flow next` reports it. The chat runs `AP flow recover`, which gives one action for each part that the chat must run, such as `AP resume <session>` for a lost decision model. A part that its conductor runs gets no item. |
| The chat is lost | A new chat finds the flow with `AP flow list --active` and continues with `AP flow next`. The open question comes back with its old deadline. |
| The host has no background command | The chat runs `AP flow next --timeout 60` in short chunks in the foreground and never blocks on a question. The conductor does the work as in every host. |
| "Stop" | `AP flow stop` cancels the open questions, stops every runner of the flow and refuses new launches. "Stop after the current task" lets each runner reach its task boundary first: the commit of the task. |

```
 base ──► epic/<slug> ──┬── feature/<slug>-2-<story> ── PR into epic/<slug> ──┐ driver merges
                        ├── feature/<slug>-3-<story> ── PR into epic/<slug> ──┤ (local, no wait
                        ├── feature/<slug>-4-<story> ── PR into epic/<slug> ──┤  for a person)
                        │                                                     ▼
                        └─ after 2, 3, 4 merged ─► feature/<slug>-5-<story> ── PR ─► merge
 epic/<slug> ── one final PR ──► base
```
**Note:** each story branch starts from the current `epic/<slug>`, so a
dependent story starts from the merged work of the stories it needs. Only
the final pull request waits for your review.

## Clean Checkout and Clean-up

```
 your checkout ──design start──► epic/<slug> worktree ──► story worktrees ──merge──► removed
  (clean again)                    (flow files)
```
**Note:** the files of the flow leave your checkout and go to the epic
branch. A story worktree lives only until its merge.

| Situation | Behavior |
|---|---|
| An epic starts | The first `design start` moves every file that the flow changed into the epic worktree, in one commit. Your checkout gets those files back as committed, so a later `git pull` of the final merge is clean. |
| Files that do not move | A file that had changes before the flow is copied and kept. The repository configs stay. So does a file whose committed version differs between your checkout and `epic/<slug>`. The output lists the `moved`, `removed`, `kept` and `stayed` files. |
| A story branch of the same name exists | `design worktree` reuses only a branch of this flow. It refuses a branch of another epic and names it: rename or delete that branch. |
| A story is merged | `design merge` removes the story worktree, the remote branch and the local branch. It removes nothing that can hold work: changes, untracked files, a live session or an unmerged commit. It logs the reason, and the same command tries again. |
| A SIMPLE flow is merged | You merge its pull request. Then tell the chat: `AP flow cleanup --flow <flow>` removes the run worktree and its branches, also after a squash or rebase merge. It needs a flow from `flow start` and a pull request from `publish`; for any other run, use `git worktree remove <path>`. |
| Tests of a plan | Each run adds a safety rules section to the plan. The runner gets a throwaway state folder, so a test cannot delete the live state by its variable. |

## The End of a Flow

```
           the work is published
 active ──────────────────────────► done ──► final report, no watcher
   ▲                                  │
   └────── a new run in the flow ─────┘
```
**Note:** the publish ends the flow. A new run, also after `AP resume`, opens it
again.

| Situation | Behavior |
|---|---|
| An epic is published, and every story is merged | `design publish` moves the epic to `docs/designs/completed/` and corrects the links to it. This commit is in the final pull request. Then the flow is `done`. |
| The run of a SIMPLE flow is done and published | The flow is `done`, also with "push only" and "keep it local". |
| A run failed or was stopped, a push failed, or a story is not merged | The flow is not `done`, and the epic stays in `docs/designs/`. |
| The flow is `done` | The chat writes the final report and stops its watcher. The hooks ask for no watcher. Nothing restarts a run or wakes the chat. |
| A flow is finished with no publish | Tell the chat. It runs `AP flow done --flow <flow>`. |

## Lost State

```
 state folder ──each write──► <git common dir>/autopilot-mirror/ ──restore──► state folder
                                      │ mirror lost too
                                      └──► AP flow rebuild (from the epic and story branches)
```
**Note:** the mirror in the Git folder protects the state. The Git branches
protect an epic when the mirror is gone too.

| Situation | Behavior |
|---|---|
| The state folder is deleted | The next command of the flow restores its records from the mirror. A live run restores them itself and continues. |
| The state folder and the mirror are deleted | `AP flow rebuild --flow <flow>` writes an epic flow again from its branches. Claims, questions and runner sessions do not come back. A SIMPLE flow needs a new start. |
| A worktree is removed under a live run | The run stops, reports the loss and does not restart. Committed work stays on the branch. |

"A Lost State Folder" in
[recovery.md](skills/autopilot/references/recovery.md) has the details.

## Docs Layout

Autopilot keeps its documents in fixed folders. `AP layout` shows them and
`AP layout --create` makes the missing ones.

| Folder | Holds |
|---|---|
| `docs/designs/` | Epics. Never inside the plans folder: the runner reads every file there as a plan. |
| `docs/designs/completed/` | Finished epics. `design publish` moves them there |
| `docs/plans/` (the runner's `plans_dir`) | Stories: one plan per story or SIMPLE task |
| `docs/plans/completed/` | Plans the runner finished |
| `docs/backlog/` | Backlog items and their `README.md` navigation |
| `docs/architecture/` | Optional notes that every planner reads first |

Each plan description gets a context line: read `CLAUDE.md`, `AGENTS.md`
and `docs/architecture/*.md` before planning, fix a small side finding in
scope now, and record any other real problem as a backlog item.
`--no-context` drops the line.

## Backlog Items

A real problem that the current work does not fix becomes one file:
`docs/backlog/<YYYYMMDD>-<slug>.md` with `worth`, `added`, `where`,
`finding_key` and `priority` in the frontmatter, then Evidence, Acceptance
criteria and Related work. `AP backlog add` writes the file and a link
line in `docs/backlog/README.md`, and refuses a second item with the same
`finding_key`, also across the worktrees of one flow. It never commits
while a runner works: `publish` commits a SIMPLE flow's items before the
push, and `design merge` brings a story's items into `epic/<slug>`. The
checkout where the flow started stays clean: before the epic or run
worktree exists, an item waits in the flow folder as `pending`, and
`design start` or the new run worktree takes it. The report lists every
item added, and names each one that is still pending. A later fix removes
the file with `git rm` in the fixing commit.

## How It Works

Agents run commands without a terminal and cannot keep a process open
between calls, while the runner asks questions in a terminal picker and runs
for hours. A small Python driver (`skills/autopilot/scripts/autopilot.py`,
standard library only) sits between them:

```
agent ──► autopilot.py plan|run ──► detached supervisor ──► runner CLI
  ▲                                   │  stdin pipe, fzf/editor shims
  │                                   ▼
  └──── autopilot.py next ◄──── state.json + output.log
  └──── autopilot.py answer ───► inbox ───► supervisor ───► runner stdin
```
**Note:** planning and the run both go through this path, so agrouter
picks the model for plan creation as well as for tasks and reviews (unless
`plan_model` pins it; `design_model` pins the design sessions). The supervisor keeps the runner alive between agent turns. The
agent keeps one `next` in flight (it returns on milestones: a task starts or
finishes, with the model agrouter picked, a review, a commit, a router
fallback, a problem, or a runner prompt it has not shown yet) and replies
with `answer`. Each milestone is one fixed chat line; nothing is posted on a
timer. `next` prints a few lines of plain text and returns only on news, so
a waiting chat costs no tokens. In a flow, the conductor starts the sessions
and reads them itself. The chat watches the whole flow with `flow next`,
which gives the update lines of every session tagged with the story
(`[Story 3: UserService · run]`), the head question, story state changes
and lost sessions. Routine lines (tasks, review rounds,
commits) come together: with the next important event, or after 30 minutes.

| Situation | Behavior |
|---|---|
| Planner asks a question | Shown to you with its options; your answer goes back as typed text. |
| Plan draft ready | Digest shown; accept, revise with feedback, edit the draft file directly, or reject. |
| Plan finished, you want changes | With `decide = 0` the run starts at once, so a change stops it first. Else ask any time before the run ("drop task 3", "use Redis instead"), as many rounds as you like. Small changes are edited in place, keeping checked boxes; bigger ones are re-planned. Each round shows a task-level diff and is checked against ralphex's format. A replaced plan is kept as a backup. Mid-run changes stop the run at a safe point, edit, and resume. |
| "Continue with implementation?" | Answered "no" by the plan step; implementation starts only after you choose it, or at once with `decide = 0`. |
| Run fails (crash, kill) | Restarted after 30 s, 60 s, 120 s … up to 5 times; finished tasks are kept. |
| The network is lost, for example after a sleep of the laptop | The run waits and goes on at the same step, with no restart used. See "Sleep and Network Loss" below. |
| A driver command is killed (closed terminal, reboot, power loss) | Run the same command again. `run`, `resume`, `publish`, `design start`, `design worktree`, `design merge` and `question answer` continue at the first open step. They do not push, open a pull request, merge or send an answer twice (`resumed: true`). In a flow, `AP flow recover` names the command. |
| A session is lost (its supervisor was killed) | `AP resume <session>` starts it again, a run or a plan session: the same runner arguments, folder, flow and story. A runner that the dead supervisor left behind is stopped first, so two runners never work on one plan. The watchdog does it without you. See "After a Kill" and "The Watchdog" below. |
| Codex can't do the external code review (not installed, logged out, or its sandbox does not start) | Setup tells you up front and shows the fix commands when it knows them; runs skip the review automatically and say why. A failed sandbox check of the work also stops the switch from Claude to Codex. If Codex fails mid-review, the run restarts without it, keeping finished tasks. |
| You want to skip the external review | Say so: before the run it starts without it; during the run it ends the review at once (ralphex's manual break) or as soon as the review starts. |
| Plan review | ralphex reviews the plan itself after it writes it (ralphex.windows v1.7.0-windows.4 or newer). It asks which reviewer to use: External reviewer (Codex in the Claude setup), Same agent (read-only), or Skip review. Autopilot relays the question with a recommendation (External reviewer by default, Same agent when ralphex does not offer it) and takes it after 10 minutes without a reply. You see each finding with an assessment and pick which to apply (after 15 minutes: the critical and major ones). The ralphex planner then edits the plan. Drafts are not reviewed by another model, so planning stays one question at a time. The `autopilot-plan` skill with `--review <file>` reviews an existing plan the same way. |
| Where the implementation runs | Autopilot checks the checkout first. When you planned on the default branch, it recommends a new worktree in the shared workspaces folder (`~/Projects/workspaces/<repo>/<Summary>`, named after the plan title; an existing worktree for the branch is reused, whatever tool made it), so your checkout never switches branch and stays free for more planning. The plan, the repository configs and every file changed during the flow move there in one commit, and your checkout gets those files back as committed. Files you changed before the flow stay in your checkout. The runner folders `.ralphex/progress/` and `.ralphex/worktrees/` never move. When you are already in a worktree or on a feature branch, it recommends staying there, because ralphex makes worktrees only from the default branch. No reply in 60 minutes means the recommended place; `decide = 0` takes it at once. A plans folder in `.gitignore` stops the run with a message: plans are committed with the run. |
| Implement without asking | Set `decide = 0` (also `0s`, `now`) under `[timeouts]`, or choose "Implement without asking" in setup. The run starts right after the plan review, in the recommended place. The chat posts one line, `⏩ Implement <story or plan> → implement in <place> (decide = 0)`, and the report lists it with the decisions made without you. `autopilot-run` then asks no start question. The design-review question of an epic stays. The default asks. |
| Which model runs each step | Every task and review line names the model, the effort and who chose them: agrouter, a config key (for example `review_model = :high in .ralphex/config`), a run flag, or the CLI default. The model and effort come from agrouter's log (`.agrouter/logs/agrouter.log`) for every step; ralphex's output is only a fallback. agrouter v1.0.0 or newer says who set each field, and autopilot uses that before the config. The final report has the same data per step. |
| Which model runs a decision model | Each start of a decision model (a failed run, a question of the plan runner, a change request) asks agrouter, with one exception: a retry with the same job, brief and executor reuses an earlier answer that agrouter gave, with no new call. agrouter rates a brief that the driver builds from the real work: the event, the story section of the epic, the stage, what is done and your change requests. A failed route is never reused. If the route fails, the model starts with the host default and you get one `⚠` line with a fixed reason (`timeout`, `error`, `no-decision`, `config` or `secret`). The driver finds a secret in the brief before it calls agrouter: it sends nothing and gives the reason `secret`. A repository with "No router" gets the host default with no call and no line. The final report lists the model, the effort and the source (`agrouter`, `default` or `rule`) of each start. |
| A review round is retried | ralphex.windows v1.7.0-windows.5 or newer keeps one session per review round. After a rate-limit wait, a transient API error or a session timeout, the round continues that session and does not repeat its research. This works for `claude`, `agrouter exec claude` and plain `codex`. A Codex review through the router wrapper needs v1.7.0-windows.6, and so does a restarted ralphex ("The Session Resume" below). Setup shows which applies to your repository. |
| Branch, folder and pull request names | Autopilot follows a convention and never asks for a ticket. The branch is `{type}/{slug}`: `feature/user-service`, or `bugfix/login-timeout` when the plan names a fix. The pull request title is the plan title, for example `Add the user service`. The convention is fixed. To use one specific name for a run, say it in the chat. Autopilot shows the names in the decide question. |
| A long step | Every 30 minutes without news, a step gets a "still running" line with the time since the last output and since the agent last wrote its transcript. A run is stalled only when both are old. |
| Only Codex is available | Setup recommends Codex. Under the Codex executor, ralphex offers no External reviewer, so the plan review is a same-agent review. Claude availability includes login and router checks. A Claude-configured session can fall back to Codex when its sandbox and routing support execution; otherwise setup explains what to change. |
| You want to skip a plan review | Say "skip the Claude review", "skip the Codex review", or "skip the plan review". The plan is kept as written and the skip is logged. A missing or logged-out reviewer is skipped automatically. |
| Usage limit | ralphex retries the same step every 15 minutes (autopilot adds `--wait` when your config lacks `wait_on_limit`); if ralphex exits instead, autopilot waits until the reported reset time and restarts. You see which tool is limited and when it resets, never a false "hung" or error. A flow gets a wake-up for the reset, so the chat continues without a message from you ("The Watchdog" below). A reset more than 6 hours away gets a decision with a 30-minute default: continue on Codex (this costs the exact session resume), skip the limited external review, or wait. |
| A Claude or Codex login stops working | The run pauses at its step and no restart is used. You get one question with the login command, and a desktop notification. Log in and reply `done`; the run also continues by itself when the login status is good again. |
| Same error three times with no progress | The driver stops; the agent diagnoses and fixes. |
| Driver gives up (fatal error, restart limit) | The agent recovers on its own: known fixes (worktree instead of a dirty tree, a restart in the worktree that the run already has, config fixes, router bypass when the key fails) or a diagnosed code/plan fix committed on the run's branch, then starts again. Up to 3 rounds; never destructive git commands. |
| Trivial questions | Autopilot asks you only the critical questions: the decision to implement, the architecture, new dependencies, security, scope and real trade-offs. It answers trivial ones at once with its recommendation and posts one `⏩` line: the plan draft (accept or revise), the plan review questions, names, and choices the codebase already settles. When in doubt, it asks. The final report lists each trivial answer. |
| You don't answer | Each critical question has a recommended answer, chosen with a reason, and a response time that fits it: 10 min for planner questions, 15 min for triage, 30 min for the plan draft, 60 min for the epic draft, the design review and the decision to implement (each question is shown again once before it ends; say "wait" for more). Then the recommendation is taken and the work continues to the end. `decide = 0` means: do not ask about implementation. Response times are the only autopilot setting: set them in the repository's `.autopilot/config` (committed) or your `~/.config/autopilot/config`. Installing software and credentials always wait for you. |
| You ask about or change the run mid-way | The chat that started it stays in charge: it answers from the log and the branch's commits while the run continues. Code, plan or model changes go through a safe point: "pause after this task", change, "resume". `resume` refuses while ticked work has no commit, and lists the files to commit or discard. |
| The chat hits its own usage limit, or you open a new chat | The run continues by itself. When no chat has watched for 10 minutes and there is news, the supervisor types a wake line into the chat's terminal tab (tmux, WezTerm, kitty, iTerm2 or an Orca tab), which works for Claude Code, Codex or any other agent CLI. For a flow in an Orca chat with no tab, it sends the line with `orca agent send`. Otherwise it shows a desktop notification. The chat then posts the updates you missed. For a flow, the wake line is `autopilot: reattach to flow <flow>`, one per flow, and the chat continues with `AP flow next`. |
| You change the account of the chat | Another `CLAUDE_CONFIG_DIR` or `CODEX_HOME`, or a new `/login`, at any stage and with or without a limit. Autopilot moves the runs of the old account to the new one at once and does not wait for the old reset. See "After an Account Change" below. |
| The host ends the chat | The supervisor does not belong to the chat. It starts as a user job with a clean environment: no `ORCA_*`, `CLAUDE_CODE_*` or other session variable, so the host has nothing to match when it ends the chat. The job is a LaunchAgent on macOS, `systemd-run --user` on Linux and a job breakaway on Windows (with no console window, so closing a window cannot stop the run), with a plain detached start as the last fallback. While a run is active, the supervisor also holds an idle-sleep assertion (`caffeinate` on macOS, `systemd-inhibit` on Linux, `SetThreadExecutionState` on Windows), so limit retries happen on time. A sleep that you start (lid close, sleep command) still stops the run until the machine wakes. `doctor --json` shows the launch method and the sleep guard of each active session, and `AP probe host-lifetime` checks what survives the end of a chat. |
| A Codex session is resumed | ralphex resumes a Codex session through `codex_command` as `exec <options> resume <id> -`, so the wrapper must pass every argument on. The generated wrapper does. `doctor` lists an older generated wrapper (`AP upgrade-wrapper` writes it again and keeps its doc lists) and warns about a hand-written wrapper that may drop arguments. `AP probe codex-resume` checks with the real `codex` and `agrouter` that a resume keeps the session; it needs a classifier key and Codex quota. |
| Run finished | Autopilot pushes the run branch and opens a pull request into the branch the run started from (for example `master` for a worktree run planned on `master`), or into the default branch when that branch is not on the remote. A `done` run opens a ready pull request. So does a stopped run with all tasks committed, no changed tracked file and finished (or skipped) reviews. Every other run opens a draft with the reasons. An open pull request is reused; a reused draft of a single plan stays a draft, so mark it ready on the host. It needs `gh` or `glab`; without them it pushes only. No config changes this: tell the chat "push only", "keep it local" or "open a draft" during the flow. |
| Flow ends (any outcome) | A short report in two main parts: first every decision made without you (with why and how to change it), then the goal and what was done: a short summary with links to the code, then an explanation with diagrams. An epic adds the "Epic" line (file, integration branch, final pull request) and the "Stories" table with each story's tasks; every flow lists the backlog items added and who answered each relayed question. A flow that ends at triage or at the epic gets a report too. Open items follow only when you must act. Saved next to the session state. |

In hosts that notify on background commands (Claude Code) the monitor runs
in the background, so you can keep chatting during a run; elsewhere it runs
in the foreground with commentary updates (see the table under Install).
The conductor does the work in each host, so a host with no subagents needs
no other path.

### After a Kill

The state on disk survives a kill (a reboot, a power loss, a closed
terminal). A new chat or the watchdog continues from it:

```
kill ─► work of a flow? ─ yes ─► AP flow recover --flow <flow> ─► one action for each lost part
                        └ no ──► a lost session: AP resume <session>
                                 a stopped command: the same command again
```
**Note:** `flow recover` only reads the state. It finds each lost session,
conductor and command, and says what continues it. The watchdog starts a lost
conductor again.

A session is lost when its supervisor is dead but the session did not end.
`AP resume` then also restores the state of the lost supervisor:

| State | After the resume |
|---|---|
| A usage-limit wait | A retry time in the future stays: the supervisor waits only the rest. When the time has passed, the runner starts at once. A limit that ralphex handles restores only the record. |
| A queued "stop after this task" | It still stops the run at the next task end or review round end. |
| An open question | In a flow, it stays open with the same id and timer. An answer that you give in between is kept. It goes to the runner only when the runner asks the same question again. Outside a flow, the new runner asks again with a new id and a new timer. |
| A wait for the network | It goes on with its start time. When the network is on, the runner starts at once. |
| The restart counters | They go on. |

**Note:** a session that ended as `stopped` or `failed` restores nothing.
It resumes with new counters, no queued stop and no wait.

A resume changes no file of the run folder first: no commit, no rebase and
no plan edit. When a change must come first, autopilot says
`exact resume lost: <reason>`. For ticked work with no commit, it asks you
to commit or discard that work. One exception: `AP resume` puts the safety
rules into a plan of an earlier run that has none, and says so. The full
rules are in
[recovery.md](skills/autopilot/references/recovery.md).

### The Session Resume

With ralphex.windows v1.7.0-windows.6 or newer, a restarted run continues
the agent session of the step that stopped. The agent does not repeat its
research. An older runner repeats that step. Finished tasks stay finished in
each version.

| Path | How ralphex resumes the session |
|---|---|
| Claude | `claude ... --resume <id>`. With the router, `--resume` goes after the `--` of `agrouter exec claude ... --`. |
| Codex | `<codex_command> exec <options> resume <id> -`. A wrapper must pass every argument on, as the generated wrapper does. |

ralphex resumes only when its inputs are the same. Autopilot keeps them the
same: the plan path, the folder, the branch, the executor, the command,
HEAD, the plan content, the base ref and the base commit (the merge base of
the base ref and HEAD). So before a restart it makes no commit and no plan
edit, and it does no fetch, pull, rebase or merge of the base.

| What loses the resume | Note |
|---|---|
| Another executor or command, for example `-- --codex` at a limit | The run logs `session not resumable: executor changed`. |
| A plan edit | Ticked boxes do not count. `AP resume` adds the safety rules to an old plan that has none, and logs `exact resume lost: the plan got the safety rules`. |
| A new HEAD | For example a commit in the run folder. |
| Another base ref or base commit | |
| An account switch to another profile | Only when `AP resume` cannot copy the session files to the new profile ("After an Account Change"). |
| Another external review tool, for example `--external-review-tool=none` | ralphex does not reuse the finished external review and the phases after it. |

`AP doctor --json` shows `cli.session_resume` (`yes`, `no` or `unknown`) and
warns about each setting that breaks the resume.

### The Watchdog

A run can lose its supervisor while no chat is there to see it. The watchdog
then resumes the run. It is a small process on your machine. It calls no model
and spends no tokens. It works the same in Claude Code, in Codex and in every
other host: it needs no hook and no tool of the host.

```
you start work ─► the watchdog starts ─► one check each 2 minutes ─► lost run? ─► AP resume
                                                 │
                                                 └─ no work for 30 minutes ─► it ends
```
**Note:** you do not start it yourself. Each flow, run and planning session
starts the watchdog when none runs.

| Situation | Behavior |
|---|---|
| A supervisor dies | The next check resumes the session: the same flow, the same step. The chat shows `↻ The watchdog restarted the lost session ...`. |
| The lost run waits for a usage limit | The watchdog waits until 2 minutes after the reset. |
| You stopped the run or the flow, or the flow is `done` or finished | The watchdog leaves it alone. |
| The folder or a branch of the run is gone, or the folder is on another branch | It starts nothing. You get one wake line or notification. |
| 3 restarts with no progress | The session becomes `failed`, and you get one wake line or notification. |
| The plugin is updated | The next session start replaces the older watchdog. The runs continue. |
| The watchdog does not have a login variable of the run, or has another value | It starts nothing. You get one wake line or notification. |

A user job does not have the variables of your shell. The driver records the
names and a short hash of each value, never a value, of the login and provider
variables of a run, for example `ANTHROPIC_API_KEY`, `ANTHROPIC_BASE_URL` or
`CLAUDE_CODE_USE_BEDROCK`.
It records the kept `CLAUDE_CODE_*` settings too, for example
`CLAUDE_CODE_MAX_OUTPUT_TOKENS`. When the watchdog does not have one of them,
or has another value, it does not restart the run. Run `AP resume <session>` from your shell then.

A user job keeps the watchdog alive. It needs no admin right.

| System | Job | After a kill | After a reboot |
|---|---|---|---|
| macOS | a LaunchAgent `autopilot-watchdog-<hash>` in `~/Library/LaunchAgents` | starts again | starts at your login |
| Linux | a `systemd --user` unit with the same name | starts again | starts at your login |
| Windows | a task with the same name in the Task Scheduler, with no console window | starts again in 5 minutes | starts at your login |
| Other, or the system refuses the job | a detached process | stays off | stays off |

**Note:** where the watchdog stays off, the next session start or `flow next`
starts it. macOS
can tell you that a new background item was added.

| Command | Purpose |
|---|---|
| `AP watchdog status` | Does it run, when was its last check, which sessions does it look after |
| `AP watchdog stop` | End the watchdog and remove its job. Your runs continue. No wake line of the watchdog comes until the next session start, `flow start`, `flow next` or wake-up starts it again. |

Before you uninstall the plugin, run `AP watchdog stop`. Otherwise the job file
can stay on your machine.

The watchdog also wakes the chat of a flow that hit a usage limit:

```
limit with a known reset ─► reset + 2 minutes ─► wake line ─► again each 30 minutes, 3 times at most
```
**Note:** the lines stop when a chat takes the flow. Before the reset, only a
question or an end of the run sends you a line. A stalled run does too.

The chat arms its own wake-up too. `AP flow next` prints the exact
`AP flow wake ... --at <time>` command, and the chat then sets the wake tool of
its host (Claude Code: `CronCreate`). In Codex and in other hosts with no such
tool, the watchdog line above wakes the chat. At that time the chat runs
`AP flow wake --flow <flow> --fire`. It checks the account and the quota. It
then records the new reset or prints the plan of `flow recover`, and the chat
does each item of it. The conductor goes on by itself. For a reset more than
6 hours away, the chat asks you first.

For the other wake lines, see "Sleep and Network Loss" below and "Waking the
Chat" in [control.md](skills/autopilot/references/control.md).

### Sleep and Network Loss

After a sleep of the laptop, the network can be off for a time. A run, the
conductor or the chat can then end with a network error. Autopilot waits for the network
and goes on by itself, with no model call and no setting.

```
network off ─┬─► the run ─────► the supervisor waits ─► same step, no restart used
             ├─► the CI wait ─► flow next waits ──────► next lookup
             └─► the chat ────► the watchdog waits ───► wake line ─► the chat goes on
```
**Note:** each line is one part that the loss can stop, and who waits for it.

| Situation | Behavior |
|---|---|
| A run cannot reach Claude or Codex | It waits and tries again: after 30 seconds, then with pauses of up to 5 minutes. You get one line at the start and one when the work goes on. After 24 hours with no progress the run is `failed`: `AP resume <session>` continues it. |
| The CI checks of a pull request cannot be read | The lookup goes on when the network is back. |
| The conductor cannot reach the network | A later pass tries the step again. The watchdog starts a dead conductor again. |
| The chat ends, and nothing of the flow runs (the idle wake-up) | After 10 minutes the watchdog sends a wake line, then 3 more, 30 minutes apart. The time while the machine sleeps does not count, and the network must be on. The cause does not matter: a lost network, an API error or a closed window. |
| The flow gets no idle wake-up | It is stopped, `done` or reported, it had no activity for 24 hours, or it waits for you or for a usage limit. |

The network check opens one connection: to the API, for CI to the Git host, or to
your proxy. It sends no data. "Sleep and Network Loss" in
[recovery.md](skills/autopilot/references/recovery.md) has the details.

### After an Account Change

```
you change the account ─► AP flow next (or AP next) ─► stop each run on the old account
                                                        ─► resume it on the new account
                                                        ─► ACCOUNT CHANGED in the chat
```
**Note:** the watch call of the chat finds the change and moves the runs. When no
watch call runs, the watchdog moves a live run. Each run restarts with the same
runner command.

When the new account has another folder, `AP resume` first copies the
conversation files of the run folder to it. So the runner continues the same
conversation. This also copies your own chats of that folder that changed since
the run started. It copies conversation files only, and it never overwrites or
deletes a file. When it cannot, the report says `exact resume lost: session not
on the new account (<reason>)`. You need to do nothing: the runner goes on, in a
new conversation or in an older one. To check your two profiles by hand, use
`AP probe account-resume` ([recovery.md](skills/autopilot/references/recovery.md)).

| Run or question | After the change |
|---|---|
| A run, plan or review on the old account | It moves, also when it waits on a limit of the old account. |
| A run with ticked work and no commit | It moves after you commit that work. |
| A run that failed on a long limit | It does not move by itself: `AP resume <session>` starts it on the new account. |
| A run on a separate runner account | It stays there. |
| An open question | The chat shows it again (`REPLAY`) with the same id and deadline. |

Autopilot tells two logins in one folder apart by a short hash of the Claude
account id. It never stores the id, the email or a token. The report has one
line for each change. Autopilot does not detect a new Codex login in the same
`CODEX_HOME`, or a change of a token, an API key or a cloud provider. After such
a Codex login, run `AP stop <session>`, then `AP resume <session>`.

### How Questions Are Shown

Each critical question has a response time, so you may be away when it
comes. A blocking dialog would stop the chat and the timer, and you might
not see it. So autopilot shows every timed question as plain text and ends
the turn. The rule is in "Showing a Question" in
[hosts.md](skills/autopilot/references/hosts.md).

```
chat ──► AP question shown <qid> --nudge ──► timer starts, driver prints the text
chat ──► push notification (PushNotification, or AP notify)
chat ──► the text, as the last part of the last message ──► the turn ends
you  ──► reply in the chat ──► AP question answer <qid> --reply "2" ──► next question
```
**Note:** the driver starts the timer and gives the exact text. The chat sends
the push notification, writes the text last and ends the turn. Nothing
follows the question. A reply goes back through `--reply`: the driver reads
a number, an option or a known word (`accept`, `yes`, `wait`, `never`). It
refuses any other reply to a choice and prints the form again.

| Situation | What you see |
|---|---|
| No reply by the reminder time | The whole question again (`REPOST`), with a new push notification. |
| No reply by the deadline | The recommended answer is taken and the closed line shows it. |
| The chat was idle | A typed wake line (or a desktop notice) wakes it at the reminder time and at the deadline. |
| The chat got a question but did not show it | `flow next` gives it again with the mark `NOT SHOWN`. The chat shows it, and the timer starts then. |
| No chat watches the flow | The conductor starts the timer of the head question and sends a desktop notice. At the deadline the flow takes the recommended answer. A question with no recommendation waits for you. A chat that comes later shows the question with the time that is left. |
| A session or the conductor waits for your answer | `waiting for you: <qid>` in the flow line and on its update lines. |
| An agent answers a critical question you never saw | The driver warns and writes the reason in the decision log. |

An update line or a flow event never replaces a question: while one is
open, each reply of the chat ends with an "Open question" block.

### Hooks

The plugin ships `UserPromptSubmit` and `Stop` hooks (`hooks/hooks.json`,
the schema Claude Code and Codex share). They print nothing unless a run in
the repository has no chat watching it, lost its supervisor and needs a
resume, or ended without a report. Then they
tell the chat, and keep the chat that started the run from ending its turn
without a watcher. The `Stop` hook also holds that chat back once when an
update line (with the model, effort and who chose them) that `AP next` gave
it is not in the last message of the turn: only that message stays in the
chat history. For an active flow, both hooks direct the chat to `AP flow
next --flow <flow>`, also before any runner session exists (in triage or
at the epic), so a new chat can continue the flow. Codex runs them after
you trust them in its hook review. Hosts without hooks still get the typed
wake line. The prompt hook also records the account of the chat for each flow,
and each run with no flow, that the chat owns in any repository: the folders and
a short hash of the login, never a token. It writes only when the account
changes. Then it also tells the chat which command moves the runs
(`ACCOUNT CHANGED`). See
[control.md](skills/autopilot/references/control.md) and "Which Account Is
Limited" in [limits.md](skills/autopilot/references/limits.md).

Session state lives in `~/.local/state/autopilot/` (`%LOCALAPPDATA%\autopilot`
on Windows; `AUTOPILOT_STATE_DIR` overrides), outside the repository. Each
flow has a folder `flows/<flow>/` there with `flow.json`, the question queue
and the leases. All worktrees of a repository share one state root. A copy
of the flow and session records is in `<git common dir>/autopilot-mirror/`
(see "Lost State" above).
An unfinished multi-step command keeps a journal in an `ops/` folder
(`flows/<flow>/ops/`, `sessions/<id>/ops/` or `ops/`). Do not remove these
files: the same command reads them when you run it again.

### Driver Commands

`AP` is `python3 skills/autopilot/scripts/autopilot.py`. Version 2 adds
these commands to the v1 set (`plan`, `run`, `next`, `answer`, `publish`,
`report`, ...); [driver.md](skills/autopilot/references/driver.md) has
every flag.

| Command | Purpose |
|---|---|
| `flow start`, `flow kind`, `flow status`, `flow list`, `flow stop` | Start a flow (in triage without `--kind`), record the triage result, show the state for a new chat, find the flows of a repository, stop a whole flow |
| `flow publish-choice` | Record that the user wants a push only, no push or a draft pull request; `publish` applies it, also after a kill |
| `flow conduct` | The conductor of a flow: it runs each step of an epic and of a SIMPLE flow, and holds its own claim `driver`. `flow kind` and `flow start --kind` start it in the background, and the watchdog starts it again after a kill. Run it by hand only when `flow recover` says so |
| `flow next` | The chat's watch call for the whole flow |
| `flow claim`, `flow release` | Legacy: record the claim of a chat worker, and end it. No flow needs them: the conductor holds its own claim `driver` and releases it itself. The backlog item `20261211-autopilot-remove-the-worker-path-code.md` removes them |
| `flow handoff` | Legacy: store a wait record on the claim of a chat worker. No flow needs it: the conductor waits for its sessions, its questions and the CI checks itself. The backlog item `20261211-autopilot-remove-the-worker-path-code.md` removes it |
| `flow wake` | Record when the chat of a limited flow must wake (`--at`), or fire that wake-up: account check, quota probe, then the new reset or the `flow recover` plan (`--fire`) |
| `flow cleanup` | Remove the run worktree and branches of a SIMPLE flow after the merge of its pull request |
| `flow done` | Make a flow `done` by hand, for example one that ended with no publish |
| `mark-reported --flow` | The final report is written: the hooks ask for it no more |
| `flow rebuild` | Bring a lost flow back: from the state mirror, else an epic flow from its Git branches |
| `flow recover` | What continues a flow after a kill: one action (`finish-op`, `watch`, `resume`, `continue` or `blocked`; `new-worker` only for a flow with no conductor record) and a brief for each lost part. A part that its conductor runs gets no item. It changes nothing |
| `resume` | Start a stopped, failed or lost session again, a run or a plan session |
| `watchdog status`, `watchdog stop` | Show the watchdog that resumes lost sessions, or end it and remove its user job |
| `question add`, `shown`, `answer`, `wait`, `extend`, `list` | The question queue of a flow: one question at a time, with a timer that starts when the question is shown. `shown` prints the text to show (`--notify` sends a notice, `--nudge` wakes an idle chat); `answer --reply` reads your free reply |
| `notify` | Send a desktop notification (`sent`, `no-tool` or `failed`; exit code 0 only when sent) |
| `probe account-resume` | A manual check that a session resumes under another account folder. It makes two model calls |
| `change add`, `change list`, `change show` | Record a change request for one story or for each story that is not merged, list the requests of a flow, show one request with its text. The conductor applies each request at the next safe point, or refuses it with a reason (for example `run-finished`). A change stays `recorded` (open) when the conductor ends first, for example for a failed or blocked story; `change show` gives the state |
| `decide start`, `decide wait`, `decide show` | Debug commands of the decision model: start one for an event of a flow, wait for its end, show its record. The driver starts the decision models of a flow itself |
| `design create`, `design review`, `design check`, `design start`, `design worktree`, `design step`, `design merge`, `design publish` | Start the runner's design creation of a task or its review of an epic file, check an epic, make `epic/<slug>`, reserve a story and its worktree, change a story state, merge a finished story, open the final pull request and move the finished epic to `docs/designs/completed/` |
| `layout [--create]` | Show the docs folders, or make the missing ones |
| `tools`, `classifier`, `notifications`, `setup-check`, `config-changes` | The file work and the checks of [Setup](#setup): check the tools, write the classifier lines, set up ralphex notifications, check the setup by use, and handle the changed settings of a new version. They print no secret |
| `backlog add`, `backlog list` | Write a backlog item, list the items |
| `account`, `quota-probe` | Show the account of this environment (the Claude folder, the Codex home, the Orca profile and a short hash of the Claude login, never a token). Ask if that account is free or limited until a reset time: the probe reads the limit episode and the CLI's own record on disk first, and makes one cheap `claude -p` call (at most once in 10 minutes) only when nothing else answers |

A limit belongs to an account. Use a separate account for the chat and for
the runner, so a limit of one does not stop the other. In long runs, a runner
on the other agent does the same: Codex under a Claude chat, Claude under a
Codex chat. Setup shows this advice at its end and writes no config key for
it. See "Which Account Is Limited" in
[limits.md](skills/autopilot/references/limits.md).

### Code Layout

`scripts/autopilot.py` is a thin entry file. The code lives in the package
`scripts/autopilot_driver/` beside it, in modules of 600 lines or fewer
(a test checks the limit, Python 3.9 syntax and standard-library imports).

| Modules | Concern |
|---|---|
| `common`, `readers`, `mirror`, `procinfo`, `journal`, `patterns`, `timing`, `limits`, `ini` | constants, processes, Git, locks, durable writes; the readers of state files; the state mirror; process start tokens and command lines; step journals of multi-step operations (kill safety); runner output patterns; response times; usage limits; INI configs |
| `templates`, `configfile`, `docsconfig`, `updates`, `capabilities`, `doctor` | setup: config templates, atomic writes of config files, routing docs and the wrapper (`set-docs`, `upgrade-wrapper`), tool versions, host capabilities, `doctor` |
| `setupcli`, `userconfig`, `classifier`, `notify`, `findcli`, `toolcheck`, `tools`, `gate`, `setupcheck`, `routecheck` | the setup commands: the global configs, the classifier key lines, ralphex notifications, the runner lookup, the tool checks, the gate for new work, the final check and its paid router decision |
| `templaterecord`, `configvalid`, `configchanges`, `configwrite` | the questions after a new version: the record of the config templates, the validity check, the open changes and the write of one change |
| `plancheck`, `sessions`, `launchlog`, `designsession`, `plancmd`, `runcmd`, `place`, `uncommitted`, `worktree`, `remotes`, `publish`, `readiness`, `control`, `resumematch` | plans and runs: `check-plan`, session start and its log lines, `plan` (`--step`) and `plan-review`, `run` (`--step`, `--new-worktree`), design sessions, branch and worktree names, changed files, remote URLs and hosts, push and pull request, the reasons for a draft, stop and resume, the checks of the session resume |
| `events`, `watch`, `answers`, `delivery`, `wake`, `hooks`, `report`, `routerlog` | watching: update lines, `next`, answers, the delivery of a queue answer, wake lines, hooks, the final report, agrouter log lines per session |
| `layout`, `backlog`, `design`, `flows`, `flowcmd`, `flowwatch`, `flowtext`, `flowdone`, `recover`, `recoverchat`, `recoverbrief`, `recovertext`, `questions`, `steps`, `designstart`, `epicmerge`, `designmove`, `cleanup`, `rebuild`, `gitlock`, `routing`, `conductrec`, `conductrules`, `conductlease`, `epicexplain`, `conductprompt`, `conductstory`, `conductend`, `conductasks`, `conductci`, `conductpr`, `conductpush`, `conductfix`, `conductfail`, `conductheal`, `conductlaunch`, `conductor`, `conductsimple`, `simpledecide`, `simplestory`, `simpleexplain`, `changes`, `changecli`, `changeapply`, `changerun`, `changeresume`, `changecheck` | version 2: docs layout, backlog items, epics, flow state, flow commands, `flow next`, the end of a flow, `flow recover`, the question queue, stories in Git, `design start`, `design merge`, the move of a finished epic, the clean-up of merged work, `flow rebuild`, the Git locks of a flow, the model of a decision model start, the record of the conductor that runs the design step, the rules of the user for the conductor, the claim and the leases of the conductor, the explanation of an epic for its design-review question, the prompts of the design session and of a story plan session that the conductor handles, the story stages of the conductor (worktree, plan, run), the end stages and the end rule of the stories, the CI wait of a story, the text of the epic pull request, the fix cycle of failed checks and of a merge conflict, the failed runs of the story stages, the repairs of the story stages after a kill, the detached start of the conductor, the conductor process (`flow conduct`), its passes over a SIMPLE flow, the implement question of that flow and its answers, the virtual story of that flow, its texts for the user (the plan explanation, the decide question, the pull request body), the record of the change requests, the commands `change add`, `change list` and `change show`, the router that gives each open change its path, the batch that stops a run and puts its changes into the plan, the resume of that run, the checks of the revised plan |
| `account`, `chataccount`, `quota`, `quotadisk` | the account record of a session, a limit episode and the chat of a flow, and `quota-probe` (see "Which Account Is Limited" in [limits.md](skills/autopilot/references/limits.md)) |
| `acctswitch`, `switchreport`, `sessioncarry` | the account switch: move the sessions to the new account of the chat, the `ACCOUNT CHANGED` text, and the copy of the conversation files in `resume` |
| `hostenv`, `jobs`, `sleepguard`, `probe`, `proberesume`, `probeaccount` | the supervisor outside the chat: the clean environment, the user job and its fallback, the sleep assertion, and the checks `probe host-lifetime`, `probe codex-resume` and `probe account-resume` |
| `guard`, `watchdog`, `watchdogjob`, `conductwatch` | the watchdog: the guard record and the progress of a session, the checks and restarts, the user job on each system, the restart of a lost conductor |
| `wakeplan`, `wakecmd`, `waitcli`, `idlewake` | the wake-up at a limit reset: the wake record of a flow, `flow wake` and its parser; the wake-up of an idle flow |
| `grouped`, `handoff`, `ciwait`, `loginwait`, `netwait` | less model use and the waits: held updates, the handoff of a wait, the CI checks, the login status and its question, the network error of a CLI and the network check |
| `decide`, `decideroute`, `decidebrief`, `decidecheck`, `decidejob`, `decidelaunch`, `decidecli` | the decision model: the start, the brief that routes a start (`decidebrief`), the route of each start (`decideroute`), the retry and the driver question, the checks of each outcome against the real state, the event table, the limits, the job file and its secret check, the strict reader of the result file; the launch and resume rules of a session of kind `decide`; the debug commands `decide start`, `decide wait` and `decide show` |
| `qshow`, `qnudge`, `qextend`, `waiting` | showing a question: the plain-text form and the reply reader, the notification and the nudge process, `extend` of a held prompt, the sessions that wait for you |
| `supervisor/` | the detached supervisor: `core`, `scan`, `limits`, `prompts`, `progress`, `attention`, `survive`, `restore` (the state of a lost supervisor), `login` (the pause on an expired login), `network` (the wait for a lost network), `decision` (the one attempt of a decision model) |
| `cli` | the argparse parser and `main` |

The full module table and the import order are in "Code Layout" in
[driver.md](skills/autopilot/references/driver.md).

## Setup

Start setup in the form of your host:

| Host | Start setup |
|---|---|
| Claude Code | `/autopilot:autopilot-setup` |
| Codex | `$autopilot-setup` |
| Other hosts | "use the autopilot-setup skill" |

Setup always checks first. Then it follows one of three paths:

```
check ─┬─ new ──────► classifier ─► tools ─► config ─► key ─► notifications ─┐
       ├─ ready ────► start (default), or update something ──────────────────┤
       └─ problems ─► fix them (recommended), or update something ───────────┤
                      original request ◄─ final check ◄─ anything else? ◄───┘
```
**Note:** setup changes nothing that works unless you pick it. It keeps your
first request and continues with it after the final check.

1. **Check** — installed and latest versions, configs, key and logins. The
   chat reads the repository and lists the tools that its build, tests and
   linters use, in any language, with the file where it found each need.
2. **Classifier** — TypeSafe (recommended), OpenAI, or "No router" (Claude
   Code or Codex runs directly with fixed models: no agrouter and no key).
3. **Tools** — one table of three groups: autopilot (`ralphex.windows`,
   `agrouter`, Git, Python), agents and publishing (`claude` or `codex`, `gh`
   or `glab`) and this repository. Setup asks before each install. When it
   cannot install a tool, it shows you the commands, waits for "done" and
   checks again. When Codex does reviews or the work, setup also checks that
   its sandbox starts.

   `ralphex.windows` and `agrouter` install the native way of the operating
   system: the Homebrew cask on macOS, the `.deb` or `.rpm` release package on
   Linux, the PowerShell installer on Windows (run with `pwsh` first, else
   `powershell.exe` without `PSModulePath`; the install script as a fallback).
   No Go is needed; an old `go install` copy is replaced.
4. **Repository config** — executor (Claude Code or Codex), model selection
   (full routing, pinned model with routed effort, fixed models, or no
   router), project docs for routing, external review and limit waiting.
   The plan review and publishing are not settings: you steer them in the
   chat. Setup writes full configs, so a clone works for a user with no
   global config:

   ```
   .ralphex/config                     runner template, routed keys explained
   .ralphex/scripts/codex-agrouter.sh  Codex through agrouter
   .agrouter/config                    router template: classifier provider, Codex quota prefix,
                                       disabled CLIs, long-context limits (TypeSafe with docs)
   .autopilot/config                   autopilot template: response times only
   ```
   **Note:** on Windows the wrapper is `codex-agrouter.cmd` plus
   `codex-agrouter.py`. With "No router" there is no wrapper and no
   `.agrouter/config`. These files are safe to commit; the classifier key
   stays in your global config or environment, and setup refuses to write
   it into the repository. Setup recommends committing them, because
   teammates need them and ralphex will not start on the default branch
   with uncommitted config.

   For TypeSafe with routing docs, setup writes long-context keys into
   `.agrouter/config` (`long_context = true`, `request_tokens = 128000`,
   `bytes_per_token = 2.5`, `timeout = 120s`). Without them, long task
   prompts and plans fail with `request_too_long` and agrouter falls back to
   the CLI defaults. `doctor` and reconfigure mode flag a repository that
   lacks these keys. Your global config keeps the short context for manual
   console use.

   Then setup asks about the response times and offers the docs folders
   (`AP layout --create`, see "Docs Layout" above).
5. **Key** — setup gives the file, the line and the editor command, and waits
   for "done". The key goes into `~/.config/agrouter/config` with user-only
   permissions, never into the repository. Setup does not ask you to paste it
   into the chat. `AGROUTER_CLASSIFIER_API_KEY` is the other way.
6. **Notifications** (optional) — none (default), Telegram, Slack, email, a
   webhook or a custom script. The values go only into your global ralphex
   config. A test message goes out only after a yes.
7. **Final check** — setup uses each part one time, with the `PATH` that a run
   gets:

   | Part | Check |
   |---|---|
   | Tools | each required tool starts |
   | Logins | the agents, the Git remote (a push dry run), `gh` or `glab` |
   | Router | one paid router decision, only after a yes. The yes covers the retries of agrouter |
   | Build | the dependencies and the shortest build or check, one time |

   Setup says "Setup is complete" only when each required item is ready. A
   failure of your project's own code does not block.

On a repository that is already set up, **reconfigure mode** shows every
property with its current value and where it comes from (this repository, your
global config, or built in). It lists issues such as doc drift or missing
long-context keys, and changes only the properties you pick: executor, phase
models, routing docs, router on/off, external review, limits, long-context
routing, routable CLIs, classifier and key, response times (also whether to
ask before each implementation), tool versions and notifications. A missing
`.agrouter/config` or `.autopilot/config` is listed as an issue and offered
first. An older generated Codex wrapper is an issue too
(`AP upgrade-wrapper` fixes it). Then it shows the diff and offers to commit
or undo. Hand-written wrapper scripts are never overwritten without asking.

### The Gate for New Work

The other skills check the setup before new work. New work waits for each
required item:

```
new work ─► required items ready? ─ yes ─► offer the optional items ─► start
                      └─ no ──► setup ─► your steps ─► "done" ─► check again
existing flow, resume, runner restart, conductor, recovery ─► no gate
```
**Note:** only new work waits. Work that exists already never waits.

| Item | Effect on new work |
|---|---|
| `ralphex.windows`, Git, Python, a usable agent with a login; `agrouter` and the classifier key (not with "No router"); a classifier `url`, `api_key` or unknown provider in the repository `.agrouter/config` (it belongs in your own config); the repository configs; the repository tools; a Git login with no prompt (with a remote); a removed or not valid setting; a notification setting that stops ralphex | Waits, with no time limit |
| A newer version, a push right, `gh` or `glab`, the second review model, notifications that are off, a new setting | Offered; you can skip it |
| `epic_runner`: a `ralphex.windows` older than v1.7.0-windows.7, which cannot write an epic | Refuses only an epic (`flow kind <flow> complex`, `flow start --kind complex`), with the upgrade fix, and waits with no time limit. A SIMPLE flow and `AP plan` never wait for it. `setup-check` lists it with `needed_for: "epic"`, and `doctor --json` lists it in `setup_gate.epic` |

The driver also refuses to start new work (`flow start`, or `plan`,
`plan-review`, `design create`, `design review` or `run` with no existing flow) while a quick local item is
open, and names the fix. A repository with a missing repository config now
waits for setup, also when its runs worked without it. A newer
`ralphex.windows` or `agrouter` release gets an offer to upgrade (setup
`tools`), continue, or skip that version. The lookup runs at most once a day.

### After a New Version

A new version of `ralphex.windows`, `agrouter` or autopilot can change its
settings. Setup, or the next start of new work, compares the new config
templates with the ones that you set up last. The same version costs nothing.

| Change | What happens |
|---|---|
| A new setting, a new choice, a changed built-in value | A timed offer, one question for each topic. Without a reply, no file changes |
| A removed or renamed setting, or a value that is not valid | Required: setup shows the fix and asks before it changes the file |

Setup shows the diff before it writes, keeps every other line and asks where a
value goes: this repository or only you. An answered change does not come
back.

### The `PATH` of a Run

New work starts the runner with the `PATH` of the chat, without the folders
that end with a chat session:

| Folder | Belongs to |
|---|---|
| `bin` beside a `session.json` | an older autopilot session |
| below `CODEX_HOME/tmp` (default `~/.codex/tmp`) | one Codex session |
| below `CLAUDE_CONFIG_DIR/plugins` (default `~/.claude/plugins`) | Claude Code plugins |

A tool that is only in such a folder is a problem of the final check, and the
fix names the folder. A flow or a session of an older version keeps its `PATH`
as it was.

## Requirements

| Need | For |
|---|---|
| Python 3.9+, git | the driver |
| `ralphex.windows` or `ralphex` (v1.7.0-windows.6 or newer recommended; an epic needs v1.7.0-windows.7 or newer) | planning and execution; v1.7.0-windows.4 adds the plan review, v1.7.0-windows.5 the review session resume, v1.7.0-windows.6 the session resume after a restart, v1.7.0-windows.7 the design step that an epic needs (an older runner refuses an epic) |
| `agrouter` (v1.0.0+ recommended) + classifier key | model routing (optional: runs work with fixed models too); v1.0.0 names who set each model and effort |
| `claude` and/or `codex` CLI, logged in | the models doing the work |
| [code-explainer](../code-explainer/) (optional) | the style of each report (`explain-summarize`): a short summary with links, then an explanation with diagrams. The reports are the explanation of an epic or a plan, the final report, a setup, failure, recovery, limit, plan check or review report, and "what did it build?". A compact built-in report with the same layout is used without it. The pull request description uses its `summarize` |

## Install

Claude Code:

```bash
claude plugin marketplace add svtlv/cc-stuff
claude plugin install autopilot@svtlv-cc-stuff
claude plugin install code-explainer@svtlv-cc-stuff   # optional, for the reports
```

Codex:

```bash
codex plugin marketplace add svtlv/cc-stuff
codex plugin add autopilot@svtlv-cc-stuff
codex plugin add code-explainer@svtlv-cc-stuff        # optional, for the reports
```

To update to a new version, update the marketplace first, then the plugin.

Claude Code:

```bash
claude plugin marketplace update svtlv-cc-stuff
claude plugin update autopilot@svtlv-cc-stuff
```

Codex:

```bash
codex plugin marketplace upgrade svtlv-cc-stuff
codex plugin add autopilot@svtlv-cc-stuff
```

Codex has no `plugin update` command. The `add` command installs the new
version from the upgraded marketplace.

To start a flow after the install, use the commands of the [Skills](#skills)
table.

Local development: `claude --plugin-dir ./autopilot`.

Autopilot works in any terminal and in any agent host. Orca is optional: it
only adds one more way to wake an idle chat.

Any other agent host that loads `SKILL.md` skills (Gemini CLI, OpenCode,
Cursor, Copilot, ...): copy or symlink the five directories in
`autopilot/skills/` side by side into the host's skills directory (they
reference each other with `../`), plus `code-explainer/skills/*` for the
reports. Invoke them by name ("use the autopilot skill to add caching").

The skills adapt to what the host can do, not to its name:

| Host can... | Then |
|---|---|
| run shell commands (required) | the driver does all terminal work |
| notify when a background command ends (Claude Code) | monitoring runs in the background and you can chat during a run |
| poll an async process (Codex) | monitoring polls inside the turn |
| neither | monitoring loops in the foreground with short waits |
| load skills by name, start subagents | used when present; otherwise files are read directly and work is done inline |
| ask with a question tool | only for a question with no timer (a missing tool, an install, a key, a login), and only when you wrote in the last 5 minutes; every timed question is plain text, so it never blocks the chat (see "How questions are shown") |
| send a push notification (Claude Code: `PushNotification`) | one push for each shown question and each re-post; otherwise `AP notify` shows a desktop notice on macOS and Linux |

Sandboxed shells need full access (network and long-lived processes) for
autopilot commands; session state falls back to `.git/autopilot` (the main
checkout's `.git`, shared by all its worktrees) when the home directory is
not writable. The host and the executor are independent:
a Codex or Gemini host can drive runs executed by Claude Code, and the
other way round. To give another host its own tools, see "Add a New Host" in
[hosts.md](skills/autopilot/references/hosts.md).

## Limitations

- Native Windows scripts use Python (`py -3` or `python`) and the
  `codex-agrouter.cmd` + `.py` wrapper. See the
  [Windows guide](skills/autopilot/references/windows.md). CI runs the driver
  suite on Windows, Linux and macOS; real ralphex/model calls still need an
  integration run.
- A Codex session resume through the generated wrapper is checked with the real
  CLIs on macOS only (codex 0.174.0, agrouter v1.0.2). Run `AP probe
  codex-resume` on another system or after an update of either CLI.
- A resume under another account folder is not yet checked with the real CLIs.
  Run `AP probe account-resume` one time for each CLI.
- After a switch back to an earlier account, the runner resumes the older
  conversation of that account, without the work of the other one.
- Planning runs through the runner's numbered-answer fallback, so the
  planner's questions arrive as plain text, not a fuzzy picker.
- Waking by typing needs a terminal that can be typed into from outside
  (tmux, WezTerm, kitty, iTerm2 or Orca). A flow in an Orca chat gets the line with
  `orca agent send`. In every other terminal you get a desktop notification on macOS
  and Linux, none on Windows. A closed terminal leaves the run going; the
  hooks or the `autopilot-run` skill pick it up in the next chat in the repository.
- The wake-up at a limit reset needs a flow and the reset time of a runner
  limit. A run with no flow, a limit that gives its reset only as text (with no
  record of the CLI on disk), and a limit of the chat alone get no such wake-up.
  The idle wake-up does not know the reset time.
- The wait for a lost network knows fixed error texts of Claude and Codex, which
  are not yet checked with a real network loss. Another text gets the normal
  restarts.
- Restarts rely on the runner resuming from the first unchecked task. A run
  in a new worktree restarts in place in its folder; the folder is kept
  after the run for review, until `AP flow cleanup` removes it after the
  merge (a standalone run or a run with no pull request: `git worktree
  remove <path>`). With a runner older than v1.7.0-windows.6, a restart also
  repeats the interrupted step ("The Session Resume").
