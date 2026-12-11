# Rate Limits and Waits

Three layers react to usage limits. Know which one is acting, so a waiting
run is never mistaken for a hung or failed one, and never waited on twice.

```
 claude / codex hits a limit
        │
        ▼
 agrouter (before starting the CLI): quota probe ─► blocked? ─► exit 127 + one line
        │                                      "agrouter: You've hit your limit; ...; resets at <ISO>"
        ▼
 ralphex matches its *_limit_patterns
        ├─ wait_on_limit set ─► "rate limit detected: ... waiting 15m0s before retry..."
        │                       sleep (silent) ─► retry the same step ─► ... until it passes
        └─ not set ──────────► "error: detected ..." ─► exits
                                        │
                                        ▼
 autopilot supervisor ─► reset known? wait until reset + margin, else 15 min ─► restart run
                       └─ reset more than 6 h away ─► `failed`, category `limit` ─► agent decides
```
**Note:** the runner's in-place retry is the preferred path: it resumes
the exact step and keeps the run's context. That is why the driver adds
`--wait=900s` whenever `wait_on_limit` is not configured.

A lost network is no usage limit: see "Sleep and Network Loss" in `recovery.md`.

## The Session Resume

A retry can continue the agent session of the step. Then the agent does not
repeat its research.

| Retry | Runner that continues the session |
|---|---|
| In place, by the same runner process (for example after a limit wait) | ralphex.windows v1.7.0-windows.5 for a code review round; v1.7.0-windows.6 for each agent step |
| After a restart (the supervisor, `AP resume`, a new run of the plan) | v1.7.0-windows.6 |

```
restarted runner ─► does session-<stem>.json match this start? ─ yes ─► resume the session
                                                               └ no ──► new session, full prompt
```
**Note:** ralphex keeps the record in `.ralphex/progress/`. Autopilot never
moves or commits that folder. An older runner has no such record, so a
restart repeats the interrupted step. Finished tasks stay finished in each
version. `reviews.md` has the rules of a code review round.

| Path | How ralphex resumes | What the config needs |
|---|---|---|
| Claude | `--resume <id>`; with the router, after the `--` of `agrouter exec claude ... --` | `claude_command` is `claude`, or `agrouter` with `exec claude ... --`; no `--no-session-persistence` |
| Codex | `<codex_command> exec <options> resume <id> -` | a wrapper passes every argument on, as the generated wrapper does |

**Note:** a configured model pin is still sent on a resume. With routing, the
router chooses the model at that time.

Autopilot keeps each input of the match the same:

| Input | How autopilot keeps it |
|---|---|
| Plan path and folder | `AP resume` starts the same arguments in the same folder |
| Branch and HEAD | it makes no commit before a restart |
| Executor and command | the same arguments; it logs a change (below) |
| Plan content | it does not edit the plan before a restart (ticked boxes do not count) |
| Base ref and base commit (the merge base of the base ref and HEAD) | it does no fetch, pull, rebase or merge of the base before a restart. A `design merge` of another story keeps both |

One exception: `AP resume` puts the safety rules into a plan of an earlier
run that has none. The new session then logs `exact resume lost: the plan
got the safety rules`.

A change request of the user ("Change Requests" in `driver.md`) does both on
purpose: before the resume of a stopped run, the conductor edits the plan and
makes one commit of the plan path for each change. The run stopped after a
task, so no step is interrupted and no session resume is lost. No fetch, pull,
rebase or merge of the base happens.

These changes lose the resume:

| Change | Effect |
|---|---|
| Another executor or command (the `-- --codex` fallback, a config change, a run flag) | a new session; the driver logs `session not resumable: executor changed` |
| A plan edit | a new session |
| A new HEAD, for example a commit in the run folder | a new session |
| Another base ref or base commit | a new session |
| An account switch to another profile | `AP resume` copies the session files to the new profile. When it cannot, it logs `exact resume lost: session not on the new account (<reason>)` ("The Session Files After an Account Change" in `recovery.md`) |
| Another external review tool, for example `--external-review-tool=none` | ralphex does not reuse the finished external review and the phases after it |

## What the Driver Reports

