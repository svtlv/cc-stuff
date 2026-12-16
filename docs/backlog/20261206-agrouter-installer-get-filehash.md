---
worth: yes
added: 2026-12-06
finding_key: agrouter-installer-get-filehash
priority: P3
---
# Make the agrouter Windows installer work with a PowerShell 7 module path

## Evidence

In the Windows run of ATH-2391, the chat ran the agrouter Windows installer (`irm .../install-windows.ps1 | iex`) from Git Bash. It failed with `Get-FileHash is not recognized`.

A probable cause: `PSModulePath` came from PowerShell 7 (`pwsh`). Windows PowerShell 5.1 (`powershell.exe`) then could not load its own `Microsoft.PowerShell.Utility` module, which holds `Get-FileHash`.

Autopilot now runs its own PowerShell commands with `pwsh`, or with `powershell.exe` and no `PSModulePath` (Story 17). The agrouter installer can still fail when a user starts it with an inherited `PSModulePath`. The fix is in the agrouter repository, not here.

## Acceptance criteria

- [ ] `install-windows.ps1` calls `Microsoft.PowerShell.Utility\Get-FileHash` by its module name, or falls back to `certutil -hashfile <file> SHA256` when the cmdlet is missing.
- [ ] The installer runs in Windows PowerShell 5.1 with a `PSModulePath` from PowerShell 7.
- [ ] The hash check still fails the install when the hash does not match.

## Related work

- [`scripts/install-windows.ps1`](https://github.com/svtlv/autopilot/blob/master/scripts/install-windows.ps1) in `svtlv/autopilot` had the same fault. It now uses the .NET classes `SHA256` and `ZipFile`, with no cmdlet of a module. `Expand-Archive` in the agrouter script can fail for the same reason.
- Epic `docs/designs/completed/20261206-autopilot-limit-recovery.md`, Story 17 (clean Windows process launches): the Windows install rows in `install.md` use `pwsh` first.
