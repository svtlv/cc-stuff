# Story 5: Record the account and probe the quota

## Overview

Today `session.json` and the limit episode do not say which account the runner uses. Nothing in `flow.json` says which account the chat uses. So the driver cannot tell a limit of account A from the quota of account B.

This plan adds an account record: the `CLAUDE_CONFIG_DIR` path (or `default`), the `CODEX_HOME` path (or `default`) and the Orca profile id. It never holds a token. It adds two commands, `AP account` and `AP quota-probe`. The probe follows the token budget: it makes no model call unless nothing else answers.

This is Story 5 of `docs/designs/completed/20261206-autopilot-limit-recovery.md`. It depends on Story 1 (merged). Stories 6, 7, 8 and 9 build on it.

## Settled open questions

Each answer is also written in the module docstring of `account.py` or `quota.py`.

| # | Question | Answer |
|---|---|---|
| 9 | Which quota probe? | Built-in order, no config key. Each step that gives no answer goes on to the next step. (1) The reset time in the limit episode of a session with the same account: a future time gives `limited`, a past time gives `free`, with no process started. (2) The CLI's own rate-limit record, read from disk with no call. Claude: `rate_limit_info` (`status`, `resetsAt`) in the transcripts under `<CLAUDE_CONFIG_DIR or ~/.claude>/projects/`. Codex: the nested `rate_limits` of the `token_count` events in the rollouts under `<CODEX_HOME or ~/.codex>/sessions/` (see the Codex rule below). (3) Only when nothing answers: one cheap `claude -p` call (smallest model, no tools, a fixed one-word prompt, with a timeout). Codex has no step 3: with no answer it ends with an error. A model call is made at most once in 10 minutes for one account (cached in the state folder, see Task 5). agrouter's classifier is never called by the probe: it spends classifier tokens, and agrouter 1.0.x prints no `readiness` in decision mode. **Change from the epic:** the epic names agrouter's quota data as step 2. This plan builds no agrouter step now. agrouter's quota check (`sdk-control-usage-v1`) is an undocumented control protocol (stream-json `initialize` and `get_usage`, `skip_behaviors`, `--settings` flags) with a known gap: it reports `not_reported` on the Claude Ultra plan. A copy in autopilot would be a second code base for the same protocol and the same gap. agrouter 1.0.x has no prompt-free quota command. Task 6 writes a backlog item for one; when it exists, the probe adds it as a new step between 1 and 2. Task 6 also records this change in the epic's open-questions row 9. |
| 10 | How to read the Orca profile id? | From `CLAUDE_CONFIG_DIR` when its path ends in `claude-profiles/<id>/home`: the id is `<id>`. Else `default`. The path is normalized (`~` expanded, `..` removed, no symlink resolve). A path equal to `~/.claude` counts as `default`. |

Rules for the account record:

- The record is `{claude_config_dir, codex_home, orca_profile}`. Each value is a path string or `default`.
- The profile label (for logs and messages) is the Orca profile id when it is not `default`, else `claude_config_dir` (`default` or the path).
- `same(a, b)` compares the three fields. Story 6 uses it.
- No token, key or environment value other than these two paths is ever read into the record.

Rules for every probe step (the "no answer" rule):

- A missing, null, renamed or unknown field, an unknown window name, non-JSON output, a malformed line, a timeout, a missing tool or a non-zero exit is "no answer". The probe goes on to the next step. It never raises.
- Only a clear "exhausted" window with a reset time gives `limited`. Only a clear "available" record gives `free`. Anything else is "no answer".
- The JSON output may carry a short `notes` list of the steps that gave no answer and why (for example `limit-episode: no reset time`, `disk-record: no record`). It never holds a raw reply.

The Codex rule (real shape, checked on a rollout of this machine on 2026-12-06): a `token_count` event is `{"timestamp": ..., "type": "event_msg", "payload": {"type": "token_count", "rate_limits": {...}}}`. The `rate_limits` value is `null` in many events (no answer). When it is an object, it holds `limit_id`, `primary` and `secondary`. Each window is `{used_percent, window_minutes, resets_at}` (`resets_at` in epoch seconds; `used_percent` a number). A window that is missing, null or not an object, or has a non-number field, is skipped. The probe uses the newest event that has at least one valid window:

