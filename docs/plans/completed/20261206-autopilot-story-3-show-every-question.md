# Show every question so the user sees it, without a blocking dialog (Story 3)

## Overview

Story 3 of the epic `docs/designs/completed/20261206-autopilot-limit-recovery.md`. No dependency.

Every timed question of autopilot becomes plain text. It is the last part of the last message of the turn, with a push notification. A blocking dialog (`AskUserQuestion` or an equal tool) is never used for a timed question.

The driver gives the chat the exact text to show. It re-posts a shown question once. It shows a waiting worker as `waiting for you`. It warns when an agent answers a critical question that was never shown.

The design worker explains the epic with `explain-summarize` and passes the result as the details file of the design-review question.

### Answers to the open questions of this story

| # | Question | Answer |
|---|---|---|
| 6 | How does `--reply` read a free reply that is not an option, a number or a known word? | The driver refuses it. It prints `understood: false`, the reason and the plain-text form again, and exits with code 2. The chat asks once more. A free-text question (kind `question`, or a choice with the `Other` option) takes any text as its answer. |
| 7 | When is a shown question with no reply posted again? | Once, at its reminder time from `response-times.md` (`flow next` gives it as `REPOST`). A queue question whose policy key has no reminder gets one when a third of its wait is left. This is a built-in default, not a config key. A question with no timer has no `REPOST`. The "Open question" block covers it. |

**Note:** the one-third rule extends the proposed default for Q7. Without it, the triage question (15 min, no reminder in the table) is never posted again. Change this answer if the literal default is wanted.

## Context

- Files involved (driver, `autopilot/skills/autopilot/scripts/autopilot_driver/`): `questions.py`, `flowwatch.py`, `flows.py` (`status`, `flow_sessions`), `flowcmd.py`, `cli.py`, `wake.py`, `timing.py`. New: `qshow.py`, `waiting.py`, `qnudge.py`.
- Files involved (rules): `autopilot/skills/autopilot/SKILL.md`, `autopilot-plan/SKILL.md`, `autopilot-run/SKILL.md`, `autopilot-design/SKILL.md`, `autopilot-setup/SKILL.md`. References under `autopilot/skills/autopilot/references/`: `hosts.md`, `orchestrator.md`, `response-times.md`, `worker.md`, `monitoring.md`, `preflight.md`, `recovery.md`, `limits.md`, `control.md`, `driver.md`. Also `autopilot/README.md`.
- Tests: `tests/test_autopilot_questions.py`, `tests/test_autopilot_flowwatch.py`, `tests/test_autopilot_flowcmd.py`, `tests/test_autopilot_cli.py`, `tests/test_autopilot_timing.py` (or the file that tests `ask-timer`), `tests/test_autopilot_layout.py` (runs unchanged), new `tests/test_autopilot_waiting.py`, `tests/test_autopilot_qnudge.py` and `tests/test_autopilot_question_rules.py`.
- Size limit: `test_autopilot_layout.py` allows 600 lines for each driver module. `flows.py` has 597 lines, `questions.py` 535, `flowwatch.py` 463 and `flowcmd.py` 174. `flows.py` gets no new lines. New logic goes into `qshow.py`, `waiting.py` and `qnudge.py`. Run `wc -l` on every changed module at the end of each driver task.
- Related patterns:
  - Tests patch a name in the module that looks it up (`mock.patch.object(questions, 'notify')`).
  - Keep the driver in the standard library and compatible with Python 3.9.
  - The `Queue` and `Clocked` test bases move the clock.
  - Reference docs use one rule per place and link to it.
- Dependencies: none. The optional `code-explainer` plugin (`explain-summarize`) is already declared. The fallback stays the compact built-in report ("Finding explain-summarize" in `hosts.md`).
- Side findings: the driver's `wake.notify` does nothing on Windows. This is outside the scope, so Task 6 records it as a backlog item. This story fixes no existing backlog item, so it deletes none.

### Decisions of this plan

