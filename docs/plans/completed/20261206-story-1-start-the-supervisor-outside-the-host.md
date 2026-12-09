# Story 1: Start the supervisor outside the host

## Overview

Today the supervisor (`autopilot.py _supervise`) inherits the chat environment, including `ORCA_*` and `CLAUDE_CODE_*` values. Orca then seems to kill it, with the runner, when the chat ends. This plan starts the supervisor in a clean environment as a user job, outside the chat. It holds an idle-sleep assertion while a run is active. It adds the probe `AP probe host-lifetime`, which checks what survives the end of a chat.

This is Story 1 of `docs/designs/completed/20261206-autopilot-limit-recovery.md`. It depends on no other story. Stories 5, 8 and 17 build on it.

## Settled open questions

Each answer is recorded here and in the module docstrings.

| # | Question | Answer |
|---|---|---|
| 1 | macOS job command | A LaunchAgent plist per session (`<session>/supervisor.plist`), loaded with `launchctl bootstrap gui/<uid>`. Second try: `launchctl submit`. Last: today's detached `Popen`. The plist sets `AbandonProcessGroup`, so launchd never kills the runner when the supervisor exits. The supervisor runs `launchctl bootout` on its job at its very end. |
| 2 | Variables of the clean environment | Remove `CLAUDECODE`, `ORCA_*`, `CLAUDE_CODE_*`, `CODEX_THREAD_ID`, `CODEX_SANDBOX*`, `GEMINI_CLI` and `OPENCODE`. Keep everything else, so `PATH`, `CLAUDE_CONFIG_DIR` and `CODEX_HOME` stay. One refinement: keep the four `CLAUDE_CODE_*` account and provider values `CLAUDE_CODE_OAUTH_TOKEN`, `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX` and `CLAUDE_CODE_USE_FOUNDRY`. Without them, a token or cloud-provider login would break. These four values are account or provider settings, not session variables. The "Done when" criterion means session variables: an empty `host_vars` list proves that no session variable remains. `session.json` also lists the kept account names (names only, no values) in `kept_account_vars`, so a reader sees the exception. An Orca chat sets none of the four, so `kept_account_vars` is empty in the "Done when" test. |
| 3 | Linux inhibitor follows the supervisor | `systemd-inhibit --what=idle --mode=block --who=autopilot --why=<text> tail --pid=<supervisor pid> -f /dev/null`. The supervisor starts it, and `tail` ends when the supervisor pid is gone, also after `SIGKILL`. None when `systemd-inhibit` or `tail` is missing. The epic names `idle:sleep`, but a `sleep` block lock also blocks `systemctl suspend` of the user, and `limits.md` and `doctor` promise that a user sleep still works. So the lock takes only `idle`: it stops the automatic idle action and leaves a manual suspend and the lid close free. A desktop that suspends by its own timer without the `idle` lock can still sleep. `limits.md` says so. |

More decisions:

