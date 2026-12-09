---
worth: later
added: 2026-12-07
where: autopilot/skills/autopilot/scripts/autopilot_driver/account.py:163
finding_key: autopilot-codex-login-same-home
priority: P3
---
# Detect a new Codex login in the same `CODEX_HOME`

## Evidence

The account record has `account_id` for Claude only. For Codex it has only the folder (`codex_home`). So `codex login` with another account in the same `CODEX_HOME` gives the same record:

- No account switch is found, and a session that waits on a Codex limit of the old account keeps its wait.
- `quota-probe --cli codex` can answer from a limit record of the old account, because `account.record_login` covers the Claude folder only.

The user can work around it: `AP stop <session>`, then `AP resume <session>`.

The open point: Codex keeps its account id in `$CODEX_HOME/auth.json`, the same file that holds the tokens. The epic says that autopilot reads no credential file. The user must decide if autopilot may read only the account id from it, or if another source is good enough.

## Acceptance criteria

- [ ] The decision above is recorded.
- [ ] A new Codex login in the same `CODEX_HOME` moves the sessions that use Codex, and no other session.
- [ ] No record, log or output holds the account id or a token. An unreadable source gives `unknown`, which is never a switch.
- [ ] `quota-probe --cli codex` ignores the Codex records from before the login.

## Related work

- [Follow an account switch at any stage (Story 6 of the epic)](../designs/completed/20261206-autopilot-limit-recovery.md): points (e) and (h) of its plan.