- `limited` when any valid window has `used_percent` of 100 or more and a future `resets_at`. The reset time is the latest `resets_at` among those windows (the account is free again only when every exhausted window is free).
- A window at 100 or more with a past `resets_at` does not count as exhausted.
- Otherwise `free` when the event is younger than 15 minutes (from its `timestamp`), else no answer.
- `limit_id`, `limit_name`, `credits`, `plan_type` and `rate_limit_reached_type` are not used: their values are not stable.

## Context

- Files involved:
  - Create `autopilot/skills/autopilot/scripts/autopilot_driver/account.py` (the record, the label, `same`, `key`, `env_for`, `AP account`). It imports only `common` and `hostenv`, so `limits.py` can import it
  - Create `autopilot/skills/autopilot/scripts/autopilot_driver/chataccount.py` (the chat account of a flow: `record_chat`, the light owner lookup). It imports `account`, `flows` and `common`
  - Create `autopilot/skills/autopilot/scripts/autopilot_driver/quota.py` (the three probe steps, the cache, `AP quota-probe`). It imports `account`, `sessions` (`list_sessions`), `limits` (`parse_reset`), `patterns` and `common`
  - Modify `sessions.py` (`launch_session`, `start_job`), `control.py` (`SESSION_KEYS`), `supervisor/limits.py` (`new_limit`, `wait_out_limit`), `limits.py` (`limit_view`), `flowwatch.py` (`flow_next`), `hooks.py` (`cmd_hook`), `cli.py` (two commands)
  - Docs: `references/limits.md`, `references/driver.md`, `autopilot-setup/SKILL.md` and its references, `autopilot/README.md`, `docs/designs/completed/20261206-autopilot-limit-recovery.md` (open-questions row 9 only), `docs/backlog/20261202-autopilot-supervisor-dies-with-chat.md`
  - Tests: new `tests/test_autopilot_account.py`; `tests/test_autopilot_layout.py` is checked through the `driver.md` table
  - Read only, never change: `/Users/svtlv/Projects/agrouter` (only to name its existing backlog item in Task 6)
- Related patterns:
  - `AGENTS.md` "Large Helper Scripts": entry file stays thin, small modules, no import cycles, standard library only, Python 3.9 syntax, modules under 600 lines. `flows.py` has 597 lines, so no new code goes into it; `chataccount.py` imports `edit_flow` and `load_flow` from it.
  - `hostenv.py` already keeps `CLAUDE_CONFIG_DIR` and `CODEX_HOME` in the clean environment (by inheritance). This story makes the launcher pass them on purpose.
  - Shared helpers are called through their module (`common.run_quiet(...)`), so tests patch one place. The `Supervisor` mixin method set is fixed (`SUPERVISOR_METHODS`), so supervisor code calls `account.*` functions and adds no method.
  - `AGENTS.md` "Autopilot Test Isolation": tests use `AUTOPILOT_LAUNCH_METHOD=popen` and their own temporary state folder.
- Layer position (checked against the imports on 2026-12-06): `account` sits just above `hostenv` in the `driver.md` diagram and imports only `common` and `hostenv`. `limits`, `sessions`, `control`, `supervisor/limits`, `quota` and `cli` import it, so it must not import any of them. `chataccount` sits just above `flows`; `flowwatch` and `hooks` import it. `quota` sits with `sessions`. `account` does not import `sessions`, and `sessions` imports `account`.
- Flags of `claude` that the cheap call uses (checked with `claude --help`, version 2.1.337, on 2026-12-06): `-p`, `--model`, `--effort` (levels `low`, `medium`, `high`, `xhigh`, `max`), `--tools ""` (none), `--no-session-persistence`, `--strict-mcp-config`, `--settings <file-or-json>`. agrouter turns hooks and MCP servers off for its own prompt-free check with the args `--no-session-persistence --strict-mcp-config --settings '{"disableAllHooks":true}'` (`[cli.claude.availability.usage]` in `/Users/svtlv/Projects/agrouter/pkg/config/defaults/config`). The cheap call copies only these two switches (`--strict-mcp-config`, `--settings '{"disableAllHooks":true}'`), so a hook or an MCP server never runs in the probe. It does not copy the control protocol.
- Dependencies: none new. System tools used when present: `claude`. Codex is read from disk only.

