# Backlog Items

A backlog item records a real problem that the current work does not fix:
a side finding of a worker, a review finding that is out of scope, or a
risk found during a run. One file holds one item.

## The File

`docs/backlog/<YYYYMMDD>-<slug>.md`, made by `AP backlog add`:

```markdown
---
worth: yes
added: 2026-12-01
where: src/cache.py:42
finding_key: cache-ttl-unbounded
priority: P2
---
# The cache TTL has no upper limit

## Evidence

<what was seen, with file:line links and the command output>

## Acceptance criteria

- [ ] <one checkable result per line>

## Related work

- None recorded.
```

| Field | Values | Meaning |
|---|---|---|
| `worth` | `yes`, `later`, `no` | Fix it soon, fix it some day, or keep it only as a record |
| `added` | `YYYY-MM-DD` | The day the item was written |
| `where` | `path:line` | Optional: the place the item is about |
| `finding_key` | a short kebab-case key | One item per key in the repository and in the flow |
| `priority` | `P1`, `P2`, `P3` | P1 is the most urgent |

Write the evidence in a file first and pass it with `--evidence-file`.
Give one `--criterion` per acceptance criterion.

## The Base Checkout

The base checkout of a flow (`repo` in `flow.json`, where the flow
started) stays clean. `AP backlog add --flow` decides by the place:

| The add runs in | Result |
|---|---|
| a story worktree or the run worktree | the file is written there |
| the epic worktree | the file is written there; the README does not change until `design publish` |
| the base checkout, before the epic or run worktree exists | the item waits in `<flow folder>/backlog/` as `pending`; the README does not change |
| the base checkout, after that worktree exists | refused: the error names the worktree; run the command there |
| the base checkout of a SIMPLE flow that runs in it, after its run starts | the file is written there |

`design start` and `run --new-worktree` write the pending items and their
README lines into the new worktree, in their one commit. The publish of a run writes the
pending items that are left. `design publish` does that for the items of
an epic that are left. An
item that is still pending at the end is in the report, with its folder.
These rules need `flow.json`: a `--flow` without it writes the item in the
folder of the command, as before.

## The Navigation

`docs/backlog/README.md` links every item under the heading of its
`worth`: "Actionable", "Later" and "Not worth doing now". Each link line is
`- [<title>](<file>) (<priority>).` The driver adds the line; it never
changes the other text of the README. `AP layout --create` makes the
README skeleton.

## The Lifecycle

```
finding ─► AP backlog add (file only, no commit; pending in the base checkout)
             │
             ├─ SIMPLE flow ─► publish commits the flow's items before the push
             └─ story       ─► design merge adds the README links on epic/<slug>
                               design publish writes the items no merge brought
later: fix it ─► git rm docs/backlog/<file>.md + the README line, in the fixing commit
```
**Note:** `backlog add` writes files only, because the runner commits in
the same folder. The publish step commits them. A fixed item leaves the
repository in the same commit as its fix.

## Rules

- Write an item only for a real, checked problem. Do not write ideas or
  wishes.
- Do not fix the item in the flow that found it, unless it blocks the
  task.
- Use the same `finding_key` for the same problem: a second `backlog add`
  with that key returns the existing item and writes no new file.
- The final report lists the items of the flow ("Backlog items added" in
  `report.md`).
