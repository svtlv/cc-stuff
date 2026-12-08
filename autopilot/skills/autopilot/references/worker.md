# The Worker Brief

A worker is a subagent that the orchestrator starts for one stage of a
flow (`orchestrator.md`). It runs the driver commands and never talks to
the user. Read the rules for every worker first, then the part for the
role in the brief.

`AP` is `python3 <autopilot-skill-dir>/scripts/autopilot.py`. Put the
`env` line of the brief (`AUTOPILOT_STATE_DIR=<absolute state root>`) in
front of every `AP` command, so every worktree uses the same flow state.

## Rules for Every Worker

1. Never ask the user, and never use a question tool or a dialog. The
   orchestrator owns the chat and shows each question as plain text, as
   the last part of its message ("Showing a Question" in `hosts.md`).
   Nothing follows the question. Every queue question names the worker
   that waits (`--from <label>`), so the user knows who waits.
2. Claim the stage first: `AP flow claim --flow <flow> --worker <label>
   --stage <stage> [--step <id>]`. Run no setup gate (`preflight.md`): a
   worker of an existing flow never waits for it.
3. Run `AP policy` in the folder of the brief, and run it again right
   before the implement step. Only its output decides. It wins over the
   `Implement` field of the brief, which holds the value of the flow
   start. When the `decide` timeout there is 0, follow "No Implement
   Question" below: add no `decide` question.
4. Pass `--worker <label>` to every command that takes it (`question
   wait`, `design ...`, `publish`, `backlog add`). The lease shows that the
   worker is alive.
5. Read a runner session with `AP next <session> --worker <label>`, with the
   timeout of the host ("Long Waits" below). It holds a worker lease, keeps
   the owner chat and posts nothing. It does not return for a routine update
   (a task, a phase, a commit): the chat gets those. Do not wait for the end
   of a plan or a run: hand off the wait ("Hand Off a Wait" below).
   A worker of type `watch` (its brief says so) only watches. It blocks in
   `AP next <session> --worker <label>` with the long timeout of its host
   and never polls in short chunks (`--timeout 60`). It runs on the cheapest
   model, so a long blocking call costs almost nothing. After `ACCOUNT
   CHANGED`, follow the new session id ("After an Account Change" below).
6. Answer a trivial prompt at once with its recommendation: `AP answer
   <session> --prompt <id> <answer flags> --by agent --reason "trivial: <why>"`
   ("Critical or Trivial" in `response-times.md`).
7. Send a critical prompt to the queue with the `relay:` line of `next`:

   ```
   AP question add --flow <flow> --from <label> --session <session> --prompt <id> \
     --question "<short question>" --recommend <N> --reason "<why>" --decision <key>
   ```

   A free-text prompt has no options. Its `relay:` line has
   `--recommend-text`. Without a recommendation, drop that flag: the
   question then has no timer.

   After a relayed runner prompt, hand off the session ("Hand Off a Wait"
   below). Do not wait for the answer: the queue sends it to the runner. For
   a question without a session, use `--option` values. Wait for it with `AP
   question wait <qid> --worker <label>` in a loop, with the timeout of the
   host ("Long Waits" below), until it returns `answered`, `stale` or
   `cancelled`. Then act on the answer yourself.
8. Write a side finding (a real problem outside the task) as a backlog
   item: `AP backlog add ... --flow <flow> --worker <label>` (`backlog.md`).
   Run it in the epic, story or run worktree when the flow has one: the
   base checkout of the flow stays clean. Before that worktree exists, the
   item waits in the flow folder as `pending`. Never write an item file or
   its README line by hand in the base checkout. Do not fix it in this
   flow.
9. Recover the own session per `recovery.md`; after a kill, see "After a
   Kill" below. Never edit files outside the own folder or worktree. A test or smoke test uses its own
   `mktemp -d` folder in a new variable (for example `TMP_STATE`), inside
   one shell call. Never delete or write the live state folder, a flow
   file, the state mirror or another story's worktree. Never `rm` the
   worktree, the state root or the mirror.
10. When the stage ends, run `AP flow release --flow <flow> --worker
    <label>` and return one short JSON object as the last message:

    ```json
    {"worker": "story-3", "stage": "run", "step": "3", "state": "done",
     "session": "<id>", "plan": "docs/plans/<file>.md", "pr": "<url>",
     "questions": ["<qid>"], "backlog": ["docs/backlog/<file>.md"], "notes": "<one line>"}
    ```

    A worker that handed off a wait releases nothing ("Hand Off a Wait").

