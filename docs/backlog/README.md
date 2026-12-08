# Backlog navigation

The linked records contain the requirements, status, and owner decisions. This order follows their recorded priorities. It does not change the feature step IDs or authorize implementation. Each item stays in `docs/backlog/<YYYYMMDD>-<slug>.md` until the fixing commit removes it.

## First: supervisor survival (`worth: yes`)

1. [Keep the supervisor alive when the host ends the chat](20261202-autopilot-supervisor-dies-with-chat.md) (P1).
   Record the Orca host-lifetime probe result. The watchdog, the lost-supervisor reports and their tests are done (Story 8), and so is the account-switch restart (Story 6). The account-sharing advice is done (Story 5: `limits.md` and setup).

## Next: remaining fixes and features (`worth: yes`)

2. [Continue at the limit reset](20261204-autopilot-flow-no-auto-continue-after-limit.md) (P1).
   Arrange a wake-up outside the limited chat. Run the account and quota check before recovery.
3. [Add background partner mode](20261201-partner-background-mode.md) (P2).
   Feature step 3: select the mode in a design. Complete it before feature step 2 below.
4. [Use a partner as a flow expert](20261201-autopilot-partner-flow-expert.md) (P2).
   Feature step 2 is blocked by background partner mode. Keep the optional dependency and response-time limit.
5. [Use TypeSafe Jev for flow decisions](20261201-autopilot-jev-flow-decisions.md) (P2).
   Feature step 4: start with the triage recommendation. A classifier failure must not block the flow.
6. [Close review test gaps and small duplicates](20261202-autopilot-review-test-gaps.md) (P3).
7. [Send a desktop notification on Windows](20261206-autopilot-windows-desktop-notification.md) (P3).
    `wake.notify` sends nothing there, so a host without a push tool gives no push for a question.
8. [Use one name for the lock stale test hook](20261206-autopilot-lock-stale-hook-names.md) (P3).
    The driver reads `AUTOPILOT_LOCK_STALE_S` and `AUTOPILOT_LOCK_STALE` for one value.
9. [Wait for an orphan pull request create in `design publish`](20261206-autopilot-design-publish-orphan-create.md) (P3).
    A rerun at once reports a false error; the next rerun reuses the request.

## Value decision open (`worth: later`)

- [Tell apart accounts that log in with a token or an API key](20261206-autopilot-account-record-token-logins.md) (P3).
  The account record holds no token, so these logins all read as `default`. A non-secret hash label is a possible fix.

## Existing plans

