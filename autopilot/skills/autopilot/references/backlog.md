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

## The Navigation

`docs/backlog/README.md` links every item under the heading of its
`worth`: "Actionable", "Later" and "Not worth doing now". Each link line is
`- [<title>](<file>) (<priority>).` The driver adds the line; it never
changes the other text of the README. `AP layout --create` makes the
README skeleton.

## The Lifecycle

```
finding ─► AP backlog add (file only, no commit)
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
