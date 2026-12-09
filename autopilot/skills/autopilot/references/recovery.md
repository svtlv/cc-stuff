# Self-Recovery

When a session ends `failed` or `lost`, do not stop at reporting. Diagnose,
fix what is safe to fix, log it, and start again. Ask the user only for what
cannot be done without them (credentials, logins, choices that lose work).

```
lost ───► "After a Kill": AP flow recover or AP resume ─► the same step again

failed ─► classify ─► known fix? ──yes──► apply ─► log ─► start again (same flow) ─┐
                         │                                                          │
                         no ─► diagnose (subagent or inline) ─► safe fix? ─yes─► ───┤
                                                   │                                │
                                                   no ─► stop: report + what is needed
        ◄──────────────── up to 3 recovery rounds per flow ─────────────────────────┘
```
**Note:** the driver already retries crashes, and the runner and driver wait out rate limits on their own (`limits.md`); a limited run is never a failure to recover from, and neither is a router fallback. This
playbook starts where the driver gives up: fatal errors, the restart limit,
or the same error three times.

Recovery works the same in any terminal and in any agent host. Orca is
optional.

Every question of this playbook is timed (`recovery` or `limit`), unless
the table says that only the user can fix it. Show it as plain text with a
push notification, as the last part of the message, and end the turn
("Showing a Question" in `hosts.md`). Never use a blocking dialog. Nothing
follows the question.

## After a Kill

A kill (a closed terminal, a reboot, a power loss) can stop a driver
command, a supervisor, a worker or the chat. The state on disk stays, so
the work continues at the exact step.

```
kill ─► work of a flow? ─ yes ─► AP flow recover --flow <flow> ─► do the one action of each item
                        └ no ──► a lost session: AP resume <session>
                                 a stopped command: the same command again
```
**Note:** `flow recover` finds what the kill stopped and changes nothing.
Work outside a flow (`AP flow list` does not show it) needs only one command.

In a new chat, after "Continue where you left off" or after a wake-up, check
the account first, then the quota ("Check the Account First" in `limits.md`).

| Action of `flow recover` | Do |
|---|---|
| `finish-op` | Run the given command: the one that the kill stopped, with the same arguments. It reads its journal and continues at the first open step. It does not repeat a push, a pull request, a merge or an answer that is already done (`resumed: true` in its output). |
| `watch` | The session still runs. Watch it with the given `AP next` command. |
| `resume` | Run `AP resume <session>`: for a run and for a plan session, and for a lost decision model (kind `decide`, no story part). For a `failed` session, find and fix the cause first ("Known Problems"). |
| `continue`, `new-worker` | The worker, or a new one, runs the given command of the next stage. |
| `blocked` | The user must do a step first ("Exact Resume Lost"). A session that the user stopped waits for "resume". |

The watchdog resumes a lost session too, without the chat ("The Watchdog"
below). Do not wait for it: only one new session starts.

A part whose worker handed off a wait ("The Handoff" in `orchestrator.md`)
gets no `watch`, no `question wait` and no `merge` item while the driver
waits. When the wait is over, its item goes to a new worker under the same
label. A kill loses no wait.

Do not remove an `ops/` file by hand. The file is the journal of a command:
it records the steps that are done. Without it, the next run cannot tell
which steps to skip ("Kill Safety" in `driver.md`).

### What a Resume Restores