| Field / event | Meaning |
|---|---|
| `limit` (in every `wait` report) | Active episode: `tool`, `pattern`, `message`, `resets` (text), `resets_in_s`, `retries`, `next_retry_in_s`, `waiting_min`, `handled_by` (`ralphex`, `autopilot` or `agent`) |
| `limit` event | An episode started (once). Wakes the agent. |
| `limit-retry` event | The runner retried and is still limited. Quiet: does not wake the agent. |
| `limit-cleared` event | Work resumed; carries the minutes waited and the step it resumed on: `section`, `title` (a task), `model`, `how`, and `before` when the router chose another model than before the limit. |
| `transient` event | A 5xx/529 API error the runner retries as a session timeout. Quiet. |
| `failed`, category `limit` | The reset is more than 6 h away: the agent decides. |

Limit lines are not counted as errors, and limit restarts do not use up
the restart budget or the "same error three times" rule.

| Fixed value | Effect |
|---|---|
| 15 min | `--wait` added to the runner, and the supervisor's wait when no reset time is known |
| 1 min | Margin added after a known reset time (and the shortest wait) |
| 2 min | Margin of the watchdog after a known reset time, before it resumes a lost session |
| 6 h | Longest wait the supervisor takes alone |

## What to Tell the User

On the `limit` event, one update:

```
⏸ Claude usage limit (weekly quota) · resets Mon 15:00, in 2 d 3 h
  ralphex retries every 15 min on its own; finished tasks are kept.
```

While limited, post nothing on `NO NEWS`: the `limit` line already gave
the reset time, and `limit-cleared` posts the step, the model and effort it
resumed on, and who chose them:

```
▶ Limit cleared after 47 min; work continues on claude review 1: critical/major · claude-sonnet-5-5 (high) (was claude-opus-5-5 (high)) · chosen by agrouter
```

The limit ends when the router selects a model again or new output comes.
The router's "routing skipped: ... quota exhausted" lines (also when the
runner wraps them) belong to the limit: they are not errors and do not end it.

Never call a limited run hung, and never stop or restart it because it is
quiet: the runner is sleeping on purpose.

## Wake the Chat at the Reset

**Never leave a limited flow without an armed wake-up.** The chat can hit the
same limit, and then nothing in the chat wakes it. So arm the wake-up before
the chat goes idle: record it, then arm the wake tool of the host.

```
flow next: LIMIT ─► AP flow wake --flow <flow> --at <time> ─► host wake tool for <time>
                                                                   │ at <time>
     the watchdog sends a wake line when no chat takes it ───► AP flow wake --flow <flow> --fire
                                                                   │
                 still limited ─► new <time>: arm the tool again ◄─┴─► free ─► the flow recover plan
```
**Note:** the record is for the watchdog and the report. The host tool is for
the chat. The line `LIMIT` of `flow next` has the exact command.

1. **Record:** run the `AP flow wake ... --at <time>` command of the `LIMIT`
   line. `<time>` is the reset plus 2 minutes.
2. **Arm the host tool** for that time, with this prompt: `autopilot: wake
   flow <flow>: run AP flow wake --flow <flow> --fire, then AP flow next
   --flow <flow>`. Choose by capability ("Waking a Limited Chat" in
   `hosts.md`).
3. **Fire:** at the time, on a `WAKE` line of `flow next`, or on the wake line
   of the watchdog, run `AP flow wake --flow <flow> --fire`. It checks the
   account and the quota ("Check the Account First" below).
4. **Continue:** do each item of the plan that it prints ("The Wake Path" in
   `orchestrator.md`). When it says `still limited`, arm the host tool for the
   new time.

A reset more than 6 hours away shows as `LONG LIMIT`. Ask the user first
("Long Limits" below). When the choice is to wait, arm the wake-up as above.
`NO NEWS` before the wake time needs no chat text.

When the chat arms none, the watchdog arms one itself from the open limit
episode. From the wake time it sends the wake line, then 3 more times, 30
minutes apart, until a chat takes it. A limit that is over before an armed
wake-up gets its own `LIMIT` line: run its command too. Three cases get no
wake-up: a run with no flow, a limit that gives its reset only as text, and a
limit of the chat with no runner limit ("The Wake Record" in `driver.md`).

## While a Run Waits: the Chat and the Machine

The supervisor starts as a user job in a clean environment (`_supervise` in
`driver.md`), so the end of the chat does not stop it. While the supervisor
lives, the runner lives too: the end of the chat, a limit episode, a change
of owner chat and a wake do not stop it. A change of the chat account stops
it on purpose, and the same runner continues on the new account at once
("Check the Account First" below). A supervisor crash is a different case.
It closes the pipes of the runner, and the runner can die. `AP resume
<session>` recovers from this: it stops a runner that is left, and the new
supervisor waits only until the old retry time ("After a Kill" in
`recovery.md`).