## Development Approach

- **Testing approach**: Regular (code first, then tests in the same task).
- Complete each task fully before moving to the next.
- New code goes into `account.py`, `chataccount.py` and `quota.py`; new tests go into `tests/test_autopilot_account.py`.
- Mock the system tools. No test calls a real model, a real `claude` or a real login. A fake `claude` is a small script in a temporary folder at the front of `PATH` (the pattern of the fake runners in `tests/test_autopilot_e2e.py`). Each fake records every start, so a test can count the starts.
- **HARD RULES (user), valid for every task and every test:**
  - Tests never change, write or delete the files the flow works from (the live flow state, plan files, `flow.json` of a real flow).
  - Never run `rm` on `$AUTOPILOT_STATE_DIR` or on any variable that the runner sets.
  - A test uses its own fresh temporary folder, kept in a variable with a NEW name (for example `TMP_STATE`, from `tempfile.mkdtemp()`). It passes the folder as `AUTOPILOT_STATE_DIR` only through `mock.patch.dict`, and removes only that folder.
  - Never touch `/Users/svtlv/.local/state/autopilot`, any worktree's plan files, or the worktrees of other stories.
  - Never delete the working folder.
  - Write nothing in the master checkout `/Users/svtlv/Projects/cc-stuff`. Backlog files go to `docs/backlog/` of this story worktree only. Write nothing in the agrouter repository.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**

## Implementation Steps

### Task 1: Read the account of the environment and add `AP account`

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/account.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/cli.py`
- Create: `tests/test_autopilot_account.py`

- [x] add `current(environ=None)`: the record from `CLAUDE_CONFIG_DIR` and `CODEX_HOME` (an unset or empty value gives `default`; a path equal to the default folder gives `default`), with `orca_profile` from the settled answer 10
- [x] add `label(record)`, `same(a, b)`, `key(record)` (a short hash of all three fields, for cache names) and `env_for(record, base)`: the environment `base` with `CLAUDE_CONFIG_DIR` and `CODEX_HOME` set from the record, or removed when the record says `default` (this is the "on purpose" pass for Task 2). `label(None)` and `label({})` return `unknown` (an old session has no record)
- [x] add `AP account [--json]`: print the record and the label of the current environment. Output holds only the three fields and the label
- [x] import only `common` and `hostenv` in `account.py`
- [x] write the docstring with the settled answer 10 (the answer 9 text goes in `quota.py` in Task 4)
- [x] write tests: no variable gives `default` for all three fields; `CLAUDE_CONFIG_DIR=<tmp>/claude-profiles/p1/home` gives `orca_profile` `p1`; a plain path outside `claude-profiles` gives the path and `orca_profile` `default`; `~/.claude` gives `default`; `CODEX_HOME` set and unset; `same` true and false; `key` differs when only one field differs; `label(None)` is `unknown`; `env_for` sets and removes the two variables and leaves the other variables; `AP account` output is JSON with only the three fields and the label, and a set `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY` and `AGROUTER_CLASSIFIER_API_KEY` value appear nowhere in the output; an import test: the AST of `account.py` imports only `common` and `hostenv` from the package (so it never imports `sessions`, `flows` or `quota`)
- [x] run project test suite - must pass before task 2

### Task 2: Record the account in `session.json` and in the limit episode

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/sessions.py`, `control.py`, `supervisor/limits.py`, `limits.py`
- Modify: `tests/test_autopilot_account.py`

