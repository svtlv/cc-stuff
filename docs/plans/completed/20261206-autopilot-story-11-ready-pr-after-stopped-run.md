# Open a ready pull request when a stopped run finished (Story 11)

## Overview

`publish` now opens a draft for every session that is not `done`. This story makes the facts decide, as the epic asks (Story 11 of `docs/designs/completed/20261206-autopilot-limit-recovery.md`).

A session that is `stopped` gets a ready pull request when three things hold:

- the plan has no open box;
- every task has its commit, and no tracked file in the run folder is changed;
- the review phase finished or was skipped.

Otherwise `publish` opens a draft and says why, in the pull request body and in the command output. `--draft` still forces a draft. A `done` session stays ready, as before. A session that is `failed` or `running` stays a draft, with the reason "the run is failed" or "the run is running".

Known limit: `design merge` still refuses a story whose last run is `stopped`. `epicmerge.check_run` (`epicmerge.py:55`) needs the last run status `done`, and it needs `published_status == 'done'`. `publish` records `published_status` `stopped` for such a story. So a ready story pull request from a stopped run is not yet mergeable with `design merge`. Task 4 records this as a backlog item. This story does not change the merge.

How the driver knows that the reviews finished. The `finalize` section exists only when the runner config has `finalize_enabled = true`, so it is not the main signal. The reviews count as finished when ONE of these holds in the current run:

- (a) a `section` event with phase `finalizing`;
- (b) the runner archived the plan: the plan is in `<plans dir>/completed/` of the run folder (the runner moves and commits it only after all phases). Only the run folder counts: a stale `completed/<name>` in the source checkout from an older run must not set this signal;
- (c) after the last `--- section ---` header in `output.log`, the runner printed the whole line `all phases completed successfully` (compared after `clean_line`, not as a substring). Checked in the real `output.log` of two finished runs (for example `[26-12-06 13:23:45] all phases completed successfully`, after the header `--- codex iteration 1 ---`) and in the `ralphex.windows` binary, which holds the string. Task 1 adds a fixture with this exact line.

The reviews count as skipped when the runner argv holds `--tasks-only` or `-t` (checked: `ralphex.windows --help` lists `-t, --tasks-only`, "run only task phase, skip all reviews"). A `review-skipped` event alone does not finish the review phase: the Claude review after it must also end.

```
publish (status stopped)
  plan not found (also in completed/) -> draft: "plan not found"
  plan has open box -> draft: "N open boxes (Task X, ...)"
  ticked task with no commit -> draft: "uncommitted work: Task X (files)"
  tracked file changed in run folder -> draft: "uncommitted changes: a, b, c (+N more)"
  reviews not finished and not skipped -> draft: "the reviews did not finish (stopped in <phase>)"
  all clear -> ready pull request
--draft -> draft: "--draft was set"
```

Note: each failed check adds one reason. No reason gives a ready pull request. Any reason gives a draft with all reasons listed. Untracked files alone are not a reason.

## Context

