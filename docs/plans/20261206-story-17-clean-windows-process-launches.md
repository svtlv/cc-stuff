# Story 17: Clean Windows process launches

## Overview

Two Windows problems get fixed. First, the runner starts in a visible console window, and a user who closes the window stops the run. Second, PowerShell commands fail when `PSModulePath` comes from PowerShell 7 and the command runs in Windows PowerShell 5.1. This plan adds `CREATE_NO_WINDOW` to the runner launch, adds one shared helper for the PowerShell argv and environment, updates the install rows, writes the note for the agrouter repository, and deletes two finished backlog items.

## Hard rules of the user (obey them in every task)

1. Tests and smoke tests never change, write or delete the files the flow works from, above all `/Users/svtlv/.local/state/autopilot` and `$AUTOPILOT_STATE_DIR`. Never run `rm` on a variable the runner set. A test uses its own fresh `mktemp -d` path in a variable with a new name, such as `TMP_STATE`, inside one shell call. A test never touches plan files or other worktrees. Never delete the folder you work from.
2. Write nothing in the master checkout `/Users/svtlv/Projects/cc-stuff`. Every file, also backlog items, goes to this story worktree.
3. Autopilot must not depend on Orca: no `orca` command, `ORCA_*` variable or Orca profile is needed.

## Context

