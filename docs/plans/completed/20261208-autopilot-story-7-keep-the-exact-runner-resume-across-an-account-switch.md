# Story 7 — Keep the exact runner resume across an account switch

## Overview

A CLI keeps each conversation in the folder of its account. After a switch to another folder, `--resume <id>` finds nothing. Ralphex then does the step again.

`AP resume` will copy the conversation files of the run folder to the new account before the runner starts. The switch, the watchdog and the chat all use `resume`, so all of them get the carry.

```
 AP resume (switch · watchdog · chat)
   stop-orphan ─► check ticked work ─► carry ─► launch ─► rebind ─► record-step
                                         │
                                         ├─ same folder ────► copy nothing
                                         ├─ other folder ───► copy, log "carried"
                                         └─ not possible ───► log "exact resume lost", go on
```

**Note:** the carry is one new step of the `resume` journal. It never stops a resume.

### Answers to the open questions of the epic

| Row | Question | Answer |
|---|---|---|
| 13 | Copy or link? | Copy. The old profile keeps its file. Each profile writes only its own file. This is a built-in rule with no config key. |
| 14 | Does Codex need more than the rollout file? | No. Copy only the rollout files. The Codex source (`main` branch, read on 2026-12-08) asks its state database, then searches `sessions/` for the id in the file name. It does not use `session_index.jsonl` for this. |

Not verified for row 14: codex 0.174.0, and a resume under another account. A rollout holds account fields. `AP probe account-resume` checks both.

### Design decisions

| Point | Decision |
|---|---|
| Which CLIs | The CLIs of `capabilities.tools_used(meta)`, only when the folder of that CLI differs between `meta['account']` and the target. A new `/login` in the same folder copies nothing. |
| Run folders | `meta['repo']`, and for a run also the folder from `place.run_work`. For a run, always add `<repo>/.ralphex/worktrees/<place.plan_branch(meta)>`, also when that folder is gone. The runner removes its own worktree on exit (`use_worktree = true` with `--force`, or `--worktree` in the argv). Compare real paths. |
| "Since the session started" | The `created` time of the first session of the `restore_from` chain. So a second switch also carries an unchanged copy. |
| Claude files | In `projects/<name>/`: `<uuid>.jsonl`, `<uuid>/subagents/*` and `<uuid>/tool-results/*`. Nothing else, so never `memory/`. `<name>` is the run folder path with each character outside `A-Za-z0-9` as `-`. |
| Claude safety check | Skip a conversation whose first recorded `cwd` is not a run folder. For a name over 200 characters, match its first 200 characters and require that `cwd`. |
| Codex files | `sessions/*/*/*/rollout-*.jsonl` whose first line is `session_meta` with a run folder as `cwd`. |
| Links | Skip each symbolic link below the project folder or `sessions/`. When source and target are the same file, count it as already there. |
| A file that exists | It stays. When the old file is larger, log the lost line "the new account keeps an older copy". |
| Nothing to copy | Lost line only for the CLI of the executor. For the review CLI it is normal. |
| CLI does not find the session | Ralphex prints `previous <phase> session no longer exists`. The supervisor reads this line. It logs the lost line only when the folder of the CLI of that phase changed. |
| Quota probe | The copies hold rate limit records of the old account. The probe ignores the copied records. |

## Context

- New modules in `autopilot/skills/autopilot/scripts/autopilot_driver/`: `sessioncarry.py`, `probeaccount.py`
- Small changes: `control.py`, `account.py`, `quotadisk.py`, `patterns.py`, `supervisor/scan.py`, `proberesume.py`, `probe.py`, `cli.py`
- Documents: `references/recovery.md`, `references/driver.md`, `references/hosts.md`, `references/report.md`, `autopilot/README.md`, the epic, `docs/backlog/`
- Path bases in the tasks: module names are in the driver folder above; `references/` is `autopilot/skills/autopilot/references/`
- Related patterns: the `resume` journal (`control.resume_session`), the login mark (`account.record_login`), the lost line of `control.check_work`, `proberesume.py`
- Dependencies: Story 6 (merged). No ralphex or agrouter change.
- Stories 8 and 15 run in parallel. Keep each change to an existing file small and local. Do not edit `doctor.py`, `config-recipes.md` or the setup skill. `cli.py` is near the 600 line limit: add at most 5 lines.

## Hard rules of the user (obey them in every task)

