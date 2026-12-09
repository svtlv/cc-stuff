# Story 6 — Follow an account switch at any stage

## Overview

A user can change the account of the chat at any stage, with or without a limit. Autopilot detects the change and stops each runner session on the old account. It resumes each one on the new account with the same runner argv. It does not wait for the old reset.

There are two forms of a switch: another `CLAUDE_CONFIG_DIR` or `CODEX_HOME`, or a new `/login` in the same folder.

This story gives one detection function and one switch operation. `flow next`, `next` and the hooks call them now. The watchdog (Story 8) calls them later. This story does not build the watchdog (Story 8) or the session-file carry (Story 7).

```
 hooks · start of flow next          next of a flow session (worker or not)
        │ current account (argument)            │ no account: observes nothing
        ▼                                       │
 observe ─► flow.json: chat_account             │
            + account_switch (one write)        │
        │                                       │
        └──────────────────┬────────────────────┘
                           ▼
 switch: runs the PENDING switch with the stored `to` (journal, one step for each session)
        ├─ moved    stop ─► resume on `to` (same argv)   Story 7 adds the carry here
        ├─ blocked  not stopped, tried again on each poll
        ├─ held     stopped, resume refused: the user does a step
        ├─ failed   resume failed: reported, no retry loop
        └─ long-limit  failed on a long limit before: not moved, named with AP resume
                           ▼
 ACCOUNT CHANGED ─► flow recover (workers) ─► REPLAY of the head question
```

**Note:** only the hooks and the start of `flow next` record the account of a flow. Each other process only runs the stored switch. So an old process with the old environment cannot switch back.

### Settled points

| Point | Decision |
|---|---|
| (a) Old account | The write that changes `chat_account` also writes `account_switch = {id, switched_at, to, from: [{part, value, since, until}], sessions: {}}`. `part` is `claude` (folder and `account_id`) or `codex` (home). `until` is the time when the chat left the value. |
| Holder with no flow | One holder for the whole resume chain: the folder of its first session (follow `restore_from`). It keeps `chat-account.json`, `account_switch` and the journal. The chat owns the chain when it owns the newest session of the chain. |
| (b) Who is the chat | A chat id that equals the flow owner. The start of `flow next` with a chat id becomes the owner, as today. A runner process (`AUTOPILOT_SESSION`), a process with no chat id and an unrelated chat never record. |
| Old processes | For a flow, only the hooks and the start of `flow next` observe a folder change. `next` of a flow session observes nothing and runs the pending switch with the stored `to`. Only `next` of a session with no flow observes: without `--worker`, after its owner takeover. |
| Login during a wait | A waiting `flow next` observes a new login only while it holds the watch. The folders of the stored `chat_account` must equal its own folders. |
| (c) Login in the same folder | Only `account_id` differs. The folder has the new login, so each session in it with the old known id moves. No `since` check. |
| (c) Folder change | Each part counts alone. A part of a session moves when its value is in `from` for that part and the session started after `since` (see "Late launch" for `until`). For a session that a switch started, only `follows_chat` (a list of parts) counts. A missing `since` means "always". A separate runner account does not move. |
| (c)/(d) Stop rule | A part moves only when its value differs from the value of that part in `to`. This rule applies to each form of switch and also to `follows_chat`. So after A, B, A a session on A does not move. |
| (d) A, B, A and a second switch | `from` collects the old values and `to` is the newest account. The operation reads the switch again before each session. A newer switch first completes the half-done moves of the older one. |
| (e) `account_id` | The first 12 hex characters of SHA-256 of `oauthAccount.accountUuid`. Source: `$CLAUDE_CONFIG_DIR/.claude.json`, else `~/.claude.json`. `unknown` on one side never counts as a switch. A record with no field is `unknown`. |
| (f) Limit wait | The supervisor ends its wait at once. The new supervisor drops the old limit. |
| (g) Ended sessions | `done`, `failed` and `stopped` sessions do not move. A session that failed on a long limit (`limit.handled_by` is `agent`) also does not move, but the `ACCOUNT CHANGED` block names it with `AP resume <session>`. A lost session that did not end moves only when it is still current: see the next row. |
| Current session | As in `recover.Part`: only the newest session of each story and kind counts. A lost session does not count when its story is `done`, when it is older than the last re-queue of its story, or when its story has a newer session. |
| (h) Codex | A change of `CODEX_HOME` moves only sessions that use Codex, and only the Codex part. The effective review settings and the argv tell which sessions use Codex. A Claude change moves only sessions with the Claude executor. |
| (i) Parallel stories | One switch, journal steps `stop-<session>` and `resume-<session>` for each session. One failed move does not stop the others. |
| Late launch | `account_switch` stays after all moves, and each poll scans again. A session on a left account moves only when it started not more than 120 s (`LATE_LAUNCH_S`) after `until`. This covers a launch from an old process. A later launch is a separate runner account and stays. |

