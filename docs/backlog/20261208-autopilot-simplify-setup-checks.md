---
worth: later
added: 2026-12-08
where: autopilot/skills/autopilot/scripts/autopilot_driver/doctor.py
finding_key: autopilot-simplify-setup-checks
priority: P3
---
# Simplify the agent rule and the setup lines of doctor

## Evidence

A code review of Story 20 found two places that work but are harder to change than necessary.

- Four functions decide which agent is needed: `gate.agent_items`, `gate.login_items`, `setupcheck.agent_rows` and `tools.needed_agents`. When Claude cannot work and the Codex fallback is blocked, `tools.needed_agents` names only `claude`. `setupcheck.agent_rows` marks `claude` and `codex` as required. `tools.needed_agents` also gets no runner flags.
- `doctor` makes each setup line as text first. It then keys four side structures by that text: `covered`, `agent_lines`, `item_names` and `item_fixes`. `setup_state` takes eight parameters.

## Acceptance criteria

- [ ] One function in `gate.py` gives the needed agents, and the four places use it.
- [ ] `doctor` keeps one record for each setup line (text, item name, fix, who says it already).
- [ ] The output of `doctor`, `tools` and `setup-check` stays the same, or the change is a decision of the plan.

## Related work

- Story 20 plan, decisions 4, 5 and 21.
