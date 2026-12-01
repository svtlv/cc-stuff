# Epic Format

An epic follows the svtlv design format: a head status table, the overall
design, then one story per future plan. `AP design check <file>` reads the
required sections and the story fields. Its verdict must be `ready`
before the design review.

```
 # title ─► head table ─► story table markers ─► Goal, Non-goals ─► Today ─► Target architecture
     ─► Components ─► Security ─► Implementation stories (graph, Note, ### Story ...)
     ─► Open questions, settled per story ─► Decision log
```
**Note:** this is the order of the parts in the file. The driver checks
every part except Components and Security, which the template still
asks for.

## The Template

Copy the block, then replace each `<...>` placeholder. Headings can have
a number (`## 1. Goal`) or a `§`.

````markdown
# <Epic title>

| | |
|---|---|
| Status | Not started. |
| Date | <YYYY-MM-DD> |
| Scope | <the components or services that this epic changes> |
| How it was made | <the task, the autopilot flow and who answered the design questions> |
| Next step | Each story in [Implementation stories](#6-implementation-stories) becomes its own plan in `docs/plans/`. The plan of a story settles its open questions. This file is in `docs/designs/` because the runner treats every file in `docs/plans/` as a plan. |

<!-- autopilot:steps -->
<!-- /autopilot:steps -->

## 1. Goal

<What changes for the user or the system, and why now, in two to five sentences.>

### Non-goals

- <What this epic does not do, also when it is close to the goal.>

## 2. Today

<How the system works now, from the code and the context files: the components, the data and the limits that the goal changes.>

## 3. Target architecture

<The system after the epic: the components, who owns which data, and how they talk.>

```
<client> ──▶ <component A> ──▶ <component B> ──▶ <store>
```
**Note:** <what the diagram shows, in plain words.>

## 4. Components

| Component | Change | Owns |
|---|---|---|
| <name> | <new, changed or removed: what it does after the epic> | <the data or the API it owns> |

## 5. Security

<Who can call what, where credentials live, which data is sensitive, and how the epic keeps it safe. Write "No change" and the reason when nothing changes.>

## 6. Implementation stories

<How the stories ship: each one alone, and which story turns the new behaviour on.>

```
1 <story> ──┬──▶ 2 <story> ──┐
            └──▶ 3 <story> ──┴──▶ 4 <story>
```
**Note:** stories 2 and 3 run in parallel after story 1. Story 4 needs both.

### Story 1 — <title>
**Depends on:** none

- <scope: what changes, in which component>
- <scope>
- **Done when:** <a result that someone can check>

### Story 2 — <title>
**Depends on:** 1

- <scope>
- **Done when:** <a result that someone can check>

### Story 3 — <title>
**Depends on:** 1

- <scope>
- **Done when:** <a result that someone can check>

### Story 4 — <title>
**Depends on:** 2, 3

- <scope>
- **Done when:** <a result that someone can check>

## 7. Open questions, settled per story

The plan of each story settles the questions of its rows and records the answer. The defaults are proposals, not decisions.

| # | Story | Question | Proposed default |
|---|---|---|---|
| 1 | 2 | <question> | <default> |

## 8. Decision log

| Decision | Alternatives considered | Why | Decided by |
|---|---|---|---|
| <decision> | <the other options> | <the reason> | <user, agent or auto> |
````

## Writing Each Part

| Part | Write | Do not write |
|---|---|---|
| Title | A short name. It names the epic worktree folder. | "— design" or a date |
| Status | "Not started." The people who own the epic change it later. | The story states: the story table has them |
| Goal, Non-goals | The result and the reason; the limits of the epic | The solution |
| Today | Facts from the code and the context files, with paths | Guesses |
| Target architecture | A diagram with a Note; which component owns which data | Classes, methods, file-by-file changes |
| Components | One row for each component that changes | Components that stay the same |
| Security | Access, credentials, sensitive data, shared state | "Not applicable" without a reason |
| Stories | Scope bullets, Depends on, Done when | Tasks: the story plans add them |
| Open questions | One row for each question that a story plan settles, with the story ID | Questions that change the design: ask them before the draft |
| Decision log | Each critical answer, the other options, the reason and who decided | Trivial choices |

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