**Epic question 11 (settled):** the new supervisor gets the target record over the clean environment (`account.env_for(record, hostenv.clean_env())`). The watchdog passes the recorded chat account, or the account of the Orca profile when Orca is present.

**Epic question 12 (settled):** a switch stops a run at once. One exception: when `resume` would refuse the session (ticked work with no commit), autopilot does not stop it. It gives the user step and tries again on each poll.

## Context

- Files involved (under `autopilot/skills/autopilot/scripts/autopilot_driver/`):
  - new `acctswitch.py`, new `switchreport.py`
  - `account.py`, `chataccount.py`, `quota.py`, new `quotadisk.py`, `flowcmd.py` (`flow start` only)
  - `control.py` (`resume_session`), `sessions.py` (`launch_session`)
  - `supervisor/core.py`, `supervisor/prompts.py`, `supervisor/restore.py`, `supervisor/__init__.py`, `events.py`
  - `flowwatch.py`, `watch.py`, `cli.py`, `hooks.py`, `recover.py`, `report.py`
- Documents: `autopilot/skills/autopilot/references/*.md`, `autopilot/README.md`
- Epic: `docs/designs/completed/20261206-autopilot-limit-recovery.md`, section "### Story 6" and the parts it names
- Related patterns: Story 2 journals ("Add a Journaled Operation" in `driver.md`), Story 4 `resume_session`, `questions.rebind` and the restore of a lost session, Story 5 account record. Tests: `tests/test_autopilot_resume.py` (in process) and `tests/test_autopilot_resume_kill.py` (real processes, fake runner).
- Dependencies: Stories 1, 2, 4, 5 (merged). No ralphex or agrouter change.
- Stories 13 and 20 run in parallel. Keep each change small and local. Do not edit `doctor.py`, `design.py`, `steps.py` or the setup skill.

## Development Approach

- **Testing approach**: Regular (code first, then tests) for each task.
- Complete each task fully before the next one.
- Standard library only. Compatible with Python 3.9. Write state only through `common.atomic_write`, `write_json`, `append_jsonl` and `make_dirs`.
- Prefer in-process tests. Start real processes only in Task 8.
- Side findings: fix a small issue inside the scope of this plan now. Record each other real issue as a backlog item in `docs/backlog/` (one file for each item) and do not fix it in this plan.
- **CRITICAL: every task MUST include new or updated tests**
- **CRITICAL: all tests must pass before the next task starts**

### Hard rules of the user (obey them in every task)

1. Tests and smoke tests never change, write or delete the files the flow works from, above all `/Users/svtlv/.local/state/autopilot` and `$AUTOPILOT_STATE_DIR`. Never run `rm` on a variable the runner set. A test uses its own fresh `mktemp -d` path in a variable with a new name such as `TMP_STATE`, inside one shell call. Never touch plan files or other worktrees from a test. Never delete the folder you work from. A kill test signals only pids that it started itself. A test never reads the real `~/.claude.json` or a real login (use a temp `HOME`).
2. Write nothing in the master checkout `/Users/svtlv/Projects/cc-stuff`. Every file, also each backlog item, goes to this story worktree.
3. Autopilot does not depend on Orca. No `orca` command, `ORCA_*` variable or Orca profile is necessary. Every switch test runs with none.
4. CI runs Ubuntu, Windows and macOS. New tests pass on all three and need no Claude or Codex login or CLI. Fake the runner with `sys.executable`. Use `pathlib` or `os.path` paths and explicit utf-8. Use no POSIX-only signal without a Windows branch. Use no real wait longer than 1 or 2 seconds. Keep tests fast (the Windows job takes 44 of its 90 minutes).

