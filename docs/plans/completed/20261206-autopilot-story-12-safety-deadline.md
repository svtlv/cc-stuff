# Give queued prompts a safety deadline (Story 12)

## Overview

Story 12 of the epic `docs/designs/completed/20261206-autopilot-limit-recovery.md`. It depends on Story 2 (merged).

The story has two parts:

- A queued flow prompt that no `question add` claimed gets a safety deadline. The deadline is 3 times the `runtime` timeout (30 minutes by default).
- `[timeouts] decide = 0` means "do not ask the implement question".

```
queued prompt ──▶ safety deadline (3 x runtime)
     │
     ├─ question add --session ──▶ deadline on hold ──▶ queue head timer decides
     │                                  └─ question cancelled ──▶ deadline applies again
     └─ nobody claims it ────────▶ v1 fallback answer, logged by auto
```

**Note:** the queue records show the claim. The supervisor reads them, so `question add` does not change. The prompt keeps its original deadline. A claim only holds it.

### Answer to the open question of this story

| # | Question | Answer |
|---|---|---|
| 20 | Length of the safety deadline | 3 times the `runtime` timeout (30 minutes). Built-in default, not a config key. `runtime = never` gives no safety deadline. |

### Choices of this plan

| Topic | Choice |
|---|---|
| "The standalone skill" | `autopilot-run`. It is the only standalone skill that starts an `ask-timer` before a run. `autopilot-plan` stays plan-only. |
| Explain step with `decide = 0` | The SIMPLE worker skips it. Its only reader is the `decide` question. The run starts right after the plan review. |
| The `⏩` line in a flow | A worker never talks to the user. It logs the decision on the flow, and `flow next` posts the line once. |
| New command or config key | None. |

## Hard rules of the user (obey them in every task)

1. Tests and smoke tests never change, write or delete the files the flow works from, above all `/Users/svtlv/.local/state/autopilot` and `$AUTOPILOT_STATE_DIR`. Never run `rm` on a variable the runner set. A test uses its own fresh `mktemp -d` path in a variable with a new name such as `TMP_STATE` inside one shell call. Never touch plan files or other worktrees from a test. Never delete the folder you work from.
2. Write nothing in the master checkout `/Users/svtlv/Projects/cc-stuff`. Every file, also backlog items, goes to this story worktree.
3. Autopilot must not depend on Orca: no `orca` command, `ORCA_*` variable or Orca profile is needed.
4. CI runs Ubuntu, Windows and macOS. New tests pass on all three, need no Claude or Codex login, use no real waits longer than a second or two, and stay fast (the Windows job already takes 44 of its 90 minutes).

## Context

- Files involved (paths from `autopilot/skills/`):
  - `autopilot/scripts/autopilot_driver/supervisor/prompts.py`: `handle_prompt` sets no deadline for a queued prompt today. `check_deadline` sends the v1 fallback (`fallback_answer`).
  - `autopilot/scripts/autopilot_driver/{watch,timing,questions,flowwatch}.py`
  - `autopilot/references/{response-times,worker,orchestrator,driver}.md`
  - `autopilot/SKILL.md`, `autopilot-run/SKILL.md`, `autopilot-setup/SKILL.md`, `autopilot-setup/references/reconfigure.md`
  - `autopilot/README.md` (this one path is from the repository root)
- Related patterns: `tests/test_autopilot_questions.py` (`Queue` with a movable clock, `SupervisorQueuePrompts` with `FakeProc`), `tests/test_autopilot_question_rules.py` (tests that read the docs).
- Stories 4, 11 and 13 run in parallel. Story 4 changes `questions.py`, `prompts.py`, `flowwatch.py` and the layout test. Keep each change small and local.
- Side findings: fix a small issue inside this scope now. Record any other real issue as one file in `docs/backlog/`. Read `CLAUDE.md` and `AGENTS.md` first.

## Development Approach

- **Testing approach**: Regular (code first, then tests)
- Complete each task fully before the next one
- Standard library only, Python 3.9 compatible
- **CRITICAL: every task MUST include new or updated tests**
- **CRITICAL: all tests must pass before the next task starts**

## Implementation Steps

