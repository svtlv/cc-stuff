---
worth: yes
added: 2026-12-07
where: autopilot/skills/autopilot/scripts/autopilot_driver/common.py:272
finding_key: autopilot-windows-current-folder-lookup
priority: P3
---
# Do not start a program of the repository folder on Windows

## Evidence

On Windows, `shutil.which` looks in the current folder before `PATH`, also with an explicit `path`. A process start with a bare name looks there too. The driver usually runs in the repository root. So a `git.exe`, `agrouter.cmd`, `claude.cmd` or `codex.cmd` in a repository can start in place of the installed program.

The check of the repository tools has its own lookup, which skips the current folder and the repository (`toolcheck.lookup`). Other lookups do not: `common.command_kwargs`, `capabilities.which`, `findcli.find_cli`, the `shutil.which` calls of `gate.py` and `doctor.py`, and the `git` starts with a bare name.

This follows from the code and from the Windows search order. It was not run on Windows for this item.

## Acceptance criteria

- [ ] Each program lookup of the driver on Windows skips the current folder and the repository.
- [ ] A Windows test with a fake program in the repository root shows that the driver does not start it.

## Related work

- Decision 15 of the Story 20 plan gives this rule for the repository tools only.