## Validation Commands

- `python3 -m unittest discover -s tests`
- `python3 scripts/validate_plugins.py`

## Implementation Steps

### Task 1: Temp home for tests and the `account_id` field

**Files:**
- Create: `tests/temp_home.py`
- Modify: `tests/test_autopilot.py`, `tests/test_autopilot_launch.py`
- Modify: `account.py`, `tests/test_autopilot_account.py`

- [x] `tests/temp_home.py`: when `AUTOPILOT_TEST_HOME` names the current `HOME`, do nothing. Else make a temp folder, set `HOME`, `USERPROFILE` and `AUTOPILOT_TEST_HOME`, and remove `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `AUTOPILOT_SESSION`
- [x] remove the folder at exit only in the process that made it, by the path that `mkdtemp` returned
- [x] import it in `tests/test_autopilot.py`: discovery loads this file first, and most test files import it. Add the line to another file only when it runs outside this chain and reaches `account.current()` (`test_autopilot_launch.py`; check `durable`, `taskcommit`, `cli`)
- [x] `account.current()` adds `account_id` (point (e)). A missing, damaged or unreadable file or field gives `unknown`. It never raises. No record, log or output holds the uuid, email or token
- [x] add `account.switched(old, new)` (changed parts `claude`, `codex`), `moved(record, to, parts)` and `describe(record)`. `same()` is false for two known different ids. `key()` includes a known id. `fields_of` and `env_for` accept old records
- [x] write tests: id from the default file and from a config folder; `unknown` cases; no secret in the record; old records compare as before; `switched`, `moved`, `key`
- [x] run project test suite - must pass before task 2

### Task 2: Record the pending switch with the chat account

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/quotadisk.py`
- Modify: `chataccount.py`, `flowcmd.py` (`flow start`), `account.py`, `hooks.py` (`record_chat_account` guard), `quota.py`
- Modify: `references/driver.md` (Code Layout diagram and table: `quotadisk` below `quota`)
- Modify: `tests/test_autopilot_account.py`

- [x] first, make room under the 600-line limit of a module. `quota.py` has 594 lines: move the answer helpers (`number` to `by_time`) and the `disk-record` step to `quotadisk.py`, with no change of behavior. `quota.py` imports the names back. A test patches a name in the module that looks it up. `flows.py` has 597 lines: add no line to it
- [x] `chataccount.observe(holder, current, chat)`: `holder` is a flow id (`flow.json`) or, with no flow, the folder of the first session of the resume chain (`<root>/chat-account.json`)
- [x] add `chataccount.holder_of(sdir)`: the flow of the session, else the root of its `restore_from` chain. `observe`, `resume`, `detect` and the journal use only this holder
- [x] `chat-account.json` holds only accounts that the owner chat observed (its hooks and its `next`). Never take an old account from `session.json`: it is the account of the runner. The first observation records the account with no switch
- [x] on a switch, write `chat_account`, `chat_account_since` and `account_switch` (with `switched_at` and the `until` of each new `from` value) in ONE write under the lock. A second switch adds the old values to `from`, sets the new `to`, `switched_at` and a new `id`, clears `sessions` and `settled`
- [x] `chat_account_since` is `{claude, codex}`: change the time of a part only when its folder changes. The first record has none. Never replace a known `account_id` with `unknown` in the same folder; store a newly known id with no switch
- [x] `flow start` (in `flowcmd.py`, after `start_flow`) records `chat_account` and its owner through `observe` when it has a chat id
- [x] record nothing when `AUTOPILOT_SESSION` is set or there is no chat id. The hooks record only for flows and sessions that the chat owns
- [x] a new login in the same folder writes `<state>/quota/login-<key>.json` (helpers in `account.py`; the key comes from the Claude folder only, not from the id). For `claude`, the `limit-episode` step ignores an episode with `since` older than that time, also one with no `account_id`. The `disk-record` step ignores records older than that time
- [x] write tests: one write holds both, with `switched_at`, also with no session; each session of a resume chain gives the same holder; A, B, A; two switches; the owner rule (runner hook, unrelated chat, no chat id); no `account_id` gives no switch; a standalone session with a separate runner account records no switch from `session.json`; after a login the probe ignores an old `rejected` record and an old episode with no `account_id`
- [x] run project test suite - must pass before task 3