- [x] in `launch_session`, take `account.current()` once and write it as `account` in `session.json`; add `'account'` to `SESSION_KEYS` in `control.py`, so `resume` does not copy the old record and records the account of the environment that resumes
- [x] in `start_job`, build the supervisor environment with `account.env_for(record, hostenv.clean_env())`, so the new supervisor gets the account on purpose and not by inheritance. The supervisor and the runner then run under the recorded account
- [x] log `account: <label>` as a `note` decision in `launch_session` (so every start and every `resume` logs it in the session decisions)
- [x] `new_limit()` and the fallback episode dict in `wait_out_limit` add `account` from the session meta (`self.meta['account']`; an old session with no record gets `account.current()` read from the supervisor environment)
- [x] `limit_view(limit)` takes only the episode dict, so it computes the label itself: `view['account'] = account.label(limit.get('account'))` through the module `account` (`limits.py` imports `account`, which imports only `common` and `hostenv`). An episode with no `account` key (an old session) gives the label `unknown`, never a crash and never a guess
- [x] write tests (fake runner, `AUTOPILOT_LAUNCH_METHOD=popen`, own `TMP_STATE`): a session started under profile A (`CLAUDE_CONFIG_DIR=.../claude-profiles/A/home`) has profile A in `session.json` and in its limit episode (a limit line makes the episode); the same without `CLAUDE_CONFIG_DIR` and `CODEX_HOME` gives `default`; with only `CODEX_HOME` set; `resume` from a chat under profile B records B and not A, and `resume_extra` drops `account`; the supervisor environment holds the recorded values and drops a value that the record says is `default`; the decision log has `account: <label>`; `limit_view` shows the profile label for an episode with a record, and `unknown` for an old episode with no `account` key; with a fake token in the environment, no value of it appears in `session.json`, `state.json`, `decisions.jsonl` or the event log
- [x] run project test suite - must pass before task 3

### Task 3: Record the account of the chat in the flow

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/chataccount.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/flowwatch.py`, `hooks.py`
- Modify: `tests/test_autopilot_account.py`

- [x] add `chataccount.record_chat(flow, chat)`: under `edit_flow`, write `chat_account` (the record from `account.current()`), `chat_account_owner` (the chat id) and `chat_account_at` in `flow.json` when the record or the owner differs from the stored value; never write when both are the same (no needless write). A flow that does not exist raises nothing
- [x] call it from `flow_next` in `flowwatch.py` after the block that updates `owner` and `tab`, and not inside that block (the block runs only when `owner` or `tab` changes; a flow whose owner is already right but has no `chat_account` must still get its record). The chat that watches is in charge, so its account is the chat account
- [x] add the owner lookup `chataccount.flows_of_chat(chat)`: it is a light scan, not `flow_list`. It lists the folders of `<state>/flows` with `os.scandir`, takes the 20 newest by modification time, reads each `flow.json` through `flows.load_flow` (one small file each) and returns the names where `owner` equals `chat`. It builds no session index, no activity and no queue summary. It returns an empty list when `chat` is empty or the folder is missing. Why a new lookup: `flows_needing_attention` returns only flows that no chat watches, and `cmd_hook` returns early when nothing needs attention, so neither can find the flows of a chat that watches. `flow_list` also reads sessions, activity and queues, which is too heavy for every prompt
- [x] call `chataccount.record_chat` from `cmd_hook` for `session-start` and `user-prompt-submit` only (never `stop`), for each flow of `flows_of_chat(chat)`. The call comes right after `chat = data.get('session_id')`, before `runs_needing_attention` and before the early `return` when nothing needs attention, so a chat that watches a healthy flow is still recorded. Wrap it in a try block that ignores every exception: the hook stays fail-open and any error gives no output. A steady chat does no write (the same record), only one scan of at most 20 small files
- [x] state the new-chat rule in the `chataccount.py` docstring and in `driver.md`: the hook writes only for the owner chat. After a profile switch, the new chat has a new id and is not the owner, so its hooks record nothing. Only `flow next` records the account of a new chat (it makes that chat the owner). Until then `chat_account` is the account of the old chat. Story 6 must not trust it for a new chat: it compares `account.current()` of the running chat with `chat_account` only when `chat_account_owner` equals the chat id, and treats a different `chat_account_owner` as "the stored account is stale"
- [x] write tests (the flow lives in the test's own `TMP_STATE`, never in a real flow): `flow next` under profile A records A, the owner id and the time in `flow.json`; a flow whose owner is already right but has no `chat_account` gets one from `flow next`; a new chat under profile B replaces it; the same account does not rewrite the file (the modification time stays); the hook of the owner chat records the account even when no flow needs attention (so the early return is not reached first); the hook of another chat does not record; a new chat that has not run `flow next` records nothing from its hooks, and after `flow next` it does; `flows_of_chat` reads at most 20 folders (make 25 and count the `load_flow` calls), calls no `flow_list` (patch it to raise) and returns only the flows of that chat; the `stop` event never records; a hook error (patch `record_chat` to raise) gives no output and exit 0; `flow.json` holds no token value
- [x] run project test suite - must pass before task 4

### Task 4: `AP quota-probe`, steps 1 and 2 (no model call)

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/quota.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/cli.py`
- Modify: `tests/test_autopilot_account.py`

