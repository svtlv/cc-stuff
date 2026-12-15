# Response Times

Every question autopilot asks has a recommended answer and a response time.
Trivial questions get the recommendation at once. When the time of a
critical question passes without a reply, the recommendation is taken,
logged and the work continues. The time matches how long a careful answer takes
and how costly a wrong default is.

## Critical or Trivial

Ask the user only the critical questions. Answer the trivial ones at once
with the recommendation, so the flow does not stop on each small choice.

```
PROMPT ─► pick the recommendation ─► triage ─┬─ trivial  ─► answer now (--by agent) ─► post one ⏩ line
                                             └─ critical ─► show it in plain text with the response time (table below)
```
**Note:** the triage happens after the recommendation is known. Only a
critical prompt waits for the user.

| Always critical: ask the user | Trivial: answer at once |
|---|---|
| The implement-or-stop decision (`decide`), unless `decide = 0` | |
| A plan or epic review with an unresolved critical choice | A plan or epic review that follows the agreed scope and choices |
| The architecture, the data model, a public API or a storage format | The plan review: which reviewer, which findings to apply |
| A new dependency, a library or a service to use | A name: of a file, a class, a branch, a flag or a test |
| Security, credentials, data loss, or changes to shared or remote state | A file location or a code style that the codebase already shows |
| The scope: what is in or out, behavior the user sees | A choice the codebase, the task or an earlier answer settles |
| Two or more good options with real trade-offs and no clear winner | Yes/no questions with one safe answer that keeps work moving |
| A recommendation that goes against an earlier wish of the user | A runtime prompt with one safe answer |
| Recovery steps, long rate limits, plan redesign, active sessions | Preflight: a worktree for a dirty tree, a model-spec fix |
| Free text without a safe default, and the plan to run (`plan_pick`) | |

When in doubt, the question is critical. A trivial answer must be easy to
change later. In a flow, the conductor asks a decision model to classify the
initial plan or epic review. For a routine review, the model applies the
recommended action and records why. The user still sees the full plan at the `decide` step. With
`decide = 0` there is no such step: the user sees the result in the pull
request and the report.

To answer a trivial prompt:

1. Register the recommendation as usual (`AP recommend <session> --prompt
   <id> ...`).
2. Answer it: `AP answer <session> --prompt <id> <answer flags> --by agent
   --reason "trivial: <why>"`. For an agent-level question, act on it and log it with
   `AP log <session> --kind decision --by agent --reason "trivial: <why>"`.