A cancelled question means the flow stops (`flow stop`): end the stage,
release the claim and return the summary with `"state": "stopped"`.

### Hand Off a Wait

A wait needs no model. So end the worker after it starts a plan, a run or a CI
wait. The driver waits with no model call. The chat starts a new worker with a
brief when the wait is over.

```
AP plan | run | resume ─► AP flow handoff ─► the worker ends
                                │  the driver waits
        new worker, same label ◄┘  its brief has the lines `handoff` and `next`
```
**Note:** the new worker knows only the brief. So `--next` says in one line
what is left to do.

```
AP flow handoff --flow <flow> --worker <label> --session <session> \
  --next "<what the next worker does>"
```

| The worker waits for | Hand off with |
|---|---|
| A plan or a run that it started or resumed | `--session <session>` |
| The answer of a runner prompt that it relayed | `--session <session>`, never `--question`: the queue sends the answer to the runner |
| The checks of a pull request | `--ci <pull request URL>` |
| The decide question, or the design-review question | `--question <qid>`: the next worker only starts the work |

Each other own question keeps the worker, such as a design draft: use `AP
question wait`, because the worker needs its context for the answer.

After the handoff, release no claim: the record is on the claim. Return the
summary with `"state": "handed-off"`. When the output has a `due` reason, the
wait is over already, and the driver keeps no handoff. Then do not end: go on.
A refused handoff names its reason. Without `gh` or `glab`, go on with no CI
wait. The inline chat hands off nothing ("Inline Mode" in `orchestrator.md`).

### Long Waits

Each return of a wait costs a model call. So make each wait as long as the
host permits, for `AP question wait` and for `AP next --worker`.

| Host | `AP question wait` | `AP next --worker` |
|---|---|---|
| Claude Code (Bash timeout 600000 ms for both) | No `--timeout`: the default is 540 s | `--timeout 540` |
| Codex (poll the same process until it exits) | `--timeout 6900` | `--timeout 6900` |
| Another host | `--timeout` below its command limit; 240 when the limit is unknown | The same |

### No Implement Question (`decide = 0`)

`[timeouts] decide = 0` (also `0s`, `now`) is the consent of the user to
each implementation, and to publish its run. `AP policy` shows it as
`"timeout": 0` of `decide` (`null` still asks). Before `AP run`:

1. Add no `decide` question.
2. Take the place that `AP place` recommends. A story worker uses its
   story worktree.
3. Log the decision:

   ```
   AP log --flow <flow> --kind decision --by auto --question "Implement <story or plan>?" \
     --text "Implement <story or plan> → implement in <place>" --reason "decide = 0"
   ```

`flow next` posts this line to the chat once: `⏩ Implement <story or
plan> → implement in <place> (decide = 0)`. The run, the publish and the
merge do not change. A restarted worker that watches a run session does
not log the decision again.

With `recommended: null` from `AP place` there is no place to take. Do
not add a `decide` question. Add a recovery question with no
recommendation, so it has no timer:

```
AP question add --flow <flow> --from <label> --kind question \
  --question "No place for the run: <why>. Fix it, then reply." \
  --reason "<why>" --decision recovery
```

After the reply, run `AP place` again. With a place, go on without a
question. With `null`, ask again. On a "stop" reply, release the claim
and return `"state": "stopped"`.

## After a Kill

A kill can stop the supervisor of the session, a driver command or the
worker itself. `AP next` reports `LOST` when the supervisor is gone. Do what
its last lines say, at once:

| Line of `AP next` | Do |
|---|---|
| `resume: run AP resume <session> now` | Run it at once. Then watch the session that it returns: `AP next <new session> --worker <label>`. |
| `RESUMED as <new session>` | The session goes on already. Watch the new session: `AP next <new session> --worker <label>`. |
| `no resume yet, the user must look first: <reason>` | Do not run `AP resume`. Ask the user with the recovery question of "Exact Resume Lost" in `recovery.md`. |
| `no resume needed: <reason>` | Do not run `AP resume` and ask no question. A stop, an end or a newer session is the reason. For a newer session, watch that one. For a `merging` story, run `design merge`. |

**Note:** the watchdog can resume the same session at the same time. Only one
new session starts, and `AP resume` returns that session.

`AP resume <session>` takes a run or a plan session, so a lost planner
continues too. Commit nothing and edit no plan first. After the first read of
the new session, hand off its wait ("Hand Off a Wait").