- The environment reaches the supervisor in one of two ways. Where the launcher starts the process itself (the `Popen` method and the Windows breakaway), it passes the clean environment directly as `env=` to `Popen`. No file holds a secret there: a mode `0600` file is not private on Windows. Where a service manager starts the process (`launchd`, `launchctl submit`, `systemd-run`), the launcher writes the clean environment to `<session>/supervisor.env`, created with `os.open(..., O_CREAT | O_EXCL, 0o600)`. No secret appears in a plist, a unit property, argv or `ps`. The plist is deleted right after `bootstrap`.
- The manager methods run `<python> <script> _supervise <sdir> --env-file <file> --launch-method <m> --launch-label <l>`. Every method, also `popen`, gets `--launch-method` and `--launch-label` on argv. These are not secret, and the fallback needs no file to tell the supervisor its method.
- A manager starts Python with a poor environment, and `common.py` reads timing variables such as `AUTOPILOT_LINGER_S` at import. So `cmd_supervise` with `--env-file` loads the file, deletes it and re-executes itself with `os.execve(sys.executable, [..., '_supervise', sdir, '--launch-method', m, '--launch-label', l], clean_env)`. The pid stays the same, so the manager job keeps its pid. After the exec, the imports, the timing values and the process environment (`ps eww`, `/proc/<pid>/environ`) all show the clean environment. The re-exec is for POSIX only. Windows has no `exec` that keeps the pid, and it passes `env=` directly, so it needs no re-exec.
- `launchctl submit` has no working-directory option. So `cmd_supervise` changes to `meta['repo']` at its start, for every method.
- Linux uses the service form: `systemd-run --user --collect --unit=autopilot-<session> --property=Type=exec --property=KillMode=process --property=StandardOutput=append:<log> -- <python> <script> _supervise <sdir> --env-file <file> ...`. `Type=exec` makes `systemd-run` return only after the unit has started the Python binary, so an exec failure gives a non-zero exit. `KillMode=process` keeps the runner alive when the supervisor exits.
- A manager can accept a job and still fail it later (for example `systemd-run` returns zero and the unit then fails, or `launchctl submit` restarts a failed job). So `launch_supervisor` treats a job that has died while `state.json` still says `starting` as a failed launch: it calls `handle.stop()`, which removes the job and the env file, and then tries once with the `popen` method. A second failure is the real failure. A job that starts again after its env file is gone (a `launchctl submit` restart) does nothing: `_supervise` with `--env-file` and no file calls `release_job(method, label)` and exits 0 without a run.
- Windows uses `CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS | CREATE_BREAKAWAY_FROM_JOB`. When the job forbids a breakaway, `Popen` raises `OSError`, and the fallback is the plain detached start.
- A supervisor crash closes the pipes of the runner, and the runner can then die of `SIGPIPE`. A job manager cannot keep these pipes open. This plan keeps the runner alive when the chat ends, when a limit starts and when the account switches, while the supervisor is alive. It does not recover from a supervisor crash. Stories 4 and 8 handle that.
- The sleep assertion ends when the run ends, before `linger()`. A kill of the supervisor ends it too (`caffeinate -w`, `tail --pid`, process exit on Windows). `SetThreadExecutionState` is per thread, so the supervisor sets and clears it on its main thread.
- A test-only hook `AUTOPILOT_LAUNCH_METHOD=popen` forces the plain start. Tests set it where they set `AUTOPILOT_NO_ROUTER`, so no test calls a real `launchctl`. It is not a user setting and is not in the user docs.

## Context

