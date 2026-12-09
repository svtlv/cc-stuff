---
worth: yes
added: 2026-12-07
where: autopilot/skills/autopilot/scripts/autopilot_driver/sessions.py:193
finding_key: autopilot-use-ralphex-design-step
priority: P2
---
# Use the ralphex design step to write an epic

## Evidence

ralphex has a native design step since ralphex.windows v1.7.0-windows.7 (epic
`docs/designs/completed/20261207-native-design-step.md`, pull request svtlv/ralphex#30). It adds
`--design "<task>"`, `--design-review [epic-file]` and `--story=<id> [epic-file]`.
Autopilot 2.0.0 does the same work itself: a worker model follows
`autopilot-design/SKILL.md`, asks the questions, writes the drafts and the epic.

The owner asked for this: autopilot uses the ralphex design step in place of its own.

```
today   design worker ─► writes the questions, drafts and epic itself
                                                        └─► design check ─► design start
wanted  design worker ─► ralphex --design ─► relays its prompts as for --plan
                          (question, draft, review)     └─► design check ─► design start
```
**Note:** only the writing of the epic moves to ralphex. `AP design check`, the
design-review question, `AP design start` and the parallel stories stay in autopilot.

What autopilot gets: the model of `design_model` through agrouter, one session that
continues after each answer, a restart that repeats no finished work, and a review of
the epic by the other model.

The driver cannot run it yet (line numbers of commit `b4256c7`, in
`autopilot/skills/autopilot/scripts/autopilot_driver/`):

| Place | Problem with `--design` |
|---|---|
| `sessions.py:193` | Starts only `--plan` and `--plan-review` |
| `supervisor/prompts.py:96` | Looks only for `━━━ Plan Draft ━━━`, so a design draft has no draft file |
| `supervisor/prompts.py:158`, `patterns.py:64` | Do not know `Review the design before planning?`, so it is not a review prompt |
| `supervisor/prompts.py:28` | `Start the first story now?` is an unknown question. With no reply and no recommendation the driver takes the first option, `Start now`. Autopilot must always answer `Stop here` |
| `patterns.py:80` | `REVIEW_LINE_RE` does not match the log lines that say `design review` |

The stable texts are in the ralphex `README.md`, section "Contract for autopilot":

| Item | Value |
|---|---|
| Start | `ralphex --no-color --design "<task>"`, or `--design-review <epic-file>` |
| Draft title and question | `━━━ Design Draft ━━━`, `Review the design draft`, with the menu of a plan draft |
| Review question | `Review the design before planning?`: `External reviewer` (only when available), `Same agent`, `Skip review` |
| Round header, findings line | `plan review round N`, `plan review findings:` (the same as for a plan) |
| Findings question | `Which findings should be applied?`: `All findings`, `None` |
| Result line | `design creation completed in <time>, created docs/designs/<file>.md`, or `design review completed in <time>` |
| Command line | `start a story: <program> --story=<id> <epic-file>`, not printed for an epic with format problems |
| End question | `Start the first story now?`: `Start now`, `Stop here`, not asked for an epic with format problems |
| Git | ralphex does not commit the epic. `AP design start` commits it on `epic/<slug>` |

## Acceptance criteria

- [ ] The driver starts `ralphex --design` and `ralphex --design-review` as sessions of a flow. It has a capability check for ralphex.windows v1.7.0-windows.7 or newer.
- [ ] With an older runner, the design worker writes the epic itself, as in 2.0.0, and says so in one line.
- [ ] The driver saves a design draft to a file and offers accept, revise, edited and reject, as for a plan draft.
- [ ] The epic draft uses the `design` response time (60 min) and goes through the question queue. The critical and trivial rules of the design questions stay.
- [ ] `Review the design before planning?` and its findings question are review prompts with a default answer. The outcome lines of a design review reach the chat.
- [ ] The driver always answers `Stop here` to `Start the first story now?`, as it answers no to `Continue with plan implementation?`.
- [ ] The epic path comes from the result line. `AP design check` still decides if the epic is ready. The design-review question and `AP design start` do not change.
- [ ] After a lost worker or a stopped runner, the same `--design` command continues. It does not ask an answered question again.
- [ ] `autopilot-design/SKILL.md`, `worker.md`, `driver.md`, `reviews.md` and `response-times.md` describe the new flow. `autopilot-setup` offers `design_model`.
- [ ] Tests cover each stable text with a fake runner, and the fallback for an older runner.

## Related work

- ralphex epic `docs/designs/completed/20261207-native-design-step.md`, released in ralphex.windows v1.7.0-windows.7.
- Not in this item: `ralphex --story=<id>` for the story plans. Autopilot keeps the parallel stories, the worktrees and the merges.
- The branch `epic/autopilot-limit-recovery` changes the same driver. Start after it is merged.
- [Move design-stage changes to the epic branch](../designs/completed/20261206-autopilot-limit-recovery.md) (Story 13, done): ralphex also leaves the epic uncommitted in the source checkout.