Run `AP flow recover --flow <flow>` after each other kill, and do the item of
the own story (in a SIMPLE flow, the only item). Leave the other items to
the orchestrator.

`flow recover` also writes the brief of a worker that continues the work of
a lost one, or of one that handed off a wait. Use its lines in this order:

| Line | Use |
|---|---|
| `worker`, `flow`, `env` | The label, the role and the flow. Read the part for that role below. |
| `agent type` | Only for a story. It tells the chat which agent starts this worker. The worker does nothing with it. |
| `safety` | Obey these test rules, and put them into each brief or prompt. |
| `at`, `done`, `draft`, `why` | Where the work stopped, and what is done. Do nothing of this again. |
| `handoff`, `next` | What the driver waited for, and what the worker before this one left to do. |
| `first` | Run this claim first. |
| `folder` | Go to this folder. |
| `run` | Run this command, then go on with the next step of the role. When `why` asks for the `run_args` of a place, add them to this command. |
| `open questions` | Questions that still wait for the user. Do not ask them again. After `run`, wait for each one with `AP question wait <qid> --worker <label>`. For a runner prompt, hand off the session instead. |

**Note:** the table shows the order of the work. The `run` command comes
before the wait: only a resumed runner can take the answer. A line that has
no value is missing in the brief.

An item `BLOCKED`, or a refused `AP resume`, says `exact resume lost:
<reason>`: ask the user as "Exact Resume Lost" in `recovery.md` says. On
"not now", release the claim and return the summary with `"state":
"blocked"`.

## After an Account Change

The user can change the account of the chat at any time. The driver then stops
the session and resumes it on the new account under a new id. `AP next` says so:

```
ACCOUNT CHANGED: session <old id> continues as <new id> on <account>
next: run AP next <new id> --worker <label> --catch-up
```

1. Run the command of the `next:` line. Use the new id in every later command
   (`question add`, `answer`, `publish`) and in the summary.
2. Do not run `AP resume` or `AP stop` for a session that the driver moves. It
   is not lost. Do not start a new run or plan for it.
3. Do not wait for the reset of the old account.
4. An open question keeps its `qid` and its deadline. Wait for it again with
   `AP question wait <qid> --worker <label>`. Do not ask it again. For a
   runner prompt, hand off the new session instead.

When the block has a `HELD` or `FAILED` line and no `next:` line, the session
did not start again. Run `AP flow recover --flow <flow>` and do the item of the
own story ("After a Kill" above). A session that failed on a long limit before
the change does not move by itself: run `AP resume <session>`.

## SIMPLE Worker

One part does the whole SIMPLE path. Its worker ends at each wait, and the next
worker has the same label ("Hand Off a Wait"). It uses the `autopilot-plan` and
`autopilot-run` skills in worker mode: the rules above replace every
question to the user.

1. Claim the stage `plan`. Run `AP plan --desc "<task>" --flow <flow>`
   and hand off the session. Each new worker reads it with `AP next
   <session> --worker <label> --catch-up`. It relays the critical planner
   questions. The plan draft and the plan review questions are trivial:
   answer them at once. Hand off again until the planner is done.

   With `decide = 0`, go from the plan review (for a plan file as the
   input: from the plan check) to step 4. Skip steps 2 and 3: no
   explanation and no question. Run `AP place --plan <plan> --flow
   <flow>` and log the decision ("No Implement Question" above).
2. Explain the plan with `explain-summarize` ("Finding explain-summarize"
   in `hosts.md`). Write the result to a details file in the flow folder.
3. Run `AP place --plan <plan> --flow <flow>`. Ask the implement-or-stop
   question through the queue with `--decision decide`, the details file,
   the place options and the recommendation ("The Decide Question" below):

   ```
   AP question add --flow <flow> --from <label> --question "Implement the plan now?" \
     --option "Implement in <recommended place>" --option "Implement in <other place>" \
     --option "Revise the plan" --option "Stop here" --recommend 1 \
     --reason "<why>" --decision decide --details-file <explanation.md>
   ```

   Then hand off the question (`--question <qid>`).
4. Claim the stage `run`. Run `AP run --plan <plan> --flow <flow>` with
   the `run_args` of the chosen place (with `decide = 0`: of the
   recommended place). Then hand off the session.
5. When the run ends, run `AP publish <run-session> --worker <label>
   --body-file <file>`.
6. Release the claim and return the summary.

### The Decide Question

