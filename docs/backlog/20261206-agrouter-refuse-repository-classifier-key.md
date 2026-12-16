---
worth: yes
added: 2026-12-06
finding_key: agrouter-refuse-repository-classifier-key
priority: P3
---
# Let agrouter refuse a `url` or `api_key` from the repository config

## Evidence

`AP route-agent` reads `.agrouter/config` and does not call agrouter when the file sets a classifier `url` or `api_key` (`routing.repo_classifier_keys`). Agrouter opens the same file again when it starts (`pkg/config/load.go`, `Load`). Another account with write access to the checkout can change the file between the check and the start, while the classifier key of the user stays private. The driver cannot close this gap: agrouter reads `.agrouter/config` under its working directory, and a copy of the checked file in another directory would break the file mentions, the log directory and the readiness checks that use the same directory.

The same gap exists for the routing docs. `routing.checked_doc` resolves each repository `--doc` path inside the checkout, but agrouter opens the path again (`pkg/prompt/file.go`). Another account with write access can swap a checked file for a link to a private file between the check and the open.

## Acceptance criteria

- [ ] Agrouter ignores `url` and `api_key` of a `[classifier.*]` section that comes from the local layer (`.agrouter/config`), or refuses it with a config error. The global layer, the environment and `--api-key` keep working.
- [ ] Agrouter ignores `classifier_provider` from the local layer too, or binds `AGROUTER_CLASSIFIER_API_KEY` to the provider of the global layer. Autopilot refuses a repository `classifier_provider` other than `typesafe` or `openai` today.
- [ ] Agrouter refuses a `--doc` path whose real path is outside its working directory, unless a flag or setting allows it. A path that the user gives in the global config may stay allowed.
- [ ] A flag or setting lets a user keep the old behavior on purpose.
- [ ] Tests: a local `url` does not receive the key; the global `url` still does.
- [ ] Autopilot keeps its own check as a first line (clear reason, no agrouter start) and the docs name the agrouter guard.

## Related work

- [`cli/autopilot_driver/routing.py`](https://github.com/svtlv/autopilot/blob/master/cli/autopilot_driver/routing.py) in `svtlv/autopilot`: `repo_classifier_keys`.