### Task 1: Safety deadline for queued prompts

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/prompts.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/watch.py`
- Modify: `autopilot/skills/autopilot/references/driver.md`
- Modify: `autopilot/skills/autopilot/references/response-times.md`
- Modify: `tests/test_autopilot_questions.py`, `tests/test_autopilot_e2e.py`, `tests/test_autopilot_layout.py`

- [x] In `handle_prompt`, give a queued prompt the deadline `3 * runtime timeout` from the session policy, with no reminder. `runtime = never` gives no deadline
- [x] Add a `claimed` check in `watch.py`: a queue record of the flow with this session, this prompt id and state `open` or `answered` (`flows.flow_questions`)
- [x] In `check_deadline`, send no answer while a queued prompt is claimed. Never remove or change its `deadline`. Read the queue only after the deadline, at most every 2 seconds
- [x] A cancelled question does not claim. The original deadline applies again: at that time, or at the next check when it already passed
- [x] In `watch.report`, give `auto_answer_in_s: None` for a claimed queued prompt, so `AP next` shows no safety time for it
- [x] At the safety deadline, send the v1 answer (registered recommendation, else `fallback_answer`). Start the logged reason with `safety deadline, no question add`
- [x] `fallback_answer` gives no answer for free text without a recommendation. Then keep the prompt open, set `needs_input` and send one `needs-input` event
- [x] In `watch.next_text`, a prompt with `needs_input` shows `still needs input: no safe answer at the deadline`, not an auto-answer time
- [x] Fix the `needs_input` field in `handle_prompt`: add it to the ignored fields. Without this, a queued `text` prompt gets a new id after its safety deadline
- [x] In the `next` text of a queued prompt, show the safety answer time and say that `question add` replaces it
- [x] Update `driver.md` (the `next` row and the `supervisor/prompts.py` row) and "The Queue Head Timer" in `response-times.md`
- [x] Update the tests that expect `deadline: None` for a queued prompt, and the function list in the layout test
- [x] Test: no `question add` gives the fallback answer at 30 minutes, one logged `auto` answer, and nothing before that time
- [x] Test: with `question add`, no answer comes at the safety time, the prompt keeps its deadline, and `question shown` starts the queue timer
- [x] Test: cancel the question after the claim. Before the original deadline, the fallback comes at that deadline. After it, the fallback comes at the next check
- [x] Test: a `text` prompt without a recommendation gets no answer at the deadline, keeps its id, and `AP next` says that it still needs input
- [x] Test: `runtime = never` gives no deadline
- [x] Run `python3 -m unittest discover -s tests` - must pass before task 2

### Task 2: `decide = 0` in the driver

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/timing.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/questions.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/flowwatch.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/report.py`
- Modify: `autopilot/skills/autopilot/references/driver.md`
- Create: `tests/test_autopilot_decide.py`

- [x] `parse_duration` reads `now` as 0 (`0` and `0s` give 0 already)
- [x] Add the constant `NOT_ASKED = 'decide = 0'` in `timing.py`. Name `0` in the `about` text of `decide`, so the config template shows it
- [x] In `questions.add`, answer a `decide` question that has a recommendation at once when the timeout is 0: `by auto`, reason `NOT_ASKED`. A question without a recommendation still waits
- [x] Put this rule in one helper that `add` (after `save`) and `sweep` call. A kill between the save and the answer journal then leaves no open question: the next queue call answers it before it shows the head. The helper reads the stored `decision` and `timeout` and skips a stuck journal
- [x] In `report.py`, keep a `NOT_ASKED` decision in `without_user` and leave it out of `timeouts`
- [x] In `flow next`, post `⏩ <text> (decide = 0)` once for each flow decision line with `by auto` and reason `NOT_ASKED`. Keep the count in the flow cursor
- [x] In `flow next`, show a question that `decide = 0` answered as `⏩ <question> → <answer> (decide = 0)`, not as `⏱ ... no reply`
- [x] Update the `question add`, `flow next` and `policy` rows in `driver.md`
- [x] Test: `0`, `0s` and `now` give timeout 0 with no reminder; the default stays 3600 with a 900 reminder
- [x] Test: a `decide` question with `decide = 0` is answered at once by `auto`; with the default it stays open
- [x] Test: stop `add` after it saves the record (a mock makes the answer step fail). The next `poll` gives the `auto` answer and no head
- [x] Test: the worker commands (`AP log --flow ... --by auto --reason "decide = 0"`) make no question; `flow next` posts the line once
- [x] Test: the report lists each `decide = 0` decision (worker log and queue answer) in `without_user` and not in `timeouts`
- [x] Run `python3 -m unittest discover -s tests` - must pass before task 3

### Task 3: The rule for the workers, the skills and setup

