"""The CI wait of a story in the conductor (Story 12): the checks of its pull request.

`conductend` calls it for a story whose run is published. No worker and no model waits:

    no_wait ──► a reason: the story goes on with no CI wait (the caller logs the reason)
        │ None
        ▼
    begin: the record `ci` of the story, {url, t, checks}
        │
        ▼
    poll, once in each pass ──► None: no lookup is due, or the checks run
        │ the checks have a result
        ▼
    passed, none, merged        the merge can follow (`ciwait.MERGEABLE`)
    failed                      the checks need a fix
    manual, closed, unknown     the user must look
        │
        └─► reset: a new record for a new head of the branch, or for `Try again` ──► poll

Note: one call of `poll` makes at most one lookup, and `ciwait` says when the next one is due. So
a pass of the conductor never waits for the checks.

Rules:
- The record of the story holds the whole wait: the start (`t`), the last lookup, the errors in a
  row and the result. A conductor that starts again goes on with it.
- A result does not change again: `poll` gives it with no new lookup until `reset`.
- A failed lookup with no network is no error (`netwait.online`).
- The record holds no name of a check and no output of the tool (`ciwait`).
- The record holds the published commit (`sha`) at its start. `conductend` merges only that commit:
  a later publish goes back to a new wait (`recheck`).

Layer: it imports `ciwait`, `common`, `conductrec` and `netwait`. Its caller is `conductend`.
"""
import os

from . import ciwait, common, conductrec, netwait

NO_REQUEST = 'the story has no pull request'
NO_URL = 'the driver cannot read the URL of its pull request'


def no_wait(url, folder=None):
    """Why the story goes on with no CI wait, or None when the driver can read the checks of url:
    no request, no support for its host, or no `gh` or `glab`. The text goes to the flow log."""
    if not url:
        return NO_REQUEST
    if not ciwait.URL_RE.fullmatch(url):  # `ciwait.problem` names the flag of `flow handoff`
        return NO_URL
    return ciwait.problem(url, folder)


def new(url, sha=None):
    """A new record `ci` for the request at url: the first lookup comes POLL_S from now. sha: the
    published commit that the checks belong to (the merge takes no other one)."""
    return {'url': url, 't': common.now(), 'checks': None, 'sha': sha}


def stale(record, sha):
    """True when the record belongs to another published commit than sha (both are known): its
    result is of the old commit, so a failure in it needs no fix."""
    return bool(sha and (record or {}).get('sha') and record['sha'] != sha)


def start(flow, sid, url, sha=None):
    """Write a new record `ci`. The story record."""
    return conductrec.update_story(flow, sid, ci=new(url, sha))


def begin(flow, sid, url, sha=None):
    """Start the CI wait of story sid for the request at url, once: a record of the same URL stays
    as it is, also after a later publish (the merge compares its `sha`). sha: the published commit
    of a new record. The story record."""
    story = conductrec.story(conductrec.read(flow), sid)
    return story if (story['ci'] or {}).get('url') == url else start(flow, sid, url, sha)


def reset(flow, sid, sha=None):
    """Start the wait again for the same request: the result and the errors of the old head do not
    count. sha: the published commit now. A story with no record stays as it is. The story
    record."""
    story = conductrec.story(conductrec.read(flow), sid)
    return start(flow, sid, story['ci']['url'], sha) if story['ci'] else story


def poll(flow, sid, story, folder=None):
    """The result of the checks, or None while they run; `begin` made the record of the story.

    folder: the worktree of the story, for the tool. A lookup that is due runs first, and its
    `checks` go to the record."""
    record = story['ci']
    if ciwait.poll_due(record, common.now()):
        url = record['url']
        seen = ciwait.look_up(url, folder if folder and os.path.isdir(folder) else None)
        network = seen is not None or netwait.online(url)
        checks = ciwait.advance(record, seen, common.now(), network)
        record = conductrec.update_story(flow, sid, ci={**record, 'checks': checks})['ci']
    return (record.get('checks') or {}).get('result')
