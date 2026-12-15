# Monitoring a Session

Stay with the session until it ends. Post updates only when something
happened: the driver turns every milestone into one fixed line, and the
chat shows those lines, never a status on a schedule.

## The Loop

```
start ─► AP next ─┬─► NO NEWS ─► post nothing ─────────────────────────┐
                  ├─► update lines ─► post each line as is ────────────┤
                  ├─► PROMPT ─► recommend once, triage, ask or answer ─┤
                  ├─► FAILED/LOST/stalled ─► recover ──────────────────┤
                  └─► DONE/STOPPED ─► final report                     │
           ▲                                                           │
           └───────────────────────────────────────────────────────────┘
```
**Note:** each pass is one `AP next` call. It remembers what it already
reported (`seen.json`), so the chat passes no counter. One prompt wakes the
chat once. "NO NEWS" comes only when the timeout passes.

| Host capability (`hosts.md`) | How to run `next` |
|---|---|
| Background command with completion notice (Claude Code) | Run `AP next <session>` with `run_in_background` and the Bash `timeout` at 7200000 ms. On the notice: read the output, start the next `AP next`, then post the lines as the last message and end the turn. The user can talk in between. |
| Async process polling (Codex) | Start `AP next <session>`, poll that process with long yields until it exits, post the lines, loop. Keep the turn active. |
| Neither (other hosts) | Run `AP next <session> --timeout 60` in the foreground, post the lines between calls, loop. |

Keep exactly one `next` per run: start the next one before posting, never
start a second one beside it, never kill it ("One Watcher" in
`control.md`). A result "a newer watch took over" needs no action.

### The Last Message Stays

The chat history keeps only the last message of a turn. The hosts fold
text written between tool calls into the step view, so a line posted
there disappears when the turn ends. In each wake, do the steps in this
order:

```
notice ─► cat the output ─► other tool calls (checks, answers) ─► start AP next
       ─► last message: the update lines in one text block ─► end the turn
```
**Note:** the update lines come last, after every tool call. No tool call
comes after them, not even a check that the watcher holds the run.

In a host that polls (Codex), the loop keeps the turn active: post the
lines as their own message, and put them again in the last message of the
turn.

### Token Budget

Every wake of the chat reads the whole context again (100 k tokens and
more). Wake it only for news:

- Never pass a short `--timeout` to `next` in a host with completion
  notices. The default (115 min) stays under the 2 h background limit.
- Read the `next` output file with one plain `cat`. Do not parse it with
  scripts: it is short text, not JSON.
- Do not run other background commands (reviews, timers, `sleep`) while a
  prompt is open. The driver owns the auto-answer timer.
- Register a recommendation once per prompt. Do not repeat it with the
  same text.
- `AP wait` still gives the full JSON report for diagnosis. Use it in
  the foreground with `--timeout 1` when the text is not enough.

## Unattended Defaults

Every question gets a recommended answer and a response time from the
policy in `response-times.md` (10 min for planner questions, 30 min for the
draft, 60 min for implement-or-stop, ...). Without a reply in that time,
the recommendation is taken and the work continues to the end. Read
`response-times.md` before the first question.

**Runner prompts** (planner questions, draft review, plan review, prompts during a run)
are timed by the driver, so they fire even when the chat is idle:

1. On a new `waiting` report, pick the recommended answer before asking:
   - question/choice: the option that best fits the task, the codebase and
     the user's earlier answers (read the relevant code briefly when the
     choice depends on it); prefer the simplest option that fully meets the
     task;
   - draft: `accept`, unless reading the draft shows a concrete gap (a
     requirement from the task missing, a wrong file, no tests): then
     `revise` with that gap as feedback;
   - yes/no: the answer that keeps work safe and moving.
2. Register it: `AP recommend <session> --prompt <id> <answer flags>
   --reason "<one line why>"`, with the id from the `PROMPT` line.
   Then triage it ("Critical or Trivial" in `response-times.md`): answer a
   trivial prompt now with `--prompt <id> --by agent --reason "trivial: ..."`,
   post one `⏩` line and skip steps 3–4.
