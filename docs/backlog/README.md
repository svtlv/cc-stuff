# Backlog navigation

The linked records contain the requirements, status, and owner decisions. This order follows their recorded priorities. It does not change the feature step IDs or authorize implementation. Keep each item until its fixing commit removes it. An open pull request is not completion.

The open items of autopilot are in [the backlog of svtlv/autopilot](https://github.com/svtlv/autopilot/blob/master/docs/backlog/README.md).

## Next: background partner mode (`worth: yes`)

1. [Add background partner mode](20261201-partner-background-mode.md) (P2).
   Select the mode in a design. [The flow expert of autopilot](https://github.com/svtlv/autopilot/blob/master/docs/backlog/20261201-autopilot-partner-flow-expert.md) needs it.

## Next: agrouter work (`worth: yes`)

The fixes belong in the agrouter repository.

2. [Let agrouter refuse a `url` or `api_key` from the repository config](20261206-agrouter-refuse-repository-classifier-key.md) (P3).
   The agrouter guard is separate from the existing driver check. Keep the current priority; the record does not prove exploitation.
3. [Make the agrouter Windows installer work with a PowerShell 7 module path](20261206-agrouter-installer-get-filehash.md) (P3).

## Existing plans

The finished plans and designs in `docs/plans/completed/` and `docs/designs/completed/` are the history of autopilot up to 2.2.1. Their file paths name the tree at commit `05cea83`, before the move to `svtlv/autopilot`.