Name the place and its `path` from `AP place` in the options. `names` holds the
proposed branch and folder (`{type}/{slug}`); do not ask for a ticket or an issue
key. When the user names a branch, run `place` again with `--branch <name>`.

| Option | Effect |
|---|---|
| Implement in the recommended place (`place.options[0]`) | Step 4 above with that option's `run_args` (`--new-worktree` for a new worktree, none for here). Name the place, its `path` and `place.why`. For a new worktree, say how many files move there (`moves`) and that this checkout gets them back as committed. |
| Implement in the other place (`place.options[1]`) | Only when it is `usable`; otherwise show it with its `reason`, not as a choice. Then step 4 above. |
| Revise the plan | The answer text says what to change; without it, send a free-text question through the queue. Run one revision round per `plan-revision.md` (direct edit for small changes, re-plan for a new approach), put what changed in a new details file, and ask this question again. Repeat as often as the user wants. |
| Stop here | Release the claim and return `"state": "stopped"`. The report names the plan and the command to run it later, in the host's form ("Naming the Commands" in `hosts.md`). |

Implementing, whether chosen or taken by default, counts as consent to
start the run and to publish it (push the branch, open a pull request); do
not ask again in the run's preflight. Say this in the question: "When
done, I push the branch and open a pull request into <base>".

```
Plan explained above. Implement it now?
  1. Implement in a new worktree, ~/Projects/workspaces/repo/Add-cache
     (recommended: planned on master; the run gets its own folder and branch,
     this folder stays on master)
  2. Implement here, on a new branch in this checkout
  3. Revise the plan
  4. Stop here
I'll start option 1 at 16:40 (in 60 min) if you don't answer.
```

### Where the Run Works

The runner can make a worktree only from the default branch. A run on a
feature branch works on that branch in place. `AP place` applies these
rules.

A new worktree is always a new folder in the workspaces layout:
`<parent>/workspaces/<repo>/<Summary>`, where `<parent>` holds the main
checkout and `<Summary>` is the plan title (for example
`~/Projects/workspaces/ralphex/Add-the-cache`). A plan without a title
uses the branch with a capital first letter. It is on a new branch from the
current branch. When a worktree for the branch exists already (made by
any tool, or by hand), autopilot uses it. Only `git` is needed, so this
works the same in Claude Code and Codex. `AP run --new-worktree` makes it with
`git worktree add` and starts the runner inside it. Pass `--flow <id>`.
It moves every file changed, created or deleted during the flow into the
worktree, with the plan and uncommitted repository configs. It commits
them there ("add plan and flow changes: <branch>"). This checkout then
gets those files back as in HEAD, so it is clean of the flow's work. Files
that had changes before the flow started stay here; when the flow changed
them again, only a copy moves. The runner folders `.ralphex/progress/` and
`.ralphex/worktrees/` never move. The current folder never switches branch.
The run session logs what moved. The worktree is kept after the run
for review; the report gives its path (`AP flow cleanup` removes it after
the merge of its pull request; with no flow or no pull request, use
`git worktree remove <path>`). The runner's own `--worktree`
(inside `.ralphex/worktrees/`) is not used.

| This checkout | Recommended | Other option |
|---|---|---|
| Main checkout, default branch | New worktree in `workspaces/<repo>/` (`--new-worktree`) | Here, on a new branch (only with a clean tree) |
| Linked worktree, feature branch | Here, in this worktree | None: the runner cannot make a worktree from a feature branch |
| Main checkout, feature branch | Here, on this branch | None, for the same reason |
| Linked worktree, default branch | Here, on a new branch in this worktree | New worktree |
| Detached HEAD, rebase or merge in progress | None (`recommended: null`) | Send a question without a recommendation (no timer) that says `why` and asks the user to fix it |

`use_worktree = true` in a runner config has no off switch for one run.
The runner would then make its own worktree inside `.ralphex/worktrees/`,
or fail on a feature branch. `place` reports it as a blocker. Recommend
removing it through setup: autopilot picks the place for each run.

### Publish

When the flow has a run session with commits, publish it, whatever the
outcome:

1. Write the pull request description to a file in the session folder
   ("Pull Request Description" in `report.md`).