### Task 3: The supervisor stops for a switch

**Files:**
- Modify: `supervisor/prompts.py`, `supervisor/core.py`, `supervisor/restore.py`, `supervisor/__init__.py`, `events.py`
- Modify: `tests/test_autopilot_restore.py`, `tests/test_autopilot_layout.py`

- [x] a new inbox message `{"switch": {...}}`: the supervisor logs the event `switch`, stops its runner and exits. It writes NO end status and keeps `waiting`, `stop_after` and the counters, so Story 4 can restore the session
- [x] after the message, `process_inbox` and `check_deadline` send no more answers. An unsent answer stays for `questions.rebind`
- [x] `sleep_interruptible` ends at once on the message (limit wait, restored wait, backoff). `cmd_supervise` does not linger and sends no wake line
- [x] a runner that ended with code 0 before the stop gives `done`. A user stop wins over a switch
- [x] `restore_state` drops `limit` when the account of the limit tool differs between the old and the new `session.json` (both parts when the limit names no tool)
- [x] `events.event_line` gives one `ACCOUNT CHANGED` line for the `switch` event
- [x] add each new supervisor method to `SUPERVISOR_METHODS` in `tests/test_autopilot_layout.py`, under its mixin
- [x] write tests (in process) for each case above with a fake process and a patched clock
- [x] run project test suite - must pass before task 4

### Task 4: `resume` takes the account as an argument

**Files:**
- Modify: `control.py`, `sessions.py`
- Modify: `tests/test_autopilot_resume.py`

- [x] `resume_session(sdir, meta, account_record=None)`: use the argument; else the target in `<sdir>/switch.json` when its switch id is the current one; else, with an `account_switch` in the holder (`holder_of`), build the target part by part: a part that follows the chat takes `to`, a part that does not keeps `meta['account']`; else `account.current()`. The rule for "follows" is point (c), in `chataccount.py`, so `resume` and `detect` share it
- [x] keep the target in the resume journal data. Until the launch exists, a new argument replaces the stored target (`j.store`). After the launch, the stored target stays
- [x] `launch_session` records `extra['account']` when present, in `session.json`, in the `account:` decision line and for the supervisor environment
- [x] a session that a switch started gets `follows_chat`: the list of parts that follow the chat. It holds the parts of the source, the moved parts, and each other used part whose source value matched the chat account before the switch, also an unchanged part. Later resumes keep it
- [x] mark one point in `resume_session`, after `check_work` and before the `launch` step, with a comment: Story 7 adds the session-file carry there (old `meta['account']`, new `target`)
- [x] write tests: the target wins over the environment; a manual `AP resume` of a half-switched session uses `switch.json`; a separate lost runner keeps its account after a switch; the argv is the same; a Claude session with Codex review that a Claude switch moves keeps `codex` in `follows_chat`
- [x] run project test suite - must pass before task 5