3. For a critical plan or design review, explain and summarize the Markdown before the question.
   Link to the full file ("Reports for the User" in `report.md`).
   Show a critical prompt as **plain text**, so the monitor keeps
   running ("Showing a Question" in `hosts.md`): question, numbered options,
   the recommended one marked, the clock time of the auto-answer from the
   `PROMPT` line ("Asking" in `response-times.md`), and the worker that
   waits. Send a push notification. The text is the last part of the last
   message. Nothing follows it, and the turn ends. Start step 4 first,
   because no tool call can follow the text.
4. Keep `AP next` running in the background: an open prompt wakes the agent
   only once, then `next` blocks until a `reminder`, the reply's effect, or
   an `auto-answered` event. A `reminder` event carries the whole form
   (`text`): show it again as the last part, send `AP notify`, and end the
   turn. A reply → the `answer:` line of that prompt, with its
   `--prompt <id>` (add `--reason` when the user explained); "more time" →
   `AP extend` with the same `--prompt`. An `auto-answered` event → tell the
   user what was chosen and why.
5. Late replies: see `response-times.md`.

Without a registered recommendation the driver falls back to the first
option, accepting the draft, or "no", and logs that as the reason. Prompts
whose policy is `never` (free text, plan choice) wait for the user.

**Agent-level questions** (`decide`, `run_start`, `limit`, `recovery`,
`preflight`) use `AP ask-timer` with the policy key: start it when asking
(`--text` stores the form that the chat showed), `wait` in chunks, `cancel`
on a reply, act on `expired`, and on `reminder` show the whole form again,
send `AP notify` and end the turn ("Three Kinds of Timers" in
`response-times.md`; "Showing a Question" in `hosts.md`). Log the outcome
with `AP log <session> --kind decision ...`.

## Logging Critical Decisions

Everything the final report explains must be in the decision log. The
driver logs runner answers (by user, by auto default, by autopilot) and its
own restarts. Log the rest as it happens. Every agent-level choice taken
on an expired `ask-timer` uses `--by auto` with `--question` (what was
asked), `--waited` (minutes, `waited_min` from `ask-timer`) and `--reason`
(why that option was the recommendation): the report lists these in their
own section.

```
AP log <session> --kind decision --by auto --question "Implement the plan now?" --waited 60 --text "Implement in a new worktree" --reason "plan accepted, 6 tasks, tests included; planned on master"
AP log <session> --kind recovery --text "Kept the worktree as it is, resumed the run" --reason "worktree already exists"
AP log <session> --kind fix --text "a1b2c3d: pin protobuf to 4.x" --reason "codegen broke on 5.x"
```

## Update Formats

Post the update lines of `next` exactly as written, in order, inside one
`text` code block per wake. Task updates have a second line: `Plan:` (a
short phrase for each planned step) on start, `Done:` (the ticked steps
and the files the commit changed) on finish. The same event always reads
the same way, so a run's chat is a clean timeline.

Never rewrite an update line into a sentence. Never shorten it or drop
its model, effort, `how`, steps or `Plan:`/`Done:` line. The Output
Language rules do not apply to these lines: they are driver output, like
an error message. Add no text around the block, except a reply to the
user or a decision. Post the lines also when the same wake runs other
commands, in the last message ("The Last Message Stays"). The `Stop` hook
checks this: a line that is not in the last message blocks the end of the
turn once ("Hooks" in `control.md`). Do not paraphrase `activity`, add "still working"
lines or post the task list again. A sample run:

