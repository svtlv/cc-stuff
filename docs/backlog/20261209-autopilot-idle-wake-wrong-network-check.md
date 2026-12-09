---
worth: later
added: 2026-12-09
where: autopilot/skills/autopilot/scripts/autopilot_driver/idlewake.py:150
finding_key: autopilot-idle-wake-wrong-network-check
priority: P3
---
# Send the idle wake line when the network check is wrong

## Evidence

`idlewake.hold` returns `the network is off` while the connection test fails. The test reads the base URL variables of the watchdog process, else it uses the public Claude and Codex APIs. A firewall can block both public APIs while a gateway works, and the watchdog does not have the gateway address. The chat then never gets the idle line. The run wait does not have this problem: it also tries each 30 minutes.

Found on 2026-12-09 in the code review of the Story 18 plan. A simple retry is not enough: a line that goes to a chat with no network uses one of the 4 lines.

## Acceptance criteria

- [ ] A flow behind such a firewall gets the idle line or a desktop notification.
- [ ] A flow with no network at all does not use its 4 lines.
- [ ] A test covers both cases.
