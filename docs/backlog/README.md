# Backlog navigation

The linked records contain the requirements, status, and owner decisions. This order follows their recorded priorities. It does not change the feature step IDs or authorize implementation. Keep each item until its fixing commit removes it. An open pull request is not completion.

## First: the autopilot CLI tool (`worth: yes`)

1. [Move the Autopilot CLI and plugin to the Autopilot repository](20261213-autopilot-extract-the-cli-to-its-own-repository.md) (P1).
   The owner selected it as the next autopilot task. The skills stay here and call the installed tool.

## Next: background partner mode (`worth: yes`)

2. [Add background partner mode](20261201-partner-background-mode.md) (P2).
   Feature step 3: select the mode in a design. Complete it before feature step 2 below.

## Next: remaining P2 work (`worth: yes`)

3. [Use a partner as a flow expert](20261201-autopilot-partner-flow-expert.md) (P2).
   Feature step 2 needs background partner mode. Keep the optional dependency and response-time limit.
4. [Use TypeSafe Jev for flow decisions](20261201-autopilot-jev-flow-decisions.md) (P2).
   Feature step 4: start with the triage recommendation. A classifier failure must not block the flow.
5. [Share limits, quota checks and a run cap per account across projects](20261206-autopilot-multi-project-account-limits.md) (P2).
6. [Do not skip a ticked task whose commit is missing after a runner crash](20261206-autopilot-restart-skips-uncommitted-task.md) (P2).
7. [Merge the story commits that came after the publish](20261209-autopilot-design-merge-after-publish-commits.md) (P2).
   A fix after `published_sha` can stay outside the epic. Keep the required publication check separate from the CI check below.
8. [Check the CI result before a story merge](20261206-autopilot-design-merge-checks-ci.md) (P2).
9. [Keep a separate runner account on a manual `AP resume`](20261207-autopilot-resume-moves-separate-runner.md) (P2).
   With no account switch, the session can move to the account of the command.
10. [Keep notification secrets of a run log out of the chat](20261207-autopilot-runner-log-notification-secrets.md) (P2).
    A send error can contain a webhook URL. Keep this requirement separate from the repository classifier guard.
11. [Count an answer in the session inbox as not final in the prompt check of a decision](20261210-autopilot-decision-check-inbox-answer.md) (P2).
    A correct answer of a decision model can settle `gave-up` before the supervisor reads its inbox.
12. [Restart a lost conductor in flow recover, not a chat design worker](20261210-autopilot-recover-lost-conductor.md) (P2).
    `flow recover` gives only a reason for a dead conductor; it must give the action that restarts it.
13. [Resume a run of the conductor at the reset of a long usage limit](20261210-autopilot-conductor-resume-limit-at-reset.md) (P2).
    With no chat, a story run that fails on a long limit gets only a `run-failed` question, not a resume at the reset.
14. [Make the decision budget of a flow fit an epic with many stories](20261210-autopilot-decision-budget-per-story.md) (P2).
    30 decision starts for the flow run out after 4 to 6 story plans; then the timer stops the whole flow.
15. [Show the flow live in the orchestrator chat, for each host](20261210-autopilot-live-flow-view-in-chat.md) (P2).
    One snapshot feeds a Claude Code mod, a live Orca board, a Codex status line and `AP flow top`, with no model tokens.
16. [Show the flow in a live terminal view (AP flow top)](20261210-autopilot-flow-top-terminal-view.md) (P2).
17. [End an agent process that hangs after its session ended](20261213-autopilot-agent-hangs-after-its-session.md) (P2).
    The runner waits for a `claude -p` that does not exit. With no chat, the flow then waits with no end.
18. [Run the side work of the user in a routed subagent](20261213-autopilot-side-work-subagents.md) (P2).
   The chat stays an orchestrator. Keep `AP route-agent` for it, or replace it, before [removing the worker path](20261211-autopilot-remove-the-worker-path-code.md).
