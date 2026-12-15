---
worth: yes
added: 2026-12-15
where: autopilot/skills/autopilot/scripts/autopilot_driver/gate.py:395
finding_key: autopilot-validate-settings-before-run
priority: P2
---
# Validate effective settings before a run

## Goal

Check the settings that Autopilot, Ralphex and Agrouter will use before starting work. If a setting is invalid, show a specific fix before the run starts.

## Evidence

The setup gate checks required tools, credentials and known config problems. In 2.2.1 it also detects classifier settings in the wrong file. It does not validate the full effective configuration for the requested run. See [`gate.required_items`](../../autopilot/skills/autopilot/scripts/autopilot_driver/gate.py#L395).

## Acceptance criteria

- [ ] Check the effective settings for a new flow and a standalone run. Use the same user config, repository config, flags and precedence as the launch. Check Agrouter settings when the launch uses Agrouter.
- [ ] Check applicable values and combinations, such as response times, model and executor choices, and classifier settings. Identify settings that the available checks cannot verify.
- [ ] For each invalid setting, show the setting name, its source, the cause and a suggested fix. Keep secret values out of messages and logs.
- [ ] Wait if an invalid setting prevents the run. Report optional issues and continue when the current settings are valid for the run.
- [ ] Use the same validation in `AP doctor`, `AP setup-check` and the launch check. Test a valid setup, an invalid value, and a flag that overrides a config value.

## Related work

- [Apply recommendations to routine questions throughout a flow](20261215-autopilot-answer-routine-questions.md).