The watchdog runs this command without the chat, so it also works while the
chat is limited. It reads the reset time from the open limit episode of the
lost session. It calls no model and no quota probe. It also sends the wake
line of a limited flow ("Wake the Chat at the Reset" above).

| Reset time of the lost session | The watchdog resumes it |
|---|---|
| In the future | 2 minutes after the reset |
| In the past, or no open limit | At its next check (it checks each 2 minutes) |
| In the future, but the chat changed to another account | At its next check, on the new account |
| Not known | At its next check. The restored limit wait then applies ("What a Resume Restores" in `recovery.md`) |

A sleeping machine stops the in-place retries. So the supervisor holds an
idle-sleep assertion from the start of the run to its end. It releases the
assertion before it lingers to wake the chat.

| System | Assertion | Ends |
|---|---|---|
| macOS | `caffeinate -i -w <supervisor pid>` | with the supervisor, also after `SIGKILL` |
| Linux | `systemd-inhibit --what=idle --mode=block` around `tail --pid=<supervisor pid>` | with the supervisor, also after `SIGKILL` |
| Windows | `SetThreadExecutionState(ES_CONTINUOUS + ES_SYSTEM_REQUIRED)` on the supervisor thread | with the process |

The assertion has limits:

- It does not stop a sleep that the user starts: a lid close or a sleep
  command still stops the run and its limit retries. They go on when the
  machine wakes.
- On Linux the lock is `idle` only. A manual `systemctl suspend` and the lid
  close stay free, as the user expects. A desktop that suspends by its own
  timer, without the `idle` lock, can still sleep.
- A guard can fail while its tool is present (for example `logind` denies
  the lock). The run goes on. The event log gets one `sleep-guard` note with
  the reason, and `doctor --json` shows it in `sleep_guard.reason`.

## Which Account Is Limited

A limit belongs to an account, not to a chat or a run. The driver records the
account of each session, each limit episode and the chat of each flow, so it
can tell a limit of account A from the quota of account B.

The account record has four fields: `claude_config_dir` (the path of
`CLAUDE_CONFIG_DIR`, or `default`), `codex_home` (the path of `CODEX_HOME`, or
`default`), `orca_profile` (the id `<id>` when the Claude folder ends in
`claude-profiles/<id>/home`, else `default`) and `account_id`. The last one is a
short hash of the Claude account, or `unknown` when it cannot be read. It shows
a new `/login` in the same folder. The record is not a token. It holds no token,
key, email or other value of the environment. The profile label is the Orca
profile id when it is not `default`, else `claude_config_dir`. A session from
before this record has no account and shows the label `unknown`.

| Where | Key | Written by |
|---|---|---|
| `session.json` and the limit episode (`state.json` `limit`) | `account` | The launcher of the session. A `resume` takes the account from the account change of the chat. With no change, it takes the account of the chat that resumes |
| `flow.json`; with no flow, `chat-account.json` of the first session | `chat_account` and `account_switch` (the last account change) | `flow start`, `flow next`, `next` of a session with no flow, and the hooks of the owner chat |

`AP account` prints the record and the label of the current environment.
`AP quota-probe [--cli claude|codex] [--session ID]` asks if that account is
`free` or `limited` until a reset time. It tries three steps in order. A step
that gives no answer goes on to the next step. The probe never raises.

```
 AP quota-probe
   1 limit episode of a session with the same account ─► reset time known? ─► free / limited
   2 the CLI's own rate-limit record on disk (no call)  ─► clear record?    ─► free / limited
   3 one cheap `claude -p` call (Claude only)           ─► exit 0 / limit text ─► free / limited
                                                            └─ any other failure ─► error
```
**Note:** steps 1 and 2 start no process and spend no token. Step 3 runs only
when both give no answer. `model_call` in the output tells which one answered.