### Task 5: Detection and the journaled switch operation

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/acctswitch.py`
- Create: `tests/test_autopilot_switch.py`
- Modify: `control.py` (`stop_session`), `sessions.py` (`start_session`, `launch_reserved`)
- Modify: `references/driver.md` (Code Layout diagram and table: `acctswitch` between `control` and `flowcmd`; a row in "The Journaled Operations")
- Modify: `tests/test_autopilot_layout.py`

- [x] `detect(holder, current=None)` (read only): the switch (stored, or not yet stored when `current` is given), its point (stage, story, session, task or review round), the sessions to move with their target and the `long-limit` sessions. Apply points (c), (g) and (h), the stop rule, "Current session" and "Late launch". A `stopping` or `stopped` flow moves nothing
- [x] match each part alone (Claude: folder and `account_id`; Codex: home), never the full record. A session uses Claude when its executor is `claude`. It uses Codex when its executor is `codex`, or its external review tool is `codex`: `--external-review-tool` in its argv wins, else the effective config of its repository (`external_review_tool`, `codex_enabled`)
- [x] `switch(holder, current=None)`: with `current`, call `observe` first. Without it, run only the pending switch with the stored `to`. Never read the environment of the process
- [x] record each account change when it is observed, also when no session moves (triage, publish, merge): `observe` appends one decision of kind `switch` (switch id, time, old and new profile, stage, story) to the holder. A pass adds this line when a kill lost it
- [x] run under `op_lock` of the journal `account-switch` with `wait=0`. Catch `common.LockTimeout` and return `busy`: the next poll tries again, and `flow next` does not exit
- [x] journal: params `{switch: id}`, steps `stop-<session>` and `resume-<session>`, data `moves` (source session and parts). Store a move in `moves` before its first side effect. Begin the journal only when it has an open move or a session is ready, so a poll with nothing ready writes nothing
- [x] add `SWITCH_STEPS = ('stop', 'resume')` (the step name prefixes). Add its row to "The Journaled Operations" in `driver.md` and add `acctswitch.SWITCH_STEPS` to the code set of `test_the_journaled_operations_table_lists_the_steps_of_the_code`, else that exact comparison fails
- [x] each pass completes the open moves of the journal FIRST, also when no source session is eligible (`resume_session` can mark the source `stopped` before the marker)
- [x] durable records, used as the `check` of the steps: stop = the supervisor of the source is gone; resume = a session with `restore_from` = source exists and the source has no open `resume` journal. With an open `resume` journal, call `resume_session` to finish it. Never send a second stop or start a second session
- [x] a newer switch takes over: pass `reconcile` to `journal.begin`. It completes each open move of the older journal with the newest `to`, then the new journal starts
- [x] one move: when `uncommitted.resume_lost` refuses a live session, set `blocked` with the full user step and do not stop it. Else write `<sdir>/switch.json` (switch id, parts, target), send the inbox message and wait. Stop a supervisor that stays alive only after its pid token matches (not with `stop_session`). Then call `resume_session(..., target)`. A session with no registered supervisor waits for the next pass
- [x] after the supervisor exits, read the source again. When it has no resume record and reads `done`, `failed` or `stopped`, or the flow is `stopping` or `stopped`, the outcome is `ended` and nothing starts
- [x] coordinate with `AP stop`: a move holds `<sdir>/move.lock` from the store of the move to the end of the resume, and `stop_session` takes the same lock. When a switch moved the session, `stop_session` then stops the newest session that resumed it (after its supervisor registers)
- [x] outcomes go to `account_switch.sessions`. A refusal after the stop gives `held`. A `FlowError`, a refused launch or an `OSError` gives `failed` with its reason. `held` and `failed` get no retry until a new switch `id` or a user `AP resume`. Catch each one so that the next session moves
- [x] a busy lock is not an outcome. `common.LockTimeout` is a subclass of `OSError`, so catch it and `journal.JournalError` BEFORE `OSError`. This applies to the resume, flow and queue locks. The move stays open, also with a new session half recorded, and the next poll tries again
- [x] `start_session` turns a lock timeout into `die`. For a reserved launch (`launch_reserved`), let `common.LockTimeout` through instead. Its callers in `control.py` and `runcmd.py` already catch it
- [x] a session that failed on a long limit gets the outcome `long-limit`: no stop, no resume, one decision line. `long-limit` does not block `settled`
- [x] when a newer session resumed a `held`, `failed` or `blocked` source (a manual `AP resume`), set the outcome to `moved` with that session id
- [x] write `account_switch.sessions` and `settled` under the flow lock (`observe` alone writes `switched_at`), and only when the stored switch `id` is the one of the pass. So an older operation cannot overwrite the newest switch
- [x] capture the JSON that `die` prints to stdout, and restore the working folder after each `resume_session`
- [x] read the pending switch again before each move. Append one decision of kind `switch` when an outcome changes (switch id, old and new session, task or round, outcomes, user steps)
- [x] never delete `account_switch`: set `settled` when no session is left (ready, starting, `blocked`, `held` or `failed`). Each poll scans again, so a session that an old process started during the switch or in the late launch time moves too
- [x] write tests (in process, patched stop and resume): separate runner account stays; `unknown` id; `/login` in the same folder moves a session older than `since`; Codex only change; ended sessions stay; three sessions give one stop step and one resume step each; a Claude switch, then a Codex switch, moves a Codex runner that kept the old Claude folder; argv `--external-review-tool=none` is no Codex user; A, B, A and a switch during a switch end on the newest account with one stop and one resume each
- [x] write the test `test_blocked_session_is_retried_on_every_poll`: no stop, one report, a move after the commit
- [x] write the test `test_refused_after_stop_is_reported_once`: the box is ticked between check and stop; one stop, no loop; after the commit `AP resume` uses `switch.json`
- [x] write the test `test_failed_resume_does_not_stop_other_moves`: a launch error and a refused launch; one attempt each; the other sessions move
- [x] write a test that kills at each crash point of the journal and repeats no stop and no resume (patch `common.crash_point`). Include a kill after `resume_session` and before its marker, with the source `stopped`
- [x] write tests: a newer switch after a stop and before the resume gives one resume on the newest account; an older pass writes no outcome into a newer switch; a switch with no session to move logs one line; a busy lock gives `busy`; a source that ends or gets `AP stop` during the move starts nothing or stops the new session; a session launched after the first scan, inside the late launch time, moves on the next poll; a manual `AP resume` turns `held` and `failed` into `moved`
- [x] write the test `test_settled_switch_back_stops_nothing`: after A, B, A settles, poll again two times; no stop and no resume
- [x] write tests: a run that starts on a left account after the late launch time stays, also after one more switch; a lost session that a newer `run` or `plan` replaced, or of a `done` or re-queued story, stays
- [x] write tests: a busy resume, flow or queue lock (also inside the launch) gives no `failed`, and the next poll completes the move; a `journal.JournalError` does not stop the other moves; a long limit session is `long-limit` and not moved
- [x] write the test `test_second_switch_with_no_flow_is_not_lost`: after a move, a second switch and a switch back before the first observation of the new session both move the newest session
- [x] ➕ add `account-switch` to `recover.OPS` and keep it out of the ops of each `Part` (from Task 7: `test_every_journal_kind_has_a_stage_and_a_command` compares the table in `driver.md`). A damaged switch journal still gives a `blocked` item. The other recover items stay in Task 7
- [x] run project test suite - must pass before task 6

### Task 6: `flow next` and `next` run and report the switch

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/switchreport.py`
- Modify: `flowwatch.py`, `watch.py`, `cli.py`, `acctswitch.py`
- Modify: `references/driver.md` (Code Layout diagram and table: `switchreport` above `acctswitch`, below `flowwatch`)
- Modify: `tests/test_autopilot_flowwatch.py`, `tests/test_autopilot_switch.py`