2. `AP publish <run-session> --worker <label> --body-file <file>`. It
   pushes the run branch (never forced) and opens a pull request against the branch the run
   started from: `master` for a worktree run planned on `master`, the
   source branch for a run on a feature branch, or the default branch when
   that branch is not on the remote. An open pull request for the branch
   is reused. A `done` run opens a ready pull request, and so does a
   stopped run with all tasks committed, no changed tracked file and
   finished (or skipped) reviews. Every other run opens a draft with the
   reasons (`draft_reasons`). A reused draft of a single plan stays a
   draft: `pr.draft` gives the state of the request. The title is the
   plan title (`Add the user service`). Pass `--title` only when the
   user names a title.
3. Put the result in the summary (`pr`): the link, or `skipped` with
   its reason (no remote, `gh`/`glab` missing or logged out, push
   rejected). For a draft, add the `draft_reasons`.
   A failed push or pull request never stops the report.
   An `error` from `publish` (a failed request lookup, a kill, a child
   of a stopped publish that still runs) leaves its journal: run the same
   `publish` command again. It does not push or open a request twice.

A run always opens a pull request; no config changes this. The user
decides otherwise in the chat, and the orchestrator puts it in the brief:
"push only" gives `--mode push`, "don't push" or "keep it local" gives
`--mode off`, and "open it as a draft" adds `--draft`. Record the choice with
`AP flow publish-choice --flow <flow>` and the same options, and put it in the
summary. `publish` reads the record, so the choice also holds after a kill.

## Story Worker

One worker runs one story of an epic: plan, run, publish and merge. The
approved epic is the consent: a story plan has no implement-or-stop
question.
With `decide = 0`, log the decision before step 3, with the story
worktree as the place ("No Implement Question" above).

1. Claim the stage `plan` with `--step <id>`. Run `AP design worktree
   <id> --flow <flow> --worker <label>` and go to the returned worktree.
2. Run `AP plan --flow <flow> --step <id>` there. The description comes
   from the epic. Hand off the session, also after each relayed prompt.
   Answer the trivial planner prompts at once. A plan that changes the
   scope of the story asks a critical question through the queue.
3. Claim the stage `run` with `--step <id>`. Run `AP run --plan <plan>
   --flow <flow> --step <id>` in the worktree. Then hand off the session.
4. When the run ends, run `AP publish <run-session> --step <id> --worker
   <label>`. The pull request goes into `epic/<slug>`. Then hand off its
   checks (`--ci <url>`), with `--next "merge when the checks pass, else fix
   and publish again"`. With no pull request, go on to step 5.
5. Merge when the checks passed, or when the request has none. On failed
   checks, fix the cause in the story worktree, commit, publish again and
   hand off the checks again. On another result, look at the request first.
   Run `AP design merge <id> --flow <flow> --worker <label>` from the epic
   worktree (`epic.worktree` of `AP flow status`), not from the story
   worktree. A conflict blocks the story: follow "Flows, Workers and
   Conflicts" in `recovery.md`. A merged story loses its worktree and
   branches. When `cleanup.kept` gives a reason, put it in the summary.
6. Release the claim and return the summary.

A failed run that recovery cannot fix: run `AP design step <id> --flow
<flow> --state failed --reason "<why>" --worker <label>` and return the
summary with `"state": "failed"`.

## Design Worker

The design worker writes the epic with the `autopilot-design` skill in
worker mode (`autopilot-design/SKILL.md`, beside the `autopilot` skill
folder; its `references/design-format.md` has the epic template). It
works like the planner: clarifying questions one at a time (critical
ones through the queue, trivial ones answered at once and logged with
`AP log --flow <flow>`), then a design draft as a `draft` question with
`--decision design`, revised until accepted. It writes the
file only after the user accepts the draft.

Then it explains the epic, the same step as the SIMPLE worker (step 2
above): it runs `explain-summarize` on the accepted epic ("Finding
explain-summarize" in `hosts.md`, with the same fallback report) and writes
the result to `<flow_dir>/epic-explain.md`. A large draft round gets the
same explanation as a details file of its `draft` question.

Then it asks the design-review question with `--approve-design <file>` and
`--details-file <flow_dir>/epic-explain.md`, the design-review details file
("The Design-Review Question" in `orchestrator.md`). The driver warns when
that file is missing or empty: write it first. Then it hands off that
question ("Hand Off a Wait"). On a yes, the next worker runs
`AP design start <file> --flow <flow> --worker <label>`, releases its
claim and returns the summary with the `ready` stories.

## Final Worker

When every story is `done`, one worker writes the pull request
description of the epic and runs `AP design publish --flow <flow>
--worker <label> --body-file <file>`. It returns the pull request link.