- Files involved:
  - `autopilot/skills/autopilot/scripts/autopilot_driver/common.py` (`HOST_SESSION_VARS`, `detach_kwargs`, `NO_WINDOW`, `run_quiet`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/sessions.py` (`launch_supervisor`, `launch_session`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/__init__.py` (`cmd_supervise`), `supervisor/core.py` (`spawn`, `kill_child`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/cli.py`, `doctor.py`
  - `autopilot/skills/autopilot/references/limits.md`, `recovery.md`, `driver.md`
  - `autopilot/README.md`, `docs/backlog/20261202-autopilot-supervisor-dies-with-chat.md`
  - tests: `tests/test_autopilot_cli.py`, `tests/test_autopilot_layout.py`, `tests/test_autopilot_flowcmd.py` (fake `Popen` of `sessions`), `tests/test_autopilot.py`, `tests/test_autopilot_e2e.py`, `tests/test_autopilot_v2.py`
- Related patterns:
  - Large helper package rules in `AGENTS.md`: entry file stays thin, small modules, standard library only, no import cycles. Modules stay under 600 lines (`MAX_MODULE_LINES`).
  - The `Supervisor` class is a fixed set of mixin methods (`SUPERVISOR_METHODS` in the layout test). So the sleep guard is its own module, called from `cmd_supervise`, not a new method.
  - Shared helpers are called through their module (`common.run_quiet(...)`), so tests patch one place.
  - Python 3.9 syntax only (no `X | Y` types, no `match`).
- Dependencies: none new. System tools used when present: `launchctl`, `caffeinate`, `systemd-run`, `systemd-inhibit`, `tail`.

## Development Approach

- **Testing approach**: Regular (code first, then tests in the same task).
- Complete each task fully before moving to the next.
- New code goes into new modules: `hostenv.py`, `jobs.py`, `sleepguard.py`, `probe.py`. New tests go into `tests/test_autopilot_launch.py`.
- Mock the system tools and the platform. No test starts a real LaunchAgent, a systemd unit or a Windows job.
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**
- **HARD RULE (user): tests and smoke tests never change, write or delete the files the flow works from.** Never run `rm` on `$AUTOPILOT_STATE_DIR` or on any variable the runner set. A test or smoke test uses its own fresh `mktemp -d` path in a variable with a NEW name (for example `TMP_STATE`) inside ONE shell call, and passes it as `AUTOPILOT_STATE_DIR` only to the command under test. Never touch `/Users/svtlv/.local/state/autopilot`, the worktrees' plan files or other stories' worktrees from a test. The probe tests use a temporary state root, never the real one.
- Task 5 resumes from the commit `wip: probe host-lifetime (task 5, before rebuild)`: `probe.py`, the `cli.py` parser entries and the tests exist in part. Finish them; one test failed in that state.

## Implementation Steps

### Task 1: One clean environment for the supervisor and the runner

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/hostenv.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/common.py`, `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/core.py`
- Create: `tests/test_autopilot_launch.py`

- [x] create `hostenv.py` with `is_host_var(name)`, `clean_env(environ=None)` and `host_vars_in(environ=None)` (the sorted names of session variables that remain) and `kept_account_vars(environ=None)` (the sorted names of the kept account and provider values that are set). Use the rules of the settled answer 2: prefix rules for `ORCA_`, `CLAUDE_CODE_`, `CODEX_SANDBOX`; exact names for the rest; a keep-list for the four account and provider values and for `CLAUDE_CONFIG_DIR` and `CODEX_HOME`. The keep-list is not a host variable, so an empty `host_vars_in` list means that no session variable remains, and `kept_account_vars` shows the kept names (no values)
- [x] add `load_env_file(path)` to `hostenv.py`: read the JSON mapping, delete the file, return the mapping; a missing file returns `None`
- [x] replace `common.HOST_SESSION_VARS` by `hostenv` and keep `detect_host` working (it reads the launcher environment, before cleaning)
- [x] make `Supervisor.spawn` build the runner environment from `hostenv.clean_env()`, then add its own values (`PATH` shim folder, `AUTOPILOT_SESSION` and so on)
- [x] write tests: no host variable remains (`CLAUDECODE`, `CLAUDE_CODE_SESSION_ID`, `ORCA_AGENT_SESSION_ID`, `ORCA_AGENT_SESSION_SPAWN_TOKEN`, `CLAUDE_CODE_MESSAGING_TOKEN`, `CODEX_THREAD_ID`, `CODEX_SANDBOX`); `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `PATH` and the four kept values stay; an unrelated variable stays; the input mapping is not changed; the runner environment of `spawn` has no host variable; with `CLAUDE_CODE_OAUTH_TOKEN` set, `host_vars_in` is empty and `kept_account_vars` names it; `load_env_file` returns the mapping, deletes the file and returns `None` for a missing file
- [x] run project test suite - must pass before task 2

### Task 2: Build the user-job launch commands, with the fallback

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/jobs.py`
- Modify: `tests/test_autopilot_launch.py`

- [x] add `launch_job(argv, cwd, log, sdir, env, force=None)`. `argv` is the plain command (`<python> <script> _supervise <sdir>`); `launch_job` adds `--env-file`, `--launch-method` and `--launch-label` per method. It returns a handle with `method`, `label`, `pid`, `poll()` and `stop()`. The method is one of `launchd`, `launchctl-submit`, `systemd-run`, `job-breakaway`, `popen`. `force='popen'` skips the manager methods (used by the retry and the test hook)
- [x] macOS: write the env file (0600) and the 0600 plist (`Label`, `ProgramArguments`, `WorkingDirectory`, `StandardOutPath` and `StandardErrorPath` set to `supervisor.log`, `RunAtLoad`, `AbandonProcessGroup`, no `KeepAlive`); run `launchctl bootstrap gui/<uid> <plist>` and delete the plist. On failure, try `launchctl submit -l <label> -o <log> -e <log> -- <argv>`. On failure, remove the env file and fall back to `Popen`
- [x] Linux: write the env file and run `systemd-run --user` as in the settled decisions (with `Type=exec`); fall back to `Popen` when `systemd-run` is missing or exits non-zero (for example no user bus). A failed `systemd-run` removes the env file and the unit before the fallback
- [x] Windows: `Popen` with `CREATE_BREAKAWAY_FROM_JOB` added to the detach flags and `env=` set to the clean environment; no env file. On `OSError`, retry with the plain flags (`common.detach_kwargs()`), method `popen`
- [x] the `popen` method starts the process with `env=` set directly and `--launch-method popen --launch-label ''` on argv; it writes no env file
- [x] cleanup rules for the env file: the supervisor deletes it when it loads it; `launch_job` deletes it when the next method or the fallback starts, and `handle.stop()` deletes it; `_supervise --env-file` with a missing file calls `release_job(method, label)` and exits 0 (this ends a job that a manager restarts after the file is gone). Done as the helper `jobs.load_launch_env(env_file, method, label)`; Task 3 calls it from `cmd_supervise`
- [x] `poll()` and `stop()`: a `Popen` handle uses the process; a manager job reads the pid from `state.json` once it is written, asks `launchctl print` or `systemctl --user is-active` while the pid is unknown (`failed` or `inactive` counts as exited), and stops with `launchctl bootout` (or `launchctl remove` for submit) or `systemctl --user stop` followed by `reset-failed`, then deletes the env file
- [x] add `release_job(method, label)` for the supervisor end: `launchctl bootout gui/<uid>/<label>` for `launchd`, `launchctl remove <label>` for `launchctl-submit`, nothing for the other methods (`systemd-run` uses `--collect`). Best effort, no raise
- [x] honour `AUTOPILOT_LAUNCH_METHOD=popen` (test hook)
- [x] write tests with a patched platform and patched `common.run_quiet` and `subprocess.Popen`: the exact argv of bootstrap, submit, `systemd-run` (with `Type=exec`) and the Windows flags; the Windows call passes `env=` and writes no file; the plist content (`AbandonProcessGroup`, no `KeepAlive`, no secret value); the fallback order on each failure; the env file mode, its removal on every failure path and its removal by `handle.stop()`; `release_job` argv per method; `handle.stop()` runs `systemctl --user stop` and `reset-failed`; a `--env-file` start with a missing file calls `release_job` and exits 0
- [x] run project test suite - must pass before task 3

### Task 3: Start the supervisor as a job and record the launch method

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/sessions.py`, `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/__init__.py`, `autopilot/skills/autopilot/scripts/autopilot_driver/cli.py`, `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/core.py`, `autopilot/skills/autopilot/scripts/autopilot_driver/control.py`
- Modify: `tests/test_autopilot_cli.py`, `tests/test_autopilot_flowcmd.py`, `tests/test_autopilot.py`, `tests/test_autopilot_e2e.py`, `tests/test_autopilot_v2.py`, `tests/test_autopilot_launch.py`

- [x] in `launch_supervisor`, call `jobs.launch_job(...)` with `hostenv.clean_env()` instead of the direct `Popen`; use the handle for `poll()` and the kill after the register timeout. Keep the flow-lock and register logic as it is
- [x] timeouts for a manager handle: the handle has no pid until the supervisor registers in `state.json`. So a manager method (`launchd`, `launchctl-submit`, `systemd-run`) waits up to `REGISTER_WAIT_S` for `starting` to end, also when there is no flow (today's five seconds stay only for the `popen` and `job-breakaway` handles, which have a pid). When the wait ends with `starting` and a living job, `handle.stop()` ends the job and the launch fails with the same message as for a flow. The start result `supervisor_pid` is then the pid from `state.json` (the `Popen` pid for the other methods)
- [x] retry: a job that has died while `state.json` still says `starting` (for example `systemd-run` returned zero and the unit failed later) goes through `handle.stop()` first, so no job or env file stays. Then `launch_job(..., force='popen')` starts once more under the same flow lock. Only a second failure fails the launch. The event log gets one note with the first failure
- [x] add `_supervise --env-file <file> --launch-method <m> --launch-label <l>`: with a file, `hostenv.load_env_file` loads it and deletes it, then `os.execve` re-executes the supervisor with the clean environment and without `--env-file` (POSIX; the pid stays). Without a file (a restart by the manager), call `release_job` and exit 0. The re-executed process, and every start without `--env-file`, changes to `meta['repo']`
- [x] the supervisor records `launch` in `session.json`: `{method, label, host_vars: host_vars_in(os.environ), kept_account_vars}`. The method and the label come from argv, so the `popen` fallback needs no file. The supervisor does the write, so the supervisor and the launcher never write the file at the same time. An empty `host_vars` list is the proof of a clean environment
- [x] add `'launch'` to `SESSION_KEYS` in `control.py`, so `resume_extra()` does not copy the old `launch` record into a new session. Test: `resume_extra` drops `launch`
- [x] add `launch_method` to the start result of `plan`, `plan-review`, `run` and `resume`
- [x] call `jobs.release_job(...)` as the last step of `cmd_supervise`, also after a crash (`stop_session` also calls it, because a killed supervisor cannot remove its own job)
- [x] audit the `kill_child` and `kill_tree` call sites: only the stop request, the stop-after-task point and the restart paths may stop the runner. Add a regression test that a chat exit (the owner process of the session ends), a limit episode, an owner change and a wake, with the supervisor alive, do not stop the runner. The test does not cover a supervisor crash: a crash closes the runner pipes and the runner can die of `SIGPIPE`; Stories 4 and 8 handle that recovery
- [x] set `AUTOPILOT_LAUNCH_METHOD=popen` in the existing tests that start real supervisors; update the fake `Popen` of `test_autopilot_flowcmd.py` and the command tables of `test_autopilot_cli.py` and `test_autopilot_layout.py` for `--env-file` (the `V1_COMMANDS` table of `test_autopilot_cli.py` stays: it lists the 1.x flags and checks that none is lost; `driver.md` rows come in Task 6)
- [x] write tests: `launch_supervisor` uses the job handle and still waits for `starting` to end; a supervisor that exits early fails the launch; `session.json` holds the method and an empty `host_vars` after a run from a process whose environment has `ORCA_*` and `CLAUDE_CODE_*` session variables (the e2e fake runner prints its environment keys, and the test checks no host variable reaches it); the same run with `CLAUDE_CODE_OAUTH_TOKEN` set shows an empty `host_vars` and `kept_account_vars` with that name; the `popen` fallback after a failed job records method `popen`; a manager job that never registers is stopped at the timeout, also with no flow; a dead job gets one `popen` retry after `handle.stop()`; `--env-file` loads, deletes and calls `os.execve` with the clean environment and the launch argv (patched); a start with a missing file calls `release_job` and exits 0
- [x] run project test suite - must pass before task 4

### Task 4: Hold an idle-sleep assertion while a run is active

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/sleepguard.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/__init__.py`, `tests/test_autopilot_launch.py`

- [x] add `SleepGuard` with `acquire()`, `release()` and `describe()` (`{tool, active}`). Choose by platform
- [x] macOS: `caffeinate -i -w <supervisor pid>`. Windows: `ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)` on the calling thread, and `SetThreadExecutionState(ES_CONTINUOUS)` on release. Linux: `systemd-inhibit --what=idle --mode=block` with `tail --pid` as in answer 3 (`idle` only, so a user `systemctl suspend` stays possible). Start these helpers with their own session so a stop of the runner does not reach them
- [x] verify the guard after the start. `Popen` can succeed while `systemd-inhibit` exits at once (for example logind denies the lock), and `caffeinate` can fail the same way: wait a short grace time (0.5 s), then check `poll()`; a helper that has exited is inactive. On Windows, a zero return value from `SetThreadExecutionState` means failure and is inactive. `describe()` reports `{tool, active, reason}`, and `doctor` and the event log show the reason
- [x] no guard, with no error, when the tool is missing or the start fails. The event log gets one note with the reason
- [x] in `cmd_supervise`: acquire before `sup.run()`; release in a `finally` right after `run()` and before `linger()`
- [x] write tests per system with a patched platform, `shutil.which` and `Popen` (and a fake `kernel32` for Windows): the exact argv or flag values (Linux has `--what=idle`, not `idle:sleep`); release terminates the helper or clears the flag; a missing tool gives no guard; a helper that exits after `Popen` succeeded (logind denial) gives `active` false with a reason; a zero return from `SetThreadExecutionState` gives `active` false; the guard is released when `run()` raises
- [x] run project test suite - must pass before task 5

### Task 5: Add the probe `AP probe host-lifetime`

**Files:**
- Create: `autopilot/skills/autopilot/scripts/autopilot_driver/probe.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/cli.py`, `tests/test_autopilot_cli.py`, `tests/test_autopilot_launch.py`

- [x] add the command `probe host-lifetime [--report] [--stop]` and a hidden `_probe_beat <dir> [--env-file <file>] [--launch-method <m>] [--launch-label <l>]`. The beat process first loads its environment: with `--env-file` it calls `hostenv.load_env_file` and replaces `os.environ` (no re-exec; the probe only reports names); otherwise it keeps the environment it got. Then it writes `<dir>/state.json` with `{pid, status: 'running', host_vars: host_vars_in(os.environ)}` (this is what the job handle reads for its pid), writes a heartbeat time to `<dir>/beat.json` every 10 s and ends itself after 24 h. At its end, normal or by signal, it sets `status: 'ended'` and calls `jobs.release_job(method, label)`, so no probe job stays in `launchd` or `systemd`
- [x] a start call writes `<state>/probes/host-lifetime.json` and starts three dummy processes, each with its own `<dir>` under `<state>/probes/host-lifetime/`: `inherited` (detached `Popen`, host variables kept), `clean` (detached `Popen`, `clean_env()` passed as `env=`) and `job` (`jobs.launch_job`, clean environment, `sdir=<dir>`, so the manager methods use the env file and `--env-file` as the supervisor does). The record keeps for each dummy the `dir`, the pid (the Popen pid, or the pid the beat wrote to `state.json` for a job), the method, the label and the start time. It prints the three pids and the next step
- [x] `--report` reads the record and prints, for each dummy: method, pid, alive, seconds since the last beat, `host_vars` seen by the dummy and `survived`. A dummy has survived when its pid is alive, the process still belongs to the probe (see the check below) and its beat is fresh. The report also says when the chat of the start call is still the same chat. `--stop` ends the dummies and releases the job
- [x] identity check before `--report` counts a pid as alive and before `--stop` signals it: a pid can belong to another process after the 24 h end of the beat. `probe.process_command(pid)` returns the command line (`ps -p <pid> -o command=` on POSIX, a PowerShell `Win32_Process` query on Windows). The pid counts as the probe only when the command line has `_probe_beat` and the dummy `<dir>`. When the command line is not readable, the pid is not signalled and the report says `identity unknown`. A pid that fails the check is shown as `pid reused` and is never stopped
- [x] the probe is a check only: no other command reads its result
- [x] write tests: the start call starts three processes with the expected environments (host variables only in `inherited`); `--report` gives `survived` true for a live beating process and false for a dead pid and for a stale beat; `--stop` ends them and calls `release_job`; `--stop` does not signal a pid whose command line is another program (reused pid) or unreadable, and the report says `pid reused` or `identity unknown`; the beat loads an env file and writes `state.json` with its pid and `host_vars`; the beat calls `release_job` when it ends; the parser tables list the new commands
- [x] run project test suite - must pass before task 6

### Task 6: Show the launch in `doctor` and write the documentation

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/doctor.py`, `tests/test_autopilot.py`
- Modify: `autopilot/skills/autopilot/references/limits.md`, `autopilot/skills/autopilot/references/recovery.md`, `autopilot/skills/autopilot/references/driver.md`, `autopilot/README.md`
- Modify: `docs/backlog/20261202-autopilot-supervisor-dies-with-chat.md`

- [x] `doctor --json`: add `supervisor_launch` with `preferred` (the method a new launch would try first, from the tools found, without starting a job) and a note that a tool can be present and still fail (for example `systemd-run` with no user bus), so the recorded method is the real one. Add `sessions` with the recorded `launch` method, `host_vars` and `kept_account_vars` of each active session. Add `sleep_guard` (`tool`, `available`, and the `reason` of a guard that failed in an active session) and a note that the assertion does not stop a sleep that the user starts (lid close, sleep command)
- [x] `limits.md`: describe the sleep assertion per system, its limit (a user sleep still stops the retries; on Linux the lock is `idle` only, so a user suspend works, and a desktop timer without the `idle` lock can still sleep), and that the supervisor and the runner survive the end of the chat while the supervisor lives (a supervisor crash is Stories 4 and 8)
- [x] `recovery.md`: add the manual host-lifetime check: run `AP probe host-lifetime`, end the Orca chat through a profile switch, run `AP probe host-lifetime --report`, read which dummies survived. Say that the probe is a check and blocks no code
- [x] `driver.md`: add rows for `probe host-lifetime`, the `launch_method` result field and `_supervise --env-file`; update the `doctor` row. The layout test checks these rows against the parser
- [x] `autopilot/README.md`: a short note on the user job and the sleep assertion
- [x] backlog item `20261202-autopilot-supervisor-dies-with-chat.md`: tick only the criteria that this story completes: "Start the supervisor outside the host's ownership" (clean environment, user job, `Popen` fallback), "The ralphex child keeps running too" (chat end, limit and account switch, with the supervisor alive) and "Hold a macOS idle-sleep assertion" (now for three systems). Do not tick "Prove the cause": it needs a recorded Orca result; add a note that the probe exists and the result is pending. Do not tick "Tests": it also names the watchdog tests; add a note that the launch environment test is done and the watchdog tests stay open. Keep the file: the watchdog and the account advice stay for Stories 8 and 5. Do not delete its line in `docs/backlog/README.md`
- [x] write tests: `doctor --json` has the new keys, the sleep note, and the recorded method of an active session next to the preferred method; the layout test passes with the new rows and modules (module size, no import cycle, thin entry file)
- [x] check `AGENTS.md` table "Large Helper Scripts": update its notes only if a new rule appears (no change expected, the new modules follow the existing package rules). The layout test covers the module rules (checked: no change needed)
- [x] check that the root `README.md` needs no change (no new plugin, no new install step); the plugin validation in Task 7 covers the manifests (checked: no change needed)
- [x] run project test suite - must pass before task 7

### Task 7: Verify acceptance criteria

- [x] run `python3 -m unittest discover -s tests` (668 tests pass, 1 skipped; a first run under a parallel validator load failed two old stop-after-task timing tests, which pass alone and in a quiet full run)
- [x] run `python3 scripts/validate_plugins.py`
- [x] run `claude plugin validate ./autopilot` (passes; one icon warning that is not part of this story)
- [x] check that every new module compiles under Python 3.9 syntax rules (no `X | Y` types, no `match`) and stays under 600 lines (all 46 scripts parse as 3.9; the four new modules have 79, 362, 219 and 359 lines)
- [x] check the new code with the repo test coverage tool when one exists; every new function has a test (no coverage tool in the repo; a stdlib call trace of `test_autopilot_launch` showed one untested function, `jobs.user_domain`, and a test now covers it)
- [x] check the "Done when" list: `session.json` shows the method and an empty `host_vars` (the session variables; the four kept account values show only in `kept_account_vars`) (e2e test); `AP probe host-lifetime` reports (probe tests); all tests pass

## Post-Completion

Manual checks. Do not mark these as tasks:

- Real Orca chat: run `AP probe host-lifetime`, end the chat through a profile switch, run `AP probe host-lifetime --report`. Record which dummies survived in the backlog item `20261202-autopilot-supervisor-dies-with-chat.md`.
- Start a real run from an Orca chat on macOS. Check `session.json` (`launch.method` is `launchd`, `host_vars` is empty), `launchctl print gui/$(id -u)/<label>`, `pmset -g assertions` (a `caffeinate` assertion), and `ps eww <pid>` (no `ORCA_*` or `CLAUDE_CODE_*` session variable; the four kept account values can show when the user set them).
- On Linux, run `systemd-inhibit --list` (an `autopilot` lock with `idle`) and check that `systemctl suspend` still works while a run is active.
- On Linux and Windows, repeat with `systemd-run --user` and a Windows job. These paths are tested only with mocks in this plan.
