# Backlog navigation

The linked records contain the requirements, status, and owner decisions. This order follows their recorded priorities. It does not change the feature step IDs or authorize implementation. Keep each item until its fixing commit removes it. An open pull request is not completion.

## First: background partner mode (`worth: yes`)

1. [Add background partner mode](20261201-partner-background-mode.md) (P2).
   Feature step 3: select the mode in a design. Complete it before feature step 2 below.

## Next: remaining P2 work (`worth: yes`)

2. [Use a partner as a flow expert](20261201-autopilot-partner-flow-expert.md) (P2).
   Feature step 2 needs background partner mode. Keep the optional dependency and response-time limit.
3. [Use TypeSafe Jev for flow decisions](20261201-autopilot-jev-flow-decisions.md) (P2).
   Feature step 4: start with the triage recommendation. A classifier failure must not block the flow.
4. [Use the ralphex design step to write an epic](20261207-autopilot-use-ralphex-design-step.md) (P2).
   [PR #41](https://github.com/svtlv/cc-stuff/pull/41) is open. Keep this work open until its implementation reaches the default branch and meets the acceptance criteria.
5. [Share limits, quota checks and a run cap per account across projects](20261206-autopilot-multi-project-account-limits.md) (P2).
6. [Do not skip a ticked task whose commit is missing after a runner crash](20261206-autopilot-restart-skips-uncommitted-task.md) (P2).
7. [Merge the story commits that came after the publish](20261209-autopilot-design-merge-after-publish-commits.md) (P2).
   A fix after `published_sha` can stay outside the epic. Keep the required publication check separate from the CI check below.
8. [Check the CI result before a story merge](20261206-autopilot-design-merge-checks-ci.md) (P2).
9. [Keep a separate runner account on a manual `AP resume`](20261207-autopilot-resume-moves-separate-runner.md) (P2).
   With no account switch, the session can move to the account of the command.
10. [Keep notification secrets of a run log out of the chat](20261207-autopilot-runner-log-notification-secrets.md) (P2).
    A send error can contain a webhook URL. Keep this requirement separate from the repository classifier guard.

## Next: remaining P3 work (`worth: yes`)

11. [Send a desktop notification on Windows](20261206-autopilot-windows-desktop-notification.md) (P3).
12. [Use one name for the lock stale test hook](20261206-autopilot-lock-stale-hook-names.md) (P3).
13. [Wait for an orphan pull request create in `design publish`](20261206-autopilot-design-publish-orphan-create.md) (P3).
14. [Keep the reason in the router availability update line](20261206-autopilot-router-warning-reason.md) (P3).
15. [Do not report agent text that starts with 'failed:' as a run failure](20261206-autopilot-false-failed-update.md) (P3).
16. [Let `design merge` take a stopped story that has a ready pull request](20261206-autopilot-design-merge-stopped-story.md) (P3).
    `publish` records `published_status` as `stopped`, but `check_run` needs `done`. This is not the later-commit requirement above.
17. [Add a prompt-free `agrouter quota` command](20261206-agrouter-prompt-free-quota-command.md) (P3).
    The new command needs the separate agrouter usage-reply fix. Then add the caller step in autopilot.
18. [Let agrouter refuse a `url` or `api_key` from the repository config](20261206-agrouter-refuse-repository-classifier-key.md) (P3).
    The agrouter guard is separate from the existing driver check. Keep the current priority; the record does not prove exploitation.
19. [Make the agrouter Windows installer work with a PowerShell 7 module path](20261206-agrouter-installer-get-filehash.md) (P3).
20. [Do not read `CLAUDE_CONFIG_DIR=~/.claude` as the default Claude folder](20261207-autopilot-claude-config-dir-default.md) (P3).
21. [Let `AP stop` stop a session whose supervisor has not registered yet](20261207-autopilot-stop-during-start.md) (P3).
22. [Keep the owner chat when a process with no chat id resumes a session](20261207-autopilot-resume-loses-owner.md) (P3).
23. [Do not start a program of the repository folder on Windows](20261207-autopilot-windows-current-folder-lookup.md) (P3).
24. [Keep the older autopilot tests away from the configs of the user](20261207-autopilot-older-tests-read-user-configs.md) (P3).
25. [Take the URL of a new pull request only from its own line](20261209-autopilot-request-url-of-a-notice.md) (P3).
26. [Show a notification when the iTerm session of the chat is gone](20261209-autopilot-iterm-missing-session.md) (P3).

## Value decision open (`worth: later`)

- [Log a missing session after a second resume on the new account](20261208-autopilot-gone-session-after-second-resume.md) (P3).
- [Carry the newer conversation after a switch back to an earlier account](20261208-autopilot-carry-older-copy-after-switch-back.md) (P3).
- [Tell apart accounts that log in with a token or an API key](20261206-autopilot-account-record-token-logins.md) (P3).
- [Stop the runner gracefully when SIGINT is ignored by the parent shell](20261206-autopilot-stop-with-ignored-sigint.md) (P3).
- [Keep the prompt timer and its queue question together](20261207-autopilot-held-prompt-timers.md) (P3).
- [Detect a new Codex login in the same `CODEX_HOME`](20261207-autopilot-codex-login-same-home.md) (P3).
  First decide if autopilot may read the account id from `auth.json`.
- [Settle an account switch after a resume of its half-started session](20261207-autopilot-switch-failed-not-settled.md) (P3).
- [Register the `session-start` hook, or remove it](20261207-autopilot-session-start-hook.md) (P3).
- [Limit the restarts of a lost session by a worker](20261207-autopilot-worker-restart-has-no-budget.md) (P3).
- [Simplify the agent rule and the setup lines of doctor](20261208-autopilot-simplify-setup-checks.md) (P3).
- [Give a run with no flow the Orca chat target](20261208-autopilot-standalone-run-no-orca-chat.md) (P3).
- [Wake the chat for a question that it never showed](20261209-autopilot-question-never-shown-no-wake-up.md) (P3).
- [Wake the chat for a done flow with no final report](20261209-autopilot-done-flow-report-no-wake-up.md) (P3).
- [Send the idle wake line when the network check is wrong](20261209-autopilot-idle-wake-wrong-network-check.md) (P3).
- [Arm a wake-up for a limit that gives its reset only as text](20261208-autopilot-text-reset-gets-no-wake-up.md) (P3).
- [Cancel the login question when the watchdog gives up on a paused run](20261208-autopilot-login-question-after-watchdog-gives-up.md) (P3).
- [Let the watchdog compare the selected Orca profile](20261208-autopilot-watchdog-ignores-orca-profile.md) (P3).
- [Wake a chat that hits a limit while no runner is limited](20261208-autopilot-chat-only-limit-no-wake-up.md) (P3).
- [Report a config change between two attempts of one supervisor](20261208-autopilot-restart-config-change-not-reported.md) (P3).
- [Keep the wake-up of a limited runner on a separate account](20261208-autopilot-wake-up-separate-runner-account.md) (P3).
- [Give an error line for a `--text-file` that cannot be read](20261209-autopilot-missing-text-file-traceback.md) (P3).
- [Do not read a heading such as `## Tasks` as a task in the wrong format](20261209-autopilot-plan-check-plural-headings.md) (P3).

## Existing plans

[Autopilot 2.0.0](../plans/completed/20261201-autopilot-2-orchestrator.md) reached the default branch in [PR #2](https://github.com/svtlv/cc-stuff/pull/2). Its post-completion checks require real SIMPLE and COMPLEX flows, Codex with and without subagents, host plugin validation, and cross-platform CI evidence. The checked implementation tasks do not prove those manual checks.

[Autopilot 2.1.0](../designs/completed/20261206-autopilot-limit-recovery.md) reached the default branch in [PR #24](https://github.com/svtlv/cc-stuff/pull/24). Its earlier supervisor, account-switch, and reset-wake work must not return as new deliverables. The linked residual records remain open. Autopilot 2.2.0 is proposed in [PR #41](https://github.com/svtlv/cc-stuff/pull/41), not implemented on this branch.

Persistent ralphex session resume belongs to the ralphex repository. Its worktree restart and progress-preservation gaps remain separate outcomes. Keep the owner's feature step IDs.
