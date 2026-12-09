---
worth: yes
added: 2026-12-06
where: autopilot/skills/autopilot/scripts/autopilot_driver/wake.py:77
finding_key: autopilot-windows-desktop-notification
priority: P3
---
# Send a desktop notification on Windows

## Evidence

`wake.notify` sends a desktop notification only on macOS (`osascript`) and Linux (`notify-send`). On Windows it returns `no-tool` and sends nothing (`wake.py`, the `not common.WINDOWS` test).

Three places use it:

- `AP notify` and `AP question shown --notify` (a shown question and its re-post). On Windows both exit with code 1. A host that has its own push tool (Claude Code: `PushNotification`) still sends the push. A host without one gives the user no push for a question. The user sees the plain text only when they open the chat.
- The nudge process (`qnudge.py`) when the owner tab cannot be typed into.
- The supervisor (`supervisor/attention.py`) when no chat watches a run and the tab cannot be typed into.

So a Windows user with a host that has no notification tool can miss a timed question until its deadline. The recommended answer is then taken, and the user never saw the question.

## Acceptance criteria

- [ ] On Windows, `wake.notify` shows a notification and returns `sent`. Use a tool that every supported Windows has (for example a toast through `powershell.exe`), with no new Python package.
- [ ] The title and the text reach the tool as data, not as script source. A quote, a backslash or a `$` in them cannot change the script. This is the rule that the macOS call follows.
- [ ] The call opens no console window (`common.NO_WINDOW`) and never runs with the inherited `PSModulePath` (use `common.powershell_command`).
- [ ] `no-tool` stays the result when the tool is missing, and `failed` when it exits with a non-zero code.
- [ ] A test checks the Windows argv and that the title and the text are data (fake `run_quiet` and `shutil.which`).

## Related work

- Epic `docs/designs/completed/20261206-autopilot-limit-recovery.md`, Story 17 (clean Windows process launches): the same Windows PowerShell and window rules apply to this call.
- `common.NO_WINDOW` and `common.powershell_command` (Story 17): the process rules on Windows. A PowerShell call from the driver uses `pwsh`, or `powershell.exe` without `PSModulePath`.
- Epic Story 3 (show every question): it adds `AP notify` and `--notify`, and found this gap.