- Files involved:
  - `autopilot/skills/autopilot/scripts/autopilot_driver/publish.py` (the line `draft = args.draft or st.get('status') != 'done'`, `push_run`, `find_pr`, `create`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/uncommitted.py` (`locate_plan`, `BOX_RE`, `finished_tasks`, `changed_files`, `uncommitted_work`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/layout.py` (`plans_dir`: the plans folder, so `completed/` follows a custom `plans_dir`)
  - `autopilot/skills/autopilot/scripts/autopilot_driver/cli.py` (`--draft` help text)
  - `autopilot/skills/autopilot/references/driver.md` (publish row), `references/worker.md` (publish step), `references/report.md` (pull request line), `autopilot/README.md` (Run finished row)
  - `tests/test_autopilot.py` (the publish test class around `session()`, `work()`, `publish()`), `tests/test_autopilot_steps.py` (story publish with the fake `gh`)
  - `docs/backlog/20261203-autopilot-ready-pr-after-stopped-run.md` and its lines in `docs/backlog/README.md` (delete)
- Related patterns: `finished_tasks`, `changed_files` and `uncommitted_work` (Story 10) for the commit checks. Session facts come from `state.json` (`status`, `phase`), `events.jsonl` (`section` events, read with `watch.current_run`), `output.log` and `session.json` (`argv`). The test fixture writes `session.json` and `state.json` by hand.
- Dependencies: Story 2 (journaled `publish`) and Story 10 (task commit rules) are merged. No new module, so the Code Layout in `driver.md` needs no change. Python 3.9 compatible, standard library only.

## Development Approach

- **Testing approach**: Regular (code first, then tests)
- Complete each task fully before moving to the next
- **CRITICAL: every task MUST include new/updated tests**
- **CRITICAL: all tests must pass before starting next task**
- CI runs on Windows, Linux and macOS, with no Claude or Codex login on the machine. A new test uses no POSIX-only path, shell script or signal. It uses the existing fake `gh` helpers of the test files. It reads and writes text with `encoding='utf-8'`.
- Hard rules from the user:
  - Tests and smoke tests never write, change or delete the live state folder `/Users/svtlv/.local/state/autopilot`, `$AUTOPILOT_STATE_DIR`, a plan file or another worktree.
  - A manual smoke test uses its own fresh `mktemp -d` path in a NEW variable name (for example `TMP_STATE`) inside one shell call. Never run `rm` on a variable that the runner set.
  - Write nothing in the master checkout `/Users/svtlv/Projects/cc-stuff`.
  - Autopilot must not depend on Orca.

## Implementation Steps

### Task 1: Read the facts that decide the pull request

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/uncommitted.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/publish.py`
- Modify: `tests/test_autopilot.py` (the `Publish` class, with `session()` and `work()`)
- Modify: `tests/test_autopilot_taskcommit.py` (`open_boxes` and `locate_plan` tests, next to `meta()` and the `uncommitted_work` tests)

- [x] add `open_boxes(text)` to `uncommitted.py`: the titles of task sections that still have an open box, in plan order (same parsing as `finished_tasks`)
- [x] add an `archived=False` option to `locate_plan`: with `archived=True` the candidates are, in this order: (1) the plan in the run worktree, (2) `<plans dir>/completed/<name>` in the run worktree (`layout.plans_dir`), (3) the plan in the repo, (4) `<plans dir>/completed/<name>` in the repo. The run worktree comes first, so an unticked repo copy never hides the ticked archived copy. The function reports whether the plan found is archived: `True` only for the `completed/` copy in the run folder. The run folder is `.ralphex/worktrees/<branch>` when that worktree exists, and `meta['repo']` otherwise (an in-place run and a story run work in `meta['repo']` itself, so candidate 4 is archived there). When the run worktree exists, a `completed/` copy in the repo gives the plan text but not the "archived" signal. The default call stays as it is, so `plan_progress` and `resume_block` see no change
- [x] add `reviews_state(sdir, meta, st, archived)` to `publish.py`: returns `(finished, detail)`. Rules: `--tasks-only` or `-t` as an element of `meta['argv']` is skipped; (a) a `finalizing` `section` event in `watch.current_run(events.jsonl)` (or `st['phase'] == 'finalizing'`); (b) `archived` (from the run folder only, see `locate_plan`); (c) the exact line `all phases completed successfully` after the last `--- section ---` header of `output.log` (read as utf-8, compare after `clean_line`). A `review-skipped` event gives no finish. Any other case is unfinished, and `detail` names the last phase (for example "stopped in code review")
- [x] add `draft_reasons(args, meta, st, sdir, folder)` to `publish.py`: returns a list of reasons, empty when the pull request is ready. Rules: `--draft` adds "--draft was set"; status `done` adds no other reason; status `stopped` runs the checks (plan not found, open boxes, `uncommitted_work` tasks, changed tracked files of `folder`, reviews). `changed_files` returns `(files, untracked)` and `files` already holds the untracked paths, so the tracked list is `files` minus `untracked`. `push_run` already sets `out['uncommitted'] = porcelain_paths(folder)`: pass the same list in or build both from one call, so the output and the reason never differ; any other status adds "the run is <status>". File lists are short: at most 5 names, then "(+N more)"
- [x] write unit tests in `tests/test_autopilot_taskcommit.py`: `open_boxes`; `locate_plan(archived=True)` tries the candidates in the order worktree plan, worktree `completed/`, repo plan, repo `completed/`; an unticked repo copy does not hide the worktree `completed/` copy; with a run worktree, a `completed/` copy in the repo alone gives the text but not the "archived" signal; without a run worktree (an in-place run), the `completed/` copy in the repo gives the "archived" signal; the default call does not look in `completed/`. Write the `reviews_state` and `draft_reasons` tests in the `Publish` class of `tests/test_autopilot.py`: plan not found; open boxes; ticked task with no commit; changed tracked file (named) is a reason, an untracked file alone is not; reviews unfinished in each of the three phases; (a) finalizing seen; (b) archived plan; (c) the exact final line `[ts] all phases completed successfully` (a fixture copied from a real `output.log`), and a line that only contains the text is not enough; `--tasks-only` and `-t`; a `review-skipped` event plus a stop in the Claude review after it is a draft; status `failed`; status `done` with no plan file stays ready
- [x] run project test suite - must pass before task 2

### Task 2: Use the reasons in `publish`

**Files:**
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/publish.py`
- Modify: `autopilot/skills/autopilot/scripts/autopilot_driver/cli.py`
- Modify: `tests/test_autopilot.py`
- Modify: `tests/test_autopilot_steps.py`

- [x] in `push_run`, replace the status test with `reasons = draft_reasons(...)` and `draft = bool(reasons)`. Compute it once, in a journal step placed AFTER the `backlog` step (that step commits files in `folder`, so the changed-files check must see the tree after it) and BEFORE the pull request step. Store the result with `j.store(...)` in the journal data, so a rerun that continues the journal reads the stored reasons and does not read live git and log state again. A user commit between two runs then changes neither the draft decision nor `result_id`. A new journal run (a new branch tip) computes the reasons again. Add `reasons` to the `result_id` digest, so the digest also follows the stored list
- [x] when `draft` is true, add a "Draft because:" section (one line per reason) to the pull request body, also when the body comes from `--body-file`
- [x] add `draft_reasons` to the command output (a list; empty for a ready pull request), also when an existing draft is reused and stays a draft. The body of an existing request is never changed. Make `skipped` and the decision-log text name the reasons when a draft opens. Keep `result_id` stable for a rerun: it uses the stored reasons, not a new computation
- [x] keep the reuse path: a reused story draft becomes ready when `reasons` is empty (it was `status == done` before). When `mark_ready` fails, keep its reason as before
- [x] update the `--draft` help text in `cli.py`: "open as a draft (also when the run did not finish its tasks or reviews)"
- [x] test: a stopped run with all boxes ticked and committed, and the plan archived (and one with the final output line), gives a ready pull request: no `--draft` in the `gh pr create` call, `draft_reasons == []`
- [x] test: a run stopped in `code review` (and one stopped in `implementing tasks` with all boxes ticked, and one with a `review-skipped` event then a stop in the Claude review) gives a draft; the body and the output state the reason
- [x] test: a stopped run with an open box, one with ticked work not committed, and one with a changed tracked file each give a draft with that reason
- [x] test: a rerun of a journaled publish after the user committed the open work keeps the stored reasons and the same `result_id`; a new tip makes a new decision
- [x] test: `--draft` forces a draft for a finished stopped run; a `done` run is still ready; update the existing `status='failed'` test to check the new reason
- [x] test in `test_autopilot_steps.py`: a story run that stopped and finished gets a ready request; a reused draft of that story is marked ready; a reused draft that stays a draft gives `draft_reasons` and its body is not changed
- [x] run project test suite - must pass before task 3

### Task 3: Docs and backlog cleanup

**Files:**
- Modify: `autopilot/skills/autopilot/references/driver.md`
- Modify: `autopilot/skills/autopilot/references/worker.md`
- Modify: `autopilot/skills/autopilot/references/report.md`
- Modify: `autopilot/README.md`
- Delete: `docs/backlog/20261203-autopilot-ready-pr-after-stopped-run.md`
- Modify: `docs/backlog/README.md`
- Modify: `tests/test_autopilot_layout.py` (only if a docs or backlog test needs a new check)

- [x] `driver.md` publish row: replace "Draft when the run did not finish" with the new rule, the three ways to count the reviews as finished, the `--tasks-only` skip, the archived-plan lookup in `completed/`, the `draft_reasons` output field, and the note that a draft that is reused and stays a draft gets `draft_reasons` in the output while the body of the existing request is not changed
- [x] `worker.md`, `report.md` (the `Pull request:` line) and `README.md` (Run finished row): say that a run that did not finish its tasks or reviews opens a draft with the reason, and that a stopped run that finished opens a ready pull request
- [x] delete the backlog item `20261203-autopilot-ready-pr-after-stopped-run.md`. In `docs/backlog/README.md` remove its one entry (item 13, with its wrapped second text line) and renumber the entries 14 to 16 to 13 to 15. The only other reference is line 346 of the epic `docs/designs/completed/20261206-autopilot-limit-recovery.md`: the flow edits the epic, so do not touch it, and no search for other links is needed
- [x] run the backlog and layout tests; add a check only if a test covers deleted-item links
- [x] run project test suite - must pass before task 4

### Task 4: Record the known limit and verify acceptance criteria

**Files:**
- Create: `docs/backlog/<date>-autopilot-design-merge-stopped-story.md` (only if the check below is true)
- Modify: `docs/backlog/README.md`

- [x] check `epicmerge.py` (`check_run`, line 55): it rejects a last run whose status is not `done`, and it needs `published_status == 'done'` (read at planning time: both hold). Write one backlog item in the format of the other items: `design merge` refuses a stopped story that has a ready pull request, because the last run status is `stopped` and `publish` records `published_status` `stopped`. State in the item whether a `resume` that ends `done` clears the block: it clears the run status check, but the story needs a new `publish` too, because `published_status` must be `done` and the recorded session must be the finished run. Add its README line at the end of the list in the right section. Do not fix it here
- [x] run `python3 -m unittest discover -s tests`
- [x] run `python3 scripts/validate_plugins.py` and `claude plugin validate ./autopilot`
- [x] check the done-when line of Story 11: a test for a ready pull request for a stopped run with all tasks and reviews done, and a test for a draft with its reason for a run that stopped during the reviews
- [x] record any other real issue found as a backlog item in `docs/backlog/` (one file per item, README line); do not fix it here