- [x] `flow next` observes at its start. It runs the pending switch before its first check and on each poll, also one that a hook recorded
- [x] during the wait it observes only a new login, under the watch lock, while it holds the watch, and when the stored folders equal its own. It reads `.claude.json` again only when the file time changes
- [x] `flowwatch.py` (524 lines) is near the 600-line limit. Put the switch report logic in `switchreport.py`; `flowwatch.py` only calls it
- [x] report an `ACCOUNT CHANGED` block from the `switch` lines that the flow cursor did not see. It names the point, each session and its outcome, the full user step of `blocked` and `held`, the reason of `failed`, `AP resume <session>` for each `long-limit` session, and `AP flow recover --flow <flow>`
- [x] `FlowWatch.check` reports no `LOST` for a session that a switch moves now (also from another process: an open move or a held `move.lock`), and none for a `held` or `failed` source
- [x] the first report of each switch `id` gives the open head question again with `REPLAY`. Its state, answer and deadline do not change
- [x] `next` of a flow session observes nothing. It runs the pending switch when the chat is the owner or the worker has an active claim. `next` of a session with no flow, without `--worker`, observes after the owner takeover in `watch()` (a callback of `watch()`), under the rules of point (b). So a new chat id is the owner when it observes
- [x] `watch.py` does not import `acctswitch` (a cycle through `control` and `questions`). `watch()` gets an `until` predicate and `cmd_next` gets a switch callback; `cli.py` passes the callback (➕ it is `switchreport.SessionSwitch`, because it also makes the report; `acctswitch` has only 6 free lines)
- [x] `next` does not report `lost` for a session that a switch moves now. For a moved session it prints `ACCOUNT CHANGED` with `AP next <new> --catch-up`; with `--worker <label>` the command keeps it: `AP next <new> --worker <label> --catch-up`
- [x] write the test `test_old_processes_do_not_flip_back`: after a switch A to B, a worker `next` and an old waiting `flow next` with environment A change nothing and stop nothing
- [x] write tests: report text and cursor; REPLAY with the same deadline; a non-owner `next` and a `next` with no chat id change nothing; a worker `next` gets the replacement command with `--worker` and does not change the session owner; with no flow, `next` from a new chat id and a new account detects the switch; `flow next` gives no `LOST` for a session that another process moves, or for a `held` or `failed` source; the block names a `long-limit` session with `AP resume`
- [x] ➕ `chataccount.observe` gets `login_only`: the folder check of a waiting `flow next` runs again under the flow lock. A hook that records a new folder at the same time wins
- [x] ➕ `next` of a session with no flow prints the full block once (`switch-seen.json`), because its chat has no `flow next`. A new chat hears again about a switch that is not settled
- [x] run project test suite - must pass before task 7

