---
worth: yes
added: 2026-12-10
where: autopilot/skills/autopilot/scripts/autopilot_driver/
finding_key: autopilot-flow-top-view
priority: P2
---
# Show the flow in a live terminal view (AP flow top)

## Evidence

After the epic `docs/designs/completed/20261209-autopilot-ralphex-design-step.md` (Story 14 turns on `driver_steps`), an epic flow runs with no subagent: the conductor and headless decision models (`claude -p`, `codex exec`) do the work. The SIMPLE flow is planned to move to the driver too. Today the user sees a subagent in the Orca sidebar and can talk to it; a subprocess has no such place. The only view is `flow next` in the chat, which costs a chat turn for each status request and scrolls away.

The user decided (2026-12-10): a terminal view is enough for now. Other views (Orca panes for each process, a local web page, `AP open <decision>` to resume a decision model session) may come later, so the data layer must serve them with no change.

## The design

```
driver state files (flows, sessions, decisions, questions, changes)
        │
        ▼
AP flow view --json   ◄── one snapshot with a schema version; the only reader of the state files
        │
        ▼
AP flow top --flow <flow>   ◄── first renderer; later views read the same snapshot
```

`AP flow top` is a full-screen, read-mostly view, like `top`:

```
 autopilot · flow-20261209-093049-5a40 · epic: ralphex design step · 8/14 done        08:45
 STORIES   ✅1 ✅2 ✅3 ✅4 ✅5 ✅6 ✅7 ✅10   ▶11   ⏳12 ⏳13 ⏳9 ⏳14 ⏳8
           11 ──▶ 12 ──▶ 14 ──▶ 8
            └──▶ 13 ──▶ 9 ──┘
 PROCESSES                         MODEL                  NOW                  LAST OUT
 ▸ run-686a   story 11  ralphex    opus-5-5 xhigh (rtr)   Task 2/7 · 12/48     40 s
   d-0007     story 11  decide     sonnet-5-5 med (rtr)   ci-failed · running  5 s
 run-686a · output (last 6 lines)
 QUESTIONS  none          CHANGES  c-2 story 11 · applying
 [↑↓] select  [enter] log  [a] answer  [c] change request  [s] stop after task  [q] quit
```

## Staying visible

- It draws in the alternate screen buffer (`ESC[?1049h`), moves the cursor home and redraws on each tick, so the screen stays in place and does not scroll. On exit or Ctrl-C it restores the screen.
- It uses plain ANSI codes, not `curses`, so it works in Windows Terminal; it reads the size with `shutil.get_terminal_size` on each tick.
- It runs in its own terminal tab or pane, not in the chat: a tmux split, a Windows Terminal pane, or an Orca terminal. When the `orca` command is present, the orchestrator offers to open it in a new Orca terminal (through the `HOSTS` table of `hostenv.py`); else it prints the one command to run.
- It holds no state: close it and open it again at any time; it finds the flow again from the state files.
- It refreshes every 2 s and reads a file only when its mtime changed.

## Token cost

- The view itself uses no model tokens: it is a Python process that reads local files, and it makes no agrouter call.
- It saves chat tokens: today each status request is one chat turn that re-reads a long context. With `top` open, the user does not need to ask.
- Its actions write files only: an answer through the `question answer` path, a change request through `AP change add` (Story 13), a stop through `AP stop --after-task`. None starts a model by itself. A change request leads later to one decision model start by the conductor, the same as when the chat records it.
- Only a later `AP open <decision>` would spend tokens, and only while the user talks to that model.

## Acceptance criteria

- [ ] AP flow view --json gives one snapshot with a schema version: stories, processes with model and effort, questions, change requests and the last output of each process
- [ ] AP flow top --flow <flow> draws the snapshot full-screen with plain ANSI codes and the alternate screen, redraws in place every 2 s, and restores the screen on exit or Ctrl-C
- [ ] It works on Linux, macOS and Windows Terminal, with no curses
- [ ] Keys answer the head question, add a change request, stop after the task and show the log of one process; each key only writes a file through an existing driver command
- [ ] The view makes no model or agrouter call
- [ ] When the orca command is present, the orchestrator offers to open the view in a new Orca terminal through hostenv.HOSTS; else it prints the command
- [ ] Other views (Orca panes, a web page, AP open) are out of scope, but they can read the same snapshot with no change to it
- [ ] Tests cover the snapshot and the drawing of a fake flow in a temporary state folder

## Related work

- None recorded.