- Files involved:
  - `autopilot/skills/autopilot/scripts/autopilot_driver/common.py` (`NO_WINDOW`, `run_quiet`, `detach_kwargs`, `kill_tree`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/core.py` (`Supervisor.spawn`, line 163)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/routerlog.py` (`process_table`, `WINDOWS_PROCESSES`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/probe.py` (`process_command`, line 158)
  - `autopilot/skills/autopilot-setup/references/install.md` (Windows rows, lines 48 and 68)
  - `autopilot/skills/autopilot/references/windows.md` ("Stop, Review Skip and Recovery")
  - `docs/backlog/` (two items to delete, one agrouter note to add, `README.md` index)
  - `tests/test_autopilot.py` (the Windows spawn test near line 1257), `tests/test_autopilot_launch.py` (`ProbeIdentity`, near line 2378), `tests/test_autopilot_report.py` (process tree test, near line 257)
- Related patterns:
  - `common.NO_WINDOW` already hides the console of other driver children.
  - Tests patch `common.WINDOWS` and `common.run_quiet` and call helpers through their module (`common.run_quiet(...)`), as AGENTS.md asks.
  - Backlog notes for agrouter use the file name `YYYYMMDD-agrouter-<slug>.md` and sit in the "agrouter" lines of `docs/backlog/README.md`.
- Dependencies: Story 1 is merged. No new external dependency. Keep the standard library only and keep Python 3.9 compatibility.

## Development Approach

- **Testing approach**: Regular (code first, then tests)
- Complete each task fully before moving to the next
- Tests patch `common.WINDOWS`. They never start a real Windows process, a real supervisor or `launchctl`.
- A test that needs a state folder uses its own temporary folder. It never sets or deletes `AUTOPILOT_STATE_DIR`.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**

## Implementation Steps

### Task 1: One helper for the PowerShell argv and environment

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/common.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/routerlog.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/probe.py`
- Modify: `tests/test_autopilot_launch.py`, `tests/test_autopilot_report.py`

- [x] add `common.powershell_command(script)` that returns `(argv, env)`: use `pwsh` when `shutil.which('pwsh')` finds it (env `None`), else `powershell` with a copy of `os.environ` without `PSModulePath` (match the key case-insensitively); argv is `[exe, '-NoProfile', '-NonInteractive', '-Command', script]`
- [x] make `routerlog.process_table` and `probe.process_command` call this helper and pass `env=` to `common.run_quiet`
- [x] update `ProbeIdentity.test_the_windows_command_is_a_win32_process_query` to the new behaviour; it now asserts `argv[0] == 'powershell'` only with `common.shutil.which` patched, so it does not depend on the `PATH` of the host
- [x] add tests for the Windows process-table call (each one patches `common.shutil.which`, so the result does not depend on the host): argv with and without `pwsh`, `PSModulePath` absent from the env (also with a lower-case key), other variables kept, `pwsh` call has no env change, and the POSIX call stays `ps -A -o pid=,ppid=`
- [x] add a test for the helper alone (both branches), with `shutil.which` patched
- [x] run project test suite - must pass before task 2

### Task 2: Start the runner without a console window

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/common.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/core.py`
- Modify: `autopilot/skills/autopilot/references/windows.md`
- Modify: `tests/test_autopilot.py`

- [x] name the flag once in `common` (`CREATE_NO_WINDOW = 0x08000000`) and build `NO_WINDOW` from it
- [x] in `Supervisor.spawn`, set `creationflags` to `subprocess.CREATE_NEW_PROCESS_GROUP | common.CREATE_NO_WINDOW` on Windows; POSIX stays `start_new_session`
- [x] check that the supervisor sends no console control event on Windows (grep for `CTRL_BREAK_EVENT`, `send_signal`, `GenerateConsoleCtrlEvent`); stop, the external-review break and restart must use only `kill_tree` (`taskkill /T /F`)
- [x] state in `windows.md` that the runner and its Claude and Codex children open no window (they share the hidden console), and that stop uses `taskkill`
- [x] add a test that checks the `creationflags` of the Windows runner launch (patch `common.WINDOWS`, `subprocess.CREATE_NEW_PROCESS_GROUP` with `create=True`, `subprocess.Popen` and `threading.Thread`); keep a POSIX test with `start_new_session` and no `creationflags`
- [x] add a test that `kill_child` and `break_external_review` call `common.kill_tree` on Windows (patch `common.WINDOWS`); in the same test patch `os.kill` and `os.killpg` and assert they are not called
- [x] run project test suite - must pass before task 3

### Task 3: Windows install rows use `pwsh` first

**Files:**
- Modify: `autopilot/skills/autopilot-setup/references/install.md`
- Modify: `tests/test_autopilot_layout.py` (no test reads `install.md` today; this task adds the first one there)

- [x] in the Windows rows for ralphex.windows and agrouter, tell the chat to run the PowerShell command with `pwsh` when it exists, else with `powershell.exe` after removal of `PSModulePath` from its environment; give one example for Git Bash and one for PowerShell
- [x] keep the table cells short; put the shared explanation in one note under the tables
- [x] add a new test in `tests/test_autopilot_layout.py` that reads `install.md` and checks that both Windows rows and the note name `pwsh`, `powershell.exe` and `PSModulePath`
- [x] run project test suite - must pass before task 4

### Task 4: Backlog: agrouter note and deletions

**Files:**
- Create: `docs/backlog/20261206-agrouter-installer-get-filehash.md`
- Delete: `docs/backlog/20261203-autopilot-windows-runner-console-window.md`
- Delete: `docs/backlog/20261203-autopilot-windows-powershell-module-path.md`
- Modify: `docs/backlog/README.md`
- Modify: `docs/backlog/20261206-autopilot-windows-desktop-notification.md` (lines 33-34 link to both deleted files; remove or change these two links)

- [x] write the agrouter note as a backlog item (`worth: yes`, `priority: P3`, no `where` in this repository): evidence from the ATH-2391 Windows run (`Get-FileHash is not recognized`), and the request that `install-windows.ps1` call `Microsoft.PowerShell.Utility\Get-FileHash` by its module name or fall back to `certutil -hashfile`; add its line to the agrouter lines of the README
- [x] delete the two finished items and their README lines; renumber the ordered list
- [x] remove or change the two links in `20261206-autopilot-windows-desktop-notification.md` (lines 33-34)
- [x] grep the repository for further links to the two deleted file names and fix each link (do not touch `docs/plans/completed/` or the epic design text)
- [x] if the existing layout or backlog tests count items or check links, update them; run the backlog link check in the tests (no such test existed; added `BacklogLinks` in `tests/test_autopilot_layout.py`)
- [x] run project test suite - must pass before task 5

### Task 5: Verify acceptance criteria

- [x] run `python3 -m unittest discover -s tests` (1108 tests, OK, 1 skipped)
- [x] run `python3 scripts/validate_plugins.py` (passed)
- [x] run `claude plugin validate ./autopilot` (passed; only an icon hint)
- [x] check the test set against "Done when": Windows `creationflags` of the runner launch, and environment and argv of the Windows process-table call
- [x] check `git status` shows changes only in this worktree and no change to state folders or other worktrees

### Task 6: Update documentation

- [x] add one line to the "PowerShell Setup Commands" section of `autopilot/skills/autopilot/references/windows.md`: the chat uses `pwsh` first, else `powershell.exe` without `PSModulePath`, as in `install.md`
- [x] update `autopilot/README.md` only if it describes the Windows launch or the install rows (check with grep; updated the host-ends-the-chat row and the install step)
- [x] record any other real issue found during the work as one backlog item per issue in `docs/backlog/` and add it to the README; do not fix it in this plan (no other issue found)
- [x] AGENTS.md and CLAUDE.md need no change unless a new internal pattern appears (no new pattern)

## Post-Completion

- Send the agrouter note to the agrouter repository (the fix is outside this repository).
- A real Windows host check (close no window, stop and restart a run) stays for the user; tests here only patch Windows behaviour.