```
▶ Task 1/13 started: Data model and schema migration · claude-opus-5-5 (xhigh) · chosen by agrouter · steps 0/67
   Plan: add DigestSetup model; add migration 0042; write model tests (+3 more)
✓ Task 1/13 done in 9 min: Data model and schema migration · claude-opus-5-5 (xhigh) · steps 6/67 · 3f2a1c9 Add digest setup model
   Done: add DigestSetup model; add migration 0042; write model tests (+3 more) · 4 files (+212 -3): models.py, 0042_digest.py, test_models.py, admin.py
▶ Task 2/13 started: Seed migration for today's digest · claude-opus-5-5 (xhigh) · chosen by agrouter · steps 6/67
   Plan: seed today's digest from settings; test the seed (+1 more)
⚠ Attempt failed (transient): ERROR: claude execution: signal: killed. Restarting in 60 s (restart 1 of 5); finished tasks are kept.
⚠ Router fallback on Task 2/13: Seed migration for today's digest: Model routing timed out (classifier_timeout, classify stage). Not chosen by agrouter; runs on claude defaults: model claude-opus-5-5 (verified default), effort unknown (claude did not report it).
▶ Task 2/13 continued (iteration 3): Seed migration for today's digest · claude-opus-5-5 (default effort) [router fallback] · claude default (router fallback) · steps 8/67
✓ Task 13/13 done in 4 min: Docs · claude-sonnet-5-5 (high) · steps 67/67 · 9d0e4b2 Update docs
▶ Code review: claude review 1 · claude-opus-5-5 (high) · model chosen by agrouter, effort set by review_model = :high in .ralphex/config
• Commit 1b7c0de: fix: handle empty destinations
… Code review: claude review 1 still running (30 min) · last output 12 min ago · agent active now
▶ External review: codex iteration 1 · gpt-6.2-sol (high) · chosen by agrouter
▶ External review: codex iteration 2 · gpt-6.2-sol (xhigh) · chosen by agrouter
✓ Run finished. Writing the final report.
```
**Note:** every task and every review step gets a start line with its
model and effort and who chose them: "chosen by agrouter", "set by
<key> = <spec> in <config file>" (or a run flag), or the CLI default. When
the model and the effort have different sources, the line names both.
agrouter v1.0.0 or newer names the source of each field on every selection
(`effective.<field>.source`: `router`, `native`, or a CLI default).
Autopilot uses that source first. A `native` field shows the config key or
run flag that sets it, or "set by a runner argument" when no key does.
With an older agrouter, autopilot reads the source from the runner config.
Autopilot takes the model and effort of every step from agrouter's log
(`<log_dir>/agrouter.log`). The runner's output is only a fallback: it
hides agrouter's line for Codex and prints the Codex banner once. A task
start line also says what the task is going to do, and a done line with its time, models, commit
and what it did. The plan file is not counted in the changed files: the
runner commits its ticked boxes with the code. When agrouter could not
route a step, a fallback line comes first: why routing failed, and the CLI
defaults it ran on instead. A task counts as done only with its commit.
When all its boxes are ticked and the commit is not there, the line is
`… Task N/M: title: boxes ticked, waiting for the commit` (once). When a task
section starts and no box is open, the line is `▶ All tasks done; checking the
plan, then reviews`. Reviews get one line
each, and commits outside tasks (review fixes) get their own line.