- The chat shows a question in this order: `AP question shown <qid> [--notify]` (the timer starts and the driver prints the final text), then the push notification, then the text as the last part of the message, then the turn ends.
- A new `AP notify --text T [--title T]` command sends the driver notification. It serves `question shown --notify` and every timed question that is not in the queue.
- A dialog is allowed only for an untimed question and only when the user wrote in the last 5 minutes. The current turn must have started from their message, not from a background notice or a wake line. Otherwise ask in plain text.
- `AskUserQuestion` stays in `allowed-tools` of `autopilot`, `autopilot-plan`, `autopilot-run` (preflight, missing tools, task description, `plan_pick`) and `autopilot-setup` (installs, keys, logins). `autopilot-design` drops it: a design worker never asks the user, and the standalone and inline modes relay through the queue. The task description question there is plain text.
- No new config key. The reminder fallback and the 5-minute rule are built-in.
- Order in one turn: `question shown --notify --nudge`, then (Claude Code) the background `flow next`, then the text as the last part. The background call is a tool call, so it goes before the text.
- What wakes the chat after it shows a question and ends the turn:
  - Claude Code: the completion notice of the background `flow next`.
  - Codex and any host without such a notice: polling needs an active turn, and the turn is over. `question shown --nudge` starts a detached timer process (`qnudge.py`, no model call). It types one wake line into the owner tab (`wake.wake_argv`, as the supervisor does after a usage limit) at the reminder time and at the deadline. At the deadline it first runs the queue sweep, so the recommended answer is taken. The woken chat runs `flow next` and gets the `REPOST`, or the closed line and the next head. Without a tab that can be typed into, the nudge sends a desktop notification and the reply of the user wakes the chat.
- A head that the chat did not show is not lost. `flow next` records the head in its cursor before the chat shows it. So the first check of every `flow next` call reports an open head again when it has no `shown` time (mark `NOT SHOWN`).
- Dialog and timed question: the standalone runner prompts (`ask-timer`, and the `reminder` line of `next`) follow the same rule. A `reminder` result carries the full stored form (`text`). The chat shows it again as the last part, sends `AP notify`, and ends the turn.

## Development Approach

- **Testing approach**: Regular (code first, then tests) for the driver tasks. The rules task adds a text-lint test, so the docs cannot drift back.
- Complete each task fully before moving to the next.
- Keep the entry file `autopilot.py` free of functions (AGENTS.md "Large Helper Scripts"). New code goes into `qshow.py` and the existing modules, with no import cycle: `qshow` imports only `common`, `timing` and `watch`.
- Write all new doc text in ASD-STE100 style: short sentences, one word for one meaning.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**

## Implementation Steps

### Task 1: The plain-text form and the reply reader

**Files:**

- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/qshow.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/questions.py`, `cli.py`, `tests/test_autopilot_questions.py`
- [x] In `qshow.py` add `plain_form(view, default_in_s)`. It returns the text to show: the question, the numbered options, the recommendation with its reason, the clock time of the default (`timing.clock`), how to answer (a number or words, and `wait` for more time), and the waiting worker.
- [x] Add `waiting_label(sender, story)`: `design-1` gives "The design worker waits for this answer"; `simple-1` gives "The simple worker"; `story-3-r1` gives "The story 3 worker"; `orchestrator` gives "The flow waits for this answer"; any other label gives "Worker <label> waits".
- [x] Add `open_block(view)`: the short "Open question" block (question, numbered options, recommendation, clock time of the default).
- [x] Add `parse_reply(q, text)` for `question answer --reply`. A reply that is a number, an option text, or a word becomes the answer.
  - The words are: a draft's `accept`, `revise: <text>`, `edited`, `reject`; a yes/no question's `yes`/`no`; `recommended` or `default` (the recommended answer); `wait` or `more time` (30 minutes more); and `never` or `no auto-answer` (no auto-answer).
  - Anything else on a question that needs an option or an action is refused (Q6). A free-text question takes the text. The kinds that take free text are `question` and the session-bound `text` kind (the queue also holds it, see `KINDS + ('text',)` in `questions.py`), and a `choice` that has the `Other` option.
- [x] In `questions.view` add `default_in_s`, from the same rules as `start_timer` and `never_expires`. The wait is `extended_s` when set, else the policy `timeout`. A shown question gives the time left. An unshown one gives that wait, as if shown now. It gives `None` when `never_expires` is true: no recommendation, `never` set, or a policy with no timeout. `plain_form` then says "no default: waits for you" instead of a clock time.
- [x] `question shown` also returns `text` (the final `plain_form`). `question list` adds `open_block` for the head.
- [x] `question answer` gets `--reply TEXT`. With `--reply`, `--by` defaults to `user`. A refused reply returns `{"understood": false, "reason": ..., "text": ...}` and exits with code 2. A `wait` reply goes through `extend`.
- [x] Tests: the form has every part (question, numbered options, recommendation, clock time, how to answer, the waiting worker). The labels map as above. `--reply` maps `1`, an option text, `accept`, `revise: tighten it`, `yes`, `wait` and `never`. It refuses an unclear reply on a choice and on a draft, and gives the form again. A free-text question takes a free reply. A session-bound `text` question takes a free reply, and the reply reaches the runner (patch `post_answer` in `questions` and assert the text it sends). `default_in_s` is right for a shown question, an unshown one, an extended one (also `extend` before `shown`), a `never` one, one with no recommendation and one with a policy that has no timeout. `question shown` returns `text`. `question list` returns `open_block`.
- [x] run project test suite - must pass before task 2

### Task 2: Notifications and the re-post

**Files:**

- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/qnudge.py`, `tests/test_autopilot_qnudge.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/questions.py`, `flowwatch.py`, `timing.py`, `cli.py`, `wake.py`, `tests/test_autopilot_questions.py`, `tests/test_autopilot_flowwatch.py`, `tests/test_autopilot_cli.py`, the test file of `ask-timer`
- [x] `wake.notify(title, text)` returns a status string: `sent`, `no-tool` (no `osascript` on macOS and no `notify-send`, or Windows) or `failed` (the command exits with a non-zero code or raises `OSError`). Read what `common.run_quiet` returns before coding. Existing callers ignore the value, so they do not change.
- [x] Pass the title and the text to `osascript` as data, not as script source: `osascript -e 'on run argv' -e 'display notification (item 1 of argv) with title (item 2 of argv)' -e 'end run' <text> <title>`. A quote or a backslash in the title can then not change the script. Stop removing characters from the text. `notify-send` already takes argv items.
- [x] Add `AP notify --text T [--title T]`. It calls `wake.notify` and prints `{"sent": true|false, "status": "sent|no-tool|failed"}`. It exits with code 0 when sent and code 1 when not, so the chat knows to use the host's own tool. Add its cli parser. Task 4 documents it in `driver.md`.
- [x] `question shown <qid> --notify` sends one driver notification with the flow, the story and the question. It sends it also when the question was shown before (`already_shown`: a reminder or a `REPLAY`). The notification text never has more than the question line and the clock time of the default. (Done: `cmd_question_shown` moved from `questions.py` to `qnudge.py`, which imports `questions`, so there is no import cycle. Tests patch `qnudge.notify`.)
- [x] `start_timer`: when the policy has no `remind_before` and the wait is known, remind when a third of the wait is left (Q7). An extended question keeps no reminder, as today.
- [x] `flowwatch`: the first check of every `flow next` call reports an open head again when its `shown` time is empty (mark `NOT SHOWN`, text: "show it, then run `question shown`"), also when the cursor already holds its `qid`. A head that was shown is not repeated by this rule.
- [x] `flowwatch`: a due reminder is the mark `REPOST` (replaces `REMINDER`). `question_lines` prints the plain-text form between two marker lines, with the text to copy as the last part of the message, and a `notify:` line. The `notify:` line says: use `PushNotification` (or the host's equal), or else run `AP question shown <qid> --notify`.
- [x] Add `qnudge.py` and `question shown --nudge`. The nudge is a detached process (start it as the supervisor starts its process; read the launch helper in `common` first). It makes no model call. A lock file in the flow folder keeps one nudge for each question and timer. It sleeps to `remind_at` and types the wake line `autopilot: question <qid> waits: run AP flow next --flow <id>`. It sleeps to the deadline, runs the queue sweep (`questions.list_questions`), and types the wake line again, so the recommended answer is taken even when the chat is idle. It ends when the question is no longer open. A `question extend` makes it read the new times. Without a tab that can be typed into, it calls `wake.notify` instead.
- [x] `ask-timer start` gets `--text T`: the full form the chat showed. `ask-timer wait` returns it as `text` in the `reminder` result, so the chat shows the whole form again. The `reminder` event of `next` for a standalone prompt carries the prompt text the same way.
- [x] A `REPLAY` and a `REPOST` give the full form again. The `next:` line keeps its place before the form, so the form is the last block of the `flow next` text.
- [x] Tests (fake notifier patched in `questions`): one notification for a shown question and one for its reminder, none without `--notify`. A shown question with no answer comes back once as `REPOST`, and not twice. A triage question (no reminder in the policy) gets its `REPOST` at two thirds of its wait. `flow next` text has the form, the `notify:` line and the form as its last block. Update the tests that assert `REMINDER` and `remind_at is None`.
  - `wake.notify` returns `sent`, `no-tool` and `failed` (fake `run_quiet` and `shutil.which`). `AP notify` prints the status and exits with 0 or 1. On macOS the script text has no title and no text, and a title with `"` and `\` goes to argv unchanged.
  - A head that `flow next` reported but the chat never marked `shown` is reported again by the next `flow next` call with `NOT SHOWN`, and not again after `question shown`.
  - Silence end to end (fake clock, fake wake sender): `question shown --nudge` types one wake line at `remind_at`; `flow next` then gives `REPOST`. With no reply, the nudge sweeps at the deadline, the question closes by `auto`, one wake line is typed, and `flow next` gives the closed line and the next head. One nudge runs for each question. Without a tab it sends a notification. It ends after an answer.
  - `ask-timer start --text` then `wait` gives a `reminder` result with `text`.
- [x] run project test suite - must pass before task 3

### Task 3: Waiting workers and unshown critical answers

**Files:**

- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/waiting.py`, `tests/test_autopilot_waiting.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/flowcmd.py`, `flowwatch.py`, `questions.py`, `tests/test_autopilot_flowcmd.py`, `tests/test_autopilot_flowwatch.py`, `tests/test_autopilot_questions.py`. Do not add lines to `flows.py` (597 of 600 lines).
- [x] In `waiting.py` add `waiting_map(flow)`: a map from a worker label to the id of its open question (head first), and a map from a session name to the id of its open bound question. A worker counts as waiting only when both are true: it has an open question, and its lease file (`flows.lease_file`) shows `holding: true`, `command: "question wait"` and `t` newer than `common.WATCH_GAP_S`. An open question alone does not prove that its sender waits: the worker may have died or moved on. A session counts as waiting when it is alive and its prompt is bound to an open question.
- [x] `waiting.py` imports only `common` and `flows` (it reads the queue with `flows.flow_questions`, not through `questions`). `flows.py` does not import `waiting`: no import cycle.
- [x] `flow status` (`flowcmd.cmd_flow_status` calls `waiting.status_view(flow)`, which wraps `flows.status`): each active claim gets `activity: "waiting for you: <qid>"` when `waiting_map` has its worker, else `working`. A worker with an open question but no live `question wait` lease gets `working` and a `question_open: <qid>` field. Add a top-level `waiting_for_you` list. A session whose prompt is in the queue gets `waiting_for_you: <qid>`.
- [x] `flow next`: the header line says `waiting for you: <qid> (worker <label>)` instead of `N open question(s)`, for waiting workers only. The line also shows on `NO NEWS` returns. `flow next --json` has the same data.
- [x] `flow next` update lines: `FlowWatch.report` adds ` · waiting for you: <qid>` to the tag of every update line of a waiting story or session (use `waiting_map`). Update lines of other stories keep their tag.
- [x] `question answer --by agent` on a critical key (`triage`, `design`, `decide`, `limit`, `recovery`) that was never shown returns a `warning` and writes a decision-log line (kind `note`) with the given `--reason`. The answer still goes through, because a pure duplicate of the user's latest message is allowed. The reason is the log.
- [x] `question add --approve-design` returns a `warning` when `--details-file` is missing, not found or empty: write the epic explanation first (Task 5). The question is still added.
- [x] Tests (in `tests/test_autopilot_waiting.py` and the files above): `flow status` shows `waiting for you: <qid>` for a worker with an open question and a live `question wait` lease, and `working` after the answer. A worker with an open question and no lease, a stale lease (older than the watch gap) or a lease of another command shows `working` and `question_open`. A bound session shows `waiting_for_you`. `flow next` header and JSON show it. An update line of a waiting story has the suffix and the line of another story has not. `wc -l flows.py` stays at or below its old count, and `tests/test_autopilot_layout.py` passes. An agent answer to an unshown critical question warns and logs; an agent answer to a shown question or a trivial key does not. The design-review question warns when the details file is missing, not found or empty, and does not warn with a non-empty file.
- [x] run project test suite - must pass before task 4

### Task 4: The rules in the references

**Files:**

- Create: `tests/test_autopilot_question_rules.py` (the reference checks; Task 5 adds the skill checks)
- Modify: `autopilot/skills/autopilot/references/hosts.md`, `orchestrator.md`, `response-times.md`, `worker.md`, `monitoring.md`, `preflight.md`, `recovery.md`, `limits.md`, `control.md`, `driver.md`
- [x] `hosts.md`: add the part "Showing a Question", the single source of the rule, for Claude Code and Codex.
  - Show a timed question as plain text and end the turn at once. The text is the last part of the last message, after every tool call. Nothing follows it.
  - Never use a blocking dialog for a timed question. A dialog is for an untimed question only (missing tool, install, key, login, `plan_pick`, free text), and only when the user wrote in the last 5 minutes.
  - Send a push notification for each shown question and each re-post: `PushNotification` or the host's equal, else `AP question shown <qid> --notify` or `AP notify`.
  - While a head question is open, every reply ends with the "Open question" block, also the answer to an unrelated user message.
  - Show every head that `flow next` gives, also a `REPLAY`. Never answer a shown or critical question `by agent` without showing it, except a pure duplicate that the user's latest message already answers; then log the reason.
  - Change the row "Question tool" of the capability table to match.
  - Add the part "Waking the chat after a question": Claude Code starts `flow next` in the background before the text, and the completion notice wakes the chat. Codex and every host without such a notice use `question shown --nudge`: its typed wake line wakes the chat at the reminder time and at the deadline. Say that a Codex poll needs an active turn, so the turn must not wait for it.
  - Add "Reminders of runner prompts": on a `reminder` result of `ask-timer wait` or a `reminder` event of `next`, show the whole stored form again as the last part, send `AP notify`, and end the turn. `ask-timer start` stores the form with `--text`.
- [x] `orchestrator.md`:
  - "Relay a Question": the new order (`question shown`, then the notification, then the text as the last part).
  - `REPLAY` and `REPOST` give the full text again; a reply goes through `question answer --reply`; the "Open question" block.
  - "Watch the Flow" lists `waiting for you`; "Inline Mode" uses the same order.
  - "The Design-Review Question": the shown explanation (short form, with the file path) comes before the question.
- [x] `response-times.md`: "Asking" shows the form with the clock time and the worker. "Reminders" describes `REPOST` and the one-third fallback. "More Time, or None" lists the reply words. Say that agent timers (`ask-timer`) post the whole form again at their `reminder`.
- [x] `worker.md`: replace the words that name dialogs. A worker never uses a question tool, and says which worker waits. Add the explain step to "Design Worker" (the same step as the SIMPLE worker, with the details file).
- [x] `monitoring.md` (line 90 on, the critical prompt), `preflight.md` (steps 2 to 4: missing tools are untimed, so a dialog is allowed; updates and an incomplete setup are timed, so plain text with the notification), `recovery.md`, `limits.md`, `control.md`: link to "Showing a Question" in each place that asks the user. Say nothing follows the question.
- [x] `driver.md`: document `question answer --reply`, `question shown --notify --nudge`, `AP notify` (its status and exit codes), `ask-timer start --text`, `REPOST`, `NOT SHOWN`, `waiting for you` (with the lease rule), the `warning` of an unshown critical answer and of a missing details file, and `text` and `open_block`.
- [x] Tests: create `tests/test_autopilot_question_rules.py` with the reference checks. `hosts.md` and `orchestrator.md` contain "last part" and "Open question". `hosts.md` contains "Showing a Question", "Waking the chat after a question", `--nudge` and "Reminders of runner prompts". `preflight.md`, `recovery.md`, `limits.md`, `response-times.md`, `monitoring.md` and `control.md` link to "Showing a Question". `response-times.md` and `monitoring.md` say that a reminder shows the whole form again and sends `AP notify`. No reference has an instruction such as "ask with the question tool" for a timed question. `worker.md` and `orchestrator.md` name `explain-summarize`, `--details-file` and the design-review details file. `driver.md` names `--reply`, `--nudge`, `AP notify`, `REPOST` and `NOT SHOWN`.
- [x] run project test suite - must pass before task 5

### Task 5: The rules in the skills, the explain step and the lint test

**Files:**

- Modify: `autopilot/skills/autopilot/SKILL.md`, `autopilot-plan/SKILL.md`, `autopilot-run/SKILL.md`, `autopilot-design/SKILL.md`, `autopilot-setup/SKILL.md`, `tests/test_autopilot_question_rules.py` (created in Task 4)
- [x] Each of the five skills links to "Showing a Question" and keeps its own list of questions with the kind of each (timed or untimed). `autopilot-plan` and `autopilot-run` keep their "show a critical prompt in plain text" steps and add the last-part and notification rule. `autopilot-run` Step 2 (the start question) says the same.
- [x] `autopilot-setup`: "Use the host's question tool when it has one" becomes: use it only when the user wrote in the last 5 minutes, else plain text. Setup questions are untimed.
- [x] `allowed-tools`: keep `AskUserQuestion` in `autopilot`, `autopilot-plan`, `autopilot-run` and `autopilot-setup`. Remove it from `autopilot-design`. Ask for the task description there in plain text.
- [x] `autopilot-design/SKILL.md` Step 5 and Step 6: make "Explain the epic" an explicit step. Use `explain-summarize` on the accepted epic ("Finding explain-summarize" in `hosts.md`, with the same fallback). Write the result to `<flow_dir>/epic-explain.md` and pass it as `--details-file` of the design-review question. Do the same for a draft question when a draft round is large.
- [x] Extend `tests/test_autopilot_question_rules.py` with the skill checks (the reference checks exist since Task 4):
  - `allowed-tools` has `AskUserQuestion` only in the four skills above.
  - Each skill links to "Showing a Question" and says that nothing follows a question.
  - No skill has an instruction such as "ask with the question tool" for a timed question.
  - `autopilot-design/SKILL.md` names `explain-summarize`, `--details-file` and the details file of the design-review question.
- [x] run project test suite - must pass before task 6

### Task 6: Backlog and plugin docs

**Files:**

- Create: `docs/backlog/20261206-autopilot-windows-desktop-notification.md`
- Modify: `docs/backlog/README.md`, `autopilot/README.md`
- [x] Add one backlog item (P3, format of the other items: front matter, Evidence, Acceptance criteria, Related work): `wake.notify` sends nothing on Windows, so a host without a notification tool gets no push for a question there. Link it to the epic story 17 (Windows). Add its line to `docs/backlog/README.md` in priority order.
- [x] `autopilot/README.md`: change the line about the question tool (line 346 area) to the new rule. Add a short part "How questions are shown" with a diagram and a Note (`question shown`, the notification, the text last, the turn ends, the reply goes through `--reply`). Do not write the "What is new in 2.1.0" part (Story 19).
- [x] Tests: `python3 -m unittest tests.test_autopilot_question_rules` still passes, and `python3 scripts/validate_plugins.py` passes with the new files.
- [x] run project test suite - must pass before the last tasks

### Task 7: Verify acceptance criteria

- [x] Run `python3 -m unittest discover -s tests` (all pass). (558 tests, 1 skipped, no failures.)
- [x] Run `python3 scripts/validate_plugins.py` and `claude plugin validate ./autopilot` and `claude plugin validate .`. (All pass. The autopilot plugin has one old warning: no icon.)
- [x] Check the Done-when of the story:
  - No skill or reference tells the chat to use a dialog for a timed question, or to put text after a question (the lint test).
  - The design-review question of a test flow has the explanation (or its fallback) as its details file. Run a test flow in a temporary state dir (a test in `tests/test_autopilot_flowcmd.py`): `flow start --kind complex`, an epic file, the explanation file that the worker step writes (`epic-explain.md`; a second case uses the fallback report text), then `question add --approve-design FILE --details-file <that file>`. Check that `question list` shows `details_file` equal to that path, that the file exists and is not empty, that `flow next` prints its `details:` line, and that no `warning` appears. A second case without the file warns. The doc rule of Task 4 and 5 covers the worker step.
  - The tests of Tasks 1 to 3 pass.
- [x] Check the AGENTS.md rules: every driver module has at most 600 lines (`wc -l`, `flows.py` unchanged), the entry file `autopilot.py` has no functions, `tests/test_autopilot_layout.py` parses the driver as Python 3.9, and no new config key exists.
- [x] No coverage tool is set up in this repository: check by hand that every new function has a test. (A stdlib trace run shows that the tests run all 30 functions of `qshow.py`, `qnudge.py` and `waiting.py`.)

### Task 8: Update documentation

- [x] Update `docs/designs/completed/20261206-autopilot-limit-recovery.md`: in the Story 3 row of the step table set the plan and the branch; record the answers to open questions 6 and 7 (with the one-third fallback). (Done. The State column stays `queued`: the driver owns it. `design check` still gives `ready`.)
- [x] Update `AGENTS.md` only if an internal pattern changed (none is expected: `qshow.py` follows the existing package layout). (No change: `qshow.py`, `waiting.py` and `qnudge.py` follow the existing package layout.)

## Post-Completion

- Manual check in a real Claude Code chat and a real Codex chat: run a flow, see the question as the last text of the message with a push notification, answer with `2`, and see the next head appear.
- Manual check in a host without a notification tool: `question shown --notify` gives a desktop notification on macOS and Linux.
