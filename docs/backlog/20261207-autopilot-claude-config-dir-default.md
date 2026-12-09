---
worth: yes
added: 2026-12-07
where: autopilot/skills/autopilot/scripts/autopilot_driver/account.py:59
finding_key: autopilot-claude-config-dir-default
priority: P3
---
# Do not read `CLAUDE_CONFIG_DIR=~/.claude` as the default Claude folder

## Evidence

`account.folder` gives `default` for an unset `CLAUDE_CONFIG_DIR` and also for `CLAUDE_CONFIG_DIR=~/.claude`. For the Claude CLI these are two different settings. Checked on 2026-12-07 with the real CLI in a temporary home folder:

| Environment | Account file of the CLI |
|---|---|
| `CLAUDE_CONFIG_DIR` unset | `~/.claude.json` |
| `CLAUDE_CONFIG_DIR=~/.claude` | `~/.claude/.claude.json` |

So for a chat with `CLAUDE_CONFIG_DIR=~/.claude`:

- `account_id` comes from `~/.claude.json`, which is not the login of that chat. A new `/login` in the chat gives no account switch.
- `account.env_for` removes the variable from the supervisor and the runner. The runner then uses the login of `~/.claude.json`, which can be another account.

## Acceptance criteria

- [ ] The record of a chat with `CLAUDE_CONFIG_DIR=~/.claude` differs from the record of a chat with no variable.
- [ ] Its `account_id` comes from `~/.claude/.claude.json`.
- [ ] `account.env_for` keeps `CLAUDE_CONFIG_DIR=~/.claude` for the runner.
- [ ] An old record with `default` keeps its meaning (no variable).

## Related work

- [Follow an account switch at any stage (Story 6 of the epic)](../designs/completed/20261206-autopilot-limit-recovery.md): point (e) of its plan reads the account file.
- [Tell apart accounts that log in with a token or an API key](20261206-autopilot-account-record-token-logins.md): the same record.
