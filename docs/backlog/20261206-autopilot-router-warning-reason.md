---
worth: yes
added: 2026-12-06
finding_key: autopilot-router-warning-reason
priority: P3
---
# Keep the reason in the router availability update line

## Evidence

Flow `flow-20261206-085231-4afd`, 2026-12-06 09:54. The update lines showed `⚠ Router: claude availability unknown:` with no reason. The run output (`sessions/20261206-095458-plan-1b5b/output.log`, lines 14–15) has the reason on the next line:

```text
[26-12-06 09:54:59] agrouter: warning: claude availability unknown:
[26-12-06 09:54:59] not_reported
```

The driver turns only the first line into the update line, so the reason (`not_reported`: the prompt-free usage probe answered but reported no quota value) is lost. The user had to ask what the warning means.

## Acceptance criteria

- [ ] The update line for an agrouter 'availability unknown' warning includes the reason, also when the runner output puts the reason on the next line.
- [ ] The line explains the reason in plain words (for example: quota not reported, the run continues).
- [ ] A test with the two-line form gives one update line with the reason.

## Related work

- None recorded.