19. [Add a Telegram notifier](20261214-autopilot-telegram-notifier.md) (P2).
    A driver process like the watchdog sends questions, results and problems through a Telegram bot, as ralphex does, and answers a read-only `/status` command.
20. [Validate effective settings before a run](20261215-autopilot-validate-settings-before-run.md) (P2).
    Check the settings the run will use and suggest a fix for each invalid setting.
21. [Apply recommendations to routine questions throughout a flow](20261215-autopilot-answer-routine-questions.md) (P2).
    Apply safe recommendations immediately, including in preflight and during implementation.

## Next: remaining P3 work (`worth: yes`)

22. [Send a desktop notification on Windows](20261206-autopilot-windows-desktop-notification.md) (P3).
23. [Use one name for the lock stale test hook](20261206-autopilot-lock-stale-hook-names.md) (P3).
24. [Wait for an orphan pull request create in `design publish`](20261206-autopilot-design-publish-orphan-create.md) (P3).
25. [Let `design merge` take a stopped story that has a ready pull request](20261206-autopilot-design-merge-stopped-story.md) (P3).
    `publish` records `published_status` as `stopped`, but `check_run` needs `done`. This is not the later-commit requirement above.
26. [Add a prompt-free `agrouter quota` command](20261206-agrouter-prompt-free-quota-command.md) (P3).
    The new command needs the separate agrouter usage-reply fix. Then add the caller step in autopilot.
27. [Let agrouter refuse a `url` or `api_key` from the repository config](20261206-agrouter-refuse-repository-classifier-key.md) (P3).
    The agrouter guard is separate from the existing driver check. Keep the current priority; the record does not prove exploitation.
28. [Make the agrouter Windows installer work with a PowerShell 7 module path](20261206-agrouter-installer-get-filehash.md) (P3).
29. [Do not read `CLAUDE_CONFIG_DIR=~/.claude` as the default Claude folder](20261207-autopilot-claude-config-dir-default.md) (P3).
30. [Let `AP stop` stop a session whose supervisor has not registered yet](20261207-autopilot-stop-during-start.md) (P3).
31. [Keep the owner chat when a process with no chat id resumes a session](20261207-autopilot-resume-loses-owner.md) (P3).
32. [Do not start a program of the repository folder on Windows](20261207-autopilot-windows-current-folder-lookup.md) (P3).
33. [Keep the older autopilot tests away from the configs of the user](20261207-autopilot-older-tests-read-user-configs.md) (P3).
34. [Take the URL of a new pull request only from its own line](20261209-autopilot-request-url-of-a-notice.md) (P3).
35. [Show a notification when the iTerm session of the chat is gone](20261209-autopilot-iterm-missing-session.md) (P3).
36. [Do not read an unwrapped agent line that starts with `ERROR:` as a runner failure](20261209-autopilot-agent-error-line-false-update.md) (P3).
    Unittest output gives a false `⚠` update. A marker on runner lines in ralphex could fix it.
37. [Keep an answer that comes before the driver checks the outcome `asked`](20261211-autopilot-answer-before-asked-check.md) (P3).
    A fast answer to the question of a decision model settles `gave-up`, and the answer is lost.
38. [Give the recommend test time before its auto answer](20261210-autopilot-recommend-test-deadline-race.md) (P3).
    Its 2 s question deadline passes before the `recommend` process starts, also when the test runs alone.
39. [Let `design start` start an epic with no `gh` or `glab` when the driver runs it](20261210-autopilot-design-start-needs-gh.md) (P3).
    The conductor can merge with no pull request, but `design start` refuses such a repository.
40. [Check the worktree of a requeued story for an open merge](20261210-autopilot-requeue-open-merge.md) (P3).
    A stopped fix model can leave a merge open, and the new plan starts on top of it.
41. [Remove the worker-path code of the driver and the value `off` of `driver_steps`](20261211-autopilot-remove-the-worker-path-code.md) (P3).
    Story 14 turned the driver on by default; only the tests of the old worker path use `off` now.