1. Tests and smoke tests never change, write or delete the files the flow works from. This applies above all to `/Users/svtlv/.local/state/autopilot` and `$AUTOPILOT_STATE_DIR`. Never run `rm` on a variable the runner set. A test uses its own fresh `mktemp -d` path in a variable with a NEW name such as `TMP_STATE`, inside one shell call. Never touch plan files or other worktrees from a test. Never delete the folder you work from. A kill test signals only pids that it started.
2. Write nothing in the master checkout `/Users/svtlv/Projects/cc-stuff`. Each file, also each backlog item, goes to this worktree.
3. Autopilot does not depend on Orca: no `orca` command, `ORCA_*` variable or Orca profile is necessary. It does not depend on one agent host: it works in Claude Code, Codex and later hosts, in any terminal.
4. Accounts and login data: never read, copy, change or print a credential or token (files, environment or keychain). Never log in or out. Never write to the real `~/.claude`, `~/.codex`, `~/.config/agrouter`, `~/.config/ralphex` or `~/.config/autopilot`. Tests use fake profile folders in a temp folder and a temp `HOME`. The carry copies conversation files only. Never run `AP probe account-resume` with the real profiles. It is a manual check for the user. Test it here only with fake CLIs. Its real result stays an open manual check in the pull request.
5. Tests pass on Windows, Linux and macOS, with no Claude or Codex login on the machine. Keep them fast: the Windows CI job takes 72 of its 90 minutes. Prefer in-process tests. Add very few kill or real-process tests. Skip the POSIX mode 0600 check on Windows.

## Development Approach

- **Testing approach**: Regular (code first, then tests).
- Complete each task fully before the next one.
- Use only the standard library. Keep the code compatible with Python 3.9. Write state only through the `common` helpers.
- New test modules import `autopilot_fence` and `temp_home`.
- Side findings: fix a small issue inside this scope now. Record each other real issue in `docs/backlog/`.
- **CRITICAL: every task MUST include new or updated tests**
- **CRITICAL: all tests must pass before the next task starts**

## Validation Commands

- `python3 -m unittest discover -s tests`
- `python3 scripts/validate_plugins.py`

## Implementation Steps

### Task 1: Select and copy the session files

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/sessioncarry.py`
- Create: `tests/test_autopilot_carry.py`
- Modify: `references/driver.md` (Code Layout diagram and table), `tests/test_autopilot_durable.py` (`ALLOWED_RAW_WRITES` for the copy into a CLI profile folder)

- [x] add the Claude selection and the Codex selection of the design table, each with a reason text for an unknown layout (no `projects/`, no `sessions/`, an unknown rollout first line)
- [x] add one copy function: temp file in the target folder (mode 0600), keep the source time, then publish with a call that cannot replace (`os.link` on POSIX, `os.rename` on Windows)
- [x] never move, overwrite or delete a file of a profile. Remove only the own temp file
- [x] return `copied`, `kept`, `older` and `problems`. A failed copy does not stop the other files
- [x] write tests with fake profile folders: only files of the run folder, changed since the start; no `memory/`, settings, login file or link; another `cwd` is skipped; old files stay; an existing file stays; mode 0600 (skip on Windows); a long project name; a Windows style path name; an unknown layout; a failed copy
- [x] run project test suite - must pass before task 2

### Task 2: The quota probe ignores copied records

**Files:**
- Modify: `account.py`, `quotadisk.py`, `sessioncarry.py`
- Modify: `references/driver.md` (the importers of `account`)
- Modify: `tests/test_autopilot_carry.py`

- [x] `account.record_carried(path, at)` writes `<state>/quota/carried-<hash of the path>.json`; `account.carried_at(path)` reads it
- [x] both functions normalize the path in the same way before the hash (`os.path.realpath`, then `os.path.normcase`). `sessioncarry` compares real paths, but `quotadisk` scans the unresolved account folder
- [x] the carry records the mark before it publishes a copy, so a kill leaves no copy without a mark
- [x] `quotadisk.newest_record` skips the records of a marked file that are older than its mark
- [x] write tests: a copied `rejected` record of Claude and a copied full window of Codex do not make the new account `limited`; a record that comes after the copy counts; the mark also applies through a linked profile folder (skip when the system cannot make a link)
- [x] run project test suite - must pass before task 3

### Task 3: `resume` carries the files and logs the result

**Files:**
- Modify: `control.py`, `sessioncarry.py`
- Modify: `references/driver.md` (the row `resume` in "The Journaled Operations")
- Modify: `tests/test_autopilot_carry.py`, `tests/test_autopilot_resume.py`, `tests/test_autopilot_switch_run.py`, `tests/test_autopilot.py` (the start record of the fake runner)

- [x] add the step `carry` to `control.RESUME_STEPS`, before `launch`. Replace the Story 7 comment with one call
- [x] the step data holds the key of the target account. `Journal.step` returns the stored data of a marked step and has no unmark call. So when the stored key differs from the key of the target, call the idempotent carry again, outside `Journal.step`
- [x] read the old account, the CLIs, the run folders and the start time of the chain
- [x] add the crash point `resume.carry.file` in `sessioncarry`, after each published copy
- [x] log in `decisions.jsonl` of the old session (kind `recovery`, by `autopilot`): the carry line once for each target, and each `exact resume lost: session not on the new account (<reason>)` once. Log nothing when no folder changes
- [x] catch each error of the carry and log it as the lost line. The resume always goes on
- [x] in the real-process kill matrix of `test_autopilot_resume.py`, leave out the two `carry` crash points, with a comment. Test them in process
- [x] write in-process tests: the files are under the new profile when the launch starts; the same account and a new login in the same folder copy nothing; a Claude run with Codex review carries both; a plan session; the chain start time; a run whose own worktree is gone still carries its files; a newer target after the mark gets the files; a kill at each carry point and after the first file gives no double copy; the report holds the lines
- [x] write in-process tests through `resume` for each lost line: an unknown layout, a failed copy, an older copy and a carry exception. In each case, the resume goes on. Test "nothing to copy" for the CLI of the executor (lost line) and for the review CLI (no lost line)
- [x] for the kill cases, patch `common.crash_point` to raise at the named point. Do not set `AUTOPILOT_CRASH_AT` in process: `os._exit` ends the test run. Raise a subclass of `BaseException`, so the error catch of the carry does not take it
- [x] extend the existing test `test_switch_during_task_restarts_same_argv_once`: the fake runner records at its start whether the carried file exists. The second start must find it under profile B. This proves "before the runner restarts". Add no new real-process test
- [x] run project test suite - must pass before task 4

### Task 4: Log when the runner does not find the carried session

**Files:**
- Modify: `patterns.py`, `supervisor/scan.py`, `sessioncarry.py`
- Modify: `tests/test_autopilot_carry.py`

- [x] add a pattern for the whole runner line `previous <phase> session no longer exists`, with or without `, starting a new session`. `<phase>` can hold a hyphen (`claude-eval`); `codex` is also a phase name
- [x] in `scan_line`, call one `sessioncarry` function. It logs the lost line once, only when the session resumed another session and the folder of the CLI of that phase changed. The CLI is Codex for the phase `codex` and for the Codex executor, else Claude
- [x] write tests: both line forms; the phase `claude-eval`; the same account logs nothing; a `codex` line when only the Claude folder changed logs nothing; agent text that only holds these words logs nothing; a repeated line logs once
- [x] run project test suite - must pass before task 5

### Task 5: Add `AP probe account-resume`

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/probeaccount.py`
- Create: `tests/test_autopilot_probeaccount.py`
- Modify: `probe.py`, `cli.py`, `proberesume.py` (an `env` argument for `run_wrapper`), `references/driver.md` (command table, Code Layout), `tests/test_autopilot_cli.py` when its command table needs it