- [x] write the docstring with the settled answer 9 (including the change from the epic) and the "no answer" rule
- [x] add `AP quota-probe [--cli claude|codex] [--session ID]`. It prints `{ok, status: free|limited, resets_at, resets, resets_in_s, source, model_call, account, cli, notes}`. `--cli` defaults to the executor of the repository config, else `claude`. Each step is a function that returns an answer or `None`; a wrapper turns every exception into `None` and adds a short note. The probe never raises
- [x] step 1, the limit episode: with `--session`, or else the newest 20 sessions, take the newest open episode (`state.json` `limit` set) whose recorded `account` is the same as the current account. An episode with no `account` key (an old session) is skipped: its account is unknown, so it makes no claim, and the probe adds the note `limit-episode: no account record`. An episode whose `resets_at` is empty (`parse_reset` found only text: `resets` is set and `epoch` is `None`) gives no answer for this step and adds the note `limit-episode: no reset time`; the probe goes on to step 2. With `resets_at`: a future time gives `limited`, a past time gives `free`; `source` is `limit-episode`, `model_call` is false, and no process starts
- [x] step 2, the CLI's own record, read from disk with no call and no process. Claude: the newest `rate_limit_info` in the newest few transcript files (read the file tails only). `status: rejected` with a future `resetsAt` gives `limited`; `rejected` with a past time gives `free`; `allowed` or `allowed_warning` younger than 15 minutes gives `free`; an older `allowed` gives no answer. Codex: the newest `token_count` event that has a valid window, with the Codex rule of the Settled section (any window at 100 or more with a future reset gives `limited` with the latest of those resets; else a record younger than 15 minutes gives `free`; else no answer). `source` is `disk-record`, `model_call` is false. Any other shape gives no answer
- [x] never read or print a credential file; the probe uses the CLIs' own login. The output holds no secret and no raw reply
- [x] write tests with a fake `claude` that counts its starts and prints fixtures: an episode with a future `resets_at` gives `limited` with that time and starts no process (the count is zero); an episode with a past time gives `free`; an episode of another account is skipped; an old episode with no `account` key is skipped with the note; an episode with `resets` text and no epoch (`resets_at` empty) gives no answer and the note, and the probe goes on to step 2; step 2 Claude: a transcript with a `rejected` record and a future `resetsAt` gives `limited` with the time, a past time gives `free`, a fresh `allowed` gives `free`, a stale `allowed` gives no answer, a record with a renamed or null field gives no answer; step 2 Codex, with fixtures built from the real nested shape (`payload.rate_limits.primary` and `.secondary`, each with `used_percent`, `window_minutes` and `resets_at`, and `limit_id`): primary at 100 with a future reset gives `limited`; secondary at 100 with a future reset and primary at 44 gives `limited` with the secondary reset; both at 100 gives `limited` with the later reset; a window at 100 with a past reset and the other window low gives `free` when the event is fresh; both windows below 100 and a fresh event gives `free`; the same with an old event gives no answer; `rate_limits` null, a missing `secondary`, a null `primary`, a string `used_percent` and an unknown extra key give no answer or are skipped without a raise; the newest event with a valid window wins over an older `limited` one; no fixture makes the probe raise; the disk steps start no process (the fake count is zero); `notes` holds no raw reply
- [x] run project test suite - must pass before task 5

