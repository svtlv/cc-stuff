---
worth: yes
added: 2026-12-03
where: autopilot/skills/autopilot-setup/references/install.md:68
finding_key: autopilot-windows-powershell-module-path
priority: P3
---
# Run Windows PowerShell commands with a clean module path

## Evidence

In the Windows run of ATH-2391 (autopilot before 2.0), the chat ran the agrouter Windows installer (`irm .../install-windows.ps1 | iex`) from Git Bash, and it failed with `Get-FileHash is not recognized`. A probable cause: `PSModulePath` came from PowerShell 7 (`pwsh`), so `powershell.exe` 5.1 could not load its own `Microsoft.PowerShell.Utility` module.

The autopilot side has two places with this risk:

- The setup install table (`install.md`, Windows rows for ralphex.windows and agrouter) gives only the PowerShell command. It does not say how to run it from Git Bash or another shell.
- `routerlog.process_table` runs `powershell ... Get-CimInstance Win32_Process`. `Get-CimInstance` is in the `CimCmdlets` module. When the call fails, the function returns `{}`, and router lines in parallel sessions stay with no session.

## Acceptance criteria

- [ ] The Windows install rows tell the chat to use `pwsh` when it is installed, else `powershell.exe` with `PSModulePath` removed from its environment.
- [ ] `routerlog.process_table` runs PowerShell with `PSModulePath` removed (or prefers `pwsh`).
- [ ] A test checks the environment and the argv of the Windows process-table call.
- [ ] A note goes to the agrouter installer: it can call `Get-FileHash` by its module name or fall back to `certutil`. That fix is in the agrouter repository, not here.
