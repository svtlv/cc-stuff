---
worth: yes
added: 2026-12-03
where: autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/core.py:163
finding_key: autopilot-windows-runner-console-window
priority: P2
---
# Start the runner on Windows without its own console window

## Evidence

In the Windows run of ATH-2391 (autopilot before 2.0), the supervisor started `ralphex.windows.exe` in its own visible console window. When that window closed, the planner stopped with `0xc000013a` (`STATUS_CONTROL_C_EXIT`), and the run used up one restart.

The cause is still in v2. The supervisor runs detached (`common.detach_kwargs`: `DETACHED_PROCESS`), so it has no console. `Supervisor.spawn` starts the runner with only `CREATE_NEW_PROCESS_GROUP`, so Windows makes a new visible console for it. A user can close that window, and closing it stops the runner. `common.NO_WINDOW` (`CREATE_NO_WINDOW`, `0x08000000`) already hides the console of the driver's other children.

## Acceptance criteria

- [ ] On Windows, `Supervisor.spawn` adds `CREATE_NO_WINDOW` to `CREATE_NEW_PROCESS_GROUP`.
- [ ] Stop, the external-review break and restart still work. They use `taskkill /T /F`, not console control events.
- [ ] The Claude and Codex processes that the runner starts do not open windows either.
- [ ] A test checks the Windows `creationflags` of the runner launch.

## Related work

- [Keep the supervisor alive when the host ends the chat](20261202-autopilot-supervisor-dies-with-chat.md): another way that a run loses a restart. It has a different cause (macOS, Orca session).
