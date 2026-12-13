---
worth: yes
added: 2026-12-09
where: autopilot/skills/autopilot/scripts/autopilot_driver/patterns.py
finding_key: autopilot-agent-error-line-false-update
priority: P3
---
# Do not read an unwrapped agent line that starts with `ERROR:` as a runner failure

## Evidence

`ERROR_RE` matches a line with `ERROR:`, `error:`, `fatal:` or `panic:` after the timestamp. The runner writes its own failures in this form (`[ts] ERROR: ...`, the `error: ...` line of stderr). Agent text comes through the same log with the same timestamp.

An agent line that is not wrapped and starts with one of these words gives a false `⚠` update. Unittest output is an example: `ERROR: test_x (tests.test_a.A)`. The wrapped `failed:` case is fixed by the footer form of the `Failed:` part. No rule of the log tells an unwrapped agent line from a runner line, so this case stays open.

Not checked: how often real agent text has such a line. A wrap rule is no fix. It would drop a real `[ts] ERROR: ...` line when the line before it is 51 characters or longer.

## Acceptance criteria

- [ ] An unwrapped agent line that starts with `ERROR:`, `error:`, `fatal:` or `panic:` gives no failure update line.
- [ ] A real runner failure (`[ts] ERROR: ...`, the stderr `error: ...` line and the `Failed:` footer) still gives its update line.
- [ ] Tests cover both cases with a fake runner output.

## Related work

- A marker on the lines of the runner itself (a change in ralphex.windows, for example a fixed prefix or a separate stream for agent text) would let the driver tell the two kinds of line apart. Without it, the driver cannot fix this case.
