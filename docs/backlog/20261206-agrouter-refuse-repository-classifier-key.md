---
worth: yes
added: 2026-12-06
finding_key: agrouter-refuse-repository-classifier-key
priority: P3
---
# Let agrouter refuse an `api_key` from the repository config

## Evidence

`AP route-agent` reads `.agrouter/config` and does not call agrouter when the file sets an `api_key` or an unknown `classifier_provider` (`routing.repo_classifier_keys`). Agrouter opens the same file again when it starts (`pkg/config/load.go`, `Load`). Another account with write access to the checkout can change the file between the check and the start, while the classifier key of the user stays private. The driver cannot close this gap: agrouter reads `.agrouter/config` under its working directory, and a copy of the checked file in another directory would break the file mentions, the log directory and the readiness checks that use the same directory.

The same gap exists for the routing docs. `routing.checked_doc` resolves each repository `--doc` path inside the checkout, but agrouter opens the path again (`pkg/prompt/file.go`). Another account with write access can swap a checked file for a link to a private file between the check and the open.

Owner decision (2026-12-13, autopilot 2.2.1): a classifier `url` of the repository config is allowed. The owner of the repository chooses the address. Autopilot no longer refuses it, and agrouter must keep it.

## Acceptance criteria

- [ ] Agrouter ignores the `api_key` of a `[classifier.*]` section that comes from the local layer (`.agrouter/config`), or refuses it with a config error. The global layer, the environment and `--api-key` keep working.
- [ ] Agrouter ignores `classifier_provider` from the local layer too, or binds `AGROUTER_CLASSIFIER_API_KEY` to the provider of the global layer. Autopilot refuses a repository `classifier_provider` other than `typesafe` or `openai` today.
- [ ] Agrouter refuses a `--doc` path whose real path is outside its working directory, unless a flag or setting allows it. A path that the user gives in the global config may stay allowed.
- [ ] A flag or setting lets a user keep the old behavior on purpose.
- [ ] Tests: a local `api_key` is not used; a local `url` still works.
- [ ] Autopilot keeps its own check as a first line (clear reason, no agrouter start) and the docs name the agrouter guard.

## Related work

- `autopilot/skills/autopilot/scripts/autopilot_driver/routing.py`: `repo_classifier_keys`.
