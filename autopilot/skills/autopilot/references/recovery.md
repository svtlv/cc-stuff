# Self-Recovery

When a session ends `failed` or `lost`, do not stop at reporting. Diagnose,
fix what is safe to fix, log it, and start again. Ask the user only for what
cannot be done without them (credentials, logins, choices that lose work).

```
failed ─► classify ─► known fix? ──yes──► apply ─► log ─► start again (same flow) ─┐
                         │                                                          │
                         no ─► diagnose (subagent or inline) ─► safe fix? ─yes─► ───┤
                                                   │                                │
                                                   no ─► stop: report + what is needed
        ◄──────────────── up to 3 recovery rounds per flow ─────────────────────────┘
```
**Note:** the driver already retries crashes, and the runner and driver wait out rate limits on their own (`limits.md`); a limited run is never a failure to recover from, and neither is a router fallback. This
playbook starts where the driver gives up: fatal errors, the restart limit,
or the same error three times.

Every question of this playbook is timed (`recovery` or `limit`), unless
the table says that only the user can fix it. Show it as plain text with a
push notification, as the last part of the message, and end the turn
("Showing a Question" in `hosts.md`). Never use a blocking dialog. Nothing
follows the question.

## After a Kill

A kill (a closed terminal, a reboot, a power loss) can stop a driver
command in the middle of its work. Run the same command again, with the
same arguments. It reads its journal and continues at the first open step.
It does not repeat a push, a pull request, a merge or an answer that is
already done (`resumed: true` in its output).

Do not remove an `ops/` file by hand. The file records the steps that are
done; without it, the next run cannot tell which steps to skip.

A pending recovery is an open journal: a `.json` file in an `ops/` folder
of the state folder (`state_dir` in `AP doctor --json`): `flows/<flow>/ops/`,
`sessions/<id>/ops/` or `ops/`. The file name tells the operation (see
"Kill Safety" in `driver.md`). When the driver has a `flow recover`
command, use it to find and finish the pending operations of a flow.

## A Lost State Folder

The driver keeps a copy of each flow and session record in
`<git common dir>/autopilot-mirror/` ("The State Mirror" in `driver.md`).
Run any command of the flow from the repository (`AP flow status`,
`AP flow next`, a worker command). When `flow.json` or `session.json` is
missing, the command restores it first, with the other lost records. A
flow brings its sessions too. `flow status`, `flow next`, `report` and
`design merge` also restore a session folder that is lost alone.

`AP flow list` does not show a flow whose folder is deleted. When you do not
know the flow ID, read the folder names in
`<git common dir>/autopilot-mirror/flows/`.

- A restore adds only the missing files, and a log that is shorter than
  its copy. It never replaces a file that is there.
- It logs one `recovery` decision. `flow next` posts it as one update line.
- Do not copy or delete files in the mirror by hand.

A live run needs no command: its supervisor restores the records itself and
posts one update line ("A Loss Under a Live Run" in `driver.md`). When the
mirror is lost too, the supervisor writes its session records from memory.
The line then says when the flow record is lost.

## A Lost State Folder and Mirror

When the state folder and the mirror are both gone, the Git branches still
hold the flow. Run this in the repository:

```
AP flow rebuild --flow ID [--epic epic/<slug>] [--base B]
```

```
mirror ──yes──► restore it, stop
   │ no
   ▼
epic/<slug> ──► design ──► flow.json ──► one state for each story
```
**Note:** the command uses the mirror when it can. Else it reads the epic
branch, its design and the story branches.

When you do not know the flow ID, read the owner mark of the epic branch:
`git config branch.epic/<slug>.autopilotflow`.

| What | Where it comes from |
|---|---|
| epic branch | the owner mark of the flow, else `--epic` |
| base branch | `--base`, else the branch of the main checkout |
| design | the file in `docs/designs/` with the slug of the branch that the epic changes |
| story `done` | a `Merge story N:` commit of the epic |
| story `running` | a story branch with a plan that has ticked boxes |
| story `planning` | a story branch with no ticked box |
| story `queued` | no story branch |

- It reuses the epic and story worktrees and sets the owner marks. It makes
  only the epic worktree when that one is gone.
- The accepted design is now the committed one. It holds the story table, so
  it differs from the first approved revision.
- It logs one `recovery` decision. `flow next` posts it as one update line.
- Claims, questions and runner sessions do not come back. Claim a new worker
  for each story that is not done. Before `design merge`, run and publish the
  story again: the runner skips the ticked tasks.
- A `running` story takes no `design worktree`. Its new worker claims `run`
  and starts `AP run --plan <plan> --flow <flow> --step <id>` in the story
  worktree. With no worktree, first run `design step <id> --state failed`,
  then `--state queued`, then `design worktree <id>`.
- A SIMPLE flow has no epic branch. Start a new flow for it.

## Known Problems

