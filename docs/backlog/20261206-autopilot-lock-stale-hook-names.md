---
worth: yes
added: 2026-12-06
where: autopilot/skills/autopilot/scripts/autopilot_driver/common.py:55
finding_key: autopilot-lock-stale-hook-names
priority: P3
---
# Use one name for the lock stale test hook

## Evidence

Two environment variables set the stale time of `file_lock`:

- `AUTOPILOT_LOCK_STALE_S` (Autopilot 2.0.0): `common.LOCK_STALE_S` reads it once, when the module is imported.
- `AUTOPILOT_LOCK_STALE` (Story 2, kill safety): `file_lock` reads it at each call, and it wins over the other one.

Both are test hooks, not settings. No test, skill or reference uses `AUTOPILOT_LOCK_STALE_S`. Two names for one value make it unclear which one a test must set. `driver.md` documents only `AUTOPILOT_LOCK_STALE`. Story 2 did not remove the old name, because a released version reads it.

## Acceptance criteria

- [ ] The driver reads one environment variable for the lock stale time.
- [ ] `driver.md` ("Test-Only Hooks") names that variable, and no `SKILL.md`, `--help` text or config template names it.
- [ ] The tests of `file_lock` and the kill matrix still pass.

## Related work

- [Make the driver state and operations kill-safe (Story 2)](../plans/completed/20261206-autopilot-story-2-kill-safe-driver.md): added `AUTOPILOT_LOCK_STALE` for the kill matrix.
