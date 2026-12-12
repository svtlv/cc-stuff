# Epic Format

The design step of the runner (`ralphex --design`) writes the epic in the
svtlv design format: a head status table, the overall design, then one story
per future plan. `AP design check <file>` reads the required parts and the
story fields. Its verdict must be `ready` before the design-review
question. A decision model of the event `design-format` fixes a format
problem ("Event `design-format`" in `decision-model.md`).

```
 # title ─► head table ─► story table markers ─► Goal, Non-goals ─► Today ─► Target architecture
     ─► Implementation stories (graph, Note, ### Story ...)
     ─► Open questions, settled per story ─► Decision log
```
**Note:** this is the order of the parts in the file. The driver checks
every part of the diagram. An epic can have more parts, for example
Components or Security: the check does not read them.

## The Required Parts

`design check` finds each part by its heading. A heading can have any
level, a number (`## 1. Goal`) or a `§`. A missing part is one problem of
the check, with a fix hint.

| Part | What `design check` reads | Problem when it is missing |
|---|---|---|
| status table | A `\| \| \|` table under the title, before the first `##` heading, with a `\| Status \| ... \|` row | `missing the status table` |
| Goal | A heading `Goal` or `Goals` | `missing section: Goal` |
| Non-goals | A heading `Non-goals` or `Non goals` | `missing section: Non-goals` |
| Today | A heading `Today` or `Current state` | `missing section: Today` |
| Target architecture | A heading `Target architecture` | `missing section: Target architecture` |
| Implementation steps | A heading `Implementation stories` or `Implementation steps`, with the graph of the story dependencies in a code block and one `**Note:**` line under the graph | `missing section: Implementation steps`, `has no graph`, `has no **Note:**` |
| Open questions | A heading `Open questions`. Its table assigns each row to a story (a `Story` or `Step` column) | `missing section: Open questions` |
| Decision log | A heading `Decision log` | `missing section: Decision log` |

The story sections are in the part Implementation steps, one `### Story
<id> — <title>` section per story ("Story Rules"). The title of the epic is
its first `# ` heading. The file name gives the slug of the integration
branch `epic/<slug>`.

## Story Rules

- One story is one plan of about ten tasks or fewer and one pull request.
  It ships alone and keeps the system working.
- The scope bullets name the components and the behaviour that change.
  The first 2000 characters of the scope go into the plan description.
- A story depends only on what it needs: the code, the data or the API
  of an earlier story. Stories without a dependency run in parallel, at
  most 3 at a time.
- The graph shows the same dependencies as the `**Depends on:**` lines.
- Each `**Done when:**` is one result that someone can check.

| Field | Format |
|---|---|
| Heading | `### Story <id> — <title>`. The ID is a number with an optional letter (`6a`). An em dash, an en dash or a hyphen is correct. `### Step <id>` (svtlv) also parses. |
| `**Depends on:**` | `none`, or IDs with commas or "and": `2, 3`. `Story 1` is correct. Text in parentheses is ignored: `3, 6a (chat plumbing)`. Put it on the line under the heading. |
| `**Done when:**` | One line, also as a list item (`- **Done when:** ...`). Text on the next lines continues it, until a list item, a table or a heading. |

Each story has one line of each field. A field in a code block does not
count. Every other line of the story section is its scope.

## The Story Table

The driver writes the story table between `<!-- autopilot:steps -->` and
`<!-- /autopilot:steps -->` at `design start` and after each `design
merge`: Story, Title, Depends on, State, Plan, Branch, PR. Do not edit
it: the driver writes it again and never reads it back. When the markers
are missing, the driver adds them under the head table.

## Convert an svtlv Design

The svtlv designs have every required section, but their steps have no
`**Depends on:**` lines, and some have no `**Done when:**` line. `AP
design check` reports each one, for example:

```
Step 1 has no **Depends on:** line: add "**Depends on:** none" or the ids of the steps it needs ...
Step 8 has no **Done when:** line: add one "**Done when:** <a result someone can check>" line ...
```

1. Run `AP design check <file>` and keep its problems.
2. For each step, find the arrows into it in the graph of the
   implementation steps section (§11 in the svtlv example). Add
   `**Depends on:** <ids>`, or `none` when no arrow comes in, on the line
   under the step heading.
3. For a step without a `**Done when:**` line, add one as the last scope
   bullet. Take it from the scope of the step: a result that someone can
   check.
4. Keep the `### Step` headings and every other line as they are.
5. Run `AP design check` again until the verdict is `ready`. Compare its
   `waves` with the graph.

The svtlv example (multi-user digest) has this graph:

```
1 Crawler catalog ──▶ 2 Distributor ──┬──▶ 5 CoreAI wiring ──▶ 6a Actions + commands ──▶ 6b Setup + recommendations ──▶ 8 Cleanup
                      3 UserService ──┤                         └──▶ 7 Memory in chat ───────────────────────────────────┘
                      4 Scheduler ────┘
```
**Note:** steps 3 and 4 have no arrow into them, so they need nothing.
Step 5 has arrows from 2, 3 and 4. Step 8 has arrows from 6b and 7.

| Step | Depends on |
|---|---|
| 1 | none |
| 2 | 1 |
| 3 | none |
| 4 | none |
| 5 | 2, 3, 4 |
| 6a | 5 |
| 6b | 6a |
| 7 | 6a |
| 8 | 6b, 7 |

The waves are then `1, 3, 4` → `2` → `5` → `6a` → `6b, 7` → `8`. Step 8
(Cleanup) has no `**Done when:**` line. The conversion adds one from its
scope (the scope bullets are shorter here than in the example):

```markdown
### Step 8 — Cleanup
**Depends on:** 6b, 7

- Delete the `SaveDigest` legacy routing, the deprecated RPCs, the legacy Kafka fields and the replaced `TriggerDigest` fields.
- Update the AGENTS.md start order and the dependency table, the architecture docs, and the `.ralphex/config` `--doc=` list.
- **Done when:** no legacy routing, deprecated RPC or replaced field named above is left in the code, and AGENTS.md, the architecture docs and the `.ralphex/config` docs list describe the final services.
```