| Step | Source | Answer |
|---|---|---|
| 1 `limit-episode` | The newest open episode of the same account. An episode with no `account` or no reset time gives no answer. For steps 1 and 2, a Claude record from before a new `/login` in the same folder does not count. In step 2, a record from before the copy of a carried conversation file does not count | A future reset gives `limited`. A past reset gives `free` |
| 2 `disk-record` | Claude: `rate_limit_info` in the transcripts under `<CLAUDE_CONFIG_DIR or ~/.claude>/projects/`. Codex: the `rate_limits` of the `token_count` events in the rollouts under `<CODEX_HOME or ~/.codex>/sessions/` | `rejected` or a window at 100 % with a future reset gives `limited`. A fresh `allowed` record (less than 15 min old) gives `free`. An older record gives no answer |
| 3 `model-call` | One `claude -p` call: smallest model, low effort, no tools, no saved session, no MCP server, no hook, a fixed one-word prompt, a timeout | Exit 0 gives `free`. Limit wording gives `limited`. Any other failure is an `error` that names it. Codex has no step 3: with no answer it ends with an error |

The probe reads no credential file. It uses the CLI's own login. The output
holds the record, the status, the reset time, the `source` and short `notes`
(why a step gave no answer), never a raw reply. The exit code is 1 when the
probe has no answer.

The disk record needs no usage numbers from the plan, so it also works on the
Claude Ultra plan, where agrouter's quota check reports `not_reported`.
agrouter's quota data is not a probe step now. The backlog item for a
prompt-free `agrouter quota` command adds it later.

A probe makes at most one model call in 10 minutes for one account. It keeps
the result of step 3 in `<state>/quota/<key>.json` (`key`: a hash of the
fields). A `free` result and an `error` result are reused for 10 minutes. A
`limited` result is reused until its reset time. The output shows `cached` and
`checked_at`. A cached `free` can hide a limit that is less than 10 minutes
old and has no episode and no disk record, because steps 1 and 2 run before
the cache on every probe.

**Advice:** use a separate account for the chat and for the runner. In long
runs, a runner on the other agent does the same: Codex under a Claude chat,
Claude under a Codex chat. Then a limit of one does not stop the other.
When the chat and the runner share one account, the chat hits its limit at the
same moment as the runner and goes idle. Setup writes no config key for this.
The user can follow the advice or ignore it.

## Check the Account First

A new chat, "Continue where you left off" or a wake-up can run on another
account than the one that is limited. Then the old reset time means nothing.
So check the account first, then the quota. Only then wait or continue.

```
 new chat · "Continue where you left off" · wake-up
        │
        ▼
 1 account    AP flow next --flow <flow> --timeout 0
        │     ACCOUNT CHANGED: the driver moved the sessions, so forget the old reset
        ▼
 2 quota      AP quota-probe ─┬─ free, or no answer ─► 3 continue: AP flow recover --flow <flow>
                              └─ limited ────────────► wait for the reset time of the probe
```
**Note:** the account decides which limit counts. The reset time of an old
account is never a reason to wait.

1. **Account:** run `AP flow next --flow <flow> --timeout 0`. For a session
   with no flow, run `AP next <session> --catch-up --timeout 0`. The call
   records the account of this chat. When it changed, the call stops each
   session on the old account and resumes it on the new one. Then it prints
   `ACCOUNT CHANGED` ("After an Account Change" in `orchestrator.md`). Handle
   all other lines of the call as usual.
2. **Quota:** run `AP quota-probe`. It answers for the account of this chat.
   On `limited`, wait for the reset time that it gives. With no answer (exit
   code 1), continue: a runner on a limited account waits in place.
3. **Continue:** run `AP flow recover --flow <flow>` and do each item. Then
   watch the flow again.

| Session | After an account change |
|---|---|
| It runs, or it waits on a limit of the old account | It moves at once and does not wait for the old reset |
| It failed on a long limit (`failed`, category `limit`) | It does not move by itself. Run `AP resume <session>`: it starts on the new account |
| It runs on a separate runner account | It stays there and keeps its own limit wait |
| It is `done`, `stopped`, or `failed` for another reason | It stays as it is |

**Note:** each row is one kind of session. Only a session that used the
account of the chat follows the chat.

The driver sees another Claude or Codex folder, and a new Claude login in the
same folder. It does not see a new Codex login in the same `CODEX_HOME`, or a
change of a token, an API key or a cloud provider. Such a session does not move.
After such a Codex login, run `AP stop <session>`, then `AP resume <session>`.

## Long Limits: the Agent Decides

Check the account first (the section above). After `ACCOUNT CHANGED`, ask no
question, unless `AP quota-probe` says that the new account is `limited` too.
Run `AP resume <session>` for a session that failed on the old limit.