- [x] the command is `probe account-resume --from <folder|default> --to <folder|default> [--cli claude|codex]`. Without `--cli`, the probe uses `claude`. Equal folders (after the normalization) stop it with exit code 2
- [x] make each of the two account records from `account.current()`, because `account.env_for` changes nothing without all of `account.FIELDS`. Replace only the folder field of the CLI (`claude_config_dir` or `codex_home`). Keep the word `default` as it is. Normalize each other value with `account.folder`
- [x] find the CLI with `toolcheck.lookup`. Run it in a temp folder with `account.env_for` over `hostenv.clean_env()`: the first call with the `--from` record, the second call with the `--to` record
- [x] Claude: `claude -p --output-format json` with the smallest model and one turn, then the same with `--resume <id>`. Codex: `codex exec`, then `codex exec ... resume <id> -`, and read the banner
- [x] between the two runs, carry the files with the functions of `sessioncarry`
- [x] print one JSON result: `ok`, `same_session`, both ids, the carry counts and the error. Delete no file of a profile
- [x] write tests with fake CLIs and fake profiles only: same id for Claude and for Codex; the folder of each of the two calls; no `--cli`; `default` as one of the folders; a session that is not found; another id; a missing CLI; a timeout; equal folders
- [x] run project test suite - must pass before task 6

### Task 6: Verify acceptance criteria

- [x] run `python3 -m unittest discover -s tests` and `python3 scripts/validate_plugins.py`
- [x] run `claude plugin validate ./autopilot` when the `claude` CLI is present
- [x] check that each scope, test and "Done when" item of Story 7 has a test
- [x] check that the new tests use only temp paths, a temp `HOME`, no real login, and no POSIX call without a Windows branch

### Task 7: Update documentation and the backlog

**Files:**
- Modify: `references/recovery.md`, `references/driver.md`, `references/hosts.md`, `references/report.md`, `autopilot/README.md`
- Modify: `docs/designs/completed/20261206-autopilot-limit-recovery.md` (only rows 13 and 14), `docs/backlog/README.md`
- Create: `docs/backlog/20261208-autopilot-carry-older-copy-after-switch-back.md`

- [x] `recovery.md`: what the carry copies; the lost line "session not on the new account" needs no user step; the probe as a manual check, with its cost and the files that it leaves in both profiles
- [x] `driver.md`: the `carry` step, the carry marks and the decision lines
- [x] `hosts.md`: the Claude and the Codex file places, and a host with another store gets the lost line
- [x] `report.md` and `README.md`: the carry in short form
- [x] epic rows 13 and 14: add "**Settled in the Story 7 plan:**" with the answers above
- [x] add the backlog item for the older copy after a switch back (A, B, A), and its README line. Add other real findings in the same way
- [x] `AGENTS.md` needs no change unless a task adds an internal rule
- [x] run project test suite - must pass

## Post-Completion

Manual check for the user, open in the pull request: run `AP probe account-resume` with two real profiles, one time for Claude and one time for Codex. The expected result is `same_session: true`. When Codex does not find the session, record it as a follow-up for row 14.
