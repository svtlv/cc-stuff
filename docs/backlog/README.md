# Backlog navigation

The linked records contain the requirements, status, and owner decisions. This order follows their recorded priorities. It does not change the feature step IDs or authorize implementation. Each item stays in `docs/backlog/<YYYYMMDD>-<slug>.md` until the fixing commit removes it.

## First: supervisor survival (`worth: yes`)

1. [Keep the supervisor alive when the host ends the chat](20261202-autopilot-supervisor-dies-with-chat.md) (P1).
   Record the Orca host-lifetime probe result. Still open: the watchdog restart, the account-switch restart, lost-supervisor reporting and the watchdog tests. The account-sharing advice is done (Story 5: `limits.md` and setup).

## Next: remaining fixes and features (`worth: yes`)

2. [Continue after a Claude account switch](20261203-autopilot-account-switch-stalls-flow.md) (P1).
   Restart an old-account wait only after the account and quota check. This depends on persistent ralphex resume and phase skipping.
3. [Continue at the limit reset](20261204-autopilot-flow-no-auto-continue-after-limit.md) (P1).
   Arrange a wake-up outside the limited chat. Run the account and quota check before recovery.
4. [Add background partner mode](20261201-partner-background-mode.md) (P2).
   Feature step 3: select the mode in a design. Complete it before feature step 2 below.
5. [Use a partner as a flow expert](20261201-autopilot-partner-flow-expert.md) (P2).
   Feature step 2 is blocked by background partner mode. Keep the optional dependency and response-time limit.
6. [Use TypeSafe Jev for flow decisions](20261201-autopilot-jev-flow-decisions.md) (P2).
   Feature step 4: start with the triage recommendation. A classifier failure must not block the flow.
7. [Close review test gaps and small duplicates](20261202-autopilot-review-test-gaps.md) (P3).
8. [Send a desktop notification on Windows](20261206-autopilot-windows-desktop-notification.md) (P3).
    `wake.notify` sends nothing there, so a host without a push tool gives no push for a question.
9. [Use one name for the lock stale test hook](20261206-autopilot-lock-stale-hook-names.md) (P3).
    The driver reads `AUTOPILOT_LOCK_STALE_S` and `AUTOPILOT_LOCK_STALE` for one value.
10. [Wait for an orphan pull request create in `design publish`](20261206-autopilot-design-publish-orphan-create.md) (P3).
    A rerun at once reports a false error; the next rerun reuses the request.

## Value decision open (`worth: later`)

- [Tell apart accounts that log in with a token or an API key](20261206-autopilot-account-record-token-logins.md) (P3).
  The account record holds no token, so these logins all read as `default`. A non-secret hash label is a possible fix.

## Existing plans

[Autopilot 2.0.0](../plans/20261201-autopilot-2-orchestrator.md) reached the default branch in [PR #2](https://github.com/svtlv/cc-stuff/pull/2). Its post-completion checks still require real SIMPLE and COMPLEX flows, Codex with and without subagents, host plugin validation, and cross-platform CI evidence. The checked implementation tasks do not prove those manual checks.

The runner-lifetime, account-switch, and reset-wake items have different required results. Persistent ralphex resume is a cross-repository dependency, not a duplicate or completed work on this branch. Keep their individual acceptance criteria and the owner's feature step IDs.

## Actionable (`worth: yes`)

- [Share limits, quota checks and a run cap per account across projects](20261206-autopilot-multi-project-account-limits.md) (P2).
- [End a finished flow and its watcher](20261206-autopilot-finished-flow-stays-active.md) (P2).
- [Keep the reason in the router availability update line](20261206-autopilot-router-warning-reason.md) (P3).
- [Do not report agent text that starts with 'failed:' as a run failure](20261206-autopilot-false-failed-update.md) (P3).
- [Do not skip a ticked task whose commit is missing after a runner crash](20261206-autopilot-restart-skips-uncommitted-task.md) (P2).
- [Check the process identity before `AP stop` sends a signal](20261206-autopilot-stop-checks-process-identity.md) (P2).
- [Let `design merge` take a stopped story that has a ready pull request](20261206-autopilot-design-merge-stopped-story.md) (P3).
  `publish` records `published_status` `stopped`, and `check_run` needs `done`.
- [Add a prompt-free `agrouter quota` command](20261206-agrouter-prompt-free-quota-command.md) (P3).
  `AP quota-probe` then adds an agrouter step between the limit episode and the disk record.
- [Let agrouter refuse a `url` or `api_key` from the repository config](20261206-agrouter-refuse-repository-classifier-key.md) (P3).
  Closes the gap between the driver check and the agrouter config read.
- [Make the agrouter Windows installer work with a PowerShell 7 module path](20261206-agrouter-installer-get-filehash.md) (P3).
  `install-windows.ps1` fails with `Get-FileHash is not recognized`. Call it by its module name or fall back to `certutil`.
- [Check the CI result before a story merge](20261206-autopilot-design-merge-checks-ci.md) (P2).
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
- [Simplify the agent rule and the setup lines of doctor](20261208-autopilot-simplify-setup-checks.md) (P3).
  Four functions hold the agent rule, and doctor keys its setup lines by their text.
- [Report a config change between two attempts of one supervisor](20261208-autopilot-restart-config-change-not-reported.md) (P3).
  The restart cannot resume the session, and no decision line says it.