[Autopilot 2.0.0](../plans/20261201-autopilot-2-orchestrator.md) reached the default branch in [PR #2](https://github.com/svtlv/cc-stuff/pull/2). Its post-completion checks still require real SIMPLE and COMPLEX flows, Codex with and without subagents, host plugin validation, and cross-platform CI evidence. The checked implementation tasks do not prove those manual checks.

The runner-lifetime and reset-wake items have different required results. Persistent ralphex resume is a cross-repository dependency, not a duplicate or completed work on this branch. Keep their individual acceptance criteria and the owner's feature step IDs.

## Actionable (`worth: yes`)

- [Share limits, quota checks and a run cap per account across projects](20261206-autopilot-multi-project-account-limits.md) (P2).
- [End a finished flow and its watcher](20261206-autopilot-finished-flow-stays-active.md) (P2).
- [Keep the reason in the router availability update line](20261206-autopilot-router-warning-reason.md) (P3).
- [Do not report agent text that starts with 'failed:' as a run failure](20261206-autopilot-false-failed-update.md) (P3).
- [Do not skip a ticked task whose commit is missing after a runner crash](20261206-autopilot-restart-skips-uncommitted-task.md) (P2).
- [Let `design merge` take a stopped story that has a ready pull request](20261206-autopilot-design-merge-stopped-story.md) (P3).
  `publish` records `published_status` `stopped`, and `check_run` needs `done`.
- [Add a prompt-free `agrouter quota` command](20261206-agrouter-prompt-free-quota-command.md) (P3).
  `AP quota-probe` then adds an agrouter step between the limit episode and the disk record.
- [Let agrouter refuse a `url` or `api_key` from the repository config](20261206-agrouter-refuse-repository-classifier-key.md) (P3).
  Closes the gap between the driver check and the agrouter config read.
- [Let each autopilot test class run alone](20261207-autopilot-tests-run-alone.md) (P3).
  `ProbeStart` fails alone, and two test files then use the real home folder.
- [Let two test runs on one machine not disturb each other](20261207-autopilot-parallel-test-runs.md) (P3).
  A fake runner of another worktree makes a resume test fail.
- [Give the stop-after-task tests no time window](20261208-autopilot-stop-after-task-test-race.md) (P3).
  On a loaded machine the fake runner ticks task 2 before the stop.
- [Make the agrouter Windows installer work with a PowerShell 7 module path](20261206-agrouter-installer-get-filehash.md) (P3).
  `install-windows.ps1` fails with `Get-FileHash is not recognized`. Call it by its module name or fall back to `certutil`.
- [Check the CI result before a story merge](20261206-autopilot-design-merge-checks-ci.md) (P2).
- [Keep a separate runner account on a manual `AP resume`](20261207-autopilot-resume-moves-separate-runner.md) (P2).
  With no account switch, the session moves to the account of the command.
- [Do not read `CLAUDE_CONFIG_DIR=~/.claude` as the default Claude folder](20261207-autopilot-claude-config-dir-default.md) (P3).
  The Claude CLI reads another account file there, so the runner can use another login.
- [Let `AP stop` stop a session whose supervisor has not registered yet](20261207-autopilot-stop-during-start.md) (P3).
  It prints `stopped`, but the runner starts.
- [Keep the owner chat when a process with no chat id resumes a session](20261207-autopilot-resume-loses-owner.md) (P3).
- [Isolate the resume tests from test runs of other checkouts](20261207-autopilot-resume-tests-match-other-checkouts.md) (P3).
  A fixed plan path lets a runner of another worktree match, so the resume is refused.
- [Keep notification secrets of a run log out of the chat](20261207-autopilot-runner-log-notification-secrets.md) (P2).
  A ralphex send error can hold a webhook URL, and autopilot shows log lines.
- [Do not start a program of the repository folder on Windows](20261207-autopilot-windows-current-folder-lookup.md) (P3).
  Only the check of the repository tools skips the current folder today.
- [Keep the older autopilot tests away from the configs of the user](20261207-autopilot-older-tests-read-user-configs.md) (P3).
  A user config can change their results.

## Later (`worth: later`)

- [Stop the runner gracefully when SIGINT is ignored by the parent shell](20261206-autopilot-stop-with-ignored-sigint.md) (P3).
- [Keep the prompt timer and its queue question together](20261207-autopilot-held-prompt-timers.md) (P3).
- [Detect a new Codex login in the same `CODEX_HOME`](20261207-autopilot-codex-login-same-home.md) (P3).
  First decide if autopilot may read the account id from `auth.json`.
- [Settle an account switch after a resume of its half-started session](20261207-autopilot-switch-failed-not-settled.md) (P3).
- [Register the `session-start` hook, or remove it](20261207-autopilot-session-start-hook.md) (P3).
- [Limit the restarts of a lost session by a worker](20261207-autopilot-worker-restart-has-no-budget.md) (P3).
- [Simplify the agent rule and the setup lines of doctor](20261208-autopilot-simplify-setup-checks.md) (P3).
  Four functions hold the agent rule, and doctor keys its setup lines by their text.
- [Give a run with no flow the Orca chat target](20261208-autopilot-standalone-run-no-orca-chat.md) (P3).
  In an Orca chat, its wake line is only a desktop notification.
- [Send a line for a run end after the last wake line](20261208-autopilot-wake-cap-silences-later-end.md) (P3).
  After 4 wake lines that no chat took, a later run end sends no line.
- [Arm a wake-up for a limit that gives its reset only as text](20261208-autopilot-text-reset-gets-no-wake-up.md) (P3).
  With no disk record of the CLI, such a limit gets no wake-up.
- [Cancel the login question when the watchdog gives up on a paused run](20261208-autopilot-login-question-after-watchdog-gives-up.md) (P3).
