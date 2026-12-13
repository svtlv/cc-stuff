# Autopilot writes the epic with the ralphex design step

| | |
|---|---|
| Status | Revision 4, waiting for approval. Stories 1 to 7 and 10 are done; Story 11 is running. |
| Date | 2026-12-09 |
| Scope | The `autopilot` plugin: the driver package `autopilot/skills/autopilot/scripts/autopilot_driver/` (gate, capabilities, sessions, supervisor, events, doctor, routing), the skills `autopilot`, `autopilot-design` and `autopilot-setup` with their references, the plugin version, the backlog files that the stories fix, and the tests in `tests/`. No ralphex or agrouter change. |
| How it was made | From the backlog item `docs/backlog/20261207-autopilot-use-ralphex-design-step.md` and four small backlog items on the same code, in autopilot flow `flow-20261209-093049-5a40`. The user settled the scope, the `design_model` setting, the version bump and the removal of the fallback. The user then added Story 9 (agrouter routes every worker start). The design worker decided the trivial questions. Revision 3 adds the user decision of 11:11: the driver runs the steps, a decision model runs at events, and the user can send change requests. Revision 4 adds Story 15 (user decision of 2026-12-10, 10:31): the SIMPLE flow also moves to the driver in this epic. |
| Next step | Each story in [Implementation stories](#6-implementation-stories) becomes its own plan in `docs/plans/`. The plan of a story settles its open questions. This file is in `docs/designs/` because the runner treats every file in `docs/plans/` as a plan. |

<!-- autopilot:steps -->
| Story | Title | Depends on | State | Plan | Branch | PR |
|---|---|---|---|---|---|---|
| 1 | Check the runner version and gate an epic | none | done | `docs/plans/20261209-autopilot-epic-runner-gate.md` | `feature/autopilot-ralphex-design-step-1-check-the-runner-version-and-gate-an-epi` | [#28](https://github.com/svtlv/cc-stuff/pull/28) |
| 2 | Start the design sessions of the runner | 1 | done | `docs/plans/20261209-autopilot-story-2-start-the-design-sessions-of-the-runner.md` | `feature/autopilot-ralphex-design-step-2-start-the-design-sessions-of-the-runner` | [#30](https://github.com/svtlv/cc-stuff/pull/30) |
| 3 | Read the prompts and the result of the design session | 2 | done | `docs/plans/20261210-autopilot-story-3-read-the-prompts-and-the-result-of-the-design-session.md` | `feature/autopilot-ralphex-design-step-3-read-the-prompts-and-the-result-of-the-d` | [#32](https://github.com/svtlv/cc-stuff/pull/32) |
| 4 | Let the driver run the design step | 3, 10 | done | `docs/plans/20261210-autopilot-story-4-let-the-driver-run-the-design-step.md` | `feature/autopilot-ralphex-design-step-4-let-the-driver-run-the-design-step` | [#33](https://github.com/svtlv/cc-stuff/pull/33) |
| 5 | Offer design_model in the setup | 2 | done | `docs/plans/20261210-autopilot-story-5-offer-design-model-in-the-setup.md` | `feature/autopilot-ralphex-design-step-5-offer-design-model-in-the-setup` | [#31](https://github.com/svtlv/cc-stuff/pull/31) |
| 6 | Fix the two update lines of the runner output | none | done | `docs/plans/20261209-fix-the-two-update-lines-of-the-runner-output.md` | `bugfix/autopilot-ralphex-design-step-6-fix-the-two-update-lines-of-the-runner-o` | [#27](https://github.com/svtlv/cc-stuff/pull/27) |
| 7 | Fix the faults of the answer commands | none | done | `docs/plans/20261209-fix-the-faults-of-the-answer-commands.md` | `bugfix/autopilot-ralphex-design-step-7-fix-the-faults-of-the-answer-commands` | [#25](https://github.com/svtlv/cc-stuff/pull/25) |
| 10 | Start a decision model and read its result | none | done | `docs/plans/20261209-autopilot-story-10-start-a-decision-model-and-read-its-result.md` | `feature/autopilot-ralphex-design-step-10-start-a-decision-model-and-read-its-resu` | [#29](https://github.com/svtlv/cc-stuff/pull/29) |
| 11 | Run the plan and the run of each story from the driver | 4 | done | `docs/plans/20261210-autopilot-story-11-run-the-plan-and-the-run-of-each-story.md` | `feature/autopilot-ralphex-design-step-11-run-the-plan-and-the-run-of-each-story-f` | [#34](https://github.com/svtlv/cc-stuff/pull/34) |
| 12 | Publish, wait for CI, merge and finish from the driver | 11 | done | `docs/plans/20261210-autopilot-story-12-publish-wait-for-ci-merge-and-finish-from-the-driver.md` | `feature/autopilot-ralphex-design-step-12-publish-wait-for-ci-merge-and-finish-fro` | [#37](https://github.com/svtlv/cc-stuff/pull/37) |
| 13 | Add change requests | 11 | done | `docs/plans/20261210-autopilot-story-13-add-change-requests.md` | `feature/autopilot-ralphex-design-step-13-add-change-requests` | [#35](https://github.com/svtlv/cc-stuff/pull/35) |
| 9 | Route each decision model start with agrouter | 10, 13 | done | `docs/plans/20261211-autopilot-story-9-route-each-decision-model-start.md` | `feature/autopilot-ralphex-design-step-9-route-each-decision-model-start-with-agr` | [#36](https://github.com/svtlv/cc-stuff/pull/36) |
| 15 | Run the SIMPLE flow from the driver | 11, 12, 13 | done | `docs/plans/20261211-autopilot-story-15-run-the-simple-flow-from-the-driver.md` | `feature/autopilot-ralphex-design-step-15-run-the-simple-flow-from-the-driver` | [#38](https://github.com/svtlv/cc-stuff/pull/38) |
| 14 | Rewrite the orchestrator and the docs, and turn the driver on | 4, 9, 11, 12, 13, 15 | done | `docs/plans/20261211-autopilot-story-14-rewrite-the-orchestrator-and-the-docs-and-turn-the-driver-on.md` | `feature/autopilot-ralphex-design-step-14-rewrite-the-orchestrator-and-the-docs-an` | [#39](https://github.com/svtlv/cc-stuff/pull/39) |
| 8 | Release Autopilot 2.2.0 | 1, 2, 3, 4, 5, 6, 7, 9, 10, 11, 12, 13, 14, 15 | done | `docs/plans/20261212-autopilot-story-8-release-autopilot-2-2-0.md` | `feature/autopilot-ralphex-design-step-8-release-autopilot-2-2-0` | [#40](https://github.com/svtlv/cc-stuff/pull/40) |
<!-- /autopilot:steps -->

## 1. Goal

Autopilot writes and reviews an epic with the ralphex design step: `ralphex --design "<task>"` and `ralphex --design-review <epic-file>`. Revision 3 goes one step further: the driver runs every step that needs no judgment, for the design step and for every story, with no worker and no subagent. A model runs only at an event that needs judgment. The user can also ask for a change during the flow, and the driver tells the current run about it. Revision 4 moves the SIMPLE flow to the driver too (Story 15), so after this epic no flow uses a subagent.

Four parts make the target:

1. **The driver runs the steps.** The claim, the worktree, the plan, the run, the reviews, the publish, the CI wait, the merge and the next ready story, and for the design step `ralphex --design`, `--design-review` and `design start`. No resident worker and no worker for a step with no judgment.
2. **A decision model at events.** A planner or design prompt, a failed run that the supervisor cannot fix, failed CI, a merge conflict and a review finding that needs a choice start a decision model. agrouter picks its model and effort for each start. The model answers or fixes the problem itself when it can. When it cannot, it adds a critical question with a recommendation to the flow queue, and the orchestrator shows it to the user, as today.
3. **Change requests.** The user asks the orchestrator for a change. A driver command records it, and the driver applies it at the next safe point of the story or the flow.
4. **A design from the ralphex step.** The first design step uses `design_model` and a review of the epic by the other model (Stories 1 to 5).

The work is due now: ralphex.windows v1.7.0-windows.8 is installed, and the earlier epic `epic/autopilot-limit-recovery` is merged (Autopilot 2.1.0). The epic also fixes four small faults of the same driver. It ends with one release. The release is Autopilot 2.2.0, as the user decided (open question 29).

### Non-goals

- `ralphex --story=<id>` for the story plans. Autopilot keeps the parallel stories, the worktrees and the merges.
- A fallback for an older runner. An epic needs ralphex.windows v1.7.0-windows.7 or newer.
- A change to `AP design check`, to the design-review question or to `AP design start`. The driver calls them as the worker does today.
- A runner gate for the SIMPLE flow. It moves to the driver (Story 15), but it uses only the plan mode and the run, so it works with every runner that it works with today.
- A change in ralphex or agrouter. Autopilot only changes what it sends to agrouter and what it does with the answer. Ralphex takes no new text in the middle of a task, so a change request waits for a safe point.
- A new routing rule for the `watch` worker: after this epic no epic flow has a watch worker, and the driver waits with no model.

## 2. Today

Autopilot 2.1.0 writes an epic with a worker model. The worker follows `autopilot/skills/autopilot-design/SKILL.md`: it asks the questions, writes the drafts and writes the file with the template of `references/design-format.md`. Only the design check, the design-review question, `design start` and the story flow are driver work.

A story worker does steps with no judgment: claim, `AP design worktree`, `AP plan`, `AP run`, `AP publish`, the CI hand-off and `AP design merge` ("Story Worker" in `worker.md`). It hands off each wait and ends. `AP flow next` then returns `WORKER NEEDED <label>`, and only the orchestrator chat can start a subagent for it: it runs `AP flow recover`, `AP route-agent` and the Agent tool. Each such start costs a model and a context that only repeat driver commands. The supervisor already restarts failed attempts and waits out limits with no model.

Answers reach a running session through `inbox/`, then the supervisor, then the CLI stdin (`driver.md`, the inbox order). Ralphex takes stdin only for its prompts. It cannot take new text in the middle of a task. A change during a run is manual: `AP stop --after-task`, edit the plan, `AP resume` ("Mid-Run Requests" in `control.md`, "Changing a Plan During a Run" in `plan-revision.md`).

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

### The design step

The driver starts the ralphex session, reads its prompts and asks the design-review question. Ralphex asks the clarifying questions, writes the epic and reviews it. A decision model answers a prompt of the session or sends it to the user. The driver treats the design session as it treats a plan session: one supervised session of a flow, with prompts that go to the question queue.

```
task ─► driver: ralphex --design (one session) ─► epic file in docs/designs/
          │ gate: runner ≥ v1.7.0-windows.7        │ prompt: question, draft, review, findings
          │                                        ▼
          │                  question or review? ─► decision model ─► answer, or a critical question
          │                  draft?              ─► the user, through the queue (design time: 60 min)
          ▼
   driver: design check ─► explain ─► design-review question ─► design start ─► the conductor runs the stories
```
**Note:** the driver runs every box. A model starts only at a prompt that needs judgment. The driver answers `Stop here` to `Start the first story now?` at the end of every design session.

### The story pipeline and the decision model

One detached process of the driver, the conductor, runs a flow. It keeps its own record, and a watchdog restarts it. It needs no chat and no subagent.

```
conductor ─► claim ─► worktree ─► plan session ─► run session ─► publish ─► CI wait ─► merge ─► next ready story
                          │            │               │                        │           │
                          │     prompt ┘        failed run that the             │ failed CI │ conflict
                          │     (planner)       supervisor cannot fix            │           │
                          └──────────── each event: start a decision model (routed by agrouter) ◄─┘
                                                      │
                          answered / fixed ◄──────────┤  result.json
                          asked ─► critical question with a recommendation ─► the chat shows it to the user
                          gave up ─► a critical question of the driver (fixed text)
```
**Note:** the top row has no model. A model starts at an event, does one job, and writes a result file. The driver checks the result against the real state, and never trusts the text alone.

Decisions of this design:

- **The session kind.** A design session is a plan-kind session with a `mode` of `design` or `design-review`, as `plan-review` already uses `mode: review`. The supervisor, the watch, the resume, the recovery and the report then work with no new kind.
- **The commands.** `AP design create --desc "<task>" --flow <flow>` starts `--design`. `AP design review <epic-file> --flow <flow>` starts `--design-review`. `AP design check`, `start`, `worktree`, `merge`, `step` and `publish` stay. The conductor calls them. `AP flow conduct --flow <flow>` runs the conductor. `AP change add|list|show` records and shows change requests.
- **The gate.** An epic needs ralphex.windows v1.7.0-windows.7 or newer. A COMPLEX flow cannot start with an older runner: `flow kind` (and `flow start --kind complex`) report a required setup item with the upgrade fix. The SIMPLE path has no such item.
- **The models of ralphex.** `design_model` joins `plan_model`, `task_model` and `review_model` in the driver (`events.py`, `resumematch.py`, `capabilities.py`, `doctor.py`). Ralphex falls back from `design_model` to `plan_model`, then to `task_model`.
- **The prompts.** The design draft and the review questions use the same relay as the plan ones. The draft uses the `design` response time (60 min). The review pick has a default answer. `Start the first story now?` always gets `Stop here`. A question prompt of a plan or design session starts a decision model; a trivial one it answers with the `⏩` line and a decision log entry, a critical one it adds to the queue with a recommendation.
- **The epic path.** It comes from the result line `created docs/designs/<file>.md`. `AP design check` still decides whether the epic is ready.
- **A restart.** The same `--design` command continues: ralphex shows the saved question or draft and asks no answered question again. The driver resumes with the argv of the session (`resumed_command`). A decision model that a kill ended starts again once from its job file. A restart path makes no commit and no fetch (`AGENTS.md`).
- **The decision model.** It is a headless `claude -p` or `codex exec` that the driver starts, not a subagent of the chat. The command of each host is a row of `hostenv.HOSTS`. It runs as a supervised session of kind `decide`, with the same permission mode and sandbox that the repository gives a ralphex agent. Its job file holds the event, the bounded text of the event, the flow decision log (the rules of the user), the commands it may use and the result contract. It writes `decisions/<id>/result.json` with `outcome` (`answered`, `fixed`, `asked` or `gave-up`), a one-line `summary` and the `qid` of a question that it asked. The driver checks the outcome: a prompt that is closed, a check that now passes (CI, merge, run), a queue question that is open and has a recommendation. A missing or wrong result counts as `gave-up`. One retry follows, then the driver adds its own critical question with fixed text and a recommendation.
- **The routing of a decision model.** Every decision model start asks agrouter. The model and effort follow the work: the event, the story section, the stage, what is done and the change requests. No decision is reused across starts. Only the same job bytes of a retry reuse a successful decision. The cache of Q25 goes.
- **The routed brief.** The driver builds the text that agrouter rates. It holds the real work: the event kind and its bounded text, the story section of the epic (the epic task for a design event), the stage, what is done, and each change request of the story or the flow. A change of the work then changes the brief, so a start gets a weaker or a stronger model.
- **The failure line.** On an agrouter error, a timeout or no decision, the decision model starts with the host default model and effort. The user gets one `⚠` update line with a fixed reason class, sent through `wake.deliver` with fixed text and ids only, and the flow log gets an entry. The command still exits 0.
- **Change requests.** The user asks the orchestrator for a change. `AP change add --flow <flow> [--step <id>] --text "<change>"` writes a record (`changes.jsonl` of the flow). The conductor applies it at the next safe point of its target:

  | Target | The driver does |
  |---|---|
  | A running run | `stop --after-task`; a decision model revises the plan (a new or a revised task, never delete finished work, `plan-revision.md`); commit the plan on the run branch; resume from the first open task |
  | A plan or design session | Send the change at the next prompt or draft review as `revise` feedback |
  | A story that did not start | Put the change into the story text that `plan` gets, before the start |
  | A story that is merged, or a stopping flow | Refuse, with the reason |

  The user gets update lines: recorded, applied (with the task) or refused (with the reason). A change with no story id applies to every story that is not merged. The routed brief of later starts holds the change.
- **Hosts and no chat.** The decision model needs only the CLI of the executor, so a host with no subagents works the same, and so does Codex (`hosts.md`). The chat only watches the flow (`flow next`), shows the questions and takes the change requests. When no chat watches, the conductor goes on: a question with a recommendation takes it at its time, a question with no recommendation waits for the user, and the watchdog restarts a dead conductor. When the CLI cannot start (a limit or a login), the event becomes a critical question of the driver.
- **The switch.** Stories 4 to 13 and 15 add the driver path behind the key `driver_steps` of the autopilot config, off by default. The 2.1.0 worker path works until Story 14 turns the key on and removes the old text. So each story ships alone.

## 4. Components

| Component | Change | Owns |
|---|---|---|
| `capabilities.py`, `patterns.py`, `gate.py`, `doctor.py` | changed: the check of runner v1.7.0-windows.7 and the epic gate item | The version of the runner that an epic needs |
| `sessions.py`, `design.py`, `cli.py` | changed: `design create` and `design review` start the sessions | The runner command of a design session |
| `supervisor/prompts.py`, `supervisor/scan.py`, `patterns.py`, `events.py` | changed: the design draft, the review prompts, the end question, the outcome lines and the epic path | The reading of the design output |
| `events.py`, `resumematch.py`, `capabilities.py` | changed: `design_model` | The phase model keys |
| `decide.py`, `hostenv.py` | new, changed: the start of a decision model, its job file and result contract; the `HOSTS` rows of the headless commands | The decision model |
| `conductor.py` (and the modules it needs) | new: the flow process that runs the design step, the story pipeline, the next ready story and the final pull request | The steps with no judgment |
| `changes.py`, `cli.py` | new: `change add`, `change list`, `change show`, the record, the safe points, the update lines | The change requests |
| `autopilot-design` skill, `worker.md`, `orchestrator.md`, `driver.md`, `hosts.md`, `reviews.md`, `response-times.md`, `control.md`, `plan-revision.md` | changed: the skill becomes the job text of the design events; the chat only watches; the worker texts of the epic go; the change request text | The description of the flow |
| `autopilot-setup` skill and its references | changed: `design_model` is offered like `plan_model` | The setup of `design_model` |
| `supervisor/scan.py`, `patterns.py`, `answers.py`, `watch.py`, `questions.py` | changed: the four small faults are fixed | The update lines and the answer commands |
| `routing.py`, `cli.py`, `wake.py` callers, `report.py` | changed: no flow cache, the routed brief of each decision model start (with the change requests), the failure line and the log entry; the report keeps the model, effort and source of each start | The model and effort of each decision model start |
| `conductor.py`, `flowcmd.py`, a new plan explanation module | changed, new: the SIMPLE stages (plan, explanation, the decide question, run, publish) and the built-in plan explanation | The SIMPLE flow on the driver |
| `agents/story-worker.md`, `SKILL.md`, `report.md` | changed: the story worker agent goes; the skill describes the new flow | The orchestrator contract |
| Manifests, `README.md` files | changed: the new version and "What Is New" | The release |

## 5. Security

Ralphex reads the repository to write the epic. Repository text is untrusted, as it is in a plan session. The decision model reads repository text too (prompts, diffs, CI logs, conflict markers). It runs with the same rights as a ralphex agent: the permission mode and the sandbox that the repository gives its agents, in the folder of its story, and no wider. The driver never runs text of a model result: it reads `result.json` with a strict parser and checks each outcome against the real state. A model can run only the driver commands that its job names, and every answer or question it adds goes through the same queue rules as a worker answer.

The owner chat is the sensitive path. The driver sends no repository text, no model text and no change text through `wake.deliver`: it sends fixed text with ids only (`AGENTS.md`). The routing failure line is fixed text with the flow id and the event kind. It holds no agrouter output: the reason shows only as a short fixed class (error, timeout or no decision). The update lines of a change request (`recorded`, `applied`, `refused`) use fixed text, the change id, the story and a fixed reason class. The full reason goes to the flow log. The text of a model or a user goes to the user only through the question queue and `flow next`, as a worker question does today.

A change request is user text. The driver checks it for a secret key name before it stores it (`ini.SECRET_KEY`), and refuses a text that holds one. It goes to the decision model job, to the routed brief and, as a revision, into the plan file that a model writes. The routed brief and the job file are bounded and checked for a secret, as the brief is checked now. The driver adds no new secret key name.

The new records (the conductor, the decisions, the change requests) are written only through `common.atomic_write`, `write_json`, `append_jsonl` and `make_dirs`, and each record that must survive a lost state folder joins `mirror.MIRRORED`. Test and smoke runs use their own temporary folders (`AGENTS.md`, "Autopilot Test Isolation"), and a fake runner and a fake decision CLI replace ralphex and the model in the tests.

## 6. Implementation stories

Each story ships alone and keeps the system working. Story 1 adds the gate, so an epic with an old runner stops early. Story 10 adds the decision model, which nothing calls yet. Stories 4, 11, 12, 13 and 15 add the driver path behind the key `driver_steps` (off by default), so the 2.1.0 worker path keeps working. Story 15 moves the SIMPLE flow to the driver. Story 9 routes each decision model start. Story 14 rewrites the orchestrator and the worker texts, turns the key on and removes the old text. Stories 6 and 7 do not depend on the design step and run in parallel with it. Story 10 needs no other story and starts at once.

Every story that adds driver code follows `AGENTS.md`: each test uses its own temporary state folder, imports `tests/autopilot_fence.py`, uses a fake CLI in place of ralphex or a model, and sets `AUTOPILOT_LAUNCH_METHOD=popen` when it starts a real supervisor. Each new module goes into the Code Layout diagram and table of `driver.md`, each new record into `mirror.MIRRORED`, and no new path restarts a `done` flow (`flows.QUIET_STATES`). The prose of `orchestrator.md`, `worker.md`, `hosts.md`, `report.md` and `SKILL.md` changes only in Story 14.

```
1 Runner gate ─► 2 Design sessions ─┬─► 3 Design prompts ─► 4 Driver runs design ─► 11 Plan and run ─┬─► 12 Publish, CI, merge ─┐
                                    └─► 5 design_model ──────────────────────────────────────┐     └─► 13 Change requests ─┐  │
10 Decision model ─► (feeds 4 and 9)                                                         │                  9 Route each start ─► 14 Docs, switch on ─► 8 Release
6 Runner output lines ───────────────────────────────────────────────────────────────────────┤    (9 needs 10 and 13; 14 needs 4, 9, 11, 12, 13)
7 Answer command faults ─────────────────────────────────────────────────────────────────────┴─► 8
11, 12, 13 ─► 15 SIMPLE flow on the driver ─► 14
```
**Note:** stories 1, 6, 7 and 10 start at once. Story 2 needs 1. Stories 3 and 5 need 2. Story 4 needs 3 and 10. Story 11 needs 4. Stories 12 and 13 need 11 and run in parallel. Story 9 needs 10 and 13. Story 15 needs 11, 12 and 13, and runs in parallel with Story 9. Story 14 needs 4, 9, 11, 12, 13 and 15. Story 8 needs every other story.

| Wave | Stories | Starts when |
|---|---|---|
| 1 | 1, 6, 7, 10 | At once |
| 2 | 2 | 1 is merged |
| 3 | 3, 5 | 2 is merged |
| 4 | 4 | 3 and 10 are merged |
| 5 | 11 | 4 is merged |
| 6 | 12, 13 | 11 is merged |
| 7 | 9, 15 | 9: 10 and 13 are merged; 15: 11, 12 and 13 are merged |
| 8 | 14 | 4, 9, 11, 12, 13 and 15 are merged |
| 9 | 8 | Every other story is merged |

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

### Story 4 — Let the driver run the design step
**Depends on:** 3, 10

- Add the conductor (`conductor.py`, `AP flow conduct --flow <flow>`) with the design stage only: it starts when `driver_steps` is on and a COMPLEX flow starts. It runs `design create`, reads the session with the logic of Story 3, and takes the prompts as follows. A question prompt starts a decision model (Story 10, event `design-prompt`), which answers it (a trivial answer keeps the `⏩` line and the decision log entry) or adds a critical question with a recommendation. A design draft goes to the queue with no model, with the `design` time. A review pick and a findings question take the defaults of Story 3. `Start the first story now?` gets `Stop here`.
- On the result line, the conductor runs `AP design check` on the epic. A not-ready result starts a decision model (event `design-format`) that fixes the epic in its folder. The conductor then writes the explanation of the epic (the compact built-in report, no model, open question 18) to `<flow_dir>/epic-explain.md`, adds the design-review question with `--approve-design` and `--details-file`, and waits. A yes runs `design start`. A no or a rejected draft stops the flow.
- Add the decision-model mode to `autopilot-design/SKILL.md`: the job text for the events `design-prompt` and `design-format`, with the critical and trivial rules of "Clarifying Questions", the epic format checks and the conversion of an svtlv design (it goes to `AP design review`). The worker mode and the template text stay until Story 14 removes them.
- The conductor keeps the claim and step records that `flow status` reads, with the label `driver`. A restart of the conductor continues at the same step and asks no answered question again.
- Add the layout rows to `driver.md` for the new module. Add tests with a fake runner and a fake decision CLI.
- **Done when:** with `driver_steps = on`, a fake-runner flow goes from a task to the ready stories with no worker and no chat: a trivial prompt is answered by the fake decision model with the `⏩` line, a critical prompt becomes a queue question with a recommendation, the draft question uses the `design` time, the design-review question has the explanation file, and a yes runs `design start`. A kill of the conductor in the middle of the session restarts it at the same step and asks no answered question again. With the key off, nothing changes, and the layout tests pass.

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

### Story 10 — Start a decision model and read its result
**Depends on:** none

- Add `decide.py` and the `hostenv.HOSTS` rows of the headless commands: `claude -p` for Claude Code and `codex exec` for Codex. No other module names a host variable. The command starts as a supervised session of kind `decide` through the launch path of the other sessions, so `AP list`, `resume`, the recovery after a kill and the report know it.
- Define the job file `decisions/<id>/job.md` and the result `decisions/<id>/result.json`. The job holds the event kind, the bounded text of the event, the flow decision log, the commands the model may use and the result contract. The result holds `outcome` (`answered`, `fixed`, `asked`, `gave-up`), `summary` (one line, short) and `qid` for `asked`. Parse it strictly. Check the job file for a secret.
- Define the event kinds and their checks: `design-prompt`, `design-format`, `plan-prompt`, `run-failed`, `review-choice`, `ci-failed`, `merge-conflict`, `plan-change`. The check of an `answered` outcome is a closed prompt. The check of `fixed` is the real state (the run goes on, the CI passes, the merge works). The check of `asked` is an open queue question with a recommendation. A failed check counts as `gave-up`.
- Start the model in the folder of its story, with the rights of a ralphex agent. Allow two starts for one event (one retry with the same job), and a time limit for each. A start that fails, a missing result or a `gave-up` makes the driver add one critical question with fixed text, the ids and a recommendation to stop the story. A `done` or stopping flow starts no model (`flows.QUIET_STATES`).
- This story has no router: the model starts with the host default. Story 9 adds the routing. Nothing calls the module yet except its tests and a debug command `AP decide start --flow <flow> --event <kind> --text-file <file>`.
- **Done when:** a fake CLI as the decision model gives each outcome and the driver checks it against the state (an `answered` with an open prompt is `gave-up`), a missing result gets one retry and then the driver question, a start with no CLI gives the driver question, a kill of the model restarts it once from its job file with no commit and no fetch, the job holds no secret, and tests cover each case with the fence and `AUTOPILOT_LAUNCH_METHOD=popen`.

### Story 11 — Run the plan and the run of each story from the driver
**Depends on:** 4

- Add the story stages to the conductor: for each ready story, in parallel as the epic allows, the claim (label `driver`), `design worktree`, `plan` with the story description from the epic, `run` and the reviews of the runner. The conductor reads the sessions with the supervisor events and waits with no model.
- A planner prompt starts a decision model (event `plan-prompt`): it answers a trivial one (the `⏩` line and the log entry) and adds a critical one to the queue with a recommendation. A plan that changes the scope of the story is critical. The plan review choices (the reviewer pick and the findings question) follow the rules of the user in the flow decision log (the reviewer, the skip rule) with no model; with no rule they start the event `review-choice`. The conductor applies the code-review rule of a Codex limit (`skip-review`) with no model when the log holds it: the run starts again with no external review. With no rule, the failed run starts the event `run-failed`.
- A run that failed and that the supervisor cannot fix starts a decision model (event `run-failed`) that fixes it or asks. A fixed run resumes through the existing recovery path.
- The next ready story starts when a merge makes it ready (Story 12 calls this path). The `done` states of a flow start nothing.
- The conductor stays idempotent: each step reads the flow record first, so a kill and a restart run no plan or run twice.
- **Done when:** with a fake runner, a fake decision CLI and `driver_steps = on`, an epic with three stories (one depends on another) goes from the ready stories to the end of each run with no worker and no chat. The `plan-prompt` answered, asked and `gave-up` cases give the `⏩` line, the queue question and the driver question. A kill of the conductor restarts it at the same step with no second plan or run. `flow status` shows the `driver` claim, and with the key off nothing changes. The layout tests pass.

### Story 12 — Publish, wait for CI, merge and finish from the driver
**Depends on:** 11

- Add the end stages to the conductor: `AP publish` after a run, the CI wait (the lookup of `gh` or `glab` that `flow next` does now, moved to the conductor), `AP design merge`, the cleanup and the call of the next ready story. With no `gh` or `glab` the story goes on with no CI wait.
- Failed CI starts a decision model (event `ci-failed`): it fixes the cause in the story worktree, commits and publishes again, or asks. Two fix attempts, then a critical question. A merge conflict starts the event `merge-conflict` ("Flows, Workers and Conflicts" in `recovery.md`). A story that has no work left is `done`, `failed` or `blocked` as today.
- When every story is `done`, the conductor builds the pull request body of the epic from the epic text and the merged pull requests (no model) and runs `AP design publish`. The flow state becomes `done`, with the `FLOW done` line.
- **Done when:** with a fake `gh` and a fake decision CLI, a story passes publish, CI and merge with no worker, a failed CI gets a fix and a second publish or a queue question, a merge conflict starts its event, a repository with no `gh` merges with no CI wait, the last merge opens the epic pull request and the flow is `done`, a kill in each stage restarts with no second publish or merge, and tests cover each case.

### Story 13 — Add change requests
**Depends on:** 11

- Add `AP change add --flow <flow> [--step <id>] --text <text> | --text-file <file>`, `AP change list --flow <flow>` and `AP change show <id>`. The record (`changes.jsonl` of the flow, through `append_jsonl`, in `mirror.MIRRORED`) holds the id, the target (a story or the flow), the text, the state (`recorded`, `applying`, `applied`, `refused`), the task and the reason class. A text with a secret key name is refused. A missing `--text-file` gives one JSON error line.
- Apply a change at the next safe point of its target (the table in "Decisions of this design"): a running run is stopped after the current task, a decision model (event `plan-change`) revises the plan as `plan-revision.md` says (a new or a revised task, never delete finished work), the conductor commits the plan on the run branch with only its own paths (`worktree.staged_paths`, `worktree.without_runner`) and resumes from the first open task; a plan or design session gets the change as `revise` feedback at its next prompt or draft review; a story that did not start gets the change in its story text before `plan`; a merged story or a stopping flow refuses it. A change with no story id applies to every story that is not merged. Apply each change once: a restart of the conductor in the middle of an apply never applies it twice.
- Give the user update lines through `flow next`: recorded, applied (with the task) or refused (with the reason). The lines hold fixed text, the id, the story and a fixed reason class. The full reason goes to the flow log. Nothing goes through `wake.deliver` except fixed text and ids.
- Keep the change text for the routed brief of later starts (Story 9 reads it). With `driver_steps` off, `change add` refuses and names the manual path of "Mid-Run Requests" in `control.md`.
- **Done when:** with a fake runner and a fake decision CLI, a change for a running run stops after the task, adds a task, commits the plan and resumes at the first open task with no finished task deleted; a change for a plan session reaches the next prompt as `revise` feedback; a change for a queued story changes the description that `plan` gets; a change for a merged story is refused with its reason; a flow-wide change reaches every unmerged story; a kill in the middle of an apply applies the change once; the three update lines show with fixed text; a secret text and a missing file are refused; and tests cover each case.

### Story 9 — Route each decision model start with agrouter
**Depends on:** 10, 13

- Ask agrouter at every decision model start (`decide.py` calls `routing.py`). Drop the flow cache of Q25 (`routes.json`, `cached_route`). Keep a reuse only for the same job bytes of a retry, and only for a successful decision. Record the reason in the decision log of this epic. It supersedes Q25 of Story 16 of the earlier epic.
- Build the brief that agrouter rates from the real work. The driver composes it from the flow state: the event kind and its bounded text; the story section of the epic (read from the epic worktree or the saved copy of the accepted revision, because the base checkout has no epic file after `design start`), or the epic task for a design event; the stage and the step; what is done; and each change request of the story or the flow (Story 13). Keep the text bounded and check it for a secret as the brief is checked today. The job file stays as it is: the routed text is a second text for agrouter only. A repository with no router starts the model with the host default and no call.
- Choose the role and type by the event: role `decider`, type `plan` for `design-prompt`, `design-format`, `plan-prompt` and `plan-change`, type `run` for `run-failed`, `ci-failed` and `merge-conflict`, and type `review` for `review-choice`. `AP route-agent` stays for the diagnosis and for the SIMPLE worker.
- On an agrouter error, a timeout or no decision, start the model with the host default model and effort, and send one `⚠` update line with a fixed reason class through `wake.deliver` (fixed text, the flow id and the event kind, no repository text and no agrouter output). Add an entry to the flow log with the full reason. The command exits 0.
- Keep the model, effort and source of each start in the report (`report.md`, `report.py`): one row for each decision model start, with the source `agrouter`, `default` or `rule`.
- **Done when:** a fake agrouter is called once for each decision model start with no cache reuse across starts, the same job bytes of a retry reuse the decision and a changed brief gives a new call, the brief that agrouter receives holds the event, the story section and a change request, a failed, timed-out and undecided call each start the host default with one `⚠` line (fixed text) and a log entry, a repository with no router makes no call, the report lists model, effort and source of each start, and the layout tests pass.

### Story 15 — Run the SIMPLE flow from the driver
**Depends on:** 11, 12, 13

- Add the SIMPLE stages to the conductor, behind `driver_steps`: `flow kind --kind simple` and `flow start --kind simple` (also with `--plan <file>`) start the conductor, as for an epic. The stages are the plan (`AP plan` with the task, or the plan check of a given file), the plan review rules of the user, the explanation, the decide question, `AP place`, the run in the chosen place and `AP publish`. The flow ends at the publish, as the SIMPLE worker ends it today: no CI wait and no merge.
- The driver writes the explanation of the plan for the decide question with no model start, as `epicexplain.py` does for an epic: the goal, the task table, the files, the tests and the decisions made without the user. The decide question keeps its options (the two places, `Revise the plan`, `Stop here`) and its response time. `decide = 0` runs the plan right after the plan review, with no question.
- Reuse the events of the story stages: `plan-prompt` for a planner prompt, `review-choice`, `run-failed`, and `plan-change` for `Revise the plan` and for a change request (Story 13). The decision model runs in the folder of the flow (the checkout or the new worktree), with the rights of a ralphex agent.
- Keep the flags after `--` (the planning flags, the execution flags and `--worktree`) for the plan and the run, as today. The SIMPLE flow needs no runner gate: it uses only the plan mode and the run.
- With `driver_steps` off, the SIMPLE worker path stays as it is. Story 14 turns the key on and removes the SIMPLE worker.
- **Done when:** with a fake runner, a fake decision CLI, a fake `gh` and `driver_steps = on`, a SIMPLE flow from a task and one from a plan file go to the published pull request with no subagent and no chat; the decide question has the built-in explanation as its details file, and each option works (both places, `Revise the plan` once, `Stop here`); `decide = 0` runs with no question; a kill of the conductor in each stage restarts with no second plan, run or publish; a runner older than v1.7.0-windows.7 still runs a SIMPLE flow; with the key off nothing changes; and tests cover each case with the fence and `AUTOPILOT_LAUNCH_METHOD=popen`.

### Story 14 — Rewrite the orchestrator and the docs, and turn the driver on
**Depends on:** 4, 9, 11, 12, 13, 15

- Set `driver_steps` on by default. Epic and SIMPLE flows then have no design worker, no story worker, no final worker, no SIMPLE worker, no `WORKER NEEDED` and no worker restart. `flow recover` still reports a lost session and a dead conductor, and the watchdog restarts the conductor.
- Rewrite `orchestrator.md` (the chat only watches `flow next`, relays the queue questions, shows the update lines and takes the change requests; remove "The Handoff", "Restart a Worker" for an epic and "Route the Worker"; add the routing of the decision model and the change request flow), `worker.md` (remove the Story, Design, Final and SIMPLE worker parts and the hand-off text; remove the file when no text needs it), `hosts.md` (remove the subagent row; add the decision model rows for Claude Code, Codex and a host with no subagents), `control.md` ("Mid-Run Requests": a change request is the first answer for a change), `plan-revision.md`, `driver.md`, `report.md`, `reviews.md`, `response-times.md` and `SKILL.md`.
- Remove the worker mode and the template text of `autopilot-design` that only served the self-writing path. Keep the story format, the `design check` rules and the conversion of an svtlv design. Remove `agents/story-worker.md`. The inline mode text keeps one role of the chat: the watcher.
- **Done when:** no text of the skills or references tells a worker to run a story step, write the epic or relay a plan prompt for an epic flow, the layout tests and `python3 scripts/validate_plugins.py` pass, a fake-runner epic flow goes from a task to the final pull request and a fake-runner SIMPLE flow goes from a task to its pull request, each with no subagent and no chat, the same flow with a chat that never calls `flow next` still ends and takes each recommendation at its time, and `driver.md`, `hosts.md` and `orchestrator.md` name the change request flow and the decision model for Claude Code and Codex.

### Story 8 — Release Autopilot 2.2.0
**Depends on:** 1, 2, 3, 4, 5, 6, 7, 9, 10, 11, 12, 13, 14, 15

- Set the version 2.2.0 (open question 29) in both manifests, in the `metadata.version` of every autopilot skill and in the root `README.md` plugin table.
- Add "What Is New in 2.2.0" to `autopilot/README.md`: the driver runs the steps of an epic and of a SIMPLE flow, the decision model, the change requests, the ralphex design step, the epic gate for an old runner, `design_model`, the routing of each decision model start with its failure line, the removal of the story worker agent, and the four fixes. Add the upgrade notes: the chat contract changed, and each active flow ends before the upgrade (a flow that 2.1.0 started has no conductor record, so no conductor and no chat worker continues it; backlog item `20261212-autopilot-adopt-a-flow-from-2-1-0.md`). Document the install and invocation for both hosts.
- Check every acceptance criterion of `docs/backlog/20261207-autopilot-use-ralphex-design-step.md` against the merged stories, then delete that file and its README line.
- **Done when:** `python3 scripts/validate_plugins.py`, `claude plugin validate ./autopilot` and `python3 scripts/run_tests.py` pass with the new version, `docs/backlog/` holds no file of the five items of this epic, and `autopilot/README.md` names the new commands and the upgrade notes for both hosts.

## 7. Open questions, settled per story

The plan of each story settles the questions of its rows and records the answer. The defaults are proposals, not decisions.

| # | Story | Question | Proposed default |
|---|---|---|---|
| 1 | 1 | Which command shows the epic gate item before triage? | `flow kind` refuses it; `setup-check` lists it as "needed for an epic" |
| 2 | 1 | How does a test fake the runner version? | A test-only variable, as `AUTOPILOT_PLAN_REVIEW` does |
| 3 | 2 | Is the session kind `plan` with a `mode`, or a new kind? | `plan` with `mode` `design` and `design-review`. **Settled (plan `20261209-autopilot-story-2-start-the-design-sessions-of-the-runner.md`):** the kind stays `plan`; the new field `mode` is `design` or `design-review`, as `plan-review` has `mode: review`, so the supervisor, the resume, the recovery and the watchdog read the session at once |
| 4 | 2 | Does `design review` also run for a file that the user edited after a no? | Yes, only for an explicit file; the driver never runs it on its own. **Settled (plan `20261209-autopilot-story-2-start-the-design-sessions-of-the-runner.md`):** `design review FILE` runs for any existing file that the user names, also one edited after a no; it reads no approval record and the driver never starts it on its own |
| 5 | 3 | Which exact log lines of a design review reach the chat? | Read them from the ralphex source of tag v1.7.0-windows.8, and reuse the plan review lines. **Settled (plan `20261210-autopilot-story-3-read-the-prompts-and-the-result-of-the-design-session.md`):** from `plan_review_phase.go`, `plan_creation.go` and `main.go`. The round header `plan review round N`, `plan review findings:` and `Which findings should be applied?` stay as for a plan; the pick question is `Review the design before planning?`. The chat gets `design review skipped`, `design review found no issues`, `no findings selected, epic left unchanged`, `applying selected findings to the epic`, `design revised`, `max design review rounds (N) reached` and the warnings that name `design review`, `design revision`, `epic file` or `epic format`, as `Design review: ...`; only a session with a design mode reads them. `design creation completed in <t>, created <path>` and `design review completed in <t>` (only `--design-review`) are their own important events. `design epic written: <path>` gives the epic path before the review question; the result line confirms it. The supervisor answers `Start the first story now?` with `Stop here` |
| 6 | 3 | Does the draft question show the format problems that ralphex prints with a draft? | Yes, in the details file of the question. **Settled (plan `20261210-autopilot-story-3-read-the-prompts-and-the-result-of-the-design-session.md`):** yes. The lines after `design draft still has check problems:` go to `draft-problems.md` of the session; the draft prompt names it in `problems_file`, and `question add --session --prompt` takes it as the details file when `--details-file` is missing. The problems that ralphex sends back to its own session never reach the user |
| 7 | 4 | How does the conductor find the epic when the result line is missing? | Add a critical question of the driver; never guess a file. **Settled (plan `20261210-autopilot-story-4-let-the-driver-run-the-design-step.md`):** the conductor never guesses a file. A design session that ends `done` with no result line, no `epic_file` or a file that does not exist, or that ends `failed` or `stopped`, gets one critical question of the driver. Its text is fixed and holds ids only. The options are `Stop the flow` (recommended) and `Start the design again`; a new session then starts, and `conductor.json` keeps the old one in `superseded` |
| 8 | 5 | Is `design_model` an optional change of `AP config-changes` for a user config that lacks it? | Yes, as `plan_model` is |
| 9 | 6 | How does the parser tell agent text from a real runner failure? | A line after a line that the runner wrapped is agent text; the plan settles the rule from the real logs. **Settled (plan `20261209-fix-the-two-update-lines-of-the-runner-output.md`):** only the case-sensitive footer form `Failed: <date> <time> (<elapsed>) - <reason>` is a failure; a bare `failed:` line is agent text. A wrap rule (W = `COLUMNS - 22`, 58 for a pipe) would drop real `ERROR:` lines, so it joins only the reason of the router warning `availability unknown:`. An unwrapped agent line that starts with `ERROR:` stays a backlog item (`20261209-autopilot-agent-error-line-false-update.md`) |
| 10 | 7 | Does `AP extend` on a held prompt move the timer or refuse? | Move the timer of the queue question |
| 11 | 9 | What brief text goes to agrouter for each event kind? | The routed text of the story (the story section, the stage, what is done, the change requests), plus the event kind and its bounded text, so a late event rates the work that is left. **Settled (plan `20261211-autopilot-story-9-route-each-decision-model-start.md`):** the same blocks for every event: the event kind and ids; the event text cut to 2000 characters; the story section (the story `step_brief` cut to 3000, the flow task for an event with no story, the saved copy of the accepted epic when its file is gone); the stage and step; what is done; the change requests. At most 8000 characters, with no time and no random value, so the same state gives the same brief. A secret in the brief gives the fail class `secret`: no call |
| 12 | 9 | Which user changes enter the routed brief, and how long can it be? | The change requests that name the story or the flow since the story started, newest first, cut to a fixed size; the plan settles the size. **Settled (plan `20261211-autopilot-story-9-route-each-decision-model-start.md`):** each change whose view names the story, or names the flow (a flow change has a line for each story that is not merged). A flow event takes the flow changes. A refused change is left out. Newest first, the block cut to 1500 characters, each change cut to its share |
| 13 | 9 | Is the fallback line sent once for each start or once for each failure class? | Once for each decision model start, so a user who sees many lines knows agrouter stays down. **Settled (plan `20261211-autopilot-story-9-route-each-decision-model-start.md`):** once for each start, so a retry that fails again sends a second line. The fixed line holds the flow id, the event kind and one fail class: `timeout`, `error`, `no-decision`, `config` (a repository agrouter config that agrouter must not read: no call) or `secret` (a secret in the brief: no call) |
| 14 | 10 | What is the decision model? | A headless `claude -p` or `codex exec` that the driver starts through agrouter, not a subagent of the chat. The `HOSTS` row of the host names the command |
| 15 | 10 | How does the driver learn the result? | `decisions/<id>/result.json` with `outcome`, `summary` and `qid`; the driver checks the outcome against the real state, and a missing or wrong result is `gave-up` |
| 16 | 10 | How many starts for one event, and what then? | Two starts (one retry with the same job), then one critical question of the driver with fixed text and a recommendation to stop the story. The plan settles a limit of starts for each flow |
| 17 | 10 | Which rights does the decision model have? | The permission mode and the sandbox that the repository gives a ralphex agent, in the story worktree; no wider |
| 18 | 4 | Who writes the explanation of the epic for the design-review question? | The driver, with the compact built-in report and no model start. The user can ask the chat for `explain-summarize` after. **Settled (plan `20261210-autopilot-story-4-let-the-driver-run-the-design-step.md`):** the driver writes `<flow_dir>/epic-explain.md` with `epicexplain.py` and no model start: the goal in two sentences, a summary, the story table, the waves of `design check`, an ASCII graph with its **Note:**, the open questions per story and the decisions made without the user. A missing section of the epic gets a short fixed line. The design-review question names the file as its details file |
| 19 | 4 | How does the driver path stay off until the rewrite? | The key `driver_steps` of the autopilot config, off in Stories 4 to 13 and on in Story 14. **Settled (plan `20261210-autopilot-story-4-let-the-driver-run-the-design-step.md`):** `timing.driver_steps()` reads the top-level key `driver_steps` of the autopilot config (`~/.config/autopilot/config` or `AUTOPILOT_CONFIG`, then `<repo>/.autopilot/config`, which wins). Only `on` turns it on; a missing key or any other value is off. The config template has no line for it until Story 14. With the key off, `flowcmd` starts no conductor and the watchdog pass reads only flows that have a `conductor.json`, so the 2.1.0 worker path stays the same |
| 20 | 11 | Is the conductor a new process or a part of the supervisor? | One detached conductor process for each flow, started by `design start` and by the flow start, restarted by the watchdog; each step is idempotent from the flow record. **Partly settled (plan `20261210-autopilot-story-4-let-the-driver-run-the-design-step.md`):** one detached process for each flow (`AP flow conduct`). `flow kind` and `flow start --kind complex` write its record `conductor.json` and start it through `conductlaunch` when `driver_steps = on`. The watchdog (`conductwatch`) starts a lost one again from the record. `design start` is a step of the conductor; it does not start the conductor. Story 11 adds the story stages. **Settled (plan `20261210-autopilot-story-11-run-the-plan-and-the-run-of-each-story.md`):** no new process. After `design start` the same conductor goes on with the step `stories` (`conductstory.py`), and `conductor.json` gets the map `stories` (a story record for each story). The conductor holds one claim `driver` with no step: the stage is `plan` while a story plans and no story runs, else `run`. End rule: a `done` or `stopped` record never starts again, so the record stays `waiting` while a story is not `done`, `failed` or `blocked` in `flow.json` (a story in stage `ran` waits for the merge of Story 12, a queued story for its dependency). The process stays alive and polls, so the "next ready story" path of Story 12 runs in it; a killed conductor in the state `waiting` is still `pending` for the watchdog |
| 21 | 11 | Where are the rules of the user (the reviewer, the skip of a code review) kept? | In the decision log of the flow. Every job holds them, and the conductor applies the code-review rule with no model. **Settled (plan `20261210-autopilot-story-11-run-the-plan-and-the-run-of-each-story.md`):** a rule is an entry of `decisions.jsonl` of the flow with `by user` and a text that starts with `rule:`: `rule: skip-review`, `rule: skip-plan-review` (each with `on` or `off`) and `rule: reviewer claude\|codex`. The orchestrator writes it with `AP log --flow F --kind decision --by user --text "rule: ..."` (no new CLI choice). The newest entry of a name wins; an unknown name or argument is no rule. The conductor reads the rules with no model (`conductrules.py`): the plan review prompts of a story plan and the run that failed on a Codex limit in the external review. Every job still lists all entries of the user |
| 22 | 12 | How many parallel stories and how many CI fix attempts? | The parallel limit of 2.1.0; two decision model starts for failed CI, then a critical question. **Settled (plan `20261210-autopilot-story-12-publish-wait-for-ci-merge-and-finish-from-the-driver.md`):** the parallel limit stays `design.MAX_ACTIVE = 3`. A story that waits for CI stays `running` and keeps its slot. One fix attempt is one decision (event `ci-failed`); the second start of `decide` for a lost result does not count. After two attempts the conductor asks one critical driver question (`Stop the flow`, recommended, or `Try again`), and `Try again` starts a new cycle of two. The event `merge-conflict` has the same limit. The flow budget `MAX_FLOW_STARTS` (30) still ends all starts |
| 23 | 13 | How does a change reach a running run? | `stop --after-task`, a decision model revises the plan, its own commit of the plan on the run branch, then `resume` with the same flags. The plan checks that the resume has the same inputs. **Settled (plan `20261210-autopilot-story-13-add-change-requests.md`):** as proposed (`changerun.py`, `changeresume.py`). One batch takes all open changes of the story: one `stop --after-task`, then for each change one decision (event `plan-change`), a check of the plan against its old copy and one commit of the plan path only, then one `AP resume`. The same-inputs check: the plan path, the folder and the flags of the stopped run must equal the run of the story, and the executor and its command must equal the configs of now. The conductor makes no fetch, pull, rebase or merge. The plan content and HEAD change on purpose. This costs no session resume, because a stop after a task leaves no interrupted step. Ticked work with no commit refuses the change (`uncommitted`), and each other failed resume is `resume-failed`. A plan that is ready with no run gets the same decision, check and commit, with no stop and no resume |
| 24 | 13 | What happens to a change for a story that is merged? | Refused with the reason `story merged`. The user may ask for a new change of the flow. **Settled (plan `20261210-autopilot-story-13-add-change-requests.md`):** refused with the reason class `story-merged`. A change for the flow with no unmerged story gets the same class. A story whose run ended, or that merges now, refuses with `run-finished`. The user may ask for a new change |
| 25 | 13 | Where does a change for a story that did not start go? | Into the story text that `plan` gets (a block "Changes asked by the user"). The epic file stays as accepted. **Settled (plan `20261210-autopilot-story-13-add-change-requests.md`):** as proposed. The line "Changes asked by the user: (c1) ..." goes into the text that the runner of `plan` gets (`changes.story_block`, at most 4500 characters). It holds each change that the story applied, so a new plan of the story gets them again. The epic file stays as accepted |
| 26 | 13 | Which prompt of a plan or design session gets a change? | The next draft review gets it as `revise` feedback; a question prompt gets it in the job of its decision model; a session at no prompt waits for the next one. **Settled (plan `20261210-autopilot-story-13-add-change-requests.md`):** a draft that the user was not asked about gets the answer `revise` with the changes, in place of the question to the user. A question prompt gets the changes as context in the job of its decision model, and they stay open for the next draft. A session at no prompt, or a draft that the user was asked about, waits. If the user accepts that draft, the change goes on to the plan or the run. The design session gets the changes of the flow in the same way. A change counts as applied when the session log has the receipt of the answer |
| 27 | 15 | What happens to the SIMPLE flow? | **Settled (user, 2026-12-10, revision 4):** it moves to the driver in this epic (Story 15). No backlog item |
| 28 | 14 | What replaces `WORKER NEEDED` and the worker restart for an epic? | Nothing for the worker: `flow recover` reports a lost session and a dead conductor, and the watchdog restarts the conductor. **Settled (plan `20261211-autopilot-story-14-rewrite-the-orchestrator-and-the-docs-and-turn-the-driver-on.md`):** as proposed, also for a SIMPLE flow. `flow recover` gives no worker item for a flow of the conductor: it reports a lost session and a dead conductor (its `why` text). The watchdog (`conductwatch`) restarts the conductor. The chat starts no worker and only watches `flow next`. A `flow recover` action that restarts the conductor stays in the backlog item `20261210-autopilot-recover-lost-conductor.md` |
| 30 | 15 | Who writes the plan explanation for the decide question? | The driver, with a compact built-in report and no model start, as Q18 for the epic. The user can ask the chat for `explain-summarize` after. **Settled (plan `20261211-autopilot-story-15-run-the-simple-flow-from-the-driver.md`):** as proposed. `simpleexplain.py` writes `<flow folder>/plan-explain-<n>.md` with no model start, one numbered file for each round of `Revise the plan`. The decide question names it as its details file |
| 31 | 15 | Does a SIMPLE flow wait for CI after the publish? | No, as today: it ends at the publish. A later item can add the CI wait of Story 12. **Settled (plan `20261211-autopilot-story-15-run-the-simple-flow-from-the-driver.md`):** as proposed. The flow is `done` after `AP publish`, also with a push only or with no request tool. There is no CI wait and no merge |
| 29 | 8 | Which version does the release get? | 2.2.0, decided by the user at 11:22 (revision 3 proposed 3.0.0 because the worker model changes; the user keeps the version of the epic as before). **Settled (plan `20261212-autopilot-story-8-release-autopilot-2-2-0.md`):** 2.2.0, as decided by the user. |

## 8. Decision log

| Decision | Alternatives considered | Why | Decided by |
|---|---|---|---|
| Use `ralphex --design` and `--design-review` in place of the design worker | Keep the worker; use both | The owner asked for it; it gives `design_model`, one session, a safe restart and a review by the other model | user |
| No fallback for an older runner: an epic needs v1.7.0-windows.7 or newer, and the gate reports it | Keep the old worker as a fallback | The user wants one epic path. The SIMPLE path keeps working | user |
| Add four small backlog items of the same code to the epic | Leave them in the backlog | The code is the same; the user accepted the list | user |
| `design_model` is routed (`:`) in the repository config, and the setup offers it as `plan_model` | Leave it unset | The user set it in commit `acfa25d` and in the user config | user |
| A retry reuses a route only for the same job bytes and the same brief, and only a route that agrouter decided. A repository with no router has the source `rule`: the host default, no call and no line. The cache is also gone for `AP route-agent` (output and log line lose `cached`) | Reuse any route of a decision; keep the cache for `AP route-agent`; send the line for a `rule` start | A failed or default route must ask agrouter again, and a changed brief must get a new route. A cache for `route-agent` would hide a user change from the orchestrator in the same way. A repository with no router chose that, so a line would be noise | agent |
| Release in a last story (the version number is reopened by revision 3, open question 29) | A separate release epic | A feature release; the version change is small | user |
| Ask agrouter at every start, with no flow cache (supersedes Q25 of Story 16 of the earlier epic) | Keep the cache for each host, role and type; ask only at a story start | The user wants the model to follow the work: a user change during the flow makes a start weaker or stronger. A cache hid every later change | user |
| Rate the real work: the event, the story section, the stage, what is done and the change requests | Rate the job text as it is | The job holds almost no story text, and the epic file is gone from the base checkout where agrouter runs | user |
| On an agrouter error, a timeout or no decision: start the host default and send one `⚠` line plus a log entry | Stay silent; stop the flow | The flow must not stop, and the user must know that the default model runs | user |
| The driver runs every step that needs no judgment, for the design step and for each story. No resident worker | Keep a worker for the stories; keep the workers for plan and design | The user decided (11:11, option 2): "following this logic we don't need subagents also for plan and design". A worker that only repeats driver commands costs a model and a context | user |
| A decision model runs at an event that needs judgment. It answers or fixes the problem, or asks the user through the orchestrator as for tasks and reviews | A subagent of the chat for each event | The same user decision: on any question or failure the driver returns to a model, and the model decides whether it can answer itself | user |
| The user can ask the orchestrator for a change, and the driver notifies the current run | No change during a run; a manual stop and edit | The user decided: the other way must also be supported. Ralphex takes no text mid-task, so the driver applies the change at a safe point (stop after the task, revise the plan, resume) | user |
| The decision model is a headless `claude -p` or `codex exec` that the driver starts, not a subagent of the chat | A subagent of the chat; an API call of the driver | It works with no chat, on a host with no subagents and on Codex, and agrouter can route each start | agent |
| The driver path stays behind the key `driver_steps` until Story 14 | Turn it on in Story 4 | Each story ships alone, and the orchestrator text of 2.1.0 works until the rewrite | agent |
| Story 4 is "the driver runs the design step", and Story 9 routes each decision model start | Keep Story 4 as the design worker and Story 9 as the worker routing | Revision 3 removes the design and story workers; the routing now follows the decision model starts | user |
| New stories 10 to 14 split by concern: the decision model, the plan and run stages, the publish and merge stages, the change requests, the docs and the switch | One large pipeline story | Each story is one plan in size and keeps the work separate | agent |
| Release Autopilot 2.2.0 (open question 29) | 3.0.0, proposed in revision 3 | The user keeps the version of the epic as before (answer to the revision 3 question, 11:22) | user |
| A design session is a plan-kind session with a `mode` | A new session kind | Every part of the driver that reads a plan session then works at once | agent |
| Commands `design create` and `design review` | `design write`, a new top-level command | They sit with the other `design` commands and name what they start | agent |
| Always answer `Stop here` to `Start the first story now?` | Take the first option; ask the user | Autopilot keeps the stories, the worktrees and the merges | agent |
| Story 9 needs Story 10 and Story 13 (the routed brief holds the change requests); Story 8 needs every story | Run Story 9 first | The routing reads the decision model start and the change records | agent |
| Stories 6 and 7 combine two items each | One story for each item | The items touch the same files and are small | agent |
| Story 8 removes the main backlog item | Story 4 removes it | Only the last story shows that every criterion is done | agent |
| `review-choice` serves only the plan review prompts; a run that failed on a Codex limit in the external review with no `skip-review` rule starts `run-failed` (Story 11) | `review-choice` for the limit too, as Story 11 first said | The event needs a prompt (its check is `prompt_closed`), and the failed run has none; the `run-failed` job holds the rules of the user | agent |
| One batch for each story applies its open changes: one stop and one resume of the run, and one decision and one commit for each change (Story 13) | A stop and a resume for each change; one decision for all changes | The run stops once, and each change still gets its own result, task and reason. A refused change leaves the other ones in the plan | agent |
| The SIMPLE flow moves to the driver in this epic, as Story 15 before Story 14 | Keep its worker and record a backlog item; add it to Story 14 | One rewrite of the docs for both flows, no subagent left, and the same live view later. A new story, because Story 14 is already large and the move is new driver code | user |
| One CI fix attempt is one decision, and a story keeps its slot while its CI runs (Story 12) | Count each start of a decision model; free the slot during the CI wait | A lost result is a fault of the start, not of the fix. A failed check sends the story back to work, so a free slot could put more than three stories at work | agent |
| The conductor keeps a SIMPLE flow as one virtual story (`simple`) in `conductor.json`; a given plan file gets the plan check only; a run that did not end `done` is not published (Story 15) | An entry in the `steps` of `flow.json`; a plan session or a plan review for a given file; a draft request for a failed run | The story code of an epic serves both flows, and `flow.json` keeps its form. The SIMPLE worker also checks a given file only. A failed run goes to `run-failed` or to the user, and a backlog item records the draft | agent |
| `driver_steps` is on when the key is missing; only the value `off` turns it off, and only the tests of the old worker code use it (Story 14) | Remove the key and the worker code in Story 14; keep the key off by default | Story 14 changes the default and the texts only, so the large removal of the worker code is a separate item (`20261211-autopilot-remove-the-worker-path-code.md`). Only `timing.py` and `AGENTS.md` name `off`, so the guard test covers every skill and reference | agent |
| `design start` keeps its refusal of a repository with no `gh` or `glab` when the driver runs the epic (Story 14) | Start the epic with no pull request and no CI wait | The epic needs the request tool at its start; the path with no tool runs only when the tool goes away later. `driver.md` says so, and `20261210-autopilot-design-start-needs-gh.md` keeps the decision for the user | agent |