| Signal in `last_error` / `recent_errors` | Fix | Safe without asking |
|---|---|---|
| `uncommitted changes` / `cannot create branch` | Start again with `--new-worktree` (the new folder ignores the uncommitted files here). Never stash or discard the user's changes. | yes |
| `worktree already exists` | Check that no session runs it (`AP list`). Then check for pending recovery (an open journal in an `ops/` folder, see "After a Kill"). When a journal is pending, run the same command again and make no change in the worktree: a change can break a pending step. Only when no journal is pending, keep the worktree: when `git -C <worktree> status --porcelain` shows changes, commit them inside it (`git -C <path> add -A && git -C <path> commit -m "wip: autopilot recovery"`). Then start the same run again with `-- --worktree`. The driver sees the branch already holds the plan and continues inside that worktree without `--worktree`, so ticked tasks stay ticked. Never remove the worktree to let the runner recreate it: it would copy the unticked source plan over the branch's progress and redo finished tasks. | yes |
| `holds an unfinished run with other params` / `holds an unfinished run of this plan` | An earlier run of the same command stopped. Run that earlier command again with its old arguments (`params` in the named `ops/` file). Then start the new one. Do not remove the file. | yes |
| `cannot be read: it is kept for a manual check` | Show the named `ops/` file to the user. Do not remove or edit it without asking. | no |
| `of a stopped <kind> still runs` | A child (`git worktree add`, `gh pr create`) of a killed run still works. Wait until that pid ends, then run the same command again. | yes |
| `cannot look up the open pull request` | Check the network and `gh auth status` or `glab auth status`. Then run the same command again: a publish continues after its push. | yes |
| `restarting would lose the progress on the run branch` | `use_worktree = true` is set in a runner config, so the driver cannot resume the branch safely. Ask before changing config: set `use_worktree = false` in `.ralphex/config` (or remove it), then start again with `-- --worktree`. | no |
| `unfinished git operation` (merge, rebase) | Show `git status`. Never abort another person's merge or rebase. | no |
| `not a git repository` / `repository root` | `cd` to `git rev-parse --show-toplevel` and start again. | yes |
| `plan file ... not found` (plan moved to `completed/`) | Look in `<plans_dir>/completed/`. When every task is checked, the run is done: go to the report. | yes |
| `spec_problems` in `doctor`, or Codex rejecting a model (`model ... not found/supported`) under the Codex executor | Phase specs name the other executor's models (often inherited globally). Start again with `-- --plan-model=: --task-model=: --review-model=:` for this run, log it, and recommend the permanent fix in `.ralphex/config` ("Recipe: Codex Executor"). | yes (run flags only) |
| `codex` too old, or `codex login status` not logged in | Needs the user: show the upgrade or login command. A custom `model_provider` skips this check. | no |
| Codex missing or logged out during the external review | Handled by the driver: it restarts the run without the review (`review-skipped`). Report it; offer `codex login` or `external_review_tool = none` for later. | yes (automatic) |
| `unknown flag` / `unknown option` | Remove the offending flag from the extra arguments or the config line it came from; start again. | yes |
| `agrouter: ... config` / exit 2 from the router | `AP config-show` the router configs, fix the key named in the error per `config-recipes.md`. | yes, except the API key |
| `router-fallback` with code `request_too_long` | Not a failure: the run continues on the CLI defaults. Recommend the long-context keys (setup `reconfigure`, property 8) and apply them between tasks, after a `task-done` line ("Router Fallback: request_too_long" in `limits.md`). TypeSafe only. | yes (between tasks) |
| `authentication`, `invalid api key`, classifier `401` | The classifier key is wrong or missing; only the user can fix it (`autopilot-setup key`). To keep going meanwhile, bypass the router for this run only: start again with `-- --claude-command=claude "--claude-args=--dangerously-skip-permissions --output-format stream-json --verbose" --task-model=opus:medium --review-model=opus:medium --external-review-tool=none`. Log it as a critical decision and say so in the report. | bypass yes, key no |
| Claude missing or logged out during planning or execution | The driver restarts with Codex when usable and already configured for execution, keeping completed steps. Otherwise fix the reported fallback blocker through setup, or ask for `claude auth login`. See `reviews.md`. | yes (compatible fallback); login needs user |
| The runner's plan review fails, times out or trips its read-only guard (`⚠ Plan review:`) | Ralphex ends the review and keeps the plan; planning goes on. Post the line. After a guard warning, check `git status` for files the reviewer changed and tell the user. Offer `AP plan-review <plan>` for one more try. | yes |
| `Not logged in` for the only usable executor | Needs the user to log in. Stop and say which CLI. | no |
| `the worktree ... is gone` | Something removed the worktree of the run. Find out what did it. Committed work is on the branch: make the worktree again (`git worktree prune`, `git worktree add <path> <branch>`), then start the same `run` with the same `--flow`. Uncommitted work of the removed folder is lost: say so. | yes |
| `the state folder of the session cannot be written again` | Check the disk space and the rights of the state folder. Then run `AP resume <session>`. | no |
| Category `limit` (reset far away) | Decide per "Long Limits" in `limits.md`: continue on the other executor, skip the limited external review, or wait for the reset. | yes, with the `limit` response time |
| `lost` (supervisor died) | Start the same `run` again with the same flags; the runner resumes at the first unchecked task (a worktree run continues in its worktree, as above). | yes |
| Same task fails 3× (validation/tests fail) | Diagnose (below). | per fix |