| Event | Line starts with | Extra from the agent |
|---|---|---|
| `task-start`, `phase-start`, `all-tasks-done` | `▶` | None |
| `task-waiting` | `…` | None. All boxes are ticked and the commit is not there yet; the real `✓ done` line follows with the commit |
| `task-done`, `commit` | `✓`, `•` | None |
| `restart`, `error` | `⚠` | None; recovery follows only on `failed` |
| `restored` | `↻` | None. A new supervisor continues a lost session |
| `supervisor-restarted` | `↻` | None. The watchdog resumed a lost session. The line names the old and the new session: watch the new one |
| `switch` | `↻ ACCOUNT CHANGED` | The chat account changed: the session stops and continues on the new account. Run the command of the `next:` line, when there is one ("After an Account Change" in `control.md`) |
| `router-fallback`, `router-warning` | `⚠` | None. A fallback is not a failure: the step runs on the CLI's defaults. A `router-warning` for `availability unknown: not_reported` explains itself (no quota value, the run continues): add no second explanation. When the same code repeats (`classifier_no_key`, `classifier_unauthorized`), say once that routing setup needs `autopilot-setup` after the run. For `request_too_long`, recommend the long-context keys and apply them between tasks (`limits.md`) |
| `stalled` (no output for 20 min) | `⚠` | Read the last lines of `log` and add one plain sentence on what it is stuck on; recover only when the process is gone |
| `limit`, `limit-cleared` | `⏸`, `▶` | The reset as a clock time, per `limits.md` |
| `login`, `login-restored` | `⏸`, `▶` | None. The run is paused until the login works. Show the login question (or the prompt) to the user. Never answer it yourself and never log in for the user |
| `network`, `network-restored` | `⏸`, `▶` | None. The run waits until the network is back, then it goes on by itself ("The Lost Network" in `driver.md`) |
| `plan-review` | `•`, `⚠` | None. A plan or design review outcome; a warning is an important update |
| `design-written`, `design-review-done` | `✓` | None. The epic path is in `epic_file` of `next` |
| `epic-problems` | `⚠` | The accepted epic fails the check, so no story of it can start. Name the problems (`epic_problems` of the state, or `design check`) and the fix |
| `auto-answered` | `⏱` | None |
| `state-restored` | `⚠` | None. The run goes on. When the line says that the flow record is lost, see "A Lost State Folder and Mirror" in `recovery.md` |
| `failed` | `✗` | One or two lines of diagnosis, then recovery (`recovery.md`) |
| `waiting` | (no line) | Ask the question per "Unattended Defaults" |

When the user asks "what is it doing now?", run `AP wait <session> --timeout 1`
in the foreground and answer from its `activity` in plain words. That is the only time `activity` reaches the chat.

Final report: always, whatever the outcome, per `report.md`.

## Failure Triage

| Report | Action |
|---|---|
| `limit` event / `limit` field set | Not a failure: the runner or the driver is waiting on purpose. Report it per `limits.md`; never stop or restart a quiet limited run. |
| `failed` with category `limit` | The reset is far away: decide per "Long Limits" in `limits.md`. |
| `failed` | Show `last_error` and `recent_errors` in one or two lines, then recover on your own per `recovery.md`: apply the known fix or diagnose, log it, start again with the same `--flow`. Stop only when recovery needs the user or the 3 rounds are used. |
| `lost` | The supervisor died; nothing failed. Do what the last lines of `AP next` say ("A Lost Supervisor" below). In a flow, run `AP flow recover --flow <flow>` ("After a Kill" in `recovery.md`). |
| `failed` with category `network` | No network for 24 hours. When the network is on, run `AP resume <session>`. Change no plan and no code. |
| `failed` with category `watchdog` | The watchdog restarted the work 3 times with no progress. Find the cause before the next resume ("The Watchdog" in `recovery.md`). |
| `stale-answer` event | An answer arrived for an old prompt and was dropped. Run `next` and answer the current prompt. |
| `needs-input` event | See "Unattended Defaults". |

Never edit files in the repository while a run is active: the runner commits
its own work, and parallel edits collide with it. Make fixes after the
session has stopped.

### A Lost Supervisor

A kill can stop the supervisor of the session. Then `AP next` reports `LOST`
with the time of the last write and one line that says what to do. Do it at
once:

| Line of `AP next` | Do |
|---|---|
| `resume: run AP resume <session> now` | Run it at once. Then watch the session that it returns: `AP next <new session>`. |
| `RESUMED as <new session>` | The watchdog or another chat resumed it, and the session goes on. Watch the new session: `AP next <new session>`. |
| `no resume yet, the user must look first: <reason>` | Do not run `AP resume`. Ask the user with the recovery question of "Exact Resume Lost" in `recovery.md`. |
| `no resume needed: <reason>` | Do not run `AP resume` and ask no question. A stop, an end or a newer session is the reason. For a newer session, watch that one. |

**Note:** the watchdog can resume the same session at the same time. Only one
new session starts, and `AP resume` returns that session.

