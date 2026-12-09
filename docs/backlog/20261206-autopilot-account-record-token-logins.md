---
worth: later
added: 2026-12-06
finding_key: autopilot-account-record-token-logins
priority: P3
---
# Tell apart accounts that log in with a token or an API key

## Evidence

Story 5 added the account record: `{claude_config_dir, codex_home, orca_profile}` (`autopilot_driver/account.py`). It holds the two config folders and the Orca profile id, and it never holds a token. This is on purpose: the record goes into `session.json`, `state.json`, `flow.json` and the decision log.

The limit of this design: an account that does not live in a config folder has no field in the record. These logins all read as `default`:

| Login | Where the account comes from |
|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | The environment variable |
| `ANTHROPIC_API_KEY` | The environment variable |
| A cloud provider (`CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`) | The provider credentials |

Two shells with two different tokens and the same (default) config folder give the same record. `account.same()` is then true for two different accounts. Stories 6 and 9 compare records to decide whether a limit belongs to the chat account or to the runner account, so they can take a limit of account A for a limit of account B.

## Acceptance criteria

- [ ] Add one non-secret field to the record, for example `login`: `config` (the default), or `token:<hash>` where `<hash>` is the first 8 characters of a SHA-256 of the token value with a per-machine salt. The token value itself is never written, never logged and never part of any output.
- [ ] `account.current()` reads the variable only to make the hash, and it holds the value in no structure. `label()` shows the hash label (for example `token:3fa9c1d2`), never the value.
- [ ] `same()` and `key()` include the new field. A record from an older session has no `login` field: it reads as `config`, and `same()` keeps working for old records.
- [ ] The probe cache name (`account.key`) differs for two tokens.
- [ ] Tests: two different fake tokens give two different records and two cache files; the same token twice gives equal records; no output, file or log holds the token or the unsalted hash; an old record with no `login` still compares equal to a new `config` record.
- [ ] Decide whether the hash is stable enough: a rotated token changes the label. Document that in `limits.md`.

## Related work

- `autopilot_driver/account.py` docstring: the rule that the record holds no token.
- [Share limits, quota checks and a run cap per account across projects](20261206-autopilot-multi-project-account-limits.md): the same record would key the shared limit episode.
