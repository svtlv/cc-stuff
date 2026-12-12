# Fix the two update lines of the runner output (Story 6)

## Overview
Two lines of the runner output give a wrong update line in the chat.

1. Agent text that starts with `failed:` gives a false `⚠ failed: ...` update. A real runner failure must still give its update line.
2. The agrouter warning `availability unknown:` loses its reason. The runner wraps the reason onto the next line. The update line must hold the reason and explain it in plain words.

The plan settles open question 9 and records the answer (see "Settled rule" below).

## Settled rule (open question 9)
The rule comes from the ralphex source (tag v1.7.0-windows.8, `pkg/progress/progress.go`) and the real logs in `~/.local/state/autopilot/sessions/*/output.log`:

- Agent text comes through `PrintAligned`. The runner wraps it at width W and writes a timestamp on every wrapped line. W is `COLUMNS - 22` (minimum 40). W is 58 when `COLUMNS` is not set and stdout is a pipe, which is the case for the supervisor. The wrapped line loses the indent. The evidence line `self.assertEqual(guard.reason, 'sleep guard` has 51 characters. The word `failed:` would make 59. That is more than 58, so the runner wrapped it.
- The agrouter warning is wrapped by the same rule. `agrouter: warning: claude availability unknown:` has 47 characters. With ` not_reported` it would be 60, which is more than 58.
- The real runner failure lines are `[ts] ERROR: ...` (`Logger.PrintError`, not wrapped), the `error: ...` line of stderr and the footer `Failed: <date> <time> (<elapsed>) - <reason>`. The footer is capitalised and has the date and the elapsed time. A bare `failed: odd')` never has this form.

Rule 1 (footer form, fixes the false `failed:` update): the `Failed:` part of `ERROR_RE` matches only the case-sensitive footer form `Failed: YYYY-MM-DD HH:MM:SS (elapsed) - `. Only this part becomes case-sensitive. Every other alternative of `ERROR_RE` (`ERROR:`, `panic:`, `fatal:`, `error:`, `hit your ... limit`, `API Error: \d{3}`) stays case-insensitive through a scoped flag. This rule alone fixes the backlog case: the wrapped line `failed: odd')` no longer matches. The plan adds no wrap rule to the `ERROR_RE` check. A wrap rule would drop a real `[ts] ERROR: ...` line when the line before it has 51 or more characters, and agent text often fills a line to about 58 characters.

Rule 2 (continuation, router warning only): a line B continues the line A before it when A is a timestamped line of 58 characters or less (after the timestamp) and `len(A) + 1 + len(first word of B)` is more than W. The supervisor uses this rule only to join the reason of a held `availability unknown:` warning (Task 2). It never decides whether a line is a runner failure.

An unwrapped agent line that looks like a runner line (for example `ERROR: test_x` of unittest output) cannot be told apart by the rules above. Task 3 records it as a backlog item and does not fix it here.

