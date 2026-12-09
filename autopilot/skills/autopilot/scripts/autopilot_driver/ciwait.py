"""The checks of the pull or merge request that a handoff waits for (`flow handoff --ci`).

    GitHub   gh pr view URL --json state,statusCheckRollup
    GitLab   glab mr view N --repo PROJECT --output json: its state and its pipeline

No model call. The caller keeps the `checks` of the handoff record: {polled, errors, result,
failed, total}. `result` is None while the checks run. Then it does not change again:

    passed, failed   every check ended
    manual           a GitLab pipeline that waits for a manual job
    closed, merged   the request is not open any more
    none             no checks NO_CHECKS_S after the handoff
    unknown          MAX_ERRORS lookups in a row failed; one with no network does not count

No text holds the name of a check or the error output of the tool.

Layer: above `remotes`, below `handoff`.
"""
import json
import os
import re
import shutil

from . import common
from .remotes import remote_host, view_argv

POLL_S = float(os.environ.get('AUTOPILOT_CI_POLL_S', 60))  # between two lookups; for tests only
NO_CHECKS_S = float(os.environ.get('AUTOPILOT_CI_NONE_S', 300))  # checks start late; for tests
MAX_ERRORS = 10
LOOKUP_TIMEOUT_S = 30  # `flow next` waits for the lookup
MERGEABLE = ('passed', 'none', 'merged')  # after these a story merge is the next step
# one request, with no user, password, query or fragment: it goes to the tool and the reports
URL_RE = re.compile(r'https?://[^\s/?#@]+(?:/[^\s/?#]+)+/(?:pull|-/merge_requests)/\d+/?')
GOOD = ('SUCCESS', 'NEUTRAL', 'SKIPPED')  # a GitHub conclusion or commit state that passed
PIPELINE = {'success': 'passed', 'skipped': 'passed', 'failed': 'failed', 'canceled': 'failed',
            'manual': 'manual'}  # every other GitLab pipeline status still runs
WHY = {'passed': 'the checks of {url} passed', 'failed': 'the checks of {url} failed',
       'manual': 'the pipeline of {url} waits for a manual job',
       'closed': '{url} is closed with no merge', 'merged': '{url} is merged',
       'none': '{url} has no checks',
       'unknown': 'cannot read the checks of {url}: the lookup failed %d times' % MAX_ERRORS}


def lookup_argv(url, folder=None):
    """The command that reads the request at url, or None for a host with no support."""
    host = remote_host(url, folder)
    return view_argv(host, url, 'state,statusCheckRollup') if host else None


def problem(url, folder=None):
    """Why the driver cannot wait for the checks of url, or None."""
    if not URL_RE.fullmatch(url):
        return ('--ci needs the URL of one pull or merge request, with no user, password or '
                'query in it')
    argv = lookup_argv(url, folder)
    if not argv:
        return f'cannot read the checks of {url}: its host is not GitHub or GitLab'
    if not shutil.which(argv[0]):
        return f'cannot read the checks of {url}: install {argv[0]} and log in'
    return None


def look_up(url, folder=None):
    """{result, failed, total} of the request at url now (`pending`: the checks run), or None
    when the lookup failed."""
    argv = lookup_argv(url, folder)
    if not argv:
        return None
    code, out = common.run_quiet(argv, cwd=folder, timeout=LOOKUP_TIMEOUT_S, stderr=False)
    try:
        found = json.loads(out) if code == 0 else None
    except ValueError:
        found = None
    if not isinstance(found, dict) or not found.get('state'):
        return None
    state = str(found['state']).lower()
    if state in ('merged', 'closed'):
        return {'result': state}
    return read_pipeline(found) if argv[0] == 'glab' else read_rollup(found)


def check_state(item):
    """'pending', 'passed' or 'failed' of one entry of statusCheckRollup. A check run has a
    status and then a conclusion; a commit status has a state."""
    status = item.get('status')
    if status:
        if str(status).upper() != 'COMPLETED':
            return 'pending'
        verdict = str(item.get('conclusion')).upper()
    else:
        verdict = str(item.get('state')).upper()
        if verdict in ('PENDING', 'EXPECTED'):
            return 'pending'
    return 'passed' if verdict in GOOD else 'failed'


def read_rollup(found):
    """The result of the checks of an open GitHub request, or None for an unreadable list."""
    rows = found.get('statusCheckRollup') or []
    if not isinstance(rows, list):
        return None
    states = [check_state(row) for row in rows if isinstance(row, dict)]
    if not states:
        return {'result': 'none'}
    if 'pending' in states:
        return {'result': 'pending'}
    failed = states.count('failed')
    return {'result': 'failed', 'failed': failed, 'total': len(states)} if failed \
        else {'result': 'passed'}


def read_pipeline(found):
    """The result of the pipeline of an open GitLab request."""
    pipeline = found.get('head_pipeline') or found.get('pipeline')
    if not isinstance(pipeline, dict) or not pipeline.get('status'):
        return {'result': 'none'}
    return {'result': PIPELINE.get(str(pipeline['status']).lower(), 'pending')}


def poll_due(record, now):
    """True when the CI handoff record needs a lookup: one each POLL_S until it has a result,
    the first one POLL_S after the handoff, because the checks of a new push start late."""
    checks = record.get('checks') or {}
    last = checks.get('polled') or record.get('t') or 0
    return not checks.get('result') and now - last >= POLL_S


def advance(record, seen, now, network=True):
    """The `checks` of record after one lookup (seen: of look_up, None when it failed). network:
    False when the network was off: the failed lookup is no error."""
    checks = {'polled': now, 'errors': 0, 'result': None}
    if seen is None:
        checks['errors'] = ((record.get('checks') or {}).get('errors') or 0) + bool(network)
        if checks['errors'] >= MAX_ERRORS:
            checks['result'] = 'unknown'
    elif seen['result'] == 'pending' or (
            seen['result'] == 'none' and now - (record.get('t') or 0) < NO_CHECKS_S):
        pass  # the checks run, or the host has not started them yet
    else:
        checks.update(seen)
    return checks


def why(record):
    """Why the CI wait of record needs a worker now, or None while the checks run."""
    checks = record.get('checks') or {}
    if not checks.get('result'):
        return None
    text = WHY[checks['result']].format(url=record['ci'])
    return f"{text} ({checks['failed']} of {checks['total']})" if checks.get('failed') else text


def allows_merge(record):
    """True when the result of the CI wait lets the story merge be the next step."""
    return (record.get('checks') or {}).get('result') in MERGEABLE
