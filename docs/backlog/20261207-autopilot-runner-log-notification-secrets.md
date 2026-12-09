---
worth: yes
added: 2026-12-07
where: autopilot/skills/autopilot/scripts/autopilot_driver/supervisor/core.py:373
finding_key: autopilot-runner-log-notification-secrets
priority: P2
---
# Keep notification secrets of a run log out of the chat

## Evidence

ralphex sends the notifications of a run itself. After a failed send it writes a warning into its output: `[WARN] notification failed for %s: %v` (text found in the installed `v1.7.0-windows.5` binary). The error of a failed HTTP request holds the request URL. A webhook URL is often a secret, and the Telegram URL holds the bot token.

Autopilot keeps the output in `output.log` and shows lines of it in the chat. For a failed attempt, `classify` picks the last line that matches `EXIT_RE`, and the word `failed` matches. A diagnosis also reads the end of the log. The driver redacts the secrets of its own test message (`notify.clean`), but not the lines of the runner.

The failed send was not reproduced for this item.

## Acceptance criteria

- [ ] A line that the driver shows from a run log holds no secret value of the effective `notify_*` keys, also in its URL-quoted form.
- [ ] A test with a webhook URL and a Telegram token in a runner line shows neither of them in an event, in the failure reason or in the report.

## Related work

- Story 20 of [the epic](../designs/completed/20261206-autopilot-limit-recovery.md) redacts these keys in the config commands and the test message.