`AP resume` starts the same runner again: the same arguments, folder, flow
and story. The arguments and the configs of now give the executor and its
command. Ralphex finds its own place in the plan, and from
v1.7.0-windows.6 it can continue the interrupted agent session ("The
Session Resume" in `limits.md`). A runner that a lost supervisor left behind
is stopped first. For another account folder, `AP resume` first copies the
conversation files ("The Session Files After an Account Change").

A session is lost when its supervisor is dead and its status is not `done`,
`failed` or `stopped`. For a lost session only, the new supervisor also
restores this state:

| State | After the resume |
|---|---|
| Limit wait | The old retry time stays, and the supervisor waits only the rest. When that time has passed, the runner starts at once. When ralphex handles the limit, only the record is restored and ralphex keeps its own wait. |
| Queued stop | A `stop --after-task` still stops the run at the next task end or review round end. |
| Open prompt | In a flow, its queue question keeps its `qid`, its timer and its shown state. An answer in between is kept. It goes to the runner once, when the runner asks the same prompt again. Outside a flow, the new runner asks with a new id and a new timer: answer the new session. |
| Network wait | The start time of the wait stays. The runner starts at once when the network is on. Else the wait goes on. |
| Counters | The restart and attempt counters go on. |

**Note:** each row is one part of the state. A session that ended as
`stopped` or `failed` restores nothing: an old queued stop would end the
new run at once, and so would a spent restart counter.

### Exact Resume Lost

Recovery changes no file of the run folder before a resume: no commit, no
rebase and no plan edit. When a change must come first, the exact resume is
lost, and the text starts with `exact resume lost: <reason>`. `AP resume`
logs that line in the old session; `flow recover` only shows it. Before the
user commits, check that the old runner does not work in the folder now.

One exception: `AP resume` puts the safety rules into a plan of an earlier
run that has none. The new session then logs
`exact resume lost: the plan got the safety rules`.

Do no fetch, pull, rebase or merge of the base before a restart. Ralphex
resumes a session only with the same base ref and base commit (the merge
base of the base ref and HEAD).

| Where | Reason | Step |
|---|---|---|
| The `blocked` action, or an error of `AP resume` | A task has all its boxes ticked but no commit. The runner skips a ticked task, so its work would be lost. | The user commits the ticked work, or discards only the listed files. Autopilot makes no commit for it. |
| The `blocked` action | The folder of the session is gone. | The user makes the folder again (`git worktree add`). |
| The `blocked` action | A lost session that the watchdog guards: a branch of it is gone, or its folder is on another branch. | The user brings the branch back in the folder. If the user wants the change, run `AP resume <session>`. |
| A `failed` session | `restarting would lose the progress on the run branch` | See "Known Problems". The driver logs the line. |
| "Diagnosing Unknown Failures" | The fix changes the plan or the code. | Log the line before the change: `AP log <session> --kind recovery --text "exact resume lost: <reason>" --reason "<the fix>"`. |

One lost line needs no user step: `exact resume lost: session not on the new
account (<reason>)` ("The Session Files After an Account Change"). The resume
is already running. Do nothing, and keep the line for the report.

The `blocked` action also names a journal that cannot be read: show that
file to the user.

For a `blocked` action, write the whole text of the item to a details file
and ask the user. The recommendation changes nothing, so the other stories
go on while the user is away:

```
AP question add --flow <flow> --from <label> --question "<reason> Do the step in the details?" \
  --option "Done: I did the step" --option "Not now: leave it as it is" --recommend 2 \
  --reason "only the user can do this step" --decision recovery --details-file <file>
```

| Answer | Do |
|---|---|
| Done | Run `AP flow recover --flow <flow>` again. |
| Not now (also on no reply) | Change nothing. Put the reason and the step in the report. |

Outside a flow, show the error of `AP resume` in the chat. Run `AP resume
<session>` again when the user says that the step is done.

Two decisions also say that ralphex cannot continue the interrupted agent
session. They block nothing: report them, and ask nothing.

| Decision | When |
|---|---|
| `session not resumable: executor changed` | The executor or its command differ from the session before: a config change, a run flag or the Codex fallback. The reason names both. |
| `exact resume lost: the plan got the safety rules` | `AP resume` put the safety section into a plan of an earlier run. Keep it: the safety rules come first. |

### The Watchdog

The watchdog is a plain process that looks at each session every 2 minutes.
It resumes a lost session with `AP resume`, so a run continues also when no
chat and no worker is alive. It also sends the wake line of a limited flow
("Wake the Chat at the Reset" in `limits.md`) and of a flow that no chat watches
("Sleep and Network Loss" below).

```
lost session ─► is a restart allowed? ── yes ─► limit open? ── no ──► AP resume
                   │          │                     └── yes ─► wait: reset + 2 minutes
                   │          └ the user must look first ─► one wake line, no restart
                   └ no (stopped, finished, replaced) ─► nothing
```
**Note:** the watchdog selects one action for each lost session. It never
starts a session that the user stopped.

It restarts no session in these cases:

| Case | What happens |
|---|---|
| The session, its flow or its story ended or was stopped, or a newer session does its work (with no flow: the same folder, kind and target) | Nothing. This is correct. `AP next` says `no resume needed` with the reason. |
| A login, provider or account variable of the session is missing in the watchdog, or has another value | One wake line. Run `AP resume <session>` from a shell that has the variable. |
| The session is from before the watchdog, and no check saw it live | Nothing. Run `AP resume <session>`. |
| Its folder or a branch of it is gone, or the folder is on another branch | One wake line. `AP next` says `no resume yet` with the reason. Ask the user as in "Exact Resume Lost". |
| `AP resume` refuses, or crashes 3 times | One wake line. The reason is in the decision log of the session. Fix it, then run `AP resume <session>`. |
| 3 watchdog restarts of the work with no progress | The session is `failed` and the chat gets one wake line. See "Known Problems". |

**Note:** each row is one reason why a lost session stays lost. The last two
rows are final: the watchdog does not try that session again.

Progress of a run is a finished task, a new commit or a finished phase.
Progress of a planning session is a finished phase, the plan file, a review
round or an answered question. Progress starts the count again. A resume by
a worker or the user keeps the count and adds nothing to it.

`AP watchdog status` shows whether the watchdog runs, its last check and the
sessions and flows that it looks after. The log is `watchdog/watchdog.log` in the
state folder.

## Sleep and Network Loss

After a sleep of the laptop, the network can be off for a time. A run, a worker
or the chat can then end with a network error, for example `Can't reach the API
server (ENOTFOUND)`. Autopilot waits for the network and goes on by itself.

```
network off ─┬─► the run ────────► the supervisor waits ─────► same step, no restart used
             ├─► the CI wait ────► flow next waits ──────────► next lookup
             ├─► a worker ───────► the chat continues it ────► flow recover
             └─► the chat ───────► the watchdog waits 10 min ► one line ─► flow recover, flow next
```
**Note:** each line is one part that the loss can stop, who waits for it, and how
it goes on.

| What happens | Who continues it | What the user must do |
|---|---|---|
| A run cannot reach its API | The supervisor. It waits up to 24 hours and starts the same step again ("The Lost Network" in `driver.md`) | Nothing. After 24 hours, the run is `failed` with the category `network`: the chat runs `AP resume <session>` when the network is on |
| The CI checks cannot be read | `flow next`. A lookup with no network does not count as an error ("The CI Wait" in `driver.md`) | Nothing |
| A worker subagent ends with a network or API error | The chat, with `AP flow recover --flow <flow>`. It checks the branch, the pull request and CI first ("Restart a Worker" in `orchestrator.md`) | Nothing |
| The chat ends or stops, and a session still runs | The supervisor wakes the chat when the run needs it ("Waking the Chat" in `control.md`) | Nothing. With a notification only: open the chat |
| The chat ends or stops, and nothing of the flow runs | The watchdog. 10 minutes after the machine is awake, with the network on, it sends one line, then 3 more, 30 minutes apart ("The Idle Wake-up" in `driver.md`) | Nothing. With a notification only: open the chat. On Windows in a terminal that cannot be typed into: write "continue" |
| No chat came after the 4 lines, or the flow had no activity for 24 hours | Nobody | Write "continue" in the chat, or run `AP flow recover --flow <flow>` in a new one |

On the line `autopilot: reattach to flow <flow> (no chat watches it): ...`, run
`AP flow recover --flow <flow>`, do each item, then run `AP flow next --flow
<flow>`. A usage limit has its own wake-up (`limits.md`).

## After an Account Change

When the account of the chat changes, the driver moves the sessions of the old
account itself ("After an Account Change" in `orchestrator.md`).

- Do not wait for the reset of the old account.
- Do not run `AP stop` or `AP resume` for a session that the driver moves. Run
  `AP flow next --flow <flow>` (no flow: `AP next <session> --catch-up`). It
  completes the move, also after a kill, and stops or resumes nothing twice.
- A session that failed on a long limit does not move by itself. Run
  `AP resume <session>`: it starts on the new account.
- A session on a separate runner account stays there. It is not lost.

`AP flow recover` gives these items after a change:

| Action | Meaning |
|---|---|
| `finish-op` with `AP flow next --flow <flow> --timeout 0` | A session must still move, or a kill stopped the move. The chat runs the command, then `flow recover` again. |
| `blocked` | The session cannot move: ticked work has no commit ("Exact Resume Lost"). |
| `resume` | The session did not start again on the new account. `why` has the reason. |
| `continue` for a worker that `was silent since the account change` | The worker can be alive, or gone with the old account. Send it the brief, or start it again under the same label. |

**Note:** each row is one item. A session that the driver still moves has no
other item.

### The Session Files After an Account Change

A CLI keeps each conversation in the folder of its account. So `AP resume`
copies the conversation files of the run to the new folder before the runner
starts. The account switch, the watchdog and a manual `AP resume` all do this.

```
AP resume ─► same folder ──────► copy nothing
           ├ other folder ─────► copy, log "carried the session files ..."
           └ not possible ─────► log "exact resume lost: session not on the new account (<reason>)"
```
**Note:** the resume goes on in all three cases. A new `/login` in the same
folder is the first case.

| What | Rule |
|---|---|
| Which CLIs | The CLIs that the session uses, and only those whose folder changed |
| Which conversations | Those of the run folder (for a run, also its worktree, also when it is gone), changed since the first session of the resume chain started. Your own chats of that folder are among them |
| Claude files | `<uuid>.jsonl`, `<uuid>/subagents/*` and `<uuid>/tool-results/*` in the project folder |
| Codex files | The `rollout-*.jsonl` files of the run folder |
| Never copied | Settings, login files, `memory/` and links |
| A file that exists | It stays. The carry never moves, overwrites or deletes a file of a profile |

**Note:** each row is one rule of the copy. A copy gets mode 0600.

The lost line needs no user step. The runner does that step of the work again
in a new conversation. For `the new account keeps an older copy`, the runner
resumes that older conversation, without the later work. The line also comes
when the runner prints that a previous session no longer exists, and the last
resume changed the folder of that CLI.

## A Lost State Folder

The driver keeps a copy of each flow and session record in
`<git common dir>/autopilot-mirror/` ("The State Mirror" in `driver.md`).
Run any command of the flow from the repository (`AP flow status`,
`AP flow next`, a worker command). When `flow.json` or `session.json` is
missing, the command restores it first, with the other lost records. A
flow brings its sessions too. `flow status`, `flow next`, `report` and
`design merge` also restore a session folder that is lost alone.

`AP flow list` does not show a flow whose folder is deleted. When you do not
know the flow ID, read the folder names in
`<git common dir>/autopilot-mirror/flows/`.

- A restore adds only the missing files, and a log that is shorter than
  its copy. It never replaces a file that is there.
- It logs one `recovery` decision. `flow next` posts it as one update line.
- Do not copy or delete files in the mirror by hand.

A live run needs no command: its supervisor restores the records itself and
posts one update line ("A Loss Under a Live Run" in `driver.md`). When the
mirror is lost too, the supervisor writes its session records from memory.
The line then says when the flow record is lost.

## A Lost State Folder and Mirror

When the state folder and the mirror are both gone, the Git branches still
hold the flow. Run this in the repository:

```
AP flow rebuild --flow ID [--epic epic/<slug>] [--base B]
```

```
mirror ──yes──► restore it, stop
   │ no
   ▼
epic/<slug> ──► design ──► flow.json ──► one state for each story
```
**Note:** the command uses the mirror when it can. Else it reads the epic
branch, its design and the story branches.

When you do not know the flow ID, read the owner mark of the epic branch:
`git config branch.epic/<slug>.autopilotflow`.

| What | Where it comes from |
|---|---|
| epic branch | the owner mark of the flow, else `--epic` |
| base branch | `--base`, else the branch of the main checkout |
| design | the file in `docs/designs/` or its `completed/` folder with the slug of the branch that the epic changes |
| story `done` | a `Merge story N:` commit of the epic |
| story `running` | a story branch with a plan that has ticked boxes |
| story `planning` | a story branch with no ticked box |
| story `queued` | no story branch |

- It reuses the epic and story worktrees and sets the owner marks. It makes
  only the epic worktree when that one is gone.
- The accepted design is now the committed one. It holds the story table, so
  it differs from the first approved revision.
- It logs one `recovery` decision. `flow next` posts it as one update line.
- Claims, questions and runner sessions do not come back. Claim a new worker
  for each story that is not done. Before `design merge`, run and publish the
  story again: the runner skips the ticked tasks.
- A `running` story takes no `design worktree`. Its new worker claims `run`
  and starts `AP run --plan <plan> --flow <flow> --step <id>` in the story
  worktree. With no worktree, first run `design step <id> --state failed`,
  then `--state queued`, then `design worktree <id>`.
- A SIMPLE flow has no epic branch. Start a new flow for it.

## Known Problems

| Signal in `last_error` / `recent_errors` | Fix | Safe without asking |
|---|---|---|
| `uncommitted changes` / `cannot create branch` | Start again with `--new-worktree` (the new folder ignores the uncommitted files here). Never stash or discard the user's changes. | yes |
| `worktree already exists` | Check that no session runs it (`AP list`). Keep the worktree and change no file in it: no commit and no plan edit. Then follow "After a Kill": `AP flow recover --flow <flow>`, or outside a flow `AP resume <session>` for the run that failed. The driver sees the branch already holds the plan and continues inside that worktree without `--worktree`, so ticked tasks stay ticked. Never remove the worktree to let the runner recreate it: it would copy the unticked source plan over the branch's progress and redo finished tasks. | yes, but not after `exact resume lost:` |
| `holds an unfinished run with other params` / `holds an unfinished run of this plan` | An earlier run of the same command stopped. Run that earlier command again with its old arguments (`params` in the named `ops/` file). Then start the new one. Do not remove the file. | yes |
| `cannot be read: it is kept for a manual check` | Show the named `ops/` file to the user. Do not remove or edit it without asking. | no |
| `of a stopped <kind> still runs` | A child (`git worktree add`, `gh pr create`) of a killed run still works. Wait until that pid ends, then run the same command again. | yes |
| `cannot look up the open pull request` | Check the network and `gh auth status` or `glab auth status`. Then run the same command again: a publish continues after its push. | yes |
| `restarting would lose the progress on the run branch` | `use_worktree = true` is set in a runner config, so the driver cannot resume the branch safely. Ask before changing config: set `use_worktree = false` in `.ralphex/config` (or remove it), then start again with `-- --worktree`. | no |
| `unfinished git operation` (merge, rebase) | Show `git status`. Never abort another person's merge or rebase. | no |
| `not a git repository` / `repository root` | `cd` to `git rev-parse --show-toplevel` and start again. | yes |
| `plan file ... not found` (plan moved to `completed/`) | Look in `<plans_dir>/completed/`. When every task is checked, the run is done: go to the report. | yes |
| `spec_problems` in `doctor`, or Codex rejecting a model (`model ... not found/supported`) under the Codex executor | Phase specs name the other executor's models (often inherited globally). Start again with `-- --plan-model=: --task-model=: --review-model=:` for this run, log it, and recommend the permanent fix in `.ralphex/config` ("Recipe: Codex Executor"). | yes (run flags only) |
| `codex` too old, or `codex login status` not logged in | Needs the user: show the upgrade or login command. A custom `model_provider` skips this check. | no |
| Codex missing or logged out during the external review | Handled by the driver: it restarts the run without the review (`review-skipped`). Report it; offer `codex login` or `external_review_tool = none` for later. | yes (automatic) |
| `unknown flag` / `unknown option` | Remove the offending flag from the extra arguments or the config line it came from; start again. | yes |
| `agrouter: ... config` / exit 2 from the router | `AP config-show` the router configs, fix the key named in the error per `config-recipes.md`. | yes, except the API key |
| `router-fallback` with code `request_too_long` | Not a failure: the run continues on the CLI defaults. Recommend the long-context keys (setup `reconfigure`, property 8) and apply them between tasks, after a `task-done` line ("Router Fallback: request_too_long" in `limits.md`). TypeSafe only. | yes (between tasks) |
| `authentication`, `invalid api key`, classifier `401` | The classifier key is wrong or missing; only the user can fix it (`autopilot-setup key`). To keep going meanwhile, bypass the router for this run only: start again with `-- --claude-command=claude "--claude-args=--dangerously-skip-permissions --output-format stream-json --verbose" --task-model=opus:medium --review-model=opus:medium --external-review-tool=none`. The new command costs the exact resume. Log it as a critical decision and say so in the report. | bypass yes, key no |
| Claude missing or logged out during planning or execution | The driver restarts with Codex when usable and already configured for execution, keeping completed steps (not the interrupted session: `session not resumable: executor changed`). Otherwise a missing `claude` fails the run: fix the reported fallback blocker through setup. A logged-out `claude` pauses the run (next row but one). See `reviews.md`. | yes (compatible fallback); login needs user |
| The runner's plan review fails, times out or trips its read-only guard (`⚠ Plan review:`) | Ralphex ends the review and keeps the plan; planning goes on. Post the line. After a guard warning, check `git status` for files the reviewer changed and tell the user. Offer `AP plan-review <plan>` for one more try. | yes |
| `login` event: a login stopped working | The run is paused and no restart is used. Show the login question or prompt. The user runs the login command and replies. The driver also goes on when the login status gets good ("The Expired Login" in `driver.md`). | pause automatic; login needs user |
| `network` event: a CLI cannot reach its API | Nothing to do. The run waits, uses no restart and goes on by itself when the network is back ("The Lost Network" in `driver.md`). | yes (automatic) |
| Category `network` (no network for 24 hours) | When the network is on, run `AP resume <session>`. Change no plan and no code. | yes |
| `the worktree ... is gone` | Something removed the worktree of the run. Find out what did it. Committed work is on the branch: make the worktree again (`git worktree prune`, `git worktree add <path> <branch>`), then start the same `run` with the same `--flow`. Uncommitted work of the removed folder is lost: say so. | yes |
| `the state folder of the session cannot be written again` | Check the disk space and the rights of the state folder. Then run `AP resume <session>`. | no |
| Category `limit` (reset far away) | Check the account first. After `ACCOUNT CHANGED`, run `AP resume <session>`. Else decide per "Long Limits" in `limits.md`: continue on the other executor, skip the limited external review, or wait for the reset. In a flow, a wait needs an armed wake-up ("Wake the Chat at the Reset" in `limits.md`). | yes, with the `limit` response time |
| `lost` (supervisor died) | Run `AP flow recover --flow <flow>` and do its action, or outside a flow `AP resume <session>`: for a run and for a plan session ("After a Kill"). A worktree run continues in its worktree, as above. | yes, but not after `exact resume lost:` |
| `the watchdog restarted this work 3 times with no progress` | The supervisor or its runner dies again and again at one point. Read the `output.log` that the error names, then "Diagnosing Unknown Failures". After the fix, run `AP resume <session>`. | per fix |
| `exact resume lost: session not on the new account (<reason>)` | No step: the resume runs. Keep the line for the report ("The Session Files After an Account Change"). | yes (nothing to do) |
| Each other `exact resume lost: <reason>` | Change no file. Only the user can do the step ("Exact Resume Lost"). | no |
| Same task fails 3× (validation/tests fail) | Diagnose (below). | per fix |

## Diagnosing Unknown Failures

1. Read the last 120 lines of the session `log`, the failing task in the
   plan, and `git log --oneline -5` / `git status` on the run's branch.
2. When the host has subagents, give one read-only subagent the log path,
   plan path, error lines and branch, and ask for the root cause and the
   smallest fix. Otherwise do it inline.
3. Decide:

| Root cause | Action |
|---|---|
| Environment: missing tool, dependency, service, generated file | Install/generate it when it is a normal project step (package install, codegen) and start again. |
| The plan is wrong or impossible (task contradicts the code) | Edit the plan: reword the task, split it, or mark it blocked with a note. Commit the plan change on the run's branch. |
| A bug the runner keeps failing to fix | Fix it directly with the smallest change, run the validation commands from the plan, commit on the run's branch with a message starting `fix(autopilot):`. |
| Test failing for reasons unrelated to the change | Check it on the base branch in a temporary worktree (`git worktree add <tmp> <base>`, run the test, `git worktree remove <tmp>`). Failing there too means it is pre-existing: note it in the plan's task as a known failure, commit, start again. Passing there means the change broke it: treat it as a bug. |

Make fixes only while no session runs. A fix that changes the plan or the
code needs its `exact resume lost: <reason>` line first ("Exact Resume
Lost"). Then start the run again with the same `--flow`.

## Checking What Survives the End of a Chat

When a supervisor disappears while its chat ends (a `lost` session with no
`stopped` or `failed` event), check what the host ends. The check starts
three dummy processes, so it costs no run.

1. Run `AP probe host-lifetime`. It starts the dummies `inherited` (host
   variables kept), `clean` (clean environment) and `job` (the user job, as
   the supervisor starts) and prints their pids.
2. End the chat, in the way that it ended before: for example close the
   terminal, quit the app or switch the profile in Orca.
3. Run `AP probe host-lifetime --report`. Read which dummies `survived`.
4. Run `AP probe host-lifetime --stop`, so no dummy stays.

| Dummies that survived | Reading |
|---|---|
| `clean` and `job`, not `inherited` | The host ends processes by their session variables. The clean environment is enough. |
| `job` only | The host ends the processes that the chat started. Only the user job survives. |
| none | The host ends every process of the chat, also a user job. Look at the host settings. |
| all | The host is not the cause. Look at machine sleep and at `lost` sessions with another cause. |

The probe is a check and blocks no code: no command reads its result. Tell
the user the result. Autopilot already starts the supervisor as a user job
with a clean environment, so the first two rows need no change. For `none`,
add a backlog item with the host and its version. A `pid reused` or `identity
unknown` line means the probe could not confirm the process: it never signals
such a pid.

## Checking a Resume Under Another Account

The carry rests on one fact: a CLI finds a copied conversation under another
account. `AP probe account-resume` checks it with the real CLI. It is a manual
check for the user. Do not run it in a run or a recovery.

```
AP probe account-resume --from <folder|default> --to <folder|default> [--cli claude|codex]
```

```
session under --from ─► copy its files to --to ─► resume under --to ─► same id?
```
**Note:** the probe works in a temporary folder. Without `--cli` it uses
`claude`.

| Point | What to know |
|---|---|
| Before it | Unset login variables such as `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY` and `CODEX_API_KEY`. They can override the login of both folders. |
| Cost | Two short model calls, one on each account. Claude uses `haiku`. Codex uses the model of its config. |
| Files that stay | The session files of the probe stay in both profiles. The probe deletes none. Each CLI also writes its own records, as for each call. |
| Good result | `ok: true` and `same_session: true`. |
| Other result | `error` says why. When Codex does not find the session, report it: the carry then needs more than the rollout files. |

**Note:** run it one time for Claude and one time for Codex, each with two
profiles that are logged in. No other command reads the result.

## Guardrails

- At most **3 recovery rounds** per flow. After that, stop and report. A
  report of a failure or a recovery has the style of "Reports for the User" in
  `report.md`.
- Never: `git reset --hard`, `git clean`, `git push --force`, deleting
  branches with unmerged commits, discarding or stashing the user's
  uncommitted work, editing the user's global configs without saying so,
  writing secrets.
- Work only on the run's branch or worktree. Never commit fixes to the
  default branch.
- Recovery changes no file of the run folder before the resume of a lost or
  stopped session: no commit, no rebase and no plan edit. It also does no
  fetch, pull or merge of the base. The one exception is the safety rules
  that `AP resume` adds ("Exact Resume Lost").
- Every recovery step is logged before the restart:

```
AP log <session> --kind recovery --text "<what was done>" --reason "<error and why this fix>"
AP log <session> --kind fix --text "<commit sha: what changed>" --reason "<root cause>"
```

- Tell the user in one or two lines what failed, what was done, and that the
  run is starting again.

## Flows, Workers and Conflicts

In a flow with workers (`orchestrator.md`), the worker of a stage does the
recovery of its own session with this playbook. The orchestrator recovers
the workers themselves:

| Problem | Action |
|---|---|
| A worker subagent ends without its JSON summary | Run `AP flow recover --flow <flow>` and do the action of each item ("Restart a Worker" in `orchestrator.md`). Write no brief by hand. |
| `flow next` reports `LOST session` | The supervisor exited. Run `AP flow recover --flow <flow>`: its worker runs `AP resume <session>`, for a run and for a plan session (the story stays on the session). |
| `flow next` reports `NO WORKER` or `QUIET WORKER` | The worker stopped renewing its lease. When its subagent ended, run `AP flow recover --flow <flow>`: it gives the new label and the brief. |
| `flow next` reports `WORKER NEEDED` | A worker handed off a wait, and the wait is over. Run `AP flow recover --flow <flow>` and start the worker of its item. It counts no restart. |
| `flow recover` gives `blocked` | Start no worker. Ask the user ("Exact Resume Lost"). |
| 3 restarts of one stage and story (`flow recover` says so) | Start no new worker. Ask a `recovery` question through the queue ("Showing a Question" in `hosts.md`): retry once more, mark the story failed (`design step <id> --state failed`), or stop the flow (`flow stop`). |
| `design merge` returns `merged: false` with `conflicts` | The story and the stories that need it are `blocked`. The story worker merges `epic/<slug>` into the story branch in its worktree, resolves the files, runs the tests, commits, publishes again (`publish <session> --step <id>`) and runs `design merge` again from the epic worktree. |
| A conflict the worker cannot resolve safely | The worker asks a `recovery` question with the conflicting files in a details file. Never take one side of a conflict without a check. |
| A failed story | Its dependents are `blocked`. A retry queues it again (`design step <id> --state queued`), which also frees them. |

The 3 recovery rounds count per session, and the 3 worker restarts count
per stage and story. Log each restart on the flow: `AP log --flow <flow>
--kind recovery --text "<what>" --reason "<why>"`.
