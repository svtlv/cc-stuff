# Backlog navigation

The linked records contain the requirements, status, and owner decisions. This order follows their recorded priorities. It does not change the feature step IDs or authorize implementation. Each item stays in `docs/backlog/<YYYYMMDD>-<slug>.md` until the fixing commit removes it.

## Next: remaining fixes and features (`worth: yes`)

1. [Add background partner mode](20261201-partner-background-mode.md) (P2).
   Feature step 3: select the mode in a design. Complete it before feature step 2 below.
2. [Use a partner as a flow expert](20261201-autopilot-partner-flow-expert.md) (P2).
   Feature step 2 is blocked by background partner mode. Keep the optional dependency and response-time limit.
3. [Use TypeSafe Jev for flow decisions](20261201-autopilot-jev-flow-decisions.md) (P2).
   Feature step 4: start with the triage recommendation. A classifier failure must not block the flow.
4. [Use the ralphex design step to write an epic](20261207-autopilot-use-ralphex-design-step.md) (P2).
   Needs ralphex.windows v1.7.0-windows.7 or newer. Keep the design check, the epic branch, and the parallel stories in autopilot.
5. [Send a desktop notification on Windows](20261206-autopilot-windows-desktop-notification.md) (P3).
   `wake.notify` sends nothing there, so a host without a push tool gives no push for a question.
6. [Use one name for the lock stale test hook](20261206-autopilot-lock-stale-hook-names.md) (P3).
   The driver reads `AUTOPILOT_LOCK_STALE_S` and `AUTOPILOT_LOCK_STALE` for one value.
7. [Wait for an orphan pull request create in `design publish`](20261206-autopilot-design-publish-orphan-create.md) (P3).
   A rerun at once reports a false error; the next rerun reuses the request.

## Value decision open (`worth: later`)

- [Log a missing session after a second resume on the new account](20261208-autopilot-gone-session-after-second-resume.md) (P3).
- [Carry the newer conversation after a switch back to an earlier account](20261208-autopilot-carry-older-copy-after-switch-back.md) (P3).
  After A, B, A, the folder of A keeps its older file.
- [Tell apart accounts that log in with a token or an API key](20261206-autopilot-account-record-token-logins.md) (P3).
  The account record holds no token, so these logins all read as `default`. A non-secret hash label is a possible fix.

## Existing plans

