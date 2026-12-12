---
worth: yes
added: 2026-12-10
where: autopilot/skills/autopilot/scripts/autopilot_driver/, autopilot/ (a Claude Code mod), a Codex status line provider
finding_key: autopilot-live-flow-view
priority: P2
---
# Show the flow live in the orchestrator chat, for each host

## Evidence

After the epic `docs/designs/completed/20261209-autopilot-ralphex-design-step.md` (Story 14 turns on `driver_steps`), an epic flow runs with no subagent: the conductor and headless decision models (`claude -p`, `codex exec`) do the work. The SIMPLE flow is planned to move to the driver too. Today the user sees a subagent in the Orca sidebar and can talk to it; a subprocess has no such place. The only view is the update lines of `flow next`, posted as chat messages: each costs a chat turn, they scroll away, and a status request is one more turn on a long context.

User decisions (2026-12-10):

- The view is live and inside the orchestrator chat: no second screen, no new window, no dependency on Orca.
- It works for each provider (Claude Code, Codex, other hosts), not only Claude.
- The update lines that are posted as chat messages today also become live: the view shows them, and the chat keeps only what needs the user.
- Other hosts get no text card in the chat, to spend no tokens: they get `AP flow top`, an ANSI view that the user opens in a split or a tab with one command.
- Other views (Orca panes for each process, a local web page, `AP open <decision>` to resume a decision model session) are out of scope now, but may come later on the same snapshot.

## The design

```
driver state files (flows, sessions, decisions, questions, changes, update lines)
        │
        ▼
AP flow view --json        ◄── one snapshot with a schema version; the only reader of the state files
        │
        ├──► Claude Code: a mod in the autopilot plugin  (band above the prompt + pane)
        ├──► Orca chat: a live HTML board in the chat (::orca-visual), written again by the driver
        ├──► Codex: a status line provider (MCP, /statusline)  (footer + /autopilot command text)
        └──► other hosts: AP flow top, an ANSI view in a split or a tab (the orchestrator gives the command)
```

Each host row goes into the `HOSTS` table of `hostenv.py` with its live view and its fallback, as the layout rules require. The Orca row is one optional adapter: no other host needs Orca.

### Claude Code: a mod (checked in the plugin-authoring API, build 2.1.340)

- An `AbovePrompt` band: one or two lines right above the prompt, always visible, redrawn in place.
- A pane (`$.ui.open`), opened with `/autopilot:board` or a band button: the stories, the processes with model and effort, the questions, the change requests and the last update lines.
- `$.clock.every(2000)` runs `AP flow view --json` (`$.process.run`) and writes the result to a `$.state` atom; the write redraws the band and the pane.
- Buttons call driver commands only: answer the head question, stop after the task, show the log of one process.
- Surfaces: terminal, desktop app, VS Code, mobile.
- Tested 2026-12-10: the Orca chat (Claude Code started as `--output-format stream-json`, `CLAUDE_CODE_ENTRYPOINT=orca`) shows no mod UI: no band, no status line, no toast, no `$.ui.log` line. So the mod serves Claude Code hosts only.
- A reload of the mod stops its `every` timers; `session.start` starts them again.

### Orca chat: a live HTML board (tested 2026-12-10)

- Orca shows an HTML file of `ORCA_CHAT_SCRATCH_DIR` inline when a reply holds `::orca-visual{file="<name>.html"}`.
- Test: a background process wrote the same file again every 3 s (write to a temporary file, then `os.replace`). Orca showed each new write in the same place, and a timer in the page ran. So the board is live with no chat turn.
- The page cannot make network requests, so it cannot read new data by itself: the driver (or a small helper process of the flow) writes the whole page again from the snapshot every 2 s, under 512 KB, with Orca's theme variables and fallback colors.
- The visual stays where its message is and scrolls up with the chat. The orchestrator puts the same `::orca-visual` line at the end of each message that it sends anyway (about 20 tokens), so the newest message always has the live board.
- Detect the host by `ORCA_CHAT_SCRATCH_DIR`; with no such variable, use another row.
- Orca has no way to pin a chat message (checked in the `orca-cli` guide, Orca 1.4.291). To keep the board at the bottom:
  - each post of the board uses a new file name; the driver writes only the newest file in full and writes each older file again as a one-line stub ("the board moved down"), so the chat never shows two live boards;
  - when no message comes, the last message is still at the bottom and its board stays live;
  - the autopilot Stop hook checks that the last message of an orchestrator turn ends with the board line, the same way it checks the update lines today, so the model cannot forget it.
- Also always visible with no scroll: the driver sets the worktree comment of the epic workspace (`orca worktree set --worktree <epic worktree> --comment "8/14 · ▶11 Task 3/9 · ❓ none"`) on each change of state. It shows on the workspace card in the Orca sidebar. On a question it also sets `--unread`, and it clears it with `--read` after the answer. No model, no tokens. The `orca` command comes from `ORCA_CLI_COMMAND` (never a bare `orca` on Linux: it can start the GNOME screen reader).

