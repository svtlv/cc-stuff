# Docs Layout

Autopilot keeps its documents in fixed folders of the repository.
`AP layout` shows them; `AP layout --create` makes the missing folders
and the backlog README skeleton.

| Folder | Holds | Made by |
|---|---|---|
| `docs/designs/` | Draft and approved epic designs | the design step of the runner (`AP design create`), which the conductor starts |
| `docs/designs/completed/` | Finished epics | `AP design publish` |
| `docs/plans/` (the runner's `plans_dir`) | Draft and approved plans for stories and SIMPLE tasks | `AP plan` |
| `docs/plans/completed/` | Plans that the runner finished and moved | the runner |
| `docs/backlog/` | Backlog items and `README.md` (`backlog.md`) | `AP backlog add` |
| `docs/architecture/` | Optional: architecture notes for every plan | the team |

## Why Designs Are Not in the Plans Folder

The runner reads files that end in `.md` in `plans_dir` as plans. It offers
them when it picks a plan, and it moves finished ones to `completed/`. An
epic in that folder would show up as a plan. So `docs/designs/` is never
inside `plans_dir`. `AP layout` reports a `plans_dir` that holds
`docs/designs/` as a problem.

Drafts are Markdown files with the name `autopilot-draft.<session>.MD`.
They stay in the same folder while you review and revise them. The runner
offers approved `.md` files when it asks you to select a plan or epic.
Autopilot removes an unchanged review copy after the runner saves the
approved document and finishes successfully.

## Finished Epics

When every story is `done`, `AP design publish` moves the epic to
`docs/designs/completed/` and corrects the links to it. The final pull
request brings the move to the base branch. "The Completed Epic" in
`driver.md` has the rules. `AP layout` shows the folder as
`designs_completed`. It is optional: `--create` does not make it.

## Context Files

`AP plan` adds a context line to the plan description: the files the
planner reads first. They are `CLAUDE.md` and `AGENTS.md` in the
repository root, when they exist, and every `docs/architecture/*.md`.
The line also gives the side-finding rule: fix a small problem inside the
scope of the plan now, and record any other real problem as a backlog item.
`--no-context` drops the line.

## Terms

The skills, the questions, the update lines and the reports use these
terms. The driver commands and JSON keep `design` and `step`.

| Term | Artifact | Where |
|---|---|---|
| Epic | a design document | `docs/designs/<YYYYMMDD>-<slug>.md`, finished: `docs/designs/completed/<YYYYMMDD>-<slug>.md` |
| Story | one implementation step of the epic = one ralphex plan | `### Story <id> — <title>` in the epic, then `docs/plans/<YYYYMMDD>-<slug>.md` |
| Task | one `### Task N:` section of a plan | inside the plan file |

A SIMPLE flow has one story and no epic. Name a story with its ID and
title in user-facing text: `Story 3: UserService`.