[Autopilot 2.0.0](../plans/20261201-autopilot-2-orchestrator.md) reached the default branch in [PR #2](https://github.com/svtlv/cc-stuff/pull/2). Its post-completion checks still require real SIMPLE and COMPLEX flows, Codex with and without subagents, host plugin validation, and cross-platform CI evidence. The checked implementation tasks do not prove those manual checks.

Persistent ralphex session resume is a cross-repository dependency, not completed work of this repository. Keep the owner's feature step IDs.

## Actionable (`worth: yes`)

- [Share limits, quota checks and a run cap per account across projects](20261206-autopilot-multi-project-account-limits.md) (P2).
- [Do not skip a ticked task whose commit is missing after a runner crash](20261206-autopilot-restart-skips-uncommitted-task.md) (P2).
- [Let `design merge` take a stopped story that has a ready pull request](20261206-autopilot-design-merge-stopped-story.md) (P3).
- [Merge the story commits that came after the publish](20261209-autopilot-design-merge-after-publish-commits.md) (P2).
  `design merge` takes `published_sha`, so a fix commit after the publish stays out of the epic.
  `publish` records `published_status` `stopped`, and `check_run` needs `done`.
- [Add a prompt-free `agrouter quota` command](20261206-agrouter-prompt-free-quota-command.md) (P3).
  `AP quota-probe` then adds an agrouter step between the limit episode and the disk record.
- [Let agrouter refuse a `url` or `api_key` from the repository config](20261206-agrouter-refuse-repository-classifier-key.md) (P3).
  Closes the gap between the driver check and the agrouter config read.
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
- [Keep notification secrets of a run log out of the chat](20261207-autopilot-runner-log-notification-secrets.md) (P2).
  A ralphex send error can hold a webhook URL, and autopilot shows log lines.
- [Do not start a program of the repository folder on Windows](20261207-autopilot-windows-current-folder-lookup.md) (P3).
  Only the check of the repository tools skips the current folder today.
- [Keep the older autopilot tests away from the configs of the user](20261207-autopilot-older-tests-read-user-configs.md) (P3).
  A config variable of the user can change their results.
- [Take the URL of a new pull request only from its own line](20261209-autopilot-request-url-of-a-notice.md) (P3).
  A notice with a link in the output of `gh` or `glab` gives a wrong URL.
- [Show a notification when the iTerm session of the chat is gone](20261209-autopilot-iterm-missing-session.md) (P3).
  The wake line is lost, and the driver counts it as sent.
- [Do not read an unwrapped agent line that starts with `ERROR:` as a runner failure](20261209-autopilot-agent-error-line-false-update.md) (P3).
  Unittest output gives a false `⚠` update. A marker on runner lines in ralphex could fix it.
- [Count an answer in the session inbox as not final in the prompt check of a decision](20261210-autopilot-decision-check-inbox-answer.md) (P2).
  A correct answer of a decision model can settle `gave-up` before the supervisor reads its inbox.
- [Keep an answer that comes before the driver checks the outcome `asked`](20261211-autopilot-answer-before-asked-check.md) (P3).
  A fast answer to the question of a decision model settles `gave-up`, and the answer is lost.
- [Restart a lost conductor in flow recover, not a chat design worker](20261210-autopilot-recover-lost-conductor.md) (P2).
  `flow recover` gives only a reason for a dead conductor; it must give the action that restarts it.
- [Resume a run of the conductor at the reset of a long usage limit](20261210-autopilot-conductor-resume-limit-at-reset.md) (P2).
  With no chat, a story run that fails on a long limit gets only a `run-failed` question, not a resume at the reset.
- [Make the decision budget of a flow fit an epic with many stories](20261210-autopilot-decision-budget-per-story.md) (P2).
  30 decision starts for the flow run out after 4 to 6 story plans; then the timer stops the whole flow.
- [Give the recommend test time before its auto answer](20261210-autopilot-recommend-test-deadline-race.md) (P3).
  Its 2 s question deadline passes before the `recommend` process starts, also when the test runs alone.
- [Let `design start` start an epic with no `gh` or `glab` when the driver runs it](20261210-autopilot-design-start-needs-gh.md) (P3).
  The conductor can merge with no pull request, but `design start` refuses such a repository.
- [Check the worktree of a requeued story for an open merge](20261210-autopilot-requeue-open-merge.md) (P3).
  A stopped fix model can leave a merge open, and the new plan starts on top of it.
- [Show the flow live in the orchestrator chat, for each host](20261210-autopilot-live-flow-view-in-chat.md) (P2).
  One snapshot feeds a Claude Code mod, a live Orca board, a Codex status line and `AP flow top`, with no model tokens.
- [Remove the worker-path code of the driver and the value `off` of `driver_steps`](20261211-autopilot-remove-the-worker-path-code.md) (P3).
  Story 14 turned the driver on by default; only the tests of the old worker path use `off` now.
- [Let the conductor continue a flow that `flow rebuild` made from the branches](20261211-autopilot-rebuild-has-no-conductor.md) (P3).
  A rebuild with no mirror writes no conductor record, so `flow recover` gives worker items again.
- [Let the conductor continue a flow that autopilot 2.1.0 started](20261212-autopilot-adopt-a-flow-from-2-1-0.md) (P3).
  A flow from before the upgrade has no conductor record, so the chat runs its stories by hand.
- [Start the conductor again for a story that the user queues after the conductor ended](20261211-autopilot-requeue-after-the-conductor-ended.md) (P3).
  A `done` conductor record never starts again, so a failed story queued later has no conductor.
- [Let a flow start from an existing epic file, such as a converted svtlv design](20261211-autopilot-converted-epic-has-no-flow.md) (P3).
  The conductor starts an epic only from a task, so `autopilot-design --convert` ends with a ready file and no flow.
- [Rewrite the body of the autopilot README for the driver](20261211-autopilot-readme-describes-workers.md) (P2).
  Story 8 adds only the release text, and the README still describes the worker subagents of 2.1.0.

## Later (`worth: later`)

- [Stop the runner gracefully when SIGINT is ignored by the parent shell](20261206-autopilot-stop-with-ignored-sigint.md) (P3).
- [Detect a new Codex login in the same `CODEX_HOME`](20261207-autopilot-codex-login-same-home.md) (P3).
  First decide if autopilot may read the account id from `auth.json`.
- [Settle an account switch after a resume of its half-started session](20261207-autopilot-switch-failed-not-settled.md) (P3).
- [Register the `session-start` hook, or remove it](20261207-autopilot-session-start-hook.md) (P3).
- [Limit the restarts of a lost session by a worker](20261207-autopilot-worker-restart-has-no-budget.md) (P3).
- [Simplify the agent rule and the setup lines of doctor](20261208-autopilot-simplify-setup-checks.md) (P3).
  Four functions hold the agent rule, and doctor keys its setup lines by their text.
- [Give a run with no flow the Orca chat target](20261208-autopilot-standalone-run-no-orca-chat.md) (P3).
  In an Orca chat, its wake line is only a desktop notification.
- [Wake the chat for a question that it never showed](20261209-autopilot-question-never-shown-no-wake-up.md) (P3).
  With no live session, such a question holds the idle wake-up back.
- [Wake the chat for a done flow with no final report](20261209-autopilot-done-flow-report-no-wake-up.md) (P3).
  A limit or a closed chat after the publish leaves no report.
- [Send the idle wake line when the network check is wrong](20261209-autopilot-idle-wake-wrong-network-check.md) (P3).
  A firewall can block the public APIs while a gateway works.
- [Arm a wake-up for a limit that gives its reset only as text](20261208-autopilot-text-reset-gets-no-wake-up.md) (P3).
  With no disk record of the CLI, such a limit gets no wake-up.
- [Cancel the login question when the watchdog gives up on a paused run](20261208-autopilot-login-question-after-watchdog-gives-up.md) (P3).
- [Let the watchdog compare the selected Orca profile](20261208-autopilot-watchdog-ignores-orca-profile.md) (P3).
  A profile switch with no new chat call moves no run.
- [Wake a chat that hits a limit while no runner is limited](20261208-autopilot-chat-only-limit-no-wake-up.md) (P3).
  Only a line of the idle wake-up, which does not know the reset time, can continue such a flow.
- [Report a config change between two attempts of one supervisor](20261208-autopilot-restart-config-change-not-reported.md) (P3).
  The restart cannot resume the session, and no decision line says it.
- [Keep the wake-up of a limited runner on a separate account](20261208-autopilot-wake-up-separate-runner-account.md) (P3).
- [Do not read a heading such as `## Tasks` as a task in the wrong format](20261209-autopilot-plan-check-plural-headings.md) (P3).
  A correct plan gets a false warning.
- [Check the headers of a real design session against a real ralphex log](20261209-autopilot-design-session-headers.md) (P3).
  The model line of a design session assumes `plan iteration N` and `plan review round N`.
- [Name the test files that read a changed file](20261209-run-tests-files-that-read-a-changed-file.md) (P3).
  A test of a file text fails one or more tasks late, because a task runs only the tests of its modules.
- [Publish a failed or stopped SIMPLE run as a draft from the driver](20261211-autopilot-simple-draft-of-failed-run.md) (P3).
  The conductor publishes a done run only, so the user must run `AP publish` for the commits of such a run.
- [Hand the plan over safely when a run by hand starts during a revision](20261211-autopilot-run-by-hand-during-a-revision.md) (P2).
  The runner can read a plan with half of a revision, because the model stops only after the run starts.
