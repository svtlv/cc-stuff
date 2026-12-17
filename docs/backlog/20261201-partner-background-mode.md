---
worth: yes
added: 2026-12-01
finding_key: partner-background-mode
priority: P2
---
# Add a background mode to the partner skill for autopilot flows

## Context

The partner-agents `partner` skill starts each partner in its own terminal tab (`spawn`, `references/terminals.md`). That works for a person who watches the debate. It does not fit an autopilot flow: the run is unattended, a new tab takes the user's screen, and the orchestrator needs a reply it can read from a command.

The way to run a partner without a tab is still open. Options to compare: a headless CLI call for each question (`claude -p`, `codex exec`, possibly through `agrouter exec`), a long-lived background process with the shared transcript, or a host subagent. Decide this in a design before building.

## Acceptance criteria

- [ ] A design records the chosen mode and why, compared with the options above.
- [ ] The partner skill has a mode that opens no terminal tab and runs the partner in the background.
- [ ] A caller sends a question and gets the reply from a command (JSON), with a time limit.
- [ ] The partner in this mode only reads files. It never takes the write baton.
- [ ] The tab mode stays unchanged for people who use it today.
- [ ] Tests cover the start, a question and reply, the time limit and the stop of a background partner.

## Related work

- Feature step 3 of 3, but build it before [Partner as flow expert](https://github.com/svtlv/autopilot/blob/master/docs/backlog/20261201-autopilot-partner-flow-expert.md) in `svtlv/autopilot`, which needs it.