### Codex: a custom status line (Codex CLI 0.175, `tui_extensions_statusline`)

- A stdio MCP server advertises one `statusline` entry point (`_meta["openai/ui"].entrypoints`); Codex reads its `ui://` resource and draws the JSON UI tree in the footer. The user picks it once in `/statusline`.
- Each read has a 5 s limit and two retries; a failure stops the provider until it is picked again. Check how often Codex reads it, and whether a resource update notice redraws it at once.
- The footer holds the band text. The full board is the text answer of a command or of the provider's tool.

### Example band

```
 autopilot · 8/14 done · ▶11 Task 2/7 (opus xhigh) · ⏳12 13 9 14 8 · ❓ none   [b] board
```

### Other hosts: `AP flow top`, an ANSI view in a split or a tab

- `AP flow top --flow <flow>` draws the snapshot with plain ANSI codes in the alternate screen (`ESC[?1049h`), moves the cursor home and redraws in place every 2 s, so nothing scrolls. On `q` or Ctrl-C it restores the screen. No `curses`, so it works in Windows Terminal; it reads the size with `shutil.get_terminal_size` on each draw and reads a file only when its mtime changed.
- It keeps no state: close it and start it again at any time.
- The orchestrator opens nothing by itself. At the start of the flow, and when the user asks, it shows one command for the user's terminal: `tmux split-window -h '<AP> flow top --flow <flow>'` in tmux, `wt -w 0 split-pane <AP> flow top --flow <flow>` in Windows Terminal, else the plain command for a new tab. The command comes from the host row, not from a model.
- Keys: answer the head question, stop after the task, show the log of one process; each key calls an existing driver command only.
- Example:

```
 autopilot · flow-20261209-093049-5a40 · 8/14 done                          10:20
 STORIES   ✅1 ✅2 ✅3 ✅4 ✅5 ✅6 ✅7 ✅10   ▶11   ⏳12 ⏳13 ⏳9 ⏳14 ⏳8
 PROCESSES  run-686a  story 11  ralphex  opus-5-5 xhigh  Task 3/9 · 10/62  40 s
 LAST       ✓ Task 2/9 done in 8 min · 42309dc
 QUESTIONS  none
 [a] answer  [s] stop after task  [l] log  [q] quit
```

## Live update lines

- The driver keeps the update lines (`▶`, `✓`, `⚠`, `⏱`) in the snapshot; the band shows the latest one, the pane the last 20.
- `flow next` wakes the orchestrator chat only for what needs a model or the user: a question, a failure, a lost worker, a limit, the end of the flow. Plain progress lines stay in the live view.
- On another host, the update lines show in `AP flow top`, and the chat gets only what needs the user, the same as with a live view.

## Token cost

- The band, the pane and the footer use no model tokens: local processes read local files, and they make no agrouter call.
- They save chat tokens: progress lines no longer start a chat turn, and the user does not need to ask for the status.
- Their buttons write files through driver commands only. A change request leads later to one decision model start by the conductor, the same as when the chat records it.
- `AP flow top` uses no tokens either. No host gets a status card in the chat.

## Acceptance criteria

- [ ] AP flow view --json gives one snapshot with a schema version: stories, processes with model and effort, questions, change requests and the last update lines
- [ ] Claude Code: a mod in the autopilot plugin draws a band above the prompt and a pane (/autopilot:board), refreshed from the snapshot every 2 s
- [ ] Orca chat: the driver writes the board page into ORCA_CHAT_SCRATCH_DIR again every 2 s, and the orchestrator ends each message with its ::orca-visual line
- [ ] Orca: the driver keeps the worktree comment of the epic workspace at the one-line state, sets --unread on a question and clears it after the answer; older board files become a stub; the Stop hook checks the board line
- [ ] Codex: a status line provider draws the band text in the footer, with a setup step that tells the user to pick it in /statusline
- [ ] Other hosts: AP flow top --flow <flow> draws the snapshot with plain ANSI codes in the alternate screen, redraws in place every 2 s, restores the screen on exit, and works on Linux, macOS and Windows Terminal
- [ ] The orchestrator shows the command that opens AP flow top in a split (tmux, Windows Terminal) or a new tab, at the flow start and on request; it opens nothing by itself
- [ ] Each host's live view and fallback are rows of hostenv.HOSTS; only the optional Orca row uses Orca and nothing opens a second screen
- [ ] With each host's view, flow next wakes the chat only for questions, failures, lost workers, limits and the end of the flow
- [ ] Buttons answer the head question, stop after the task and show a process log; each only calls an existing driver command
- [ ] No view makes a model or agrouter call
- [ ] Other views (Orca panes, a web page, AP open) are out of scope, but they can read the same snapshot with no change to it
- [ ] Tests cover the snapshot of a fake flow in a temporary state folder, the mod (claude plugin test) and the provider's resource answer

## Related work

- None recorded.