42. [Let the conductor continue a flow that `flow rebuild` made from the branches](20261211-autopilot-rebuild-has-no-conductor.md) (P3).
    A rebuild with no mirror writes no conductor record, so `flow recover` gives worker items again.
43. [Let the conductor continue a flow that autopilot 2.1.0 started](20261212-autopilot-adopt-a-flow-from-2-1-0.md) (P3).
    A flow from before the upgrade has no conductor record, so the chat runs its stories by hand.
44. [Start the conductor again for a story that the user queues after the conductor ended](20261211-autopilot-requeue-after-the-conductor-ended.md) (P3).
    A `done` conductor record never starts again, so a failed story queued later has no conductor.
45. [Let a flow start from an existing epic file, such as a converted svtlv design](20261211-autopilot-converted-epic-has-no-flow.md) (P3).
    The conductor starts an epic only from a task, so `autopilot-design --convert` ends with a ready file and no flow.
46. [Check the headers of a real design session against a real ralphex log](20261209-autopilot-design-session-headers.md) (P3).
    The model line of a design session assumes `plan iteration N` and `plan review round N`.
47. [Do not report a stall while the agent waits for a long command](20261213-autopilot-false-stall-in-a-long-command.md) (P3).
    A test suite of more than 20 min gives a false `No output` line.
48. [Keep the NoChat epic scenario alive after a restart of its fake runner](20261213-autopilot-epic-scenario-repeated-prompt.md) (P3).
    The fake asks its prompt again after a restart, and the test answers only once.

## Value decision open (`worth: later`)

- [Log a missing session after a second resume on the new account](20261208-autopilot-gone-session-after-second-resume.md) (P3).
- [Carry the newer conversation after a switch back to an earlier account](20261208-autopilot-carry-older-copy-after-switch-back.md) (P3).
- [Tell apart accounts that log in with a token or an API key](20261206-autopilot-account-record-token-logins.md) (P3).
- [Stop the runner gracefully when SIGINT is ignored by the parent shell](20261206-autopilot-stop-with-ignored-sigint.md) (P3).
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
- [Do not read a heading such as `## Tasks` as a task in the wrong format](20261209-autopilot-plan-check-plural-headings.md) (P3).
- [Name the test files that read a changed file](20261209-run-tests-files-that-read-a-changed-file.md) (P3).
  A test of a file text fails one or more tasks late, because a task runs only the tests of its modules.
- [Publish a failed or stopped SIMPLE run as a draft from the driver](20261211-autopilot-simple-draft-of-failed-run.md) (P3).
  The conductor publishes a done run only, so the user must run `AP publish` for the commits of such a run.
- [Hand the plan over safely when a run by hand starts during a revision](20261211-autopilot-run-by-hand-during-a-revision.md) (P2).
  The runner can read a plan with half of a revision, because the model stops only after the run starts.

## Existing plans

[Autopilot 2.0.0](../plans/completed/20261201-autopilot-2-orchestrator.md) reached the default branch in [PR #2](https://github.com/svtlv/cc-stuff/pull/2). Its post-completion checks require real SIMPLE and COMPLEX flows, Codex with and without subagents, host plugin validation, and cross-platform CI evidence. The checked implementation tasks do not prove those manual checks.

[Autopilot 2.1.0](../designs/completed/20261206-autopilot-limit-recovery.md) reached the default branch in [PR #24](https://github.com/svtlv/cc-stuff/pull/24). Its earlier supervisor, account-switch, and reset-wake work must not return as new deliverables. The linked residual records remain open.

[Autopilot 2.2.0](../designs/completed/20261209-autopilot-ralphex-design-step.md) is implemented in [PR #41](https://github.com/svtlv/cc-stuff/pull/41). It reaches the default branch when that pull request merges. Its residual records are in the lists above.

Persistent ralphex session resume belongs to the ralphex repository. Its worktree restart and progress-preservation gaps remain separate outcomes. Keep the owner's feature step IDs.
