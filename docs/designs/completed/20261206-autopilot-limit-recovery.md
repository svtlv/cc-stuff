# Autopilot limit recovery and backlog fixes

| | |
|---|---|
| Status | Not started. |
| Date | 2026-12-06 |
| Scope | The `autopilot` plugin: the driver package `autopilot/skills/autopilot/scripts/autopilot_driver/` (supervisor, sessions, flows, design, publish, hooks, doctor, templates), a new watchdog, the setup assets (the Codex wrappers) and the configs that setup writes, the skills and their references (also how they show questions), and the tests in `tests/`. No ralphex or agrouter change. |
| How it was made | From the 14 open backlog items that are not about partner or Jev integration, in autopilot flow `flow-20261206-085231-4afd`. The user answered the watchdog, scope, kill-safety, ralphex-resume and question-display questions. The design workers answered the trivial questions. |
| Next step | Each story in [Implementation stories](#6-implementation-stories) becomes its own plan in `docs/plans/`. The plan of a story settles its open questions. This file is in `docs/designs/` because the runner treats every file in `docs/plans/` as a plan. |

<!-- autopilot:steps -->
| Story | Title | Depends on | State | Plan | Branch | PR |
|---|---|---|---|---|---|---|
| 1 | Start the supervisor outside the host | none | done | `docs/plans/20261206-story-1-start-the-supervisor-outside-the-host.md` | `feature/autopilot-limit-recovery-1-start-the-supervisor-outside-the-host` | [#5](https://github.com/svtlv/cc-stuff/pull/5) |
| 2 | Make the driver state and operations kill-safe | none | done | `docs/plans/20261206-autopilot-story-2-kill-safe-driver.md` | `feature/autopilot-limit-recovery-2-make-the-driver-state-and-operations-kil` | [#10](https://github.com/svtlv/cc-stuff/pull/10) |
| 3 | Show every question so the user sees it, without a blocking dialog | none | done | `docs/plans/20261206-autopilot-story-3-show-every-question.md` | `feature/autopilot-limit-recovery-3-show-every-question-so-the-user-sees-it` | [#4](https://github.com/svtlv/cc-stuff/pull/4) |
| 4 | Resume every autopilot process at its exact step | 2 | done | `docs/plans/20261206-autopilot-story-4-resume-every-autopilot-process-at-its-exact-step.md` | `feature/autopilot-limit-recovery-4-resume-every-autopilot-process-at-its-ex` | [#14](https://github.com/svtlv/cc-stuff/pull/14) |
| 5 | Record the account and probe the quota | 1 | done | `docs/plans/20261206-story-5-record-the-account-and-probe-the-quota.md` | `feature/autopilot-limit-recovery-5-record-the-account-and-probe-the-quota` | [#7](https://github.com/svtlv/cc-stuff/pull/7) |
| 6 | Follow an account switch at any stage | 4, 5 | done | `docs/plans/20261207-autopilot-story-6-follow-an-account-switch-at-any-stage.md` | `feature/autopilot-limit-recovery-6-follow-an-account-switch-at-any-stage` | [#17](https://github.com/svtlv/cc-stuff/pull/17) |
| 7 | Keep the exact runner resume across an account switch | 6 | done | `docs/plans/20261208-autopilot-story-7-keep-the-exact-runner-resume-across-an-account-switch.md` | `feature/autopilot-limit-recovery-7-keep-the-exact-runner-resume-across-an-a` | [#20](https://github.com/svtlv/cc-stuff/pull/20) |
| 8 | Restart lost supervisors with a watchdog | 1, 4 | done | `docs/plans/20261207-autopilot-story-8-restart-lost-supervisors-with-a-watchdog.md` | `feature/autopilot-limit-recovery-8-restart-lost-supervisors-with-a-watchdog` | [#18](https://github.com/svtlv/cc-stuff/pull/18) |
| 9 | Wake the chat at the reset and continue the flow | 6, 8 | done | `docs/plans/20261208-autopilot-story-9-wake-the-chat-at-the-reset-and-continue-the-flow.md` | `feature/autopilot-limit-recovery-9-wake-the-chat-at-the-reset-and-continue` | [#21](https://github.com/svtlv/cc-stuff/pull/21) |
| 10 | Count a task as done only with its commit | none | done | `docs/plans/20261206-autopilot-story-10-count-a-task-as-done-only-with-its-commit.md` | `feature/autopilot-limit-recovery-10-count-a-task-as-done-only-with-its-commi` | [#6](https://github.com/svtlv/cc-stuff/pull/6) |
| 11 | Open a ready pull request when a stopped run finished | 2, 10 | done | `docs/plans/20261206-autopilot-story-11-ready-pr-after-stopped-run.md` | `feature/autopilot-limit-recovery-11-open-a-ready-pull-request-when-a-stopped` | [#13](https://github.com/svtlv/cc-stuff/pull/13) |
| 12 | Give queued prompts a safety deadline | 2 | done | `docs/plans/20261206-autopilot-story-12-safety-deadline.md` | `feature/autopilot-limit-recovery-12-give-queued-prompts-a-safety-deadline` | [#12](https://github.com/svtlv/cc-stuff/pull/12) |
| 13 | Start the epic clean and guard story branches | 2 | done | `docs/plans/20261207-autopilot-story-13-clean-epic-start.md` | `feature/autopilot-limit-recovery-13-start-the-epic-clean-and-guard-story-bra` | [#15](https://github.com/svtlv/cc-stuff/pull/15) |
| 14 | Carry Codex session resumes through the generated wrappers | none | done | `docs/plans/20261206-autopilot-story-14-carry-codex-session-resumes-through-the-generated-wrappers.md` | `feature/autopilot-limit-recovery-14-carry-codex-session-resumes-through-the` | [#8](https://github.com/svtlv/cc-stuff/pull/8) |
| 15 | Keep the ralphex resume match in configs and restarts | 4, 14 | done | `docs/plans/20261208-autopilot-story-15-keep-the-ralphex-resume-match.md` | `feature/autopilot-limit-recovery-15-keep-the-ralphex-resume-match-in-configs` | [#19](https://github.com/svtlv/cc-stuff/pull/19) |
| 16 | Route subagents through agrouter | none | done | `docs/plans/20261206-story-16-route-subagents-through-agrouter.md` | `feature/autopilot-limit-recovery-16-route-subagents-through-agrouter` | [#9](https://github.com/svtlv/cc-stuff/pull/9) |
| 17 | Clean Windows process launches | 1 | done | `docs/plans/20261206-story-17-clean-windows-process-launches.md` | `feature/autopilot-limit-recovery-17-clean-windows-process-launches` | [#11](https://github.com/svtlv/cc-stuff/pull/11) |
| 18 | Close the review test gaps and duplicates | 3, 7, 9, 11, 12, 13, 15, 16, 17, 20 | done | `docs/plans/20261208-autopilot-story-18-close-the-review-test-gaps-and-duplicates.md` | `feature/autopilot-limit-recovery-18-close-the-review-test-gaps-and-duplicate` | [#22](https://github.com/svtlv/cc-stuff/pull/22) |
| 19 | Release autopilot 2.1.0 | 18 | done | `docs/plans/20261209-release-autopilot-2-1-0-story-19.md` | `feature/autopilot-limit-recovery-19-release-autopilot-2-1-0` | [#23](https://github.com/svtlv/cc-stuff/pull/23) |
| 20 | Make the setup clear for new and existing users | none | done | `docs/plans/20261207-autopilot-story-20-make-the-setup-clear.md` | `feature/autopilot-limit-recovery-20-make-the-setup-clear-for-new-and-existin` | [#16](https://github.com/svtlv/cc-stuff/pull/16) |
<!-- /autopilot:steps -->

## 1. Goal

Autopilot must run well on small subscriptions such as Claude Pro, where the 5-hour limit stops the work many times a day. After each stop it must continue at the exact point of the stop, with no repeated work and no user message. A stop can come from a rate limit, the end of the chat, an account switch, a lost supervisor or worker, or another failure. An account switch can come at any stage, also without a limit, and the flow continues on the new account from the point of the switch. When the keep-alive layers fail, a kill of any autopilot process at any moment (`SIGKILL`, reboot, power loss, a user or host kill) also continues at the exact autopilot step of the kill. Everything that autopilot generates or configures for ralphex (the Codex wrappers, the configs and each restart) keeps the ralphex session resume working, also across an account switch. A timed question never blocks the flow and never gets lost: the chat shows it as plain text at the end of its message, with a notification, and never in a blocking dialog. The watchdog, the supervisors and the other scripts spend no model tokens on long runs, and the chat and the workers wake only for real events. The epic also closes the other open autopilot backlog items, so the backlog keeps only the partner and Jev items.

### Non-goals

- No change to ralphex. This epic assumes the ralphex epic "Persistent session resume" (`ralphex/docs/designs/20261203-persistent-session-resume.md`): ralphex keeps the session id of each phase in its own record, resumes the interrupted session when the match rules pass, skips finished phases on a restart and waits out a limit in place (`--wait`). Autopilot does not read the ralphex record or any other ralphex file. It starts ralphex again with the same inputs, and ralphex decides.
- No new config. `.autopilot/config` and `~/.config/autopilot/config` keep only the `[timeouts]` section, as today. The epic adds no section, key or user-facing environment variable, and setup adds no key to `.ralphex/config` or `.agrouter/config`. Every new value is a fixed built-in default in the code: the watchdog check interval, the wake margin, the wake re-send interval and cap, the restart budget, the re-post at the reminder time, the quota-probe order, the session-carry rules, the journal paths and the `route-agent` cache. The safety deadline derives from the existing `runtime` timeout.
- No change to agrouter. A problem that agrouter must fix becomes a note for the agrouter repository.
- No dependency on Orca. Autopilot runs in any terminal: Terminal.app, iTerm2, tmux, a VS Code terminal, Windows Terminal or a plain SSH shell. Orca is only one optional wake target and one optional source of the profile id. No story may need the `orca` command, an `ORCA_*` variable or an Orca profile to reach its goal, and each Orca feature has a path without Orca.
- No dependency on one agent host. Autopilot is one plugin for every host: it installs from the Claude Code marketplace and from the Codex marketplace, and other hosts can follow. The chat that runs the skill can be any of them, and the runner can use another one. No story may need a tool, a hook, a variable or a folder of one host to reach its goal. Each such feature has a path for the other hosts in `hosts.md`, chosen by capability and not by host name.
- No headless orchestrator. The watchdog wakes the existing chat. It never starts a new hidden chat that uses quota.
- No partner or Jev work: `20261201-partner-background-mode.md`, `20261201-autopilot-partner-flow-expert.md` and `20261201-autopilot-jev-flow-decisions.md` stay in the backlog.

## 2. Today

- **Supervisor launch.** `sessions.launch_supervisor` starts `autopilot.py _supervise` with `common.detach_kwargs()`: `start_new_session=True` on macOS and Linux, `DETACHED_PROCESS` on Windows. The supervisor inherits the whole chat environment, also `ORCA_AGENT_SESSION_ID`, `ORCA_STRUCTURED_SESSION` and the other `ORCA_*` and `CLAUDE_CODE_*` values. Only the runner child loses `common.HOST_SESSION_VARS`, and that list has no `ORCA_*` name. In flow `flow-20261201-092601-ce33` the supervisor and ralphex died eight times, 5 to 35 minutes after the Orca chat went idle on its limit.
- **Limits.** `supervisor/limits.py` tracks one limit episode: tool, pattern, reset time, retries. Ralphex waits in place with `--wait=900s`. When the runner exits on a limit, `wait_out_limit` sleeps until the reset plus 1 minute, for at most 6 hours, inside the supervisor. A dead supervisor loses this wait. `limits.md` offers "Continue on Codex: start again with `-- --codex`" when Claude is limited.
- **Accounts.** `session.json` and the limit episode do not record the Claude account (`CLAUDE_CONFIG_DIR`, the Orca profile). `limits.md` says "reset under 6 h: wait", also when the chat now runs on another account with free quota. An Orca profile switch starts the chat again ("Continue where you left off"); the subagents of the old chat are gone, and nothing tells the runs or the queue about the new account.
- **Waking the chat.** `supervisor/attention.py` types a wake line into the owner tab (Orca terminal, tmux, WezTerm, kitty, iTerm2) or shows a notification. Only a live supervisor does this. An Orca chat session has `ORCA_AGENT_SESSION_ID` but no terminal handle, so it gets only a notification. `orca agent send <id> <text>` can send a message to such a chat, but the driver does not use it. Nothing arms a wake-up for the reset time.
- **Lost workers and sessions.** `flow next` reports `LOST`, `NO WORKER` and `QUIET WORKER`. The orchestrator restarts a worker with a hand-written resume brief (`orchestrator.md`). `AP resume` accepts only run sessions; a lost plan session starts the planning again.
- **Queued prompts.** A flow session with `queue_prompts` sets `deadline: None` on each runner prompt (`supervisor/prompts.py`). When the worker never adds the question, the prompt waits for ever.
- **Task completion.** `safe_point` in `supervisor/progress.py` treats ticked boxes as the end of a task, before the commit. After a resume with all boxes ticked, the update line says `Task ?/N started: ?`. `publish.py:447` opens a draft for every session that is not `done`.
- **Design start.** `design start` copies the epic to `epic/<slug>` and leaves the original and other flow changes in the source checkout. `design worktree` reuses any story branch with the computed name, also one of an old epic.
- **Kill safety.** `common.write_json` writes a temp file and renames it, with no `fsync`. `publish` (push, then the pull request), `design start`, `design merge`, the file move of `run --new-worktree` and the delivery of a queue answer have no journal: a kill between two steps leaves a half state that a second run must guess. A new supervisor starts with fresh state: an open limit wait, a queued stop and the restart counters are lost. `recovery.md` tells the chat to commit "wip: autopilot recovery" in a worktree before a restart.
- **Ralphex session resume.** ralphex.windows v1.7.0-windows.6 releases it. Ralphex keeps one record `.ralphex/progress/session-<stem>.json` (mode 0600) and resumes only when the phase and step, the executor and the command base name, the plan hash, the branch, HEAD, the base ref and the base commit match. Claude resumes with `--resume <id>` after the `--` of `agrouter exec claude`. Codex resumes with `<codex_command> exec <options> resume <id> -`. Ralphex still sends a configured model pin on a resume, and it adds no config key. `.ralphex/.gitignore` (written by ralphex) ignores `progress/` and `worktrees/`.
- **Codex wrappers.** Setup writes `codex-agrouter.sh`, or `.cmd` with `.py` on Windows, from `autopilot-setup/assets/` (`templates.cmd_install_wrapper`); `set-docs` writes them again. They drop the leading `exec` and pass every other argument after `--` to `agrouter exec codex`. agrouter then runs `codex exec -c model="<m>" -c model_reasoning_effort="<e>" <forwarded arguments>` (`agrouter/pkg/args/build.go`), so its flags come before `resume`. No test or probe checks the resume argv or that `codex exec` applies those flags to a resume. The marker `autopilot-wrapper` has no version, so setup cannot see an old generated wrapper.
- **Configs that setup writes.** `.ralphex/config` sets `claude_command = agrouter`, `claude_args = exec claude --doc=... -- <claude options>`, `codex_command = .ralphex/scripts/codex-agrouter.sh`, `plan_model`, `task_model` and `review_model` to `:`, and `wait_on_limit = 15m`. `doctor` checks the docs drift and the model specs, but not whether a setting breaks the ralphex resume. `doctor` detects `plan_review` support by the ralphex version (`patterns.PLAN_REVIEW_MIN`), but not session resume.
- **Sessions of the CLIs.** Claude keeps each conversation under the `projects/` folder of its config folder (`CLAUDE_CONFIG_DIR`, else `~/.claude`). Codex keeps each rollout under `sessions/` of `CODEX_HOME`. After an account switch to another profile, `--resume <id>` finds no conversation, so ralphex starts a fresh session and repeats the step.
- **Questions.** Every autopilot skill lists `AskUserQuestion` in `allowed-tools`, and `autopilot-setup` asks with it. `hosts.md` allows the question tool only for setup and asks for plain text during a run, but no rule covers the queue questions of a flow. A blocking dialog pauses the orchestrator turn until the user answers. When the queue takes the recommendation at the deadline, the dialog stays open, the next head is never shown, its timer never starts, and the flow stops. The driver can show a desktop notification (`wake.notify`), but only for a wake after a limit, never for a shown question. In this flow the user twice missed a plain-text question in the middle of a message, and `flow status` shows a worker that waits in `question wait` as running.
- **Other.** `Supervisor.spawn` starts the Windows runner without `CREATE_NO_WINDOW`. `routerlog.process_table` runs `powershell` with the inherited `PSModulePath`. Subagents start with the host default model. The autopilot 2 review left test gaps and small duplicates.

## 3. Target architecture

```
 user job domain (launchd · systemd --user · Windows job breakaway), clean environment
 ┌──────────────────────────────────────────────────────────────────────────────────────┐
 │ watchdog ──every check──▶ sessions/*/state.json ──pid gone──▶ AP resume (after reset)  │
 │    │                       flows/*/wake.json   ──reset + margin──▶ wake the chat ───┐  │
 │    ▼                                                                                │  │
 │ supervisor ──▶ ralphex (--wait, session resume, phase skip) ──▶ claude / codex       │  │
 │    └─ records the account; holds a sleep assertion                                  │  │
 └─────────────────────────────────────────────────────────────────────────────────────┼──┘
                                                                                       ▼
 chat (orchestrator) ◄── host wake-up │ typed wake line │ orca agent send (only in Orca) │ notification
    └─▶ account check ─▶ quota probe ─▶ AP flow recover ─▶ resume workers and sessions
```
**Note:** the supervisor, ralphex and the watchdog run outside the chat, so the end of the chat stops none of them. The ralphex features in the box come from the ralphex epic: autopilot only starts ralphex again with the same inputs. At the reset the watchdog wakes the chat. The chat checks the account and the quota, then continues each worker and session at its recorded point.

What protects the runner, layer by layer. No process can block a kill from outside (`SIGKILL`, the end of a job object). So the first layer prevents the kill, and the other layers bring the run back fast:

| Layer | What it does | Alive when | Limit |
|---|---|---|---|
| 0. Launch outside the host (Story 1) | The supervisor and ralphex are not in the chat's job, session or environment, so the end of the chat does not reach them. A sleep assertion keeps the machine awake while a run is active. | always | A user kill or a reboot still stops them. |
| 1. Worker (Story 8) | The worker that watches a session with `AP next` sees a lost supervisor at its next check and runs `resume` at once. | while the chat has quota | Workers are subagents: they end with the chat on its limit, which is exactly when the past kills happened. |
| 2. Watchdog (Story 8) | A user job checks every session. It resumes a lost one, after the reset when a limit is open. | always | It acts at its next check (minutes). |
| 3. Chat wake-up (Stories 9 and 18) | At the reset the chat wakes, checks the account and continues the workers with `flow recover`. Story 18 also wakes a chat that ended for another reason, for example a lost network after a sleep. | after the reset, or when the network is back | Needs a wake target (host scheduler, terminal tab or Orca chat) or a notification. No target needs Orca. |

**Note:** a worker never owns the runner as its child process: then the runner would end with the worker. A worker and the watchdog never both resume one session: they share one resume lock, and the second one gets the new session id.

How a restart keeps the ralphex session resume (Stories 14 and 15):

```
 AP resume / watchdog / switch ──▶ same argv, folder, plan path, branch, HEAD, executor, command
   └─▶ ralphex reads its own record ──match──▶ claude: agrouter exec claude --doc=… -- <options> --resume <id>
                                    │          codex:  codex-agrouter exec <options> resume <id> -
                                    │                    └─▶ agrouter exec codex --doc=… -- <options> resume <id> -
                                    └─no match──▶ fresh session; autopilot logs why when it caused it
```
**Note:** autopilot never reads the ralphex record. It keeps every input of the match the same, and its generated wrapper and configs carry the resume arguments to the CLI unchanged. When autopilot itself must change an input (for example the executor), it logs that the session is not resumable.

An account switch follows the same recovery path at any stage:

```
 switch (any terminal) ─► detect: hooks · flow next · next · watchdog ─► ACCOUNT CHANGED (point of the switch)
     ─► sessions on the old account: stop ─► carry the CLI session files of the run folder to the new account
     ─► start the same runner argv on the new account (ralphex resumes its session)
     ─► workers: flow recover ─► continue or new worker with the brief
     ─► queue: questions keep their state and deadlines ─► REPLAY in the new chat
```
**Note:** the switch needs no limit. The record of the account in each session tells which sessions move. The carry (Story 7) copies the conversation files, so `--resume <id>` finds the session under the new profile. A session on a separate runner account stays where it is.

Token budget. Long runs must not spend model tokens on watching:

| Part | Rule |
|---|---|
| Watchdog, supervisor, sleep guard, session carry, journals, every driver loop | Plain processes: they spend no model tokens and never call a model to check state. |
| Chat and workers (subagents) | Woken only by a real event: a question, a state change, a lost process, the reset wake-up or a user message. `flow next`, `next` and `question wait` block in the driver for long chunks (up to the host limit). No polling turn per minute; a `NO NEWS` return gets no chat text. |
| Long limit wait | Nothing wakes the chat or a worker before the reset plus the margin, except a real event or a user message. The wake-up fires once. The watchdog sends it again only when no chat took the flow after a long interval, with a cap. |
| Quota probe | First a check with no tokens: the reset time in the limit episode, then the CLI's own rate-limit record on disk. One cheap model call only when nothing else answers, at most once in 10 minutes for one account. |
| `route-agent` | The agrouter classifier only (no Claude tokens), with a cache per worker role and brief type. |
| Watch-only workers in a long run | The cheapest model (Story 16) and long blocking waits. |

**Note:** the table is a rule for every story. The stories that own a part check it in their "Done when".

Who owns what after the epic:

| Data | Owner | Where |
|---|---|---|
| Current chat account of the flow, each account switch | driver (`flow next`, hooks, watchdog) | `flow.json`, `decisions.jsonl` |
| Journals of multi-step operations (push, pull request, design start, merge, answer delivery, wake-up, account switch, session carry) | driver | `flows/<flow>/ops/`, `sessions/<id>/ops/` |
| Runner process, limit episode, account of the run | supervisor | `sessions/<id>/session.json`, `state.json` |
| Liveness of every supervisor, restarts after a death, reset wake-ups | watchdog | `watchdog/state.json`, `flows/<flow>/wake.json`, the events |
| Exact recovery action for each lost worker and session | driver (`flow recover`) | computed from `flow.json`, claims, sessions, drafts and the queue |
| Wake-up armed in the host (cron, ScheduleWakeup, auto continue) | orchestrator chat | recorded in `decisions.jsonl` |
| Ralphex session record, finished phases | ralphex | `.ralphex/progress/` (never read, moved or committed by autopilot) |
| Generated Codex wrapper and its version | setup (`templates`) | `.ralphex/scripts/codex-agrouter.*` |

## 4. Components

| Component | Change | Owns |
|---|---|---|
| Process launch (`common`, `sessions`, `supervisor/core`) | Changed: starts the supervisor as a user job with a clean environment; keeps the account variables; Windows children get no console | the launch method in `session.json` |
| Supervisor | Changed: records the account, holds an idle-sleep assertion on macOS, Windows and Linux, stops after a task only with its commit, reports uncommitted ticked work | session state, limit episode, account |
| Watchdog (new module and command) | New: a user-level job that restarts lost supervisors, after the reset when a limit is open, and wakes the chat at the reset | watchdog state, wake records |
| State files and journals (`common`, new journal module) | Changed: durable atomic writes; a journal with step markers for each multi-step operation; a test-only crash hook | operation journals |
| Flow recovery (`flows`, `control`, new `flow recover`) | Changed: a new supervisor restores the state of the lost one; an orphaned runner is stopped; `resume` also continues plan sessions; `flow recover` gives the exact next action and resume brief for each lost worker | recovery actions |
| Account and quota (new module) | New: reads the current account from the environment and probes the quota | none (computed) |
| Account switch (`flows`, `flowwatch`, `hooks`, watchdog) | New: detects a switch at any stage, moves the sessions of the old account and records the point of the switch | the flow account, switch records |
| Session carry (new module, used by `resume`) | New: copies the Claude and Codex session files of the run folder from the old account to the new one before a restart | carry journal |
| Wake (`wake`, `supervisor/attention`) | Changed: adds the Orca chat target (`orca agent send`) | wake targets |
| Flow watch and hooks (`flowwatch`, `watch`, `hooks`) | Changed: report `ACCOUNT CHANGED` and lost supervisors with the last write and the open limit; tell a new chat to resume | none (computed) |
| Queue (`supervisor/prompts`, `questions`) | Changed: a safety deadline for queued prompts | prompt deadlines |
| Publish | Changed: ready pull request when tasks and reviews finished; the reason for a draft | none |
| Design (`design`, `steps`) | Changed: `design start` moves the flow changes to the epic branch; `design worktree` refuses a story branch of another epic | epic commit, story branches |
| Codex wrappers (`autopilot-setup/assets`, `templates`) | Changed: a versioned marker; tested forward of a new and a resumed session; old generated wrappers upgraded | the wrapper text |
| Question display (skills, references, `flowwatch`, `flowcmd`, `questions`, `wake`) | Changed: every timed question as plain text at the end of the turn with a notification, never a blocking dialog; an "Open question" block on every reply; a re-post at the reminder; `waiting for you` for a waiting worker; a warning for an unshown agent answer; a plain-text reply maps to the queue answer | the reply mapping, re-post state |
| Routing (new `route-agent` command) | New: asks agrouter for the model and effort of each subagent | `decisions.jsonl` entries `by: agrouter` |
| Setup, doctor, preflight (`doctor`, `capabilities`, `docsconfig`) | Changed: resume-safety checks of the configs and the wrapper, ralphex session-resume detection, wake-up check, account advice, PowerShell module path | none |
| Skills and references | Changed: `limits.md`, `orchestrator.md`, `recovery.md`, `control.md`, `hosts.md`, `preflight.md`, setup references, `autopilot/README.md` | the rules for the chat and the workers |

## 5. Security

- The watchdog and the supervisors run as the user, in the user domain (`gui/<uid>` on macOS, `systemd --user`, a user job on Windows). Nothing needs root or a system service.
- The account record holds only the `CLAUDE_CONFIG_DIR` path, the `CODEX_HOME` path, the Orca profile id (`default` outside Orca) and a short hash of the Claude account id (Story 6). The watchdog reads Orca's selected profile only to compare it; it never changes it. It never holds a token, a key or a credential file content. The quota probe uses the CLIs' own login.
- The session carry copies only conversation files of the run folder, from one profile folder of the same user to another, with mode 0600. It never copies a credential file, a settings file or a file of another project, and never overwrites or deletes a file. The conversation holds repository content that the same user already has.
- Autopilot never reads, moves or commits `.ralphex/progress/` (the ralphex record holds session ids). Its file moves and commits skip that folder, also when `.ralphex/.gitignore` is missing.
- The clean environment removes the host session variables, also `ORCA_AGENT_SESSION_SPAWN_TOKEN` and `CLAUDE_CODE_MESSAGING_TOKEN`, from the supervisor and the runner. The watchdog keeps the Orca chat id only as data, to send the wake line.
- The watchdog sends a wake line only to the chat that the flow recorded (its tab or Orca session id). The text is fixed automation text with the flow id; it never carries user data.
- The watchdog only runs `resume` and the wake. It never pushes, merges, deletes a branch or changes a config.
- The `route-agent` command passes the subagent brief to agrouter, as the runner already does with each prompt. It uses the classifier key from the global config, never from the repository.

## 6. Implementation stories

Each story ships alone and keeps autopilot working. Story 3 makes every question of a flow visible and non-blocking; it needs nothing and starts in the first wave. Stories 1, 2 and 4 to 9 build the recovery: the supervisor outside the host, the kill-safe driver, the exact resume of every autopilot process, the account record, the account switch, the session carry, the watchdog and the wake-up. Story 9 turns on the full path at the reset. Stories 14 and 15 make the generated wrappers, the configs and the restarts keep the ralphex session resume. Stories 10 to 17 run in parallel with the recovery stories where their dependencies allow. Story 18 cleans up after all code stories, and Story 19 releases version 2.1.0.

Each story deletes the backlog files that it fixes, and their lines in `docs/backlog/README.md`, in its fixing commit. A backlog item that more than one story fixes is deleted by the last of them (named in the scope).

```
1 Supervisor outside the host ──▶ 5 Account record ──┐
2 Kill-safe driver ──▶ 4 Exact resume ───────────────┴──▶ 6 Account switch ──▶ 7 Session carry across a switch
1 and 4 ──▶ 8 Watchdog
6 and 8 ──▶ 9 Wake at the reset
1 ──▶ 17 Windows launches
3 Visible questions
10 Task done with its commit ──┐
2 ─────────────────────────────┴──▶ 11 Ready pull request
2 ──▶ 12 Safety deadline
2 ──▶ 13 Clean epic start
14 Codex wrapper resume ──┐
4 ────────────────────────┴──▶ 15 Resume-safe configs and restarts
16 Subagent routing
20 Clear setup
3, 7, 9, 11, 12, 13, 15, 16, 17, 20 ──▶ 18 Test gaps ──▶ 19 Release
```
**Note:** each line shows the stories that a story needs. Stories 1, 2, 3, 10, 14 and 16 need nothing and start first, at most 3 at a time, lowest ID first. Story 4 needs 2; Stories 5 and 17 need 1; Story 6 needs 4 and 5; Story 7 needs 6; Story 8 needs 1 and 4; Story 9 needs 6 and 8. Stories 11, 12 and 13 need 2, and Story 11 also needs 10. Story 15 needs 4 and 14. Story 18 waits for every code story, and Story 19 comes last.

### Story 1 — Start the supervisor outside the host
**Depends on:** none

- Build one clean environment for the supervisor and the runner: remove the host session variables (`CLAUDECODE`, `CLAUDE_CODE_*`, `ORCA_*`, `CODEX_*` sandbox and thread values). Keep the account variables (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`) and `PATH`.
- Launch the supervisor as a user job: a LaunchAgent in `gui/<uid>` (or `launchctl submit`) on macOS, `systemd-run --user` on Linux, `CREATE_BREAKAWAY_FROM_JOB` with a detached process on Windows. Fall back to today's detached `Popen` when the job tool is missing or fails. Record the launch method in `session.json` and `doctor`.
- The supervisor never stops ralphex when the chat ends, hits its limit or switches account. Ralphex waits out a limit in place (`--wait`) and continues on its own.
- Hold an idle-sleep assertion while a run is active, so the in-place limit retries happen on time. It ends with the supervisor:
  - macOS: `caffeinate -i -w <supervisor pid>`.
  - Windows: the supervisor calls `SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)` through `ctypes` and clears it at the end.
  - Linux: `systemd-inhibit --what=idle --mode=block` around a process that ends with the supervisor (`idle` only, so a manual suspend stays free); none when `systemd-inhibit` or `tail` is missing.
  - The assertion does not stop a sleep that the user starts (lid close, sleep command). `limits.md` and `doctor` say so.
- Add the host-lifetime probe `AP probe host-lifetime`: it starts dummy processes with and without the host variables, and one as a user job, and a later call reports which survived. Document the manual check in `recovery.md`: run the probe, end the Orca chat through a profile switch, read the result. The probe is a check, not a blocker for the code.
- Tests: the clean environment has no host session variable and keeps the account variables; the launch argv for macOS, Linux and Windows; the fallback; the sleep assertion for each of the three systems and its release.
- **Done when:** a supervisor started from an Orca chat runs as a user job without any `ORCA_*` or `CLAUDE_CODE_*` variable (shown by `session.json` and the process environment), `AP probe host-lifetime` reports its result, and the tests pass.

### Story 2 — Make the driver state and operations kill-safe
**Depends on:** none

- Core rule: when the keep-alive layers fail, a kill at any moment (`SIGKILL`, reboot, power loss, a user or host kill) of any autopilot process leaves no half state. A new run of the same command continues at the autopilot step where the kill came. Autopilot keeps this state in its own state folder only.
- Every state write is atomic and durable: temp file, `fsync`, rename, and an `fsync` of the folder where the system has one. Readers of the append-only logs (`events.jsonl`, `decisions.jsonl`) skip a torn last line.
- Each multi-step operation keeps a journal with a step marker: the file move of `run --new-worktree`, `publish` (push, then the pull request), `design start`, `design merge`, the story state changes and the delivery of a queue answer. A second run reads the journal, checks each finished side effect (the branch is pushed, the pull request exists, the merge commit exists, the answer reached the runner) and continues at the first open step. It never repeats a finished side effect.
- A shared journal helper, so the later stories use the same step markers for the account switch (Story 6), the session carry (Story 7) and the wake-up arming (Story 9).
- A test-only crash hook (`AUTOPILOT_CRASH_AT=<point>`) stops a command at a named point. `driver.md` documents it as test-only, not as a user setting.
- Tests: a kill matrix over every crash point of each operation above. The second run reaches the same end state as a run with no kill, with one push, one pull request, one merge and one delivered answer.
- **Done when:** the kill matrix passes for every crash point, and no state file is ever empty or half written after a kill in the tests.

### Story 3 — Show every question so the user sees it, without a blocking dialog
**Depends on:** none

- Problems: a host dialog (`AskUserQuestion` in Claude Code, or an equal blocking tool) pauses the orchestrator turn, so the next head is never shown and the flow stops. A plain-text question in the middle of a message, before a tool call, gets lost under the next status line. A worker that only waits in `question wait` shows as "running", so the user reads it as work in progress.
- Rule for every autopilot skill and reference (the `autopilot` orchestrator, `autopilot-plan`, `autopilot-run`, `autopilot-design`, `autopilot-setup`, `preflight.md`, `recovery.md`, `limits.md`, `response-times.md` and `hosts.md`, for Claude Code and Codex): show each timed question as plain text and end the turn at once. The text gives the question, the numbered options, the recommendation, the clock time of the default, how to answer (a number or words) and which worker waits for the answer ("The design worker waits for this answer").
- The question text is always the last part of the last message of the turn, after every tool call. Nothing follows it.
- While a head question is open, every orchestrator reply, also an answer to an unrelated user message, ends with a short "Open question" block: the question, the numbered options, the recommendation and the clock time of the default.
- Never use a blocking dialog for a timed question. A dialog is allowed only for an untimed question that waits for the user anyway (a missing tool, an install, a key, a login, `plan_pick`, free text), and only when the user wrote in the last few minutes. `allowed-tools` keeps `AskUserQuestion` only in the skills that ask such a question.
- No question is skipped: the orchestrator shows every head that `flow next` gives, also a `REPLAY` after a restart. It never answers a shown or critical question `by agent` without showing it, except a pure duplicate that the user's latest message already answers; then it logs the reason.
- Send a push notification for each shown question and each reminder: the host's notification tool (`PushNotification` or an equal) when it exists, else the driver's notification path (`wake.notify`). A lost notification never hides a question: a shown question with no user reply is posted again once at its reminder time.
- Explain the epic as a step of the COMPLEX flow: the design worker explains the accepted epic with the code-explainer `explain-summarize` skill, as the SIMPLE worker does for a plan ("Finding explain-summarize" in `hosts.md`, with the same fallback when the skill is missing). It writes the result to a details file in the flow folder and passes it as the `--details-file` of the design-review question. It does the same for a draft question when a draft round is large. The orchestrator shows that explanation in short form, with the file path, before the design-review question. Update `autopilot-design/SKILL.md`, "Design Worker" in `worker.md` and "The Design-Review Question" in `orchestrator.md`, and add a driver test when the driver takes part.
- The orchestrator maps a plain-text reply (`1`, `accept`, `revise: ...`, `wait`) to the queue answer. Update `hosts.md`, "Asking" in `response-times.md`, "Relay a Question", "Watch the Flow" and "Inline Mode" in `orchestrator.md`, and `worker.md` where it names dialogs.
- Driver:
  - The `flow next` question text gives the plain-text form to show (with the clock time of the default, how to answer and the waiting worker) and a `notify:` line. New `AP question answer <qid> --reply "<text>"` maps a plain-text reply to the answer.
  - `question shown --notify` and each reminder send the driver notification when the host has no notification tool. At the reminder time of a shown question with no user answer, `flow next` gives the question again as `REPOST`.
  - `flow status`, `flow next` and the update lines show `waiting for you: <qid>` for each worker that waits in `question wait`, not `running`.
  - `question answer --by agent` on a critical decision key (`triage`, `design`, `decide`, `limit`, `recovery`) that was never shown gives a warning and a decision-log line.
- Tests: the `flow next` text has the plain-text form, the waiting worker and the `notify:` line; a fake notifier gets one notification for a shown question and one for a reminder; a shown question with no answer comes back once as `REPOST`; `flow status` shows `waiting for you: <qid>` for a waiting worker; an agent answer to a critical question that was never shown gives the warning; `--reply` maps `1`, `accept`, `revise: <text>` and `wait` and refuses an unclear reply.
- **Done when:** no autopilot skill or reference tells the chat to use a dialog for a timed question or to put text after a question, the design-review question of a test flow has the `explain-summarize` explanation (or its fallback) as its details file, and the tests above pass.

### Story 4 — Resume every autopilot process at its exact step
**Depends on:** 2

- A supervisor that starts again for a lost session restores its own state from the session folder: an open limit wait (the same retry time, not a new wait), a queued after-task stop, the open prompt with its question id, and the restart counters. It starts ralphex again with the same argv, folder, plan, flow and step. Ralphex resumes itself; autopilot does not read its files.
- Recovery does not change the run folder before a resume: no commit, rebase or plan edit. `recovery.md` loses its "wip: autopilot recovery" commit before a restart. A change that must come first is logged as "exact resume lost: <reason>".
- Before a resume, stop an orphaned runner of the lost supervisor (the recorded `child_pid`, checked by its command line). Two runners never run one plan in one folder.
- `AP resume` also accepts a plan session. It starts the runner again with the same plan arguments, flow, step and folder. An open prompt of the old session goes to the queue again, with its question id.
- New `AP flow recover --flow <flow>`: for each lost worker, lost or stopped session and unfinished journal it gives one exact action from the flow state and the journals (Story 2): watch the live session, resume the session, finish a journaled operation, continue the worker, or start a new worker with a resume brief. The brief names the stage, the story, the session, the last draft round of a design, the open questions and what is done. A merged story, a published pull request or an accepted draft gives the next stage, never the same one.
- The orchestrator chat and the workers use `flow recover` after a kill. `orchestrator.md` "Restart a Worker" and `recovery.md` use it instead of a hand-written brief.
- Tests with a fake runner: a kill of the supervisor during a task, a review round, a limit wait and a planning prompt starts the same runner argv once, keeps the limit retry time and the question id, and repeats no autopilot step; an orphaned runner is stopped first; `flow recover` gives the exact action for a lost design worker, planning session, run and half-done publish.
- **Done when:** the fake-runner kill tests restart the same runner argv with the restored autopilot state and no repeated autopilot step, and `AP flow recover` returns the correct action and brief for each lost worker and unfinished operation in the test flows.

### Story 5 — Record the account and probe the quota
**Depends on:** 1

- `session.json` and each limit episode record the account of the runner: the `CLAUDE_CONFIG_DIR` path (or `default`), the `CODEX_HOME` path (or `default`) and the Orca profile id. They never record a token.
- New `AP account` prints the account of the current environment. New `AP quota-probe` checks the quota of that account (the limit episode, the CLI's own disk record, or one cheap CLI call) and returns `free` or `limited` with the reset time.
- `resume` and every session start pass the account of the current environment to the new supervisor on purpose (not by inheritance), and log `account: <profile>` in the session decisions.
- `flow next` and the hooks record the account of the chat in the flow (`flow.json`), so the driver and the watchdog know the current chat account.
- Setup and `limits.md` recommend a separate account for the chat and the runner, or Codex for the runner in long runs.
- Tests: the account record of a session and of a limit episode, with and without `CLAUDE_CONFIG_DIR` and `CODEX_HOME`; no secret in the record; the probe result for free and limited quota with a fake CLI.
- The quota probe follows the token budget: first the reset time of the limit episode, then the CLI's own rate-limit record on disk; one cheap model call only when nothing else answers, at most once in 10 minutes for one account.
- **Done when:** a session started under profile A records profile A in `session.json` and in its limit episode, `AP account` names the current profile, `AP quota-probe` makes no model call when the limit episode has the reset time, and `AP quota-probe` returns `free` or `limited` with the reset time in the tests.

### Story 6 — Follow an account switch at any stage
**Depends on:** 4, 5

- An account switch is its own path, also without a limit. It can come at any stage: triage, design, plan, run, review, publish or merge. After the switch the flow continues on the new account at the exact point of the switch, with no wait for the old reset.
- Detection: `flow next`, `next` and the hooks compare the account of each live or limited session and of the flow with the current chat account. The watchdog does the same with the account that the flow recorded last and, only when Orca is present, with the selected profile. On a difference they report `ACCOUNT CHANGED` with the point of the switch and the actions.
- A switch works the same in any terminal, without Orca. It has two forms: another `CLAUDE_CONFIG_DIR` or `CODEX_HOME`, or a new `/login` in the same folder. For the second form the record gets one more field, `account_id`: a short hash of `oauthAccount.accountUuid` from the CLI's own `.claude.json`. It never holds the id, the email or a token. A missing file or field gives `unknown`, and `unknown` never counts as a switch. After a `/login` in the same folder the session files are already in place, so Story 7 copies nothing.
- Runner sessions on the old account (run, review and plan sessions) stop at once and `resume` on the new account with the same runner argv. Ralphex then resumes its own session and skips finished phases, so the same task, review round or plan round continues; Story 7 makes the session visible under the new account. A session on another account than the old chat account (a separate runner account) does not move.
- Workers: the chat continues them on the new account with `flow recover` (Story 4): `SendMessage` when the old subagent still exists, else a new worker with the resume brief.
- Open queue questions keep their state, their answers and their deadlines. The new chat gets the head question again with `REPLAY`.
- The switch handling is journaled (Story 2): a kill during the switch continues it, and no session is stopped or resumed twice.
- The decision log records each switch: the time, the old and the new profile, the stage, the story, the session and the task or review round. The final report has one line for each switch.
- `limits.md`, `orchestrator.md` and `recovery.md`: a new chat, a "Continue where you left off" or a wake-up checks the account and the quota probe first, then resumes or waits.
- Tests with a fake runner check only the autopilot side: a switch during task N, during a review round and during planning restarts the same runner argv once with the new account environment; a switch with no limit moves the sessions too; a separate runner account does not move; queue deadlines stay the same. Every switch test runs with no `ORCA_*` variable and no `orca` command; one more test covers a `/login` in the same folder and one the `unknown` account id.
- Delete `20261203-autopilot-account-switch-stalls-flow.md` and its README line.
- **Done when:** the tests show each switch case above restart the same runner argv once on the new account with no wait and no repeated autopilot step, and a limited session recorded for profile A with a watch from profile B with free quota reports `ACCOUNT CHANGED` and resumes at once.

### Story 7 — Keep the exact runner resume across an account switch
**Depends on:** 6

- Problem: the Claude conversation of a run lives in the `projects/` folder of the old `CLAUDE_CONFIG_DIR`, and a Codex rollout in the `sessions/` folder of the old `CODEX_HOME`. Under a new profile, the resume finds no session, and ralphex starts the step again.
- Before `resume` starts a runner under an account that is not the recorded account of the session (Story 5), it carries the CLI session files of the run folder from the old account to the new one. This sits in `resume`, so every path uses it: the switch, the watchdog and the chat.
  - Claude: the conversation files in the old profile's project folder for the run folder, changed since the session started.
  - Codex: the rollout files changed since the session started whose recorded working folder is the run folder.
- The carry copies; it never moves, overwrites or deletes a file. A copy gets mode 0600. A file that exists in the new profile stays as it is. The carry is journaled (Story 2), so a kill during it continues with no double copy.
- Autopilot still does not read the ralphex record: it selects the files by run folder and time, not by session id.
- When the store layout is unknown, a copy fails or the CLI does not find the carried session, the driver logs `exact resume lost: session not on the new account (<reason>)` in the decisions and the report. Ralphex then starts a fresh session for that step.
- Add the probe `AP probe account-resume`: with the real CLIs and two profiles, it starts a short session under profile A, carries it, resumes it under profile B and compares the session id. Document it as a manual check in `recovery.md`.
- Tests with fake profile folders: a switch copies only the run folder's session files changed since the start, keeps the old files, never overwrites, sets mode 0600 and logs the carry; the same account copies nothing; an unknown layout logs the lost line; a kill during the carry continues with no double copy.
- **Done when:** the tests above pass, a Story 6 switch test finds the carried session files under the new profile before the runner restarts, and `AP probe account-resume` reports the same session id under both profiles on a machine with the CLIs.

### Story 8 — Restart lost supervisors with a watchdog
**Depends on:** 1, 4

- New watchdog: one user-level job per state root, with the launch of Story 1. The first live session or flow starts it. It ends when no live session or flow is left.
- On each check it finds live sessions whose supervisor pid is gone. It runs `resume` for each one, with the same flow and step and the current account of the flow. With an open limit episode it waits until the reset plus a margin first. The event `supervisor-restarted` names the old and the new session.
- The worker is the fast first responder: when `AP next` sees that the supervisor of its session is gone, it returns `lost` with the resume command, and the worker runs it at once (`worker.md`). The watchdog covers the time when no worker is alive.
- One resume per lost session: the worker and the watchdog take the same resume lock. The second one gets the new session id and watches it.
- The watchdog is kill-safe too: the job restarts it when it dies (`KeepAlive`, `Restart=on-failure`, a restarting task), and it starts at login after a reboot or power loss. At start it reads its state and resumes every session that was live before.
- A restart budget stops a loop: after 3 watchdog restarts of one session without progress, the session is `failed` and the chat gets a wake line.
- `next` and `watch-status` report a lost supervisor with its last write time and the open limit episode. The hooks tell a new chat to resume, not only to watch.
- `doctor` shows the watchdog state; `AP watchdog status` and `AP watchdog stop` control it.
- Tests: the watchdog resumes a session whose pid is gone and keeps the flow; the restart waits for a known limit reset; the budget stops a loop; a worker and the watchdog that see the same loss start only one new session.
- The watchdog is a plain process: it spends no model tokens and never calls a model to check state. During a limit wait it does nothing until the reset plus the margin.
- **Done when:** the watchdog makes no model call in the tests, and in a test, a session whose supervisor pid is gone is resumed by the watchdog with the same flow and step, after the reset when a limit is open, and `watch-status` reports the loss with its last write time.

### Story 9 — Wake the chat at the reset and continue the flow
**Depends on:** 6, 8

- On a `limit` event with a known reset, the orchestrator arms a wake-up for the reset plus a margin before it goes idle: the host's auto continue where it exists, else `ScheduleWakeup`, `CronCreate` or an equal host tool. `AP flow wake --flow <flow> --at <time>` records it in a journal (Story 2), so a kill never loses or doubles an armed wake-up.
- The watchdog is the fallback: at the reset plus the margin it wakes the flow's chat. Terminals that can be typed into (tmux, WezTerm, kitty, iTerm2, an Orca tab) get the typed line, all other terminals a notification. One optional new target: an Orca chat session gets the line through `orca agent send <ORCA_AGENT_SESSION_ID>`. When the `orca` command is missing or fails, the watchdog uses the next target. The runs never wait for a wake-up: the watchdog resumes them in every terminal (Story 8). It repeats until a chat watches the flow.
- A wake-up that fires runs the account check (Story 6) and the quota probe (Story 5), then `flow recover` (Story 4). It continues each lost worker (`SendMessage` in Claude Code, a new worker with the brief in Codex) and resumes each lost session.
- `preflight.md` and `doctor` check whether the host continues a limited chat on its own. When it does not, they say so once and name the fallback.
- The decision log records each armed wake-up (time, reason) and each fire. The final report shows how long the flow waited and why.
- An end-to-end test with a fake runner and fake hosts: a limit, a chat end, a supervisor kill, a watchdog kill and an account switch in one flow reach the same autopilot end state as a flow with none of them: one push, one pull request, one merge, and each runner argv restarted only after its loss.
- `limits.md` and `orchestrator.md`: never leave a limited flow without an armed wake-up. A reset more than 6 h away still asks the user ("Long Limits").
- Delete `20261204-autopilot-flow-no-auto-continue-after-limit.md` and `20261202-autopilot-supervisor-dies-with-chat.md` (Stories 1, 6 and 8 fix its other criteria) and their README lines.
- Token budget for the waits: `flow next`, `next` and `question wait` block in the driver for long chunks (up to the host limit) and return early only for a real event (a question, a state change, a lost process, the reset wake-up). A `NO NEWS` return gets no chat text. Before the reset plus the margin nothing wakes the chat or a worker, except a real event or a user message. The wake-up fires once; the watchdog sends it again only when no chat took the flow after a long interval, with a cap.
- **The driver waits, not a worker.** A worker ends after it starts a plan, a run or a CI wait. The driver then waits for the runner and for the checks of the pull request, with no model call, and it holds the worker's lease, so a wait never shows as `QUIET WORKER`. `flow next` returns a worker request only for real work: a question, a failure, a finished plan or run, a CI result, a lost process. The chat then starts a fresh worker from the brief and a short handoff record of the driver (stage, session, branch, what to do next). This works in every host and needs no Claude-only tool. Measured on 2026-12-06 to 2026-12-08: the waits of the workers woke them 596 times after their 5-minute prompt cache expired, about 31% of all token cost.
- **Grouped updates.** `flow next` returns at once for an important update: a question, a failure, a stop, a limit, a login problem, a lost process, a story state change, a finished run. Routine updates (task, review and plan rounds, commits) stay in the driver until the next important update, or for 30 minutes (a built-in default, no config key). The router warning comes once for each run. No update is lost: the order stays, and a kill keeps the lines that are not posted yet.
- **Expired login.** The driver recognizes a login error of Claude and Codex as its own category, also when the runner wraps it over several lines (seen on 2026-12-08: `Failed to authenticate: this login reached its time limit and cannot be renewed`, which counted as `transient` and ended the run after three attempts). It spends no restarts on it. It pauses the session, shows one untimed question with the login command and sends a notification from the script, because the chat can have the same login problem. When the login works again, the session resumes at its exact step. The check makes no model call and reads no credential file; the plan first finds out what `claude auth status` reports for an expired login.
- **Prompt cache of the story workers.** Only the story workers change: they get a prompt cache of 1 hour in place of Claude's 5 minutes for subagents, with no config key, no setup step and no change in the user's Claude settings. All other sessions keep Claude's defaults (on a subscription 1 hour for the chat and the main ralphex sessions, 5 minutes for the review agents of ralphex), so ralphex and agrouter need nothing.
  - The plugin gets one agent definition for a story worker, `autopilot/agents/story-worker.md`, with all tools, no model (so the routing of Story 16 and the chat's model still apply) and the nested field `experimental: {cacheTtl: 1h}`. The flat key `cacheTtl` has no effect. The chat starts each worker with this agent type (`autopilot:story-worker`). Checked with Claude Code 2.1.339: an agent of a plugin with the nested field gets 1 hour with no user setting. A `subagentPromptCacheTtl` setting or variable of the user wins over the field. The field is experimental: if Claude drops it, the workers get Claude's own 5 minutes and nothing fails.
  - Other hosts: Codex and later hosts start a general worker as today.
- Test: a quiet fake run of N hours gives at most a few chat or worker returns, and the watchdog and the probes make no model call when the limit episode has the reset time.
- **Done when:** driver tests show that a limit episode with a known reset gives the wake-up at the right time and only once (with the capped re-send), that a quiet run of N hours gives at most a few chat or worker returns, that a reset more than 6 h away asks the user, and that at the reset plus the margin the watchdog wakes a chat in each case: a tmux tab with no Orca (typed line), a plain terminal with no Orca (notification), an Orca chat through a fake `orca` command, and an Orca chat whose `orca` command fails (notification). Tests also show that a story with a long run and a long CI wait has no worker between its start and its end, that routine updates come grouped and in order also after a kill, and that an expired login pauses the run, asks once and resumes after the login with no restart used. Tests show that the worker definition of the plugin has the `1h` field and that the worker start names it, with a general worker for a host without it.

### Story 10 — Count a task as done only with its commit
**Depends on:** none

- A queued after-task stop fires only after the task's commit: a new commit on the run branch after the last box was ticked, or the runner's next `task iteration` section, whichever comes first.
- When the runner stops anyway with ticked boxes and changes not committed, the `stopped` event says so (`uncommitted: true`, the changed files). `resume` refuses to skip that task until the changes are committed or discarded, and says how.
- The `✓ Task N done` line appears only with a commit; else it says `waiting for the commit`.
- A task section with no open box posts `▶ All tasks done; checking the plan, then reviews`. The form `Task ?` never appears; an unknown task is named as unknown in words.
- Delete `20261202-autopilot-stop-after-task-before-commit.md` and `20261202-autopilot-task-line-after-all-done.md` and their README lines.
- **Done when:** tests show that a stop queued before the commit waits for it, a stop after the commit fires at once, a killed runner with uncommitted ticked work is reported, and an all-done task section gives the new line.

### Story 11 — Open a ready pull request when a stopped run finished
**Depends on:** 2, 10

- `publish` opens a ready pull request when the plan has no open box, every task has its commit and the review phase finished or was skipped, also when the session is `stopped`.
- A draft pull request says why in its body and in the command output: open tasks, uncommitted work or reviews that did not finish.
- `--draft` still forces a draft.
- Delete `20261203-autopilot-ready-pr-after-stopped-run.md` and its README line.
- **Done when:** tests show a ready pull request for a stopped run with all tasks and reviews done, and a draft with its reason for a run that stopped during the reviews.

### Story 12 — Give queued prompts a safety deadline
**Depends on:** 2

- A queued flow prompt that no `question add` claimed gets a long safety deadline (2 to 3 times the `runtime` timeout).
- At that deadline the supervisor sends the v1 fallback answer and logs it.
- `question add --session` replaces the safety deadline with the queue head timer.
- Implement without asking. `[timeouts] decide = 0` (also `0s`, `now`) means "do not ask the implement question". This is a timeout value, not a new config key. The default stays 60 min.
  - With `decide = 0`, a worker (complex or simple flow) and the standalone skill start the run right after the plan review. They add no `decide` question to the queue and start no `ask-timer`.
  - They log the decision `--by auto` with the reason `decide = 0`, and post one line: `⏩ Implement <story or plan> → implement in <place> (decide = 0)`.
  - The place is the one `AP place` recommends (the story worktree in an epic). The run, the publish and the merge continue as before.
  - The orchestrator brief and every worker brief read `AP policy` and carry the rule. A `decide` question that still arrives while `decide = 0` is answered at once with the recommended option, `--by auto`.
  - `response-times.md`, `worker.md`, `orchestrator.md`, the setup skill and the README document `decide = 0`. Setup offers it as a choice ("Ask before each implementation" (default) or "Implement without asking").
- Delete `20261202-autopilot-flow-prompt-safety-deadline.md` and its README line.
- **Done when:** a test with a worker that never adds the question shows the fallback answer at the safety deadline, and a test with `question add` shows the queue timer instead. Tests also show that `decide = 0` parses as "do not ask", that a flow worker with `decide = 0` adds no `decide` question and logs the `auto` decision, that the standalone skill starts no `ask-timer`, and that the default 60 min still asks.

### Story 13 — Start the epic clean and guard story branches
**Depends on:** 2

- `design start` moves every file changed, created or deleted since the flow started (the flow `baseline`, as in `run --new-worktree --flow`) to the `epic/<slug>` worktree and commits it with the epic in one commit. It uses the same file-move helper as `run --new-worktree`.
- The source checkout gets those files back as in HEAD. Files that had changes before the flow are copied and kept.
- Backlog items written during the design stage get their README lines in that commit, and the flow backlog record marks them `merged`, so `design publish` does not write them again.
- The `design start` output and the decision log list what moved and what stayed. A second `design start` still finds the accepted revision after the source file is gone.
- `design worktree` refuses a story branch of another epic, but reuses its own branch after an interrupted `design worktree`.
- The base checkout stays clean for the whole flow, not only at `design start`. `AP backlog add` and every other file that the flow writes go to the epic worktree (complex flow) or the run worktree (simple flow). Before that worktree exists, they go to the flow folder and move with the `design start` or `run --new-worktree` commit. `backlog add --flow` refuses the base checkout once a flow worktree exists, and its error names the worktree to use. `orchestrator.md`, `worker.md` and `backlog.md` say the same.
- Tests never change the live state. The orchestrator brief, every worker brief and every runner task prompt carry the rule: a test or smoke test uses its own `mktemp -d` folder in a variable with a new name, in one shell call, and never deletes or writes the live state folder, a flow file or another story's worktree.
- The runner and its task agents do not get the real `AUTOPILOT_STATE_DIR`. The driver passes the state path to the runner only in the form its own hooks need, so a clean-up command in a task agent cannot delete the live state folder.
- A supervisor survives a lost session folder or a lost state folder. It reports the loss as an update line and keeps its runner alive while it restores the state (next point). It stops the runner cleanly only when no restore is possible. It does not exit without a word.
- A deleted working folder does not lose the flow. The driver keeps a mirror of each flow folder (`flow.json`, questions, decisions, backlog record, leases excluded) and of each session record (`session.json`, `state.json`, `decisions.jsonl`) in the common Git folder of the repository (`<git common dir>/autopilot-mirror/`), outside the state root. It updates the mirror after each atomic write. When `flow next`, `flow status`, a worker command or a supervisor finds a flow or session folder missing, it restores the folder from the mirror, logs a `recovery` decision and posts one update line. The flow then continues at the step where it was.
- `AP flow rebuild --flow ID` rebuilds a flow when the mirror is lost too: it starts the flow with the same ID, records the earlier approval of the same epic blob from the epic branch, takes over the `epic/<slug>` branch owner, reuses the epic and story worktrees and marks each story by its branch and plan checkboxes (a merged story whose branch was deleted is found by its `Merge story N` commit in the epic branch). `recovery.md` documents both the automatic restore and the rebuild.
- A task agent never deletes the folder it works from or another flow folder. The runner task prompt forbids `rm` of the worktree, the state root and the mirror. A supervisor that finds its worktree gone reports it at once and does not start the next task.
- Remove each story worktree after its merge. When `design merge` has merged a story into `epic/<slug>`, it removes that story's worktree with `git worktree remove` (no `--force`), then deletes the remote story branch when it is still there (`git push <remote> --delete`, only when it is merged into `epic/<slug>`). Then it tries to delete the local story branch with `git branch -d`. When that fails (the branch is not merged locally, or another worktree uses it), it keeps the branch, logs a `note` decision and goes on: a kept local branch is not an error. It removes nothing when the worktree has changes or files that are not committed, or when the branch is not merged: it reports them and logs a `recovery` decision. A simple flow removes its run worktree and remote branch after the merge of its pull request in the same way. At the end of an epic, only the epic worktree and the epic branch are left (plus any local story branch that `git branch -d` could not delete). The step record keeps the worktree path with `worktree_removed: true`, so `flow status`, the mirror restore and `flow rebuild` do not look for it.
- Delete `20261202-autopilot-design-source-file-cleanup.md`, `20261202-autopilot-stale-story-branch-reuse.md` and `20261206-autopilot-runner-deletes-state-root.md` and their README lines.
- **Done when:** tests show a clean source checkout after `design start`, a kept file with changes from before the flow, a clean `git pull` after the final merge, a refused story branch of another epic and a reused own branch. Tests also show a refused `backlog add --flow` in the base checkout, a runner environment without the real state root, a supervisor that reports a removed state folder, and the test rule in the worker brief and runner prompt texts. A kill test deletes the whole state root during a live run (in a temp state root and a temp repository): the flow and its sessions come back from the mirror, and the run continues at the same task. Another test deletes the mirror too and shows that `flow rebuild` restores the flow from its branches. Tests also show that `design merge` removes a clean story worktree, deletes its merged remote and local branches, keeps a local branch that `git branch -d` refuses without an error, keeps a worktree with changes that are not committed, and keeps a remote branch that is not merged. A test shows that `flow rebuild` marks a merged story as done after its branches were deleted.

### Story 14 — Carry Codex session resumes through the generated wrappers
**Depends on:** none

- On a resume ralphex calls `<codex_command> exec <options> resume <id> -`. The wrappers drop the leading `exec` and pass the rest after `--` to `agrouter exec codex`, which runs `codex exec <agrouter -c flags> <options> resume <id> -`. Check with the real CLIs that `codex exec` accepts this form, applies agrouter's model and effort to the resumed session and continues the same session id.
- When `codex exec` refuses agrouter's flags before `resume`, fix it in the wrappers when they can. When only agrouter can fix it, write a note for the agrouter repository. Record which in `config-recipes.md`.
- Tests for the bash, Python and cmd wrappers, each with a new-session argv (`exec <options>`, prompt on stdin) and a resume argv (`exec <options> resume <id> -`): a fake `agrouter` gets `exec codex`, the same `--doc` set, `--` and the arguments unchanged and in order. Only one leading `exec` is dropped.
- Give the generated wrappers a versioned marker (`autopilot-wrapper v2`). Setup, reconfigure and `set-docs` write an older generated wrapper again and keep its doc lists. They never overwrite a hand-written wrapper.
- `doctor` reports an old generated wrapper with the command that upgrades it, and warns when a hand-written `codex_command` wrapper does not forward all arguments.
- Add the probe `AP probe codex-resume`: with the real CLIs, it runs a short session, resumes it through the wrapper and compares the `session id` in the banner. Document it as a manual check in `config-recipes.md`.
- `config-recipes.md`: ralphex resumes through `codex_command`, so a custom wrapper must forward all arguments.
- Delete `20261203-autopilot-codex-wrapper-resume.md` and its README line.
- **Done when:** the six wrapper tests (three wrappers, new and resume argv) pass, setup upgrades an old generated wrapper with its docs kept, `doctor` warns on a hand-written wrapper without the forward, and `AP probe codex-resume` reports the same session id before and after the resume on a machine with the CLIs.

### Story 15 — Keep the ralphex resume match in configs and restarts
**Depends on:** 4, 14

- Setup adds no new key to `.ralphex/config`, `.agrouter/config` or `.autopilot/config`; this story only checks the existing settings and keeps them resume-safe, and `doctor` only warns.
- Setup writes only resume-safe configs: `claude_args` for `agrouter` keeps `exec claude --doc=... --`, so ralphex puts `--resume <id>` after the `--`; `codex_command` is the generated wrapper; `use_worktree` stays off; `wait_on_limit` stays set, so a limit waits in the same session. `config-recipes.md` lists each setting that the resume needs and why.
- Setup and `doctor` warn on settings that break the resume: `claude_command = agrouter` with no `--` in `claude_args`, `use_worktree = true`, and a hand-written `codex_command` without the forward (Story 14). A model pin (`task_model = opus`) gets a note only: ralphex still sends a configured pin on a resume. It does not keep the model of the interrupted session.
- Autopilot never moves or commits `.ralphex/progress/` or `.ralphex/worktrees/`: the shared file-move helper (`run --new-worktree`, `design start`) and every autopilot commit skip them, also when `.ralphex/.gitignore` is missing. `doctor` warns when that ignore file is missing.
- Restarts keep the match: `resume`, the watchdog, the account switch and the chat use the run's recorded arguments, plan path, folder and branch, and change no HEAD or plan before the restart (Story 4). The configs of now give the executor; a change gets a log line.
- When a restart changes the executor or the command (the `-- --codex` fallback of `limits.md`), the driver logs `session not resumable: executor changed` in the decisions and the report. `limits.md` says that this fallback costs the exact resume.
- `doctor` detects whether the installed ralphex has session resume, as it does for `plan_review`, and reports `session_resume: yes | no | unknown`. With `no` it says that a restart repeats the interrupted step.
- `autopilot/README.md` and `limits.md` explain the resume support for both hosts: the Claude path, the Codex path, what autopilot keeps the same, and what loses the resume (an executor change, a plan edit, a new HEAD, an account switch without the carry of Story 7).
- Tests: setup configs pass the resume check; `doctor` warns for each breaking setting; a file move with no `.ralphex/.gitignore` leaves `.ralphex/progress/` in place and not committed; a restart with a changed executor logs the line; the capability detection for an old, a new and an unknown ralphex version.
- **Done when:** the tests above pass, `doctor` shows `session_resume` and every resume warning for a test repository with the breaking settings, and a test `run --new-worktree` with a `session-<stem>.json` file in `.ralphex/progress/` neither moves nor commits it.

### Story 16 — Route subagents through agrouter
**Depends on:** none

- New `AP route-agent --brief-file <file> --host claude|codex`: it asks agrouter for a decision with the brief as the prompt and the repository's routing docs, and maps the model and effort to the host's subagent options.
- An unknown or unavailable value, or an agrouter failure (no key, timeout, quota), gives the host default. The flow never waits for it.
- The decision goes to `decisions.jsonl` with `by: agrouter`, and the final report names the model and effort of each subagent.
- `orchestrator.md` calls it before each worker start. A cheap model for a watch-only worker saves quota on small plans.
- Delete `20261201-autopilot-agrouter-subagent-model-routing.md` and its README line.
- `route-agent` uses the agrouter classifier only (no Claude tokens) and caches the decision per worker role and brief type. A watch-only worker in a long run gets the cheapest model and long blocking waits.
- **Done when:** tests cover the decision call, the cache (a second worker of the same role and brief type makes no new call), the cheapest model for a watch-only worker, the mapping for Claude Code and Codex and the fallback, and the report of a test flow shows the routed model of each worker.

### Story 17 — Clean Windows process launches
**Depends on:** 1

- On Windows, `Supervisor.spawn` adds `CREATE_NO_WINDOW` to `CREATE_NEW_PROCESS_GROUP`. Stop, the external-review break and restart still work (`taskkill /T /F`). The Claude and Codex children open no window.
- The Windows install rows in `install.md` tell the chat to use `pwsh` when it exists, else `powershell.exe` without `PSModulePath`. `routerlog.process_table` does the same.
- Write the note for the agrouter installer (call `Get-FileHash` by its module name or fall back to `certutil`) for the agrouter repository.
- Delete `20261203-autopilot-windows-runner-console-window.md` and `20261203-autopilot-windows-powershell-module-path.md` and their README lines.
- **Done when:** tests check the Windows `creationflags` of the runner launch and the environment and argv of the Windows process-table call.

### Story 18 — Close the review test gaps and duplicates
**Depends on:** 3, 7, 9, 11, 12, 13, 15, 16, 17, 20

- Add a test for each listed gap: interrupted merge recovery, the GitLab path in `publish.py`, `questions.settle` with `accept_error` and a stale session branch, answer validation errors, the `run --step` guards, the `check_plan` warnings, the kitty and iTerm wake branches, and a standard-library-only, no-cycle import check on Python 3.9.
- Give each duplicate one implementation: `questions.resolve` and `answers.build_answer`; `flows.design_rel` and `layout.rel`; the one-line helpers in `backlog`, `design`, `watch` and `hooks`; `flowwatch.named()`; `flows.queue_prompts`.
- End a finished flow and its watcher (backlog item `20261206-autopilot-finished-flow-stays-active.md`):
  - A flow has a `done` state. `design publish` sets it when every story is `done` and the epic pull request exists. A simple flow gets it when its run is done and published. `flow done --flow ID` sets it by hand.
  - `flow next` on a `done` flow, or on a flow that reaches `done` while it waits, prints one `FLOW done` line and exits at once.
  - The Stop and UserPromptSubmit hooks ask for no watcher and report no missing watcher for a `done` flow.
  - `mark-reported --flow ID` marks every session of the flow in one call.
  - `orchestrator.md` ("Parallel Stories", the publish step) and the simple flow say: after the publish and the final report, stop the flow watcher and do not start a new one.
- Move a finished design to the completed folder, as the runner does with plans. `design publish` moves the epic from `docs/designs/` to `docs/designs/completed/` (`git mv`) in the epic branch before it opens the final pull request, and updates the links to it (the designs `README.md`, the plans and the backlog). `AP layout` lists `designs_completed`. The flow records the new path, so a second `design publish` finds the design.
- Autopilot works in any terminal, without Orca:
  - The test run removes every `ORCA_*` variable and the `orca` command from `PATH`; only the tests of the Orca targets add a fake one. A layout test lists the modules that may name Orca (`wake`, `account`, `hostenv`, `probe`, `jobs`, `chataccount`, `cli` and the Story 8 and 9 wake and watchdog modules) and fails on a new one.
  - `autopilot/README.md`, `hosts.md`, `control.md` and `recovery.md` say that autopilot runs in any terminal and that Orca is optional. `recovery.md` and `probe host-lifetime` name "end the chat" first, with the Orca profile switch only as an example.
- Autopilot works in any agent host (user, 2026-12-07 23:18):
  - A layout test reads the autopilot skills and references. Each tool of one host that they name (for example `AskUserQuestion`, `SendMessage`, `PushNotification`, `CronCreate`, `ScheduleWakeup`, `run_in_background`) has a row with a fallback in `hosts.md`. The test fails on a name with no row.
  - The host facts of the driver (the name, the session id variable and the variables that the clean environment removes) are in one table. A new host needs one entry there and its rows in `hosts.md`. A test adds an invented host and needs no other code change.
  - The main flow tests (hooks, watch, question, limit wake-up and recover) run with a Claude Code chat, a Codex chat and an unknown host with no hooks.
  - `hosts.md` has a short part "Add a new host": what to add, and what works with no change.
- Run the test files in parallel in CI, only if that affects nothing else (user, 2026-12-07):
  - A standard-library script runs each test file in its own process, with its own temp folder, and prints the full log of a failed file. `.github/workflows/tests.yml` uses it. `python3 -m unittest discover -s tests` stays the local command and still passes.
  - It changes no driver code, weakens or skips no test, and does not raise a time limit in a test to get a pass. Timing tests that fail under load (for example the worker lease test) run alone, after the parallel files.
  - Keep it only with this proof: the parallel and sequential runs have the same number of tests and the same skips on each system, and three CI runs in a row of the same code pass on Ubuntu, macOS and Windows. Without the proof, keep the sequential run, and record the reason in the backlog.
- **Continue after a lost network** (user, 2026-12-08 22:51). After a laptop sleep the network can be off for a time. Then a chat or a worker ends with a network error (for example `Can't reach the API server (ENOTFOUND)`), and with no live session nothing wakes the chat: the user must write "continue". Three parts, all plain processes with no model call and no new config:
  - **The run waits.** A runner that ends on a network error of its CLI (specific CLI phrases, never the text of a model) gets the category `network`. The supervisor waits and tries again. This spends no restart and does not count for "same error three times with no progress". The wait survives a kill, as the limit wait does. It has a fixed cap: after 24 hours the run is `failed` with the category `network`. An error that is not clearly a network error keeps the rules of today.
  - **The CI wait waits.** A lookup of `flow handoff --ci` that fails because the network is off does not count toward its 10 errors.
  - **The watchdog wakes the chat.** It does this for a flow with work left when all of these are true for 10 minutes of awake time (a machine sleep does not count): no chat watches the flow, no session of it is live, no wake-up for a limit waits, and no question waits for the user. The cause does not matter: a network error, an API error and a chat that closed look the same. First it checks, with one plain connection attempt, that the network is on. Then it sends one wake line through `wake.deliver` (any terminal, else a notification): `flow recover --flow <flow>`, then `flow next`. It sends at most 3 more, 30 minutes apart, until a chat watches the flow. A new watch starts the count again. It wakes no flow that is stopped, `done` or finished, and none that had no activity for 24 hours. Such a flow keeps the watchdog alive until its last wake line.
  - `orchestrator.md`: a worker that ended with a network or API error is continued, as in "Continue a lost worker", and its state (branch, pull request, CI) is checked first. `recovery.md` gets "Sleep and Network Loss" with one table: what happens, who continues it, and what the user must do. `limits.md` links to it.
  - Tests use a fake clock, a fake network check and a fake wake target. They use no real network, terminal or user job, and never the live state root.
- Use one style for every report (user, 2026-12-07 17:40 and 17:41). Each report that explains something to the user uses the style of the code-explainer `explain-summarize` skill and ASD-STE100 Simplified Technical English. Only the style changes. The content of each report stays as it is today: for example, the final report keeps all its parts, with the goal, what was done, and who decided what and why:

  | Report | Today | Change |
  |---|---|---|
  | Epic (design) and plan explanation | `explain-summarize` | None |
  | Final report | `summarize` for "what was done" | The style of `explain-summarize`: a short linked Summary, then the explanation with diagrams and Notes. Every part, table and field of `report.md` stays, in the same order; "Decided without you" stays first |
  | Report of a setup, failure, recovery, limit, plan check or review, and "what did it build?" | Free text, or `explain-summarize` for some | `explain-summarize` |
  | Status of all stories | Its own short layout in `monitoring.md` | None: it stays short |
  | Update lines, questions, short answers and the pull request description | Their own formats | None: they are not reports for the user |

  - Put the rule and this table in one place ("Reports for the User" in `report.md`). Every autopilot skill and reference that makes a report links to it, for Claude Code, Codex and other hosts.
  - Keep "Finding explain-summarize" in `hosts.md`. Without the skill, the built-in fallback has the same layout: a short linked Summary, then an Explanation with diagrams, each with a **Note:**, and tables.
  - The length follows the size of the subject: a small report has a few bullets and one short explanation. The rule adds no new report: `decide = 0` still skips the plan explanation.
  - Update the `code-explainer` lines in `autopilot/README.md` and the reason in the `optionalDependencies` of `plugin.json`.
- Delete `20261202-autopilot-review-test-gaps.md` and `20261206-autopilot-finished-flow-stays-active.md` and their README lines.
- **Done when:** each listed gap has a test that fails when the code is broken, each duplicate has one implementation, and `python3 -m unittest discover -s tests` passes. Tests also show that a watcher that waits when the last story publishes exits with `FLOW done`, that the hooks stay quiet for a `done` flow, and that `mark-reported --flow` marks all sessions. A test shows the design in `docs/designs/completed/` after `design publish`, with its links updated. The full test suite passes with no `ORCA_*` variable and no `orca` command. The host tests above pass. CI runs the test files in parallel with the proof above, or stays sequential with a backlog item that gives the reason. A layout test shows that each autopilot skill has the ASD-STE100 rule and that each report in the table links to the one report rule; the status layout is unchanged, and the final report keeps every part and field that it has today. Tests also show the lost network: a run with three or more network errors goes on at the same step when the network is back, with no restart spent; a CI wait goes on after 10 failed lookups; and the watchdog wakes the chat of a flow with no watcher and no live session after the network is back, at most 4 times, but not while a chat watches, while a question waits, right after a machine sleep, or for a stopped or finished flow.

### Story 19 — Release autopilot 2.1.0
**Depends on:** 18

- Set version 2.1.0 in both manifests, in the `metadata.version` of every autopilot skill and in the root `README.md` plugin table.
- Add a "What is new in 2.1.0" part to `autopilot/README.md`: the limit recovery path for both hosts, the watchdog, the account check and switch, the ralphex session resume support, the visible plain-text questions with notifications, the clear setup (Story 20) and the new commands.
- Check the install from both marketplaces, each into a temp folder (`CLAUDE_CONFIG_DIR` or `CODEX_HOME`), never into the real one. Each host must list all five autopilot skills in version 2.1.0. `autopilot/README.md` gives the install, update and start commands for Claude Code and Codex, and the manual install for other hosts.
- Check that `docs/backlog/README.md` lists only the three partner and Jev items.
- Check that the autopilot config template (`templates.py`, `config-recipes.md`) still has only the `[timeouts]` section.
- **Done when:** `python3 scripts/validate_plugins.py`, `claude plugin validate ./autopilot` and `python3 -m unittest discover -s tests` pass with version 2.1.0, both marketplaces install all five skills, the backlog keeps only the three excluded items, and the autopilot config template has only `[timeouts]`.

### Story 20 — Make the setup clear for new and existing users
**Depends on:** none

Reason: on a new Linux host, the user needed about ten messages to find where to put the classifier key. The setup must work for a new user and for a user who has a setup already.

```
                    ┌─ new user: no key or no configs ──▶ choose TypeSafe or OpenAI ─▶ create the config ─▶ key ─▶ check ─┐
setup ─▶ check ─────┼─ existing user, all ready ────────▶ "ready": start, or update something ────────────────────────────┼─▶ original request
                    └─ existing user, with problems ────▶ show each problem ─▶ fix it, or update something ───────────────┘
```
**Note:** setup always checks first. A new user gets the guided path, and an existing user changes only what they pick. Each path ends at the request that the user made first.

- **Check first.** Setup starts with `doctor` and says in one line which of the three cases it found. For a ready setup it says that autopilot is ready, and asks: start (the default), or update something. For a setup with problems it lists each problem with its fix, and asks: fix them (recommended), or update something. Nothing that works changes without a pick.
- **Check every tool.** The check covers three groups, for each system, and setup shows them in one table (tool, why it is needed, installed version, install command):

  | Group | Tools | When missing |
  |---|---|---|
  | Autopilot | ralphex.windows, agrouter, Git, Python | Needed: setup asks to install it |
  | Agents and publishing | `claude` or `codex` (with a login), `gh` or `glab` (with a login, for the remote of this repository) | Setup asks to install it or log in, or to continue without that feature |
  | This repository | whatever its build, tests and linters use, in any language (.NET, Go, Node, Python, Java, Rust, PHP, Ruby, C++ and others), with the version that the repository asks for | Setup asks to install it: without it, the runs cannot build or test |

  Setup asks before each install, shows the command first, and uses the normal package manager of the system. It checks again after the install. It asks only for tools that this repository uses: autopilot itself needs no Go and no Make, so the `install.md` rule "never use `go install`" stays for ralphex and agrouter. The tool list of a repository is not fixed to some languages. The chat finds the tools in the repository itself: the agent instructions, the README, the CI files, the build and project files (for example `*.csproj` and `global.json`, `go.mod`, `package.json`, `pyproject.toml`, `pom.xml`, `Cargo.toml`, `Makefile`) and the test commands in them. A language with no known file still works, because the chat reads what the repository says. The driver checks each tool that the chat names: is it on `PATH`, and which version. Setup shows where it found the need for each tool, so the user can correct the list. It needs no new config.
  Some needs are not in a file name. The chat also finds the tools behind the commands and the configs, and setup lists each one that is missing:

  | Found in the repository | Tool |
  |---|---|
  | `go.mod` | `go` |
  | `Makefile` | `make` |
  | a golangci-lint config | `golangci-lint` |
  | `go test -race` in a script, a `Makefile` or a CI file | a C compiler (`gcc`) |

  The table gives examples, not the full list.
- **Codex must really work.** When Codex does reviews or is the executor, `doctor` runs `codex sandbox -- true` (the same kind of command on Windows), with a short time limit and no model call. When it fails, `reviews.codex.usable` is false and the error is the reason.
  - On Ubuntu 24.04, where the error is `bwrap: loopback: Failed RTM_NEWADDR`, setup shows this fix for the user to run, and waits for "done":

    ```
    sudo apt install -y bubblewrap apparmor-profiles
    sudo install -m 0644 /usr/share/apparmor/extra-profiles/bwrap-userns-restrict /etc/apparmor.d/
    sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict
    ```
  - Setup never suggests `danger-full-access` as the fix.
  - `doctor` decides for each use of Codex, from the sandbox that ralphex gives it. The Codex reviews of a Claude setup run in a sandbox, so they need the check. `danger-full-access` has no sandbox, so it is never blocked:

    | Use of Codex | Sandbox when `codex_sandbox` is not set | Check |
    |---|---|---|
    | Code review and plan review in a Claude setup | `read-only` | Runs. A failure makes Codex not usable for reviews; the work with Claude goes on |
    | Executor in a Codex setup, with its own reviews | `danger-full-access` | Skipped, no block and no warning |

    A value in `codex_sandbox` replaces the built-in value for both rows: the check runs for `read-only` and `workspace-write`, and is skipped for `danger-full-access`. It is also skipped with `RALPHEX_DOCKER=1`, where ralphex turns the sandbox off.
  - The result is `unknown`, not false, when the check itself cannot run: `doctor` runs inside a Codex sandbox, or the Codex version has no such command.
- **When setup cannot install a tool.** This can be a missing right (`sudo`, an administrator), a login in a browser, no package manager, no network, or a failed install. Setup then shows the user what to run: each command in order, where to run it, and what to do after it (for example "open a new terminal"). It asks the user to reply "done" and waits, with no time limit and with a push notification. After "done" it checks again and shows only what is still missing. It asks again until all is ready.
- **Setup is complete before any design or planning starts.** `autopilot`, `autopilot-design` and `autopilot-plan`, and a new run of `autopilot-run`, start no worker, design or plan while a required item is open. `preflight.md` changes: today an incomplete setup is a timed offer that continues without a reply; for a required item it becomes an untimed wait.

  | Item | Effect |
  |---|---|
  | Required: ralphex, agrouter, Git, Python, a usable agent with a login, the key of the selected classifier, the repository configs, the tools that the repository needs to build and test | Wait until it is ready |
  | Optional: a newer version, notifications, the second model for reviews, `gh` or `glab` (else runs push only) | Offer it; the user can skip it |

  The user can make an item not required with a changed setup (for example run without the router, or remove a wrong tool from the list), never by a silent skip. After the last item, setup says that all is ready and continues with the original request. The gate is only at the start of new work: it never stops a running flow, a resume or a limit recovery.
- **Final check before the start.** The last step of setup proves that nothing of the setup will stop the flow later. It checks by use, not only by "the file exists", and in the environment that the runner gets (the clean environment of Story 1), because the `PATH` of the chat can differ:
  - each required tool starts and gives its version;
  - the agents are logged in, and the router makes one real decision with the key (one paid router decision, after a yes; the yes covers the retries of agrouter after an overload answer, so it can be more than one paid request; a refused key goes back to the key question);
  - Git can reach the remote without a password prompt, and `gh` or `glab` is logged in when pull requests are on;
  - the repository is ready to build: its dependencies are installed, and its build or its shortest check passes once (setup names the command and asks first when it is slow or changes files). A failure of the project's own code is reported, but it is not a setup problem and does not block.

  Setup shows one table with "ready" or the problem for each item. A problem goes back to its fix, and the check runs again. Only when every required item is ready does it say "Setup is complete" and start the design or the plan. The gate of a later flow runs the fast part again (no paid request, no build), so a ready user waits only a few seconds.
- **Choose the classifier.** Setup asks which classifier to use: TypeSafe (recommended) or OpenAI. The answer decides which config, which section and which key setup uses. An existing user sees the current provider and can keep it, change its key or change the provider.
- **Create the global agrouter config.** When `~/.config/agrouter/config` is missing, setup creates it: the full template, mode 0600. It respects `AGROUTER_CONFIG_DIR`. All lines are comments except these:

  | Choice | Active lines |
  |---|---|
  | TypeSafe | `[classifier.typesafe]` and an empty `api_key =` |
  | OpenAI | `[agrouter]` with `classifier_provider = openai`, `[classifier.openai]` and an empty `api_key =` |

  Setup never replaces a file that has active content: there it adds only the missing lines and keeps every other line. It never prints the key.
- **Change the provider of an existing user.** The key of the old provider stays in its section, so a change back needs no new key. The repository file wins over the global file. When `.agrouter/config` sets another provider, setup names that file and asks before it changes it. When `AGROUTER_CLASSIFIER_API_KEY` is set, setup says that this key is used for every provider and can be the key of the old one.
- **Ask for the key.** Setup gives the exact path, the line number and one editor command (`nano +<line> <path>`; another editor when `nano` is missing, and the Windows form on Windows). It then waits for "done", with no time limit. When `doctor` still shows `key_set: false`, setup says so and asks again. It never continues without the key. A user who wants no key must choose the setup without the router.
- **Show all configs in one table.** Setup shows the global and the repository config of ralphex, agrouter and autopilot: the path, if it exists, who creates it, and if it is needed. It says that a commented line uses the built-in value. It gives the order: built-in, then global, then repository, then environment; the later one wins.
- **Offer the optional ralphex settings.** Setup asks whether to set up notifications: none (the default), Telegram, Slack, email, a webhook or a custom script. An existing user sees which channels are on (never the values) and can keep, change or turn them off.
  - They are personal, so they go only to the global ralphex config (`~/.config/ralphex/config`, mode 0600), never to a file in the repository. For Telegram: `notify_channels`, `notify_telegram_token` and `notify_telegram_chat`, with a short guide for the bot token and the chat id.
  - A secret goes in as the key does: the exact path, the line, the editor command and "done". Setup never prints it. The redaction and the repository guard of the driver also cover `notify_webhook_urls`, because a webhook address can be a secret.
  - Setup then checks that every needed value is set. It sends one test message only after a yes, and shows the error when it fails.
  - Then it asks whether to change another ralphex setting, with the list from reconfigure mode.
- **Ask again when a new version changes a config.** After an upgrade of ralphex, agrouter or autopilot, and at the next start of new work, setup compares the config template of the installed version with the one that the user set up last, and with the active lines of the global and repository files. It runs only when the version changed, so a normal start costs nothing.

  | Change in the new version | What setup does |
  |---|---|
  | A new setting | Explains it in one sentence and asks how to set it, with a recommendation that fits the current setup |
  | A new choice for an existing setting (for example a new agent, or a new way to route) | Shows the current choice and asks: keep it (the default) or change it |
  | A changed built-in value | Says the old and the new value, only when the user does not set it |
  | A setting that was removed or renamed, or a value that is not valid now | Required: shows the fix and asks before it changes the file |

  The questions use the choices of the user, not only the key names: with agrouter or without it, Claude or Codex for the work, the second model for reviews, fixed models or routed ones, the notifications. Related settings are one question. The user can take all recommendations in one answer. "Keep the built-in value" is always an option, and setup remembers it, so the same change is asked once. It shows the diff before it writes, keeps every other line, and asks where a value goes: this repository or only this user.
- **Offer the rest.** After the key and the notifications, setup asks whether to set up anything else again (reconfigure mode). The default is nothing: continue with the original request. Setup keeps that request, so the user does not type it again.
- **`doctor`.** `setup_incomplete` lists the missing key also when agrouter is not installed, so the user sees the install and the key together. The line names the provider and the path. `doctor` also warns when a file with a key can be read by other users of the machine (not on Windows), and setup offers `chmod 600`.
- The driver does the file work (create, add the lines, find the line number), and the skill asks the questions. The rules for questions (Story 3) stay. Setup works in any terminal, in Claude Code and in Codex. No new config key.
- Update `autopilot-setup/SKILL.md` (it is above the length rule of `AGENTS.md`: move detail to `references/`), `config-recipes.md`, `reconfigure.md`, `install.md`, `preflight.md` and `autopilot/README.md`.
- Tests use their own temp folder for `AGROUTER_CONFIG_DIR` and the home folder, with no real key and no real config of the user.
- **Done when:** tests show, for TypeSafe and for OpenAI, that a missing config becomes the full template with only the lines of the table active and mode 0600; that a file with active content keeps every line; that `AGROUTER_CONFIG_DIR` is respected; that no output holds the key; that a provider change keeps the old key; that the path, the line and the editor command are correct; that `doctor` lists the missing key with and without agrouter, warns about a readable key file, and reports a ready setup as ready. Tests also show that a missing tool of each group is found with its install command for macOS, Linux and Windows, that a .NET, a Go and a Node repository each ask only for their own tools, that a tool of a language that the driver does not know is checked when the chat names it, that a wrong version is reported, that a required item blocks a new design, plan and run and an optional item does not, that a resume of a running flow is never blocked, that a failed `codex sandbox` check makes Codex not usable with the error as the reason, that the Ubuntu error gives the three fix commands and no text suggests `danger-full-access`, that on a machine where the sandbox fails the sandboxed Codex reviews are not usable and Codex with `danger-full-access` (set or built in) stays usable, that the final check finds a tool that exists but does not start, a tool that is only on the `PATH` of the chat, a refused key and a remote that asks for a password, that the fast gate makes no paid request, that a new, a changed and a removed setting in the template of a new version each give the correct question once, that the same version gives none, that a kept value stays, that Telegram values go only to the global ralphex config, and that no notification secret is printed or written to a repository file. The skill text tells the chat how to find the tools of a repository in any language, says what to show when an install is not possible and that setup waits for "done" and checks again, and has the three cases, the repeated key question and the config table.

## 7. Open questions, settled per story

The plan of each story settles the questions of its rows and records the answer. The defaults are proposals, not decisions.

| # | Story | Question | Proposed default |
|---|---|---|---|
| 1 | 1 | Which macOS job command: a LaunchAgent plist with `launchctl bootstrap gui/<uid>`, or `launchctl submit`? | A plist per session in the session folder, loaded with `bootstrap`; `submit` as the second try; `Popen` last. |
| 2 | 1 | Which variables does the clean environment keep? | All except `CLAUDECODE`, `CLAUDE_CODE_*`, `ORCA_*` and the Codex thread and sandbox values; keep `CLAUDE_CONFIG_DIR` and `CODEX_HOME`. |
| 3 | 1 | How does the Linux sleep inhibitor follow the supervisor? | `systemd-inhibit ... tail --pid=<supervisor pid> -f /dev/null`. |
| 4 | 2 | Where do the operation journals live? | `flows/<flow>/ops/<op>.json` for flow operations, `sessions/<id>/ops/` for session operations. Built-in default, not a config key. |
| 5 | 2 | Folder `fsync` on Windows | Skip it: Windows has no folder `fsync`; the file `fsync` and `os.replace` stay. |
| 6 | 3 | How does `--reply` read a free reply that is not an option, a number or a known word? | It refuses it and returns the plain-text form again; the chat asks once more. **Settled in the Story 3 plan:** as proposed. `--reply` prints `understood: false`, the reason and the form, and exits with code 2. A free-text question (kind `question` or `text`, or a choice with the `Other` option) takes any text. |
| 7 | 3 | When is a shown question with no reply posted again? | Once, at its reminder time from `response-times.md`. Built-in default, not a config key. **Settled in the Story 3 plan:** as proposed, with one built-in fallback. A question whose policy key has no reminder (for example the triage question) gets its re-post when a third of its wait is left. A question with no timer has no re-post. |
| 8 | 4 | Does a restored limit wait keep the old retry time after a long downtime? | Yes, when it is still in the future; else restart at once and let ralphex wait in place. **Settled in the Story 4 plan:** as proposed. The supervisor waits only the rest of a retry time that is still in the future. A limit that ralphex handles (`handled_by: ralphex`) restores only the record, and ralphex keeps its own wait. A session that ended as `stopped` or `failed` restores no wait. |
| 9 | 5 | Which quota probe? | The token-budget order: the reset time of the limit episode, then the CLI's own rate-limit record read from disk (no call), then one `claude -p` call with the smallest model and one turn only when nothing else answers. Built-in default, not a config key. **Settled in the Story 5 plan:** agrouter's quota data is not a step now: see the backlog item for a prompt-free `agrouter quota` command (`docs/backlog/20261206-agrouter-prompt-free-quota-command.md`). |
| 10 | 5 | How to read the Orca profile id? | From `CLAUDE_CONFIG_DIR` (`.../claude-profiles/<id>/home`); else `default`. |
| 11 | 6 | How does the watchdog build the environment of the new account? | The flow's recorded `CLAUDE_CONFIG_DIR` (from the last chat or Orca's selected profile) over the clean environment of Story 1. **Settled in the Story 6 plan:** as proposed, with the full account record. The new supervisor gets the target record over the clean environment (`account.env_for(record, hostenv.clean_env())`). The watchdog passes the recorded chat account, or the account of the Orca profile when Orca is present. |
| 12 | 6 | Does a switch stop a run at once or after the current task? | At once, on the assumption that ralphex resumes its own session. **Settled in the Story 6 plan:** as proposed, with one exception. When `resume` would refuse the session (ticked work with no commit), autopilot does not stop it. It gives the user step and tries again on each poll. |
| 13 | 7 | Copy or link the carried session files? | Copy: the old profile keeps its file, and each profile writes only its own copy. Built-in default, not a config key. **Settled in the Story 7 plan:** copy. The old profile keeps its file. Each profile writes only its own file. This is a built-in rule with no config key. |
| 14 | 7 | Does Codex need more than the rollout file (for example a session index) to find a carried session? | Copy the rollout files only; `AP probe account-resume` shows whether Codex finds them, and the plan adds the index when it does not. Built-in default, not a config key. **Settled in the Story 7 plan:** no, copy only the rollout files. The Codex source (`main` branch, read on 2026-12-08) asks its state database, then searches `sessions/` for the id in the file name. It does not use `session_index.jsonl` for this. Not verified: codex 0.174.0 and a resume under another account; `AP probe account-resume` checks both. |
| 15 | 8 | How often does the watchdog check? | Every 2 minutes. Built-in default, not a config key. **Settled in the Story 8 plan:** as proposed. |
| 16 | 8 | How does the watchdog end? | It exits when no live session or flow is left for 30 minutes; the next session or the login starts it again. Built-in default, not a config key. **Settled in the Story 8 plan:** it exits after 30 minutes without work. Work is a live session, a session that starts now or is locked, and a lost session that the watchdog will restart. A flow with no such session is not work, and neither is a session that needs the user. |
| 17 | 8 | How many watchdog restarts of one session without progress before `failed`? | 3. Built-in default, not a config key. **Settled in the Story 8 plan:** as proposed. The count goes along the chain of resumed sessions, and progress starts it again. Only restarts by the watchdog count. |
| 18 | 9 | Margin after the reset before the wake-up | 2 minutes. Built-in default, not a config key. **Settled in the Story 9 plan:** as proposed. |
| 19 | 9 | How often and how many times does the watchdog send the wake-up again when no chat took the flow? | Every 30 minutes, at most 3 times. Built-in default, not a config key. **Settled in the Story 9 plan:** as proposed. |
| 20 | 12 | Length of the safety deadline | 3 times the `runtime` timeout (30 minutes). Built-in default, not a config key. **Settled in the Story 12 plan:** as proposed. 3 times the `runtime` timeout, built-in, no config key; `runtime = never` gives no safety deadline. |
| 21 | 14 | Where to fix a wrong agrouter flag place | In the wrapper here; a note for agrouter when only it can fix it. |
| 22 | 14 | How to test the cmd wrapper on macOS and Linux | Run the cmd tests only on Windows; elsewhere test the Python wrapper and check that the cmd text passes `%*` to it. |
| 23 | 15 | How does `doctor` detect ralphex session resume? | A minimum version constant, as `PLAN_REVIEW_MIN`, set when the ralphex epic ships; `unknown` when the version cannot be read. **Settled in the Story 15 plan:** as proposed. The minimum version is v1.7.0-windows.6 (`SESSION_RESUME_MIN`); `session_resume` is `yes`, `no` or `unknown` (the version cannot be read). |
| 24 | 16 | How to map an agrouter model id to a Claude Code `Agent` model | By family (`opus`, `sonnet`, `haiku`, `fable`); else the host default. |
| 25 | 16 | How long does the `route-agent` cache keep a decision? | For the flow, per worker role and brief type. Built-in default, not a config key. |
| 26 | 20 | Does a repository that is configured without the router need the key? | No. `doctor` does not list the key when the repository config exists and does not use agrouter. **Settled in the Story 20 plan:** as proposed. A repository with a `.ralphex/config` that does not use agrouter needs neither agrouter nor the key, and `plan` and `run` do not ask for agrouter. Without a repository config, both are needed. |
| 27 | 20 | Does setup still offer to paste the key in the chat? | No: a pasted key stays in the chat history. The editor is the default and the environment variable is the other way. A key that the user pastes anyway is stored and never printed. **Settled in the Story 20 plan:** as proposed. Setup stores a pasted key with `--value-stdin`. The same rule covers notification secrets. |
| 28 | 20 | Where does setup remember the last template of each tool? | In the autopilot state folder, per tool and version: the key names and built-in values of the template, never a value of the user. With no record (the first start after 2.1.0), it records the installed version and asks only about settings that are not valid now. **Settled in the Story 20 plan:** the record is `config-templates.json` in the autopilot state folder. It also holds the comment text of each template, which shows a new choice of a setting. It never holds a value of the user, a secret or the error text of a tool. |
| 29 | 20 | Does a failed Codex sandbox block a setup that uses `danger-full-access`? | **Settled by the user (12:11, 12:13):** no, that mode works without a block. The Codex reviews of a Claude setup run in a sandbox, so a failed check makes Codex not usable for them. |

## 8. Decision log

| Decision | Alternatives considered | Why | Decided by |
|---|---|---|---|
| One user-level watchdog job restarts lost supervisors and wakes the chat at the reset; supervisors also start as user jobs | No watchdog, host wake-ups only; watchdog plus a headless orchestrator | Works when the chat is dead or has no scheduler; no hidden chat uses quota | user |
| Add the exact-resume story (Story 4): exact resume of plan sessions and `flow recover` | Only the 14 items; a later backlog item | The goal asks for no repeated work at every stage | user |
| Treat ralphex as ready: session resume, phase skip, `--wait` | Plan ralphex changes here | User statement: the ralphex work is done elsewhere | user |
| Manual experiments become probes and documented checks | Block the code stories on them | User statement | user |
| Include the stale story branch item | Leave it as `worth: later` | User statement | user |
| Idle-sleep assertion on all three systems (caffeinate, `SetThreadExecutionState`, `systemd-inhibit`) | macOS only | In-place limit retries must happen on time on every system | user (draft 1 review) |
| Workers resume a lost supervisor at once; the watchdog guards when no worker lives; launch outside the host prevents the kill | Workers as the only guard | Workers end with the chat on its limit, when the kills happened; no process can block an outside kill | user asked, agent evaluated |
| Account switch is its own path at every stage, also without a limit; it is its own story (Story 6) after the account record (Story 5) | Keep it inside the account record story; only a limit case | A switch can come at any stage; one story for record and switch would pass ten tasks | user (09:08 request), agent split the story |
| Runs follow a switch only when they ran on the old chat account | Every run follows; no run follows | A separate runner account (setup advice) must not move | agent |
| The recovery stories come first; the other stories run beside them | One long chain | The other stories build on the recovery core; parallel work saves time | agent |
| Merge the commit-backed stop with the task line, the two Windows items, and the design cleanup with the branch guard | One story per item | Same code and the same tests; fewer merge conflicts | agent |
| Story 18 (test gaps and duplicates) after all code stories | First | It touches modules that every other story changes | agent |
| Version 2.1.0 | 2.0.1, 3.0.0 | New features, no break in commands | agent |
| Core guarantee: when the keep-alive layers fail, every autopilot process continues at the exact autopilot step of the kill | Fewer kills only | User request (round 3 review) | user |
| Autopilot does not read or depend on the ralphex session store; it starts ralphex again with the same argv, and ralphex resumes itself | Read the ralphex store for the exact point | User correction (09:15) | user |
| New early Story 2 for kill-safe state and journaled operations; the exact resume and the operation stories depend on it | Put it inside the exact-resume story | It is a base for every recovery story and passes ten tasks with the resume work | agent |
| Everything that autopilot generates or configures (Codex wrappers, configs, restarts) must keep the ralphex session resume working; autopilot still does not read the ralphex record | Leave resume support to the user's own setup | User request (round 4 review) | user |
| Put the resume support in three stories: Story 14 (wrappers and their upgrade), Story 15 (configs, file moves, restarts, `doctor` detection, docs) and Story 7 (session carry across an account switch) | One story for all of it | One story would pass ten tasks; each part depends on other code (wrappers none, configs on Story 4, carry on Story 6) | agent |
| Keep the exact resume across an account switch: copy the run folder's CLI session files to the new profile before the restart; log when it is not possible | Say that it is not possible and log it; keep the runner on the old account | The goal asks for no repeated work; the old account is often the limited one | agent (from the user's example in the round 4 review) |
| A model pin in the config gets a note, not a warning | Warn or block | Ralphex does not match the model, so a pin does not break the resume | agent |
| Show every timed question as plain text with a push notification; never a blocking dialog for a timed question; a dialog only for untimed questions when the user wrote a few minutes ago | Keep the dialog; plain text without a notification | A dialog blocks the turn, so the next head is never shown and the flow stops; a notification keeps the user from missing a plain-text question | user (round 5 review) |
| The question display is its own Story 3 with no dependency, so it starts in the first wave | Put it in the wake-up story; give it the next free ID | It fixes a stop of every flow, also of this one; the lowest-ID-first order starts it early | agent |
| Every question is the last part of the turn; every reply ends with an "Open question" block while a head is open; a waiting worker shows `waiting for you`; no critical question is answered by the agent without being shown; one re-post at the reminder | Plain text and a notification only | The user missed questions in the middle of a message and read a waiting worker as working | user (round 6 review) |
| Explain step for the epic: the design worker explains the accepted epic with `explain-summarize` and uses it as the details of the design-review question (and of a large draft round) | The short review summary only | The user asked to see the design explained as a step of the flow | user, 09:34 |
| Token budget: the scripts spend no model tokens; the chat and the workers wake only for real events; long blocking waits; the quota probe and `route-agent` avoid model calls | Accept polling turns and probe calls | Long runs on small subscriptions must not spend quota on watching | user, 09:39 |
| No new config: `.autopilot/config` keeps only `[timeouts]`; every new value is a built-in default; setup adds no ralphex or agrouter key | New keys for the watchdog, the wake-up and the budgets | Keep the configs small; the defaults fit every repository | user, 09:47 |
| No dependency on Orca: autopilot runs in any terminal; Orca is one optional wake target and profile source; a `/login` in the same folder counts as an account switch | Orca as the main host, with other terminals as a fallback | Users run autopilot in any terminal | user, 18:12; the `/login` detail by the agent |
| Add Story 20 (clear setup) to the running epic: a check first, a choice of TypeSafe or OpenAI, and paths for new and existing users | A later epic; TypeSafe only | A new host needed about ten messages to set the key; the setup must fit new and existing users | user, 2026-12-07 11:22 |
| Story 20 also checks the tools of autopilot, the agents and the repository (in any language, for example .NET, Go or Node), asks to install them, and offers ralphex notifications such as Telegram | Only the classifier key | The setup must leave the user ready to start | user, 2026-12-07 11:25; the limit to tools that the repository uses: agent |
| Setup must be complete before a design or a plan starts; when setup cannot install a tool, it shows the commands and waits for the user | A timed offer that continues with an incomplete setup | A run with a missing tool or key fails later | user, 2026-12-07 11:32; no block of running flows: agent |
| Setup ends with a final check by use, in the environment of the runner, before the design or the plan starts | Check only that the files exist | A flow must not stop later for a setup problem | user, 2026-12-07 11:34; the content of the check: agent |
| When a new version of a tool changes its config, setup asks the user about the new settings (with or without agrouter, Claude or Codex, and others) | Leave the built-in values silently | The user must know and choose new options | user, 2026-12-07 11:45; ask once for each change: agent |
| `doctor` proves with `codex sandbox -- true` that Codex works, and setup shows the Ubuntu 24.04 fix, never `danger-full-access` | Check only that `codex` is installed and logged in | Codex was installed but its sandbox did not start on a new host | user, 2026-12-07 12:09 |
| Every report that explains something to the user (epic, plan, final report and others) uses the style of `explain-summarize` in ASD-STE100; its content stays the same; the status of all stories keeps its own short layout (in Story 18) | `summarize` in the final report and free text in the others; a new content | One readable style for all reports | user, 2026-12-07 17:40 and 17:41 |
| No dependency on one agent host: autopilot installs from the Claude Code and Codex marketplaces, and other hosts can follow; tests in Story 18, the install check in Story 19 | Claude Code as the main host, checked only with `claude plugin validate` | Users run autopilot in Claude Code, in Codex and later in other hosts | user, 2026-12-07 23:18; the tests and the install check: agent |
| Story 9 also lets the driver wait in place of the workers, groups the routine updates, and recovers from an expired login | Only the longer Claude prompt cache for subagents; a later epic | Two days of runs used almost a full Ultra plan; waits of the workers were the largest waste, and an expired login ended a run | user, 2026-12-08 08:03; the details: agent |
| Only the story workers get a prompt cache of 1 hour, from the worker definition of the plugin; all other sessions keep Claude's defaults; no config and no setup step (in Story 9) | A `[cache]` section with a setup question (decided at 08:13, withdrawn at 08:26); a `5m` variable for the ralphex review agents (already Claude's default) | Workers wait long; the defaults of the other sessions are already right | user, 2026-12-08 08:26 and 08:41; the worker definition: agent |
| The story workers keep Opus; Jev decides the model in a later epic. The ralphex review flow stays as it is | Sonnet for the workers; later review rounds that check only the fixes | Quality | user, 2026-12-08 08:13 |
| Autopilot also continues after a lost network: the run and the CI wait wait for it, and the watchdog wakes a flow that no chat watches (in Story 18, before the release) | Only the wake-up after a usage limit; a later epic | On 2026-12-08 the laptop slept, the network was off, and the flow stopped until the user wrote "continue" | user, 2026-12-08 22:51; the times and caps: agent |
