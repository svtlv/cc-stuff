---
worth: yes
added: 2026-12-09
where: autopilot/skills/autopilot/scripts/autopilot_driver/publish.py:100
finding_key: autopilot-request-url-of-a-notice
priority: P3
---
# Take the URL of a new pull request only from its own line

## Evidence

`publish.create_pr` takes the last link in the output of `gh pr create` or `glab mr create` as the URL of the new request. The output holds stdout and then stderr. A tool that prints a notice with a link on stderr gives a wrong URL.

A fake `glab` showed it on 2026-12-09. It printed the request URL on stdout and `A new version of glab has been released: https://gitlab.com/gitlab-org/cli/-/releases/v9.9.9` on stderr. The result had the release page as the `url`. Not checked: a real `glab` with such a notice.

The flow then records the wrong URL. The CI wait, the cleanup and the change from draft to ready use that record.

## Acceptance criteria

- [ ] A notice with a link, on stdout or on stderr, does not change the URL of the request.
- [ ] A failed create still shows the last line of the error of the tool.
- [ ] Tests with a fake `gh` and a fake `glab` cover both outputs.