**Files:**
- Modify: `autopilot/skills/autopilot/references/{worker,orchestrator,response-times}.md`
- Modify: `autopilot/skills/autopilot/SKILL.md`, `autopilot/skills/autopilot-run/SKILL.md`
- Modify: `autopilot/skills/autopilot-setup/SKILL.md`, `autopilot/skills/autopilot-setup/references/reconfigure.md`
- Modify: `autopilot/README.md`
- Modify: `tests/test_autopilot_decide.py`

- [x] `orchestrator.md`: read `AP policy` at the flow start. Add an "Implement" field to the worker brief (`ask` or `decide = 0`)
- [x] `orchestrator.md`, "Watch the Flow": add a table row for the `⏩ ... (decide = 0)` line: post it as one line; the run starts without the implement question
- [x] `worker.md`, rules for every worker: read `AP policy`. With `decide = 0`, add no `decide` question. Take the place that `AP place` recommends. Log the decision before `AP run`: `AP log --flow <flow> --kind decision --by auto --question "Implement <story or plan>?" --text "Implement <story or plan> → implement in <place>" --reason "decide = 0"`
- [x] `worker.md`: the SIMPLE worker goes from the plan review to the run (no explain step, no question). The story worker uses its story worktree. Run, publish and merge do not change
- [x] `worker.md`: with `decide = 0` and `recommended: null` from `AP place`, do not add a `decide` question. Add a recovery question with no recommendation (so no timer): `AP question add --flow <flow> --from <label> --kind question --question "No place for the run: <why>. Fix it, then reply." --reason "<why>" --decision recovery`. After the reply, run `AP place` again. With a place, go on without asking. With `null`, ask again. A "stop" reply releases the claim and returns `"state": "stopped"`
- [x] `autopilot-run/SKILL.md`: with `decide = 0`, skip the start question and start no `ask-timer`. Start the run, log the decision `--by auto` on the session with the reason `decide = 0`, and post `⏩ Implement <plan> → implement in <place> (decide = 0)`
- [x] `autopilot/SKILL.md`: name the exception in Step 3 and in the "Ask before starting implementation" rule
- [x] `response-times.md`: document `decide = 0` (`0s`, `now`) in the policy part and the overrides
- [x] `autopilot-setup` (Stage 4b and `reconfigure.md`): offer "Ask before each implementation" (default) or "Implement without asking". The second choice runs `AP config-set <file> decide --section timeouts --value 0`. The first removes the key (`AP config-unset`, only when the file exists)
- [x] `autopilot-setup`, after the first choice: read `AP policy`. When the `decide` timeout is still 0 (global config), run `AP config-set .autopilot/config decide --section timeouts --value 1h` and read `AP policy` again. When it is still 0, `AUTOPILOT_TIMEOUTS` sets it: tell the user to change that variable
- [x] `autopilot/README.md`: document `decide = 0` in the tables about implementation and response times
- [x] Tests: the docs carry the rule (both briefs read `AP policy`; the run skill says no `ask-timer` with `decide = 0` and keeps it for the default; setup offers both choices)
- [x] Test: `config-set ... decide --value 0` makes `AP policy` show timeout 0
- [x] Test: with a global `decide = 0` (a temporary `AUTOPILOT_CONFIG`) and a temporary repository, `config-unset` leaves timeout 0, and `--value 1h` in the repository file gives 3600. The setup docs name this check
- [x] Test: the docs name the recovery question for `recommended: null` and the `⏩` watch row; a `recovery` question without a recommendation stays open with no deadline after `question shown`
- [x] Run `python3 -m unittest discover -s tests` - must pass before task 4

### Task 4: Verify acceptance criteria

- [x] Check each "Done when" line of Story 12 against a test
- [x] Run `python3 -m unittest discover -s tests`
- [x] Run `python3 scripts/validate_plugins.py` and `claude plugin validate ./autopilot`
- [x] Check that each new code branch has a test and that no new test waits more than 2 seconds

### Task 5: Close the story

**Files:**
- Modify: `docs/designs/completed/20261206-autopilot-limit-recovery.md`
- Delete: `docs/backlog/20261202-autopilot-flow-prompt-safety-deadline.md`
- Modify: `docs/backlog/README.md`

- [x] In question row 20 of the epic, add: "**Settled in the Story 12 plan:** as proposed. 3 times the `runtime` timeout, built-in, no config key; `runtime = never` gives no safety deadline." Do not change the story table
- [x] Delete the backlog item and only its two README lines. Do not renumber the other items (this prevents merge conflicts)
- [x] Run `python3 -m unittest discover -s tests`