`AP resume <session>` takes a run or a plan session, so a lost planner
continues too. Commit nothing and edit no plan first.

## Delegating to Subagents

When the host supports subagents, delegate work that does not need the
user's attention and can run beside the monitor loop:

- **Failure diagnosis.** After a `failed` report, or when the same error
  appears twice, start a read-only subagent with the log path, the plan path
  and the error lines. Ask for the root cause and a fix proposal. Keep
  monitoring meanwhile.
- **Progress digests.** For very long runs, a subagent can read the recent
  commits (`git log`) and summarize what changed so far.

Keep subagents read-only while the run is active. Without subagent support,
do the same work inline between `next` calls.

A flow has no worker subagent: its conductor is a process of the driver
("The Conductor" in `orchestrator.md`).

## Monitoring a Flow

In a flow, the orchestrator watches the whole flow with one
`AP flow next --flow <flow>` instead of one `next` per session. The loop
above stays the same:

| Session loop | Flow loop |
|---|---|
| `AP next <session>` | `AP flow next --flow <flow>` |
| Update lines as written | Update lines with a tag: `[Story 3: UserService · run] ✓ Task 2/5 done ...`, or `[plan] ...` for a session without a story |
| `PROMPT <kind> (id N)` | `QUESTION <qid> (from <worker>, Story 3: UserService, <kind>)`: relay it ("Relay a Question" in `orchestrator.md`) |
| `FAILED`, `LOST` | `LOST`, `NO WORKER`, `QUIET WORKER`: run `AP flow recover --flow <flow>` ("Recover the Flow" in `orchestrator.md`) |
| `ACCOUNT CHANGED` with a `next:` line | `ACCOUNT CHANGED` with one line for each session ("After an Account Change" in `orchestrator.md`) |
| — | `Story 3: UserService: planning → running`, `FLOW stopping → stopped` |
| — | `• Change ...`, `✓ Change ...`, `✗ Change ...`: post each as one line ("Change Requests" in `orchestrator.md`) |
| — | `LIMIT`, `LONG LIMIT`, `WAKE`: the wake-up at a limit reset ("The Wake Path" in `orchestrator.md`) |

`flow next` holds routine lines for up to 30 minutes ("Grouped Updates" in
`driver.md`). Post the tagged lines as they are, with their tag. The `next`
text of a story session names the story too: `session <id> · Story 3:
UserService · run · running` and `[Story 3: UserService] ...` lines. Only the
orchestrator writes to the user.

### The Status of All Stories

When the user asks for the status ("status of all stories", "how far is
it?"), read `AP flow status --flow <flow>` and the plan of each running
story. Answer always in this layout, also after a context compaction or in
a new chat. Do not design another one.

````markdown
2 of the 6 stories are done, and 2 are running. There are no open questions.

| # | Story | State | Now |
|---|---|---|---|
| 1 | Add the user table | ✅ done | PR #5 |
| 2 | Add the login page | ✅ done | PR #6 |
| 3 | Send the welcome mail | ▶ running | Task 3/8 |
| 4 | Show the profile | ▶ running | PR #8, waits for CI |
| 5 | Export the data | 🟢 ready | starts when a place opens |
| 6 | Release | ⏳ waiting | needs 3, 4, 5 |

```
3, 4, 5 ──▶ 6
```

**Note:** Each arrow points to a story that waits for the story before it.
Story 3 is the main blocker.
````

| Part | Rule |
|---|---|
| First line | The number of done and running stories, and the open questions. |
| `#`, `Story` | Every story of the epic, in the order of its number. |
| `State` | ✅ done, ▶ running (planning, running, merging), 🟢 ready, ⏳ waiting, ⛔ blocked, ❌ failed. |
| `Now` | A few words: the pull request, `Task 3/8`, the review round, or the open dependencies (`needs 4`). |
| Diagram | Only the stories that are left and their dependencies. Leave it out when one story is left. |
| **Note:** | What the arrows mean, the main blocker and what starts next. |