### Task 7: Hooks, `flow recover` and the final report

**Files:**
- Modify: `hooks.py`, `recover.py`, `report.py`, `switchreport.py`
- Modify: `tests/test_autopilot_recover.py`, `tests/test_autopilot_report.py`, `tests/test_autopilot_flowwatch.py`

- [x] hooks (`prompt`, `session-start`; never `stop`): for owned flows and sessions, `observe` and add an `ACCOUNT CHANGED` line with the action. For another chat, only `detect`, with no write. A hook runs no switch (it has 15 s)
- [x] `recover.py` (556 lines) is near the 600-line limit. Put the switch item logic in `switchreport.py`; `recover.py` only calls it
- [x] add `account-switch` to `recover.OPS`, which also feeds `JOURNAL_RE`. Keep it out of the ops of each `Part`, as `answer`. Without this entry, an open switch journal reads as "cannot be read" and gives a `blocked` item
- [x] `flow recover`: a ready session or an open `account-switch` journal gives one item for the chat (`AP flow next --flow <flow> --timeout 0`). Such a session gives no second item
- [x] `flow recover`: `blocked` and `held` give a `blocked` item with the user step. After the commit, `held` gives `AP resume <session>`. `failed` gives `AP resume <session>` with its reason
- [x] `flow recover`: a `blocked`, `held` or `failed` source that a newer session resumed gives no item, also before the next pass writes `moved`
- [x] `flow recover`: for a lost separate runner, `AP resume <session>` keeps its recorded account (Task 4). Test this through the suggested command
- [x] `flow recover`: an active claim with no lease since `switched_at`, and no running command, gets `continue` with a brief (send it to the subagent, else start one with the same label)
- [x] `report`: a `switches` list with one entry for each switch id; keep these lines out of `without_user`
- [x] write tests for each item above. Include an open `account-switch` journal (no `blocked` item) and a switch with no session, after which the old workers get `continue`
- [x] ➕ the hooks say `ACCOUNT CHANGED` to the owner until its watch reports the switch, and only while the flow has work. Another chat gets an offer, and only for work that no chat watches
- [x] ➕ a worker with no lease since the switch has the field `worker_silent` and its own text in `flow recover`. `orchestrator.md` and `driver.md` have the new texts and fields already (a layout test compares them)
- [x] run project test suite - must pass before task 8

### Task 8: "Done when" tests with real processes and the fake runner

**Files:**
- Create: `tests/test_autopilot_switch_run.py`
- Modify: `tests/test_autopilot.py` (the fake runner records `CLAUDE_CONFIG_DIR` and `CODEX_HOME` at each start)
- Modify: `tests/test_autopilot_kill.py` (`run_cli` gets a `timeout` argument; the default stays)
- Modify: `tests/test_autopilot_resume_kill.py` (the limits `WAIT_S` and `CLI_S` of the fixture; `prompt` and `asks_again` move to `SupervisorKilled`)

