---
worth: yes
added: 2026-12-06
finding_key: autopilot-false-failed-update
priority: P3
---
# Do not report agent text that starts with 'failed:' as a run failure

## Evidence

Flow `flow-20261206-085231-4afd`, Story 1 run session `20261206-100626-run-a385`, 2026-12-06 10:42. `flow next` posted `[Story 1: Start the supervisor outside the host · run] ⚠ failed: odd')`, but the session state stayed `running` and the task continued.

The source is test code that the agent wrote into a heredoc. Ralphex wraps the long line, so one output line starts with `failed: odd')` (`output.log` line 950):

```text
[26-12-06 10:42:29]         self.assertEqual(guard.reason, 'sleep guard
[26-12-06 10:42:29] failed: odd')
```

The update parser treats any output line that starts with `failed:` as a runner failure. Agent text (code, heredocs, test output) can produce such lines, so the chat gets a false failure alarm.

## Acceptance criteria

- [ ] A 'failed:' line inside agent output (code, heredoc, test output, a wrapped line) gives no '⚠ failed' update line.
- [ ] A real runner failure still gives the '⚠ failed' line with its reason.
- [ ] A test with the wrapped heredoc line from the evidence gives no failure line.

## Related work

- None recorded.
