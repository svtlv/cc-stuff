# Backlog navigation

Deferred work, one file per item: `docs/backlog/<YYYYMMDD>-<slug>.md`. The linked records hold the requirements and priority decisions. A fixed item is removed with `git rm` in the commit that fixes it.

## Autopilot feature steps (`worth: yes`)

Do 3 before 2: the flow expert needs a partner that runs without a terminal tab.

1. [Route autopilot subagents through agrouter](20261201-autopilot-agrouter-subagent-model-routing.md) (P2).
   Pick the model and effort of each subagent with the agrouter decision.
2. [Use a partner agent as a flow expert](20261201-autopilot-partner-flow-expert.md) (P2).
   A second model checks each flow question before it is answered or shown.
3. [Add a background mode to the partner skill](20261201-partner-background-mode.md) (P2).
   Run a partner with no terminal tab. The mode is not decided yet.
4. [Use TypeSafe Jev for flow decisions](20261201-autopilot-jev-flow-decisions.md) (P2).
   Start with triage: one story with one plan, or an epic with a design and several plans.

## Autopilot 2 review follow-ups

1. [Move the design-stage changes to the epic branch](20261202-autopilot-design-source-file-cleanup.md) (P2).
   `design start` leaves the design, new backlog items and README edits in the source checkout.
2. [Give a queued flow prompt a safety deadline](20261202-autopilot-flow-prompt-safety-deadline.md) (P2).
3. [Close the test gaps and small duplicates of the review](20261202-autopilot-review-test-gaps.md) (P3).
4. [Refuse a story branch that an earlier epic left behind](20261202-autopilot-stale-story-branch-reuse.md) (P3).

## Autopilot runner defects seen in the 2.0.0 run

1. [Keep the supervisor alive when the host ends the chat](20261202-autopilot-supervisor-dies-with-chat.md) (P1).
   The supervisor died eight times during limit waits; each restart repeated work.
2. [Continue a limited flow at once after a Claude account switch](20261203-autopilot-account-switch-stalls-flow.md) (P1).
   The flow waited for the old account's reset while the chat had a new account with quota.
3. [Continue a limited flow on its own at the reset](20261204-autopilot-flow-no-auto-continue-after-limit.md) (P1).
   Nothing woke the chat at the reset; the flow waited 4 h for a user message.
4. [Stop after a task only when its commit exists](20261202-autopilot-stop-after-task-before-commit.md) (P2).
5. [No task start line when every task is done](20261202-autopilot-task-line-after-all-done.md) (P3).
6. [Make the routed codex wrapper carry ralphex session resumes](20261203-autopilot-codex-wrapper-resume.md) (P2).
   ralphex adds `resume <id> -` for any `codex_command`; setup must keep the forward correct.

## Autopilot defects seen in the Windows ATH-2391 run (before 2.0)

1. [Start the runner on Windows without its own console window](20261203-autopilot-windows-runner-console-window.md) (P2).
   Closing the runner's console window stopped the run and used up a restart.
2. [Run Windows PowerShell commands with a clean module path](20261203-autopilot-windows-powershell-module-path.md) (P3).
3. [Open a ready pull request when a stopped run finished its work](20261203-autopilot-ready-pr-after-stopped-run.md) (P3).