3. Post one line: `⏩ <question, short> → <answer> (<why>)`. Do not ask
   for a reply. A later wish of the user applies at the next chance ("Late
   Replies").

## Policy

`AP policy` prints the effective table. Defaults:

| Key | Decision point | Wait | Reminder | Default action |
|---|---|---|---|---|
| `question` | Planner clarifying question | 10 min | — | recommended option |
| `choice`, `yesno` | Other planner prompts | 10 min | — | recommended / safe answer |
| `draft` | Plan draft review | 30 min | 10 min before | accept, or revise with the gaps found |
| `decide` | Implement or stop, after the plan explanation | 60 min | 15 min before | implement in the place `AP place` recommends |
| `run_start` | Start a standalone run | 30 min | 10 min before | start |
| `runtime` | Runner prompt during execution (the run is blocked) | 10 min | — | safe answer |
| `limit` | Long rate limit: switch executor or wait | 30 min | — | recommended (waiting continues meanwhile) |
| `recovery` | Recovery step that needs a choice | 15 min | — | recommended safe fix |
| `preflight` | Worktree for a dirty tree, model-spec override, active session; in the setup gate: an optional item, doc drift, a newer tool release (a timeout continues and changes nothing; for a config change of a new version it also records `keep`) | 10 min | — | recommended |
| `plan_pick` | Which plan to run when several exist | never | — | waits |
| `plan_review` | "Any changes?" after plan-only planning | 30 min | — | no changes |
| `review_pick` | The runner's "Review the plan before implementation?", or "Review the design before planning?" of a design session: External reviewer, Same agent or Skip review | 10 min | — | External reviewer, else Same agent (after a revision: Skip review) |
| `review_apply` | The runner's "Which findings should be applied?" of a plan review or a design review | 15 min | — | the findings the agent's assessment accepts; with no recommendation, the CRITICAL and MAJOR ones |
| `plan_check` | Redesign a plan the runner cannot use (or run one with warnings) | 15 min | — | redesign (or run as is, for minor warnings) |
| `triage` | One story or an epic: the path of a new task | 15 min | — | recommended path |
| `design` | Design (epic) draft review: the `━━━ Design Draft ━━━` of a design session (`design create`), and the design-review question of a flow | 60 min | 15 min before | accept, or revise with the gaps found |
| `text` | Free-text prompt without a safe default | never | — | waits |

Never timed, always waiting for the user: the task description, a required
item of the setup gate (`preflight.md`), setup (installs, keys, logins) and
anything the recovery guardrails forbid.

### Implement Without Asking

`decide = 0` (also `0s`, `now`) means: do not ask the implement question.
It is a value of the `decide` key, not a new config key. The default stays
60 min.

| Who | With `decide = 0` |
|---|---|
| The conductor | A SIMPLE flow skips the explanation and the question, and runs in the recommended place after the plan review. A story of an epic runs in its story worktree, as before. |
| `autopilot-run` | Skips the start question and starts no `ask-timer`. |
| The question queue | Answers a `decide` question that still arrives with its recommendation, at once, `by auto`. |

The conductor and `autopilot-run` log the decision `by auto` with the reason
`decide = 0`. The chat posts one line: `⏩ Implement <story or plan> →
implement in <place> (decide = 0)`. The report lists the decision with
those made without the user, not with the timeouts.

Overrides, later wins:

```ini
# <repo>/.autopilot/config (committed, wins) or ~/.config/autopilot/config
# (the user's file, or the file in AUTOPILOT_CONFIG)
[timeouts]
decide = 2h
draft = 45m
draft.remind = 15m
question = never
```

`AUTOPILOT_TIMEOUTS="decide=2h,question=15m"` overrides for one shell.
`decide` also takes `0`, `0s` or `now` ("Implement Without Asking").
Values: `90s`, `10m`, `1h`, `1h30m`, `never`. `<key>.remind = never` turns the
reminder of that key off, also the built-in third-of-the-wait default. A session keeps the policy it
started with.

## Three Kinds of Timers

| Asked by | Timer | Commands |
|---|---|---|
| The runner (planner questions, plan or design draft, plan or design review, runtime prompts) | The driver's supervisor: fires even when the chat is idle | `recommend` (what to send), `extend`, `answer` |
| The agent (`decide`, `run_start`, `limit`, `recovery`, `preflight`, `plan_pick`) | `ask-timer` | `start` (with `--text`: the form to show again), `wait`, `cancel`, `extend` |
| The conductor, a decision model or the orchestrator (`triage`, `design`, `decide`, `recovery`, and every runner prompt of a flow session) | The queue head timer of the flow; the safety deadline for a runner prompt that no question claims | `question add`, `shown`, `answer`, `extend` |

## The Queue Head Timer

In a flow (`orchestrator.md`), every critical question goes through the
flow's question queue. The queue timers belong to the conductor and the
driver. The chat only shows each question (`question shown`) and reads the
reply (`question answer`). The queue serves one question at a time:

```
question add ─► queued ─► head (the oldest open question) ─► question shown ─► timer runs
                                                                  │
                     reply ─► question answer ◄───────────────────┤
                     no reply ─► the recommendation (by auto) ◄───┘ at the deadline
```
**Note:** only the head has a running timer, and it starts when the
orchestrator shows it. While a chat watches the flow, no queued question
expires before the user saw it.

- The response time is the `--decision` key of `question add`: `triage`
  (15 min) for one story or an epic, `design` (60 min, reminder 15 min
  before) for the epic draft (also the draft of a design session) and the
  design-review question, `decide` for the implement-or-stop question of a
  SIMPLE flow.
- A runner prompt of a flow session (`queue: true`) has a safety
  deadline: 3 times the `runtime` timeout (30 minutes by default). It is
  built in, not a config key. `runtime = never` gives no safety deadline. A `never` on another key,
  such as `question` or `draft`, does not stop it.
- `question add --session` claims the prompt: the head timer decides for
  it, and the safety deadline waits. A cancelled question gives the
  deadline back; a deadline that passed meanwhile applies at once.
- When nobody claims the prompt, the supervisor sends the registered
  recommendation, else the safe fallback, and logs it `by auto` with
  `safety deadline, no question add`. Free text without a recommendation
  gets no answer: the prompt stays open and still needs input.
- A head that is not shown never expires while a chat watches the flow.
  When no chat watches (no live `flow next`, and no watch ended in the last
  3 min), the conductor starts the timer of the head at its next pass and
  sends one driver notification. A `pending` flow has no conductor yet, so
  the triage head has no deadline until the chat shows it. When the notification fails or the system
  has no tool for it, it also sends the wake line to the chat of the flow. A head with no recommendation gets the
  notification too, but no deadline: it waits for the user. A shown head that
  comes back to a new chat (`REPLAY`) keeps its deadline. A shown head with
  no reply comes back once as `REPOST` ("Reminders" below).
- `question extend <qid> --by 30m` gives more time; `--never` turns the
  auto-answer off.

Agent timer flow:

```
show the form ─► AP ask-timer start --id <flow>-decide --decision decide --text "<the form>"
        │
        ▼
AP ask-timer wait --id <flow>-decide ─┬─ reminder ─► show the whole form again (last), AP notify, end the turn
   (≤ 25 min per call)                ├─ pending  ─► wait again (chunk ended)
                                      ├─ expired  ─► act on the recommendation, log it --by auto
                                      └─ never    ─► no timer: wait for the user
user replies ─► AP ask-timer cancel --id ... ─► act on the reply, log it
```
**Note:** each `wait` call returns within 25 minutes (`--max 1500`), so
background commands in hosts with a 30-minute limit never time out. In
hosts without completion notices, use `--max 60` so a reply is noticed
between calls, and add `--nudge` to `ask-timer start` so a timer process wakes the
chat at the reminder time and at the deadline. A `reminder` result carries the whole stored form as `text`
(`ask-timer start --text`): show it again as the last part, run `AP notify`,
and end the turn ("Reminders of runner prompts" in `hosts.md`).

## Asking

Show every timed question as plain text, as the last part of the last
message, and end the turn ("Showing a Question" in `hosts.md`). Nothing
follows the question. Never use a blocking dialog for it. Always state who waits, the
recommendation and the clock time of the default. For a queue question the
driver builds this form (`text` of `question shown`), so the chat copies it:

```
Question f1.q2: Implement the plan now?
  1. Implement in a new worktree
  2. Implement here, on a new branch
  3. Revise the plan
  4. Stop here
Recommended: Implement in a new worktree (plan accepted, 6 tasks, tests included)
Default: the recommended answer is taken at 16:40 (in 60 min).
Reply a number from 1 to 4. Reply wait for 30 more minutes.
The flow waits for this answer.
```

Use the clock time and the duration. A question with no auto-answer says
that it waits for the user, with no clock time. For runner prompts, read
`auto_answer_in_s` from the report; it is null when auto-answer is off.
A timer that the agent keeps (`ask-timer`) stores the form with `--text`.

## Reminders

Decisions with a reminder (`draft`, `decide`, `design`, `run_start`) get one
message before the deadline. A queue question that has no reminder in the
table gets one when a third of its wait is left (a built-in default, not a
config key). A question with no timer gets none. A reminder shows the
whole form again, never a short line:

- A queue question comes back from `flow next` as `REPOST`. Show its text
  again as the last part, send the push notification, and end the turn.
- A runner prompt raises a `reminder` event, and an agent timer returns
  `reminder` from `wait`. Both carry the whole stored form (`text`). Show it
  again as the last part, run `AP notify --text "<question and time>"`, and
  end the turn. The agent timers post the whole form again at their
  `reminder`.

When the host can notify outside the chat (for example a push notification
tool), use it for every reminder and for the first ask of each question.

## More Time, or None

| User says | Action |
|---|---|
| "wait", "more time", "give me more time", "I'm reading" | A queue question: `AP question answer <qid> --reply "wait"` (30 min more). A runner prompt: `AP extend <session> --prompt <id> --by 30m` (on a prompt that a queue question holds, it moves the timer of that question, and it refuses when that question is already answered). An agent timer: `AP ask-timer extend --id ... --by 30m`. Confirm the new time. |
| "never", "no auto-answer", "I'll answer later", "don't decide for me" | `--never`: no auto-answer for this question |
| "don't wait for me", "decide yourself" | Answer now with the recommendation (`--by agent`), log it |
| "for this run, wait an hour on everything" | Pass `AUTOPILOT_TIMEOUTS` on the next `plan`/`run`, and use `--seconds` on agent timers |

The words of `--reply` for a queue question are: a number or an option text;
a draft's `accept`, `revise: <text>`, `edited` and `reject`; `yes` and `no`;
`recommended` or `default`; `wait` or `more time`; `never` or
`no auto-answer`. Any other reply on a question that needs an option or an
action comes back with `understood: false` and the form again. A free-text
question takes any text.

## Late Replies

A reply after the default was taken cannot change that prompt. Say what
was chosen and when, then apply the wish at the next chance: revise the
draft, edit the plan before the run, stop the run, or note it for the
report. A late "stop" stops the run (`AP stop`).