- [x] add the class `StoryDoneWhen`. Reuse `SupervisorKilled` from `tests/test_autopilot_resume_kill.py` (temp state, `AUTOPILOT_LAUNCH_METHOD=popen`, no `orca` command)
- [x] override the limits of the fixture: `wait` passes a 15 s deadline (not 60 s) to `kill.wait_until`, and `cli` passes a 30 s subprocess timeout (not 120 s)
- [x] remove every `ORCA_*` variable: set each name in `os.environ` with this prefix to `None` in `self.env` (`child_env` filters only a fixed list)
- [x] `test_switch_during_task_restarts_same_argv_once`: the old runner is gone first, the new one has the new environment, no autopilot step repeats
- [x] `test_switch_during_review_round_restarts_same_argv_once`
- [x] `test_switch_during_planning_restarts_same_argv_once`
- [x] `test_switch_with_no_limit_moves_sessions`
- [x] `test_separate_runner_account_does_not_move`
- [x] `test_queue_question_keeps_deadline_across_switch` (same `qid`, deadline and `REPLAY`)
- [x] `test_limited_session_of_profile_a_resumes_from_watch_of_profile_b`: free quota for B, `ACCOUNT CHANGED`, no wait
- [x] `test_login_in_same_folder_moves_sessions` and `test_unknown_account_id_is_no_switch`
- [x] start real processes only where the case needs one; poll with a bounded deadline; add no fixed sleep
- [x] run project test suite - must pass before task 9

### Task 9: Verify acceptance criteria

- [x] run `python3 -m unittest discover -s tests` and `python3 scripts/validate_plugins.py`
- [x] run `claude plugin validate ./autopilot` when the `claude` CLI is present
- [x] check that each point (a) to (i) and each "Done when" item of Story 6 has a test
- [x] check that new tests use only their own temp paths, no POSIX-only call without a Windows branch, and no real login

### Task 10: Update documentation and the backlog

**Files:**
- Modify: `references/limits.md`, `references/orchestrator.md`, `references/recovery.md`, `references/worker.md`, `references/control.md`, `references/driver.md`, `references/report.md`, `autopilot/README.md`
- Modify: `docs/designs/completed/20261206-autopilot-limit-recovery.md`, `docs/backlog/README.md`, `AGENTS.md`
- Delete: `docs/backlog/20261203-autopilot-account-switch-stalls-flow.md`

- [x] `limits.md`, `orchestrator.md`, `recovery.md`: a new chat, "Continue where you left off" or a wake-up checks the account first, then the quota probe. After `ACCOUNT CHANGED` it does not wait for the old reset. A session that failed on a long limit does not move by itself: use `AP resume`
- [x] `worker.md`, `control.md`: follow the new session id after `ACCOUNT CHANGED`; do not run `AP resume` for a session that the switch moves. `report.md`: one line for each switch
- [x] `driver.md`: `account_id`, `account_switch` and its outcomes, `switch.json`, the `account-switch` journal and its crash points. `autopilot/README.md`: the switch in short form
- [x] epic: add "**Settled in the Story 6 plan:**" with the answers to rows 11 and 12, when not already there. Do not edit the story table
- [x] delete the backlog item and its README lines; remove "the account-switch restart" from the open list of the supervisor item in that README
- [x] add one backlog item and README line for each side finding: `CLAUDE_CONFIG_DIR=~/.claude` reads as `default` but the runner reads another `.claude.json`; a new Codex login in the same `CODEX_HOME` is not detected; with no switch record, a manual `AP resume` moves a separate runner session to the account of the command. Add other real findings in the same way
- [x] `AGENTS.md`: add the `tests/temp_home.py` rule under "Autopilot Test Isolation"
- [x] ➕ four more side findings have a backlog item: `AP stop` during a start, the lost owner of a resume, a switch that is not settled, the `session-start` hook. `AccountSwitchDocs` in `tests/test_autopilot_layout.py` checks the documents
- [x] run project test suite - must pass