## Diagnosing Unknown Failures

1. Read the last 120 lines of the session `log`, the failing task in the
   plan, and `git log --oneline -5` / `git status` on the run's branch.
2. When the host has subagents, give one read-only subagent the log path,
   plan path, error lines and branch, and ask for the root cause and the
   smallest fix. Otherwise do it inline.
3. Decide:

| Root cause | Action |
|---|---|
| Environment: missing tool, dependency, service, generated file | Install/generate it when it is a normal project step (package install, codegen) and start again. |
| The plan is wrong or impossible (task contradicts the code) | Edit the plan: reword the task, split it, or mark it blocked with a note. Commit the plan change on the run's branch. |
| A bug the runner keeps failing to fix | Fix it directly with the smallest change, run the validation commands from the plan, commit on the run's branch with a message starting `fix(autopilot):`. |
| Test failing for reasons unrelated to the change | Check it on the base branch in a temporary worktree (`git worktree add <tmp> <base>`, run the test, `git worktree remove <tmp>`). Failing there too means it is pre-existing: note it in the plan's task as a known failure, commit, start again. Passing there means the change broke it: treat it as a bug. |

Make fixes only while no session runs. Then start the run again with the
same `--flow`.

## Checking What Survives the End of a Chat

When a supervisor disappears while its chat ends (a `lost` session with no
`stopped` or `failed` event), check what the host ends. The check starts
three dummy processes, so it costs no run.

1. Run `AP probe host-lifetime`. It starts the dummies `inherited` (host
   variables kept), `clean` (clean environment) and `job` (the user job, as
   the supervisor starts) and prints their pids.
2. End the Orca chat through a profile switch.
3. Run `AP probe host-lifetime --report`. Read which dummies `survived`.
4. Run `AP probe host-lifetime --stop`, so no dummy stays.

| Dummies that survived | Reading |
|---|---|
| `clean` and `job`, not `inherited` | The host ends processes by their session variables. The clean environment is enough. |
| `job` only | The host ends the processes that the chat started. Only the user job survives. |
| none | The host ends every process of the chat, also a user job. Look at the host settings. |
| all | The host is not the cause. Look at machine sleep and at `lost` sessions with another cause. |

The probe is a check and blocks no code: no command reads its result. Write
the result in the backlog item `20261202-autopilot-supervisor-dies-with-chat.md`.
A `pid reused` or `identity unknown` line means the probe could not confirm
the process: it never signals such a pid.

## Guardrails

- At most **3 recovery rounds** per flow. After that, stop and report.
- Never: `git reset --hard`, `git clean`, `git push --force`, deleting
  branches with unmerged commits, discarding or stashing the user's
  uncommitted work, editing the user's global configs without saying so,
  writing secrets.
- Work only on the run's branch or worktree. Never commit fixes to the
  default branch.
- Every recovery step is logged before the restart:

```
AP log <session> --kind recovery --text "<what was done>" --reason "<error and why this fix>"
AP log <session> --kind fix --text "<commit sha: what changed>" --reason "<root cause>"
```

- Tell the user in one or two lines what failed, what was done, and that the
  run is starting again.

## Flows, Workers and Conflicts

In a flow with workers (`orchestrator.md`), the worker of a stage does the
recovery of its own session with this playbook. The orchestrator recovers
the workers themselves:

| Problem | Action |
|---|---|
| A worker subagent ends without its JSON summary | Read `AP flow status --flow <flow>`. Start a new worker with a new label and a resume brief ("Restart a Worker" in `orchestrator.md`). |
| `flow next` reports `LOST session` | The supervisor exited. The new worker runs `AP resume <session>` for a run (the story stays on the session), or starts the plan again with the same `--flow` and `--step`. |
| `flow next` reports `NO WORKER` or `QUIET WORKER` | The worker stopped renewing its lease. Start a new worker with a new label; its claim marks the old one `lost`. |
| 3 restarts of one stage and story (`restarts` in `flow status`) | Start no new worker. Ask a `recovery` question through the queue ("Showing a Question" in `hosts.md`): retry once more, mark the story failed (`design step <id> --state failed`), or stop the flow (`flow stop`). |
| `design merge` returns `merged: false` with `conflicts` | The story and the stories that need it are `blocked`. The story worker merges `epic/<slug>` into the story branch in its worktree, resolves the files, runs the tests, commits, publishes again (`publish <session> --step <id>`) and runs `design merge` again from the epic worktree. |
| A conflict the worker cannot resolve safely | The worker asks a `recovery` question with the conflicting files in a details file. Never take one side of a conflict without a check. |
| A failed story | Its dependents are `blocked`. A retry queues it again (`design step <id> --state queued`), which also frees them. |

The 3 recovery rounds count per session, and the 3 worker restarts count
per stage and story. Log each restart on the flow: `AP log --flow <flow>
--kind recovery --text "<what>" --reason "<why>"`.