## Context
- Files involved:
  - `autopilot/skills/autopilot/scripts/autopilot_driver/patterns.py` (`ERROR_RE`, `ROUTER_WARNING_RE`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/scan.py` (`reader`, `scan_line`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/core.py` (state fields in `__init__`, the user of `ERROR_RE` at line 382)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/events.py` (`event_line`, kind `router-warning`)
  - `autopilot/skills/autopilot/references/driver.md` (the events table, the line for `router_warned`, and the sections "The Runner Environment" and "Grouped Updates")
  - `tests/test_autopilot_grouped.py` (class `RouterWarning`, its `supervisor()` helper)
  - `docs/backlog/20261206-autopilot-false-failed-update.md`, `docs/backlog/20261206-autopilot-router-warning-reason.md`, `docs/backlog/README.md`
- Related patterns: `sel_lines` in `scan.py` already joins a wrapped selection JSON across lines. `FINDINGS_END_RE` and `scan_review` already join wrapped plan review findings. Use the same style.
- Dependencies: none. Keep Python 3.9 compatible code and the standard library only.

## Development Approach
- **Testing approach**: Regular (code first, then tests)
- Complete each task fully before moving to the next
- Rule for every task: a test uses its own new folder from `mktemp -d` (or `tempfile`) and never deletes or writes the autopilot state folder, a flow file or another worktree. Use the existing fixtures (`FlowState`, `tests/autopilot_fence.py`). Never set `AUTOPILOT_STATE_DIR` to a live folder.
- Do not change `core.py` logic for restarts, commits or fetches (see AGENTS.md "Large Helper Scripts"). The new state is in memory only.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**

## Safety rules for every task (autopilot)

- Run each test or smoke test with your own folder: make it with `mktemp -d`, keep it in a variable with a new name (for example `TMP_STATE`) and use it inside one shell call.
- Never delete or write the live autopilot state folder (`~/.local/state/autopilot`), a flow file, the state mirror or the worktree of another story.
- Never run `rm` on this worktree, the state root or the mirror, or on `AUTOPILOT_STATE_DIR` or another variable that the runner set.

## Implementation Steps

### Task 1: Agent text gives no failure update line

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/patterns.py`
- Modify: `tests/test_autopilot_grouped.py` (new class `AgentTextIsNotAFailure`; or `tests/test_autopilot.py` next to the existing `Failed:` fake runner, if the helper fits better)
- Delete: `docs/backlog/20261206-autopilot-false-failed-update.md`
- Modify: `docs/backlog/README.md`

- [x] in `patterns.py`, change `ERROR_RE` so the `Failed:` alternative is case-sensitive and has the footer form (date, time, elapsed). Use scoped flags: `(?i:...)` around every other alternative (including `hit your ... limit` and `API Error: \d{3}`) and no flag for `Failed:`. Add a comment with the ralphex facts of "Settled rule"
- [x] check that the explanation of a failed attempt in `core.py` (`ERROR_RE` at line 382) still finds the footer and `ERROR:` lines. Do not change `scan.py` or `core.py` in this task
- [x] write tests: (a) the two evidence lines `self.assertEqual(guard.reason, 'sleep guard` and `failed: odd')` (with timestamps) give no `error` event and no `⚠ failed` line; (b) a bare unwrapped `failed: 3 tests` line with a timestamp gives no event; (c) a real footer `Failed: 2026-01-01 10:00:01 (1s) - runner: task phase: killed` still gives an `error` event with its reason in the line; (d) `[ts] ERROR: claude execution: signal: killed` still gives an event, also right after a preceding line of 58 characters (the false-negative case of a wrap rule); (e) a long unwrapped line (more than 58 characters) followed by `ERROR: x` still gives an event; (f) the case-insensitive alternatives still match in other case: `You've HIT YOUR usage limit` and `api error: 500` still give their events, and `FAILED: ...` or `failed: ...` without the footer form gives none
- [x] run the existing fake runner tests of `tests/test_autopilot.py` (`Failed:` at line 420) to check that the real failure still ends the attempt with its reason
- [x] delete the backlog file and its line in `docs/backlog/README.md`
- [x] run project test suite - must pass before task 2 (full suite ran: only 3 tests fail, and they fail the same on clean HEAD: `test_autopilot.AutopilotDriver.test_unanswered_prompts_take_recommendation_then_fallback`, `test_next_wakes_once_per_prompt_with_short_text` (Story 7 faults) and the load-only `test_autopilot_launch.ProbeRealProcess` probe test)

### Task 2: Router availability warning keeps its reason

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/patterns.py` (`wrap_width`, `continues_wrapped`)
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/scan.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/core.py` (in-memory fields for the previous line and the pending warning)
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/events.py`
- Modify: `autopilot/skills/autopilot/references/driver.md`
- Modify: `tests/test_autopilot_grouped.py` (class `RouterWarning`)
- Delete: `docs/backlog/20261206-autopilot-router-warning-reason.md`
- Modify: `docs/backlog/README.md`

- [x] in `patterns.py`, add `wrap_width(columns)` (`COLUMNS - 22`, minimum 40, default 58) and `continues_wrapped(prev_raw, raw, width)` (Rule 2). `prev_raw` is a timestamped line with the timestamp removed and its indent kept. `COLUMNS` comes from the `env` passed to the runner (`core.py:262`), not from the supervisor's `os.environ`. Add a code comment: the width of 58 for a pipe and the Windows behaviour rest on the ralphex source (tag v1.7.0-windows.8), which is not in this repo
- [x] in `scan.py`, keep the previous timestamped line (`self.prev_raw`) in `reader`. Give `scan_line` an optional argument for the continuation flag, with a default that keeps every existing direct call of `sup.scan_line(line)` working
- [x] in `scan.py`, when a warning text ends with `:` and the next line continues it (Rule 2), hold the warning (`self.warn_pending`). Join the next line as the reason, then post one `router-warning` event with the full text. Post the held warning alone when the next line is not a continuation (a section, `agrouter:` line, or any new line), at the end of the output (`reader`), and on the next `scan_line` call of any kind. For a runner that goes quiet after the warning, also flush it on a short timer (about 2 seconds) in the existing supervisor tick, so the update line does not wait for the process exit. Keep the rules `router_warned` (one for each run) and the skip of `Classifier routing failed`
- [x] in `events.py`, add a small table of known reasons (`not_reported`: the usage check answered but gave no quota value; the run continues). Make the update line `⚠ Router: claude availability unknown: not_reported. <plain explanation>`. Show an unknown reason as it is, with no explanation
- [x] in `driver.md`, update the `router-warning` entry of the events table and the row of `router_warned` (the reason on the next line, the plain explanation)
- [x] write tests: feed the lines through `reader` (a fake stream with timestamped lines), not through `sup.scan_line(line)`, so the previous line and the continuation flag are set; a test of `continues_wrapped` and `wrap_width` (`COLUMNS=100` changes W) uses the functions directly. The two lines from the evidence (`agrouter: warning: claude availability unknown:` then `not_reported`, then `agrouter: selection:`) give exactly one `router-warning` event with the reason, and its update line holds the explanation; a warning with no next line (end of output) is posted alone; a one-line warning with its reason works as before; a second warning in the same run gives no second event; a held warning is posted when the next `scan_line` call arrives and when the timer passes, with no further line
- [x] delete the backlog file and its line in `docs/backlog/README.md`
- [x] run project test suite - must pass before task 3

### Task 3: Record the side finding

**Files:**
- Create: `docs/backlog/20261209-autopilot-agent-error-line-false-update.md`
- Modify: `docs/backlog/README.md`

- [x] add one backlog item (front matter `worth`, `added`, `finding_key`, `priority: P3`; follow the format of the other items) for an unwrapped agent line that starts with `ERROR:`, `error:`, `fatal:` or `panic:` (for example unittest output). It gives a false `⚠` update, and no rule of the log tells it from a runner line. Name the ralphex change that could fix it (a marker on runner lines) as the related work. Add its line to the README list under "Actionable"
- [x] run `python3 scripts/validate_plugins.py` (it must pass with the new file)
- [x] run project test suite - must pass before task 4 (full suite takes over an hour here; ran the backlog, layout and release test files: all pass)

### Task 4: Verify acceptance criteria

- [x] check that the test with the wrapped heredoc line gives no failure line, that a real failure line gives one, that the two-line router warning gives one update line with the reason (`AgentTextIsNotAFailure` and `RouterWarning` in `tests/test_autopilot_grouped.py` pass)
- [x] check that both backlog files and their README lines are gone (`ls docs/backlog`, `grep` README) (both files are gone; the README holds only the new item of Task 3)
- [x] run the test files of every module changed in this plan, each with `python3 -m unittest tests.test_<module>`; do not run `python3 scripts/run_tests.py` or the kill tests locally: the full suite runs in CI on the pull request (user rule 14:27). The earlier full run of this task is done; its failures were load timeouts and known base failures (`tests.test_autopilot_grouped` and `tests.test_autopilot_layout`: 125 tests pass; `tests.test_autopilot`: 218 tests pass)
- [x] run `python3 scripts/validate_plugins.py` and `claude plugin validate ./autopilot` (both pass; the only warning is the missing plugin icon)
- [x] run the layout test (`tests/test_autopilot_layout.py`): no new module was added, so the Code Layout table of `driver.md` stays as it is (the layout test passes)

### Task 5: Update documentation

- [x] in `autopilot/skills/autopilot/references/driver.md`, add the settled rule (footer form for `Failed:`, continuation for the router warning only) in the existing section "Grouped Updates" (the section of the update lines; or add a short subsection "Runner Lines" under "The Runner Environment" if the text does not fit), and record the answer to question 9
- [x] in the epic `docs/designs/completed/20261209-autopilot-ralphex-design-step.md`, write the answer to question 9 in the open questions table
- [x] do not change the version or the release notes (Story 8 does it)
