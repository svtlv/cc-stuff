# Autopilot writes the epic with the ralphex design step

| | |
|---|---|
| Status | Not started. |
| Date | 2026-12-09 |
| Scope | The `autopilot` plugin: the driver package `autopilot/skills/autopilot/scripts/autopilot_driver/` (gate, capabilities, sessions, supervisor, events, doctor, routing), the skills `autopilot`, `autopilot-design` and `autopilot-setup` with their references, the plugin version, the backlog files that the stories fix, and the tests in `tests/`. No ralphex or agrouter change. |
| How it was made | From the backlog item `docs/backlog/20261207-autopilot-use-ralphex-design-step.md` and four small backlog items on the same code, in autopilot flow `flow-20261209-093049-5a40`. The user settled the scope, the `design_model` setting, the version bump and the removal of the fallback. The user then added Story 9 (agrouter routes every worker start). The design worker decided the trivial questions. |
| Next step | Each story in [Implementation stories](#6-implementation-stories) becomes its own plan in `docs/plans/`. The plan of a story settles its open questions. This file is in `docs/designs/` because the runner treats every file in `docs/plans/` as a plan. |

<!-- autopilot:steps -->
| Story | Title | Depends on | State | Plan | Branch | PR |
|---|---|---|---|---|---|---|
| 1 | Check the runner version and gate an epic | none | planning | — | `feature/autopilot-ralphex-design-step-1-check-the-runner-version-and-gate-an-epi` | — |
| 2 | Start the design sessions of the runner | 1 | queued | — | — | — |
| 3 | Read the prompts and the result of the design session | 2 | queued | — | — | — |
| 4 | Let the design worker use the ralphex design step | 3 | queued | — | — | — |
| 5 | Offer design_model in the setup | 2 | queued | — | — | — |
| 6 | Fix the two update lines of the runner output | none | planning | — | `bugfix/autopilot-ralphex-design-step-6-fix-the-two-update-lines-of-the-runner-o` | — |
| 7 | Fix the faults of the answer commands | none | planning | — | `bugfix/autopilot-ralphex-design-step-7-fix-the-faults-of-the-answer-commands` | — |
| 9 | Route every worker start with agrouter | 4 | queued | — | — | — |
| 8 | Release Autopilot 2.2.0 | 4, 5, 6, 7, 9 | queued | — | — | — |
<!-- /autopilot:steps -->

## 1. Goal

Autopilot writes and reviews an epic with the ralphex design step: `ralphex --design "<task>"` and `ralphex --design-review <epic-file>`. A design worker no longer writes the epic itself. Autopilot gets the model of `design_model` through agrouter, one runner session that continues after each answer, a restart that repeats no finished work, and a review of the epic by the other model. The work is due now: ralphex.windows v1.7.0-windows.8 is installed, and the earlier epic `epic/autopilot-limit-recovery` is merged (Autopilot 2.1.0). The epic also makes agrouter decide the model and effort of every worker start, so the model follows the work. It fixes four small faults of the same driver and releases Autopilot 2.2.0.

### Non-goals

- `ralphex --story=<id>` for the story plans. Autopilot keeps the parallel stories, the worktrees and the merges.
- A fallback for an older runner. An epic needs ralphex.windows v1.7.0-windows.7 or newer.
- A change to `AP design check`, to the design-review question or to `AP design start`.
- A change to the SIMPLE path: it keeps working with every runner that it works with today.
- A change in ralphex or agrouter. Autopilot only changes the brief text that it sends to agrouter and what it does with the answer.
- A new routing rule for the `watch` worker. It keeps the cheapest model with no agrouter call.

## 2. Today

Autopilot 2.1.0 writes an epic with a worker model. The worker follows `autopilot/skills/autopilot-design/SKILL.md`: it asks the questions, writes the drafts and writes the file with the template of `references/design-format.md`. Only the design check, the design-review question, `design start` and the story flow are driver work.

The driver starts only `--plan` and `--plan-review` (`sessions.py`, `new_command`). It reads the output of these sessions in `supervisor/` and `patterns.py`:

| Place | Problem with `--design` |
|---|---|
| `sessions.py` | Starts only `--plan` and `--plan-review` |
| `supervisor/prompts.py` (`extract_draft`) | Looks only for the title `━━━ Plan Draft ━━━`, so a design draft has no draft file |
| `supervisor/prompts.py` (`review_prompt`), `patterns.py` (`REVIEW_PICK_Q`) | Do not know `Review the design before planning?`, so it is not a review prompt |
| `supervisor/prompts.py` (`fallback_answer`) | `Start the first story now?` is an unknown question. With no recommendation the driver takes the first option, `Start now` |
| `patterns.py` (`REVIEW_LINE_RE`) | Does not match the log lines that say `design review` |
| `gate.py` | Knows no epic-only requirement. `runner_has_plan_review` knows only v1.7.0-windows.4 |
| `events.py`, `resumematch.py`, `capabilities.py` | Know `plan_model`, `task_model` and `review_model`, not `design_model` |

The stable texts of ralphex are in its `README.md`, section "Contract for autopilot" (tag v1.7.0-windows.8):

| Item | Value |
|---|---|
| Start | `ralphex --no-color --design "<task>"`, or `--design-review <epic-file>` |
| Draft title and question | `━━━ Design Draft ━━━`, `Review the design draft`, with the menu of a plan draft |
| Review question | `Review the design before planning?`: `External reviewer` (only when available), `Same agent`, `Skip review` |
| Round header and findings line | `plan review round N`, `plan review findings:` |
| Findings question | `Which findings should be applied?`: `All findings`, `None` |
| Result line | `design creation completed in <time>, created docs/designs/<file>.md`, or `design review completed in <time>` |
| Command line | `start a story: <program> --story=<id> <epic-file>` |
| End question | `Start the first story now?`: `Start now`, `Stop here` |
| Git | ralphex does not commit the epic. `AP design start` commits it on `epic/<slug>` |

The user set `design_model = :` in `.ralphex/config` (commit `acfa25d`): agrouter routes the design model, as it does for `plan_model`. The setup skill does not know `design_model` yet.

Autopilot 2.1.0 routes a worker start with `AP route-agent` (`routing.py`). It has three faults that matter for this epic:

| Fault | Where | Effect |
|---|---|---|
| One decision for the whole flow | `routes.json` of the flow, key `host\|role\|type` (settled answer Q25 of the earlier epic) | In this flow two agrouter calls decided every worker: the first design worker and the first story worker. A later change of the work changes no model |
| A generic brief | The brief of a story worker holds almost no story text. agrouter runs with `cwd` = the base checkout, where the epic file is gone after `design start` | The classifier rates a generic brief, not the story |
| A silent fallback | A failed or undecided route gives the host default, exit 0 and only a `reason` in the JSON | The user is not told |

Four backlog items sit on the same code:

| Item | Fault |
|---|---|
| `20261206-autopilot-false-failed-update.md` | A wrapped line of agent text that starts with `failed:` gives a false `⚠ failed` update (`ERROR_RE` in `patterns.py`, `scan_line` in `supervisor/scan.py`) |
| `20261206-autopilot-router-warning-reason.md` | The update line of an agrouter `availability unknown` warning loses the reason on the next line (`ROUTER_WARNING_RE`) |
| `20261207-autopilot-held-prompt-timers.md` | `AP extend` does not move the timer of a queue question that holds the prompt, and `AP next` can say `still needs input` for a held prompt (`answers.py`, `watch.py`) |
| `20261209-autopilot-missing-text-file-traceback.md` | A missing `--text-file` ends `question answer`, `answer` and `recommend` with a Python traceback |

## 3. Target architecture

The design worker only starts the ralphex session, relays its prompts and asks the design-review question. Ralphex asks the clarifying questions, writes the epic and reviews it. The driver treats the design session as it treats a plan session: one supervised session of a flow, with prompts that go to the question queue.

```
task ─► AP design create ─► ralphex --design (one session) ─► epic file in docs/designs/
          │ gate: runner ≥ v1.7.0-windows.7        │ prompts: question, draft, review, findings
          │                                        ▼
          │                          relay to the question queue (design time: 60 min)
          ▼
   AP design check ─► explain ─► design-review question ─► AP design start ─► parallel stories
```
**Note:** the left box shows the new part. Ralphex owns the questions, the draft and the review. Autopilot owns the gate, the relay, the design check, the design-review question and the stories. The driver answers `Stop here` to `Start the first story now?` at the end of every design session.

Decisions of this design:

- **The session kind.** A design session is a plan-kind session with a `mode` of `design` or `design-review`, as `plan-review` already uses `mode: review`. The supervisor, the watch, the resume, the recovery and the report then work with no new kind.
- **The commands.** `AP design create --desc "<task>" --flow <flow>` starts `--design`. `AP design review <epic-file> --flow <flow>` starts `--design-review`. `AP design check`, `start`, `worktree`, `merge`, `step` and `publish` stay.
- **The gate.** An epic needs ralphex.windows v1.7.0-windows.7 or newer. A COMPLEX flow cannot start with an older runner: `flow kind` (and `flow start --kind complex`) report a required setup item with the upgrade fix. The SIMPLE path has no such item.
- **The models.** `design_model` joins `plan_model`, `task_model` and `review_model` in the driver (`events.py`, `resumematch.py`, `capabilities.py`, `doctor.py`). Ralphex falls back from `design_model` to `plan_model`, then to `task_model`.
- **The prompts.** The design draft and the review questions use the same relay as the plan ones. The draft uses the `design` response time (60 min). The review pick has a default answer. `Start the first story now?` always gets `Stop here`.
- **The epic path.** It comes from the result line `created docs/designs/<file>.md`. `AP design check` still decides whether the epic is ready.
- **A restart.** The same `--design` command continues: ralphex shows the saved question or draft and asks no answered question again. The driver resumes with the argv of the session (`resumed_command`).
- **The routing of a worker.** Every worker start asks agrouter: the design worker, each story worker, each worker after a handoff (`WORKER NEEDED`), each restart of a lost worker and the final worker. No decision is reused across workers. The design worker has the same role and type as a story worker (`runner`, `run`), because after Story 4 it runs `ralphex --design` and relays its prompts as a story worker does. Today the table gives it `planner` and `plan`. (The role/type table of `orchestrator.md` is updated in Story 9.) The cache of Q25 goes. Only the same brief bytes of a retry reuse a successful decision.
- **The routed brief.** The driver builds the text that agrouter rates. It holds the real work: the story section of the epic (the epic task for the design worker), the stage, what is done, and each change that the user asked for during the flow (revise answers, scope changes, notes). A change of the work then changes the brief, so a worker gets a weaker or a stronger model.
- **The failure line.** On an agrouter error, a timeout or no decision, the worker starts with the host default model and effort. The user gets one `⚠` update line with the reason, sent through `wake.deliver` with fixed text and ids only, and the flow log gets an entry. The command still exits 0.

## 4. Components

| Component | Change | Owns |
|---|---|---|
| `capabilities.py`, `patterns.py`, `gate.py`, `doctor.py` | changed: the check of runner v1.7.0-windows.7 and the epic gate item | The version of the runner that an epic needs |
| `sessions.py`, `design.py`, `cli.py` | changed: `design create` and `design review` start the sessions | The runner command of a design session |
| `supervisor/prompts.py`, `supervisor/scan.py`, `patterns.py`, `events.py` | changed: the design draft, the review prompts, the end question, the outcome lines and the epic path | The reading of the design output |
| `events.py`, `resumematch.py`, `capabilities.py` | changed: `design_model` | The phase model keys |
| `autopilot-design` skill, `worker.md`, `orchestrator.md`, `driver.md`, `reviews.md`, `response-times.md` | changed: the worker only relays; the self-writing text and its template text are removed | The description of the epic flow |
| `autopilot-setup` skill and its references | changed: `design_model` is offered like `plan_model` | The setup of `design_model` |
| `supervisor/scan.py`, `patterns.py`, `answers.py`, `watch.py`, `questions.py` | changed: the four small faults are fixed | The update lines and the answer commands |
| `routing.py`, `cli.py`, `wake.py` callers, `report.py` | changed: no flow cache, the routed brief, the failure line and the log entry; the report keeps the model, effort and source of each subagent | The model and effort of each worker start |
| `orchestrator.md`, `worker.md`, `driver.md`, `report.md`, `SKILL.md` | changed: "Route the Worker" (role/type table, no cache, handoff and restart routing, the failure line), the Design Worker part | The description of the routing |
| Manifests, `README.md` files | changed: version 2.2.0 and "What Is New in 2.2.0" | The release |

## 5. Security

Ralphex reads the repository to write the epic. Repository text is untrusted, as it is in a plan session. The design session adds no new path to the owner chat: prompts go to the question queue, and the driver sends no repository text through `wake.deliver`. The routing failure line is fixed text with the flow id and the worker label. It holds no agrouter output and no repository text: the reason shows only as a short fixed class (error, timeout or no decision). The routed brief holds the epic text and the user's notes, which go to agrouter as the brief does today. The driver checks it for a secret as the brief is checked now, and adds no secret key name. The model of the design session goes through agrouter with the same key and the same classifier as the plan session. The epic file holds no secret that the user did not write. The driver adds no new secret key name. Test and smoke runs use their own temporary folders (`AGENTS.md`, "Autopilot Test Isolation"), and a fake runner replaces ralphex in the tests.

## 6. Implementation stories

Each story ships alone and keeps the system working. Story 1 adds the gate, so an epic with an old runner stops early. Story 4 turns the new behaviour on: from then on the design worker starts the ralphex session. Story 9 turns the routing on for every worker: it needs Story 4, because both rewrite the design worker text of `worker.md` and the routing text of `orchestrator.md`. Stories 6 and 7 do not depend on the design step and run in parallel with it.

```
1 Runner check and gate ─► 2 Start design sessions ─┬─► 3 Read the design prompts ─► 4 Design worker flow ─┬─► 9 Route every worker ─┐
                                                    └─► 5 Setup offers design_model ───────────────────────┼─────────────────────────┤
6 Runner output lines ─────────────────────────────────────────────────────────────────────────────────────┼─────────────────────────┼─► 8 Release 2.2.0
7 Answer command faults ───────────────────────────────────────────────────────────────────────────────────┴─────────────────────────┘
```
**Note:** stories 1, 6 and 7 start at once. Story 2 needs 1. Stories 3 and 5 need 2 and run in parallel. Story 4 needs 3. Story 9 needs 4. Story 8 needs 4, 5, 6, 7 and 9.

| Wave | Stories | Starts when |
|---|---|---|
| 1 | 1, 6, 7 | At once |
| 2 | 2 | 1 is merged |
| 3 | 3, 5 | 2 is merged |
| 4 | 4 | 3 is merged |
| 5 | 9 | 4 is merged |
| 6 | 8 | 4, 5, 6, 7 and 9 are merged |

### Story 1 — Check the runner version and gate an epic
**Depends on:** none

- Add the minimum version v1.7.0-windows.7 for the design step in `patterns.py`, and `runner_has_design(cli)` in `capabilities.py`, in the way `runner_has_plan_review` works. A test-only environment switch overrides the version.
- Add `design` to the `cli` part of `doctor --json`, next to `plan_review`.
- Add an epic-only required item to the gate (`gate.py`): the runner is older than v1.7.0-windows.7 and cannot write an epic; the fix is the upgrade with `autopilot-setup`. `flow start --kind complex` and `flow kind <flow> complex` refuse with this item. A SIMPLE flow and the general `required_items` have no such item.
- Show the item in `setup-check` and `doctor` as a requirement of an epic. Describe the gate in `preflight.md` and `SKILL.md` (triage): the orchestrator shows the item as an untimed required setup question and runs `flow kind` again after the upgrade.
- **Done when:** with a fake old runner, `AP flow kind <flow> complex` fails with the item and the upgrade fix, `AP flow start --kind simple` and `AP plan` still start, a v1.7.0-windows.7 runner passes, and tests cover each case.

### Story 2 — Start the design sessions of the runner
**Depends on:** 1

- Add `AP design create --desc "<task>" --flow <flow>` and `AP design review <epic-file> --flow <flow>` (`cli.py`, `sessions.py`). They start `ralphex --no-color --design "<task>"` and `--design-review <epic-file>` as supervised plan-kind sessions with `mode` `design` and `design-review`, with the flags that `plan` gets (`--wait`, the context block of the task).
- Refuse a start when the runner has no design step, and refuse a second active design session of the same target.
- Add `design_model` to `events.py` (flag `--design-model`, the phases of a design session), `resumematch.py` (`PHASE_KEYS`), `capabilities.py` (`spec_problems`) and `doctor.py`.
- Keep the restart rule: a resume and a recovery use the same argv, so the same `--design` command continues. `flow recover` and the recovery brief name a lost design session and its resume command.
- **Done when:** a fake runner receives `--design "<task>"` and `--design-review <file>` with `--no-color`, the session of each shows in `AP list` with its mode, `AP resume` of a lost design session starts the same command, `design_model` shows in the effective settings and in the model line of a design session, and tests cover each case.

### Story 3 — Read the prompts and the result of the design session
**Depends on:** 2

- Save the design draft to a draft file: the title `━━━ Design Draft ━━━` in `extract_draft`, with the actions accept, revise, edited and reject, as for a plan draft.
- Give the design draft the `design` response time (60 min, reminder 15 min before) and send it through the question queue. The critical and trivial rules of the design questions stay.
- Make `Review the design before planning?` and its findings question review prompts with a default answer (the external reviewer, else the same agent; skip after a revision; the critical and major findings). Add the outcome lines of a design review (`design review ...`) to the lines that reach the chat.
- Answer `Stop here` to `Start the first story now?` always, with a log line, as the driver answers no to `Continue with plan implementation?`.
- Take the epic path from the result line `created docs/designs/<file>.md` and save it in the session state. `AP next` and the update lines show the path and the line `design review completed`.
- **Done when:** a fake runner that prints each stable text of the contract gives the draft file and its four actions, the review prompts with their defaults, the outcome lines, the answer `Stop here` and the epic path in the state, and the draft question uses the `design` time. Tests cover each text.

### Story 4 — Let the design worker use the ralphex design step
**Depends on:** 3

- Rewrite `autopilot-design/SKILL.md` and the "Design Worker" part of `worker.md`: the worker claims the stage, runs `AP design create`, relays the prompts of the session, runs `AP design check` on the epic of the result line, explains the epic, asks the design-review question and hands it off. `design start` and the story flow do not change.
- Remove the instructions that tell the worker to write the questions, the drafts and the epic itself. Remove the template text of `references/design-format.md` that only served that path. Keep the story format, the `design check` rules and the conversion of an svtlv design (it then goes to `AP design review`).
- Update `SKILL.md` (COMPLEX path), `orchestrator.md` (the design stage and the relay), `driver.md` (the new commands and the layout), `reviews.md` (the design review by the other model) and `response-times.md` (the design draft).
- Add a test of the whole path with a fake runner: create, relay, result line, design check, design-review question, `design start`. Add a test of the restart: the same command continues and asks no answered question again.
- **Done when:** a fake-runner flow goes from a task to the ready stories with no worker-written epic, a restart of the design session asks no answered question again, no text of the skills or references tells the worker to write the epic itself, and the layout tests pass.

### Story 5 — Offer design_model in the setup
**Depends on:** 2

- Offer `design_model` as `plan_model` is offered: the value `:` (routed by agrouter) in the repository config recipes, the config-recipes table and the reconfigure list of `autopilot-setup`.
- Handle `design_model` in the user ralphex config as `plan_model`: a commented template line, the layering text and `AP config-set` of the key.
- Make `doctor` and `config-summary` show `design_model` with its source, and make the spec check name a wrong-executor value.
- **Done when:** the setup references list `design_model` in the recipes, the table and the reconfigure list, `AP config-set .ralphex/config design_model --value :` works, `doctor` shows its value and source, and tests cover the recipes and the check.

### Story 6 — Fix the two update lines of the runner output
**Depends on:** none

- Fix the false `⚠ failed` update: a `failed:` line inside agent output (code, a heredoc, test output, a wrapped line) gives no update line, and a real runner failure still gives it with its reason. Delete `docs/backlog/20261206-autopilot-false-failed-update.md` and its line in `docs/backlog/README.md`.
- Keep the reason in the update line of an agrouter `availability unknown` warning, also when the runner puts it on the next line, with a plain explanation of the reason. Delete `docs/backlog/20261206-autopilot-router-warning-reason.md` and its README line.
- **Done when:** a test with the wrapped heredoc line of the backlog item gives no failure line, a real failure line still gives one, a test with the two-line router warning gives one update line with the reason, and both backlog files and their README lines are gone.

### Story 7 — Fix the faults of the answer commands
**Depends on:** none

- Make `AP extend` on a held prompt move the timer of its queue question, or refuse and name `AP question extend`. Make `AP next` not report a held prompt as `still needs input`. Delete `docs/backlog/20261207-autopilot-held-prompt-timers.md` and its README line.
- Give one JSON error line with the path and exit code 1 for a missing or unreadable `--text-file` in `question answer`, `answer` and `recommend`. Delete `docs/backlog/20261209-autopilot-missing-text-file-traceback.md` and its README line.
- **Done when:** a test of each of the two held-prompt cases and a test of each of the three commands with a missing `--text-file` pass, and both backlog files and their README lines are gone.

### Story 9 — Route every worker start with agrouter
**Depends on:** 4

- Ask agrouter at every worker start: the design worker, each story worker, each worker after a handoff (`WORKER NEEDED`), each restart of a lost worker and the final worker. Drop the flow cache of Q25 (`routes.json`, `cached_route`). Keep a reuse only for the same brief bytes of a retry, and only for a successful decision. Record the reason in the decision log of this epic. It supersedes Q25 of Story 16 of the earlier epic.
- Build the brief that agrouter rates from the real work. The driver composes it from the flow state: the story section of the epic (read from the epic worktree or the saved copy of the accepted revision, because the base checkout has no epic file after `design start`), or the epic task for the design worker; the stage and the step; what is done; and each change that the user asked for during the flow (revise answers, scope changes, notes of the user). Keep the text bounded and check it for a secret as the brief is checked today. A worker brief file stays as it is: the routed text is a second text for agrouter only.
- Give the design worker the role `runner` and the type `run` of a story worker (today the table gives it `planner` and `plan`, with the SIMPLE worker), and update the role/type table in `orchestrator.md` and the matching text in `worker.md` and `driver.md`. The design worker runs `ralphex --design` and relays its prompts as a story worker does. A watch-only worker keeps the cheapest model with no call.
- On an agrouter error, a timeout or no decision, start the worker with the host default model and effort, and send one `⚠` update line with a fixed reason class through `wake.deliver` (fixed text, the flow id and the worker label, no repository text and no agrouter output). Add an entry to the flow log with the full reason. The command exits 0. A repository with no router sends no line.
- Keep the model, effort and source of each subagent in the report (`report.md`, `report.py`): one row for each worker start, with the source `agrouter`, `default` or `rule`.
- Update "Route the Worker" in `orchestrator.md`, the Design Worker and handoff text of `worker.md`, `driver.md` (the command and its layout rows), `report.md` and `SKILL.md` where they name the cache or the role/type table.
- **Done when:** a fake agrouter is called once for each worker start with no cache reuse across workers, the same worker brief bytes of a retry reuse the decision and a changed brief gives a new call, a worker after a handoff and a restarted worker are routed, a design worker and a story worker use the same role and type, the brief that agrouter receives holds the story section and a user change, a failed, timed-out and undecided call each start the host default with one `⚠` line (fixed text) and a log entry, the report lists model, effort and source of each subagent, and the layout tests pass.

### Story 8 — Release Autopilot 2.2.0
**Depends on:** 4, 5, 6, 7, 9

- Set version 2.2.0 in both manifests, in the `metadata.version` of every autopilot skill and in the root `README.md` plugin table.
- Add "What Is New in 2.2.0" to `autopilot/README.md`: the ralphex design step, the epic gate for an old runner, `design_model`, the two new commands, the routing of every worker start with its failure line, and the four fixes. Document the install and invocation for both hosts.
- Check every acceptance criterion of `docs/backlog/20261207-autopilot-use-ralphex-design-step.md` against the merged stories, then delete that file and its README line.
- **Done when:** `python3 scripts/validate_plugins.py`, `claude plugin validate ./autopilot` and `python3 scripts/run_tests.py` pass with version 2.2.0, `docs/backlog/` holds no file of the five items of this epic, and `autopilot/README.md` names the new commands for both hosts.

## 7. Open questions, settled per story

The plan of each story settles the questions of its rows and records the answer. The defaults are proposals, not decisions.

| # | Story | Question | Proposed default |
|---|---|---|---|
| 1 | 1 | Which command shows the epic gate item before triage? | `flow kind` refuses it; `setup-check` lists it as "needed for an epic" |
| 2 | 1 | How does a test fake the runner version? | A test-only variable, as `AUTOPILOT_PLAN_REVIEW` does |
| 3 | 2 | Is the session kind `plan` with a `mode`, or a new kind? | `plan` with `mode` `design` and `design-review` |
| 4 | 2 | Does `design review` also run for a file that the user edited after a no? | Yes, only for an explicit file; the worker never runs it on its own |
| 5 | 3 | Which exact log lines of a design review reach the chat? | Read them from the ralphex source of tag v1.7.0-windows.8, and reuse the plan review lines |
| 6 | 3 | Does the draft question show the format problems that ralphex prints with a draft? | Yes, in the details file of the question |
| 7 | 4 | How does the worker find the epic when the result line is missing? | Ask a recovery question; never guess a file |
| 8 | 5 | Is `design_model` an optional change of `AP config-changes` for a user config that lacks it? | Yes, as `plan_model` is |
| 9 | 6 | How does the parser tell agent text from a real runner failure? | A line after a line that the runner wrapped is agent text; the plan settles the rule from the real logs |
| 10 | 7 | Does `AP extend` on a held prompt move the timer or refuse? | Move the timer of the queue question |
| 11 | 9 | What brief text goes to agrouter for a handoff worker or a restarted worker? | The same routed text as for the first worker of that story, with the stage, the step and what is done now, so a late worker rates the work that is left |
| 12 | 9 | Which user changes enter the routed brief, and how long can it be? | Answers and notes of the user that name the story or the flow since the story started, newest first, cut to a fixed size; the plan settles the size |
| 13 | 9 | Is the fallback line sent once for each worker start or once for each failure class? | Once for each worker start, so a user who sees many lines knows agrouter stays down |

## 8. Decision log

| Decision | Alternatives considered | Why | Decided by |
|---|---|---|---|
| Use `ralphex --design` and `--design-review` in place of the design worker | Keep the worker; use both | The owner asked for it; it gives `design_model`, one session, a safe restart and a review by the other model | user |
| No fallback for an older runner: an epic needs v1.7.0-windows.7 or newer, and the gate reports it | Keep the old worker as a fallback | The user wants one epic path. The SIMPLE path keeps working | user |
| Add four small backlog items of the same code to the epic | Leave them in the backlog | The code is the same; the user accepted the list | user |
| `design_model` is routed (`:`) in the repository config, and the setup offers it as `plan_model` | Leave it unset | The user set it in commit `acfa25d` and in the user config | user |
| Release as 2.2.0 in a last story | A separate release epic | A feature release; the version change is small | user |
| A design session is a plan-kind session with a `mode` | A new session kind | Every part of the driver that reads a plan session then works at once | agent |
| Commands `design create` and `design review` | `design write`, a new top-level command | They sit with the other `design` commands and name what they start | agent |
| Always answer `Stop here` to `Start the first story now?` | Take the first option; ask the user | Autopilot keeps the stories, the worktrees and the merges | agent |
| Ask agrouter at every worker start, with no flow cache (supersedes Q25 of Story 16 of the earlier epic) | Keep the cache for each host, role and type; ask only at a story start | The user wants the model to follow the work: a user change during the flow makes a worker weaker or stronger. A cache hid every later change | user |
| Rate the real work: the story section, the stage, what is done and the user changes | Rate the worker brief as it is | The brief holds almost no story text, and the epic file is gone from the base checkout where agrouter runs | user |
| The design worker uses the role `runner` and the type `run` of a story worker | A separate design role | After Story 4 it runs `ralphex --design` and relays prompts like a story worker | user |
| On an agrouter error, a timeout or no decision: start the host default and send one `⚠` line plus a log entry | Stay silent; stop the flow | The flow must not stop, and the user must know that the default model runs | user |
| Story 9 depends on Story 4, and Story 8 depends on Story 9 | Run Story 9 first | Both stories rewrite the design worker text of `worker.md` and the routing text of `orchestrator.md` | agent |
| Stories 6 and 7 combine two items each | One story for each item | The items touch the same files and are small | agent |
| Story 8 removes the main backlog item | Story 4 removes it | Only the last story shows that every criterion is done | agent |