When the reset is far (category `limit` failure, or `resets_in_s` above
6 hours while the runner waits in place), choose and recommend one option,
ask with the `limit` response time (30 min, `response-times.md`),
and log the choice. Show the question as plain text with a push notification,
as the last part of the message ("Showing a Question" in `hosts.md`). Never
use a blocking dialog. Nothing follows the question:

| Situation | Options (recommended first) |
|---|---|
| Claude limited, Codex available (`doctor.tools.codex`, not limited) | 1. Continue on Codex: start again with `-- --codex` (Codex executor; skips the external review). 2. Wait for the reset. 3. Stop and report. |
| Codex limited during the external review only | 1. Finish without the external review: start again with `-- --external-review-tool=none`, noted in the report. 2. Wait. |
| Codex executor limited, Claude available | 1. Wait (switching away from `executor = codex` needs a config change the user should approve). 2. Stop and report. |
| Everything limited | Wait for the earliest reset: `AP timer` in steps (in the background where the host supports it), then start the same run again with the same `--flow`. Report the expected resume time. |

The `-- --codex` fallback costs the exact resume. Codex starts a new session
for the interrupted step, and the new run logs `session not resumable:
executor changed`. The supervisor logs the same line when it changes to
Codex itself. Say this in the question, so the user can choose to wait.

A report of a limit has the style of "Reports for the User" in `report.md`.
When waiting days, say so plainly in the report and leave the session
stopped rather than holding a process open: the run resumes from the first
unchecked task whenever it is started again. `AP resume <session>` keeps the
arguments, so a v1.7.0-windows.6 runner can also continue the interrupted
session.
In a flow, arm the wake-up for the reset in this case too ("Wake the Chat
at the Reset" above). A worker never waits for a limit: it hands off its
session (`worker.md`).

## Planning Sessions

Plan creation uses the same policy: the runner waits in place, the
driver tracks the episode, questions keep their response times. A limit
during planning never auto-answers anything; a timer only runs while a
prompt is open.

## Router Fallback: request_too_long

A `router-fallback` event with code `request_too_long` is not a limit and
not a failure. The routing request (docs and task prompt) was too long for
the classifier's short context, so agrouter chose nothing. The step runs
on the CLI defaults, and the run continues.

```
 task prompt grows ─► agrouter: request_too_long ─► router-fallback event ─► step on CLI defaults
                                                          │
                                     recommend long context ─► apply after task-done ─► next task routed
```
**Note:** a fallback costs only the model choice; the work goes on.
Fix the config between tasks, never inside one.

1. Post the `⚠ Router fallback` line once. Do not stop or restart the run.
2. Recommend the long-context keys ("Long Context" in the setup skill's
   `references/config-recipes.md`; setup `reconfigure`, property 8). For
   the TypeSafe classifier only: OpenAI has no long-context flag.
3. Apply them between tasks: after the next `task-done` line, set the four
   keys in `.agrouter/config` of the run's folder (the session's
   `worktree`, else the repository). Run the commands in that folder:

   ```
   AP config-set .agrouter/config long_context --section classifier.typesafe --value true
   AP config-set .agrouter/config request_tokens --section classifier.typesafe --value 128000
   AP config-set .agrouter/config bytes_per_token --section classifier.typesafe --value 2.5
   AP config-set .agrouter/config timeout --section agrouter --value 120s
   ```

   The router reads its config on each request, so the next task routes
   with the long context; no restart. Do not commit while the runner works
   in the folder: `publish` or the next commit takes the change. Log it
   (`AP log <session> --kind recovery --text "long-context router keys set"
   --reason request_too_long`) and name it in the report.

## Configuration Checklist

| Setting | Why |
|---|---|
| `wait_on_limit = 15m` in the repo or global runner config | In-place retries; autopilot adds `--wait` when it is missing |
| `codex_limit_patterns` contains `hit your usage limit` | Matches the router's Codex quota line, so it waits instead of failing |
| Router `[cli.codex.availability.limits] error_prefix = "ERROR: agrouter: "` | The Codex executor only checks severity-prefixed lines |
| Leave `idle_timeout` unset or long | Not involved in limit sleeps, but kills routing pauses when too short |
| Router "Long Context" keys in `.agrouter/config` (TypeSafe with routing docs) | Long task prompts route instead of falling back with `request_too_long` |
