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

From ralphex.windows v1.7.0-windows.5, a review round that waits on a
limit continues its own session after the wait. It does not repeat its
research. A restart by the supervisor starts a new runner, which starts
the review round again. See `reviews.md` for when the session continues.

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

## While a Run Waits: the Chat and the Machine

The supervisor starts as a user job in a clean environment (`_supervise` in
`driver.md`), so the end of the chat does not stop it. While the supervisor
lives, the runner lives too: the end of the chat, a limit episode, an
account switch, a change of owner chat and a wake do not stop it. A
supervisor crash is a different case. It closes the pipes of the runner, and
the runner can die. The recovery from a crash belongs to later stories.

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

## Long Limits: the Agent Decides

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

When waiting days, say so plainly in the report and leave the session
stopped rather than holding a process open: the run resumes from the first
unchecked task whenever it is started again.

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