### Task 5: `AP quota-probe`, step 3 (one cheap call) and the cache

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/quota.py`
- Modify: `tests/test_autopilot_account.py`

- [x] step 3, one cheap call (Claude only). The flags are already checked (see Context). Run `claude -p --model haiku --effort low --tools "" --no-session-persistence --strict-mcp-config --settings '{"disableAllHooks":true}' -- "<a fixed one-word prompt>"` with a timeout and a kill of the process tree on a timeout. Exit 0 gives `free`. Output that matches the limit patterns (`STRONG_LIMIT_RE`, `LIMIT_LINE_RE`) gives `limited` with `parse_reset`. Any other failure (not logged in, offline, timeout) ends with an error that names it; the probe never guesses. `source` is `model-call`, `model_call` is true. The call runs under the environment `account.env_for(current, hostenv.clean_env())`, so it uses the current account
- [x] cache every result of step 3 in `<state>/quota/<account.key(record)>.json` (the hash of all three fields of the record, not only the label), written with `write_json`: `{checked_at, kind: free|limited|error, resets_at, message}`. The cache holds no secret and no raw reply. Rules for what is returned without a second call:
  - `free`: for 10 minutes after `checked_at`
  - `limited`: until its `resets_at`; a `limited` result whose reset is already past is not returned from the cache (the probe asks again, once)
  - `error` (a failed call or a timeout): the same error for 10 minutes, so a failing call is not repeated within 10 minutes either. The output has `cached: true` and `checked_at`
- [x] state the limit of this guard in the docstring: the 10-minute window is what enforces "at most one call per wake-up", because a wake-up is not a stored unit. A wake-up that comes sooner than 10 minutes after a call reuses the cache. A cached `free` can hide a limit that came within the 10 minutes. This is accepted, because steps 1 and 2 run before the cache on every probe: a limit that a runner hit leaves an episode (step 1) or a disk record (step 2) that beats the cached `free`. Only a limit that came in the last 10 minutes with no episode and no disk record stays hidden until the cache ends. The output shows `cached` and `checked_at`, so the caller can see it
- [x] Codex with no answer from steps 1 and 2 ends with an error that says no answer was found; it makes no call and writes no cache
- [x] write tests with the fake `claude` and their own `TMP_STATE`: step 3 gives `free` on exit 0, `limited` with the reset on a limit message, and an error on another failure and on a timeout; the fake gets the flags of the Context (a recorded argument list holds `--tools`, `--no-session-persistence`, `--strict-mcp-config` and the `disableAllHooks` settings); a second probe within 10 minutes makes no second call (the fake counts one start), for `free`, for `limited` with a future reset and for `error`; a cached `limited` with a past reset makes a new call; a cached `free` is beaten by a step 1 episode with a future reset (no call, `limited`); two accounts that differ in only one field use two cache files; a probe with a step 1 or 2 answer never reaches step 3 (the model-call count is zero); `--cli codex` with no answer is an error, starts no process and writes no cache file; the cache file holds no token value
- [x] run project test suite - must pass before task 6

### Task 6: Documentation, README checks and backlog

**Files:**
- Modify: `autopilot/skills/autopilot/references/limits.md`, `autopilot/skills/autopilot/references/driver.md`, `autopilot/skills/autopilot-setup/SKILL.md` (and the setup reference that lists the final advice, found at execution), `autopilot/README.md`, `docs/designs/completed/20261206-autopilot-limit-recovery.md`, `docs/backlog/20261202-autopilot-supervisor-dies-with-chat.md`, `docs/backlog/README.md`
- Create: two backlog items in `docs/backlog/` of this worktree (one file per item)

- [x] `driver.md`: add rows for `account` and `quota-probe` to the Commands table (the layout test checks them against the parser). Add `account.py`, `chataccount.py` and `quota.py` to the module table. Put them in the layer diagram at the real position: `account` on its own line just above `hostenv` (it imports `common` and `hostenv`; `limits`, `sessions`, `control`, `supervisor/` and `quota` import it); `chataccount` just above `flows` (it imports `account` and `flows`; `flowwatch` and `hooks` import it); `quota` on the `sessions · steps` line or just above it (it imports `sessions`, `account`, `limits`, `patterns` and `common`). Do not write that nothing imports them. Keep the **Note:** under the diagram true: each line imports only from the lines below it. Document the `account` key of `session.json` and of the limit episode, and `chat_account`, `chat_account_owner` and `chat_account_at` of `flow.json`, with the new-chat rule of Task 3
- [x] `limits.md`: a new section "Which Account Is Limited": the record, `AP account`, `AP quota-probe` with its three steps in order and its token rule, and the advice: use a separate account for the chat and for the runner, or Codex for the runner in long runs, so a limit of one does not stop the other. Say that the account record is not a token, that the probe reads the disk record of the CLI (it needs no usage numbers from the Claude Ultra plan), that a probe makes at most one cheap call in 10 minutes for one account, and that a cached `free` can hide a limit that is less than 10 minutes old
- [x] setup (`autopilot-setup/SKILL.md` and its reference): add the same advice to the closing summary, as a short note that the user can follow or ignore. Setup writes no config key for it
- [x] `autopilot/README.md`: a short note on the two commands and the advice in the section where the commands are listed. Check whether the file has a "What is new" part; add one line there only when the part exists. Check the root `README.md`: no change is expected (no new plugin, no new install step). Check `AGENTS.md`: no change is expected (the new modules follow the existing package rules)
- [x] epic `docs/designs/completed/20261206-autopilot-limit-recovery.md`: change the open-questions row 9 to the settled order (limit episode, the CLI's own disk record, one cheap call) and add the line "agrouter's quota data is not a step now: see the backlog item for a prompt-free `agrouter quota` command". Change no other row or section
- [x] backlog item `20261202-autopilot-supervisor-dies-with-chat.md`: tick only the "account-sharing advice" criterion that this story completes; leave the file and its README line, because the watchdog criteria stay open. Update the README summary line of that item
- [x] new backlog item (an agrouter note): a prompt-free `agrouter quota --cli claude --json` command and `readiness` in the plain decision JSON of agrouter 1.0.x, so the probe can add an agrouter step between the limit episode and the disk record. It has a section "Related work" that names the existing agrouter item `claude-usage-probe-not-reported-on-some-plans.md`. It does not repeat the Ultra `not_reported` problem
- [x] new backlog item: the account record cannot tell apart accounts that use `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY` or a cloud provider, because the record holds no token. Such accounts all read as `default`. Describe the limit and a safe fix (a non-secret hash of the token as a label)
- [x] confirm that every command row of `driver.md` exists in the parser, and that the module-size, import and command-table tests pass with the three new modules (`python3 -m unittest tests.test_autopilot_layout`)
- [x] run project test suite - must pass before task 7

### Task 7: Verify acceptance criteria

- [x] run `python3 -m unittest discover -s tests` (955 tests, 1 skipped, all pass)
- [x] run `python3 -m unittest tests.test_autopilot_layout` (the module-size, Python 3.9, import and command-table checks) (12 tests, 1 skipped, all pass)
- [x] run `python3 scripts/validate_plugins.py` (4 plugins and 12 shared skills validated)
- [x] run `claude plugin validate ./autopilot` (passed; one warning about a missing plugin icon, not part of this story)
- [x] check that `account.py`, `chataccount.py` and `quota.py` use Python 3.9 syntax only (no `X | Y` types, no `match`) and stay under 600 lines (parsed with feature_version 3.9: 138, 90 and 594 lines)
- [x] check the import direction: `account` imports only `common` and `hostenv`; `chataccount` imports `account`, `flows` and `common`; none of the three imports `sessions` except `quota`; `sessions` imports `account`; no import cycle (a stdlib import of each module in a fresh interpreter, in any order, succeeds) (`account` imports only `common`, which is inside the allowed set; no cycle in 120 import orders)
- [x] check that every new function has a test (the repo has no coverage tool: use a stdlib call trace of `tests/test_autopilot_account.py`) (stdlib trace: all 49 functions run by `tests/test_autopilot_account.py`)
- [x] check that no test wrote outside its own `TMP_STATE` (compare `git status` and the state folder before and after the run; nothing changes in `/Users/svtlv/.local/state/autopilot`) (git status clean; live state changes come only from three live supervisors and the flow watcher, and no test names the live path)
- [x] check the "Done when" list: a session started under profile A records A in `session.json` and in its limit episode; `AP account` names the current profile; `AP quota-probe` starts no process when the limit episode has the reset time; `AP quota-probe` returns `free` and `limited` with the reset time in the tests (covered by the account tests)

## Post-Completion

Manual checks. Do not mark these as tasks:

- On this machine, run `AP account` and `AP quota-probe` under the default profile and under an Orca profile. Check that step 2 reads the real Claude transcript record and the real Codex `rate_limits`, and that no model call happens when a record exists.
- Run `AP quota-probe` once with no episode and no recent record, and check that exactly one `claude -p` call happens and that it stays one turn. Run it again within 10 minutes and check that no second call happens.
- The Orca profile-id rule (`claude-profiles/<id>/home`) comes from the epic. Check it against a real Orca profile folder.
